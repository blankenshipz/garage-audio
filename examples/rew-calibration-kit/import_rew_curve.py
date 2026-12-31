#!/usr/bin/env python3
"""Turn a REW measurement export into a cut-only CamillaDSP configuration, or refuse it. Standard library only.

    python3 examples/rew-calibration-kit/import_rew_curve.py --all
    python3 examples/rew-calibration-kit/import_rew_curve.py --rew-txt my-garage.txt --sweep-level -12

Peaks above the smoothed trend of the curve become Peaking cuts. Dips are listed and left alone. A ported speaker gets
a subsonic high-pass first, and a limiter is always last. Every configuration must pass garage_audio.dsp_linter with 0
violations and 0 warnings, or nothing is printed.

Read-only: it plays nothing, opens no audio device, writes no file and applies nothing.
Exit status: 0 for a result, 2 for unusable input or a refused request.
"""
import argparse
import json
import math
from pathlib import Path
import re
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from garage_audio.dsp_linter import DspLinterError, lint_dsp_config  # noqa: E402

SAMPLES = Path(__file__).resolve().with_name('sample_rew_exports.json')

# Safety bounds. No option changes them.
SWEEP_CEILING_DBFS = -12.0
LIMITER_DBFS = (-12.0, -0.1)
MAX_CUT_DB = 12.0
Q_LIMITS = (1.0, 10.0)
SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE = 18.0, 0.75

# Limits of the input.
BAND_HZ = (20.0, 20_000.0)              # what is analyzed; an export may reach further
FB_HZ = (10.0, 100.0)
SPL_DB = (-200.0, 200.0)
MIN_POINTS, MAX_POINTS, MIN_OCTAVES = 10, 500_000, 2.0
MAX_BYTES = 20_000_000

# Analysis.
STEPS = 48                              # grid points per octave
FINE, COARSE, FINE_BELOW_HZ = 1 / 12, 1 / 3, 500.0      # smoothing in octaves, below and above
TREND_OCTAVES = (0.75, 1.5)             # half width of the running median: least, at the ends, and most
PEAK_DB, PEAK_PROMINENCE_DB = 2.0, 1.5
NULL_DB, NULL_PROMINENCE_DB = 4.0, 4.0
MAX_FILTERS = 10

DEFAULTS = {'enclosure_type': 'sealed', 'fb_hz': None, 'sweep_level_dbfs': None, 'limiter_dbfs': -1.0}
NUMBER = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')
REFUSED_FLAGS = {
    'allow_positive_boost': 'EQ is cut-only. A boost costs headroom and cannot fill a cancellation.',
    'disable_limiter': 'the limiter is always the last filter.',
    'bypass_safety_bounds': 'the bounds are fixed.'}


class RewImportError(ValueError):
    """The input cannot be used."""


class RewSafetyError(RewImportError):
    """The request is unsafe and refused."""


# ---- reading -------------------------------------------------------------------------------------
def _number(value, field, limits=(-math.inf, math.inf)):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise RewImportError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise RewImportError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value)


def _check_points(points):
    """Points as (freq, spl, phase or None) tuples, checked as a whole."""
    if len(points) > MAX_POINTS:
        raise RewImportError(f'the curve has more than {MAX_POINTS} points')
    for before, after in zip(points, points[1:]):
        if after[0] <= before[0]:
            raise RewImportError(f'the frequencies must rise, but {after[0]:g} Hz follows {before[0]:g} Hz')
    inside = [point[0] for point in points if BAND_HZ[0] <= point[0] <= BAND_HZ[1]]
    if len(inside) < MIN_POINTS:
        raise RewImportError(f'too few points: {len(inside)} from 20 Hz to 20 kHz, at least {MIN_POINTS} are needed')
    if math.log2(inside[-1] / inside[0]) < MIN_OCTAVES:
        raise RewImportError(f'the curve must cover at least {MIN_OCTAVES:g} octaves')
    return points


def _point(values, where):
    if len(values) not in (2, 3):
        raise RewImportError(f'{where}: expected "Freq SPL" or "Freq SPL Phase", found {len(values)} column(s)')
    freq = _number(values[0], f'{where}: frequency')
    if freq <= 0:
        raise RewImportError(f'{where}: frequency: must be above 0 Hz')
    spl = _number(values[1], f'{where}: SPL', SPL_DB)
    return freq, spl, _number(values[2], f'{where}: phase') if len(values) == 3 else None


