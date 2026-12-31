#!/usr/bin/env python3
"""Convert REW "Generic" filter exports and transcribed miniDSP 2x4 HD settings to CamillaDSP 4.1 YAML.

Standard library and garage_audio.dsp_linter only. It reads files and writes text: it plays nothing, opens no
audio device and applies nothing. Without arguments it converts the three examples next to it.

Changed, and always reported (with --strict the file is refused instead):
  * a filter with a gain above 0 dB is removed;
  * a shelf Q above 0.7071 becomes 0.7071, because a steeper shelf overshoots;
  * a tweeter high-pass below 800 Hz is raised to 800 Hz.
Everything else that is outside the limits, unknown or malformed refuses the file.

Exit status: 0 on success, 1 if a file is refused, 2 on a usage error.
"""
import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from garage_audio import dsp_linter  # noqa: E402

# The limits of docs/guides/safety-invariants.md. All ends are included.
CUT_DB, TRIM_DB = (-12.0, 0.0), (-24.0, 0.0)
PEAK_Q, SHELF_Q = (0.5, 10.0), (0.4, 0.7071)
TWEETER_HPF_HZ = (800.0, 8000.0)
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)
PLAY_CAP_MIN = (1.0, 240.0)
MAX_PEAKS = 6                               # per speaker, and at most one shelf of each kind
MAINS_HPF_HZ, SUB_LPF_HZ = (40.0, 160.0), (40.0, 200.0)     # as in garage_audio/audio_config.py
# Chosen for this program.
FREQ_HZ = (10.0, 20_000.0)
MAX_BYTES = 262_144
SAMPLE_RATE_HZ = 48_000
MONO_DB = -6.03                             # each half of the mono sum for the sub, so that the sum is at most 0 dB

SHELVES = ('Lowshelf', 'Highshelf')
REW_TYPES = {'PK': 'Peaking', 'LS': 'Lowshelf', 'LSC': 'Lowshelf', 'HS': 'Highshelf', 'HSC': 'Highshelf',
             'HP': 'Highpass', 'HPQ': 'Highpass'}
MINIDSP_TYPES = {'PEAK': 'Peaking', 'LOW_SHELF': 'Lowshelf', 'HIGH_SHELF': 'Highshelf'}
SLOPES = {'LR': (12, 24, 48), 'BW': (6, 12, 18, 24, 30, 36, 42, 48)}


class Refused(ValueError):
    """The file is not converted. The message is for the user."""


