"""Psychoacoustic target curves and a cut-only parametric EQ fit for a measured room response (stdlib only).

``fit_cut_only_peq(measurement, target)`` anchors a target curve to a measurement, finds the peaks above it and returns
peaking filters that lower them, together with the predicted response, error metrics, cancellation nulls that were left
alone and the safety checks. ``emit_camilladsp_config`` and ``emit_camilladsp_yaml`` turn a fit that passed into a
CamillaDSP 4.1 configuration with a limiter at its end.

How it works:

* A curve is a list of (Hz, relative dB), linear in log10 frequency between its points and level outside them.
* The anchor is one level: the median, mean or percentile of measurement minus curve over ``anchor_band_hz``, sampled
  evenly in log frequency. The target is the curve plus the anchor.
* A narrow dip of at least 4 dB below the target is reported as a null and never filled.
* Every step takes the most prominent peak above the target and searches (frequency, gain, Q) for the least error. The
  search has no random part. An error below the target counts double, so that a filter does not trade a peak for a hole;
  inside a null it counts once. Every filter therefore lowers the RMS error too.
* The filter is the RBJ cookbook peaking EQ, which is also the one of CamillaDSP. With A = 10^(gain / 40),
  alpha = sin(w0) / (2 Q) and d = cos(w) - cos(w0): |H|^2 = (d^2 + (alpha A sin w)^2) / (d^2 + (alpha sin w / A)^2).

Two kinds of refusal: a value that breaks a safety bound (a positive gain, a limiter, sweep, identify, play cap or delay
outside its limits) gives the verdict FAIL without any filter. Anything else that is not usable raises
``TargetCurveEngineError``. A bool, NaN, an infinity or a text is never a number.

All RMS values are weighted by the width of each point in log frequency, so linearly spaced data is not dominated by the
treble. With log-spaced points this is the plain RMS.

Not covered: a magnitude response cannot prove that a dip is a cancellation, and the prediction only holds where it was
measured. The built-in curves are approximations of published shapes or house curves, not the published data itself.

Read-only: nothing here plays sound, writes a file or applies a setting. Not to be confused with ``target_curves``, the
store of named curves and its plan.

Command line: python3 -m garage_audio.target_curve_engine curves|presets|fit|compare|emit-yaml. The exit status is 0 for
PASS, 1 for FAIL and 2 for invalid input, also if the reader of the output has left.
"""
import argparse
import bisect
import cmath
import functools
import json
import math
import os
import re
import stat
import sys

SCHEMA_VERSION = 1
MAX_JSON_BYTES, MAX_JSON_DEPTH = 2 * 1024 * 1024, 32

AUDIO_BAND_HZ = (20.0, 20000.0)
CURVE_DB, CURVE_POINTS = (-24.0, 12.0), (2, 256)
MEASURED_HZ, MEASURED_DB, MEASURED_POINTS = (1.0, 100_000.0), (-300.0, 300.0), (3, 20_000)

SAMPLE_RATES_HZ = (44100, 48000, 96000)
FILTER_COUNT = (1, 16)
MIN_GAIN_DB, Q_LIMITS = (-18.0, -0.5), (0.5, 12.0)
ANCHOR_MODES, ANCHOR_PERCENTILE = ('band_median', 'band_mean', 'percentile'), (25.0, 75.0)
MIN_ANCHOR_OCTAVES = 1 / 3
FILTER_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
TOP_SHARE = 0.45                            # the highest filter frequency, as a share of the sample rate

# Hard safety bounds.
LIMITER_DBFS, SWEEP_MAX_DBFS, IDENTIFY_MAX_DBFS = (-12.0, -0.1), -12.0, -20.0
PLAY_CAP_MINUTES, DELAY_MS = (1, 240), (0.0, 20.0)
GAIN_TOLERANCE_DB = 0.005                   # of one filter and of all together; dsp_linter allows 0.01
MIN_SPACING = 1 + 1e-9                      # of two frequencies; closer ones have no slope in floats

NULL_DEPTH_DB, NULL_MAX_OCTAVES = 4.0, 2 / 3
OVERCUT_WEIGHT = 2.0
MIN_CUT_DB, MIN_IMPROVEMENT_DB = 0.1, 0.005
SOLVER_POINTS, SOLVER_PER_OCTAVE = 512, 48  # a larger measurement is averaged to this density for the search
MAX_TRIES = 8                               # peaks that are tried for one filter
SPEED_OF_SOUND_MPS = 343.0

SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. The prediction is a model; measure again after '
               'applying it at a low level.')
NULL_ADVICE = ('Do not boost this null. The direct sound and a reflection cancel here, so added level cancels as well: '
               'a boost only uses up headroom and risks overheating the driver or clipping the amplifier. Move the '
               'speaker, the listener or absorption instead.')