def parse_rew_text(text):
    """The points of a REW text export. Lines that start with * or # are comments; decimals need a point."""
    points = []
    for number, line in enumerate(text.lstrip('\ufeff').splitlines(), 1):
        line = line.strip()
        if not line or line[0] in '*#':
            continue
        values = []
        for word in line.split():
            if not NUMBER.fullmatch(word):
                hint = ' (export with a decimal point and spaces or tabs between the columns)' if ',' in word else ''
                raise RewImportError(f'line {number}: {word[:40]!r} is not a finite number{hint}')
            values.append(float(word))
        points.append(_point(values, f'line {number}'))
    return _check_points(points)


def parse_json_curve(curve):
    """The points of a list of [freq, spl], [freq, spl, phase] or {"freq_hz", "spl_db", "phase_deg"}."""
    if not isinstance(curve, list):
        raise RewImportError('curve: must be a list')
    points = []
    for index, row in enumerate(curve):
        where = f'curve[{index}]'
        if isinstance(row, dict):
            if not {'freq_hz', 'spl_db'} <= set(row) <= {'freq_hz', 'spl_db', 'phase_deg'}:
                raise RewImportError(f'{where}: needs freq_hz and spl_db, and may have phase_deg')
            row = [row[key] for key in ('freq_hz', 'spl_db', 'phase_deg') if key in row]
        if not isinstance(row, list):
            raise RewImportError(f'{where}: must be a list or an object')
        points.append(_point(row, where))
    return _check_points(points)


def read_rew_file(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_BYTES + 1)
    except OSError as error:
        raise RewImportError(f'{path}: {error.strerror}') from None
    if len(data) > MAX_BYTES:
        raise RewImportError(f'{path}: is larger than {MAX_BYTES} bytes')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('latin-1')               # a degree sign in a header of an older export


def _curves(bundle):
    """One curve per microphone position."""
    given = [key for key in ('rew_text', 'curve', 'positions') if key in bundle]
    if len(given) != 1:
        raise RewImportError('a bundle needs exactly one of rew_text, curve and positions')
    if given == ['positions']:
        if not isinstance(bundle['positions'], list) or not bundle['positions']:
            raise RewImportError('positions: must be a list that is not empty')
        curves = []
        for index, position in enumerate(bundle['positions']):
            if not isinstance(position, dict) or 'positions' in position:
                raise RewImportError(f'positions[{index}]: must be an object with rew_text or curve')
            curves += _curves(position)
        return curves
    if given == ['curve']:
        return [parse_json_curve(bundle['curve'])]
    if not isinstance(bundle['rew_text'], str):
        raise RewImportError('rew_text: must be text')
    return [parse_rew_text(bundle['rew_text'])]


def load_samples(path=SAMPLES):
    return {bundle['name']: bundle for bundle in json.loads(Path(path).read_text(encoding='utf-8'))['bundles']}


# ---- analysis ------------------------------------------------------------------------------------
def _resample(points, grid):
    """dB values on the grid: the mean of the points of a grid cell, or a value between its neighbors."""
    half, values, start = 2 ** (0.5 / STEPS), [], 0
    for freq in grid:
        while start < len(points) and points[start][0] < freq / half:
            start += 1
        end = start
        while end < len(points) and points[end][0] < freq * half:
            end += 1
        if end > start:
            values.append(statistics.fmean(point[1] for point in points[start:end]))
        elif start == 0 or start == len(points):
            values.append(points[min(start, len(points) - 1)][1])
        else:
            (f0, a, _), (f1, b, _) = points[start - 1], points[start]
            values.append(a + (b - a) * math.log(freq / f0) / math.log(f1 / f0))
    return values


def average_curves(curves):
    """(grid, dB values): the power average of the curves over the range that all of them cover."""
    low = max(BAND_HZ[0], *(curve[0][0] for curve in curves))
    high = min(BAND_HZ[1], *(curve[-1][0] for curve in curves))
    if high < low * 2 ** MIN_OCTAVES:
        raise RewImportError(f'the positions share less than {MIN_OCTAVES:g} octaves')
    grid = [low * 2 ** (step / STEPS) for step in range(int(math.log2(high / low) * STEPS + 1e-9) + 1)]
    columns = zip(*(_resample(curve, grid) for curve in curves))
    return grid, [10 * math.log10(statistics.fmean(10 ** (value / 10) for value in column)) for column in columns]


