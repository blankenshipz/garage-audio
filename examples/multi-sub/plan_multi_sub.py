#!/usr/bin/env python3
"""Compare places for one to four subwoofers in a rectangular garage: axial modes, even bass, delays, protection.

Read-only and standard library only: nothing uses the network, plays sound, writes a file or applies a setting.

  python3 examples/multi-sub/plan_multi_sub.py
  python3 examples/multi-sub/plan_multi_sub.py --list-presets
  python3 examples/multi-sub/plan_multi_sub.py --all
  python3 examples/multi-sub/plan_multi_sub.py --preset single-corner-bench-null-warn --topology four-corners --json
  python3 examples/multi-sub/plan_multi_sub.py --length-ft 26 --width-ft 22 --height-ft 9 --compare
  python3 examples/multi-sub/plan_multi_sub.py --compare front-corners opposing-midpoints diagonal-corners
  python3 examples/multi-sub/plan_multi_sub.py --zones "bench=0.45,0.5" "lift bay=0.6,0.3" --emit-yaml

Topologies. Positions are (share of the length from the front wall, share of the width from the left wall), on floor:
  single-corner        1 sub   (0, 0)
  front-corners        2 subs  (0, 0) (0, 1)
  opposing-midpoints   2 subs  (0.5, 0) (0.5, 1): the two side walls, because the garage door often takes an end wall
  diagonal-corners     2 subs  (0, 0) (1, 1)
  four-corners         4 subs  every corner, as in the arrays that Welti described
  front-back-midpoints 2 subs  (0, 0.5) (1, 0.5): the two end walls

How it calculates, with c = 343 m/s = 1125.3 ft/s, the constant of garage_audio.room_acoustics:
  * Axial mode n of a dimension D: f = n * c / (2 * D), for n = 1 to 3 of the length, width and height.
  * Drive of a mode by a topology whose subs get the same signal: |sum of cos(n * pi * x_sub)| / number of subs.
    At most 0.1 is "cancelled", below 0.7 "reduced", the rest "driven". Two subs at opposite walls drive an odd mode
    with opposite signs, so it cancels, and an even mode with the same sign, so it stays. A sub at the null of a mode
    does not drive it either: that is why midpoints also leave out the odd modes along their wall.
  * Level index of a zone: 20 * log10(1 + sum of drive * |cos(n * pi * x_zone)| / n) over the modes up to 120 Hz, the
    band of garage_audio.multisub_optimizer. The 1 is the even pressure below the first mode, the same at every seat.
  * Seat-to-seat figure: for each of these modes alone, the variance of 20 * log10(1 + drive * |cos(n * pi * x_zone)|)
    over the zones; then the mean over the modes, weighted by 1 / n, and its square root, in dB. It is not taken from
    the level index, because there a null of one mode hides behind the peak of another, as in any average.
    Up to 0.75 dB is good, up to 1.25 dB fair, above poor. These limits are a choice for this figure, not a standard.
    IT ONLY RANKS: the synthetic rooms of garage_audio.multisub_optimizer, with every mode and the direct sound, give
    differences between the seats that are several times as large.
  * Delay: (distance of the farthest sub - distance of this sub) / c, seen from the main zone, which is the first one.
    It is never negative, and the farthest sub has 0 ms.
  * Array gain, for N equal subs: 20 * log10(N) if they stand together, +6 dB for two, because the pressures add up;
    10 * log10(N) if they are distributed, +3 dB for two. "Together" is within a quarter of the wavelength at 80 Hz,
    about 3.5 ft. Walls add gain too, up to 6 dB for each of the 3 surfaces at a corner or 2 at a midpoint.

What it leaves out:
  * The room is empty, rigid and rectangular, and the subs are points at the walls. Tangential and oblique modes,
    damping, the direct sound and the phase between modes are not in the index. It ranks places, not levels.
  * Diagonal corners cancel the same axial modes as four corners, but they still drive the tangential mode (1,1,0). Its
    drive is shown for that reason, and it is not in the index.
  * The two midpoint topologies are equal in this model. Choose the walls that have space.
  * THE DELAYS WORK AGAINST THE CANCELLATION. It needs the same signal at every sub. So the seat-to-seat figure is given
    twice, for the same signal and with the delays, and a warning tells when the delays undo a cancellation.
For measured responses use optimize_garage_subs.py next to this file.

FAIL:
  SUBSONIC_MISSING     a ported sub without a subsonic high-pass
  SUBSONIC_LOW         a ported sub with one below 0.75 times the port tuning, or below 18 Hz
  LIMITER_HIGH         a limiter ceiling above -0.1 dBFS
  PLAY_CAP             a play cap above 240 minutes
  EQ_BOOST             an EQ gain above 0 dB. The planner itself only suggests cuts, so this is a safeguard
WARN:
  LIMITER_LOW          a limiter ceiling below -12 dBFS, which Garage Audio does not store
  SUBSONIC_HIGH        a high-pass above the port tuning, which takes away the bass that the port is for
  UNEVEN_ZONES         the seat-to-seat figure is poor, for the same signal or with the delays
  ZONE_NULL            a zone in the null of a first length or width mode that the topology drives
  DELAY_LIMIT          a delay above 20 ms, the most that Garage Audio stores
  DELAY_UNDOES_CANCEL  with the delays, less than 6 dB is left of the cancellation of a mode
PASS: everything else. The worst finding decides. A sealed sub does not need a subsonic high-pass.

How the inputs are put together:
  * the plan is that of --preset, or of the default preset, and every value option replaces that one value;
  * --subs is a check only: a number that is not that of the topology is refused;
  * --enclosure ported needs a port tuning, from the preset or from --port-tune-hz. --subsonic-hz none removes a filter;
  * --compare judges the same room, zones and protection with several topologies: the named ones, at least two, or all
    six without a name. It replaces --topology, and the worst status decides;
  * --all judges every preset. The worst status decides, and value options are refused.

--emit-yaml prints filters and a pipeline for CamillaDSP. They are cut-only. One that fails is printed with DO NOT LOAD.

The presets are ILLUSTRATIVE examples and not measurements. Replace their values with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json. --list-presets exits with 0.
"""
import argparse
import cmath
import copy
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import audio_config, audio_tuning, enclosure_advisor, multisub_optimizer, room_acoustics  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 108
STATUSES = ('PASS', 'WARN', 'FAIL')
SPEED_FTPS = room_acoustics.SPEED_OF_SOUND_MPS / room_acoustics.METERS_PER_FOOT     # 1125.3 ft/s
AXES = room_acoustics.DIMENSIONS                            # length, width, height
ORDERS = (1, 2, 3)
BAND_MAX_HZ = multisub_optimizer.BAND_HZ[1]                 # 120 Hz