class TargetCurveEngineError(ValueError):
    """Input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


class SafetyViolation(ValueError):
    """A configuration that was not emitted because it breaks a safety bound."""

    def __init__(self, reasons):
        super().__init__(' '.join(reasons))
        self.reasons = list(reasons)


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, field):
    """A finite float. The range is not checked here."""
    if type(value) not in (int, float):
        raise TargetCurveEngineError(f'{field}: must be a number', 'invalid_number')
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise TargetCurveEngineError(f'{field}: must be a finite number', 'invalid_number')
    return number + 0.0                     # no -0.0


def _number(value, field, limits, unit=''):
    number = _finite(value, field)
    if not limits[0] <= number <= limits[1]:
        raise TargetCurveEngineError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}{unit}', 'out_of_range')
    return number


def _whole(value, field, limits):
    if type(value) is not int:
        raise TargetCurveEngineError(f'{field}: must be a whole number', 'invalid_number')
    if not limits[0] <= value <= limits[1]:
        raise TargetCurveEngineError(f'{field}: must be from {limits[0]} to {limits[1]}', 'out_of_range')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise TargetCurveEngineError(f"{field}: must be one of {', '.join(allowed)}", 'unknown_name')
    return value


def _sample_rate(value):
    if type(value) is not int or value not in SAMPLE_RATES_HZ:
        raise TargetCurveEngineError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}",
                                     'out_of_range' if type(value) is int else 'invalid_number')
    return value


def _points(value, field, key, counts, freq_limits, level_limits):
    """((Hz, dB), ...) from pairs or {'freq_hz', key} objects, or from an object with such a list as ``points``."""
    if isinstance(value, dict):
        value = value.get('points')
    if not isinstance(value, (list, tuple)):
        raise TargetCurveEngineError(f'{field}: must be a list of [freq_hz, {key}] points', 'invalid_points')
    if not counts[0] <= len(value) <= counts[1]:
        raise TargetCurveEngineError(f'{field}: must have {counts[0]} to {counts[1]} points', 'invalid_points')
    points = []
    for index, item in enumerate(value):
        where = f'{field}[{index}]'
        if isinstance(item, dict):
            if 'freq_hz' not in item or key not in item:
                raise TargetCurveEngineError(f'{where}: must have freq_hz and {key}', 'invalid_points')
            item = item['freq_hz'], item[key]
        elif not isinstance(item, (list, tuple)) or len(item) != 2:
            raise TargetCurveEngineError(f'{where}: must be [freq_hz, {key}]', 'invalid_points')
        freq = _number(item[0], f'{where}.freq_hz', freq_limits, ' Hz')
        level = _number(item[1], f'{where}.{key}', level_limits, ' dB')
        if points and freq < points[-1][0] * MIN_SPACING:
            raise TargetCurveEngineError(f'{where}.freq_hz: must be above the one before it', 'invalid_points')
        points.append((freq, level))
    return tuple(points)


# ---- target curves -------------------------------------------------------------------------------
def _curve(name, description, *points):
    return {'name': name, 'description': description,
            'points': tuple((float(freq), float(level)) for freq, level in points)}


CURVES = {
    'harman_2018': _curve(
        'Harman style 2018', 'A warm bass shelf below about 100 Hz and a gentle downward tilt above it.',
        (20, 6), (50, 5.8), (80, 4.8), (120, 3.2), (200, 1.6), (400, 0.6), (1000, 0), (2000, -0.6), (5000, -1.8),
        (10000, -3), (20000, -4.5)),
    'bk_room_tilt': _curve(
        'Bruel & Kjaer 1974 room tilt', 'Level to 200 Hz, then a steady fall of 3 dB per decade: 6 dB down at 20 kHz.',
        (20, 2.1), (200, 2.1), (20000, -3.9)),
    'flat_studio': _curve('Flat studio', 'The same level from 20 Hz to 20 kHz.', (20, 0), (20000, 0)),
    'garage_workshop_clarity': _curve(
        'Garage workshop clarity', 'Holds back the 50-150 Hz boom of concrete and drywall, keeps 1-4 kHz level for '
        'speech and detail, and softens the 6-12 kHz glare of slap echo.',
        (20, 1), (35, 0.5), (50, -1.5), (80, -2.5), (120, -2.5), (150, -1.5), (250, -0.5), (500, 0), (4000, 0),
        (6000, -1.5), (8000, -2.5), (12000, -3), (20000, -4)),
    'quiet_hours_bass_tame': _curve(
        'Quiet hours, tamed bass', 'Rolls off below 80 Hz, so that less bass reaches the neighbors at night.',
        (20, -12), (30, -9), (40, -6.5), (60, -2.5), (80, 0), (2000, 0), (20000, -1.5)),
    'outdoor_open_air': _curve(
        'Outdoor, open bay', 'Expects less bass, because an open door or driveway has fewer boundaries to support it, '
        'and a little less treble for the air on the way.',
        (20, -9), (31.5, -5), (50, -2), (80, -0.5), (125, 0), (4000, 0), (8000, -0.5), (16000, -1.5), (20000, -2)),
}
DEFAULT_CURVE = 'harman_2018'


def list_curves():
    """The built-in curves as plain JSON."""
    return [{'id': key, 'name': curve['name'], 'description': curve['description'],
             'points': [{'freq_hz': freq, 'rel_db': level} for freq, level in curve['points']]}
            for key, curve in CURVES.items()]


def resolve_curve(target):
    """(id, points) of a built-in name or of custom points; the id of the latter is ``custom``."""
    if isinstance(target, str):
        return _choice(target, 'curve', CURVES), CURVES[target]['points']
    return 'custom', _points(target, 'custom_curve', 'rel_db', CURVE_POINTS, AUDIO_BAND_HZ, CURVE_DB)


def _interpolate(points, freq):
    at = bisect.bisect_right(points, freq, key=lambda point: point[0])
    if at == 0:
        return points[0][1]
    if at == len(points):
        return points[-1][1]
    (low, before), (high, after) = points[at - 1], points[at]
    return before + (after - before) * math.log10(freq / low) / math.log10(high / low)


def curve_level_db(target, freq_hz):
    """The relative level of a curve at one frequency."""
    _, points = resolve_curve(target)
    freq = _finite(freq_hz, 'freq_hz')
    if freq <= 0:
        raise TargetCurveEngineError('freq_hz: must be above 0', 'out_of_range')
    return _interpolate(points, freq)


# ---- biquads -------------------------------------------------------------------------------------
def biquad_coefficients(freq_hz, gain_db, q, sample_rate_hz=48000, kind='Peaking'):
    """{b0, b1, b2, a1, a2} of the RBJ cookbook, normalized to a0 = 1."""
    omega = 2 * math.pi * freq_hz / sample_rate_hz
    cosine, alpha, size = math.cos(omega), math.sin(omega) / (2 * q), 10 ** (gain_db / 40)
    if kind == 'Peaking':
        b = 1 + alpha * size, -2 * cosine, 1 - alpha * size
        a = 1 + alpha / size, -2 * cosine, 1 - alpha / size
    else:                                   # the high shelf is the low shelf with the cosine mirrored
        side, root = 1 if kind == 'Lowshelf' else -1, 2 * math.sqrt(size) * alpha
        up, down, turn = size + 1, size - 1, side * cosine
        b = size * (up - down * turn + root), 2 * side * size * (down - up * turn), size * (up - down * turn - root)
        a = up + down * turn + root, -2 * side * (down + up * turn), up + down * turn - root
    return {'b0': b[0] / a[0], 'b1': b[1] / a[0], 'b2': b[2] / a[0], 'a1': a[1] / a[0], 'a2': a[2] / a[0]}


def biquad_response(coefficients, freq_hz, sample_rate_hz=48000):
    """The complex response H(e^jw)."""
    z = cmath.exp(-2j * math.pi * freq_hz / sample_rate_hz)
    c = coefficients
    return (c['b0'] + z * (c['b1'] + z * c['b2'])) / (1 + z * (c['a1'] + z * c['a2']))


def _offsets(waves, center):
    """(2 d / (sin w sin w0))^2 for every (cos w, sin w): the part of |H|^2 that only depends on the frequencies."""
    cosine, sine = math.cos(center), math.sin(center)
    return [(2 * (c - cosine) / (s * sine)) ** 2 for c, s in waves]


def _peaking_db(offsets, gain, q):
    square, top = q * q, 10 ** (gain / 20)
    bottom, log = 1 / top, math.log10
    return [10 * log((offset * square + top) / (offset * square + bottom)) for offset in offsets]


def peaking_gain_db(freq_hz, center_hz, gain_db, q, sample_rate_hz=48000):
    """The gain of a peaking EQ at a frequency from 0 Hz to half the sample rate, in dB."""
    if freq_hz <= 0 or freq_hz >= sample_rate_hz / 2:
        return 0.0
    turn = 2 * math.pi / sample_rate_hz
    waves = [(math.cos(turn * freq_hz), math.sin(turn * freq_hz))]
    return _peaking_db(_offsets(waves, turn * center_hz), gain_db, q)[0]


def _filter_db(item, freqs, rate):
    if item['type'] == 'Peaking':
        turn = 2 * math.pi / rate
        waves = [(math.cos(turn * freq), math.sin(turn * freq)) for freq in freqs]
        return _peaking_db(_offsets(waves, turn * item['freq_hz']), item['gain_db'], item['q'])
    found = biquad_coefficients(item['freq_hz'], item['gain_db'], item['q'], rate, item['type'])
    return [20 * math.log10(abs(biquad_response(found, freq, rate))) for freq in freqs]


def _highest_db(filters, rate):
    """The highest gain of all filters together, from 1 Hz to just below half the sample rate."""
    if not filters:
        return 0.0
    top = 0.49 * rate
    freqs = [top ** (index / 700) for index in range(701)] + [item['freq_hz'] for item in filters]
    return max(map(math.fsum, zip(*(_filter_db(item, freqs, rate) for item in filters))))


def _response_checks(filters, rate):
    """No filter may boost anywhere, not even where another one hides it. A cutting shelf with a high Q does boost next
    to its corner; a cutting peaking EQ never does."""
    found = []
    for name, value, what in (
            ('single_filter_response', max((_highest_db([item], rate) for item in filters if item['type'] != 'Peaking'
                                            or item['gain_db'] > 0), default=0.0), 'one filter alone reaches'),
            ('combined_response', _highest_db(filters, rate), 'the filters together reach')):
        value = round(value, 4) + 0.0
        found.append(_check(name, value <= GAIN_TOLERANCE_DB, value, 'at most 0 dB', f'{name}: {what} {value:g} dB.'))
    return found


# ---- analysis ------------------------------------------------------------------------------------
def _weights(freqs):
    """The share of every point in log frequency."""
    logs = [math.log2(freq) for freq in freqs]
    gaps = [high - low for low, high in zip(logs, logs[1:])]
    widths = [(before + after) / 2 for before, after in zip([gaps[0], *gaps], [*gaps, gaps[-1]])]
    total = math.fsum(widths)
    return [width / total for width in widths]


def _rms(errors, weights):
    return math.sqrt(math.fsum(weight * error * error for error, weight in zip(errors, weights)))


def _above(errors):
    return [max(error, 0.0) for error in errors]


def _anchor(measured, curve, band, mode, percentile):
    """The level that puts the curve onto the measurement."""
    low, high = max(band[0], measured[0][0]), min(band[1], measured[-1][0])
    if high <= low or math.log2(high / low) < MIN_ANCHOR_OCTAVES:
        raise TargetCurveEngineError('anchor_band_hz: the measurement covers less than a third of an octave of it',
                                     'invalid_points')
    count = math.ceil(math.log2(high / low) * 24)
    freqs = [low * (high / low) ** (index / count) for index in range(count + 1)]
    levels = sorted(_interpolate(measured, freq) - _interpolate(curve, freq) for freq in freqs)
    if mode == 'band_mean':
        return math.fsum(levels) / len(levels)
    position = (0.5 if mode == 'band_median' else percentile / 100) * (len(levels) - 1)
    at = min(int(position), len(levels) - 2)
    return levels[at] + (levels[at + 1] - levels[at]) * (position - at)


def _find_nulls(freqs, errors):
    """(first index, index of the minimum, last index, low Hz, high Hz) of every narrow dip below the target.

    Its width is measured at half its depth. A dip that does not come back on both sides, like the lower end of a small
    speaker, is not a null.
    """
    def crossing(inside, outside, level):
        share = (level - errors[inside]) / (errors[outside] - errors[inside])
        return freqs[inside] * (freqs[outside] / freqs[inside]) ** share

    found, index = [], 0
    while index < len(errors):
        if errors[index] > -NULL_DEPTH_DB:
            index += 1
            continue
        stop = index
        while stop < len(errors) and errors[stop] <= -NULL_DEPTH_DB:
            stop += 1
        for bottom in range(index, stop):
            half, left, right = errors[bottom] / 2, bottom, bottom
            while left >= 0 and errors[left] < half:
                left -= 1
            while right < len(errors) and errors[right] < half:
                right += 1
            if left < 0 or right == len(errors) or min(errors[left + 1:right]) < errors[bottom] \
                    or found and found[-1][2] > left:
                continue
            low, high = crossing(left + 1, left, half), crossing(right - 1, right, half)
            if math.log2(high / low) <= NULL_MAX_OCTAVES:
                found.append((left + 1, bottom, right - 1, low, high))
        index = stop
    return found


def _null_note(freq, error, low, high):
    return {'freq_hz': round(freq, 2), 'depth_db': round(-error, 2), 'estimated_q': round(freq / (high - low), 2),
            'width_octaves': round(math.log2(high / low), 3),
            'path_difference_m': round(SPEED_OF_SOUND_MPS / (2 * freq), 2), 'action': 'ignored',
            'advice': NULL_ADVICE}


def _find_peaks(errors, least):
    """The indexes of the peaks above the target, the most prominent first. The target is the lowest base."""
    found, last = [], len(errors) - 1
    for index, error in enumerate(errors):
        if error < least or index and errors[index - 1] >= error or index < last and errors[index + 1] > error:
            continue
        base = 0.0
        for path in (range(index - 1, -1, -1), range(index + 1, last + 1)):
            lowest = error
            for at in path:
                lowest = min(lowest, errors[at])
                if lowest <= 0:
                    break
                if errors[at] > error:
                    base = max(base, lowest)
                    break
        if error - base >= least:
            found.append((base - error, index))
    return [index for _, index in sorted(found)]


# ---- solver --------------------------------------------------------------------------------------
def _reduce(freqs, errors):
    """The points for the search: all of them, or averages in narrow bands if there are many."""
    if len(freqs) <= SOLVER_POINTS:
        return freqs, errors
    bands = {}
    for freq, error in zip(freqs, errors):
        bands.setdefault(int(math.log2(freq / AUDIO_BAND_HZ[0]) * SOLVER_PER_OCTAVE), []).append((freq, error))
    return ([math.exp(math.fsum(math.log(freq) for freq, _ in band) / len(band)) for band in bands.values()],
            [math.fsum(error for _, error in band) / len(band) for band in bands.values()])


class _Solver:
    """The search for one filter at a time. ``errors`` is what is left above and below the target."""

    def __init__(self, freqs, errors, options):
        self.freqs, self.errors, self.options = freqs, errors, options
        self.turn = 2 * math.pi / options['sample_rate_hz']
        self.waves = [(math.cos(self.turn * freq), math.sin(self.turn * freq)) for freq in freqs]
        self.weights = _weights(freqs)
        nulls = set()
        for first, _, last, _, _ in _find_nulls(freqs, errors):
            nulls.update(range(first, last + 1))
        self.below = [weight * (1 if index in nulls else OVERCUT_WEIGHT) for index, weight in enumerate(self.weights)]
        self.band = max(freqs[0], AUDIO_BAND_HZ[0]), min(freqs[-1], AUDIO_BAND_HZ[1],
                                                         TOP_SHARE * options['sample_rate_hz'])
        self.gains = options['min_gain_db'], min(options['max_gain_db'], -MIN_CUT_DB)

    def cost(self, errors):
        return sum((above if error > 0 else below) * error * error
                   for error, above, below in zip(errors, self.weights, self.below))

    def _after(self, freq, gain, q):
        cuts = _peaking_db(_offsets(self.waves, self.turn * freq), gain, q)
        return [error + cut for error, cut in zip(self.errors, cuts)]

    def _trial(self, offsets, gain, q):
        """``cost(_after(...))`` in one pass, because the search spends its time here."""
        square, top, log, total = q * q, 10 ** (gain / 20), math.log10, 0.0
        bottom = 1 / top
        for error, offset, above, below in zip(self.errors, offsets, self.weights, self.below):
            error += 10 * log((offset * square + top) / (offset * square + bottom))
            total += (above if error > 0 else below) * error * error
        return total

    def _search(self, index):
        """The best (Hz, dB, Q) for the peak at an index: a coarse grid, then steps that get smaller."""
        peak, tried, offsets = self.freqs[index], {}, {}
        q_low, q_high = self.options['q_min'], self.options['q_max']
        low, high = max(self.band[0], peak / math.sqrt(2)), min(self.band[1], peak * math.sqrt(2))
        if low > high:                      # a peak above the highest filter frequency
            return None

        def attempt(freq, gain, q):
            key = (min(max(freq, low), high), min(max(gain, self.gains[0]), self.gains[1]), min(max(q, q_low), q_high))
            if key not in tried:
                if key[0] not in offsets:
                    offsets[key[0]] = _offsets(self.waves, self.turn * key[0])
                tried[key] = self._trial(offsets[key[0]], *key[1:])
            return tried[key], key

        starts = sorted({attempt(peak * 2 ** shift, -self.errors[index] * share, q_low * (q_high / q_low) ** (step / 6))
                         for shift in (-1 / 8, 0, 1 / 8) for share in (1, 0.7, 0.45) for step in range(7)})[:2]
        for best in starts:
            octaves, decibels, ratio = 1 / 12, 1.0, 1.4
            for _ in range(7):
                for _ in range(8):
                    freq, gain, q = best[1]
                    found = min(attempt(freq * 2 ** octaves, gain, q), attempt(freq / 2 ** octaves, gain, q),
                                attempt(freq, gain + decibels, q), attempt(freq, gain - decibels, q),
                                attempt(freq, gain, q * ratio), attempt(freq, gain, q / ratio))
                    if found[0] >= best[0]:
                        break
                    best = found
                octaves, decibels, ratio = octaves / 2, decibels / 2, math.sqrt(ratio)
        return min((cost, key) for key, cost in tried.items())[1]

    def step(self):
        """The next filter, already counted in ``errors``, or None if none is worth it."""
        before, cost = _rms(_above(self.errors), self.weights), self.cost(self.errors)
        for index in _find_peaks(self.errors, self.options['min_peak_prominence_db'])[:MAX_TRIES]:
            found = self._search(index)
            if found is None:
                continue
            item = {'type': 'Peaking', 'freq_hz': _inside(found[0], self.band, 2),
                    'gain_db': _inside(found[1], self.gains, 2),
                    'q': _inside(found[2], (self.options['q_min'], self.options['q_max']), 3)}
            errors = self._after(item['freq_hz'], item['gain_db'], item['q'])
            if self.cost(errors) < cost and before - _rms(_above(errors), self.weights) >= MIN_IMPROVEMENT_DB:
                self.errors = errors
                return item, self.freqs[index]
        return None


def _inside(value, limits, digits):
    """The rounded value, or a limit if rounding would leave the range."""
    return min(max(round(value, digits), limits[0]), limits[1])


# ---- safety --------------------------------------------------------------------------------------
def _check(name, passed, value, limit, message):
    return {'name': name, 'status': 'pass' if passed else 'fail', 'value': value, 'limit': limit, 'message': message}


def _within(name, value, limits, unit, reason):
    passed = limits[0] <= value <= limits[1]
    limit = f'{limits[0]:g} to {limits[1]:g} {unit}'
    text = f'{name}: {value:.10g} {unit} is {"inside" if passed else "outside"} {limit}.'
    return _check(name, passed, value, limit, text if passed else f'{text} {reason}')


def _at_most(name, value, limit, reason):
    passed = value <= limit
    text = f'{name}: {value:.10g} dBFS is {"not " if passed else ""}above {limit:g} dBFS.'
    return _check(name, passed, value, f'at most {limit:g} dBFS', text if passed else f'{text} {reason}')


def _gain_check(name, value):
    passed = value <= 0
    return _check(name, passed, value, 'at most 0 dB', f'{name}: {value:g} dB is '
                  + ('no boost.' if passed else 'a boost. Only cuts are allowed.'))


def _output_checks(limiter, delay):
    return [_within('limiter_ceiling_dbfs', limiter, LIMITER_DBFS, 'dBFS',
                    'The limiter is the last protection of the speakers.'),
            _within('delay_ms', delay, DELAY_MS, 'ms', 'A delay cannot be negative, and the runtime allows 20 ms.')]


def _manual_filters(value, options):
    if not isinstance(value, (list, tuple)) or len(value) > options['max_filters']:
        raise TargetCurveEngineError('manual_filters: must be a list of at most max_filters filters', 'invalid_filter')
    top, found = min(AUDIO_BAND_HZ[1], TOP_SHARE * options['sample_rate_hz']), []
    for index, item in enumerate(value):
        field = f'manual_filters[{index}]'
        if not isinstance(item, dict) or not {'freq_hz', 'gain_db', 'q'} <= item.keys() \
                or not item.keys() <= {'type', 'freq_hz', 'gain_db', 'q'}:
            raise TargetCurveEngineError(f'{field}: must have freq_hz, gain_db, q and optionally type',
                                         'invalid_filter')
        gain = _finite(item['gain_db'], f'{field}.gain_db')
        if gain < options['min_gain_db'] <= 0:
            raise TargetCurveEngineError(f'{field}.gain_db: is below min_gain_db', 'out_of_range')
        found.append({'type': _choice(item.get('type', 'Peaking'), f'{field}.type', FILTER_TYPES),
                      'freq_hz': _number(item['freq_hz'], f'{field}.freq_hz', (AUDIO_BAND_HZ[0], top), ' Hz'),
                      'gain_db': gain,
                      'q': _number(item['q'], f'{field}.q', (options['q_min'], options['q_max']))})
    return found


def _anchor_band(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise TargetCurveEngineError('anchor_band_hz: must be two frequencies', 'invalid_argument')
    low, high = (_number(item, 'anchor_band_hz', AUDIO_BAND_HZ, ' Hz') for item in value)
    if low >= high:
        raise TargetCurveEngineError('anchor_band_hz: the first frequency must be below the second', 'out_of_range')
    return low, high


# ---- fit -----------------------------------------------------------------------------------------
def fit_cut_only_peq(measurement, target=DEFAULT_CURVE, *, sample_rate_hz=48000, max_filters=8, min_gain_db=-12.0,
                     max_gain_db=0.0, q_min=0.5, q_max=10.0, min_peak_prominence_db=1.0, anchor_mode='band_median',
                     anchor_band_hz=(500.0, 2000.0), anchor_percentile=50.0, limiter_ceiling_dbfs=-1.0,
                     sweep_ceiling_dbfs=-18.0, identify_ceiling_dbfs=-24.0, play_cap_minutes=120, delay_ms=0.0,
                     manual_filters=None):
    """Fit cut-only peaking filters that bring a measured response down to a target curve; plain JSON.

    ``measurement`` lists (freq_hz, spl_db) pairs or objects; only 20 Hz to 20 kHz is used. ``target`` is a built-in
    name or custom (freq_hz, rel_db) points. ``manual_filters`` are evaluated instead of fitted ones; they can also be
    shelves.

    A broken safety bound gives the verdict FAIL and no filters. Other unusable input raises TargetCurveEngineError.
    """
    measured = _points(measurement, 'measurement', 'spl_db', MEASURED_POINTS, MEASURED_HZ, MEASURED_DB)
    given = len(measured)
    measured = tuple(point for point in measured if AUDIO_BAND_HZ[0] <= point[0] <= AUDIO_BAND_HZ[1])
    if len(measured) < MEASURED_POINTS[0]:
        raise TargetCurveEngineError(f'measurement: needs at least {MEASURED_POINTS[0]} points from 20 Hz to 20 kHz',
                                     'invalid_points')
    curve_id, curve = resolve_curve(target)
    options = {'sample_rate_hz': _sample_rate(sample_rate_hz),
               'max_filters': _whole(max_filters, 'max_filters', FILTER_COUNT),
               'min_gain_db': _finite(min_gain_db, 'min_gain_db'), 'max_gain_db': _finite(max_gain_db, 'max_gain_db'),
               'q_min': _number(q_min, 'q_min', Q_LIMITS), 'q_max': _number(q_max, 'q_max', Q_LIMITS),
               'min_peak_prominence_db': _finite(min_peak_prominence_db, 'min_peak_prominence_db'),
               'anchor_mode': _choice(anchor_mode, 'anchor_mode', ANCHOR_MODES),
               'anchor_band_hz': list(_anchor_band(anchor_band_hz)),
               'anchor_percentile': _number(anchor_percentile, 'anchor_percentile', ANCHOR_PERCENTILE)}
    if options['q_min'] > options['q_max']:
        raise TargetCurveEngineError('q_min: must not be above q_max', 'out_of_range')
    if options['min_peak_prominence_db'] <= 0:
        raise TargetCurveEngineError('min_peak_prominence_db: must be above 0', 'out_of_range')
    if options['min_gain_db'] <= 0:         # a positive one is a safety violation, below
        _number(min_gain_db, 'min_gain_db', MIN_GAIN_DB, ' dB')
        if options['max_gain_db'] < options['min_gain_db']:
            raise TargetCurveEngineError('max_gain_db: must not be below min_gain_db', 'out_of_range')
    settings = {name: _finite(value, name) for name, value in (
        ('limiter_ceiling_dbfs', limiter_ceiling_dbfs), ('sweep_ceiling_dbfs', sweep_ceiling_dbfs),
        ('identify_ceiling_dbfs', identify_ceiling_dbfs), ('play_cap_minutes', play_cap_minutes),
        ('delay_ms', delay_ms))}
    manual = None if manual_filters is None else _manual_filters(manual_filters, options)

    checks = [_gain_check('max_gain_db', options['max_gain_db']), _gain_check('min_gain_db', options['min_gain_db']),
              *(_gain_check(f'manual_filters[{index}].gain_db', item['gain_db'])
                for index, item in enumerate(manual or ())),
              *_output_checks(settings['limiter_ceiling_dbfs'], settings['delay_ms']),
              _at_most('sweep_ceiling_dbfs', settings['sweep_ceiling_dbfs'], SWEEP_MAX_DBFS,
                       'A louder measurement sweep can damage a tweeter.'),
              _at_most('identify_ceiling_dbfs', settings['identify_ceiling_dbfs'], IDENTIFY_MAX_DBFS,
                       'A louder identification signal can startle or do damage.'),
              _within('play_cap_minutes', settings['play_cap_minutes'], PLAY_CAP_MINUTES, 'min',
                      'Playback must end by itself.')]
    if manual:
        checks += _response_checks(manual, options['sample_rate_hz'])
    safe = all(check['status'] == 'pass' for check in checks)

    offset = _anchor(measured, curve, options['anchor_band_hz'], options['anchor_mode'], options['anchor_percentile'])
    freqs = [freq for freq, _ in measured]
    targets = [_interpolate(curve, freq) + offset for freq in freqs]
    before = [level - wanted for (_, level), wanted in zip(measured, targets)]
    filters, eq = _fit(freqs, before, options, manual) if safe else ([], [0.0] * len(freqs))
    after = [error + cut for error, cut in zip(before, eq)]
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': safe,
        'verdict': 'PASS' if safe else 'FAIL', 'safety_checks': checks,
        'target_curve_id': curve_id, 'anchor_mode': options['anchor_mode'], 'anchor_offset_db': round(offset, 4) + 0.0,
        'options': options, 'filters': filters, 'metrics': _metrics(freqs, before, after, len(filters)),
        'sbir_nulls': [_null_note(freqs[bottom], before[bottom], low, high)
                       for _, bottom, _, low, high in _find_nulls(freqs, before)],
        'predicted_response': [
            {name: round(value, 4) + 0.0 for name, value in (
                ('freq_hz', freq), ('measured_db', level), ('target_db', wanted), ('eq_db', cut),
                ('predicted_db', level + cut), ('error_before_db', old), ('error_after_db', new))}
            for (freq, level), wanted, cut, old, new in zip(measured, targets, eq, before, after)],
        'points_outside_band': given - len(measured),
        'safety': {**settings, 'cut_only': safe, 'verdict': 'PASS' if safe else 'FAIL',
                   'failures': [check['message'] for check in checks if check['status'] == 'fail']},
        'safety_note': SAFETY_NOTE}


def _fit(freqs, before, options, manual):
    """(filters, their gain at every point)."""
    if manual is None:
        solver, chosen = _Solver(*_reduce(freqs, before), options), []
        while len(chosen) < options['max_filters'] and (found := solver.step()):
            chosen.append(found)
    else:
        chosen = [(item, item['freq_hz']) for item in manual]
    rate, weights = options['sample_rate_hz'], _weights(freqs)
    filters, eq, errors = [], [0.0] * len(freqs), before
    for index, (item, peak) in enumerate(chosen, 1):
        eq = [total + cut for total, cut in zip(eq, _filter_db(item, freqs, rate))]
        left = [error + cut for error, cut in zip(before, eq)]
        at = min(range(len(freqs)), key=lambda place: abs(math.log(freqs[place] / peak)))
        gained = _rms(_above(errors), weights) - _rms(_above(left), weights)
        filters.append({
            'index': index, **item, 'sample_rate_hz': rate, 'peak_hz': round(freqs[at], 4),
            'peak_before_db': round(errors[at], 4) + 0.0, 'peak_after_db': round(left[at], 4) + 0.0,
            'contribution_rms_reduction_db': round(gained, 4) + 0.0,
            'coefficients': biquad_coefficients(item['freq_hz'], item['gain_db'], item['q'], rate, item['type'])})
        errors = left
    return filters, eq


def _metrics(freqs, before, after, count):
    weights = _weights(freqs)
    values = {'before_rms_error_db': _rms(before, weights), 'after_rms_error_db': _rms(after, weights),
              'rms_improvement_db': _rms(before, weights) - _rms(after, weights),
              'before_above_target_rms_db': _rms(_above(before), weights),
              'after_above_target_rms_db': _rms(_above(after), weights),
              'before_max_peak_above_target_db': max(_above(before)),
              'after_max_peak_above_target_db': max(_above(after))}
    return {**{name: round(value, 4) + 0.0 for name, value in values.items()}, 'filter_count': count}


def compare_curves(measurement, curves=None, *, max_filters=8, sample_rate_hz=48000):
    """The metrics of a fit to each of several built-in curves."""
    names = list(CURVES) if curves is None else curves
    if not isinstance(names, (list, tuple)) or not names:
        raise TargetCurveEngineError('curves: must be a list of names', 'unknown_name')
    for name in names:
        _choice(name, 'curves', CURVES)
    if len(set(names)) != len(names):
        raise TargetCurveEngineError('curves: a name is given twice', 'invalid_argument')
    rows = []
    for name in names:
        fit = fit_cut_only_peq(measurement, name, max_filters=max_filters, sample_rate_hz=sample_rate_hz)
        rows.append({'target_curve_id': name, 'verdict': fit['verdict'], 'anchor_offset_db': fit['anchor_offset_db'],
                     'deepest_cut_db': min((item['gain_db'] for item in fit['filters']), default=0.0),
                     'null_count': len(fit['sbir_nulls']), 'metrics': fit['metrics']})
    safe = all(row['verdict'] == 'PASS' for row in rows)
    return {'schema_version': SCHEMA_VERSION, 'ok': safe, 'verdict': 'PASS' if safe else 'FAIL', 'comparison': rows,
            'note': 'Every error is relative to its own curve, so a smaller one means an easier target, not a better '
                    'sound.', 'safety_note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def emit_camilladsp_config(fit, *, limiter_ceiling_dbfs=None, delay_ms=None):
    """A CamillaDSP 4.1 configuration of a fit as a dict: the filters, the delay if there is one, then the limiter.

    The limiter ceiling and the delay are those of the fit unless given. The filters are checked again. Raises
    SafetyViolation for a fit with the verdict FAIL or a value outside its safety bound.
    """
    try:
        verdict, filters = fit['verdict'], fit['filters']
        rate = _sample_rate(fit['options']['sample_rate_hz'])
        limiter = _finite(fit['safety']['limiter_ceiling_dbfs'] if limiter_ceiling_dbfs is None
                          else limiter_ceiling_dbfs, 'limiter_ceiling_dbfs')
        delay = _finite(fit['safety']['delay_ms'] if delay_ms is None else delay_ms, 'delay_ms')
        chosen = _manual_filters([{name: item[name] for name in ('type', 'freq_hz', 'gain_db', 'q')}
                                  for item in filters],
                                 {'sample_rate_hz': rate, 'max_filters': FILTER_COUNT[1],
                                  'min_gain_db': MIN_GAIN_DB[0], 'q_min': Q_LIMITS[0], 'q_max': Q_LIMITS[1]})
    except (KeyError, TypeError):
        raise TargetCurveEngineError('fit: is not a result of fit_cut_only_peq', 'invalid_argument') from None
    checks = [*_output_checks(limiter, delay),
              *(_gain_check(f'filters[{index}].gain_db', item['gain_db']) for index, item in enumerate(chosen)),
              *_response_checks(chosen, rate)]
    reasons = [check['message'] for check in checks if check['status'] == 'fail']
    if verdict != 'PASS':
        known = fit['safety'].get('failures')
        known = [str(reason) for reason in known] if isinstance(known, (list, tuple)) else []
        reasons = known + [reason for reason in reasons if reason not in known] or ['The fit did not pass.']
    if reasons:
        raise SafetyViolation(reasons)
    table = {f"peq_{index:02d}": {'type': 'Biquad', 'parameters': {
        'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
        for index, item in enumerate(chosen, 1)}
    if delay > 0:
        table['alignment_delay'] = {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms', 'subsample': False}}
    table['safety_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter, 'soft_clip': False}}
    return {'devices': {'samplerate': rate, 'chunksize': 1024,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                        'playback': {'type': 'Stdout', 'channels': 2, 'format': 'F32_LE'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(table)}]}


_PLAIN = re.compile('[A-Za-z][A-Za-z0-9_]*')
_WORDS = frozenset({'true', 'false', 'null', 'yes', 'no', 'on', 'off', 'y', 'n'})


def _scalar(value):
    if isinstance(value, str) and _PLAIN.fullmatch(value) and value.lower() not in _WORDS:
        return value
    if isinstance(value, float) and value.is_integer():
        return f'{value:.1f}'               # YAML 1.1 reads 1e+16 as a text
    text = json.dumps(value, allow_nan=False)
    if isinstance(value, float) and '.' not in text:
        return text.replace('e', '.0e')     # and 1e-05 too
    return text


def _yaml_lines(value, indent):
    """The lines of a dict of dicts, of lists of dicts, of flat lists and of scalars."""
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict) and item:
            yield f'{pad}{_scalar(key)}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{_scalar(key)}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        elif isinstance(item, list):
            yield f"{pad}{_scalar(key)}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f'{pad}{_scalar(key)}: {_scalar(item)}'


def config_to_yaml(config):
    """A configuration of ``emit_camilladsp_config`` as YAML text."""
    return '\n'.join(_yaml_lines(config, 0)) + '\n'


def emit_camilladsp_yaml(fit, *, limiter_ceiling_dbfs=None, delay_ms=None):
    """``emit_camilladsp_config`` as commented YAML text."""
    config = emit_camilladsp_config(fit, limiter_ceiling_dbfs=limiter_ceiling_dbfs, delay_ms=delay_ms)
    # The name goes into a comment, where a line break would end the comment and add settings.
    curve_id = _choice(fit.get('target_curve_id'), 'fit.target_curve_id', (*CURVES, 'custom'))
    return (f'# CamillaDSP 4.1, cut-only room correction to the target curve {curve_id}.\n'
            '# Set devices.capture and devices.playback for your system. Keep safety_limiter last.\n'
            + config_to_yaml(config))


def lint_config(config):
    """The report of dsp_linter for a configuration that must not boost at all."""
    from .dsp_linter import lint_dsp_config
    return lint_dsp_config(config, max_gain_db=0.0)


# ---- presets -------------------------------------------------------------------------------------
# base: SPL; low: corner of the speaker in Hz and slope in dB per octave; tilt: dB per decade above 1 kHz;
# shapes: room modes, boundary gain, glare and nulls as (Hz, dB, width in octaves); echo: a reflection as
# (longer way in m, strength), which fades with the frequency.
PRESETS = {
    'concrete_two_car_garage': {
        'description': 'A closed 6.1 x 5.8 x 2.6 m garage of concrete: strong axial modes and a hard slap echo.',
        'curve': 'garage_workshop_clarity', 'count': 80, 'base': 82.0, 'low': (34, 12), 'tilt': -2.0,
        'shapes': ((28.1, 5, .22), (57, 9.5, .2), (66, 5, .14), (118, 6, .2), (88, -13, .11), (235, -8, .1),
                   (180, 3.5, .3), (2600, 2, .5), (7800, 4.5, .45)), 'echo': (1.9, .22)},
    'drywall_workshop': {
        'description': 'A 7.3 x 4.3 x 2.7 m workshop with drywall on studs, which soaks up some deep bass.',
        'curve': 'garage_workshop_clarity', 'count': 72, 'base': 80.0, 'low': (42, 12), 'tilt': -2.5,
        'shapes': ((47, 5, .25), (80, 6.5, .22), (127, 5, .22), (104, -9, .1), (310, -7.5, .11), (420, 2.5, .3),
                   (3400, 2.5, .4), (9000, 2.5, .5)), 'echo': (2.6, .15)},
    'open_bay_driveway': {
        'description': 'The bay door is open towards the driveway: little bass support and a bounce from the ground.',
        'curve': 'outdoor_open_air', 'count': 64, 'base': 78.0, 'low': (58, 12), 'tilt': -1.5,
        'shapes': ((72, 3.5, .3), (140, 4, .3), (205, -10, .12), (620, -6.5, .12), (900, 2, .4), (5200, 3, .5)),
        'echo': (1.2, .2)},
    'quiet_hours_sub_boom': {
        'description': 'A subwoofer near a wall late at night: a wide boom around 40 Hz that travels to the neighbors.',
        'curve': 'quiet_hours_bass_tame', 'count': 84, 'base': 66.0, 'low': (22, 18), 'tilt': -2.0,
        'shapes': ((38, 11, .45), (62, 6, .2), (98, -10, .11), (145, 3.5, .25), (270, -6.5, .1), (3000, 1.5, .5)),
        'echo': (3.1, .14)},
    'corner_loaded_monitors': {
        'description': 'Bookshelf monitors in the corners on a bench: heavy boundary gain and early reflections.',
        'curve': 'harman_2018', 'count': 96, 'base': 84.0, 'low': (48, 24), 'tilt': -2.2,
        'shapes': ((62, 8, .3), (115, 8.5, .4), (190, 4, .25), (152, -12, .09), (440, -9, .1), (1300, 3.5, .2),
                   (6500, 2.5, .3)), 'echo': (.9, .24)},
    'bright_slap_echo_bay': {
        'description': 'A bare bay with steel doors and an epoxy floor: harsh from 5 to 12 kHz, with flutter echo.',
        'curve': 'bk_room_tilt', 'count': 90, 'base': 81.0, 'low': (40, 12), 'tilt': -.5,
        'shapes': ((52, 6, .2), (96, 4.5, .2), (73, -9.5, .11), (350, -7, .1), (2300, 3, .25), (5600, 5, .3),
                   (9500, 6.5, .35)), 'echo': (1.5, .25)},
}


@functools.lru_cache(maxsize=None)
def _preset_points(name):
    preset, points = PRESETS[name], []
    (corner, slope), (way, strength) = preset['low'], preset['echo']
    for index in range(preset['count']):
        freq = round(20 * 1000 ** (index / (preset['count'] - 1)), 2)
        level = preset['base'] - 10 * math.log10(1 + (corner / freq) ** (slope / (10 * math.log10(2))))
        level += preset['tilt'] * max(math.log10(freq / 1000), 0)
        level += sum(gain * math.exp(-(math.log2(freq / center) / width) ** 2 / 2)
                     for center, gain, width in preset['shapes'])
        echo = strength * math.exp(-freq / 6000)
        level += 20 * math.log10(abs(1 + echo * cmath.exp(-2j * math.pi * freq * way / SPEED_OF_SOUND_MPS)))
        points.append((freq, round(level, 2)))
    return tuple(points)


def get_preset(name):
    """One synthetic measurement as plain JSON; its ``points`` go into ``fit_cut_only_peq``."""
    preset = PRESETS[_choice(name, 'preset', PRESETS)]
    return {'id': name, 'description': preset['description'], 'recommended_curve': preset['curve'],
            'points': [{'freq_hz': freq, 'spl_db': level} for freq, level in _preset_points(name)]}


def list_presets():
    return [get_preset(name) for name in PRESETS]


# ---- JSON files ----------------------------------------------------------------------------------
# The quantifiers are possessive and the closing quote is optional, so a broken text takes linear time.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*+"?|[\[{]|[\]}]', re.S)


def parse_json(data, field='input'):
    """The value of JSON text or bytes. The size and the nesting are checked before it is parsed, without recursion."""
    if not isinstance(data, (str, bytes)):
        raise TargetCurveEngineError(f'{field}: must be text or bytes', 'invalid_json')
    try:
        size = len(data if isinstance(data, bytes) else data.encode('utf-8'))
        if size > MAX_JSON_BYTES:
            raise TargetCurveEngineError(f'{field}: is larger than {MAX_JSON_BYTES} bytes', 'too_large')
        text = data.decode('utf-8-sig') if isinstance(data, bytes) else data
    except UnicodeError:
        raise TargetCurveEngineError(f'{field}: is not UTF-8 text', 'invalid_json') from None
    depth = 0
    for token in _TOKEN.finditer(text):
        mark = token[0]
        if mark in ('[', '{'):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise TargetCurveEngineError(f'{field}: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_deep')
        elif mark in (']', '}'):
            depth -= 1

    def refuse(word):
        raise TargetCurveEngineError(f'{field}: {word} is not a finite number', 'invalid_number')

    def unique(pairs):
        found = dict(pairs)
        if len(found) != len(pairs):
            raise TargetCurveEngineError(f'{field}: an object has a field twice', 'invalid_json')
        return found

    try:
        return json.loads(text, parse_constant=refuse, object_pairs_hook=unique)
    except TargetCurveEngineError:
        raise
    except (ValueError, RecursionError):
        raise TargetCurveEngineError(f'{field}: is not valid JSON', 'invalid_json') from None


def read_json_file(path, field):
    """The JSON value in a regular file. The path is not repeated in an error."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise TargetCurveEngineError(f'{field}: is not a regular file', 'file_unreadable')
            data = stream.read(MAX_JSON_BYTES + 1)
    except OSError as error:
        raise TargetCurveEngineError(f"{field}: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except TargetCurveEngineError:
        raise
    except ValueError:                      # a null byte in the path
        raise TargetCurveEngineError(f'{field}: is not a usable path', 'file_unreadable') from None
    return parse_json(data, field)


# ---- command line --------------------------------------------------------------------------------
def _write(stream, text):
    """Print a text; False if the reader, like head, has left. That is no error, and the verdict still counts."""
    if stream is None:                      # closed from the start; print would take stdout instead
        return False
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        try:
            os.dup2(sink, stream.fileno())
        finally:
            os.close(sink)
        return False
    return True


def _emit(text):
    return _write(sys.stdout, text)


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}")

    def exit(self, status=0, message=None):
        if message:
            _write(sys.stderr, message.rstrip('\n'))
        sys.exit(status)

    def print_help(self, file=None):
        _write(file or sys.stdout, self.format_help().rstrip('\n'))


