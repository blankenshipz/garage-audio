"""Bounded text imports and electrical-only profile previews. No acoustic claims."""
import argparse
import cmath
import hashlib
import math
import re
import sys
from .profile import validate

MAX_TEXT = 262144

# ASCII only: float() alone would also accept "2_0" and non-ASCII digits.
NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')
NON_FINITE = re.compile(r'[+-]?(?:nan|inf|infinity)', re.I | re.A)
HEADER = re.compile(
    r'^(?:"?Sens Factor\s*=|Sensitivity\s+|SPL Meter Calibration data$|(?:Frequency|Freq)(?:\s|\(|,)|(?:Microphone|Mic|Soundcard) calibration(?: data)?$)', re.I)

def _starts_like_data(line):
    # Wider than NUMBER on purpose: a row with non-ASCII digits, a leading decimal comma
    # or a non-finite value must be read or refused, never skipped as a header.
    first = line[0]
    return (first in '+-.' or first.isdecimal() or (first == ',' and line[1:2].isdecimal())
            or NON_FINITE.fullmatch(re.split(r'[\s,;]+', line)[0]) is not None)

def _fields(line, decimal_comma):
    if line[-1] in ',;':
        line = line[:-1].rstrip()
    if decimal_comma:
        return re.split(r'[\s;]+', re.sub(r',(?=[0-9])', '.', line))
    return re.split(r'[\s,;]+', line)

def _is_row(fields):
    return len(fields) in (2, 3) and all(NUMBER.fullmatch(field) for field in fields)

def _needs_decimal_comma(line):
    # "20,5;75" also splits into three plain numbers, but a semicolon next to a comma
    # means that the comma is the decimal point.
    return (',' in line and _is_row(_fields(line, True))
            and (';' in line.rstrip(',;') or not _is_row(_fields(line, False))))