# Safety bounds
LIMITER_DBFS = audio_tuning.LIMITER_DB                      # -12.0 to -0.1 dBFS
STORED_DELAY_MS = float(audio_config.ALIGNMENT_LIMITS['delay_ms'][1])               # 20 ms
SUBSONIC_SHARE = enclosure_advisor.SUBSONIC_RANGE[0]        # 0.75 of the port tuning
SUBSONIC_MIN_HZ = 18.0
PLAY_CAP_MAX_MIN = 240.0

# Limits of the judgement
CANCELLED, DRIVEN = 0.1, 0.7
NULL_PRESSURE = 0.2                                         # 14 dB below the pressure at the wall
CANCEL_LOST = 0.5                                           # less than 6 dB of cancellation left
GOOD_DB, FAIR_DB = 0.75, 1.25
SHARED_SEND_MS = 1.0                                        # 29 degrees at 80 Hz: not worth a DSP channel
COUPLED_AT_HZ = 80.0
EAR_HEIGHT_FT = 5.0

# Candidate cuts: loud at the main zone and in no null at any other, because a cut changes every zone.
CUT_DB, CUT_Q, MAX_CUTS = {1: -4.0, 2: -3.0, 3: -3.0}, 4.0, 3
CUT_MIN_HZ, CUT_LOUD, CUT_ELSEWHERE = 20.0, 0.7, 0.3

TOPOLOGIES = {
    'single-corner': ((0.0, 0.0),),
    'front-corners': ((0.0, 0.0), (0.0, 1.0)),
    'opposing-midpoints': ((0.5, 0.0), (0.5, 1.0)),
    'diagonal-corners': ((0.0, 0.0), (1.0, 1.0)),
    'four-corners': ((0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)),
    'front-back-midpoints': ((0.0, 0.5), (1.0, 0.5))}
PLACES = {(0.0, 0.0): 'front left corner', (0.0, 1.0): 'front right corner', (1.0, 0.0): 'rear left corner',
          (1.0, 1.0): 'rear right corner', (0.5, 0.0): 'left wall midpoint', (0.5, 1.0): 'right wall midpoint',
          (0.0, 0.5): 'front wall midpoint', (1.0, 0.5): 'rear wall midpoint'}
ENCLOSURES = ('sealed', 'ported')
ZONE_COUNT, MAX_NAME = (2, 8), 24

# Name: (lowest, highest, unit, help). These are the limits of what is usable at all; what is safe is judged.
LIMITS = {
    'length_ft': (8.0, 160.0, 'ft', 'room length, from the front wall to the rear wall'),
    'width_ft': (8.0, 160.0, 'ft', 'room width'),
    'height_ft': (6.5, 40.0, 'ft', 'room height'),
    'port_tune_hz': (*multisub_optimizer.PORT_TUNING_HZ, 'Hz', 'port tuning of a ported sub'),
    'subsonic_hz': (1.0, 120.0, 'Hz', 'subsonic high-pass of every sub, or none'),
    'limiter_dbfs': (-60.0, 20.0, 'dBFS', 'limiter ceiling of every sub'),
    'play_cap_min': (1.0, 100_000.0, 'min', f'longest time without a break; above {PLAY_CAP_MAX_MIN:g} it fails')}
ROOM = ('length_ft', 'width_ft', 'height_ft')
KEYS = ('topology', *LIMITS, 'enclosure', 'zones')

ILLUSTRATIVE_NOTE = 'The presets are ILLUSTRATIVE examples, not measurements. Use the values of your own room and subs.'
SAFETY_NOTE = ('Nothing was played or applied. This is an estimate for an empty rectangular room: measure every sub at '
               'every zone before you rely on it. Never boost a null: move a sub or the zone.')


class PlanError(ValueError):
    """An invalid value. The message starts with the name of the option or key."""


# ---- presets -------------------------------------------------------------------------------------
DEFAULT_ZONES = {'workbench': (0.45, 0.50), 'lift bay': (0.60, 0.35), 'tool chest': (0.70, 0.80)}


def _plan(topology, room, *, port_tune_hz=None, subsonic_hz=None, limiter_dbfs=-1.0, play_cap_min=180.0, zones=None):
    return {'topology': topology, **dict(zip(ROOM, map(float, room), strict=True)),
            'enclosure': 'sealed' if port_tune_hz is None else 'ported', 'port_tune_hz': port_tune_hz,
            'subsonic_hz': subsonic_hz, 'limiter_dbfs': limiter_dbfs, 'play_cap_min': play_cap_min,
            'zones': [{'name': name, 'x': x, 'y': y} for name, (x, y) in (zones or DEFAULT_ZONES).items()]}


DEFAULT_PRESET = 'two-bay-side-midpoints-pass'
_TWO_BAY, _THREE_BAY = (24, 22, 9), (24, 34, 10)
# Name: (expected status, description, plan). ILLUSTRATIVE values, not measurements.
PRESETS = {
    'two-bay-side-midpoints-pass': (
        'PASS', 'A 2-bay garage with two sealed subs at the midpoints of the side walls.',
        _plan('opposing-midpoints', _TWO_BAY)),
    'two-bay-four-corners-ported-pass': (
        'PASS', 'A 2-bay garage with a ported sub in every corner, each behind its subsonic high-pass.',
        _plan('four-corners', _TWO_BAY, port_tune_hz=28.0, subsonic_hz=22.5)),
    'three-bay-end-midpoints-pass': (
        'PASS', 'A wide 3-bay garage with ported subs at the midpoints of the front and rear wall.',
        _plan('front-back-midpoints', _THREE_BAY, port_tune_hz=25.0, subsonic_hz=20.0)),
    'single-corner-bench-null-warn': (
        'WARN', 'One sealed sub in a corner, with the workbench in the null of the first width mode.',
        _plan('single-corner', _TWO_BAY)),
    'front-corners-lift-null-warn': (
        'WARN', 'Two sealed subs in the front corners, with the lift bay halfway along the length.',
        _plan('front-corners', _TWO_BAY, zones={'workbench': (0.25, 0.50), 'lift bay': (0.50, 0.35),
                                                'tool chest': (0.75, 0.80)})),
    'long-pole-barn-delay-warn': (
        'WARN', 'A 60 ft pole barn with subs in diagonal corners, so that the near one needs more than 20 ms.',
        _plan('diagonal-corners', (60, 30, 12), subsonic_hz=20.0,
              zones={'workbench': (0.10, 0.20), 'lift bay': (0.50, 0.40), 'tool chest': (0.80, 0.75)})),
    'ported-missing-subsonic-fail': (
        'FAIL', 'UNSAFE example: ported subs at the side walls without a subsonic high-pass.',
        _plan('opposing-midpoints', _TWO_BAY, port_tune_hz=28.0)),
    'ported-low-subsonic-fail': (
        'FAIL', 'UNSAFE example: ported subs tuned to 32 Hz behind a high-pass at only 20 Hz.',
        _plan('opposing-midpoints', _TWO_BAY, port_tune_hz=32.0, subsonic_hz=20.0)),
    'limiter-at-zero-fail': (
        'FAIL', 'UNSAFE example: a limiter ceiling at 0 dBFS, which leaves no room for peaks.',
        _plan('four-corners', _TWO_BAY, limiter_dbfs=0.0)),
    'all-day-play-cap-fail': (
        'FAIL', 'UNSAFE example: a play cap of 480 minutes, twice the longest that is allowed.',
        _plan('front-back-midpoints', _THREE_BAY, play_cap_min=480.0)),
}


