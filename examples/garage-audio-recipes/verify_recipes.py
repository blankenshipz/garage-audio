#!/usr/bin/env python3
"""Verifies the five garage recipes: the repository's DSP linter and hard safety bounds.

    python3 examples/garage-audio-recipes/verify_recipes.py
    python3 examples/garage-audio-recipes/verify_recipes.py --dir ../my-garage-recipes

Standard library and garage_audio.dsp_linter only. Reads the recipe files; plays nothing and writes nothing. With
--dir it checks your adapted copy of all five recipes. The bounds are taken from the parsed configuration, never
from comments. ``camilladsp --check`` runs only if the program is installed; otherwise it is reported as skipped.

The YAML reader takes only the subset that the recipes use (block mappings and lists, one-line flow collections,
plain and double-quoted scalars, comments) and refuses everything else. A .yaml file may hold no control character,
line or paragraph separator, byte order mark or unusual space, not even in a comment: only spaces and LF line ends.

Exit status: 0 if all five recipes pass, the folder has no other .yaml or .yml file and its subfolders have no recipe
file, 1 otherwise, 2 for wrong arguments.
"""
import argparse
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

RECIPES = ('01-weekend-woodshop', '02-detailing-bay-open-door', '03-garage-home-gym',
           '04-late-night-wrenching', '05-backyard-driveway-cookout')
LIMITER_DBFS = (-12.0, -0.1)
EXACT_LIMITER_DBFS = {'04-late-night-wrenching': -6.0}
MAX_SHELF_Q = 0.7071
TWEETER_FLOOR_HZ = 800.0
MAX_DELAY_MS = 20.0
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.7
MAX_PLAY_CAP_MIN = 240
TOLERANCE_DB = 0.01
ROLES = ('full_range', 'woofer', 'tweeter', 'sub', 'ported_sub')
METADATA_KEYS = {'schema', 'schema_version', 'id', 'persona', 'title', 'play_cap_minutes', 'port_tuning_hz', 'outputs',
                 'speaker_assumptions', 'hearing_notes', 'neighbor_notes'}
NUMBER = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?')
KEY = re.compile(r'([A-Za-z_][A-Za-z0-9_]*):(?:\s+(.*))?$')


class Invalid(ValueError):
    """A recipe that cannot be read or breaks a bound."""


# ---- YAML subset ---------------------------------------------------------------------------------
def scalar(text):
    if text.startswith('"'):
        if len(text) < 2 or not text.endswith('"') or '"' in text[1:-1] or '\\' in text:
            raise Invalid(f'unsupported quoted text: {text}')
        return text[1:-1]
    if not text or text[0] in '\'&*!|>%@`{}[],?:#-' and not NUMBER.fullmatch(text):
        raise Invalid(f'unsupported YAML value: {text!r}')
    if text in ('true', 'false'):
        return text == 'true'
    if text in ('null', '~'):
        return None
    if NUMBER.fullmatch(text):
        return float(text) if any(mark in text for mark in '.eE') else int(text)
    if ': ' in text or any(mark in text for mark in '{}[],"'):
        raise Invalid(f'unsupported plain text: {text!r}')
    return text


def split_flow(body):
    """The entries of a flow collection, split at the commas outside brackets and quotes."""
    parts, depth, quoted, start = [], 0, False, 0
    for index, mark in enumerate(body):
        if mark == '"':
            quoted = not quoted
        elif not quoted:
            depth += (mark in '[{') - (mark in ']}')
            if mark == ',' and depth == 0:
                parts.append(body[start:index].strip())
                start = index + 1
    if depth or quoted:
        raise Invalid(f'unbalanced flow collection: {body}')
    parts.append(body[start:].strip())
    return [] if parts == [''] else parts


def add(table, key, value):
    if key in table:
        raise Invalid(f'key given twice: {key}')
    table[key] = value


def value_of(text):
    if text.startswith('[') and text.endswith(']'):
        return [value_of(part) for part in split_flow(text[1:-1])]
    if text.startswith('{') and text.endswith('}'):
        table = {}
        for part in split_flow(text[1:-1]):
            match = KEY.match(part)
            if not match or not match[2]:
                raise Invalid(f'unsupported flow mapping: {text}')
            add(table, match[1], value_of(match[2].strip()))
        return table
    return scalar(text)


def without_comment(line):
    quoted = False
    for index, mark in enumerate(line):
        if mark == '"':
            quoted = not quoted
        elif mark == '#' and not quoted and (index == 0 or line[index - 1] == ' '):
            return line[:index].rstrip()
    return line.rstrip()


