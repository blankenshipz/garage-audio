"""Spatial averaging of 2 to 12 microphone positions, and cut-only EQ of the peaks that all of them share (stdlib only).

``analyze`` takes magnitude curves on one common frequency grid, from fixed positions or from the passes of a Moving
Mic Method (MMM) grid. Per frequency, over the N positions with levels L_i in dB:

    power average        10 log10(mean(10^(L_i / 10)))        the "spatial average", also called the RMS average
    magnitude average    mean(L_i)
    sigma                sqrt(mean((L_i - magnitude average)^2))        population standard deviation
    spread               max(L_i) - min(L_i)

The deviation is the power average minus the target. Each frequency gets one class, in this order:

    SPATIAL_NULL_NEVER_BOOST        deviation <= -4.0 dB
    LOCAL_INTERFERENCE_DO_NOT_EQ    sigma > 3.5 dB, even if the deviations of the positions average out
    GLOBAL_MODE_CUT_SAFE            sigma <= 2.5 dB and deviation >= +2.5 dB
    NEUTRAL_NO_ACTION               any other deviation of 1.5 dB or more

An anomaly is a contiguous run of one class. Only GLOBAL_MODE_CUT_SAFE gets filters, and those only cut.

An EQ before the speakers shifts every position by the same dB. It moves the average, but never sigma or the spread.
Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import dataclasses
import functools
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import analyze_chain_response, lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, NAME, SAMPLE_RATE_HZ
from .target_curves import TargetCurveError, peaking_response_db, read_json_file

SCHEMA_VERSION = 1

# ---- classes and their thresholds
GLOBAL_MODE_CUT_SAFE = 'GLOBAL_MODE_CUT_SAFE'
LOCAL_INTERFERENCE_DO_NOT_EQ = 'LOCAL_INTERFERENCE_DO_NOT_EQ'
SPATIAL_NULL_NEVER_BOOST = 'SPATIAL_NULL_NEVER_BOOST'
NEUTRAL_NO_ACTION = 'NEUTRAL_NO_ACTION'
CLASSES = (GLOBAL_MODE_CUT_SAFE, LOCAL_INTERFERENCE_DO_NOT_EQ, SPATIAL_NULL_NEVER_BOOST, NEUTRAL_NO_ACTION)
CUT_SAFE_SIGMA_DB = 2.5
CUT_SAFE_EXCESS_DB = 2.5
LOCAL_SIGMA_DB = 3.5
NULL_DEVIATION_DB = -4.0
NOTICE_DB = 1.5                             # smaller deviations are no anomaly

# ---- hard safety limits; no option relaxes them, and both ends are allowed
POSITION_COUNT = (2, 12)
FREQUENCY_HZ = (20.0, 20000.0)
SAMPLE_RATES_HZ = (44100, 192000)
FILTER_COUNT = (0, 12)
CUT_DB = (-24.0, 0.0)                       # range of max_cut_db, a depth given as a negative number
FILTER_Q = (0.5, 10.0)
SHELF_Q = (0.1, 0.7071)
SHELF_GAIN_DB = (-12.0, 0.0)

# ---- input limits, defaults and search
GRID_POINTS = (8, 1024)
LEVEL_DB = (-200.0, 200.0)
MAX_INPUT_BYTES = 2 * 1024 * 1024
REFERENCE_HZ = (200.0, 2000.0)              # the median here is the target level if none is given
DEFAULT_MAX_FILTERS, DEFAULT_MAX_CUT_DB, DEFAULT_LIMITER_DBFS = 6, -12.0, -1.0
SEARCH_Q = (0.5, 0.7, 1.0, 1.4, 2.0, 2.8, 4.0, 5.6, 8.0, 10.0)
SEARCH_SHARES = (1.0, 0.85, 0.7, 0.5, 0.25)  # shares of the remaining excess that are tried as the cut
SEARCH_REGIONS = 8                          # highest regions looked at for each filter
GAIN_STEP_DB = 0.1
MIN_EXCESS_DB = 1.0                         # less remaining excess than this is not worth a filter
MIN_GAIN_IN_RMS_DB = 0.02                   # a filter must lower the RMS error by at least this much
TOLERANCE = 1e-9

SHELF_TYPES = {'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
_FIELDS = ('name', 'positions', 'target_level_db', 'target_curve', 'max_filters', 'max_cut_db', 'limiter_dbfs',
           'shelf', 'sample_rate_hz', 'allow_boost')


class SpatialAveragingError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(SpatialAveragingError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


@dataclasses.dataclass(frozen=True)
class Filter:
    freq_hz: float
    q: float
    gain_db: float
    type: str = 'peaking'


@dataclasses.dataclass(frozen=True)
class Request:
    """A checked request. ``target_db`` is None until the level is known; see ``target_levels``."""
    name: str
    names: tuple
    frequencies_hz: tuple
    levels_db: tuple                        # one tuple per position
    target_level_db: object = None
    target_shape_db: tuple = ()             # on the grid, relative to the target level
    max_filters: int = DEFAULT_MAX_FILTERS
    max_cut_db: float = DEFAULT_MAX_CUT_DB
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    shelf: object = None
    sample_rate_hz: int = SAMPLE_RATE_HZ


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits, error=SpatialAveragingError):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise SpatialAveragingError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise error(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0               # no -0.0


def _object(value, field, allowed, required=()):
    if not isinstance(value, dict):
        raise SpatialAveragingError(f'{field}: must be an object')
    if any(key not in allowed for key in value):
        raise SpatialAveragingError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    for key in required:
        if key not in value:
            raise SpatialAveragingError(f'{field}.{key}: is missing', 'missing_field')
    return value


def _name(value, field):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise SpatialAveragingError(
            f'{field}: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or digit')
    return value


def _list(value, field, sizes):
    if not isinstance(value, (list, tuple)) or not sizes[0] <= len(value) <= sizes[1]:
        raise SpatialAveragingError(f'{field}: must be a list of {sizes[0]} to {sizes[1]} numbers')
    return value


def _curve(value, field, sizes):
    """(frequencies, levels) of an object with two lists of the same length."""
    freqs = tuple(_number(item, f'{field}.frequencies_hz[{index}]', FREQUENCY_HZ)
                  for index, item in enumerate(_list(value['frequencies_hz'], f'{field}.frequencies_hz', sizes)))
    if any(high <= low for low, high in zip(freqs, freqs[1:])):
        raise SpatialAveragingError(f'{field}.frequencies_hz: must rise from each value to the next')
    levels = tuple(_number(item, f'{field}.magnitude_db[{index}]', LEVEL_DB)
                   for index, item in enumerate(_list(value['magnitude_db'], f'{field}.magnitude_db', sizes)))
    if len(levels) != len(freqs):
        raise SpatialAveragingError(f'{field}: {len(freqs)} frequencies but {len(levels)} levels')
    return freqs, levels


def _interpolated(curve, freqs):
    """The curve at other frequencies: straight lines over log frequency, held at both ends."""
    known, levels = curve
    out, index = [], 0
    for freq in freqs:
        while index < len(known) and known[index] < freq:
            index += 1
        if index == 0:
            out.append(levels[0])
        elif index == len(known):
            out.append(levels[-1])
        else:
            share = math.log(freq / known[index - 1]) / math.log(known[index] / known[index - 1])
            out.append(levels[index - 1] + share * (levels[index] - levels[index - 1]))
    return tuple(out)


def _parse_shelf(value):
    _object(value, 'shelf', ('type', 'freq_hz', 'q', 'gain_db'), ('type', 'freq_hz', 'q', 'gain_db'))
    if not isinstance(value['type'], str) or value['type'] not in SHELF_TYPES:
        raise SpatialAveragingError(f"shelf.type: must be one of {', '.join(SHELF_TYPES)}")
    return Filter(_number(value['freq_hz'], 'shelf.freq_hz', FREQUENCY_HZ),
                  _number(value['q'], 'shelf.q', SHELF_Q, UnsafeRequestError),
                  _number(value['gain_db'], 'shelf.gain_db', SHELF_GAIN_DB, UnsafeRequestError), value['type'])


def parse_request(value):
    """The checked ``Request`` of a dict or of the name of a preset. Anything unsafe or unusable raises."""
    if isinstance(value, Request):
        return value
    if isinstance(value, str):
        value = preset_request(value)
    _object(value, 'request', _FIELDS, ('positions',))
    boost = value.get('allow_boost', False)
    if boost is not False:
        if boost is not True:
            raise SpatialAveragingError('allow_boost: must be false')
        raise UnsafeRequestError('allow_boost: boosting is never allowed. A null is a cancellation: more power adds '
                                 'excursion and heat, not level. Move the speaker or the sub instead.')
    positions = value['positions']
    if not isinstance(positions, (list, tuple)):
        raise SpatialAveragingError('positions: must be a list')
    if not POSITION_COUNT[0] <= len(positions) <= POSITION_COUNT[1]:
        raise UnsafeRequestError(f'positions: {POSITION_COUNT[0]} to {POSITION_COUNT[1]} microphone positions are '
                                 f'needed, not {len(positions)}. One spot cannot tell a room mode from interference.')
    names, grid, levels = [], None, []
    for index, item in enumerate(positions):
        field = f'positions[{index}]'
        _object(item, field, ('name', 'frequencies_hz', 'magnitude_db'), ('name', 'frequencies_hz', 'magnitude_db'))
        names.append(_name(item['name'], f'{field}.name'))
        freqs, curve = _curve(item, field, GRID_POINTS)
        if grid is None:
            grid = freqs
        elif freqs != grid:
            raise SpatialAveragingError(f'{field}.frequencies_hz: differs from positions[0]; export every position on '
                                        'the same frequency grid', 'grid_mismatch')
        levels.append(curve)
    if len({name.casefold() for name in names}) != len(names):
        raise SpatialAveragingError('positions: two positions have the same name', 'duplicate_name')
    count = value.get('max_filters', DEFAULT_MAX_FILTERS)
    if type(count) is not int or not FILTER_COUNT[0] <= count <= FILTER_COUNT[1]:
        raise UnsafeRequestError(f'max_filters: must be a whole number from {FILTER_COUNT[0]} to {FILTER_COUNT[1]}')
    rate = value.get('sample_rate_hz', SAMPLE_RATE_HZ)
    if type(rate) is not int or not SAMPLE_RATES_HZ[0] <= rate <= SAMPLE_RATES_HZ[1]:
        raise UnsafeRequestError(
            f'sample_rate_hz: must be a whole number from {SAMPLE_RATES_HZ[0]} to {SAMPLE_RATES_HZ[1]}')
    level, shape, shelf = value.get('target_level_db'), value.get('target_curve'), value.get('shelf')
    if shape is not None:
        _object(shape, 'target_curve', ('frequencies_hz', 'magnitude_db'), ('frequencies_hz', 'magnitude_db'))
        shape = _interpolated(_curve(shape, 'target_curve', (2, GRID_POINTS[1])), grid)
    return Request(
        _name(value.get('name', 'request'), 'name'), tuple(names), grid, tuple(levels),
        None if level is None else _number(level, 'target_level_db', LEVEL_DB), shape or (0.0,) * len(grid), count,
        _number(value.get('max_cut_db', DEFAULT_MAX_CUT_DB), 'max_cut_db', CUT_DB, UnsafeRequestError),
        _number(value.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_dbfs', LIMITER_DBFS, UnsafeRequestError),
        None if shelf is None else _parse_shelf(shelf), rate)


def load_request_file(path):
    """The checked request in a regular JSON file."""
    try:
        value = read_json_file(path, 'input', MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise SpatialAveragingError(str(error), error.code) from None
    if not isinstance(value, dict):         # a text would be taken for the name of a preset
        raise SpatialAveragingError('input: must be a JSON object')
    return parse_request(value)


# ---- spatial statistics --------------------------------------------------------------------------
def power_average_db(levels):
    """10 log10 of the mean power of these levels in dB."""
    top = max(levels)                       # taken out, so that no level overflows
    return top + 10 * math.log10(math.fsum(10 ** ((level - top) / 10) for level in levels) / len(levels))


def magnitude_average_db(levels):
    """The plain mean of the dB values."""
    return math.fsum(levels) / len(levels)


def spatial_sigma_db(levels):
    """The population standard deviation of the dB values."""
    mean = magnitude_average_db(levels)
    return math.sqrt(math.fsum((level - mean) ** 2 for level in levels) / len(levels))


def spatial_spread_db(levels):
    """The highest minus the lowest level."""
    return max(levels) - min(levels)


def spatial_statistics(curves):
    """The four figures at every frequency, from one curve per position."""
    columns = list(zip(*curves))
    return {'power_average_db': [power_average_db(column) for column in columns],
            'magnitude_average_db': [magnitude_average_db(column) for column in columns],
            'sigma_db': [spatial_sigma_db(column) for column in columns],
            'spread_db': [spatial_spread_db(column) for column in columns]}


def _median(values):
    ordered, middle = sorted(values), len(values) // 2
    return ordered[middle] if len(values) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def target_levels(request, average):
    """(target at every frequency, its level, where that level comes from)."""
    level, source = request.target_level_db, 'given'
    if level is None:
        apart = [value - shape for value, shape in zip(average, request.target_shape_db)]
        middle = [value for value, freq in zip(apart, request.frequencies_hz)
                  if REFERENCE_HZ[0] <= freq <= REFERENCE_HZ[1]]
        level = _median(middle or apart)
        source = 'median_200_to_2000_hz' if middle else 'median_of_the_grid'
    return [level + shape for shape in request.target_shape_db], level, source


# ---- anomalies -----------------------------------------------------------------------------------
def classify(deviation_db, sigma_db):
    """The class of one frequency, or None if there is nothing to report."""
    if deviation_db <= NULL_DEVIATION_DB + TOLERANCE:
        return SPATIAL_NULL_NEVER_BOOST
    if sigma_db > LOCAL_SIGMA_DB + TOLERANCE:
        return LOCAL_INTERFERENCE_DO_NOT_EQ
    if deviation_db >= CUT_SAFE_EXCESS_DB - TOLERANCE and sigma_db <= CUT_SAFE_SIGMA_DB + TOLERANCE:
        return GLOBAL_MODE_CUT_SAFE
    return NEUTRAL_NO_ACTION if abs(deviation_db) >= NOTICE_DB - TOLERANCE else None


_ADVICE = {
    GLOBAL_MODE_CUT_SAFE: 'Every position has this peak. A cut-only parametric EQ is safe; bass traps also help.',
    LOCAL_INTERFERENCE_DO_NOT_EQ: 'Do not use a narrow PEQ here: the positions disagree, so fixing one seat degrades '
                                  'the other garage zones. Treat the reflection, or move the speaker or the seat.',
    SPATIAL_NULL_NEVER_BOOST: 'Never boost (0.0 dB allowed): the sound cancels here, and more power only costs '
                              'headroom and excursion. Move the speaker or the sub, or use more than one sub.',
    NEUTRAL_NO_ACTION: 'No EQ: too small, or not consistent enough between the positions, to correct safely.'}


def find_anomalies(freqs, deviation, sigma, spread):
    """The contiguous runs of one class, from low to high. Each has the indexes ``first`` and ``last``."""
    runs = []
    for index, kind in enumerate(map(classify, deviation, sigma)):
        if runs and runs[-1][0] == kind:
            runs[-1][2] = index
        else:
            runs.append([kind, index, index])
    result = []
    for place, (kind, first, last) in enumerate(runs):
        if kind is None:
            continue
        inside = range(first, last + 1)
        if kind == NEUTRAL_NO_ACTION and max(abs(deviation[i]) for i in inside) < CUT_SAFE_EXCESS_DB and any(
                0 <= near < len(runs) and runs[near][0] not in (None, NEUTRAL_NO_ACTION)
                for near in (place - 1, place + 1)):
            continue                        # only the skirt of the anomaly next to it
        by = sigma if kind == LOCAL_INTERFERENCE_DO_NOT_EQ else [abs(value) for value in deviation]
        center = max(inside, key=by.__getitem__)
        result.append({
            'classification': kind, 'first': first, 'last': last,
            'low_hz': freqs[first], 'high_hz': freqs[last], 'center_hz': freqs[center],
            'deviation_db': deviation[center],
            'mean_deviation_db': magnitude_average_db([deviation[i] for i in inside]),
            'mean_sigma_db': magnitude_average_db([sigma[i] for i in inside]),
            'max_sigma_db': max(sigma[i] for i in inside), 'max_spread_db': max(spread[i] for i in inside),
            'eq_eligible': kind == GLOBAL_MODE_CUT_SAFE, 'max_boost_db': 0.0, 'recommendation': _ADVICE[kind]})
    return result


# ---- filters -------------------------------------------------------------------------------------
@functools.lru_cache(maxsize=2048)
def _response(item, freqs, rate):
    if item.type == 'peaking':
        return tuple(peaking_response_db(freqs, item.freq_hz, item.gain_db, item.q, rate))
    config = {'devices': {'samplerate': rate, 'capture': {'channels': 1}}, 'filters': {'shelf': _biquad(item)},
              'pipeline': [{'type': 'Filter', 'channels': [0], 'names': ['shelf']}]}
    out = []
    for start in range(0, len(freqs), 64):
        out += analyze_chain_response(config, frequencies_hz=list(freqs[start:start + 64]))[
            'channels'][0]['magnitude_db']
    return tuple(out)


def filter_response_db(filters, freqs, sample_rate_hz=SAMPLE_RATE_HZ):
    """The level change in dB at these frequencies of all filters in series."""
    curves = [_response(item, tuple(freqs), sample_rate_hz) for item in filters]
    return [math.fsum(values) for values in zip(*curves)] if curves else [0.0] * len(freqs)


def _rms(values):
    return math.sqrt(math.fsum(value * value for value in values) / len(values))


def _errors(request, target, average, change):
    """The RMS error of the average, then that of every position, with this level change."""
    return [_rms([level + delta - goal for level, delta, goal in zip(curve, change, target)])
            for curve in (average, *request.levels_db)]


def _not_worse(after, before):
    return all(new <= old + TOLERANCE for new, old in zip(after, before))


def synthesize_filters(request, target, average, anomalies, shelf=None):
    """Up to ``max_filters`` peaking cuts, each centred in a GLOBAL_MODE_CUT_SAFE region.

    Greedy: each round adds the cut that lowers the RMS error of the average most. No cut may leave any position with
    a higher RMS error than without EQ, and all cuts together stay within ``max_cut_db`` at every frequency.
    """
    freqs, rate = request.frequencies_hz, request.sample_rate_hz
    zero = [0.0] * len(freqs)
    base = filter_response_db([shelf], freqs, rate) if shelf else zero
    regions = [range(item['first'], item['last'] + 1) for item in anomalies
               if item['classification'] == GLOBAL_MODE_CUT_SAFE]
    before = _errors(request, target, average, zero)
    current, cuts, chosen = _errors(request, target, average, base)[0], zero, []
    while len(chosen) < request.max_filters:
        left = [level + shift + cut - goal for level, shift, cut, goal in zip(average, base, cuts, target)]
        centers = set()
        tops = sorted((max(region, key=left.__getitem__) for region in regions), key=lambda i: -left[i])
        for top, region in ((top, region) for top in tops[:SEARCH_REGIONS] for region in regions if top in region):
            centers.update(i for i in (top - 1, top, top + 1) if i in region and left[i] >= MIN_EXCESS_DB)
        tried = []
        for center in sorted(centers):
            gains = {round(-math.floor(left[center] * share / GAIN_STEP_DB) * GAIN_STEP_DB, 1)
                     for share in SEARCH_SHARES}
            gains = {max(gain, request.max_cut_db) for gain in gains}
            for gain in sorted(gain for gain in gains if gain < 0):
                for q in SEARCH_Q:
                    item = Filter(freqs[center], q, gain)
                    total = [old + new for old, new in zip(cuts, _response(item, freqs, rate))]
                    if min(total) < request.max_cut_db - 1e-6:
                        continue
                    error = _rms([level + shift + cut - goal
                                  for level, shift, cut, goal in zip(average, base, total, target)])
                    if error <= current - MIN_GAIN_IN_RMS_DB:
                        tried.append((error, item.freq_hz, item.q, item.gain_db, item, total))
        for error, *_, item, total in sorted(tried, key=lambda row: row[:4]):
            change = [shift + cut for shift, cut in zip(base, total)]
            if _not_worse(_errors(request, target, average, change), before):
                chosen.append(item)
                current, cuts = error, total
                break
        else:
            break
    return tuple(sorted(chosen, key=lambda item: item.freq_hz))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _biquad(item):
    kind = 'Peaking' if item.type == 'peaking' else SHELF_TYPES[item.type]
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': item.freq_hz, 'q': item.q, 'gain': item.gain_db}}


def _check_filter(item, label):
    q_limits = FILTER_Q if item.type == 'peaking' else SHELF_Q
    _number(item.gain_db, f'{label}.gain_db', CUT_DB, UnsafeRequestError)
    _number(item.q, f'{label}.q', q_limits, UnsafeRequestError)
    _number(item.freq_hz, f'{label}.freq_hz', FREQUENCY_HZ, UnsafeRequestError)


def build_camilladsp_config(filters, *, shelf=None, limiter_dbfs=DEFAULT_LIMITER_DBFS, sample_rate_hz=SAMPLE_RATE_HZ):
    """A stereo CamillaDSP configuration as a dict: the cuts, the shelf, and the limiter last on both outputs."""
    _number(limiter_dbfs, 'limiter_dbfs', LIMITER_DBFS, UnsafeRequestError)
    table = {}
    for index, item in enumerate(filters, 1):
        _check_filter(item, f'filter {index}')
        table[f'mode_cut_{index}'] = _biquad(item)
    if shelf is not None:
        _check_filter(shelf, 'shelf')
        table['shelf_cut'] = _biquad(shelf)
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_dbfs, 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': sample_rate_hz, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(table)} for index in (0, 1)]}


def _yaml_text(name, config):
    notes = [f'Cut-only spatial-average EQ: {name}', 'Outputs: 0 left, 1 right',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never boost, and never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text):
    """(lint result, every broken rule) of an emitted text, read back from the text itself."""
    config = parse_emitted_yaml(text)
    report = lint_dsp_config(config, speaker_mode='stereo')
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    table, used = config['filters'], set()
    for name, item in table.items():
        values = item['parameters']
        if item['type'] == 'Biquad' and values['gain'] > 0:
            found.append(f'{name}: boosts.')
    for step in config['pipeline']:
        used.update(step['names'])
        if [table[name]['type'] for name in step['names']].index('Limiter') != len(step['names']) - 1:
            found.append('pipeline: the limiter must be last.')
    if used != set(table):
        found.append('filters: one is not used.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def _peak_excess(deviation, anomalies):
    """The highest deviation inside the cut-safe regions, or 0 without any."""
    return max((deviation[i] for item in anomalies if item['eq_eligible']
                for i in range(item['first'], item['last'] + 1)), default=0.0)


def analyze(value):
    """The whole analysis of a dict or preset name: statistics, anomalies, cuts, prediction and checked YAML."""
    request = parse_request(value)
    freqs, rate = request.frequencies_hz, request.sample_rate_hz
    stats = spatial_statistics(request.levels_db)
    average = stats['power_average_db']
    target, level, source = target_levels(request, average)
    deviation = [have - goal for have, goal in zip(average, target)]
    anomalies = find_anomalies(freqs, deviation, stats['sigma_db'], stats['spread_db'])
    warnings = [f"{item['low_hz']:g} to {item['high_hz']:g} Hz: {item['classification']}. {item['recommendation']}"
                for item in anomalies
                if item['classification'] in (LOCAL_INTERFERENCE_DO_NOT_EQ, SPATIAL_NULL_NEVER_BOOST)]

    before = _errors(request, target, average, [0.0] * len(freqs))
    shelf = request.shelf if request.shelf and request.shelf.gain_db < 0 else None
    if shelf and not _not_worse(_errors(request, target, average, filter_response_db([shelf], freqs, rate)), before):
        shelf = None
        warnings.append('shelf: left out, as it raises the RMS error of the average or of a position. If the tilt is '
                        'wanted, state it in target_curve.')
    filters = synthesize_filters(request, target, average, anomalies, shelf)
    change = filter_response_db([*filters, *([shelf] if shelf else [])], freqs, rate)
    after = _errors(request, target, average, change)
    if not _not_worse(after, before) or max(change) > 0.001:    # cannot happen; fail closed
        raise SpatialAveragingError('internal: the filters boost or raise the error', 'internal_error')

    text = _yaml_text(request.name, build_camilladsp_config(
        filters, shelf=shelf, limiter_dbfs=request.limiter_dbfs, sample_rate_hz=rate))
    lint, broken = audit_yaml(text)
    if broken:
        raise SpatialAveragingError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')

    peak = _peak_excess(deviation, anomalies)
    peak_after = _peak_excess([old + delta for old, delta in zip(deviation, change)], anomalies)
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'verdict': 'warn' if warnings else 'pass', 'name': request.name, 'positions': list(request.names),
        'settings': {'max_filters': request.max_filters, 'max_cut_db': request.max_cut_db,
                     'limiter_dbfs': request.limiter_dbfs, 'sample_rate_hz': rate, 'allow_boost': False},
        'target': {'level_db': level, 'source': source},
        'curves': {'frequencies_hz': freqs, **stats, 'target_db': target,
                   'eq_db': change, 'predicted_average_db': [old + delta for old, delta in zip(average, change)]},
        'classification_counts': {kind: sum(item['classification'] == kind for item in anomalies)
                                  for kind in CLASSES},
        'anomalies': [{key: item[key] for key in item if key not in ('first', 'last')} for item in anomalies],
        'filters': [dataclasses.asdict(item) for item in filters],
        'shelf': dataclasses.asdict(shelf) if shelf else None,
        'prediction': {
            'rms_error_before_db': before[0], 'rms_error_after_db': after[0],
            'rms_error_reduction_db': before[0] - after[0],
            'peak_excess_before_db': peak, 'peak_excess_after_db': peak_after,
            'peak_excess_reduction_db': peak - peak_after,
            'positions': [{'name': name, 'rms_error_before_db': old, 'rms_error_after_db': new}
                          for name, old, new in zip(request.names, before[1:], after[1:])]},
        'warnings': warnings, 'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
PRESET_GRID_HZ = tuple(round(20 * 2 ** (step / 12), 2) for step in range(120))      # 1/12 octave, 20 Hz to 19.3 kHz


def _position(name, phase, *bells, base=80.0):
    """A level with a ripple of 0.4 dB and some bells of (center Hz, dB, width in octaves)."""
    return {'name': name, 'frequencies_hz': list(PRESET_GRID_HZ), 'magnitude_db': [
        round(base + 0.4 * math.sin(2 * math.pi * math.log2(freq / 20) + phase)
              + sum(gain * math.exp(-0.5 * (math.log2(freq / center) / width) ** 2) for center, gain, width in bells), 3)
        for freq in PRESET_GRID_HZ]}


def _null_positions():
    return [_position('workbench', 0, (36, 5, 0.16), (63, -13, 0.2)),
            _position('car_bay', 1, (36, 6, 0.16), (63, -10, 0.2)),
            _position('center_floor', 2, (36, 5.5, 0.16), (63, -15, 0.2)),
            _position('lounge_chair', 3, (36, 4.5, 0.16), (63, -9, 0.2))]


# name: (description, builder of the request)
PRESETS = {
    'two_car_garage_6pos_modal_peaks': (
        'Six positions that share modal peaks near 45 and 90 Hz', lambda: {'positions': [
            _position('workbench', 0, (45, 9, 0.18), (90, 6, 0.15)),
            _position('car_bay_left', 1, (45, 8, 0.18), (90, 7, 0.15)),
            _position('car_bay_right', 2, (45, 7.5, 0.18), (90, 6.5, 0.15)),
            _position('center_floor', 3, (45, 7, 0.18), (90, 5, 0.15)),
            _position('lounge_chair', 4, (45, 8.5, 0.18), (90, 5.5, 0.15)),
            _position('garage_door', 5, (45, 9.5, 0.18), (90, 7.5, 0.15))]}),
    'workbench_vs_bay_high_variance': (
        'One shared peak near 50 Hz, and bands near 160 and 420 Hz where the positions disagree', lambda: {'positions': [
            _position('workbench', 0, (50, 6, 0.16), (160, 9, 0.14), (420, -8, 0.1)),
            _position('car_bay', 1, (50, 5, 0.16), (160, -7, 0.14), (420, 6, 0.1)),
            _position('center_floor', 2, (50, 7, 0.16), (160, 2, 0.14), (420, -5, 0.1)),
            _position('lounge_chair', 3, (50, 6.5, 0.16), (160, -8, 0.14), (420, 5, 0.1))]}),
    'deep_sub_null_never_boost': (
        'A deep cancellation near 63 Hz at every position, next to a shared peak near 36 Hz',
        lambda: {'positions': _null_positions()}),
    'clean_treated_room_baseline': (
        'A treated room that is flat within 1 dB: no filter is needed', lambda: {'positions': [
            _position('workbench', 0), _position('car_bay', 1.5), _position('center_floor', 3),
            _position('lounge_chair', 4.5)]}),
    'unsafe_allow_boost_null': (
        'REFUSED: asks for a boost in a null', lambda: {'positions': _null_positions(), 'allow_boost': True}),
    'unsafe_single_mic_rejected': (
        'REFUSED: one microphone position only', lambda: {'positions': [_position('workbench', 0, (45, 9, 0.18))]}),
}


def preset_request(name):
    """A new dict of a preset for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise SpatialAveragingError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]()}