def preset_plan(name):
    """A copy of the plan of a preset that can be changed."""
    return copy.deepcopy(PRESETS[name][2])


# ---- input ---------------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def _number(value, field, limits, unit=''):
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:         # a NaN fails every comparison
        raise PlanError(f"{field}: must be a finite number from {low:g} to {high:g}{unit and ' ' + unit}")
    return float(value) + 0.0                                               # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise PlanError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _checked_zones(zones):
    if not isinstance(zones, (list, tuple)) or not ZONE_COUNT[0] <= len(zones) <= ZONE_COUNT[1]:
        raise PlanError(f'--zones: give {ZONE_COUNT[0]} to {ZONE_COUNT[1]} zones')
    result = []
    for zone in zones:
        if not isinstance(zone, dict) or set(zone) != {'name', 'x', 'y'}:
            raise PlanError('--zones: a zone has exactly a name, x and y')
        name = zone['name']
        if not isinstance(name, str) or not re.fullmatch(rf'[A-Za-z0-9][A-Za-z0-9 _-]{{0,{MAX_NAME - 1}}}', name):
            raise PlanError(f'--zones: a name has 1 to {MAX_NAME} letters, digits, spaces, _ or -')
        if name in [other['name'] for other in result]:
            raise PlanError(f'--zones: {name} is there twice')
        result.append({'name': name, **{key: _number(zone[key], f'--zones: {key} of {name}', (0.0, 1.0))
                                        for key in ('x', 'y')}})
    return result


def checked_plan(plan):
    """A checked copy of a plan, or PlanError. A sealed plan loses its port tuning."""
    if not isinstance(plan, dict) or set(plan) != set(KEYS):
        raise PlanError(f"plan: must have exactly the keys {', '.join(KEYS)}")
    result = {'topology': _choice(plan['topology'], '--topology', tuple(TOPOLOGIES)),
              'enclosure': _choice(plan['enclosure'], '--enclosure', ENCLOSURES)}
    for name, (low, high, unit, _) in LIMITS.items():
        optional = name == 'subsonic_hz' or name == 'port_tune_hz' and plan['enclosure'] == 'sealed'
        result[name] = (None if optional and plan[name] is None
                        else _number(plan[name], option(name), (low, high), unit))
    if result['enclosure'] == 'sealed':
        result['port_tune_hz'] = None
    return {**{key: result.get(key) for key in KEYS}, 'zones': _checked_zones(plan['zones'])}


def apply_overrides(plan, overrides):
    """A checked copy of the plan with other values. ``subs`` is only compared with the topology."""
    values = dict(overrides)
    subs = values.pop('subs', None)
    plan = {**copy.deepcopy(plan), **values}
    if plan['enclosure'] == 'sealed' and values.get('port_tune_hz') is not None:
        raise PlanError('--port-tune-hz: a sealed sub has no port; add --enclosure ported')
    if plan['enclosure'] == 'ported' and plan['port_tune_hz'] is None:
        raise PlanError('--enclosure ported: needs --port-tune-hz')
    plan = checked_plan(plan)
    count = len(TOPOLOGIES[plan['topology']])
    if subs is not None and subs != count:
        raise PlanError(f"--subs: {plan['topology']} has {count}, not {subs}")
    return plan


# ---- acoustics -----------------------------------------------------------------------------------
def axial_frequency_hz(order, size_ft):
    return order * SPEED_FTPS / (2 * size_ft)


def mode_shape(order, fraction):
    """The signed pressure of an axial mode: 1 at the first wall, 0 in a null."""
    return math.cos(order * math.pi * fraction)


def modal_drive(order, fractions, freq_hz=0.0, delays_ms=None):
    """|sum of the mode shape at the subs| / number of subs, 0 to 1. With delays, each sub also has its phase."""
    delays = delays_ms or [0.0] * len(fractions)
    total = sum(mode_shape(order, fraction) * cmath.exp(-2j * math.pi * freq_hz * delay / 1000)
                for fraction, delay in zip(fractions, delays, strict=True))
    return abs(total) / len(fractions)


def drive_label(drive):
    return 'cancelled' if drive <= CANCELLED else 'reduced' if drive < DRIVEN else 'driven'


def tangential_drive(topology):
    """The drive of the mode (1,1,0), with the same signal at every sub."""
    places = TOPOLOGIES[topology]
    return abs(sum(mode_shape(1, x) * mode_shape(1, y) for x, y in places)) / len(places)


def sub_positions(topology):
    """(length, width, height fraction) of every sub; they are on the floor."""
    return [(x, y, 0.0) for x, y in TOPOLOGIES[topology]]


def zone_position(zone, height_ft):
    return zone['x'], zone['y'], EAR_HEIGHT_FT / height_ft


def distance_ft(first, second, room):
    return math.hypot(*((a - b) * size for a, b, size in zip(first, second, room, strict=True)))