def _numeric(text):
    try:
        return int(text)
    except ValueError:
        return float(text)


_numeric.__name__ = 'number'                # the name in the message of argparse

_FIT_OPTIONS = (
    ('--min-gain-db', 'min_gain_db', 'deepest cut of one filter, -18 to -0.5 (default -12)'),
    ('--max-gain-db', 'max_gain_db', 'smallest cut of one filter; above 0 is refused (default 0)'),
    ('--q-min', 'q_min', 'lowest Q, 0.5 to 12 (default 0.5)'), ('--q-max', 'q_max', 'highest Q (default 10)'),
    ('--anchor-percentile', 'anchor_percentile', 'for --anchor-mode percentile, 25 to 75 (default 50)'),
    ('--limiter-ceiling', 'limiter_ceiling_dbfs', 'dBFS, -12.0 to -0.1 (default -1)'),
    ('--sweep-ceiling', 'sweep_ceiling_dbfs', 'dBFS, at most -12 (default -18)'),
    ('--identify-ceiling', 'identify_ceiling_dbfs', 'dBFS, at most -20 (default -24)'),
    ('--play-cap-minutes', 'play_cap_minutes', '1 to 240 (default 120)'),
    ('--delay-ms', 'delay_ms', '0 to 20 (default 0)'))


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.target_curve_engine', allow_abbrev=False,
                     description='Target curves and a cut-only equalizer fit for a measured room. Read-only.',
                     epilog='Exit status: 0 PASS, 1 FAIL (a safety bound), 2 invalid input or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name, text):
        found = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        found.add_argument('--json', action='store_true', help='print JSON')
        return found

    command('curves', 'List the target curves.').add_argument('--curve', metavar='NAME', help='only this one')
    command('presets', 'List the synthetic room measurements.').add_argument(
        '--preset', metavar='NAME', help='only this one, with its points')
    fit = command('fit', 'Fit cut-only filters to a measurement.')
    compare = command('compare', 'Fit a measurement to several target curves.')
    emit = command('emit-yaml', 'Fit, and print a CamillaDSP configuration.')
    for item in (fit, compare, emit):
        source = item.add_mutually_exclusive_group(required=True)
        source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        source.add_argument('--input', metavar='PATH', help='JSON file with [freq_hz, spl_db] points')
        item.add_argument('--max-filters', type=int, metavar='N', help='1 to 16 (default 8)')
        item.add_argument('--sample-rate', dest='sample_rate_hz', type=int, metavar='N',
                          help=f"{', '.join(map(str, SAMPLE_RATES_HZ))} (default 48000)")
    compare.add_argument('--curves', metavar='NAME,NAME', help='default: all built-in curves')
    for item in (fit, emit):
        target = item.add_mutually_exclusive_group()
        target.add_argument('--curve', metavar='NAME',
                            help=f"{', '.join(CURVES)} (default: that of the preset, or {DEFAULT_CURVE})")
        target.add_argument('--custom-curve', metavar='PATH', help='JSON file with [freq_hz, rel_db] points')
        item.add_argument('--anchor-mode', metavar='MODE', help=f"{', '.join(ANCHOR_MODES)} (default band_median)")
        item.add_argument('--manual-filters', metavar='PATH',
                          help='JSON file with filters to evaluate instead of fitting: freq_hz, gain_db, q, type')
        for option, name, text in _FIT_OPTIONS:
            item.add_argument(option, dest=name, type=_numeric, metavar='X', help=text)
    emit.add_argument('--verify-lint', action='store_true', help='also check the configuration with dsp_linter')
    return parser


