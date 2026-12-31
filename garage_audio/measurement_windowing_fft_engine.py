"""Reflection-free gating, fractional-octave smoothing and multi-position gating of EQ candidates (stdlib only).

Gate. With the direct path d and the shortest reflected path r in metres and the speed of sound c, the time without a
reflection is ``t_win_ms = 1000 (r - d) / c``, and the lowest valid frequency is ``f_min_valid_hz = 1000 / t_win_ms``.
A frequency-dependent window (FDW) is ``W(f) = min(t_max_ms, 1000 cycles / f)`` with the resolution ``1000 / W(f)`` Hz.

Smoothing. Every point becomes the mean POWER of the points in ``[f / 2^(w/2), f 2^(w/2)]`` for a width of w octaves.
At the ends of a trace the window has only the points that exist. ``var`` is 1/48 octave up to 100 Hz and 1/6 octave
from 1 kHz. Between them log2(w) is linear in log2(f).

Spatial gating. The positions are averaged by power. Sigma is the population standard deviation of their dB values. A
peak of the smoothed average gets a cut only if it is alike at every position and below the Schroeder frequency. Dips
are never boosted.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS, SWEEP_CEILING_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, MONO_LEG_DB, NAME, SAMPLE_RATE_HZ
from .target_curves import TargetCurveError, peaking_response_db, read_json_file

SCHEMA_VERSION = 1
SPEED_OF_SOUND_MPS = 343.0
OCTAVE_BANDS_HZ = (63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)

# ---- hard safety limits; no option relaxes them, and both ends are allowed
MAX_EQ_GAIN_DB = 0.0
SHELF_Q_MAX = 0.7071
MAX_MEASUREMENT_DBFS = SWEEP_CEILING_DBFS   # -12
MIN_POSITIONS = 2

# ---- smoothing
FRACTIONS = {'1/3': 3, '1/6': 6, '1/12': 12, '1/24': 24, '1/48': 48}
SMOOTHINGS = (*FRACTIONS, 'var')
VAR_LOW, VAR_HIGH = (100.0, 1 / 48), (1000.0, 1 / 6)       # (Hz, octaves)

# ---- classification
PEAK_DB = 1.5                               # also the size of a dip
MAX_SIGMA_DB = 2.5
SIGMA_WINDOW_OCT = 1 / 6                    # sigma is also judged around the centre, see _gate_sigma
DEFAULT_SCHROEDER_HZ = 200.0
MIN_SPACING_OCT = 1 / 3
Q_RANGE = (0.5, 10.0)
DEFAULT_MAX_BANDS = 5
REFERENCE_HZ = (200.0, 2000.0)              # where the target is aligned
MODAL, REFLECTION, DIP = 'eq_safe_modal_peak', 'spatially_inconsistent_reflection', 'non_minimum_phase_dip'
ABOVE_SCHROEDER, BELOW_GATE = 'above_schroeder_peak', 'below_gate_limit'
CLASSES = (MODAL, REFLECTION, DIP, ABOVE_SCHROEDER, BELOW_GATE)
ADVICE = {
    MODAL: 'Alike at every position: eligible for a cut.',
    REFLECTION: 'Differs between positions: do not EQ. Treat the reflecting surface, or move the speaker or the mic.',
    DIP: 'Never boost a dip: move the speaker or the listener, or treat the room.',
    ABOVE_SCHROEDER: 'Above the Schroeder frequency: not a room mode, so no room EQ.',
    BELOW_GATE: 'Below the lowest valid frequency of the gate: the gated trace says nothing here.'}

# ---- limits of the input
DISTANCE_M, SPEED_MPS, CYCLES, T_MAX_MS = (0.0, 1000.0), (300.0, 370.0), (0.0, 1000.0), (0.0, 10_000.0)
FREQ_HZ, LEVEL_DB, SCHROEDER_HZ = (1.0, 96_000.0), (-200.0, 200.0), (20.0, 1000.0)
RT60_S, VOLUME_M3, CROSSOVER_HZ = (0.0, 30.0), (0.0, 100_000.0), (40.0, 200.0)
POINTS, MAX_POSITIONS, MAX_BANDS, MAX_INPUT_BYTES = (8, 4096), 32, 10, 4 * 1024 * 1024
LAYOUTS = {'2.1': ('left', 'right', 'sub'), 'stereo': ('left', 'right')}
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class MeasurementWindowingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- checks --------------------------------------------------------------------------------------
def _finite(value, field):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:
        pass
    raise MeasurementWindowingError(f'{field}: must be a finite number')


def _number(value, field, limits):
    number = _finite(value, field)
    if not limits[0] <= number <= limits[1]:
        raise MeasurementWindowingError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return number


def _positive(value, field, limits):
    number = _finite(value, field)
    if not 0 < number <= limits[1]:
        raise MeasurementWindowingError(f'{field}: must be above 0 and at most {limits[1]:g}')
    return number


def _object(value, field, allowed, required=()):
    if not isinstance(value, dict):
        raise MeasurementWindowingError(f'{field}: must be an object')
    if any(key not in allowed for key in value):
        raise MeasurementWindowingError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}",
                                        'unknown_field')
    for key in required:
        if key not in value:
            raise MeasurementWindowingError(f'{field}.{key}: is missing', 'missing_field')
    return value


def _list(value, field, limits):
    if not isinstance(value, (list, tuple)) or not limits[0] <= len(value) <= limits[1]:
        raise MeasurementWindowingError(f'{field}: must be a list of {limits[0]} to {limits[1]} items')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise MeasurementWindowingError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _name(value, field):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise MeasurementWindowingError(
            f'{field}: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or digit')
    return value


def _grid(value, field):
    freqs = [_number(item, f'{field}[{index}]', FREQ_HZ) for index, item in enumerate(_list(value, field, POINTS))]
    if any(high <= low for low, high in zip(freqs, freqs[1:])):
        raise MeasurementWindowingError(f'{field}: must rise from point to point')
    return freqs


def _levels(value, field, count):
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise MeasurementWindowingError(f'{field}: must be a list of {count} numbers, one for each frequency',
                                        'grid_mismatch')
    return [_number(item, f'{field}[{index}]', LEVEL_DB) for index, item in enumerate(value)]


def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


# ---- gate and frequency-dependent window ---------------------------------------------------------
def first_reflection_gate(d_direct_m, d_refl_m, speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """The time without a reflection, and the lowest frequency that it can resolve."""
    direct = _positive(d_direct_m, 'd_direct_m', DISTANCE_M)
    reflected = _positive(d_refl_m, 'd_refl_m', DISTANCE_M)
    speed = _number(speed_of_sound_mps, 'speed_of_sound_mps', SPEED_MPS)
    if reflected <= direct:
        raise MeasurementWindowingError('d_refl_m: a reflected path must be longer than the direct path',
                                        'invalid_geometry')
    window = 1000.0 * (reflected - direct) / speed
    return {'d_direct_m': direct, 'd_refl_m': reflected, 'speed_of_sound_mps': speed, 't_win_ms': window,
            'f_min_valid_hz': 1000.0 / window}


def fdw_window(freq_hz, fdw_cycles, t_max_ms):
    """One frequency: the window in ms, its resolution in Hz, and what limits it."""
    freq = _number(freq_hz, 'freq_hz', FREQ_HZ)
    cycles = _positive(fdw_cycles, 'fdw_cycles', CYCLES)
    longest = _positive(t_max_ms, 't_max_ms', T_MAX_MS)
    wanted = 1000.0 * cycles / freq
    window = min(longest, wanted)
    return {'freq_hz': freq, 'window_ms': window, 'resolution_hz': 1000.0 / window,
            'limited_by': 'cycles' if wanted < longest else 'gate'}


def gate_report(d_direct_m, d_refl_m, *, speed_of_sound_mps=SPEED_OF_SOUND_MPS, fdw_cycles=6.0, t_max_ms=None):
    """The gate with the window at every octave band. ``t_max_ms`` is the gate unless it is given."""
    gate = first_reflection_gate(d_direct_m, d_refl_m, speed_of_sound_mps)
    longest = gate['t_win_ms'] if t_max_ms is None else _positive(t_max_ms, 't_max_ms', T_MAX_MS)
    cycles = _positive(fdw_cycles, 'fdw_cycles', CYCLES)
    return {**gate, 'fdw_cycles': cycles, 't_max_ms': longest, 'reflection_free': longest <= gate['t_win_ms'],
            'fdw': [fdw_window(freq, cycles, longest) for freq in OCTAVE_BANDS_HZ]}


# ---- smoothing -----------------------------------------------------------------------------------
def variable_width_octaves(freq_hz):
    """The width of ``var`` at a frequency: log2(width) is linear in log2(f) between 100 Hz and 1 kHz."""
    freq = _positive(freq_hz, 'freq_hz', FREQ_HZ)
    (low, narrow), (high, wide) = VAR_LOW, VAR_HIGH
    if freq <= low:
        return narrow
    if freq >= high:
        return wide
    share = math.log2(freq / low) / math.log2(high / low)
    return 2 ** (math.log2(narrow) + share * math.log2(wide / narrow))


def _smooth(freqs, levels, fraction):
    top = max(levels)                       # relative to the highest level, so that flat stays exactly flat
    power = [10 ** ((level - top) / 10) for level in levels]
    out, first, end = [], 0, 0
    for freq in freqs:
        width = variable_width_octaves(freq) if fraction == 'var' else 1 / FRACTIONS[fraction]
        reach = 2 ** (width / 2) * (1 + 1e-12)
        # Both edges of the window only ever move up, for var too.
        while freqs[first] < freq / reach:
            first += 1
        while end < len(freqs) and freqs[end] <= freq * reach:
            end += 1
        out.append(top + 10 * math.log10(math.fsum(power[first:end]) / (end - first)))
    return out


def smooth(freqs_hz, spl_db, fraction):
    """The levels after smoothing by power with one of ``SMOOTHINGS``."""
    freqs = _grid(freqs_hz, 'freqs_hz')
    return _smooth(freqs, _levels(spl_db, 'spl_db', len(freqs)), _choice(fraction, 'fraction', SMOOTHINGS))


def _smoothing_summary(freqs, average):
    """Peak-to-peak level of the average in three ranges, for no smoothing and for every one."""
    rows = []
    for name in ('none', *SMOOTHINGS):
        levels = average if name == 'none' else _smooth(freqs, average, name)
        row = {'fraction': name}
        for key, low, high in (('below_100_hz', 0, 100), ('100_to_1000_hz', 100, 1000), ('above_1000_hz', 1000, 1e9)):
            part = [level for freq, level in zip(freqs, levels) if low <= freq < high]
            row[f'peak_to_peak_{key}_db'] = _tidy(max(part) - min(part)) if part else None
        rows.append(row)
    return rows


# ---- several positions ---------------------------------------------------------------------------
def _matrix(traces):
    if not isinstance(traces, (list, tuple)) or len(traces) < MIN_POSITIONS:
        raise MeasurementWindowingError(f'positions: at least {MIN_POSITIONS} are needed to say anything about the '
                                        'differences in the room', 'too_few_positions')
    _list(traces, 'positions', (MIN_POSITIONS, MAX_POSITIONS))
    first = _list(traces[0], 'positions[0].spl_db', (1, POINTS[1]))
    return [_levels(trace, f'positions[{index}].spl_db', len(first)) for index, trace in enumerate(traces)]


def energy_average(traces):
    """The mean power of the positions at every frequency, in dB."""
    out = []
    for column in zip(*_matrix(traces)):
        top = max(column)
        out.append(top + 10 * math.log10(math.fsum(10 ** ((level - top) / 10) for level in column) / len(column)))
    return out


def spatial_sigma(traces):
    """The population standard deviation of the dB values of the positions at every frequency."""
    out = []
    for column in zip(*_matrix(traces)):
        mean = math.fsum(column) / len(column)
        out.append(math.sqrt(math.fsum((level - mean) ** 2 for level in column) / len(column)))
    return out


def schroeder_frequency(schroeder_hz=None, rt60_s=None, volume_m3=None):
    """{'hz', 'source'}: the stated one, else 2000 sqrt(RT60 / V), else the default."""
    if (rt60_s is None) != (volume_m3 is None):
        raise MeasurementWindowingError('rt60_s and volume_m3: give both or neither', 'missing_field')
    computed = None
    if rt60_s is not None:
        computed = 2000 * math.sqrt(_positive(rt60_s, 'rt60_s', RT60_S) / _positive(volume_m3, 'volume_m3', VOLUME_M3))
    if schroeder_hz is not None:
        return {'hz': _number(schroeder_hz, 'schroeder_hz', SCHROEDER_HZ), 'source': 'stated'}
    if computed is not None:
        return {'hz': _number(computed, 'schroeder frequency from rt60_s and volume_m3', SCHROEDER_HZ),
                'source': 'rt60_and_volume'}
    return {'hz': DEFAULT_SCHROEDER_HZ, 'source': 'default'}


def classify_peak(freq_hz, sigma_db, schroeder_hz):
    """The class of a peak of at least ``PEAK_DB`` above the target. Spatial variance is judged first."""
    if sigma_db > MAX_SIGMA_DB:
        return REFLECTION
    return MODAL if freq_hz < schroeder_hz else ABOVE_SCHROEDER


def _maxima(values):
    """Indexes of the local maxima; the middle of a plateau. The ends count as no maximum: one side is unknown."""
    found, index = [], 1
    while index < len(values) - 1:
        last = index
        while last < len(values) - 1 and values[last + 1] == values[index]:
            last += 1
        if last < len(values) - 1 and values[index - 1] < values[index] > values[last + 1]:
            found.append((index + last) // 2)
        index = last + 1
    return found


def _bandwidth(freqs, excess, index):
    """(low, high) in Hz where the peak has fallen by 3 dB, or by half its excess if that is less."""
    level = excess[index] - min(3.0, excess[index] / 2)
    edges = []
    for step in (-1, 1):
        here, edge = index, None
        while 0 <= here + step < len(freqs):
            following = here + step
            if excess[following] <= level:
                share = (excess[here] - level) / (excess[here] - excess[following])
                edge = freqs[here] * (freqs[following] / freqs[here]) ** share
                break
            here = following
        edges.append(edge)
    centre = freqs[index]
    low, high = edges
    if low is None and high is None:
        return freqs[0], freqs[-1]
    # An edge outside the trace is taken to be as far away as the other one.
    return low or centre * centre / high, high or centre * centre / low


def _gate_sigma(freqs, sigma, index):
    """Sigma for the decision: at the centre, or the RMS over 1/6 octave around it if that is more.

    Two peaks that are shifted between positions cross at one frequency, where sigma alone would be 0.
    """
    reach = 2 ** (SIGMA_WINDOW_OCT / 2)
    near = [value for freq, value in zip(freqs, sigma) if freqs[index] / reach <= freq <= freqs[index] * reach]
    return max(sigma[index], math.sqrt(math.fsum(value * value for value in near) / len(near)))


def _apart(one, other):
    return abs(math.log2(one / other)) >= MIN_SPACING_OCT


def find_features(freqs, excess, sigma, schroeder_hz, valid_from_hz=0.0):
    """(features, suppressed): the peaks and dips of an excess over the target, the strongest first.

    A weaker peak whose band overlaps a stronger one, or that is within 1/3 octave of it, is only listed as suppressed.
    """
    features, suppressed = [], []
    for index in sorted(_maxima(excess), key=lambda item: -excess[item]):
        if excess[index] < PEAK_DB:
            continue
        low, high = _bandwidth(freqs, excess, index)
        freq, decisive = freqs[index], _gate_sigma(freqs, sigma, index)
        rival = next((item for item in features if not _apart(freq, item['freq_hz'])
                      or low < item['band_hz'][1] and item['band_hz'][0] < high), None)
        if rival:
            suppressed.append({'freq_hz': freq, 'excess_db': excess[index], 'overlaps_hz': rival['freq_hz']})
            continue
        kind = BELOW_GATE if freq < valid_from_hz else classify_peak(freq, decisive, schroeder_hz)
        features.append({
            'class': kind, 'freq_hz': freq, 'excess_db': excess[index], 'sigma_db': sigma[index],
            'gate_sigma_db': decisive, 'band_hz': [low, high],
            'q': min(max(freq / (high - low), Q_RANGE[0]), Q_RANGE[1]),
            'eq_gain_db': min(-excess[index], MAX_EQ_GAIN_DB) if kind == MODAL else 0.0, 'advice': ADVICE[kind]})
    dips = []
    for index in sorted(_maxima([-value for value in excess]), key=lambda item: excess[item]):
        freq = freqs[index]
        if excess[index] > -PEAK_DB or not all(_apart(freq, item['freq_hz']) for item in dips):
            continue
        kind = BELOW_GATE if freq < valid_from_hz else DIP
        dips.append({'class': kind, 'freq_hz': freq, 'excess_db': excess[index], 'sigma_db': sigma[index],
                     'gate_sigma_db': _gate_sigma(freqs, sigma, index), 'band_hz': None, 'q': None,
                     'eq_gain_db': 0.0, 'advice': ADVICE[kind]})
    return features + dips, suppressed


# ---- setup ---------------------------------------------------------------------------------------
_FIELDS = ('name', 'geometry', 'freqs_hz', 'positions', 'traces_gated', 'target_db', 'target_curve', 'target_alignment',
           'smoothing', 'schroeder_hz', 'rt60_s', 'volume_m3', 'measurement_dbfs', 'limiter_dbfs', 'max_bands',
           'layout', 'crossover_hz', 'requested_eq')


def _requested(value, index):
    field = f'requested_eq[{index}]'
    _object(value, field, ('type', 'freq_hz', 'q', 'gain_db'), ('freq_hz', 'q', 'gain_db'))
    item = {'type': _choice(value.get('type', 'peaking'), f'{field}.type', ('peaking', 'lowshelf', 'highshelf')),
            'freq_hz': _number(value['freq_hz'], f'{field}.freq_hz', (10.0, 20_000.0)),
            'q': _positive(value['q'], f'{field}.q', (0.0, 20.0)),
            'gain_db': _finite(value['gain_db'], f'{field}.gain_db')}
    if item['gain_db'] > MAX_EQ_GAIN_DB:
        raise MeasurementWindowingError(f'{field}.gain_db: a boost is refused; EQ only cuts', 'unsafe_boost')
    if item['type'] != 'peaking' and item['q'] > SHELF_Q_MAX:
        raise MeasurementWindowingError(f'{field}.q: the Q of a shelf must be at most {SHELF_Q_MAX}', 'unsafe_shelf_q')
    return item


def _target_levels(value, freqs):
    if 'target_db' in value and 'target_curve' in value:
        raise MeasurementWindowingError('target_db and target_curve: give only one', 'conflict')
    if 'target_db' in value:
        return _levels(value['target_db'], 'target_db', len(freqs))
    if 'target_curve' not in value:
        return [0.0] * len(freqs)
    points = []
    for index, item in enumerate(_list(value['target_curve'], 'target_curve', (2, 64))):
        _list(item, f'target_curve[{index}]', (2, 2))
        points.append((_number(item[0], f'target_curve[{index}][0]', FREQ_HZ),
                       _number(item[1], f'target_curve[{index}][1]', LEVEL_DB)))
    if any(high[0] <= low[0] for low, high in zip(points, points[1:])):
        raise MeasurementWindowingError('target_curve: the frequencies must rise')
    out = []
    for freq in freqs:                      # linear in log f, constant outside the points
        if freq <= points[0][0] or freq >= points[-1][0]:
            out.append(points[0][1] if freq <= points[0][0] else points[-1][1])
            continue
        (low, start), (high, stop) = next(pair for pair in zip(points, points[1:]) if freq <= pair[1][0])
        out.append(start + (stop - start) * math.log(freq / low) / math.log(high / low))
    return out


def make_setup(value):
    """The checked setup, with all defaults, of a dict or of a preset by its name."""
    if isinstance(value, str):
        value = preset_setup(value)
    _object(value, 'setup', _FIELDS, ('positions',))
    level = _number(value.get('measurement_dbfs', -20.0), 'measurement_dbfs', (-120.0, 1000.0))
    if level > MAX_MEASUREMENT_DBFS:
        raise MeasurementWindowingError(f'measurement_dbfs: {level:g} is above the ceiling of '
                                        f'{MAX_MEASUREMENT_DBFS:g} dBFS', 'unsafe_level')
    limiter = _finite(value.get('limiter_dbfs', -1.0), 'limiter_dbfs')
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        raise MeasurementWindowingError(f'limiter_dbfs: must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS',
                                        'unsafe_limiter')
    geometry = gate = None
    if value.get('geometry') is not None:
        geometry = _object(value['geometry'], 'geometry',
                           ('d_direct_m', 'd_refl_m', 'speed_of_sound_mps', 'fdw_cycles', 't_max_ms'),
                           ('d_direct_m', 'd_refl_m'))
        gate = gate_report(**geometry)
    gated = value.get('traces_gated', False)
    if type(gated) is not bool:
        raise MeasurementWindowingError('traces_gated: must be true or false')
    if gated and gate is None:
        raise MeasurementWindowingError('traces_gated: needs the geometry of the gate', 'missing_field')

    rows = value['positions']
    if not isinstance(rows, (list, tuple)):
        raise MeasurementWindowingError('positions: must be a list')
    freqs = _grid(value['freqs_hz'], 'freqs_hz') if 'freqs_hz' in value else None
    names, traces = [], []
    for index, row in enumerate(_list(rows, 'positions', (0, MAX_POSITIONS))):
        field = f'positions[{index}]'
        _object(row, field, ('name', 'freqs_hz', 'spl_db'), ('spl_db',))
        if 'freqs_hz' in row:
            own = _grid(row['freqs_hz'], f'{field}.freqs_hz')
            if freqs is None:
                freqs = own
            elif len(own) != len(freqs) or not all(math.isclose(a, b, rel_tol=1e-6) for a, b in zip(own, freqs)):
                raise MeasurementWindowingError(f'{field}.freqs_hz: every position must have the same frequencies',
                                                'grid_mismatch')
        elif 'freqs_hz' not in value:
            raise MeasurementWindowingError(f'{field}.freqs_hz: is missing', 'missing_field')
        names.append(_name(row.get('name', f'position_{index + 1}'), f'{field}.name'))
        traces.append(_levels(row['spl_db'], f'{field}.spl_db', len(freqs)))
    if len({name.casefold() for name in names}) != len(names):
        raise MeasurementWindowingError('positions: two have the same name', 'duplicate_name')
    _matrix(traces)                         # at least two
    count = value.get('max_bands', DEFAULT_MAX_BANDS)
    if type(count) is not int or not 0 <= count <= MAX_BANDS:
        raise MeasurementWindowingError(f'max_bands: must be a whole number from 0 to {MAX_BANDS}')
    return {
        'name': _name(value.get('name', 'setup'), 'name'), 'gate': gate, 'traces_gated': gated, 'freqs_hz': freqs,
        'names': names, 'traces': traces, 'target': _target_levels(value, freqs),
        'target_alignment': _choice(value.get('target_alignment', 'auto'), 'target_alignment', ('auto', 'absolute')),
        'smoothing': _choice(value.get('smoothing', 'var'), 'smoothing', SMOOTHINGS),
        'schroeder': schroeder_frequency(*(value.get(key) for key in ('schroeder_hz', 'rt60_s', 'volume_m3'))),
        'measurement_dbfs': level, 'limiter_dbfs': limiter, 'max_bands': count,
        'layout': _choice(value.get('layout', '2.1'), 'layout', tuple(LAYOUTS)),
        'crossover_hz': _number(value.get('crossover_hz', 80.0), 'crossover_hz', CROSSOVER_HZ),
        'requested_eq': [_requested(item, index) for index, item in
                         enumerate(_list(value.get('requested_eq', []), 'requested_eq', (0, 20)))]}


def load_setup_file(path):
    """The dict in a regular JSON file, for ``make_setup``."""
    try:
        value = read_json_file(path, 'input', MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise MeasurementWindowingError(str(error), error.code) from None
    if not isinstance(value, dict):         # a text would be taken for the name of a preset
        raise MeasurementWindowingError('input: must be a JSON object', 'invalid_input')
    return value


# ---- analysis ------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return _tidy(value)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _analyze(setup):
    freqs, traces = setup['freqs_hz'], setup['traces']
    average, sigma = energy_average(traces), spatial_sigma(traces)
    smoothed = _smooth(freqs, average, setup['smoothing'])
    offset = 0.0
    if setup['target_alignment'] == 'auto':
        gaps = [level - goal for level, goal in zip(smoothed, setup['target'])]
        near = [gap for freq, gap in zip(freqs, gaps) if REFERENCE_HZ[0] <= freq <= REFERENCE_HZ[1]]
        offset = _median(near or gaps)
    target = [goal + offset for goal in setup['target']]
    excess = [level - goal for level, goal in zip(smoothed, target)]
    valid_from = setup['gate']['f_min_valid_hz'] if setup['traces_gated'] else 0.0
    features, suppressed = find_features(freqs, excess, sigma, setup['schroeder']['hz'], valid_from)

    # max_bands keeps the strongest: the features are sorted by excess.
    modal = [item for item in features if item['class'] == MODAL]
    bands = [{'type': 'peaking', 'freq_hz': _tidy(item['freq_hz'], 2), 'q': _tidy(item['q'], 3),
              'gain_db': min(_tidy(item['eq_gain_db'], 2), MAX_EQ_GAIN_DB)} for item in modal[:setup['max_bands']]]
    after = list(excess)
    for band in bands:
        change = peaking_response_db(freqs, band['freq_hz'], band['gain_db'], band['q'], SAMPLE_RATE_HZ)
        after = [old + delta for old, delta in zip(after, change)]
    for band, item in zip(bands, modal):
        band['predicted_excess_after_db'] = after[freqs.index(item['freq_hz'])]

    reasons = [f"{item['freq_hz']:.1f} Hz, {item['excess_db']:+.1f} dB, sigma {item['gate_sigma_db']:.1f} dB: "
               f"{item['class']}. {item['advice']}" for item in features]
    if len(modal) > len(bands):
        reasons.append(f'{len(modal) - len(bands)} weaker modal peak(s) left out by max_bands.')
    if not bands:
        reasons.append('No peak qualifies for a cut: the configuration has no EQ.')
    if setup['requested_eq']:
        reasons.append('requested_eq was only checked against the safety bounds. It is not in the configuration.')
    if setup['gate'] and not setup['gate']['reflection_free']:
        reasons.append('t_max_ms is longer than the gate: the longest windows include reflections.')
    positions = []
    for name, trace in zip(setup['names'], traces):
        gaps = [level - mean for level, mean in zip(trace, average)]
        positions.append({'name': name, 'mean_db': math.fsum(trace) / len(trace), 'min_db': min(trace),
                          'max_db': max(trace),
                          'rms_from_average_db': math.sqrt(math.fsum(gap * gap for gap in gaps) / len(gaps))})
    return _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'name': setup['name'], 'verdict': 'eq_candidates' if bands else 'no_eq', 'reasons': reasons,
        'measurement_dbfs': setup['measurement_dbfs'], 'limiter_dbfs': setup['limiter_dbfs'],
        'gate': setup['gate'], 'traces_gated': setup['traces_gated'], 'schroeder': setup['schroeder'],
        'smoothing': {'used': setup['smoothing'], 'summary': _smoothing_summary(freqs, average)},
        'target': {'alignment': setup['target_alignment'], 'offset_db': offset},
        'positions': positions,
        'spatial': {'positions': len(traces), 'mean_sigma_db': math.fsum(sigma) / len(sigma),
                    'max_sigma_db': max(sigma), 'max_sigma_hz': freqs[sigma.index(max(sigma))]},
        'features': features, 'suppressed_peaks': suppressed, 'eq_bands': bands,
        'response': {'freqs_hz': freqs, 'average_db': average, 'smoothed_db': smoothed, 'target_db': target,
                     'sigma_db': sigma, 'predicted_excess_db': after},
        'safety_note': SAFETY_NOTE})


def analyze(value):
    """The JSON report of a setup or preset. Whatever breaks a hard bound raises MeasurementWindowingError."""
    setup = make_setup(value)
    report = _analyze(setup)
    result = _dsp(setup, report)            # a report never lists bands that have no safe configuration
    return {**report, 'dsp': {'layout': setup['layout'], 'lint': result['lint']}}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(bands, *, layout='2.1', limiter_dbfs=-1.0, crossover_hz=80.0):
    """The CamillaDSP configuration as a dict. The cuts are before the split, so that all outputs get them."""
    outputs = LAYOUTS[_choice(layout, 'layout', tuple(LAYOUTS))]
    if any(_finite(band['gain_db'], 'gain_db') > MAX_EQ_GAIN_DB for band in bands):
        raise MeasurementWindowingError('gain_db: a boost is refused; EQ only cuts', 'unsafe_boost')
    filters = {f'modal_cut_{index}': {'type': 'Biquad', 'parameters': {
        'type': 'Peaking', 'freq': _tidy(band['freq_hz']), 'q': _tidy(band['q']), 'gain': _tidy(band['gain_db'])}}
        for index, band in enumerate(bands, 1)}
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}] if filters else []
    chains, mixers = [[] for _ in outputs], {}
    if layout == '2.1':
        def source(channel, gain=0.0):
            return {'channel': channel, 'gain': gain, 'inverted': False}
        crossover = _number(crossover_hz, 'crossover_hz', CROSSOVER_HZ)
        mapping = [[source(0)], [source(1)], [source(0, MONO_LEG_DB), source(1, MONO_LEG_DB)]]
        mixers['split'] = {'channels': {'in': 2, 'out': 3}, 'labels': list(outputs),
                           'mapping': [{'dest': index, 'sources': row} for index, row in enumerate(mapping)]}
        pipeline.append({'type': 'Mixer', 'name': 'split'})
        for name, kind in (('main_highpass', 'LinkwitzRileyHighpass'), ('sub_lowpass', 'LinkwitzRileyLowpass')):
            filters[name] = {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': _tidy(crossover), 'order': 4}}
        chains = [['main_highpass'], ['main_highpass'], ['sub_lowpass']]
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': _tidy(limiter_dbfs), 'soft_clip': False}}
    pipeline += [{'type': 'Filter', 'channels': [index], 'names': [*chain, 'limiter']}
                 for index, chain in enumerate(chains)]
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                          'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                          'playback': {**device, 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
              'filters': filters}
    if mixers:
        config['mixers'] = mixers
    return {**config, 'pipeline': pipeline}


def check_config(config, layout):
    """The lint result, or a refusal if a gain, a limiter or the linter objects, even with a warning only."""
    found = []
    for name, item in config['filters'].items():
        values = item['parameters']
        if item['type'] == 'Biquad' and not (values['type'] == 'Peaking' and values['gain'] <= MAX_EQ_GAIN_DB):
            found.append(f'{name}: only peaking cuts are allowed.')
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            found.append(f'{name}: the limiter is out of range.')
    lint = lint_dsp_config(config, speaker_mode=layout)
    found += [str(item) for item in (*lint['violations'], *lint['warnings'])]
    if found or lint['verdict'] != 'pass':
        raise MeasurementWindowingError('Refused: the configuration is not safe. ' + ' '.join(found), 'unsafe_config')
    return {key: lint[key] for key in ('verdict', 'violations', 'warnings')}


def _dsp(setup, report):
    layout = setup['layout']
    config = build_config(report['eq_bands'], layout=layout, limiter_dbfs=setup['limiter_dbfs'],
                          crossover_hz=setup['crossover_hz'])
    notes = [f"Cut-only modal EQ: {setup['name']} ({layout})",
             f"Outputs: {', '.join(f'{index} {name}' for index, name in enumerate(LAYOUTS[layout]))}",
             'Replace both device names, and set the format and channel counts of your interface.',
             'Not applied. Never add a boost, and never remove the limiter.']
    if not report['eq_bands']:
        notes.append('No peak qualified for a cut, so there is no EQ here.')
    if layout == '2.1':
        notes.append(f"Crossover: {setup['crossover_hz']:g} Hz. Use the one that was active during the measurement.")
    text = '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])
    # The emitted text itself is what gets checked.
    return {'config': config, 'yaml': text, 'lint': check_config(parse_emitted_yaml(text), layout)}


def dsp_config(value):
    """{'config', 'yaml', 'lint'} of a setup or preset. Refused unless the linter has no violation and no warning."""
    setup = make_setup(value)
    return _dsp(setup, _analyze(setup))


# ---- presets -------------------------------------------------------------------------------------
def log_grid(low_hz=20.0, high_hz=20_000.0, per_octave=48):
    """Frequencies with the same ratio from one to the next."""
    count = int(math.log2(high_hz / low_hz) * per_octave + 1e-9)
    return [round(low_hz * 2 ** (index / per_octave), 4) for index in range(count + 1)]


def synthetic_trace(freqs, features=(), comb=None, level_db=80.0):
    """A level with (Hz, dB, Q) peaks or dips, and a comb filter of (delay in ms, strength) that fades out in the bass."""
    trace = [level_db] * len(freqs)
    for freq, gain, q in features:
        trace = [old + new for old, new in zip(trace, peaking_response_db(freqs, freq, gain, q))]
    if comb:
        delay, strength = comb
        for index, freq in enumerate(freqs):
            share = strength / (1 + (400.0 / freq) ** 2)
            angle = 2 * math.pi * freq * delay / 1000
            trace[index] += 10 * math.log10(1 + share * share + 2 * share * math.cos(angle))
    return [round(value, 4) for value in trace]


def _positions(freqs, **rows):
    return [{'name': name, 'spl_db': synthetic_trace(freqs, features, comb)} for name, (features, comb) in rows.items()]


def _two_car():
    freqs = log_grid()
    return {'geometry': {'d_direct_m': 2.4, 'd_refl_m': 3.6, 'fdw_cycles': 15.0}, 'freqs_hz': freqs,
            'rt60_s': 0.9, 'volume_m3': 97.0, 'measurement_dbfs': -18.0,
            'positions': _positions(
                freqs,
                bench_centre=([(38, 7.5, 5), (71, 6.0, 6), (112, -9, 4)], (3.5, 0.45)),
                bench_left=([(38, 7.0, 5), (71, 5.2, 6), (112, -7, 4)], (4.3, 0.40)),
                bench_right=([(38, 8.0, 5), (71, 6.6, 6), (112, -10, 4)], (2.9, 0.50)),
                hood=([(38, 6.6, 5), (71, 5.6, 6), (112, -6, 4)], (5.6, 0.40)),
                doorway=([(38, 7.2, 5), (71, 6.4, 6), (112, -8, 4)], (6.7, 0.35)))}


def _nearfield():
    freqs = log_grid()
    return {'geometry': {'d_direct_m': 1.0, 'd_refl_m': 2.6, 'fdw_cycles': 6.0}, 'traces_gated': True,
            'freqs_hz': freqs, 'measurement_dbfs': -24.0,
            'positions': _positions(freqs, on_axis=([(60, 4, 2), (3000, 1.0, 2)], None),
                                    up_5_cm=([(60, 4, 2), (3000, 0.6, 2)], None),
                                    down_5_cm=([(60, 4, 2), (3000, 0.8, 2)], None))}


def _corner():
    freqs = log_grid()
    return {'geometry': {'d_direct_m': 2.0, 'd_refl_m': 2.5}, 'freqs_hz': freqs, 'schroeder_hz': 200.0,
            'positions': _positions(freqs, corner=([(125, 13, 4)], (1.5, 0.6)), bench=([(125, 2, 4)], (3.1, 0.5)),
                                    lift=([(125, 9, 4)], (4.4, 0.5)), door=([(125, -1, 4)], (6.0, 0.4)))}


def _clean():
    freqs = log_grid()
    return {'geometry': {'d_direct_m': 2.0, 'd_refl_m': 3.2}, 'freqs_hz': freqs, 'schroeder_hz': 180.0,
            'positions': _positions(freqs, bench=([(55, 6.5, 5)], None), stool=([(55, 7.0, 5)], None),
                                    lift=([(55, 6.0, 5)], None), door=([(55, 6.3, 5)], None))}


PRESETS = {
    'two_car_5pos_workbench_sweep': ('Five positions: two modes to cut, one dip to leave alone', _two_car),
    'nearfield_1m_quasi_anechoic_gate': ('Gated at 1 m: nothing below the gate limit is used', _nearfield),
    'high_variance_reflective_corner': ('A 125 Hz peak that differs between positions: no EQ', _corner),
    'clean_modal_peak_cut_only': ('A 55 Hz mode that is alike at four positions: one cut', _clean),
    'unsafe_measurement_above_minus12_dbfs': ('REFUSED: a sweep at -6 dBFS',
                                              lambda: {**_clean(), 'measurement_dbfs': -6.0}),
    'unsafe_reflection_shorter_than_direct': ('REFUSED: a reflection shorter than the direct path',
                                              lambda: {**_clean(), 'geometry': {'d_direct_m': 2.0, 'd_refl_m': 1.5}}),
}


def preset_setup(name):
    """A preset as a new dict for ``make_setup``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise MeasurementWindowingError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]()}


