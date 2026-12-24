"""Where to put two speakers and the listening seat in a rectangular room (stdlib only).

``evaluate_placement`` judges one placement, ``optimize_placement`` searches a small fixed grid of symmetric ones, and
``audit_placement_plan`` checks a finished plan, also a hand-made one, and refuses whatever it cannot confirm.

Coordinates, in metres, seen from the seat, facing the speakers:

* ``x_m`` runs along the width, from the left wall;
* ``y_m`` runs along the length, from the front wall, which is the wall behind the speakers;
* ``z_m`` is the height above the floor.

A speaker position is its acoustic centre on the front baffle, the listener position is that of the ears. The left
speaker has the smaller ``x_m`` and the listener the larger ``y_m``. Angles are seen from above.

The results are estimates for an empty rectangular room, and the scores are rules of thumb for comparing placements, not
measurements. Advice only: nothing here plays sound, opens a file or a device or applies a setting, and every result has
``applied: False``. A null is never boosted; it is fixed by moving something.
"""
import math
import re

from .room_acoustics import MAX_SUBS, RT60_S, SPEED_OF_SOUND_MPS

SCHEMA_VERSION = 1
AXES = ('x_m', 'y_m', 'z_m')
ROOM_FIELDS = ('length_m', 'width_m', 'height_m')
FLOOR_PLAN_M, HEIGHT_M = (1.5, 30.0), (1.8, 12.0)
SPEAKER_OPTIONS = {'toe_in_deg': (0.0, 60.0), 'speaker_depth_m': (0.05, 1.5)}

MIN_BOUNDARY_M = 0.05                       # nearer to a surface the quarter-wave estimate means nothing
MIN_SEPARATION_M = MIN_SEAT_DISTANCE_M = 0.3  # must be exceeded
SPEAKER_CLEARANCE_M, SEAT_CLEARANCE_M = 0.1, 0.2  # what the audit asks for, to every surface

IDEAL_ANGLE_DEG, ANGLE_DEG, PREFERRED_ANGLE_DEG = 60.0, (45.0, 75.0), (45.0, 75.0)
ASYMMETRY_MS = 0.1                          # a larger arrival difference shifts the centre image
SIDE_DIFFERENCE_M = 0.15
TOE_IN_TOLERANCE_DEG = 10.0
NARROW_SEPARATION_M = 1.0
STACKED, STAGGERED = 1.15, 1.30             # ratio of two boundary distances: nulls coincide up to, well apart from
CENTRE_NULL = (0.47, 0.53)                  # share of the length or width
WALL_BUILDUP_M = 0.5
BEST_SEAT, NEAR_BEST_SEAT = 0.38, 0.04      # shares of the length
CRITICAL_DISTANCE = 0.057
LOW_DRR_DB = -12.0
SUB_PASSBAND_HZ = 120.0
RATINGS = ((80.0, 'good'), (60.0, 'fair'), (0.0, 'poor'))

DEFAULT_EAR_HEIGHT_M = DEFAULT_SPEAKER_HEIGHT_M = 1.1
DEFAULT_WALL_CLEARANCE_M, DEFAULT_MAX_FRONT_WALL_M = 0.4, 1.5
WALL_CLEARANCE_M, FRONT_WALL_M, MOUNT_HEIGHT_M = (0.2, 3.0), (0.2, 10.0), (0.2, 11.8)
MAX_CANDIDATES, DEFAULT_MAX_CANDIDATES = (1, 1000), 500
TOP_N, DEFAULT_TOP_N = (1, 20), 5
MIN_HALF_SEPARATION_M = 0.3
ANGLE_STEPS_DEG = (0, -4, 4, -8, 8, -12, 12)
GRID = (12, 12, len(ANGLE_STEPS_DEG))       # front wall, side wall, angle; reduced to fit max_candidates

MAX_PLAN_VALUES, MAX_PLAN_DEPTH, MAX_PLAN_CANDIDATES = 50_000, 40, 100
MAX_MAGNITUDE = 1e9

SAFETY_RULE = ('Advice only: nothing was applied, played or recorded. Never boost a null: move the speaker, the '
               'subwoofer or the seat.')
BOUNDARY_NAMES = {'front_wall': 'front wall', 'side_wall': 'side wall', 'floor': 'floor', 'ceiling': 'ceiling'}
BOUNDARIES = tuple(BOUNDARY_NAMES)
PAIRS = tuple((first, second) for index, first in enumerate(BOUNDARIES) for second in BOUNDARIES[index + 1:])


