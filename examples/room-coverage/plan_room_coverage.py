#!/usr/bin/env python3
"""Plan where garage speakers point: dispersion, toe-in, down-tilt, mounting height and even sound over the floor.

    python3 examples/room-coverage/plan_room_coverage.py --list-presets
    python3 examples/room-coverage/plan_room_coverage.py --preset two-bay-bench-pair
    python3 examples/room-coverage/plan_room_coverage.py --preset narrow-horn-misses-bench --toe-in Horn=-50 --json
    python3 examples/room-coverage/plan_room_coverage.py --all
    python3 examples/room-coverage/plan_room_coverage.py --length-m 6 --width-m 4 --height-m 2.6 --rt60-s 0.5
        --speaker name=Shelf,type=piston,x=3,y=0.3,z=2.4,azimuth=90,elevation=-25,woofer=130,tweeter=25,crossover=2500
        --zone name=Bench,x=3,y=3,ear=1.6,primary=true

Standard library only. Read-only: no network, no file writes, no audio device, and nothing is applied. Every level,
angle, loss, arrival, check, suggestion and verdict is one of garage_audio.coverage_advisor; see
docs/coverage-advisor.md for the models. Levels are RELATIVE: 0 dB is a speaker without a cut at 1 m on its axis. They
are not sound pressure levels. The presets are made-up, illustrative examples: replace them with your own numbers.

Coordinates are metres from one floor corner: x along the length, y along the width, z up. Azimuth 0 looks along x and
90 along y. Elevation is above the horizontal, so a speaker that is tilted down has a negative one.

How the overall status is made (the worst wins):

* the verdict of evaluate_coverage: the work zones;
* the verdict of build_coverage_map: the whole floor, with the same room, speakers and zones;
* the audits: a result that audit_coverage_plan does not confirm is a FAIL.

The audits, each of which works everything out again:

* evaluation: the whole result of evaluate_coverage, passed on as it is, so every value in it is a claim;
* map_layout: the room, speakers and zones in the result of the map are claimed to be the evaluated ones. The advisor
  has no audit for the figures of a map, so those are shown as build_coverage_map gives them;
* turned: only with --toe-in or --down-tilt. The layout before turning, with the turns as adjustments, is claimed to
  give exactly the evaluation of the turned layout. So the signs are those of the advisor;
* suggestions: only if there are any. The layout with all of them is claimed to give the projected verdict.

An audit confirms a result if its structure, claims and eq_cut_only checks pass and it finds the same verdict.

Which value counts:

* Without --preset, the layout is what the options give: length, width, height, a --speaker and a --zone are needed.
* With --preset, an option replaces that value and the rest stays. --rt60-s and --surface-class replace each other.
* --speaker replaces ALL speakers of the preset, and --zone all of its zones. Repeat it for several.
* Then the options for one speaker or zone by its name are used: --mount-height, --level, --delay and --ear-height
  replace the value, --toe-in and --down-tilt come last and are added to what is there. A name that is not in the layout
  is refused, also one of the preset that --speaker or --zone has replaced.
* --toe-in is the toe_in_delta_deg of the advisor: it is added to the azimuth, so positive turns counter-clockwise seen
  from above. That is not always towards the middle of the room.
* --down-tilt is its downward_tilt_delta_deg: positive tilts further down, so it is subtracted from the elevation.
* The advisor checks every range and refuses a level above 0 dB.

A SPEC for --speaker and --zone is either key=value pairs separated by commas or a JSON object. The keys are the field
names of the advisor or these short ones:

* speaker: name, type (piston, waveguide or horn), x, y, z, azimuth, elevation, level, delay; for a piston woofer,
  tweeter (diameters in mm) and crossover (Hz); for a waveguide or horn horizontal, vertical (full angles), di (dB) or
  q, and pattern (Hz);
* zone: name, x, y, ear (height in m), primary (true or false).

A name with a comma needs JSON.

What this script derives itself, also listed under "derived" in the JSON:

* the status above;
* zone_direct_spread_db and zone_spl_spread_db: the highest minus the lowest advisor value of the zones;
* turned_speakers: the azimuth and elevation after --toe-in and --down-tilt. The audit "turned" confirms them.

JSON (schema_version 1): preset, description, status, exit_code, status_rule, status_parts, overrides, inputs (the exact
payloads "evaluate" and "map"), evaluation and map (the whole reports of the advisor), audits, derived, notes and
safety_note, plus applied and live_sound_changed, which are always false. With --all it has status, exit_code and plans.

Exit status: 0 for PASS or WARN, 1 for FAIL, 2 for invalid input, with one line "error: ..." on stderr.
"""
import argparse
import copy
import itertools
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import coverage_advisor as advisor  # noqa: E402
from garage_audio.audio_config import ALIGNMENT_LIMITS  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 110
STATUSES = ('PASS', 'WARN', 'FAIL')
STATUS_RULE = ('The worst wins: the verdict for the zones, the verdict for the floor map, and FAIL for a result that '
               'the audit does not confirm.')
