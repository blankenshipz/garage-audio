"""Cut-only house-curve targets and PEQ shaping for a garage (stdlib only).

``design(...)`` compares a measured response, or a synthetic one, with a target curve and returns filters that bring it
closer: narrow cuts on modal humps below the Schroeder frequency, only broad shaping above it. Every filter has a gain
of 0 dB or less and every shelf a Q of at most 0.7071. Such a filter is at or below 0 dB at every frequency, so any
chain of them is too: a bass rise is made by lowering everything else, and costs headroom, which is reported.

``camilladsp_config(...)`` gives the same design as a CamillaDSP configuration, checked by ``dsp_linter`` before it is
returned. Both take a ``preset`` and keyword values that replace its values.

Every invalid or unsafe value raises ``HouseCurveError``, a ``ValueError``. Nothing is clamped.

It only calculates: nothing here opens a device or a network connection, plays or applies anything. The command line
reads one file, the measurement, if it is given one.
"""
from __future__ import annotations

import argparse
import bisect
import cmath
import json
import math
import os
import statistics
import sys

from garage_audio import dsp_linter
from garage_audio.early_reflection_comb_filter_engine import to_yaml
from garage_audio.target_curves import MAX_MEASUREMENT_BYTES, TargetCurveError, read_json_file

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.house_curve_target_engine'
SAMPLE_RATE_HZ = 48000

# Hard bounds. A value outside is refused, never clamped.
MAX_GAIN_DB = 0.0
MIN_GAIN_DB = -12.0                     # the deepest cut of one filter
MAX_SHELF_Q, MIN_SHELF_Q = 0.7071, 0.3
MAX_MODAL_Q, MAX_BROAD_Q, MIN_PEAKING_Q = 8.0, 1.2, 0.3
LIMITER_DBFS = (-12.0, -0.1)
ROOM_VOLUME_M3 = (10.0, 2000.0)
RT60_S = (0.1, 5.0)
F3_HZ = (10.0, 300.0)
FILTER_FREQ_HZ = (20.0, 20000.0)
MAX_COMBINED_DB = 0.01
MAX_USER_FILTERS = 8

# Judgements.
EVALUATION_HZ = (30.0, 16000.0)         # the tracking error counts from max(f3, 30 Hz) to 16 kHz
MIDBAND_HZ = (500.0, 2000.0)            # the loudness reference of the headroom cost
MODAL_TOP_HZ = 500.0                    # no narrow filter above this, however high the Schroeder frequency is
HUMP_DB = 1.0                           # a modal hump stands out this much
NULL_DB = -4.0                          # a dip this deep is reported, and left alone
MIN_CUT_DB = 0.25                       # a smaller cut is left out
MIN_GAIN_RMSE_DB = 0.05                 # a filter has to improve the error by this much
HEADROOM_WEIGHT = 0.01                  # dB of error that a dB of lost midband has to be worth
MAX_BROAD_FILTERS, MAX_MODAL_FILTERS = 4, 6
FIT_POINTS_PER_OCTAVE, DENSE_POINTS_PER_OCTAVE = 24, 96

MIN_MEASUREMENT_POINTS, MAX_MEASUREMENT_POINTS, MAX_LEVEL_DB = 8, 20000, 200.0
FILTER_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
SAFETY_RULE = 'Calculation only: nothing was changed and no sound was played.'


class HouseCurveError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- filters -------------------------------------------------------------------------------------
def biquad(kind, freq, gain_db, q, rate=SAMPLE_RATE_HZ):
    """(b0, b1, b2, a1, a2) of an RBJ Audio EQ Cookbook peaking, low-shelf or high-shelf filter, with a0 = 1."""
    omega = 2 * math.pi * freq / rate
    cosine, alpha, size = math.cos(omega), math.sin(omega) / (2 * q), 10 ** (gain_db / 40)
    if kind == 'Peaking':
        b = 1 + alpha * size, -2 * cosine, 1 - alpha * size
        a = 1 + alpha / size, -2 * cosine, 1 - alpha / size
    elif kind in ('Lowshelf', 'Highshelf'):
        side = 1 if kind == 'Highshelf' else -1
        up, down, root = size + 1, (size - 1) * side, 2 * math.sqrt(size) * alpha
        b = (size * (up + down * cosine + root), -2 * size * (down + up * cosine),
             size * (up + down * cosine - root))
        a = up - down * cosine + root, 2 * (down - up * cosine), up - down * cosine - root
    else:
        raise HouseCurveError(f"type: must be one of {', '.join(FILTER_TYPES)}")
    return b[0] / a[0], b[1] / a[0], b[2] / a[0], a[1] / a[0], a[2] / a[0]


