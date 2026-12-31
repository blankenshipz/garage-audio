"""Speaker-boundary interference (SBIR) and placement of loudspeakers in a garage (stdlib).

``analyze(profile)`` gives the nulls of up to six surfaces, their combined comb filter, the boundary loading and a
better position. ``dsp_config(profile)`` gives a linted, cut-only CamillaDSP configuration.

Model. A surface at the distance d from the acoustic centre adds one reflection that travels 2 d further:

    H(f) = 1 + sum R_i exp(-j 2 pi f 2 d_i / c),   c = 331.3 sqrt(1 + T / 273.15)

One surface alone cancels at c / (4 d) and its odd multiples. Every reflection has the full amplitude R_i: spreading
loss, directivity, the listener's position and reflections of reflections are left out. This makes the notches a
pessimistic estimate, good for comparing positions and no replacement for a measurement.

Distances. ``front_wall_m`` is the gap between the wall and the back of the cabinet, so the path is that gap plus
``baffle_depth_m``. The others are measured from the acoustic centre and used as given.

A cancellation is never filled with a boost: a gain above 0 dB is refused. Every refusal is an ``SbirPlacementError``, a
``ValueError`` with a ``code``. Read-only: no file, device or network is opened, nothing is played or applied.
"""
from __future__ import annotations

import argparse
import cmath
import copy
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .listening_fatigue_hearing_engine import to_yaml

SCHEMA_VERSION = 1
ENGINE = 'sbir_placement_optimizer_engine'
RESPONSE_HZ = (20.0, 1000.0)
MIDBASS_HZ = (60.0, 300.0)
GRID_PER_OCTAVE = 48
FLOOR_DB = -60.0                # a perfect cancellation has no finite level
MAX_EQ_GAIN_DB = 0.0
MIN_EQ_GAIN_DB = -24.0
MAX_SHELF_Q = 0.7071
LIMITER_DBFS = (-12.0, -0.1)
SUBSONIC_MIN_HZ = 18.0
SUBSONIC_SHARE = 0.7
LOADING_REFERENCE_HZ = 60.0     # a surface loads the bass if it is within 1/8 wavelength here
LOADING_MIN_REFLECTION = 0.5
LOADING_STEP_DB = 3.0
FLUSH_GAP_M = 0.1
STEP_M = 0.02
MIN_MOVE_GAIN_DB = 0.5          # a smaller improvement is not worth moving a loudspeaker
MIN_CLEARANCE_M = 0.2
ROOM_HEIGHT_M = (1.8, 15.0)
SEARCH_ROUNDS = 3
SPACES = ('full-space', 'half-space', 'quarter-space', 'eighth-space')
OBJECTIVES = ('min_notch', 'null_out_of_band')
SURFACES = ('front_wall', 'side_wall', 'floor', 'ceiling', 'rear_wall', 'bench')
DEFAULT_REFLECTIONS = {'front_wall': 0.8, 'side_wall': 0.8, 'floor': 0.95, 'ceiling': 0.8, 'rear_wall': 0.8,
                       'bench': 0.7}
SAFETY_NOTE = ('Cut-only: an SBIR null is fixed by moving the loudspeaker or treating the surface, never by a boost. '
               'Nothing was applied; measure before and after a move.')
MODEL_NOTE = ('Levels are relative to the direct sound, with every reflection at full amplitude: use them to rank '
              'positions, not as a prediction.')

# name: (lowest, highest, default); None as default means optional.
_NUMBERS = {
    'front_wall_m': (0.01, 30.0, 'required'), 'side_wall_m': (0.01, 30.0, None), 'floor_m': (0.01, 15.0, None),
    'ceiling_m': (0.01, 15.0, None), 'rear_wall_m': (0.01, 60.0, None), 'bench_m': (0.01, 5.0, None),
    'baffle_depth_m': (0.0, 1.5, 0.0), 'baffle_width_m': (0.05, 1.5, 0.2), 'temperature_c': (-30.0, 60.0, 20.0),
    'crossover_hz': (40.0, 200.0, None), 'port_tuning_hz': (10.0, 100.0, None), 'subsonic_hz': (1.0, 100.0, None),
    'limiter_dbfs': (*LIMITER_DBFS, -3.0), 'shelf_gain_db': (MIN_EQ_GAIN_DB, MAX_EQ_GAIN_DB, None),
    'shelf_q': (0.1, MAX_SHELF_Q, 0.5),
}
_AXES = {'front_wall': 'front_bounds_m', 'side_wall': 'side_bounds_m', 'floor': 'floor_bounds_m'}
_FIELDS = (*_NUMBERS, *_AXES.values(), 'label', 'reflections', 'eq', 'objective', 'compensate_for')