LEVEL_NOTE = ('Levels are relative: 0 dB is a speaker without a cut at 1 m on its axis. They are not absolute sound '
              'pressure levels.')
VALUES_NOTE = 'The presets are illustrative, made-up example values, not measurements. Replace them with your own.'
SAFETY_NOTE = advisor.SAFETY_RULE
MAX_STORED_DELAY_MS = ALIGNMENT_LIMITS['delay_ms'][1]    # the advisor itself takes longer delays
DELAY_NOTE = (f'Garage Audio stores at most {MAX_STORED_DELAY_MS:g} ms of alignment delay per speaker. Delays above '
              f'{MAX_STORED_DELAY_MS:g} ms require an external processor or a separate player zone.')

ROOM_NUMBERS = {'length_m': 'length of the room, along x', 'width_m': 'width of the room, along y',
                'height_m': 'height of the ceiling',
                'rt60_s': 'measured reverberation time; instead of a surface class'}
GRID_WHOLE = {'grid_x': 'cells of the floor map along the length', 'grid_y': 'cells along the width'}
# Option for one speaker by name: (field of the advisor, unit, help).
SPEAKER_VALUES = {
    'mount_height': ('z_m', 'M', 'new mounting height'),
    'level': ('level_db', 'DB', 'new level, 0 or less; a boost is refused'),
    'delay': ('delay_ms', 'MS', 'new delay')}
TURNS = {
    'toe_in': ('toe_in_delta_deg', 'DEG', 'turn it: added to the azimuth, positive is counter-clockwise from above'),
    'down_tilt': ('downward_tilt_delta_deg', 'DEG', 'tilt it: positive is further down')}

# Short key of a SPEC: field of the advisor.
SPEAKER_KEYS = {
    'x': 'x_m', 'y': 'y_m', 'z': 'z_m', 'azimuth': 'azimuth_deg', 'elevation': 'elevation_deg', 'level': 'level_db',
    'delay': 'delay_ms', 'woofer': 'woofer_diameter_mm', 'tweeter': 'tweeter_diameter_mm', 'crossover': 'crossover_hz',
    'horizontal': 'horizontal_deg', 'vertical': 'vertical_deg', 'di': 'di_db', 'pattern': 'pattern_control_hz'}
ZONE_KEYS = {'x': 'x_m', 'y': 'y_m', 'ear': 'ear_height_m'}
# The options in the order in which they are used, however they were typed.
OPTIONS = (*advisor.ROOM_FIELDS, 'speaker', 'zone', *SPEAKER_VALUES, 'ear_height', *TURNS, *GRID_WHOLE,
           'listener_height_m')


# ---- presets -------------------------------------------------------------------------------------
def room(length, width, height, surface):
    return {'length_m': length, 'width_m': width, 'height_m': height, 'surface_class': surface}


def piston(name, place, azimuth, elevation, woofer=130, tweeter=25, crossover=2500, **more):
    """An ordinary two-way speaker, or one wide-range cone if the crossover is high."""
    x, y, z = place
    return {'name': name, 'type': 'piston', 'x_m': x, 'y_m': y, 'z_m': z, 'azimuth_deg': azimuth,
            'elevation_deg': elevation, 'woofer_diameter_mm': woofer, 'tweeter_diameter_mm': tweeter,
            'crossover_hz': crossover, **more}


def horn(name, place, azimuth, elevation, horizontal, vertical, di):
    x, y, z = place
    return {'name': name, 'type': 'horn', 'x_m': x, 'y_m': y, 'z_m': z, 'azimuth_deg': azimuth,
            'elevation_deg': elevation, 'horizontal_deg': horizontal, 'vertical_deg': vertical, 'di_db': di}


def zone(name, x, y, primary=False, ear=1.6):
    return {'name': name, 'x_m': x, 'y_m': y, 'ear_height_m': ear, 'primary': primary}


def three_bay(description, **fill):
    return {
        'description': description, 'room': room(10, 6, 3, 'treated'),
        'speakers': [piston('Main', (0.3, 3, 2.6), 0, -12), piston('Fill', (5.5, 3, 2.6), 0, -20, **fill)],
        'zones': [zone('Workbench', 2.3, 3, True), zone('Bay 3 lift', 7.7, 3, True)]}


