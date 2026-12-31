"""Multi-sub modal cancellation: delay, polarity, trim and shared EQ cuts for 2 to 4 subs in a garage (stdlib only).

``optimize_layout`` takes the size of a rectangular room, the places of the subs and the listening positions. It searches
one delay, polarity and trim per sub, so that the bass from 25 to 100 Hz differs less from seat to seat and has less
ripple. It then takes down the peaks that all seats share with a few cuts, says which room modes the array drives less,
and gives a CamillaDSP configuration that ``dsp_linter`` accepts.

The model. The pressure at a seat is the sum over the subs i and the modes n = (nx, ny, nz) of a box with rigid walls:

    P(r, f) = sum_i g_i H_i(f) exp(-j 2 pi f tau_i) c^2 / (pi V) sum_n e_n psi_n(r) psi_n(r_i) / (f_n^2 - f^2 + j b f)

* psi_n is a product of cosines, f_n = c/2 sqrt((nx/Lx)^2 + (ny/Ly)^2 + (nz/Lz)^2), and e_n is 2 for every index above 0.
* b = ln(1000) / (pi RT60) is the width of a mode in Hz. All modes have the same decay.
* g_i is the trim with its polarity, tau_i the delay and H_i the subsonic high-pass with the shared EQ.
* The axial and tangential modes from 20 to 120 Hz are reported. The sum also has the oblique modes, the even pressure of
  the closed room and all modes up to ``MODE_CEILING_HZ``: without them, the levels between the modes would be wrong.

An EQ that is the same for all subs changes every seat alike. It can lower a common peak, but it never changes the
difference between two seats; only delay, polarity, trim and placement do.

Hard limits, which no option relaxes: trims are -12 to 0 dB and EQ gains only cut, delays are 0 to 20 ms, the limiter is at
-12 to -0.1 dBFS and is the last filter of every output, no processor (such as a Compressor) is made, and every output has
a high-pass, for a ported sub at or above max(18 Hz, 0.75 times its port tuning). A value outside its limits is refused with
``ModalEngineError``. The one exception is a high-pass that is missing or too low: it is raised, and a flag says so.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import cmath
import copy
import dataclasses
import functools
import itertools
import json
import math
import operator
import os
import re
import stat
import statistics
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config
from .multisub_optimizer_engine import MAX_INPUT_BYTES, MultisubEngineError, parse_json_input, to_yaml
from .room_acoustics import DEFAULT_RT60_S, SPEED_OF_SOUND_MPS

SCHEMA_VERSION = 1

# ---- hard safety limits; both ends are allowed
DELAY_MS, TRIM_DB, EQ_GAIN_DB, LIMITER_DBFS = (0.0, 20.0), (-12.0, 0.0), (-12.0, 0.0), (-12.0, -0.1)
SUBSONIC_MIN_HZ, SUBSONIC_FACTOR, SUBSONIC_ORDER = 18.0, 0.75, 4

# ---- limits of a layout; they also keep the work small
SUB_COUNT, SEAT_COUNT = (2, 4), (2, 8)
ROOM_M = ((2.0, 15.0), (2.0, 15.0), (1.8, 6.0))
RT60_S, PORT_TUNING_HZ, SUBSONIC_HZ, CROSSOVER_HZ = (0.1, 3.0), (10.0, 80.0), (5.0, 80.0), (40.0, 200.0)
EQ_FREQ_HZ, EQ_Q, MAX_EQ_BANDS = (20.0, 120.0), (0.5, 8.0), 5
RESPONSE_HZ, MAX_FREQUENCIES = (10.0, 200.0), 512
ENCLOSURES = ('sealed', 'ported')
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _.()-]{0,63}')     # needs no escape in YAML or a terminal

DEFAULT_LIMITER_DBFS, DEFAULT_EQ_BANDS = -1.0, 3
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
MONO_LEG_DB = -6.0206                       # the same bass in left and right adds up to just below 0 dB

# ---- model and search
MODE_BAND_HZ, MODE_CEILING_HZ = (20.0, 120.0), 300.0
BAND_FREQS_HZ = tuple(float(freq) for freq in range(25, 101))
SILENCE = 1e-24                             # power; -240 dB, for a perfect cancellation
DELAY_STEP_MS, TRIM_STEP_DB = 0.1, 0.5
DELAY_STEPS, TRIM_STEPS = 200, 24           # 20 ms and 12 dB
# Cost of 1 dB of ripple, of lost level and of trim, and of 1 ms of delay, in dB of deviation between the seats. Without
# them the search would buy evenness with subs that cancel each other everywhere.
RIPPLE_COST, LOSS_COST, TRIM_COST, DELAY_COST = 0.15, 0.15, 0.01, 0.002
KEPT_STARTS = 4
SMOOTHING_OCTAVES, EQ_THRESHOLD_DB, EQ_MAX_CUT_DB = 1 / 6, 1.5, 9.0
# No narrow cuts: the real peak is seldom exactly where the model has it.
EQ_Q_CHOICES, EQ_SHARES = (0.7, 1.0, 1.5, 2.0, 3.0, 4.0), (1.0, 0.75, 0.5)
LEVEL_LOSS_FLAG_DB = 3.0

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.'
ASSUMPTIONS = (
    'An empty rectangular room with rigid walls and the same decay for all modes: a garage door, a car or an opening '
    'shifts and damps the real modes.',
    'All subs are equal and flat apart from their high-pass, settings and shared cuts. The response of a port and the '
    'crossover low-pass, in level and phase, are not in the metrics.',
    'Measure at the seats before and after, and correct the settings with that.')


class ModalEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a ModalEngineError."""
    return {'code': error.code, 'message': error.message}


# ---- checked input -------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class _Sub:
    name: str
    position_m: tuple
    enclosure: str
    fb_hz: Optional[float]
    stated_hpf_hz: Optional[float]
    floor_hz: float
    hpf_hz: float                           # the one that is used, never below the floor


@dataclasses.dataclass(frozen=True)
class _Layout:
    name: str
    dimensions_m: tuple
    rt60_s: float
    subs: tuple
    seats: tuple                            # ((name, position), ...)
    crossover_hz: Optional[float]
    limiter_dbfs: float


@dataclasses.dataclass(frozen=True)
class _Setting:
    delay_ms: float = 0.0
    polarity: int = 1
    trim_db: float = 0.0


@dataclasses.dataclass(frozen=True)
class _Band:
    freq_hz: float
    gain_db: float
    q: float