PRESETS = {
    'corner_bookshelf': {
        'label': 'Bookshelf speakers near a drywall corner', 'front_wall_m': 0.15, 'baffle_depth_m': 0.2,
        'side_wall_m': 0.5, 'floor_m': 1.0, 'ceiling_m': 1.6, 'rear_wall_m': 4.0},
    'workbench_nearfield': {
        'label': 'Nearfield monitors on a workbench', 'front_wall_m': 0.3, 'baffle_depth_m': 0.18,
        'baffle_width_m': 0.16, 'side_wall_m': 1.3, 'floor_m': 1.15, 'ceiling_m': 1.35, 'rear_wall_m': 4.5,
        'bench_m': 0.22, 'front_bounds_m': [0.02, 0.5], 'limiter_dbfs': -6.0},
    'stand_mount_2_1_sub_80hz': {
        'label': 'Stand-mounted mains with a ported subwoofer, 80 Hz crossover', 'front_wall_m': 0.6,
        'baffle_depth_m': 0.28, 'side_wall_m': 0.9, 'floor_m': 0.95, 'ceiling_m': 1.65, 'rear_wall_m': 3.8,
        'side_bounds_m': [0.5, 1.5], 'crossover_hz': 80.0, 'port_tuning_hz': 32.0},
    'flush_wall_garage_mains': {
        'label': 'Shallow mains flat on a concrete wall', 'front_wall_m': 0.02, 'baffle_depth_m': 0.1,
        'baffle_width_m': 0.35, 'side_wall_m': 1.2, 'floor_m': 1.4, 'ceiling_m': 1.3, 'rear_wall_m': 5.0,
        'reflections': {'front_wall': 0.97}, 'front_bounds_m': [0.02, 0.1], 'side_bounds_m': [0.8, 1.8]},
    'unsafe_boost': {
        'label': 'Refused: +6 dB into the front wall null', 'front_wall_m': 0.6, 'baffle_depth_m': 0.25,
        'floor_m': 1.0, 'eq': [{'type': 'Peaking', 'freq_hz': 101.0, 'q': 2.0, 'gain_db': 6.0}]},
    'unsafe_limiter': {
        'label': 'Refused: limiter above -0.1 dBFS', 'front_wall_m': 0.6, 'floor_m': 1.0, 'limiter_dbfs': 1.0},
    'unsafe_geometry': {
        'label': 'Refused: a loudspeaker behind its wall', 'front_wall_m': -0.3, 'floor_m': 1.0},
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))


