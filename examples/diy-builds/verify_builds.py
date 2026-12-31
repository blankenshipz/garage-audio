#!/usr/bin/env python3
"""Check the DIY build recipes in this directory and print a comparison table.

Python 3 standard library only. It reads JSON files and nothing else: it opens no audio device, uses
no network and applies nothing. A pass means that the numbers on paper fit together, not that a build
was tested, is safe or sounds good.

    python3 examples/diy-builds/verify_builds.py              # every recipe in this directory
    python3 examples/diy-builds/verify_builds.py my-build.json

Exit status: 0 if every recipe passes, 1 if any check fails or a file cannot be read.
"""
import ipaddress
import json
import math
import re
import sys
from pathlib import Path

LIMITER_DBFS = (-12.0, -0.1)
OUTDOOR_LIMITER_MAX_DBFS = -6.0  # rule of these recipes: outdoor zones get a lower ceiling
SWEEP_MAX_DBFS = -12.0
IDENTIFY_MAX_DBFS = -20.0
TWEETER_HIGHPASS_MIN_HZ = 800.0
DELAY_MS = (0.0, 20.0)
PLAY_CAP_MAX_MINUTES = 240
BUDGET_TOLERANCE = 0.10
AMP_TO_SPEAKER_MAX = 2.0  # rated amplifier watts against the continuous rating of the speaker

# Roles of each layout of the Docker stack, in the order of the device policy.
LAYOUTS = {
    '2.0': ['main_left', 'main_right'],
    '2.1': ['main_left', 'main_right', 'sub_1'],
    '2.2': ['main_left', 'main_right', 'sub_1', 'sub_2'],
    'bi-amp': ['high_left', 'high_right', 'low_left', 'low_right'],
}
STATUSES = ('design-example-not-physically-tested', 'community-built')

NUMBER = (int, float)
OPTIONAL_NUMBER = (int, float, type(None))
RECIPE = {'schema': str, 'schema_version': int, 'id': str, 'title': str, 'status': str, 'use_case': str,
          'room': str, 'budget_usd': NUMBER, 'host': dict, 'interface': dict, 'stack': dict, 'zones': list,
          'amplifiers': list, 'outputs': list, 'measurement': dict, 'play_cap_minutes': NUMBER, 'bom': list,
          'placement': list, 'notes': list}
HOST = {'arch': str, 'description': str}
INTERFACE = {'description': str, 'playback_channels': int, 'usb_class_compliant': bool, 'sample_rate_hz': int}
STACK = {'layout': str, 'covers': str, 'note': str}
ZONE = {'id': str, 'kind': str}
AMP = {'id': str, 'name': str, 'kind': str, 'channels': int, 'watts_per_channel': NUMBER}
EXTERNAL_AMP = {'rated_at_ohm': NUMBER, 'min_load_ohm': NUMBER}
OUTPUT = {'channel': int, 'role': str, 'zone': str, 'amp': str, 'speaker_ohm': OPTIONAL_NUMBER,
          'speaker_rms_w': NUMBER, 'highpass_hz': OPTIONAL_NUMBER, 'lowpass_hz': OPTIONAL_NUMBER,
          'delay_ms': NUMBER, 'trim_db': NUMBER, 'limiter_dbfs': NUMBER, 'eq': list}
EQ = {'type': str, 'freq_hz': NUMBER, 'q': NUMBER, 'gain_db': NUMBER}
MEASUREMENT = {'microphone': (str, type(None)), 'sweep_dbfs': NUMBER, 'identify_dbfs': NUMBER}
BOM = {'item': str, 'qty': int, 'unit_price_usd': NUMBER}

PRIVATE = {
    'MAC address': re.compile(r'\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b', re.I),
    'email address': re.compile(r'[\w.+-]+@[\w-]+\.\w+'),
    'home directory': re.compile(r'/(?:home|Users)/\w', re.I),
    'private host name': re.compile(r'\b[\w-]+\.(?:local|lan|internal|ts\.net)\b', re.I),
    'numbered ALSA device': re.compile(r'\bhw:\d', re.I),
    'credential': re.compile(r'\b(?:password|passwd|secret|token|api[ _-]?key|serial(?: number)?)\s*[:=]\s*\S'
                             r'|\b(?:sk-|gh[opsu]_|github_pat_|AKIA)\w{8,}|-----BEGIN ', re.I),
}


class Invalid(Exception):
    """The structure is wrong, so the numbers cannot be checked."""


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate key {key!r}')
        result[key] = value
    return result


def not_a_number(text):
    raise ValueError(f'{text} is not allowed')