PRESETS = {
    'two-bay-bench-pair': {
        'description': 'Two-bay workshop, pair high on the end wall, toed in and tilted at the bench: aim first, and '
                       'nothing else is needed',
        'room': room(6.5, 6, 2.8, 'furnished'),
        'speakers': [piston('Left', (0.3, 1.5, 2.6), 20, -20), piston('Right', (0.3, 4.5, 2.6), -20, -20)],
        'zones': [zone('Workbench', 2.5, 3, True), zone('Car hood', 4.8, 3)]},
    'one-bay-single-speaker': {
        'description': 'One-bay garage, one speaker high in the middle of the long wall: a single speaker cannot comb '
                       'with another and is enough',
        'room': room(5.5, 3.5, 2.6, 'furnished'),
        'speakers': [piston('Shelf', (2.75, 0.3, 2.45), 90, -25)],
        'zones': [zone('Workbench', 2.75, 2.8, True)]},
    'three-bay-delayed-fill': three_bay(
        'Three-bay shop with a fill speaker delayed by 20 ms, so that bay 3 hears the main speaker first', delay_ms=20),
    'three-bay-undelayed-fill': three_bay(
        'The same shop without the delay: main and fill comb at the lift in bay 3; a fill needs a delay'),
    'one-bay-bare-drywall': {
        'description': 'The one-bay garage with bare drywall: the aim is right, but the room blurs speech; only '
                       'absorption or a shorter distance helps',
        'room': room(5.5, 3.5, 2.6, 'drywall'),
        'speakers': [piston('Shelf', (2.75, 0.3, 2.45), 90, -25)],
        'zones': [zone('Workbench', 2.75, 2.8, True)]},
    'wide-spacing-center-gap': {
        'description': 'Two narrow horns 9 m apart on a long wall: both work zones are fine, but the floor between '
                       'them is a dead zone',
        'room': room(12, 6, 3, 'furnished'),
        'speakers': [horn('Left', (1.5, 0.3, 2.6), 90, -20, 60, 50, 10),
                     horn('Right', (10.5, 0.3, 2.6), 90, -20, 60, 50, 10)],
        'zones': [zone('Workbench', 1.5, 2.5, True), zone('Lift', 10.5, 2.5)]},
    'narrow-horn-misses-bench': {
        'description': 'A 60 x 40 degree horn looks down the garage while the bench is off to the side: turn the horn, '
                       'do not boost the treble',
        'room': room(7, 6, 2.8, 'furnished'),
        'speakers': [horn('Horn', (0.3, 3.5, 2.4), 0, -10, 60, 40, 12)],
        'zones': [zone('Workbench', 2.2, 0.8, True)]},
    'ceiling-wide-range-falloff': {
        'description': 'Wide-range 200 mm cones in the ceiling facing straight down: the car gets treble, the bench at '
                       'the wall almost none',
        'room': room(7, 6, 2.8, 'furnished'),
        'speakers': [piston('Front', (2, 3, 2.65), 0, -90, 200, 25, 5000),
                     piston('Rear', (5, 3, 2.65), 0, -90, 200, 25, 5000)],
        'zones': [zone('Workbench', 2, 0.8, True), zone('Car hood', 5, 3)]},
    'bookshelf-pair-straight-ahead': {
        'description': 'Bookshelf pair looking straight ahead past an off-center bench in a bare room: two nearly '
                       'equal arrivals comb severely',
        'room': room(7, 6, 2.8, 'drywall'),
        'speakers': [piston('Left', (0.3, 1, 2.2), 0, 0, 165), piston('Right', (0.3, 5, 2.2), 0, 0, 165)],
        'zones': [zone('Workbench', 2.5, 2.6, True)]},
    'head-height-over-bench': {
        'description': 'Speaker at head height right where a person stands at the bench: mount it higher and tilt '
                       'it down',
        'room': room(7, 6, 2.8, 'furnished'),
        'speakers': [piston('Shelf', (2.2, 0.3, 1.9), 90, 0)],
        'zones': [zone('Workbench', 2.2, 0.55, True)]},
}


# ---- plan ----------------------------------------------------------------------------------------
def named(items, name, option):
    """The items of a layout with this name, or a refusal. The advisor strips names and refuses equal ones."""
    found = [item for item in items if isinstance(item.get('name'), str) and item['name'].strip() == name]
    if not found:
        kind = 'zone' if option == 'ear_height' else 'speaker'
        raise advisor.CoverageAdvisorError(f'{flag(option)}: there is no {kind} named {name!r}')
    return found