class SbirPlacementError(ValueError):
    """An input that is invalid or unsafe."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- validation ----------------------------------------------------------------------------------
def _number(name, value, low, high):
    if type(value) not in (int, float):
        raise SbirPlacementError(f'{name}: must be a number')
    if not math.isfinite(value) or not low <= value <= high:
        raise SbirPlacementError(f'{name}: must be from {low:g} to {high:g}', 'out_of_range')
    return float(value)


def _cut(name, value):
    if type(value) in (int, float) and value > MAX_EQ_GAIN_DB:
        raise SbirPlacementError(f'{name}: a boost of {value:+g} dB is refused; it cannot fill an SBIR null and only '
                                 'costs headroom. Use 0 dB or less.', 'boost_refused')
    return _number(name, value, MIN_EQ_GAIN_DB, MAX_EQ_GAIN_DB)


def _keys(name, value, allowed):
    if type(value) is not dict:
        raise SbirPlacementError(f'{name}: must be an object')
    for key in value:
        if key not in allowed:
            raise SbirPlacementError(f'{name}: unknown field {str(key)[:40]!r}', 'unknown_field')
    return value


def _eq(items):
    if type(items) not in (list, tuple) or len(items) > 16:
        raise SbirPlacementError('eq: must be a list of up to 16 filters')
    result = []
    for index, item in enumerate(items):
        name = f'eq[{index}]'
        if set(_keys(name, item, ('type', 'freq_hz', 'q', 'gain_db'))) != {'type', 'freq_hz', 'q', 'gain_db'}:
            raise SbirPlacementError(f'{name}: needs type, freq_hz, q and gain_db')
        if item['type'] not in ('Peaking', 'Lowshelf'):
            raise SbirPlacementError(f'{name}: type must be Peaking or Lowshelf')
        result.append({'type': item['type'], 'freq_hz': _number(f'{name}.freq_hz', item['freq_hz'], *RESPONSE_HZ),
                       'q': _number(f'{name}.q', item['q'], 0.1, MAX_SHELF_Q if item['type'] == 'Lowshelf' else 10.0),
                       'gain_db': _cut(f'{name}.gain_db', item['gain_db'])})
    return result


def subsonic_floor_hz(port_tuning_hz=None):
    """The lowest allowed corner of the subsonic high-pass: max(18, 0.7 Fb)."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * (port_tuning_hz or 0.0))


def validate_profile(profile):
    """The profile with every default filled in, or SbirPlacementError."""
    _keys('profile', profile, _FIELDS)
    setup = {'label': str(profile.get('label', 'custom'))[:120]}
    for name, (low, high, default) in _NUMBERS.items():
        value = profile.get(name)
        if value is None:
            if default == 'required':
                raise SbirPlacementError(f'{name}: is required', 'missing_field')
            setup[name] = default
        else:
            setup[name] = _cut(name, value) if name == 'shelf_gain_db' else _number(name, value, low, high)
    given = _keys('reflections', profile.get('reflections') or {}, SURFACES)
    setup['reflections'] = {name: _number(f'reflections.{name}', given.get(name, default), 0.0, 1.0)
                            for name, default in DEFAULT_REFLECTIONS.items()}
    setup['eq'] = _eq(profile.get('eq') or [])
    for name, allowed in (('objective', OBJECTIVES), ('compensate_for', ('current', 'recommended'))):
        setup[name] = profile.get(name) or allowed[0]
        if setup[name] not in allowed:
            raise SbirPlacementError(f"{name}: must be one of {', '.join(allowed)}")

    floor, ceiling, bench = setup['floor_m'], setup['ceiling_m'], setup['bench_m']
    if floor and ceiling and not ROOM_HEIGHT_M[0] <= floor + ceiling <= ROOM_HEIGHT_M[1]:
        raise SbirPlacementError(f'geometry: floor_m plus ceiling_m is a room height of {floor + ceiling:g} m; it must '
                                 f'be {ROOM_HEIGHT_M[0]:g} to {ROOM_HEIGHT_M[1]:g} m', 'invalid_geometry')
    if bench and floor and bench >= floor:
        raise SbirPlacementError('geometry: bench_m must be less than floor_m, the bench stands on the floor',
                                 'invalid_geometry')
    for surface, name in _AXES.items():
        bounds = profile.get(name)
        if bounds is None:
            setup[name] = [0.02, 1.2] if surface == 'front_wall' else None
            continue
        if type(bounds) not in (list, tuple) or len(bounds) != 2:
            raise SbirPlacementError(f'{name}: must be a minimum and a maximum')
        low, high = (_number(name, value, 0.01, 15.0) for value in bounds)
        if low > high:
            raise SbirPlacementError(f'{name}: the minimum is above the maximum', 'invalid_geometry')
        if setup[f'{surface}_m'] is None:
            raise SbirPlacementError(f'{name}: needs {surface}_m', 'missing_field')
        setup[name] = [low, high]

    limit = subsonic_floor_hz(setup['port_tuning_hz'])
    if setup['subsonic_hz'] is not None and setup['subsonic_hz'] < limit:
        raise SbirPlacementError(f"subsonic_hz: {setup['subsonic_hz']:g} Hz is below the floor of {limit:g} Hz",
                                 'unsafe_subsonic')
    if setup['subsonic_hz'] is None and (setup['port_tuning_hz'] or setup['crossover_hz']):
        setup['subsonic_hz'] = math.ceil(limit * 100 - 1e-6) / 100
    if setup['crossover_hz'] and setup['subsonic_hz'] >= setup['crossover_hz']:
        raise SbirPlacementError('subsonic_hz: must be below crossover_hz', 'unsafe_subsonic')
    return setup


