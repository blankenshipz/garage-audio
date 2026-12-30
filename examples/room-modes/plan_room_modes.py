#!/usr/bin/env python3
"""Plan around the standing waves (room modes) of a rectangular garage: clusters, seat, subwoofer and careful cuts.

Read-only and standard library only: nothing uses the network, plays sound, reads or writes a file or applies a setting.

  python3 examples/room-modes/plan_room_modes.py
  python3 examples/room-modes/plan_room_modes.py --preset square-two-bay-concrete-fail
  python3 examples/room-modes/plan_room_modes.py --preset half-length-bench-null-fail --listener-x-frac 0.38 --json
  python3 examples/room-modes/plan_room_modes.py --length-m 7 --width-m 5 --height-m 2.8 --temperature-c -5
  python3 examples/room-modes/plan_room_modes.py --all

The modes, the ratios, the Bonello check and the Schroeder frequency come from garage_audio.room_acoustics, the speed of
sound from garage_audio.sbir_reflection_advisor and the seat limits from garage_audio.placement_advisor.

  * Modes: f = c/2 * sqrt((nx/L)^2 + (ny/W)^2 + (nz/H)^2), with c = 331.3 * sqrt(1 + T/273.15) m/s.
  * Schroeder frequency: 2000 * sqrt(RT60 / volume). Only modes up to it are judged; above it they overlap.
    --max-freq-hz changes which modes are listed, never the verdict.
  * Pressure of the axial mode n at the fraction x of its dimension: |cos(n * pi * x)|, 1 at a wall and 0 in a null.

FAIL:
  * a length mode and a width mode, both of the 1st or 2nd order, are within 5 %: the floor plan is about square or
    about twice as long as wide;
  * the listener is at 47 to 53 % of the length, in the null of the first length mode.
WARN:
  * any other two axial modes of different dimensions are within 5 %;
  * the mode count falls from one 1/3-octave band to the next (Bonello);
  * the proportions are outside the approximate Bolt area;
  * the air temperature moves every mode by 3 % or more against 20 C, which is below about 3 C or above about 37 C;
  * the listener is at 47 to 53 % of the width, in the null of the first width mode (the usual centred stereo seat);
  * the listener is less than 0.5 m from a wall;
  * the subwoofer is in a corner: length, width and height fraction are all within 0.1 of 0 or 1.
PASS: everything else. The worst finding decides.

How the inputs are put together:
  * without any option the plan is that of the preset two-and-half-bay-insulated-pass;
  * with --preset, every value option replaces that one value of the preset and the others stay;
  * with value options and no --preset, only these values are judged. This takes the length, width and height;
  * --all plans every preset. The worst status decides, and value options are refused.
A position that is not given is listed as not judged and never counts as passed.

The equalizer part is a candidate and strictly cut-only. A null is never boosted: move the seat or the subwoofer, or
use more than one subwoofer.

The presets are ILLUSTRATIVE EXAMPLE VALUES and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import placement_advisor, room_acoustics  # noqa: E402
from garage_audio import sbir_reflection_advisor as sbir  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
SEVERITIES = ('PASS', 'WARN', 'FAIL')
DEFAULT_PRESET = 'two-and-half-bay-insulated-pass'
VALUES_NOTE = 'The presets are illustrative example values, not measurements. Replace them with your own.'
SAFETY_NOTE = ('Advice only: nothing was applied, played or recorded. Never boost a null: move the seat or the '
               'subwoofer, or use more than one subwoofer. Measure before and after every change.')

REFERENCE_TEMPERATURE_C = 20.0
DEFAULTS = {'rt60_s': room_acoustics.DEFAULT_RT60_S, 'temperature_c': REFERENCE_TEMPERATURE_C}
DEFAULT_EAR_HEIGHT_M, DEFAULT_SUB_Z_FRAC = 1.2, 0.0
CENTRE_NULL = placement_advisor.CENTRE_NULL             # 0.47 to 0.53 of the length or width
WALL_BUILDUP_M = placement_advisor.WALL_BUILDUP_M
BEST_SEAT = placement_advisor.BEST_SEAT                 # the 38 % rule
LOW_ORDER = 2                                           # up to this order a length and width coincidence fails
CORNER_FRACTION = 0.10                                  # this near a wall the first mode still has 95 % pressure
SHIFT_PCT = 3.0

# Candidate cuts: how deep for one, two, or three and more modes in one place, and where they make sense.
CUT_DB = {1: -3.0, 2: -4.5, 3: -6.0}
CUT_RANGE_HZ, CUT_Q, MAX_CUTS = (20.0, 200.0), (3.0, 8.0), 5
CLOSE = room_acoustics.CLOSE
ANTINODE, NODE = 0.7, 0.3                               # pressure: loud from here up, hardly there below

# Name: (lowest, highest, unit, help). The option has the same name.
ROOM_LIMITS = {
    'length_m': (*room_acoustics.ROOM_M, 'm', 'room length, from the front wall behind the speakers to the rear wall'),
    'width_m': (*room_acoustics.ROOM_M, 'm', 'room width'),
    'height_m': (*room_acoustics.ROOM_M, 'm', 'room height'),
    'rt60_s': (*room_acoustics.RT60_S, 's', f"reverberation time (default: {DEFAULTS['rt60_s']:g})"),
    'temperature_c': (*sbir.LIMITS['temperature_c'][:2], 'C',
                      f"air temperature (default: {DEFAULTS['temperature_c']:g})")}
POSITION_LIMITS = {
    'listener_x_frac': (0.0, 1.0, 'of the length', 'listener, from the front wall'),
    'listener_y_frac': (0.0, 1.0, 'of the width', 'listener, from the left wall'),
    'listener_z_m': (0.0, room_acoustics.ROOM_M[1], 'm',
                     f'ear height, at most the room height (default: {DEFAULT_EAR_HEIGHT_M:g})'),
    'sub_x_frac': (0.0, 1.0, 'of the length', 'subwoofer, from the front wall'),
    'sub_y_frac': (0.0, 1.0, 'of the width', 'subwoofer, from the left wall'),
    'sub_z_frac': (0.0, 1.0, 'of the height', 'subwoofer, from the floor (default: 0, on the floor)')}
LIST_LIMITS = {
    'max_freq_hz': (*room_acoustics.MAX_FREQ_HZ, 'Hz', 'list the modes up to here (default: Schroeder frequency)')}
LIMITS = {**ROOM_LIMITS, **POSITION_LIMITS, **LIST_LIMITS}
OPTIONS = {name: '--' + name.replace('_', '-') for name in LIMITS}
ROOM = ('length_m', 'width_m', 'height_m')
AXES = room_acoustics.DIMENSIONS

# Illustrative example values, not measurements.
_SHOP = {'length_m': 7.4, 'width_m': 5.2, 'height_m': 3.2, 'rt60_s': 0.3, 'temperature_c': 20.0,
         'listener_x_frac': 0.38, 'listener_y_frac': 0.42, 'listener_z_m': 1.2, 'sub_x_frac': 0.0, 'sub_y_frac': 0.25}
PRESETS = {
    'two-and-half-bay-insulated-pass': {
        'description': 'well-proportioned, insulated 2.5-bay shop with the seat at 38% of the length', **_SHOP},
    'tall-workshop-side-sub-pass': {
        'description': 'slightly larger and taller workshop with the subwoofer at the side wall', **_SHOP,
        'length_m': 7.6, 'width_m': 5.4, 'height_m': 3.4, 'rt60_s': 0.35, 'sub_x_frac': 0.25, 'sub_y_frac': 0.0},
    'square-two-bay-concrete-fail': {
        'description': 'bare square 2-bay concrete garage: length, width and height modes all coincide', **_SHOP,
        'length_m': 6.0, 'width_m': 6.0, 'height_m': 3.0, 'rt60_s': 1.2, 'sub_y_frac': 0.0},
    'double-length-bay-fail': {
        'description': 'bay twice as long as wide: every second length mode meets a width mode', **_SHOP,
        'length_m': 8.0, 'width_m': 4.0, 'height_m': 2.7, 'rt60_s': 0.8},
    'half-length-bench-null-fail': {
        'description': 'the good 2.5-bay shop with the workbench seat in the middle of the length', **_SHOP,
        'listener_x_frac': 0.5},
    'cold-winter-shop-warn': {
        'description': 'the good 2.5-bay shop in winter at -10 C: every mode is lower than in the measurement at 20 C',
        **_SHOP, 'temperature_c': -10.0},
    'hot-summer-shop-warn': {
        'description': 'the good 2.5-bay shop on a hot day at 40 C: every mode is higher', **_SHOP,
        'temperature_c': 40.0},
    'narrow-tandem-bay-warn': {
        'description': 'narrow 1-car tandem bay: long and thin, with close axial modes', **_SHOP,
        'length_m': 9.5, 'width_m': 3.2, 'height_m': 2.6, 'rt60_s': 0.6},
    'three-car-garage-warn': {
        'description': 'wide 3-car garage with a ceiling that is low for its size', **_SHOP,
        'length_m': 9.0, 'width_m': 6.5, 'height_m': 3.0, 'rt60_s': 0.9},
    'corner-sub-shop-warn': {
        'description': 'the good 2.5-bay shop with the subwoofer in the front left corner', **_SHOP,
        'sub_x_frac': 0.02, 'sub_y_frac': 0.03},
}


class PlanError(ValueError):
    """An invalid value. The message starts with the name of the parameter."""


# ---- acoustics -----------------------------------------------------------------------------------
def speed_of_sound(temperature_c):
    """The speed of sound in m/s, refused where the mode analysis does not accept it."""
    speed = sbir.speed_of_sound(temperature_c)
    low, high = room_acoustics.SPEED_MPS
    if not low <= speed <= high:
        raise PlanError(f'temperature_c: gives a speed of sound of {speed:.1f} m/s, not from {low:g} to {high:g} m/s')
    return speed


def mode_frequency_hz(room, indices, speed):
    """c/2 * sqrt((nx/L)^2 + (ny/W)^2 + (nz/H)^2)."""
    return speed / 2 * math.hypot(*(index / size for index, size in zip(indices, room, strict=True)))


def schroeder_hz(room, rt60_s):
    return 2000 * math.sqrt(rt60_s / math.prod(room))


def axial_pressure(order, fraction):
    """The share of the highest pressure of an axial mode: 1 at a wall (antinode), 0 in a null (node)."""
    return abs(math.cos(order * math.pi * fraction))


def in_centre_null(fraction):
    return CENTRE_NULL[0] <= fraction <= CENTRE_NULL[1]


def in_corner(fractions):
    """Whether every fraction is near 0 or 1."""
    return all(min(fraction, 1 - fraction) <= CORNER_FRACTION for fraction in fractions)


# ---- inputs --------------------------------------------------------------------------------------
def validate(values):
    """The values with the defaults, in a fixed order, or PlanError."""
    for name, value in values.items():
        if name not in LIMITS:
            raise PlanError(f'{name}: is not a known value')
        low, high, unit, _ = LIMITS[name]
        if type(value) not in (int, float) or not low <= value <= high:             # also NaN and infinities
            raise PlanError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}')
    missing = [name for name in ROOM if name not in values]
    if missing:
        raise PlanError(f"{', '.join(missing)}: required, unless a preset is given")
    merged = {**DEFAULTS, **values}
    if any(name.startswith('listener') for name in values):
        merged.setdefault('listener_z_m', DEFAULT_EAR_HEIGHT_M)
        if merged['listener_z_m'] > merged['height_m']:
            raise PlanError(f"listener_z_m: {merged['listener_z_m']:g} m is above the ceiling at "
                            f"{merged['height_m']:g} m")
    if any(name.startswith('sub') for name in values):
        merged.setdefault('sub_z_frac', DEFAULT_SUB_Z_FRAC)
    return {name: float(merged[name]) for name in LIMITS if name in merged}


def positions(inputs):
    """The fractions of the listener and the subwoofer along each dimension; None where nothing is given."""
    ear = inputs.get('listener_z_m')
    listener = (inputs.get('listener_x_frac'), inputs.get('listener_y_frac'),
                None if ear is None else ear / inputs['height_m'])
    sub = (inputs.get('sub_x_frac'), inputs.get('sub_y_frac'), inputs.get('sub_z_frac'))
    return {'listener': dict(zip(AXES, listener)), 'sub': dict(zip(AXES, sub))}


# ---- modes ---------------------------------------------------------------------------------------
def axial_table(modes, places):
    """The axial modes with their pressure at the listener and the subwoofer."""
    table = []
    for mode in modes:
        if mode['kind'] != 'axial':
            continue
        axis, order = mode['axis'], sum(mode['indices'])
        listener, sub = (None if places[who][axis] is None else round(axial_pressure(order, places[who][axis]), 3)
                         for who in ('listener', 'sub'))
        table.append({'label': mode['label'], 'axis': axis, 'order': order, 'frequency_hz': mode['frequency_hz'],
                      'listener_pressure': listener, 'sub_pressure': sub})
    return table


def clusters_below(analysis, limit_hz):
    """The pairs of close axial modes of different dimensions, both up to the limit."""
    return [{'modes': pair['modes'], 'axes': pair['axes'], 'frequencies_hz': pair['frequencies_hz'],
             'difference_pct': pair['difference_pct'], 'coincident': pair['coincident']}
            for pair in analysis['axial_clusters'] if max(pair['frequencies_hz']) <= limit_hz]


def is_floor_plan_cluster(pair):
    """A length and a width mode, both of low order: the floor plan is about square or 2 : 1."""
    orders = [sum(int(index) for index in label.strip('()').split(',')) for label in pair['modes']]
    return set(pair['axes']) == {'length', 'width'} and max(orders) <= LOW_ORDER


# ---- candidate cuts ------------------------------------------------------------------------------
def assert_cut_only(cuts):
    """Return the cuts, or raise AssertionError. Written out, because ``python -O`` removes assert statements."""
    for cut in cuts:
        if cut['type'] != 'Peaking' or not cut['gain_db'] <= 0.0:
            raise AssertionError(f'not a cut: {cut}')
    return cuts


def suggest_cuts(axial, rt60_s):
    """(cuts, reasons for no cut) for probable peaks.

    These are close modes of several dimensions, or one mode that is loud at the seat and the subwoofer. A mode in
    a null of the seat or the subwoofer makes no peak there and is left alone. An unknown pressure counts as loud
    for a cluster, but never alone.
    """
    groups = []
    for mode in axial:
        if not CUT_RANGE_HZ[0] <= mode['frequency_hz'] <= CUT_RANGE_HZ[1]:
            continue
        if groups and mode['frequency_hz'] <= groups[-1][0]['frequency_hz'] * (1 + CLOSE):
            groups[-1].append(mode)
        else:
            groups.append([mode])
    cuts, skipped = [], []
    for group in groups:
        known = [[mode[key] for key in ('listener_pressure', 'sub_pressure') if mode[key] is not None]
                 for mode in group]
        heard = [mode for mode, values in zip(group, known) if min(values, default=1.0) >= NODE]
        loud = [mode for mode, values in zip(group, known) if len(values) == 2 and min(values) >= ANTINODE]
        if len({mode['axis'] for mode in heard}) > 1:
            chosen, reason = heard, 'close axial modes of different dimensions'
        elif loud:
            chosen, reason = loud[:1], 'seat and subwoofer are both near an antinode'
        else:
            if len({mode['axis'] for mode in group}) > 1:
                skipped.append(f"{' and '.join(mode['label'] for mode in group)} near {group[0]['frequency_hz']:.1f} "
                               'Hz: too many of these modes are in a null of the seat or the subwoofer for a peak')
            continue
        freq = sum(mode['frequency_hz'] for mode in chosen) / len(chosen)
        cuts.append({'type': 'Peaking', 'freq_hz': round(freq, 1),
                     # A mode is about 2.2 / RT60 wide.
                     'q': round(min(max(freq * rt60_s / 2.2, CUT_Q[0]), CUT_Q[1]), 1),
                     'gain_db': CUT_DB[min(len(chosen), max(CUT_DB))],
                     'modes': [mode['label'] for mode in chosen], 'reason': reason})
    kept = sorted(cuts, key=lambda cut: (cut['gain_db'], cut['freq_hz']))[:MAX_CUTS]
    if len(cuts) > len(kept):
        skipped.append(f'{len(cuts) - len(kept)} weaker or higher candidates: at most {MAX_CUTS} cuts are suggested')
    return assert_cut_only(sorted(kept, key=lambda cut: cut['freq_hz'])), skipped


def camilladsp_yaml(cuts, temperature_c):
    """The cuts as CamillaDSP filters, written as text."""
    lines = ['# CANDIDATE ONLY: advice, not applied and not measured. Strictly cut-only, never boost a null.',
             f'# Predicted for {temperature_c:g} C. Measure first, and keep only the cuts where there is a real peak.']
    if not cuts:
        return '\n'.join([*lines, 'filters: {}']) + '\n'
    lines.append('filters:')
    for number, cut in enumerate(assert_cut_only(cuts), 1):
        lines += [f'  room_mode_cut_{number}:', f"    # {', '.join(cut['modes'])}: {cut['reason']}",
                  '    type: Biquad', '    parameters:', f"      type: {cut['type']}",
                  f"      freq: {cut['freq_hz']:.1f}", f"      q: {cut['q']:.1f}", f"      gain: {cut['gain_db']:.1f}"]
    return '\n'.join(lines) + '\n'


# ---- judgement -----------------------------------------------------------------------------------
def _pair_text(pair):
    first, second = pair['frequencies_hz']
    where = f'{first:.1f} Hz' if pair['coincident'] else f'{first:.1f} and {second:.1f} Hz'
    return f"{pair['modes'][0]} and {pair['modes'][1]} at {where}"


def _pairs_text(pairs, shown=3):
    more = f' and {len(pairs) - shown} more' if len(pairs) > shown else ''
    return ', '.join(map(_pair_text, pairs[:shown])) + more


def judge(inputs, analysis, clusters, places, shift_pct):
    """(findings, not judged)."""
    findings, open_points = [], []

    def add(severity, code, message, recommendation=None):
        findings.append({'severity': severity, 'code': code, 'message': message, 'recommendation': recommendation})

    floor_plan = [pair for pair in clusters if is_floor_plan_cluster(pair)]
    others = [pair for pair in clusters if pair not in floor_plan]
    if floor_plan:
        add('FAIL', 'FLOOR_PLAN_COINCIDENCE',
            f'Low length and width modes coincide: {_pairs_text(floor_plan)}. Expect one strong boom and deep nulls.',
            'Change the proportions with a partition or a deep bass trap wall, or use two subwoofers at the midpoints '
            'of opposite walls, and add bass absorption.')
    if others:
        add('WARN', 'CLOSE_AXIAL_MODES', f'Axial modes of different dimensions are within 5%: {_pairs_text(others)}.',
            'Expect peaks there. Try other subwoofer and seat positions, then bass absorption, and cut last.')
    if not clusters:
        add('PASS', 'AXIAL_SPREAD', 'No axial modes of different dimensions are within 5% of each other.')

    bonello = analysis['bonello']
    if bonello['passes'] is None:
        open_points.append('Bonello check: fewer than two whole 1/3-octave bands lie below the Schroeder frequency')
    elif bonello['passes']:
        add('PASS', 'BONELLO', 'The mode count never falls from one 1/3-octave band to the next.')
    else:
        bands = ', '.join(f"{band['center_hz']:g} Hz" for band in bonello['failing_bands'])
        add('WARN', 'BONELLO', f'The mode count falls from one 1/3-octave band to the next at {bands}.',
            'The bass is uneven from note to note. Two or more subwoofers and bass absorption even it out.')

    ratios = analysis['ratios']
    proportion = f"1 : {ratios['middle_to_smallest']:.2f} : {ratios['largest_to_smallest']:.2f}"
    if ratios['in_bolt_area']:
        add('PASS', 'PROPORTIONS', f'{proportion} is inside the approximate Bolt area.')
    else:
        add('WARN', 'PROPORTIONS', f'{proportion} is outside the approximate Bolt area.',
            'The lowest modes are spread unevenly. Rely on placement and absorption more than on the equalizer.')

    if abs(shift_pct) >= SHIFT_PCT:
        add('WARN', 'TEMPERATURE_SHIFT',
            f"At {inputs['temperature_c']:g} C every mode is {abs(shift_pct):.1f}% "
            f"{'lower' if shift_pct < 0 else 'higher'} than at {REFERENCE_TEMPERATURE_C:g} C.",
            'Narrow cuts tuned at another temperature miss the peaks. Measure at the temperature of use, or use '
            'separate profiles for winter and summer.')
    else:
        add('PASS', 'TEMPERATURE_SHIFT',
            f'The temperature moves the modes by {abs(shift_pct):.1f}% against {REFERENCE_TEMPERATURE_C:g} C.')

    sizes = dict(zip(AXES, (inputs[name] for name in ROOM)))
    given = {axis: places['listener'][axis] for axis in AXES[:2] if places['listener'][axis] is not None}
    problems = len(findings)
    for axis, fraction in given.items():
        if in_centre_null(fraction):
            if axis == 'length':
                target = f'Move the seat to about {BEST_SEAT * sizes[axis]:.2f} m from the front wall (the 38% rule).'
            else:
                target = 'Move the seat a little off the centre line, or accept this null for a symmetric stereo seat.'
            # The length null is a deep loss of bass at the seat. The width null is the usual centred stereo seat,
            # which placement_advisor only penalizes a little, so it is a warning.
            add('FAIL' if axis == 'length' else 'WARN', f'LISTENER_{axis.upper()}_NULL',
                f'The listener is at {100 * fraction:.0f}% of the {axis}, in the null of the first {axis} mode.',
                f'{target} Never boost this null.')
        distance = min(fraction, 1 - fraction) * sizes[axis]
        if distance < WALL_BUILDUP_M:
            add('WARN', f'LISTENER_{axis.upper()}_WALL',
                f'The listener is {distance:.2f} m from a wall along the {axis}, where every {axis} mode is loudest.',
                f'Keep the ears at least {WALL_BUILDUP_M:g} m from the walls.')
    if given and len(findings) == problems:
        add('PASS', 'LISTENER_POSITION',
            f"Along the {' and the '.join(given)} the listener is outside the centre null and away from the walls.")
    open_points += [f'{OPTIONS[f"listener_{letter}_frac"]}: listener along the {axis}'
                    for axis, letter in zip(AXES, 'xy') if axis not in given]

    sub = places['sub']
    if sub['length'] is None or sub['width'] is None:
        open_points += [f'{OPTIONS[f"sub_{letter}_frac"]}: subwoofer along the {axis}'
                        for axis, letter in zip(AXES, 'xy') if sub[axis] is None]
    elif in_corner(sub.values()):
        worse = ' This is worse here, because close axial modes add up.' if clusters else ''
        add('WARN', 'SUB_CORNER', f'The subwoofer is in a corner and excites every mode strongly.{worse}',
            'Try it about a quarter along a wall, or use two at the midpoints of opposite walls. In a corner, cut the '
            'measured peaks.')
    else:
        add('PASS', 'SUB_POSITION', 'The subwoofer is not in a corner.')
    return findings, open_points


def build_plan(preset=None, overrides=None):
    """The whole result as plain JSON. Without a preset only the overrides are judged."""
    overrides = dict(overrides or {})
    if preset is not None and preset not in PRESETS:
        raise PlanError(f'preset: {preset!r} is unknown')
    start = {} if preset is None else PRESETS[preset]
    inputs = validate({**{name: value for name, value in start.items() if name != 'description'}, **overrides})
    room = [inputs[name] for name in ROOM]
    rt60, speed = inputs['rt60_s'], speed_of_sound(inputs['temperature_c'])
    schroeder = schroeder_hz(room, rt60)
    low, high = room_acoustics.MAX_FREQ_HZ
    analysis = room_acoustics.analyze_room_modes(*room, max_freq_hz=min(max(schroeder, low), high),
                                                 speed_of_sound_mps=speed, rt60_s=rt60)
    if schroeder < low:                             # the analysis went further than the modes that are judged
        analysis['bonello'] = {'passes': None, 'bands': [], 'failing_bands': []}
    judged = [mode for mode in analysis['modes'] if mode['frequency_hz'] <= schroeder]
    listed, truncated = judged, analysis['modes_truncated']
    if 'max_freq_hz' in inputs:
        listing = room_acoustics.analyze_room_modes(*room, max_freq_hz=inputs['max_freq_hz'], speed_of_sound_mps=speed,
                                                    rt60_s=rt60)
        listed, truncated = listing['modes'], listing['modes_truncated']
    places = positions(inputs)
    clusters = clusters_below(analysis, schroeder)
    shift = 100 * (speed / sbir.speed_of_sound(REFERENCE_TEMPERATURE_C) - 1)
    findings, not_judged = judge(inputs, analysis, clusters, places, shift)
    cuts, skipped = suggest_cuts(axial_table(judged, places), rt60)
    status = max((item['severity'] for item in findings), key=SEVERITIES.index)

    assumptions = ['The room is a rigid, empty box. Open doors, vehicles, shelves and light walls shift '
                   'and damp modes.']
    if preset is None:
        assumptions += [f'{OPTIONS[name]} was not given: {value:g} {LIMITS[name][2]}'
                        for name, value in DEFAULTS.items() if name not in overrides]
    if schroeder > high:
        assumptions.append(f'Modes above {high:g} Hz are not judged, although the Schroeder frequency is higher.')
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'room_mode_plan', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'status': status, 'exit_code': int(status == 'FAIL'),
        'preset': preset, 'preset_description': start.get('description'), 'overrides': overrides, 'inputs': inputs,
        'speed_of_sound_mps': round(speed, 2), 'mode_shift_vs_20c_pct': round(shift, 2) + 0.0,
        'volume_m3': analysis['volume_m3'], 'schroeder_hz': round(schroeder, 2),
        'ratios': analysis['ratios'], 'bonello': analysis['bonello'], 'axial_clusters': clusters,
        'degenerate_modes': [item for item in analysis['degenerate_modes'] if item['frequency_hz'] <= schroeder],
        'position_fractions': places, 'listed_up_to_hz': inputs.get('max_freq_hz', round(min(schroeder, high), 2)),
        'modes_truncated': truncated, 'modes': listed, 'axial_modes': axial_table(listed, places),
        'findings': findings,
        'recommendations': [item['recommendation'] for item in findings if item['recommendation']],
        'not_judged': not_judged, 'cut_candidates': cuts, 'cuts_skipped': skipped,
        'camilladsp_yaml': camilladsp_yaml(cuts, inputs['temperature_c']), 'assumptions': assumptions,
        'safety_note': SAFETY_NOTE, 'values_note': VALUES_NOTE}


def build_all():
    """The plans of all presets, with the worst status."""
    plans = [build_plan(name) for name in PRESETS]
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'room_mode_plans', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'status': max((plan['status'] for plan in plans), key=SEVERITIES.index),
        'exit_code': max(plan['exit_code'] for plan in plans), 'plans': plans, 'values_note': VALUES_NOTE}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='  - ', rest='    '):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _bullets(title, texts):
    lines = ['', f'{title}:']
    for text in texts or ['none']:
        lines += _wrap(text)
    return lines


def _row(label, text):
    return _wrap(text, f'  {label:<20}', f"  {'':<20}")


def _pressure(value):
    if value is None:
        return '-'
    return f"{value:.2f}{' null' if value < NODE else ' loud' if value >= ANTINODE else ''}"


def _mode_lines(plan, shown=12):
    limit = plan['listed_up_to_hz']
    lines = ['', f'Axial modes up to {limit:g} Hz, with the pressure from 0 (null) to 1 (at a wall):',
             f"  {'mode':<10}{'dimension':<11}{'Hz':>7}   {'listener':<11}subwoofer"]
    lines += [f"  {mode['label']:<10}{mode['axis']:<11}{mode['frequency_hz']:>7.1f}   "
              f"{_pressure(mode['listener_pressure']):<11}{_pressure(mode['sub_pressure'])}"
              for mode in plan['axial_modes']] or ['  none']
    for kind in ('tangential', 'oblique'):
        found = [f"{mode['label']} {mode['frequency_hz']:.1f}" for mode in plan['modes'] if mode['kind'] == kind]
        more = f', and {len(found) - shown} more with --json' if len(found) > shown else ''
        lines += ['', f'{kind.capitalize()} modes up to {limit:g} Hz: {len(found)}',
                  *_wrap(', '.join(found[:shown]) + more, '  ', '  ')]
    return lines


def render_text(plan):
    inputs, places = plan['inputs'], plan['position_fractions']
    lines = ['Room mode and standing wave plan', '']
    if plan['preset'] is None:
        lines.append('Preset: none, only the values given by options')
    else:
        lines += [f"Preset: {plan['preset']}", *_wrap(plan['preset_description'], '  ', '  '),
                  '  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.']
        if plan['overrides']:
            lines.append('Overrides:')
            lines += [f'  {OPTIONS[name]} {value:.10g}' for name, value in plan['overrides'].items()]

    def place(who):
        return ', '.join(f'{100 * value:.0f}% of the {axis}' for axis, value in places[who].items()
                         if value is not None) or 'none given'
    counts = ', '.join(str(band['mode_count']) for band in plan['bonello']['bands']) or 'no whole band'
    lines += ['', f"OVERALL STATUS: {plan['status']}", '',
              *_row('Room', f"{inputs['length_m']:g} x {inputs['width_m']:g} x {inputs['height_m']:g} m, "
                            f"{plan['volume_m3']:.1f} m3"),
              *_row('Speed of sound', f"{plan['speed_of_sound_mps']:.1f} m/s at {inputs['temperature_c']:g} C"),
              *_row('Schroeder frequency', f"{plan['schroeder_hz']:.1f} Hz for an RT60 of {inputs['rt60_s']:g} s"),
              *_row('Modes per 1/3 oct.', counts),
              *_row('Listener', place('listener')), *_row('Subwoofer', place('sub')), *_mode_lines(plan), '', 'Checks:']
    for item in plan['findings']:
        lines += _wrap(f"[{item['severity']}] {item['code']}: {item['message']}", '  ', '    ')
    lines += _bullets('Recommendations', plan['recommendations'])
    lines += ['', 'Candidate CamillaDSP cuts (cut-only, not applied):', *plan['camilladsp_yaml'].splitlines()]
    if plan['cuts_skipped']:
        lines += _bullets('No cut for', plan['cuts_skipped'])
    lines += _bullets('Not judged', plan['not_judged'])
    lines += _bullets('Assumptions', plan['assumptions'])
    lines += _bullets('Safety note', [plan['safety_note']])
    return '\n'.join(lines)


def render_all(result):
    lines = []
    for plan in result['plans']:
        lines += [render_text(plan), '', '-----', '']
    lines.append('All presets:')
    lines += [f"  [{plan['status']}] {plan['preset']}" for plan in result['plans']]
    return '\n'.join([*lines, '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    plans = {name: build_plan(name) for name in PRESETS}
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'illustrative_values': True, 'default': DEFAULT_PRESET,
            'presets': [{'preset': name, 'description': plan['preset_description'], 'status': plan['status'],
                         'inputs': plan['inputs']} for name, plan in plans.items()]})
    lines = ['Presets (illustrative example values, not measurements):']
    for name, plan in plans.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f"{name} [{plan['status']}]: {plan['preset_description']}{default}", '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(name):
    """An argparse type: a finite decimal number within the limits. Refuses NaN and infinities."""
    low, high, unit, _ = LIMITS[name]

    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not low <= value <= high:                # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {low:g} to {high:g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


def emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, 'error: ' + ' '.join(message.split()) + '\n')

    def print_help(self, file=None):
        if file is None:
            emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def in_options(message):
    """The message with the options instead of the parameter names."""
    return re.sub(rf"\b({'|'.join(OPTIONS)})\b", lambda found: OPTIONS[found[1]], message)


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json] | --all | --list-presets',
        description='Plan around the standing waves (room modes) of a rectangular garage.\n'
                    'Read-only: plays no sound, writes no file, applies nothing.',
        epilog=f'presets (illustrative example values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the starting values, see below (default: {DEFAULT_PRESET}, unless values are given)')
    start.add_argument('--all', action='store_true', help='plan every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--format', choices=('text', 'json'), help='output format (default: text)')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    for title, limits in (('room and air', ROOM_LIMITS), ('listener and subwoofer', POSITION_LIMITS),
                          ('list of modes', LIST_LIMITS)):
        group = parser.add_argument_group(title)
        for name, (low, high, unit, text) in limits.items():
            # Without a default, only the options that were given are in the result.
            group.add_argument(OPTIONS[name], dest=name, type=number(name), default=argparse.SUPPRESS,
                               metavar='FRACTION' if name.endswith('_frac') else unit.upper(),
                               help=f'{text}; {low:g} to {high:g} {unit}')
    return parser


def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, every, listing, as_json, output = (
        overrides.pop(name) for name in ('preset', 'all', 'list_presets', 'json', 'format'))
    if as_json and output == 'text':
        parser.error('--json: cannot be combined with --format text')
    as_json = as_json or output == 'json'
    if every or listing:
        if overrides:
            parser.error(f"{OPTIONS[next(iter(overrides))]}: cannot be combined with "
                         f"{'--all' if every else '--list-presets'}")
        if listing:
            emit(list_presets(as_json))
            return 0
        result = build_all()
        emit(as_json_text(result) if as_json else render_all(result))
        return result['exit_code']
    if preset is None and not overrides:
        preset = DEFAULT_PRESET
    try:
        plan = build_plan(preset, overrides)
    except (PlanError, room_acoustics.RoomAcousticsError, sbir.SbirReflectionAdvisorError) as error:
        parser.error(in_options(str(error)))            # exits with 2
    emit(as_json_text(plan) if as_json else render_text(plan))
    return plan['exit_code']


if __name__ == '__main__':
    sys.exit(main())
