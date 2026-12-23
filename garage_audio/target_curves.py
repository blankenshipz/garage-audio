"""Reference target curves, a store for custom ones, and a deterministic cut-only PEQ plan (stdlib only).

A curve is a list of points ``{freq_hz, db}``, linear in log10 frequency between them and level outside them.
``synthesize_cut_only_peq`` compares a measurement with a curve and returns peaking filters that lower the
peaks. It never boosts: a dip stays a dip. Nothing here plays sound, reads a device or applies a filter; the
result is a plan, and whatever applies it goes through its own checks.

Custom curves live in one private file, ``target-curves.json`` in the state directory, replaced as a whole.
A file that is not valid is reported and left alone, never overwritten.

Not to be confused with ``target_curve`` (singular), the straight tilt of the offline fit.
"""
import bisect
import cmath
import copy
import json
import math
import os
import re
import stat
import statistics

from . import private_records
from .dsp_snapshots import _refused_character
from .profile_bundles import _part
from .source_routing import RoutingError, _directory, _lock, _private

FILE_NAME, SCHEMA_VERSION = 'target-curves.json', 1
MAX_CURVES, MAX_POINTS = 32, 256
MAX_STORE_BYTES, MAX_CURVE_BYTES, MAX_MEASUREMENT_BYTES = 2 * 1024 * 1024, 256 * 1024, 4 * 1024 * 1024
MAX_NAME, MAX_DESCRIPTION = 120, 500
CURVE_ID = re.compile('[a-z0-9][a-z0-9_-]{0,63}')
CURVE_FIELDS, POINT_FIELDS = ('id', 'name', 'description', 'points'), ('freq_hz', 'db')
FREQ_HZ, TARGET_DB = (20.0, 20000.0), (-18.0, 12.0)

GAIN_DB, Q = (-12.0, 0.0), (0.5, 10.0)      # hard limits of every band
MAX_BANDS = 16
TWEETER_FLOOR_HZ = 800.0                    # the lowest tweeter floor that is accepted
SAMPLE_RATE_HZ = (44100, 192000)            # half of the lowest is above 20 kHz
MIN_PEAK_DB = (0.1, 24.0)
ALIGN_HZ = (200.0, 2000.0)
MAX_MEASUREMENT_POINTS, MAX_LEVEL_DB, MAX_MEASURED_HZ = 20000, 1000.0, 1_000_000.0
MAX_REJECTED = 64                           # peaks given up on before the search ends; bounds the work

# Trouble with a file or the state directory, or a bug, rather than with what was asked for.
RUNTIME_CODES = frozenset({'store_unreadable', 'state_busy', 'file_unreadable', 'storage_failed',
                           'safety_violation'})


class TargetCurveError(ValueError):
    """A refusal with a stable ``code``. The message never repeats a private value."""

    def __init__(self, message, code='invalid_curve'):
        super().__init__(message)
        self.code = code


def _curve(identifier, name, description, *points):
    return {'id': identifier, 'name': name, 'description': description,
            'points': [{'freq_hz': float(freq), 'db': float(db)} for freq, db in points]}


BUILTIN_CURVES = (
    _curve('flat-reference', 'Flat reference', 'The same level from 20 Hz to 20 kHz.',
           (20, 0), (20000, 0)),
    _curve('harman-garage', 'Harman-style garage',
           'A gentle 4 dB bass shelf below about 120 Hz that slopes smoothly to -2 dB at 20 kHz.',
           (20, 4), (70, 4), (120, 3.4), (200, 1.8), (350, 0.7), (600, 0.2), (1000, 0), (2000, -0.3),
           (5000, -0.9), (10000, -1.4), (20000, -2)),
    _curve('warm-low-volume', 'Warm at low volume',
           'A little more bass and presence for quiet listening, inspired by the equal-loudness contours.',
           (20, 5), (50, 4.4), (100, 3), (200, 1.4), (400, 0.4), (1000, 0), (2000, 0.3), (4000, 1), (8000, 1.5),
           (12000, 1.5), (20000, 1)),
    _curve('voice-clarity', 'Voice clarity',
           'A roll-off below 80 Hz against rumble, and a clean, level midrange for speech.',
           (20, -12), (30, -8), (45, -4), (60, -1.7), (80, -0.3), (100, 0), (8000, 0), (20000, -1)),
    _curve('late-night-tamed', 'Late night, tamed bass',
           'A smooth roll-off below 100 Hz, so that less bass travels through walls.',
           (20, -10), (30, -7.5), (45, -4.7), (65, -2.2), (85, -0.7), (100, 0), (20000, 0)),
)
BUILTIN_IDS = frozenset(curve['id'] for curve in BUILTIN_CURVES)


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, low, high, code='invalid_curve'):
    """A float within the limits. NaN and infinity fail the comparison too."""
    if type(value) not in (int, float) or not low <= value <= high:
        raise TargetCurveError(f'{field}: must be a number from {low:g} to {high:g}', code)
    return float(value) or 0.0  # no -0.0