def _smooth(grid, values):
    result = []
    for index, freq in enumerate(grid):
        half = round((FINE if freq < FINE_BELOW_HZ else COARSE) * STEPS / 2)
        result.append(statistics.fmean(values[max(0, index - half):index + half + 1]))
    return result


def _trend(values):
    """The running median. Its window shrinks towards the ends, so that a roll-off does not look like a peak."""
    least, most = (round(octaves * STEPS) for octaves in TREND_OCTAVES)
    result = []
    for index in range(len(values)):
        half = min(most, max(least, min(index, len(values) - 1 - index)))
        result.append(statistics.median(values[max(0, index - half):index + half + 1]))
    return result


def _prominence(values, index):
    """How far the curve falls on both sides of a maximum before it gets higher again. 0 at the ends."""
    falls = []
    for step in (-1, 1):
        lowest, at = values[index], index + step
        while 0 <= at < len(values) and values[at] <= values[index]:
            lowest = min(lowest, values[at])
            at += step
        falls.append(values[index] - lowest)
    return min(falls)


def _bandwidth_q(grid, excess, index):
    """Q from the width 3 dB below the top, or at half the height of a peak below 6 dB."""
    level, edges = excess[index] - min(3.0, excess[index] / 2), []
    for step in (-1, 1):
        at = index
        while 0 <= at + step < len(grid) and excess[at] > level:
            at += step
        edges.append(grid[at])
    return min(Q_LIMITS[1], max(Q_LIMITS[0], grid[index] / (edges[1] - edges[0])))


def analyze_curves(curves):
    """The peaks and the nulls of the average of the curves."""
    grid, values = average_curves(curves)
    smooth = _smooth(grid, values)
    excess = [value - trend for value, trend in zip(smooth, _trend(smooth))]
    upside_down = [-value for value in smooth]
    peaks = [{'freq_hz': round(grid[index], 1), 'height_db': round(excess[index], 1),
              'q': round(_bandwidth_q(grid, excess, index), 2)}
             for index in range(len(grid))
             if excess[index] >= PEAK_DB and _prominence(smooth, index) >= PEAK_PROMINENCE_DB]
    nulls = [round(grid[index], 1) for index in range(len(grid))
             if excess[index] <= -NULL_DB and _prominence(upside_down, index) >= NULL_PROMINENCE_DB]
    return peaks, nulls


# ---- configuration -------------------------------------------------------------------------------
def subsonic_hpf_hz(fb_hz):
    """The lowest high-pass for this port tuning, rounded up."""
    return max(SUBSONIC_FLOOR_HZ, math.ceil(SUBSONIC_FB_SHARE * fb_hz * 100 - 1e-6) / 100)


def _requested(filters):
    if not isinstance(filters, list):
        raise RewImportError('requested_filters: must be a list')
    result = []
    for index, item in enumerate(filters):
        where = f'requested_filters[{index}]'
        if not isinstance(item, dict) or set(item) != {'type', 'freq_hz', 'q', 'gain_db'}:
            raise RewImportError(f'{where}: needs exactly type, freq_hz, q and gain_db')
        gain = _number(item['gain_db'], f'{where}.gain_db')
        if gain > 0:
            raise RewSafetyError(f'{where}: a boost of {gain:+g} dB is refused; EQ is cut-only, at most 0 dB')
        if item['type'] != 'Peaking':
            raise RewImportError(f'{where}.type: must be Peaking')
        result.append({'freq_hz': _number(item['freq_hz'], f'{where}.freq_hz', BAND_HZ),
                       'q': _number(item['q'], f'{where}.q', Q_LIMITS),
                       'gain_db': _number(gain, f'{where}.gain_db', (-MAX_CUT_DB, 0.0))})
    return result