def plain_characters(text):
    """CamillaDSP ends lines at characters that this reader does not, so what looks like a comment could be live."""
    for count, line in enumerate(text.split('\n'), 1):
        for mark in line:
            if mark != ' ' and (mark == '\ufeff' or unicodedata.category(mark) in ('Cc', 'Zl', 'Zp', 'Zs')):
                raise Invalid(f'line {count}: the character U+{ord(mark):04X} is not allowed, not even in a comment; '
                              'use only plain spaces and LF line ends')


def parse_yaml(text):
    plain_characters(text)
    lines = []
    for raw in text.split('\n'):
        line = without_comment(raw)
        if not line or line == '---' and not lines:
            continue
        lines.append((len(line) - len(line.lstrip(' ')), line.strip()))

    def block(position, indent):
        is_list = lines[position][1].startswith('- ')
        result = [] if is_list else {}
        while position < len(lines) and lines[position][0] >= indent:
            depth, content = lines[position]
            if depth != indent or content.startswith('- ') != is_list:
                raise Invalid(f'unexpected indentation at: {content}')
            if is_list:
                rest = content[2:].strip()
                if KEY.match(rest):     # "- key: value" opens a mapping two columns further in
                    lines[position] = (indent + 2, rest)
                    item, position = block(position, indent + 2)
                else:
                    item, position = value_of(rest), position + 1
                result.append(item)
                continue
            match = KEY.match(content)
            if not match:
                raise Invalid(f'unsupported line: {content}')
            position += 1
            if match[2]:
                item = value_of(match[2].strip())
            elif position < len(lines) and lines[position][0] > indent:
                item, position = block(position, lines[position][0])
            else:
                raise Invalid(f'no value for: {match[1]}')
            add(result, match[1], item)
        return result, position

    if not lines or lines[0][0]:
        raise Invalid('the file is empty or starts indented')
    result, end = block(0, 0)
    if end != len(lines) or not isinstance(result, dict):
        raise Invalid('the file is not one mapping')
    return result


# ---- bounds --------------------------------------------------------------------------------------
def need(condition, message):
    if not condition:
        raise Invalid(message)


def number(value, label):
    need(type(value) in (int, float) and math.isfinite(value), f'{label} must be a finite number')
    return float(value)


def only(table, allowed, label):
    need(isinstance(table, dict), f'{label} must be a mapping')
    extra = sorted(set(table) - set(allowed))
    need(not extra, f"{label} has fields that are not allowed: {', '.join(extra)}")


def no_positive_gain(node, label='configuration'):
    """Every gain or makeup_gain anywhere in the file, used or not."""
    if isinstance(node, dict):
        linear = node.get('scale') == 'linear'
        for key, value in node.items():
            if 'gain' in key and not (linear and key == 'gain'):
                need(number(value, f'{label}.{key}') <= 0, f'{label}.{key} is a positive gain ({value})')
            no_positive_gain(value, f'{label}.{key}')
    elif isinstance(node, list):
        for index, value in enumerate(node):
            no_positive_gain(value, f'{label}[{index}]')