def transfer(kind, freq, gain_db, q, freqs, rate=SAMPLE_RATE_HZ):
    """The complex transfer function of one filter at every frequency."""
    b0, b1, b2, a1, a2 = biquad(kind, freq, gain_db, q, rate)
    delays = [cmath.exp(-2j * math.pi * f / rate) for f in freqs]
    return [(b0 + z * (b1 + z * b2)) / (1 + z * (a1 + z * a2)) for z in delays]


def magnitude_db(kind, freq, gain_db, q, freqs, rate=SAMPLE_RATE_HZ):
    return [20 * math.log10(abs(h)) for h in transfer(kind, freq, gain_db, q, freqs, rate)]


def combined_db(filters, freqs):
    """The level of a chain of report filters: the magnitude of the product of their transfer functions."""
    total = [1 + 0j] * len(freqs)
    for f in filters:
        total = [x * h for x, h in zip(total, transfer(f['type'], f['freq'], f['gain_db'], f['q'], freqs))]
    return [20 * math.log10(abs(h)) for h in total]


def log_grid(low, high, per_octave):
    steps = max(1, math.ceil(math.log2(high / low) * per_octave))
    return [low * (high / low) ** (i / steps) for i in range(steps)] + [high]


def schroeder_hz(room_volume_m3, rt60_s):
    """2000 sqrt(RT60 / V): below it single room modes dominate, above it they overlap."""
    volume = _number(room_volume_m3, 'room_volume_m3', *ROOM_VOLUME_M3, 'm3')
    return 2000.0 * math.sqrt(_number(rt60_s, 'rt60_s', *RT60_S, 's') / volume)


# ---- targets -------------------------------------------------------------------------------------
def _slope(freq, per_octave, low, high):
    return -per_octave * math.log2(min(max(freq, low), high) / low)


def _harman(rise):
    return lambda freq: (magnitude_db('Highshelf', 105.0, -rise, MAX_SHELF_Q, (freq,))[0]
                         + _slope(freq, 0.5, 2000.0, 20000.0))


def _late_night(freq):
    return magnitude_db('Lowshelf', 48.0, -7.0, MAX_SHELF_Q, (freq,))[0]


# name: (description, bass rise over the midband in dB, level in dB at a frequency; 0 dB is the highest point)
TARGETS = {
    'harman_6db': ('Harman-style +6 dB bass rise below about 105 Hz, gentle roll-off above 2 kHz', 6.0, _harman(6.0)),
    'harman_8db': ('Harman-style +8 dB bass rise below about 105 Hz, gentle roll-off above 2 kHz', 8.0, _harman(8.0)),
    'bk_tilt': ('Bruel & Kjaer style tilt: -0.8 dB per octave from 100 Hz to 16 kHz, flat outside', None,
                lambda freq: _slope(freq, 0.8, 100.0, 16000.0)),
    'toole_in_room': ('predicted in-room slope of a speaker with a flat direct sound: -0.5 dB per octave', None,
                      lambda freq: _slope(freq, 0.5, 20.0, 20000.0)),
    'garage_workshop_warm': ('flat to 2 kHz, then -1.5 dB per octave against glare from concrete and steel', None,
                             lambda freq: _slope(freq, 1.5, 2000.0, 16000.0)),
    'late_night_bass_tamed': ('up to 7 dB less low bass, from about 80 Hz down, for the neighbors', None, _late_night),
}


def target_db(family, freqs):
    """The target at every frequency. Its highest point is 0 dB, so cuts alone can reach it."""
    return [TARGETS[_family(family)][2](freq) for freq in freqs]


# ---- presets -------------------------------------------------------------------------------------
# The synthetic room: (freq_hz, level_db, q) bells on a flat response, negative for a null.
DEFAULT_ROOM = ((42.0, 6.0, 4.5), (68.0, 4.0, 5.0), (96.0, -8.0, 6.0), (3500.0, 1.5, 0.7))


def _preset(description, target, volume, rt60, f3, room, **more):
    return {'description': description, 'target': target, 'room_volume_m3': volume, 'rt60_s': rt60, 'f3_hz': f3,
            'synthetic_room': room, **more}


