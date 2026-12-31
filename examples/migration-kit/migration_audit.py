#!/usr/bin/env python3
"""Audit a legacy DSP setup (miniDSP, WiiM, DCX2496, REW...) and convert it to cut-only CamillaDSP YAML.

Standard library and garage_audio only. It reads one JSON file and prints text: it plays nothing, opens no audio device
and no connection, writes no file and applies nothing. The same input always gives the same output.

  python3 examples/migration-kit/migration_audit.py --list
  python3 examples/migration-kit/migration_audit.py --preset minidsp-2x4hd
  python3 examples/migration-kit/migration_audit.py --preset minidsp-2x4hd --json
  python3 examples/migration-kit/migration_audit.py --preset minidsp-2x4hd --emit-yaml
  python3 examples/migration-kit/migration_audit.py --input my-legacy.json

--input takes a file with the format of sample_legacy_configs.json. You type it by hand; no vendor writes it:

  {"presets": {"my-garage": {
      "source": "free text",
      "speaker_mode": "stereo" | "2.1" | "2.2" | "biamp",
      "outputs": [{
          "name": "left",                      letters, digits and _, different for every output
          "role": "main" | "tweeter" | "woofer" | "sub",
          "input": "left" | "right" | "mono",  required, except for a sub, which is mono by default
          "filters": [{"type": "peaking" | "lowshelf" | "highshelf", "freq": Hz, "q": Q, "gain": dB}],
          "highpass_hz": Hz or null,           emitted as Linkwitz-Riley 24 dB/octave, on a sub as Butterworth
          "lowpass_hz": Hz or null,            emitted as Linkwitz-Riley 24 dB/octave
          "gain_db": dB, "delay_ms": ms,       0 if left out; a negative delay is accepted and converted
          "limiter_dbfs": dBFS or null,        null or left out: the old system had no limiter
          "enclosure": "sealed" | "ported",    optional, sub only
          "port_tuning_hz": Hz                 needed for a ported sub, and only there
      }]}}}

How a boost becomes cut-only: B is the highest gain of any filter on an output (not of the combined response). The
trim of the output and the gain of each of its filters are reduced by B. So no gain is above 0 dB, and the differences
between the filters stay the same. The response does change: the highest boost becomes 0 dB, so its bump is gone, and
cuts get deeper compared with frequencies that have no filter. "curve_error_db" says by how much at most. Measure the
room again and fit new cuts instead of trusting the converted curve.

Exit status: 0 on success; 2 for bad arguments, an unknown preset, input that cannot be read or is not valid, and a
result that the linter does not pass.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402
from garage_audio.agent_policy_engine import (  # noqa: E402
    DELAY_MS, LIMITER_DBFS, MAX_GAIN_DB, SUBSONIC_MIN_HZ, SUBSONIC_RATIO, TWEETER_HIGHPASS_MIN_HZ)
from garage_audio.audio_config import ALIGNMENT_LIMITS, CROSSOVER_LIMITS, EQ_LIMITS, SHELF_LIMITS  # noqa: E402

SAMPLES = HERE / 'sample_legacy_configs.json'
SHELF_Q_MAX = SHELF_LIMITS['q'][1]
DEFAULT_LIMITER_DBFS = -1.0
SAMPLE_RATE_HZ = 48_000
MONO_DB = -6.03                     # each half of a mono sum, so that the sum stays below 0 dB

TYPES = {'peaking': 'Peaking', 'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}
MODES, ROLES, INPUTS = ('stereo', '2.1', '2.2', 'biamp'), ('main', 'tweeter', 'woofer', 'sub'), ('left', 'right', 'mono')
SOURCES = {'left': [(0, 0.0)], 'right': [(1, 0.0)], 'mono': [(0, MONO_DB), (1, MONO_DB)]}
# What counts as a plausible input.
FREQ_HZ, Q_RANGE, GAIN_DB, ANY_DELAY_MS = (10.0, 20_000.0), (0.1, 100.0), (-60.0, 30.0), (-1000.0, 1000.0)
MAX_BYTES, MAX_PRESETS, MAX_OUTPUTS, MAX_FILTERS = 262_144, 64, 16, 32
NAME, PRESET = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,31}'), re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')


class AuditError(ValueError):
    """The input cannot be used. The message is for the user."""


# ---- reading ---------------------------------------------------------------------------------------
def number(value, limits, where):
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:      # NaN fails this too
        raise AuditError(f'{where} must be a number from {limits[0]:g} to {limits[1]:g}')
    return float(value)


def choice(value, allowed, where):
    if not isinstance(value, str) or value not in allowed:
        raise AuditError(f"{where} must be one of {', '.join(allowed)}")
    return value


def fields(value, required, optional, where):
    """Exactly these keys: a typing error must not silently drop a setting."""
    if not isinstance(value, dict):
        raise AuditError(f'{where} must be an object')
    missing, unknown = set(required) - set(value), set(value) - set(required) - set(optional)
    if missing:
        raise AuditError(f'{where}: the key {min(missing)} is missing')
    if unknown:
        raise AuditError(f'{where}: unknown key {ascii(min(unknown)[:40])}')


def items(value, limit, where, least=0):
    if not isinstance(value, list) or not least <= len(value) <= limit:
        raise AuditError(f'{where} must be a list of {least} to {limit} items')
    return value


def unique_keys(pairs):
    if len(dict(pairs)) != len(pairs):
        raise AuditError('the JSON has the same key twice in one object')
    return dict(pairs)


def no_constant(text):
    raise AuditError(f'{text} is not a usable number')


def load(path):
    """The presets of a file, by name. Their content is checked by parse_preset."""
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except (OSError, ValueError) as error:
        raise AuditError(f"cannot read the input file: {getattr(error, 'strerror', None) or error}") from None
    if len(data) > MAX_BYTES:
        raise AuditError(f'the input file is larger than {MAX_BYTES} bytes')
    try:
        value = json.loads(data.decode('utf-8-sig'), object_pairs_hook=unique_keys, parse_constant=no_constant)
    except AuditError:
        raise
    except (ValueError, RecursionError):
        raise AuditError('the input file is not valid UTF-8 JSON') from None
    fields(value, ('presets',), ('format', 'version', 'notes'), 'the input file')
    presets = value['presets']
    if not isinstance(presets, dict) or not 1 <= len(presets) <= MAX_PRESETS:
        raise AuditError(f'presets must be an object with 1 to {MAX_PRESETS} presets')
    for name in presets:
        if not PRESET.fullmatch(name):
            raise AuditError(f'{ascii(name[:40])} is not a usable preset name')
    return presets


def parse_output(value, where):
    fields(value, ('name', 'role', 'filters'),
           ('input', 'highpass_hz', 'lowpass_hz', 'gain_db', 'delay_ms', 'limiter_dbfs', 'enclosure', 'port_tuning_hz'),
           where)
    if not isinstance(value['name'], str) or not NAME.fullmatch(value['name']):
        raise AuditError(f'{where}: name must be 1 to 32 letters, digits or _, and start with a letter')
    where, role = value['name'], choice(value['role'], ROLES, f'{where}: role')
    source = value.get('input', 'mono' if role == 'sub' else None)
    if source is None:
        raise AuditError(f'{where}: the key input is missing')
    filters = []
    for place, item in enumerate(items(value['filters'], MAX_FILTERS, f'{where}: filters'), 1):
        at = f'{where}: filter {place}'
        fields(item, ('type', 'freq', 'q', 'gain'), (), at)
        filters.append({'type': choice(item['type'], TYPES, f'{at}: type'), 'freq': number(item['freq'], FREQ_HZ, f'{at}: freq'),
                        'q': number(item['q'], Q_RANGE, f'{at}: q'), 'gain': number(item['gain'], GAIN_DB, f'{at}: gain')})

    def optional(key, limits):
        return None if value.get(key) is None else number(value[key], limits, f'{where}: {key}')
    enclosure = value.get('enclosure')
    if enclosure is not None:
        choice(enclosure, ('sealed', 'ported'), f'{where}: enclosure')
    tuning = optional('port_tuning_hz', dsp_linter.PORT_TUNING_HZ)
    if role != 'sub' and (enclosure or tuning):
        raise AuditError(f'{where}: enclosure and port_tuning_hz are for a sub')
    if (enclosure == 'ported') != (tuning is not None):
        raise AuditError(f'{where}: a ported sub needs port_tuning_hz, and only a ported one has it')
    return {'name': where, 'role': role, 'input': choice(source, INPUTS, f'{where}: input'), 'filters': filters,
            'highpass_hz': optional('highpass_hz', FREQ_HZ), 'lowpass_hz': optional('lowpass_hz', FREQ_HZ),
            'gain_db': number(value.get('gain_db', 0.0), GAIN_DB, f'{where}: gain_db'),
            'delay_ms': number(value.get('delay_ms', 0.0), ANY_DELAY_MS, f'{where}: delay_ms'),
            'limiter_dbfs': optional('limiter_dbfs', GAIN_DB), 'enclosure': enclosure, 'port_tuning_hz': tuning}


def parse_preset(name, value):
    fields(value, ('source', 'speaker_mode', 'outputs'), (), name)
    if not isinstance(value['source'], str) or len(value['source']) > 200 or not value['source'].isprintable():
        raise AuditError(f'{name}: source must be one line of text, at most 200 characters')
    mode = choice(value['speaker_mode'], MODES, f'{name}: speaker_mode')
    outputs = [parse_output(item, f'{name}: output {place}')
               for place, item in enumerate(items(value['outputs'], MAX_OUTPUTS, f'{name}: outputs', 1), 1)]
    if len({output['name'] for output in outputs}) != len(outputs):
        raise AuditError(f'{name}: two outputs have the same name')
    roles = [output['role'] for output in outputs]
    if mode == 'biamp':
        if 'tweeter' not in roles or 'woofer' not in roles or 'main' in roles:
            raise AuditError(f'{name}: biamp needs the roles tweeter and woofer instead of main')
    elif 'tweeter' in roles or 'woofer' in roles or 'main' not in roles:
        raise AuditError(f'{name}: {mode} needs the role main; tweeter and woofer are for biamp')
    subs = {'stereo': 0, '2.1': 1, '2.2': 2}.get(mode)
    if subs is not None and roles.count('sub') != subs:
        raise AuditError(f'{name}: {mode} needs {subs} outputs with the role sub')
    return {'source': value['source'], 'speaker_mode': mode, 'outputs': outputs}


# ---- the safety conversion -------------------------------------------------------------------------
def tidy(value):
    return round(value, 4) + 0.0                # + 0.0 turns -0.0 into 0.0


def eq_curve(filters, points):
    """The gain in dB of the filters alone, calculated by the linter's own transfer functions."""
    chain = {f'eq_{place}': biquad(item) for place, item in enumerate(filters, 1)}
    config = {'devices': devices(1, 1), 'filters': chain, 'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(chain)}]}
    report = dsp_linter.analyze_chain_response(config, sample_rate_hz=SAMPLE_RATE_HZ, frequencies_hz=points)
    return report['channels'][0]['magnitude_db']


def curve_error(before, after):
    """The largest deviation of the converted curve from "the old curve, B dB lower", as (dB, Hz)."""
    if before == after:
        return 0.0, None
    points = sorted({round(20 * 1000 ** (step / 240), 2) for step in range(241)} | {item['freq'] for item in before})
    errors = [new - old for old, new in zip(eq_curve(before, points), eq_curve(after, points))]
    place = max(range(len(points)), key=lambda index: abs(errors[index]))
    return round(errors[place], 2) + 0.0, points[place]


def convert(outputs):
    """(safe outputs, findings, notes). A finding is a change; a note is something to look at yourself."""
    findings, notes = [], []

    def found(code, output, item, before, after, message):
        findings.append({'code': code, 'output': output['name'], 'item': item, 'before': before, 'after': after,
                         'message': message})
    # Everybody waits for the output that should play earliest. So the relative alignment stays the same.
    shift = max(0.0, -min(output['delay_ms'] for output in outputs))
    result = []
    for output in outputs:
        name, role = output['name'], output['role']
        boost = max([0.0] + [item['gain'] for item in output['filters']])
        filters = []
        for item in output['filters']:
            label, new = f"{item['type']} {item['freq']:g} Hz", {**item, 'gain': tidy(item['gain'] - boost)}
            if item['gain'] > MAX_GAIN_DB:
                found('POSITIVE_PEQ_BOOST_CONVERTED', output, label, item['gain'], new['gain'],
                      f'EQ is cut-only: this output is trimmed by {boost:g} dB and all its filters are {boost:g} dB lower')
            if item['type'] != 'peaking' and item['q'] > SHELF_Q_MAX:
                new['q'] = SHELF_Q_MAX
                found('SHELF_Q_CLAMPED', output, label, item['q'], SHELF_Q_MAX,
                      'a shelf with a higher Q overshoots, which is a boost next to its corner')
            low, high = SHELF_LIMITS['q'] if item['type'] != 'peaking' else EQ_LIMITS['q']
            if new['gain'] < EQ_LIMITS['gain'][0] or not low <= new['q'] <= high:
                notes.append(f'{name}: {label} is outside what the Docker stack accepts '
                             f'(gain from {EQ_LIMITS["gain"][0]} dB, Q {low:g} to {high:g}).')
            filters.append(new)
        if len(filters) > EQ_LIMITS['max_filters']:
            notes.append(f"{name}: {len(filters)} filters; the Docker stack accepts {EQ_LIMITS['max_filters']} per speaker.")
        gain = output['gain_db']
        if gain > MAX_GAIN_DB:
            found('POSITIVE_OUTPUT_GAIN_CLAMPED', output, 'gain', gain, 0.0, 'a trim can only lower the level')
        trim = tidy(min(gain, MAX_GAIN_DB) - boost)
        if trim < ALIGNMENT_LIMITS['trim_db'][0]:
            notes.append(f"{name}: a trim of {trim:g} dB is below the {ALIGNMENT_LIMITS['trim_db'][0]} dB of the Docker stack.")
        error, at = curve_error(output['filters'], filters)
        if boost:
            notes.append(f'{name}: the tone changes. The EQ differs from the old curve by up to {error:g} dB, at {at:g} Hz. '
                         'Measure again and fit new cuts.')

        delay = tidy(output['delay_ms'] + shift)
        if output['delay_ms'] < 0:
            code = 'NEGATIVE_SUB_DELAY_REVERSED_TO_NON_NEGATIVE' if role == 'sub' else 'NEGATIVE_DELAY_REVERSED_TO_NON_NEGATIVE'
            found(code, output, 'delay', output['delay_ms'], delay,
                  f'nothing can play early: every output waits {shift:g} ms longer, so the alignment stays')
        if delay > DELAY_MS[1]:
            found('DELAY_CLAMPED_TO_20MS', output, 'delay', delay, DELAY_MS[1],
                  'longer than allowed; the alignment is lost, so measure it again')
            delay = DELAY_MS[1]

        highpass, lowpass = output['highpass_hz'], output['lowpass_hz']
        if role == 'tweeter' and (highpass is None or highpass < TWEETER_HIGHPASS_MIN_HZ):
            found('TWEETER_HPF_RAISED_TO_800HZ', output, 'high-pass', highpass, TWEETER_HIGHPASS_MIN_HZ,
                  'the lowest corner allowed; many tweeters need far more, see the data sheet')
            highpass = TWEETER_HIGHPASS_MIN_HZ
        if role == 'sub' and output['enclosure'] == 'ported':
            floor = math.ceil(max(SUBSONIC_MIN_HZ, SUBSONIC_RATIO * output['port_tuning_hz']) * 100 - 1e-6) / 100
            if highpass is None or highpass < floor:
                found('SUBSONIC_HPF_RAISED', output, 'high-pass', highpass, floor,
                      f'a ported sub needs at least max({SUBSONIC_MIN_HZ:g} Hz, {SUBSONIC_RATIO:g} x port tuning)')
                highpass = floor
        elif role == 'sub' and output['enclosure'] is None:
            notes.append(f'{name}: the enclosure is not stated, so subsonic protection was not checked.')
        if highpass is not None and lowpass is not None and highpass >= lowpass:
            raise AuditError(f'{name}: the high-pass ({highpass:g} Hz) is not below the low-pass ({lowpass:g} Hz)')
        for way, corner, key in (('main', highpass, 'mains_highpass_hz'), ('sub', lowpass, 'sub_lowpass_hz')):
            low, high = CROSSOVER_LIMITS[key]
            if role == way and corner is not None and not low <= corner <= high:
                notes.append(f'{name}: a crossover at {corner:g} Hz is outside the {low} to {high} Hz of the Docker stack.')

        limiter = output['limiter_dbfs']
        if limiter is None:
            limiter = DEFAULT_LIMITER_DBFS
            found('MISSING_LIMITER_ADDED', output, 'limiter', None, limiter, 'mandatory last step on every output')
        elif not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
            limiter = min(max(limiter, LIMITER_DBFS[0]), LIMITER_DBFS[1])
            found('LIMITER_CLAMPED', output, 'limiter', output['limiter_dbfs'], limiter,
                  f'allowed are {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS')
        result.append({**output, 'filters': filters, 'gain_db': trim, 'delay_ms': delay, 'highpass_hz': highpass,
                       'lowpass_hz': lowpass, 'limiter_dbfs': limiter, 'headroom_db': tidy(boost),
                       'curve_error_db': error, 'curve_error_hz': at})
    changes = {tidy(new['gain_db'] - old['gain_db']) for old, new in zip(outputs, result)}
    if len(changes) > 1:
        notes.append('The outputs were not all trimmed by the same amount, so the balance between them changed. Match the levels again.')
    corners = [output['highpass_hz'] for output in result if output['role'] == 'tweeter']
    for output in result:
        if output['role'] == 'woofer' and output['lowpass_hz'] is None:
            notes.append(f"{output['name']}: no low-pass, so the woofer also plays the range of the tweeter.")
        elif output['role'] == 'woofer' and output['lowpass_hz'] < min(corners):
            notes.append(f"{output['name']}: the low-pass at {output['lowpass_hz']:g} Hz leaves a gap up to the tweeter at "
                         f'{min(corners):g} Hz. Choose a crossover that suits both drivers.')
    return result, findings, notes


# ---- CamillaDSP ------------------------------------------------------------------------------------
def devices(inputs, outputs):
    def device(channels):
        return {'type': 'Alsa', 'channels': channels, 'device': 'hw:CARD=Device', 'format': 'S32_LE'}
    return {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'capture': device(inputs), 'playback': device(outputs)}


def biquad(item):
    return {'type': 'Biquad', 'parameters': {**item, 'type': TYPES[item['type']]}}


def combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def build(outputs):
    """The CamillaDSP configuration of safe outputs. The limiter is the last filter of every output."""
    filters, steps, mapping = {}, [], []
    for index, output in enumerate(outputs):
        name, chain = output['name'], {}
        if output['highpass_hz'] is not None:
            # A Butterworth corner is -3 dB. That is the usual choice for a protection filter below the crossover.
            family = 'Butterworth' if output['role'] == 'sub' else 'LinkwitzRiley'
            chain[f'{name}_highpass'] = combo(family + 'Highpass', output['highpass_hz'])
        if output['lowpass_hz'] is not None:
            chain[f'{name}_lowpass'] = combo('LinkwitzRileyLowpass', output['lowpass_hz'])
        for place, item in enumerate(output['filters'], 1):
            chain[f'{name}_eq_{place}'] = biquad(item)
        if output['gain_db']:
            chain[f'{name}_trim'] = {'type': 'Gain', 'parameters': {'gain': output['gain_db'], 'inverted': False}}
        if output['delay_ms']:
            chain[f'{name}_delay'] = {'type': 'Delay', 'parameters': {'delay': output['delay_ms'], 'unit': 'ms'}}
        chain[f'{name}_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': output['limiter_dbfs'], 'soft_clip': True}}
        filters.update(chain)
        steps.append({'type': 'Filter', 'channels': [index], 'names': list(chain)})
        mapping.append({'dest': index, 'sources': [{'channel': channel, 'gain': gain}
                                                   for channel, gain in SOURCES[output['input']]]})
    return {'devices': devices(2, len(outputs)), 'filters': filters,
            'mixers': {'route': {'channels': {'in': 2, 'out': len(outputs)},
                                 'labels': [output['name'] for output in outputs], 'mapping': mapping}},
            'pipeline': [{'type': 'Mixer', 'name': 'route'}] + steps}