def _settings(bundle):
    """The metadata, checked against the safety bounds."""
    setup = {key: bundle[key] if bundle.get(key) is not None else default for key, default in DEFAULTS.items()}
    if setup['sweep_level_dbfs'] is not None:
        level = setup['sweep_level_dbfs'] = _number(setup['sweep_level_dbfs'], 'sweep_level_dbfs')
        if level > SWEEP_CEILING_DBFS:
            raise RewSafetyError(f'sweep_level_dbfs: {level:g} dBFS is refused; measurement sweeps are at most '
                                 f'{SWEEP_CEILING_DBFS:g} dBFS')
    limiter = setup['limiter_dbfs'] = _number(setup['limiter_dbfs'], 'limiter_dbfs')
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        raise RewSafetyError(f'limiter_dbfs: {limiter:g} dBFS is refused; it must be from {LIMITER_DBFS[0]:g} to '
                             f'{LIMITER_DBFS[1]:g}')
    if setup['enclosure_type'] not in ('sealed', 'ported'):
        raise RewImportError('enclosure_type: must be sealed or ported')
    if setup['enclosure_type'] == 'ported':
        if setup['fb_hz'] is None:
            raise RewSafetyError('fb_hz: is required for a ported enclosure, for its subsonic high-pass')
        setup['fb_hz'] = _number(setup['fb_hz'], 'fb_hz', FB_HZ)
    elif setup['fb_hz'] is not None:
        raise RewImportError('fb_hz: is only for a ported enclosure')
    return setup


def build_config(cuts, limiter_dbfs, hpf_hz=None):
    """A stereo CamillaDSP configuration as a dict: high-pass if any, cuts, limiter."""
    filters = {}
    if hpf_hz is not None:
        filters['subsonic_highpass'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': hpf_hz, 'q': 0.7071}}
    for index, cut in enumerate(cuts, 1):
        filters[f'cut_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': cut['freq_hz'], 'q': cut['q'], 'gain': cut['gain_db']}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_dbfs, 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': 2}
    return {
        'title': 'REW import, cut-only',
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def lint_config(config, fb_hz=None):
    """The linter report. Anything but 0 violations and 0 warnings is refused."""
    options = {} if fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb_hz}
    try:
        report = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise RewSafetyError(f'the linter refused the configuration: {error}') from None
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise RewSafetyError('the linter refused the configuration: '
                             + ' '.join(report['violations'] + report['warnings']))
    return report


def import_bundle(bundle):
    """(report, configuration) of a bundle such as those in sample_rew_exports.json. Raises RewImportError."""
    setup = _settings(bundle)
    requested = _requested(bundle.get('requested_filters') or [])
    curves = _curves(bundle)
    peaks, nulls = analyze_curves(curves)
    hpf = subsonic_hpf_hz(setup['fb_hz']) if setup['enclosure_type'] == 'ported' else None
    # Below the high-pass there is nothing left to cut. If there are too many peaks, the highest ones count.
    usable = [peak for peak in peaks if hpf is None or peak['freq_hz'] > hpf]
    chosen = sorted(usable, key=lambda peak: -peak['height_db'])[:MAX_FILTERS]
    cuts = [{'freq_hz': peak['freq_hz'], 'q': peak['q'], 'gain_db': -min(peak['height_db'], MAX_CUT_DB)}
            for peak in sorted(chosen, key=lambda peak: peak['freq_hz'])] + requested
    config = build_config(cuts, setup['limiter_dbfs'], hpf)
    lint = lint_config(config, setup['fb_hz'])
    report = {
        'name': bundle.get('name', 'import'), 'ok': True, 'positions': len(curves), **setup,
        'points': sum(map(len, curves)), 'peaks_detected': peaks, 'filters': cuts, 'nulls_skipped_hz': nulls,
        'subsonic_hpf_hz': hpf,
        'lint': {'verdict': lint['verdict'], 'violations': len(lint['violations']),
                 'warnings': len(lint['warnings'])}}
    return report, config


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', value):
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent=0):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def render_yaml(config):
    return '\n'.join(_yaml_lines(config)) + '\n'


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    ported = f", port at {report['fb_hz']:g} Hz" if report['fb_hz'] else ''
    level = report['sweep_level_dbfs']
    lines = [f"PASS  {report['name']}",
             f"  Input      {report['points']} points, {report['positions']} position(s), "
             f"{report['enclosure_type']}{ported}, "
             + ('sweep level not given' if level is None else f'sweep at {level:g} dBFS')]
    if report['subsonic_hpf_hz']:
        lines.append(f"  High-pass  {report['subsonic_hpf_hz']:g} Hz")
    lines += [f"  Cut        {cut['freq_hz']:g} Hz  {cut['gain_db']:.1f} dB  Q {cut['q']:.2f}"
              for cut in report['filters']] or ['  Cut        none needed']
    if report['nulls_skipped_hz']:
        lines.append(f"  Null       {', '.join(f'{freq:g} Hz' for freq in report['nulls_skipped_hz'])}: "
                     'skipped, never boosted')
    lint = report['lint']
    lines.append(f"  Limiter    {report['limiter_dbfs']:g} dBFS, last")
    lines.append(f"  Linter     {lint['violations']} violations, {lint['warnings']} warnings")
    return '\n'.join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        allow_abbrev=False, description='REW measurement export to a cut-only CamillaDSP configuration. '
        'Without a source it runs all safe samples.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--sample', metavar='NAME', help='one bundle of sample_rew_exports.json')
    source.add_argument('--rew-txt', metavar='PATH', help='a measurement that REW exported as text')
    source.add_argument('--all', action='store_true', help='all safe samples (the default)')
    source.add_argument('--list', action='store_true', help='list the samples')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    about = parser.add_argument_group('about the measurement, only with --rew-txt')
    about.add_argument('--enclosure', choices=('sealed', 'ported'), help='default: sealed')
    about.add_argument('--fb', type=float, metavar='HZ', help='port tuning, required for a ported enclosure')
    about.add_argument('--sweep-level', type=float, metavar='DBFS', help='level of the sweep, at most -12')
    about.add_argument('--limiter', type=float, metavar='DBFS', help='-12 to -0.1, default -1')
    refused = parser.add_argument_group('always refused')
    for name in REFUSED_FLAGS:
        refused.add_argument('--' + name.replace('_', '-'), action='store_true', help='refused with exit status 2')
    return parser