PRESETS = {
    'bright_concrete_garage_harman_6db': _preset(
        'bare concrete two-car garage, bright treble, Harman +6 dB bass', 'harman_6db', 95.0, 1.1, 38.0,
        ((45.0, 5.0, 4.5), (74.0, 4.0, 5.0), (110.0, -7.0, 6.0), (4500.0, 4.0, 0.6))),
    'two_car_modal_bass_bk_tilt': _preset(
        'two-car garage with strong bass modes, downward tilt', 'bk_tilt', 90.0, 0.7, 32.0,
        ((37.0, 9.0, 5.0), (57.0, 6.0, 6.0), (82.0, -9.0, 6.0), (118.0, 5.0, 6.0))),
    'workshop_fatigue_tamer': _preset(
        'workshop with steel shelves and a concrete floor, less glare', 'garage_workshop_warm', 60.0, 0.9, 50.0,
        ((62.0, 4.0, 5.0), (3000.0, 3.0, 0.7), (8000.0, 2.5, 0.8))),
    'late_night_suburban_tamed': _preset(
        'attached suburban garage at night, less low bass', 'late_night_bass_tamed', 80.0, 0.5, 30.0,
        ((40.0, 6.0, 4.0), (70.0, 4.0, 5.0), (105.0, -6.0, 6.0))),
    'unsafe_positive_bass_boost': _preset(
        'a request for a +6 dB bass boost, which is refused', 'harman_6db', 90.0, 0.7, 40.0, DEFAULT_ROOM,
        filters=({'type': 'Lowshelf', 'freq': 100.0, 'gain_db': 6.0, 'q': 0.7},)),
    'unsafe_shelf_q_overshoot': _preset(
        'a request for a shelf Q of 1.2, which overshoots and is refused', 'harman_6db', 90.0, 0.7, 40.0, DEFAULT_ROOM,
        shelf_q=1.2),
}
DEFAULTS = {'target': 'harman_6db', 'room_volume_m3': 90.0, 'rt60_s': 0.7, 'f3_hz': 40.0, 'limiter_dbfs': -1.0,
            'shelf_q': MAX_SHELF_Q, 'allow_boost': False, 'filters': (), 'measurement': None,
            'synthetic_room': DEFAULT_ROOM}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low, high, unit='', code='invalid_argument'):
    """A finite float from low to high; a bool, NaN, an infinity or a text is refused."""
    if type(value) not in (int, float) or not low <= value <= high:
        raise HouseCurveError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip(), code)
    return float(value) + 0.0


def _family(name):
    if type(name) is not str or name not in TARGETS:
        raise HouseCurveError(f"target: must be one of {', '.join(TARGETS)}", 'unknown_target')
    return name


def _measurement(points):
    """(freqs, levels) of a measurement, which has to cover the band that is judged."""
    def refuse(text):
        raise HouseCurveError(f'measurement: {text}', 'invalid_measurement')

    if not isinstance(points, (list, tuple)) or \
            not MIN_MEASUREMENT_POINTS <= len(points) <= MAX_MEASUREMENT_POINTS:
        refuse(f'must be a list of {MIN_MEASUREMENT_POINTS} to {MAX_MEASUREMENT_POINTS} points')
    freqs, levels = [], []
    for index, point in enumerate(points):
        where = f'measurement[{index}]'
        if not isinstance(point, dict) or set(point) != {'freq_hz', 'db'}:
            refuse(f'point {index} must be an object with freq_hz and db')
        freqs.append(_number(point['freq_hz'], f'{where}.freq_hz', 1.0, 200000.0, 'Hz', 'invalid_measurement'))
        levels.append(_number(point['db'], f'{where}.db', -MAX_LEVEL_DB, MAX_LEVEL_DB, 'dB', 'invalid_measurement'))
        if index and freqs[-1] <= freqs[-2]:
            refuse(f'point {index}: freq_hz must be above the one before it')
    return freqs, levels


def _interpolate(freqs, levels, at):
    """Linear in log frequency between the points, level outside."""
    result = []
    for freq in at:
        i = bisect.bisect_right(freqs, freq)
        if i in (0, len(freqs)):
            result.append(levels[0 if i == 0 else -1])
        else:
            share = math.log(freq / freqs[i - 1]) / math.log(freqs[i] / freqs[i - 1])
            result.append(levels[i - 1] + share * (levels[i] - levels[i - 1]))
    return result


def _region(freq, schroeder):
    return 'below_schroeder' if freq < schroeder else 'above_schroeder'


def _narrow_top(schroeder):
    return min(schroeder, MODAL_TOP_HZ)