def _public(value, field):
    if found := _private(value):
        raise TargetCurveError(f'{field}: contains a host-specific or secret value ({", ".join(found)})')
    return value


def _text(value, field, low, high):
    if not isinstance(value, str) or not low <= len(value.strip()) <= high:
        raise TargetCurveError(f'{field}: must be a text of {low} to {high} characters')
    if _refused_character(value) is not None:
        raise TargetCurveError(f'{field}: contains a control or invisible character')
    return _public(value.strip(), field)


def _fields(value, field, allowed, required):
    if not isinstance(value, dict):
        raise TargetCurveError(f'{field}: must be an object')
    if unknown := [key for key in value if key not in allowed]:
        names = sorted({'?' if _part(key) == '?' or _private(key) else key for key in unknown})
        raise TargetCurveError(f'{field}: unknown field {", ".join(names[:5])}; allowed: {", ".join(allowed)}')
    if missing := [key for key in required if key not in value]:
        raise TargetCurveError(f'{field}: missing {", ".join(missing)}')


def validate_curve(curve):
    """A complete, normalized copy of a curve, or TargetCurveError. Nothing is clamped or sorted.

    ``description`` may be left out. The id of a built-in curve is accepted here and refused by ``save_curve``.
    """
    _fields(curve, 'curve', CURVE_FIELDS, ('id', 'name', 'points'))
    identifier = curve['id']
    if not isinstance(identifier, str) or not CURVE_ID.fullmatch(identifier):
        raise TargetCurveError('id: 1 to 64 lower-case letters, digits, "_" or "-", starting with a letter or digit')
    _public(identifier, 'id')
    points = curve['points']
    if not isinstance(points, (list, tuple)) or not 2 <= len(points) <= MAX_POINTS:
        raise TargetCurveError(f'points: must be a list of 2 to {MAX_POINTS} points')
    checked = []
    for index, point in enumerate(points):
        where = f'points[{index}]'
        _fields(point, where, POINT_FIELDS, POINT_FIELDS)
        checked.append({'freq_hz': _number(point['freq_hz'], f'{where}.freq_hz', *FREQ_HZ),
                        'db': _number(point['db'], f'{where}.db', *TARGET_DB)})
        if index and checked[-1]['freq_hz'] <= checked[-2]['freq_hz']:
            raise TargetCurveError(f'{where}.freq_hz: must be above the one before it')
    return {'id': identifier, 'name': _text(curve['name'], 'name', 1, MAX_NAME),
            'description': _text(curve.get('description', ''), 'description', 0, MAX_DESCRIPTION),
            'points': checked}


# ---- storage -------------------------------------------------------------------------------------
def _load(fd):
    try:
        data = private_records.read(fd, FILE_NAME, MAX_STORE_BYTES)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError):
        raise TargetCurveError(f'{FILE_NAME} cannot be read; it was left as it is. It must be a private file (mode '
                               '600) of this user with valid JSON', 'store_unreadable') from None
    try:
        if not isinstance(data, dict) or set(data) != {'schema_version', 'curves'} \
                or type(data['schema_version']) is not int or data['schema_version'] != SCHEMA_VERSION:
            raise TargetCurveError(f'not a curve file of version {SCHEMA_VERSION}')
        if not isinstance(data['curves'], list) or len(data['curves']) > MAX_CURVES:
            raise TargetCurveError(f'curves must be a list of at most {MAX_CURVES}')
        curves = [validate_curve(curve) for curve in data['curves']]
        identifiers = {curve['id'] for curve in curves}
        if len(identifiers) != len(curves):
            raise TargetCurveError('two curves have the same id')
        if identifiers & BUILTIN_IDS:
            raise TargetCurveError('a curve has the id of a built-in one')
    except TargetCurveError as error:
        raise TargetCurveError(f'{FILE_NAME} is not valid and was left as it is: {error}',
                               'store_unreadable') from None
    return sorted(curves, key=lambda curve: curve['id'])