def alignment_delays_ms(distances_ft):
    """(farthest - own distance) / c for every sub: never negative, and 0 for the farthest."""
    farthest = max(distances_ft)
    return [round(max(0.0, farthest - distance) / SPEED_FTPS * 1000, 2) + 0.0 for distance in distances_ft]


def mode_table(plan, delays_ms):
    """The axial modes with their drive and the pressure at each zone."""
    room, subs = [plan[name] for name in ROOM], sub_positions(plan['topology'])
    zones = {zone['name']: zone_position(zone, plan['height_ft']) for zone in plan['zones']}
    table = []
    for index, (axis, size) in enumerate(zip(AXES, room)):
        places = [sub[index] for sub in subs]
        for order in ORDERS:
            freq = axial_frequency_hz(order, size)
            drive = modal_drive(order, places)
            table.append({
                'axis': axis, 'order': order, 'frequency_hz': round(freq, 2), 'in_band': freq <= BAND_MAX_HZ,
                'drive': round(drive, 4), 'label': drive_label(drive),
                'drive_with_delays': round(modal_drive(order, places, freq, delays_ms), 4),
                'zone_pressure': {name: round(abs(mode_shape(order, place[index])), 4)
                                  for name, place in zones.items()}})
    return table


def zone_level_db(modes, zone, key='drive'):
    return 20 * math.log10(1 + sum(mode[key] * mode['zone_pressure'][zone] / mode['order']
                                   for mode in modes if mode['in_band']))


def rate_uniformity(deviation_db):
    return 'good' if deviation_db <= GOOD_DB else 'fair' if deviation_db <= FAIR_DB else 'poor'


def modal_variance_db2(modes, key='drive'):
    """The variance between the zones at each mode, averaged over the modes in the band with the weight 1 / order."""
    band = [mode for mode in modes if mode['in_band']]
    weights = [1 / mode['order'] for mode in band]
    variances = [statistics.pvariance([20 * math.log10(1 + mode[key] * pressure)
                                       for pressure in mode['zone_pressure'].values()]) for mode in band]
    return statistics.fmean(variances, weights) if band else 0.0


def uniformity(modes, zones):
    """The level index of every zone and the seat-to-seat figure, for the same signal and with the delays."""
    same, delayed = ([zone_level_db(modes, zone['name'], key) for zone in zones]
                     for key in ('drive', 'drive_with_delays'))
    middle = statistics.fmean(same)
    variance, with_delays = modal_variance_db2(modes), modal_variance_db2(modes, 'drive_with_delays')
    deviation, delayed_deviation = round(math.sqrt(variance), 3), round(math.sqrt(with_delays), 3)
    return {'zones': [{**zone, 'level_index_db': round(level, 2), 'relative_db': round(level - middle, 2) + 0.0,
                       'level_index_with_delays_db': round(other, 2)}
                      for zone, level, other in zip(zones, same, delayed)],
            'modal_variance_db2': round(variance, 3), 'std_db': deviation, 'rating': rate_uniformity(deviation),
            'std_with_delays_db': delayed_deviation, 'rating_with_delays': rate_uniformity(delayed_deviation)}


def coupling(topology, room):
    """The gain of the array over one of its subs: pressures add up together, powers when distributed."""
    subs = sub_positions(topology)
    count = len(subs)
    widest = max((distance_ft(first, second, room) for first in subs for second in subs))
    limit = SPEED_FTPS / COUPLED_AT_HZ / 4
    together, apart = 20 * math.log10(count), 10 * math.log10(count)
    kind = 'single' if count == 1 else 'co-located' if widest <= limit else 'distributed'
    return {'kind': kind, 'widest_spacing_ft': round(widest, 2), 'coupled_within_ft': round(limit, 2),
            'estimate_db': round(together if kind == 'co-located' else apart, 1),
            'co_located_db': round(together, 1), 'distributed_db': round(apart, 1),
            'boundary_surfaces': min(sum(value in (0.0, 1.0) for value in sub) for sub in subs)}


def polarity_check(count):
    """Why every sub has normal polarity: the even pressure below the first mode needs all of them in phase."""
    inverted = abs(count - 2) / count
    return {'result': 'ok', 'required': 'normal', 'inversion_needed': False, 'pressure_drive_normal': 1.0,
            'pressure_drive_one_inverted': round(inverted, 4),
            'message': ('One sub: its polarity only matters against the mains.' if count == 1 else
                        f'Normal at every sub. With one of {count} inverted, only {inverted:.0%} of the even bass '
                        'below the first mode is left, and the cancelled odd modes are driven again.')}


# ---- candidate cuts ------------------------------------------------------------------------------
def assert_cut_only(cuts):
    """Return the cuts, or raise PlanError. Written out, because ``python -O`` removes assert statements."""
    for cut in cuts:
        if not cut['gain_db'] <= 0.0:
            raise PlanError(f"EQ at {cut['freq_hz']:g} Hz: a gain above 0 dB is never printed")
    return cuts


def suggest_cuts(modes, main_zone):
    """Cuts for driven modes that are loud at the main zone and in no null at another one."""
    cuts = []
    for mode in modes:
        pressures = mode['zone_pressure']
        if (CUT_MIN_HZ <= mode['frequency_hz'] <= BAND_MAX_HZ and mode['label'] == 'driven'
                and pressures[main_zone] >= CUT_LOUD and min(pressures.values()) >= CUT_ELSEWHERE):
            cuts.append({'type': 'Peaking', 'freq_hz': round(mode['frequency_hz'], 1), 'q': CUT_Q,
                         'gain_db': CUT_DB[mode['order']], 'reason': f"{mode['axis']} mode {mode['order']}"})
    strongest = sorted(cuts, key=lambda cut: (cut['gain_db'], cut['freq_hz']))[:MAX_CUTS]
    return assert_cut_only(sorted(strongest, key=lambda cut: cut['freq_hz']))


# ---- judgement -----------------------------------------------------------------------------------
def _plain(value):
    return f'{value:.10g}'


def subsonic_floor_hz(port_tune_hz):
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * port_tune_hz)


def _finding(severity, code, message, advice):
    return {'severity': severity, 'code': code, 'message': message, 'advice': advice}