def _user_filters(items, schroeder):
    if not isinstance(items, (list, tuple)) or len(items) > MAX_USER_FILTERS:
        raise HouseCurveError(f'filters: must be a list of at most {MAX_USER_FILTERS} filters')
    result = []
    for index, item in enumerate(items):
        where = f'filters[{index}]'
        if not isinstance(item, dict) or set(item) != {'type', 'freq', 'gain_db', 'q'}:
            raise HouseCurveError(f'{where}: must be an object with type, freq, gain_db and q')
        kind, gain = item['type'], item['gain_db']
        if kind not in FILTER_TYPES:
            raise HouseCurveError(f"{where}.type: must be one of {', '.join(FILTER_TYPES)}")
        if type(gain) in (int, float) and gain > MAX_GAIN_DB:
            raise HouseCurveError(f'Refused: positive gain ({min(gain, 1e9):+g} dB). This engine only cuts; a bass rise is made '
                                  'by lowering everything else.', 'boost_refused')
        freq = _number(item['freq'], f'{where}.freq', *FILTER_FREQ_HZ, 'Hz')
        gain = _number(gain, f'{where}.gain_db', MIN_GAIN_DB, MAX_GAIN_DB, 'dB')
        if kind == 'Peaking':
            top = MAX_MODAL_Q if freq < _narrow_top(schroeder) else MAX_BROAD_Q
            q = _number(item['q'], f'{where}.q', MIN_PEAKING_Q, top, f'at {freq:g} Hz', 'unsafe_filter')
        else:
            q = _shelf_q(item['q'], f'{where}.q')
        result.append({'type': kind, 'freq': freq, 'gain_db': gain, 'q': q})
    return result


def _shelf_q(value, name):
    if type(value) in (int, float) and value > MAX_SHELF_Q:
        raise HouseCurveError(f'Refused: {name} {min(value, 1e9):g}. A shelf Q above {MAX_SHELF_Q:g} overshoots 0 dB, also with '
                              'a negative gain.', 'shelf_q_refused')
    return _number(value, name, MIN_SHELF_Q, MAX_SHELF_Q)


def _setup(preset, values):
    if unknown := sorted(set(values) - (set(DEFAULTS) - {'synthetic_room'})):
        raise HouseCurveError(f"unknown value: {', '.join(unknown)}")
    if preset is not None and (type(preset) is not str or preset not in PRESETS):
        raise HouseCurveError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    given = {**DEFAULTS, **(PRESETS[preset] if preset else {}), **values}
    if type(given['allow_boost']) is not bool:
        raise HouseCurveError('allow_boost: must be true or false')
    if given['allow_boost']:
        raise HouseCurveError('Refused: a boost cannot be allowed. This engine only cuts.', 'boost_refused')
    schroeder = schroeder_hz(given['room_volume_m3'], given['rt60_s'])
    setup = {'target': _family(given['target']), 'room_volume_m3': float(given['room_volume_m3']),
             'rt60_s': float(given['rt60_s']), 'schroeder': schroeder,
             'f3_hz': _number(given['f3_hz'], 'f3_hz', *F3_HZ, 'Hz'),
             'limiter_dbfs': _number(given['limiter_dbfs'], 'limiter_dbfs', *LIMITER_DBFS, 'dBFS', 'unsafe_limiter'),
             'shelf_q': _shelf_q(given['shelf_q'], 'shelf_q'), 'filters': _user_filters(given['filters'], schroeder),
             'measurement': None, 'synthetic_room': given['synthetic_room']}
    if given['measurement'] is not None:
        freqs, levels = _measurement(given['measurement'])
        low = max(setup['f3_hz'], EVALUATION_HZ[0])
        if freqs[0] > low or freqs[-1] < EVALUATION_HZ[1]:
            raise HouseCurveError(f'measurement: must cover {low:g} Hz to {EVALUATION_HZ[1]:g} Hz',
                                  'invalid_measurement')
        setup['measurement'] = freqs, levels
    return setup


def synthetic_response(freqs, f3_hz, room=DEFAULT_ROOM):
    """A flat speaker with a second-order roll-off, 3 dB down at f3, in a room of bells."""
    levels = [-10 * math.log10(1 + (f3_hz / freq) ** 4) for freq in freqs]
    for freq, level, q in room:         # a model of the room, not a filter that is given out
        levels = [x + y for x, y in zip(levels, magnitude_db('Peaking', freq, level, q, freqs))]
    return levels