def make_layout(preset, overrides):
    """(the layout with all replacements, the settings of the floor map); the turns are not made yet."""
    base = copy.deepcopy(PRESETS[preset]) if preset else {'room': {}, 'speakers': [], 'zones': []}
    layout = {name: base[name] for name in advisor.EVALUATE_FIELDS}
    size = {name: overrides[name] for name in advisor.ROOM_FIELDS if name in overrides}
    if 'rt60_s' in size or 'surface_class' in size:
        layout['room'] = {name: value for name, value in layout['room'].items()
                          if name not in ('rt60_s', 'surface_class')}
    layout['room'].update(size)
    for option, name in (('speaker', 'speakers'), ('zone', 'zones')):
        if option in overrides:
            layout[name] = copy.deepcopy(overrides[option])
    missing = [flag(name) for name in ('length_m', 'width_m', 'height_m') if name not in layout['room']]
    missing += [flag(name[:-1]) for name in ('speakers', 'zones') if not layout[name]]
    if missing:
        raise advisor.CoverageAdvisorError(f"the layout is not complete: give --preset NAME or {', '.join(missing)}")
    for option, (field, *_) in SPEAKER_VALUES.items():
        for name, value in overrides.get(option, {}).items():
            for item in named(layout['speakers'], name, option):
                item[field] = value
    for name, value in overrides.get('ear_height', {}).items():
        for item in named(layout['zones'], name, 'ear_height'):
            item['ear_height_m'] = value
    grid = {'grid_x': advisor.DEFAULT_GRID, 'grid_y': advisor.DEFAULT_GRID,
            'listener_height_m': advisor.DEFAULT_LISTENER_M}
    return layout, {name: overrides.get(name, value) for name, value in grid.items()}


def turn(layout, overrides):
    """(the turned layout, the turns as adjustments of the advisor, what they gave). The advisor checks the turns."""
    turns = {}
    for option, (field, *_) in TURNS.items():
        for name, value in overrides.get(option, {}).items():
            named(layout['speakers'], name, option)
            turns.setdefault(name, {'speaker': name})[field] = value
    adjustments = list(turns.values())
    if not adjustments:
        return layout, [], []
    probe = advisor.audit_coverage_plan({**layout, 'adjustments': adjustments})
    if probe['evaluation_verdict'] is None:
        def in_options(found):
            return f"--toe-in or --down-tilt of {adjustments[int(found[1])]['speaker']}: "
        raise advisor.CoverageAdvisorError(re.sub(r'^adjustments\[(\d+)\]\.', in_options, probe['violations'][0]))
    turned, moves = copy.deepcopy(layout), []
    for item in adjustments:
        speaker = named(turned['speakers'], item['speaker'], 'toe_in')[0]
        before = {name: speaker[name] for name in ('azimuth_deg', 'elevation_deg')}
        low, high = advisor.ELEVATION_DEG
        azimuth = math.remainder(speaker['azimuth_deg'] + item.get('toe_in_delta_deg', 0.0), 360.0)
        elevation = min(max(speaker['elevation_deg'] - item.get('downward_tilt_delta_deg', 0.0), low), high)
        speaker.update(azimuth_deg=round(azimuth, 6) + 0.0, elevation_deg=round(elevation, 6) + 0.0)
        moves.append({**item, 'before': before, 'after': {name: speaker[name] for name in before}})
    return turned, adjustments, moves


def audited(plan, verdict):
    """The audit of a plan, and whether it confirms the verdict and every other claim in the plan."""
    report = advisor.audit_coverage_plan(plan)
    checks = {check['name']: check['status'] for check in report['checks']}
    confirmed = (report['evaluation_verdict'] == verdict
                 and all(checks.get(name) == 'pass' for name in ('structure', 'claims', 'eq_cut_only')))
    return {'confirmed': confirmed, 'report': report}


def spread(zones, field):
    values = [item[field] for item in zones]
    return round(max(values) - min(values), 3)


def worst(statuses):
    return max(statuses, key=STATUSES.index)


def build_plan(preset=None, overrides=None):
    """The whole result as plain JSON. CoverageAdvisorError if the advisor refuses an input."""
    overrides = overrides or {}
    start, grid = make_layout(preset, overrides)
    layout, turns, moves = turn(start, overrides)
    map_inputs = {**layout, **grid}
    evaluation, floor = advisor.evaluate_coverage(layout), advisor.build_coverage_map(map_inputs)
    verdict = evaluation['verdict']
    audits = {
        'evaluation': audited(evaluation, verdict),
        'map_layout': audited({**layout, 'claimed': {'inputs': {
            name: floor['inputs'][name] for name in advisor.EVALUATE_FIELDS}, 'verdict': verdict}}, verdict)}
    if turns:
        audits['turned'] = audited({**start, 'adjustments': turns, 'claimed': evaluation}, verdict)
    if evaluation['adjustments']:
        projected = evaluation['projected']['verdict']
        audits['suggestions'] = audited({**layout, 'adjustments': evaluation['adjustments'],
                                         'claimed': {'verdict': projected}}, projected)
    parts = {'evaluation': verdict.upper(), 'map': floor['verdict'].upper(),
             'audits': 'PASS' if all(item['confirmed'] for item in audits.values()) else 'FAIL'}
    status = worst(parts.values())
    notes = [LEVEL_NOTE, 'These are estimates to aim speakers by. Listen and measure afterwards.']
    if evaluation['adjustments']:
        notes.append('The projected verdict is about the zones only. Plan the changed layout to see its floor map.')
    delays = [(item['name'], 'stated', item['delay_ms']) for item in evaluation['inputs']['speakers']]
    delays += [(item['speaker'], 'suggested', item['delay_fill_ms']) for item in evaluation['adjustments']]
    too_long = [f'{name} {value:g} ms ({source})' for name, source, value in delays
                if value is not None and value > MAX_STORED_DELAY_MS]
    if too_long:
        notes.append(f"{DELAY_NOTE} Here: {', '.join(too_long)}.")
    if preset:
        notes.append(VALUES_NOTE)
    if preset and overrides:
        notes.append('The description is that of the preset, without the options.')
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'room_coverage_plan', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'preset': preset,
        'description': PRESETS[preset]['description'] if preset else None, 'status': status,
        'exit_code': int(status == 'FAIL'), 'status_rule': STATUS_RULE, 'status_parts': parts,
        'overrides': copy.deepcopy(overrides), 'inputs': {'evaluate': layout, 'map': copy.deepcopy(map_inputs)},
        'evaluation': evaluation, 'map': floor, 'audits': audits,
        'derived': {
            'status': {'value': status, 'how': STATUS_RULE},
            'zone_direct_spread_db': {'value': spread(evaluation['zones'], 'direct_db'),
                                      'how': 'highest minus lowest evaluation.zones[].direct_db'},
            'zone_spl_spread_db': {'value': spread(evaluation['zones'], 'spl_db'),
                                   'how': 'highest minus lowest evaluation.zones[].spl_db'},
            'turned_speakers': {'value': moves, 'how': 'azimuth_deg plus toe_in_delta_deg, as -180 to 180; '
                                                       'elevation_deg minus downward_tilt_delta_deg, at most vertical; '
                                                       'confirmed by audits.turned'}},
        'notes': notes, 'safety_note': SAFETY_NOTE}