def lint(config, preset, outputs):
    options = {'speaker_mode': preset['speaker_mode']}
    tweeters = [index for index, output in enumerate(outputs) if output['role'] == 'tweeter']
    ported = [index for index, output in enumerate(outputs) if output['port_tuning_hz'] is not None]
    if tweeters:
        options['tweeter_channels'] = tweeters
    if ported:                                  # the linter knows one tuning
        options.update(ported_sub_channels=ported, port_tuning_hz=min(outputs[index]['port_tuning_hz'] for index in ported))
    report = dsp_linter.lint_dsp_config(config, sample_rate_hz=SAMPLE_RATE_HZ, max_gain_db=MAX_GAIN_DB, **options)
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


# ---- YAML: only what build() needs, in the style of migrate_peq.py -----------------------------------
WORD = re.compile(r'[A-Za-z]\w*', re.ASCII)
RESERVED = {'y', 'n', 'yes', 'no', 'on', 'off', 'true', 'false', 'null'}


def scalar_text(value):
    plain = isinstance(value, str) and WORD.fullmatch(value) and value.lower() not in RESERVED
    return value if plain else json.dumps(value)


def to_yaml(value, indent=0):
    pad = ' ' * indent
    if isinstance(value, list):
        for item in value:
            first, *rest = to_yaml(item, indent + 2)
            yield f'{pad}- {first[indent + 2:]}'
            yield from rest
        return
    for key, item in value.items():
        if isinstance(item, dict) or isinstance(item, list) and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            yield from to_yaml(item, indent + 2)
        elif isinstance(item, list):
            yield f"{pad}{key}: [{', '.join(map(scalar_text, item))}]"
        else:
            yield f'{pad}{key}: {scalar_text(item)}'


