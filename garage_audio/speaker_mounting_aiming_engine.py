"""3D aiming, off-axis coverage and overhead rigging checks for wall and ceiling speakers (stdlib only).

``analyze_mounting(preset=None, **values)`` judges one speaker position and returns a plain JSON dict.
``build_camilladsp_config`` makes a CamillaDSP configuration with a cut-only low shelf and a limiter, and
``render_yaml`` its text. Read-only: no network, no file is written, no sound is played, and equal input gives equal output.

Coordinates, in m from one floor corner: x along the length, y along the width, z up.

* Pan is the horizontal heading in degrees: 0 points along +x, and positive turns toward +y, so 90 points along +y.
* Tilt is positive downward: 0 is level and 90 is straight down.

Model, for a zone at the distance d:

* inverse-square level = -20 log10(d) dB, relative to 1 m on axis;
* off-axis level = -6 ((h / (h_beam / 2))^2 + (v / (v_beam / 2))^2) dB, exactly -6 dB at half of either beamwidth. h and v
  are the differences of pan and tilt between the aim and the zone;
* total = the sum of both, and the coverage spread = the highest total minus the lowest, over all zones.

Optimal aiming evaluates a fixed list of aims and takes the one with the smallest spread: at each zone, farthest first; the
priority-weighted mean direction; steps of a tenth from the farthest zone toward each other zone; and the current aim if
it has every zone inside the beam. A tie goes to the higher priority-weighted mean level, then to the earlier aim. A current
aim that misses a zone is no candidate: pointing far away from everybody can look even, but it is not coverage.

A value outside the limits raises ``SpeakerMountingError`` with a ``code``; the command then exits with 2. There is no
override of the 5:1 rigging factor. This is an estimate, not a structural approval.
"""
import argparse
from fractions import Fraction
import json
import math
import sys

from garage_audio.dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
MIN_RIGGING_FACTOR = 5
HALF_BEAM_DB = -6.0
MAX_SPREAD_DB = 6.0
CEILING_GAP_M = 0.15
CEILING_MIN_TILT_DEG = 10.0
OVERHEAD_Z_M = 2.0
MAX_ZONES = 8
MIN_DISTANCE_M = 0.1
MAX_SHELF_Q = 0.7071
MIN_SHELF_GAIN_DB = -12.0
LIMITER_DBFS = (-12.0, -0.1)
# Automatic shelf: (distance up to, dB) for the nearest end wall, the nearest side wall and the ceiling, added up.
BOUNDARY_CUTS_DB = ((0.3, -2.0), (1.0, -1.0))

SAFETY_NOTE = ('Read-only estimate, not a structural approval. Fasten to structure, follow the bracket maker and ask a '
               'qualified rigger if in doubt.')


class SpeakerMountingError(ValueError):
    """An unusable or unsafe request. ``code`` is stable; ``message`` is for people."""

    def __init__(self, code, message):
        super().__init__(f'{code}: {message}')
        self.code = code
        self.message = message


REQUIRED = ('length_m', 'width_m', 'height_m', 'x_m', 'y_m', 'z_m', 'current_tilt_down_deg', 'current_pan_deg',
            'h_beam_deg', 'v_beam_deg', 'speaker_weight_kg', 'bracket_rated_kg', 'zones')
DEFAULTS = {
    'secondary_safety_cable': False,
    'gain_db': None,                # None: chosen from the distances to the walls and the ceiling
    'shelf_q': 0.7,
    'shelf_freq_hz': 200.0,
    'limiter_dbfs': -1.0,
    'allow_unsafe_rigging': False,
}


def _zone(name, x, y, ear_z, priority=1.0):
    return {'name': name, 'x_m': x, 'y_m': y, 'ear_z_m': ear_z, 'priority': priority}