# ---- fit -----------------------------------------------------------------------------------------
def rmse_db(errors):
    """RMS after removing the best constant offset, the mean: the absolute level is arbitrary."""
    return statistics.pstdev(errors)


def _add(errors, response):
    return [x + y for x, y in zip(errors, response)]


def _smooth(levels):
    """The running median over two octaves: the tonal balance of a response, without humps and nulls."""
    half = FIT_POINTS_PER_OCTAVE
    return [statistics.median(levels[max(0, i - half):i + half + 1]) for i in range(len(levels))]


class _Fit:
    """Two greedy fits, each filter the one that lowers the error most. Broad filters follow the smoothed response, so
    that no hump or null decides the tonal balance; narrow cuts then take the humps that stand out below the Schroeder
    frequency. A null is never a reason to lower everything else, which would only be a boost in disguise."""

    def __init__(self, freqs, measured, target, schroeder, shelf_q):
        self.freqs = freqs
        self.start = [m - t for m, t in zip(measured, target)]
        self.smooth = [m - t for m, t in zip(_smooth(measured), target)]
        self.schroeder, self.narrow_top, self.cache = schroeder, _narrow_top(schroeder), {}
        self.midband = [i for i, f in enumerate(freqs) if MIDBAND_HZ[0] <= f <= MIDBAND_HZ[1]]
        qs = sorted({shelf_q, min(0.5, shelf_q)})
        self.broad = [('Highshelf', f, q) for f in (75, 105, 150, 210, 300, 420, 600, 850, 1200, 1700, 2400, 3400,
                                                    4800, 6800, 9600, 13000) for q in qs]
        self.broad += [('Lowshelf', f, q) for f in (35, 48, 65, 90, 130, 180) for q in qs]
        self.broad += [('Peaking', round(f, 1), q) for f in log_grid(150.0, 12000.0, 3) if f > schroeder
                       for q in (0.6, 0.9, MAX_BROAD_Q)]

    def response(self, kind, freq, gain, q):
        key = kind, freq, gain, q
        if key not in self.cache:
            self.cache[key] = magnitude_db(kind, freq, gain, q, self.freqs)
        return self.cache[key]

    def _apply(self, errors, filters):
        for item in filters:
            errors = _add(errors, self.response(*item))
        return errors

    def _score(self, start, errors):
        """The error, and a little for the headroom that is lost."""
        lost = statistics.fmean(start[i] - errors[i] for i in self.midband)
        return rmse_db(errors) + HEADROOM_WEIGHT * lost

    def _broad_candidates(self, errors):
        mean = statistics.fmean(errors)
        for kind, freq, q in self.broad:
            # The shape is nearly proportional to the gain: least squares gives a first gain.
            shape = self.response(kind, freq, -4.0, q)
            level = statistics.fmean(shape)
            square = sum((s - level) ** 2 for s in shape)
            gain = 4.0 * sum((s - level) * (e - mean) for s, e in zip(shape, errors)) / square if square else 0.0
            if gain <= -MIN_CUT_DB:
                yield kind, freq, max(round(gain, 1), MIN_GAIN_DB), q

    def _humps(self, errors):
        """Cuts at the local maxima that stand out below the Schroeder frequency."""
        middle = statistics.median(errors)
        for i, freq in enumerate(self.freqs):
            freq = round(freq, 1)       # as it is given out, so that rounding cannot move it across the limit
            if freq >= self.narrow_top:
                break
            height = errors[i] - middle
            if height >= HUMP_DB and errors[i] == max(errors[max(0, i - 3):i + 4]):
                for q in (2.0, 3.0, 4.0, 5.0, 6.0, MAX_MODAL_Q):
                    yield 'Peaking', freq, max(-height, MIN_GAIN_DB), q

    def _best(self, start, filters, candidates):
        """The candidate that lowers the score most next to these filters: (score, filter) or None."""
        errors, best = self._apply(start, filters), None
        for item in candidates(errors):
            kind, freq = item[:2]
            if any(kind == other[0] and max(freq / other[1], other[1] / freq) < 1.15 for other in filters):
                continue
            score = self._score(start, _add(errors, self.response(*item)))
            if best is None or score < best[0]:
                best = score, item
        return best

    def _greedy(self, start, candidates, limit):
        filters = []
        while len(filters) < limit:
            best = self._best(start, filters, candidates)
            if best is None or best[0] >= self._score(start, self._apply(start, filters)) - MIN_GAIN_RMSE_DB:
                break
            filters = self._refine(start, [*filters, best[1]], (1.0, 0.25))
            # An earlier choice may no longer be the best one next to the new filter.
            for index in range(len(filters) - 1):
                others = filters[:index] + filters[index + 1:]
                best = self._best(start, others, candidates)
                if best and best[0] < self._score(start, self._apply(start, filters)) - 1e-6:
                    filters[index] = best[1]
            filters = self._refine(start, filters, (0.25,))
        filters = self._refine(start, filters, (0.05,))
        return self._refine(start, [item for item in filters if item[2] <= -MIN_CUT_DB], (0.05,))

    def _refine(self, start, filters, steps):
        """Change one gain at a time as long as that helps."""
        filters = list(filters)
        for step in steps:
            for _ in range(12):
                moved = False
                for index, (kind, freq, gain, q) in enumerate(filters):
                    rest = self._apply(start, filters[:index] + filters[index + 1:])
                    best = self._score(start, _add(rest, self.response(*filters[index])))
                    for change in (-step, step):
                        new = round(min(MAX_GAIN_DB, max(MIN_GAIN_DB, gain + change)), 3)
                        value = self._score(start, _add(rest, self.response(kind, freq, new, q)))
                        if value < best - 1e-6:
                            best, moved = value, True
                            filters[index] = kind, freq, new, q
                if not moved:
                    break
        return filters

    def run(self):
        broad = self._greedy(self.smooth, self._broad_candidates, MAX_BROAD_FILTERS)
        narrow = self._greedy(self._apply(self.start, broad), self._humps, MAX_MODAL_FILTERS)
        return [{'type': kind, 'freq': float(freq), 'gain_db': round(gain, 2), 'q': q}
                for kind, freq, gain, q in broad + narrow if gain <= -MIN_CUT_DB]


