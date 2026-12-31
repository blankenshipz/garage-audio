#!/usr/bin/env python3
"""Turn a REW or AutoEQ text export, or transcribed miniDSP settings, into cut-only CamillaDSP 4.1 YAML.

Standard library and garage_audio.dsp_linter only. It reads files and prints text: it plays nothing, opens no audio
device, writes no file and applies nothing. Every change to the tuning is reported.

  python3 examples/migration-kit/migrate_peq.py                                 # audit the three samples
  python3 examples/migration-kit/migrate_peq.py --verify                        # short check of the samples
  python3 examples/migration-kit/migrate_peq.py --input my-export.txt           # audit your own file
  python3 examples/migration-kit/migrate_peq.py --input my-export.txt --emit-dsp > my-camilladsp.yml

Exit status: 0 on success, 1 if a file cannot be read or migrated safely, 2 on a usage error.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

SAMPLES = ('rew_garage_21.txt', 'minidsp_2x4hd_export.json', 'autoeq_bookshelf.txt')
FORMATS = ('rew', 'minidsp', 'autoeq')
JSON_FORMAT = 'garage-audio-migration-kit-minidsp'

# Safety limits; see docs/guides/safety-invariants.md. All ends are included.
SHELF_Q_MAX = 0.7071
TRIM_DB, DELAY_MS, LIMITER_DBFS = (-24.0, 0.0), (0.0, 20.0), (-12.0, -0.1)
DEFAULT_LIMITER_DBFS = -1.0
SUBSONIC_MIN_HZ, SUBSONIC_SHARE, SUBSONIC_SLOPE = 18.0, 0.7, 24
# What the Garage Audio worker accepts per speaker. A tuning beyond this is kept, with a note.
WORKER_CUT_DB, WORKER_PEAK_Q, WORKER_SHELF_Q, WORKER_PEAKS = -12.0, (0.5, 10.0), 0.4, 6
# What counts as a plausible input.
FREQ_HZ, Q_RANGE, GAIN_DB, ANY_DELAY_MS = (10.0, 20_000.0), (0.01, 100.0), (-100.0, 100.0), (-1000.0, 1000.0)
MAX_BYTES, MAX_FILTERS = 262_144, 64
SAMPLE_RATE_HZ = 48_000
MONO_DB = -6.03                     # each half of the mono sum for the sub, so that the sum stays below 0 dB

SHELVES = ('Lowshelf', 'Highshelf')
TEXT_TYPES = {'PK': 'Peaking', 'LS': 'Lowshelf', 'LSC': 'Lowshelf', 'HS': 'Highshelf', 'HSC': 'Highshelf'}
MINIDSP_TYPES = {'PEAK': 'Peaking', 'LOW_SHELF': 'Lowshelf', 'HIGH_SHELF': 'Highshelf'}
SLOPES = {'LR': (12, 24, 48), 'BW': (6, 12, 18, 24, 30, 36, 42, 48)}
FAMILY = {'LR': 'LinkwitzRiley', 'BW': 'Butterworth'}


class MigrationError(ValueError):
    """The file cannot be migrated. The message is for the user."""


def number(value, limits, name, unit=''):
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:      # NaN fails this too
        raise MigrationError(f'{name} must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value)


def read_text(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except (OSError, ValueError) as error:
        raise MigrationError(f"cannot read the file: {getattr(error, 'strerror', None) or error}") from None
    if len(data) > MAX_BYTES:
        raise MigrationError(f'the file is larger than {MAX_BYTES} bytes')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise MigrationError('the file is not UTF-8 text') from None
    if not text.strip():
        raise MigrationError('the file is empty')
    return text


# ---- parsers: each returns a list of outputs, with the values as they are in the source ----------
def new_output(role, bands, off=0, **values):
    return {'role': role, 'bands': bands, 'off': off, 'gain': 0.0, 'gain_name': 'output gain', 'delay': 0.0,
            'invert': False, 'high_pass': None, 'low_pass': None, 'enclosure': None, 'tuning': None,
            'limiter': None, **values}


NUM = r'([+-]?\d{1,6}(?:\.\d{1,6})?)'                # no exponent, no comma, no NaN
SLOT = re.compile(r'Filter\s+(\d{1,4})\s*:\s*(ON|OFF)\s+(\S.*)', re.ASCII)
BODY = re.compile(rf'([A-Z]+)\s+Fc\s+{NUM}\s*Hz\s+Gain\s+{NUM}\s*dB(?:\s+Q\s+{NUM})?', re.ASCII)
PREAMP = re.compile(rf'Preamp\s*:\s*{NUM}\s*dB', re.ASCII | re.IGNORECASE)
EQUALISER = re.compile(r'Equali[sz]er\s*:\s*(.*)', re.IGNORECASE)
FREE_TEXT = re.compile(r'(?:Notes|Dated)\s*:|#|Filter Settings file$', re.IGNORECASE)
# Skipping one of these lines would silently drop a filter or change what the filters mean.
SUSPECT = re.compile(r'Filter\b|.*\bFc\b|(?:ON|OFF)\s|biquad|[ab][0-2]\s*=|'
                     r'(?:Preamp|Channel|Copy|Delay|Include|GraphicEQ|Convolution)\s*:', re.IGNORECASE)


def parse_text(text, kind):
    """REW "Generic" filter settings, or the parametric text of AutoEQ. Both channels get the same filters."""
    bands, off, seen, preamp = [], 0, set(), None
    for line_number, line in enumerate(text.splitlines(), 1):
        line, where = line.strip(), f'line {line_number}'
        if match := PREAMP.fullmatch(line):
            if kind == 'rew':
                raise MigrationError(f'{where}: a REW export has no Preamp line; use --format autoeq')
            if preamp is not None:
                raise MigrationError(f'{where}: a second Preamp line')
            preamp = number(float(match[1]), GAIN_DB, f'{where}: Preamp', ' dB')
            continue
        if match := EQUALISER.fullmatch(line):
            if match[1].strip().lower() != 'generic':
                raise MigrationError(f'{where}: choose the equaliser "Generic" in REW and export again')
            continue
        slot = SLOT.fullmatch(line)
        if not slot:
            if SUSPECT.match(line) and not FREE_TEXT.match(line):
                raise MigrationError(f'{where}: looks like a filter or a command, but cannot be read')
            continue
        index, state, body = int(slot[1]), slot[2], slot[3]
        if index in seen:
            raise MigrationError(f'{where}: filter {index} is there twice; migrate one export at a time')
        seen.add(index)
        if state == 'OFF' or body == 'None':
            off += body != 'None'
            continue
        match = BODY.fullmatch(body)
        if not match or match[1] not in TEXT_TYPES:
            raise MigrationError(f"{where}: unsupported or malformed filter; supported are {', '.join(TEXT_TYPES)}")
        code, freq, gain, q = match.groups()
        if q is None and code == 'PK':
            raise MigrationError(f'{where}: a PK filter needs a Q')
        bands.append({'type': TEXT_TYPES[code],
                      'freq': number(float(freq), FREQ_HZ, f'{where}: Fc', ' Hz'),
                      'q': SHELF_Q_MAX if q is None else number(float(q), Q_RANGE, f'{where}: Q'),
                      'gain': number(float(gain), GAIN_DB, f'{where}: Gain', ' dB')})
    if not seen:
        raise MigrationError('no "Filter N: ON ..." line found; this is not a REW or AutoEQ filter export')
    if not bands:
        raise MigrationError('no filter is switched on')
    if len(bands) > MAX_FILTERS:
        raise MigrationError(f'more than {MAX_FILTERS} filters')
    # One output entry stands for both channels: they get the same filters.
    return [new_output('both', bands, off, gain=preamp or 0.0, gain_name='preamp')]


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise MigrationError('the JSON has the same key twice in one object')
    return result


def no_constant(text):
    raise MigrationError(f'{text} is not a usable number')


def fields(value, required, where, optional=()):
    """Exactly these keys: a typing error must not silently drop a setting."""
    if not isinstance(value, dict):
        raise MigrationError(f'{where} must be an object')
    if missing := set(required) - set(value):
        raise MigrationError(f'{where}: the key {min(missing)} is missing')
    if unknown := set(value) - set(required) - set(optional):
        raise MigrationError(f'{where}: unknown key {ascii(min(unknown)[:40])}')
    return value


def choice(value, allowed, name):
    if type(value) not in (str, int) or value not in tuple(allowed):
        raise MigrationError(f"{name} must be one of {', '.join(map(str, allowed))}")
    return value


def flag(value, name):
    if type(value) is not bool:
        raise MigrationError(f'{name} must be true or false')
    return value


def crossover(value, where):
    if value is None:
        return None
    fields(value, ('type', 'slope_db_per_oct', 'freq_hz'), where)
    family = choice(value['type'], SLOPES, f'{where}: type')
    return {'family': family,
            'slope': choice(value['slope_db_per_oct'], SLOPES[family], f'{where}: slope_db_per_oct'),
            'freq': number(value['freq_hz'], FREQ_HZ, f'{where}: freq_hz', ' Hz')}


def parse_minidsp(text):
    """The hand transcription described in the README of this kit; miniDSP software does not write it."""
    try:
        data = json.loads(text, object_pairs_hook=unique_keys, parse_constant=no_constant)
    except MigrationError:
        raise
    except (ValueError, RecursionError) as error:
        place = f' (line {error.lineno})' if isinstance(error, json.JSONDecodeError) else ''
        raise MigrationError(f'the file is not valid JSON{place}') from None
    fields(data, ('format', 'version', 'outputs'), 'the file', ('device', 'notes'))
    choice(data['format'], (JSON_FORMAT,), 'format')
    choice(data['version'], (1,), 'version')
    if not isinstance(data['outputs'], list):
        raise MigrationError('outputs must be a list')
    result = {}
    for item in data['outputs']:
        fields(item, ('role', 'gain_db', 'delay_ms', 'high_pass', 'low_pass', 'peq'), 'an output',
               ('invert', 'limiter_dbfs', 'enclosure', 'port_tuning_hz'))
        role = choice(item['role'], ('left', 'right', 'sub'), 'role')
        if role in result:
            raise MigrationError(f'the role {role} is there twice')
        enclosure, tuning, level = item.get('enclosure'), item.get('port_tuning_hz'), item.get('limiter_dbfs')
        if enclosure is not None:
            choice(enclosure, ('sealed', 'ported'), f'{role}: enclosure')
        if role != 'sub' and (enclosure is not None or tuning is not None):
            raise MigrationError(f'{role}: enclosure and port_tuning_hz are for the sub')
        if (enclosure == 'ported') != (tuning is not None):
            raise MigrationError(f'{role}: a ported enclosure needs port_tuning_hz, and only a ported one has it')
        if tuning is not None:
            tuning = number(tuning, dsp_linter.PORT_TUNING_HZ, f'{role}: port_tuning_hz', ' Hz')
        high = crossover(item['high_pass'], f'{role}: high_pass')
        low = crossover(item['low_pass'], f'{role}: low_pass')
        if (role == 'sub') != (low is not None):
            raise MigrationError('sub: low_pass is needed' if role == 'sub' else
                                 f'{role}: low_pass must be null; bi-amp layouts are not supported here')
        if not isinstance(item['peq'], list) or len(item['peq']) > MAX_FILTERS:
            raise MigrationError(f'{role}: peq must be a list of at most {MAX_FILTERS} filters')
        bands, off = [], 0
        for place, band in enumerate(item['peq'], 1):
            where = f'{role}: PEQ {place}'
            fields(band, ('type', 'freq_hz', 'gain_db', 'q'), where, ('bypass',))
            parsed = {'type': MINIDSP_TYPES[choice(band['type'], MINIDSP_TYPES, f'{where}: type')],
                      'freq': number(band['freq_hz'], FREQ_HZ, f'{where}: freq_hz', ' Hz'),
                      'q': number(band['q'], Q_RANGE, f'{where}: q'),
                      'gain': number(band['gain_db'], GAIN_DB, f'{where}: gain_db', ' dB')}
            if flag(band.get('bypass', False), f'{where}: bypass'):
                off += 1
            else:
                bands.append(parsed)
        result[role] = new_output(
            role, bands, off, high_pass=high, low_pass=low, enclosure=enclosure, tuning=tuning,
            gain=number(item['gain_db'], GAIN_DB, f'{role}: gain_db', ' dB'),
            delay=number(item['delay_ms'], ANY_DELAY_MS, f'{role}: delay_ms', ' ms'),
            invert=flag(item.get('invert', False), f'{role}: invert'),
            limiter=None if level is None else number(level, GAIN_DB, f'{role}: limiter_dbfs', ' dBFS'))
    if not {'left', 'right'} <= set(result):
        raise MigrationError('outputs must have the roles left and right, and optionally sub')
    return [result[role] for role in ('left', 'right', 'sub') if role in result]


def detect(text):
    if text.lstrip().startswith(('{', '[')):
        return 'minidsp'
    return 'autoeq' if re.search(r'^\s*Preamp\s*:', text, re.MULTILINE | re.IGNORECASE) else 'rew'


# ---- the safety conversion -----------------------------------------------------------------------
class Audit(list):
    def add(self, action, output, item, reason, before=None, after=None):
        self.append({'action': action, 'output': output, 'item': item, 'from': before, 'to': after, 'reason': reason})


def clamp(value, limits):
    return min(max(value, limits[0]), limits[1])


def safe_bands(output, audit):
    role, kept = output['role'], []
    for band in output['bands']:
        name = f"{band['type']} {band['freq']:g} Hz"
        if band['gain'] > 0:
            audit.add('DROPPED', role, name, 'a boost costs headroom, amplifier power and cone travel; EQ is cut-only',
                      f"{band['gain']:+g} dB", 'no filter')
            continue
        if band['gain'] == 0:
            audit.add('SKIPPED', role, name, 'a gain of 0 dB does nothing')
            continue
        if band['type'] in SHELVES and band['q'] > SHELF_Q_MAX:
            audit.add('CLAMPED', role, name, 'a steeper shelf overshoots, which is a boost next to its corner',
                      f"Q {band['q']:g}", f'Q {SHELF_Q_MAX}')
            band = {**band, 'q': SHELF_Q_MAX}
        audit.add('KEPT', role, name, 'cut', None, f"{band['gain']:g} dB, Q {band['q']:g}")
        kept.append(band)
        q_limits = (WORKER_SHELF_Q, SHELF_Q_MAX) if band['type'] in SHELVES else WORKER_PEAK_Q
        if band['gain'] < WORKER_CUT_DB or not q_limits[0] <= band['q'] <= q_limits[1]:
            audit.add('NOTE', role, name, 'outside what the Garage Audio worker accepts (cuts to -12 dB, peak Q 0.5 '
                      'to 10, shelf Q 0.4 to 0.7071)')
    kinds = [band['type'] for band in kept]
    if kinds.count('Peaking') > WORKER_PEAKS or any(kinds.count(kind) > 1 for kind in SHELVES) \
            or role == 'sub' and 'Highshelf' in kinds:
        audit.add('NOTE', role, 'EQ', 'the Garage Audio worker takes 6 peaking cuts and one shelf of each kind per '
                  'speaker, and no high shelf on a sub')
    if not kept:
        audit.add('NOTE', role, 'EQ', 'no cut is left; only trims, crossover and protection remain')
    return kept


def safe_subsonic(output, audit):
    """A ported sub is unloaded below its tuning, so it needs a high-pass there."""
    high, low = output['high_pass'], output['low_pass']
    if output['role'] != 'sub':
        return high
    if output['enclosure'] != 'ported':
        if output['enclosure'] is None:
            audit.add('NOTE', 'sub', 'enclosure', 'not stated, so subsonic protection was not checked; a ported sub '
                      'needs enclosure and port_tuning_hz')
        return high
    corner = max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * output['tuning'])
    corner = math.ceil(corner * 100 - 1e-6) / 100
    if corner >= low['freq']:
        raise MigrationError(f"sub: the subsonic high-pass ({corner:g} Hz) would be at or above the low-pass "
                             f"({low['freq']:g} Hz); check port_tuning_hz")
    if high and high['freq'] >= corner and high['slope'] >= SUBSONIC_SLOPE:
        return high
    after = {'family': 'BW', 'slope': SUBSONIC_SLOPE, 'freq': max(corner, high['freq'] if high else 0.0)}
    audit.add('RAISED' if high else 'ADDED', 'sub', 'subsonic high-pass',
              f"port tuned to {output['tuning']:g} Hz: at least max(18, 0.7 x Fb) = {corner:g} Hz, 24 dB/oct",
              describe(high) if high else 'none', describe(after))
    return after


def describe(filter_):
    return f"{filter_['family']}{filter_['slope']} {filter_['freq']:g} Hz"


def make_safe(output, audit):
    role, name = output['role'], output['gain_name']
    bands = safe_bands(output, audit)
    gain = clamp(output['gain'], TRIM_DB)
    if gain != output['gain']:
        reason = 'gain above 0 dB can clip; lower the other outputs to restore the balance' if gain == 0 \
            else 'the lowest trim is -24 dB; the result is louder than the source'
        if name == 'preamp' and gain == 0:
            reason = 'a positive preamp can clip'
        audit.add('CLAMPED', role, name, reason, f"{output['gain']:+g} dB", f'{gain:g} dB')
    elif gain < 0:
        audit.add('KEPT', role, name, 'trim', None, f'{gain:g} dB')
    delay = clamp(output['delay'], DELAY_MS)
    if delay != output['delay']:
        audit.add('CLAMPED', role, 'delay', 'allowed are 0 to 20 ms; check the time alignment again',
                  f"{output['delay']:g} ms", f'{delay:g} ms')
    elif delay:
        audit.add('KEPT', role, 'delay', 'alignment', None, f'{delay:g} ms')
    high = safe_subsonic(output, audit)
    for way, item in (('high-pass', high if high is output['high_pass'] else None), ('low-pass', output['low_pass'])):
        if item:
            audit.add('KEPT', role, way, 'crossover or protection', None, describe(item))
    level = DEFAULT_LIMITER_DBFS if output['limiter'] is None else clamp(output['limiter'], LIMITER_DBFS)
    source = 'none' if output['limiter'] is None else f"{output['limiter']:g} dBFS"
    if output['limiter'] is None:
        audit.add('ADDED', role, 'limiter', 'mandatory last step on every output', source, f'{level:g} dBFS')
    elif level != output['limiter']:
        audit.add('CLAMPED', role, 'limiter', 'allowed are -12 to -0.1 dBFS', source, f'{level:g} dBFS')
    else:
        audit.add('KEPT', role, 'limiter', 'last step', None, f'{level:g} dBFS')
    return {**output, 'bands': bands, 'gain': gain, 'delay': delay, 'high_pass': high, 'limiter': level}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def combo(item, way):
    return {'type': 'BiquadCombo', 'parameters': {'type': FAMILY[item['family']] + way, 'freq': item['freq'],
                                                  'order': item['slope'] // 6}}


def build(outputs):
    """The configuration, and the label of every output channel."""
    filters, steps, labels = {}, [], []
    for output in outputs:
        role = output['role']
        names = ['left', 'right'] if role == 'both' else [role]
        chain = {f'{role}_{key}': combo(output[key], way)
                 for key, way in (('high_pass', 'Highpass'), ('low_pass', 'Lowpass')) if output[key]}
        for place, band in enumerate(output['bands'], 1):
            chain[f'{role}_eq_{place}'] = {'type': 'Biquad', 'parameters': band}
        if output['gain'] or output['invert']:
            chain[f'{role}_trim'] = {'type': 'Gain', 'parameters': {'gain': output['gain'],
                                                                    'inverted': output['invert']}}
        if output['delay']:
            chain[f'{role}_delay'] = {'type': 'Delay', 'parameters': {'delay': output['delay'], 'unit': 'ms'}}
        chain[f'{role}_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': output['limiter'],
                                                                      'soft_clip': True}}
        channels = list(range(len(labels), len(labels) + len(names)))
        labels += names
        filters |= chain
        steps.append({'type': 'Filter', 'channels': channels, 'names': list(chain)})
    sources = {'left': [(0, 0.0)], 'right': [(1, 0.0)], 'sub': [(0, MONO_DB), (1, MONO_DB)]}
    mapping = [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources[label]]}
               for dest, label in enumerate(labels)]

    def device(channels):
        return {'type': 'Alsa', 'channels': channels, 'device': 'hw:CARD=Device', 'format': 'S32_LE'}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'capture': device(2),
                        'playback': device(len(labels))},
            'filters': filters,
            'mixers': {'route': {'channels': {'in': 2, 'out': len(labels)}, 'labels': labels, 'mapping': mapping}},
            'pipeline': [{'type': 'Mixer', 'name': 'route'}, *steps]}


# ---- YAML: only what build() needs ---------------------------------------------------------------
WORD = re.compile(r'[A-Za-z]\w*')


def scalar_text(value):
    return value if isinstance(value, str) and WORD.fullmatch(value) else json.dumps(value)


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


def from_yaml(text):
    """Read back what to_yaml wrote, so that the linter checks the text that you get."""
    lines = [line for line in text.splitlines() if line and not line.startswith('#')]

    def depth():
        return len(lines[0]) - len(lines[0].lstrip()) if lines else -1

    def scalar(word):
        return word if WORD.fullmatch(word) and word not in ('true', 'false') else json.loads(word)

    def block(indent):
        result = [] if lines[0][indent:].startswith('- ') else {}
        while depth() == indent:
            if isinstance(result, list):
                lines[0] = ' ' * (indent + 2) + lines[0][indent + 2:]
                result.append(block(indent + 2))
                continue
            key, _, rest = lines.pop(0).strip().partition(':')
            rest = rest.strip()
            result[key] = (block(depth()) if not rest
                           else [scalar(word) for word in rest[1:-1].split(', ')] if rest[0] == '['
                           else scalar(rest))
        return result
    return block(0)


# ---- one file ------------------------------------------------------------------------------------
def audit_line(entry):
    change = ' -> '.join(text for text in (entry['from'], entry['to']) if text)
    where = '' if entry['output'] == 'both' else f"{entry['output']}: "
    line = f"{entry['action']:<8} {where}{entry['item']}{': ' + change if change else ''}"
    return line if entry['action'] == 'KEPT' else f"{line} ({entry['reason']})"


def migrate(path, wanted='auto'):
    text = read_text(path)
    kind = detect(text) if wanted == 'auto' else wanted
    outputs = parse_minidsp(text) if kind == 'minidsp' else parse_text(text, kind)
    audit = Audit()
    safe = [make_safe(output, audit) for output in outputs]
    config = build(safe)
    header = ['# CamillaDSP 4.1 configuration made by examples/migration-kit/migrate_peq.py. Cuts only.',
              '# PLACEHOLDERS: replace both devices, the formats and the channel counts with those of your interface.',
              '# Lint the finished file again, and start with the amplifiers turned down.', '#',
              '# What happened to the source:', *(f'#   {audit_line(entry)}' for entry in audit)]
    yaml = '\n'.join([*header, *to_yaml(config)]) + '\n'
    loaded = from_yaml(yaml)
    if loaded != config:
        raise MigrationError('internal error: the YAML does not say what was built')
    options = {'speaker_mode': '2.1' if safe[-1]['role'] == 'sub' else 'stereo'}
    if safe[-1]['tuning'] is not None:
        options |= {'ported_sub_channels': ['sub'], 'port_tuning_hz': safe[-1]['tuning']}
    report = dsp_linter.lint_dsp_config(loaded, **options)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise MigrationError('the DSP linter does not pass the result: '
                             + ' '.join(report['violations'] + report['warnings']))
    return {'file': Path(path).name, 'format': kind, 'outputs': config['mixers']['route']['labels'],
            'filters_kept': sum(len(output['bands']) for output in safe),
            'filters_off': sum(output['off'] for output in safe),
            'changes': sum(entry['action'] not in ('KEPT', 'NOTE', 'SKIPPED') for entry in audit),
            'audit': list(audit), 'peak_gain_db': max(channel['peak_gain_db'] for channel in report['channels']),
            'lint': {key: report[key] for key in ('verdict', 'safe', 'violations', 'warnings')},
            'camilladsp_yaml': yaml}


def printable(name):
    return ascii(str(name))[1:-1]


def verdict_line(result):
    lint = result['lint']
    return (f"linter {lint['verdict'].upper()}, {len(lint['violations'])} violations, "
            f"{len(lint['warnings'])} warnings")


def show(result):
    print(f"{printable(result['file'])} (format: {result['format']})")
    print(f"  Outputs: {', '.join(result['outputs'])}")
    for entry in result['audit']:
        print(f'  {audit_line(entry)}')
    print(f"  Result: {result['filters_kept']} EQ cuts kept, {result['filters_off']} switched off in the source, "
          f"{result['changes']} safety changes")
    print(f"  Check:  {verdict_line(result)}, highest gain {result['peak_gain_db']:+.2f} dB")


def as_json(result, with_yaml):
    return {key: value for key, value in result.items() if with_yaml or key != 'camilladsp_yaml'}


def run_samples(args):
    """All bundled samples, for --verify and for a call without a file."""
    results, failed = [], []
    for name in SAMPLES:
        try:
            result = migrate(HERE / 'samples' / name)
            results.append(as_json(result, False))
        except MigrationError as error:
            failed.append({'file': name, 'error': str(error)})
            if not args.json:
                print(f'FAIL {name}: {error}')
            continue
        if args.json:
            continue
        if args.verify:
            print(f"PASS {name} ({result['format']}): {verdict_line(result)}; {result['changes']} safety changes")
        else:
            show(result)
            print()
    if args.json:
        print(json.dumps({'ok': not failed, 'applied': False, 'results': results, 'errors': failed}, indent=2))
    elif args.verify:
        print(f"{'FAIL' if failed else 'PASS'}: {len(results)} of {len(SAMPLES)} samples migrated and linted with "
              '0 violations and 0 warnings.')
    else:
        print('These were the bundled samples. Use --input FILE for your own export. Nothing was played or applied.')
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Turn a REW or AutoEQ text export, or transcribed miniDSP settings, into cut-only CamillaDSP 4.1 '
                    'YAML with a limiter on every output. Reads and prints only.',
        epilog='Without --input, the three bundled samples are audited. Exit status: 0 success, 1 the file cannot be '
               'read or migrated safely, 2 usage error.')
    parser.add_argument('--input', metavar='PATH', help='the export to migrate')
    parser.add_argument('--format', choices=('auto', *FORMATS), default='auto',
                        help='format of the input (default: auto)')
    parser.add_argument('--emit-dsp', action='store_true',
                        help='print only the CamillaDSP YAML, with the audit as comments')
    parser.add_argument('--json', action='store_true',
                        help='print a machine-readable report; with --emit-dsp it includes the YAML')
    parser.add_argument('--verify', action='store_true', help='migrate and lint the three bundled samples')
    args = parser.parse_args(argv)
    if args.verify and args.input is not None:
        parser.error('--verify checks the bundled samples; use it without --input')
    if args.input is None and (args.emit_dsp or args.format != 'auto'):
        parser.error('--emit-dsp and --format need --input')
    if args.input is None:
        return run_samples(args)
    try:
        result = migrate(args.input, args.format)
    except MigrationError as error:
        if args.json:
            print(json.dumps({'ok': False, 'applied': False, 'error': str(error)}, indent=2))
        print(f'error: {printable(Path(args.input).name)}: {error}', file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({'ok': True, 'applied': False, **as_json(result, args.emit_dsp)}, indent=2))
    elif args.emit_dsp:
        print(result['camilladsp_yaml'], end='')
    else:
        show(result)
        print('  Nothing was played or applied. Add --emit-dsp to print the CamillaDSP YAML.')
    return 0


if __name__ == '__main__':
    try:
        status = main()
        sys.stdout.flush()
    except BrokenPipeError:                         # the reader, such as head, has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        status = 1
    sys.exit(status)