def list_presets():
    """Every preset with the verdict of its own analysis."""
    found = []
    for name, (description, _) in PRESETS.items():
        try:
            verdict = analyze(name)['verdict']
        except MeasurementWindowingError:
            verdict = 'refused'
        found.append({'name': name, 'verdict': verdict, 'description': description})
    return found


# ---- command line --------------------------------------------------------------------------------
def _smooth_report(value, fraction):
    setup = make_setup(value)
    freqs, average = setup['freqs_hz'], energy_average(setup['traces'])
    levels = _smooth(freqs, average, _choice(fraction, 'fraction', SMOOTHINGS))
    widths = [variable_width_octaves(freq) if fraction == 'var' else 1 / FRACTIONS[fraction] for freq in freqs]
    return _rounded({'schema_version': SCHEMA_VERSION, 'ok': True, 'name': setup['name'], 'fraction': fraction,
                     'freqs_hz': freqs, 'width_octaves': widths, 'average_db': average, 'smoothed_db': levels})


def _gate_text(gate):
    return [f"  Direct {gate['d_direct_m']:g} m, reflection {gate['d_refl_m']:g} m, c {gate['speed_of_sound_mps']:g} m/s",
            f"  Reflection-free gate   {gate['t_win_ms']:.3f} ms",
            f"  Lowest valid frequency {gate['f_min_valid_hz']:.1f} Hz",
            f"  FDW, {gate['fdw_cycles']:g} cycles, at most {gate['t_max_ms']:.3f} ms:",
            '       Hz  window ms  resolution Hz  limited by',
            *(f"  {row['freq_hz']:>7g} {row['window_ms']:>10.3f} {row['resolution_hz']:>14.1f}  {row['limited_by']}"
              for row in gate['fdw'])]