def build_all():
    """The plans of all presets, with the worst status."""
    plans = [build_plan(name) for name in PRESETS]
    status = worst(plan['status'] for plan in plans)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'room_coverage_plans', 'read_only': True, 'applied': False,
            'live_sound_changed': False, 'status': status, 'exit_code': int(status == 'FAIL'), 'plans': plans,
            'notes': [VALUES_NOTE], 'safety_note': SAFETY_NOTE}


# ---- text ----------------------------------------------------------------------------------------
def flag(name):
    return '--' + name.replace('_', '-')


def wrap(text, first='  - ', rest='    '):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def bullets(title, texts):
    return ['', f'{title}:', *(line for text in texts or ['none'] for line in wrap(text))]


def columns(head, rows):
    """A table with text to the left and everything that starts like a number to the right."""
    rows = [[str(cell) for cell in row] for row in rows]
    right = [all(re.match(r'[+-]?\d', row[index]) for row in rows) for index in range(len(head))]
    widths = [max(len(row[index]) for row in (head, *rows)) for index in range(len(head))]
    return ['  ' + '  '.join(cell.rjust(width) if side else cell.ljust(width)
                             for cell, width, side in zip(row, widths, right)).rstrip() for row in (head, *rows)]


def band(view, frequency=advisor.HF_BAND_HZ):
    return next(row for row in view['bands'] if row['center_hz'] == frequency)


def shown(value):
    """The value of an option as it could be typed."""
    if isinstance(value, dict):
        return ', '.join(f'{name}={shown(item)}' for name, item in value.items())
    return f'{value:.10g}' if type(value) is float else str(value)


def override_lines(overrides):
    for option, value in overrides.items():
        if option in ('speaker', 'zone'):
            for item in value:
                yield from wrap(f'{flag(option)} {shown(item)}', '  ', '      ')
        elif isinstance(value, dict):
            yield from (f'  {flag(option)} {name}={shown(item)}' for name, item in value.items())
        else:
            yield f'  {flag(option)} {shown(value)}'


def room_lines(evaluation):
    size, view = evaluation['inputs']['room'], evaluation['room']
    source = {'rt60': 'measured RT60', 'surface_class': f"surface class {size['surface_class']}",
              'assumed': 'nothing stated, bare concrete assumed'}[view['source']]
    row = band(view, 1000)
    return ['', 'Room:', f"  {size['length_m']:g} x {size['width_m']:g} x {size['height_m']:g} m, "
                         f"{view['volume_m3']:g} m3; {source}",
            f"  At 1 kHz: RT60 {row['rt60_s']:.2f} s, room constant {row['room_constant_m2']:.1f} m2"]