def _number(value, field, limits, unit=''):
    """A float within the limits. A bool, a text, NaN, an infinity and a huge integer are refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:     # NaN fails every comparison
        raise ModalEngineError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0               # no -0.0


def _object(value, field, required, optional=()):
    if not isinstance(value, dict):
        raise ModalEngineError(f'{field}: must be an object')
    for key in value:
        if not isinstance(key, str) or key not in (*required, *optional):
            raise ModalEngineError(f"{field}: has an unknown field; allowed: {', '.join((*required, *optional))}",
                                   'unknown_field')
    for key in required:
        if key not in value:
            raise ModalEngineError(f'{field}.{key}: is missing', 'missing_field')
    return value


def _list(value, field, limits):
    if not isinstance(value, (list, tuple)) or not limits[0] <= len(value) <= limits[1]:
        size = f'{limits[0]}' if limits[0] == limits[1] else f'{limits[0]} to {limits[1]}'
        raise ModalEngineError(f'{field}: must be a list of {size} items')
    return value


def _name(value, field):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ModalEngineError(f'{field}: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or '
                               'digit')
    return value


def _dimensions(value, field):
    return tuple(_number(item, f'{field}[{axis}]', limits, ' m')
                 for axis, item, limits in zip('xyz', _list(value, field, (3, 3)), ROOM_M))


def _position(value, field, dimensions):
    return tuple(_number(item, f'{field}[{axis}]', (0.0, size), ' m, inside the room')
                 for axis, item, size in zip('xyz', _list(value, field, (3, 3)), dimensions))


def subsonic_floor_hz(fb_hz=None):
    """The lowest corner of the high-pass that a sub may have; ``fb_hz`` is its port tuning, None for a sealed sub."""
    if fb_hz is None:
        return SUBSONIC_MIN_HZ
    return max(SUBSONIC_MIN_HZ, SUBSONIC_FACTOR * _number(fb_hz, 'fb_hz', PORT_TUNING_HZ, ' Hz'))


def _round_up(value):
    """To 0.001, and never down: a rounded corner must not be below its floor."""
    rounded = round(value, 3)
    return rounded if rounded >= value else round(rounded + 0.001, 3)


def _parse_sub(value, index, dimensions):
    field = f'subs[{index}]'
    # The enclosure has no default: a ported sub that is taken for a sealed one would lose its protection.
    _object(value, field, ('position_m', 'enclosure'), ('name', 'fb_hz', 'subsonic_hpf_hz'))
    enclosure, tuning, stated = value['enclosure'], value.get('fb_hz'), value.get('subsonic_hpf_hz')
    if not isinstance(enclosure, str) or enclosure not in ENCLOSURES:
        raise ModalEngineError(f"{field}.enclosure: must be one of {', '.join(ENCLOSURES)}")
    if enclosure == 'ported':
        if tuning is None:
            raise ModalEngineError(f'{field}.fb_hz: a ported sub needs its port tuning, or its subsonic high-pass cannot '
                                   'be set', 'missing_port_tuning')
        tuning = _number(tuning, f'{field}.fb_hz', PORT_TUNING_HZ, ' Hz')
    elif tuning is not None:                # one of the two is wrong, and a guess could leave out the protection
        raise ModalEngineError(f'{field}.fb_hz: a sealed sub has none; set enclosure to ported')
    if stated is not None:
        stated = _number(stated, f'{field}.subsonic_hpf_hz', SUBSONIC_HZ, ' Hz')
    floor = subsonic_floor_hz(tuning)
    return _Sub(_name(value.get('name', f'sub_{index + 1}'), f'{field}.name'),
                _position(value['position_m'], f'{field}.position_m', dimensions), enclosure, tuning, stated, floor,
                _round_up(max(floor, stated or 0.0)))


def _parse_seat(value, index, dimensions):
    field = f'seats[{index}]'
    _object(value, field, ('position_m',), ('name',))
    return (_name(value.get('name', f'seat_{index + 1}'), f'{field}.name'),
            _position(value['position_m'], f'{field}.position_m', dimensions))


def _parse(layout):
    """The checked layout of a dict or of the name of a preset. Every public function goes through this."""
    if isinstance(layout, str):
        layout = preset_layout(layout)
    _object(layout, 'layout', ('dimensions_m', 'subs', 'seats'), ('name', 'rt60_s', 'crossover_hz', 'limiter_dbfs'))
    dimensions = _dimensions(layout['dimensions_m'], 'dimensions_m')
    subs = tuple(_parse_sub(item, index, dimensions)
                 for index, item in enumerate(_list(layout['subs'], 'subs', SUB_COUNT)))
    seats = tuple(_parse_seat(item, index, dimensions)
                  for index, item in enumerate(_list(layout['seats'], 'seats', SEAT_COUNT)))
    for field, names in (('subs', [sub.name for sub in subs]), ('seats', [name for name, _ in seats])):
        if len(set(names)) != len(names):
            raise ModalEngineError(f'{field}: the names must be different')
    crossover = layout.get('crossover_hz')
    if crossover is not None:
        crossover = _number(crossover, 'crossover_hz', CROSSOVER_HZ, ' Hz')
        if crossover <= max(sub.hpf_hz for sub in subs):
            raise ModalEngineError('crossover_hz: must be above the subsonic high-pass of every sub')
    return _Layout(_name(layout.get('name', 'custom'), 'name'), dimensions,
                   _number(layout.get('rt60_s', DEFAULT_RT60_S), 'rt60_s', RT60_S, ' s'), subs, seats, crossover,
                   _number(layout.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_dbfs', LIMITER_DBFS, ' dBFS'))


def _parse_settings(settings, layout):
    """One _Setting per sub, in the order of the layout; None is no delay, no trim and normal polarity."""
    if settings is None:
        return (_Setting(),) * len(layout.subs)
    result = []
    for index, (value, sub) in enumerate(zip(_list(settings, 'settings', (len(layout.subs),) * 2), layout.subs)):
        field = f'settings[{index}]'
        _object(value, field, ('delay_ms', 'polarity', 'trim_db'), ('name',))
        if value.get('name', sub.name) != sub.name:
            raise ModalEngineError(f'{field}.name: must be {sub.name}, as the settings are in the order of the subs')
        polarity = value['polarity']
        if type(polarity) not in (int, float) or polarity not in (1, -1):
            raise ModalEngineError(f'{field}.polarity: must be 1 or -1')
        result.append(_Setting(_number(value['delay_ms'], f'{field}.delay_ms', DELAY_MS, ' ms'), int(polarity),
                               _number(value['trim_db'], f'{field}.trim_db', TRIM_DB, ' dB')))
    return tuple(result)


def _parse_eq(shared_eq):
    result = []
    for index, value in enumerate(_list(shared_eq, 'shared_eq', (0, MAX_EQ_BANDS))):
        field = f'shared_eq[{index}]'
        _object(value, field, ('freq_hz', 'gain_db', 'q'))
        result.append(_Band(_number(value['freq_hz'], f'{field}.freq_hz', EQ_FREQ_HZ, ' Hz'),
                            _number(value['gain_db'], f'{field}.gain_db', EQ_GAIN_DB, ' dB'),
                            _number(value['q'], f'{field}.q', EQ_Q)))
    return tuple(result)


def _band_count(value):
    if type(value) is not int or not 0 <= value <= MAX_EQ_BANDS:
        raise ModalEngineError(f'max_eq_bands: must be a whole number from 0 to {MAX_EQ_BANDS}')
    return value


# ---- room ----------------------------------------------------------------------------------------
@functools.lru_cache(maxsize=32)
def _modes(dimensions, ceiling):
    """((frequency, (nx, ny, nz)), ...) of all modes up to the ceiling, by frequency; the first is (0, 0, 0)."""
    counts = [int(2 * ceiling * size / SPEED_OF_SOUND_MPS) + 1 for size in dimensions]
    found = []
    for indices in itertools.product(*map(range, counts)):
        freq = SPEED_OF_SOUND_MPS / 2 * math.hypot(*(index / size for index, size in zip(indices, dimensions)))
        if freq <= ceiling:
            found.append((freq, indices))
    return tuple(sorted(found))


def _kind(indices):
    return ('uniform', 'axial', 'tangential', 'oblique')[sum(map(bool, indices))]


def _reported_modes(dimensions):
    return [(freq, indices) for freq, indices in _modes(dimensions, MODE_CEILING_HZ)
            if MODE_BAND_HZ[0] <= freq <= MODE_BAND_HZ[1] and _kind(indices) in ('axial', 'tangential')]


def room_modes(dimensions_m):
    """The axial and tangential modes from 20 to 120 Hz as [{'freq_hz', 'indices', 'kind'}], by frequency."""
    return [{'freq_hz': _tidy(freq), 'indices': list(indices), 'kind': _kind(indices)}
            for freq, indices in _reported_modes(_dimensions(dimensions_m, 'dimensions_m'))]


def _shape(indices, dimensions, point):
    """psi_n at a point, from -1 to 1."""
    return math.prod(math.cos(index * math.pi * at / size) for index, at, size in zip(indices, point, dimensions))


@functools.lru_cache(maxsize=32)
def _transfer(dimensions, rt60_s, subs, seats, freqs):
    """The complex pressure of every sub alone as [sub][seat][frequency]; 0 dB is the free-field level at 1 m."""
    modes, width = _modes(dimensions, MODE_CEILING_HZ), math.log(1000) / (math.pi * rt60_s)
    scale = SPEED_OF_SOUND_MPS ** 2 / (math.pi * math.prod(dimensions))
    sizes = [scale * 2 ** sum(map(bool, indices)) for _, indices in modes]
    rows = [[size / complex(mode ** 2 - freq ** 2, width * freq) for size, (mode, _) in zip(sizes, modes)]
            for freq in freqs]
    at_seats, at_subs = ([[_shape(indices, dimensions, point) for _, indices in modes] for point in points]
                         for points in (seats, subs))
    return [[[sum(map(operator.mul, coupling, row)) for row in rows]
             for coupling in (list(map(operator.mul, source, seat)) for seat in at_seats)] for source in at_subs]


# ---- array ---------------------------------------------------------------------------------------
def _highpass(corner_hz, freq):
    """The fourth-order Butterworth high-pass."""
    s = 1j * freq / corner_hz
    return math.prod(s * s / (s * s + 2 * math.cos(angle) * s + 1) for angle in (math.pi / 8, 3 * math.pi / 8))


def _peaking(band, freq):
    size, s = 10 ** (band.gain_db / 40), 1j * freq / band.freq_hz
    return (s * s + s * size / band.q + 1) / (s * s + s / (size * band.q) + 1)


def _drive(setting, freq):
    return (setting.polarity * 10 ** (setting.trim_db / 20)
            * cmath.exp(-2j * math.pi * freq * setting.delay_ms / 1000))


def _sources(layout, freqs):
    """[sub][seat][frequency] with the high-pass of every sub, before its settings."""
    transfer = _transfer(layout.dimensions_m, layout.rt60_s, tuple(sub.position_m for sub in layout.subs),
                         tuple(position for _, position in layout.seats), freqs)
    result = []
    for sub, rows in zip(layout.subs, transfer):
        chain = [_highpass(sub.hpf_hz, freq) for freq in freqs]
        result.append([list(map(operator.mul, row, chain)) for row in rows])
    return result


def _db(value):
    return 10 * math.log10(value.real ** 2 + value.imag ** 2 + SILENCE)


def _levels(layout, settings, bands, freqs):
    """The level in dB as [seat][frequency]."""
    totals = [[0j] * len(freqs) for _ in layout.seats]
    for rows, setting in zip(_sources(layout, freqs), settings):
        drive = [_drive(setting, freq) for freq in freqs]
        totals = [[old + value * factor for old, value, factor in zip(total, row, drive)]
                  for total, row in zip(totals, rows)]
    shared = [math.prod((_peaking(band, freq) for band in bands), start=1.0 + 0j) for freq in freqs]
    return [[_db(value * factor) for value, factor in zip(total, shared)] for total in totals]


def _measure(levels):
    """(variance between the seats, ripple of their mean, mean level) of levels as [seat][frequency]."""
    seats, columns = len(levels), list(zip(*levels))
    means = [sum(column) / seats for column in columns]
    variance = sum(sum([(value - mean) ** 2 for value in column])
                   for column, mean in zip(columns, means)) / (seats * len(columns))
    return variance, max(means) - min(means), sum(means) / len(means)


def _tidy(value, digits=3):
    return round(value, digits) + 0.0       # no -0.0


def _metrics(levels):
    variance, ripple, mean = _measure(levels)
    return {'seat_variance_db2': _tidy(variance), 'seat_std_db': _tidy(math.sqrt(variance)), 'ripple_db': _tidy(ripple),
            'worst_seat_ripple_db': _tidy(max(max(row) - min(row) for row in levels)), 'mean_level_db': _tidy(mean)}


def seat_levels(layout, settings=None, shared_eq=(), freqs_hz=None):
    """The level of the whole array at every seat: {'freqs_hz', 'seats': [{'name', 'levels_db'}]}."""
    layout = _parse(layout)
    settings, bands = _parse_settings(settings, layout), _parse_eq(shared_eq)
    freqs = BAND_FREQS_HZ if freqs_hz is None else tuple(
        _number(freq, f'freqs_hz[{index}]', RESPONSE_HZ, ' Hz')
        for index, freq in enumerate(_list(freqs_hz, 'freqs_hz', (1, MAX_FREQUENCIES))))
    return {'freqs_hz': list(freqs), 'seats': [
        {'name': name, 'levels_db': [_tidy(value) for value in row]}
        for (name, _), row in zip(layout.seats, _levels(layout, settings, bands, freqs))]}


def evaluate_layout(layout, settings=None, shared_eq=()):
    """The metrics from 25 to 100 Hz without a search.

    ``seat_variance_db2``     variance of the level between the seats, averaged over the frequencies
    ``seat_std_db``           its square root
    ``ripple_db``             highest minus lowest point of the average response of all seats
    ``worst_seat_ripple_db``  the same for the seat where it is largest
    ``mean_level_db``         average level; 0 dB is one sub in the free field at 1 m
    """
    layout = _parse(layout)
    return _metrics(_levels(layout, _parse_settings(settings, layout), _parse_eq(shared_eq), BAND_FREQS_HZ))


# ---- search --------------------------------------------------------------------------------------
class _Search:
    """Coordinate search in whole steps. A state is a tuple of (delay steps, polarity, trim steps) per sub."""

    def __init__(self, layout, freqs):
        self.freqs, self.seats = freqs, len(layout.seats)
        self.sources = [[value for row in rows for value in row] for rows in _sources(layout, freqs)]
        self.delayed = {}
        self.neutral = ((0, 1, 0),) * len(layout.subs)
        self.base = self.measure(self.total(self.neutral))

    def contribution(self, sub, part):
        delay, polarity, trim = part
        if (sub, delay) not in self.delayed:
            turns = [cmath.exp(-2j * math.pi * freq * delay * DELAY_STEP_MS / 1000) for freq in self.freqs]
            self.delayed[sub, delay] = list(map(operator.mul, self.sources[sub], turns * self.seats))
        factor = polarity * 10 ** (-trim * TRIM_STEP_DB / 20)
        return [value * factor for value in self.delayed[sub, delay]]

    def total(self, state, leave=None):
        parts = [self.contribution(sub, part) for sub, part in enumerate(state) if sub != leave]
        return [sum(values) for values in zip(*parts)]

    def measure(self, total):
        levels, count = [_db(value) for value in total], len(self.freqs)
        return _measure([levels[start:start + count] for start in range(0, len(levels), count)])

    def cost(self, total, state):
        variance, ripple, level = self.measure(total)
        return (math.sqrt(variance) + RIPPLE_COST * ripple + LOSS_COST * max(self.base[2] - level, 0.0)
                + TRIM_COST * TRIM_STEP_DB * sum(trim for _, _, trim in state)
                + DELAY_COST * DELAY_STEP_MS * max(delay for delay, _, _ in state))

    def descend(self, state, moves, rounds=4):
        """(cost, state) after changing one sub at a time. The first of equal ones wins."""
        best = self.cost(self.total(state), state)
        for _ in range(rounds):
            before = best
            for sub in range(len(state)):
                rest = self.total(state, sub)
                for move in moves:
                    for part in move(*state[sub]):
                        trial = (*state[:sub], part, *state[sub + 1:])
                        cost = self.cost(list(map(operator.add, rest, self.contribution(sub, part))), trial)
                        if cost < best - 1e-9:
                            best, state = cost, trial
            state = _normal(state)
            best = self.cost(self.total(state), state)
            if best > before - 1e-4:
                break
        return best, state


def _normal(state):
    """The same array with the earliest sub at 0 ms, the loudest at 0 dB and the first with normal polarity."""
    first, loudest = min(part[0] for part in state), min(part[2] for part in state)
    return tuple((delay - first, polarity * state[0][1], trim - loudest) for delay, polarity, trim in state)


def _coarse_place(_, __, trim):
    return [(delay, polarity, trim) for polarity in (1, -1) for delay in range(0, DELAY_STEPS + 1, 10)]


def _coarse_trim(delay, polarity, _):
    return [(delay, polarity, trim) for trim in range(0, TRIM_STEPS + 1, 6)]


def _fine_delay(delay, polarity, trim):
    return [(moved, polarity, trim) for step in (5, 2, 1) for moved in (delay - step, delay + step)
            if 0 <= moved <= DELAY_STEPS]


def _fine_trim(delay, polarity, trim):
    return [(delay, polarity, moved) for step in (4, 2, 1) for moved in (trim - step, trim + step)
            if 0 <= moved <= TRIM_STEPS] + [(delay, -polarity, trim)]


def _starts(layout):
    """Where the search begins: every polarity, without delay and with the same arrival at the middle of the seats, and
    a wave along the length and the width, which the inverted and delayed subs at the far wall take up."""
    def steps(distance):
        return min(round(distance / SPEED_OF_SOUND_MPS * 1000 / DELAY_STEP_MS), DELAY_STEPS)

    places, count = [sub.position_m for sub in layout.subs], len(layout.subs)
    middle = [sum(position[axis] for _, position in layout.seats) / len(layout.seats) for axis in range(3)]
    reach = [math.dist(place, middle) for place in places]
    starts = [tuple((delay, sign, 0) for delay, sign in zip(delays, (1, *signs)))
              for delays in ([0] * count, [steps(max(reach) - distance) for distance in reach])
              for signs in itertools.product((1, -1), repeat=count - 1)]
    for axis in (0, 1):
        along = [place[axis] for place in places]
        low, high = min(along), max(along)
        if high - low >= layout.dimensions_m[axis] / 2:
            for near, far in ((low, high), (high, low)):
                starts.append(_normal(tuple((steps(abs(at - near)), -1 if abs(at - far) < abs(at - near) else 1, 0)
                                            for at in along)))
    return list(dict.fromkeys(starts))


@functools.lru_cache(maxsize=32)
def _best_settings(layout):
    """The best settings; the neutral ones if nothing has less variance and no more ripple over the whole band."""
    coarse, fine = _Search(layout, BAND_FREQS_HZ[::3]), _Search(layout, BAND_FREQS_HZ)
    ranked = sorted((coarse.cost(coarse.total(state), state), state) for state in _starts(layout))
    found = {coarse.descend(state, (_coarse_place, _coarse_trim))[1] for _, state in ranked[:2 * KEPT_STARTS]}
    ranked = sorted((fine.cost(fine.total(state), state), state) for state in found)[:KEPT_STARTS]
    for _, state in sorted(fine.descend(state, (_fine_delay, _fine_trim)) for _, state in ranked):
        variance, ripple, _ = fine.measure(fine.total(state))
        if variance < fine.base[0] and ripple <= fine.base[1]:
            return tuple(_Setting(_tidy(delay * DELAY_STEP_MS), polarity, _tidy(-trim * TRIM_STEP_DB))
                         for delay, polarity, trim in state)
    return (_Setting(),) * len(layout.subs)


# ---- shared EQ -----------------------------------------------------------------------------------
def _smoothed(levels, freqs):
    """The power average of all seats, smoothed over 1/6 octave, in dB."""
    power = [sum(10 ** (value / 10) for value in column) / len(column) for column in zip(*levels)]
    reach, result = 2 ** (SMOOTHING_OCTAVES / 2), []
    for freq in freqs:
        near = [value for value, other in zip(power, freqs) if freq / reach <= other <= freq * reach]
        result.append(10 * math.log10(sum(near) / len(near)))
    return result


@functools.lru_cache(maxsize=32)
def _best_eq(layout, settings, count):
    """Peaking cuts for what stands out of the median of the smoothed average. A cut that raises the ripple is left out,
    and one that digs into a dip costs as much as the peak it lowers."""
    freqs, bands = BAND_FREQS_HZ, []
    levels = _levels(layout, settings, (), freqs)
    curve = _smoothed(levels, freqs)
    target = statistics.median(curve)
    excess, ripple = [value - target for value in curve], _measure(levels)[1]
    dips = [min(value, 0.0) for value in excess]

    def cost(values):
        return sum(value ** 2 if value > 0 else (value - dip) ** 2 if value < dip else 0.0
                   for value, dip in zip(values, dips))

    while len(bands) < count:
        peak = max(excess)
        if peak < EQ_THRESHOLD_DB:
            break
        best = cost(excess) * 0.95, None, None      # a band has to be worth it
        for share, q in itertools.product(EQ_SHARES, EQ_Q_CHOICES):
            gain = -round(2 * min(peak * share, EQ_MAX_CUT_DB)) / 2
            band = _Band(freqs[excess.index(peak)], gain, q)
            trial = [value + _db(_peaking(band, freq)) for value, freq in zip(excess, freqs)]
            if gain < 0 and cost(trial) < best[0] - 1e-9 \
                    and _measure(_levels(layout, settings, (*bands, band), freqs))[1] <= ripple:
                best = cost(trial), band, trial
        if best[1] is None:
            break
        bands.append(best[1])
        excess, ripple = best[2], _measure(_levels(layout, settings, tuple(bands), freqs))[1]
    return tuple(sorted(bands, key=lambda band: band.freq_hz))


# ---- modes ---------------------------------------------------------------------------------------
def _excitation(layout, settings, freq, indices):
    """How much the array drives a mode, in dB; 0 dB is all subs in an antinode with the same phase."""
    total = sum(_shape(indices, layout.dimensions_m, sub.position_m) * _highpass(sub.hpf_hz, freq) * _drive(setting, freq)
                for sub, setting in zip(layout.subs, settings))
    return _tidy(max(20 * math.log10(max(abs(total) / len(layout.subs), 1e-12)), -60.0), 2)


def modal_excitation(layout, settings=None):
    """The axial and tangential modes from 20 to 120 Hz with how much the array drives each, before and after ``settings``.

    ``before_db`` and ``after_db`` are 0 dB if all subs are in an antinode and in phase, and end at -60 dB.
    """
    layout = _parse(layout)
    settings, neutral = _parse_settings(settings, layout), _parse_settings(None, layout)
    result = []
    for freq, indices in _reported_modes(layout.dimensions_m):
        before, after = (_excitation(layout, values, freq, indices) for values in (neutral, settings))
        result.append({'freq_hz': _tidy(freq), 'indices': list(indices), 'kind': _kind(indices), 'before_db': before,
                       'after_db': after, 'change_db': _tidy(after - before, 2)})
    return result


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(layout, settings, shared_eq=()):
    """A CamillaDSP 4.1 configuration as a dict, with one output per sub in the order of the layout.

    The two device names are placeholders. The result went through ``verify_config``.
    """
    parsed = _parse(layout)
    if settings is None:
        raise ModalEngineError('settings: must be given, one for each sub')
    settings, bands = _parse_settings(settings, parsed), _parse_eq(shared_eq)
    count, filters, shared, steps = len(parsed.subs), {}, [], []
    for index, band in enumerate(bands):
        shared.append(f'shared_cut_{index + 1}')
        filters[shared[-1]] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': _tidy(band.freq_hz, 6), 'q': _tidy(band.q, 6), 'gain': _tidy(band.gain_db, 6)}}
    if parsed.crossover_hz is not None:
        shared.append('sub_lowpass')
        filters['sub_lowpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'LinkwitzRileyLowpass', 'freq': _tidy(parsed.crossover_hz, 6), 'order': 4}}
    for index, (sub, setting) in enumerate(zip(parsed.subs, settings)):
        prefix = f'sub_{index + 1}'
        filters[f'{prefix}_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': sub.hpf_hz, 'order': SUBSONIC_ORDER}}
        filters[f'{prefix}_trim'] = {'type': 'Gain', 'parameters': {
            'gain': _tidy(setting.trim_db, 6), 'inverted': setting.polarity < 0, 'mute': False}}
        filters[f'{prefix}_delay'] = {'type': 'Delay', 'parameters': {
            'delay': _tidy(setting.delay_ms, 6), 'unit': 'ms', 'subsample': True}}
        steps.append({'type': 'Filter', 'channels': [index], 'names': [
            f'{prefix}_subsonic', *shared, f'{prefix}_trim', f'{prefix}_delay', 'sub_limiter']})
    filters['sub_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _tidy(parsed.limiter_dbfs, 6), 'soft_clip': False}}
    config = {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'stereo_to_subs': {
            'channels': {'in': 2, 'out': count}, 'labels': [sub.name for sub in parsed.subs],
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': MONO_LEG_DB, 'inverted': False}
                                                    for channel in (0, 1)]} for index in range(count)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_subs'}, *steps]}
    found = _verify(parsed, config)
    if not found['ok']:                     # fail closed: what cannot be verified is not given out
        raise ModalEngineError('unsafe configuration: ' + ' '.join(found['violations']), 'unsafe_config')
    return config


def _filter_trouble(name, spec):
    """Why a filter is not one that this engine makes, or None. Only for filters that the linter could read."""
    kind, values = spec['type'], spec.get('parameters') or {}
    if (kind, values.get('type') if kind in ('Biquad', 'BiquadCombo') else None) not in (
            ('Biquad', 'Peaking'), ('BiquadCombo', 'ButterworthHighpass'), ('BiquadCombo', 'LinkwitzRileyLowpass'),
            ('Gain', None), ('Delay', None), ('Limiter', None)):
        return f'Filter {name} is of a kind that this engine does not make, so it is not verified.'
    if (values.get('scale') or 'dB') != 'dB':       # a linear gain of -1.1 is a boost with a minus sign
        return f'Filter {name}: the gain must be in dB.'
    low, high = TRIM_DB if kind == 'Gain' else EQ_GAIN_DB
    if not low <= (values.get('gain') or 0.0) <= high:
        return f'Filter {name}: the gain must be from {low:g} to {high:g} dB.'
    if kind == 'Gain' and values.get('mute'):
        return f'Filter {name} mutes its output, which is not a trim.'
    if kind == 'Limiter' and not LIMITER_DBFS[0] <= (values.get('clip_limit') or 0.0) <= LIMITER_DBFS[1]:
        return f'Filter {name}: the limiter must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.'
    if values.get('type') == 'ButterworthHighpass' and values['order'] < SUBSONIC_ORDER:
        return f'Filter {name}: a high-pass must have an order of {SUBSONIC_ORDER} or more.'
    return None


def _in_trim_limits(gain_db):
    return TRIM_DB[0] - 1e-6 <= gain_db <= TRIM_DB[1] + 1e-6      # a sum has rounding errors


def _mixer_troubles(name, spec):
    """What is wrong with the level of a mixer. A boost here would hide behind a trim, where the linter allows it."""
    found = []
    for row in spec['mapping']:
        label, sources = f"Mixer {name}, output {row['dest']}", row['sources']
        if any((source.get('scale') or 'dB') != 'dB' for source in sources):
            found.append(f'{label}: the gain of a source must be in dB.')
            continue
        if any(not (source.get('gain') or 0.0) <= 0 for source in sources):
            found.append(f'{label}: a source has a gain above 0 dB.')
            continue
        # The same signal on all sources adds up, whatever their polarity: the worst case.
        total = sum(10 ** ((source.get('gain') or 0.0) / 20) for source in sources
                    if not source.get('mute') and not row.get('mute'))
        if not _in_trim_limits(20 * math.log10(max(total, 1e-12))):
            found.append(f'{label}: the sources must add up to {TRIM_DB[0]:g} to {TRIM_DB[1]:g} dB.')
    return found


def _verify(layout, config):
    # The linter takes one port tuning at a time.
    tunings = {}
    for index, sub in enumerate(layout.subs):
        if sub.enclosure == 'ported':
            tunings.setdefault(sub.fb_hz, []).append(index)
    reports = [lint_dsp_config(config, ported_sub_channels=indexes, port_tuning_hz=tuning)
               for tuning, indexes in tunings.items()] or [lint_dsp_config(config)]
    violations, warnings = ([*dict.fromkeys(text for report in reports for text in report[key])]
                            for key in ('violations', 'warnings'))
    if not violations:                      # the rest relies on a structure that the linter could read
        violations = _own_checks(layout, config, reports[0]['channels'])
    return {'ok': not violations, 'violations': violations, 'warnings': warnings}


def _own_checks(layout, config, channels):
    """The limits of this module that are stricter than those of the linter."""
    if 'pipeline' not in config:            # the linter also reads {'config': ...}
        return ['Give the configuration itself, not an object around it.']
    found, filters = [], config['filters']
    limit = config['devices'].get('volume_limit') if isinstance(config.get('devices'), dict) else None
    if type(limit) not in (int, float) or not limit <= 0:
        found.append('devices.volume_limit must be 0 dB or below: without it, the volume can boost.')
    if config.get('processors') or any(step.get('type') == 'Processor' for step in config['pipeline']):
        found.append('Processors, such as a Compressor, are not allowed.')
    found += [text for name, spec in filters.items() if (text := _filter_trouble(name, spec))]
    found += [text for name, spec in (config.get('mixers') or {}).items() for text in _mixer_troubles(name, spec)]
    if [channel['channel'] for channel in channels] != list(range(len(layout.subs))):
        return [*found, f'There must be exactly {len(layout.subs)} outputs, one for each sub.']
    for sub, channel in zip(layout.subs, channels):
        if filters[channel['filters'][-1]]['type'] != 'Limiter':
            found.append(f'{sub.name}: the limiter must be the last filter.')
        if not _in_trim_limits(sum(filters[name]['parameters']['gain'] for name in channel['filters']
                                   if filters[name]['type'] == 'Gain')):
            found.append(f'{sub.name}: its trims must add up to {TRIM_DB[0]:g} to {TRIM_DB[1]:g} dB.')
        if sum(filters[name]['type'] == 'Biquad' for name in channel['filters']) > MAX_EQ_BANDS:
            found.append(f'{sub.name}: more than {MAX_EQ_BANDS} cuts.')
        if channel['limiter_ceiling_db'] > LIMITER_DBFS[1]:     # after mixing two limited channels
            found.append(f'{sub.name}: the ceiling is above {LIMITER_DBFS[1]:g} dBFS.')
        # The lowest one of all ways to this output, and 0 if one way has none. The linter rounds it to 0.0001.
        if (channel['highpass_hz'] or 0.0) < sub.floor_hz - 1e-4:
            found.append(f'{sub.name}: needs a high-pass at {sub.floor_hz:g} Hz or above.')
        if channel['delay_ms'] > DELAY_MS[1]:
            found.append(f'{sub.name}: the delay is above {DELAY_MS[1]:g} ms.')
    return found


def verify_config(layout, config):
    """Check a configuration for this layout, for example after an edit: {'ok', 'violations', 'warnings'}.

    It has to pass ``dsp_linter`` and the limits of this module. What is wrong with ``config`` is a violation and never an
    exception; only an unusable layout raises. It has to have exactly one output per sub, so run this before the main
    speakers are added.
    """
    layout = _parse(layout)
    try:
        return _verify(layout, config)
    except Exception as error:              # fail closed: an input nobody thought of is unsafe, not a crash
        return {'ok': False, 'warnings': [],
                'violations': [f'The configuration could not be verified ({type(error).__name__}).']}


def emit_camilladsp_yaml(layout, settings, shared_eq=()):
    """The YAML text of ``build_camilladsp_config``, with notes for the reader."""
    config, parsed = build_camilladsp_config(layout, settings, shared_eq), _parse(layout)
    notes = [f'Subwoofer array: {parsed.name}',
             *(f'  Output {index}: {sub.name} ({sub.enclosure}), high-pass {sub.hpf_hz:g} Hz'
               for index, sub in enumerate(parsed.subs)),
             *(f"{flag['code']}: {flag['message']}" for flag in _hpf_flags(parsed)),
             'Replace both device names, and set the format and channel counts of your interface.',
             'Only the subs are routed here. Run verify_config before you add the main speakers with their own crossover',
             'and limiter: it only knows the subs. After that, leave the outputs of the subs as they are.',
             *([] if parsed.crossover_hz is not None else ['The subs have no low-pass here: add that of your crossover.']),
             'Never boost, and never remove the limiter or a high-pass.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


# ---- report --------------------------------------------------------------------------------------
def _flag(code, message, sub=None):
    return {'code': code, 'sub': sub, 'message': message}


def _hpf_flags(layout):
    flags = []
    for sub in layout.subs:
        if sub.stated_hpf_hz is None and sub.enclosure == 'ported':
            flags.append(_flag('SUBSONIC_HPF_ADDED', f'{sub.name} is ported and had no subsonic high-pass; one at '
                               f'{sub.hpf_hz:g} Hz was added.', sub.name))
        elif sub.stated_hpf_hz is not None and sub.stated_hpf_hz < sub.floor_hz:
            flags.append(_flag('SUBSONIC_HPF_RAISED', f'The high-pass of {sub.name} was raised from '
                               f'{sub.stated_hpf_hz:g} to {sub.hpf_hz:g} Hz, the lowest that is safe.', sub.name))
    return flags


def optimize_layout(layout, max_eq_bands=DEFAULT_EQ_BANDS):
    """The whole plan for a layout, which is a dict or the name of a preset, as a dict that can be written as JSON.

    ``metrics`` has the array ``before`` without any setting, ``aligned`` with delay, polarity and trim, and ``after`` with
    the shared EQ too. ``settings`` and ``shared_eq`` can be given to the other functions as they are.
    """
    parsed, count = _parse(layout), _band_count(max_eq_bands)
    best = _best_settings(parsed)
    bands = [dataclasses.asdict(band) for band in _best_eq(parsed, best, count)]
    settings = [{'name': sub.name, **dataclasses.asdict(setting)} for sub, setting in zip(parsed.subs, best)]
    metrics = {'before': evaluate_layout(layout), 'aligned': evaluate_layout(layout, settings),
               'after': evaluate_layout(layout, settings, bands)}
    flags, loss = _hpf_flags(parsed), metrics['before']['mean_level_db'] - metrics['after']['mean_level_db']
    if best == (_Setting(),) * len(best):
        flags.append(_flag('NO_BETTER_ALIGNMENT', 'No delay, polarity or trim was better than none: move a sub instead.'))
    if loss > LEVEL_LOSS_FLAG_DB:
        flags.append(_flag('LEVEL_LOSS', f'The bass is {loss:.1f} dB quieter on average. Do not make up for it with a '
                           'boost.'))
    config = build_camilladsp_config(layout, settings, bands)
    lint = _verify(parsed, config)
    return {
        'schema_version': SCHEMA_VERSION, 'report': 'multi_sub_modal_plan', 'applied': False, 'live_sound_changed': False,
        'ok': True, 'name': parsed.name, 'dimensions_m': list(parsed.dimensions_m), 'rt60_s': parsed.rt60_s,
        'band_hz': [BAND_FREQS_HZ[0], BAND_FREQS_HZ[-1]],
        'subs': [{'name': sub.name, 'position_m': list(sub.position_m), 'enclosure': sub.enclosure, 'fb_hz': sub.fb_hz,
                  'subsonic_floor_hz': _tidy(sub.floor_hz, 6), 'subsonic_hpf_hz': sub.hpf_hz} for sub in parsed.subs],
        'seats': [{'name': name, 'position_m': list(position)} for name, position in parsed.seats],
        'settings': settings, 'shared_eq': bands, 'metrics': metrics, 'modes': modal_excitation(layout, settings),
        'safety': {'limiter_dbfs': parsed.limiter_dbfs, 'delay_limits_ms': list(DELAY_MS),
                   'trim_limits_db': list(TRIM_DB), 'cut_only': True, 'flags': flags},
        'camilladsp': {'config': config, 'yaml': emit_camilladsp_yaml(layout, settings, bands), 'lint': lint},
        'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
def _sub(name, *position, **more):
    return {'name': name, 'position_m': list(position), 'enclosure': 'sealed', **more}


def _seats(**places):
    return [{'name': name, 'position_m': list(position)} for name, position in places.items()]


PRESETS = {
    'dual_opposed_midwall': {
        'description': 'Two sealed subs halfway along the opposite side walls of a two-car garage',
        'dimensions_m': [6.0, 5.5, 2.6], 'rt60_s': 0.5,
        'subs': [_sub('left_wall', 3.0, 0.3, 0.3), _sub('right_wall', 3.0, 5.2, 0.3)],
        'seats': _seats(workbench=(5.2, 1.4, 1.5), center_bay=(3.2, 2.6, 1.5), patio_doorway=(0.6, 4.2, 1.6)),
        'crossover_hz': 100.0},
    'front_corner_rear_diagonal': {
        'description': 'Two sealed subs in a front corner and the rear corner diagonal to it',
        'dimensions_m': [6.4, 5.0, 2.7], 'rt60_s': 0.5,
        'subs': [_sub('front_corner', 0.3, 0.3, 0.3), _sub('rear_diagonal', 6.1, 4.7, 0.3)],
        'seats': _seats(workbench=(5.4, 1.2, 1.5), center_bay=(3.4, 2.3, 1.5), patio_doorway=(0.7, 3.8, 1.6)),
        'crossover_hz': 100.0},
    'four_corner_bay': {
        'description': 'Four sealed subs in all corners around the workbench and the vehicle bay',
        'dimensions_m': [7.2, 6.0, 2.8], 'rt60_s': 0.5,
        'subs': [_sub('front_left', 0.3, 0.3, 0.3), _sub('front_right', 0.3, 5.7, 0.3),
                 _sub('rear_left', 6.9, 0.3, 0.3), _sub('rear_right', 6.9, 5.7, 0.3)],
        'seats': _seats(workbench=(6.0, 1.3, 1.5), center_bay=(3.8, 2.8, 1.5), vehicle_bay=(2.4, 4.0, 1.2),
                        patio_doorway=(0.8, 1.6, 1.6)),
        'crossover_hz': 100.0},
    'ported_corners_sealed_rear': {
        'description': 'Two ported subs in the front corners, tuned to 32 Hz, and a sealed one at the rear wall',
        'dimensions_m': [6.6, 5.4, 2.6], 'rt60_s': 0.6,
        'subs': [_sub('front_left', 0.4, 0.4, 0.4, enclosure='ported', fb_hz=32.0),
                 _sub('front_right', 0.4, 5.0, 0.4, enclosure='ported', fb_hz=32.0),
                 _sub('rear_wall', 6.2, 2.4, 0.3)],
        'seats': _seats(workbench=(5.4, 1.3, 1.5), center_bay=(3.4, 2.9, 1.5), patio_doorway=(1.0, 3.9, 1.6)),
        'crossover_hz': 90.0, 'limiter_dbfs': -3.0},
}


def preset_layout(name):
    """A preset as a layout; a copy that can be changed."""
    if not isinstance(name, str) or name not in PRESETS:
        raise ModalEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    values = copy.deepcopy(PRESETS[name])
    del values['description']
    return {'name': name, **values}


def list_presets():
    return [{'name': name, 'description': values['description'], 'subs': len(values['subs']),
             'seats': len(values['seats'])} for name, values in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
_ROWS = {'seat_variance_db2': 'Seat variance, dB^2', 'seat_std_db': 'Seat deviation, dB', 'ripple_db': 'Ripple, dB',
         'worst_seat_ripple_db': 'Ripple, worst seat, dB', 'mean_level_db': 'Mean level, dB'}
SHOWN_MODES = 6


def format_report(report):
    """A plan of ``optimize_layout`` for people, with the configuration at its end."""
    metrics, corners = report['metrics'], {sub['name']: sub['subsonic_hpf_hz'] for sub in report['subs']}
    lines = [f"{report['name']}: {len(report['subs'])} subs, {len(report['seats'])} seats, 25 to 100 Hz",
             f"  {'':<24}" + ''.join(f'{title:>10}' for title in metrics),
             *(f'  {title:<24}' + ''.join(f'{column[key]:>10.2f}' for column in metrics.values())
               for key, title in _ROWS.items()),
             '  Settings:                delay   polarity       trim   high-pass',
             *(f"    {item['name']:<18} {item['delay_ms']:>5.1f} ms   {'inverted' if item['polarity'] < 0 else 'normal':<8}"
               f"  {item['trim_db']:>6.1f} dB   {corners[item['name']]:>6.1f} Hz" for item in report['settings']),
             '  Shared cuts:' + ('' if report['shared_eq'] else ' none'),
             *(f"    {band['freq_hz']:>5.1f} Hz  {band['gain_db']:>5.1f} dB  Q {band['q']:g}" for band in report['shared_eq'])]
    modes = sorted(report['modes'], key=lambda mode: mode['change_db'])
    less, more = (sum(1 for mode in modes if sign * mode['change_db'] > 0) for sign in (-1, 1))
    modes = modes[:SHOWN_MODES]
    lines += [f"  Room modes: {less} of {len(report['modes'])} are driven less, {more} more.",
              '    Largest reductions:              before     after',
              *(f"    {mode['freq_hz']:>6.1f} Hz {str(tuple(mode['indices'])):<10} {mode['kind']:<10}"
                f"{mode['before_db']:>6.1f} dB {mode['after_db']:>6.1f} dB" for mode in modes if mode['change_db'] < 0),
              '  Safety:', *(f"    [{flag['code']}] {flag['message']}" for flag in report['safety']['flags']),
              f"    [OK] Cuts only, delays from 0 to 20 ms, limiter at {report['safety']['limiter_dbfs']:g} dBFS on every "
              'output.', '    [OK] dsp_linter: no violation.', f"  {report['safety_note']}", '',
              report['camilladsp']['yaml'].rstrip('\n')]
    return '\n'.join(lines)


def _emit(text, stream):
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:                 # the reader, like head, has stopped
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", sys.stderr)
        sys.exit(2)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.multi_sub_modal_engine', allow_abbrev=False,
        description='Delay, polarity, trim and shared cuts for 2 to 4 subs in a rectangular garage. Read-only.',
        epilog='Exit status: 0 for a plan, 2 for invalid values or arguments.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--layout', metavar='PATH', help='JSON file with your own layout')
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--limiter-dbfs', type=float, metavar='DBFS', help='limiter ceiling, -12 to -0.1')
    parser.add_argument('--max-eq-bands', type=int, default=DEFAULT_EQ_BANDS, metavar='N',
                        help=f'shared cuts, 0 to {MAX_EQ_BANDS} (default {DEFAULT_EQ_BANDS})')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print the plan as JSON')
    form.add_argument('--yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _load(path):
    """The layout in a regular JSON file. A field that is given twice is refused: the last one would win unnoticed."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:     # does not wait for a pipe
            regular = stat.S_ISREG(os.fstat(stream.fileno()).st_mode)
            data = stream.read(MAX_INPUT_BYTES + 1) if regular else b''
    except OSError as error:
        raise ModalEngineError(f"layout: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except ValueError:                      # a null byte in the path
        raise ModalEngineError('layout: not a usable path', 'invalid_file') from None
    if not regular:
        raise ModalEngineError('layout: not a regular file', 'file_unreadable')
    try:
        layout = parse_json_input(data)     # has the same limit of size
    except MultisubEngineError as error:
        raise ModalEngineError(f"layout: {str(error).removeprefix('input: ')}", 'invalid_file') from None
    if not isinstance(layout, dict):        # a text would be taken for the name of a preset
        raise ModalEngineError('layout: must be a JSON object')
    return layout


def main(argv=None):
    """Run the command line. Returns 0 for a plan and 2 for values that were refused."""
    options = _parser().parse_args(argv)
    try:
        if options.list_presets:
            presets = list_presets()
            text = json.dumps({'schema_version': SCHEMA_VERSION, 'presets': presets}, indent=2) if options.json else \
                '\n'.join(f"{item['name']:<28} {item['subs']} subs, {item['seats']} seats. {item['description']}"
                          for item in presets)
        else:
            layout = preset_layout(options.preset) if options.preset is not None else _load(options.layout)
            if options.limiter_dbfs is not None:
                layout['limiter_dbfs'] = options.limiter_dbfs
            report = optimize_layout(layout, options.max_eq_bands)
            text = json.dumps(report, indent=2, allow_nan=False) if options.json else \
                report['camilladsp']['yaml'].rstrip('\n') if options.yaml else format_report(report)
    except ModalEngineError as error:
        if options.json:
            _emit(json.dumps({'ok': False, 'error': error_payload(error)}, indent=2), sys.stdout)
        _emit(f'error: {error.message}', sys.stderr)
        return 2
    _emit(text, sys.stdout)
    return 0


if __name__ == '__main__':
    sys.exit(main())