def _report_text(report):
    lines = [f"{report['name']}: {report['verdict']}"]
    if report['gate']:
        lines.append(f"  Gate {report['gate']['t_win_ms']:.3f} ms, valid from {report['gate']['f_min_valid_hz']:.1f} Hz"
                     + (' (traces are gated)' if report['traces_gated'] else ' (traces are not gated)'))
    spatial = report['spatial']
    lines += [f"  Schroeder {report['schroeder']['hz']:.1f} Hz ({report['schroeder']['source']}), "
              f"smoothing {report['smoothing']['used']}",
              f"  {spatial['positions']} positions, sigma {spatial['mean_sigma_db']:.2f} dB on average, at most "
              f"{spatial['max_sigma_db']:.2f} dB at {spatial['max_sigma_hz']:.1f} Hz",
              '       Hz  excess  sigma  class']
    lines += [f"  {item['freq_hz']:>7.1f} {item['excess_db']:>+7.1f} {item['gate_sigma_db']:>6.2f}  {item['class']}"
              for item in report['features']]
    lines.append('  Cuts:' if report['eq_bands'] else '  Cuts: none')
    lines += [f"    {band['freq_hz']:>7.2f} Hz  Q {band['q']:<6g} {band['gain_db']:>+6.2f} dB"
              for band in report['eq_bands']]
    lines += [f'  - {text}' for text in dict.fromkeys(
        f"{item['class']}: {item['advice']}" for item in report['features'])]
    return [*lines, report['safety_note']]