# ---- physics -------------------------------------------------------------------------------------
def speed_of_sound(temperature_c=20.0):
    """c = 331.3 sqrt(1 + T / 273.15) in m/s."""
    return 331.3 * math.sqrt(1 + _number('temperature_c', temperature_c, *_NUMBERS['temperature_c'][:2]) / 273.15)


def quarter_wave_null_hz(distance_m, c=None):
    """The first cancellation c / (4 d) of one surface."""
    return (speed_of_sound() if c is None else c) / (4 * _number('distance_m', distance_m, 0.01, 60.0))


def null_harmonics_hz(distance_m, c=None, limit_hz=RESPONSE_HZ[1]):
    """The null and its odd multiples up to the limit."""
    first = quarter_wave_null_hz(distance_m, c)
    return [first * order for order in range(1, int(limit_hz / first) + 1, 2)]


def paths(setup):
    """[(surface, distance from the acoustic centre in m, reflection coefficient)] of a validated profile."""
    return [(name, setup[f'{name}_m'] + (setup['baffle_depth_m'] if name == 'front_wall' else 0.0),
             setup['reflections'][name]) for name in SURFACES if setup[f'{name}_m'] is not None]


def level_db(freq_hz, surfaces, c):
    """20 log10 |H| of the direct sound plus every reflection."""
    turn = -4j * math.pi * freq_hz / c
    size = abs(1 + sum(reflection * cmath.exp(turn * distance) for _, distance, reflection in surfaces))
    return max(20 * math.log10(size), FLOOR_DB) if size > 0 else FLOOR_DB


def log_grid(low, high, per_octave=GRID_PER_OCTAVE):
    """Frequencies evenly spaced in octaves, with both ends."""
    count = max(1, math.ceil(math.log2(high / low) * per_octave))
    return [low * (high / low) ** (index / count) for index in range(count)] + [high]


def worst_notch(surfaces, c, band=MIDBASS_HZ):
    """The deepest point of the combined response in a band. Every dip of the grid is refined between its neighbours."""
    grid = log_grid(*band)
    levels = [level_db(freq, surfaces, c) for freq in grid]
    best, last = min(zip(levels, grid)), len(grid) - 1
    for index, level in enumerate(levels):
        before, after = max(index - 1, 0), min(index + 1, last)
        if level > levels[before] or level > levels[after]:
            continue
        low, high = grid[before], grid[after]
        for _ in range(18):
            third = (high - low) / 3
            if level_db(low + third, surfaces, c) < level_db(high - third, surfaces, c):
                high -= third
            else:
                low += third
        middle = (low + high) / 2
        best = min(best, (level_db(middle, surfaces, c), middle))
    return {'freq_hz': best[1], 'depth_db': best[0]}


def boundary_loading(surfaces, c, reference_hz=LOADING_REFERENCE_HZ):
    """+3 dB for each room surface within 1/8 wavelength at the reference, up to three.

    The bench is not counted, because it is small compared with a bass wavelength, nor is a strongly absorbing surface.
    """
    near = sorted((distance, name) for name, distance, reflection in surfaces if name != 'bench'
                  and distance < c / reference_hz / 8 and reflection >= LOADING_MIN_REFLECTION)[:3]
    corner = None
    if near:
        corner = math.exp(sum(math.log(c / (8 * distance)) for distance, _ in near) / len(near))
        corner = min(max(corner, 40.0), 300.0)
    return {'reference_hz': reference_hz, 'surfaces': [name for _, name in near], 'space': SPACES[len(near)],
            'gain_db': LOADING_STEP_DB * len(near), 'corner_hz': corner}


def directional_hz(baffle_width_m, c):
    """c / (pi W): above it a cabinet radiates mostly forward, so little sound reaches the front wall."""
    return c / (math.pi * baffle_width_m)