def check_filter(name, spec):
    """(kind, value): ('highpass', Hz), ('limiter', dBFS), ('delay', ms) or ('other', None)."""
    label = f'filter {name}'
    only(spec, ('type', 'description', 'parameters'), label)
    kind, given = spec.get('type'), spec.get('parameters')
    need(isinstance(given, dict), f'{label} has no parameters')
    if kind == 'Gain':
        only(given, ('gain', 'scale', 'inverted', 'mute'), label)
        gain = number(given.get('gain'), f'{label}: gain')
        need(given.get('scale', 'dB') in ('dB', 'linear'), f'{label}: unknown scale')
        need(abs(gain) <= 1 if given.get('scale') == 'linear' else gain <= 0, f'{label}: gain is above 0 dB')
        return 'other', None
    if kind == 'Delay':
        only(given, ('delay', 'unit'), label)
        need(given.get('unit') == 'ms', f'{label}: the unit must be ms')
        delay = number(given.get('delay'), f'{label}: delay')
        need(0 <= delay <= MAX_DELAY_MS, f'{label}: delay {delay:g} ms is outside 0 to {MAX_DELAY_MS:g} ms')
        return 'delay', delay
    if kind == 'Limiter':
        only(given, ('clip_limit', 'soft_clip'), label)
        limit = number(given.get('clip_limit'), f'{label}: clip_limit')
        need(LIMITER_DBFS[0] <= limit <= LIMITER_DBFS[1],
             f'{label}: limiter {limit:g} dBFS is outside {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS')
        return 'limiter', limit
    shape = given.get('type')
    if kind == 'BiquadCombo':
        need(shape in ('ButterworthHighpass', 'ButterworthLowpass', 'LinkwitzRileyHighpass', 'LinkwitzRileyLowpass'),
             f'{label}: {shape} is not allowed')
        only(given, ('type', 'freq', 'order'), label)
        freq = number(given.get('freq'), f'{label}: freq')
        need(type(given.get('order')) is int and 2 <= given['order'] <= 8, f'{label}: order must be 2 to 8')
        need(not shape.startswith('LinkwitzRiley') or given['order'] % 2 == 0, f'{label}: order must be even')
        return ('highpass', freq) if shape.endswith('Highpass') else ('other', None)
    need(kind == 'Biquad', f'{label}: the filter type {kind} is not allowed')
    need(shape in ('Peaking', 'Highshelf', 'Lowshelf', 'Highpass', 'Lowpass'), f'{label}: {shape} is not allowed')
    passes = shape in ('Highpass', 'Lowpass')
    only(given, ('type', 'freq', 'q') if passes else ('type', 'freq', 'q', 'gain'), label)
    freq, q = number(given.get('freq'), f'{label}: freq'), number(given.get('q'), f'{label}: q')
    need(q > 0, f'{label}: q must be above 0')
    if passes:
        need(0.5 <= q <= MAX_SHELF_Q, f'{label}: q of a pass filter must be 0.5 to {MAX_SHELF_Q}')
        return ('highpass', freq) if shape == 'Highpass' else ('other', None)
    gain = number(given.get('gain'), f'{label}: gain')
    need(gain <= 0, f'{label}: {shape} boosts by {gain:g} dB')
    need(shape == 'Peaking' or q <= MAX_SHELF_Q, f'{label}: shelf q {q:g} is above {MAX_SHELF_Q}')
    return 'other', None


def check_mixer(name, spec):
    """The number of outputs. The sources of one output add up, so their sum is bounded, not only each one."""
    only(spec, ('description', 'channels', 'labels', 'mapping'), f'mixer {name}')
    size, mapping = spec.get('channels'), spec.get('mapping')
    only(size, ('in', 'out'), f'mixer {name}: channels')
    need(type(size.get('out')) is int and isinstance(mapping, list), f'mixer {name}: channels or mapping is missing')
    destinations = []
    for row in mapping:
        only(row, ('dest', 'sources', 'mute'), f'mixer {name}: mapping')
        label = f"mixer {name}, output {row.get('dest')}"
        destinations.append(row.get('dest'))
        need(isinstance(row.get('sources'), list), f'{label}: sources are missing')
        total = 0.0
        for source in row['sources']:
            only(source, ('channel', 'gain', 'scale', 'inverted', 'mute'), label)
            gain = number(source.get('gain', 0), f'{label}: gain')
            need(source.get('scale', 'dB') in ('dB', 'linear'), f'{label}: unknown scale')
            linear = source.get('scale') == 'linear'
            need(abs(gain) <= 1 if linear else gain <= 0, f'{label}: source gain is above 0 dB')
            total += abs(gain) if linear else 10 ** (gain / 20)
        summed = 20 * math.log10(max(total, 1e-15))    # an unused output has no sources
        need(summed <= TOLERANCE_DB, f'{label}: the summed sources reach {summed:+.2f} dB')
    need(sorted(destinations) == list(range(size['out'])), f'mixer {name}: every output needs exactly one mapping')
    return size['out']


