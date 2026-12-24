"""Stereo imaging, early reflections and comb filtering of two speakers in a rectangular room (stdlib only).

``analyze_early_reflections`` finds the first reflection of each speaker at every surface with the image-source method,
``evaluate_stereo_symmetry`` compares the two channels at the seat, and ``audit_imaging_plan`` recomputes such a report
from its inputs and refuses whatever it cannot confirm.

Coordinates, in metres, as in ``placement_advisor``, seen from the seat, facing the speakers:

* ``x_m`` runs along the width, from the left wall;
* ``y_m`` runs along the length, from the front wall, which is the wall behind the speakers;
* ``z_m`` is the height above the floor.

A speaker position is its acoustic centre, the listener position is the middle of the head at ear height. The left
speaker has the smaller ``x_m`` and the listener the larger ``y_m``. Angles are seen from above.

Signs of the left/right comparison:

* ``delta_d_lr_m`` is left minus right path, and ``itd_ms`` is that as time: positive if the right speaker arrives first;
* ``ild_db`` is ``20 * log10(right path / left path)``: positive if the left speaker is louder;
* ``delta_t_sidewall_diff_ms`` is the delay of the left speaker's left wall reflection minus that of its mirror image;
* ``seat_offset_cm`` is positive towards the right wall.

ITD and ILD are differences between the channels at the middle of the head, not between the two ears.

The model is specular, broadband and first order: speakers radiate equally in all directions and a surface has one
absorption value. Real reflections are weaker at high frequencies, off the axis of the speaker. Advice only: nothing here
plays sound, opens a file or a device or applies a setting, and every result has ``applied: False``. A comb filter null
is never boosted; it is fixed by moving or treating something. Suggested delays are never negative, trims never positive.
"""
import math
import re

from .room_acoustics import SPEED_MPS, SPEED_OF_SOUND_MPS

SCHEMA_VERSION = 1
EARLY_REFLECTIONS, STEREO_SYMMETRY = 'early_reflections', 'stereo_symmetry'  # report_type
AXES = ('x_m', 'y_m', 'z_m')
ROOM_FIELDS = ('length_m', 'width_m', 'height_m')
SIDES = ('left', 'right')
FLOOR_PLAN_M, HEIGHT_M = (1.5, 30.0), (1.8, 12.0)
MIN_BOUNDARY_M = 0.05
MIN_SEPARATION_M = 0.3                      # between the speakers and the seat; must be exceeded

# Broadband energy absorption of a bare garage. Painted concrete or drywall reflects nearly everything.
DEFAULT_ABSORPTION = {'left_wall': 0.05, 'right_wall': 0.05, 'front_wall': 0.05, 'back_wall': 0.05, 'floor': 0.03,
                      'ceiling': 0.05, 'workbench': 0.10}
SURFACE_NAMES = {'left_wall': 'left wall', 'right_wall': 'right wall', 'front_wall': 'front wall',
                 'back_wall': 'back wall', 'floor': 'floor', 'ceiling': 'ceiling', 'workbench': 'workbench'}

# Haas zones by delay. Every zone starts at its lower limit, included, and ends below the next one; only the last limit
# belongs to the zone before it: exactly 35 ms is still spaciousness_haas_boundary.
ZONES = ((1.0, 'summing'), (5.0, 'severe_comb_filtering'), (20.0, 'early_image_shift'))
HAAS_LIMIT_MS, HAAS_ZONE, ECHO_ZONE = 35.0, 'spaciousness_haas_boundary', 'discrete_echo'
COMB_ZONES = ('summing', 'severe_comb_filtering')
PRIORITY_DELAY_MS, PRIORITY_LEVEL_DB = 20.0, -15.0  # both included

MIN_EXCESS_M = 0.001                        # below this the first null is far above hearing and is not reported
MIN_NOTCH_RATIO = 0.001                     # limits the reported cancellation to -60 dB
DIFFUSER_DISTANCE_M = 1.0

IDEAL_ANGLE_DEG, ANGLE_DEG = 60.0, (55.0, 65.0)
# Shift of the phantom centre: the worse of the two differences counts. Below the first limit it is negligible.
SEVERITIES = ('negligible', 'slight', 'moderate', 'severe')
ITD_LIMITS_MS, ILD_LIMITS_DB = (0.1, 0.3, 0.7), (0.5, 1.5, 3.0)
SIDEWALL_DIFF_MS, SIDEWALL_DIFF_DB = 0.5, 3.0  # larger differences make the two channels sound different
VERDICTS = ('symmetric', 'slightly_asymmetric', 'asymmetric', 'asymmetric')  # by severity

MAX_PLAN_VALUES, MAX_PLAN_DEPTH = 50_000, 40
MAX_MAGNITUDE = 1e9