def _smooth_text(report):
    lines = [f"{report['name']}: smoothing {report['fraction']}", '       Hz  width oct  average dB  smoothed dB']
    for band in OCTAVE_BANDS_HZ:
        index = min(range(len(report['freqs_hz'])), key=lambda item: abs(math.log(report['freqs_hz'][item] / band)))
        lines.append(f"  {report['freqs_hz'][index]:>7.1f} {report['width_octaves'][index]:>10.4f} "
                     f"{report['average_db'][index]:>11.2f} {report['smoothed_db'][index]:>12.2f}")
    return lines


def _emit(text, error=False):
    """Print a text. A reader that left is no error."""
    stream = sys.stderr if error else sys.stdout
    try:
        print(text, file=stream, flush=True)
    except OSError as failure:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not error and not isinstance(failure, BrokenPipeError):
            raise MeasurementWindowingError(f"output: {failure.strerror or 'cannot be written'}",
                                            'output_failed') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise MeasurementWindowingError(' '.join(message.split()), 'usage')


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.measurement_windowing_fft_engine', allow_abbrev=False,
                     description='Gating, smoothing and cut-only EQ candidates of a garage measurement. Read-only.',
                     epilog='Exit status: 0 ok, 2 refused or unusable input.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)

    def add(name, text, source=False):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        if source:
            group = command.add_mutually_exclusive_group(required=True)
            group.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
            group.add_argument('--input', metavar='FILE', help='a JSON file with your own measurement')
        return command

    add('presets', 'list the presets')
    add('analyze', 'gate, spatial statistics, features and cuts', True)
    gate = add('gate', 'the reflection-free gate and the frequency-dependent window')
    gate.add_argument('--direct', type=float, required=True, metavar='M', help='path from speaker to mic')
    gate.add_argument('--reflection', type=float, required=True, metavar='M', help='shortest reflected path')
    gate.add_argument('--fdw-cycles', type=float, default=6.0, metavar='N')
    gate.add_argument('--t-max-ms', type=float, metavar='MS', help='longest window; the gate if not given')
    gate.add_argument('--speed-of-sound', type=float, default=SPEED_OF_SOUND_MPS, metavar='MPS')
    add('smooth', 'the energy average after smoothing', True).add_argument(
        '--fraction', default='var', metavar='F', help=', '.join(SMOOTHINGS))
    add('dsp', 'print the CamillaDSP configuration', True).add_argument('--layout', help=', '.join(LAYOUTS))
    add('check', 'analyze a JSON file').add_argument('file', metavar='FILE.json')
    return parser


