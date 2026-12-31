"""Delay, polarity and cut-only trim of 2 to 4 subwoofers for even bass over 1 to 6 seats (stdlib only).

The model is a complex sum of the modes of a rectangular room, for sub ``s`` and seat ``r``:

    H_sr(f) = exp(-j 2 pi f d_sr / c) * sum over modes n of  shape_n(s) shape_n(r) / (f_n^2 - f^2 + j 2 zeta f_n f)
    P_r(f)  = sum over subs of  H_sr(f) * polarity_s * 10^(trim_s / 20) * exp(-j 2 pi f delay_s)

with every mode (nx, ny, nz) of orders 0 to 4 but (0, 0, 0), and shape_n(x, y, z) = cos(nx pi x / L) cos(ny pi y / W)
cos(nz pi z / H). Levels are 20 log10 |P|, relative and not in dB SPL.

The search minimizes, over the band from max(25 Hz, high-pass) to the crossover,

    mean_seat_std_db    the standard deviation between the seats at each frequency, averaged over the band
  + avg_band_std_db     the standard deviation of each seat over the band, averaged over the seats

It uses fixed grids and a fixed order, so the same request always gives the same result. If nothing beats the subs as they
are, they stay as they are. Delays end in 0 to 20 ms with the smallest at 0, and no gain is ever above 0 dB.
Nothing here plays sound, opens a device or applies a setting.

This is not ``multisub_optimizer_engine``, which uses RT60, a uniformity score and other safety inputs.
"""
import argparse
import cmath
import copy
import dataclasses
import itertools
import json
import math
import os
import statistics
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, MONO_LEG_DB, NAME, SAMPLE_RATE_HZ
from .target_curves import TargetCurveError, peaking_response_db, read_json_file

SCHEMA_VERSION = 1

# ---- hard safety limits; no option relaxes them, and both ends are allowed
SUB_COUNT, SEAT_COUNT = (2, 4), (1, 6)
DELAY_MS, TRIM_DB = (0.0, 20.0), (-12.0, 0.0)
CROSSOVER_HZ = (40.0, 200.0)
WALL_MARGIN_M = 0.05
PORTED_HPF_FLOOR_HZ, PORTED_HPF_SHARE = 18.0, 0.75

# ---- input limits and defaults
LENGTH_M, WIDTH_M, HEIGHT_M = (2.5, 25.0), (2.5, 20.0), (2.0, 8.0)
TEMPERATURE_C, DAMPING = (-10.0, 45.0), (0.02, 0.15)
PORT_TUNING_HZ, SUB_HPF_HZ = (10.0, 80.0), (10.0, 80.0)
GRID_STEPS_HZ = (1.0, 2.0)
DEFAULT_SEALED_HPF_HZ = 20.0
MIN_BAND_HZ = 10.0                          # a narrower band says nothing about evenness
MAX_INPUT_BYTES = 256 * 1024

# ---- model and search
GRID_START_HZ, BAND_START_HZ = 20.0, 25.0
MAX_ORDER = 4
SILENCE = 1e-30                             # squared magnitude, for a perfect cancellation
SEARCH_POINTS = 60                          # the search thins a longer band to about this many frequencies
KEPT_STARTS, KEPT_COARSE, MAX_ROUNDS = 8, 3, 6
MIN_GAIN = 1e-9                             # a smaller improvement is a tie, and the earlier candidate stays
# A search state has one (delay, polarity, trim) for each sub, in whole steps of 0.1 ms and 0.25 dB.
DELAY_STEP_MS, TRIM_STEP_DB = 0.1, 0.25
MAX_DELAY_STEPS, MIN_TRIM_STEPS = 200, -48

# ---- peaking trims
MAX_PEAKING, PEAK_EXCESS_DB, SEAT_EXCESS_DB, MAX_CUT_DB = 3, 3.0, 1.5, 6.0
PEAK_Q = (1.0, 8.0)
PEAK_SPACING = 2 ** (1 / 3)                 # cuts closer than 1/3 octave would add up beyond MAX_CUT_DB

IMPROVED_DB = 0.5
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied. Measure the result at every seat.'
_REQUIRED_FIELDS = ('length_m', 'width_m', 'height_m', 'subwoofers', 'seats')
_FORBIDDEN = {'allow_negative_delay': 'a delay is never negative; the subs are shifted together instead',
              'allow_positive_sub_boost': 'a sub is never boosted, only trimmed',
              'allow_boost_nulls': 'a null is a cancellation; a boost only costs headroom and excursion'}