def within(value, limits, name, unit=''):
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:      # NaN fails this too
        raise Refused(f'{name} must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value)


def read_text(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except OSError as error:
        raise Refused(f'cannot read the file: {error.strerror}') from None
    if len(data) > MAX_BYTES:
        raise Refused(f'the file is larger than {MAX_BYTES} bytes')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise Refused('the file is not UTF-8 text') from None


# ---- the safety gate for EQ ----------------------------------------------------------------------
def safe_eq(bands, where, audit):
    """The bands that may be used. Every change goes to ``audit``."""
    kept = []
    for band in bands:
        name = f"{where}{band['type']} {band['freq']:g} Hz"
        if band['gain'] > 0:
            audit.append(f"REMOVED  {name}: {band['gain']:+g} dB is a boost; EQ is cut-only")
            continue
        within(band['gain'], CUT_DB, f'{name}: gain', ' dB')
        if band['type'] in SHELVES and band['q'] > SHELF_Q[1]:
            audit.append(f"CLAMPED  {name}: shelf Q {band['q']:g} -> {SHELF_Q[1]}; a steeper shelf overshoots")
            band = {**band, 'q': SHELF_Q[1]}
        within(band['q'], SHELF_Q if band['type'] in SHELVES else PEAK_Q, f'{name}: Q')
        if band['gain'] < 0:
            kept.append(band)
    kinds = [band['type'] for band in kept]
    if kinds.count('Peaking') > MAX_PEAKS or any(kinds.count(kind) > 1 for kind in SHELVES):
        raise Refused(f'{where}at most {MAX_PEAKS} peaking cuts and one shelf of each kind are allowed per speaker')
    return kept


# ---- REW -----------------------------------------------------------------------------------------
SLOT = re.compile(r'Filter\s+(\d{1,4})\s*:\s*(ON|OFF)\s+(\S.*)', re.ASCII)
NUM = r'([+-]?\d{1,6}(?:\.\d{1,6})?)'       # no exponent, no comma, no NaN
BODY = re.compile(rf'([A-Z]+)\s+Fc\s+{NUM}\s*Hz(?:\s+Gain\s+{NUM}\s*dB)?(?:\s+Q\s+{NUM})?', re.ASCII)
FREE_TEXT = re.compile(r'(?:Notes|Dated)\s*:', re.IGNORECASE)
# Ignoring one of these lines would silently drop a filter or change what the filters mean.
SUSPECT = re.compile(r'Filter(?!\s+Settings\s+file$)|.*\bFc\b|(?:ON|OFF)\s|biquad|[ab][0-2]\s*=|'
                     r'(?:Preamp|Channel|Copy|Delay|Include|GraphicEQ|Convolution)\s*:', re.IGNORECASE)


def parse_rew(text):
    """(EQ bands, high-pass filters, number of filters that are off) of a REW "Generic" export."""
    bands, highpasses, off, seen, generic = [], [], 0, set(), False
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        slot = SLOT.fullmatch(line)
        if not slot:
            if equaliser := re.fullmatch(r'Equali[sz]er\s*:\s*(.*)', line, re.IGNORECASE):
                if equaliser[1].strip().lower() != 'generic':
                    raise Refused(f'line {number}: choose the equaliser "Generic" in REW and export again')
                generic = True
            elif not FREE_TEXT.match(line) and SUSPECT.match(line):
                raise Refused(f'line {number}: looks like a filter or a command, but cannot be read')
            continue
        index, state, body = int(slot[1]), slot[2], slot[3]
        if index in seen:
            raise Refused(f'line {number}: filter {index} is there twice; convert one export at a time')
        seen.add(index)
        if state == 'OFF':
            off += body != 'None'
            continue
        if body == 'None':
            continue
        match = BODY.fullmatch(body)
        if not match or match[1] not in REW_TYPES:
            raise Refused(f'line {number}: unsupported or malformed filter; supported are ' + ', '.join(REW_TYPES))
        code, freq, gain, q = match.groups()
        kind = REW_TYPES[code]
        if (gain is None) != (kind == 'Highpass') or q is None and code in ('PK', 'HPQ') or code == 'HP' and q:
            raise Refused(f'line {number}: {code} has a missing or an unexpected Gain or Q')
        band = {'type': kind, 'freq': within(float(freq), FREQ_HZ, f'line {number}: frequency', ' Hz'),
                'q': 0.7071 if q is None else float(q)}
        if band['q'] <= 0:
            raise Refused(f'line {number}: Q must be above 0')
        if kind == 'Highpass':
            highpasses.append(band)
        else:
            bands.append({**band, 'gain': float(gain)})
    if not generic:
        raise Refused('no line "Equaliser: Generic"; this is not a REW "Generic" filter export')
    if not bands and not highpasses:
        raise Refused('no filter is switched on')
    return bands, highpasses, off


# ---- miniDSP -------------------------------------------------------------------------------------
def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Refused('the JSON has the same key twice in one object')
    return result


def no_constant(text):
    raise Refused(f'{text} is not a number that can be used')


def fields(value, required, where, optional=()):
    """``value``, if it is an object with exactly these keys: a typing error must not drop a setting."""
    if not isinstance(value, dict):
        raise Refused(f'{where} must be an object')
    missing, unknown = set(required) - set(value), set(value) - set(required) - set(optional)
    if missing or unknown:
        raise Refused(f"{where}: {'missing' if missing else 'unknown'} key {ascii(min(missing or unknown)[:40])}")
    return value


def flag(value, name):
    if type(value) is not bool:
        raise Refused(f'{name} must be true or false')
    return value


def choice(value, allowed, name):
    if type(value) is bool or value not in tuple(allowed):
        raise Refused(f"{name} must be one of {', '.join(map(str, allowed))}")
    return value


def crossover(value, way, where, limits):
    """One high-pass or low-pass as a CamillaDSP filter, or None."""
    if value is None:
        return None
    fields(value, ('type', 'slope_db_per_oct', 'freq_hz'), where)
    kind = choice(value['type'], SLOPES, f'{where}: type')
    slope = choice(value['slope_db_per_oct'], SLOPES[kind], f'{where}: slope_db_per_oct')
    name = {'LR': 'LinkwitzRiley', 'BW': 'Butterworth'}[kind] + way
    return combo(name, within(value['freq_hz'], limits, f'{where}: freq_hz', ' Hz'), int(slope) // 6)


def parse_minidsp(text):
    """(outputs in the order left, right, sub; play cap) of a transcription. The layout is in the README."""
    try:
        data = json.loads(text, object_pairs_hook=unique, parse_constant=no_constant)
    except Refused:
        raise
    except (ValueError, RecursionError):            # ValueError: also a number with thousands of digits
        raise Refused('the file is not valid JSON') from None
    fields(data, ('format', 'version', 'device', 'play_cap_min', 'outputs'), 'the file', ('notes',))
    choice(data['format'], ('garage-audio-minidsp-transcription',), 'format')
    choice(data['version'], (1,), 'version')
    choice(data['device'], ('miniDSP 2x4 HD',), 'device')
    cap = within(data['play_cap_min'], PLAY_CAP_MIN, 'play_cap_min', ' min')
    if not isinstance(data['outputs'], list) or len(data['outputs']) != 3:
        raise Refused('outputs must be a list of three: left, right and sub')
    result, numbers = {}, set()
    for item in data['outputs']:
        fields(item, ('output', 'role', 'gain_db', 'delay_ms', 'invert', 'high_pass', 'low_pass', 'peq',
                      'limiter_dbfs'), 'an output', ('enclosure', 'port_tuning_hz'))
        role = choice(item['role'], ('left', 'right', 'sub'), 'role')
        numbers.add(choice(item['output'], (1, 2, 3, 4), f'{role}: output'))
        tuning = None
        if role == 'sub':
            if choice(item.get('enclosure'), ('sealed', 'ported'), 'sub: enclosure') == 'ported':
                tuning = within(item.get('port_tuning_hz'), dsp_linter.PORT_TUNING_HZ, 'sub: port_tuning_hz', ' Hz')
            if item['low_pass'] is None:
                raise Refused('sub: low_pass is needed')
        elif item['low_pass'] is not None:
            raise Refused(f'{role}: a low_pass on a main speaker is not supported; this layout is 2.1, not bi-amp')
        if (item.get('port_tuning_hz') is not None) != (tuning is not None) or role != 'sub' and 'enclosure' in item:
            raise Refused(f'{role}: enclosure is for the sub, and port_tuning_hz for a ported one')
        if not isinstance(item['peq'], list):
            raise Refused(f'{role}: peq must be a list')
        bands, off = [], 0
        for place, band in enumerate(item['peq'], 1):
            where = f'{role}: PEQ {place}'
            fields(band, ('type', 'freq_hz', 'gain_db', 'q', 'bypass'), where)
            parsed = {'type': MINIDSP_TYPES[choice(band['type'], MINIDSP_TYPES, f'{where}: type')],
                      'freq': within(band['freq_hz'], FREQ_HZ, f'{where}: freq_hz', ' Hz'),
                      'q': within(band['q'], (0.01, 100.0), f'{where}: q'),
                      'gain': within(band['gain_db'], (-100.0, 100.0), f'{where}: gain_db', ' dB')}
            if flag(band['bypass'], f'{where}: bypass'):
                off += 1
            elif role == 'sub' and parsed['type'] == 'Highshelf':
                raise Refused(f'{where}: a sub cannot have a high shelf')
            else:
                bands.append(parsed)
        if role in result:
            raise Refused(f'the role {role} is there twice')
        result[role] = {
            'bands': bands, 'off': off, 'tuning': tuning,
            'gain': within(item['gain_db'], TRIM_DB, f'{role}: gain_db', ' dB'),
            'delay': within(item['delay_ms'], DELAY_MS, f'{role}: delay_ms', ' ms'),
            'invert': flag(item['invert'], f'{role}: invert'),
            'limiter': within(item['limiter_dbfs'], LIMITER_DBFS, f'{role}: limiter_dbfs', ' dBFS'),
            'highpass': crossover(item['high_pass'], 'Highpass', f'{role}: high_pass',
                                  FREQ_HZ if role == 'sub' else MAINS_HPF_HZ),
            'lowpass': crossover(item['low_pass'], 'Lowpass', f'{role}: low_pass', SUB_LPF_HZ)}
    if len(numbers) != 3:
        raise Refused('two outputs have the same number')
    return {role: result[role] for role in ('left', 'right', 'sub')}, cap


# ---- CamillaDSP ----------------------------------------------------------------------------------
def combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def biquads(bands, prefix):
    return {f'{prefix}_{number}': {'type': 'Biquad', 'parameters': band} for number, band in enumerate(bands, 1)}


def limiter(level):
    return {'type': 'Limiter', 'parameters': {'clip_limit': level, 'soft_clip': True}}


def step(channels, names):
    return {'type': 'Filter', 'channels': channels, 'names': list(names)}


def mixer(name, labels, sources):
    """A mixer from stereo; ``sources`` has the (input, gain) pairs of every output."""
    mapping = [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in pairs]}
               for dest, pairs in enumerate(sources)]
    return {name: {'channels': {'in': 2, 'out': len(labels)}, 'labels': labels, 'mapping': mapping}}


def build_room(bands, level):
    """Both channels get the same EQ. Without a level there is no limiter, as in the export."""
    table = biquads(bands, 'room_eq')
    if level is not None:
        table['output_limiter'] = limiter(level)
    return {'filters': table, 'pipeline': [step([0, 1], table)]}


def build_biamp(bands, highpass, level):
    """The EQ is for the tweeters only. The woofers get the matching low-pass."""
    corner = highpass['parameters']['freq']
    tweeter = {'tweeter_highpass': highpass, **biquads(bands, 'tweeter_eq')}
    woofer = {'woofer_lowpass': combo('LinkwitzRileyLowpass', corner, 4)}
    last = {} if level is None else {'output_limiter': limiter(level)}
    labels = ['woofer_left', 'tweeter_left', 'woofer_right', 'tweeter_right']
    return {'filters': {**tweeter, **woofer, **last},
            'mixers': mixer('stereo_to_biamp', labels, [[(0, 0.0)], [(0, 0.0)], [(1, 0.0)], [(1, 0.0)]]),
            'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_biamp'},
                         step([0, 2], [*woofer, *last]), step([1, 3], [*tweeter, *last])]}