def check_bounds(config, meta):
    """Raises Invalid for the first broken bound; returns the limiter ceilings."""
    only(meta, METADATA_KEYS, 'metadata')
    need(set(meta) == METADATA_KEYS, f"metadata is missing: {', '.join(sorted(METADATA_KEYS - set(meta)))}")
    need(meta['schema'] == 'garage-audio/garage-recipe' and meta['schema_version'] == 1, 'unknown metadata schema')
    for key in ('speaker_assumptions', 'hearing_notes', 'neighbor_notes'):
        need(isinstance(meta[key], list) and meta[key] and all(isinstance(item, str) and item.strip()
                                                              for item in meta[key]), f'{key} must not be empty')
    cap = meta['play_cap_minutes']
    need(type(cap) is int and 0 < cap <= MAX_PLAY_CAP_MIN, f'play cap must be 1 to {MAX_PLAY_CAP_MIN} minutes')

    for key, value in config.items():
        if key == 'processors':
            no_positive_gain(value, 'processors')
    only(config, ('devices', 'filters', 'mixers', 'pipeline'), 'configuration (processors are not allowed)')
    no_positive_gain(config)
    devices = config.get('devices')
    only(devices, ('samplerate', 'chunksize', 'volume_limit', 'capture', 'playback'), 'devices')
    need(number(devices.get('volume_limit'), 'devices.volume_limit') <= 0, 'devices.volume_limit must be 0 or below')
    for side in ('capture', 'playback'):
        only(devices.get(side), ('type', 'channels', 'device', 'format'), f'devices.{side}')

    filters = {name: check_filter(name, spec) for name, spec in config.get('filters', {}).items()}
    mixers = config.get('mixers', {})
    sizes = {name: check_mixer(name, spec) for name, spec in mixers.items()}
    width, labels = devices['capture'].get('channels'), None
    need(type(width) is int and width > 0, 'devices.capture.channels is missing')
    chains = {index: [] for index in range(width)}
    for step in config.get('pipeline', []):
        if step.get('type') == 'Mixer':
            only(step, ('type', 'name', 'description'), 'mixer step')
            need(step.get('name') in sizes, 'a mixer step names no mixer')
            labels = mixers[step['name']].get('labels')
            need(mixers[step['name']]['channels'].get('in') == len(chains)
                 and all(source.get('channel') in chains for row in mixers[step['name']]['mapping']
                         for source in row['sources']), 'a mixer does not fit the channels that reach it')
            # What was filtered before the mixer stays on the way, but a limiter there no longer bounds the output.
            earlier = [name for chain in chains.values() for name in chain]
            need(not any(filters[name][0] in ('limiter', 'delay', 'highpass') for name in earlier),
                 'limiters, delays and high-passes must come after the mixer')
            chains = {index: [] for index in range(sizes[step['name']])}
            continue
        only(step, ('type', 'channels', 'names', 'description'), 'pipeline step')
        need(step.get('type') == 'Filter', f"pipeline step {step.get('type')} is not allowed")
        need(isinstance(step.get('channels'), list) and isinstance(step.get('names'), list),
             'a filter step needs channels and names')
        for channel in step['channels']:
            need(channel in chains, f'a filter step uses channel {channel}, which does not exist')
            need(all(name in filters for name in step['names']), 'a filter step names no filter')
            chains[channel] += step['names']

    outputs = meta['outputs']
    need(isinstance(outputs, list) and all(isinstance(item, dict) and set(item) == {'channel', 'name', 'role'}
                                           for item in outputs), 'outputs must list channel, name and role')
    need([item['channel'] for item in outputs] == list(range(len(chains))) and len(chains)
         == devices['playback'].get('channels'), 'outputs, pipeline and playback channels do not agree')
    need(labels is None or labels == [item['name'] for item in outputs], 'output names differ from the mixer labels')
    roles = [item['role'] for item in outputs]
    need(all(role in ROLES for role in roles), f"a role must be one of {', '.join(ROLES)}")
    need('woofer' not in roles or 'tweeter' in roles, 'a bi-amped recipe needs a tweeter output')
    need((meta['port_tuning_hz'] is not None) == ('ported_sub' in roles),
         'port_tuning_hz and an output with the role ported_sub go together')

    ceilings = []
    for item in outputs:
        index, name, role = item['channel'], item['name'], item['role']
        label = f'output {index} ({name})'
        need('tweeter' not in name.casefold() or role == 'tweeter', f'{label}: the role must be tweeter')
        need('sub' not in name.casefold() or role in ('sub', 'ported_sub'),
             f'{label}: the role must be sub or ported_sub')
        found = [filters[filter_name] for filter_name in chains[index]]
        limiters = [value for kind, value in found if kind == 'limiter']
        need(len(limiters) == 1 and found[-1][0] == 'limiter', f'{label}: needs one limiter, as its last filter')
        exact = EXACT_LIMITER_DBFS.get(meta['id'])
        need(exact is None or limiters[0] == exact, f'{label}: the limiter must be exactly {exact} dBFS')
        ceilings.append(limiters[0])
        delay = sum(value for kind, value in found if kind == 'delay')
        need(delay <= MAX_DELAY_MS, f'{label}: {delay:g} ms of delay in all is above {MAX_DELAY_MS:g} ms')
        corner = max((value for kind, value in found if kind == 'highpass'), default=0.0)
        if role == 'tweeter':
            need(corner >= TWEETER_FLOOR_HZ, f'{label}: tweeter high-pass {corner:g} Hz is below {TWEETER_FLOOR_HZ:g} Hz')
        if role == 'ported_sub':
            tuning = number(meta['port_tuning_hz'], 'port_tuning_hz of a ported sub')
            need(tuning > 0, 'port_tuning_hz must be above 0')
            floor = max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * tuning)
            need(corner >= floor - 1e-9, f'{label}: subsonic high-pass {corner:g} Hz is below {floor:g} Hz')
    return ceilings