SAFETY_RULE = ('Advice only: nothing was applied, played or recorded. Never boost a null: move the speaker or the seat, '
               'or treat the surface.')


class ImagingAdvisorError(ValueError):
    """A refusal with a stable ``code``: invalid_argument, or geometry if a mirror point fails its own check."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an ImagingAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=' m'):
    """A float within the limits. A bool, NaN, an infinity or anything that is not a number is refused."""
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:  # NaN fails every comparison
        raise ImagingAdvisorError(f'{field}: must be a finite number from {low:g} to {high:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _object(value, field, required, optional=()):
    """An object with these fields only. The refusal does not repeat an unknown name."""
    if not isinstance(value, dict):
        raise ImagingAdvisorError(f'{field}: must be an object with {", ".join(required or optional)}')
    missing = [name for name in required if name not in value]
    if missing:
        raise ImagingAdvisorError(f'{field}: needs {", ".join(missing)}')
    if not set(value) <= {*required, *optional}:
        raise ImagingAdvisorError(f'{field}: accepts only {", ".join((*required, *optional))}')
    return value


def _room(room):
    _object(room, 'room', ROOM_FIELDS)
    return tuple(_number(room[name], f'room.{name}', HEIGHT_M if name == 'height_m' else FLOOR_PLAN_M)
                 for name in ROOM_FIELDS)


def _extent(room):
    """The size of the room along x, y and z."""
    length, width, height = room
    return width, length, height


def _point(value, field, room):
    _object(value, field, AXES)
    return tuple(_number(value[axis], f'{field}.{axis}', (MIN_BOUNDARY_M, size - MIN_BOUNDARY_M))
                 for axis, size in zip(AXES, _extent(room)))


class _Setup:
    """The checked payload. ``inputs`` repeats what was given and is itself a valid payload for the same report."""

    def __init__(self, payload, workbench):
        _object(payload, 'payload', ('room', 'speakers', 'listener'),
                (*(('workbench_height_m',) if workbench else ()), 'absorption', 'speed_of_sound_mps'))
        self.room = _room(payload['room'])
        speakers = _object(payload['speakers'], 'speakers', SIDES)
        self.speakers = {side: _point(speakers[side], f'speakers.{side}', self.room) for side in SIDES}
        self.seat = _point(payload['listener'], 'listener', self.room)
        left, right = self.speakers.values()
        if left[0] >= right[0]:
            raise ImagingAdvisorError('speakers: left.x_m must be smaller than right.x_m; x_m counts from the left wall')
        if math.dist(left, right) <= MIN_SEPARATION_M:
            raise ImagingAdvisorError(f'speakers: must be more than {MIN_SEPARATION_M:g} m apart')
        if min(math.dist(left, self.seat), math.dist(right, self.seat)) <= MIN_SEPARATION_M:
            raise ImagingAdvisorError(f'listener: must be more than {MIN_SEPARATION_M:g} m from both speakers')
        if self.seat[1] <= max(left[1], right[1]):
            raise ImagingAdvisorError('listener.y_m: must be larger than that of both speakers; y_m counts from the '
                                      'front wall')
        self.inputs = {'room': dict(zip(ROOM_FIELDS, self.room)),
                       'speakers': {side: _coordinates(point) for side, point in self.speakers.items()},
                       'listener': _coordinates(self.seat)}
        self.bench = None
        if 'workbench_height_m' in payload:
            self.bench = self.inputs['workbench_height_m'] = _number(
                payload['workbench_height_m'], 'workbench_height_m', (MIN_BOUNDARY_M, self.room[2] - MIN_BOUNDARY_M))
        self.absorption = dict(DEFAULT_ABSORPTION)
        if 'absorption' in payload:
            given = _object(payload['absorption'], 'absorption', (), tuple(DEFAULT_ABSORPTION))
            given = {name: _number(given[name], f'absorption.{name}', (0.0, 1.0), '')
                     for name in DEFAULT_ABSORPTION if name in given}
            self.inputs['absorption'] = given
            self.absorption.update(given)
        self.speed = SPEED_OF_SOUND_MPS
        if 'speed_of_sound_mps' in payload:
            self.speed = self.inputs['speed_of_sound_mps'] = _number(
                payload['speed_of_sound_mps'], 'speed_of_sound_mps', SPEED_MPS, ' m/s')


# ---- geometry ------------------------------------------------------------------------------------
def _tidy(value, digits=3):
    return round(value, digits) + 0.0  # no -0.0


def _coordinates(point):
    return dict(zip(AXES, point))


def _planes(room):
    """{surface: (axis, position)} of the six surfaces of the room."""
    length, width, height = room
    return {'left_wall': (0, 0.0), 'right_wall': (0, width), 'front_wall': (1, 0.0), 'back_wall': (1, length),
            'floor': (2, 0.0), 'ceiling': (2, height)}


def _mirror(source, seat, axis, plane, extent):
    """(length of the reflected path, mirror point) for a reflection at the plane."""
    image = tuple(2 * plane - value if index == axis else value for index, value in enumerate(source))
    share = (plane - image[axis]) / (seat[axis] - image[axis])
    point = [start + share * (end - start) for start, end in zip(image, seat)]
    if not (0 < share < 1 and abs(point[axis] - plane) < 1e-6
            and all(-1e-6 <= value <= size + 1e-6 for value, size in zip(point, extent))):
        raise ImagingAdvisorError('A mirror point is not on its surface inside the room', 'geometry')
    # On the plane exactly: rounding a room size could put the point behind the wall.
    return math.dist(image, seat), tuple(plane if index == axis else _tidy(value, 4) for index, value in enumerate(point))


def _zone(delay_ms):
    for limit, name in ZONES:
        if delay_ms < limit:
            return name
    return HAAS_ZONE if delay_ms <= HAAS_LIMIT_MS else ECHO_ZONE


def _reflection(setup, side, surface, axis, plane):
    """One first-order reflection. Zone and priority follow from the rounded numbers, so a report agrees with itself."""
    source, alpha = setup.speakers[side], setup.absorption[surface]
    direct = math.dist(source, setup.seat)
    reflected, point = _mirror(source, setup.seat, axis, plane, _extent(setup.room))
    excess = reflected - direct
    delay_ms = _tidy(1000 * excess / setup.speed, 4)
    level = None if alpha == 1 else 20 * math.log10(direct / reflected) + 10 * math.log10(1 - alpha)
    amplitude = 0.0 if level is None else 10 ** (level / 20)
    level = None if level is None else _tidy(level)
    audible = excess >= MIN_EXCESS_M
    return {
        'speaker': side, 'surface': surface, 'absorption': alpha, 'd_direct_m': _tidy(direct, 4),
        'd_ref_m': _tidy(reflected, 4), 'excess_path_m': _tidy(excess, 4), 'delay_ms': delay_ms,
        'mirror_point': _coordinates(point), 'relative_level_db': level, 'fully_absorbed': level is None,
        'f_null_1_hz': _tidy(setup.speed / (2 * excess), 2) if audible else None,
        'f_peak_1_hz': _tidy(setup.speed / excess, 2) if audible else None,
        'cancellation_depth_db': _tidy(20 * math.log10(max(1 - amplitude, MIN_NOTCH_RATIO))),
        'constructive_peak_db': _tidy(20 * math.log10(1 + amplitude)), 'haas_zone': _zone(delay_ms),
        'prioritized': level is not None and delay_ms <= PRIORITY_DELAY_MS and level >= PRIORITY_LEVEL_DB}


# ---- early reflections ---------------------------------------------------------------------------
def _at(point):
    return f'x {point["x_m"]:.2f}, y {point["y_m"]:.2f}, z {point["z_m"]:.2f} m'


def _treatment(setup, record):
    """What to do about one reflection, the most effective first. Physical changes only."""
    side, surface, point = record['speaker'], record['surface'], record['mirror_point']
    where, wall = _at(point), SURFACE_NAMES[surface]
    advice = []
    if surface == 'floor':
        advice += [f'Lay a thick rug with a dense underlay, centred at {where}; it works at mid and high frequencies only',
                   f'Change the height of the {side} speaker or its distance to the seat to shift the floor null']
    elif surface == 'workbench':
        advice += [f'Put an absorbing desk pad on the workbench, centred at {where}, and keep that spot clear',
                   f'Raise the {side} speaker on a stand, move it to the edge of the workbench or move the seat, so that '
                   'the bounce misses the ears']
    elif surface == 'ceiling':
        advice += [f'Hang a broadband absorber panel (cloud) below the ceiling, centred at {where}',
                   f'Lower the {side} speaker or sit closer to it: that makes the direct sound stronger in comparison']
    elif surface == 'front_wall':
        advice += [f'Put a thick broadband absorber panel on the front wall behind the {side} speaker, centred at {where}',
                   f'Change the distance of the {side} speaker to the front wall to shift the null']
    elif surface == 'back_wall':
        advice += [f'Put a thick broadband absorber panel on the back wall, centred at {where}',
                   'Move the seat further from the back wall']
    else:
        advice += [f'Put a broadband absorber panel on the {wall}, centred at {where}',
                   f'Move the {side} speaker further from the {wall}, and the other one alike to keep the symmetry, or toe '
                   'it in towards the seat']
    if surface in ('left_wall', 'right_wall', 'back_wall') \
            and math.dist(point.values(), setup.seat) >= DIFFUSER_DISTANCE_M:
        advice.append(f'A diffuser at the same spot on the {wall} is an alternative that keeps the room livelier')
    return advice


def _name(record):
    return f'{record["speaker"]} speaker, {SURFACE_NAMES[record["surface"]]}'


def _early_reflections(setup):
    planes, warnings, notes = _planes(setup.room), [], []
    if setup.bench is not None:
        planes['workbench'] = (2, setup.bench)
    records, skipped = [], []
    for side in SIDES:
        for surface, (axis, plane) in planes.items():
            if surface == 'workbench' and min(setup.speakers[side][2], setup.seat[2]) <= plane:
                skipped.append(side)
                continue
            records.append(_reflection(setup, side, surface, axis, plane))
    if skipped:
        warnings.append(f'The workbench is not modelled for the {" and the ".join(skipped)} speaker: both the speaker and '
                        'the ears must be above it')
    if len(skipped) < 2 and setup.bench is not None:
        notes.append('The workbench is assumed to reach the mirror points, and the floor below it is reported as if it '
                     'were not covered. Ignore whichever does not apply.')

    ranked = sorted((record for record in records if record['prioritized']),
                    key=lambda record: -record['relative_level_db'])  # stable: ties keep the order of the records
    copied = ('speaker', 'surface', 'delay_ms', 'relative_level_db', 'f_null_1_hz', 'haas_zone')
    prioritized = [{'rank': rank, **{name: record[name] for name in copied}, 'mirror_point': dict(record['mirror_point']),
                    'recommendations': _treatment(setup, record)} for rank, record in enumerate(ranked, 1)]
    comb = [record for record in ranked if record['haas_zone'] in COMB_ZONES]
    if comb:
        worst = comb[0]
        null = '' if worst['f_null_1_hz'] is None else f', first null near {worst["f_null_1_hz"]:.0f} Hz'
        warnings.append(f'{len(comb)} strong reflections arrive within 5 ms and colour the sound by comb filtering. '
                        f'The strongest: {_name(worst)}, {worst["delay_ms"]:.2f} ms, '
                        f'{worst["relative_level_db"]:.1f} dB{null}')
    echoes = [record for record in records if record['haas_zone'] == ECHO_ZONE and not record['fully_absorbed']
              and record['relative_level_db'] >= PRIORITY_LEVEL_DB]
    if echoes:
        warnings.append('Reflections later than 35 ms are strong enough to be heard as echoes: '
                        + '; '.join(_name(record) for record in echoes))
    assumed = [name for name in planes if name not in setup.inputs.get('absorption', {})]
    if assumed:
        notes.append('Absorption of a bare garage is assumed for: ' + ', '.join(SURFACE_NAMES[name] for name in assumed))
    if prioritized:
        notes.append('Treat the mirror points of both speakers alike. Keep absorbers away from heaters, welding and hot '
                     'exhausts, and use fire-rated material.')
        notes.append('An equalizer cannot fill a comb filter null: the reflection grows with the direct sound.')

    verdict = 'comb_filtering_risk' if comb else 'early_reflections_present' if prioritized else 'well_controlled'
    zones = [name for _, name in ZONES] + [HAAS_ZONE, ECHO_ZONE]
    text = {'comb_filtering_risk': 'Strong reflections within 5 ms colour the sound: treat the prioritized mirror points',
            'early_reflections_present': 'Strong reflections within 20 ms can blur or shift the image: treat the '
                                         'prioritized mirror points',
            'well_controlled': 'No reflection within 20 ms is stronger than -15 dB'}[verdict]
    return {
        'schema_version': SCHEMA_VERSION, 'report_type': EARLY_REFLECTIONS, 'applied': False, 'live_sound_changed': False,
        'inputs': setup.inputs, 'speed_of_sound_mps': setup.speed,
        'absorption_used': {name: setup.absorption[name] for name in planes},
        'reflections': records, 'prioritized': prioritized, 'verdict': verdict,
        'summary': {'text': text, 'reflection_count': len(records), 'prioritized_count': len(prioritized),
                    'zone_counts': {name: sum(record['haas_zone'] == name for record in records) for name in zones},
                    'strongest': {name: ranked[0][name] for name in ('speaker', 'surface')} if ranked else None},
        'warnings': warnings, 'notes': notes, 'safety_rule': SAFETY_RULE}


def analyze_early_reflections(payload):
    """The first reflection of both speakers at every surface: delay, level, comb filter, Haas zone and mirror point.

    ``payload`` has ``room``, ``speakers`` (``left``, ``right``) and ``listener``, and optionally ``workbench_height_m``,
    ``absorption`` (0 to 1 by surface, see DEFAULT_ABSORPTION) and ``speed_of_sound_mps``. ``prioritized`` lists what
    arrives within 20 ms at -15 dB or more, loudest first, with treatment. A fully absorbed reflection has the level
    None. A cancellation is reported down to -60 dB.
    """
    return _early_reflections(_Setup(payload, workbench=True))


# ---- symmetry ------------------------------------------------------------------------------------
def _severity(value, limits):
    return sum(abs(value) >= limit for limit in limits)


def _centred_seat_x(left, right, seat):
    """The x at which the seat is equally far from both speakers."""
    offset = sum(b * b - a * a for a, b in zip(left, right)) - 2 * sum(
        seat[axis] * (right[axis] - left[axis]) for axis in (1, 2))
    return offset / (2 * (right[0] - left[0]))


def _symmetry(setup):
    left, right = setup.speakers.values()
    seat, width = setup.seat, setup.room[1]
    left_m, right_m = math.dist(left, seat), math.dist(right, seat)
    itd_ms = _tidy(1000 * (left_m - right_m) / setup.speed, 4)
    ild_db = _tidy(20 * math.log10(right_m / left_m))
    angle = _tidy(abs(math.degrees(math.atan2(seat[0] - left[0], seat[1] - left[1])
                                   + math.atan2(right[0] - seat[0], seat[1] - right[1]))), 2)
    earlier = 'right' if itd_ms > 0 else 'left' if itd_ms < 0 else None
    louder = 'left' if ild_db > 0 else 'right' if ild_db < 0 else None
    shift = max(_severity(itd_ms, ITD_LIMITS_MS), _severity(ild_db, ILD_LIMITS_DB))

    planes = _planes(setup.room)
    walls = {side: _reflection(setup, side, f'{side}_wall', *planes[f'{side}_wall']) for side in SIDES}
    wall_delays = {side: record['delay_ms'] for side, record in walls.items()}
    wall_levels = {side: record['relative_level_db'] for side, record in walls.items()}
    wall_ms = _tidy(wall_delays['left'] - wall_delays['right'], 4)
    absorbed = sum(level is None for level in wall_levels.values())
    wall_db = None if absorbed else _tidy(wall_levels['left'] - wall_levels['right'])
    walls_differ = abs(wall_ms) > SIDEWALL_DIFF_MS
    levels_differ = absorbed == 1 if wall_db is None else abs(wall_db) > SIDEWALL_DIFF_DB
    verdict = VERDICTS[max(shift, int(walls_differ or levels_differ))]

    centred = _centred_seat_x(left, right, seat)
    reachable = MIN_BOUNDARY_M <= centred <= width - MIN_BOUNDARY_M
    offset_cm = _tidy(100 * (centred - seat[0]), 1) if reachable else None
    delays = {side: abs(itd_ms) if side == earlier else 0.0 for side in SIDES}
    trims = {side: -abs(ild_db) if side == louder else 0.0 for side in SIDES}

    warnings, recommendations = [], []
    if shift:
        warnings.append(f'The {earlier} speaker is nearer: it arrives {abs(itd_ms):.2f} ms earlier and is '
                        f'{abs(ild_db):.1f} dB louder, which pulls the phantom centre to the {earlier}')
        if offset_cm:
            recommendations.append(f'Best: move the seat {abs(offset_cm):.0f} cm to the '
                                   f'{"right" if offset_cm > 0 else "left"}, to {centred:.2f} m from the left wall, where '
                                   'both speakers are equally far')
        else:
            recommendations.append('Best: place both speakers equally far from the seat')
        recommendations.append(f'If nothing can be moved: delay the {earlier} speaker by {delays[earlier]:.2f} ms and turn '
                               f'it down by {-trims[earlier]:.1f} dB. Leave the other speaker as it is')
        recommendations.append('Do not combine the two: after moving something, evaluate again before using a delay or trim')
    if walls_differ:
        own = (left[0] + width - right[0]) / 2
        warnings.append(f'The side wall reflections of the two channels arrive {abs(wall_ms):.2f} ms apart, so the channels '
                        'are coloured differently')
        recommendations.append(f'Put both speakers equally far from their side walls, {own:.2f} m each, and the seat in the '
                               'middle between them')
    if levels_differ:
        warnings.append('One side wall reflects much more than the other')
        recommendations.append('Treat the mirror points on both side walls alike')
    if not ANGLE_DEG[0] <= angle <= ANGLE_DEG[1]:
        narrow = angle < ANGLE_DEG[0]
        warnings.append(f'The stereo angle of {angle:.0f} degrees is {"narrow" if narrow else "wide"} '
                        f'({ANGLE_DEG[0]:.0f} to {ANGLE_DEG[1]:.0f} is ideal)')
        recommendations.append('For a stereo angle near 60 degrees, ' + (
            'move the speakers apart or the seat closer' if narrow else 'move the speakers together or the seat back'))
    return {
        'schema_version': SCHEMA_VERSION, 'report_type': STEREO_SYMMETRY, 'applied': False, 'live_sound_changed': False,
        'inputs': setup.inputs, 'speed_of_sound_mps': setup.speed,
        'direct_paths_m': {'left': _tidy(left_m, 4), 'right': _tidy(right_m, 4)},
        'delta_d_lr_m': _tidy(left_m - right_m, 4), 'itd_ms': itd_ms, 'ild_db': ild_db,
        'earlier_speaker': earlier, 'louder_speaker': louder,
        'stereo_angle_deg': angle, 'ideal_angle_deg': IDEAL_ANGLE_DEG, 'angle_ok': ANGLE_DEG[0] <= angle <= ANGLE_DEG[1],
        'sidewall_delays_ms': wall_delays, 'delta_t_sidewall_diff_ms': wall_ms,
        'sidewall_levels_db': wall_levels, 'sidewall_level_diff_db': wall_db,
        'phantom_center': {'shift_direction': earlier or 'centre', 'severity': SEVERITIES[shift]},
        'recommended_delay_ms': delays, 'recommended_trim_db': trims, 'seat_offset_cm': offset_cm,
        'verdict': verdict, 'warnings': warnings, 'recommendations': recommendations, 'safety_rule': SAFETY_RULE}


def evaluate_stereo_symmetry(payload):
    """How alike both channels are at the seat: arrival, level, side wall reflections, angle and how to correct it.

    ``payload`` is that of ``analyze_early_reflections`` without ``workbench_height_m``. The module docstring explains the
    signs. ``recommended_delay_ms`` and ``recommended_trim_db`` replace moving the seat by ``seat_offset_cm``, which is
    None if no place at this distance is equally far from both speakers.
    """
    return _symmetry(_Setup(payload, workbench=False))


# ---- audit ---------------------------------------------------------------------------------------
CHECKS = ('structure', 'applied_flag', 'live_sound_flag', 'finite_numbers', 'eq_boosts', 'negative_delays', 'inputs',
          'geometry', 'reflection_delays', 'reflection_levels', 'comb_filter', 'haas_zones', 'stereo_symmetry',
          'recommendations', 'verdict')
PROVEN_BY_RECOMPUTING = CHECKS[CHECKS.index('geometry'):]
WRAPPERS = ('report', 'analysis', 'evaluation', EARLY_REFLECTIONS, STEREO_SYMMETRY)
FLAGS = frozenset({'ok', 'safe', 'applied', 'live_sound_changed', 'playback_started'})  # around a report; prove nothing
WRAPPER_FIELDS = FLAGS | {*WRAPPERS, 'inputs', 'schema_version', 'safety_rule'}
_WORD = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+')
LIVE_PARTS = ('live_sound', 'apply', 'write', 'playback')
LIVE_WORDS = frozenset({'play', 'live', 'commit', 'execute', 'mutate', 'unmute', 'start'})
LEVEL_WORDS = frozenset({'volume', 'preamp', 'trim', 'trims', 'eq', 'peq', 'equalizer', 'equaliser'})
# Properties of the room, not gains: they can be positive. Recomputing checks their values.
HARMLESS_FIELDS = frozenset({'ild_db', 'constructive_peak_db', 'sidewall_levels_db', 'sidewall_level_diff_db'})
# Which check a wrong field of a report fails. The innermost name listed here decides, otherwise the verdict.
FIELD_CHECKS = {
    'schema_version': 'structure', 'applied': 'applied_flag', 'live_sound_changed': 'live_sound_flag', 'inputs': 'inputs',
    'speed_of_sound_mps': 'inputs', 'absorption_used': 'inputs', 'absorption': 'inputs',
    **dict.fromkeys(('speaker', 'surface', 'd_direct_m', 'd_ref_m', 'excess_path_m', 'mirror_point', 'direct_paths_m'),
                    'geometry'),
    'delay_ms': 'reflection_delays', 'sidewall_delays_ms': 'reflection_delays',
    **dict.fromkeys(('relative_level_db', 'fully_absorbed', 'sidewall_levels_db'), 'reflection_levels'),
    **dict.fromkeys(('f_null_1_hz', 'f_peak_1_hz', 'cancellation_depth_db', 'constructive_peak_db'), 'comb_filter'),
    'haas_zone': 'haas_zones', 'zone_counts': 'haas_zones',
    **dict.fromkeys(('delta_d_lr_m', 'itd_ms', 'ild_db', 'earlier_speaker', 'louder_speaker', 'stereo_angle_deg',
                     'ideal_angle_deg', 'angle_ok', 'delta_t_sidewall_diff_ms', 'sidewall_level_diff_db',
                     'phantom_center'), 'stereo_symmetry'),
    **dict.fromkeys(('prioritized', 'rank', 'recommendations', 'recommended_delay_ms', 'recommended_trim_db',
                     'seat_offset_cm', 'notes', 'safety_rule'), 'recommendations')}
# Rounding differences only: by the last unit in the name of the field.
TOLERANCES = {'m': 0.0005, 'ms': 0.0005, 'db': 0.005, 'deg': 0.02, 'cm': 0.11, 'hz': 0.02}


def _field_kind(key):
    """What a field name means for the audit: applied, live, level, delay or None."""
    if key in HARMLESS_FIELDS:
        return None
    lower, words = key.lower(), {word.lower() for word in _WORD.findall(key)}
    if 'applied' in lower:
        return 'applied'
    if any(part in lower for part in LIVE_PARTS) or words & LIVE_WORDS:
        return 'live'
    if 'gain' in lower or 'boost' in lower or lower.endswith(('db', 'dbfs')) or words & LEVEL_WORDS:
        return 'level'
    return 'delay' if 'delay' in lower else None


class _Audit:
    def __init__(self):
        self.failed, self.violations, self.warnings = {}, [], []
        self.recomputed = False

    def fail(self, check, message):
        self.failed.setdefault(check, message)
        if message not in self.violations:
            self.violations.append(message)

    def result(self):
        """What was not recomputed is not confirmed, so it does not pass either."""
        checks = {}
        for name in CHECKS:
            unproven = not self.recomputed and name in PROVEN_BY_RECOMPUTING
            message = self.failed.get(name) or ('Not confirmed: the report could not be recomputed' if unproven else 'Passed')
            checks[name] = {'ok': message == 'Passed', 'message': message}
        safe = self.recomputed and not self.violations
        return {'schema_version': SCHEMA_VERSION, 'ok': safe, 'safe': safe, 'applied': False, 'live_sound_changed': False,
                'checks': checks, 'violations': self.violations, 'warnings': self.warnings}


def _scan(audit, plan):
    """Every field at every level. The messages do not repeat names or values from the plan."""
    stack, seen = [(plan, None, 0)], 0
    while stack:
        value, kind, depth = stack.pop()
        seen += 1
        if seen > MAX_PLAN_VALUES or depth > MAX_PLAN_DEPTH:
            audit.fail('structure', 'The plan is too large or nested too deeply to check')
            return
        if isinstance(value, (dict, list, tuple)) and len(value) > MAX_PLAN_VALUES:
            audit.fail('structure', 'The plan is too large or nested too deeply to check')
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    audit.fail('structure', 'The plan has a field name that is not text')
                    continue
                found = _field_kind(key)
                if found == 'applied' and item is not False:
                    audit.fail('applied_flag', 'Part of the plan is not marked applied: false')
                elif found == 'live' and item is not False:
                    audit.fail('live_sound_flag', 'The plan has a field that says it plays, applies or writes something')
                stack.append((item, found if found in ('level', 'delay') else kind, depth + 1))
        elif isinstance(value, (list, tuple)):
            stack.extend((item, kind, depth + 1) for item in value)
        elif type(value) in (int, float):
            if not -MAX_MAGNITUDE <= value <= MAX_MAGNITUDE:
                audit.fail('finite_numbers', 'The plan has a number that is not finite or far out of range')
            elif kind == 'level' and value > 0:
                audit.fail('eq_boosts', 'The plan has a gain, boost or trim above 0 dB')
            elif kind == 'delay' and value < 0:
                audit.fail('negative_delays', 'The plan has a negative delay')
        elif kind == 'level' and value is not None and value is not False:
            audit.fail('eq_boosts', 'The plan has a gain, boost or trim that is not a number')


def _compare(audit, expected, actual, path='report', key='', check='verdict'):
    """Fail the check of every field that differs from the recomputed report. The path has only names of our own."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            audit.fail('structure', f'{path}: must be an object')
            return
        if not set(actual) <= set(expected):
            audit.fail('structure', f'{path} has a field that cannot be checked')
        for name, value in expected.items():
            if name not in actual:
                audit.fail('structure', f'{path}.{name}: is missing')
                continue
            # Below a map such as mirror_point or recommended_delay_ms the unit is in the name of the map or the field.
            unit = key if name in SIDES else name
            _compare(audit, value, actual[name], f'{path}.{name}', unit, FIELD_CHECKS.get(name, check))
    elif isinstance(expected, list):
        if not isinstance(actual, (list, tuple)) or len(actual) != len(expected):
            audit.fail(check, f'{path}: must be a list of {len(expected)} entries, as recomputed from the inputs')
            return
        for index, (value, item) in enumerate(zip(expected, actual)):
            _compare(audit, value, item, f'{path}[{index}]', key, check)
    else:
        if type(expected) in (int, float):
            margin = TOLERANCES.get(key.rsplit('_', 1)[-1], 1e-9)
            # Not a difference: a huge integer does not convert to a float.
            same = type(actual) in (int, float) and expected - margin <= actual <= expected + margin
        else:
            same = type(actual) is type(expected) and actual == expected
        if not same:
            audit.fail(check, f'{path}: does not match what the inputs give')


