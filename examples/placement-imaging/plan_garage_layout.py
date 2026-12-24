#!/usr/bin/env python3
"""Plan where two speakers, the seat and a subwoofer go in a garage: stereo angle, boundary nulls, imaging and delay.

Read-only and standard library only: nothing uses the network, plays sound or writes a file. The result is printed.

  python3 examples/placement-imaging/plan_garage_layout.py --preset two-car-sweet-spot
  python3 examples/placement-imaging/plan_garage_layout.py --speaker-spacing-m 2.4 --listening-distance-m 2.1
  python3 examples/placement-imaging/plan_garage_layout.py --length-m 7 --width-m 5.5 --height-m 2.6 --optimize --json

The verdicts come from garage_audio.placement_advisor (stereo triangle, boundary nulls, seat modes, search),
garage_audio.imaging_advisor (reflections, left/right symmetry) and garage_audio.phase_advisor (sub and mains together).
This script itself only turns tape-measure distances into coordinates, refuses what does not fit into the room, compares
the heights and turns the path difference between subwoofer and mains into a delay.

Coordinates, seen from the seat, facing the speakers: x from the left wall, y from the front wall, which is the wall
behind the speakers, z above the floor. A speaker is the acoustic centre on its front baffle.

Across the room: left clearance + speaker spacing + right clearance = room width. So
  * clearances alone, also those of the preset, give the spacing;
  * a spacing alone centres the speakers, a spacing and one clearance give the other clearance;
  * a spacing and both clearances must add up to the width within 1 cm, or they are refused as a conflict.
The seat is in the middle between the speakers unless --seat-offset-m moves it.

Status: FAIL if the layout is impossible (outside the room, nearer than 5 cm to a surface, things in the same place),
WARN if an advisor or the height check warns, otherwise PASS. Comb filtering by reflections is only INFO and does not
change the status: every room with a floor has it. It is always listed, with the spots to treat.

The presets are ILLUSTRATIVE ASSUMPTIONS and not measurements. Replace them with your own values by the options.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid arguments.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import imaging_advisor as imaging  # noqa: E402
from garage_audio import phase_advisor as phase  # noqa: E402
from garage_audio import placement_advisor as placement  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
PASS, WARN, FAIL, INFO = 'PASS', 'WARN', 'FAIL', 'INFO'
DEFAULT_PRESET = 'two-car-sweet-spot'
SPEED_MPS = placement.SPEED_OF_SOUND_MPS
MIN_BOUNDARY_M, MIN_GAP_M = placement.MIN_BOUNDARY_M, placement.MIN_SEPARATION_M

# ILLUSTRATIVE ASSUMPTIONS, not measurements. toe_in_deg None: aimed at the seat.
COMMON = {'seat_offset_m': 0.0, 'toe_in_deg': None, 'crossover_hz': 80.0, 'left_wall_absorption': 0.05,
          'right_wall_absorption': 0.05, 'workbench_height_m': None}
PRESETS = {
    'two-car-sweet-spot': {
        **COMMON,
        'description': 'Two-car garage, one seat in an equilateral triangle, subwoofer in the front left corner.',
        'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7, 'front_wall_clearance_m': 0.7,
        'left_wall_clearance_m': 1.3, 'right_wall_clearance_m': 1.3, 'listening_distance_m': 3.03,
        'speaker_height_m': 1.1, 'ear_height_m': 1.1, 'sub_x_m': 0.5, 'sub_y_m': 0.4, 'sub_z_m': 0.3},
    'workbench-nearfield': {
        **COMMON,
        'description': 'One-car garage, small speakers on the workbench at the front wall, ears on a stool close to them.',
        'length_m': 6.1, 'width_m': 3.6, 'height_m': 2.4, 'front_wall_clearance_m': 0.35,
        'left_wall_clearance_m': 1.2, 'right_wall_clearance_m': 1.2, 'listening_distance_m': 1.04,
        'speaker_height_m': 1.25, 'ear_height_m': 1.25, 'workbench_height_m': 0.9,
        'sub_x_m': 0.5, 'sub_y_m': 0.4, 'sub_z_m': 0.3},
    'wide-party-coverage': {
        **COMMON,
        'description': 'Large two-car garage, speakers far apart at standing height, toed in little to cover the floor.',
        'length_m': 7.3, 'width_m': 6.4, 'height_m': 2.7, 'front_wall_clearance_m': 0.5,
        'left_wall_clearance_m': 0.8, 'right_wall_clearance_m': 0.8, 'listening_distance_m': 3.6,
        'speaker_height_m': 1.6, 'ear_height_m': 1.6, 'toe_in_deg': 15.0,
        'sub_x_m': 0.5, 'sub_y_m': 0.4, 'sub_z_m': 0.3},
    'asymmetric-corner-warn': {
        **COMMON,
        'description': 'Left speaker in a corner, right one kept clear of a steel garage door in the right wall, '
                       'subwoofer next to the seat. Shown because it warns.',
        'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7, 'front_wall_clearance_m': 0.4,
        'left_wall_clearance_m': 0.35, 'right_wall_clearance_m': 2.0, 'listening_distance_m': 3.2,
        'speaker_height_m': 1.1, 'ear_height_m': 1.1, 'right_wall_absorption': 0.1,
        'sub_x_m': 0.4, 'sub_y_m': 3.0, 'sub_z_m': 0.3},
}
PRESET_FIELDS = tuple(name for name in PRESETS[DEFAULT_PRESET] if name != 'description')
SIDE_FIELDS = ('speaker_spacing_m', 'side_wall_clearance_m')    # not in a preset, they give the two clearances
SUB_FIELDS = ('sub_x_m', 'sub_y_m', 'sub_z_m', 'sub_delay_ms', 'crossover_hz')

# Choices of this script.
DISTANCE_M = (0.01, 30.0)                   # a distance that is wrong for this room is a FAIL, not an invalid argument
OFFSET_M = (-15.0, 15.0)
BENCH_M = (0.3, 1.5)
CROSSOVER_HZ = (40.0, 200.0)
SUB_DELAY_MS = (0.0, phase.MAX_ADJUST_MS)   # what the garage_audio alignment accepts
TOPOLOGY = 'LR4'
CONFLICT_M = 0.01
HEIGHT_ANGLE_DEG = 10.0                     # further off the axis of the tweeter the treble drops
SHOWN_REFLECTIONS = 4
OPTIMIZER_RESULTS = 3

ASSUMPTIONS_NOTE = 'The preset values are illustrative assumptions, not measurements. Replace them with your own.'
MODEL_NOTE = ('All figures are estimates for an empty rectangular room. Place, listen and measure, then move things again '
              'before using an equalizer.')
DELAY_NOTE = ('The delay covers the difference in distance only. Filters, a DSP or wireless link in one path and the '
              'subwoofer itself add more: measure before keeping it.')
MIRROR_NOTE = ('The phase advisor models mains that arrive after the subwoofer. The other way round it is given the same '
               'time and the channels are swapped back here: LR4 bands are in phase, so the sum is the same.')


class LayoutInputError(ValueError):
    """Arguments that contradict each other."""


# ---- geometry ------------------------------------------------------------------------------------
def tidy(value, digits=3):
    return round(value, digits) + 0.0       # no -0.0


def side_clearances(width, preset, given):
    """(left, right) distance of the speakers to their side walls; see the module docstring for the rules."""
    left, right = given.get('left_wall_clearance_m'), given.get('right_wall_clearance_m')
    both, spacing = given.get('side_wall_clearance_m'), given.get('speaker_spacing_m')
    if both is not None:
        if left is not None or right is not None:
            raise LayoutInputError('--side-wall-clearance-m sets both sides: do not combine it with '
                                   '--left-wall-clearance-m or --right-wall-clearance-m')
        left = right = both
    if spacing is None:
        return (preset['left_wall_clearance_m'] if left is None else left,
                preset['right_wall_clearance_m'] if right is None else right)
    if left is None and right is None:
        return ((width - spacing) / 2,) * 2
    if left is None:
        return width - spacing - right, right
    if right is None:
        return left, width - spacing - left
    if abs(left + spacing + right - width) > CONFLICT_M + 1e-9:
        raise LayoutInputError(f'--speaker-spacing-m conflicts with the side wall clearances: {left:g} + {spacing:g} + '
                               f'{right:g} m is not the room width of {width:g} m; leave one of them out')
    return left, right


def point(x, y, z, room):
    """Rounded coordinates. What is at the limit of the advisors by the tape measure is not refused for a rounding error."""
    result = {}
    for axis, value, size in (('x_m', x, room['width_m']), ('y_m', y, room['length_m']), ('z_m', z, room['height_m'])):
        value = tidy(value, 6)
        for limit in (MIN_BOUNDARY_M, size - MIN_BOUNDARY_M):
            if abs(value - limit) < 1e-6:
                value = limit
        result[axis] = value
    return result


def distance(first, second):
    return math.dist(first.values(), second.values())


def layout(given, clearances):
    """(room, {name: point}) of the layout; the subwoofer is missing without one."""
    room = {name: given[name] for name in placement.ROOM_FIELDS}
    left_x, right_x = clearances[0], room['width_m'] - clearances[1]
    front = given['front_wall_clearance_m']
    points = {
        'left speaker': point(left_x, front, given['speaker_height_m'], room),
        'right speaker': point(right_x, front, given['speaker_height_m'], room),
        'seat': point((left_x + right_x) / 2 + given['seat_offset_m'], front + given['listening_distance_m'],
                      given['ear_height_m'], room)}
    if given['sub_x_m'] is not None:
        points['subwoofer'] = point(given['sub_x_m'], given['sub_y_m'], given['sub_z_m'], room)
    return room, points


def bounds_problems(room, points):
    surfaces = {'x_m': (room['width_m'], 'left wall', 'right wall'), 'y_m': (room['length_m'], 'front wall', 'rear wall'),
                'z_m': (room['height_m'], 'floor', 'ceiling')}
    problems = []
    for name, position in points.items():
        for axis, (size, low, high) in surfaces.items():
            value = position[axis]
            for gap, surface in ((value, low), (size - value, high)):
                if gap < 0:
                    problems.append(f'The {name} is outside the room, {-gap:.2f} m beyond the {surface}')
                elif value < MIN_BOUNDARY_M if surface == low else value > size - MIN_BOUNDARY_M:
                    problems.append(f'The {name} is {gap:.3f} m from the {surface}; at least {MIN_BOUNDARY_M:g} m are '
                                    'needed')
    return problems


def overlap_problems(points):
    left, right, seat = (points[name] for name in ('left speaker', 'right speaker', 'seat'))
    problems = []
    if left['x_m'] >= right['x_m']:
        problems.append('The side wall clearances leave no space between the speakers: they overlap or are swapped')
    if seat['y_m'] <= left['y_m']:
        problems.append('The seat is not in front of the speakers')
    names = list(points)
    for index, first in enumerate(names):
        for second in names[index + 1:]:
            gap = distance(points[first], points[second])
            if gap <= MIN_GAP_M:
                problems.append(f'The {first} and the {second} are {gap:.2f} m apart; more than {MIN_GAP_M:g} m are needed')
    return problems


# ---- subwoofer and mains -------------------------------------------------------------------------
def summation(main_late_ms, crossover_hz):
    """What the phase advisor says about mains that arrive ``main_late_ms`` after the subwoofer, also a negative time.

    The advisor takes no negative time. Its own texts name the wrong channel when mirrored, so they are left out."""
    mirrored = main_late_ms < 0
    payload = {'pair': 'sub_main', 'crossover_topology': TOPOLOGY, 'crossover_hz': crossover_hz,
               'delay_ms': tidy(abs(main_late_ms), 4)}
    report = phase.evaluate_polarity_and_summation(payload)
    if not report['ok']:
        raise LayoutInputError('; '.join(report['errors']))
    channels = {'a': 'mains', 'b': 'sub', None: None} if mirrored else {'a': 'sub', 'b': 'mains', None: None}
    best = report['recommended']
    return {'later': None if not payload['delay_ms'] else 'sub' if mirrored else 'mains', 'advisor_payload': payload,
            'mirrored': mirrored,
            **{name: report[name] for name in ('verdict', 'sum_at_crossover_db', 'null_depth_db', 'summed_ripple_db')},
            'best_change': {'needed': best['change_needed'], 'delay_channel': channels[best['delay_channel']],
                            'delay_ms': best['delay_adjust_ms'], 'invert_one_channel': best['flip_channel'] is not None}}


def align_sub(points, crossover_hz, set_ms):
    """Which channel to delay, never by a negative time, and how both add up with and without it."""
    sub_m = distance(points['subwoofer'], points['seat'])
    main_m = sum(distance(points[name], points['seat']) for name in ('left speaker', 'right speaker')) / 2
    main_late_ms = (main_m - sub_m) / SPEED_MPS * 1000
    delay = tidy(abs(main_late_ms), 2)      # the nearer one waits for the other one
    channel = None if not delay else 'sub' if main_late_ms > 0 else 'mains'
    delays = {'sub': delay if channel == 'sub' else 0.0, 'mains': delay if channel == 'mains' else 0.0}
    used = delays if set_ms is None else {'sub': set_ms, 'mains': 0.0}
    return {'subwoofer_distance_m': tidy(sub_m), 'main_distance_m': tidy(main_m),
            'path_difference_m': tidy(abs(sub_m - main_m)), 'arrival_difference_ms': tidy(abs(main_late_ms)),
            'delay_channel': channel, 'delay_ms': delay, 'delays_ms': delays, 'given_sub_delay_ms': set_ms,
            'evaluated_delays_ms': used, 'crossover_hz': crossover_hz, 'crossover_topology': TOPOLOGY,
            'without_delay': summation(main_late_ms, crossover_hz),
            'with_delay': summation(main_late_ms + used['mains'] - used['sub'], crossover_hz), 'note': DELAY_NOTE,
            'model_note': MIRROR_NOTE}


# ---- checks --------------------------------------------------------------------------------------
def check(name, ok, message, bad=WARN):
    return {'name': name, 'status': PASS if ok else bad, 'message': message}


def height_check(points):
    angles = {}
    for side in ('left', 'right'):
        speaker, seat = points[f'{side} speaker'], points['seat']
        flat = math.hypot(speaker['x_m'] - seat['x_m'], speaker['y_m'] - seat['y_m'])
        angles[side] = math.degrees(math.atan2(speaker['z_m'] - seat['z_m'], flat))
    angle = max(angles.values(), key=abs)
    offset = speaker['z_m'] - seat['z_m']
    where = 'level with' if abs(offset) < 0.005 else f'{abs(offset):.2f} m {"above" if offset > 0 else "below"}'
    return {'height_difference_m': tidy(offset), 'vertical_angle_deg': tidy(angle, 1), 'limit_deg': HEIGHT_ANGLE_DEG,
            'ok': abs(angle) <= HEIGHT_ANGLE_DEG,
            'message': f'The speakers are {where} the ears, {abs(angle):.0f} degrees off their axis '
                       f'(at most {HEIGHT_ANGLE_DEG:.0f})'}


def advisor_checks(data, toe_in_ok, side_difference):
    """One line per topic. Together they cover everything the advisors warn about."""
    report, early, symmetry = data['placement'], data['early_reflections'], data['stereo_symmetry']
    stereo, modal, sbir = report['stereo'], report['modal'], report['sbir']
    toe, stacked = stereo['recommended_toe_in_deg'], sbir['left']['stacked_nulls'] + sbir['right']['stacked_nulls']
    walls, audit = symmetry['sidewall_delays_ms'], data['placement_audit']
    set_toe = data['inputs']['toe_in_deg']
    side_ok = (side_difference <= placement.SIDE_DIFFERENCE_M and
               abs(symmetry['delta_t_sidewall_diff_ms']) <= imaging.SIDEWALL_DIFF_MS and
               'One side wall reflects much more than the other' not in symmetry['warnings'])
    checks = [
        check('clearances', audit['ok'], '; '.join(audit['violations']) or
              f'Speakers at least {placement.SPEAKER_CLEARANCE_M:g} m and ears at least {placement.SEAT_CLEARANCE_M:g} m '
              'from every surface'),
        check('stereo_angle', stereo['angle_ok'] and symmetry['angle_ok'],
              f'{stereo["angle_deg"]:.0f} degrees (60 is ideal, {imaging.ANGLE_DEG[0]:.0f} to {imaging.ANGLE_DEG[1]:.0f} '
              'is good)'),
        check('speaker_spacing', stereo['separation_m'] >= placement.NARROW_SEPARATION_M,
              f'{stereo["separation_m"]:.2f} m apart (at least {placement.NARROW_SEPARATION_M:.0f} m for a full stage)'),
        check('centre_image', symmetry['phantom_center']['severity'] == 'negligible',
              f'Arrival difference left to right {abs(symmetry["itd_ms"]):.2f} ms, level {abs(symmetry["ild_db"]):.1f} dB: '
              f'{symmetry["phantom_center"]["severity"]} shift'),
        check('side_wall_symmetry', side_ok,
              f'Side wall distances differ by {side_difference:.2f} m; side reflections after {walls["left"]:.2f} ms left '
              f'and {walls["right"]:.2f} ms right'),
        check('toe_in', toe_in_ok, (f'{set_toe:g} degrees set, ' if set_toe is not None else 'Not set, use ')
              + f'{toe["left"]:.0f} left and {toe["right"]:.0f} right aim at the seat'),
        check('boundary_nulls', not stacked,
              'Two surfaces are almost equally far from a speaker, so their nulls add up' if stacked else
              'The nulls of the front wall, side wall, floor and ceiling are staggered'),
        check('seat_position', not (modal['length_centre_null'] or modal['rear_wall_buildup'] or
                                    modal['side_wall_buildup']),
              f'Seat at {100 * modal["length_fraction"]:.0f} % of the length (38 or 62 is best, '
              f'{100 * placement.CENTRE_NULL[0]:.0f} to {100 * placement.CENTRE_NULL[1]:.0f} is a null), '
              f'{modal["rear_wall_distance_m"]:.2f} m from the rear wall'),
        check('speaker_height', data['height']['ok'], data['height']['message']),
    ]
    if set(early['warnings']) - set(comb_warnings(early)):
        checks.append(check('early_reflections', False, 'The reflections need attention, see the warnings'))
    else:
        count = early['summary']['prioritized_count']
        checks.append(check('early_reflections', not count, f'{count} strong reflections within 20 ms, first null of the '
                            f'side walls at {side_null(early, "left")} left and {side_null(early, "right")} right', INFO))
    for sub in sbir.get('subwoofers', ()):
        near = [name for name in ('front_wall', 'side_wall') if name in sub['nulls_in_passband']]
        checks.append(check('subwoofer_position', not near,
                            'Nulls of the front and side wall at '
                            f'{sub["null_frequencies_hz"]["front_wall"]:.0f} and '
                            f'{sub["null_frequencies_hz"]["side_wall"]:.0f} Hz (above {placement.SUB_PASSBAND_HZ:.0f} is '
                            'good)'))
    align = data['sub_alignment']
    if align:
        checks.append(check('sub_alignment', not align['warnings'],
                            f'{align["with_delay"]["verdict"].replace("_", " ")} at {align["crossover_hz"]:g} Hz with '
                            f'{align["evaluated_delays_ms"]["sub"]:.2f} ms on the sub and '
                            f'{align["evaluated_delays_ms"]["mains"]:.2f} ms on the mains, '
                            f'{align["with_delay"]["null_depth_db"]:.1f} dB lost'))
    return checks


def comb_warnings(early):
    """The warning that every room with a floor gets; it does not change the status."""
    return [text for text in early['warnings'] if 'comb filtering' in text]


def side_null(early, side):
    """First comb filter null of the reflection from the speaker's own side wall, as text."""
    null = next(item['f_null_1_hz'] for item in early['reflections']
                if item['speaker'] == side and item['surface'] == f'{side}_wall')
    return 'above hearing' if null is None else f'{null:.0f} Hz'