def safety_findings(plan, cuts):
    """The hard bounds: subsonic high-pass, limiter, play cap and cut-only EQ."""
    found, corner, tune = [], plan['subsonic_hz'], plan['port_tune_hz']
    if plan['enclosure'] == 'ported':
        floor = subsonic_floor_hz(tune)
        advice = (f'Set it to {_plain(round(math.ceil(floor * 10 - 1e-9) / 10, 1))} Hz or a little more before the '
                  'subs get any power: below its tuning, a port no longer holds the cone.')
        if corner is None:
            found.append(_finding('FAIL', 'SUBSONIC_MISSING', 'The ported subs have no subsonic high-pass.', advice))
        elif corner < floor - 1e-9:
            found.append(_finding(
                'FAIL', 'SUBSONIC_LOW', f'The subsonic high-pass at {_plain(corner)} Hz is below {_plain(floor)} Hz, '
                f'the higher of {SUBSONIC_SHARE:g} times the port tuning of {_plain(tune)} Hz and '
                f'{SUBSONIC_MIN_HZ:g} Hz.',
                advice))
        elif corner > max(tune, floor):
            found.append(_finding(
                'WARN', 'SUBSONIC_HIGH', f'The subsonic high-pass at {_plain(corner)} Hz is above the port tuning of '
                f'{_plain(tune)} Hz.', 'It protects, but it takes away the bass that the port is for.'))
    limiter, (low, high) = plan['limiter_dbfs'], LIMITER_DBFS
    if limiter > high:
        found.append(_finding('FAIL', 'LIMITER_HIGH',
                              f'The limiter ceiling at {_plain(limiter)} dBFS is above {high:g} dBFS.',
                              f'Set every sub limiter from {low:g} to {high:g} dBFS, for example to -1 dBFS.'))
    elif limiter < low:                                     # the same as examples/noise-floor/audit_noise_floor.py
        found.append(_finding('WARN', 'LIMITER_LOW',
                              f'The limiter ceiling at {_plain(limiter)} dBFS is below {low:g} dBFS.',
                              'It is safe, but Garage Audio does not store it. Lower the amplifier gain instead.'))
    if plan['play_cap_min'] > PLAY_CAP_MAX_MIN:
        found.append(_finding('FAIL', 'PLAY_CAP', f"The play cap of {_plain(plan['play_cap_min'])} minutes is above "
                              f'{PLAY_CAP_MAX_MIN:g} minutes.', f'Set it to {PLAY_CAP_MAX_MIN:g} minutes or less.'))
    for cut in cuts:
        if not cut['gain_db'] <= 0.0:
            found.append(_finding('FAIL', 'EQ_BOOST',
                                  f"The EQ at {_plain(cut['freq_hz'])} Hz has {cut['gain_db']:+g} dB.",
                                  'Only cut. Move a sub or a zone to fill a null.'))
    return found


def acoustic_findings(plan, modes, evenness, delays):
    found = []
    worst = max(evenness['std_db'], evenness['std_with_delays_db'])
    if rate_uniformity(worst) == 'poor':
        when = '' if evenness['rating'] == 'poor' else ' with the delays'
        found.append(_finding(
            'WARN', 'UNEVEN_ZONES', f'The seat-to-seat figure is {worst:.2f} dB{when}, above {FAIR_DB:g} dB.',
            'Compare other topologies with --compare, or move a zone.'))
    for mode in modes:
        if mode['order'] != 1 or mode['axis'] == 'height' or mode['label'] != 'driven':
            continue
        names = [name for name, pressure in mode['zone_pressure'].items() if pressure <= NULL_PRESSURE]
        if names:
            found.append(_finding(
                'WARN', 'ZONE_NULL', f"In the null of the first {mode['axis']} mode at {mode['frequency_hz']:.1f} Hz, "
                f"which this topology drives: {', '.join(names)}.",
                'Do not boost it. Move the zone, or put subs at opposite walls so that the mode cancels.'))
    if max(delays) > STORED_DELAY_MS:
        found.append(_finding(
            'WARN', 'DELAY_LIMIT', f'A delay of {_plain(max(delays))} ms is above {STORED_DELAY_MS:g} ms, the most '
            'that Garage Audio stores.', 'Choose places at more equal distances from the main zone.'))
    lost = [f"{mode['axis']} {mode['order']}" for mode in modes
            if mode['in_band'] and mode['label'] == 'cancelled' and mode['drive_with_delays'] > CANCEL_LOST]
    if lost:
        found.append(_finding(
            'WARN', 'DELAY_UNDOES_CANCEL',
            f"With these delays, less than 6 dB is left of the cancellation of: {', '.join(lost)}.",
            'For even bass, send the same signal without these delays to every sub, and align the whole array to the '
            'mains.'))
    return found


def dsp_send(topology, delays):
    """Whether one mono send is enough, or every sub needs its own DSP channel."""
    count = len(delays)
    if count == 1:
        return {'mode': 'shared-mono', 'per_sub_channels_needed': False, 'reason': 'There is only one sub.'}
    if topology == 'diagonal-corners':
        reason = 'Diagonal corners are at different distances from nearly every zone.'
    elif max(delays) > SHARED_SEND_MS:
        reason = f'The arrivals at the main zone differ by {max(delays):.2f} ms, more than {SHARED_SEND_MS:g} ms.'
    else:
        return {'mode': 'shared-mono', 'per_sub_channels_needed': False,
                'reason': f'The arrivals at the main zone differ by {max(delays):.2f} ms, at most {SHARED_SEND_MS:g} '
                          'ms.'}
    return {'mode': 'per-sub', 'per_sub_channels_needed': True,
            'reason': f'{reason} Use {count} DSP outputs, each with its own delay and polarity.'}