# ---- recipes -------------------------------------------------------------------------------------
def no_duplicates(pairs):
    table = {}
    for key, value in pairs:
        add(table, key, value)
    return table


def verify(folder, name):
    """One line of the summary; raises Invalid."""
    paths = folder / f'{name}.yaml', folder / f'{name}.json'
    for path in paths:
        need(path.is_file(), f'{path.name} is missing')
    config = parse_yaml(paths[0].read_bytes().decode('utf-8'))     # read_text would hide a CR
    meta = json.loads(paths[1].read_text(encoding='utf-8'), object_pairs_hook=no_duplicates)
    need(isinstance(meta, dict) and meta.get('id') == name, f'the metadata id must be {name}')
    ceilings = check_bounds(config, meta)
    channels = {role: [item['channel'] for item in meta['outputs'] if item['role'] == role] for role in ROLES}
    options = {}
    if channels['tweeter']:
        options.update(speaker_mode='biamp', tweeter_channels=channels['tweeter'])
    if channels['ported_sub']:
        options.update(ported_sub_channels=channels['ported_sub'], port_tuning_hz=meta['port_tuning_hz'])
    report = dsp_linter.lint_dsp_config(config, **options)
    need(report['verdict'] == 'pass' and not report['warnings'],
         f"linter verdict {report['verdict']}: {' '.join(report['violations'] + report['warnings'])}")
    peak = max(channel['peak_gain_db'] for channel in report['channels'])
    need(peak <= TOLERANCE_DB, f'the chain reaches {peak:+.2f} dB')
    return (f"linter pass, 0 warnings; {len(ceilings)} outputs; limiter {', '.join(f'{v:g}' for v in sorted(set(ceilings)))}"
            f" dBFS; play cap {meta['play_cap_minutes']} min")


def camilladsp_check(folder, names):
    """True unless CamillaDSP is installed and refuses a recipe."""
    program = shutil.which('camilladsp')
    if program is None:
        print('camilladsp --check: skipped (camilladsp is not installed). This is not a pass.')
        return True
    good = True
    for name in names:
        try:
            done = subprocess.run([program, '--check', str(folder / f'{name}.yaml')], capture_output=True, text=True,
                                  timeout=60)
            status, detail = done.returncode, (done.stdout + done.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as error:
            status, detail = 1, str(error)
        print(f"camilladsp --check {name}: {'pass' if status == 0 else 'FAIL'}")
        if status:
            print(detail)
            good = False
    return good


def main(argv=None):
    parser = argparse.ArgumentParser(description='Verify the five garage recipes.')
    parser.add_argument('--dir', type=Path, default=HERE, help='folder with your copy of the recipes')
    folder = parser.parse_args(argv).dir.resolve()
    passed, failed = [], 0
    for name in RECIPES:
        try:
            print(f'PASS  {name}: {verify(folder, name)}')
            passed.append(name)
        except Exception as error:  # fail closed: whatever cannot be checked is not passed
            print(f'FAIL  {name}: {error if isinstance(error, Invalid) else repr(error)}')
            failed += 1
    extra = sorted(path.name for path in folder.glob('*.y*ml') if path.name not in {f'{n}.yaml' for n in RECIPES})
    for name in extra:
        print(f'FAIL  {name}: not one of the five recipes, so it was not verified')
    nested = sorted(path.relative_to(folder).as_posix() for path in folder.rglob('*')
                    if path.parent != folder and path.stem in RECIPES and path.suffix in ('.yaml', '.yml', '.json'))
    for name in nested:
        print(f'FAIL  {name}: a recipe file in a subfolder is not verified. Keep one copy, directly in {folder.name}/ '
              '(running cp -r twice nests a second one)')
    good = camilladsp_check(folder, passed)
    print(f'Verified {len(passed)} of {len(RECIPES)} recipes.')
    return 0 if good and not failed and not extra and not nested else 1


if __name__ == '__main__':
    sys.exit(main())