def alignment_warnings(align):
    warnings = []
    state = align['with_delay']
    if state['verdict'] != 'aligned':
        fix = f'delay the {align["delay_channel"]} by {align["delay_ms"]:.2f} ms' if align['delay_channel'] else \
            'use no delay'
        warnings.append(f'Subwoofer and mains lose {state["null_depth_db"]:.1f} dB at {align["crossover_hz"]:g} Hz with '
                        f'{align["evaluated_delays_ms"]["sub"]:g} ms on the subwoofer; {fix} instead')
    if align['delay_ms'] > phase.MAX_ADJUST_MS:
        warnings.append(f'The delay of {align["delay_ms"]:.1f} ms is above the {phase.MAX_ADJUST_MS:g} ms that can be set: '
                        'move the subwoofer')
    return warnings


# ---- plan ----------------------------------------------------------------------------------------
def optimize(room, given):
    """The best symmetric placements of the advisor, or why there are none."""
    try:
        return {'ok': True, **placement.optimize_placement(
            room, ear_height_m=given['ear_height_m'], speaker_height_m=given['speaker_height_m'],
            top_n=OPTIMIZER_RESULTS)}
    except placement.PlacementAdvisorError as error:
        return {'ok': False, 'error': placement.error_payload(error)}


def run_advisors(data, room, points):
    given = data['inputs']
    left, right, seat = (points[name] for name in ('left speaker', 'right speaker', 'seat'))
    speakers = {'left': left, 'right': right}
    extras = {'toe_in_deg': given['toe_in_deg'], 'subwoofer': points.get('subwoofer')}
    data['placement'] = placement.evaluate_placement(room, {**speakers, **extras}, seat)
    payload = {'room': room, 'speakers': speakers, 'listener': seat,
               'absorption': {f'{side}_wall': given[f'{side}_wall_absorption'] for side in imaging.SIDES}}
    data['stereo_symmetry'] = imaging.evaluate_stereo_symmetry(payload)
    if given['workbench_height_m'] is not None:
        payload['workbench_height_m'] = given['workbench_height_m']
    data['early_reflections'] = imaging.analyze_early_reflections(payload)
    data['placement_audit'] = placement.audit_placement_plan(data['placement'])
    data['height'] = height_check(points)
    if 'subwoofer' in points:
        data['sub_alignment'] = align_sub(points, given['crossover_hz'], given['sub_delay_ms'])
        data['sub_alignment']['warnings'] = alignment_warnings(data['sub_alignment'])

    wanted = max(math.degrees(math.atan2(abs(seat['x_m'] - item['x_m']), seat['y_m'] - item['y_m']))
                 for item in (left, right))
    toe_in_ok = given['toe_in_deg'] is None or abs(given['toe_in_deg'] - wanted) <= placement.TOE_IN_TOLERANCE_DEG
    difference = abs(left['x_m'] - (room['width_m'] - right['x_m']))
    data['checks'] += advisor_checks(data, toe_in_ok, difference)

    comb = comb_warnings(data['early_reflections'])
    data['warnings'] = list(dict.fromkeys([
        *data['placement']['warnings'], *data['stereo_symmetry']['warnings'],
        *(text for text in data['early_reflections']['warnings'] if text not in comb),
        *data['placement_audit']['violations'],
        *([] if data['height']['ok'] else [data['height']['message']]),
        *(data['sub_alignment']['warnings'] if data['sub_alignment'] else [])]))
    data['information'] = comb
    data['recommendations'] = list(dict.fromkeys([
        *data['placement']['recommendations'], *data['stereo_symmetry']['recommendations'],
        *([] if data['height']['ok'] else ['Bring the tweeters to ear height, or tilt the speakers towards the ears'])]))