def _store(fd, curves):
    data = {'schema_version': SCHEMA_VERSION, 'curves': sorted(curves, key=lambda curve: curve['id'])}
    try:
        # Temporary file in the same directory, fsync, os.replace, fsync of the directory; mode 0600.
        private_records.write(fd, FILE_NAME, json.dumps(data, indent=2, allow_nan=False).encode())
    except ValueError:
        raise TargetCurveError(f'{FILE_NAME} is not a private file of this user; it was left as it is',
                               'store_unreadable') from None


def _exclusive(fd):
    try:
        _lock(fd)
    except RoutingError as error:
        raise TargetCurveError(str(error), 'state_busy') from None


def _not_builtin(identifier):
    if isinstance(identifier, str) and identifier in BUILTIN_IDS:
        raise TargetCurveError(f'{identifier} is a built-in curve, which cannot be replaced or deleted',
                               'builtin_protected')


def _unknown(identifier):
    named = isinstance(identifier, str) and CURVE_ID.fullmatch(identifier) and not _private(identifier)
    return TargetCurveError(f'There is no target curve {identifier}' if named else 'There is no such target curve',
                            'unknown_target')


def list_builtin_curves():
    return copy.deepcopy(list(BUILTIN_CURVES))


def list_custom_curves(state_dir):
    """The stored curves by id. Without a file or directory there are none."""
    try:
        with _directory(state_dir) as fd:
            return _load(fd)
    except FileNotFoundError:
        return []


def list_curves(state_dir=None):
    """Built-in curves, then the custom ones, each with ``builtin``."""
    custom = [] if state_dir is None else list_custom_curves(state_dir)
    return [{**curve, 'builtin': True} for curve in list_builtin_curves()] + \
           [{**curve, 'builtin': False} for curve in custom]


def _save(state_dir, curve):
    """(the saved curve, whether it is new)"""
    curve = validate_curve(curve)
    _not_builtin(curve['id'])
    with _directory(state_dir, create=True) as fd:
        _exclusive(fd)
        before = _load(fd)
        others = [item for item in before if item['id'] != curve['id']]
        if len(others) >= MAX_CURVES:
            raise TargetCurveError(f'There are already {MAX_CURVES} custom curves, which is the maximum; delete one '
                                   'first', 'curve_limit')
        _store(fd, [*others, curve])
        return curve, len(others) == len(before)


def save_curve(state_dir, curve):
    """Save a custom curve. One with the same id is replaced as a whole."""
    return _save(state_dir, curve)[0]


def delete_curve(state_dir, curve_id):
    """Delete a custom curve and return it."""
    _not_builtin(curve_id)
    try:
        with _directory(state_dir) as fd:
            _exclusive(fd)
            curves = _load(fd)
            old = next((curve for curve in curves if curve['id'] == curve_id), None)
            if old is None:
                raise _unknown(curve_id)
            _store(fd, [curve for curve in curves if curve is not old])
            return old
    except FileNotFoundError:
        raise _unknown(curve_id) from None


def resolve_target_curve(target, state_dir=None):
    """A validated curve from a curve dict or an id. Custom ids are found only with a ``state_dir``."""
    if isinstance(target, dict):
        return validate_curve(target)
    if not isinstance(target, str):
        raise TargetCurveError('target: must be a curve or the id of one')
    curves = list_builtin_curves()
    if target not in BUILTIN_IDS:
        curves = [] if state_dir is None else list_custom_curves(state_dir)
    found = next((curve for curve in curves if curve['id'] == target), None)
    if found is None:
        raise _unknown(target)
    return found