def _reports(audit, plan):
    """[(name, report)] of the plan: the plan itself, or what a wrapper holds."""
    if any(type(plan.get(name, False)) is not bool for name in ('ok', 'safe')):
        audit.fail('structure', 'The plan has an ok or safe that is not true or false')
    if 'report_type' in plan:
        # An outer result may add these; what they claim does not count.
        extra = FLAGS - {'applied', 'live_sound_changed'}
        return [('report', {name: value for name, value in plan.items() if name not in extra})]
    if not set(plan) <= WRAPPER_FIELDS:
        audit.fail('structure', 'The plan has a field that cannot be checked')
    for name, value in (('schema_version', SCHEMA_VERSION), ('safety_rule', SAFETY_RULE)):
        if name in plan:
            _compare(audit, value, plan[name], name, name, FIELD_CHECKS[name])
    found = []
    for name in WRAPPERS:
        if name not in plan:
            continue
        if isinstance(plan[name], dict):
            found.append((name, plan[name]))
        else:
            audit.fail('structure', f'{name}: must be an object')
    if not found:
        audit.fail('structure', 'The plan has no report of analyze_early_reflections or evaluate_stereo_symmetry')
    return found


def _audit_report(audit, name, report, outer):
    """Recompute one report. ``outer`` are the checked inputs next to it, or None."""
    for flag, check in (('applied', 'applied_flag'), ('live_sound_changed', 'live_sound_flag')):
        if report.get(flag) is not False:
            audit.fail(check, f'{name}: is not marked {flag}: false')
    kind = report.get('report_type')
    if kind not in (EARLY_REFLECTIONS, STEREO_SYMMETRY) or name in (EARLY_REFLECTIONS, STEREO_SYMMETRY) and kind != name:
        audit.fail('structure', f'{name}.report_type: is missing or wrong')
        return False
    early = kind == EARLY_REFLECTIONS
    if outer is not None:
        outer = {field: value for field, value in outer.items() if early or field != 'workbench_height_m'}
        report = {'inputs': outer, **report}
    try:
        setup = _Setup(report.get('inputs'), workbench=early)
        expected = (_early_reflections if early else _symmetry)(setup)
    except ImagingAdvisorError as error:
        audit.fail('inputs', f'{name}.inputs: {error.message}')
        return False
    if outer is not None and outer != setup.inputs:
        audit.fail('inputs', f'{name}.inputs: differ from the inputs of the plan')
    _compare(audit, expected, report, name)
    audit.warnings += [text for text in expected['warnings'] if text not in audit.warnings]
    return True