def shape(errors, where, value, fields, optional=None):
    """Exactly these fields, each of the right type. A bool never counts as a number."""
    if not isinstance(value, dict):
        errors.append(f'{where}: must be an object')
        return
    optional = optional or {}
    for name in fields.keys() - value.keys():
        errors.append(f'{where}: missing field {name!r}')
    for name in value.keys() - fields.keys() - optional.keys():
        errors.append(f'{where}: unknown field {name!r}')
    for name, kind in {**fields, **optional}.items():
        if name not in value:
            continue
        item = value[name]
        if isinstance(item, bool) != (kind is bool) or not isinstance(item, kind):
            errors.append(f'{where}.{name}: wrong type')
        elif isinstance(item, float) and not math.isfinite(item):
            errors.append(f'{where}.{name}: must be finite')
        elif isinstance(item, str) and not item.strip():
            errors.append(f'{where}.{name}: must not be empty')


def check_shape(recipe):
    errors = []
    shape(errors, 'recipe', recipe, RECIPE)
    if errors:
        raise Invalid(errors)
    for name, fields in (('host', HOST), ('interface', INTERFACE), ('stack', STACK), ('measurement', MEASUREMENT)):
        shape(errors, name, recipe[name], fields)
    for name, fields in (('zones', ZONE), ('bom', BOM)):
        for index, item in enumerate(recipe[name]):
            shape(errors, f'{name}[{index}]', item, fields)
    for index, amp in enumerate(recipe['amplifiers']):
        external = isinstance(amp, dict) and amp.get('kind') == 'external'
        shape(errors, f'amplifiers[{index}]', amp, {**AMP, **EXTERNAL_AMP} if external else AMP)
    for index, output in enumerate(recipe['outputs']):
        shape(errors, f'outputs[{index}]', output, OUTPUT, {'series_capacitor_uf': NUMBER})
        if isinstance(output, dict) and isinstance(output.get('eq'), list):
            for number, band in enumerate(output['eq']):
                shape(errors, f'outputs[{index}].eq[{number}]', band, EQ)
    for name in ('zones', 'amplifiers', 'outputs', 'bom', 'placement', 'notes'):
        if not recipe[name]:
            errors.append(f'{name}: must not be empty')
    for name in ('placement', 'notes'):
        if not all(isinstance(line, str) and line.strip() for line in recipe[name]):
            errors.append(f'{name}: every entry must be text')
    if errors:
        raise Invalid(errors)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def private_values(recipe):
    """Name the kind of private value, never the value itself."""
    found = set()
    for text in strings(recipe):
        found.update(kind for kind, pattern in PRIVATE.items() if pattern.search(text))
        for word in re.findall(r'[0-9A-Fa-f:.]{3,}', text):
            try:
                ipaddress.ip_address(word.rstrip('.') if '::' in word else word.strip('.:'))
            except ValueError:
                continue
            found.add('IP address')
    return [f'privacy: found {kind}' for kind in sorted(found)]


def check_power(recipe, amps):
    errors = []
    for amp in recipe['amplifiers']:
        used = [output for output in recipe['outputs'] if output['amp'] == amp['id']]
        where = f'amplifier {amp["id"]}'
        if amp['kind'] not in ('external', 'built_in'):
            errors.append(f'{where}: kind must be external or built_in')
        if amp['watts_per_channel'] <= 0:
            errors.append(f'{where}: watts must be above 0')
        if not 1 <= len(used) <= amp['channels']:
            errors.append(f'{where}: {len(used)} outputs on {amp["channels"]} channels')
        if amp['kind'] == 'external' and not 2 <= amp['min_load_ohm'] <= amp['rated_at_ohm'] <= 16:
            errors.append(f'{where}: needs 2 <= min_load_ohm <= rated_at_ohm <= 16')
    for output in recipe['outputs']:
        where, amp = f'output {output["channel"]}', amps.get(output['amp'])
        if amp is None:
            errors.append(f'{where}: unknown amplifier {output["amp"]!r}')
            continue
        if output['speaker_rms_w'] <= 0:
            errors.append(f'{where}: speaker watts must be above 0')
        elif amp['watts_per_channel'] > AMP_TO_SPEAKER_MAX * output['speaker_rms_w']:
            errors.append(f'{where}: amplifier has more than {AMP_TO_SPEAKER_MAX:g} x the speaker rating')
        ohm = output['speaker_ohm']
        if amp['kind'] == 'external':
            if ohm is None or not 2 <= ohm <= 16:
                errors.append(f'{where}: speaker_ohm must be 2 to 16')
            elif ohm < amp['min_load_ohm']:
                errors.append(f'{where}: {ohm:g} ohm is below the amplifier minimum of {amp["min_load_ohm"]:g}')
            elif ohm != amp['rated_at_ohm']:
                errors.append(f'{where}: state the amplifier watts at {ohm:g} ohm')
        elif ohm is not None:
            errors.append(f'{where}: speaker_ohm must be null for a built-in amplifier')
    return errors


