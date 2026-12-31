"""Minimum phase, excess phase and group delay of a measured room response, and what EQ may do about it (stdlib only).

``analyze_excess_phase(payload)`` judges one measurement and returns a frozen ``ExcessPhaseReport``; ``to_dict()`` is
plain JSON. The parts are also there on their own: ``unwrap_phase_deg``, ``unwrap_phase_rad``,
``compute_minimum_phase``, ``estimate_propagation_delay_ms``, ``group_delay_ms``, ``decompose_phase``,
``group_delay_audibility_threshold_ms``, ``classify_eq_eligibility``, ``audit_safety``, ``parse_json`` and
``list_presets``.

Two kinds of trouble are kept apart. A value that is no finite number, or a measurement that cannot be used, raises
``ExcessPhaseEngineError`` (exit status 2). A usable number outside a safety bound is a finding, and the verdict is FAIL
(exit status 1).

Phase, with H(f) = |H| exp(j phi) and a delay as exp(-j 2 pi f tau):

* The minimum phase is Bode's gain-phase integral of d(ln|H|)/d(ln f) with the kernel ln coth(|u|/2). The level is taken
  as straight lines on an even grid of ln f, for which the integral is exact. Outside the measured band a roll-off goes
  on with its slope at the edge; anything else goes on for one octave and is flat from there.
* The excess phase is what is left: phi_total = phi_min + phi_excess. A room mode has none. A reflection that is weaker
  than the direct sound has none either, however deep its dip looks; only one that is stronger turns the excess phase.
* tau = -d(phi)/d(omega). The same difference formula is used for all, so tau_total = tau_min + tau_excess holds exactly.
* The time of flight is the weighted median of the excess delay above 1 kHz. It is found before the phase is unwrapped, so
  that a measurement far from the speaker on a coarse grid does not lose turns. It is inaudible: the classifier always
  leaves it out, and ``remove_propagation_delay`` only decides whether the reported curves still contain it.

Classes of an anomaly:

* MINIMUM_PHASE_CUT_EQ_SAFE: a peak whose phase follows from its level. A cut takes away the level and the ringing.
* EXCESS_PHASE_DO_NOT_EQ: a cancellation or a late arrival. No filter repairs it, and a boost only heats voice coils.
* PORTED_SUB_GD_RINGING_WARN: the total delay near the port tuning is above the threshold. A box is minimum phase, so
  this is judged on the total and not on the excess delay.
* CROSSOVER_EXCESS_GD_WARN: excess delay in the half octave on both sides of the crossover.

A dip without excess phase gets none of these. It is listed under ``minimum_phase_dips``, because a cut-only system
leaves it alone.

The threshold is a rule of thumb after Blauert and Laws (1978) and Flanagan. Those tests were done mostly above 500 Hz,
and the values for the bass are extrapolated. It is stricter in the bass than that of ``group_delay_advisor``, which
judges the electronics and the box alone.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. Only the command line reads
a file, the one that is named with ``--input``.
"""
from __future__ import annotations

import argparse
import bisect
import cmath
import dataclasses
import functools
import json
import math
import operator
import os
import statistics
import sys
from typing import Optional

SCHEMA_VERSION = 1

# ---- limits --------------------------------------------------------------------------------------
BAND_HZ = (20.0, 20000.0)
MIN_POINTS, MAX_POINTS = 16, 8192
MIN_SPAN_OCTAVES = 1.0
MIN_STEP_RATIO = 1 + 1e-6                   # points closer than this have the same logarithm, or a slope of only noise
MAG_LIMITS_DB = (-200.0, 200.0)
MAX_PHASE_DEG = 1e7
MAX_JSON_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 24
MAX_JSON_NODES = 200_000
MAX_PEQ_FILTERS = 16

# Safety bounds, all inclusive. The delays are those that the runtime takes, audio_config.ALIGNMENT_LIMITS['delay_ms'].
DELAY_LIMITS_MS = (0.0, 20.0)
LIMITER_LIMITS_DBFS = (-12.0, -0.1)
SWEEP_CEILING_DBFS = -12.0
IDENTIFY_CEILING_DBFS = -20.0
PLAY_CAP_MIN = 240.0
MAX_GAIN_DB = 0.0
# The filters that the runtime takes, audio_config.EQ_LIMITS.
RUNTIME_EQ = {'max_filters': 6, 'gain_db': (-12.0, 0.0), 'q': (0.5, 10.0), 'freq_hz': (20.0, 1000.0)}

# ---- judgements ----------------------------------------------------------------------------------
SEVERITIES = ('PASS', 'WARN', 'FAIL')
CUT_SAFE = 'MINIMUM_PHASE_CUT_EQ_SAFE'
DO_NOT_EQ = 'EXCESS_PHASE_DO_NOT_EQ'
PORTED_WARN = 'PORTED_SUB_GD_RINGING_WARN'
CROSSOVER_WARN = 'CROSSOVER_EXCESS_GD_WARN'
CLASSES = (CUT_SAFE, DO_NOT_EQ, PORTED_WARN, CROSSOVER_WARN)
ENCLOSURES = ('sealed', 'ported')

# (Hz, ms); straight lines over log frequency in between.
AUDIBILITY_MS = ((20.0, 20.0), (40.0, 17.0), (100.0, 6.5), (250.0, 3.2), (500.0, 2.0), (1000.0, 1.5), (4000.0, 1.5),
                 (8000.0, 2.0), (20000.0, 2.0))
REFERENCE_HZ = (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0,
                630.0, 800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0, 4000.0, 5000.0, 6300.0, 8000.0, 10000.0,
                12500.0, 16000.0, 20000.0)
ANOMALY_DB = 3.0                            # least height above the baseline, and least prominence
TURN_DEG = 45.0                             # excess phase turned inside an anomaly that is no longer minimum phase
SMALL_TURN_DEG = 20.0                       # enough together with an audible excess delay
MIN_BAND_POINTS = 3                         # audible at fewer neighbouring points is noise
MIN_WIDTH_STEPS = 3                         # a narrower peak or dip is not resolved by the measurement
EDGE_OCTAVES = 1 / 6                        # at the ends of the band the minimum phase is not well known
CROSSOVER_BAND = (math.sqrt(0.5), math.sqrt(2))
PORTED_BAND = (0.5, 1.25)
FIT_PERIODS = (-2, 4)                       # of the crossover, for the delay of the subwoofer
MIN_FIT = 0.97                              # 1 is a perfect fit; other cancellations and all-passes reach 0.94
SUBSONIC_RATIO = 0.75
MAX_ANOMALIES = 24
SPEED_OF_SOUND_M_S = 343.0

NEPER_PER_DB = math.log(10) / 20
LN2 = math.log(2)
KERNEL_END = math.pi ** 2 / 4               # integral of ln coth(u / 2) from 0 to infinity
ROLL_OFF_DB = 6.0
MAX_EDGE_SLOPE = 48 * NEPER_PER_DB / LN2    # 48 dB per octave
DELAY_SEARCH_MS = (-20.0, 200.0)
DELAY_BAND_HZ = 1000.0
MAX_DELAY_PAIRS = 600                       # enough for the search, and bounds its time on an irregular grid

ASSUMPTIONS = (
    'The thresholds are a rule of thumb. For the bass they are extrapolated from tests at higher frequencies.',
    'The response outside of the measured band is extrapolated, so the outermost 1/6 octave at both ends is not judged.',
    'One measurement is one position. A cut that is safe here can be wrong one seat further; measure several.',
    'The distances are estimates for a single boundary at 343 m/s.')
SAFETY_NOTE = ('Read-only: nothing was changed. Recommended filters only cut. Turn the volume down before you change a '
               'filter or a delay, and measure again afterwards.')


class ExcessPhaseEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'ok', 'error': {'code', 'message'}} of an ExcessPhaseEngineError."""
    return {'ok': False, 'error': {'code': error.code, 'message': error.message}}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _finite(value, name):
    if not _is_finite(value):
        raise ExcessPhaseEngineError(f'{name}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def _number(value, name, low, high):
    number = _finite(value, name)
    if not low <= number <= high:
        raise ExcessPhaseEngineError(f'{name}: must be from {low:.10g} to {high:.10g}')
    return number


def _show(value):
    """A foreign text, short and in ASCII, for an error message."""
    text = ascii(value)
    return text if len(text) <= 60 else text[:57] + '...'


def _numbers(values, name, low, high):
    if type(values) not in (list, tuple):
        raise ExcessPhaseEngineError(f'{name}: must be a list of numbers')
    if len(values) > MAX_POINTS:
        raise ExcessPhaseEngineError(f'{name}: must have at most {MAX_POINTS} values', 'too_large')
    return tuple(_number(value, f'{name}[{index}]', low, high) for index, value in enumerate(values))


def _frequencies(values):
    freqs = _numbers(values, 'freq_hz', *BAND_HZ)
    if len(freqs) < MIN_POINTS:
        raise ExcessPhaseEngineError(f'freq_hz: must have at least {MIN_POINTS} values')
    for index in range(1, len(freqs)):
        if freqs[index] <= freqs[index - 1]:
            raise ExcessPhaseEngineError(f'freq_hz[{index}]: must be above the value before it')
        if freqs[index] < freqs[index - 1] * MIN_STEP_RATIO:
            raise ExcessPhaseEngineError(f'freq_hz[{index}]: is too close to the value before it')
    if math.log2(freqs[-1] / freqs[0]) < MIN_SPAN_OCTAVES:
        raise ExcessPhaseEngineError(f'freq_hz: must span at least {MIN_SPAN_OCTAVES:g} octave')
    return freqs


def _column(values, name, freqs, low, high):
    column = _numbers(values, name, low, high)
    if len(column) != len(freqs):
        raise ExcessPhaseEngineError(f'{name}: must have as many values as freq_hz, {len(freqs)}')
    return column


def _curves(freq_hz, mag_db, phase_deg):
    freqs = _frequencies(freq_hz)
    return (freqs, _column(mag_db, 'mag_db', freqs, *MAG_LIMITS_DB),
            _column(phase_deg, 'phase_deg', freqs, -MAX_PHASE_DEG, MAX_PHASE_DEG))


def _check_nesting(value):
    """Refuse a value that is nested too deep or has too many parts, without any recursion."""
    stack, nodes = [(value, 1)], 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if nodes > MAX_JSON_NODES:
            raise ExcessPhaseEngineError(f'input: has more than {MAX_JSON_NODES} parts', 'too_large')
        if isinstance(item, (dict, list, tuple)):
            if depth > MAX_JSON_DEPTH:
                raise ExcessPhaseEngineError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_large')
            stack.extend((part, depth + 1) for part in (item.values() if isinstance(item, dict) else item))


def _check_text_nesting(text):
    """The same for JSON text, before the recursive parser sees it."""
    depth, quoted, skip = 0, False, False
    for char in text:
        if skip:
            skip = False
        elif quoted:
            if char == '\\':
                skip = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ExcessPhaseEngineError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_large')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    found = {}
    for name, value in pairs:
        if name in found:
            raise ExcessPhaseEngineError(f'input: the key {_show(name)} is there twice', 'invalid_json')
        found[name] = value
    return found


def _no_constant(name):
    raise ExcessPhaseEngineError(f'input: {name} is no JSON number', 'invalid_json')


def parse_json(data):
    """The object in a JSON text or bytes. Refuses NaN, double keys, more than 1 MiB and more than 24 levels."""
    if type(data) not in (str, bytes):
        raise ExcessPhaseEngineError('input: must be JSON text')
    try:
        # A lone surrogate in a str cannot be encoded, and is refused here too.
        if len(data if type(data) is bytes else data.encode('utf-8')) > MAX_JSON_BYTES:
            raise ExcessPhaseEngineError(f'input: is larger than {MAX_JSON_BYTES} bytes', 'too_large')
        text = data.decode('utf-8-sig') if type(data) is bytes else data
        _check_text_nesting(text)
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except ExcessPhaseEngineError:
        raise
    except json.JSONDecodeError as error:
        raise ExcessPhaseEngineError(f'input: is no valid JSON, {error.msg} in line {error.lineno}',
                                     'invalid_json') from None
    except UnicodeError:
        raise ExcessPhaseEngineError('input: is no valid UTF-8', 'invalid_json') from None
    except ValueError:                      # an int with thousands of digits
        raise ExcessPhaseEngineError('input: has a number that is too long', 'invalid_json') from None
    if type(value) is not dict:
        raise ExcessPhaseEngineError('input: must be a JSON object')
    return value


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A dataclass value as JSON types, with rounded numbers."""
    if dataclasses.is_dataclass(value):
        return {field.name: _plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _weighted_median(pairs):
    """The median of (value, weight) pairs."""
    pairs = sorted(pairs)
    half, total = math.fsum(weight for _, weight in pairs) / 2, 0.0
    for value, weight in pairs:
        total += weight
        if total >= half:
            return value
    return pairs[-1][0]


def _median(values):
    return _weighted_median([(value, 1.0) for value in values])


def _interpolator(xs, ys):
    """A cubic through all points that makes no overshoot (Fritsch and Carlson), constant beyond the ends."""
    steps = [b - a for a, b in zip(xs, xs[1:])]
    slopes = [(b - a) / step for a, b, step in zip(ys, ys[1:], steps)]
    tangents = [slopes[0]]
    for before, after, left, right in zip(slopes, slopes[1:], steps, steps[1:]):
        if before * after <= 0:
            tangents.append(0.0)
        else:
            first, second = 2 * right + left, right + 2 * left
            tangents.append((first + second) / (first / before + second / after))
    tangents.append(slopes[-1])

    def at(x):
        if x <= xs[0] or x >= xs[-1]:
            return ys[0] if x <= xs[0] else ys[-1]
        k = bisect.bisect_right(xs, x) - 1
        step, t = steps[k], (x - xs[k]) / steps[k]
        rest = 1 - t
        return (rest * rest * ((1 + 2 * t) * ys[k] + t * step * tangents[k])
                + t * t * ((3 - 2 * t) * ys[k + 1] - rest * step * tangents[k + 1]))
    return at


# ---- phase ---------------------------------------------------------------------------------------
def _unwrap(values, turn):
    """Add whole turns, so that no step is larger than half a turn. A step of just half a turn stays as it is."""
    found, turns = [], 0
    for index, value in enumerate(values):
        if index:
            step = value - values[index - 1]
            if abs(step) > turn / 2:
                rest = math.remainder(step, turn)
                if abs(rest) == turn / 2:
                    rest = math.copysign(rest, step)
                turns -= round((step - rest) / turn)
        found.append(value + turns * turn)
    return tuple(found)


def _phases(values, name):
    if type(values) not in (list, tuple):
        raise ExcessPhaseEngineError(f'{name}: must be a list of numbers')
    return [_number(value, f'{name}[{index}]', -MAX_PHASE_DEG, MAX_PHASE_DEG) for index, value in enumerate(values)]


def unwrap_phase_deg(phase_deg):
    """The phase in degrees without its jumps of 360 degrees. The first value stays."""
    return _unwrap(_phases(phase_deg, 'phase_deg'), 360.0)


def unwrap_phase_rad(phase_rad):
    """The phase in radians without its jumps of 2 pi. The first value stays."""
    return _unwrap(_phases(phase_rad, 'phase_rad'), 2 * math.pi)


def _kernel_integral(u):
    """The integral of ln coth(|t| / 2) from 0 to ``u``: an odd function that ends at pi^2 / 4."""
    size = abs(u)
    if size == 0:
        return 0.0
    if size < 1:
        value = size * (1 - math.log(size / 2)) + size ** 3 / 36 - 7 * size ** 5 / 7200 + 31 * size ** 7 / 635040
    else:
        value = KERNEL_END - 2 * math.fsum(math.exp(-k * size) / k ** 2 for k in range(1, 22, 2))
    return math.copysign(value, u)


def _edge(levels, step, middle, low):
    """(slope outside of the band, whether it goes on for ever); slopes in neper per unit of ln f."""
    count = min(len(levels) - 1, max(2, round(LN2 / 6 / step)))
    slope = ((levels[count] - levels[0]) if low else (levels[-1] - levels[-1 - count])) / (count * step)
    slope = max(-MAX_EDGE_SLOPE, min(MAX_EDGE_SLOPE, slope))
    level, falls = (levels[0], slope > 0) if low else (levels[-1], slope < 0)
    return slope, falls and level <= middle - ROLL_OFF_DB * NEPER_PER_DB


def _minimum_phase(freqs, mags):
    """Bode's gain-phase integral in degrees, on an even grid of ln f and brought back to the frequencies."""
    logs = [math.log(freq) for freq in freqs]
    span = logs[-1] - logs[0]
    # Twice as fine as the measurement, from 48 to 192 steps per octave.
    count = math.ceil(max(48 * span / LN2, min(192 * span / LN2, 2 * (len(freqs) - 1))) - 1e-9)
    step = span / count
    level = _interpolator(logs, [value * NEPER_PER_DB for value in mags])
    grid = [logs[0] + index * step for index in range(count + 1)]
    levels = [level(x) for x in grid]
    slopes = [(b - a) / step for a, b in zip(levels, levels[1:])]
    ends = [_kernel_integral(index * step) for index in range(count + 1)]
    half = [b - a for a, b in zip(ends, ends[1:])]
    weights = half[::-1] + half             # of the segment k - i, from -count to count - 1
    middle = _median(levels)
    (low, low_on), (high, high_on) = _edge(levels, step, middle, True), _edge(levels, step, middle, False)
    phases = []
    for index in range(count + 1):
        total = sum(map(operator.mul, slopes, weights[count - index:2 * count - index]))
        left, right = index * step, span - index * step
        total += low * ((KERNEL_END if low_on else _kernel_integral(left + LN2)) - ends[index])
        total += high * ((KERNEL_END if high_on else _kernel_integral(right + LN2)) - ends[count - index])
        phases.append(math.degrees(total / math.pi))
    phase = _interpolator(grid, phases)
    return tuple(phase(x) for x in logs)


def compute_minimum_phase(freq_hz, mag_db):
    """The phase in degrees that belongs to these levels in a system without excess phase."""
    freqs = _frequencies(freq_hz)
    return _minimum_phase(freqs, _column(mag_db, 'mag_db', freqs, *MAG_LIMITS_DB))


def _slope(xs, ys):
    """dy/dx through three neighbours each, exact for a parabola on any grid."""
    steps = [b - a for a, b in zip(xs, xs[1:])]
    slopes = [(b - a) / step for a, b, step in zip(ys, ys[1:], steps)]
    inner = [(left * after + right * before) / (left + right)
             for before, after, left, right in zip(slopes, slopes[1:], steps, steps[1:])]
    first = slopes[0] + (slopes[0] - slopes[1]) * steps[0] / (steps[0] + steps[1])
    last = slopes[-1] + (slopes[-1] - slopes[-2]) * steps[-1] / (steps[-1] + steps[-2])
    return [first, *inner, last]


def _delays(freqs, phases):
    return tuple(-1000 * slope / 360 for slope in _slope(freqs, phases))


def group_delay_ms(freq_hz, phase_deg):
    """-d(phase)/d(omega) in ms of a phase in degrees, which is unwrapped first."""
    freqs = _frequencies(freq_hz)
    return _delays(freqs, _unwrap(_column(phase_deg, 'phase_deg', freqs, -MAX_PHASE_DEG, MAX_PHASE_DEG), 360.0))


def _propagation_delay(freqs, excess):
    """The delay in ms that is common to the high frequencies, of an excess phase that may be wrapped."""
    # First without unwrapping: the delay that makes most of the steps between neighbours vanish. The steps of a log
    # grid are all different, so a delay of many turns per step still has a single answer.
    pairs = [(b - a, math.radians(q - p)) for a, b, p, q in zip(freqs, freqs[1:], excess, excess[1:])]
    pairs = pairs[::-(-len(pairs) // MAX_DELAY_PAIRS)]
    low, high = DELAY_SEARCH_MS
    step = 125 / max(gap for gap, _ in pairs)
    scores = []
    for index in range(math.floor(low / step), math.ceil(high / step) + 1):
        turn = 2 * math.pi * index * step / 1000
        scores.append((sum(gap * math.cos(phase + turn * gap) for gap, phase in pairs), index * step))
    best = max(scores)[0]
    # An even grid cannot tell delays that are 1 / step apart. Then the shortest is taken, and rather a positive one.
    delay = min((value for score, value in scores if score >= best - 0.02 * abs(best)),
                key=lambda value: value if value >= 0 else -4 * value)
    start = bisect.bisect_left(freqs, min(DELAY_BAND_HZ, freqs[-1] / 4))
    start = min(start, len(freqs) - 4)
    for _ in range(3):
        rest = _unwrap([phase + 0.36 * freq * delay for freq, phase in zip(freqs, excess)], 360.0)
        slopes, first = [], start
        while first < len(freqs) - 1:       # over 1/24 octave or more, against the noise of a dense measurement
            last = min(len(freqs) - 1, max(first + 1, bisect.bisect_left(freqs, freqs[first] * 2 ** (1 / 24))))
            gap = freqs[last] - freqs[first]
            slopes.append((-(rest[last] - rest[first]) / 0.36 / gap, gap))
            first = last
        delay += _weighted_median(slopes)
    return delay


def estimate_propagation_delay_ms(freq_hz, phase_deg, mag_db=None):
    """The time of flight in ms, from the slope of the phase above 1 kHz. With levels, minimum phase is left out."""
    freqs, mags, phases = _curves(freq_hz, [0.0] * len(freq_hz) if mag_db is None and type(freq_hz) in (list, tuple)
                                  else mag_db, phase_deg)
    minimum = (0.0,) * len(freqs) if mag_db is None else _minimum_phase(freqs, mags)
    return _propagation_delay(freqs, [total - part for total, part in zip(phases, minimum)])


@dataclasses.dataclass(frozen=True)
class PhaseDecomposition:
    """phi_total = phi_min + phi_excess and tau_total = tau_min + tau_excess, all continuous.

    ``propagation_delay_ms`` is the estimated time of flight. If it is not removed, the total and the excess curves
    contain it.
    """

    freq_hz: tuple
    mag_db: tuple
    phi_total_deg: tuple
    phi_min_deg: tuple
    phi_excess_deg: tuple
    tau_total_ms: tuple
    tau_min_ms: tuple
    tau_excess_ms: tuple
    propagation_delay_ms: float
    propagation_delay_removed: bool

    @property
    def kept_delay_ms(self):
        """The time of flight that is still in the curves."""
        return 0.0 if self.propagation_delay_removed else self.propagation_delay_ms

    def to_dict(self):
        """The curves as plain JSON."""
        return _plain(self)


def decompose_phase(freq_hz, mag_db, phase_deg, remove_propagation_delay=True):
    """Split a measured response into minimum and excess phase, and return a PhaseDecomposition."""
    if type(remove_propagation_delay) is not bool:
        raise ExcessPhaseEngineError('remove_propagation_delay: must be true or false')
    freqs, mags, phases = _curves(freq_hz, mag_db, phase_deg)
    minimum = _minimum_phase(freqs, mags)
    wrapped = [total - part for total, part in zip(phases, minimum)]
    delay = _propagation_delay(freqs, wrapped)
    # Unwrapped without the time of flight, where the phase is slow, and put back afterwards.
    excess = _unwrap([phase + 0.36 * freq * delay for freq, phase in zip(freqs, wrapped)], 360.0)
    first = 360.0 * round(excess[0] / 360.0)
    kept = 0.0 if remove_propagation_delay else delay
    excess = tuple(phase - first - 0.36 * freq * kept for freq, phase in zip(freqs, excess))
    total = tuple(map(operator.add, minimum, excess))
    tau_min, tau_excess = _delays(freqs, minimum), _delays(freqs, excess)
    return PhaseDecomposition(freqs, mags, total, minimum, excess, tuple(map(operator.add, tau_min, tau_excess)),
                              tau_min, tau_excess, delay, remove_propagation_delay)


# ---- audibility ----------------------------------------------------------------------------------
def group_delay_audibility_threshold_ms(freq_hz):
    """The group delay in ms from which it can be heard, from 20 Hz to 20 kHz."""
    return _threshold(_number(freq_hz, 'freq_hz', *BAND_HZ))


def _threshold(freq):
    for (low, first), (high, last) in zip(AUDIBILITY_MS, AUDIBILITY_MS[1:]):
        if freq <= high:
            return first + (last - first) * math.log(freq / low) / math.log(high / low)
    return AUDIBILITY_MS[-1][1]


@dataclasses.dataclass(frozen=True)
class DelayBand:
    """Neighbouring frequencies at which a delay is above the threshold, and the worst of them."""

    from_hz: float
    to_hz: float
    peak_freq_hz: float
    peak_ms: float
    threshold_ms: float
    ratio: float

    def to_dict(self):
        """The band as plain JSON."""
        return _plain(self)


@dataclasses.dataclass(frozen=True)
class Audibility:
    """The size of a delay curve against the threshold. ``exceeded_share`` is that of the judged octaves."""

    exceeded: bool
    worst_freq_hz: float
    worst_ms: float
    threshold_ms: float
    worst_ratio: float
    exceeded_share: float
    bands: tuple

    def to_dict(self):
        """The audibility as plain JSON."""
        return _plain(self)


def _judged(freqs):
    """The first and last index that are not too close to the ends of the band."""
    margin = 2 ** EDGE_OCTAVES
    return bisect.bisect_left(freqs, freqs[0] * margin), bisect.bisect_right(freqs, freqs[-1] / margin) - 1


def _index_bands(freqs, delays):
    """(first, last) index of each run above the threshold."""
    first, last = _judged(freqs)
    bands = []
    for index in range(first, last + 1):
        if abs(delays[index]) > _threshold(freqs[index]):
            if bands and bands[-1][1] == index - 1:
                bands[-1][1] = index
            else:
                bands.append([index, index])
    return bands


def _audibility(freqs, delays):
    first, last = _judged(freqs)

    def ratio(index):
        return abs(delays[index]) / _threshold(freqs[index])

    bands, share = [], 0.0
    for low, high in _index_bands(freqs, delays):
        top = max(range(low, high + 1), key=ratio)
        bands.append(DelayBand(freqs[low], freqs[high], freqs[top], delays[top], _threshold(freqs[top]), ratio(top)))
        share += sum(math.log(freqs[min(k + 1, last)] / freqs[max(k - 1, first)]) / 2 for k in range(low, high + 1))
    worst = max(range(first, last + 1), key=ratio)
    return Audibility(bool(bands), freqs[worst], delays[worst], _threshold(freqs[worst]), ratio(worst),
                      min(1.0, share / math.log(freqs[last] / freqs[first])), tuple(bands))


# ---- classifier ----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class PeqFilter:
    """A peaking cut."""

    freq_hz: float
    q: float
    gain_db: float

    def __post_init__(self):
        if not self.gain_db <= MAX_GAIN_DB:
            raise ExcessPhaseEngineError('gain_db: must not be above 0 dB', 'positive_gain')

    def to_dict(self):
        """The filter as plain JSON."""
        return _plain(self)


@dataclasses.dataclass(frozen=True)
class Remedy:
    """Something to do that is no EQ. The numbers are None where they do not apply."""

    kind: str
    text: str
    freq_hz: float
    required_delay_ms: Optional[float] = None
    recommended_delay_ms: Optional[float] = None
    delayed_branch: Optional[str] = None
    exceeds_runtime_cap: bool = False
    boundary_distance_m: Optional[float] = None
    subsonic_hz: Optional[float] = None

    def to_dict(self):
        """The remedy as plain JSON."""
        return _plain(self)


@dataclasses.dataclass(frozen=True)
class Anomaly:
    """A peak, a dip or a stretch of late sound, and what may be done about it.

    ``level_db`` is that above or below the baseline. ``excess_turn_deg`` is the excess phase that turns inside the
    anomaly and ``excess_gd_ms`` its largest excess delay; both without the time of flight.
    """

    kind: str
    classification: str
    freq_hz: float
    from_hz: float
    to_hz: float
    level_db: float
    q: Optional[float]
    excess_turn_deg: float
    excess_gd_ms: float
    total_gd_ms: float
    threshold_ms: float
    near_edge: bool
    reason: str
    peq: Optional[PeqFilter]
    peq_within_runtime_limits: Optional[bool]
    remedies: tuple

    @property
    def severity(self):
        """PASS for a peak that EQ can cut, WARN for everything else."""
        return 'PASS' if self.classification == CUT_SAFE else 'WARN'

    def to_dict(self):
        """The anomaly as plain JSON."""
        return {**_plain(self), 'severity': self.severity}


@dataclasses.dataclass(frozen=True)
class Eligibility:
    """The classified anomalies, and what follows from them."""

    anomalies: tuple
    minimum_phase_dips: tuple
    peq_recommendations: tuple
    remedies: tuple
    notes: tuple

    @property
    def verdict(self):
        """WARN if there is anything that EQ cannot repair, else PASS."""
        return 'WARN' if any(item.severity == 'WARN' for item in self.anomalies) else 'PASS'

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.verdict != 'FAIL'

    def counts(self):
        """The number of anomalies in each class."""
        return {name: sum(item.classification == name for item in self.anomalies) for name in CLASSES}

    def to_dict(self):
        """The result as plain JSON."""
        return {'verdict': self.verdict, 'ok': self.ok, 'counts': self.counts(),
                'anomalies': [item.to_dict() for item in self.anomalies],
                'minimum_phase_dips': _plain(self.minimum_phase_dips),
                'peq_recommendations': _plain(self.peq_recommendations), 'remedies': _plain(self.remedies),
                'notes': list(self.notes)}


@dataclasses.dataclass(frozen=True)
class _Extremum:
    index: int
    sign: int                               # 1 for a peak and -1 for a dip
    size: float                             # dB, always positive
    left: int
    right: int
    q: float


def _baseline(logs, mags):
    """The median of one octave to both sides, smoothed over half an octave to both sides.

    It is taken on an even grid of 1/24 octave, as a measurement on a linear grid has most points in the treble.
    """
    count = math.ceil(24 * (logs[-1] - logs[0]) / LN2)
    grid = [logs[0] + (logs[-1] - logs[0]) * index / count for index in range(count + 1)]
    values = list(map(_interpolator(logs, mags), grid))
    for width, function in ((24, statistics.median), (12, statistics.fmean)):
        values = [function(values[max(0, index - width):index + width + 1]) for index in range(count + 1)]
    return list(map(_interpolator(grid, values), logs))


def _extrema(freqs, mags, baseline):
    """Peaks and dips that stand out from the baseline and from their neighbours."""
    found, last = [], len(mags) - 1
    for sign in (1, -1):
        values = [sign * value for value in mags]
        heights = [sign * (value - base) for value, base in zip(mags, baseline)]
        for index in range(1, last):
            top = values[index]
            if heights[index] < ANOMALY_DB or values[index - 1] >= top or values[index + 1] > top:
                continue
            saddles = []
            for step in (-1, 1):
                place, lowest = index + step, top
                while 0 <= place <= last and (values[place] < top if step < 0 else values[place] <= top):
                    lowest = min(lowest, values[place])
                    place += step
                saddles.append(lowest)
            size = min(heights[index], top - max(saddles))
            if size < ANOMALY_DB:
                continue
            edges, places = [], []
            for step in (-1, 1):            # where half of the height is left, between two points
                place = index
                while 0 < place < last and values[place] > top - size / 2:
                    place += step
                inner, part = place - step, 1.0
                if values[place] <= top - size / 2:
                    part = (values[inner] - top + size / 2) / (values[inner] - values[place])
                edges.append(freqs[inner] + part * (freqs[place] - freqs[inner]))
                places.append(place)
            found.append(_Extremum(index, sign, size, *places, freqs[index] / (edges[1] - edges[0])))
    return sorted(found, key=lambda item: item.index)


def _late(text, freq, required, branch):
    """A Remedy with a delay, never longer than the runtime takes."""
    given = min(required, DELAY_LIMITS_MS[1])
    beyond = required > DELAY_LIMITS_MS[1]
    if beyond:
        text += (f' The full {required:.1f} ms exceed the {DELAY_LIMITS_MS[1]:.1f} ms runtime cap, so the delay is '
                 f'capped at {given:.1f} ms; move the speakers for the rest.')
    return Remedy('delay_alignment', text, freq, required_delay_ms=required, recommended_delay_ms=given,
                  delayed_branch=branch, exceeds_runtime_cap=beyond)


def _cancellation_remedies(freq):
    distance, half = SPEED_OF_SOUND_M_S / 4 / freq, 500 / freq
    return (
        Remedy('placement', f'A single boundary cancels {freq:.4g} Hz from about {distance:.2f} m away, a quarter of '
               f'the wavelength. Move the speaker or the seat well away from that, by {distance / 2:.2f} m or more, or '
               'put the speaker flush to the wall.', freq, boundary_distance_m=distance),
        Remedy('absorption', f'Put broadband absorption at the point of reflection. It works fully from about '
               f'{distance:.2f} m of depth including the air gap, and partly with less.', freq,
               boundary_distance_m=distance),
        _late(f'Only if two speakers with their own delays cancel here: they are half a period or {half:.1f} ms apart. '
              'Delay the one that is early and check its polarity.', freq, half, 'the earlier one'))


def _late_remedies(freq, late):
    """For an excess delay without a dip: what is late cannot be made earlier, so everything else has to wait."""
    if late < 0:
        return (_late(f'The sound around {freq:.4g} Hz is {-late:.1f} ms early. Delay that branch.', freq, -late,
                      'the branch that plays this band'),)
    return (_late(f'The sound around {freq:.4g} Hz is {late:.1f} ms late. Delay the other branches, or remove an '
                  'all-pass or steep crossover there.', freq, late, 'the other branches'),)


# A crossover on its own scale: frequencies in multiples of the corner, delays in periods of it.
_FIT_X = tuple(2 ** (index / 24) for index in range(-72, 97))
_FIT_BAND = tuple(index for index, x in enumerate(_FIT_X) if 0.25 <= x <= 2)


@functools.lru_cache(maxsize=None)
def _lr4_excess(hundredths):
    """The excess phase in degrees of an LR4 crossover whose subwoofer is late by so many 1/100 periods."""
    levels, phases = [], []
    for x in _FIT_X:
        s = 1j * x
        value = (cmath.exp(-2 * math.pi * s * hundredths / 100) + s ** 4) / (s * s + math.sqrt(2) * s + 1) ** 2
        levels.append(20 * math.log10(max(abs(value), 1e-9)))
        phases.append(math.degrees(cmath.phase(value)))
    minimum = _minimum_phase(_FIT_X, levels)
    return tuple(phases[index] - minimum[index] for index in _FIT_BAND)


def _late_subwoofer_ms(freqs, phase, crossover):
    """How late the subwoofer is, from the best fit of an LR4 crossover, or None if none fits.

    The box and the room modes are minimum phase and so not part of the excess phase that is compared.
    """
    if freqs[0] > _FIT_X[_FIT_BAND[0]] * crossover * 1.5 or freqs[-1] < 2 * crossover:
        return None
    level = _interpolator([math.log(freq) for freq in freqs], phase)
    places = [(k, crossover * _FIT_X[index]) for k, index in enumerate(_FIT_BAND)]
    points = [(k, level(math.log(freq))) for k, freq in places if freq >= freqs[0] * 2 ** EDGE_OCTAVES]

    def score(hundredths):
        model = _lr4_excess(hundredths)
        return abs(sum(cmath.exp(1j * math.radians(value - model[k])) for k, value in points)) / len(points)

    low, high = FIT_PERIODS
    best = max(range(100 * low, 100 * high + 1, 5), key=score)
    best = max(range(best - 4, best + 5), key=score)
    return 10 * best / crossover if score(best) >= MIN_FIT else None


def _crossover_remedies(freqs, phase, freq, crossover):
    slopes = Remedy('crossover_check', 'Check that both sides use the same slope and corner, and measure once with the '
                    'polarity of the subwoofer inverted. The one with less level at the crossover is wrong.', freq)
    late = _late_subwoofer_ms(freqs, phase, crossover)
    if late is None:
        return (dataclasses.replace(slopes, text=slopes.text + ' The response does not fit an LR4 crossover, so no '
                                    f'delay is suggested here; find it by measuring, from {DELAY_LIMITS_MS[0]:.1f} to '
                                    f'{DELAY_LIMITS_MS[1]:.1f} ms.'),)
    branch, side = ('main', 'late') if late >= 0 else ('sub', 'early')
    return (_late(f'The subwoofer is about {abs(late):.1f} ms {side}, if this is an LR4 crossover. Delay the {branch} '
                  'branch, and measure the sum again.', freq, abs(late), branch), slopes)


def _peq_for(freq, q, size):
    """A cut for a peak: (filter, whether the runtime takes it)."""
    (low, _), (q_low, q_high), (freq_low, freq_high) = (RUNTIME_EQ[name] for name in ('gain_db', 'q', 'freq_hz'))
    return (PeqFilter(_tidy(freq, 1), _tidy(max(q_low, min(q_high, q)), 2), min(0.0, _tidy(max(low, -size), 1))),
            freq_low <= _tidy(freq, 1) <= freq_high)


def classify_eq_eligibility(decomposition, crossover_hz=None, enclosure_type=None, fb_hz=None):
    """Find peaks, dips and late stretches of a PhaseDecomposition, and say which of them a cut may treat.

    ``crossover_hz`` is that of subwoofer and mains; ``fb_hz`` is the port tuning and needed for ``ported``. Without
    them, trouble at the crossover is an ordinary cancellation and the port is not judged.
    """
    if not isinstance(decomposition, PhaseDecomposition):
        raise ExcessPhaseEngineError('decomposition: must be a PhaseDecomposition')
    crossover_hz, enclosure_type, fb_hz = _context(crossover_hz, enclosure_type, fb_hz)
    freqs, mags, kept = decomposition.freq_hz, decomposition.mag_db, decomposition.kept_delay_ms
    # The time of flight is never judged.
    excess = [delay - kept for delay in decomposition.tau_excess_ms]
    total = [delay - kept for delay in decomposition.tau_total_ms]
    phase = [value + 0.36 * freq * kept for freq, value in zip(freqs, decomposition.phi_excess_deg)]
    logs = [math.log(freq) for freq in freqs]
    baseline = _baseline(logs, mags)
    first, last = _judged(freqs)
    notes = []

    def background(item):
        """The excess delay beside an anomaly, in one octave to both sides."""
        low, high = (bisect.bisect_left(freqs, freqs[item.left] / 2),
                     bisect.bisect_right(freqs, freqs[item.right] * 2))
        return _median([*excess[low:item.left], *excess[item.right + 1:high]] or [0.0])

    def largest(low, high):
        return max(range(low, high + 1), key=lambda index: abs(excess[index]) / _threshold(freqs[index]))

    def anomaly(kind, name, index, low, high, turn, reason, level=None, q=None, peq=(None, None), remedies=(),
                late=None):
        return Anomaly(kind, name, freqs[index], freqs[low], freqs[high],
                       mags[index] - baseline[index] if level is None else level, q, turn,
                       excess[largest(low, high)] if late is None else late, total[index], _threshold(freqs[index]),
                       not first <= index <= last, reason, *peq, tuple(remedies))

    # 1. Peaks and dips: does the excess phase turn more there than beside them?
    judged, narrow = [], []
    for item in _extrema(freqs, mags, baseline):
        if item.right - item.left < MIN_WIDTH_STEPS:
            narrow.append(freqs[item.index])
            continue
        beside = background(item)
        raw = phase[item.right] - phase[item.left]
        turn = raw + 0.36 * beside * (freqs[item.right] - freqs[item.left])
        extra = max(abs(excess[k] - beside) / _threshold(freqs[k]) for k in range(item.left, item.right + 1))
        judged.append([item, raw, turn, abs(turn) >= TURN_DEG or (abs(turn) >= SMALL_TURN_DEG and extra > 1)])
    in_crossover = (lambda freq: False) if crossover_hz is None else (
        lambda freq: CROSSOVER_BAND[0] <= freq / crossover_hz <= CROSSOVER_BAND[1])
    nulls = [freqs[item.index] for item, _, _, bad in judged
             if bad and item.sign < 0 and not in_crossover(freqs[item.index])]
    for entry in judged:                    # the peaks between the nulls of a comb belong to the comb
        item, raw = entry[:2]
        if item.sign > 0 and abs(raw) >= SMALL_TURN_DEG and any(
                abs(math.log2(freq / freqs[item.index])) <= 1.5 for freq in nulls):
            entry[3] = True

    found, dips, covered = [], [], []
    for item, raw, turn, bad in judged:
        freq, place = freqs[item.index], (item.index, item.left, item.right)
        level = item.sign * item.size
        if not bad and item.sign < 0:
            dips.append({'freq_hz': freq, 'level_db': level, 'q': item.q, 'excess_turn_deg': turn,
                         'note': 'Leave it alone: a cut-only system does not fill dips. Cut the peaks beside it.'})
            covered.append(place[1:])
        elif not bad:
            peq, usable = _peq_for(freq, item.q, item.size)
            reason = 'The phase follows from the level, so a cut corrects the level and the ringing together.'
            if not usable:
                reason += f" The runtime takes no peaking filter above {RUNTIME_EQ['freq_hz'][1]:g} Hz."
            found.append(anomaly('peak', CUT_SAFE, *place, turn, reason, level, item.q, (peq, usable)))
        elif in_crossover(freq):
            found.append(anomaly('peak' if item.sign > 0 else 'dip', CROSSOVER_WARN, *place, turn,
                                 'Subwoofer and mains do not arrive together at the crossover. Never boost this.',
                                 level, item.q, remedies=_crossover_remedies(freqs, phase, freq, crossover_hz)))
            covered.append(place[1:])
        else:
            reason = ('The excess phase turns, so this is a cancellation: more level also makes the reflection louder. '
                      'Never boost it.' if item.sign < 0 else
                      'This peak is part of an interference pattern and moves with the position. Do not equalize it.')
            found.append(anomaly('peak' if item.sign > 0 else 'dip', DO_NOT_EQ, *place, turn, reason, level, item.q,
                                 remedies=_cancellation_remedies(freq) if item.sign < 0 else ()))
            covered.append(place[1:])

    # 2. Late stretches that have no peak or dip of their own.
    for low, high in _index_bands(freqs, excess):
        turn = phase[high] - phase[low]
        if high - low + 1 < MIN_BAND_POINTS or abs(turn) < TURN_DEG:
            continue
        inside = [index for index in range(low, high + 1) if in_crossover(freqs[index])]
        if inside:
            if not any(item.classification == CROSSOVER_WARN for item in found):
                index = largest(inside[0], inside[-1])
                found.append(anomaly('group_delay', CROSSOVER_WARN, index, low, high, turn,
                                     'The excess delay is audible at the crossover of subwoofer and mains.',
                                     remedies=_crossover_remedies(freqs, phase, freqs[index], crossover_hz)))
        elif not any(left <= high and low <= right for left, right in covered):
            if freqs[high] < (crossover_hz or 0) and any(item.classification == CROSSOVER_WARN for item in found):
                continue                    # the same late subwoofer
            index = largest(low, high)
            found.append(anomaly('group_delay', DO_NOT_EQ, index, low, high, turn,
                                 'The excess delay is audible although the level hardly shows it. EQ does not change '
                                 'when sound arrives.', remedies=_late_remedies(freqs[index], excess[index])))

    # 3. The port, on the total delay.
    if enclosure_type == 'ported':
        near = [k for k in range(first, last + 1) if PORTED_BAND[0] * fb_hz <= freqs[k] <= PORTED_BAND[1] * fb_hz]
        late = [k for k in near if total[k] > _threshold(freqs[k])]
        if late:
            index = max(late, key=lambda k: total[k] / _threshold(freqs[k]))
            reason = (f'{total[index]:.1f} ms of group delay near the port tuning of {fb_hz:g} Hz. The port rings on '
                      'after the note.')
            modes = [item.freq_hz for item in found if item.classification == CUT_SAFE
                     and freqs[near[0]] <= item.freq_hz <= freqs[near[-1]]]
            if modes:
                reason += f' The room mode at {modes[0]:.4g} Hz adds to it; cut that first.'
            corner = _tidy(SUBSONIC_RATIO * fb_hz, 1)
            found.append(anomaly('group_delay', PORTED_WARN, index, late[0], late[-1], phase[late[-1]] - phase[late[0]],
                                 reason, remedies=(
                Remedy('subsonic_hpf', f'Use a subsonic high-pass at {corner:g} Hz or a little below, of the lowest '
                       'order that still protects the driver. One right at the tuning adds more delay.', freqs[index],
                       subsonic_hz=corner),
                Remedy('tuning_check', f'Check the port tuning with an impedance or near-field measurement; it should '
                       f'be {fb_hz:g} Hz. A lower tuning moves the delay to where less music is.', freqs[index]),
                Remedy('sealed_comparison', 'Measure once with the port plugged, at low level. A sealed box has about '
                       'half the delay.', freqs[index]))))
        elif not near:
            notes.append(f'The measurement has no judged point near the port tuning of {fb_hz:g} Hz.')
    elif fb_hz is not None:
        notes.append('fb_hz has no effect without a ported enclosure.')

    if freqs[-1] < 2 * DELAY_BAND_HZ:
        notes.append(f'The measurement ends at {freqs[-1]:g} Hz, so the time of flight is taken from its upper two '
                     'octaves and is less certain.')
    gap = max(b - a for a, b in zip(logs, logs[1:])) / LN2
    if gap > 1 / 12:
        notes.append(f'The points are up to {gap:.2f} octaves apart. Narrow modes and nulls can be missed.')
    if narrow:
        notes.append(f'{len(narrow)} peaks and dips from {narrow[0]:.4g} to {narrow[-1]:.4g} Hz are too narrow for this '
                     'measurement and not judged. Measure with more points, and do not equalize them.')
    if len(found) > MAX_ANOMALIES:
        notes.append(f'{len(found) - MAX_ANOMALIES} smaller anomalies are not listed.')
        found = sorted(found, key=lambda item: (item.classification not in (CROSSOVER_WARN, PORTED_WARN),
                                                -abs(item.level_db)))[:MAX_ANOMALIES]
    found.sort(key=lambda item: item.freq_hz)

    cuts = sorted((item for item in found if item.peq and item.peq_within_runtime_limits),
                  key=lambda item: item.peq.gain_db)
    if len(cuts) > RUNTIME_EQ['max_filters']:
        notes.append(f"Only the {RUNTIME_EQ['max_filters']} deepest cuts are recommended, as many as the runtime takes.")
        cuts = cuts[:RUNTIME_EQ['max_filters']]
    remedies = {}
    for item in found:
        for remedy in item.remedies:
            remedies.setdefault((remedy.kind, remedy.text), remedy)
    return Eligibility(tuple(found), tuple(dips), tuple(item.peq for item in sorted(cuts, key=lambda k: k.freq_hz)),
                       tuple(remedies.values()), tuple(notes))


def _context(crossover_hz, enclosure_type, fb_hz):
    if crossover_hz is not None:
        crossover_hz = _number(crossover_hz, 'crossover_hz', 30.0, 500.0)
    if enclosure_type is not None and (type(enclosure_type) is not str or enclosure_type not in ENCLOSURES):
        raise ExcessPhaseEngineError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    if fb_hz is not None:
        fb_hz = _number(fb_hz, 'fb_hz', 10.0, 120.0)
    elif enclosure_type == 'ported':
        raise ExcessPhaseEngineError('fb_hz: is required for a ported enclosure')
    return crossover_hz, enclosure_type, fb_hz


# ---- safety --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One safety check with a stable ``code``. ``field`` and ``value`` are None for a check that passed."""

    code: str
    severity: str
    message: str
    field: Optional[str] = None
    value: Optional[float] = None

    def to_dict(self):
        """The finding as plain JSON. The value is not rounded: 0.0000001 dB is too much, and 0.0 is not."""
        return dataclasses.asdict(self)


SAFETY_DEFAULTS = {'limiter_dbfs': -1.0, 'sweep_ceiling_dbfs': SWEEP_CEILING_DBFS,
                   'identify_ceiling_dbfs': IDENTIFY_CEILING_DBFS, 'play_cap_min': PLAY_CAP_MIN}


def _is_delay(name):
    return name == 'delay_ms' or name.endswith('_delay_ms')


def _filters(values):
    """The proposed filters. A gain above 0 dB is kept here, for the finding."""
    if type(values) not in (list, tuple):
        raise ExcessPhaseEngineError('eq_filters: must be a list')
    if len(values) > MAX_PEQ_FILTERS:
        raise ExcessPhaseEngineError(f'eq_filters: must have at most {MAX_PEQ_FILTERS} filters')
    found = []
    for index, item in enumerate(values):
        name = f'eq_filters[{index}]'
        if type(item) is not dict or set(item) != {'freq_hz', 'q', 'gain_db'}:
            raise ExcessPhaseEngineError(f'{name}: must be an object with freq_hz, q and gain_db')
        found.append({'freq_hz': _number(item['freq_hz'], f'{name}.freq_hz', *BAND_HZ),
                      'q': _number(item['q'], f'{name}.q', 0.1, 100.0),
                      'gain_db': _finite(item['gain_db'], f'{name}.gain_db')})
    return found


def audit_safety(**settings):
    """Check proposed settings against the hard bounds, and return the findings.

    Takes ``eq_filters``, ``limiter_dbfs``, ``sweep_ceiling_dbfs``, ``identify_ceiling_dbfs``, ``play_cap_min``,
    ``delay_ms`` and any other name that ends with ``_delay_ms``. What is not given is taken as safe. A number outside
    a bound is a finding with severity FAIL; anything that is no finite number raises ValueError.
    """
    for name in settings:
        if name != 'eq_filters' and name not in SAFETY_DEFAULTS and not _is_delay(name):
            raise ExcessPhaseEngineError(f'{_show(name)}: is not a known setting', 'unknown_field')
    filters = _filters(settings.get('eq_filters', ()))
    values = {name: _finite(value, name) for name, value in {**SAFETY_DEFAULTS, **settings}.items()
              if name != 'eq_filters'}
    found = []

    def fail(code, field, value, message):
        found.append(Finding(code, 'FAIL', message, field, value))

    for index, item in enumerate(filters):
        if item['gain_db'] > MAX_GAIN_DB:
            fail('POSITIVE_GAIN_FORBIDDEN', f'eq_filters[{index}].gain_db', item['gain_db'],
                 f"The filter at {item['freq_hz']:g} Hz boosts by {item['gain_db']:g} dB. Only cuts are allowed, 0 dB "
                 'at most. A boost cannot fill a cancellation, and it takes headroom and heats the voice coils.')
    low, high = DELAY_LIMITS_MS
    for name in sorted(filter(_is_delay, values)):
        if not low <= values[name] <= high:
            fail('UNSAFE_DELAY_OUT_OF_RANGE', name, values[name],
                 f'{name} of {values[name]:g} ms is outside of {low:.1f} to {high:.1f} ms.')
    low, high = LIMITER_LIMITS_DBFS
    if not low <= values['limiter_dbfs'] <= high:
        fail('LIMITER_CEILING_OUT_OF_RANGE', 'limiter_dbfs', values['limiter_dbfs'],
             f"The limiter ceiling of {values['limiter_dbfs']:g} dBFS is outside of {low:.1f} to {high:.1f} dBFS.")
    for name, code, limit, what in (
            ('sweep_ceiling_dbfs', 'SWEEP_CEILING_EXCEEDED', SWEEP_CEILING_DBFS, 'measurement sweep'),
            ('identify_ceiling_dbfs', 'IDENTIFY_CEILING_EXCEEDED', IDENTIFY_CEILING_DBFS, 'identify tone')):
        if values[name] > limit:
            fail(code, name, values[name], f'The {what} at {values[name]:g} dBFS is above {limit:.1f} dBFS.')
    if not 0 < values['play_cap_min'] <= PLAY_CAP_MIN:
        fail('PLAY_CAP_EXCEEDED', 'play_cap_min', values['play_cap_min'],
             f"The play cap of {values['play_cap_min']:g} min is not above 0 and up to {PLAY_CAP_MIN:g} min.")
    return tuple(found) or (Finding('SAFETY_BOUNDS_OK', 'PASS', 'All gains, delays, levels and the play cap are within '
                                    'the safe bounds.'),)


# ---- report --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class ExcessPhaseReport:
    """The judged measurement."""

    name: Optional[str]
    decomposition: PhaseDecomposition
    excess_audibility: Audibility
    total_audibility: Audibility
    eligibility: Eligibility
    safety: tuple

    @property
    def verdict(self):
        """FAIL for a broken safety bound, WARN for something that EQ cannot repair, else PASS."""
        return max((self.eligibility.verdict, *(item.severity for item in self.safety)), key=SEVERITIES.index)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.verdict != 'FAIL'

    def summary(self):
        """The main numbers."""
        freqs, parts = self.decomposition.freq_hz, self.decomposition
        return _plain({
            'points': len(freqs), 'from_hz': freqs[0], 'to_hz': freqs[-1],
            'propagation_delay_ms': parts.propagation_delay_ms,
            'propagation_delay_removed': parts.propagation_delay_removed,
            'peak_excess_gd_ms': self.excess_audibility.worst_ms,
            'peak_excess_gd_freq_hz': self.excess_audibility.worst_freq_hz,
            'peak_excess_gd_ratio': self.excess_audibility.worst_ratio,
            'peak_total_gd_ms': self.total_audibility.worst_ms,
            'peak_total_gd_freq_hz': self.total_audibility.worst_freq_hz,
            'peak_total_gd_ratio': self.total_audibility.worst_ratio,
            'anomalies': len(self.eligibility.anomalies), 'counts': self.eligibility.counts()})

    def to_dict(self, curves=True):
        """The report as plain JSON, without the audibility and the curves for the short form."""
        found = {'schema_version': SCHEMA_VERSION, 'kind': 'excess_phase' if curves else 'eq_eligibility',
                 'applied': False, 'live_sound_changed': False, 'name': self.name, 'verdict': self.verdict,
                 'ok': self.ok, 'summary': self.summary(), 'findings': [item.to_dict() for item in self.safety],
                 'eligibility': self.eligibility.to_dict(), 'max_eq_gain_db': MAX_GAIN_DB}
        if curves:
            freqs = self.decomposition.freq_hz
            found['audibility'] = {'excess': self.excess_audibility.to_dict(), 'total': self.total_audibility.to_dict()}
            found['curves'] = {**self.decomposition.to_dict(), 'threshold_ms': _plain([_threshold(f) for f in freqs])}
        return {**found, 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


CURVE_FIELDS = ('freq_hz', 'mag_db', 'phase_deg')
CONTEXT_FIELDS = ('crossover_hz', 'enclosure_type', 'fb_hz')


def _payload_curves(payload):
    """The three columns, from the lists or from ``points``."""
    given = [name for name in CURVE_FIELDS if name in payload]
    if 'points' not in payload:
        if len(given) != len(CURVE_FIELDS):
            raise ExcessPhaseEngineError(f"input: needs points, or the lists {', '.join(CURVE_FIELDS)}")
        return [payload[name] for name in CURVE_FIELDS]
    if given:
        raise ExcessPhaseEngineError(f'input: has both points and {given[0]}')
    points = payload['points']
    if type(points) not in (list, tuple) or not points:
        raise ExcessPhaseEngineError('points: must be a list of points')
    if len(points) > MAX_POINTS:
        raise ExcessPhaseEngineError(f'points: must have at most {MAX_POINTS} points', 'too_large')
    rows = []
    for index, point in enumerate(points):
        if type(point) is dict and set(point) == set(CURVE_FIELDS):
            rows.append([point[name] for name in CURVE_FIELDS])
        elif type(point) in (list, tuple) and len(point) == len(CURVE_FIELDS):
            rows.append(point)
        else:
            raise ExcessPhaseEngineError(f'points[{index}]: must be [freq_hz, mag_db, phase_deg] or an object with '
                                         'these names')
    return [list(column) for column in zip(*rows)]


def analyze_excess_phase(payload):
    """Judge one measurement and return an ExcessPhaseReport.

    The payload has ``points``, a list of [freq_hz, mag_db, phase_deg] or of objects with these names, or three lists
    ``freq_hz``, ``mag_db`` and ``phase_deg``. Optional are ``name``, ``remove_propagation_delay``, ``crossover_hz``,
    ``enclosure_type``, ``fb_hz`` and the settings of ``audit_safety``.
    """
    if type(payload) is not dict:
        raise ExcessPhaseEngineError('input: must be an object')
    _check_nesting(payload)
    settings = {}
    for name, value in payload.items():
        if type(name) is not str:
            raise ExcessPhaseEngineError('input: all names must be text')
        if name in SAFETY_DEFAULTS or name == 'eq_filters' or _is_delay(name):
            settings[name] = value
        elif name not in ('name', 'points', 'remove_propagation_delay', *CURVE_FIELDS, *CONTEXT_FIELDS):
            raise ExcessPhaseEngineError(f'{_show(name)}: is not a known field', 'unknown_field')
    label = payload.get('name')
    if label is not None and (type(label) is not str or not 1 <= len(label) <= 64 or not label.isascii()
                              or not label.isprintable()):
        raise ExcessPhaseEngineError('name: must be 1 to 64 printable ASCII characters')
    safety = audit_safety(**settings)
    context = _context(*(payload.get(name) for name in CONTEXT_FIELDS))
    parts = decompose_phase(*_payload_curves(payload), payload.get('remove_propagation_delay', True))
    return ExcessPhaseReport(label, parts, _audibility(parts.freq_hz, parts.tau_excess_ms),
                             _audibility(parts.freq_hz, parts.tau_total_ms),
                             classify_eq_eligibility(parts, *context), safety)


# ---- presets -------------------------------------------------------------------------------------
PRESET_STEPS_PER_OCTAVE = 48


def _sealed(corner, q):
    return lambda s: (s / corner) ** 2 / ((s / corner) ** 2 + s / corner / q + 1)


def _lowpass(corner, q=math.sqrt(0.5)):
    return lambda s: 1 / ((s / corner) ** 2 + s / corner / q + 1)


def _mode(freq, q, gain_db):
    """A resonance as a peaking section, minimum phase for any gain."""
    size = 10 ** (gain_db / 40)
    return lambda s: (((s / freq) ** 2 + s / freq * size / q + 1) / ((s / freq) ** 2 + s / freq / size / q + 1))


def _reflection(delay_ms, size, corner, order=1):
    """1 + a late copy that loses its treble. Where the copy is louder than the direct sound, it is not minimum phase."""
    return lambda s: 1 + size / (1 + s / corner) ** order * cmath.exp(-2 * math.pi * s * delay_ms / 1000)


def _subwoofer_and_mains(corner, late_ms):
    low, high = _lowpass(corner), _sealed(corner, math.sqrt(0.5))
    return lambda s: low(s) ** 2 * cmath.exp(-2 * math.pi * s * late_ms / 1000) + high(s) ** 2


_TREBLE = _lowpass(32000.0)
# name: (description, expected verdict, expected class, time of flight in ms, factors of H(j f), other fields)
PRESETS = {
    'clean_sealed_room_min_phase': (
        'sealed subwoofer in a well damped room, 1 m away', 'PASS', None, 2.9,
        (_sealed(32.0, 0.6), _mode(55.0, 2.0, 1.5), _TREBLE), {'enclosure_type': 'sealed'}),
    'concrete_garage_modal_peak_eq_safe': (
        'bare concrete garage with three strong room modes', 'PASS', CUT_SAFE, 7.3,
        (_sealed(28.0, 0.6), _mode(34.0, 6.0, 8.0), _mode(57.0, 7.0, 10.0), _mode(88.0, 8.0, 7.0), _TREBLE),
        {'enclosure_type': 'sealed'}),
    'sbir_wall_null_excess_phase_warn': (
        'speaker 0.9 m in front of a concrete wall, the reflection louder than the direct bass', 'WARN', DO_NOT_EQ, 8.7,
        (_sealed(30.0, 0.6), _reflection(5.25, 1.12, 420.0), _TREBLE), {'enclosure_type': 'sealed'}),
    'ported_sub_high_gd_28hz_warn': (
        'ported subwoofer tuned to 28 Hz, lightly damped, with a subsonic high-pass at 14 Hz', 'WARN', PORTED_WARN, 5.8,
        (_sealed(28.0, 1.3), _sealed(28.0, 0.7), _sealed(14.0, 0.7), _TREBLE),
        {'enclosure_type': 'ported', 'fb_hz': 28.0}),
    'misaligned_sub_crossover_excess_gd_warn': (
        'subwoofer 9 ms behind the mains at an 80 Hz LR4 crossover', 'WARN', CROSSOVER_WARN, 6.4,
        (_sealed(25.0, 0.6), _subwoofer_and_mains(80.0, 9.0), _TREBLE),
        {'enclosure_type': 'sealed', 'crossover_hz': 80.0}),
    'comb_filter_workbench_reflection_warn': (
        'speaker behind a workbench whose reflection is louder than the shadowed direct sound', 'WARN', DO_NOT_EQ, 4.4,
        (_sealed(45.0, 0.7), _reflection(1.3, 1.2, 4000.0, 2), _TREBLE), {'enclosure_type': 'sealed'}),
    'positive_eq_boost_fail': (
        'the wall null again, with a proposed boost of 6 dB into it', 'FAIL', DO_NOT_EQ, 8.7,
        (_sealed(30.0, 0.6), _reflection(5.25, 1.12, 420.0), _TREBLE),
        {'enclosure_type': 'sealed', 'eq_filters': ({'freq_hz': 95.0, 'q': 3.0, 'gain_db': 6.0},)}),
    'excessive_delay_fail': (
        'subwoofer 27.5 ms behind the mains, with all of it put into the delay of the mains', 'FAIL', CROSSOVER_WARN,
        6.4, (_sealed(25.0, 0.6), _subwoofer_and_mains(80.0, 27.5), _TREBLE),
        {'enclosure_type': 'sealed', 'crossover_hz': 80.0, 'main_delay_ms': 27.5}),
}


def _preset(name):
    if type(name) is not str or name not in PRESETS:
        raise ExcessPhaseEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return PRESETS[name]


@functools.lru_cache(maxsize=None)
def _preset_curves(name):
    flight, factors = _preset(name)[3:5]
    steps = math.floor(PRESET_STEPS_PER_OCTAVE * math.log2(BAND_HZ[1] / BAND_HZ[0]))
    freqs = [BAND_HZ[0] * 2 ** (index / PRESET_STEPS_PER_OCTAVE) for index in range(steps + 1)]
    values = [math.prod(factor(1j * freq) for factor in factors) * cmath.exp(-2j * math.pi * freq * flight / 1000)
              for freq in freqs]
    return tuple(tuple(_tidy(value) for value in column) for column in (
        freqs, [20 * math.log10(abs(value)) for value in values], [math.degrees(cmath.phase(value)) for value in values]))


def preset_payload(name):
    """A new payload for ``analyze_excess_phase``: a calculated response with wrapped phase, as if measured."""
    fields = dict(_preset(name)[5])
    if 'eq_filters' in fields:
        fields['eq_filters'] = [dict(item) for item in fields['eq_filters']]
    return {'name': name, **dict(zip(CURVE_FIELDS, map(list, _preset_curves(name)))), **fields}


def list_presets():
    """Name, description, and expected verdict and class of all presets."""
    return [{'name': name, 'description': values[0], 'expected_verdict': values[1], 'expected_class': values[2]}
            for name, values in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def _signed(value, width=9):
    return f'{_tidy(value, 2):{width}.2f}'


def _eligibility_lines(report):
    found = report['eligibility']
    lines = ['Safety:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    lines.append('Anomalies:' if found['anomalies'] else 'Anomalies: none')
    for item in found['anomalies']:
        lines.append(f"  [{item['severity']}] {item['classification']}: {item['kind']} at {item['freq_hz']:.4g} Hz, "
                     f"{item['level_db']:+.1f} dB, excess phase turn {_tidy(item['excess_turn_deg'], 0):.0f} deg, excess delay "
                     f"{item['excess_gd_ms']:.1f} ms" + (', near the end of the band' if item['near_edge'] else ''))
        lines.append(f"         {item['reason']}")
    for title, texts in (
            ('Recommended cuts:', [f"{item['freq_hz']:g} Hz, Q {item['q']:g}, {item['gain_db']:g} dB"
                                   for item in found['peq_recommendations']]),
            ('Remedies without EQ:', [f"{item['kind']}: {item['text']}" for item in found['remedies']]),
            ('Dips to leave alone:', [f"{item['freq_hz']:.4g} Hz, {item['level_db']:.1f} dB"
                                      for item in found['minimum_phase_dips']]),
            ('Notes:', found['notes'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    return lines


def _report_text(report):
    full, summary = 'curves' in report, report['summary']
    lines = [f"{'Excess phase' if full else 'EQ eligibility'}: {report['verdict']}"]
    if report['name']:
        lines.append(f"  Measurement      {report['name']}")
    lines += [f"  Points           {summary['points']}, {summary['from_hz']:g} to {summary['to_hz']:g} Hz",
              f"  Time of flight   {summary['propagation_delay_ms']:.2f} ms, "
              f"{'removed' if summary['propagation_delay_removed'] else 'still in the curves'}"]
    if full:
        for title, name in (('Excess delay', 'excess'), ('Total delay', 'total')):
            heard = report['audibility'][name]
            lines.append(f"  {title:<16} {heard['worst_ms']:.2f} ms at {heard['worst_freq_hz']:.4g} Hz, "
                         f"{heard['worst_ratio']:.2f} of the threshold; above it in {100 * heard['exceeded_share']:.0f} "
                         '% of the octaves')
            lines += [f"    {band['from_hz']:.4g} to {band['to_hz']:.4g} Hz: up to {band['peak_ms']:.2f} ms"
                      for band in heard['bands'][:6]]
            if len(heard['bands']) > 6:
                lines.append(f"    and {len(heard['bands']) - 6} more bands")
        curves = report['curves']
        names = ('mag_db', 'phi_min_deg', 'phi_excess_deg', 'tau_total_ms', 'tau_min_ms', 'tau_excess_ms',
                 'threshold_ms')
        lines.append('       Hz' + ''.join(f'{title:>9}' for title in (
            'dB', 'min deg', 'exc deg', 'total ms', 'min ms', 'exc ms', 'limit ms')))
        freqs = curves['freq_hz']
        rows = sorted({min(range(len(freqs)), key=lambda k: abs(freqs[k] - freq)) for freq in REFERENCE_HZ
                       if freqs[0] <= freq <= freqs[-1] * 1.02})
        lines += [f'{freqs[k]:9.1f}' + ''.join(_signed(curves[name][k]) for name in names) for k in rows]
    lines += _eligibility_lines(report)
    if full:
        lines += ['Assumptions:', *(f'  - {text}' for text in report['assumptions'])]
    return '\n'.join([*lines, report['safety_note']])


def _emit(text, name='stdout'):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    stream = getattr(sys, name)
    if stream is None:                              # closed from the start
        return True
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        return False
    return True


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """Raise, so that wrong arguments are reported like wrong values."""
        raise ExcessPhaseEngineError(message, 'usage')

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _peq(text):
    """freq:q:gain_db as a dict; its values are checked with the others."""
    parts = text.split(':')
    try:
        if len(parts) == 3:
            return dict(zip(('freq_hz', 'q', 'gain_db'), map(float, parts)))
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f'must be freq:q:gain_db, such as 45:4:-6, not {_show(text)}')


_OVERRIDES = {
    'crossover_hz': 'crossover of subwoofer and mains', 'fb_hz': 'port tuning',
    'delay_ms': 'proposed delay, 0 to 20', 'sub_delay_ms': 'proposed delay of the subwoofer, 0 to 20',
    'main_delay_ms': 'proposed delay of the mains, 0 to 20', 'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1',
    'sweep_ceiling_dbfs': 'level of the measurement sweep, at most -12',
    'identify_ceiling_dbfs': 'level of the identify tone, at most -20', 'play_cap_min': 'play cap, at most 240'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.excess_phase_engine', allow_abbrev=False,
        description='Split a measured room response into minimum and excess phase, and say what EQ may cut. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments. With --all, 1 if any fails.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, text in (('analyze', 'phase and group delay in full, with safety and eligibility'),
                       ('eligibility', 'only what EQ may cut, and what to do about the rest')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False, epilog=parser.epilog)
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        source.add_argument('--all', action='store_true', help='all presets')
        source.add_argument('--input', metavar='PATH', help='JSON file with the measurement, or - for stdin')
        for option, what in _OVERRIDES.items():
            command.add_argument('--' + option.replace('_', '-'), type=float, metavar='N', help=what)
        command.add_argument('--enclosure-type', metavar='NAME', help=' or '.join(ENCLOSURES))
        command.add_argument('--peq', dest='eq_filters', action='append', type=_peq, metavar='FREQ:Q:GAIN_DB',
                             help='a proposed cut; repeat it for more, they replace those of the input')
        command.add_argument('--keep-propagation-delay', dest='remove_propagation_delay', action='store_false',
                             default=None, help='leave the time of flight in the curves')
        command.add_argument('--json', action='store_true', help='print JSON')
    command = commands.add_parser('thresholds', help='the audibility threshold of group delay', allow_abbrev=False)
    command.add_argument('--freq', type=float, metavar='HZ', help='only at this frequency, 20 to 20000')
    command.add_argument('--json', action='store_true', help='print JSON')
    command = commands.add_parser('presets', help='the presets and their expected verdicts', allow_abbrev=False)
    command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _read(path):
    """The payload in a file or in stdin, and never much more than the allowed size of it."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise ExcessPhaseEngineError('input: stdin is closed', 'unreadable')
            data = sys.stdin.buffer.read(MAX_JSON_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_JSON_BYTES + 1)
    except OSError as error:
        raise ExcessPhaseEngineError(f"input: cannot be read, {error.strerror or 'I/O error'}", 'unreadable') from None
    except ExcessPhaseEngineError:
        raise
    except ValueError:                      # a path with a null byte
        raise ExcessPhaseEngineError('input: is no valid path', 'unreadable') from None
    return parse_json(data)


def _thresholds(freq):
    freqs = REFERENCE_HZ if freq is None else (_number(freq, 'freq', *BAND_HZ),)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'group_delay_thresholds',
            'basis': 'rule of thumb after Blauert and Laws, and Flanagan; extrapolated below 500 Hz',
            'thresholds': [{'freq_hz': item, 'threshold_ms': _tidy(_threshold(item)),
                            'cycles': _tidy(item * _threshold(item) / 1000)} for item in freqs]}


def _run(options):
    """(exit status, text) of the parsed arguments."""
    command, as_json = options.pop('command'), options.pop('json')
    if command == 'thresholds':
        found = _thresholds(options['freq'])
        return 0, _json(found) if as_json else '\n'.join(
            ['Audibility threshold of group delay, ' + found['basis'], '       Hz       ms   cycles',
             *(f"{item['freq_hz']:9.5g}{item['threshold_ms']:9.2f}{item['cycles']:9.2f}"
               for item in found['thresholds'])])
    if command == 'presets':
        found = list_presets()
        return 0, _json({'schema_version': SCHEMA_VERSION, 'kind': 'presets', 'presets': found}) if as_json else (
            '\n'.join(['Presets:', *(f"  {item['name']:<41} {item['expected_verdict']:<5} "
                                     f"{item['expected_class'] or '-':<26} {item['description']}" for item in found)]))
    preset, every, path = (options.pop(name) for name in ('preset', 'all', 'input'))
    changes = {name: value for name, value in options.items() if value is not None}
    payloads = ([_read(path)] if path is not None else
                [preset_payload(name) for name in (PRESETS if every else (preset,))])
    reports = [analyze_excess_phase({**payload, **changes}).to_dict(command == 'analyze') for payload in payloads]
    status = 0 if all(report['ok'] for report in reports) else 1
    if not every:
        return status, _json(reports[0]) if as_json else _report_text(reports[0])
    if as_json:
        return status, _json({'schema_version': SCHEMA_VERSION, 'kind': 'all_presets', 'ok': not status,
                              'reports': reports})
    return status, '\n\n'.join(map(_report_text, reports))


def main(argv=None):
    """Run one command and print its result. 0 is pass or warn, 1 fail, 2 invalid values or arguments."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        status, text = _run(vars(_parser().parse_args(argv)))
    except ExcessPhaseEngineError as error:
        message = ' '.join(error.message.split()).encode('ascii', 'backslashreplace').decode()
        payload = error_payload(ExcessPhaseEngineError(message, error.code))
        # With --json and a reader that has left, stderr stays empty as well; the exit status tells.
        if '--json' not in argv or _emit(_json(payload)):
            _emit(f'error: {message}', 'stderr')
        return 2
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