def build_21(outputs, limited=True):
    table, steps = {}, []
    for channel, (role, item) in enumerate(outputs.items()):
        own = {f'{role}_{way}': item[way] for way in ('highpass', 'lowpass') if item[way]}
        own |= biquads(item['bands'], f'{role}_eq')
        own[f'{role}_trim'] = {'type': 'Gain', 'parameters': {'gain': item['gain'], 'inverted': item['invert']}}
        own[f'{role}_delay'] = {'type': 'Delay', 'parameters': {'delay': item['delay'], 'unit': 'ms'}}
        if limited:
            own[f'{role}_limiter'] = limiter(item['limiter'])
        table |= own
        steps.append(step([channel], own))
    return {'filters': table,
            'mixers': mixer('stereo_to_2_1', list(outputs), [[(0, 0.0)], [(1, 0.0)], [(0, MONO_DB), (1, MONO_DB)]]),
            'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_2_1'}, *steps]}


# ---- YAML: only what the dicts above need --------------------------------------------------------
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
            yield f"{pad}{key}: [{', '.join(map(str, item))}]"
        else:                                       # JSON writes true and false like YAML
            yield f'{pad}{key}: {item if isinstance(item, str) else json.dumps(item)}'


def from_yaml(text):
    """Read back what to_yaml wrote, so that the linter checks the text and not only the dict behind it."""
    lines = [line for line in text.splitlines() if line and not line.startswith('#')]

    def scalar(word):
        return word if re.match(r'[a-z]\w*$', word, re.IGNORECASE) and word not in ('true', 'false') \
            else json.loads(word)

    def block(indent):
        result = [] if lines[0][indent:].startswith('- ') else {}
        while lines and len(lines[0]) - len(lines[0].lstrip()) == indent:
            if isinstance(result, list):
                lines[0] = ' ' * (indent + 2) + lines[0][indent + 2:]
                result.append(block(indent + 2))
                continue
            key, _, rest = lines.pop(0).strip().partition(':')
            rest = rest.strip()
            result[key] = (block(len(lines[0]) - len(lines[0].lstrip())) if not rest
                           else [scalar(word) for word in rest[1:-1].split(', ')] if rest[0] == '['
                           else scalar(rest))
        return result
    return block(0)