def _measurement(args):
    """(points, recommended curve)."""
    if args.preset is not None:
        preset = get_preset(args.preset)
        return preset['points'], preset['recommended_curve']
    return read_json_file(args.input, '--input'), DEFAULT_CURVE


def _run_fit(args):
    points, curve = _measurement(args)
    if args.custom_curve is not None:
        curve = read_json_file(args.custom_curve, '--custom-curve')
        if isinstance(curve, str):          # a name in a file is not a list of points
            raise TargetCurveEngineError('--custom-curve: must be a list of points', 'invalid_points')
    elif args.curve is not None:
        curve = args.curve
    options = {name: getattr(args, name) for name in ('max_filters', 'sample_rate_hz', 'anchor_mode',
                                                      *(name for _, name, _ in _FIT_OPTIONS))}
    if args.manual_filters is not None:
        options['manual_filters'] = read_json_file(args.manual_filters, '--manual-filters')
        if options['manual_filters'] is None:
            raise TargetCurveEngineError('--manual-filters: must be a list of filters', 'invalid_filter')
    return fit_cut_only_peq(points, curve, **{name: value for name, value in options.items() if value is not None})


def _curves_text(curves):
    lines = []
    for curve in curves:
        lines += [f"{curve['id']}: {curve['name']}", f"  {curve['description']}"]
        if len(curves) == 1:
            lines += ['  Hz         dB', *(f"  {point['freq_hz']:<9g} {point['rel_db']:+.1f}"
                                          for point in curve['points'])]
    return '\n'.join(lines)