def speaker_lines(evaluation):
    rows = []
    for item, view in zip(evaluation['inputs']['speakers'], evaluation['speakers']):
        if item['type'] == 'piston':
            source = (f"{item['woofer_diameter_mm']:g}/{item['tweeter_diameter_mm']:g} mm at "
                      f"{item['crossover_hz']:g} Hz")
        else:
            source = f"{item['horizontal_deg']:g} x {item['vertical_deg']:g} deg"
        rows.append([item['name'], item['type'], *(f'{item[name]:.2f}' for name in ('x_m', 'y_m', 'z_m')),
                     f"{item['azimuth_deg']:.1f}", f"{item['elevation_deg']:.1f}", f"{item['level_db']:.1f}",
                     f"{item['delay_ms']:.2f}", source, f"{band(view)['directivity_index_db']:.1f}",
                     f"{band(view, 1000)['critical_distance_m']:.2f}"])
    return ['', 'Speakers (m, degrees, dB, ms; DI at 4 kHz, Dc = critical distance at 1 kHz):',
            *columns(['speaker', 'type', 'x', 'y', 'z', 'azimuth', 'elevation', 'level', 'delay', 'dispersion', 'DI',
                      'Dc'], rows)]


def zone_lines(plan):
    zones = plan['evaluation']['zones']
    lines = ['', 'Zones (relative dB; * primary; D/R = direct to reverberant):', *columns(
        ['zone', 'direct', 'SPL', '4 kHz off axis', 'D/R', 'C50', 'intelligibility', 'strongest speaker'],
        [[item['name'] + ('*' if item['primary'] else ''), *(f'{item[name]:.1f}' for name in (
            'direct_db', 'spl_db', 'hf_drop_4khz_db', 'direct_to_reverberant_db', 'clarity_c50_db')),
          item['intelligibility'], item['strongest_speaker']] for item in zones])]
    lines.append(f"  Between the zones: direct {plan['derived']['zone_direct_spread_db']['value']:.1f} dB, SPL "
                 f"{plan['derived']['zone_spl_spread_db']['value']:.1f} dB (derived: highest minus lowest)")
    lines += ['', 'Paths (degrees off the axis: total, to the left, upwards):', *columns(
        ['zone', 'speaker', 'distance', 'off axis', 'left', 'up', '4 kHz loss', 'level', 'D/R', 'arrival'],
        [[item['name'], path['speaker'], f"{path['distance_m']:.2f} m",
          *(f'{path[name]:.1f}' for name in ('off_axis_deg', 'horizontal_deg', 'vertical_deg')),
          f"{band(path)['off_axis_db']:.1f}", f"{path['level_db']:.1f}", f"{path['direct_to_reverberant_db']:.1f}",
          f"{path['arrival_ms']:.1f} ms"] for item in zones for path in item['paths']])]
    pairs = [f"{item['name']}: {' and '.join(row['speakers'])} [{row['status']}] arrive "
             f"{row['arrival_difference_ms']:.2f} ms and {row['level_difference_db']:.1f} dB apart, first notch at "
             f"{row['first_notch_hz']:.0f} Hz" for item in zones for row in item['interference']]
    return lines + bullets('Interference', pairs)


def map_lines(floor):
    drawing = itertools.takewhile(lambda line: not line.startswith('Verdict:'),
                                  advisor.format_report('map', floor).split('\n'))
    summary = floor['summary']
    return ['', 'Floor map:', *('  ' + line for line in drawing),
            f"  Dead spots: {summary['dead_spot_count']} of {len(floor['cells'])} cells; hot spots: "
            f"{summary['hot_spot_count']}; median direct level {summary['median_direct_db']:.1f} dB; mean 4 kHz loss "
            f"{summary['mean_hf_drop_4khz_db']:.1f} dB"]


def check_lines(plan):
    lines = ['', 'Checks:']
    for title, report in (('zones', plan['evaluation']), ('map', plan['map'])):
        for check in report['checks']:
            lines += wrap(f"[{check['status'].upper()}] {title}/{check['name']}: {check['message']}", '  ', '      ')
    for name, item in plan['audits'].items():
        lines.append(f"  [{'PASS' if item['confirmed'] else 'FAIL'}] audit/{name}: "
                     f"{'confirmed' if item['confirmed'] else 'NOT confirmed'} by the audit of the advisor")
    return lines


def adjustment_lines(evaluation):
    lines = ['', 'Suggested adjustments (nothing is applied):']
    if not evaluation['adjustments']:
        return [*lines, '  none']
    for item in evaluation['adjustments']:
        parts = [text.format(item[name]) for name, text in (
            ('toe_in_delta_deg', 'toe-in {:+g} deg'), ('downward_tilt_delta_deg', 'down-tilt {:+g} deg'),
            ('mounting_height_m', 'mount at {:g} m'), ('delay_fill_ms', 'set the delay to {:g} ms'))
            if item[name] is not None]
        lines += wrap(f"{item['speaker']}: {', '.join(parts)} ({'; '.join(item['reasons'])})")
    after = evaluation['projected']
    return lines + wrap(
        f"Projected verdict of the zones with all of them: {after['verdict'].upper()}; worst 4 kHz loss "
        f"{after['worst_hf_drop_after_db']:.1f} instead of {after['worst_hf_drop_before_db']:.1f} dB, combing pairs "
        f"{after['interference_after']} instead of {after['interference_before']}", '  ', '    ')