def check_output(output, zones):
    errors, where = [], f'output {output["channel"]} ({output["role"]})'
    limiter = output['limiter_dbfs']
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        errors.append(f'{where}: limiter {limiter:g} dBFS is outside -12.0 to -0.1')
    if output['zone'] not in zones:
        errors.append(f'{where}: unknown zone {output["zone"]!r}')
    elif zones[output['zone']] == 'outdoor' and limiter > OUTDOOR_LIMITER_MAX_DBFS:
        errors.append(f'{where}: an outdoor limiter must be at or below {OUTDOOR_LIMITER_MAX_DBFS:g} dBFS')
    if not DELAY_MS[0] <= output['delay_ms'] <= DELAY_MS[1]:
        errors.append(f'{where}: delay {output["delay_ms"]:g} ms is outside 0 to 20')
    if not -24 <= output['trim_db'] <= 0:
        errors.append(f'{where}: trim must be -24 to 0 dB')
    for band in output['eq']:
        if band['gain_db'] > 0:
            errors.append(f'{where}: EQ boost of {band["gain_db"]:g} dB, only cuts are allowed')
        if band['type'] not in ('Peaking', 'Lowshelf', 'Highshelf') or not 20 <= band['freq_hz'] <= 20000 \
                or not 0.1 <= band['q'] <= 10:
            errors.append(f'{where}: EQ type, freq_hz or q is not usable')
    high, low = output['highpass_hz'], output['lowpass_hz']
    if any(corner is not None and not 10 <= corner <= 20000 for corner in (high, low)):
        errors.append(f'{where}: filter corner is outside 10 to 20000 Hz')
    elif high is not None and low is not None and high >= low:
        errors.append(f'{where}: high-pass is not below low-pass')
    if output['role'].startswith('high_'):
        if high is None or high < TWEETER_HIGHPASS_MIN_HZ:
            errors.append(f'{where}: a tweeter needs a high-pass of at least 800 Hz')
        if output.get('series_capacitor_uf', 0) <= 0:
            errors.append(f'{where}: a tweeter needs a series capacitor')
    if output['role'].startswith(('low_', 'sub_')) and low is None:
        errors.append(f'{where}: needs a low-pass')
    return errors


def check(recipe):
    """Every problem of a recipe, as a list of messages."""
    check_shape(recipe)
    errors = private_values(recipe)
    outputs, interface = recipe['outputs'], recipe['interface']
    zones = {zone['id']: zone['kind'] for zone in recipe['zones']}
    amps = {amp['id']: amp for amp in recipe['amplifiers']}
    if recipe['schema'] != 'garage-audio/diy-build' or recipe['schema_version'] != 1:
        errors.append('schema: must be garage-audio/diy-build, version 1')
    if recipe['status'] not in STATUSES:
        errors.append(f'status: must be one of {", ".join(STATUSES)}')
    if len(zones) != len(recipe['zones']) or len(amps) != len(recipe['amplifiers']):
        errors.append('zones and amplifiers: ids must be unique')
    if not set(zones.values()) <= {'indoor', 'outdoor'}:
        errors.append('zones: kind must be indoor or outdoor')
    if recipe['host']['arch'] != 'x86_64':
        errors.append('host: the full Docker stack needs x86_64')

    channels = [output['channel'] for output in outputs]
    if not interface['usb_class_compliant'] or interface['sample_rate_hz'] != 48000:
        errors.append('interface: must be USB class-compliant and run at 48000 Hz')
    if interface['playback_channels'] < len(outputs):
        errors.append(f'interface: {interface["playback_channels"]} channels for {len(outputs)} outputs')
    if len(set(channels)) != len(channels) or not all(1 <= n <= interface['playback_channels'] for n in channels):
        errors.append('outputs: channels must be unique and exist on the interface')

    # The layout must be one the stack has, and anything beyond it must be declared.
    layout, covers = recipe['stack']['layout'], recipe['stack']['covers']
    if layout not in LAYOUTS or covers not in ('all', *zones):
        errors.append('stack: unknown layout, or covers is neither "all" nor a zone')
    else:
        covered = [output['role'] for output in outputs if covers in ('all', output['zone'])]
        if covered != LAYOUTS[layout]:
            errors.append(f'stack: layout {layout} needs exactly these roles in order: {", ".join(LAYOUTS[layout])}')

    roles = [output['role'] for output in outputs]
    if len(set(roles)) != len(roles):
        errors.append('outputs: roles must be unique')
    # A free role name could hide a tweeter from the high-pass check.
    known = {role for names in LAYOUTS.values() for role in names}
    for output in outputs:
        if output['role'] not in known | {f'{output["zone"]}_{side}' for side in ('left', 'right', 'mono')}:
            errors.append(f'output {output["channel"]}: unknown role {output["role"]!r}')
    tweeter_amps = {output['amp'] for output in outputs if output['role'].startswith('high_')}
    if tweeter_amps & {output['amp'] for output in outputs if not output['role'].startswith('high_')}:
        errors.append('amplifiers: tweeters need an amplifier of their own')
    for output in outputs:
        errors += check_output(output, zones)
    errors += check_power(recipe, amps)

    measurement = recipe['measurement']
    if measurement['sweep_dbfs'] > SWEEP_MAX_DBFS:
        errors.append('measurement: sweep level must be at or below -12.0 dBFS')
    if measurement['identify_dbfs'] > IDENTIFY_MAX_DBFS:
        errors.append('measurement: identify level must be at or below -20.0 dBFS')
    if not 0 < recipe['play_cap_minutes'] <= PLAY_CAP_MAX_MINUTES:
        errors.append('play_cap_minutes: must be above 0 and at most 240')

    if any(item['qty'] < 1 or item['unit_price_usd'] < 0 for item in recipe['bom']):
        errors.append('bom: qty must be at least 1 and no price negative')
    budget, total = recipe['budget_usd'], bom_total(recipe)
    if budget <= 0 or abs(total - budget) > BUDGET_TOLERANCE * budget:
        errors.append(f'bom: parts add up to {total:g} USD, not within 10 % of the budget of {budget:g}')
    return errors