# ---- evaluation ----------------------------------------------------------------------------------
def evaluate_target_curve(curve, freqs_hz, state_dir=None):
    """The level of the curve in dB at every frequency: linear in log10 frequency, level outside its points."""
    points = resolve_target_curve(curve, state_dir)['points']
    freqs = [point['freq_hz'] for point in points]
    levels = [point['db'] for point in points]
    out = []
    for value in freqs_hz:
        if type(value) not in (int, float) or not 0 < value < math.inf:
            raise TargetCurveError('freqs_hz: every frequency must be a finite number above 0', 'invalid_argument')
        index = bisect.bisect_left(freqs, value)
        if index == len(freqs):
            out.append(levels[-1])
        elif index == 0 or freqs[index] == value:
            out.append(levels[index])
        else:
            low, high = math.log10(freqs[index - 1]), math.log10(freqs[index])
            share = (math.log10(value) - low) / (high - low)
            out.append(levels[index - 1] + share * (levels[index] - levels[index - 1]))
    return out


def load_measurement(obj):
    """(freqs, db) from ``{"freqs_hz": [...], "db": [...]}``, or from ``{"bands": [{"freq_hz", "db"}, ...]}`` such as
    a snapshot of ``acoustic_history``."""
    def refuse(message):
        raise TargetCurveError(f'measurement: {message}', 'invalid_measurement')

    if not isinstance(obj, dict):
        refuse('must be an object')
    if 'bands' in obj and ('freqs_hz' in obj or 'db' in obj):
        refuse('has both bands and freqs_hz/db; give one of them')
    if 'bands' in obj:
        bands = obj['bands']
        if not isinstance(bands, (list, tuple)) \
                or any(not isinstance(band, dict) or not {'freq_hz', 'db'} <= set(band) for band in bands):
            refuse('bands must be a list of objects with freq_hz and db')
        freqs, levels = [band['freq_hz'] for band in bands], [band['db'] for band in bands]
    elif 'freqs_hz' in obj and 'db' in obj:
        freqs, levels = obj['freqs_hz'], obj['db']
    else:
        refuse('needs freqs_hz and db, or bands')
    return _measurement(freqs, levels)


def _measurement(freqs, levels):
    code = 'invalid_measurement'
    if not isinstance(freqs, (list, tuple)) or not isinstance(levels, (list, tuple)):
        raise TargetCurveError('measurement: frequencies and levels must be lists', code)
    if len(freqs) != len(levels):
        raise TargetCurveError(f'measurement: {len(freqs)} frequencies but {len(levels)} levels', code)
    if not 3 <= len(freqs) <= MAX_MEASUREMENT_POINTS:
        raise TargetCurveError(f'measurement: must have 3 to {MAX_MEASUREMENT_POINTS} points', code)
    freqs = [_number(value, f'measurement: frequency {index}', 0, MAX_MEASURED_HZ, code)
             for index, value in enumerate(freqs)]
    levels = [_number(value, f'measurement: level {index}', -MAX_LEVEL_DB, MAX_LEVEL_DB, code)
              for index, value in enumerate(levels)]
    if freqs[0] <= 0 or any(high <= low for low, high in zip(freqs, freqs[1:])):
        raise TargetCurveError('measurement: frequencies must be above 0 and strictly increasing', code)
    return freqs, levels


# ---- the cut-only plan ---------------------------------------------------------------------------
def peaking_response_db(freqs_hz, freq_hz, gain_db, q, sample_rate_hz=48000):
    """Magnitude in dB of the RBJ peaking biquad, the one CamillaDSP uses for ``Peaking`` with ``q``."""
    amplitude = 10 ** (gain_db / 40)
    omega = 2 * math.pi * freq_hz / sample_rate_hz
    alpha, middle = math.sin(omega) / (2 * q), -2 * math.cos(omega)
    b0, b2 = 1 + alpha * amplitude, 1 - alpha * amplitude
    a0, a2 = 1 + alpha / amplitude, 1 - alpha / amplitude
    out = []
    for freq in freqs_hz:
        if freq >= sample_rate_hz / 2:  # not reproduced; at exactly half the rate the filter is 0 dB
            out.append(0.0)
            continue
        z = cmath.exp(-2j * math.pi * freq / sample_rate_hz)
        out.append(20 * math.log10(abs((b0 + middle * z + b2 * z * z) / (a0 + middle * z + a2 * z * z))))
    return out


def _clamp(value, low, high):
    return min(max(value, low), high)


def _rms(values):
    return math.sqrt(math.fsum(value * value for value in values) / len(values))