def _audit_plan(audit, plan):
    if not isinstance(plan, dict):
        audit.fail('structure', 'The plan must be an object')
        audit.fail('applied_flag', 'The plan is not marked applied: false')
        audit.fail('live_sound_flag', 'The plan is not marked live_sound_changed: false')
        return
    _scan(audit, plan)
    if 'structure' in audit.failed:  # not scanned to the end, or nothing that could be compared
        return
    reports, outer = _reports(audit, plan), None
    if 'report_type' not in plan and 'inputs' in plan:
        try:
            outer = _Setup(plan['inputs'], workbench=True).inputs
        except ImagingAdvisorError as error:
            audit.fail('inputs', f'inputs: {error.message}')
            return
    done = [_audit_report(audit, name, report, outer) for name, report in reports]
    audit.recomputed = bool(done) and all(done)


def audit_imaging_plan(payload):
    """Check a report of the two functions above by computing it again from its inputs.

    ``payload`` is the report, or an object that holds it as ``report``, ``analysis``, ``evaluation``,
    ``early_reflections`` or ``stereo_symmetry``, optionally with the ``inputs`` next to it. Never raises for a bad plan:
    whatever is missing, malformed or cannot be confirmed is a violation. ``checks`` maps each name in CHECKS to ``ok``
    and ``message``.
    """
    audit = _Audit()
    try:
        _audit_plan(audit, payload)
    except Exception:  # fail closed, whatever strange object the plan holds
        audit.recomputed = False
        audit.fail('structure', 'The plan could not be checked')
    return audit.result()