def _verify(filters, schroeder):
    """The last word on every design, whoever made its filters: (highest gain, highest level of the chain)."""
    for f in filters:
        limit = MAX_SHELF_Q if f['type'] != 'Peaking' else \
            MAX_MODAL_Q if f['freq'] < _narrow_top(schroeder) else MAX_BROAD_Q
        if f['type'] not in FILTER_TYPES or not MIN_GAIN_DB <= f['gain_db'] <= MAX_GAIN_DB or not 0 < f['q'] <= limit:
            raise HouseCurveError('Refused: a filter is outside the safe limits', 'safety_violation')
    top = max(combined_db(filters, log_grid(20.0, 20000.0, DENSE_POINTS_PER_OCTAVE)))
    if not top <= MAX_COMBINED_DB:
        raise HouseCurveError(f'Refused: the chain reaches {top:+.3f} dB', 'safety_violation')
    return max((f['gain_db'] for f in filters), default=0.0), top


def headroom_cost_db(filters):
    """How far the chain lowers the midband, 500 Hz to 2 kHz: the volume it takes to get the loudness back."""
    return max(0.0, -statistics.fmean(combined_db(filters, log_grid(*MIDBAND_HZ, FIT_POINTS_PER_OCTAVE))))


def _tidy(value, digits=3):
    return round(value, digits) + 0.0