def _find_peak(residual, rejected):
    """Index of the highest local maximum that is not rejected, or None. Of a level top it is the middle."""
    best, start = None, 0
    while start < len(residual):
        end = start
        while end + 1 < len(residual) and residual[end + 1] == residual[start]:
            end += 1
        rises = start == 0 or residual[start - 1] < residual[start]
        falls = end == len(residual) - 1 or residual[end + 1] < residual[end]
        middle = (start + end) // 2
        if rises and falls and middle not in rejected and (best is None or residual[middle] > residual[best]):
            best = middle
        start = end + 1
    return best


def _half_width(freqs, residual, peak, step):
    """Octaves from the peak to where the residual falls to half of it, on one side; None if it never does."""
    half, index = residual[peak] / 2, peak
    while 0 <= index + step < len(freqs):
        index += step
        if residual[index] <= half:
            inner, outer = index - step, index
            share = (residual[inner] - half) / (residual[inner] - residual[outer])
            low, high = math.log2(freqs[inner]), math.log2(freqs[outer])
            return abs(low + share * (high - low) - math.log2(freqs[peak]))
    return None


def _peak_q(freqs, residual, peak):
    """Q of the peak. The half-height width in dB is just what defines the bandwidth of an RBJ peaking filter."""
    below, above = _half_width(freqs, residual, peak, -1), _half_width(freqs, residual, peak, 1)
    if below is None and above is None:
        octaves = math.log2(freqs[-1] / freqs[0])
    else:  # a side that leaves the analysed range counts as much as the other one
        octaves = (above if below is None else below) + (below if above is None else above)
    ratio = 2 ** octaves
    return math.sqrt(ratio) / (ratio - 1) if ratio > 1 else Q[1]


def _settings(max_bands, min_freq_hz, max_freq_hz, max_cut_db, min_peak_db, q_range, sample_rate_hz,
              reference_level_db, tweeter_floor_hz):
    code = 'invalid_argument'
    if type(max_bands) is not int or not 0 <= max_bands <= MAX_BANDS:
        raise TargetCurveError(f'max_bands: must be a whole number from 0 to {MAX_BANDS}', code)
    low = _number(min_freq_hz, 'min_freq_hz', *FREQ_HZ, code)
    high = _number(max_freq_hz, 'max_freq_hz', *FREQ_HZ, code)
    if tweeter_floor_hz is not None:
        low = max(low, _number(tweeter_floor_hz, 'tweeter_floor_hz', TWEETER_FLOOR_HZ, FREQ_HZ[1], code))
    if low >= high:
        raise TargetCurveError('min_freq_hz, or the tweeter floor, must be below max_freq_hz', code)
    if _number(max_cut_db, 'max_cut_db', *GAIN_DB, code) == 0:
        raise TargetCurveError('max_cut_db: must be below 0', code)
    _number(min_peak_db, 'min_peak_db', *MIN_PEAK_DB, code)
    if not isinstance(q_range, (list, tuple)) or len(q_range) != 2:
        raise TargetCurveError('q_range: must be two numbers', code)
    q_low, q_high = (_number(value, 'q_range', *Q, code) for value in q_range)
    if q_low > q_high:
        raise TargetCurveError('q_range: the first value must not be above the second', code)
    _number(sample_rate_hz, 'sample_rate_hz', *SAMPLE_RATE_HZ, code)
    if reference_level_db is not None:
        reference_level_db = _number(reference_level_db, 'reference_level_db', -MAX_LEVEL_DB, MAX_LEVEL_DB, code)
    return low, high, (q_low, q_high), reference_level_db


def _verify(bands, max_cut_db, low, high, q_range, tweeter_floor_hz):
    """The last check before a plan is returned. It fails only if the code above is wrong."""
    for band in bands:
        if not (max(max_cut_db, GAIN_DB[0]) <= band['gain_db'] <= GAIN_DB[1]
                and q_range[0] <= band['q'] <= q_range[1] and low <= band['freq_hz'] <= high
                and (tweeter_floor_hz is None or band['freq_hz'] >= tweeter_floor_hz)):
            raise TargetCurveError('A band broke a safety limit; no plan was made', 'safety_violation')


def _tidy(value):
    return round(value, 3) + 0.0  # no -0.0