# ---- checks --------------------------------------------------------------------------------------
def lint(config, options):
    return dsp_linter.lint_dsp_config(config, sample_rate_hz=SAMPLE_RATE_HZ, **options)


def verify(text, config, options):
    """The last gate: the finished YAML, whatever the parsers and builders did."""
    loaded = from_yaml(text)
    if loaded != config:
        raise Refused('internal error: the YAML does not say what was built')
    for name, item in loaded['filters'].items():
        values = item['parameters']
        if 'gain' in values:
            within(values['gain'], TRIM_DB if item['type'] == 'Gain' else CUT_DB, f'{name}: gain', ' dB')
        if values.get('type') in SHELVES:
            within(values['q'], SHELF_Q, f'{name}: Q')
        if item['type'] == 'Delay':
            within(values['delay'], DELAY_MS, f'{name}: delay', ' ms')
        if item['type'] == 'Limiter':
            within(values['clip_limit'], LIMITER_DBFS, f'{name}: clip_limit', ' dBFS')
    report = lint(loaded, options)
    if report['verdict'] != 'pass' or report['warnings']:
        raise Refused('the DSP linter does not pass: ' + ' '.join(report['violations'] + report['warnings']))
    for channel in report['channels']:
        within(channel['limiter_ceiling_db'], LIMITER_DBFS, f"output {channel['channel']}: limiter", ' dBFS')
        if channel['role'] == 'tweeter':
            within(channel['highpass_hz'], TWEETER_HPF_HZ, f"output {channel['channel']}: high-pass", ' Hz')
    return report


