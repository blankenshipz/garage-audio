#!/usr/bin/env python3
"""Convert a REW "Generic" or AutoEQ parametric EQ text file to CamillaDSP YAML, cuts only.

Standard library only. This program reads one text file and writes text: it plays nothing, opens no
audio device and applies nothing. Guide: docs/guides/rew-and-autoeq-interop.md

What it will not do:
  * write a filter with a gain above 0 dB, or a shelf, low-pass or high-pass that is resonant;
  * write a complete profile with an output that does not end with a limiter;
  * write a bi-amp profile whose tweeters have a high-pass below 800 Hz;
  * guess what a line means that looks like a filter but cannot be read.

Exit status: 0 on success, 1 if the file is refused or the lint fails, 2 on a usage error.
"""
import argparse
import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]

# ---- limits: those of docs/guides/safety-invariants.md, unless a comment says otherwise ----------
MAX_BYTES = 262_144                 # as in garage_audio/rew.py
MIN_GAIN_DB = -12.0                 # the upper end is always 0 dB
MAX_EQ_FILTERS = 6                  # peaking filters and shelves per speaker
PEAK_Q = (0.5, 10.0)
SHELF_Q = (0.4, 0.7071)             # above 1/sqrt(2) a shelf overshoots, which is a boost
PASS_Q = (0.1, 0.7071)              # the same is true of a low-pass or high-pass
DEFAULT_Q = 0.7071                  # for a shelf, low-pass or high-pass that has no Q in the file
ROUNDED_Q = 0.71                    # 0.7071 as a program with two decimals writes it
FREQ_HZ = (10.0, 20_000.0)          # chosen for this program: the audible range and subsonic filters
LIMITER_DB = (-12.0, -0.1)
TWEETER_HPF_HZ = (800.0, 8000.0)
WOOFER_LPF_HZ = (400.0, 8000.0)     # docs/agent-tools.md
SAMPLE_RATE_HZ = (8000, 768_000)    # the range of the linter
MAX_CHANNELS = 32

# Filter types in the text -> biquad types of CamillaDSP. LPQ and HPQ are Equalizer APO's names.
TYPES = {'PK': 'Peaking', 'LS': 'Lowshelf', 'LSC': 'Lowshelf', 'HS': 'Highshelf', 'HSC': 'Highshelf',
         'LP': 'Lowpass', 'LPQ': 'Lowpass', 'HP': 'Highpass', 'HPQ': 'Highpass'}

BIAMP_LABELS = ['woofer_left', 'tweeter_left', 'woofer_right', 'tweeter_right']
TWEETERS = ['tweeter_left', 'tweeter_right']


class ConversionError(ValueError):
    """The input is refused. The message is for the user."""


def note(message):
    """Notes and warnings go to stderr, so that stdout is only the profile."""
    print(message, file=sys.stderr)


# ---- reading the text ----------------------------------------------------------------------------
SLOT = re.compile(r'Filter\s+(\d{1,6})\s*:\s*(.*)', re.ASCII | re.IGNORECASE)
PREAMP = re.compile(r'Preamp\s*:\s*(\S+?)\s*dB', re.ASCII | re.IGNORECASE)
BODY = re.compile(r'[A-Z]+(?:\s+(?P<slope>[^\s]+?)\s*dB)?\s+Fc\s+(?P<freq>\S+?)\s*Hz'
                  r'(?:\s+Gain\s+(?P<gain>\S+?)\s*dB)?(?:\s+Q\s+(?P<q>\S+))?', re.ASCII | re.IGNORECASE)
NUMBER = re.compile(r'[+-]?(?:\d{1,6}(?:\.\d{0,6})?|\.\d{1,6})', re.ASCII)
THOUSANDS = re.compile(r'[1-9]\d?,\d{3}(?:\.\d{1,6})?', re.ASCII)
COMMENT = ('#', ';', '*', '//')
FREE_TEXT = re.compile(r'(?:Notes|Dated|Equali[sz]er)\s*:', re.IGNORECASE)
# Equalizer APO commands that change what the filters mean. Ignoring one would give a wrong profile.
COMMANDS = re.compile(r'(?:Channel|Copy|Delay|Include|GraphicEQ|Convolution)\s*:', re.IGNORECASE)