def synthesize_cut_only_peq(measurement_freqs_hz, measurement_db, target_curve, *, max_bands=8, min_freq_hz=30.0,
                            max_freq_hz=16000.0, max_cut_db=-12.0, min_peak_db=1.5, q_range=(0.7, 8.0),
                            sample_rate_hz=48000, reference_level_db=None, tweeter_floor_hz=None, state_dir=None):
    """A plan of peaking cuts that brings the peaks of a measurement down to the target. Same input, same plan.

    The errors are the RMS of the whole residual, peaks and dips, over the measured points within the analysed
    band. Dips count but are never filled, and the skirts of a cut can deepen them, so ``improvement_db`` can be
    small or even negative where narrow peaks stand between dips. No band is centred where the cuts so far
    already reach ``max_cut_db``; the skirts of neighbours can add up to a little more, which
    ``safety_checks.max_combined_cut_db`` shows.
    """
    freqs, levels = _measurement(measurement_freqs_hz, measurement_db)
    low, high, q_range, reference_level_db = _settings(
        max_bands, min_freq_hz, max_freq_hz, max_cut_db, min_peak_db, q_range, sample_rate_hz, reference_level_db,
        tweeter_floor_hz)
    curve = resolve_target_curve(target_curve, state_dir)
    target = evaluate_target_curve(curve, freqs)
    # The points of the analysed band are one slice, because the frequencies increase.
    first, last = bisect.bisect_left(freqs, low), bisect.bisect_right(freqs, high)
    if last - first < 3:
        raise TargetCurveError(f'measurement: fewer than 3 points from {low:g} to {high:g} Hz', 'invalid_measurement')

    difference = [level - aim for level, aim in zip(levels, target)]
    offset = reference_level_db
    if offset is None:
        middle = [value for freq, value in zip(freqs, difference) if ALIGN_HZ[0] <= freq <= ALIGN_HZ[1]]
        offset = statistics.median(middle if len(middle) >= 3 else difference[first:last])

    inside = freqs[first:last]
    before = [value - offset for value in difference[first:last]]
    residual, combined = before, [0.0] * len(inside)
    bands, rejected = [], set()
    # Each round adds a band or rejects a point for good, so this ends.
    while len(bands) < max_bands and len(rejected) < MAX_REJECTED:
        peak = _find_peak(residual, rejected)
        if peak is None or residual[peak] < min_peak_db:
            break
        depth = min(residual[peak], combined[peak] - max_cut_db)  # what is still allowed at this frequency
        if depth < min(min_peak_db, -max_cut_db):
            rejected.add(peak)
            continue
        # Rounded first and clamped last. The prediction uses these numbers, not the exact ones.
        band = {'freq_hz': _clamp(_tidy(inside[peak]), low, high),
                'gain_db': _clamp(_tidy(-depth), max(max_cut_db, GAIN_DB[0]), GAIN_DB[1]),
                'q': _clamp(_tidy(_peak_q(inside, residual, peak)), *q_range), 'filter_type': 'Peaking'}
        response = peaking_response_db(inside, band['freq_hz'], band['gain_db'], band['q'], sample_rate_hz)
        bands.append(band)
        residual = [value + change for value, change in zip(residual, response)]
        combined = [value + change for value, change in zip(combined, response)]
    _verify(bands, max_cut_db, low, high, q_range, tweeter_floor_hz)

    total = [0.0] * len(freqs)
    for band in bands:
        response = peaking_response_db(freqs, band['freq_hz'], band['gain_db'], band['q'], sample_rate_hz)
        total = [value + change for value, change in zip(total, response)]
    aligned = [level - offset for level in levels]
    rms_before, rms_after = _tidy(_rms(before)), _tidy(_rms(residual))
    return {
        'target_id': curve['id'], 'alignment_offset_db': _tidy(offset),
        'analysed_range_hz': [low, high], 'sample_rate_hz': sample_rate_hz, 'bands': bands,
        'before_rms_error_db': rms_before, 'after_rms_error_db': rms_after,
        'improvement_db': _tidy(rms_before - rms_after),
        'max_peak_before_db': _tidy(max(before)), 'max_peak_after_db': _tidy(max(residual)),
        'predicted_curve': {'freqs_hz': [_tidy(freq) for freq in freqs], 'before_db': [_tidy(v) for v in aligned],
                            'after_db': [_tidy(value + change) for value, change in zip(aligned, total)],
                            'target_db': [_tidy(value) for value in target]},
        'camilladsp_filters': [{'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': band['freq_hz'], 'gain': band['gain_db'], 'q': band['q']}} for band in bands],
        # _verify has raised if one of the two flags were not true.
        'safety_checks': {'cut_only_verified': True, 'max_cut_db': float(max_cut_db), 'band_count': len(bands),
                          'max_combined_cut_db': _tidy(min(total)), 'tweeter_floor_preserved': True}}