def design(preset=None, **values):
    """The report of a preset and values: target, measurement ([{freq_hz, db}, ...]), room_volume_m3, rt60_s, f3_hz,
    limiter_dbfs, shelf_q (the highest shelf Q), filters (your own cuts, kept as they are) and allow_boost (refused)."""
    setup = _setup(preset, values)
    schroeder = setup['schroeder']
    low, high = max(setup['f3_hz'], EVALUATION_HZ[0]), EVALUATION_HZ[1]
    freqs = log_grid(low, high, FIT_POINTS_PER_OCTAVE)
    measured = _interpolate(*setup['measurement'], freqs) if setup['measurement'] else \
        synthetic_response(freqs, setup['f3_hz'], setup['synthetic_room'])
    target = target_db(setup['target'], freqs)
    errors = [m - t for m, t in zip(measured, target)]
    before = rmse_db(errors)

    user = setup['filters']
    fitted = _Fit(freqs, _add(measured, combined_db(user, freqs)), target, schroeder, setup['shelf_q']).run()
    base = rmse_db(_add(errors, combined_db(user, freqs)))
    while fitted and rmse_db(_add(errors, combined_db(user + fitted, freqs))) > base:
        fitted.pop()                    # the fit looks past nulls, the reported error does not
    filters = [{**f, 'region': _region(f['freq'], schroeder), 'source': source}
               for group, source in ((user, 'user'), (fitted, 'fit'))
               for f in sorted(group, key=lambda f: f['freq'])]
    highest, top = _verify(filters, schroeder)
    remaining = _add(errors, combined_db(filters, freqs))
    after = rmse_db(remaining)
    cost = headroom_cost_db(filters)

    middle = statistics.median(remaining)
    nulls = [freqs[i] for i in range(1, len(freqs) - 1) if remaining[i] - middle <= NULL_DB
             and remaining[i] == min(remaining[max(0, i - 6):i + 7])]
    notes = [SAFETY_RULE,
             f'All gains are at or below 0 dB. The midband is {cost:.1f} dB quieter: turn the volume up by as much only '
             'if the amplifier and the woofers have it to spare.',
             f'Above {_narrow_top(schroeder):.0f} Hz only broad filters are used: peaking Q up to {MAX_BROAD_Q:g}, '
             f'shelf Q up to {MAX_SHELF_Q:g}.']
    if nulls:
        notes.append('Left alone, not boosted: nulls near ' + ', '.join(f'{freq:.0f}' for freq in nulls)
                     + ' Hz. Move the speaker or the seat instead.')
    if not setup['measurement']:
        notes.append('This is a synthetic room, not yours. Measure at the seat before you use the filters.')
    if after > before:
        notes.append('Your own filters move the response away from the target.')
    description, rise, _ = TARGETS[setup['target']]
    return {
        'schema_version': SCHEMA_VERSION, 'preset': preset, 'target_family': setup['target'],
        'target_description': description, 'target_bass_rise_db': rise,
        'response_source': 'measurement' if setup['measurement'] else 'synthetic',
        'room_volume_m3': setup['room_volume_m3'], 'rt60_s': setup['rt60_s'], 'f3_hz': setup['f3_hz'],
        'schroeder_hz': _tidy(schroeder, 6), 'evaluation_band_hz': [low, high], 'limiter_dbfs': setup['limiter_dbfs'],
        'filters': filters, 'headroom_cost_db': _tidy(cost), 'pre_eq_rmse_db': _tidy(before),
        'post_eq_rmse_db': _tidy(after), 'max_filter_gain_db': highest + 0.0,
        'max_combined_magnitude_db': _tidy(top, 6), 'overshoot_free': True,
        'nulls_not_boosted_hz': [_tidy(freq, 1) for freq in nulls], 'safety_notes': notes}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def config_of(report):
    """(configuration, YAML text) of a report of ``design``: stereo, the same filters and a limiter on both outputs."""
    filters = {f"{f['source']}_{number}_{f['type'].lower()}": {'type': 'Biquad', 'parameters': {
        'type': f['type'], 'freq': f['freq'], 'q': f['q'], 'gain': f['gain_db']}}
        for number, f in enumerate(report['filters'], 1)}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': report['limiter_dbfs'],
                                                                   'soft_clip': True}}
    device = {'type': 'Alsa', 'channels': 2}
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                          'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
                          'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
              'filters': filters,
              'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}
    lint = dsp_linter.lint_dsp_config(config, sample_rate_hz=SAMPLE_RATE_HZ, speaker_mode='stereo')
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise HouseCurveError('Refused by the DSP linter: ' + '; '.join(lint['violations'] + lint['warnings']),
                              'lint_failed')
    header = [f"{PROG}: {report['target_family']}, cut-only. Placeholder device names: replace them.",
              f"Headroom cost {report['headroom_cost_db']:.1f} dB. Tracking error {report['pre_eq_rmse_db']:.2f} dB "
              f"before, {report['post_eq_rmse_db']:.2f} dB after.", *report['safety_notes']]
    return config, '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])


def camilladsp_config(preset=None, **values):
    """{'config', 'yaml', 'report'} of a design, or HouseCurveError."""
    report = design(preset, **values)
    config, text = config_of(report)
    return {'config': config, 'yaml': text, 'report': report}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"error: {' '.join(message.split())}")
        self.exit(2)

    def print_help(self, file=None):
        _write(file or sys.stdout, self.format_help().rstrip('\n'))