def number(text, name):
    """A plain decimal number. NaN, infinity, exponents and decimal commas do not match."""
    if ',' in text:
        raise ConversionError(f'{name} has an ambiguous comma; export with a point as the decimal sign')
    if not NUMBER.fullmatch(text):
        raise ConversionError(f'{name} is not a plain finite number: {text[:20]!a}')
    return float(text)


def within(value, limits, name, unit=''):
    if not limits[0] <= value <= limits[1]:         # NaN fails this too
        raise ConversionError(f'{name} {value:g}{unit} is outside {limits[0]:g} to {limits[1]:g}{unit}')
    return value


def looks_like_filter(line):
    """Whether a line that is not a filter slot was probably meant to be one."""
    if FREE_TEXT.match(line):
        return False
    if re.match(r'Filter', line, re.IGNORECASE) and re.search(r'\d|\b(?:ON|OFF)\b', line, re.IGNORECASE):
        return True
    return bool(re.search(r'\bFc\b', line, re.IGNORECASE)
                or re.match(r'(?:ON|OFF)\s+[A-Z]+\b', line))


def read_filter(body):
    """One enabled filter as {'type', 'freq'[, 'gain'][, 'q']}; the gain can still be positive here."""
    kind = body.split()[0].upper()
    if kind not in TYPES:
        raise ConversionError(f"unknown filter type {kind[:20]!a}; supported are {', '.join(TYPES)}")
    match = BODY.fullmatch(body)
    if not match:
        raise ConversionError('malformed filter; expected "ON <type> Fc <n> Hz [Gain <n> dB] [Q <n>]"')
    slope, freq, gain, q = match.group('slope', 'freq', 'gain', 'q')

    # '1,000' is a thousands separator only if the line shows elsewhere that its decimal sign is a point.
    if THOUSANDS.fullmatch(freq) and '.' in (gain or '') + (q or ''):
        freq = freq.replace(',', '')
    result = {'type': TYPES[kind], 'freq': within(number(freq, 'frequency'), FREQ_HZ, 'frequency', ' Hz')}
    q = None if q is None else number(q, 'Q')
    if q is not None and q <= 0:
        raise ConversionError('Q must be above 0')

    has_gain = kind in ('PK', 'LS', 'LSC', 'HS', 'HSC')
    if has_gain != (gain is not None):
        raise ConversionError(f"{kind} {'needs a' if has_gain else 'must not have a'} Gain")
    if has_gain:
        result['gain'] = number(gain, 'gain')
        if result['gain'] > 0:
            return result                           # a boost: the caller drops it or refuses the file
        within(result['gain'], (MIN_GAIN_DB, 0.0), 'gain', ' dB')

    if slope is not None:
        if kind not in ('LS', 'HS') or number(slope, 'slope') not in (6, 12) or q is not None:
            raise ConversionError('unsupported slope; only "LS 6dB", "LS 12dB", "HS 6dB" and "HS 12dB", '
                                  'without a Q, are supported')
        if number(slope, 'slope') == 12:            # second order
            result['q'] = DEFAULT_Q
        else:                                       # first order (Lowshelf -> LowshelfFO), without a Q
            result['type'] += 'FO'
    elif kind == 'PK':
        if q is None:
            raise ConversionError('PK needs a Q')
        result['q'] = within(q, PEAK_Q, 'Q')
    else:
        if q is None:
            q = DEFAULT_Q
            result['remark'] = f'no Q in the file, so Q {DEFAULT_Q} is used'
        elif DEFAULT_Q < q <= ROUNDED_Q:
            q = DEFAULT_Q
        result['q'] = within(q, SHELF_Q if has_gain else PASS_Q, 'Q')
    return result