def _band(setup):
    """The part of 60 to 300 Hz that the loudspeaker plays: a crossover hands the rest to the subwoofer."""
    return max(MIDBASS_HZ[0], setup['crossover_hz'] or 0.0), MIDBASS_HZ[1]


def _null_position(setup, c):
    first = quarter_wave_null_hz(setup['front_wall_m'] + setup['baffle_depth_m'], c)
    if first >= directional_hz(setup['baffle_width_m'], c):
        return first, 'above_directional'
    if setup['crossover_hz'] and first <= setup['crossover_hz']:
        return first, 'below_crossover'
    return first, 'in_band' if first <= MIDBASS_HZ[1] else 'above_midbass'


# ---- placement -----------------------------------------------------------------------------------
def _moved(setup, surface, value):
    """The set-up with one distance changed and the opposite surface kept in place, or None if it does not fit."""
    result = dict(setup)
    shift = value - setup[f'{surface}_m']
    result[f'{surface}_m'] = value
    opposite = {'front_wall': 'rear_wall_m', 'floor': 'ceiling_m'}.get(surface)
    changes = [(opposite, -shift)] if opposite else []
    if surface == 'floor':
        changes.append(('bench_m', shift))
    for name, change in changes:
        if setup[name] is not None:
            result[name] = setup[name] + change
            if result[name] < MIN_CLEARANCE_M and change < 0:
                return None
    return result


def _candidates(low, high):
    return [round(low + STEP_M * index, 4) for index in range(int((high - low) / STEP_M + 1e-9) + 1)]


def _position(setup, c):
    surfaces = paths(setup)
    first, where = _null_position(setup, c)
    return {'distances_m': {name: round(setup[f'{name}_m'], 4) for name in SURFACES if setup[f'{name}_m'] is not None},
            'mount': 'flush' if setup['front_wall_m'] <= FLUSH_GAP_M else 'stand-off',
            'front_null_hz': round(first, 2), 'front_null_position': where,
            'worst_notch': _rounded(worst_notch(surfaces, c, _band(setup))),
            'loading_db': boundary_loading(surfaces, c)['gain_db']}


def _optimize(setup, c):
    """(best set-up, whether the objective was met). One distance at a time, up to three rounds."""
    band = _band(setup)

    def rank(item):
        out = _null_position(item, c)[1] in ('above_directional', 'below_crossover')
        return (0 if out or setup['objective'] == 'min_notch' else 1), -worst_notch(paths(item), c, band)['depth_db']

    start = best_rank = rank(setup)
    best = setup
    for _ in range(SEARCH_ROUNDS):
        before = best
        for surface, name in _AXES.items():
            if setup[name] is None:
                continue
            base = best
            for value in _candidates(*setup[name]):
                item = _moved(base, surface, value)
                if item is None:
                    continue
                score = rank(item)
                # Never deeper than now, not even to get the null out of the band.
                if score[1] <= start[1] and score < best_rank:
                    best, best_rank = item, score
        if best is before:
            break
    if best_rank[0] == start[0] and start[1] - best_rank[1] < MIN_MOVE_GAIN_DB:
        best, best_rank = setup, start
    return best, best_rank[0] == 0


def optimize_placement(profile):
    """Current and recommended placement. The recommended notch is never deeper than the current one."""
    setup = validate_profile(profile)
    return _placement(setup)[0]


def _placement(setup):
    c = speed_of_sound(setup['temperature_c'])
    best, met = _optimize(setup, c)
    now, then = _position(setup, c), _position(best, c)
    return {'objective': setup['objective'], 'objective_met': met, 'band_hz': list(_band(setup)),
            'directional_above_hz': round(directional_hz(setup['baffle_width_m'], c), 2),
            'move': best is not setup, 'current': now, 'recommended': then,
            'improvement_db': round(then['worst_notch']['depth_db'] - now['worst_notch']['depth_db'], 2)}, best


# ---- report --------------------------------------------------------------------------------------
def _rounded(item):
    return {name: round(value, 2) if type(value) is float else value for name, value in item.items()}