# ---- reports ---------------------------------------------------------------------------------------
def audit(name, value):
    preset = parse_preset(name, value)
    outputs, findings, notes = convert(preset['outputs'])
    config = build(outputs)
    return {'schema_version': 1, 'kind': 'legacy_dsp_migration_audit', 'preset': name, 'source': preset['source'],
            'speaker_mode': preset['speaker_mode'], 'applied': False, 'live_sound_changed': False,
            'findings': findings, 'notes': notes, 'outputs': outputs, 'lint': lint(config, preset, outputs),
            'camilladsp': config}


def yaml_text(report):
    head = [f"# Converted from the preset {report['preset']} by migration_audit.py. Not applied to anything.",
            '# Replace hw:CARD=Device and the sample format with those of your DAC, and check the output order.',
            '# Nothing here stops the music after 4 hours; that is a limit of the Docker stack.']
    head += [f'# NOTE {note}' for note in report['notes']]
    return '\n'.join(head + list(to_yaml(report['camilladsp']))) + '\n'


def show(value):
    return 'none' if value is None else f'{value:g}'


def text(report):
    lines = [f"Preset: {report['preset']} ({report['source']})", f"Speaker mode: {report['speaker_mode']}", '',
             f"Findings: {len(report['findings'])}"]
    for item in report['findings']:
        lines += [f"  [{item['code']}] {item['output']}: {item['item']}: {show(item['before'])} -> {show(item['after'])}",
                  f"      {item['message']}"]
    lines += ['', 'Converted outputs:']
    for output in report['outputs']:
        gains = ', '.join(f"{item['gain']:g}" for item in output['filters']) or 'none'
        lines += [f"  {output['name']} ({output['role']}): trim {output['gain_db']:g} dB, delay {output['delay_ms']:g} ms, "
                  f"high-pass {show(output['highpass_hz'])}, low-pass {show(output['lowpass_hz'])}, "
                  f"limiter {output['limiter_dbfs']:g} dBFS", f'      EQ gains in dB: {gains}']
    if report['notes']:
        lines += ['', 'Check yourself:'] + [f'  - {note}' for note in report['notes']]
    result = report['lint']
    lines += ['', f"dsp_linter: {result['verdict'].upper()}, {len(result['violations'])} violations, "
                  f"{len(result['warnings'])} warnings"]
    lines += [f'  {item}' for item in result['violations'] + result['warnings']]
    return '\n'.join(lines + ['Nothing was applied and no sound was played.']) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description='Audit a legacy DSP setup and convert it to cut-only CamillaDSP YAML. '
                                                 'Read-only: plays, writes and applies nothing.')
    parser.add_argument('--input', metavar='JSON_FILE', help='your own file instead of the samples')
    parser.add_argument('--preset', metavar='NAME', help='one preset; needed without --input')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--list', action='store_true', help='list the presets')
    mode.add_argument('--json', action='store_true', help='print the report as JSON')
    mode.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML')
    args = parser.parse_args(argv)              # exits with 2 on an error
    if not (args.list or args.preset is not None or args.input is not None):
        parser.error('give --list, --preset NAME or --input JSON_FILE')
    try:
        presets = load(SAMPLES if args.input is None else args.input)
        if args.preset is not None:
            if args.preset not in presets:
                raise AuditError(f"unknown preset {ascii(args.preset[:64])}; there are {', '.join(presets)}")
            presets = {args.preset: presets[args.preset]}
        if args.list:
            parsed = {name: parse_preset(name, value) for name, value in presets.items()}
            width = max(map(len, parsed))
            print('\n'.join(f"{name:<{width}}  {value['speaker_mode']:<6}  {value['source']}" for name, value in parsed.items()))
            return 0
        if args.emit_yaml and len(presets) != 1:
            raise AuditError(f"--emit-yaml needs one preset; add --preset with one of {', '.join(presets)}")
        reports = [audit(name, value) for name, value in presets.items()]
    except AuditError as error:
        print(f'migration_audit: error: {error}', file=sys.stderr)
        return 2
    unsafe = [report['preset'] for report in reports if report['lint']['verdict'] != 'pass']
    if args.json:
        print(json.dumps(reports[0] if len(reports) == 1 else {'schema_version': 1, 'reports': reports}, indent=2))
    elif not args.emit_yaml:
        print('\n'.join(map(text, reports)), end='')
    elif not unsafe:
        print(yaml_text(reports[0]), end='')
    if unsafe:
        print(f"migration_audit: error: the linter does not pass {', '.join(unsafe)}; do not use the result", file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