def judge_plan(plan):
    """The whole result as plain JSON data. PlanError if the plan cannot be used at all."""
    plan = checked_plan(plan)
    topology, room = plan['topology'], [plan[name] for name in ROOM]
    main = plan['zones'][0]
    distances = [distance_ft(sub, zone_position(main, plan['height_ft']), room) for sub in sub_positions(topology)]
    delays = alignment_delays_ms(distances)
    modes = mode_table(plan, delays)
    evenness = uniformity(modes, plan['zones'])
    cuts = suggest_cuts(modes, main['name'])
    found = safety_findings(plan, cuts) + acoustic_findings(plan, modes, evenness, delays)
    found.sort(key=lambda item: -STATUSES.index(item['severity']))
    status = found[0]['severity'] if found else 'PASS'
    farthest = max(distances)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'multi_sub_plan', 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'preset': None, 'description': None, 'overrides': {},
        'status': status, 'ok': status != 'FAIL', 'exit_status': int(status == 'FAIL'),
        'topology': topology, 'sub_count': len(delays), 'speed_of_sound_ftps': round(SPEED_FTPS, 2),
        'subs': [{'name': f'sub{number}', 'position': PLACES[place], 'x': place[0], 'y': place[1],
                  'distance_ft': round(distance, 2), 'delay_ms': delay, 'polarity': 'normal', 'trim_db': 0.0}
                 for number, (place, distance, delay) in enumerate(zip(TOPOLOGIES[topology], distances, delays), 1)],
        'modes': modes, 'tangential_1_1_0_drive': round(tangential_drive(topology), 4), 'uniformity': evenness,
        'coupling': coupling(topology, room), 'dsp_send': dsp_send(topology, delays),
        'polarity_check': polarity_check(len(delays)),
        'mains_alignment': {
            'reference_zone': main['name'], 'farthest_sub_ft': round(farthest, 2),
            'arrival_ms': round(farthest / SPEED_FTPS * 1000, 2),
            'note': f"With the delays, every sub arrives at {main['name']} like one at {farthest:.1f} ft. Mains that "
                    f'are nearer need (that distance - theirs) / {SPEED_FTPS / 1000:.3f} ms of delay; if they are '
                    'farther, delay every sub by the difference instead. No delay is negative.'},
        'eq_cuts': cuts, 'findings': found, 'plan': plan, 'safety_note': SAFETY_NOTE}


def judge_preset(name, overrides=None):
    overrides = dict(overrides or {})
    return {**judge_plan(apply_overrides(preset_plan(name), overrides)), 'preset': name,
            'description': PRESETS[name][1], 'overrides': overrides}


def _several(kind, reports, **more):
    statuses = [report['status'] for report in reports]
    status = max(statuses, key=STATUSES.index)
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'read_only': True, 'applied': False,
            'live_sound_changed': False, 'illustrative': ILLUSTRATIVE_NOTE, 'status': status, 'ok': status != 'FAIL',
            'exit_status': int(status == 'FAIL'), **more,
            'status_counts': {name: statuses.count(name) for name in STATUSES}, 'reports': reports}


def judge_all():
    return _several('multi_sub_plans', [judge_preset(name) for name in PRESETS], preset_count=len(PRESETS))


def _rank(report):
    """Even bass first, then the tangential mode, then fewer subs."""
    return report['uniformity']['std_db'], report['tangential_1_1_0_drive'], report['sub_count']


def compare(name, topologies=(), overrides=None):
    """Several topologies in the room of a preset, all six if none is named."""
    chosen = list(topologies) or list(TOPOLOGIES)
    if len(chosen) < 2 or len(set(chosen)) < len(chosen):
        raise PlanError('--compare: name at least two different topologies, or none for all')
    reports = [judge_preset(name, {**(overrides or {}), 'topology': topology}) for topology in chosen]
    best = min(map(_rank, reports))
    return _several('multi_sub_comparison', reports, preset=name, overrides=dict(overrides or {}),
                    ranking=[report['topology'] for report in sorted(reports, key=_rank)],
                    most_even=[report['topology'] for report in reports if _rank(report) == best])


# ---- YAML ----------------------------------------------------------------------------------------
def camilladsp_config(report):
    """Filters and pipeline of a judged plan. The first sub is channel 0, and the limiter ends every chain."""
    plan, filters, pipeline = report['plan'], {}, []
    for channel, sub in enumerate(report['subs']):
        chain = {}
        if plan['subsonic_hz'] is not None:
            chain['subsonic'] = 'BiquadCombo', {'type': 'ButterworthHighpass', 'freq': plan['subsonic_hz'], 'order': 4}
        for number, cut in enumerate(assert_cut_only(report['eq_cuts']), 1):
            chain[f'cut_{number}'] = 'Biquad', {'type': cut['type'], 'freq': cut['freq_hz'], 'q': cut['q'],
                                                'gain': cut['gain_db']}
        chain['trim'] = 'Gain', {'gain': sub['trim_db'], 'inverted': sub['polarity'] == 'inverted', 'scale': 'dB'}
        chain['delay'] = 'Delay', {'delay': sub['delay_ms'], 'unit': 'ms', 'subsample': True}
        chain['limiter'] = 'Limiter', {'clip_limit': plan['limiter_dbfs'], 'soft_clip': True}
        names = [f"{sub['name']}_{key}" for key in chain]
        for name, (kind, parameters) in zip(names, chain.values()):
            filters[name] = {'type': kind, 'parameters': parameters}
        pipeline.append({'type': 'Filter', 'channels': [channel], 'names': names})
    return {'filters': filters, 'pipeline': pipeline}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):
        return format(Decimal(repr(value)), 'f')            # YAML readers disagree about 1e-05
    return str(value)


def camilladsp_yaml(report):
    config = camilladsp_config(report)
    lines = [f"# CamillaDSP filters for {report['topology']}, cut-only, not applied. Status: {report['status']}"]
    if not report['ok']:
        lines.append('# DO NOT LOAD: this plan failed. Run it without --emit-yaml for the reasons.')
    lines += ['# Calculated from example values, not measured. Lower the volume before you try it.',
              '# Keep your crossover: this has no low-pass. Channel 0 is sub1; change them to those of your DAC.']
    if max(sub['delay_ms'] for sub in report['subs']) > STORED_DELAY_MS:
        lines.append(f'# WARNING: a delay is above {STORED_DELAY_MS:g} ms, the most that Garage Audio stores.')
    lines.append('filters:')
    for name, item in config['filters'].items():
        lines += [f'  {name}:', f"    type: {item['type']}", '    parameters:']
        lines += [f'      {key}: {_scalar(value)}' for key, value in item['parameters'].items()]
    lines.append('pipeline:')
    for step in config['pipeline']:
        lines += [f"  - type: {step['type']}", f"    channels: [{', '.join(map(str, step['channels']))}]",
                  f"    names: [{', '.join(step['names'])}]"]
    return '\n'.join(lines)


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=''):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _override_text(name, value):
    if name == 'zones':
        return '--zones ' + ' '.join(f"{zone['name']}={_plain(zone['x'])},{_plain(zone['y'])}" for zone in value)
    return f"{option(name)} {'none' if value is None else value if isinstance(value, str) else _plain(value)}"


def _input_lines(report):
    lines = [f"Preset: {report['preset']}"]
    if 'description' in report:
        lines += _wrap(report['description'], '  ', '  ')
    lines += _wrap(ILLUSTRATIVE_NOTE, '  ', '  ')
    if report['overrides']:
        given = ', '.join(_override_text(*item) for item in report['overrides'].items())
        lines += _wrap(f'Overrides: {given}', '', '  ')
    return lines