_FIELDS = (*_REQUIRED_FIELDS, 'name', 'temperature_c', 'modal_damping_ratio', 'crossover_hz', 'limiter_db',
           'enclosure_type', 'fb_hz', 'sub_hpf_hz', 'grid_step_hz', *_FORBIDDEN)


class MultiSubOptimizerError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(MultiSubOptimizerError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


@dataclasses.dataclass(frozen=True)
class Place:
    name: str
    x_m: float
    y_m: float
    z_m: float

    @property
    def point(self):
        return self.x_m, self.y_m, self.z_m


@dataclasses.dataclass(frozen=True)
class Settings:
    """What one sub channel does."""
    delay_ms: float = 0.0
    polarity: int = 1
    trim_db: float = 0.0


@dataclasses.dataclass(frozen=True)
class Peaking:
    freq_hz: float
    q: float
    gain_db: float


@dataclasses.dataclass(frozen=True)
class Request:
    """A checked request."""
    name: str
    length_m: float
    width_m: float
    height_m: float
    subwoofers: tuple
    seats: tuple
    temperature_c: float
    modal_damping_ratio: float
    crossover_hz: float
    limiter_db: float
    enclosure_type: str
    fb_hz: object
    sub_hpf_hz: float
    grid_step_hz: float

    @property
    def dimensions(self):
        return self.length_m, self.width_m, self.height_m

    @property
    def band_hz(self):
        return max(BAND_START_HZ, self.sub_hpf_hz), self.crossover_hz


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise UnsafeRequestError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise UnsafeRequestError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value)


def _places(value, field, limits, dimensions):
    if not isinstance(value, (list, tuple)):
        raise MultiSubOptimizerError(f'{field}: must be a list')
    if not limits[0] <= len(value) <= limits[1]:
        raise UnsafeRequestError(f'{field}: must have {limits[0]} to {limits[1]} entries, not {len(value)}')
    places, keys = [], ('name', 'x_m', 'y_m', 'z_m')
    for index, item in enumerate(value):
        label = f'{field}[{index}]'
        if isinstance(item, dict):
            if set(item) != set(keys):
                raise MultiSubOptimizerError(f"{label}: must have exactly {', '.join(keys)}")
            item = [item[key] for key in keys]
        if not isinstance(item, (list, tuple)) or len(item) != 4:
            raise MultiSubOptimizerError(f'{label}: must be (name, x_m, y_m, z_m)')
        name, *point = item
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise MultiSubOptimizerError(f'{label}: name must be 1 to 64 letters, digits, spaces or _.()-')
        places.append(Place(name, *(
            _number(number, f'{label}.{key}', (WALL_MARGIN_M, round(size - WALL_MARGIN_M, 9)))
            for key, number, size in zip(keys[1:], point, dimensions))))
    if len({place.name for place in places}) != len(places):
        raise MultiSubOptimizerError(f'{field}: names must be unique')
    return tuple(places)


def ported_hpf_floor_hz(fb_hz):
    """The lowest subsonic high-pass for a ported sub that is tuned to ``fb_hz``."""
    return max(PORTED_HPF_FLOOR_HZ, PORTED_HPF_SHARE * fb_hz)


def _protection(value):
    """(enclosure, port tuning, high-pass) of a request."""
    enclosure, fb_hz, highpass = value.get('enclosure_type', 'sealed'), value.get('fb_hz'), value.get('sub_hpf_hz')
    if enclosure not in ('sealed', 'ported'):
        raise MultiSubOptimizerError('enclosure_type: must be sealed or ported')
    if highpass is not None:
        highpass = _number(highpass, 'sub_hpf_hz', SUB_HPF_HZ)
    if enclosure == 'sealed':
        if fb_hz is not None:
            raise MultiSubOptimizerError('fb_hz: only a ported enclosure has a port tuning')
        return enclosure, None, DEFAULT_SEALED_HPF_HZ if highpass is None else highpass
    if fb_hz is None:
        raise UnsafeRequestError('fb_hz: a ported enclosure needs its port tuning, for the subsonic high-pass')
    fb_hz = _number(fb_hz, 'fb_hz', PORT_TUNING_HZ)
    floor = ported_hpf_floor_hz(fb_hz)
    if highpass is not None and highpass < floor:
        raise UnsafeRequestError(f'sub_hpf_hz: {highpass:g} Hz is below {floor:g} Hz, the floor for a port at '
                                 f'{fb_hz:g} Hz. The cone is unloaded there')
    return enclosure, fb_hz, floor if highpass is None else highpass