def _split_lines(text):
    """Return (numbered data lines, headers, whether the file uses decimal commas)."""
    rows = []
    headers = []
    # Preserve submitted text (including BOM) for provenance; remove prefix only
    # from the parsing view, so a BOM before the first numeric row loses no data.
    for number, line in enumerate(text.removeprefix('\ufeff').splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if (line.startswith(('*','#',';','//','"','!')) or HEADER.match(line)
                or (not rows and not _starts_like_data(line))):
            headers.append(line[:512])
        else:
            rows.append((number, line))
    return rows, headers, any(_needs_decimal_comma(line) for _, line in rows)

def parse(text, kind):
    if kind not in ('rew-response', 'mic-calibration'):
        raise ValueError('supported formats: rew-response, mic-calibration')
    if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_TEXT or '\x00' in text:
        raise ValueError('invalid or oversized UTF-8 text')
    rows, headers, decimal_comma = _split_lines(text)
    points = []
    for number, line in rows:
        def refuse(reason):
            raise ValueError(f'{reason} (line {number})')
        fields = _fields(line, decimal_comma)
        if len(fields) not in (2, 3):
            refuse('expected frequency, dB, optional phase')
        if not all(NUMBER.fullmatch(v) or NON_FINITE.fullmatch(v) for v in fields):
            refuse('malformed number')
        values = list(map(float, fields))
        if not all(math.isfinite(v) for v in values):
            refuse('non-finite measurement')
        f, db = values[:2]
        if not 0 < f <= 192000 or not -300 <= db <= 300:
            refuse('measurement outside supported range')
        if points and f <= points[-1]['frequency_hz']:
            refuse('frequencies must be strictly increasing')
        point = {'frequency_hz': f, 'db': db}
        if len(values) == 3:
            if abs(values[2]) > 360000:
                refuse('phase outside supported range')
            point['phase_deg'] = values[2]
        points.append(point)
        if len(points) > 20000:
            refuse('too many measurement points')
    if len(points) < 2:
        raise ValueError('at least two numeric rows required')
    return {'format': kind, 'points': points, 'headers': headers[:100],
            'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
            'interpretation': 'measured response' if kind == 'rew-response' else 'microphone response; not an acoustic measurement',
            'calibration_applied': False}

def metadata(value):
    if not isinstance(value, dict) or set(value) - {'room','position','channel','profile','sample_rate','orientation','timing_reference','notes','source','calibration_sha256','calibration_applied','microphone_serial','timing_quality','clock_drift_ppm'}:
        raise ValueError('invalid metadata fields')
    for key, item in value.items():
        if key == 'sample_rate':
            if type(item) is not int or item not in (44100,48000,88200,96000,176400,192000):
                raise ValueError('unsupported sample rate')
        elif key == 'calibration_applied':
            if type(item) is not bool: raise ValueError('calibration status must be boolean')
        elif key == 'clock_drift_ppm':
            if type(item) not in (int,float) or not math.isfinite(item) or abs(item)>1000: raise ValueError('invalid clock drift')
        elif not isinstance(item, str) or len(item) > 2000:
            raise ValueError('metadata must be bounded text')
        if key == 'channel' and item not in ('left','right','sub','combined','unknown'):
            raise ValueError('unknown channel')
        if key == 'orientation' and item not in ('0','90','unknown'):
            raise ValueError('orientation must be 0, 90 or unknown')
    return dict(value)

def preview(profile):
    p = validate(profile)
    result = {}
    for label, channel in p['channels'].items():
        points = []
        for i in range(241):
            f = 20 * (1000 ** (i / 240))
            # Digital LR4 = two identical second-order Butterworth sections.
            w = 2 * math.pi * f / 48000
            wc = 2 * math.pi * p['crossover_hz'] / 48000
            alpha = math.sin(wc) / math.sqrt(2)
            c = math.cos(wc)
            b = ((1-c)/2, 1-c, (1-c)/2) if label == 'sub' else ((1+c)/2, -(1+c), (1+c)/2)
            a = (1+alpha, -2*c, 1-alpha)
            z = cmath.exp(-1j*w)
            h = ((b[0]+b[1]*z+b[2]*z*z)/(a[0]+a[1]*z+a[2]*z*z)) ** 2
            if not p['peq_bypass']:
                for eq in channel['peq']:
                    we = 2*math.pi*eq['freq']/48000
                    A = 10**(eq['gain']/40)
                    al = math.sin(we)/(2*eq['q'])
                    ce = math.cos(we)
                    h *= ((1+al*A)-2*ce*z+(1-al*A)*z*z)/((1+al/A)-2*ce*z+(1-al/A)*z*z)
            gain = -6 + channel['gain'] + (p['sub_trim'] if label == 'sub' else 0)
            db = max(-300, 20*math.log10(max(abs(h),1e-15))+gain)
            points.append({'frequency_hz': f, 'db': db})
        result[label] = {'points': points, 'muted': channel['mute'], 'delay_ms':channel['delay_ms'], 'invert':channel['invert']}
    return {'kind':'electrical-only', 'sample_rate':48000, 'channels':result,
            'includes':'LR4 crossover, channel gain, sub trim, PEQ and -6 dB headroom; excludes master gain, summing and room/speaker/microphone',
            'acoustic_prediction':False, 'measured':False}

def _check(raw, kind):
    """Return a summary of the file content, or raise ValueError with the refusal reason."""
    # Size first: a bounded read may end inside a character.
    if len(raw) > MAX_TEXT:
        raise ValueError(f'file is larger than {MAX_TEXT} bytes')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as error:
        number = len((raw[:error.start].decode('utf-8') + '.').splitlines())
        raise ValueError(f'not UTF-8 text (line {number})') from None
    points = parse(text, kind)['points']
    decimal_comma = _split_lines(text)[2]
    return (f'format: {kind}\npoints: {len(points)}\n'
            f"frequency range: {points[0]['frequency_hz']} to {points[-1]['frequency_hz']} Hz\n"
            f"decimal comma: {'yes' if decimal_comma else 'no'}")

def main(argv=None):
    """Exit status: 0 accepted, 1 refused, 2 usage error or unreadable file."""
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.calibration', allow_abbrev=False,
        description='Check whether a measurement or calibration text file can be imported. Writes nothing.')
    parser.add_argument('--check', metavar='FILE', required=True)
    parser.add_argument('--format', choices=('rew-response', 'mic-calibration'), default='rew-response')
    args = parser.parse_args(argv)
    try:
        with open(args.check, 'rb') as source:
            raw = source.read(MAX_TEXT + 1)
    except OSError as error:
        print(f'cannot read file: {error.strerror}', file=sys.stderr)
        return 2
    try:
        print(_check(raw, args.format))
    except ValueError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