def _room_line(plan):
    return 'Room: {} x {} x {} ft (length x width x height)'.format(*(_plain(plan[name]) for name in ROOM))


def _protection_line(plan):
    tuned = '' if plan['port_tune_hz'] is None else f" tuned to {_plain(plan['port_tune_hz'])} Hz"
    corner = 'none' if plan['subsonic_hz'] is None else f"{_plain(plan['subsonic_hz'])} Hz"
    return (f"Protection: {plan['enclosure']}{tuned}, subsonic high-pass {corner}, limiter "
            f"{_plain(plan['limiter_dbfs'])} dBFS, play cap {_plain(plan['play_cap_min'])} min")


def _finding_lines(findings):
    lines = []
    for item in findings:
        lines += _wrap(f"[{item['severity']}] {item['code']}: {item['message']}", '  ', '      ')
        lines += _wrap(f"-> {item['advice']}", '      ', '         ')
    return lines or ['  none']


def render_text(report):
    plan, even, gain = report['plan'], report['uniformity'], report['coupling']
    count = report['sub_count']
    lines = ['Multi-subwoofer plan', '', *_input_lines(report), _room_line(plan),
             f"Topology: {report['topology']}, {count} sub{'s' if count > 1 else ''}", _protection_line(plan), '',
             'Axial modes (drive for the same signal at every sub, and with the delays below):',
             f"  {'Mode':<10}{'Hz':>8}{'Drive':>8}{'Delayed':>9}  Result"]
    for mode in report['modes']:
        name = f"{mode['axis']} {mode['order']}"
        lines.append(f"  {name:<10}{mode['frequency_hz']:>8.1f}{mode['drive']:>8.2f}{mode['drive_with_delays']:>9.2f}  "
                     f"{mode['label']}{'' if mode['in_band'] else f' (above {BAND_MAX_HZ:g} Hz, not in the index)'}")
    lines += [f"  Tangential mode (1,1,0), not in the index: drive {report['tangential_1_1_0_drive']:.2f}", '',
              'Zones (level index, an estimate and not SPL):',
              f"  {'Zone':<26}{'Length':>7}{'Width':>7}{'Index dB':>10}{'To mean':>9}"]
    for number, zone in enumerate(even['zones']):
        lines.append(f"  {zone['name'] + ('' if number else ' *'):<26}{zone['x']:>7.2f}{zone['y']:>7.2f}"
                     f"{zone['level_index_db']:>10.2f}{zone['relative_db']:>+9.2f}")
    lines += ['  * main zone, the reference of the delays',
              f"  Seat to seat: {even['std_db']:.2f} dB (modal standard deviation): {even['rating']}",
              f"  With the delays: {even['std_with_delays_db']:.2f} dB: {even['rating_with_delays']}",
              '  This figure ranks topologies. The real differences are several times as large.', '', 'Subs:',
              f"  {'Sub':<6}{'Position':<22}{'Distance ft':>12}{'Delay ms':>10}  Polarity"]
    for sub in report['subs']:
        lines.append(f"  {sub['name']:<6}{sub['position']:<22}{sub['distance_ft']:>12.1f}{sub['delay_ms']:>10.2f}  "
                     f"{sub['polarity']}")
    send, polarity = report['dsp_send'], report['polarity_check']
    lines += _wrap(f"Polarity check: {polarity['result']}. {polarity['message']}", '  ', '    ')
    lines += _wrap(f"DSP send: {send['mode']}. {send['reason']}", '  ', '    ')
    lines += _wrap(f"Mains: {report['mains_alignment']['note']}", '  ', '    ')
    if count > 1:
        lines += _wrap(f"Array gain: about +{gain['estimate_db']:.0f} dB over one sub, {gain['kind']}. Side by side it "
                       f"would be +{gain['co_located_db']:.0f} dB, with no cancellation.", '  ', '    ')
    lines += _wrap(f"Walls: each sub is at {gain['boundary_surfaces']} surfaces, floor included, for up to "
                   f"+{6 * gain['boundary_surfaces']} dB over free space.", '  ', '    ')
    lines += ['', 'Candidate EQ (cuts only, measure first):']
    lines += [f"  {cut['freq_hz']:.1f} Hz  {cut['gain_db']:+.1f} dB  Q {cut['q']:g}  ({cut['reason']})"
              for cut in report['eq_cuts']] or [
                  '  none: no driven mode is loud at the main zone and clear of nulls elsewhere']
    return '\n'.join([*lines, '', 'Findings:', *_finding_lines(report['findings']), '', *_wrap(SAFETY_NOTE), '',
                      f"Status: {report['status']}"])


def _codes(report):
    return ', '.join(item['code'] for item in report['findings']) or '-'


def render_all(result):
    lines = ['Multi-subwoofer plans of all presets', *_wrap(ILLUSTRATIVE_NOTE), '',
             f"{'Status':<8}{'Exit':<6}{'Preset':<34}{'Topology':<22}Findings"]
    for report in result['reports']:
        lines.append(f"{report['status']:<8}{report['exit_status']:<6}{report['preset']:<34}{report['topology']:<22}"
                     f"{_codes(report)}")
    counts = ', '.join(f'{count} {name}' for name, count in result['status_counts'].items())
    return '\n'.join([*lines, '', f"{result['preset_count']} presets: {counts}", '',
                      f"Status: {result['status']} (the worst one)"])