def parse(text, mode='drop-boosts'):
    """(filters, notes) of the text. Raises ConversionError for anything that is not understood.

    ``filters`` are the enabled ones, without boosts, each with its 'slot' number. In the mode 'strict',
    a boost refuses the file instead.
    """
    if mode not in ('drop-boosts', 'strict'):
        raise ConversionError('the mode must be drop-boosts or strict')
    filters, notes, boosts, slots = [], [], [], set()
    for line_number, line in enumerate(text.removeprefix('\ufeff').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith(COMMENT):
            continue
        slot = SLOT.fullmatch(line)
        try:
            if not slot:
                if re.match(r'Preamp\b', line, re.IGNORECASE):
                    preamp = PREAMP.fullmatch(line)
                    if not preamp:
                        raise ConversionError('malformed Preamp; expected "Preamp: <n> dB"')
                    gain = number(preamp[1], 'preamp')
                    if gain > 0:
                        boosts.append(f'Preamp ({gain:+g} dB)')
                    else:
                        notes.append(f'Note: Preamp {gain:g} dB is not imported; without boosts it is not needed.')
                elif COMMANDS.match(line):
                    raise ConversionError('this Equalizer APO command is not supported; '
                                          'export one plain list of filters')
                elif looks_like_filter(line):
                    raise ConversionError('looks like a filter, but does not start with "Filter <n>:"')
                continue                            # a header line

            index = int(slot[1])
            if index in slots:
                raise ConversionError('this filter number is used twice; convert one export at a time')
            slots.add(index)
            state, _, body = ' '.join(slot[2].split()).partition(' ')
            if state.upper() == 'OFF':
                notes.append(f'Note: Filter {index} is OFF and was skipped.')
                continue
            if state.upper() != 'ON' or not body:
                raise ConversionError('malformed filter; expected ON or OFF and a filter type')
            if body.upper() == 'NONE':
                continue                            # an empty slot
            item = read_filter(body)
        except ConversionError as error:
            where = f'line {line_number}' + (f', Filter {int(slot[1])}' if slot else '')
            raise ConversionError(f'{where}: {error}') from None

        gain = item.get('gain')
        if gain is not None and gain > 0:
            boosts.append(f"Filter {index} ({item['type']}, {item['freq']:g} Hz, {gain:+g} dB)")
        elif gain == 0:
            notes.append(f'Note: Filter {index} has a gain of 0 dB, does nothing and was skipped.')
        else:
            if remark := item.pop('remark', None):
                notes.append(f'Note: Filter {index}: {remark}.')
            filters.append({'slot': index, **item})

    if boosts and mode == 'strict':
        raise ConversionError('strict mode: boosts above 0 dB are not allowed: ' + '; '.join(boosts))
    notes += [f'WARNING: {boost} is a boost above 0 dB and was dropped.' for boost in boosts]
    if not filters:
        raise ConversionError('no usable filters are left'
                              + (' after dropping the boosts' if boosts else ' in the file'))
    count = sum('gain' in item for item in filters)
    if count > MAX_EQ_FILTERS:
        raise ConversionError(f'{count} EQ cuts are enabled, and at most {MAX_EQ_FILTERS} are allowed per speaker; '
                              'limit the number of filters in REW or AutoEQ')
    return filters, notes


def read_text(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except (OSError, ValueError) as error:
        raise ConversionError(f"cannot read the input file: {getattr(error, 'strerror', None) or error}") from None
    if len(data) > MAX_BYTES:
        raise ConversionError(f'the input file is larger than {MAX_BYTES} bytes')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ConversionError('the input file is not UTF-8 text') from None


# ---- building the configuration ------------------------------------------------------------------
def check_frequency(freq, sample_rate, name):
    if freq >= sample_rate / 2:
        raise ConversionError(f'{name}: {freq:g} Hz is not below half the sample rate of {sample_rate} Hz')


def eq_filters(filters, prefix, sample_rate):
    """The 'filters' table of CamillaDSP for the imported filters."""
    table = {}
    for item in filters:
        check_frequency(item['freq'], sample_rate, f"Filter {item['slot']}")
        # The last gate before the output, whatever the parser did. 'not <=' also catches NaN.
        if not item.get('gain', 0.0) <= 0:
            raise ConversionError(f"Filter {item['slot']}: refusing to write a gain above 0 dB")
        parameters = {key: item[key] for key in ('type', 'freq', 'q', 'gain') if key in item}
        table[f"{prefix}_{item['slot']}"] = {'type': 'Biquad', 'parameters': parameters}
    return table


def build_snippet(filters, *, channels=2, prefix='rew_peq', sample_rate=48000):
    """Only the filters and one pipeline step. Not safe on its own: it has no limiter."""
    table = eq_filters(filters, prefix, sample_rate)
    return {'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': list(range(channels)), 'names': list(table)}]}