def render_text(plan):
    evaluation, floor, parts = plan['evaluation'], plan['map'], plan['status_parts']
    lines = ['Room coverage plan. Read-only: nothing is changed and no sound is played.', '']
    if plan['preset']:
        lines += [f"Preset: {plan['preset']} (illustrative example values)", *wrap(plan['description'], '  ', '  ')]
    else:
        lines.append('Preset: none, only the layout given by options')
    if plan['overrides']:
        lines += ['Changed by options:' if plan['preset'] else 'Options:', *override_lines(plan['overrides'])]
    lines += [*room_lines(evaluation), *speaker_lines(evaluation), *zone_lines(plan), *map_lines(floor),
              *check_lines(plan)]
    for title, name in (('Violations', 'violations'), ('Warnings', 'warnings'), ('Recommendations', 'recommendations')):
        lines += bullets(title, list(dict.fromkeys([*evaluation[name], *floor[name]])))
    lines += [*adjustment_lines(evaluation), *bullets('Notes', plan['notes']), '',
              *wrap(f"Safety: {plan['safety_note']}", '', '  '), '',
              f"OVERALL STATUS: {plan['status']} (zones {parts['evaluation']}, floor map {parts['map']}, audits "
              f"{parts['audits']})"]
    return '\n'.join(lines)