def parse_request(value):
    """A checked Request from a dict or a preset name. A Request is returned as it is."""
    if isinstance(value, Request):
        return value
    if isinstance(value, str):
        value = preset_request(value)
    if not isinstance(value, dict):
        raise MultiSubOptimizerError('request: must be an object or a preset name')
    unknown = [str(key) for key in value if key not in _FIELDS]
    if unknown:
        raise MultiSubOptimizerError(f"request: unknown fields {', '.join(sorted(unknown))}")
    for field, reason in _FORBIDDEN.items():
        if type(value.get(field, False)) is not bool:
            raise MultiSubOptimizerError(f'{field}: must be true or false')
        if value.get(field, False):
            raise UnsafeRequestError(f'{field}: refused, {reason}')
    missing = [field for field in _REQUIRED_FIELDS if field not in value]
    if missing:
        raise MultiSubOptimizerError(f"request: needs {', '.join(missing)}")
    name = value.get('name', 'request')
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise MultiSubOptimizerError('name: must be 1 to 64 letters, digits, spaces or _.()-')
    dimensions = [_number(value[field], field, limits) for field, limits in
                  (('length_m', LENGTH_M), ('width_m', WIDTH_M), ('height_m', HEIGHT_M))]
    subs = _places(value['subwoofers'], 'subwoofers', SUB_COUNT, dimensions)
    seats = _places(value['seats'], 'seats', SEAT_COUNT, dimensions)
    crossover = _number(value.get('crossover_hz', 80.0), 'crossover_hz', CROSSOVER_HZ)
    enclosure, fb_hz, highpass = _protection(value)
    step = _number(value.get('grid_step_hz', 1.0), 'grid_step_hz', GRID_STEPS_HZ)
    if step not in GRID_STEPS_HZ:
        raise MultiSubOptimizerError('grid_step_hz: must be 1 or 2')
    request = Request(
        name, *dimensions, subs, seats,
        _number(value.get('temperature_c', 20.0), 'temperature_c', TEMPERATURE_C),
        _number(value.get('modal_damping_ratio', 0.055), 'modal_damping_ratio', DAMPING), crossover,
        _number(value.get('limiter_db', -1.0), 'limiter_db', LIMITER_DBFS), enclosure, fb_hz, highpass, step)
    if request.band_hz[1] - request.band_hz[0] < MIN_BAND_HZ:
        raise UnsafeRequestError(f'crossover_hz: must be at least {MIN_BAND_HZ:g} Hz above the high-pass')
    return request


