"""Listening-zone analysis of 2 to 8 weighted seats and one cut-only consensus EQ for all of them (stdlib only).

``analyze`` compares the SPL of every seat with a target at the 29 nominal 1/3-octave bands from 25 Hz to 16 kHz and
classifies each band. ``consensus`` searches peaking cuts that bring the seats closer to the target, and
``dsp_config`` writes them into a CamillaDSP configuration for stereo, 2.1 or bi-amp, which dsp_linter checks.

Target alignment. ``global_offset`` (default) adds one offset to the whole target: the weighted mean of seat level minus
target over all seats and the bands in ``REFERENCE_HZ``. ``absolute`` uses the target as given. No seat is ever
aligned on its own, as that would hide the level differences between the seats.

Per band, over the seats with a weight above 0, with weights w_i scaled to a sum of 1, levels L_i and target T:

    weighted mean        sum w_i L_i                                  (dB)
    power average        10 log10(sum w_i 10^(L_i / 10))              (dB)
    spatial deviation    sqrt(sum w_i (L_i - weighted mean)^2)        (dB)
    spread               max L_i - min L_i                            (dB)
    worst deviation      max |L_i - T|                                (dB, the minimax figure)

An EQ before the speakers shifts every seat by the same dB, so it cannot change the spatial deviation or the spread.
The score therefore says how close the seats are to the target, not how alike they are.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import dataclasses
import functools
import json
import math
import os
import sys

from .agent_policy_engine import (IDENTIFY_CEILING_DBFS, LIMITER_DBFS, PLAY_CAP_MIN, SWEEP_CEILING_DBFS,
                                  TWEETER_HIGHPASS_MIN_HZ)
from .dsp_linter import analyze_chain_response, lint_dsp_config
from .multisub_optimizer_engine import (CHUNK_SIZE, DELAY_MS, MONO_LEG_DB, NAME, SAMPLE_RATE_HZ, SUBSONIC_FACTOR,
                                        SUBSONIC_MIN_HZ)
from .target_curves import TargetCurveError, peaking_response_db, read_json_file

SCHEMA_VERSION = 1
BANDS_HZ = (25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0, 630.0, 800.0,
            1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0, 4000.0, 5000.0, 6300.0, 8000.0, 10000.0, 12500.0, 16000.0)

# ---- hard safety limits; no option relaxes them, and both ends are allowed
MAX_EQ_GAIN_DB = 0.0
SHELF_Q_MAX = 0.7071
TOLERANCE = 1e-9

# ---- classification, search and score (shown by ``thresholds``)
SEAT_COUNT = (1, 8)                         # 1 is a degenerate case with a warning
REFERENCE_HZ = (200.0, 2000.0)              # bands for the one global offset
PEAK_DB = 3.0                               # a seat this far above the target has a peak
LOW_SPREAD_DB = 6.0                         # a peak with a wider spread is a local one
MOST_WEIGHT = 0.66                          # share of the weight that makes a peak consistent
NULL_DB = 8.0                               # a seat this far below the target is in a cancellation null
NULL_BLEED_DB = 1.5                         # most that all filters together may cut a null band
LOCAL_DAMPING = 0.5                         # share of a local peak that is cut
MIN_CUT_DB = 1.0                            # a band needs at least this much excess to be a filter centre
GAIN_STEP_DB = 0.5
SEARCH_Q = (0.7, 1.0, 1.4, 2.0, 3.0, 4.3)
MIN_SCORE_GAIN = 0.1                        # a filter that gains less than this is not worth having
SCORE_SCALE_DB = 8.0
WORST_SEAT_SHARE = 0.25
DEFAULT_MAX_FILTERS, DEFAULT_MAX_CUT_DB, DEFAULT_MAX_Q, DEFAULT_GUARD_DB = 6, 9.0, 4.3, 0.5
# limits of the solver options
MAX_FILTERS, MAX_CUT_DB, MAX_Q, GUARD_DB = (0, 10), (0.0, 12.0), (0.7, 6.0), (0.0, 3.0)

TOPOLOGIES = ('stereo', '2.1', 'biamp')
FILTER_TYPES = {'peaking': 'Peaking', 'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}
ALIGNMENTS = ('global_offset', 'absolute')
MAX_INPUT_BYTES = 256 * 1024
LEVEL_DB = (-200.0, 200.0)
CLASSES = ('consistent_peak', 'localized_peak', 'cancellation_null', 'minor_peak', 'ok')
GLOBAL_EQ_NOTE = ('A global EQ shifts every seat by the same dB: spatial deviation and spread are unchanged. The score '
                  'measures fit to the target, not seat-to-seat variation.')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class ConsensusError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeSetupError(ConsensusError):
    """A configuration was asked for settings that break a safety rule."""

    def __init__(self, violations):
        super().__init__('unsafe setup: ' + ' '.join(violations), 'unsafe_setup')
        self.violations = tuple(violations)


# ---- input ---------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Seat:
    name: str
    weight: float
    spl_db: tuple


@dataclasses.dataclass(frozen=True)
class Filter:
    type: str
    freq_hz: float
    q: float
    gain_db: float


@dataclasses.dataclass(frozen=True)
class System:
    topology: str = 'stereo'
    crossover_hz: float = 80.0              # 2.1
    sub_delay_ms: float = 0.0               # 2.1
    tweeter_hpf_hz: object = None           # bi-amp, mandatory there
    enclosure: str = 'sealed'               # of the sub, the mains or the woofers
    port_tuning_hz: object = None
    subsonic_hpf_hz: object = None
    limiter_dbfs: float = -1.0
    sweep_dbfs: float = -20.0
    identify_dbfs: float = -30.0
    play_minutes: float = PLAY_CAP_MIN


@dataclasses.dataclass(frozen=True)
class Solver:
    max_filters: int = DEFAULT_MAX_FILTERS
    max_cut_db: float = DEFAULT_MAX_CUT_DB
    max_q: float = DEFAULT_MAX_Q
    guard_db: float = DEFAULT_GUARD_DB


@dataclasses.dataclass(frozen=True)
class Setup:
    name: str
    seats: tuple
    target_db: tuple = (0.0,) * len(BANDS_HZ)
    alignment: str = ALIGNMENTS[0]
    eq: tuple = ()                          # filters that somebody asks for; only checked and compared
    system: System = System()
    solver: Solver = Solver()


def _finite(value, field):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:
        pass
    raise ConsensusError(f'{field}: must be a finite number')


def _number(value, field, limits):
    number = _finite(value, field)
    if not limits[0] <= number <= limits[1]:
        raise ConsensusError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return number


def _object(value, field, allowed, required=()):
    if not isinstance(value, dict):
        raise ConsensusError(f'{field}: must be an object')
    if any(key not in allowed for key in value):
        raise ConsensusError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    for key in required:
        if key not in value:
            raise ConsensusError(f'{field}.{key}: is missing', 'missing_field')
    return value


def _list(value, field, limits):
    if not isinstance(value, (list, tuple)) or not limits[0] <= len(value) <= limits[1]:
        size = f'{limits[0]}' if limits[0] == limits[1] else f'{limits[0]} to {limits[1]}'
        raise ConsensusError(f'{field}: must be a list of {size} items')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ConsensusError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _name(value, field):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ConsensusError(f'{field}: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or digit')
    return value


def _levels(value, field):
    return tuple(_number(item, f'{field}[{index}]', LEVEL_DB)
                 for index, item in enumerate(_list(value, field, (len(BANDS_HZ),) * 2)))


def _parse_seat(value, index):
    field = f'seats[{index}]'
    _object(value, field, ('name', 'weight', 'spl_db'), ('spl_db',))
    return Seat(_name(value.get('name', f'seat_{index + 1}'), f'{field}.name'),
                _number(value.get('weight', 1.0), f'{field}.weight', (0.0, 1000.0)),
                _levels(value['spl_db'], f'{field}.spl_db'))


def _parse_filter(value, index):
    field = f'eq[{index}]'
    _object(value, field, ('type', 'freq_hz', 'q', 'gain_db'), ('freq_hz', 'q', 'gain_db'))
    return Filter(_choice(value.get('type', 'peaking'), f'{field}.type', tuple(FILTER_TYPES)),
                  _number(value['freq_hz'], f'{field}.freq_hz', (10.0, 20000.0)),
                  _number(value['q'], f'{field}.q', (0.1, 20.0)),
                  _number(value['gain_db'], f'{field}.gain_db', (-60.0, 60.0)))


def _parse_system(value):
    names = tuple(item.name for item in dataclasses.fields(System))
    _object(value, 'system', names)
    base, out = System(), {}
    out['topology'] = _choice(value.get('topology', base.topology), 'system.topology', TOPOLOGIES)
    out['enclosure'] = _choice(value.get('enclosure', base.enclosure), 'system.enclosure', ('sealed', 'ported'))
    out['crossover_hz'] = _number(value.get('crossover_hz', base.crossover_hz), 'system.crossover_hz', (40.0, 200.0))
    # Safety values: any finite number is read, and check_safety judges it.
    for name in ('sub_delay_ms', 'limiter_dbfs', 'sweep_dbfs', 'identify_dbfs', 'play_minutes'):
        out[name] = _finite(value.get(name, getattr(base, name)), f'system.{name}')
    for name, limits in (('tweeter_hpf_hz', (20.0, 20000.0)), ('port_tuning_hz', (10.0, 80.0)),
                         ('subsonic_hpf_hz', (5.0, 200.0))):
        if value.get(name) is not None:
            out[name] = _number(value[name], f'system.{name}', limits)
    if out['enclosure'] == 'sealed' and 'port_tuning_hz' in out:
        raise ConsensusError('system.port_tuning_hz: a sealed box has none; set enclosure to ported')
    return System(**out)


def _parse_solver(value):
    _object(value, 'solver', ('max_filters', 'max_cut_db', 'max_q', 'guard_db'))
    count = value.get('max_filters', DEFAULT_MAX_FILTERS)
    if type(count) is not int or not MAX_FILTERS[0] <= count <= MAX_FILTERS[1]:
        raise ConsensusError(f'solver.max_filters: must be a whole number from {MAX_FILTERS[0]} to {MAX_FILTERS[1]}')
    return Solver(count, _number(value.get('max_cut_db', DEFAULT_MAX_CUT_DB), 'solver.max_cut_db', MAX_CUT_DB),
                  _number(value.get('max_q', DEFAULT_MAX_Q), 'solver.max_q', MAX_Q),
                  _number(value.get('guard_db', DEFAULT_GUARD_DB), 'solver.guard_db', GUARD_DB))


def parse_setup(value):
    """The checked ``Setup`` of a dict, of a preset by its name, or of a Setup, which is checked again."""
    if isinstance(value, Setup):
        try:
            values = dataclasses.asdict(value)
            values['system'] = {key: item for key, item in values['system'].items() if item is not None}
        except (AttributeError, TypeError, ValueError):
            raise ConsensusError('setup: is not built from the classes of this module') from None
        return parse_setup(values)
    if isinstance(value, str):
        value = preset_setup(value)
    _object(value, 'setup', ('name', 'seats', 'target_db', 'alignment', 'eq', 'system', 'solver'), ('seats',))
    seats = tuple(_parse_seat(item, index)
                  for index, item in enumerate(_list(value['seats'], 'seats', SEAT_COUNT)))
    if len({seat.name.casefold() for seat in seats}) != len(seats):
        raise ConsensusError('seats: two seats have the same name', 'duplicate_name')
    if not sum(seat.weight for seat in seats) > 0:
        raise ConsensusError('seats: the weights add up to 0')
    return Setup(_name(value.get('name', 'setup'), 'name'), seats,
                 _levels(value.get('target_db', [0.0] * len(BANDS_HZ)), 'target_db'),
                 _choice(value.get('alignment', ALIGNMENTS[0]), 'alignment', ALIGNMENTS),
                 tuple(_parse_filter(item, index)
                       for index, item in enumerate(_list(value.get('eq', []), 'eq', (0, MAX_FILTERS[1])))),
                 _parse_system(value.get('system', {})), _parse_solver(value.get('solver', {})))


def load_setup_file(path):
    """The checked setup in a regular JSON file."""
    try:
        value = read_json_file(path, 'input', MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise ConsensusError(str(error), error.code) from None
    if not isinstance(value, dict):         # a text would be taken for the name of a preset
        raise ConsensusError('input: must be a JSON object', 'invalid_input')
    return parse_setup(value)


# ---- analysis ------------------------------------------------------------------------------------
def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


def _weights(setup):
    total = sum(seat.weight for seat in setup.seats)
    return [seat.weight / total for seat in setup.seats]


def aligned_target(setup):
    """(target per band in dB, offset in dB) after the one global alignment."""
    setup = parse_setup(setup)
    offset = 0.0
    if setup.alignment == 'global_offset':
        bands = [index for index, freq in enumerate(BANDS_HZ) if REFERENCE_HZ[0] <= freq <= REFERENCE_HZ[1]]
        offset = sum(weight * sum(seat.spl_db[i] - setup.target_db[i] for i in bands) / len(bands)
                     for seat, weight in zip(setup.seats, _weights(setup)))
    return tuple(value + offset for value in setup.target_db), offset


def band_statistics(levels, weights, target):
    """The five figures of one band. Seats with a weight of 0 are left out."""
    pairs = [(level, weight) for level, weight in zip(levels, weights) if weight > 0]
    total = sum(weight for _, weight in pairs)
    pairs = [(level, weight / total) for level, weight in pairs]
    mean = sum(weight * level for level, weight in pairs)
    top = max(level for level, _ in pairs)
    return {
        'mean_db': mean,
        'power_mean_db': top + 10 * math.log10(sum(weight * 10 ** ((level - top) / 10) for level, weight in pairs)),
        'std_db': math.sqrt(sum(weight * (level - mean) ** 2 for level, weight in pairs)),
        'spread_db': top - min(level for level, _ in pairs),
        'worst_deviation_db': max(abs(level - target) for level, _ in pairs)}


def classify(levels, weights, target):
    """One of ``CLASSES`` for one band."""
    excess = [(level - target, weight) for level, weight in zip(levels, weights) if weight > 0]
    values = [value for value, _ in excess]
    spread = max(values) - min(values)
    if max(values) >= PEAK_DB - TOLERANCE:
        share = sum(weight for value, weight in excess if value >= PEAK_DB - TOLERANCE) / sum(w for _, w in excess)
        if spread <= LOW_SPREAD_DB + TOLERANCE and share >= MOST_WEIGHT:
            return 'consistent_peak'
    if min(values) <= -NULL_DB + TOLERANCE:
        return 'cancellation_null'
    if max(values) >= PEAK_DB - TOLERANCE:
        return 'localized_peak' if spread > LOW_SPREAD_DB + TOLERANCE else 'minor_peak'
    return 'ok'


def _advice(kind, freq, seats):
    where = ', '.join(seats)
    if kind == 'cancellation_null':
        return (f'{freq:g} Hz: cancellation null at {where}. No boost: move the seat or the speaker, or integrate '
                'a second sub.')
    return f'{freq:g} Hz: local peak at {where}. Only a dampened cut; check what is near that seat.'


def _bands(setup, levels, target):
    weights = _weights(setup)
    rows = []
    for index, freq in enumerate(BANDS_HZ):
        column = [row[index] for row in levels]
        kind = classify(column, weights, target[index])
        row = {'freq_hz': freq, 'target_db': target[index], 'class': kind,
               **band_statistics(column, weights, target[index])}
        sign = -1 if kind == 'cancellation_null' else 1
        limit = NULL_DB if kind == 'cancellation_null' else PEAK_DB
        row['seats'] = [seat.name for seat, level, weight in zip(setup.seats, column, weights)
                        if weight > 0 and sign * (level - target[index]) >= limit - TOLERANCE]
        rows.append(row)
    return rows


def _seat_rows(setup, levels, target):
    rows = []
    for seat, row in zip(setup.seats, levels):
        error = [level - goal for level, goal in zip(row, target)]
        rows.append({'name': seat.name, 'weight': seat.weight,
                     'rms_error_db': math.sqrt(sum(value * value for value in error) / len(error)),
                     'highest_db': max(error), 'highest_hz': BANDS_HZ[error.index(max(error))],
                     'lowest_db': min(error), 'lowest_hz': BANDS_HZ[error.index(min(error))]})
    return rows


def score(rms_errors, weights):
    """0 to 100 for how close the seats are to the target: 100 is on it at every band and seat."""
    pairs = [(error, weight) for error, weight in zip(rms_errors, weights) if weight > 0]
    total = sum(weight for _, weight in pairs)
    mean = sum(weight * math.exp(-error / SCORE_SCALE_DB) for error, weight in pairs) / total
    worst = math.exp(-max(error for error, _ in pairs) / SCORE_SCALE_DB)
    return 100 * ((1 - WORST_SEAT_SHARE) * mean + WORST_SEAT_SHARE * worst)


def _rounded(value):
    if isinstance(value, float):
        return _tidy(value)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


@functools.lru_cache(maxsize=4096)
def _peak_curve(freq, q, gain):
    return tuple(peaking_response_db(BANDS_HZ, freq, gain, q, SAMPLE_RATE_HZ))


def _shelf_curve(item):
    """The CamillaDSP shelf at the bands, in dB, as dsp_linter calculates it."""
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'capture': {'channels': 1}},
              'filters': {'shelf': {'type': 'Biquad', 'parameters': {
                  'type': FILTER_TYPES[item.type], 'freq': item.freq_hz, 'q': item.q, 'gain': item.gain_db}}},
              'pipeline': [{'type': 'Filter', 'channels': [0], 'names': ['shelf']}]}
    return analyze_chain_response(config, frequencies_hz=list(BANDS_HZ))['channels'][0]['magnitude_db']


def eq_response(filters):
    """The level change in dB at every band of these filters in series."""
    total = [0.0] * len(BANDS_HZ)
    for item in filters:
        curve = _peak_curve(item.freq_hz, item.q, item.gain_db) if item.type == 'peaking' else _shelf_curve(item)
        total = [old + value for old, value in zip(total, curve)]
    return total


def _evaluate(setup, filters, target):
    change = eq_response(filters)
    levels = [[level + delta for level, delta in zip(seat.spl_db, change)] for seat in setup.seats]
    seats, weights = _seat_rows(setup, levels, target), _weights(setup)
    return {'score': score([row['rms_error_db'] for row in seats], weights),
            'worst_seat_rms_db': max(row['rms_error_db'] for row, weight in zip(seats, weights) if weight > 0),
            'seats': seats, 'bands': _bands(setup, levels, target)}


# ---- solver --------------------------------------------------------------------------------------
def _seat_errors(setup, change, target):
    return [math.sqrt(sum((level + delta - goal) ** 2 for level, delta, goal in zip(seat.spl_db, change, target))
                      / len(BANDS_HZ)) for seat in setup.seats]


def guard_violations(setup, filters):
    """The positively weighted seats whose RMS error these filters raise by more than the guard."""
    setup = parse_setup(setup)
    target, _ = aligned_target(setup)
    before = _seat_errors(setup, [0.0] * len(BANDS_HZ), target)
    after = _seat_errors(setup, eq_response(filters), target)
    return [seat.name for seat, old, new in zip(setup.seats, before, after)
            if seat.weight > 0 and new > old + setup.solver.guard_db + TOLERANCE]


def wanted_cuts(bands):
    """How much each band should be cut, in dB of 0 or more. A null is never a reason to cut."""
    result = []
    for row in bands:
        excess = max(row['mean_db'] - row['target_db'], 0.0)
        if row['class'] == 'cancellation_null':
            excess = 0.0
        elif row['class'] == 'localized_peak':
            excess *= LOCAL_DAMPING
        result.append(excess)
    return result


@functools.lru_cache(maxsize=64)
def _solve(setup):
    """Greedy search: each step adds the peaking cut that fits the wanted cuts best without breaking a rule."""
    target, _ = aligned_target(setup)
    bands = _evaluate(setup, (), target)['bands']
    wanted, weights = wanted_cuts(bands), _weights(setup)
    nulls = [index for index, row in enumerate(bands) if row['class'] == 'cancellation_null']
    before = _seat_errors(setup, [0.0] * len(BANDS_HZ), target)
    solver = setup.solver
    steps = int(solver.max_cut_db / GAIN_STEP_DB + TOLERANCE)
    centres = [freq for freq, cut in zip(BANDS_HZ, wanted) if cut >= MIN_CUT_DB]
    chosen, change, current = [], [0.0] * len(BANDS_HZ), score(before, weights)
    while len(chosen) < solver.max_filters:
        best = None
        cost = sum((value + cut) ** 2 for value, cut in zip(change, wanted))
        for freq in centres:
            for q in (q for q in SEARCH_Q if q <= solver.max_q + TOLERANCE):
                for step in range(1, steps + 1):
                    curve = _peak_curve(freq, q, -step * GAIN_STEP_DB)
                    total = [old + value for old, value in zip(change, curve)]
                    trial = sum((value + cut) ** 2 for value, cut in zip(total, wanted))
                    if trial >= (cost if best is None else best[0]) - 1e-6:
                        continue
                    if any(total[index] < -NULL_BLEED_DB for index in nulls) or min(total) < -solver.max_cut_db:
                        continue
                    errors = _seat_errors(setup, total, target)
                    if any(weight > 0 and new > old + solver.guard_db
                           for new, old, weight in zip(errors, before, weights)):
                        continue
                    value = score(errors, weights)
                    if value < current + MIN_SCORE_GAIN:
                        continue
                    best = trial, Filter('peaking', freq, q, -step * GAIN_STEP_DB), total, value
        if best is None:
            break
        _, item, change, current = best
        chosen.append(item)
    chosen = tuple(sorted(chosen, key=lambda item: (item.freq_hz, item.q, item.gain_db)))
    # Checked once more on exactly what is emitted.
    return () if guard_violations(setup, chosen) else chosen


def solve_consensus(setup):
    """The consensus cuts as a tuple of ``Filter``; empty if no cut is useful."""
    return _solve(parse_setup(setup))


# ---- safety --------------------------------------------------------------------------------------
def required_subsonic_hz(port_tuning_hz):
    return max(SUBSONIC_MIN_HZ, SUBSONIC_FACTOR * port_tuning_hz)


def _filter_violations(item, label):
    found = []
    if item.gain_db > MAX_EQ_GAIN_DB + TOLERANCE:
        found.append(f'{label}: a gain of {item.gain_db:+g} dB is a boost; EQ and shelves only cut.')
    if item.type != 'peaking' and item.q > SHELF_Q_MAX + TOLERANCE:
        found.append(f'{label}: a shelf Q of {item.q:g} is above {SHELF_Q_MAX}.')
    return found


def check_safety(setup):
    """The safety rules that a setup breaks, as texts; empty if it is safe."""
    setup = parse_setup(setup)
    system, found = setup.system, []
    target, _ = aligned_target(setup)
    bands = _evaluate(setup, (), target)['bands']
    for index, item in enumerate(setup.eq):
        found += _filter_violations(item, f'eq[{index}]')
        nearest = min(bands, key=lambda row: abs(math.log(row['freq_hz'] / item.freq_hz)))
        if item.gain_db > MAX_EQ_GAIN_DB and nearest['class'] == 'cancellation_null':
            advice = _advice(nearest['class'], nearest['freq_hz'], nearest['seats'])
            found.append(f'eq[{index}]: null boost refused. {advice}')
    if not LIMITER_DBFS[0] - TOLERANCE <= system.limiter_dbfs <= LIMITER_DBFS[1] + TOLERANCE:
        found.append(f'limiter_dbfs: must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.')
    for name, ceiling in (('sweep_dbfs', SWEEP_CEILING_DBFS), ('identify_dbfs', IDENTIFY_CEILING_DBFS)):
        if getattr(system, name) > ceiling + TOLERANCE:
            found.append(f'{name}: must be at most {ceiling:g} dBFS.')
    if not 0 < system.play_minutes <= PLAY_CAP_MIN + TOLERANCE:
        found.append(f'play_minutes: must be above 0 and at most {PLAY_CAP_MIN:g}.')
    if not DELAY_MS[0] <= system.sub_delay_ms <= DELAY_MS[1] + TOLERANCE:
        found.append(f'sub_delay_ms: must be from {DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms.')
    floor = TWEETER_HIGHPASS_MIN_HZ
    if system.tweeter_hpf_hz is None:
        if system.topology == 'biamp':
            found.append(f'tweeter_hpf_hz: bi-amp needs a tweeter high-pass. Add "tweeter_hpf_hz" under "system" in a '
                         f'JSON file given with --input: at least {floor:g} Hz, and as high as your tweeter needs.')
    elif system.tweeter_hpf_hz < floor - TOLERANCE:
        found.append(f'tweeter_hpf_hz: must be at least {floor:g} Hz.')
    if system.enclosure == 'ported':
        if system.port_tuning_hz is None or system.subsonic_hpf_hz is None:
            found.append('ported: port_tuning_hz and subsonic_hpf_hz are both needed.')
        elif system.subsonic_hpf_hz < required_subsonic_hz(system.port_tuning_hz) - TOLERANCE:
            found.append(f'subsonic_hpf_hz: must be at least {required_subsonic_hz(system.port_tuning_hz):g} Hz for a '
                         f'port tuned to {system.port_tuning_hz:g} Hz.')
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
_OUTPUTS = {'stereo': ('left', 'right'), '2.1': ('left', 'right', 'sub'),
            'biamp': ('woofer_left', 'woofer_right', 'tweeter_left', 'tweeter_right')}
_LOW_OUTPUTS = {'stereo': (0, 1), '2.1': (2,), 'biamp': (0, 1)}


def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': _tidy(freq), 'order': 4}}


def build_camilladsp_config(setup, filters=None):
    """A CamillaDSP configuration as a dict. Without ``filters``, the consensus cuts. Unsafe: UnsafeSetupError."""
    setup = parse_setup(setup)
    violations = check_safety(setup)
    filters = solve_consensus(setup) if filters is None else tuple(filters)
    for index, item in enumerate(filters):
        violations += _filter_violations(item, f'filter {index + 1}')
    if violations:
        raise UnsafeSetupError(violations)
    system, topology = setup.system, setup.system.topology
    outputs = _OUTPUTS[topology]
    table = {}
    for index, item in enumerate(filters):
        table[f'consensus_{index + 1}'] = {'type': 'Biquad', 'parameters': {
            'type': FILTER_TYPES[item.type], 'freq': _tidy(item.freq_hz), 'q': _tidy(item.q),
            'gain': _tidy(item.gain_db)}}
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': list(table)}] if table else []
    mixers = {}
    if topology != 'stereo':
        def source(channel, gain=0.0):
            return {'channel': channel, 'gain': gain, 'inverted': False}
        if topology == '2.1':
            mapping = [[source(0)], [source(1)], [source(0, MONO_LEG_DB), source(1, MONO_LEG_DB)]]
        else:
            mapping = [[source(0)], [source(1)], [source(0)], [source(1)]]
        mixers['split'] = {'channels': {'in': 2, 'out': len(outputs)}, 'labels': list(outputs),
                           'mapping': [{'dest': index, 'sources': sources} for index, sources in enumerate(mapping)]}
        pipeline.append({'type': 'Mixer', 'name': 'split'})
    chains = [[] for _ in outputs]
    if system.enclosure == 'ported':
        table['subsonic_highpass'] = _combo('ButterworthHighpass', system.subsonic_hpf_hz)
        for index in _LOW_OUTPUTS[topology]:
            chains[index].append('subsonic_highpass')
    if topology == '2.1':
        table['main_highpass'] = _combo('LinkwitzRileyHighpass', system.crossover_hz)
        table['sub_lowpass'] = _combo('LinkwitzRileyLowpass', system.crossover_hz)
        table['sub_delay'] = {'type': 'Delay', 'parameters': {
            'delay': _tidy(system.sub_delay_ms), 'unit': 'ms', 'subsample': True}}
        chains[0].append('main_highpass')
        chains[1].append('main_highpass')
        chains[2] += ['sub_lowpass', 'sub_delay']
    elif topology == 'biamp':
        table['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', system.tweeter_hpf_hz)
        table['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', system.tweeter_hpf_hz)
        for index in (0, 1):
            chains[index].append('woofer_lowpass')
            chains[index + 2].append('tweeter_highpass')
    table['limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _tidy(system.limiter_dbfs), 'soft_clip': False}}
    pipeline += [{'type': 'Filter', 'channels': [index], 'names': [*chain, 'limiter']}
                 for index, chain in enumerate(chains)]
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    config = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                          'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                          'playback': {**device, 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
              'filters': table}
    if mixers:
        config['mixers'] = mixers
    config['pipeline'] = pipeline
    return config


def to_yaml(config):
    """Block YAML of the sections with one JSON object, which is also YAML, per entry."""
    lines = []
    for section, value in config.items():
        lines.append(f'{section}:')
        if isinstance(value, list):
            lines += [f'  - {json.dumps(item, allow_nan=False)}' for item in value]
        else:
            lines += [f'  {key}: {json.dumps(item, allow_nan=False)}' for key, item in value.items()]
    return '\n'.join(lines)


def parse_emitted_yaml(text):
    """The configuration in a text of ``to_yaml``, so that the emitted text itself is what gets checked."""
    config, section = {}, None
    try:
        for line in text.splitlines():
            if not line or line.startswith('#') or line == '---':
                continue
            if not line.startswith(' '):
                section = line.removesuffix(':')
                if section in config:
                    raise ValueError(section)
                config[section] = None
            elif line.startswith('  - '):
                config[section] = [*(config[section] or []), json.loads(line[4:])]
            else:
                key, value = line[2:].split(': ', 1)
                config[section] = config[section] or {}
                if key in config[section]:
                    raise ValueError(key)
                config[section][key] = json.loads(value)
    except (ValueError, KeyError, TypeError):
        raise ConsensusError('yaml: not a text of this module', 'invalid_input') from None
    return config


def _audit(config, setup):
    system, found = setup.system, []
    extra = set(config) - {'devices', 'filters', 'mixers', 'pipeline'}
    if extra:
        found.append(f"config: sections that are not checked: {', '.join(sorted(extra))}.")
    if config['devices'].get('volume_limit') != 0:
        found.append('devices.volume_limit: must be 0.')
    filters = config.get('filters') or {}
    for name, item in filters.items():
        kind, values = item['type'], item['parameters']
        if kind == 'Biquad' and values['type'] in FILTER_TYPES.values():
            found += _filter_violations(Filter(values['type'].lower(), values['freq'], values['q'], values['gain']),
                                        name)
        elif kind == 'BiquadCombo' and values['type'] in (
                'ButterworthHighpass', 'LinkwitzRileyHighpass', 'LinkwitzRileyLowpass') and values['order'] == 4:
            pass
        elif kind == 'Delay' and values['unit'] == 'ms' and DELAY_MS[0] <= values['delay'] <= DELAY_MS[1]:
            pass
        elif kind == 'Limiter' and LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            pass
        else:
            found.append(f'{name}: this filter or its value is not allowed.')
    for name, mixer in (config.get('mixers') or {}).items():
        if len({row['dest'] for row in mixer['mapping']}) != len(mixer['mapping']):
            found.append(f'mixer {name}: an output is mapped twice.')
        for row in mixer['mapping']:
            total = 0.0
            for source in row['sources']:
                if set(source) != {'channel', 'gain', 'inverted'} or not source['gain'] <= 0:
                    found.append(f'mixer {name}: a source may only have a channel and a gain of 0 dB or lower.')
                total += 10 ** (source['gain'] / 20)
            if total > 1 + 1e-6:
                found.append(f"mixer {name}: the sum for output {row['dest']} can exceed 0 dB.")
    chains = {index: [] for index in range(config['devices']['playback']['channels'])}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            if step.get('bypassed'):
                found.append('pipeline: no step may be bypassed.')
            for index in step['channels']:
                chains[index] += [filters[name] for name in step['names']]
        elif step['type'] != 'Mixer':
            found.append('pipeline: only filters and mixers are allowed.')
        elif any(item['type'] == 'Limiter' for chain in chains.values() for item in chain):
            found.append('pipeline: no mixer may follow a limiter.')

    def corners(index):
        return [item['parameters']['freq'] for item in chains[index]
                if item['type'] == 'BiquadCombo' and item['parameters']['type'].endswith('Highpass')]

    for index, chain in chains.items():
        if not chain or chain[-1]['type'] != 'Limiter':
            found.append(f'output {index}: the chain must end with the limiter.')
    if system.topology == 'biamp':
        for index in (2, 3):
            if not any(freq >= TWEETER_HIGHPASS_MIN_HZ for freq in corners(index)):
                found.append(f'output {index}: the tweeter high-pass is missing.')
    if system.enclosure == 'ported':
        for index in _LOW_OUTPUTS[system.topology]:
            if not any(freq >= required_subsonic_hz(system.port_tuning_hz) - 1e-4 for freq in corners(index)):
                found.append(f'output {index}: the subsonic high-pass is missing.')
    return found


def audit_config(config, setup):
    """The hard rules that any stage of a whole configuration breaks. What cannot be read is a violation."""
    setup = parse_setup(setup)
    try:
        return _audit(config, setup)
    except Exception as error:  # fail closed
        return [f'config: cannot be checked ({type(error).__name__}).']


def lint_config(setup, config):
    setup = parse_setup(setup)
    system = setup.system
    options = {'speaker_mode': system.topology}
    if system.topology == 'biamp':
        options['tweeter_channels'] = [2, 3]
    if system.enclosure == 'ported':
        options.update(ported_sub_channels=list(_LOW_OUTPUTS[system.topology]), port_tuning_hz=system.port_tuning_hz)
    report = lint_dsp_config(config, **options)
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def emit_camilladsp_yaml(setup):
    """The YAML text for the consensus cuts, with notes for the reader."""
    setup = parse_setup(setup)
    config = build_camilladsp_config(setup)
    system = setup.system
    notes = [f'Consensus EQ: {setup.name} ({system.topology})',
             f"Outputs: {', '.join(f'{index} {name}' for index, name in enumerate(_OUTPUTS[system.topology]))}",
             'Replace both device names, and set the format and channel counts of your interface.',
             f"Play cap: {system.play_minutes:g} min. This setup's levels: sweeps at most {system.sweep_dbfs:g} dBFS "
             f'(hard ceiling {SWEEP_CEILING_DBFS:g}), identify at most {system.identify_dbfs:g} dBFS (hard ceiling '
             f'{IDENTIFY_CEILING_DBFS:g}).',
             'CamillaDSP does not enforce the play cap or these levels.',
             'Never boost, and never remove the limiter or a high-pass.']
    if setup.eq:
        notes.append(f'NOT INCLUDED: the filters stated in "eq" of this setup ({len(setup.eq)}). This configuration '
                     'has the consensus cuts only.')
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


# ---- reports -------------------------------------------------------------------------------------
def _warnings(setup, bands):
    found = []
    if len(setup.seats) == 1:
        found.append('One seat: nothing can be said about the differences in the room.')
    elif sum(seat.weight > 0 for seat in setup.seats) == 1:
        found.append('Only one seat has a weight above 0: nothing can be said about the differences in the room.')
    found += [_advice(row['class'], row['freq_hz'], row['seats']) for row in bands
              if row['class'] in ('localized_peak', 'cancellation_null')]
    return found


def _report(kind, setup, **parts):
    target, offset = aligned_target(setup)
    bands = _evaluate(setup, (), target)['bands']
    violations, warnings = check_safety(setup), _warnings(setup, bands)
    verdict = 'fail' if violations else 'warn' if warnings else 'pass'
    return {'schema_version': SCHEMA_VERSION, 'report': kind, 'applied': False, 'live_sound_changed': False,
            'name': setup.name, 'verdict': verdict, 'ok': not violations, 'violations': violations,
            'warnings': warnings, 'alignment': {'mode': setup.alignment, 'offset_db': _tidy(offset)}, **parts,
            'safety_note': SAFETY_NOTE}


def analyze(setup):
    """The statistics and class of every band."""
    setup = parse_setup(setup)
    target, _ = aligned_target(setup)
    return _report('analyze', setup, bands=_rounded(_evaluate(setup, (), target)['bands']))


def seats(setup):
    """How far each seat is from the target."""
    setup = parse_setup(setup)
    target, _ = aligned_target(setup)
    return _report('seats', setup, seats=_rounded(_evaluate(setup, (), target)['seats']))


def _consensus_parts(setup):
    target, _ = aligned_target(setup)
    filters = solve_consensus(setup)
    before, after = _evaluate(setup, (), target), _evaluate(setup, filters, target)
    deltas = [{'name': old['name'], 'rms_before_db': old['rms_error_db'], 'rms_after_db': new['rms_error_db'],
               'delta_db': new['rms_error_db'] - old['rms_error_db']}
              for old, new in zip(before['seats'], after['seats'])]
    return _rounded({'filters': [dataclasses.asdict(item) for item in filters], 'before': before, 'after': after,
                     'seat_deltas': deltas, 'note': GLOBAL_EQ_NOTE})


def consensus(setup):
    """The cuts with the score, the worst seat and every seat before and after. A refused setup gets none."""
    setup = parse_setup(setup)
    refused = check_safety(setup)
    return _report('consensus', setup, consensus=None if refused else _consensus_parts(setup))


def compare(setup):
    """No EQ, the filters stated in the setup, and the consensus cuts. A refused setup gets none."""
    setup = parse_setup(setup)
    columns = None
    if not check_safety(setup):
        target, _ = aligned_target(setup)
        columns = {}
        for name, filters in (('flat', ()), ('stated', setup.eq), ('consensus', solve_consensus(setup))):
            found = _evaluate(setup, filters, target)
            columns[name] = _rounded({'filters': len(filters), 'score': found['score'],
                                      'worst_seat_rms_db': found['worst_seat_rms_db'],
                                      'guard_broken_at': guard_violations(setup, filters)})
    return _report('compare', setup, columns=columns, note=GLOBAL_EQ_NOTE)


def dsp_config(setup, topology=None):
    """The YAML, only if the emitted text passes the audit and the linter without a warning."""
    setup = parse_setup(setup)
    if topology is not None:
        _choice(topology, 'topology', TOPOLOGIES)
        setup = dataclasses.replace(setup, system=dataclasses.replace(setup.system, topology=topology))
    yaml_text, lint, extra = None, None, []
    if not check_safety(setup):
        text = emit_camilladsp_yaml(setup)
        config = parse_emitted_yaml(text)
        lint = lint_config(setup, config)
        extra = [*audit_config(config, setup), *lint['violations'], *lint['warnings']]
        emitted = [Filter(item['parameters']['type'].lower(), item['parameters']['freq'], item['parameters']['q'],
                          item['parameters']['gain'])
                   for name, item in config['filters'].items() if name.startswith('consensus_')]
        extra += [f'guard: {name} gets worse than allowed.' for name in guard_violations(setup, emitted)]
        if lint['verdict'] != 'pass' and not extra:
            extra.append('dsp_linter does not pass the configuration.')
        if not extra:
            yaml_text = text
    report = _report('dsp-config', setup, topology=setup.system.topology, lint=lint, yaml=yaml_text)
    if extra:
        report.update(verdict='fail', ok=False, violations=[*report['violations'], *extra])
    return report


def thresholds():
    """Every named limit that the analysis, the search and the safety rules use."""
    return {
        'seat_count': list(SEAT_COUNT), 'reference_hz': list(REFERENCE_HZ), 'peak_db': PEAK_DB,
        'low_spread_db': LOW_SPREAD_DB, 'most_weight': MOST_WEIGHT, 'null_db': NULL_DB,
        'null_bleed_db': NULL_BLEED_DB, 'local_damping': LOCAL_DAMPING, 'min_cut_db': MIN_CUT_DB,
        'gain_step_db': GAIN_STEP_DB, 'search_q': list(SEARCH_Q), 'min_score_gain': MIN_SCORE_GAIN,
        'score_scale_db': SCORE_SCALE_DB, 'worst_seat_share': WORST_SEAT_SHARE,
        'default_max_filters': DEFAULT_MAX_FILTERS, 'default_max_cut_db': DEFAULT_MAX_CUT_DB,
        'default_max_q': DEFAULT_MAX_Q, 'default_guard_db': DEFAULT_GUARD_DB,
        'max_eq_gain_db': MAX_EQ_GAIN_DB, 'shelf_q_max': SHELF_Q_MAX, 'limiter_dbfs': list(LIMITER_DBFS),
        'sweep_ceiling_dbfs': SWEEP_CEILING_DBFS, 'identify_ceiling_dbfs': IDENTIFY_CEILING_DBFS,
        'tweeter_hpf_min_hz': TWEETER_HIGHPASS_MIN_HZ, 'sub_delay_ms': list(DELAY_MS),
        'subsonic_min_hz': SUBSONIC_MIN_HZ, 'subsonic_factor': SUBSONIC_FACTOR, 'play_cap_min': PLAY_CAP_MIN}


# ---- presets -------------------------------------------------------------------------------------
def _spl(changes, base=80.0):
    """29 levels: ``base`` with some bands raised or lowered."""
    return [base + changes.get(freq, 0.0) for freq in BANDS_HZ]


def _seat(name, changes, weight=1.0, base=80.0):
    return {'name': name, 'weight': weight, 'spl_db': _spl(changes, base)}


PRESETS = {
    'two-bay-workbench-and-hood': {
        'description': 'Two seats with the same bass peaks',
        'seats': [_seat('workbench', {63: 6, 80: 7, 100: 4, 125: 5, 31.5: -2}),
                  _seat('hood', {63: 5, 80: 6, 100: 3.5, 125: 6, 31.5: -3}, base=79.0)]},
    'three-zone-shop-uniform': {
        'description': 'Three zones that are much alike, 2.1',
        'seats': [_seat('bench', {100: 4.5, 125: 5, 2500: 1}), _seat('lathe', {100: 4, 125: 4.5}),
                  _seat('door', {100: 5, 125: 4, 2500: -1})],
        'system': {'topology': '2.1', 'sub_delay_ms': 3.5}},
    'corner-boom-all-seats': {
        'description': 'A corner sub that booms at every seat, ported, 2.1',
        'seats': [_seat('bench', {50: 9, 63: 10, 80: 7}), _seat('lift', {50: 8, 63: 9, 80: 6}),
                  _seat('chest', {50: 10, 63: 9, 80: 7}), _seat('sofa', {50: 9, 63: 8, 80: 6})],
        'system': {'topology': '2.1', 'enclosure': 'ported', 'port_tuning_hz': 30.0, 'subsonic_hpf_hz': 22.0,
                   'limiter_dbfs': -3.0}},
    'localized-toolchest-peak-warn': {
        'description': 'WARN: a peak at the tool chest only',
        'seats': [_seat('bench', {63: 5, 80: 4}), _seat('lift', {63: 5, 80: 4}),
                  _seat('toolchest', {63: 5, 80: 4, 160: 11})]},
    'severe-seat-null-divergence-warn': {
        'description': 'WARN: one seat in a deep null at 80 Hz',
        'seats': [_seat('bench', {63: 5, 80: 2, 125: 5}), _seat('lift', {63: 5, 80: 2, 125: 5}),
                  _seat('stool', {63: 4, 80: -16, 125: 5})]},
    'weighted-workbench-priority': {
        'description': 'The workbench counts four times, bi-amp',
        'seats': [_seat('workbench', {200: 5, 250: 4, 4000: 4}, weight=4.0), _seat('bay', {200: 2, 4000: 3.5}),
                  _seat('doorway', {200: 1, 4000: 3})],
        'system': {'topology': 'biamp', 'tweeter_hpf_hz': 2200.0}},
    'single-seat-degenerate-warn': {
        'description': 'WARN: one seat only',
        'seats': [_seat('bench', {63: 7, 80: 5})]},
    'unsafe-null-boost-fail': {
        'description': 'FAIL: a boost is asked for in a null',
        'seats': [_seat('bench', {80: -15}), _seat('lift', {80: -12})],
        'eq': [{'type': 'peaking', 'freq_hz': 80.0, 'q': 3.0, 'gain_db': 6.0}]},
}


def preset_setup(name):
    """A preset as a dict for ``parse_setup``; a copy that can be changed."""
    if not isinstance(name, str) or name not in PRESETS:
        raise ConsensusError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    values = json.loads(json.dumps(PRESETS[name]))
    del values['description']
    return {'name': name, **values}


def list_presets():
    """Every preset with the verdict of its own analysis."""
    result = []
    for name, values in PRESETS.items():
        report = seats(name)
        result.append({'name': name, 'description': values['description'], 'seats': len(report['seats']),
                       'verdict': report['verdict']})
    return result


# ---- command line --------------------------------------------------------------------------------
def _filter_text(filters):
    if not filters:
        return ['  No useful cut was found: zero filters.']
    return [f"    {item['freq_hz']:>7g} Hz  Q {item['q']:<4g} {item['gain_db']:>+6.1f} dB" for item in filters]


def format_report(report):
    """A report for people."""
    kind = report['report']
    if kind == 'dsp-config' and report['yaml'] is not None:
        return '\n'.join([*(f'# WARN: {text}' for text in report['warnings']), report['yaml'].rstrip('\n')])
    if kind == 'dsp-config':                # comments only, so that a redirected refusal is no configuration
        return '\n'.join([f"# {report['name']}: fail, no configuration",
                          *(f'#   {text}' for text in report['violations'])])
    lines = [f"{report['name']}: {report['verdict']}"]
    if kind == 'analyze':
        lines.append('  Hz       mean  power    std spread  worst  class')
        lines += [f"  {row['freq_hz']:<7g}{row['mean_db']:>6.1f} {row['power_mean_db']:>6.1f} {row['std_db']:>6.1f} "
                  f"{row['spread_db']:>6.1f} {row['worst_deviation_db']:>6.1f}  {row['class']}"
                  for row in report['bands']]
    elif kind == 'seats':
        lines.append('  Seat          weight  RMS error  highest at Hz    lowest at Hz')
        lines += [f"  {row['name']:<13} {row['weight']:>6g} {row['rms_error_db']:>10.2f} {row['highest_db']:>+8.1f} "
                  f"{row['highest_hz']:>6g} {row['lowest_db']:>+8.1f} {row['lowest_hz']:>6g}"
                  for row in report['seats']]
    elif kind == 'consensus' and report['consensus'] is not None:
        found = report['consensus']
        before, after = found['before'], found['after']
        lines += [f"  Score (fit to target, 0 to 100)  {before['score']:.2f} -> {after['score']:.2f}",
                  f"  Worst-seat RMS error, dB         {before['worst_seat_rms_db']:.2f} -> "
                  f"{after['worst_seat_rms_db']:.2f}",
                  '  Seat           RMS before  RMS after  delta',
                  *(f"    {row['name']:<13} {row['rms_before_db']:>8.2f} {row['rms_after_db']:>10.2f} "
                    f"{row['delta_db']:>+6.2f}" for row in found['seat_deltas']),
                  '  Cuts:', *_filter_text(found['filters']), f"  {found['note']}"]
    elif kind == 'compare' and report['columns'] is not None:
        lines.append('  EQ           filters   score  worst RMS dB  guard broken at')
        lines += [f"  {name:<12} {item['filters']:>7} {item['score']:>7.2f} {item['worst_seat_rms_db']:>13.2f}  "
                  f"{', '.join(item['guard_broken_at']) or '-'}" for name, item in report['columns'].items()]
        lines.append(f"  {report['note']}")
    lines += [*(f'  WARN: {text}' for text in report['warnings']),
              *(f'  REFUSED: {text}' for text in report['violations'])]
    return '\n'.join([*lines, report['safety_note']])


def _emit(text, error=False):
    """Print a text. A reader that left is no error. False says that the text was not written."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:
        return True
    try:
        print(text, file=stream, flush=True)
    except OSError as failure:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not error and not isinstance(failure, BrokenPipeError):
            raise ConsensusError(f"output: {failure.strerror or 'cannot be written'}", 'output_failed') from None
        return False
    return True


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _emit(f"error: {' '.join(message.split())}", error=True)
        sys.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_COMMANDS = {
    'analyze': (analyze, 'statistics and class of every band'),
    'seats': (seats, 'how far each seat is from the target'),
    'consensus': (consensus, 'search the cut-only EQ for all seats'),
    'compare': (compare, 'compare no EQ, the stated filters and the consensus'),
    'dsp-config': (dsp_config, 'print the CamillaDSP configuration'),
}
_LISTINGS = {'presets': 'list the presets', 'thresholds': 'show every limit'}
_EXIT = {'pass': 0, 'warn': 1, 'fail': 2}


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.multi_seat_eq_consensus_engine', allow_abbrev=False,
                     description='One cut-only EQ for 2 to 8 weighted seats. Read-only.',
                     epilog='Exit status: 0 pass, 1 warn, 2 fail, refused or unusable input.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, (_, text) in _COMMANDS.items():
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        source.add_argument('--input', metavar='PATH', help=f'JSON file, at most {MAX_INPUT_BYTES // 1024} KB')
        if name == 'dsp-config':
            command.add_argument('--topology', choices=TOPOLOGIES, help='instead of the one of the setup')
        command.add_argument('--json', action='store_true', help='print JSON')
    for name, text in _LISTINGS.items():
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _run(argv):
    options = _parser().parse_args(argv)
    if options.command == 'presets':
        found = list_presets()
        _emit(_json({'schema_version': SCHEMA_VERSION, 'presets': found}) if options.json else '\n'.join(
            f"{item['name']:<34} {item['verdict']:<5} {item['seats']} seat{'' if item['seats'] == 1 else 's'}. "
            f"{item['description']}" for item in found))
        return 0
    if options.command == 'thresholds':
        found = thresholds()
        _emit(_json({'schema_version': SCHEMA_VERSION, 'thresholds': found}) if options.json else '\n'.join(
            f'{name:<24} {json.dumps(value)}' for name, value in found.items()))
        return 0
    try:
        setup = preset_setup(options.preset) if options.preset is not None else load_setup_file(options.input)
        extra = {'topology': options.topology} if options.command == 'dsp-config' else {}
        report = _COMMANDS[options.command][0](setup, **extra)
    except ConsensusError as error:
        if not options.json or _emit(_json({'ok': False, 'error': {'code': error.code, 'message': error.message}})):
            _emit(f'error: {error.message}', error=True)
        return 2
    _emit(_json(report) if options.json else format_report(report))
    return _EXIT[report['verdict']]


def main(argv=None):
    """Run one command. 0 is pass, 1 warn, 2 fail, refused, unusable input or an output that cannot be written."""
    try:
        return _run(argv)
    except ConsensusError as error:          # only from the output: _run reports the others itself
        _emit(f'error: {error.message}', error=True)
        return 2


if __name__ == '__main__':
    sys.exit(main())