def plan_layout(preset=DEFAULT_PRESET, overrides=None, *, use_sub=True, search=False):
    """The whole plan as plain JSON data. ``overrides`` replaces values of the preset, which is not changed."""
    overrides = dict(overrides or {})
    if not use_sub and any(name in overrides for name in SUB_FIELDS):
        raise LayoutInputError('--no-sub cannot be combined with the subwoofer and crossover options')
    base = PRESETS[preset]
    given = {name: overrides.get(name, base[name]) for name in PRESET_FIELDS}
    given['sub_delay_ms'] = overrides.get('sub_delay_ms')
    if not use_sub:
        given.update(dict.fromkeys(SUB_FIELDS))
    clearances = side_clearances(given['width_m'], base, overrides)
    given['left_wall_clearance_m'], given['right_wall_clearance_m'] = (tidy(value, 6) for value in clearances)
    given['speaker_spacing_m'] = tidy(given['width_m'] - sum(clearances), 6)
    room, points = layout(given, clearances)

    data = {
        'schema_version': SCHEMA_VERSION, 'kind': 'garage_layout_plan', 'applied': False, 'live_sound_changed': False,
        'modules': [module.__name__ for module in (placement, imaging, phase)],
        'preset': preset, 'preset_description': base['description'], 'overrides': overrides, 'status': FAIL,
        'inputs': given,
        'geometry': {'room': room, 'left_speaker': points['left speaker'], 'right_speaker': points['right speaker'],
                     'listener': points['seat'], 'subwoofer': points.get('subwoofer'),
                     'speaker_spacing_m': given['speaker_spacing_m'],
                     'left_wall_clearance_m': given['left_wall_clearance_m'],
                     'right_wall_clearance_m': given['right_wall_clearance_m'],
                     'front_wall_clearance_m': given['front_wall_clearance_m'],
                     'seat_from_front_wall_m': points['seat']['y_m'],
                     'seat_from_rear_wall_m': tidy(room['length_m'] - points['seat']['y_m'], 6)},
        'checks': [], 'placement': None, 'placement_audit': None, 'early_reflections': None, 'stereo_symmetry': None,
        'height': None, 'sub_alignment': None, 'optimization': optimize(room, given) if search else None,
        'warnings': [], 'information': [], 'recommendations': [], 'assumptions_note': ASSUMPTIONS_NOTE,
        'model_note': MODEL_NOTE, 'safety_rule': placement.SAFETY_RULE}

    # The advisors refuse impossible coordinates, so look first.
    problems = {'inside_room': bounds_problems(room, points), 'no_overlap': overlap_problems(points)}
    data['checks'] = [check('inside_room', not problems['inside_room'], '; '.join(problems['inside_room']) or
                            f'Everything is inside the room, at least {MIN_BOUNDARY_M:g} m from every surface', FAIL),
                      check('no_overlap', not problems['no_overlap'], '; '.join(problems['no_overlap']) or
                            'Seat in front of the speakers, nothing in the same place', FAIL)]
    data['warnings'] = [text for texts in problems.values() for text in texts]
    if data['warnings']:
        return data
    try:
        run_advisors(data, room, points)
    except (placement.PlacementAdvisorError, imaging.ImagingAdvisorError) as error:
        data['checks'].append(check('advisors', False, f'Refused by the advisor: {error}', FAIL))
        data['warnings'] = [f'Refused by the advisor: {error}']
        return data
    data['status'] = WARN if any(item['status'] == WARN for item in data['checks']) else PASS
    return data


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_long_words=False, break_on_hyphens=False)