# ---- command line --------------------------------------------------------------------------------
def read_json_file(path, option, limit):
    """The JSON value in a regular file of at most ``limit`` bytes, or TargetCurveError."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise TargetCurveError(f'{option}: not a regular file', 'file_unreadable')
            data = stream.read(limit + 1)
    except OSError as error:
        raise TargetCurveError(f'{option}: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    except ValueError:  # a null byte in the path
        raise TargetCurveError(f'{option}: not a usable path', 'invalid_file') from None
    if len(data) > limit:
        raise TargetCurveError(f'{option}: larger than {limit} bytes', 'invalid_file')
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise TargetCurveError(f'{option}: not valid JSON', 'invalid_file') from None


def error_payload(error):
    """{'code', 'message'} of a TargetCurveError or OSError."""
    if isinstance(error, OSError):
        return {'code': 'storage_failed',
                'message': f'The state directory cannot be used: {error.strerror or "failed"}'}
    return {'code': error.code, 'message': str(error)}


def run_action(action, state_dir, args):
    """The JSON-ready report of one ``garage-audio target`` action. Raises TargetCurveError or OSError."""
    if action == 'list':
        curves = list_curves(state_dir)
        return {'ok': True, 'builtin_count': len(BUILTIN_CURVES), 'custom_count': len(curves) - len(BUILTIN_CURVES),
                'curves': curves}
    if action == 'show':
        curve = resolve_target_curve(args.curve_id, state_dir)
        return {'ok': True, 'curve': {**curve, 'builtin': curve['id'] in BUILTIN_IDS}}
    if action == 'save':
        curve, created = _save(state_dir, read_json_file(args.file, '--file', MAX_CURVE_BYTES))
        return {'ok': True, 'created': created, 'curve': curve}
    if action == 'delete':
        return {'ok': True, 'deleted': delete_curve(state_dir, args.curve_id)}
    freqs, levels = load_measurement(read_json_file(args.measurement, '--measurement', MAX_MEASUREMENT_BYTES))
    plan = synthesize_cut_only_peq(
        freqs, levels, args.target, max_bands=args.max_bands, min_freq_hz=args.min_freq, max_freq_hz=args.max_freq,
        max_cut_db=args.max_cut_db, min_peak_db=args.min_peak, sample_rate_hz=args.sample_rate,
        reference_level_db=args.reference_level, tweeter_floor_hz=args.tweeter_floor, state_dir=state_dir)
    return {'ok': True, 'plan': plan}


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    if action == 'list':
        return '\n'.join(f"{curve['id']}  ({'built-in' if curve['builtin'] else 'custom'})  {curve['name']}"
                         for curve in report['curves'])
    if action == 'show':
        curve = report['curve']
        lines = [f"{curve['id']}  ({'built-in' if curve['builtin'] else 'custom'})  {curve['name']}"]
        lines += [f"  {curve['description']}"] if curve['description'] else []
        return '\n'.join(lines + [f"  {point['freq_hz']:>9g} Hz  {point['db']:+6.1f} dB" for point in curve['points']])
    if action == 'save':
        return f"{'Added' if report['created'] else 'Replaced'} {report['curve']['id']}."
    if action == 'delete':
        return f"Deleted {report['deleted']['id']}."
    plan = report['plan']
    lines = [f"Cut-only plan for {plan['target_id']}: {len(plan['bands'])} "
             f"band{'' if len(plan['bands']) == 1 else 's'}. Nothing was applied."]
    lines += [f"  {band['freq_hz']:>9.1f} Hz  {band['gain_db']:+6.2f} dB  Q {band['q']:.2f}" for band in plan['bands']]
    return '\n'.join(lines + [
        f"RMS error {plan['before_rms_error_db']:.2f} -> {plan['after_rms_error_db']:.2f} dB, highest peak "
        f"{plan['max_peak_before_db']:+.2f} -> {plan['max_peak_after_db']:+.2f} dB (predicted)."])
