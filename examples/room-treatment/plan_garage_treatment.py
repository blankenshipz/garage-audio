#!/usr/bin/env python3
"""Plan the acoustic treatment of a garage: RT60, panels, ceiling cloud, corner traps, room modes and a QRD diffuser.

Read-only and standard library only: nothing uses the network, plays sound or writes a file. The result is printed.

  python3 examples/room-treatment/plan_garage_treatment.py --preset two-car-workshop
  python3 examples/room-treatment/plan_garage_treatment.py --preset one-car-bay --listening-distance-m 2.2
  python3 examples/room-treatment/plan_garage_treatment.py --length-m 7.2 --width-m 5.4 --height-m 2.6 --json

The acoustic figures and verdicts come from garage_audio.treatment_planner (RT60, absorption, tuned trap),
garage_audio.diffuser_advisor (QRD) and garage_audio.room_acoustics (modes, Schroeder frequency, placement). Their own
audit functions check the treatment and the diffuser.

This script itself decides only how many panels go where. It adds them in a fixed order until the RT60 at 500 and
1000 Hz reaches the target or the space it allows is used up. The first-reflection points are plain mirror geometry.

The presets are ILLUSTRATIVE ASSUMPTIONS and not measurements. Replace them with your own values by the options.

Exit status: 0 if a plan was made, also with warnings, so read the status; 2 on invalid arguments.
Guide: docs/guides/room-treatment-and-diffuser-guide.md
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
from garage_audio import diffuser_advisor as diffuser  # noqa: E402
from garage_audio import room_acoustics as acoustics  # noqa: E402
from garage_audio import treatment_planner as treatment  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
SEVERITY = ('pass', 'warn', 'fail')
DEFAULT_PRESET = 'two-car-workshop'
ADVISOR_ERRORS = (treatment.TreatmentPlannerError, diffuser.DiffuserAdvisorError, acoustics.RoomAcousticsError)

# ILLUSTRATIVE ASSUMPTIONS, not measurements. free_corners: vertical corners without door tracks, a door or a cabinet.
PRESETS = {
    'two-car-workshop': {
        'description': 'Two-car garage used as a workshop, bare concrete all round, door tracks in two corners.',
        'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7, 'surface': 'garage_concrete', 'target_rt60_s': 0.6,
        'free_corners': 2},
    'one-car-bay': {
        'description': 'One-car garage as a listening bay, drywall on a concrete floor, door tracks in two corners.',
        'length_m': 6.1, 'width_m': 3.6, 'height_m': 2.4, 'surface': 'drywall_workshop', 'target_rt60_s': 0.45,
        'free_corners': 2},
    'detached-studio': {
        'description': 'Detached garage turned into a studio, drywall on a concrete floor, all four corners free.',
        'length_m': 7.0, 'width_m': 5.0, 'height_m': 3.0, 'surface': 'drywall_workshop', 'target_rt60_s': 0.35,
        'free_corners': 4},
}
ROOM_FIELDS = ('length_m', 'width_m', 'height_m')

# Choices of this script. Every one is within the limits of the advisors.
SIDE_M, HEIGHT_M = (2.4, 20.0), (2.0, 6.0)  # of a garage; the advisors take 1 to 50 m
LISTENING_M = (0.5, 15.0)
MIN_REAR_M = 0.3                            # from the ears to the rear wall
DIFFUSER_HZ = (200.0, 3000.0)               # with these wells the band never closes
DEFAULT_ORDER, DEFAULT_DIFFUSER_HZ = 7, 800.0
WELL_WIDTH_M, DIFFUSER_PERIODS = 0.05, 2
MAX_TUNED_TRAPS = 8

PANEL_M = (0.6, 1.2)                        # width and height of a usual slab
PANEL_AREA_M2 = PANEL_M[0] * PANEL_M[1]
PANEL_THICKNESS_MM, WALL_GAP_MM, CLOUD_GAP_MM = 100.0, 50.0, 100.0
CORNER_DEPTH_MM = 200.0                     # mean depth of a triangle with 0.6 m along each wall is 212 mm
CORNER_FACE_M = 0.85                        # 0.6 m x sqrt(2)
CORNER_CLEARANCE_M = 0.2                    # floor and ceiling together
MAX_COVER = 0.25                            # of the ceiling by the cloud, and of the walls by extra panels
STEP = 2                                    # panels are added in pairs
TUNED_TRAP_DEPTH_MM = 150.0
# Below this, a membrane trap of that depth needs a panel that the advisor calls heavy.
MIN_TRAP_HZ = treatment.MEMBRANE_FACTOR / math.sqrt(treatment.HEAVY_PANEL_KG_M2 * TUNED_TRAP_DEPTH_MM / 1000)

SPEAKER_FRONT_M, SPEAKER_FRONT_SHARE = 0.6, 0.12    # the smaller one, the share is of the room length
SPEAKER_SIDE_M = 0.8                        # at least; unlike the front distance, so that the nulls are staggered
SPEAKER_ANGLE_DEG = 60.0

GROUPS = {      # name: (title, where)
    'first_reflections': ('First reflections', 'side walls at ear height, half on each side, centred on the mirror '
                                               'points'),
    'corner_traps': ('Corner bass traps', 'free vertical corners, the two behind the speakers first, almost floor to '
                                          'ceiling'),
    'rear_absorber': ('Rear wall absorber', 'rear wall behind the seat at ear height, in place of the diffuser'),
    'ceiling_cloud': ('Ceiling cloud', 'above the area between speakers and seat, fixed into the joists'),
    'wall_panels': ('More wall panels', 'spread over bare walls, so that no bare spot faces another one'),
}
CLEARANCE_FIELDS = ('blocks_egress', 'blocks_ventilation', 'blocks_electrical', 'near_heat_source')

ASSUMPTIONS_NOTE = 'The preset values are illustrative assumptions, not measurements. Replace them with your own.'
PLANNING_NOTE = 'All figures are estimates to choose between options. Measure the RT60 before and after.'
POSITION_NOTE = ('The RT60 does not depend on where a panel hangs, and the diffuser is not counted in it. The formulas '
                 'assume an even sound field, so take the values at 63 and 125 Hz as a direction only.')
SITE_NOTE = ('Nobody has told this script what is on your walls. Look at every place first: exits, garage door, vents, '
             'outlets, electrical panel, heaters and flues. Then use --clearance-checked.')


# ---- planning ------------------------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=SEVERITY.index)


def tidy(value, digits=3):
    return round(value, digits) + 0.0       # no -0.0


def refuse(message):
    raise treatment.TreatmentPlannerError(message)


def listening_geometry(room, distance):
    """Speakers, seat and first-reflection points. ``distance`` is from the seat to the line between the speakers."""
    length, width, height = room
    front = min(SPEAKER_FRONT_M, SPEAKER_FRONT_SHARE * length)
    source = 'given'
    if distance is None:                    # the seat that the advisor suggests
        source = 'advisor'
        advice = acoustics.recommend_placement(length, width, height)['suggestions']
        seat = next(item for item in advice if item['topic'] == 'listening_position')['values_m']['from_front_wall']
        distance = seat - front
    seat = front + distance
    if seat > length - MIN_REAR_M:
        refuse(f'--listening-distance-m: the seat would be {seat:.2f} m from the front wall, but this room of '
               f'{length:g} m allows at most {length - MIN_REAR_M:.2f} m')
    side = max(SPEAKER_SIDE_M, width / 2 - distance * math.tan(math.radians(SPEAKER_ANGLE_DEG / 2)))
    # Mirror the speaker in the side wall: the path to the ears crosses the wall in the ratio of the two distances.
    near, far = (front + distance * out / (out + width / 2) for out in (side, width - side))
    return {'distance_source': source, 'listening_distance_m': tidy(distance), 'speaker_front_wall_m': tidy(front),
            'speaker_side_wall_m': tidy(side), 'speaker_spacing_m': tidy(width - 2 * side),
            'seat_from_front_wall_m': tidy(seat), 'seat_from_rear_wall_m': tidy(length - seat),
            'side_reflections_from_front_wall_m': [tidy(near), tidy(far)],
            'ceiling_reflection_from_front_wall_m': tidy(front + distance / 2)}


def design_diffuser(order, design_hz, rear_m):
    """(payload, result) of the QRD on the rear wall. The seat is measured from the front of the panel."""
    payload = {'order_n': order, 'design_frequency_hz': design_hz, 'well_width_m': WELL_WIDTH_M,
               'periods': DIFFUSER_PERIODS}
    distance = tidy(rear_m - diffuser.design_qrd_diffuser(payload)['panel_depth_m'])
    if distance < diffuser.DISTANCE_M[0]:
        refuse(f'--diffuser-design-hz: this diffuser does not fit between the rear wall and the seat, which is '
               f'{rear_m:.2f} m away')
    payload['listener_distance_m'] = distance
    return payload, diffuser.design_qrd_diffuser(payload)


def panel_payload(group, count, material, height, site):
    low, high = treatment.MATERIAL_PRESETS[material]['recommended_thickness_mm']
    if group == 'corner_traps':             # what is thinner than the corner gets an air gap
        thickness = min(CORNER_DEPTH_MM, high)
        size = {'thickness_mm': thickness, 'air_gap_mm': CORNER_DEPTH_MM - thickness, 'width_m': CORNER_FACE_M,
                'height_m': tidy(height - CORNER_CLEARANCE_M), 'placement': 'corner'}
    else:
        cloud = group == 'ceiling_cloud'
        size = {'thickness_mm': min(max(PANEL_THICKNESS_MM, low), high),
                'air_gap_mm': CLOUD_GAP_MM if cloud else WALL_GAP_MM, 'width_m': PANEL_M[0], 'height_m': PANEL_M[1],
                'placement': 'ceiling' if cloud else 'wall'}
    return {'name': GROUPS[group][0], 'preset': material, **size, 'count': count, **site}


def panel_steps(room, geometry, corners, absorb_rear):
    """[(group, number of pieces)] in the order in which they are added."""
    length, width, height = room
    near, far = geometry['side_reflections_from_front_wall_m']
    # Panels side by side that cover both points with half a panel to spare; from 4 on they are two separate pairs.
    per_wall = min(4, max(2, math.ceil((far - near) / PANEL_M[0] - 1e-9) + 1))
    steps = [('first_reflections', 2 * per_wall)]
    if absorb_rear:
        steps.append(('rear_absorber', STEP))
    if corners:
        steps.append(('corner_traps', corners))
    left = {'ceiling_cloud': length * width, 'wall_panels': 2 * (length + width) * height}
    left = {name: max(1, int(MAX_COVER * area / PANEL_AREA_M2 / STEP)) for name, area in left.items()}
    while any(left.values()):
        for name in left:
            if left[name]:
                left[name] -= 1
                steps.append((name, STEP))
    return steps


def choose_panels(steps, target, evaluate):
    """The report with the fewest steps that reach the target, or with all of them. More steps absorb more."""
    def report(number):
        counts = {}
        for name, count in steps[:number]:
            counts[name] = counts.get(name, 0) + count
        return evaluate(counts)
    low, high = 0, len(steps)
    while low < high:
        middle = (low + high) // 2
        if report(middle)['rt60']['treated_mid_s'] <= target:
            high = middle
        else:
            low = middle + 1
    return report(low)


def room_modes(room, baseline, treated):
    """The mode reports of the bare and the treated room; only the Schroeder frequency differs."""
    limit = acoustics.RT60_S[1]
    return [acoustics.analyze_room_modes(*room, rt60_s=min(value, limit)) for value in (baseline, treated)]


def plan_garage(preset=DEFAULT_PRESET, overrides=None, *, listening_distance_m=None, baseline_rt60_s=None,
                material='mineral_wool_45kg', tuned_traps=0, diffuser_order=DEFAULT_ORDER,
                diffuser_design_hz=DEFAULT_DIFFUSER_HZ, clearance_checked=False):
    """The whole plan as plain JSON data. ``overrides`` replaces values of the preset, which is not changed."""
    overrides = dict(overrides or {})
    given = {**PRESETS[preset], **overrides}
    room = tuple(given[name] for name in ROOM_FIELDS)
    target, height = given['target_rt60_s'], given['height_m']
    # Clearance is only stated if the user has looked. The advisors never take silence for a pass.
    site = dict.fromkeys(CLEARANCE_FIELDS, False) if clearance_checked else {}

    geometry = listening_geometry(room, listening_distance_m)
    diffuser_payload, qrd = design_diffuser(diffuser_order, diffuser_design_hz, geometry['seat_from_rear_wall_m'])
    use_diffuser = 'near_field_lobing_risk' not in qrd['flags']

    # The axial modes do not depend on the RT60.
    axial = [mode for mode in acoustics.analyze_room_modes(*room)['modes'] if mode['kind'] == 'axial']
    mode = next(item for item in axial if item['frequency_hz'] >= MIN_TRAP_HZ)
    trap = treatment.design_bass_trap(mode['frequency_hz'], 'membrane', depth_mm=TUNED_TRAP_DEPTH_MM)
    traps = [{'name': 'Tuned membrane traps', 'trap_type': 'membrane', 'depth_mm': TUNED_TRAP_DEPTH_MM,
              'width_m': PANEL_M[0], 'height_m': PANEL_M[1], 'count': tuned_traps, 'placement': 'corner',
              **site}] if tuned_traps else []

    def evaluate(counts):
        return treatment.plan_room_treatment(
            list(room), baseline_rt60_s=baseline_rt60_s, target_rt60_s=target, surface_preset=given['surface'],
            panels=[panel_payload(name, count, material, height, site) for name, count in counts.items()],
            bass_traps=traps, target_mode_hz=mode['frequency_hz'])

    plan = choose_panels(panel_steps(room, geometry, given['free_corners'], not use_diffuser), target, evaluate)
    rt60, chosen = plan['rt60'], plan['inputs']['panels']
    before, after = room_modes(room, rt60['baseline_mid_s'], rt60['treated_mid_s'])
    placement = acoustics.recommend_placement(
        *room, front_wall_m=geometry['speaker_front_wall_m'], side_wall_m=geometry['speaker_side_wall_m'],
        listener_from_front_m=geometry['seat_from_front_wall_m'])

    titles = {title: name for name, (title, _) in GROUPS.items()}
    density = treatment.MATERIAL_PRESETS[material]['density_kg_m3']
    panels = [{'group': titles[panel['name']], 'title': panel['name'], 'where': GROUPS[titles[panel['name']]][1],
               'count': panel['count'], **{key: panel[key] for key in ('width_m', 'height_m', 'thickness_mm',
                                                                       'air_gap_mm', 'placement')},
               'filling_kg_each': tidy(panel['width_m'] * panel['height_m'] * panel['thickness_mm'] / 1000 * density,
                                       1)}
              for panel in chosen]
    audits = {'treatment': treatment.audit_treatment_plan(plan) if chosen or traps else None,
              'diffuser': diffuser.audit_diffuser_plan({'inputs': diffuser_payload, 'result': qrd})}
    # A diffuser that is not used does not count.
    judged = [plan, *([audits['treatment']] if audits['treatment'] else [])]
    status = worst([report['verdict'] for report in judged] + ([qrd['status']] if use_diffuser else []))
    if not audits['diffuser']['ok']:
        status = 'fail'
    data = {
        'schema_version': SCHEMA_VERSION, 'kind': 'garage_treatment_plan', 'applied': False,
        'live_sound_changed': False, 'modules': [module.__name__ for module in (treatment, diffuser, acoustics)],
        'preset': preset, 'preset_description': PRESETS[preset]['description'], 'overrides': overrides,
        'inputs': {'length_m': room[0], 'width_m': room[1], 'height_m': room[2], 'surface': given['surface'],
                   'target_rt60_s': target, 'baseline_rt60_s': baseline_rt60_s, 'free_corners': given['free_corners'],
                   'material': material, 'listening_distance_m': listening_distance_m, 'tuned_traps': tuned_traps,
                   'diffuser_order': diffuser_order, 'diffuser_design_hz': diffuser_design_hz,
                   'clearance_checked': clearance_checked},
        'status': status,
        'rt60': {'target_s': target, 'baseline_mid_s': rt60['baseline_mid_s'], 'treated_mid_s': rt60['treated_mid_s'],
                 'baseline_source': rt60['baseline_source'], 'target_met': plan['target']['met'],
                 'baseline_bass_ratio': rt60['baseline_bass_ratio'], 'treated_bass_ratio': rt60['treated_bass_ratio']},
        'listening': geometry,
        'panels': panels, 'panel_count': sum(panel['count'] for panel in panels),
        'room_modes': {'volume_m3': before['volume_m3'], 'lowest_mode_hz': before['lowest_mode_hz'],
                       'schroeder_baseline_hz': before['schroeder']['frequency_hz'],
                       'schroeder_treated_hz': after['schroeder']['frequency_hz'],
                       'axial_modes': [{key: item[key] for key in ('label', 'axis', 'frequency_hz')} for item in axial
                                       if item['frequency_hz'] <= after['schroeder']['frequency_hz']],
                       'target_mode_hz': mode['frequency_hz'], 'target_mode_label': mode['label'],
                       'ratio_warnings': [item['message'] for item in before['ratio_warnings']],
                       'in_bolt_area': before['ratios']['in_bolt_area']},
        'diffuser': {'recommended': use_diffuser, 'order_n': qrd['order_n'], 'periods': qrd['periods'],
                     'sequence': qrd['sequence'][:qrd['order_n']],
                     **{key: qrd[key] for key in (
                         'design_frequency_hz', 'max_well_depth_m', 'diffusion_band_low_hz', 'diffusion_band_high_hz',
                         'min_listening_distance_m', 'panel_width_m', 'panel_height_m', 'panel_depth_m',
                         'estimated_weight_kg', 'verdict', 'flags')},
                     'well_depths_m': qrd['well_depths_m'][:qrd['order_n']],
                     'seat_distance_m': diffuser_payload['listener_distance_m']},
        'results': {'treatment_plan': plan, 'tuned_trap': trap, 'qrd_diffuser': qrd, 'placement': placement},
        'audits': audits, 'assumptions_note': ASSUMPTIONS_NOTE, 'planning_note': PLANNING_NOTE,
        'position_note': POSITION_NOTE, 'site_note': None if clearance_checked else SITE_NOTE}
    data['actions'] = actions(data)
    data['warnings'] = list(dict.fromkeys([
        *(text for report in judged for text in (*report['violations'], *report['warnings'])),
        *(f'Diffuser: {text}' for text in (*qrd['violations'], *qrd['warnings']) if use_diffuser),
        *(item['problem'] for item in placement['suggestions'] if item['problem']),
        *data['room_modes']['ratio_warnings']]))
    data['advice'] = list(dict.fromkeys([
        *(text for report in judged for text in report['recommendations']),
        *(f'Diffuser: {text}' for text in qrd['recommendations'] if use_diffuser)]))
    return data


def actions(data):
    """What to do, in order."""
    listening, modes, qrd = data['listening'], data['room_modes'], data['diffuser']
    near, far = listening['side_reflections_from_front_wall_m']
    result = [f"Put the speakers {listening['speaker_front_wall_m']:.2f} m from the front wall and "
              f"{listening['speaker_side_wall_m']:.2f} m from the side walls, and the seat "
              f"{listening['seat_from_front_wall_m']:.2f} m from the front wall."]
    for panel in data['panels']:
        text = (f"{panel['title']}: {panel['count']} x {panel['width_m']:g} x {panel['height_m']:g} m, "
                f"{panel['thickness_mm']:g} mm thick, air gap {panel['air_gap_mm']:g} mm; {panel['where']}.")
        if panel['group'] == 'first_reflections':
            text += f' Mirror points: {near:.2f} m and {far:.2f} m from the front wall.'
        elif panel['group'] == 'ceiling_cloud':
            text += (f" The ceiling reflection is {listening['ceiling_reflection_from_front_wall_m']:.2f} m from the "
                     'front wall.')
        result.append(text)
    if not data['panels']:
        result.append('No panels: the room is already at or below the target RT60. Treat only a reflection you hear.')
    trap = data['results']['tuned_trap']['trap']
    count = data['inputs']['tuned_traps']
    start = f'Build {count} tuned membrane traps' if count else 'If the bass still booms, try a tuned membrane trap'
    result.append(f"{start} for the mode {modes['target_mode_label']} at {modes['target_mode_hz']:g} Hz: cavity "
                  f"{trap['depth_mm']:g} mm, front {trap['panel_mass_kg_m2']:.1f} kg/m2. Build one and measure it "
                  'first.')
    if qrd['recommended']:
        result.append(f"Rear wall: QRD diffuser N = {qrd['order_n']} with upright wells at ear height. Keep every seat "
                      f"at least {qrd['min_listening_distance_m']:.2f} m away; yours is "
                      f"{qrd['seat_distance_m']:.2f} m.")
    else:
        result.append(f"Rear wall: no diffuser. The seat is {qrd['seat_distance_m']:.2f} m away and at least "
                      f"{qrd['min_listening_distance_m']:.2f} m are needed, so absorb there instead.")
    return result


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_long_words=False, break_on_hyphens=False)


def _section(title, rows):
    return ['', f'{title}:', *(f'  {label:<27}{value}' for label, value in rows)]


def render_text(data):
    given, rt60, modes, qrd = data['inputs'], data['rt60'], data['room_modes'], data['diffuser']
    plan, trap = data['results']['treatment_plan'], data['results']['tuned_trap']['trap']
    reached = ('met within 20 %' if rt60['target_met'] else
               'NOT met, too short' if rt60['treated_mid_s'] < rt60['target_s'] else 'NOT met, too long')
    lines = ['Garage treatment plan', '', f"Preset: {data['preset']}", *_wrap(data['preset_description'], '  '),
             *_wrap(f'ILLUSTRATIVE ASSUMPTIONS: {ASSUMPTIONS_NOTE}', '  ')]
    if data['overrides']:
        lines.append('Overrides:')
        lines += [f'  {name} = {value}' for name, value in data['overrides'].items()]
    lines += ['', f"OVERALL STATUS: {data['status'].upper()}"]
    lines += _section('Room', [
        ('Size', f"{given['length_m']:g} x {given['width_m']:g} x {given['height_m']:g} m, "
                 f"{modes['volume_m3']:.1f} m3"),
        ('Surfaces', given['surface']),
        ('RT60 target', f"{rt60['target_s']:.2f} s at 500 and 1000 Hz"),
        ('RT60 before', f"{rt60['baseline_mid_s']:.2f} s "
                        f"({'measured' if rt60['baseline_source'] == 'given' else 'estimated from the surfaces'})"),
        ('RT60 after', f"{rt60['treated_mid_s']:.2f} s (target "
                       f"{reached})"),
        ('Bass ratio before / after', f"{rt60['baseline_bass_ratio']:.2f} / {rt60['treated_bass_ratio']:.2f} "
                                      f"(at most {treatment.MAX_BASS_RATIO:g})"),
        ('Treated area', f"{plan['treatment']['total_area_m2']:.1f} m2, {plan['treatment']['coverage_pct']:.1f} % of "
                         'walls and ceiling')])
    lines += ['', 'RT60 per octave band (Eyring), in s:',
              '  Hz    ' + ''.join(f"{row['center_hz']:>7}" for row in plan['rt60']['bands'])]
    lines += [f'  {label:<6}' + ''.join(f"{row[f'{key}_eyring_s']:>7.2f}" for row in plan['rt60']['bands'])
              for label, key in (('before', 'baseline'), ('after', 'treated'))]
    lines += ['', f"Panels, {given['material']}, {data['panel_count']} pieces:"]
    lines += [f"  {panel['title']:<20}{panel['count']:>3} x {panel['width_m']:g} x {panel['height_m']:g} m, "
              f"{panel['thickness_mm']:g} mm + {panel['air_gap_mm']:g} mm gap, filling {panel['filling_kg_each']:g} kg "
              'each' for panel in data['panels']] or ['  none']
    axial = ', '.join(f"{item['frequency_hz']:g}" for item in modes['axial_modes'][:8])
    lines += _section('Bass and room modes', [
        ('Schroeder frequency', f"{modes['schroeder_baseline_hz']:.0f} Hz before, "
                                f"{modes['schroeder_treated_hz']:.0f} Hz after"),
        ('Lowest axial modes', f'{axial} Hz' if axial else 'none below the Schroeder frequency'),
        ('Mode for a tuned trap', f"{modes['target_mode_hz']:g} Hz {modes['target_mode_label']}"),
        ('Membrane trap', f"{trap['depth_mm']:g} mm cavity, {trap['panel_mass_kg_m2']:.1f} kg/m2, works from "
                          f"{trap['effective_range_hz'][0]:.0f} to {trap['effective_range_hz'][1]:.0f} Hz; "
                          f"{given['tuned_traps'] or 'none'} in the plan")])
    lines += _section('Rear wall diffuser (QRD)', [
        ('Recommended', 'yes' if qrd['recommended'] else 'no, the seat is too close: absorb instead'),
        ('Prime and periods', f"N = {qrd['order_n']}, {qrd['periods']} periods"),
        ('Design frequency', f"{qrd['design_frequency_hz']:g} Hz"),
        ('Band', f"{qrd['diffusion_band_low_hz']:.0f} to {qrd['diffusion_band_high_hz']:.0f} Hz"),
        ('Well depths of one period', ' '.join(f'{1000 * depth:.0f}' for depth in qrd['well_depths_m']) + ' mm'),
        ('Panel', f"{1000 * qrd['panel_width_m']:.0f} x {1000 * qrd['panel_height_m']:.0f} x "
                  f"{1000 * qrd['panel_depth_m']:.0f} mm, about {qrd['estimated_weight_kg']:.1f} kg"),
        ('Minimum seating distance', f"{qrd['min_listening_distance_m']:.2f} m; the seat is "
                                     f"{qrd['seat_distance_m']:.2f} m away"),
        ('Verdict', qrd['verdict'])])
    audits = data['audits']
    lines += _section('Advisor verdicts', [
        ('Treatment plan', plan['verdict']),
        ('Treatment audit', audits['treatment']['verdict'] if audits['treatment'] else 'skipped, nothing to build'),
        ('Tuned trap design', data['results']['tuned_trap']['verdict']),
        ('Diffuser audit', 'genuine' if audits['diffuser']['ok'] else 'NOT GENUINE')])
    lines += ['', 'What to do:']
    for number, text in enumerate(data['actions'], 1):
        lines += _wrap(text, f'  {number}. ', '     ')
    notes = [text for text in (data['site_note'], PLANNING_NOTE, POSITION_NOTE, treatment.SAFETY_RULE,
                               diffuser.SAFETY_NOTE) if text]
    for title, texts in (('Warnings', data['warnings']), ('Advice', data['advice']), ('Notes', notes)):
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
        return value
    return parse


def whole_number(allowed):
    def parse(text):
        if not re.fullmatch('[0-9]{1,9}', text) or int(text) not in allowed:
            raise argparse.ArgumentTypeError(f"{text[:20]!r} is not one of {', '.join(map(str, allowed))}")
        return int(text)
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, f'error: {message}\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Plan the acoustic treatment of a garage. Read-only: uses no network, writes no file.',
        epilog=f'presets (illustrative assumptions, not measurements):\n{presets}\n\n'
               'exit status:\n  0  a plan was made; read its status, which can be a warning\n  2  invalid arguments')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the starting values (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the garage and surface presets and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with the full advisor results')

    group = parser.add_argument_group('room: each option replaces one value of the preset')
    group.add_argument('--length-m', type=number(SIDE_M, 'm'), metavar='M', help='from the wall behind the speakers')
    group.add_argument('--width-m', type=number(SIDE_M, 'm'), metavar='M')
    group.add_argument('--height-m', type=number(HEIGHT_M, 'm'), metavar='M')
    group.add_argument('--surface', choices=tuple(treatment.SURFACE_PRESETS), help='the bare walls and ceiling')
    group.add_argument('--target-rt60-s', type=number(treatment.TARGET_RT60_S, 's'), metavar='S',
                       help='wanted at 500 and 1000 Hz')
    group.add_argument('--free-corners', type=whole_number(range(5)), metavar='N',
                       help='vertical corners that can take a trap, 0 to 4')

    group = parser.add_argument_group('listening and treatment')
    group.add_argument('--listening-distance-m', type=number(LISTENING_M, 'm'), metavar='M',
                       help='from the seat to the line between the speakers (default: seat at 38%% of the length)')
    group.add_argument('--baseline-rt60-s', type=number(treatment.BASELINE_RT60_S, 's'), metavar='S',
                       help='MEASURED RT60 at 500 and 1000 Hz, instead of the estimate from the surfaces')
    group.add_argument('--material', choices=tuple(treatment.MATERIAL_PRESETS), default='mineral_wool_45kg',
                       help='filling of all panels (default: %(default)s)')
    group.add_argument('--tuned-traps', type=whole_number(range(MAX_TUNED_TRAPS + 1)), default=0, metavar='N',
                       help=f'membrane traps to count in the plan, 0 to {MAX_TUNED_TRAPS} (default: %(default)s)')
    group.add_argument('--clearance-checked', action='store_true',
                       help='you have looked: nothing blocks an exit, a vent or electrical equipment, and nothing is '
                            'near a heat source')

    group = parser.add_argument_group('diffuser')
    group.add_argument('--diffuser-order', type=whole_number(diffuser.QRD_ORDERS), default=DEFAULT_ORDER, metavar='N',
                       help=f"prime number: {', '.join(map(str, diffuser.QRD_ORDERS))} (default: %(default)s)")
    group.add_argument('--diffuser-design-hz', type=number(DIFFUSER_HZ, 'Hz'), default=DEFAULT_DIFFUSER_HZ,
                       metavar='HZ', help='a lower one needs a deeper panel and more distance (default: %(default)g)')
    return parser


def list_presets(as_json):
    if as_json:
        return json.dumps({'presets': PRESETS, 'surface_presets': list(treatment.SURFACE_PRESETS)}, indent=2)
    lines = [f"{name}: {preset['length_m']:g} x {preset['width_m']:g} x {preset['height_m']:g} m, {preset['surface']}, "
             f"target {preset['target_rt60_s']:g} s. {preset['description']}" for name, preset in PRESETS.items()]
    return '\n'.join([*lines, f"surfaces: {', '.join(treatment.SURFACE_PRESETS)}"])


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_presets:
        print(list_presets(args.json))
        return 0
    names = (*ROOM_FIELDS, 'surface', 'target_rt60_s', 'free_corners')
    overrides = {name: getattr(args, name) for name in names if getattr(args, name) is not None}
    try:
        data = plan_garage(args.preset, overrides, listening_distance_m=args.listening_distance_m,
                           baseline_rt60_s=args.baseline_rt60_s, material=args.material, tuned_traps=args.tuned_traps,
                           diffuser_order=args.diffuser_order, diffuser_design_hz=args.diffuser_design_hz,
                           clearance_checked=args.clearance_checked)
    except ADVISOR_ERRORS as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(data, indent=2, allow_nan=False))
    else:
        print(render_text(data), end='')
    return 0


if __name__ == '__main__':
    sys.exit(main())