def render_all(result):
    lines = []
    for plan in result['plans']:
        lines += [render_text(plan), '', '-----', '']
    lines += ['All presets:', *(f"  [{plan['status']}] {plan['preset']}" for plan in result['plans'])]
    return '\n'.join([*lines, '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    plans = [build_plan(name) for name in PRESETS]
    if as_json:
        return as_json_text({'schema_version': SCHEMA_VERSION, 'illustrative_values': True, 'presets': [
            {'preset': plan['preset'], 'status': plan['status'], 'description': plan['description'],
             'inputs': plan['inputs']} for plan in plans]})
    width = max(map(len, PRESETS))
    return '\n'.join(['Presets (illustrative, made-up example values, not measurements):',
                      *(f"  {plan['preset']:<{width}}  {plan['status']}  {plan['description']}" for plan in plans)])


# ---- command line --------------------------------------------------------------------------------
def short(text):
    return repr(text if len(text) <= 40 else text[:40] + '...')


def number(text):
    """An argparse type: a finite decimal number. Its range is up to the advisor."""
    if re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text) and math.isfinite(float(text)):
        return float(text) + 0.0                    # no -0.0
    raise argparse.ArgumentTypeError(f'{short(text)} is not a finite number')


def whole(text):
    if not re.fullmatch(r'[+-]?[0-9]{1,9}', text):
        raise argparse.ArgumentTypeError(f'{short(text)} is not a whole number')
    return int(text)


def assignment(text):
    """An argparse type for NAME=NUMBER; the name can have a = in it."""
    name, equals, value = text.rpartition('=')
    if not equals or not name.strip():
        raise argparse.ArgumentTypeError(f'{short(text)} is not NAME=NUMBER')
    return name.strip(), number(value.strip())


def unique(pairs):
    """A dict of the pairs, whose keys must differ."""
    found = {}
    for key, value in pairs:
        if key in found:
            raise argparse.ArgumentTypeError(f'{short(key)} is given twice')
        found[key] = value
    return found


def no_constant(name):
    raise argparse.ArgumentTypeError(f'{name} is not a finite number')


def spec(keys):
    """An argparse type for a SPEC: key=value pairs or a JSON object, as a payload that the advisor checks."""
    def value_of(key, text):
        if key in ('name', 'type'):
            return text
        if key == 'primary':
            if text not in ('true', 'false'):
                raise argparse.ArgumentTypeError('primary must be true or false')
            return text == 'true'
        return number(text)

    def parse(text):
        if text.lstrip().startswith('{'):
            try:
                pairs = json.loads(text, object_pairs_hook=unique, parse_constant=no_constant).items()
            except (ValueError, RecursionError):
                raise argparse.ArgumentTypeError(f'{short(text)} is not a JSON object') from None
        else:
            pairs = []
            for part in text.split(','):
                key, equals, value = (piece.strip() for piece in part.partition('='))
                if not (key and equals and value):
                    raise argparse.ArgumentTypeError(f'{short(part)} is not key=value')
                pairs.append((key, value))
            pairs = [(key, value_of(key, value)) if key in allowed else (key, value) for key, value in pairs]
        unknown = [key for key, _ in pairs if key not in allowed]
        if unknown:
            raise argparse.ArgumentTypeError(f"{short(unknown[0])} is unknown; allowed: {', '.join(preferred)}")
        for key, value in pairs:                    # only JSON has these; nesting could be too deep to copy
            if isinstance(value, (list, dict)):
                raise argparse.ArgumentTypeError(f'{key}: must be a single value, not a list or object')
        return unique((keys.get(key, key), value) for key, value in pairs)

    fields = advisor.SPEAKER_FIELDS if keys is SPEAKER_KEYS else advisor.ZONE_FIELDS
    names = {field: key for key, field in keys.items()}
    preferred = [names.get(field, field) for field in fields]
    allowed = {*preferred, *fields}
    return parse


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        text = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {text}\n')


def make_parser():
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [layout options] [--json] | --all | --list-presets',
        description='Plan where garage speakers point and how even the sound is. Read-only: plays no sound, writes no\n'
                    'file, applies nothing. Levels are relative, not absolute SPL.',
        epilog='A SPEC is key=value pairs separated by commas, or a JSON object with the same keys:\n'
               '  --speaker name=Left,type=piston,x=0.3,y=1,z=2.2,azimuth=0,elevation=-15,woofer=165,tweeter=25,'
               'crossover=2500\n'
               '  --speaker name=Horn,type=horn,x=0.3,y=3,z=2.4,azimuth=0,elevation=-20,horizontal=90,vertical=60,'
               'di=8\n'
               '  --zone name=Workbench,x=2.5,y=2.6,ear=1.6,primary=true\n\n'
               'presets (illustrative example values): ' + ', '.join(PRESETS)
               + '\n\nexit status: 0 = PASS or WARN, 1 = FAIL, 2 = invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME', help='the layout to start from, see below')
    start.add_argument('--all', action='store_true', help='plan every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('table', 'json'), help='output format (default: table)')

    # Without a default, only the options that were given are in the result.
    size = parser.add_argument_group('room')
    for name, text in ROOM_NUMBERS.items():
        size.add_argument(flag(name), type=number, metavar=name[-1].upper(), default=argparse.SUPPRESS, help=text)
    size.add_argument('--surface-class', metavar='NAME', default=argparse.SUPPRESS,
                      help=f"{', '.join(advisor.SURFACE_CLASSES)}; instead of a measured RT60")
    things = parser.add_argument_group('speakers and zones, all repeatable')
    things.add_argument('--speaker', type=spec(SPEAKER_KEYS), action='append', metavar='SPEC',
                        default=argparse.SUPPRESS, help='a speaker; replaces all speakers of the preset')
    things.add_argument('--zone', type=spec(ZONE_KEYS), action='append', metavar='SPEC', default=argparse.SUPPRESS,
                        help='a work zone; replaces all zones of the preset')
    for name, (_, unit, text) in {**SPEAKER_VALUES, **TURNS}.items():
        things.add_argument(flag(name), type=assignment, action='append', metavar=f'SPEAKER={unit}',
                            default=argparse.SUPPRESS, help=text)
    things.add_argument('--ear-height', type=assignment, action='append', metavar='ZONE=M', default=argparse.SUPPRESS,
                        help='new height of the ears in a zone')
    grid = parser.add_argument_group('floor map')
    for name, text in GRID_WHOLE.items():
        grid.add_argument(flag(name), type=whole, metavar='N', default=argparse.SUPPRESS,
                          help=f'{text} (default: {advisor.DEFAULT_GRID})')
    grid.add_argument('--listener-height-m', type=number, metavar='M', default=argparse.SUPPRESS,
                      help=f'height of the ears on the map (default: {advisor.DEFAULT_LISTENER_M:g})')
    return parser


def emit(text: str) -> None:
    """Print to stdout. A closed pipe, such as "| head", keeps the exit status and gives no traceback."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())   # what is still buffered goes there when Python exits
        finally:
            os.close(devnull)


def main(argv=None):
    parser = make_parser()
    overrides = vars(parser.parse_args(argv))
    preset, every, listing, json_flag, output = (
        overrides.pop(name) for name in ('preset', 'all', 'list_presets', 'json', 'format'))
    if json_flag and output == 'table':
        parser.error('--json: does not go with --format table')
    as_json = json_flag or output == 'json'
    overrides = {name: overrides[name] for name in OPTIONS if name in overrides}
    if every or listing:
        if overrides:
            parser.error(f"{flag(next(iter(overrides)))}: cannot be combined with "
                         f"{'--all' if every else '--list-presets'}")
        if listing:
            emit(list_presets(as_json))
            return 0
        result = build_all()
        emit(as_json_text(result) if as_json else render_all(result))
        return result['exit_code']
    for option in (*SPEAKER_VALUES, *TURNS, 'ear_height'):
        if option in overrides:
            try:
                overrides[option] = unique(overrides[option])
            except argparse.ArgumentTypeError as error:
                parser.error(f'{flag(option)}: {error}')
    try:
        plan = build_plan(preset, overrides)
    except advisor.CoverageAdvisorError as error:
        parser.error(error.message)                     # exits with 2
    emit(as_json_text(plan) if as_json else render_text(plan))
    return plan['exit_code']


if __name__ == '__main__':
    sys.stdout.reconfigure(errors='backslashreplace')   # a name that the terminal cannot show is no crash
    sys.exit(main())