def _filter_argument(text):
    parts = text.split(':')
    kind = {name.lower(): name for name in FILTER_TYPES}.get(parts[0].lower())
    try:
        freq, gain, q = map(float, parts[1:])
    except ValueError:
        kind = None
    if kind is None:
        raise argparse.ArgumentTypeError('use TYPE:FREQ:GAIN:Q with the type peaking, lowshelf or highshelf')
    return {'type': kind, 'freq': freq, 'gain_db': gain, 'q': q}


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False, description='Cut-only filters that bring a room closer to a house '
                     'curve. It only calculates.', epilog='Exit status: 0 done, 2 refused or wrong arguments.')
    add = parser.add_argument
    add('--list-presets', action='store_true', help='list the example rooms and the target families')
    add('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    add('--target', metavar='FAMILY', help=', '.join(TARGETS))
    add('--measurement', metavar='FILE', help='JSON list of {"freq_hz", "db"} points measured at the seat')
    for option, bounds, unit in (('room-volume-m3', ROOM_VOLUME_M3, 'm3'), ('rt60-s', RT60_S, 's'),
                                 ('f3-hz', F3_HZ, 'Hz, the -3 dB corner of the speaker'),
                                 ('limiter-dbfs', LIMITER_DBFS, 'dBFS'),
                                 ('shelf-q', (MIN_SHELF_Q, MAX_SHELF_Q), '(the highest shelf Q)')):
        add(f'--{option}', type=float, metavar='N', help=f'{bounds[0]:g} to {bounds[1]:g} {unit}')
    add('--filter', dest='filters', type=_filter_argument, action='append', metavar='TYPE:FREQ:GAIN:Q',
        help='your own cut, kept as it is; the rest is fitted around it')
    add('--allow-boost', action='store_true', default=None, help='always refused')
    add('--json', action='store_true', help='print JSON')
    add('--emit-yaml', action='store_true', help='print a CamillaDSP configuration (with --json: in the field yaml)')
    return parser


def _report_text(report):
    lines = [f"Target: {report['target_family']}: {report['target_description']}",
             f"Response: {report['response_source']}, judged from {report['evaluation_band_hz'][0]:g} to "
             f"{report['evaluation_band_hz'][1]:g} Hz",
             f"Schroeder frequency: {report['schroeder_hz']:.1f} Hz",
             f"Tracking error: {report['pre_eq_rmse_db']:.2f} dB before, {report['post_eq_rmse_db']:.2f} dB after",
             f"Headroom cost: {report['headroom_cost_db']:.1f} dB",
             f"Highest filter gain {report['max_filter_gain_db']:.2f} dB, highest level of the chain "
             f"{report['max_combined_magnitude_db']:.3f} dB: no overshoot",
             'Filters:' if report['filters'] else 'No filter is needed.']
    if report['filters']:
        lines.append('  type            Hz      dB       Q  region')
        lines += [f"  {f['type']:<10} {f['freq']:>7.1f} {f['gain_db']:>7.2f} {f['q']:>7.4g}  {f['region']}"
                  for f in report['filters']]
    return '\n'.join(lines + [f'Note: {note}' for note in report['safety_notes']])


def _run(options):
    as_json, as_yaml = options.pop('json'), options.pop('emit_yaml')
    if options.pop('list_presets'):
        if as_json:
            return json.dumps({'presets': {name: item['description'] for name, item in PRESETS.items()},
                               'targets': {name: item[0] for name, item in TARGETS.items()}}, indent=2)
        return '\n'.join(['Presets:', *(f"  {name:<34} {item['description']}" for name, item in PRESETS.items()),
                          'Target families:', *(f'  {name:<34} {item[0]}' for name, item in TARGETS.items())])
    values = {key: value for key, value in options.items() if value is not None}
    if 'measurement' in values:
        try:
            values['measurement'] = read_json_file(values['measurement'], '--measurement', MAX_MEASUREMENT_BYTES)
        except TargetCurveError as error:
            raise HouseCurveError(str(error), error.code) from None
        if values['measurement'] is None:       # a file with null is not the same as no file
            raise HouseCurveError('measurement: must be a list of points', 'invalid_measurement')
    if as_yaml:
        result = camilladsp_config(**values)
        return json.dumps({**result['report'], 'yaml': result['yaml']}, indent=2, allow_nan=False) if as_json \
            else result['yaml']
    report = design(**values)
    return json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report)


def _write(stream, text):
    """Print and flush. A closed pipe is not an error."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


def main(argv=None):
    """0 with a result, 2 if refused or invalid."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        text = _run(options)
    except HouseCurveError as error:
        if as_json:
            _write(sys.stdout, json.dumps({'code': error.code, 'message': error.message}, indent=2))
        _write(sys.stderr, f'error: {error.message}')
        return 2
    _write(sys.stdout, text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