class PlacementAdvisorError(ValueError):
    """A refusal with a stable ``code``: invalid_argument, or infeasible if no placement fits the constraints."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PlacementAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=' m'):
    """A float within the limits. A bool, NaN, an infinity or anything that is not a number is refused."""
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:  # NaN fails every comparison
        raise PlacementAdvisorError(f'{field}: must be a finite number from {low:g} to {high:g}{unit}')
    return float(value)


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise PlacementAdvisorError(f'{field}: must be an integer from {limits[0]} to {limits[1]}')
    return value


def _object(value, field, required, optional=()):
    """An object with these fields only. The refusal does not repeat an unknown name."""
    if not isinstance(value, dict):
        raise PlacementAdvisorError(f'{field}: must be an object with {", ".join(required)}')
    missing = [name for name in required if name not in value]
    if missing:
        raise PlacementAdvisorError(f'{field}: needs {", ".join(missing)}')
    if not set(value) <= {*required, *optional}:
        raise PlacementAdvisorError(f'{field}: accepts only {", ".join((*required, *optional))}')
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


def _subwoofers(speakers, room):
    if speakers.get('subwoofer') is not None and speakers.get('subwoofers') is not None:
        raise PlacementAdvisorError('speakers: give at most one of subwoofer and subwoofers')
    if speakers.get('subwoofer') is not None:
        return [_point(speakers['subwoofer'], 'speakers.subwoofer', room)]
    subs = speakers.get('subwoofers')
    if subs is None:
        return []
    if not isinstance(subs, (list, tuple)) or len(subs) > MAX_SUBS:
        raise PlacementAdvisorError(f'speakers.subwoofers: must be a list of at most {MAX_SUBS} positions')
    return [_point(sub, f'speakers.subwoofers[{index}]', room) for index, sub in enumerate(subs)]


def _too_close(sources):
    """The pairs of names of sources that are in the same place, or nearer than two cabinets can be."""
    names = list(sources)
    return [(first, second) for index, first in enumerate(names) for second in names[index + 1:]
            if math.dist(sources[first], sources[second]) <= MIN_SEPARATION_M]


def _optional(value, field, limits, unit):
    return None if value is None else _number(value, field, limits, unit)


# ---- geometry and scores -------------------------------------------------------------------------
def _tidy(value, digits=3):
    return round(value, digits) + 0.0  # no -0.0


def _clamp(value):
    return min(100.0, max(0.0, value))


def _boundaries(point, room):
    """Distances to the front wall, the nearest side wall, the floor and the ceiling, in the order of BOUNDARIES."""
    x, y, z = point
    return y, min(x, room[1] - x), z, room[2] - z


def _ratio(first, second):
    return first / second if first > second else second / first


def _stagger_score(distances):
    """100 if no two boundary distances are alike; two equal ones cost 50 points."""
    front, side, floor, ceiling = distances
    overlap = 0.0
    for first, second in ((front, side), (front, floor), (front, ceiling), (side, floor), (side, ceiling),
                          (floor, ceiling)):
        ratio = _ratio(first, second)
        if ratio < STAGGERED:
            overlap += (STAGGERED - ratio) / (STAGGERED - 1)
    return max(0.0, 100 - 50 * overlap)


def _critical_distance(room, rt60_s):
    return CRITICAL_DISTANCE * math.sqrt(math.prod(room) / rt60_s)


def _analyze(room, left, right, seat, preferred_deg, rt60_s):
    """The numbers behind an evaluation. The search ranks with them too, so both always give the same score."""
    length, width, _ = room
    left_m, right_m = math.dist(left, seat), math.dist(right, seat)
    angle = math.degrees(math.atan2(seat[0] - left[0], seat[1] - left[1])
                         + math.atan2(right[0] - seat[0], seat[1] - right[1]))
    separation = math.dist(left, right)
    difference_ms = abs(left_m - right_m) / SPEED_OF_SOUND_MPS * 1000
    left_walls, right_walls = _boundaries(left, room), _boundaries(right, room)
    # Of its own wall each: that is what makes the reflections of both channels alike.
    side_difference = abs(left[0] - (width - right[0]))
    triangle = _clamp(100 - 2 * abs(angle - preferred_deg) - 60 * min(1.0, difference_ms / 0.5)
                      - 20 * min(1.0, side_difference / 0.5) - 20 * max(0.0, (1.5 - separation) / 1.5))
    stagger = (_stagger_score(left_walls), _stagger_score(right_walls))

    along, across = seat[1] / length, seat[0] / width
    off_best = min(abs(along - BEST_SEAT), abs(along - (1 - BEST_SEAT)))
    rear, side = length - seat[1], min(seat[0], width - seat[0])
    length_null, width_null = (CENTRE_NULL[0] <= share <= CENTRE_NULL[1] for share in (along, across))
    modal = 100 - 25 * min(1.0, off_best / 0.12) - 45 * length_null - 5 * width_null
    for distance in (rear, side):
        if distance < WALL_BUILDUP_M:
            modal -= 40 - 25 * distance / WALL_BUILDUP_M
    modal = _clamp(modal)

    score = 0.4 * triangle + 0.3 * sum(stagger) / 2 + 0.3 * modal
    drr = reverberation = None
    if rt60_s is not None:
        drr = 20 * math.log10(_critical_distance(room, rt60_s) / max(left_m, right_m))
        reverberation = _clamp(100 + 5 * (drr + 6))
        score = 0.9 * score + 0.1 * reverberation
    return {'left_m': left_m, 'right_m': right_m, 'angle': angle, 'separation': separation,
            'difference_ms': difference_ms, 'side_difference': side_difference, 'walls': (left_walls, right_walls),
            'stagger': stagger, 'along': along, 'across': across, 'off_best': off_best, 'rear': rear, 'side': side,
            'length_null': length_null, 'width_null': width_null, 'drr': drr, 'triangle': triangle, 'modal': modal,
            'reverberation': reverberation, 'score': score}


# ---- report --------------------------------------------------------------------------------------
class _Advice:
    """Warnings and recommendations, each text once."""

    def __init__(self):
        self.warnings, self.recommendations = [], []

    def warn(self, warning, recommendation=None):
        for texts, text in ((self.warnings, warning), (self.recommendations, recommendation)):
            if text and text not in texts:
                texts.append(text)


def _sbir(distances):
    """Quarter-wave cancellations of one source, and the pairs that fall together."""
    by_name = dict(zip(BOUNDARIES, distances))
    nulls = {name: SPEED_OF_SOUND_MPS / (4 * distance) for name, distance in by_name.items()}
    stacked = [{'boundaries': [first, second],
                'distances_m': [_tidy(by_name[first]), _tidy(by_name[second])],
                'frequencies_hz': [_tidy(nulls[first], 1), _tidy(nulls[second], 1)],
                'difference_pct': _tidy(100 * (_ratio(by_name[first], by_name[second]) - 1), 1)}
               for first, second in PAIRS if _ratio(by_name[first], by_name[second]) <= STACKED + 1e-9]
    return {'distances_m': {name: _tidy(value) for name, value in by_name.items()},
            'null_frequencies_hz': {name: _tidy(value, 1) for name, value in nulls.items()},
            'stacked_nulls': stacked, 'stagger_score': _tidy(_stagger_score(distances), 1)}


def _move(point, pair, room, seat):
    """What to move to pull the two nulls apart: the nearest position, in 5 cm steps, where it works.

    Only the distances that change count: another pair that is stacked too gets advice of its own."""
    walls = _boundaries(point, room)
    if 'front_wall' in pair:
        what, now, changed = 'from the front wall', walls[0], (0,)
        limit, moved = min(3.0, seat[1] - 0.5), lambda d: (d, *walls[1:])
    elif 'side_wall' in pair:
        what, now, changed = 'from the side wall', walls[1], (1,)
        limit, moved = room[1] / 2 - MIN_HALF_SEPARATION_M, lambda d: (walls[0], d, *walls[2:])
    else:
        what, now, changed = 'above the floor', walls[2], (2, 3)
        limit, moved = room[2] - 0.3, lambda d: (*walls[:2], d, room[2] - d)
    options = [step / 20 for step in range(6, math.floor(limit * 20 + 1e-9) + 1)]
    options = [d for d in options
               if all(_ratio(moved(d)[a], moved(d)[b]) > STACKED + 0.05 for a in changed for b in range(4) if a != b)]
    if not options:
        return None
    return f'to about {min(options, key=lambda d: (abs(d - now), d)):.2f} m {what} (now {now:.2f} m)'


def _sbir_advice(advice, room, points, reports, seat):
    sides = {}
    for name, report in zip(('left', 'right'), reports):
        for item in report['stacked_nulls']:
            sides.setdefault(tuple(item['boundaries']), []).append((name, item))
    for pair, found in sides.items():
        both = len(found) == 2
        who = 'both speakers' if both else f'the {found[0][0]} speaker'
        first, second = (BOUNDARY_NAMES[name] for name in pair)
        low, high = sorted(found[0][1]['frequencies_hz'])
        move = _move(points[found[0][0]], pair, room, seat)
        advice.warn(f'{who[0].upper()}{who[1:]}: {first} and {second} are almost equally far, so their nulls at '
                    f'{low:.0f} and {high:.0f} Hz reinforce into one deep dip',
                    f'Stagger the {first} and {second} distances: move {who} {move}' if move else
                    f'Moving alone cannot stagger the {first} and {second} distances of {who} here: put thick absorption '
                    f'on the {first if first != "floor" else second} next to it')


def _centred_seat_x(left, right, seat):
    """The x at which the seat is equally far from both speakers."""
    offset = sum(b * b - a * a for a, b in zip(left, right)) - 2 * sum(
        seat[axis] * (right[axis] - left[axis]) for axis in (1, 2))
    return offset / (2 * (right[0] - left[0]))


def _stereo_advice(advice, room, left, right, seat, numbers, toe_in):
    angle, depth = numbers['angle'], seat[1] - (left[1] + right[1]) / 2
    if not ANGLE_DEG[0] <= angle <= ANGLE_DEG[1]:
        ideal = 2 * math.tan(math.radians(IDEAL_ANGLE_DEG / 2))
        spread, seat_y = depth * ideal, seat[1] - depth + (right[0] - left[0]) / ideal
        options = []
        if spread / 2 <= room[1] / 2 - DEFAULT_WALL_CLEARANCE_M and spread > 2 * MIN_HALF_SEPARATION_M:
            options.append(f'set the speakers about {spread:.2f} m apart')
        if seat_y <= room[0] - WALL_BUILDUP_M:
            options.append(f'move the seat to about {seat_y:.2f} m from the front wall')
        advice.warn(f'The stereo angle of {angle:.0f} degrees is {"narrow" if angle < ANGLE_DEG[0] else "wide"} '
                    f'(about {IDEAL_ANGLE_DEG:.0f} is ideal)',
                    f'For a stereo angle of 60 degrees, {" or ".join(options)}' if options else None)
    if numbers['separation'] < NARROW_SEPARATION_M:
        advice.warn(f'The speakers are only {numbers["separation"]:.2f} m apart: a small sound stage for near-field '
                    'listening')
    if numbers['difference_ms'] > ASYMMETRY_MS:
        x = _centred_seat_x(left, right, seat)
        advice.warn(f'The speakers are not equally far from the seat: {abs(numbers["left_m"] - numbers["right_m"]):.2f} m, '
                    f'{numbers["difference_ms"]:.2f} ms apart, which pulls the centre image to the nearer one',
                    f'Restore left/right symmetry: move the seat to {x:.2f} m from the left wall (now {seat[0]:.2f} m)'
                    if SEAT_CLEARANCE_M <= x <= room[1] - SEAT_CLEARANCE_M else
                    'Restore left/right symmetry: place both speakers equally far from the seat')
    if numbers['side_difference'] > SIDE_DIFFERENCE_M:
        advice.warn(f'The side wall distances of the speakers differ by {numbers["side_difference"]:.2f} m, so the first '
                    'reflections and the bass of the two channels differ',
                    'Restore left/right symmetry: put both speakers equally far from their side walls, '
                    f'{(left[0] + room[1] - right[0]) / 2:.2f} m each')
    wanted = max(numbers['toe_in'])
    if toe_in is not None and abs(toe_in - wanted) > TOE_IN_TOLERANCE_DEG:
        advice.warn(f'The toe-in of {toe_in:.0f} degrees does not aim the speakers at the seat',
                    f'Start with about {wanted:.0f} degrees of toe-in and fine-tune by ear')


def _modal_advice(advice, room, left, right, seat, numbers):
    length = room[0]
    speakers_y = max(left[1], right[1])
    targets = [share * length for share in (BEST_SEAT, 1 - BEST_SEAT)
               if share * length >= speakers_y + 0.5 and (1 - share) * length >= WALL_BUILDUP_M]
    target = min(targets, key=lambda y: (abs(y - seat[1]), y), default=None)
    move = f'Move the seat to about {target:.2f} m from the front wall (now {seat[1]:.2f} m)' if target else None
    if numbers['length_null']:
        advice.warn(f'The seat is at {100 * numbers["along"]:.0f}% of the room length, in the null of the first length mode',
                    move and f'{move}, off the 50% centre null')
    if numbers['rear'] < WALL_BUILDUP_M:
        advice.warn(f'The seat is {numbers["rear"]:.2f} m from the rear wall: bass builds up and reflections arrive early',
                    move or f'Move the seat at least {WALL_BUILDUP_M:.1f} m away from the rear wall')
    if numbers['side'] < WALL_BUILDUP_M:
        advice.warn(f'The seat is {numbers["side"]:.2f} m from a side wall: bass builds up on that side',
                    f'Move the seat at least {WALL_BUILDUP_M:.1f} m away from the side wall, best to the middle of the width')
    if move and numbers['off_best'] > NEAR_BEST_SEAT and not advice.recommendations:
        advice.warn(None, f'{move}, near the 38% rule, and the speakers with it to keep the stereo angle')


def _seat_modes(room, seat):
    """How strongly the first two axial modes of each dimension are heard at the seat: 1 at a wall, 0 in a null."""
    modes = []
    for axis, size, position in zip(('length', 'width', 'height'), room, (seat[1], seat[0], seat[2])):
        for order in (1, 2):
            modes.append({'axis': axis, 'order': order, 'frequency_hz': _tidy(order * SPEED_OF_SOUND_MPS / (2 * size), 1),
                          'relative_pressure': _tidy(abs(math.cos(order * math.pi * position / size)))})
    return modes


def _coordinates(point):
    return dict(zip(AXES, point))


def _subwoofer_report(advice, subs, room, seat):
    reports = []
    for number, sub in enumerate(subs, 1):
        report = _sbir(_boundaries(sub, room))
        in_band = {name: hz for name, hz in report['null_frequencies_hz'].items() if hz < SUB_PASSBAND_HZ}
        for name in ('front_wall', 'side_wall'):  # every subwoofer on the floor has the null of the ceiling
            if name in in_band:
                advice.warn(f'Subwoofer {number}: the null of the {BOUNDARY_NAMES[name]} at {in_band[name]:.0f} Hz is '
                            'within its range',
                            f'Move subwoofer {number} closer than {SPEED_OF_SOUND_MPS / (4 * SUB_PASSBAND_HZ):.2f} m to the '
                            f'{BOUNDARY_NAMES[name]}, so that this null lies above {SUB_PASSBAND_HZ:.0f} Hz')
        reports.append({'position': _coordinates(sub), 'listener_distance_m': _tidy(math.dist(sub, seat)), **report,
                        'nulls_in_passband': list(in_band)})
    return reports


def _report(room, left, right, seat, *, preferred_deg, rt60_s, subs=(), toe_in=None, depth=None, given=None):
    numbers = _analyze(room, left, right, seat, preferred_deg, rt60_s)
    numbers['toe_in'] = tuple(math.degrees(math.atan2(abs(seat[0] - point[0]), seat[1] - point[1]))
                              for point in (left, right))
    advice = _Advice()
    sbir = [_sbir(walls) for walls in numbers['walls']]
    _stereo_advice(advice, room, left, right, seat, numbers, toe_in)
    _modal_advice(advice, room, left, right, seat, numbers)
    _sbir_advice(advice, room, {'left': left, 'right': right}, sbir, seat)
    if depth is not None and min(left[1], right[1]) < depth:
        advice.warn(f'A cabinet {depth:.2f} m deep does not fit behind a baffle {min(left[1], right[1]):.2f} m from the '
                    'front wall', f'Put the front baffles more than {depth:.2f} m from the front wall')
    subwoofers = _subwoofer_report(advice, subs, room, seat)
    reverberation = None
    if rt60_s is not None:
        critical = _critical_distance(room, rt60_s)
        reverberation = {'rt60_s': rt60_s, 'critical_distance_m': _tidy(critical),
                         'direct_to_reverberant_db': _tidy(numbers['drr'], 1),
                         'within_critical_distance': max(numbers['left_m'], numbers['right_m']) <= critical,
                         'note': 'Estimate for a source that radiates equally in all directions; real speakers do better.'}
        if numbers['drr'] < LOW_DRR_DB:
            advice.warn(f'The reverberant sound is about {-numbers["drr"]:.0f} dB above the direct sound at the seat',
                        'Sit closer to the speakers or add absorption at the first reflection points')
    notes = []
    if numbers['width_null']:
        notes.append('The seat is in the middle of the width, in the null of the odd width modes. That is the price of a '
                     'symmetric stereo setup: keep it, and even out the bass with subwoofer placement.')
    score = _tidy(numbers['score'], 1)
    components = {'stereo_triangle': _tidy(numbers['triangle'], 1), 'sbir_stagger': _tidy(sum(numbers['stagger']) / 2, 1),
                  'modal': _tidy(numbers['modal'], 1)}
    if rt60_s is not None:
        components['reverberation'] = _tidy(numbers['reverberation'], 1)
    left_toe, right_toe = numbers['toe_in']
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False,
        'room': dict(zip(ROOM_FIELDS, room)),
        'speakers': given or {'left': _coordinates(left), 'right': _coordinates(right)},
        'listener': _coordinates(seat),
        'score': score, 'rating': next(name for limit, name in RATINGS if score >= limit), 'score_components': components,
        'stereo': {
            'separation_m': _tidy(numbers['separation']), 'left_distance_m': _tidy(numbers['left_m']),
            'right_distance_m': _tidy(numbers['right_m']),
            'path_difference_m': _tidy(abs(numbers['left_m'] - numbers['right_m'])),
            'path_difference_ms': _tidy(numbers['difference_ms']), 'angle_deg': _tidy(numbers['angle'], 1),
            'preferred_angle_deg': preferred_deg,
            'angle_ok': ANGLE_DEG[0] <= numbers['angle'] <= ANGLE_DEG[1],
            'side_wall_difference_m': _tidy(numbers['side_difference']),
            'recommended_toe_in_deg': {'left': _tidy(left_toe, 1), 'right': _tidy(right_toe, 1)}},
        'sbir': {'left': sbir[0], 'right': sbir[1], 'stagger_score': components['sbir_stagger'],
                 **({'subwoofers': subwoofers} if subwoofers else {})},
        'modal': {
            'score': components['modal'], 'length_fraction': _tidy(numbers['along']),
            'width_fraction': _tidy(numbers['across']), 'length_centre_null': numbers['length_null'],
            'width_centre_null': numbers['width_null'], 'rear_wall_distance_m': _tidy(numbers['rear']),
            'side_wall_distance_m': _tidy(numbers['side']), 'rear_wall_buildup': numbers['rear'] < WALL_BUILDUP_M,
            'side_wall_buildup': numbers['side'] < WALL_BUILDUP_M,
            'distance_from_38_percent_m': _tidy(numbers['off_best'] * room[0]),
            'near_38_percent': numbers['off_best'] <= NEAR_BEST_SEAT, 'axial_modes': _seat_modes(room, seat)},
        'reverberation': reverberation, 'warnings': advice.warnings, 'recommendations': advice.recommendations,
        'notes': notes, 'safety_rule': SAFETY_RULE}


def evaluate_placement(room, speakers, listener, *, rt60_s=None, preferred_angle_deg=IDEAL_ANGLE_DEG):
    """Judge one placement: stereo triangle, boundary interference, room modes at the seat, score and what to move.

    ``speakers`` has ``left`` and ``right``, and optionally ``toe_in_deg``, ``speaker_depth_m`` and either ``subwoofer`` or
    a list ``subwoofers``. A poor placement is a result with warnings; only an impossible one is refused.
    """
    size = _room(room)
    _object(speakers, 'speakers', ('left', 'right'), (*SPEAKER_OPTIONS, 'subwoofer', 'subwoofers'))
    left, right = (_point(speakers[side], f'speakers.{side}', size) for side in ('left', 'right'))
    seat = _point(listener, 'listener', size)
    subs = _subwoofers(speakers, size)
    toe_in, depth = (_optional(speakers.get(name), f'speakers.{name}', limits, ' degrees' if name == 'toe_in_deg' else ' m')
                     for name, limits in SPEAKER_OPTIONS.items())
    preferred = _number(preferred_angle_deg, 'preferred_angle_deg', PREFERRED_ANGLE_DEG, ' degrees')
    rt60 = _optional(rt60_s, 'rt60_s', RT60_S, ' s')
    if left[0] >= right[0]:
        raise PlacementAdvisorError('speakers: left.x_m must be smaller than right.x_m; x_m counts from the left wall')
    if math.dist(left, right) <= MIN_SEPARATION_M:
        raise PlacementAdvisorError(f'speakers: must be more than {MIN_SEPARATION_M:g} m apart')
    if seat[1] <= max(left[1], right[1]):
        raise PlacementAdvisorError('listener.y_m: must be larger than that of both speakers; y_m counts from the front wall')
    if min(math.dist(point, seat) for point in (left, right, *subs)) <= MIN_SEAT_DISTANCE_M:
        raise PlacementAdvisorError(f'listener: must be more than {MIN_SEAT_DISTANCE_M:g} m from every speaker')
    sources = {'speakers.left': left, 'speakers.right': right,
               **{f'speakers.subwoofers[{index}]': sub for index, sub in enumerate(subs)}}
    for first, second in _too_close(sources):
        raise PlacementAdvisorError(f'{second}: must be more than {MIN_SEPARATION_M:g} m from {first}')
    given = {'left': _coordinates(left), 'right': _coordinates(right)}
    given.update({name: value for name, value in (('toe_in_deg', toe_in), ('speaker_depth_m', depth)) if value is not None})
    if subs:
        given['subwoofers'] = [_coordinates(sub) for sub in subs]
    return _report(size, left, right, seat, preferred_deg=preferred, rt60_s=rt60, subs=subs, toe_in=toe_in, depth=depth,
                   given=given)


# ---- search --------------------------------------------------------------------------------------
def _centimetres(low, high, count):
    """At most ``count`` evenly spaced distances in whole centimetres, both ends included. A single one is the middle."""
    low, high = math.ceil(low * 100 - 1e-6), math.floor(high * 100 + 1e-6)
    if low > high:
        return []
    if count == 1:
        return [(low + high) // 2 / 100]
    return [value / 100 for value in sorted({low + (high - low) * index // (count - 1) for index in range(count)})]


def _grid_size(max_candidates):
    counts = list(GRID)
    while math.prod(counts) > max_candidates:
        counts[counts.index(max(counts))] -= 1
    return counts


def _setup_notes(report):
    left, right, seat = report['speakers']['left'], report['speakers']['right'], report['listener']
    stereo = report['stereo']
    side = report['sbir']['left']['distances_m']['side_wall']
    return [
        f'Put both speakers {left["y_m"]:.2f} m from the front wall and {side:.2f} m from their side walls, measured to the '
        f'middle of the front baffle, {stereo["separation_m"]:.2f} m apart.',
        f'Bring their acoustic centre to {left["z_m"]:.2f} m above the floor.',
        f'Put the seat in the middle of the width, {seat["y_m"]:.2f} m from the front wall and '
        f'{report["modal"]["rear_wall_distance_m"]:.2f} m from the rear wall, ears at {seat["z_m"]:.2f} m.',
        f'Toe both speakers in by about {stereo["recommended_toe_in_deg"]["left"]:.0f} degrees, towards the seat, and '
        'fine-tune by ear.',
        f'Check with a tape measure that both speakers are {stereo["left_distance_m"]:.2f} m from the ears, within 3 cm.',
        f'Then measure. Dips near {min(report["sbir"]["left"]["null_frequencies_hz"].values()):.0f} to '
        f'{max(report["sbir"]["left"]["null_frequencies_hz"].values()):.0f} Hz are likely boundary nulls: move, never boost.']


def optimize_placement(room, *, min_wall_clearance_m=DEFAULT_WALL_CLEARANCE_M, max_front_wall_m=DEFAULT_MAX_FRONT_WALL_M,
                       ear_height_m=DEFAULT_EAR_HEIGHT_M, speaker_height_m=DEFAULT_SPEAKER_HEIGHT_M,
                       preferred_angle_deg=IDEAL_ANGLE_DEG, rt60_s=None, max_candidates=DEFAULT_MAX_CANDIDATES,
                       top_n=DEFAULT_TOP_N):
    """The best symmetric placements of a fixed grid, best first. The same input always gives the same result.

    The grid varies the distance to the front wall, that to the side walls and the stereo angle, which sets the seat.
    """
    size = length, width, height = _room(room)
    clearance = _number(min_wall_clearance_m, 'min_wall_clearance_m', WALL_CLEARANCE_M)
    front_limit = _number(max_front_wall_m, 'max_front_wall_m', FRONT_WALL_M)
    heights = (MOUNT_HEIGHT_M[0], height - MOUNT_HEIGHT_M[0])
    ears = _number(ear_height_m, 'ear_height_m', heights)
    speaker_z = _number(speaker_height_m, 'speaker_height_m', heights)
    preferred = _number(preferred_angle_deg, 'preferred_angle_deg', PREFERRED_ANGLE_DEG, ' degrees')
    rt60 = _optional(rt60_s, 'rt60_s', RT60_S, ' s')
    max_candidates, top_n = _count(max_candidates, 'max_candidates', MAX_CANDIDATES), _count(top_n, 'top_n', TOP_N)
    if front_limit < clearance:
        raise PlacementAdvisorError('max_front_wall_m: must not be smaller than min_wall_clearance_m')

    fronts, sides, angles = _grid_size(max_candidates)
    centre = round(width / 2, 6)
    # More than this from the front wall leaves no room for the smallest triangle and the clearance behind the seat.
    depth = MIN_HALF_SEPARATION_M / math.tan(math.radians(preferred / 2))
    front_values = _centimetres(clearance, min(front_limit, length - clearance - depth), fronts)
    side_values = _centimetres(clearance, width / 2 - MIN_HALF_SEPARATION_M, sides)
    slopes = [math.tan(math.radians(preferred + step) / 2) for step in ANGLE_STEPS_DEG[:angles]]
    ranked, tried = [], 0
    for front in front_values:
        for side in side_values:
            left, right = (side, front, speaker_z), (round(width - side, 6), front, speaker_z)
            for slope in slopes:
                tried += 1
                seat = (centre, round(front + (width / 2 - side) / slope, 2), ears)
                if length - seat[1] < clearance - 1e-9:
                    continue
                numbers = _analyze(size, left, right, seat, preferred, rt60)
                # Ties, also those of rounding, go to the better angle, then to the smaller distances.
                ranked.append((-round(numbers['score'], 6), round(abs(numbers['angle'] - preferred), 6), front, side,
                               seat[1], left, right, seat))
    if not ranked:
        raise PlacementAdvisorError('No placement fits this room with these clearances: reduce min_wall_clearance_m or '
                                    'raise max_candidates', 'infeasible')
    ranked.sort()
    candidates = []
    for rank, (*_, left, right, seat) in enumerate(ranked[:top_n], 1):
        report = _report(size, left, right, seat, preferred_deg=preferred, rt60_s=rt60)
        candidates.append({'rank': rank, **report, 'setup_notes': _setup_notes(report)})
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'room': dict(zip(ROOM_FIELDS, size)),
            'constraints': {'min_wall_clearance_m': clearance, 'max_front_wall_m': front_limit, 'ear_height_m': ears,
                            'speaker_height_m': speaker_z, 'preferred_angle_deg': preferred, 'rt60_s': rt60,
                            'max_candidates': max_candidates, 'top_n': top_n},
            'search': {'grid_points': tried, 'feasible': len(ranked), 'returned': len(candidates)},
            'candidates': candidates, 'safety_rule': SAFETY_RULE}


# ---- audit ---------------------------------------------------------------------------------------
CHECKS = ('structure', 'applied_flag', 'finite_numbers', 'room_dimensions', 'coordinates', 'room_bounds', 'clearances',
          'overlap', 'stereo_separation', 'dsp_boosts', 'live_audio_fields')
WRAPPERS = ('evaluation', 'optimization')   # the results of the ops tools
_WORD = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+')
LIVE_PARTS = ('apply', 'write', 'playback')
LIVE_WORDS = frozenset({'play', 'live', 'commit', 'execute', 'mutate', 'unmute', 'start'})
LEVEL_WORDS = frozenset({'volume', 'preamp', 'trim', 'trims'})
# The direct sound can be louder than the reverberant one: a ratio of the room, not a gain.
HARMLESS_FIELDS = frozenset({'do_not_boost', 'volume_m3', 'direct_to_reverberant_db'})
# What the results above and a hand-made plan consist of. A placement under any other name would go unchecked.
SPEAKER_FIELDS = frozenset({'left', 'right', *SPEAKER_OPTIONS, 'subwoofer', 'subwoofers'})
PLACEMENT_FIELDS = frozenset({
    'schema_version', 'applied', 'room', 'speakers', 'listener', 'subwoofer', 'subwoofers', 'score', 'rating',
    'score_components', 'stereo', 'sbir', 'modal', 'reverberation', 'warnings', 'recommendations', 'notes', 'safety_rule',
    'rank', 'setup_notes', 'do_not_boost', 'volume_m3'})
DOCUMENT_FIELDS = PLACEMENT_FIELDS | {'constraints', 'search', 'candidates'}
# Around a result of the ops tools, and what a plan may claim about itself, which does not count.
PLAN_FIELDS = DOCUMENT_FIELDS | {*WRAPPERS, 'ok', 'safe', 'violations', 'playback_started', 'live_sound_changed'}


def _field_kind(key):
    """What a field name means for the audit: applied, live, level or None."""
    if key in HARMLESS_FIELDS:
        return None
    lower, words = key.lower(), {word.lower() for word in _WORD.findall(key)}
    if 'applied' in lower:
        return 'applied'
    if any(part in lower for part in LIVE_PARTS) or words & LIVE_WORDS:
        return 'live'
    return 'level' if 'gain' in lower or 'boost' in lower or lower.endswith(('db', 'dbfs')) \
        or words & LEVEL_WORDS else None


class _Audit:
    def __init__(self):
        self.failed, self.violations, self.warnings = {}, [], []

    def fail(self, check, message):
        self.failed.setdefault(check, message)
        if message not in self.violations:
            self.violations.append(message)

    def result(self):
        """With a damaged structure the checks of the placement prove nothing, so they do not pass either."""
        blocked = [name for name in ('structure', 'room_dimensions', 'coordinates') if name in self.failed]
        checks = []
        for name in CHECKS:
            unproven = blocked and name in ('room_bounds', 'clearances', 'overlap', 'stereo_separation')
            message = self.failed.get(name) or (f'Not confirmed, because {blocked[0]} failed' if unproven else 'Passed')
            checks.append({'name': name, 'ok': message == 'Passed', 'message': message})
        safe = not self.violations
        return {'schema_version': SCHEMA_VERSION, 'ok': safe, 'safe': safe, 'applied': False, 'checks': checks,
                'violations': self.violations, 'warnings': self.warnings}


def _scan(audit, plan):
    """Every field at every level. The messages do not repeat names or values from the plan."""
    stack, seen = [(plan, None, 0)], 0
    while stack:
        value, kind, depth = stack.pop()
        seen += 1
        if seen > MAX_PLAN_VALUES or depth > MAX_PLAN_DEPTH:
            audit.fail('structure', 'The plan is too large or nested too deeply to check')
            return
        if isinstance(value, dict):
            for key, item in value.items():
                found = _field_kind(key) if isinstance(key, str) else None
                if found == 'applied' and item is not False:
                    audit.fail('applied_flag', 'Part of the plan is not marked applied: false')
                elif found == 'live' and item is not False and item is not None:
                    audit.fail('live_audio_fields', 'The plan has a field that asks to play, apply or write something')
                stack.append((item, 'level' if found == 'level' else kind, depth + 1))
        elif isinstance(value, (list, tuple)):
            stack.extend((item, kind, depth + 1) for item in value)
        elif type(value) in (int, float):
            if not -MAX_MAGNITUDE <= value <= MAX_MAGNITUDE:
                audit.fail('finite_numbers', 'The plan has a number that is not finite or far out of range')
            elif kind == 'level' and value > 0:
                audit.fail('dsp_boosts', 'The plan has a gain, boost or volume above 0 dB')
        elif kind == 'level' and value is not None and value is not False:
            audit.fail('dsp_boosts', 'The plan has a gain, boost or volume that is not a number')


def _known(audit, value, allowed, where):
    """Fail the structure for a field nobody checks. The message does not repeat its name."""
    if not set(value) <= allowed:
        audit.fail('structure', f'{where} has a field that cannot be checked')


def _placements(audit, plan):
    """(label, room, placement) of everything in the plan that can be checked."""
    documents = [plan]
    for name in WRAPPERS:
        if name in plan:
            if isinstance(plan[name], dict):
                documents.append(plan[name])
            else:
                audit.fail('structure', f'{name}: must be an object')
    found = []
    for document in documents:
        _known(audit, document, PLAN_FIELDS if document is plan else DOCUMENT_FIELDS, 'The plan')
        if document is not plan and document.get('applied') is not False:
            audit.fail('applied_flag', 'Part of the plan is not marked applied: false')
        if any(name in document for name in ('speakers', 'listener', 'subwoofer', 'subwoofers')):
            found.append(('', document.get('room'), document))
        if 'candidates' not in document:
            continue
        candidates = document['candidates']
        if not isinstance(candidates, (list, tuple)) or not 1 <= len(candidates) <= MAX_PLAN_CANDIDATES:
            audit.fail('structure', f'candidates: must be a list of 1 to {MAX_PLAN_CANDIDATES} placements')
            continue
        for index, candidate in enumerate(candidates):
            label = f'candidates[{index}].'
            if not isinstance(candidate, dict):
                audit.fail('structure', f'{label[:-1]}: must be an object')
                continue
            _known(audit, candidate, PLACEMENT_FIELDS, label[:-1])
            room = candidate.get('room', document.get('room'))
            if 'room' in document and room != document['room']:
                audit.fail('room_dimensions', f'{label}room: differs from the room of the plan')
            found.append((label, room, candidate))
    if not found and 'structure' not in audit.failed:
        audit.fail('structure', 'The plan has no placement: it needs room, speakers and listener, or candidates')
    return found


def _audited_points(audit, label, placement):
    """{name: (x, y, z)} of the speakers, the seat and the subwoofers, or None if one is unusable."""
    speakers = placement.get('speakers')
    if not isinstance(speakers, dict):
        audit.fail('structure', f'{label}speakers: must be an object with left and right')
        return None
    _known(audit, speakers, SPEAKER_FIELDS, f'{label}speakers')
    if sum(owner.get(name) is not None for owner in (speakers, placement) for name in ('subwoofer', 'subwoofers')) > 1:
        audit.fail('structure', f'{label}speakers: give at most one of subwoofer and subwoofers')
        return None
    values = {'speakers.left': speakers.get('left'), 'speakers.right': speakers.get('right'),
              'listener': placement.get('listener')}
    for owner, prefix in ((speakers, 'speakers.'), (placement, '')):
        if owner.get('subwoofer') is not None:
            values[f'{prefix}subwoofer'] = owner['subwoofer']
        subs = owner.get('subwoofers')
        if subs is None:
            continue
        if not isinstance(subs, (list, tuple)) or len(subs) > MAX_SUBS:
            audit.fail('structure', f'{label}{prefix}subwoofers: must be a list of at most {MAX_SUBS} positions')
            return None
        values.update({f'{prefix}subwoofers[{index}]': sub for index, sub in enumerate(subs)})
    points = {}
    for name, value in values.items():
        if not isinstance(value, dict):
            audit.fail('structure', f'{label}{name}: must be an object with {", ".join(AXES)}')
            continue
        _known(audit, value, set(AXES), f'{label}{name}')
        point = tuple(value.get(axis) for axis in AXES)
        if all(type(item) in (int, float) and -MAX_MAGNITUDE <= item <= MAX_MAGNITUDE for item in point):
            points[name] = point
        else:
            audit.fail('coordinates', f'{label}{name}: {", ".join(AXES)} must be finite numbers')
    return points if len(points) == len(values) else None


def _audit_placement(audit, label, room, placement):
    try:
        size = _room({name: room.get(name) for name in ROOM_FIELDS} if isinstance(room, dict) else room)
    except PlacementAdvisorError as error:
        audit.fail('room_dimensions', label + error.message)
        size = None
    if isinstance(room, dict):
        _known(audit, room, {*ROOM_FIELDS, 'volume_m3'}, f'{label}room')
    points = _audited_points(audit, label, placement)
    if size is None or points is None:
        return
    before = len(audit.violations)
    for name, point in points.items():
        gap = min(min(value, limit - value) for value, limit in zip(point, _extent(size)))
        needed = (SEAT_CLEARANCE_M if name == 'listener' else MIN_BOUNDARY_M if 'subwoofer' in name else
                  SPEAKER_CLEARANCE_M)
        if gap <= 0:
            audit.fail('room_bounds', f'{label}{name}: is not inside the room')
            audit.fail('clearances', f'{label}{name}: has no clearance to a wall, the floor or the ceiling')
        elif gap < needed - 1e-9:
            audit.fail('clearances', f'{label}{name}: must be at least {needed:g} m from every wall, the floor and the ceiling')
    left, right, seat = points['speakers.left'], points['speakers.right'], points['listener']
    if math.dist(left, right) <= MIN_SEPARATION_M:
        audit.fail('stereo_separation', f'{label}speakers: must be more than {MIN_SEPARATION_M:g} m apart')
    for name, point in points.items():
        if name != 'listener' and math.dist(point, seat) <= MIN_SEAT_DISTANCE_M:
            audit.fail('overlap', f'{label}{name}: must be more than {MIN_SEAT_DISTANCE_M:g} m from the listener')
    for first, second in _too_close({name: point for name, point in points.items() if name != 'listener'}):
        if (first, second) != ('speakers.left', 'speakers.right'):  # that is the stereo separation
            audit.fail('overlap', f'{label}{second}: must be more than {MIN_SEPARATION_M:g} m from {first}')
    if len(audit.violations) > before:
        return
    # Computed again: what the plan says about its own quality does not count.
    speakers = placement['speakers']
    try:
        report = evaluate_placement(
            dict(zip(ROOM_FIELDS, size)),
            {'left': _coordinates(left), 'right': _coordinates(right),
             **{name: speakers[name] for name in SPEAKER_OPTIONS if name in speakers}}, _coordinates(seat))
    except PlacementAdvisorError as error:
        audit.fail('structure', label + error.message)
        return
    audit.warnings += [label.replace('.', ': ') + text for text in report['warnings']]


def audit_placement_plan(plan):
    """Check a result of the two functions above, or a hand-made plan with room, speakers, listener and applied: false.

    Never raises for a bad plan: whatever is missing, malformed or cannot be confirmed is a violation.
    """
    audit = _Audit()
    if not isinstance(plan, dict):
        audit.fail('structure', 'The plan must be an object')
        audit.fail('applied_flag', 'The plan is not marked applied: false')
        return audit.result()
    if plan.get('applied') is not False:
        audit.fail('applied_flag', 'The plan is not marked applied: false')
    _scan(audit, plan)
    if 'structure' in audit.failed:  # not scanned to the end: comparing its rooms could recurse without limit
        return audit.result()
    for label, room, placement in _placements(audit, plan):
        _audit_placement(audit, label, room, placement)
    return audit.result()