def _compensation(setup, c):
    loading = boundary_loading(paths(setup), c)
    gain = -loading['gain_db'] if setup['shelf_gain_db'] is None else setup['shelf_gain_db']
    if setup['shelf_gain_db'] and not loading['corner_hz']:
        raise SbirPlacementError('shelf_gain_db: no surface loads the bass here, so there is nothing to cut',
                                 'no_loading')
    filters = []
    if gain < 0:
        filters.append({'type': 'Lowshelf', 'freq_hz': round(loading['corner_hz'], 2), 'q': setup['shelf_q'],
                        'gain_db': gain})
    return {'placement': setup['compensate_for'], 'filters': filters + setup['eq'],
            'subsonic_hz': setup['subsonic_hz'], 'limiter_dbfs': setup['limiter_dbfs']}


def analyze(profile):
    """Nulls, combined response, loading, placement and cut-only compensation of a set-up."""
    return _analyze(validate_profile(profile))


def _analyze(setup):
    c = speed_of_sound(setup['temperature_c'])
    surfaces = paths(setup)
    rows = []
    for name, distance, reflection in surfaces:
        nulls = null_harmonics_hz(distance, c)
        first = quarter_wave_null_hz(distance, c)
        rows.append({'surface': name, 'path_m': round(distance, 4), 'reflection': reflection,
                     'null_hz': round(first, 2), 'nulls_to_1khz_hz': [round(freq, 2) for freq in nulls],
                     'null_depth_alone_db': round(level_db(first, [(name, distance, reflection)], c), 2),
                     'in_midbass': MIDBASS_HZ[0] <= first <= MIDBASS_HZ[1]})
    placement, best = _placement(setup)
    return {'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'label': setup['label'], 'inputs': setup,
            'speed_of_sound_mps': round(c, 2), 'surfaces': rows,
            'worst_notch_60_300': _rounded(worst_notch(surfaces, c)),
            'loading': _rounded(boundary_loading(surfaces, c)),
            'response': [{'freq_hz': round(freq, 2), 'level_db': round(level_db(freq, surfaces, c), 2)}
                         for freq in log_grid(*RESPONSE_HZ, 12)],
            'placement': placement,
            'compensation': _compensation(best if setup['compensate_for'] == 'recommended' else setup, c),
            'model_note': MODEL_NOTE, 'note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def assert_safe_filters(filters):
    """Give back CamillaDSP filters, or refuse a boost, a steep shelf or an unsafe limiter."""
    for name, item in filters.items():
        values = item['parameters']
        if 'gain' in values:
            _cut(f'filters.{name}.gain', values['gain'])
        if values.get('type') in ('Lowshelf', 'Highshelf'):
            _number(f'filters.{name}.q', values['q'], 0.1, MAX_SHELF_Q)
        if item['type'] == 'Limiter':
            _number(f'filters.{name}.clip_limit', values['clip_limit'], *LIMITER_DBFS)
    return filters


def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _build(setup, compensation):
    """(configuration, options for the linter). The limiter is last on every output."""
    two_one = setup['crossover_hz'] is not None
    outputs = ['main_left', 'main_right', 'sub'] if two_one else ['left', 'right']
    filters, options = {}, {'speaker_mode': '2.1' if two_one else 'stereo'}
    for index, item in enumerate(compensation['filters'], 1):
        filters[f'cut_{index}'] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    mains = list(filters)
    if setup['subsonic_hz']:
        filters['subsonic'] = _combo('ButterworthHighpass', setup['subsonic_hz'])
    config = {'devices': {
        'samplerate': 48000, 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PROGRAM_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': len(outputs), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                     'format': 'S32_LE'}}, 'filters': filters}
    pipeline = []
    if two_one:
        filters['main_highpass'] = _combo('LinkwitzRileyHighpass', setup['crossover_hz'])
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', setup['crossover_hz'])
        sources = [[(0, 0.0)], [(1, 0.0)], [(0, -6.03), (1, -6.03)]]    # L + R stays below 0 dB
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': 3}, 'labels': outputs,
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in source]}
                        for dest, source in enumerate(sources)]}}
        pipeline.append({'type': 'Mixer', 'name': 'outputs'})
        # The subwoofer stands elsewhere, so the cuts for this position are only for the mains.
        chains = [([0, 1], ['main_highpass', *mains]), ([2], ['subsonic', 'sub_lowpass'])]
    else:
        chains = [([0, 1], (['subsonic'] if setup['subsonic_hz'] else []) + mains)]
    if setup['port_tuning_hz']:
        options.update(ported_sub_channels=[2] if two_one else [0, 1], port_tuning_hz=setup['port_tuning_hz'])
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': compensation['limiter_dbfs'], 'soft_clip': True}}
    pipeline += [{'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']}
                 for channels, names in chains]
    config['pipeline'] = pipeline
    assert_safe_filters(filters)
    return config, options