def _presets_text(presets):
    lines = []
    for preset in presets:
        lines += [f"{preset['id']}: {preset['description']}",
                  f"  {len(preset['points'])} points, recommended curve {preset['recommended_curve']}"]
        if len(presets) == 1:
            lines += ['  Hz         dB SPL', *(f"  {point['freq_hz']:<9g} {point['spl_db']:.2f}"
                                              for point in preset['points'])]
    return '\n'.join(lines)


def _fit_text(fit):
    found = fit['metrics']
    lines = [f"Cut-only fit: {fit['verdict']}",
             f"  Target             {fit['target_curve_id']}, 0 dB at {fit['anchor_offset_db']:.2f} dB SPL "
             f"({fit['anchor_mode']})",
             *(f"  {title:<18} {found[f'before_{name}']:.2f} dB -> {found[f'after_{name}']:.2f} dB" for title, name in (
                 ('RMS error', 'rms_error_db'), ('RMS above target', 'above_target_rms_db'),
                 ('Highest peak', 'max_peak_above_target_db')))]
    if fit['filters']:
        lines += [f"Filters ({found['filter_count']}, at {fit['options']['sample_rate_hz']} Hz):",
                  '   #  type            Hz   gain dB       Q   peak before -> after dB']
        lines += [f"  {item['index']:>2}  {item['type']:<9} {item['freq_hz']:>8.2f} {item['gain_db']:>9.2f} "
                  f"{item['q']:>7.3f}   {item['peak_before_db']:>11.2f} -> {item['peak_after_db']:.2f}"
                  for item in fit['filters']]
    else:
        lines.append('Filters: none' + (' needed.' if fit['ok'] else ', because a safety check failed.'))
    if fit['sbir_nulls']:
        lines += ['Cancellation nulls, not corrected:',
                  *(f"  {item['freq_hz']:>8.2f} Hz   {item['depth_db']:.1f} dB below the target, Q about "
                    f"{item['estimated_q']:.1f}" for item in fit['sbir_nulls']), f'  {NULL_ADVICE}']
    lines += ['Safety checks:',
              *(f"  [{check['status'].upper()}] {check['message']}" for check in fit['safety_checks'])]
    return '\n'.join([*lines, SAFETY_NOTE])