def _section(title, rows):
    return ['', f'{title}:', *(f'  {label:<25}{value}' for label, value in rows)]


def _at(position):
    return f'x {position["x_m"]:.2f}  y {position["y_m"]:.2f}  z {position["z_m"]:.2f} m'


def _advisor_lines(data):
    report, symmetry, align = data['placement'], data['stereo_symmetry'], data['sub_alignment']
    stereo, toe = report['stereo'], report['stereo']['recommended_toe_in_deg']
    lines = _section('Stereo', [
        ('Score', f'{report["score"]:.0f} of 100, {report["rating"]}'),
        ('Angle at the seat', f'{stereo["angle_deg"]:.1f} degrees'),
        ('Speakers to ears', f'{stereo["left_distance_m"]:.2f} m left, {stereo["right_distance_m"]:.2f} m right'),
        ('Toe-in towards the seat', f'{toe["left"]:.1f} degrees left, {toe["right"]:.1f} degrees right'),
        ('Symmetry', f'{symmetry["verdict"].replace("_", " ")}, ITD {symmetry["itd_ms"]:.2f} ms, '
                     f'ILD {symmetry["ild_db"]:.1f} dB')])
    lines += ['', 'Boundary nulls, quarter wave c / (4 x distance), in Hz:',
              '  ' + ' ' * 11 + ''.join(f'{name:>12}' for name in placement.BOUNDARY_NAMES.values())]
    lines += [f'  {side:<11}' + ''.join(f'{report["sbir"][side]["null_frequencies_hz"][name]:>12.1f}'
                                        for name in placement.BOUNDARIES) for side in imaging.SIDES]
    lines += ['', 'Strongest early reflections, treat the spots of both speakers alike:']
    lines += [f'  {item["speaker"]:<6}{imaging.SURFACE_NAMES[item["surface"]]:<12}{item["delay_ms"]:>6.2f} ms'
              f'{item["relative_level_db"]:>7.1f} dB  at {_at(item["mirror_point"])}'
              for item in data['early_reflections']['prioritized'][:SHOWN_REFLECTIONS]] or ['  none']
    if align:
        before = align['without_delay']
        advice = f'delay the {align["delay_channel"]} by {align["delay_ms"]:.2f} ms' if align['delay_channel'] else \
            'none needed'
        rows = [('Distance to the ears', f'subwoofer {align["subwoofer_distance_m"]:.2f} m, mains '
                                         f'{align["main_distance_m"]:.2f} m'),
                ('Arrival difference', f'{align["arrival_difference_ms"]:.2f} ms'),
                ('Delay to set', advice),
                ('Without any delay', f'{before["verdict"].replace("_", " ")}, {before["null_depth_db"]:.1f} dB lost at '
                                      f'{align["crossover_hz"]:g} Hz')]
        if align['given_sub_delay_ms'] is not None:
            state = align['with_delay']
            rows.append(('With your sub delay', f'{align["given_sub_delay_ms"]:g} ms: '
                         f'{state["verdict"].replace("_", " ")}, {state["null_depth_db"]:.1f} dB lost'))
        lines += _section(f'Subwoofer and mains ({align["crossover_topology"]}, {align["crossover_hz"]:g} Hz)', rows)
    return lines