_GARAGE = {'length_m': 7.0, 'width_m': 6.0, 'height_m': 3.0}
PRESETS = {
    'high_wall_zero_tilt_overshoot': {
        **_GARAGE, 'x_m': 0.2, 'y_m': 3.0, 'z_m': 2.7, 'current_tilt_down_deg': 0.0, 'current_pan_deg': 0.0,
        'h_beam_deg': 90.0, 'v_beam_deg': 60.0, 'speaker_weight_kg': 6.0, 'bracket_rated_kg': 40.0,
        'secondary_safety_cable': True,
        'zones': [_zone('workbench', 1.4, 3.0, 1.2, 2.0), _zone('bay_center', 3.7, 2.5, 1.6),
                  _zone('garage_door', 6.2, 3.0, 1.6)]},
    'optimal_constant_coverage_2car_garage': {
        **_GARAGE, 'x_m': 0.2, 'y_m': 3.0, 'z_m': 2.4, 'current_tilt_down_deg': 7.6, 'current_pan_deg': 0.0,
        'h_beam_deg': 90.0, 'v_beam_deg': 50.0, 'speaker_weight_kg': 5.0, 'bracket_rated_kg': 35.0,
        'secondary_safety_cable': True,
        'zones': [_zone('workbench', 1.8, 3.0, 1.4, 2.0), _zone('bay_1', 4.0, 1.7, 1.6), _zone('bay_2', 4.0, 4.3, 1.6),
                  _zone('garage_door', 6.2, 3.0, 1.6)]},
    'ceiling_corner_glare_and_no_safety_cable': {
        'length_m': 6.0, 'width_m': 6.0, 'height_m': 2.7, 'x_m': 0.2, 'y_m': 0.2, 'z_m': 2.6,
        'current_tilt_down_deg': 5.0, 'current_pan_deg': 45.0, 'h_beam_deg': 90.0, 'v_beam_deg': 60.0,
        'speaker_weight_kg': 4.0, 'bracket_rated_kg': 25.0, 'secondary_safety_cable': False,
        'zones': [_zone('workbench', 2.6, 2.2, 1.2), _zone('bay_center', 4.4, 4.0, 1.6)]},
    'workbench_nearfield_clean': {
        'length_m': 6.0, 'width_m': 3.5, 'height_m': 2.7, 'x_m': 0.4, 'y_m': 1.75, 'z_m': 1.6,
        'current_tilt_down_deg': 8.0, 'current_pan_deg': 0.0, 'h_beam_deg': 100.0, 'v_beam_deg': 80.0,
        'speaker_weight_kg': 3.0, 'bracket_rated_kg': 20.0, 'secondary_safety_cable': True,
        'zones': [_zone('bench_left', 1.4, 1.35, 1.4), _zone('bench_right', 1.4, 2.15, 1.4)]},
    'unsafe_rigging_2x_factor_rejected': {
        **_GARAGE, 'x_m': 0.2, 'y_m': 3.0, 'z_m': 2.5, 'current_tilt_down_deg': 12.0, 'current_pan_deg': 0.0,
        'h_beam_deg': 90.0, 'v_beam_deg': 60.0, 'speaker_weight_kg': 12.0, 'bracket_rated_kg': 24.0,
        'secondary_safety_cable': True, 'zones': [_zone('bay_center', 3.7, 3.0, 1.6)]},
    'unsafe_speaker_outside_room': {
        **_GARAGE, 'x_m': 7.5, 'y_m': 3.0, 'z_m': 2.5, 'current_tilt_down_deg': 12.0, 'current_pan_deg': 180.0,
        'h_beam_deg': 90.0, 'v_beam_deg': 60.0, 'speaker_weight_kg': 5.0, 'bracket_rated_kg': 30.0,
        'secondary_safety_cable': True, 'zones': [_zone('bay_center', 3.7, 3.0, 1.6)]},
}
UNSAFE_PRESETS = ('unsafe_rigging_2x_factor_rejected', 'unsafe_speaker_outside_room')
DEFAULT_PRESET = 'optimal_constant_coverage_2car_garage'


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpeakerMountingError('INVALID_NUMBER', f'{name} must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise SpeakerMountingError('INVALID_NUMBER', f'{name} must be finite')
    return value


def _within(value, name, low, high, code):
    value = _number(value, name)
    if not low <= value <= high:
        raise SpeakerMountingError(code, f'{name} must be from {low:g} to {high:g}, not {value:g}')
    return value


def _boolean(value, name):
    if not isinstance(value, bool):
        raise SpeakerMountingError('INVALID_BOOLEAN', f'{name} must be true or false')
    return value


def _exact(value):
    """The decimal number that was typed in, so that 0.15 m and 5 x are compared without binary rounding."""
    return Fraction(repr(value))


def _check_zones(zones, room):
    if not isinstance(zones, (list, tuple)) or not 1 <= len(zones) <= MAX_ZONES:
        raise SpeakerMountingError('INVALID_ZONE_COUNT', f'zones must be a list of 1 to {MAX_ZONES} listener zones')
    checked = []
    for index, zone in enumerate(zones):
        label = f'zones[{index}]'
        if not isinstance(zone, dict):
            raise SpeakerMountingError('INVALID_ZONE', f'{label} must be an object')
        unknown = sorted(map(str, set(zone) - {'name', 'x_m', 'y_m', 'ear_z_m', 'priority'}))
        if unknown:
            raise SpeakerMountingError('UNKNOWN_FIELD', f'{label} has unknown fields: {", ".join(unknown)}')
        missing = [name for name in ('name', 'x_m', 'y_m', 'ear_z_m') if name not in zone]
        if missing:
            raise SpeakerMountingError('MISSING_FIELD', f'{label} needs {", ".join(missing)}')
        name = zone['name']
        if not isinstance(name, str) or not name.strip() or len(name) > 64 or not name.isprintable():
            raise SpeakerMountingError('INVALID_ZONE', f'{label}.name must be printable text of 1 to 64 characters')
        if any(name == other['name'] for other in checked):
            raise SpeakerMountingError('INVALID_ZONE', f'{label}.name is used twice')
        point = {'name': name}
        for key, limit in (('x_m', room[0]), ('y_m', room[1]), ('ear_z_m', room[2])):
            point[key] = _within(zone[key], f'{label}.{key}', 0.0, limit, 'ZONE_OUTSIDE_ROOM')
        point['priority'] = _within(zone.get('priority', 1.0), f'{label}.priority', 0.001, 1000.0, 'INVALID_PRIORITY')
        checked.append(point)
    return checked


def _setup(preset, values):
    """All values, checked. Raises SpeakerMountingError for anything unusable or unsafe."""
    if preset is not None and (not isinstance(preset, str) or preset not in PRESETS):
        raise SpeakerMountingError('UNKNOWN_PRESET', f'preset must be one of: {", ".join(PRESETS)}')
    unknown = sorted(set(values) - set(REQUIRED) - set(DEFAULTS))
    if unknown:
        raise SpeakerMountingError('UNKNOWN_FIELD', f'unknown fields: {", ".join(unknown)}')
    setup = {**DEFAULTS, **(PRESETS[preset] if preset is not None else {}), **values}
    missing = [name for name in REQUIRED if name not in setup]
    if missing:
        raise SpeakerMountingError('MISSING_FIELD', f'missing fields: {", ".join(missing)}')

    if _boolean(setup['allow_unsafe_rigging'], 'allow_unsafe_rigging'):
        raise SpeakerMountingError('UNSAFE_OVERRIDE_REFUSED', 'allow_unsafe_rigging is refused: 5:1 has no override')
    _boolean(setup['secondary_safety_cable'], 'secondary_safety_cable')

    for name in ('speaker_weight_kg', 'bracket_rated_kg'):
        setup[name] = _within(setup[name], name, 0.001, 100000.0, 'INVALID_WEIGHT')
    if _exact(setup['bracket_rated_kg']) < MIN_RIGGING_FACTOR * _exact(setup['speaker_weight_kg']):
        raise SpeakerMountingError(
            'UNSAFE_RIGGING_LOAD_FACTOR',
            f"the bracket is rated {setup['bracket_rated_kg']:g} kg, but a speaker of {setup['speaker_weight_kg']:g} kg "
            f"needs at least {MIN_RIGGING_FACTOR * setup['speaker_weight_kg']:g} kg (5:1)")

    room = []
    for name in ('length_m', 'width_m', 'height_m'):
        setup[name] = _within(setup[name], name, 0.1, 1000.0, 'INVALID_ROOM')
        room.append(setup[name])
    for name, limit in zip(('x_m', 'y_m', 'z_m'), room):
        setup[name] = _within(setup[name], name, 0.0, limit, 'SPEAKER_OUTSIDE_ROOM')
    if setup['z_m'] <= 0:
        raise SpeakerMountingError('SPEAKER_OUTSIDE_ROOM', 'z_m must be above the floor')
    for name in ('h_beam_deg', 'v_beam_deg'):
        setup[name] = _within(setup[name], name, 0.1, 360.0, 'INVALID_BEAMWIDTH')
    setup['current_tilt_down_deg'] = _within(setup['current_tilt_down_deg'], 'current_tilt_down_deg', -90.0, 90.0,
                                             'INVALID_AIM')
    setup['current_pan_deg'] = _within(setup['current_pan_deg'], 'current_pan_deg', -360.0, 360.0, 'INVALID_AIM')

    if setup['gain_db'] is not None:
        gain = _number(setup['gain_db'], 'gain_db')
        if gain > 0:
            raise SpeakerMountingError('UNSAFE_DSP_BOOST', f'gain_db must be at most 0 dB, not {gain:g}')
        setup['gain_db'] = _within(gain, 'gain_db', MIN_SHELF_GAIN_DB, 0.0, 'INVALID_SHELF')
    setup['shelf_q'] = _within(setup['shelf_q'], 'shelf_q', 0.1, MAX_SHELF_Q, 'INVALID_SHELF_Q')
    setup['shelf_freq_hz'] = _within(setup['shelf_freq_hz'], 'shelf_freq_hz', 20.0, 500.0, 'INVALID_SHELF')
    setup['limiter_dbfs'] = _within(setup['limiter_dbfs'], 'limiter_dbfs', *LIMITER_DBFS, 'UNSAFE_LIMITER')

    setup['zones'] = _check_zones(setup['zones'], room)
    for zone in setup['zones']:
        if _geometry(setup, zone)['distance'] < MIN_DISTANCE_M:
            raise SpeakerMountingError('INVALID_ZONE', f"zone {zone['name']} is less than 0.1 m from the speaker")
    return setup


# ---- geometry and level --------------------------------------------------------------------------
def wrap_degrees(angle):
    """The same angle in (-180, 180]."""
    wrapped = math.fmod(angle, 360.0)
    if wrapped > 180.0:
        return wrapped - 360.0
    return wrapped + 360.0 if wrapped <= -180.0 else wrapped


def aim_at(speaker, target):
    """(distance in m, tilt down in degrees, pan in degrees) from one (x, y, z) to another.

    The pan of a target straight above or below has no meaning and is None.
    """
    dx, dy = target[0] - speaker[0], target[1] - speaker[1]
    drop = speaker[2] - target[2]
    horizontal = math.hypot(dx, dy)
    pan = math.degrees(math.atan2(dy, dx)) if horizontal > 1e-9 else None
    return math.hypot(horizontal, drop), math.degrees(math.atan2(drop, horizontal)), pan


def inverse_square_db(distance_m):
    """The level at a distance, relative to 1 m."""
    return -20.0 * math.log10(distance_m)


def off_axis_db(h_off_deg, v_off_deg, h_beam_deg, v_beam_deg):
    """The off-axis level: 0 dB on axis and exactly -6 dB at half of one beamwidth."""
    return HALF_BEAM_DB * ((h_off_deg / (h_beam_deg / 2)) ** 2 + (v_off_deg / (v_beam_deg / 2)) ** 2) + 0.0


def _geometry(setup, zone):
    distance, tilt, pan = aim_at((setup['x_m'], setup['y_m'], setup['z_m']),
                                 (zone['x_m'], zone['y_m'], zone['ear_z_m']))
    return {'distance': distance, 'tilt': tilt, 'pan': pan, 'priority': zone['priority']}


def _evaluate(setup, points, tilt, pan):
    """The off-axis angles and levels of all zones for one aim."""
    rows = []
    for point in points:
        h_off = 0.0 if point['pan'] is None else wrap_degrees(pan - point['pan'])
        v_off = tilt - point['tilt']
        off_axis = off_axis_db(h_off, v_off, setup['h_beam_deg'], setup['v_beam_deg'])
        rows.append({'h_off': h_off, 'v_off': v_off, 'off_axis': off_axis,
                     'total': inverse_square_db(point['distance']) + off_axis,
                     'outside_h': abs(h_off) > setup['h_beam_deg'] / 2 + 1e-9,
                     'outside_v': abs(v_off) > setup['v_beam_deg'] / 2 + 1e-9})
    totals = [row['total'] for row in rows]
    weight = sum(point['priority'] for point in points)
    return {'tilt': tilt, 'pan': pan, 'rows': rows, 'spread': max(totals) - min(totals),
            'mean': sum(point['priority'] * row['total'] for point, row in zip(points, rows)) / weight,
            'covered': not any(row['outside_h'] or row['outside_v'] for row in rows)}


def _candidates(setup, points):
    """(rule, tilt, pan) of every aim to compare, in order of preference."""
    order = sorted(range(len(points)), key=lambda index: (-points[index]['distance'], -points[index]['priority'], index))
    reference = next((points[index]['pan'] for index in order if points[index]['pan'] is not None),
                     wrap_degrees(setup['current_pan_deg']))
    # Pans relative to the farthest zone, so that a mean never goes the long way around.
    turns = [0.0 if point['pan'] is None else wrap_degrees(point['pan'] - reference) for point in points]
    for index in order:
        yield f"zone:{setup['zones'][index]['name']}", points[index]['tilt'], wrap_degrees(reference + turns[index])
    weight = sum(point['priority'] for point in points)
    yield ('priority_weighted_mean', sum(point['priority'] * point['tilt'] for point in points) / weight,
           wrap_degrees(reference + sum(point['priority'] * turn for point, turn in zip(points, turns)) / weight))
    far = order[0]
    for index in order[1:]:
        for step in range(1, 10):
            share = step / 10
            yield (f"between:{setup['zones'][far]['name']}+{setup['zones'][index]['name']}",
                   points[far]['tilt'] + share * (points[index]['tilt'] - points[far]['tilt']),
                   wrap_degrees(reference + turns[far] + share * (turns[index] - turns[far])))


def _optimal(setup, points, current):
    best = None
    for rule, tilt, pan in _candidates(setup, points):
        result = {**_evaluate(setup, points, tilt, pan), 'rule': rule}
        if best is None or _better(result, best):
            best = result
    if current['covered'] and _better(current, best):
        best = {**current, 'rule': 'current_aim'}
    return best


def _better(new, old):
    if abs(new['spread'] - old['spread']) > 1e-6:
        return new['spread'] < old['spread']
    return new['mean'] > old['mean'] + 1e-6


# ---- report --------------------------------------------------------------------------------------
def _tidy(value, digits=3):
    return round(value, digits) + 0.0


def _flags(setup, current):
    flags = []

    def add(code, message):
        flags.append({'code': code, 'message': message})

    missed = [zone['name'] for zone, row in zip(setup['zones'], current['rows']) if row['outside_h'] or row['outside_v']]
    if missed:
        add('TWEETER_BEAM_OVERSHOOT', f'the current aim leaves these zones outside the -6 dB beam: {", ".join(missed)}')
    if current['spread'] > MAX_SPREAD_DB:
        add('EXCESSIVE_COVERAGE_SPREAD', f"the current spread is {current['spread']:.1f} dB, above {MAX_SPREAD_DB:g} dB")
    if (_exact(setup['height_m']) - _exact(setup['z_m']) <= _exact(CEILING_GAP_M)
            and setup['current_tilt_down_deg'] < CEILING_MIN_TILT_DEG):
        add('CEILING_GLARE_BOUNDARY_RISK', 'within 0.15 m of the ceiling and tilted down less than 10 degrees: early '
                                           'ceiling reflections; tilt down or lower the speaker')
    if setup['z_m'] >= OVERHEAD_Z_M and not setup['secondary_safety_cable']:
        add('SECONDARY_SAFETY_CABLE_RECOMMENDED', 'mounted at 2.0 m or higher without a secondary safety cable: add one '
                                                  'on its own structural anchor')
    return flags


def _boundary_distances(setup):
    return {'end_wall_m': min(setup['x_m'], setup['length_m'] - setup['x_m']),
            'side_wall_m': min(setup['y_m'], setup['width_m'] - setup['y_m']),
            'ceiling_m': setup['height_m'] - setup['z_m']}


def _shelf_gain(setup):
    if setup['gain_db'] is not None:
        return setup['gain_db'] + 0.0
    return sum(next((cut for limit, cut in BOUNDARY_CUTS_DB if distance <= limit + 1e-9), 0.0)
               for distance in _boundary_distances(setup).values()) + 0.0


def _aim_report(result):
    return {'tilt_down_deg': _tidy(result['tilt']), 'pan_deg': _tidy(wrap_degrees(result['pan'])),
            'coverage_spread_db': _tidy(result['spread']), 'all_zones_in_beam': result['covered']}


def _zone_aim(row):
    return {'off_axis_h_deg': _tidy(row['h_off']), 'off_axis_v_deg': _tidy(row['v_off']),
            'off_axis_db': _tidy(row['off_axis']), 'total_spl_db': _tidy(row['total']),
            'in_beam': not (row['outside_h'] or row['outside_v'])}


def analyze_mounting(preset=None, **values):
    """Judge one position. ``values`` replace those of the preset. Raises SpeakerMountingError if refused."""
    setup = _setup(preset, values)
    points = [_geometry(setup, zone) for zone in setup['zones']]
    current = _evaluate(setup, points, setup['current_tilt_down_deg'], setup['current_pan_deg'])
    optimal = _optimal(setup, points, current)
    flags = _flags(setup, current)
    before, after = _tidy(current['spread']), _tidy(optimal['spread'])
    return {
        'schema_version': SCHEMA_VERSION,
        'preset': preset,
        'ok': True,
        'status': 'WARN' if flags else 'PASS',
        'speaker': {name: setup[name] for name in ('x_m', 'y_m', 'z_m', 'h_beam_deg', 'v_beam_deg')},
        'room': {name: setup[name] for name in ('length_m', 'width_m', 'height_m')},
        'current_aiming': _aim_report(current),
        'optimal_aiming': {**_aim_report(optimal), 'rule': optimal['rule']},
        'spread_before_db': before,
        'spread_after_db': after,
        'spread_improvement_db': _tidy(before - after),
        'zones': [{**zone, 'distance_m': _tidy(point['distance']), 'required_tilt_down_deg': _tidy(point['tilt']),
                   'required_pan_deg': None if point['pan'] is None else _tidy(point['pan']),
                   'inverse_square_db': _tidy(inverse_square_db(point['distance'])),
                   'current': _zone_aim(now), 'optimal': _zone_aim(then)}
                  for zone, point, now, then in zip(setup['zones'], points, current['rows'], optimal['rows'])],
        'rigging': {'speaker_weight_kg': setup['speaker_weight_kg'], 'bracket_rated_kg': setup['bracket_rated_kg'],
                    'load_factor': _tidy(setup['bracket_rated_kg'] / setup['speaker_weight_kg']),
                    'required_load_factor': float(MIN_RIGGING_FACTOR),
                    'secondary_safety_cable': setup['secondary_safety_cable']},
        'dsp': {'boundary_distances': {name: _tidy(value) for name, value in _boundary_distances(setup).items()},
                'shelf_gain_db': _shelf_gain(setup), 'shelf_q': setup['shelf_q'],
                'shelf_freq_hz': setup['shelf_freq_hz'], 'limiter_dbfs': setup['limiter_dbfs']},
        'flags': flags,
        'note': SAFETY_NOTE,
    }


def list_presets():
    """The names of all presets, the refused ones included."""
    return list(PRESETS)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _assert_config_safe(config):
    """Refuse a configuration with a boost, a steep shelf, a limiter out of range, or any finding of the linter."""
    try:
        shelf = config['filters']['boundary_shelf']['parameters']
        limiter = config['filters']['output_limiter']['parameters']
        safe = (shelf['gain'] <= 0 and shelf['q'] <= MAX_SHELF_Q
                and LIMITER_DBFS[0] <= limiter['clip_limit'] <= LIMITER_DBFS[1])
    except (KeyError, TypeError):
        raise SpeakerMountingError('INVALID_CONFIG', 'not a configuration of build_camilladsp_config') from None
    report = lint_dsp_config(config)
    if not safe or report['violations'] or report['warnings']:
        details = '; '.join(map(str, [*report['violations'], *report['warnings']])) or 'a value is outside its limit'
        raise SpeakerMountingError('UNSAFE_DSP_CONFIG', details)


def build_camilladsp_config(preset=None, **values):
    """A stereo CamillaDSP configuration as a dict, checked by ``dsp_linter``. The devices are placeholders."""
    setup = _setup(preset, values)

    def device(name):
        return {'type': 'Alsa', 'channels': 2, 'device': f'hw:{name}_PLACEHOLDER', 'format': 'S32_LE'}

    config = {
        'title': 'Speaker mounting boundary trim, cut-only',
        'devices': {'samplerate': 48000, 'chunksize': 1024, 'capture': device('CAPTURE'),
                    'playback': device('PLAYBACK')},
        'filters': {
            'boundary_shelf': {'type': 'Biquad', 'parameters': {
                'type': 'Lowshelf', 'freq': setup['shelf_freq_hz'], 'q': setup['shelf_q'], 'gain': _shelf_gain(setup)}},
            'output_limiter': {'type': 'Limiter', 'parameters': {
                'clip_limit': setup['limiter_dbfs'], 'soft_clip': False}}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['boundary_shelf', 'output_limiter']}],
    }
    _assert_config_safe(config)
    return config


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent=0):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def render_yaml(config):
    """The YAML text of a configuration of ``build_camilladsp_config``. One that was made unsafe is refused."""
    _assert_config_safe(config)
    return '\n'.join(_yaml_lines(config)) + '\n'