def _compare_text(report):
    lines = [f"Target curves: {report['verdict']}",
             f"  {'curve':<25} filters  RMS before -> after dB  highest peak before -> after dB  deepest cut dB"]
    for row in report['comparison']:
        found = row['metrics']
        rms, peak = ([found[f'{when}_{name}'] for when in ('before', 'after')]
                     for name in ('rms_error_db', 'max_peak_above_target_db'))
        lines.append(f"  {row['target_curve_id']:<25} {found['filter_count']:>7}  {rms[0]:>10.2f} -> {rms[1]:<8.2f} "
                     f"{peak[0]:>20.2f} -> {peak[1]:<8.2f} {row['deepest_cut_db']:>14.2f}")
    return '\n'.join([*lines, report['note'], SAFETY_NOTE])


def _emit_yaml(args):
    """(report, text). A refused fit gives only comments, so that a saved file never holds an unsafe chain."""
    fit = _run_fit(args)
    report = {'schema_version': SCHEMA_VERSION, 'ok': fit['ok'], 'verdict': fit['verdict'],
              'target_curve_id': fit['target_curve_id'], 'safety_checks': fit['safety_checks'], 'config': None,
              'yaml': None, 'lint': None}
    if not fit['ok']:
        return report, '\n'.join(['# FAIL: no configuration was made.',
                                  *(f'# {reason}' for reason in fit['safety']['failures'])])
    report['config'], text = emit_camilladsp_config(fit), emit_camilladsp_yaml(fit)
    if args.verify_lint:
        lint = lint_config(report['config'])
        report['lint'] = {name: lint[name] for name in ('verdict', 'safe', 'violations', 'warnings')}
        if lint['verdict'] != 'pass':
            report.update(ok=False, verdict='FAIL', config=None)
            return report, '\n'.join(['# FAIL: dsp_linter does not pass the configuration.',
                                      *(f'# {reason}' for reason in lint['violations'] + lint['warnings'])])
        text = f'# dsp_linter: pass\n{text}'
    report['yaml'] = text
    return report, text.rstrip('\n')