def _run(options):
    command = options.command
    if command == 'presets':
        found = list_presets()
        return ({'schema_version': SCHEMA_VERSION, 'ok': True, 'presets': found},
                [f"{item['name']:<38} {item['verdict']:<14} {item['description']}" for item in found])
    if command == 'gate':
        gate = gate_report(options.direct, options.reflection, speed_of_sound_mps=options.speed_of_sound,
                           fdw_cycles=options.fdw_cycles, t_max_ms=options.t_max_ms)
        return {'schema_version': SCHEMA_VERSION, 'ok': True, **gate}, ['Gate', *_gate_text(gate)]
    if command == 'check':
        value = load_setup_file(options.file)
    else:
        value = preset_setup(options.preset) if options.preset is not None else load_setup_file(options.input)
    if command == 'smooth':
        report = _smooth_report(value, options.fraction)
        return report, _smooth_text(report)
    if command == 'dsp':
        if options.layout is not None:
            value['layout'] = options.layout
        result = dsp_config(value)
        return {'schema_version': SCHEMA_VERSION, 'ok': True, **result}, [result['yaml'].rstrip('\n')]
    report = analyze(value)
    return report, _report_text(report)


def main(argv=None):
    """Run one command. 0 is ok, 2 a refusal or unusable input."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        options = _parser().parse_args(argv)
        report, lines = _run(options)
        _emit(json.dumps(report, indent=2, allow_nan=False) if options.json else '\n'.join(lines))
    except MeasurementWindowingError as error:
        if '--json' in argv and error.code != 'output_failed':
            _emit(json.dumps({'ok': False, 'verdict': 'refused',
                              'error': {'code': error.code, 'message': error.message}}, indent=2))
        _emit(f'error: {error.message}', error=True)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