# ---- command line --------------------------------------------------------------------------------
def _text(report):
    rigging, now, best = report['rigging'], report['current_aiming'], report['optimal_aiming']
    lines = [f"{report['preset']}: {report['status']}",
             f"Current aim: tilt {now['tilt_down_deg']:.1f} deg down, pan {now['pan_deg']:.1f} deg, "
             f"spread {report['spread_before_db']:.1f} dB",
             f"Optimal aim: tilt {best['tilt_down_deg']:.1f} deg down, pan {best['pan_deg']:.1f} deg, "
             f"spread {report['spread_after_db']:.1f} dB ({best['rule']})",
             f"Rigging: {rigging['load_factor']:.1f}x of the speaker weight (at least "
             f"{rigging['required_load_factor']:.1f}x), safety cable: "
             f"{'yes' if rigging['secondary_safety_cable'] else 'no'}"]
    lines += [f"Zone {zone['name']}: {zone['distance_m']:.2f} m, {zone['current']['total_spl_db']:.1f} dB now, "
              f"{zone['optimal']['total_spl_db']:.1f} dB with the optimal aim" for zone in report['zones']]
    outside = [zone['name'] for zone in report['zones'] if not zone['optimal']['in_beam']]
    if outside:
        lines.append('Still outside the -6 dB beam with the optimal aim: ' + ', '.join(outside))
    lines += [f"Warning {flag['code']}: {flag['message']}" for flag in report['flags']]
    return '\n'.join([*lines, report['note']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.speaker_mounting_aiming_engine', allow_abbrev=False,
        description='Aiming, coverage and overhead rigging checks for a wall or ceiling speaker. Read-only.',
        epilog='Exit status: 0 for a result, also with warnings; 2 if refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', default=DEFAULT_PRESET, help='default: %(default)s')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print one JSON object')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP YAML')
    output.add_argument('--list-presets', action='store_true', help='print the names of the presets')
    return parser


def main(argv=None):
    """Run the command and return the exit status: 0 for a result, 2 if refused. Wrong arguments exit with 2."""
    options = _parser().parse_args(argv)
    try:
        if options.list_presets:
            text = '\n'.join(list_presets())
        elif options.emit_yaml:
            text = ('# Offline proposal: replace both device placeholders before use.\n'
                    + render_yaml(build_camilladsp_config(options.preset)).rstrip('\n'))
        else:
            report = analyze_mounting(options.preset)
            text = json.dumps(report, indent=2, allow_nan=False) if options.json else _text(report)
    except SpeakerMountingError as error:
        if options.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'preset': options.preset, 'ok': False, 'status': 'REFUSED',
                              'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'REFUSED {error.code}: {error.message}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