def limiter(limiter_db):
    within(limiter_db, LIMITER_DB, 'limiter', ' dBFS')
    return {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': True}}


def devices(capture, playback, sample_rate):
    def device(channels, name):
        return {'type': 'Alsa', 'channels': channels, 'device': name, 'format': 'S32_LE'}
    return {'samplerate': sample_rate, 'chunksize': 1024,
            'capture': device(capture, 'hw:CAPTURE_PLACEHOLDER'),
            'playback': device(playback, 'hw:PLAYBACK_PLACEHOLDER')}


def build_standalone(filters, *, channels=2, prefix='rew_peq', sample_rate=48000, limiter_db=-1.0):
    """A complete profile: every input goes to the output with the same number, with EQ and a limiter."""
    table = eq_filters(filters, prefix, sample_rate)
    names = [*table, 'output_limiter']
    table['output_limiter'] = limiter(limiter_db)
    return {'devices': devices(channels, channels, sample_rate), 'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [channel], 'names': names} for channel in range(channels)]}


def build_biamp(filters, *, prefix='rew_peq', sample_rate=48000, limiter_db=-1.0,
                tweeter_hpf=2000.0, woofer_lpf=None):
    """A complete two-way profile for BIAMP_LABELS.

    The EQ comes before the split, so that woofer and tweeter get the same: REW measured the whole speaker.
    """
    woofer_lpf = tweeter_hpf if woofer_lpf is None else woofer_lpf
    within(tweeter_hpf, TWEETER_HPF_HZ, 'tweeter high-pass', ' Hz')
    within(woofer_lpf, WOOFER_LPF_HZ, 'woofer low-pass', ' Hz')
    check_frequency(tweeter_hpf, sample_rate, 'tweeter high-pass')
    check_frequency(woofer_lpf, sample_rate, 'woofer low-pass')
    table = eq_filters(filters, prefix, sample_rate)
    eq_names = list(table)
    for name, kind, freq in (('woofer_lowpass', 'LinkwitzRileyLowpass', woofer_lpf),
                             ('tweeter_highpass', 'LinkwitzRileyHighpass', tweeter_hpf)):
        table[name] = {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}
    table['output_limiter'] = limiter(limiter_db)
    mapping = [{'dest': dest, 'sources': [{'channel': dest // 2, 'gain': 0}]} for dest in range(4)]
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': eq_names},
                {'type': 'Mixer', 'name': 'stereo_to_biamp'}]
    for output, label in enumerate(BIAMP_LABELS):
        crossover = 'tweeter_highpass' if label in TWEETERS else 'woofer_lowpass'
        pipeline.append({'type': 'Filter', 'description': label, 'channels': [output],
                         'names': [crossover, 'output_limiter']})
    return {'devices': devices(2, 4, sample_rate), 'filters': table,
            'mixers': {'stereo_to_biamp': {'channels': {'in': 2, 'out': 4}, 'labels': BIAMP_LABELS,
                                           'mapping': mapping}},
            'pipeline': pipeline}


# ---- writing YAML --------------------------------------------------------------------------------
# Only what the dicts above need: maps, lists, text, numbers and booleans.
PLAIN = re.compile(r'[A-Za-z][A-Za-z0-9_]*')
RESERVED = {'true', 'false', 'yes', 'no', 'on', 'off', 'null', 'y', 'n'}


def scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):                    # never an exponent: some YAML readers take it for text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, int):
        return str(value)
    if PLAIN.fullmatch(value) and value.lower() not in RESERVED:
        return value
    return json.dumps(value)                        # a JSON string is a valid double-quoted YAML string


def yaml_lines(value, indent=0):
    """The lines of a map or of a list of maps, in block style; a list of scalars is written in one line."""
    pad = ' ' * indent
    if isinstance(value, list):
        for item in value:
            first, *rest = yaml_lines(item, indent + 2)
            yield f'{pad}- {first[indent + 2:]}'
            yield from rest
        return
    for key, item in value.items():
        if isinstance(item, dict) or isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            yield from yaml_lines(item, indent + 2)
        elif isinstance(item, list):
            yield f"{pad}{key}: [{', '.join(map(scalar, item))}]"
        else:
            yield f'{pad}{key}: {scalar(item)}'


SNIPPET_HEADER = """\
# SNIPPET, NOT SAFE ON ITS OWN: it has no limiter, no crossover and no tweeter protection.
# To use it, in a copy of a complete profile:
#   1. Copy the entries under 'filters:' into the 'filters:' of the profile.
#   2. Copy the names under 'pipeline:' into the step of each speaker, BEFORE its limiter.
#      Or insert the whole step before the steps that end with the limiter, and check its channels.
#   3. The limiter must stay the last filter of every output. Lint the finished profile.
"""
STANDALONE_HEADER = """\
# A starting point, not a tuned system. Before use:
#   1. Replace both device names, and set the format and channel counts of your interface.
#   2. Keep output_limiter as the last filter of every output, and never raise a gain above 0 dB.
#   3. Lint it again after every edit, and start with the amplifiers turned down.
"""
BIAMP_HEADER = """\
# WARNING: a swapped cable or a wrong channel order sends full bass to a tweeter and destroys it.
# Check the outputs with the tweeters disconnected first, and the crossover against their data sheet.
#   Output 0  woofer_left     Output 1  tweeter_left
#   Output 2  woofer_right    Output 3  tweeter_right
"""


def render_yaml(config, *, standalone, biamp=False):
    header = '# Made by convert_rew_peq_to_camilladsp.py from a parametric EQ text file. Cuts only.\n'
    header += (STANDALONE_HEADER if standalone else SNIPPET_HEADER) + (BIAMP_HEADER if biamp else '')
    return header + '\n'.join(yaml_lines(config)) + '\n'


# ---- lint ----------------------------------------------------------------------------------------
def lint(config, *, biamp=False):
    """(verdict, text) of garage_audio.dsp_linter for a complete configuration."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    try:
        from garage_audio import dsp_linter
    except ImportError as error:
        raise ConversionError(f'--lint needs a Garage Audio checkout around this script: {error}') from None
    options = {'speaker_mode': 'biamp', 'tweeter_channels': TWEETERS} if biamp else {}
    report = dsp_linter.lint_dsp_config(config, **options)
    if report['verdict'] == 'pass':
        return 'pass', 'Verdict: PASS'
    return report['verdict'], dsp_linter.format_report('check', report)


# ---- command line --------------------------------------------------------------------------------
def ranged(kind, limits, unit=''):
    """An argparse type: a number inside the limits. NaN and infinity are outside."""
    def convert(text):
        try:
            value = kind(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f'not a number: {text!a}') from None
        if not limits[0] <= value <= limits[1]:
            raise argparse.ArgumentTypeError(f'must be from {limits[0]:g} to {limits[1]:g}{unit}')
        return value
    return convert


def name_prefix(text):
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,31}', text, re.ASCII):
        raise argparse.ArgumentTypeError('must be 1 to 32 letters, digits or underscores, starting with a letter')
    return text


def arguments(argv):
    parser = argparse.ArgumentParser(
        description='Convert a REW "Generic" or AutoEQ parametric EQ text file to CamillaDSP YAML, cuts only.',
        epilog='Notes, warnings and the lint verdict go to stderr. Nothing is played or applied.')
    parser.add_argument('input', help='the exported text file')
    parser.add_argument('--mode', choices=('drop-boosts', 'strict'), default='drop-boosts',
                        help='leave out boosts with a warning (default), or refuse a file that has one')
    parser.add_argument('--standalone', action='store_true',
                        help='write a complete profile with a limiter on every output, not a snippet')
    parser.add_argument('--biamp', action='store_true',
                        help='write a complete profile for two-way speakers with an amplifier for each driver')
    parser.add_argument('--channels', type=ranged(int, (1, MAX_CHANNELS)), metavar='N',
                        help='outputs that get the EQ (default: 2); not with --biamp')
    parser.add_argument('--limiter-db', type=ranged(float, LIMITER_DB, ' dBFS'), default=-1.0, metavar='DB',
                        help='limiter of a complete profile, -12 to -0.1 dBFS (default: -1)')
    parser.add_argument('--tweeter-hpf', type=ranged(float, TWEETER_HPF_HZ, ' Hz'), metavar='HZ',
                        help='with --biamp: high-pass of the tweeters, 800 to 8000 Hz (default: 2000)')
    parser.add_argument('--woofer-lpf', type=ranged(float, WOOFER_LPF_HZ, ' Hz'), metavar='HZ',
                        help='with --biamp: low-pass of the woofers (default: the same as --tweeter-hpf)')
    parser.add_argument('--prefix', type=name_prefix, default='rew_peq', metavar='NAME',
                        help='start of the filter names (default: rew_peq)')
    parser.add_argument('--sample-rate', type=ranged(int, SAMPLE_RATE_HZ, ' Hz'), default=48000, metavar='HZ',
                        help='default: 48000')
    parser.add_argument('--format', choices=('yaml', 'json'), default='yaml',
                        help='json is for the linter and the MCP tools, and only for a complete profile')
    parser.add_argument('--lint', action='store_true',
                        help='check the complete profile with garage_audio.dsp_linter; write nothing if it fails')
    parser.add_argument('--output', metavar='PATH', help='a new file; an existing one is not replaced (default: stdout)')
    args = parser.parse_args(argv)

    args.standalone = args.standalone or args.biamp
    if args.biamp and args.channels is not None:
        parser.error('--channels cannot be used with --biamp, which always has 4 outputs')
    if not args.biamp and (args.tweeter_hpf is not None or args.woofer_lpf is not None):
        parser.error('--tweeter-hpf and --woofer-lpf need --biamp')
    if args.lint and not args.standalone:
        parser.error('--lint needs --standalone or --biamp: a snippet has no limiter and cannot pass')
    if args.format == 'json' and not args.standalone:
        parser.error('--format json needs --standalone or --biamp')
    return args


def convert(args):
    filters, notes = parse(read_text(args.input), args.mode)
    for line in notes:
        note(line)
    common = {'prefix': args.prefix, 'sample_rate': args.sample_rate}
    channels = args.channels or 2
    if args.biamp:
        config = build_biamp(filters, limiter_db=args.limiter_db, tweeter_hpf=args.tweeter_hpf or 2000.0,
                             woofer_lpf=args.woofer_lpf, **common)
    elif args.standalone:
        config = build_standalone(filters, channels=channels, limiter_db=args.limiter_db, **common)
    else:
        config = build_snippet(filters, channels=channels, **common)

    if args.lint:                                   # before anything is written
        verdict, text = lint(config, biamp=args.biamp)
        note(text)
        if verdict == 'fail':
            raise ConversionError('the linter refuses this profile; nothing was written')
    result = (json.dumps(config, indent=2, allow_nan=False) + '\n' if args.format == 'json'
              else render_yaml(config, standalone=args.standalone, biamp=args.biamp))
    if args.output is None:
        sys.stdout.write(result)
        return
    try:
        with open(args.output, 'x', encoding='utf-8') as file:     # never replaces a profile
            file.write(result)
    except (OSError, ValueError) as error:
        raise ConversionError(
            f"cannot write the output file: {getattr(error, 'strerror', None) or error}") from None


def main(argv=None):
    args = arguments(argv)
    try:
        convert(args)
    except ConversionError as error:
        note(f'Error: {error}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