def render_comparison(result):
    plan = result['reports'][0]['plan']
    lines = ['Multi-subwoofer topologies side by side', '', *_input_lines(result), _room_line(plan),
             _protection_line(plan),
             *_wrap('Zones: ' + ', '.join(f"{zone['name']} ({_plain(zone['x'])}, {_plain(zone['y'])})"
                                          for zone in plan['zones']), '', '  '), '',
             'Drive of the axial modes, 0 cancelled to 1 driven. T11 is the tangential mode (1,1,0).',
             f"  {'Topology':<22}{'Subs':>4}"
             + ''.join(f'{name:>6}' for name in ('L1', 'L2', 'L3', 'W1', 'W2', 'W3', 'T11'))
             + f"{'Std dB':>8}  {'Rating':<6}{'Delayed':>8}{'Max ms':>7}  Status"]
    for report in result['reports']:
        even = report['uniformity']
        drives = [mode['drive'] for mode in report['modes'] if mode['axis'] != 'height']
        lines.append(f"  {report['topology']:<22}{report['sub_count']:>4}"
                     + ''.join(f'{drive:>6.2f}' for drive in (*drives, report['tangential_1_1_0_drive']))
                     + f"{even['std_db']:>8.2f}  {even['rating']:<6}{even['std_with_delays_db']:>8.2f}"
                     f"{max(sub['delay_ms'] for sub in report['subs']):>7.2f}  {report['status']}")
    lines += _wrap('Std dB is for the same signal at every sub, Delayed the same with the delays. It ranks topologies; '
                   'the real differences are several times as large. Every topology drives the height modes fully, '
                   'because all subs are on the floor.', '  ', '  ')
    lines += ['', *_wrap('Most even in this model: ' + ', '.join(result['most_even'])
                         + (' (equal)' if len(result['most_even']) > 1 else ''), '', '  '), '', 'Findings:']
    for report in result['reports']:
        lines += _wrap(f"{report['topology']}: {_codes(report)}", '  ', '      ')
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"Status: {result['status']} (the worst one)"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'multi_sub_presets', 'illustrative': ILLUSTRATIVE_NOTE,
            'default': DEFAULT_PRESET,
            'presets': [{'preset': name, 'expected_status': status, 'topology': plan['topology'],
                         'description': description} for name, (status, description, plan) in PRESETS.items()]})
    lines = _wrap(ILLUSTRATIVE_NOTE)
    for name, (status, description, _) in PRESETS.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines += _wrap(f'{name} [{status}]{default}: {description}', '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)             # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def _decimal(text):
    """A plain decimal number, or NaN."""
    return float(text) if re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text) else math.nan


def number(limits, unit, or_none=False):
    """An argparse type: a decimal number inside the limits."""
    def parse(text):
        if or_none and text == 'none':
            return None
        value = _decimal(text)
        if not limits[0] <= value <= limits[1]:
            raise argparse.ArgumentTypeError(f"must be a finite number from {limits[0]:g} to {limits[1]:g} {unit}"
                                             f"{', or none' if or_none else ''}, not {text[:20]!r}")
        return value + 0.0                                  # no -0.0
    return parse


def sub_count(text):
    if not re.fullmatch('[1-4]', text):
        raise argparse.ArgumentTypeError(f'must be a whole number from 1 to 4, not {text[:20]!r}')
    return int(text)


def zone(text):
    name, separator, place = text.partition('=')
    values = [_decimal(value.strip()) for value in place.split(',')]
    if not separator or len(values) != 2:
        raise argparse.ArgumentTypeError(f'must look like NAME=X,Y, not {text[:40]!r}')
    return {'name': name.strip(), 'x': values[0], 'y': values[1]}


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')

    def print_help(self, file=None):
        if file is None:
            emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


OVERRIDES = ('topology', 'subs', *LIMITS, 'enclosure', 'zones')


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f'{name} [{status}]: {description}', '  ', '      '))
                        for name, (status, description, _) in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json | --emit-yaml]\n'
              '       %(prog)s [--preset NAME] [value options] --compare [TOPOLOGY TOPOLOGY ...] [--json]\n'
              '       %(prog)s --all | --list-presets [--json]',
        description='Compare places for one to four subwoofers in a rectangular garage.\n'
                    'Read-only: uses no network, plays nothing, writes no file, applies nothing.',
        epilog=f"topologies:\n  {', '.join(TOPOLOGIES)}\n\npresets (illustrative values, not measurements):\n{presets}"
               '\n\nexit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the plan to start from, see below (default: {DEFAULT_PRESET})')
    start.add_argument('--all', action='store_true', help='judge every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--compare', nargs='*', choices=tuple(TOPOLOGIES), metavar='TOPOLOGY',
                        help='compare two or more topologies in the same room, or all without a name')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='default: text')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print only the CamillaDSP YAML of one plan; not with --json or --format')
    group = parser.add_argument_group('values; each replaces that one value of the plan')

    def add(name, **options):               # without a default, only the options that were given are in the result
        group.add_argument(option(name), dest=name, default=argparse.SUPPRESS, **options)

    add('topology', choices=tuple(TOPOLOGIES), metavar='TOPOLOGY', help='where the subs are, see below')
    add('subs', type=sub_count, metavar='N', help='number of subs; it must be that of the topology')
    add('enclosure', choices=ENCLOSURES, help='of every sub')
    for name, (low, high, unit, text) in LIMITS.items():
        add(name, type=number((low, high), unit, name == 'subsonic_hz'), metavar='N', help=text)
    add('zones', type=zone, nargs='+', metavar='NAME=X,Y',
        help='2 to 8 zones as shares of the length and width; the first is the main zone')
    return parser


def _refuse_conflicts(parser, args, overrides):
    if args['json'] and args['format'] == 'text':
        parser.error('--json: cannot be combined with --format text')
    several = '--all' if args['all'] else '--list-presets' if args['list_presets'] else None
    comparing = args['compare'] is not None
    if several and (overrides or comparing):
        others = [*map(option, overrides), *(['--compare'] if comparing else [])]
        parser.error(f"{several}: cannot be combined with {', '.join(others)}")
    if comparing:
        for name in ('topology', 'subs'):
            if name in overrides:
                parser.error(f'--compare: cannot be combined with {option(name)}')
    if args['emit_yaml']:
        other = several or ('--compare' if comparing else '--json' if args['json'] else
                            '--format' if args['format'] else None)
        if other:
            parser.error(f'--emit-yaml: cannot be combined with {other}')


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    overrides = {name: args[name] for name in OVERRIDES if name in args}
    _refuse_conflicts(parser, args, overrides)
    as_json = args['json'] or args['format'] == 'json'
    if args['list_presets']:
        emit(list_presets(as_json))
        return 0
    preset = args['preset'] or DEFAULT_PRESET
    try:
        if args['all']:
            result, render = judge_all(), render_all
        elif args['compare'] is not None:
            result, render = compare(preset, args['compare'], overrides), render_comparison
        else:
            result, render = judge_preset(preset, overrides), render_text
    except PlanError as error:
        parser.error(str(error))                            # exits with 2
    if args['emit_yaml']:
        render = camilladsp_yaml
    emit(as_json_text(result) if as_json else render(result))
    return result['exit_status']


if __name__ == '__main__':
    sys.exit(main())