def dsp_config(profile):
    """A linted, cut-only CamillaDSP configuration as a dict and as YAML. Nothing is applied."""
    setup = validate_profile(profile)
    return _dsp_config(setup, _analyze(setup))


def _dsp_config(setup, report):
    config, options = _build(setup, report['compensation'])
    lint = lint_dsp_config(config, **options)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise SbirPlacementError('dsp: the linter refuses this configuration: '
                                 + ' '.join([*lint['violations'], *lint['warnings']])[:400], 'lint_failed')
    text = (f'# Made by garage_audio.{ENGINE}. It was not applied.\n'
            f"# Cuts are for the {setup['compensate_for']} placement. Replace both device names.\n"
            '# Keep every gain at 0 dB or below and the limiter last. Start with the amplifiers turned down.\n---\n'
            + to_yaml(config) + '\n')
    return {'config': config, 'yaml': text,
            'lint': {'verdict': lint['verdict'], 'violations': 0, 'warnings': 0, 'options': options}}


def full_report(profile):
    """The analysis together with its configuration."""
    setup = validate_profile(profile)
    report = _analyze(setup)
    return {**report, 'dsp': _dsp_config(setup, report)}


# ---- command line --------------------------------------------------------------------------------
def get_preset(name):
    """A copy of the profile of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise SbirPlacementError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def list_presets():
    """Names and labels of the presets, and which of them are refused on purpose."""
    return [{'name': name, 'label': item['label'], 'refused': name not in SAFE_PRESETS}
            for name, item in PRESETS.items()]


def _placement_line(title, item):
    gaps = ', '.join(f'{name} {value:.2f}' for name, value in item['distances_m'].items())
    notch = item['worst_notch']
    return [f'  {title}: {gaps} m ({item["mount"]})',
            f"    worst notch {notch['depth_db']:.2f} dB at {notch['freq_hz']:.1f} Hz, front null "
            f"{item['front_null_hz']:.1f} Hz ({item['front_null_position']})"]


def _text(report):
    loading, placement, cuts = report['loading'], report['placement'], report['compensation']
    lines = [report['label'], f"Speed of sound: {report['speed_of_sound_mps']:.2f} m/s", 'Quarter-wave nulls:']
    lines += [f"  {row['surface']:<10} path {row['path_m']:.2f} m  R {row['reflection']:.2f}  null {row['null_hz']:7.2f} "
              f"Hz  alone {row['null_depth_alone_db']:6.2f} dB" for row in report['surfaces']]
    notch = report['worst_notch_60_300']
    lines += [f"Worst notch 60-300 Hz: {notch['depth_db']:.2f} dB at {notch['freq_hz']:.1f} Hz",
              f"Boundary loading: +{loading['gain_db']:g} dB ({loading['space']}; "
              f"{', '.join(loading['surfaces']) or 'no surface near'})",
              f"Placement for {placement['band_hz'][0]:g}-{placement['band_hz'][1]:g} Hz, {placement['objective']}"
              + ('' if placement['objective_met'] else ' (not reachable within the bounds)') + ':',
              *_placement_line('current', placement['current'])]
    if placement['move']:
        lines += [*_placement_line('recommended', placement['recommended']),
                  f"  improvement: {placement['improvement_db']:.2f} dB"]
    else:
        lines.append('  recommended: stay; no candidate is clearly better')
    lines.append(f"Cut-only compensation for the {cuts['placement']} placement:")
    lines += [f"  {item['type']} {item['freq_hz']:g} Hz, Q {item['q']:g}, {item['gain_db']:g} dB"
              for item in cuts['filters']]
    if cuts['subsonic_hz']:
        lines.append(f"  subsonic high-pass {cuts['subsonic_hz']:g} Hz")
    lines += [f"  limiter {cuts['limiter_dbfs']:g} dBFS, last on every output", report['model_note'], report['note']]
    return '\n'.join(lines)


def _bounds_option(text):
    low, high = text.split(':')
    return [float(low), float(high)]


def _reflection_option(text):
    name, value = text.split('=')
    return name, float(value)


def _eq_option(text):
    kind, freq, q, gain = text.split(':')
    return {'type': kind, 'freq_hz': float(freq), 'q': float(q), 'gain_db': float(gain)}


def _parser():
    parser = argparse.ArgumentParser(prog=f'python3 -m garage_audio.{ENGINE}', allow_abbrev=False,
                                     description='SBIR nulls, placement and cut-only protection for a garage. '
                                                 'Read-only. Exit 0 is success, 2 is refused or invalid.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help='start from a preset; other options go on top')
    source.add_argument('--list-presets', action='store_true')
    source.add_argument('--all', action='store_true', help='every preset; the unsafe ones must be refused')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true')
    form.add_argument('--emit-yaml', action='store_true', help='only the CamillaDSP configuration')
    for name in _NUMBERS:
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='X')
    for name in _AXES.values():
        parser.add_argument('--' + name.replace('_', '-'), type=_bounds_option, metavar='MIN:MAX')
    parser.add_argument('--reflection', type=_reflection_option, action='append', metavar='SURFACE=R',
                        help=f"0 to 1 for {', '.join(SURFACES)}; may be repeated")
    parser.add_argument('--eq', type=_eq_option, action='append', metavar='TYPE:HZ:Q:DB',
                        help='a wanted Peaking or Lowshelf cut; may be repeated')
    parser.add_argument('--objective', choices=OBJECTIVES)
    parser.add_argument('--compensate-for', choices=('current', 'recommended'))
    return parser


def _run_all(options):
    reports, refused = {}, {}
    for name in PRESETS:
        try:
            reports[name] = full_report(get_preset(name))
        except SbirPlacementError as error:
            refused[name] = {'code': error.code, 'message': error.message}
    if set(reports) != set(SAFE_PRESETS):
        raise SbirPlacementError('all: a preset did not behave as declared', 'preset_mismatch')
    if options['json']:
        return json.dumps({'reports': reports, 'refused': refused}, indent=2, allow_nan=False)
    if options['emit_yaml']:
        return '\n'.join(f"# Preset {name}\n{item['dsp']['yaml']}" for name, item in reports.items()).rstrip()
    return '\n\n'.join([f'[{name}] {_text(item)}' for name, item in reports.items()]
                       + [f"[{name}] refused: {item['message']}" for name, item in refused.items()])


def _run(options):
    given = {name: value for name, value in options.items()
             if value is not None and name not in ('preset', 'list_presets', 'all', 'json', 'emit_yaml')}
    if (options['list_presets'] or options['all']) and given:
        raise SbirPlacementError('options: --list-presets and --all take no values of a set-up')
    if options['list_presets']:
        rows = list_presets()
        if options['json']:
            return json.dumps({'presets': rows}, indent=2)
        return '\n'.join(f"{row['name']:<26}{row['label']}" for row in rows)
    if options['all']:
        return _run_all(options)
    if options['preset'] is None and not given:
        raise SbirPlacementError('profile: give --preset or at least --front-wall-m', 'missing_field')
    profile = {'label': 'custom'} if options['preset'] is None else get_preset(options['preset'])
    if 'reflection' in given:
        profile['reflections'] = {**profile.get('reflections', {}), **dict(given.pop('reflection'))}
    profile.update(given)
    report = full_report(profile)
    if options['emit_yaml']:
        return report['dsp']['yaml'].rstrip('\n')
    return json.dumps(report, indent=2, allow_nan=False) if options['json'] else _text(report)


def main(argv=None):
    """Run the command line. 0 is success, 2 is refused or invalid input."""
    options = vars(_parser().parse_args(argv))
    try:
        print(_run(options))
        return 0
    except SbirPlacementError as error:
        print(json.dumps({'error': {'code': error.code, 'message': error.message}}) if options['json']
              else f'error: {error.message}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