def load_request_file(path):
    """The JSON value in a request file."""
    try:
        return read_json_file(path, '--input', MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise MultiSubOptimizerError(str(error), error.code) from None


# ---- room model ----------------------------------------------------------------------------------
def speed_of_sound(temperature_c):
    return 331.3 * math.sqrt(1 + temperature_c / 273.15)


def room_modes(dimensions, speed):
    """((nx, ny, nz), frequency) of the 124 modes, in the order of their indices."""
    return [(indices, speed / 2 * math.sqrt(math.fsum((n / size) ** 2 for n, size in zip(indices, dimensions))))
            for indices in itertools.product(range(MAX_ORDER + 1), repeat=3) if any(indices)]


def mode_shape(indices, dimensions, point):
    return math.prod(math.cos(n * math.pi * place / size) for n, size, place in zip(indices, dimensions, point))


def frequency_grid(request):
    count = int((request.crossover_hz - GRID_START_HZ) / request.grid_step_hz + 1e-9) + 1
    return [GRID_START_HZ + index * request.grid_step_hz for index in range(count)]


def transfer_functions(request, freqs):
    """H[sub][seat][frequency], complex."""
    speed = speed_of_sound(request.temperature_c)
    modes = room_modes(request.dimensions, speed)
    zeta = request.modal_damping_ratio
    resonances = [[1 / (mode ** 2 - freq ** 2 + 2j * zeta * mode * freq) for _, mode in modes] for freq in freqs]

    def shapes(place):
        return [mode_shape(indices, request.dimensions, place.point) for indices, _ in modes]
    seat_shapes, result = [shapes(seat) for seat in request.seats], []
    for sub in request.subwoofers:
        sub_shapes, rows = shapes(sub), []
        for seat, shape in zip(request.seats, seat_shapes):
            weights = [a * b for a, b in zip(sub_shapes, shape)]
            path = -2j * math.pi * math.dist(sub.point, seat.point) / speed
            rows.append([cmath.exp(path * freq) * sum(map(complex.__mul__, map(complex, weights), line))
                         for freq, line in zip(freqs, resonances)])
        result.append(rows)
    return result


def drive(settings, freq):
    """The complex gain that the settings of one sub give it."""
    return settings.polarity * 10 ** (settings.trim_db / 20) * cmath.exp(-2j * math.pi * freq * settings.delay_ms / 1000)


def seat_pressures(transfer, settings, freqs):
    """P[seat][frequency], complex."""
    drives = [[drive(item, freq) for freq in freqs] for item in settings]
    return [[sum(transfer[sub][seat][index] * drives[sub][index] for sub in range(len(settings)))
             for index in range(len(freqs))] for seat in range(len(transfer[0]))]


def level_db(pressure):
    return 10 * math.log10(max(pressure.real ** 2 + pressure.imag ** 2, SILENCE))


# ---- metrics -------------------------------------------------------------------------------------
def compute_metrics(levels):
    """The two terms of the objective and their sum, from levels[seat][frequency] in dB inside the band."""
    seat_std = statistics.fmean(statistics.pstdev(column) for column in zip(*levels))
    band_std = statistics.fmean(statistics.pstdev(row) for row in levels)
    return {'mean_seat_std_db': seat_std, 'avg_band_std_db': band_std, 'objective_db': seat_std + band_std,
            'mean_level_db': statistics.fmean(map(statistics.fmean, levels))}


# ---- search --------------------------------------------------------------------------------------
class _Search:
    """Coordinate descent on a thinned band. Pressures are flat lists, one seat after the other."""

    def __init__(self, transfer, freqs):
        self.freqs, self.points, self.seats = freqs, len(freqs), len(transfer[0])
        self.transfer = [[value for row in sub for value in row] for sub in transfer]
        self.shifted = {}

    def delayed(self, sub, delay):
        key = sub, delay
        if key not in self.shifted:
            turn = -2j * math.pi * delay * DELAY_STEP_MS / 1000
            phases = [cmath.exp(turn * freq) for freq in self.freqs] * self.seats
            self.shifted[key] = [value * phase for value, phase in zip(self.transfer[sub], phases)]
        return self.shifted[key]

    def rest(self, state, without):
        """The pressure of all subs but one."""
        total = [0j] * (self.points * self.seats)
        for sub, (delay, polarity, trim) in enumerate(state):
            if sub != without:
                gain = polarity * 10 ** (trim * TRIM_STEP_DB / 20)
                total = [a + gain * b for a, b in zip(total, self.delayed(sub, delay))]
        return total

    def cost(self, rest, sub, item):
        """The objective, as in compute_metrics but quicker."""
        delay, polarity, trim = item
        gain, log10, sqrt = polarity * 10 ** (trim * TRIM_STEP_DB / 20), math.log10, math.sqrt
        total = [a + gain * b for a, b in zip(rest, self.delayed(sub, delay))]
        levels = [10 * log10(max(value.real ** 2 + value.imag ** 2, SILENCE)) for value in total]
        rows = [levels[start:start + self.points] for start in range(0, len(levels), self.points)]

        def spread(values, count):
            mean = sum(values) / count
            return sqrt(sum([(value - mean) ** 2 for value in values]) / count)
        between = sum([spread(column, self.seats) for column in zip(*rows)]) / self.points
        return between + sum([spread(row, self.points) for row in rows]) / self.seats

    def state_cost(self, state):
        return self.cost(self.rest(state, 0), 0, state[0])

    def descend(self, state, moves):
        """Change one sub at a time until a whole round changes nothing. Returns (cost, state)."""
        state = list(state)
        best = self.state_cost(state)
        for _ in range(MAX_ROUNDS):
            before = best
            for sub in range(len(state)):
                rest = self.rest(state, sub)
                others = [item[0] for index, item in enumerate(state) if index != sub]
                window = max(others) - MAX_DELAY_STEPS, min(others) + MAX_DELAY_STEPS
                for move in moves:
                    # Sub 0 is the reference: only its trim moves.
                    for item in move(state[sub], window, sub == 0):
                        value = self.cost(rest, sub, item)
                        if value < best - MIN_GAIN:
                            best, state[sub] = value, item
            if best > before - 1e-4:
                break
        return best, tuple(state)


def _place_move(reach, step):
    """Both polarities at delays around the present one, or at every allowed delay without ``reach``."""
    def move(item, window, reference):
        if reference:
            return []
        delay, _, trim = item
        low, high = window if reach is None else (max(window[0], delay - reach), min(window[1], delay + reach))
        first = math.ceil((low - delay) / step)
        delays = [delay + index * step for index in range(first, (high - delay) // step + 1)]
        # The smallest change comes first, so that it wins a tie.
        return [(value, polarity, trim) for value in sorted(delays, key=lambda value: (abs(value), value))
                for polarity in (1, -1)]
    return move


def _trim_move(reach, step):
    def move(item, _, __):
        delay, polarity, trim = item
        high = 0 if reach is None else min(0, trim + reach)
        low = MIN_TRIM_STEPS if reach is None else max(MIN_TRIM_STEPS, trim - reach)
        return [(delay, polarity, value) for value in range(high, low - 1, -step)]
    return move


# 2 ms and 1 dB, then 0.5 ms and 0.25 dB, then 0.1 ms and 0.25 dB.
_COARSE = (_place_move(None, 20), _trim_move(None, 4))
_MIDDLE = (_place_move(20, 5), _trim_move(4, 1))
_FINE = (_place_move(5, 1), _trim_move(2, 1))


def _starts(request):
    """Every polarity pattern, without delays and with the arrivals aligned at the middle of the seats."""
    speed = speed_of_sound(request.temperature_c)
    paths = [statistics.fmean(math.dist(sub.point, seat.point) for seat in request.seats)
             for sub in request.subwoofers]
    aligned = [round((paths[0] - path) / speed * 1000 / DELAY_STEP_MS) for path in paths]
    if max(aligned) - min(aligned) > MAX_DELAY_STEPS:
        aligned = [0] * len(paths)
    patterns = list(itertools.product((1, -1), repeat=len(paths) - 1))
    return list(dict.fromkeys(tuple(zip(delays, (1, *pattern), [0] * len(paths)))
                              for delays in ([0] * len(paths), aligned) for pattern in patterns))


def _to_settings(state):
    """Shift the delays so that the smallest is 0, and the trims so that the highest is. Neither changes a metric."""
    first, top = min(item[0] for item in state), max(item[2] for item in state)
    return tuple(Settings(round((delay - first) * DELAY_STEP_MS, 1), polarity, (trim - top) * TRIM_STEP_DB + 0.0)
                 for delay, polarity, trim in state)


def _optimize(request, transfer, freqs):
    """The settings with the lowest objective on the whole band; the neutral ones if nothing beats them."""
    stride = max(1, math.ceil(len(freqs) / SEARCH_POINTS))
    search = _Search([[row[::stride] for row in sub] for sub in transfer], freqs[::stride])
    ranked = sorted((search.state_cost(state), index, state) for index, state in enumerate(_starts(request)))
    kept = [state for _, _, state in ranked[:KEPT_STARTS]]
    neutral = ((0, 1, 0),) * len(request.subwoofers)
    if neutral not in kept:
        kept.append(neutral)
    coarse = sorted({search.descend(state, _COARSE) for state in kept})[:KEPT_COARSE]
    found = [search.descend(search.descend(state, _MIDDLE)[1], _FINE)[1] for _, state in coarse]
    best = (Settings(),) * len(request.subwoofers)
    lowest = _measure(transfer, best, freqs)[1]['objective_db']
    for state in found:
        settings = _to_settings(state)
        value = _measure(transfer, settings, freqs)[1]['objective_db']
        if value < lowest - MIN_GAIN:
            best, lowest = settings, value
    return best


def _measure(transfer, settings, freqs):
    levels = [[level_db(value) for value in row] for row in seat_pressures(transfer, settings, freqs)]
    return levels, compute_metrics(levels)


# ---- peaking trims -------------------------------------------------------------------------------
def design_peaking_trims(levels, freqs):
    """Cuts for the peaks of the seat average that every seat has. Dips are left alone, and nothing is boosted."""
    levels, trims = [list(row) for row in levels], []
    lowest = compute_metrics(levels)['avg_band_std_db']
    while len(trims) < MAX_PEAKING:
        average = [statistics.fmean(column) for column in zip(*levels)]
        reference = statistics.median(average)
        peaks = [(-average[index], index) for index in range(len(freqs))
                 if average[index] >= reference + PEAK_EXCESS_DB
                 and average[index] == max(average[max(0, index - 1):index + 2])
                 and min(row[index] for row in levels) >= reference + SEAT_EXCESS_DB
                 and all(max(freqs[index] / trim.freq_hz, trim.freq_hz / freqs[index]) >= PEAK_SPACING
                         for trim in trims)]
        if not peaks:
            break
        index = min(peaks)[1]
        excess = average[index] - reference
        low = high = index
        while low > 0 and average[low - 1] > reference + excess / 2:
            low -= 1
        while high < len(freqs) - 1 and average[high + 1] > reference + excess / 2:
            high += 1
        width = max(freqs[high] - freqs[low], freqs[1] - freqs[0])
        trim = Peaking(freqs[index], round(min(max(freqs[index] / width, PEAK_Q[0]), PEAK_Q[1]), 2),
                       -round(min(excess, MAX_CUT_DB), 1))
        change = peaking_response_db(freqs, trim.freq_hz, trim.gain_db, trim.q, SAMPLE_RATE_HZ)
        after = [[a + b for a, b in zip(row, change)] for row in levels]
        value = compute_metrics(after)['avg_band_std_db']
        if value > lowest - 0.05:           # not worth a filter
            break
        levels, lowest = after, value
        trims.append(trim)
    return tuple(trims), levels


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _check_output(request, settings, peaking):
    if len(settings) != len(request.subwoofers):
        raise MultiSubOptimizerError('settings: one entry for each sub is needed')
    for index, item in enumerate(settings):
        _number(item.delay_ms, f'settings[{index}].delay_ms', DELAY_MS)
        _number(item.trim_db, f'settings[{index}].trim_db', TRIM_DB)
        if type(item.polarity) is not int or item.polarity not in (1, -1):
            raise MultiSubOptimizerError(f'settings[{index}].polarity: must be 1 or -1')
    for index, item in enumerate(peaking):
        _number(item.freq_hz, f'peaking[{index}].freq_hz', (GRID_START_HZ, CROSSOVER_HZ[1]))
        _number(item.q, f'peaking[{index}].q', PEAK_Q)
        _number(item.gain_db, f'peaking[{index}].gain_db', (-MAX_CUT_DB, 0.0))


def build_camilladsp_config(request, settings, peaking=()):
    """A CamillaDSP configuration as a dict, one output per sub, with the limiter last. Unsafe settings are refused."""
    request = parse_request(request)
    _check_output(request, settings, peaking)
    count = len(request.subwoofers)
    filters = {
        'sub_subsonic': {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': request.sub_hpf_hz, 'order': 4}},
        'sub_lowpass': {'type': 'BiquadCombo', 'parameters': {
            'type': 'LinkwitzRileyLowpass', 'freq': request.crossover_hz, 'order': 4}}}
    for index, item in enumerate(peaking, 1):
        filters[f'sub_peaking_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': item.freq_hz, 'q': item.q, 'gain': item.gain_db}}
    shared, steps = list(filters), []
    for index, item in enumerate(settings):
        names = [f'sub_{index + 1}_gain', f'sub_{index + 1}_delay']
        filters[names[0]] = {'type': 'Gain', 'parameters': {
            'gain': item.trim_db, 'inverted': item.polarity < 0, 'mute': False}}
        filters[names[1]] = {'type': 'Delay', 'parameters': {'delay': item.delay_ms, 'unit': 'ms', 'subsample': True}}
        steps.append({'type': 'Filter', 'channels': [index], 'names': [*shared, *names, 'sub_limiter']})
    filters['sub_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': request.limiter_db, 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                    'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                    'playback': {**device, 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'filters': filters,
        'mixers': {'stereo_to_subs': {
            'channels': {'in': 2, 'out': count}, 'labels': [sub.name for sub in request.subwoofers],
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': MONO_LEG_DB, 'inverted': False}
                                                    for channel in (0, 1)]} for index in range(count)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_subs'}, *steps]}


def lint_config(request, config):
    """What dsp_linter finds: {'verdict', 'violations', 'warnings'}."""
    request = parse_request(request)
    options = {}
    if request.enclosure_type == 'ported':
        options = {'ported_sub_channels': list(range(len(request.subwoofers))), 'port_tuning_hz': request.fb_hz}
    report = lint_dsp_config(config, **options)
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def emit_camilladsp_yaml(request, settings, peaking=()):
    """(YAML text, lint result). The text itself is read back and checked; one with a finding is never returned."""
    request = parse_request(request)
    config = build_camilladsp_config(request, settings, peaking)
    notes = [f'Subwoofer array: {request.name}',
             *(f'  Output {index}  {sub.name} ({request.enclosure_type})'
               for index, sub in enumerate(request.subwoofers)),
             'Replace both device names, and set the format and channel counts of your interface.',
             'Only the subs are routed here: add the main speakers with their own crossover and limiter.',
             'Never boost, and never remove the limiter or the subsonic high-pass.']
    text = '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])
    lint = lint_config(request, parse_emitted_yaml(text))
    if lint['violations'] or lint['warnings']:
        raise UnsafeRequestError('dsp_linter: ' + ' '.join([*lint['violations'], *lint['warnings']]))
    return text, lint


# ---- report --------------------------------------------------------------------------------------
def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


def optimize(request):
    """Optimize a request dict or a preset. Raises MultiSubOptimizerError, or its UnsafeRequestError."""
    request = parse_request(request)
    grid = frequency_grid(request)
    low, high = request.band_hz
    keep = [index for index, freq in enumerate(grid) if low - 1e-9 <= freq <= high + 1e-9]
    freqs, full = [grid[index] for index in keep], transfer_functions(request, grid)
    transfer = [[[row[index] for index in keep] for row in sub] for sub in full]
    neutral = (Settings(),) * len(request.subwoofers)
    settings = _optimize(request, transfer, freqs)
    before = _measure(transfer, neutral, freqs)[1]
    levels, after = _measure(transfer, settings, freqs)
    peaking, trimmed = design_peaking_trims(levels, freqs)
    final = compute_metrics(trimmed)
    text, lint = emit_camilladsp_yaml(request, settings, peaking)
    gain = _tidy(before['mean_seat_std_db'] - after['mean_seat_std_db'])
    cuts = [*(item.trim_db for item in settings), *(item.gain_db for item in peaking)]
    whole = {name: [[_tidy(level_db(value), 2) for value in row] for row in seat_pressures(full, item, grid)]
             for name, item in (('baseline', neutral), ('optimized', settings))}
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False,
        'name': request.name,
        'request': json.loads(json.dumps(dataclasses.asdict(request))),
        'speed_of_sound_mps': _tidy(speed_of_sound(request.temperature_c)), 'band_hz': [low, high],
        'subwoofers': [{'name': sub.name, **dataclasses.asdict(item)}
                       for sub, item in zip(request.subwoofers, settings)],
        'peaking_trims': [dataclasses.asdict(item) for item in peaking],
        'metrics': {
            'baseline_seat_variance_db': _tidy(before['mean_seat_std_db']),
            'optimized_seat_variance_db': _tidy(after['mean_seat_std_db']),
            'variance_improvement_db': gain,
            'baseline_mean_std_db': _tidy(before['avg_band_std_db']),
            'optimized_mean_std_db': _tidy(after['avg_band_std_db']),
            'optimized_mean_std_with_peaking_db': _tidy(final['avg_band_std_db']),
            'baseline_objective_db': _tidy(before['objective_db']),
            'optimized_objective_db': _tidy(after['objective_db']),
            'mean_level_change_db': _tidy(after['mean_level_db'] - before['mean_level_db']),
            'mean_level_change_with_peaking_db': _tidy(final['mean_level_db'] - before['mean_level_db'])},
        'flags': {
            'MULTI_SUB_VARIANCE_IMPROVED': gain >= IMPROVED_DB,
            'POLARITY_INVERSION_BENEFICIAL': any(item.polarity == -1 for item in settings),
            'ASYMMETRIC_DELAY_APPLIED': any(item.delay_ms > 0 for item in settings),
            'PER_SUB_CUT_TRIM_APPLIED': any(item.trim_db < 0 for item in settings),
            'ALL_DELAYS_NON_NEGATIVE_VERIFIED': all(DELAY_MS[0] <= item.delay_ms <= DELAY_MS[1] for item in settings),
            'CUT_ONLY_NO_NULL_BOOST_VERIFIED': all(value <= 0 for value in cuts)},
        'curves': {'frequencies_hz': grid, 'seats': [
            {'name': seat.name, **{f'{name}_db': rows[index] for name, rows in whole.items()}}
            for index, seat in enumerate(request.seats)]},
        'lint': lint, 'yaml': text, 'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
PRESETS = {
    'dual_opposing_midwall_two_seat': ('Two sealed subs at the middle of opposite side walls, two seats', {
        'length_m': 6.4, 'width_m': 5.0, 'height_m': 2.7, 'crossover_hz': 80.0,
        'subwoofers': [('left_midwall', 3.2, 0.3, 0.3), ('right_midwall', 3.2, 4.7, 0.3)],
        'seats': [('workbench', 5.6, 2.0, 1.4), ('barstool', 2.2, 3.6, 1.1)]}),
    'dual_diagonal_corner_three_seat': ('Two sealed subs in diagonal corners, three seats', {
        'length_m': 6.0, 'width_m': 5.5, 'height_m': 2.6, 'crossover_hz': 80.0,
        'subwoofers': [('front_left_corner', 0.3, 0.3, 0.3), ('rear_right_corner', 5.7, 5.2, 0.3)],
        'seats': [('workbench', 5.0, 1.2, 1.4), ('lift_bay', 3.2, 2.9, 1.5), ('barstool', 1.5, 4.0, 1.1)]}),
    'quad_welti_four_corner_workshop': ('Four sealed subs in the corners after Welti, four seats', {
        'length_m': 7.2, 'width_m': 5.8, 'height_m': 2.8, 'crossover_hz': 90.0,
        'subwoofers': [('front_left', 0.3, 0.3, 0.3), ('front_right', 0.3, 5.5, 0.3),
                       ('rear_left', 6.9, 0.3, 0.3), ('rear_right', 6.9, 5.5, 0.3)],
        'seats': [('workbench', 5.9, 1.3, 1.4), ('lift_bay', 3.8, 2.7, 1.5), ('barstool', 2.0, 4.1, 1.1),
                  ('tool_chest', 4.8, 4.6, 1.4)]}),
    'asymmetric_front_rear_ported_subs': ('Two ported subs, front corner and rear wall, port at 28 Hz, three seats', {
        'length_m': 7.6, 'width_m': 4.4, 'height_m': 2.8, 'crossover_hz': 80.0, 'limiter_db': -3.0,
        'enclosure_type': 'ported', 'fb_hz': 28.0,
        'subwoofers': [('front_ported', 0.4, 0.5, 0.4), ('rear_ported', 7.1, 3.0, 0.4)],
        'seats': [('workbench', 6.2, 1.1, 1.4), ('lift_bay', 3.9, 2.3, 1.5), ('barstool', 2.1, 3.3, 1.1)]}),
}
for _name, _base, _flag in (
        ('unsafe_negative_sub_delay', 'dual_opposing_midwall_two_seat', 'allow_negative_delay'),
        ('unsafe_positive_sub_boost', 'dual_diagonal_corner_three_seat', 'allow_positive_sub_boost')):
    PRESETS[_name] = f'REFUSED: asks for {_flag}', {**PRESETS[_base][1], _flag: True}


def preset_request(name):
    """A new request dict of a preset."""
    if name not in PRESETS:
        raise MultiSubOptimizerError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **copy.deepcopy(PRESETS[name][1])}


def list_presets():
    return [{'name': name, 'description': description, 'subwoofers': len(value['subwoofers']),
             'seats': len(value['seats']), 'refused': any(value.get(flag) for flag in _FORBIDDEN)}
            for name, (description, value) in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    found, lint = report['metrics'], report['lint']
    lines = [f"{report['name']}: {len(report['subwoofers'])} subs, {len(report['curves']['seats'])} seats, "
             f"{report['band_hz'][0]:g} to {report['band_hz'][1]:g} Hz",
             f"  {'Sub':<20} {'delay ms':>8} {'polarity':>8} {'trim dB':>8}"]
    lines += [f"  {item['name']:<20} {item['delay_ms']:>8.1f} {item['polarity']:>+8d} {item['trim_db']:>8.2f}"
              for item in report['subwoofers']]
    lines += [f"  Shared cut  {item['freq_hz']:g} Hz  Q {item['q']:g}  {item['gain_db']:+.1f} dB"
              for item in report['peaking_trims']] or ['  Shared cuts: none']
    lines += [f"  Between seats, std   {found['baseline_seat_variance_db']:.2f} -> "
              f"{found['optimized_seat_variance_db']:.2f} dB ({found['variance_improvement_db']:+.2f} dB better)",
              f"  Over the band, std   {found['baseline_mean_std_db']:.2f} -> {found['optimized_mean_std_db']:.2f} dB, "
              f"{found['optimized_mean_std_with_peaking_db']:.2f} dB with the shared cuts",
              f"  Objective            {found['baseline_objective_db']:.2f} -> {found['optimized_objective_db']:.2f} dB",
              f"  Mean level           {found['mean_level_change_db']:+.2f} dB, "
              f"{found['mean_level_change_with_peaking_db']:+.2f} dB with the shared cuts"]
    lines += [f"  {name}: {'yes' if value else 'no'}" for name, value in report['flags'].items()]
    lines += [f"  dsp_linter: {lint['verdict']}, {len(lint['violations'])} violations, {len(lint['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.multi_sub_optimizer_engine', allow_abbrev=False,
        description='Delay, polarity and cut-only trim of 2 to 4 subs for even bass at 1 to 6 seats. Read-only.',
        epilog='Exit status: 0 optimized, 2 unsafe or unusable input.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--input', metavar='PATH', help=f'JSON file, at most {MAX_INPUT_BYTES // 1024} kB')
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<34} {item['description']}" for item in found))
        return 0
    try:
        if options.preset is not None:
            request = preset_request(options.preset)
        else:
            request = load_request_file(options.input)
            if not isinstance(request, dict):
                raise MultiSubOptimizerError('--input: must be a JSON object')
        report = optimize(request)
    except MultiSubOptimizerError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished optimization, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