def _run(args):
    """(report, text) of one command."""
    if args.command == 'curves':
        if args.curve is not None:
            _choice(args.curve, 'curve', CURVES)
        found = [curve for curve in list_curves() if args.curve in (None, curve['id'])]
        return {'schema_version': SCHEMA_VERSION, 'ok': True, 'curves': found}, _curves_text(found)
    if args.command == 'presets':
        found = list_presets() if args.preset is None else [get_preset(args.preset)]
        return {'schema_version': SCHEMA_VERSION, 'ok': True, 'presets': found}, _presets_text(found)
    if args.command == 'compare':
        names = None if args.curves is None else [name.strip() for name in args.curves.split(',')]
        options = {name: getattr(args, name) for name in ('max_filters', 'sample_rate_hz')
                   if getattr(args, name) is not None}
        report = compare_curves(_measurement(args)[0], names, **options)
        return report, _compare_text(report)
    if args.command == 'emit-yaml':
        return _emit_yaml(args)
    report = _run_fit(args)
    return report, _fit_text(report)


def main(argv=None):
    """Run one command and print its report. 0 is PASS, 1 FAIL, 2 invalid input."""
    args = _parser().parse_args(argv)
    try:
        report, text = _run(args)
    except TargetCurveEngineError as error:
        if not args.json or _emit(_dump({'code': error.code, 'message': error.message})):
            _write(sys.stderr, f'error: {error.message}')
        return 2
    _emit(_dump(report) if args.json else text)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