HEADER = """\
# CamillaDSP 4.1: filters, mixers and pipeline, made by convert_rew_to_camilladsp.py. Cuts only.
# Add the 'devices' section of your own interface, with samplerate {rate}, 2 capture channels and
# {count} playback channels. Then lint the finished file again. Start with the amplifiers turned down.
# Outputs from 0: {labels}
# Play cap: {cap:g} min. CamillaDSP does not enforce it; stop playback with a timer.
"""


# ---- conversion ----------------------------------------------------------------------------------
def convert(kind, path, args):
    """Everything about one file: its audit, the reports before and after, and the YAML."""
    text, audit, cap, options = read_text(path), [], args.play_cap_min, {}
    if kind == 'minidsp':
        outputs, cap = parse_minidsp(text)
        before = build_21(outputs, limited=False)
        off = sum(item['off'] for item in outputs.values())
        safe = {role: {**item, 'bands': safe_eq(item['bands'], f'{role}: ', audit)} for role, item in outputs.items()}
        kept = sum(len(item['bands']) for item in safe.values())
        if (tuning := outputs['sub']['tuning']) is not None:
            options = {'ported_sub_channels': ['sub'], 'port_tuning_hz': tuning}
        after, labels = build_21(safe), list(safe)
        audit.append('ADDED    a limiter as the last step: '
                     + ', '.join(f"{role} {item['limiter']:g}" for role, item in safe.items()) + ' dBFS')
    else:
        bands, highpasses, off = parse_rew(text)
        if kind == 'rew':
            if highpasses:
                raise Refused('a high-pass is not room EQ; use --rew-tweeter for the tweeters of a bi-amp system')
            before = build_room(bands, None)
            bands = safe_eq(bands, '', audit)
            if not bands:
                raise Refused('no cut is left')
            after, labels = build_room(bands, args.limiter_db), ['left', 'right']
        else:
            if len(highpasses) != 1:
                raise Refused(f'a bi-amp tweeter needs exactly one high-pass, and the file has {len(highpasses)}')
            highpass, options = highpasses[0], {'speaker_mode': 'biamp', 'tweeter_channels': [1, 3]}
            before = build_biamp(bands, {'type': 'Biquad', 'parameters': highpass}, None)
            corner = max(highpass['freq'], TWEETER_HPF_HZ[0])
            if corner != highpass['freq']:
                audit.append(f"CLAMPED  tweeter high-pass {highpass['freq']:g} -> {corner:g} Hz; "
                             '800 Hz is the floor for a tweeter')
            within(corner, TWEETER_HPF_HZ, 'tweeter high-pass', ' Hz')
            bands = safe_eq(bands, 'tweeter: ', audit)
            after = build_biamp(bands, combo('LinkwitzRileyHighpass', corner, 4), args.limiter_db)
            labels = after['mixers']['stereo_to_biamp']['labels']
            audit.append(f'ADDED    LR4 slopes at {corner:g} Hz: tweeter high-pass, woofer low-pass')
        kept = len(bands)
        audit.append(f'ADDED    a limiter as the last step: {args.limiter_db:g} dBFS')
    changes = [line for line in audit if not line.startswith('ADDED')]
    if args.strict and changes:
        raise Refused('strict mode: ' + '; '.join(' '.join(line.split()) for line in changes))
    yaml = HEADER.format(rate=SAMPLE_RATE_HZ, count=len(labels), labels=', '.join(labels), cap=cap) \
        + '\n'.join(to_yaml(after)) + '\n'
    report = verify(yaml, after, options)
    return {'audit': audit, 'kept': kept, 'off': off, 'cap': cap, 'yaml': yaml,
            'before': lint(before, options), 'after': report}