def list_presets():
    """Every preset with its number of positions and whether it is refused."""
    result = []
    for name, (description, _) in PRESETS.items():
        value = preset_request(name)
        try:
            parse_request(value)
            refused = False
        except SpatialAveragingError:
            refused = True
        result.append({'name': name, 'positions': len(value['positions']), 'refused': refused,
                       'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    found = report['prediction']
    lines = [f"{report['name']}: {report['verdict']}, {len(report['positions'])} positions",
             f"  Target level {report['target']['level_db']:.2f} dB ({report['target']['source']})",
             '  Range Hz          center  deviation  sigma  spread  class']
    lines += [f"  {item['low_hz']:>7g} - {item['high_hz']:<7g} {item['center_hz']:>7g} {item['deviation_db']:>+10.1f} "
              f"{item['mean_sigma_db']:>6.1f} {item['max_spread_db']:>7.1f}  {item['classification']}"
              for item in report['anomalies']] or ['  none']
    lines.append('  Cuts:' if report['filters'] else '  Cuts: none')
    lines += [f"  {item['freq_hz']:>9g} Hz  Q {item['q']:<4g} {item['gain_db']:>+6.1f} dB" for item in report['filters']]
    if report['shelf']:
        item = report['shelf']
        lines.append(f"  {item['type']} {item['freq_hz']:g} Hz  Q {item['q']:g} {item['gain_db']:+.1f} dB")
    lines += [f"  RMS error of the average  {found['rms_error_before_db']:.2f} -> {found['rms_error_after_db']:.2f} dB",
              f"  Highest cut-safe excess   {found['peak_excess_before_db']:.2f} -> "
              f"{found['peak_excess_after_db']:.2f} dB",
              *(f"    {item['name']:<20} RMS {item['rms_error_before_db']:.2f} -> {item['rms_error_after_db']:.2f} dB"
                for item in found['positions']),
              *(f'  WARN: {text}' for text in report['warnings']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.multi_mic_spatial_averaging_engine', allow_abbrev=False,
        description='Spatial average of 2 to 12 microphone positions and cut-only EQ of their shared peaks. Read-only.',
        epilog='Exit status: 0 analysed, 2 unsafe or unusable input.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--input', metavar='PATH', help=f'JSON file, at most {MAX_INPUT_BYTES // 1024 ** 2} MB')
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
              '\n'.join(f"{item['name']:<33} {item['description']}" for item in found))
        return 0
    try:
        report = analyze(options.preset if options.preset is not None else load_request_file(options.input))
    except SpatialAveragingError as error:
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
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