def bom_total(recipe):
    return sum(item['qty'] * item['unit_price_usd'] for item in recipe['bom'])


def row(recipe):
    outputs = recipe['outputs']
    limiters = [output['limiter_dbfs'] for output in outputs]
    tweeters = [output['highpass_hz'] for output in outputs if output['role'].startswith('high_')]
    subs = [output['delay_ms'] for output in outputs if output['role'].startswith('sub_')]
    stack = recipe['stack']
    return [recipe['title'], f'~${recipe["budget_usd"]:,.0f}', f'${bom_total(recipe):,.0f}',
            f'{len(outputs)}/{recipe["interface"]["playback_channels"]}',
            stack['layout'] + ('' if stack['covers'] == 'all' else f' ({stack["covers"]} only)'),
            f'{min(limiters):.1f}' if min(limiters) == max(limiters) else f'{min(limiters):.1f}..{max(limiters):.1f}',
            f'{min(tweeters):g} Hz' if tweeters else '-',
            ', '.join(f'{delay:.1f}' for delay in subs) or '-',
            f'{recipe["play_cap_minutes"]:g} min']


def table(rows):
    header = ['Build', 'Budget', 'Parts', 'Outputs', 'Stack layout', 'Limiter dBFS', 'Tweeter HPF', 'Sub delay ms', 'Play cap']
    lines = [header, *rows]
    widths = [max(len(line[column]) for line in lines) for column in range(len(header))]
    lines.insert(1, ['-' * width for width in widths])
    return '\n'.join('  '.join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip() for line in lines)


def main(arguments):
    paths = [Path(name) for name in arguments] or sorted(Path(__file__).resolve().parent.glob('*.json'))
    if not paths:
        print('No build recipes found.', file=sys.stderr)
        return 1
    rows, ids, failed = [], set(), 0
    for path in paths:
        try:
            recipe = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=strict_object,
                                parse_constant=not_a_number)
            errors = check(recipe)
            if recipe['id'] in ids:
                errors.append(f'id: {recipe["id"]!r} is used twice')
            ids.add(recipe['id'])
        except Invalid as problem:
            errors = problem.args[0]
        except (OSError, ValueError, RecursionError) as problem:
            errors = [f'cannot read: {problem}']
        print(f'{"FAIL" if errors else "ok  "}  {path.name}')
        for error in errors:
            print(f'      {error}')
        if errors:
            failed += 1
        else:
            rows.append(row(recipe))
    if rows:
        print(f'\n{table(rows)}')
    print(f'\n{len(paths) - failed} of {len(paths)} recipes passed. Prices are approximate estimates.')
    print('Paper checks only: nothing was applied, played or measured.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