def show(result):
    def line(name, report):
        level = max(channel['peak_gain_db'] for channel in report['channels'])
        count = f"{len(report['violations'])} violations, {len(report['warnings'])} warnings"
        return f"  {name:<7}{report['verdict'].upper():<5} {count}, highest level {level:+.2f} dB"
    print(line('Before', result['before']))
    for text in result['audit']:
        print(f'    {text}')
    print(f"    KEPT     {result['kept']} EQ cuts; {result['off']} switched off and skipped")
    print(line('After', result['after']))


def arguments(argv):
    def ranged(limits):
        def number(text):
            try:
                return within(float(text), limits, 'it')
            except ValueError as error:             # Refused is one too
                raise argparse.ArgumentTypeError(str(error)) from None
        return number
    parser = argparse.ArgumentParser(description='Convert REW "Generic" exports and transcribed miniDSP 2x4 HD settings '
                                     'to CamillaDSP 4.1 YAML, cuts only. Without files, the three examples are used.')
    parser.add_argument('--rew', action='append', default=[], metavar='FILE', help='REW export: EQ for both speakers')
    parser.add_argument('--rew-tweeter', action='append', default=[], metavar='FILE',
                        help='REW export: high-pass and EQ for the tweeters of a bi-amp system')
    parser.add_argument('--minidsp', action='append', default=[], metavar='FILE', help='transcribed miniDSP 2.1 setup')
    parser.add_argument('--strict', action='store_true', help='refuse a file instead of removing or clamping anything')
    parser.add_argument('--limiter-db', type=ranged(LIMITER_DBFS), default=-1.0, metavar='DB',
                        help='limiter for REW files, -12 to -0.1 dBFS (default: -1)')
    parser.add_argument('--play-cap-min', type=ranged(PLAY_CAP_MIN), default=240.0, metavar='MIN',
                        help='play cap to note for REW files, 1 to 240 (default: 240)')
    parser.add_argument('--yaml', action='store_true', help='also print the YAML')
    parser.add_argument('--output-dir', type=Path, metavar='DIR',
                        help='write the YAML files to this existing directory; no file is replaced')
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    jobs = [(kind, Path(name)) for kind in ('rew', 'minidsp', 'rew_tweeter') for name in getattr(args, kind)]
    if not jobs:
        jobs = [('rew', HERE / '01-rew-generic-peq-export.txt'),
                ('minidsp', HERE / '02-minidsp-2x4hd-two-way-garage.json'),
                ('rew_tweeter', HERE / '03-rew-biamp-tweeter-safety-check.txt')]
    print('Garage Audio migration check: nothing is played or applied.')
    done = []
    for kind, path in jobs:
        print(f'\n{path.name}')
        try:
            result = convert(kind, path, args)
        except Refused as error:
            print(f'  REFUSED: {error}')
            continue
        show(result)
        if args.yaml:
            print('\n' + result['yaml'], end='')
        done.append((path, result))
    print(f'\n{len(done)} of {len(jobs)} files converted; every YAML passed the DSP linter with 0 warnings.' if done
          else '\nNo file was converted.')
    if len(done) != len(jobs):
        return 1                                    # and write nothing
    if args.output_dir:
        for path, result in done:
            target = args.output_dir / f'{path.stem}.camilladsp.yaml'
            try:
                with open(target, 'x', encoding='utf-8') as file:
                    file.write(result['yaml'])
            except OSError as error:
                print(f'Cannot write {target.name}: {error.strerror}', file=sys.stderr)
                return 1
            print(f'Wrote {target.name}')
    else:
        print('Use --yaml to print the YAML, or --output-dir DIR to write it.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