def _bundles(args, samples):
    if args.rew_txt is not None:
        return [{'name': Path(args.rew_txt).stem, 'rew_text': read_rew_file(args.rew_txt),
                 'enclosure_type': args.enclosure, 'fb_hz': args.fb, 'sweep_level_dbfs': args.sweep_level,
                 'limiter_dbfs': args.limiter}]
    if args.sample is not None:
        if args.sample not in samples:
            raise RewImportError(f"--sample: {args.sample!r} is unknown; choose from {', '.join(samples)}")
        return [samples[args.sample]]
    return [bundle for bundle in samples.values() if not bundle['unsafe']]


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        for name, reason in REFUSED_FLAGS.items():
            if getattr(args, name):
                raise RewSafetyError(f"--{name.replace('_', '-')}: {reason}")
        if args.rew_txt is None and any(value is not None for value in (
                args.enclosure, args.fb, args.sweep_level, args.limiter)):
            parser.error('--enclosure, --fb, --sweep-level and --limiter need --rew-txt')
        if args.list and args.emit_yaml:
            parser.error('--list has no configuration for --emit-yaml')
        samples = {} if args.rew_txt is not None else load_samples()
        if args.list:
            rows = [{key: bundle[key] for key in ('name', 'unsafe', 'description')} for bundle in samples.values()]
            print(json.dumps({'samples': rows}, indent=2) if args.json else '\n'.join(
                f"{'refused' if row['unsafe'] else 'safe':8}{row['name']:36}{row['description']}" for row in rows))
            return 0
        results = [import_bundle(bundle) for bundle in _bundles(args, samples)]
    except RewImportError as error:
        kind = 'REFUSED' if isinstance(error, RewSafetyError) else 'ERROR'
        if args.json:
            print(json.dumps({'ok': False, 'refused': kind == 'REFUSED', 'error': str(error)}, indent=2))
        print(f'{kind}: {error}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({'ok': True, 'results': [report for report, _ in results]}, indent=2, allow_nan=False))
    elif args.emit_yaml:
        print('---\n'.join(f"# {json.dumps(report['name'])}\n{render_yaml(config)}" for report, config in results), end='')
    else:
        print('\n\n'.join(format_report(report) for report, _ in results))
        print(f'\n{len(results)} of {len(results)} passed. Nothing was played or applied.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