def _optimizer_lines(result):
    lines = ['', 'Best symmetric placements for this room (advisor search, speakers and seat only):']
    if not result['ok']:
        return lines + _wrap(f'none: {result["error"]["message"]}', '  ')
    for item in result['candidates']:
        stereo = item['stereo']
        walls = item['sbir']['left']['distances_m']
        lines.append(f'  {item["rank"]}. score {item["score"]:.0f}: front wall {walls["front_wall"]:.2f} m, side walls '
                     f'{walls["side_wall"]:.2f} m, spacing {stereo["separation_m"]:.2f} m, seat '
                     f'{item["listener"]["y_m"] - item["speakers"]["left"]["y_m"]:.2f} m away')
    return lines


def render_text(data):
    room, geometry = data['geometry']['room'], data['geometry']
    lines = ['Garage speaker layout plan', '', f'Preset: {data["preset"]}', *_wrap(data['preset_description'], '  '),
             *_wrap(f'ILLUSTRATIVE ASSUMPTIONS: {ASSUMPTIONS_NOTE}', '  ')]
    if data['overrides']:
        lines.append('Overrides:')
        lines += [f'  {name} = {value:g}' for name, value in data['overrides'].items()]
    lines += ['', f'OVERALL STATUS: {data["status"]}']
    lines += _section('Layout (x from left wall, y from front wall, z above floor)', [
        ('Room', f'{room["length_m"]:g} x {room["width_m"]:g} x {room["height_m"]:g} m (length x width x height)'),
        ('Left speaker', _at(geometry['left_speaker'])), ('Right speaker', _at(geometry['right_speaker'])),
        ('Ears', _at(geometry['listener'])),
        ('Subwoofer', _at(geometry['subwoofer']) if geometry['subwoofer'] else 'none'),
        ('Speaker spacing', f'{geometry["speaker_spacing_m"]:.2f} m'),
        ('Side wall clearances', f'{geometry["left_wall_clearance_m"]:.2f} m left, '
                                 f'{geometry["right_wall_clearance_m"]:.2f} m right')])
    if data['placement']:
        lines += _advisor_lines(data)
    if data['optimization']:
        lines += _optimizer_lines(data['optimization'])
    lines += ['', 'Checks:']
    for item in data['checks']:
        lines += _wrap(f'{item["status"]}  {item["name"]}: {item["message"]}', '  ', '        ')
    notes = [*data['information'], MODEL_NOTE, *([DELAY_NOTE] if data['sub_alignment'] else []), placement.SAFETY_RULE]
    for title, texts in (('Problems' if data['status'] == FAIL else 'Warnings', data['warnings']),
                         ('Advice', data['recommendations']), ('Notes', notes)):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines) + '\n'


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit):
    """An argparse type: a finite decimal number within ``limits``. Refuses NaN and infinities."""
    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not limits[0] <= value <= limits[1]:     # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {limits[0]:.10g} to {limits[1]:.10g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, 'error: ' + ' '.join(message.split()) + '\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f'{name}: {preset["description"]}', WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Plan speakers, seat and subwoofer in a garage. Read-only: uses no network, writes no file.',
        epilog=f'presets (illustrative assumptions, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL: this layout is not possible in this room\n'
               '  2  invalid arguments')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the starting values (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with the full advisor results')
    parser.add_argument('--optimize', action='store_true',
                        help=f'also list the {OPTIMIZER_RESULTS} best symmetric placements for this room')

    def add(group, name, limits, unit, text):
        group.add_argument(name, type=number(limits, unit), metavar={'m': 'M', 'Hz': 'HZ', 'ms': 'MS'}.get(unit, 'N'),
                           help=text)

    group = parser.add_argument_group('room: each option replaces one value of the preset')
    add(group, '--length-m', placement.FLOOR_PLAN_M, 'm', 'from the front wall, behind the speakers, to the rear wall')
    add(group, '--width-m', placement.FLOOR_PLAN_M, 'm', 'between the side walls')
    add(group, '--height-m', placement.HEIGHT_M, 'm', 'floor to ceiling')
    for side in imaging.SIDES:
        add(group, f'--{side}-wall-absorption', (0.0, 1.0), '(share of energy)',
            f'of the {side} wall: 0.05 drywall, about 0.1 steel door, 1 open door')
    add(group, '--workbench-height-m', BENCH_M, 'm', 'top of a workbench between speakers and ears')

    group = parser.add_argument_group('speakers and seat', 'left clearance + spacing + right clearance = room width')
    add(group, '--front-wall-clearance-m', DISTANCE_M, 'm', 'front baffle to front wall, so it includes the cabinet')
    add(group, '--side-wall-clearance-m', DISTANCE_M, 'm', 'both speakers to their side walls, middle of the baffle')
    add(group, '--left-wall-clearance-m', DISTANCE_M, 'm', 'left speaker to left wall')
    add(group, '--right-wall-clearance-m', DISTANCE_M, 'm', 'right speaker to right wall')
    add(group, '--speaker-spacing-m', DISTANCE_M, 'm', 'between the speakers; alone it centres them in the width')
    add(group, '--listening-distance-m', DISTANCE_M, 'm', 'ears to the line between the speakers')
    add(group, '--seat-offset-m', OFFSET_M, 'm', 'ears to the right (+) or left (-) of the middle between the speakers')
    add(group, '--speaker-height-m', DISTANCE_M, 'm', 'tweeter above the floor')
    add(group, '--ear-height-m', DISTANCE_M, 'm', 'ears above the floor')
    add(group, '--toe-in-deg', placement.SPEAKER_OPTIONS['toe_in_deg'], 'degrees', 'of both speakers, 0 is straight ahead')

    group = parser.add_argument_group('subwoofer')
    group.add_argument('--no-sub', action='store_true', help='plan without a subwoofer')
    add(group, '--sub-x-m', DISTANCE_M, 'm', 'from the left wall to the middle of the driver')
    add(group, '--sub-y-m', DISTANCE_M, 'm', 'from the front wall')
    add(group, '--sub-z-m', DISTANCE_M, 'm', 'above the floor')
    add(group, '--crossover-hz', CROSSOVER_HZ, 'Hz', f'between subwoofer and mains, {TOPOLOGY}')
    add(group, '--sub-delay-ms', SUB_DELAY_MS, 'ms', 'check this delay of the subwoofer, never negative, with none on the '
                                                     'mains (default: check the planned delay)')
    return parser


def list_presets(as_json):
    if as_json:
        return json.dumps({'presets': PRESETS}, indent=2, allow_nan=False)
    return '\n'.join(f'{name}: {preset["length_m"]:g} x {preset["width_m"]:g} x {preset["height_m"]:g} m. '
                     f'{preset["description"]}' for name, preset in PRESETS.items())


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_presets:
        print(list_presets(args.json))
        return 0
    names = (*PRESET_FIELDS, *SIDE_FIELDS, 'sub_delay_ms')
    overrides = {name: getattr(args, name) for name in names if getattr(args, name) is not None}
    try:
        data = plan_layout(args.preset, overrides, use_sub=not args.no_sub, search=args.optimize)
    except LayoutInputError as error:
        parser.error(str(error))
    print(json.dumps(data, indent=2, allow_nan=False) if args.json else render_text(data).rstrip('\n'))
    return 1 if data['status'] == FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
