"""Baffle step, wall and corner loading, and a cut-only compensation for garage speakers (stdlib only).

``analyze_placement(...)`` judges one speaker position. It takes the fields of ``DEFAULTS`` and an optional ``preset``
and returns a plain JSON dict. ``build_camilladsp_config`` makes a complete CamillaDSP 4.1 configuration of the same
values, and ``render_yaml`` its text. The parts are also there on their own: ``baffle_step_frequency_hz``,
``baffle_step_response_db``, ``baffle_diffraction_loss_db``, ``boundary_loading_gain_db``, ``sbir_null_hz``,
``sbir_peak_hz``, ``compensation_filters``, ``safety_findings`` and ``list_presets``. ``analyze_shelf`` is a second,
simpler mode with presets of its own, described at the end.

An unusable value (a bool, NaN, an infinity, a text, a distance of zero) raises ``BaffleStepBoundaryError``, a
``ValueError`` whose message starts with the name of the parameter. A usable number that breaks a safety limit, such as
a boost or a limiter at 0 dBFS, is the verdict FAIL, and no filter or configuration is given out for it.

Baffle step, for a baffle of the width W in m:

* f3 = 115 / W Hz, so 500 Hz for 0.23 m. The step is 6 dB, half of it at f3, and mostly between f3 / 3 and 3 f3.
* ``baffle_step_response_db`` = 6 / (1 + (f / f3)^2) dB: +6 dB far below f3 and 0 dB far above. This is the lift that
  2 pi loading gives the low end, relative to the high-frequency level: what a speaker gains when its baffle is
  extended to a wall, as in a soffit.
* On its own in free space a speaker does the reverse. Above f3 the baffle already confines the sound to a half-space;
  below f3 the sound goes around it into 4 pi, and the low end is *down* by up to 6 dB. That is
  ``baffle_diffraction_loss_db``, the lift with the opposite sign. The compensation uses this one: a cut
  that took the lift above for the response of a free-standing speaker would thin out a bass that is weak already.

Boundary loading, relative to free space (4 pi, 0 dB), for the distance d of each boundary:

* gain = 6 / (1 + (f / ft)^2) dB per boundary with ft = c / (8 d). There one full reflection is a quarter turn late
  and adds 3 dB. The gain falls with the frequency and with the distance, and is never above the coherent limit.
* Coherent limit: +6 dB for each halving of the solid angle, so 2 pi +6, pi +12 and pi / 2 +18 dB. At most the three
  nearest boundaries count, as no more than three meet in a corner.
* Practical figure: half of that, +3, +6 and +9 dB, as walls give way and the reflections do not add up in phase
  everywhere. The compensation uses this one and so does not take out too much.
* The regime in a report is the one whose limit is the nearest to the coherent gain at 40 Hz: below 3 dB free space,
  from 3 dB half, from 9 dB quarter and from 15 dB eighth space. Walls 1 to 2 m away still load 40 Hz, so a speaker on
  a stand in a garage is not in free space there. A flush speaker is at least in half space.
* Flush in a wall (soffit): there is no reflection from the front wall and no baffle step. Relative to the free-standing
  speaker that is the lift of ``baffle_step_response_db``.

Speaker-boundary interference (SBIR, Allison effect): the first null is at c / (4 d) and the first peak at c / (2 d).
A null from 80 to 300 Hz warns. At less than 0.20 m it is above that band, at more than 1.20 m below it.
``sbir_reflection_advisor`` has the same formulas; it judges from 60 Hz and also covers higher nulls, stacked nulls and
the bench. For side walls, floor and ceiling the null at a seat off the axis of the reflection is higher.

Compensation, only cuts:

* A low shelf against the practical boundary lift. Its gain is the lift at 40 Hz, its corner where half of that is left.
  A speaker that is not ``voiced_for_free_space`` lacks 3 dB of practical bass below its baffle step, which the
  boundary fills first. Without a lift there is no shelf: a weak low end is never boosted.
* A requested shelf is limited to the estimated lift, with a warning. A boost is refused.
* A peaking cut at the first peak of a boundary from 80 to 500 Hz, unless a null of another boundary is within 10 %.
* A null is never boosted. The reflection gets the same boost, so they still cancel.

Shelf mode, ``analyze_shelf`` and the command line without a subcommand: one shelf from the baffle width, the built-in
baffle-step compensation (BSC) of the crossover, a named placement and one wall distance d. It is a coarser model than
the one above, with its own practical maxima of 0, +4.5, +7 and +9.5 dB for 4 pi, 2 pi, pi and pi/2:

* boundary gain = maximum * min(1, 0.15 / d), so all of it up to 0.15 m, half at 0.30 m and a tenth at 1.5 m
* f_bs = 115 / W and f_boundary = min(f_bs, 343 / (4 max(0.15, d)))
* net bass tilt = (BSC - 6) + boundary gain
* above +1 dB a Lowshelf cut of the tilt, at most 9 dB, at f_boundary; below -1 dB a Highshelf cut of the tilt at f_bs,
  which lowers the rest to the weak bass instead of boosting it; in between nothing

Here every unsafe value is an error, ``BaffleStepSafetyError`` or exit status 2, and not the verdict FAIL.

Read-only: nothing here plays, applies a setting, writes a file or opens a device. ``--input`` reads one JSON file.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import select
import stat
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
DEFAULT_SPEED_OF_SOUND_MPS = 343.0

# Physics.
BAFFLE_STEP_CONSTANT = 115.0                # Hz * m
STEP_DB = 6.0                               # for each halving of the solid angle, in phase
PRACTICAL_SHARE = 0.5
MAX_BOUNDARIES = 3                          # that meet in a corner
REGIMES = {'free_space': (0, '4pi'), 'half_space': (1, '2pi'), 'quarter_space': (2, 'pi'),
           'eighth_space': (3, 'pi/2')}
BOUNDARIES = {'front_wall_m': 'front wall', 'side_wall_m': 'side wall', 'floor_m': 'floor or bench',
              'ceiling_m': 'ceiling'}

# Judgements, inclusive.
CRITICAL_BAND_HZ = (80.0, 300.0)
CLOSE_M, FAR_M = 0.20, 1.20

# Compensation.
SHELF_REFERENCE_HZ, SHELF_Q, SHELF_LIMITS_HZ, MIN_SHELF_DB = 40.0, 0.7, (20.0, 500.0), 0.5
PEAK_BAND_HZ, PEAK_Q, NULL_GUARD, CLUSTER_RATIO = (80.0, 500.0), 2.0, 0.10, 0.15
PEAK_CUTS_DB = (-3.0, -4.5, -6.0)           # for one, two and more boundaries
MAX_CUT_DB = -12.0
REPORT_FREQUENCIES_HZ = (20, 40, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 2000, 4000, 8000)

# Usable numbers: outside these, or not a number at all, is an error.
LIMITS = {
    'baffle_width_m': (0.03, 3.0, 'm'), 'front_wall_m': (0.01, 50.0, 'm'), 'side_wall_m': (0.01, 50.0, 'm'),
    'floor_m': (0.01, 50.0, 'm'), 'ceiling_m': (0.01, 50.0, 'm'), 'distance_m': (0.01, 50.0, 'm'),
    'speed_of_sound_mps': (300.0, 370.0, 'm/s'), 'freq_hz': (0.1, 200000.0, 'Hz'),
    'sub_crossover_hz': (40.0, 200.0, 'Hz'), 'limiter_dbfs': (-200.0, 200.0, 'dBFS'),
    'tweeter_hpf_hz': (1.0, 10000.0, 'Hz'), 'sub_delay_ms': (-10000.0, 10000.0, 'ms'),
    'play_minutes': (0.001, 1000000.0, 'minutes'), 'sweep_ceiling_dbfs': (-200.0, 200.0, 'dBFS'),
    'identify_ceiling_dbfs': (-200.0, 200.0, 'dBFS'), 'requested_shelf_gain_db': (MAX_CUT_DB, 200.0, 'dB')}
# Safe numbers: a usable one outside these is the verdict FAIL. None is no limit on that side.
SAFETY_LIMITS = {
    'limiter_dbfs': (-12.0, -0.1, 'dBFS', 'LIMITER_UNSAFE'),
    'tweeter_hpf_hz': (800.0, None, 'Hz', 'TWEETER_HPF_UNSAFE'),
    'sub_delay_ms': (0.0, 20.0, 'ms', 'SUB_DELAY_UNSAFE'),
    'play_minutes': (None, 240.0, 'minutes', 'PLAY_TIME_UNSAFE'),
    'sweep_ceiling_dbfs': (None, -12.0, 'dBFS', 'SWEEP_LEVEL_UNSAFE'),
    'identify_ceiling_dbfs': (None, -20.0, 'dBFS', 'IDENTIFY_LEVEL_UNSAFE'),
    'requested_shelf_gain_db': (None, 0.0, 'dB', 'BOOST_REFUSED')}

MOUNTINGS = ('surface', 'flush')
LAYOUTS = {'stereo': (False, False), 'stereo_sub': (False, True), 'biamp': (True, False),
           'biamp_sub': (True, True)}       # (bi-amped, with a subwoofer)
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
# Every field and its default. None stands for a value that is not given.
DEFAULTS = {
    'baffle_width_m': None, 'front_wall_m': None, 'side_wall_m': None, 'floor_m': None, 'ceiling_m': None,
    'mounting': 'surface', 'voiced_for_free_space': True, 'speed_of_sound_mps': DEFAULT_SPEED_OF_SOUND_MPS,
    'layout': 'stereo', 'tweeter_hpf_hz': None, 'sub_crossover_hz': 80.0, 'sub_delay_ms': 0.0,
    'sample_rate_hz': 48000, 'limiter_dbfs': -1.0, 'sweep_ceiling_dbfs': -12.0, 'identify_ceiling_dbfs': -20.0,
    'play_minutes': 120.0, 'requested_shelf_gain_db': None}
REQUIRED = frozenset(name for name, value in DEFAULTS.items() if value is not None) | {'baffle_width_m'}

MAX_INPUT_BYTES, MAX_INPUT_DEPTH, MAX_PLACEMENTS = 64 * 1024, 8, 64

PRESETS = {
    'corner-shelf-bookshelf': {
        'description': 'bookshelf speaker on a shelf in the corner, close to two walls and the shelf',
        'baffle_width_m': 0.20, 'front_wall_m': 0.18, 'side_wall_m': 0.19, 'floor_m': 0.15, 'ceiling_m': 1.30},
    'workbench-wall-bracket': {
        'description': 'small speaker on a wall bracket over the workbench',
        'baffle_width_m': 0.18, 'front_wall_m': 0.16, 'side_wall_m': 1.50, 'floor_m': 0.55, 'ceiling_m': 1.25},
    'free-standing-two-car-garage': {
        'description': 'speaker on a stand in the room, far from the walls',
        'baffle_width_m': 0.23, 'front_wall_m': 1.40, 'side_wall_m': 1.70, 'floor_m': 1.00, 'ceiling_m': 1.75},
    'flush-soffit-woodshop': {
        'description': 'speaker flush in the wall of a woodshop, no reflection from the front wall',
        'baffle_width_m': 0.25, 'mounting': 'flush', 'side_wall_m': 1.60, 'floor_m': 1.50, 'ceiling_m': 1.25},
    'under-cabinet-monitor': {
        'description': 'monitor on the bench under a wall cabinet',
        'baffle_width_m': 0.16, 'front_wall_m': 0.15, 'floor_m': 0.14, 'ceiling_m': 0.30},
    'ceiling-bracket-gym': {
        'description': 'bi-amped speaker under the ceiling of a garage gym, with a subwoofer',
        'baffle_width_m': 0.28, 'front_wall_m': 0.40, 'side_wall_m': 0.80, 'floor_m': 2.30, 'ceiling_m': 0.35,
        'layout': 'biamp_sub', 'tweeter_hpf_hz': 2000.0, 'sub_delay_ms': 3.5, 'limiter_dbfs': -3.0},
    'driveway-open-bay': {
        'description': 'speaker without a baffle step correction in the open door, no wall near',
        'baffle_width_m': 0.30, 'floor_m': 1.25, 'voiced_for_free_space': False, 'limiter_dbfs': -3.0},
    'biamp-wall-shelf': {
        'description': 'bi-amped speaker on a deep wall shelf',
        'baffle_width_m': 0.22, 'front_wall_m': 0.19, 'side_wall_m': 1.35, 'floor_m': 0.17, 'ceiling_m': 1.25,
        'layout': 'biamp', 'tweeter_hpf_hz': 2500.0},
    'unsafe-boost-attempt': {
        'description': 'asks for a boost of 6 dB against a null of the wall; refused',
        'baffle_width_m': 0.23, 'front_wall_m': 0.80, 'side_wall_m': 1.30, 'requested_shelf_gain_db': 6.0},
}

# Shelf mode.
SHELF_PLACEMENTS = {                        # (practical, theoretical) maximum of the boundary gain in dB
    'free_space_4pi': (0.0, 0.0), 'near_wall_2pi': (4.5, 6.0), 'wall_ceiling_pi': (7.0, 9.0),
    'corner_pi_over_2': (9.5, 12.0)}
SHELF_ENCLOSURES = ('sealed', 'ported')
FULL_LOADING_M = 0.15
FULL_BSC_DB = 6.0
FLAT_TILT_DB, HEAVY_TILT_DB = 1.0, 6.0
MAX_LOWSHELF_CUT_DB, MAX_HIGHSHELF_CUT_DB = 9.0, 6.0
SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE = 18.0, 0.75
# Inclusive, but shelf_q must be above its lower limit.
SHELF_INPUT_LIMITS = {
    'baffle_width_m': (0.08, 1.0, ' m'), 'passive_bsc_db': (0.0, 6.0, ' dB'), 'wall_distance_m': (0.0, 5.0, ' m'),
    'shelf_q': (0.1, 0.7071, ''), 'limiter_db': (-12.0, -0.1, ' dBFS'), 'fb_hz': (10.0, 120.0, ' Hz'),
    'sub_hpf_hz': (10.0, 120.0, ' Hz')}
SHELF_REQUIRED = ('baffle_width_m', 'passive_bsc_db', 'placement', 'wall_distance_m')
SHELF_DEFAULTS = {
    **dict.fromkeys(SHELF_REQUIRED), 'shelf_q': 0.7071, 'limiter_db': -1.0, 'enclosure_type': 'sealed', 'fb_hz': None,
    'sub_hpf_hz': None, 'boost_baffle_step_bass': False}

BAFFLE_AND_BOUNDARY_BALANCED = 'BAFFLE_AND_BOUNDARY_BALANCED'
BOUNDARY_BASS_BLOAT_LOWSHELF_CUT = 'BOUNDARY_BASS_BLOAT_LOWSHELF_CUT'
BAFFLE_STEP_LOSS_HIGHSHELF_CUT = 'BAFFLE_STEP_LOSS_HIGHSHELF_CUT'
CORNER_LOADING_HEAVY_TRIM_WARN = 'CORNER_LOADING_HEAVY_TRIM_WARN'
NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED = 'NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED'

SHELF_PRESETS = {
    'full_bsc_bookshelf_free_space_balanced': {
        'description': 'hi-fi bookshelf with full BSC on a stand, away from the walls: balanced',
        'baffle_width_m': 0.20, 'passive_bsc_db': 6.0, 'placement': 'free_space_4pi', 'wall_distance_m': 2.0},
    'full_bsc_bookshelf_garage_corner_lowshelf_cut': {
        'description': 'the same kind of ported bookshelf pushed into a garage corner: muddy, low shelf cut',
        'baffle_width_m': 0.20, 'passive_bsc_db': 6.0, 'placement': 'corner_pi_over_2', 'wall_distance_m': 0.10,
        'enclosure_type': 'ported', 'fb_hz': 48.0},
    'uncompensated_pro_monitor_free_space_highshelf_cut': {
        'description': 'pro wall monitor without BSC on a stand: thin, high shelf cut',
        'baffle_width_m': 0.25, 'passive_bsc_db': 0.0, 'placement': 'free_space_4pi', 'wall_distance_m': 2.0},
    'half_bsc_wall_bracket_garage_moderate': {
        'description': 'speaker with half BSC on a wall bracket: a little too much bass, small low shelf cut',
        'baffle_width_m': 0.18, 'passive_bsc_db': 3.0, 'placement': 'near_wall_2pi', 'wall_distance_m': 0.12},
    'unsafe_boost_baffle_step_bass': {
        'description': 'asks to boost the bass against the baffle step; refused',
        'baffle_width_m': 0.25, 'passive_bsc_db': 0.0, 'placement': 'free_space_4pi', 'wall_distance_m': 2.0,
        'boost_baffle_step_bass': True},
    'unsafe_shelf_q_1_1': {
        'description': 'asks for a shelf with a Q of 1.1, which overshoots; refused',
        'baffle_width_m': 0.20, 'passive_bsc_db': 6.0, 'placement': 'corner_pi_over_2', 'wall_distance_m': 0.10,
        'shelf_q': 1.1},
}

STATUSES = ('PASS', 'WARN', 'FAIL')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a '
               'cut, and start at a low volume.')
PROPOSAL_NOTE = ('# Offline proposal: replace both device placeholders, and check the channel order with the '
                 'amplifiers off.')
NO_BOOST = 'Never boost a null: the reflection gets the same boost, so they still cancel.'


class BaffleStepBoundaryError(ValueError):
    """A refusal with a stable ``code``. The message starts with the name of the parameter."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


class BaffleStepSafetyError(BaffleStepBoundaryError):
    """Usable values that break a safety limit: nothing is given out for them."""

    def __init__(self, message):
        super().__init__(message, 'unsafe')


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits=None):
    low, high, unit = limits or LIMITS[name]
    try:
        usable = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:                   # an int that is too large for a float
        usable = False
    if not usable:
        raise BaffleStepBoundaryError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise BaffleStepBoundaryError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    return value


def _label(value):
    """A name from outside, short and printable."""
    return ascii(value if len(value) <= 40 else value[:40] + '...')[1:-1] if type(value) is str else 'field'


def _tidy(value, digits=3):
    return round(value, digits) + 0.0


def _preset(name):
    return PRESETS[_choice(name, 'preset', tuple(PRESETS))]


def _setup(preset, values):
    """All fields, validated. None in ``values`` stands for a value that is not given."""
    for name in values:
        if name not in DEFAULTS:
            raise BaffleStepBoundaryError(f'{_label(name)}: is not a known field', 'unknown_field')
    base = {} if preset is None else {key: value for key, value in _preset(preset).items() if key != 'description'}
    setup = {**DEFAULTS, **base, **{name: value for name, value in values.items() if value is not None}}
    for name, value in setup.items():
        if value is None:
            if name in REQUIRED:
                raise BaffleStepBoundaryError(f'{name}: is required', 'missing_field')
        elif name in LIMITS:
            setup[name] = _number(value, name)
    _choice(setup['mounting'], 'mounting', MOUNTINGS)
    _choice(setup['layout'], 'layout', tuple(LAYOUTS))
    _choice(setup['sample_rate_hz'], 'sample_rate_hz', SAMPLE_RATES_HZ)
    if type(setup['voiced_for_free_space']) is not bool:
        raise BaffleStepBoundaryError('voiced_for_free_space: must be true or false')
    if setup['mounting'] == 'flush' and setup['front_wall_m'] is not None:
        raise BaffleStepBoundaryError('front_wall_m: cannot be given for a flush mounting', 'conflict')
    return setup


# ---- baffle step ---------------------------------------------------------------------------------
def baffle_step_frequency_hz(baffle_width_m):
    """f3 = 115 / W: the center of the baffle step, where half of its 6 dB is reached."""
    return BAFFLE_STEP_CONSTANT / _number(baffle_width_m, 'baffle_width_m')


def baffle_step_edges_hz(baffle_width_m):
    """(f3 / 3, 3 f3), between which 80 % of the step in dB happens."""
    center = baffle_step_frequency_hz(baffle_width_m)
    return center / 3, center * 3


def baffle_step_response_db(freq_hz, baffle_width_m):
    """The lift 6 / (1 + (f / f3)^2) dB of 2 pi loading: +6 far below f3, +3 at f3 and 0 far above.

    It is relative to the high-frequency level. The free-standing speaker itself has ``baffle_diffraction_loss_db``.
    """
    ratio = _number(freq_hz, 'freq_hz') / baffle_step_frequency_hz(baffle_width_m)
    return STEP_DB / (1 + ratio * ratio)


def baffle_diffraction_loss_db(freq_hz, baffle_width_m):
    """The level on axis of a free-standing speaker, relative to its high frequencies: -6 dB far below f3, 0 above."""
    return -baffle_step_response_db(freq_hz, baffle_width_m)


# ---- boundaries ----------------------------------------------------------------------------------
def _one_boundary_db(freq, distance, speed):
    ratio = freq * 8 * distance / speed
    return STEP_DB / (1 + ratio * ratio)


def boundary_loading_gain_db(freq_hz, regime, distance_m=None, speed_of_sound_mps=DEFAULT_SPEED_OF_SOUND_MPS):
    """The coherent gain over free space for a regime of ``REGIMES`` with every boundary at the same distance.

    At most 0, 6, 12 or 18 dB. It falls with the frequency and with the distance. Half of it is the practical figure.
    """
    count = REGIMES[_choice(regime, 'regime', tuple(REGIMES))][0]
    freq, speed = _number(freq_hz, 'freq_hz'), _number(speed_of_sound_mps, 'speed_of_sound_mps')
    if distance_m is None and not count:
        return 0.0
    return count * _one_boundary_db(freq, _number(distance_m, 'distance_m'), speed)


def sbir_null_hz(distance_m, speed_of_sound_mps=DEFAULT_SPEED_OF_SOUND_MPS):
    """The first cancellation c / (4 d)."""
    return _number(speed_of_sound_mps, 'speed_of_sound_mps') / (4 * _number(distance_m, 'distance_m'))


def sbir_peak_hz(distance_m, speed_of_sound_mps=DEFAULT_SPEED_OF_SOUND_MPS):
    """The first reinforcement c / (2 d)."""
    return 2 * sbir_null_hz(distance_m, speed_of_sound_mps)


def _distances(setup):
    return {name: setup[name] for name in BOUNDARIES if setup[name] is not None}


def _loading_db(setup, freq):
    """The coherent gain of the three nearest boundaries. A flush front wall is always one of them."""
    flush = setup['mounting'] == 'flush'
    nearest = sorted(_distances(setup).values())[:MAX_BOUNDARIES - flush]
    gain = sum(_one_boundary_db(freq, distance, setup['speed_of_sound_mps']) for distance in nearest)
    return gain + (baffle_step_response_db(freq, setup['baffle_width_m']) if flush else 0.0)


def _excess_db(setup, freq):
    """The practical level over that of high frequencies, which a cut may take out; negative is a lack of bass."""
    excess = PRACTICAL_SHARE * _loading_db(setup, freq)
    if not setup['voiced_for_free_space']:
        excess += PRACTICAL_SHARE * baffle_diffraction_loss_db(freq, setup['baffle_width_m'])
    return excess


def _regime(setup):
    """The regime whose coherent limit is the nearest to the gain that is used, so the name fits the figures."""
    count = int(_loading_db(setup, SHELF_REFERENCE_HZ) / STEP_DB + 0.5)
    return list(REGIMES)[min(max(count, setup['mounting'] == 'flush'), MAX_BOUNDARIES)]


def _boundary_report(setup):
    rows = []
    for name, distance in _distances(setup).items():
        null = sbir_null_hz(distance, setup['speed_of_sound_mps'])
        critical = CRITICAL_BAND_HZ[0] <= _tidy(null, 6) <= CRITICAL_BAND_HZ[1]
        rows.append({'boundary': name[:-2], 'distance_m': distance, 'null_hz': _tidy(null), 'peak_hz': _tidy(2 * null),
                     'critical_null': critical,
                     'position': 'mid_bass' if critical else 'above' if null > CRITICAL_BAND_HZ[1] else 'below'})
    return rows


# ---- compensation --------------------------------------------------------------------------------
def assert_cut_only(filters):
    """The filters, if every gain is a finite number from -12 to 0 dB."""
    for index, item in enumerate(filters):
        gain = _number(item['gain_db'], f'filters[{index}].gain_db', (-1e6, 1e6, 'dB'))
        if not MAX_CUT_DB <= gain <= 0:
            raise BaffleStepSafetyError(f'filters[{index}].gain_db: must be from {MAX_CUT_DB:g} to 0 dB; '
                                        'a boost is refused')
    return filters


def _shelf_limit_db(setup):
    """The deepest shelf, 0 or less: the estimated lift in whole 0.01 dB, never rounded up to more than the lift."""
    lift = min(max(_excess_db(setup, SHELF_REFERENCE_HZ), 0.0), -MAX_CUT_DB)
    return -math.floor(round(lift * 100, 9)) / 100 + 0.0


def _shelf(setup):
    """The low shelf against the boundary lift, or None. A requested one is not deeper than the lift."""
    gain, requested = _shelf_limit_db(setup), setup['requested_shelf_gain_db']
    if requested is not None:
        gain = _tidy(max(requested, gain), 2)
    if gain == 0 or requested is None and gain > -MIN_SHELF_DB:
        return None
    lift = _excess_db(setup, SHELF_REFERENCE_HZ)
    low, high = SHELF_LIMITS_HZ
    corner = high
    for step in range(48 * 8):              # to the first frequency where half of the lift is left
        freq = SHELF_REFERENCE_HZ * 2 ** (step / 48)
        if _excess_db(setup, freq) <= lift / 2:
            corner = freq
            break
    return {'type': 'Lowshelf', 'freq_hz': _tidy(min(max(corner, low), high), 1), 'q': SHELF_Q, 'gain_db': gain,
            'reason': 'low-frequency lift of the boundaries'}


def _peaks(setup):
    """One cut for each reinforcement peak in the band; peaks that are close to each other share one."""
    clusters = []
    distances = _distances(setup)
    speed = setup['speed_of_sound_mps']
    nulls = {name: sbir_null_hz(distance, speed) for name, distance in distances.items()}
    for name in sorted(distances, key=distances.get, reverse=True):
        peak = 2 * nulls[name]
        if not PEAK_BAND_HZ[0] <= peak <= PEAK_BAND_HZ[1]:
            continue
        if any(abs(peak - odd * null) <= NULL_GUARD * odd * null
               for other, null in nulls.items() if other != name for odd in (1, 3, 5)):
            continue                        # a cut would make the dip of the other boundary deeper
        if clusters and (peak - clusters[-1][0][1]) / peak <= CLUSTER_RATIO:
            clusters[-1].append((name, peak))
        else:
            clusters.append([(name, peak)])
    return [{'type': 'Peaking', 'freq_hz': _tidy(math.prod(peak for _, peak in cluster) ** (1 / len(cluster)), 1),
             'q': PEAK_Q, 'gain_db': PEAK_CUTS_DB[min(len(cluster), len(PEAK_CUTS_DB)) - 1],
             'reason': 'first peak of ' + ' and '.join(BOUNDARIES[name] for name, _ in cluster)}
            for cluster in clusters]


def _compensation(setup):
    shelf = _shelf(setup)
    return assert_cut_only(([shelf] if shelf else []) + _peaks(setup))


def compensation_filters(preset=None, **values):
    """The cuts for a placement. Values that break a safety limit raise BaffleStepSafetyError."""
    setup = _setup(preset, values)
    _refuse_unsafe(setup)
    return _compensation(setup)


# ---- safety --------------------------------------------------------------------------------------
def _finding(status, code, message, recommendation=None):
    return {'status': status, 'code': code, 'message': message, 'recommendation': recommendation}


def safety_findings(*, biamped=False, **values):
    """The FAIL findings of any values of ``SAFETY_LIMITS``; an empty list is safe. Limits are inclusive.

    A bi-amped speaker without a ``tweeter_hpf_hz`` fails.
    """
    if type(biamped) is not bool:
        raise BaffleStepBoundaryError('biamped: must be true or false')
    found = []
    if biamped and values.get('tweeter_hpf_hz') is None:
        found.append(_finding('FAIL', 'TWEETER_HPF_MISSING', 'tweeter_hpf_hz: a bi-amped tweeter needs a high-pass of '
                              '800 Hz or more.', 'State the crossover frequency of the tweeter.'))
    for name, value in values.items():
        if name not in SAFETY_LIMITS:
            raise BaffleStepBoundaryError(f'{_label(name)}: is not a safety value', 'unknown_field')
        if value is None:
            continue
        value, (low, high, unit, code) = _number(value, name), SAFETY_LIMITS[name]
        if (low is None or value >= low) and (high is None or value <= high):
            continue
        allowed = (f'{high:g} {unit} or less' if low is None else f'{low:g} {unit} or more' if high is None
                   else f'from {low:g} to {high:g} {unit}')
        found.append(_finding('FAIL', code, f'{name}: {value:.10g} {unit} is refused; it must be {allowed}.',
                              f'Move the speaker instead. {NO_BOOST}' if code == 'BOOST_REFUSED'
                              else f'Set {name} to {allowed}.'))
    return found


def _setup_safety(setup):
    biamped = LAYOUTS[setup['layout']][0]
    return safety_findings(biamped=biamped, **{name: setup[name] for name in SAFETY_LIMITS
                                               if biamped or name != 'tweeter_hpf_hz'})


def _refuse_unsafe(setup):
    unsafe = _setup_safety(setup)
    if unsafe:
        raise BaffleStepSafetyError(' '.join(item['message'] for item in unsafe))


# ---- report --------------------------------------------------------------------------------------
def _shelf_findings(setup):
    requested, limit = setup['requested_shelf_gain_db'], _shelf_limit_db(setup)
    if requested is None or requested >= limit:
        return []
    return [_finding('WARN', 'SHELF_LIMITED', f'requested_shelf_gain_db: {requested:.10g} dB is a deeper cut than the '
                     f'estimated lift of {-limit + 0.0:g} dB, so the shelf is limited to {limit:g} dB.',
                     'A deeper cut would thin out the bass.')]


def _null_finding(row, speed):
    name = BOUNDARIES[row['boundary'] + '_m']
    move = 'Move the speaker' if name.endswith('wall') else 'Change the height of the speaker'
    advice = (f'{move} to less than {CLOSE_M:.2f} m from the {name}, which moves the null above '
              f'{sbir_null_hz(CLOSE_M, speed):.0f} Hz, or to more than {FAR_M:.2f} m, which moves it below '
              f'{sbir_null_hz(FAR_M, speed):.0f} Hz, where a subwoofer can play. {NO_BOOST}')
    if row['boundary'] != 'front_wall':
        advice += ' At a seat off the axis of this reflection the real null is higher, so measure it.'
    return _finding('WARN', 'NULL_IN_MID_BASS', f"The {name} at {row['distance_m']:g} m cancels at "
                    f"{row['null_hz']:.0f} Hz, in the critical band from {CRITICAL_BAND_HZ[0]:g} to "
                    f'{CRITICAL_BAND_HZ[1]:g} Hz.', advice)


def analyze_placement(preset=None, **values):
    """Judge one speaker position: a JSON dict whose ``status`` is PASS, WARN or FAIL, the worst of all findings.

    The arguments are the fields of ``DEFAULTS`` and replace those of the ``preset``. With FAIL there are no filters.
    """
    setup = _setup(preset, values)
    findings, rows = _setup_safety(setup), _boundary_report(setup)
    unsafe, biamped, sub = bool(findings), *LAYOUTS[setup['layout']]
    findings += [_null_finding(row, setup['speed_of_sound_mps']) for row in rows if row['critical_null']]
    findings += _shelf_findings(setup)
    if not biamped and setup['tweeter_hpf_hz'] is not None:
        findings.append(_finding('WARN', 'UNUSED_SETTING', 'tweeter_hpf_hz: is not used, as the layout is not '
                                 'bi-amped.', 'Set the layout to biamp or biamp_sub if it is.'))
    if not sub and setup['sub_delay_ms']:
        findings.append(_finding('WARN', 'UNUSED_SETTING', 'sub_delay_ms: is not used, as the layout has no '
                                 'subwoofer.', 'Set the layout to stereo_sub or biamp_sub if there is one.'))
    if not rows:
        findings.append(_finding('PASS', 'NO_BOUNDARY', 'No boundary distance is given, so no null was judged.'))
    elif not any(row['critical_null'] for row in rows):
        findings.append(_finding('PASS', 'NO_NULL_IN_MID_BASS', 'No first null of a given boundary is in the '
                                 'critical band.'))
    width, regime = setup['baffle_width_m'], _regime(setup)
    low, high = baffle_step_edges_hz(width)
    status = max((item['status'] for item in findings), key=STATUSES.index)
    coherent = _loading_db(setup, SHELF_REFERENCE_HZ)
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'status': status,
        'ok': status != 'FAIL', 'preset': preset, 'inputs': setup,
        'baffle_step': {'center_hz': _tidy(baffle_step_frequency_hz(width)), 'lower_edge_hz': _tidy(low),
                        'upper_edge_hz': _tidy(high), 'step_db': STEP_DB},
        'loading': {'regime': regime, 'solid_angle': REGIMES[regime][1], 'reference_hz': SHELF_REFERENCE_HZ,
                    'coherent_gain_db': _tidy(coherent), 'practical_gain_db': _tidy(PRACTICAL_SHARE * coherent),
                    'practical_excess_db': _tidy(_excess_db(setup, SHELF_REFERENCE_HZ))},
        'boundaries': rows,
        'curve': [{'freq_hz': freq, 'baffle_step_lift_db': _tidy(baffle_step_response_db(freq, width)),
                   'free_standing_db': _tidy(baffle_diffraction_loss_db(freq, width)),
                   'coherent_loading_db': _tidy(_loading_db(setup, freq)),
                   'practical_loading_db': _tidy(PRACTICAL_SHARE * _loading_db(setup, freq))}
                  for freq in REPORT_FREQUENCIES_HZ],
        'compensation': {'cut_only': True, 'refused': unsafe, 'filters': [] if unsafe else _compensation(setup)},
        'findings': findings, 'safety_note': SAFETY_NOTE}


def compare_placements(placements):
    """The reports of ``{name: fields}``, the best first: by status, then nulls in the mid-bass, then bass lift.

    The fields can include a ``preset``. The status is the worst one.
    """
    if type(placements) is not dict or not 1 <= len(placements) <= MAX_PLACEMENTS:
        raise BaffleStepBoundaryError(f'placements: must be an object of 1 to {MAX_PLACEMENTS} placements')
    rows = []
    for name, fields in placements.items():
        if type(name) is not str or not 0 < len(name) <= 64 or not name.isprintable():
            raise BaffleStepBoundaryError('placements: every name must have 1 to 64 printable characters')
        if type(fields) is not dict:
            raise BaffleStepBoundaryError(f'placements[{_label(name)}]: must be an object')
        try:
            report = _analyze_fields(fields)
        except BaffleStepBoundaryError as error:
            raise BaffleStepBoundaryError(f'placements[{_label(name)}].{error.message}', error.code) from None
        rows.append({'name': name, 'status': report['status'], 'regime': report['loading']['regime'],
                     'baffle_step_hz': report['baffle_step']['center_hz'],
                     'practical_gain_db': report['loading']['practical_gain_db'],
                     'practical_excess_db': report['loading']['practical_excess_db'],
                     'critical_nulls_hz': [row['null_hz'] for row in report['boundaries'] if row['critical_null']],
                     'filters': report['compensation']['filters'],
                     'refusals': [item['message'] for item in report['findings'] if item['status'] == 'FAIL']})
    rows.sort(key=lambda row: (STATUSES.index(row['status']), len(row['critical_nulls_hz']),
                               abs(row['practical_excess_db']), row['name']))
    status = max((row['status'] for row in rows), key=STATUSES.index)
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'status': status,
            'ok': status != 'FAIL', 'placements': rows, 'safety_note': SAFETY_NOTE}


def list_presets():
    """The values of all presets by name."""
    return {name: dict(values) for name, values in PRESETS.items()}


def thresholds():
    """Every limit that is judged by, as JSON."""
    return {
        'schema_version': SCHEMA_VERSION,
        'safety': {name: {'min': low, 'max': high, 'unit': unit, 'code': code}
                   for name, (low, high, unit, code) in SAFETY_LIMITS.items()},
        'usable': {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in LIMITS.items()},
        'critical_band_hz': list(CRITICAL_BAND_HZ), 'close_m': CLOSE_M, 'far_m': FAR_M,
        'baffle_step_constant_hz_m': BAFFLE_STEP_CONSTANT,
        'regimes': {name: {'solid_angle': angle, 'max_coherent_gain_db': count * STEP_DB,
                           'max_practical_gain_db': count * STEP_DB * PRACTICAL_SHARE}
                    for name, (count, angle) in REGIMES.items()},
        'max_input_bytes': MAX_INPUT_BYTES, 'max_input_depth': MAX_INPUT_DEPTH}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _tweeter_channels(layout):
    return [2, 3] if LAYOUTS[layout][0] else None


def _assert_config_safe(config, tweeter_channels=None, port_tuning_hz=None):
    """Refuse a configuration with any boost, an unsafe limiter, delay or tweeter high-pass, or a linter finding."""
    if type(config) is not dict or type(config.get('filters')) is not dict:
        raise BaffleStepBoundaryError('config: must be a configuration with filters')
    gains = [(f'mixers.{name}', source.get('gain', 0.0)) for name, mixer in config.get('mixers', {}).items()
             for target in mixer['mapping'] for source in target['sources']]
    for name, item in config['filters'].items():
        parameters = item['parameters']
        if 'gain' in parameters:
            gains.append((f'filters.{name}', parameters['gain']))
        for key, field in ((('Limiter', 'clip_limit'), 'limiter_dbfs'), (('Delay', 'delay'), 'sub_delay_ms')):
            if item['type'] == key[0]:
                unsafe = safety_findings(**{field: parameters[key[1]]})
                if unsafe:
                    raise BaffleStepSafetyError(unsafe[0]['message'])
        if name == 'tweeter_highpass':
            unsafe = safety_findings(tweeter_hpf_hz=parameters['freq'])
            if unsafe:
                raise BaffleStepSafetyError(unsafe[0]['message'])
    for label, gain in gains:
        if _number(gain, f'{label}.gain', (-1e6, 1e6, 'dB')) > 0:
            raise BaffleStepSafetyError(f'{label}.gain: a boost is refused')
    options = {} if tweeter_channels is None else {'speaker_mode': 'biamp', 'tweeter_channels': tweeter_channels}
    if port_tuning_hz is not None:          # the main speakers are ported
        options.update(ported_sub_channels=[0, 1], port_tuning_hz=port_tuning_hz)
    try:
        lint = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise BaffleStepSafetyError(f'config: {error}') from None
    if lint['verdict'] != 'pass':
        raise BaffleStepSafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def _devices(sample_rate_hz, outputs):
    return {
        'samplerate': sample_rate_hz, 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}}


def _config(setup):
    biamped, sub = LAYOUTS[setup['layout']]
    outputs = 2 + 2 * biamped + sub
    filters, woofer, tweeter, low = {}, [], ['tweeter_highpass'], ['subsonic_highpass', 'sub_lowpass', 'sub_delay']
    for index, item in enumerate(_compensation(setup), 1):
        name = f"cut_{index}_{item['type'].lower()}"
        filters[name] = {'type': 'Biquad', 'parameters': {'type': item['type'], 'freq': item['freq_hz'],
                                                          'q': item['q'], 'gain': item['gain_db']}}
        woofer.append(name)
    if sub:
        filters['mains_highpass'] = _combo('LinkwitzRileyHighpass', setup['sub_crossover_hz'], 4)
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', setup['sub_crossover_hz'], 4)
        filters['subsonic_highpass'] = _combo('ButterworthHighpass', 20.0, 2)
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': setup['sub_delay_ms'], 'unit': 'ms',
                                                                'subsample': False}}
        woofer.append('mains_highpass')
    if biamped:
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', setup['tweeter_hpf_hz'], 4)
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', setup['tweeter_hpf_hz'], 4)
        woofer.append('woofer_lowpass')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_dbfs'],
                                                                   'soft_clip': False}}
    config = {
        'title': 'Boundary compensation, cut-only',
        'devices': _devices(setup['sample_rate_hz'], outputs),
        'filters': filters}
    steps = []
    if outputs > 2:
        routes = [[(0, 0.0)], [(1, 0.0)]] * (1 + biamped)
        if sub:
            routes.append([(0, -6.1), (1, -6.1)])       # the sum of both stays below 0 dB
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': outputs},
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain, 'inverted': False}
                                                   for channel, gain in sources]}
                        for dest, sources in enumerate(routes)]}}
        steps.append({'type': 'Mixer', 'name': 'outputs'})
    for channels, names in (([0, 1], woofer), ([2, 3] if biamped else [], tweeter),
                            ([outputs - 1] if sub else [], low)):
        if channels:
            steps.append({'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']})
    config['pipeline'] = steps
    return config


def build_camilladsp_config(preset=None, **values):
    """A CamillaDSP 4.1 configuration as a dict, checked by ``dsp_linter`` to have no violation and no warning.

    Outputs: 0 and 1 are the speakers, or the woofers if bi-amped; then 2 and 3 are the tweeters. A subwoofer is the
    last one. The cuts are only on 0 and 1. The devices are placeholders. Unsafe values raise BaffleStepSafetyError.
    """
    setup = _setup(preset, values)
    _refuse_unsafe(setup)
    config = _config(setup)
    _assert_config_safe(config, _tweeter_channels(setup['layout']))
    return config


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent):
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
    try:
        outputs = config['devices']['playback']['channels']
        _assert_config_safe(config, [2, 3] if outputs > 3 else None)      # only bi-amped layouts have so many
        return '\n'.join(_yaml_lines(config, 0)) + '\n'
    except (KeyError, TypeError, AttributeError):
        raise BaffleStepBoundaryError('config: is not a configuration of build_camilladsp_config') from None


# ---- shelf mode ----------------------------------------------------------------------------------
def _shelf_number(value, name):
    low, high, unit = SHELF_INPUT_LIMITS[name]
    if type(value) not in (int, float) or not abs(value) < math.inf:        # also refuses NaN
        raise BaffleStepBoundaryError(f'{name}: must be a finite number')
    if not low <= value <= high or name == 'shelf_q' and value == low:
        raise BaffleStepSafetyError(f'{name}: is refused; it must be ' + (
            f'above {low:g} and at most {high:g}, as a steeper shelf overshoots' if name == 'shelf_q'
            else f'from {low:g} to {high:g}{unit}'))
    return float(value) + 0.0               # no -0.0


def subsonic_floor_hz(fb_hz):
    """The lowest high-pass that protects a box with this port tuning."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE * _shelf_number(fb_hz, 'fb_hz'))


def _shelf_setup(preset, values):
    """All fields of ``SHELF_DEFAULTS``, validated. None in ``values`` stands for a value that is not given."""
    for name in values:
        if name not in SHELF_DEFAULTS:
            raise BaffleStepBoundaryError(f'{_label(name)}: is not a known field', 'unknown_field')
    base = {}
    if preset is not None:
        if type(preset) is str and preset in PRESETS:
            raise BaffleStepBoundaryError(f'preset: {preset} is a placement preset; use "analyze --preset {preset}"')
        base = {key: value for key, value in SHELF_PRESETS[_choice(preset, 'preset', tuple(SHELF_PRESETS))].items()
                if key != 'description'}
    setup = {**SHELF_DEFAULTS, **base, **{name: value for name, value in values.items() if value is not None}}
    if type(setup['boost_baffle_step_bass']) is not bool:
        raise BaffleStepBoundaryError('boost_baffle_step_bass: must be true or false')
    if setup['boost_baffle_step_bass']:
        raise BaffleStepSafetyError('boost_baffle_step_bass: is refused; 6 dB more bass takes four times the amplifier '
                                    'power and twice the cone excursion. The high shelf cut gives the same balance.')
    for name in SHELF_REQUIRED:
        if setup[name] is None:
            raise BaffleStepBoundaryError(f'{name}: is required', 'missing_field')
    _choice(setup['placement'], 'placement', tuple(SHELF_PLACEMENTS))
    _choice(setup['enclosure_type'], 'enclosure_type', SHELF_ENCLOSURES)
    for name in SHELF_INPUT_LIMITS:
        if setup[name] is not None:
            setup[name] = _shelf_number(setup[name], name)
    floor = SUBSONIC_FLOOR_HZ
    if setup['enclosure_type'] == 'ported':
        if setup['fb_hz'] is None:
            raise BaffleStepBoundaryError('fb_hz: is required for a ported enclosure', 'missing_field')
        floor = subsonic_floor_hz(setup['fb_hz'])
        if setup['sub_hpf_hz'] is not None and setup['sub_hpf_hz'] < floor:
            raise BaffleStepSafetyError(f"sub_hpf_hz: {setup['sub_hpf_hz']:.10g} Hz is refused; a port tuned to "
                                        f"{setup['fb_hz']:.10g} Hz needs {floor:.10g} Hz or more")
    if setup['sub_hpf_hz'] is None:
        setup['sub_hpf_hz'] = floor
    return setup


def shelf_boundary_gain_db(placement, wall_distance_m):
    """The practical boundary gain of the shelf mode: its maximum up to 0.15 m, then falling with 0.15 / d."""
    most = SHELF_PLACEMENTS[_choice(placement, 'placement', tuple(SHELF_PLACEMENTS))][0]
    return most * (FULL_LOADING_M / max(FULL_LOADING_M, _shelf_number(wall_distance_m, 'wall_distance_m')))


def shelf_boundary_frequency_hz(baffle_width_m, wall_distance_m):
    """The lower one of 115 / W and the quarter-wave frequency of the wall, which counts as 0.15 m away or more."""
    return min(BAFFLE_STEP_CONSTANT / _shelf_number(baffle_width_m, 'baffle_width_m'),
               sbir_null_hz(max(FULL_LOADING_M, _shelf_number(wall_distance_m, 'wall_distance_m'))))


def _tilt_strategy(tilt, f_bs, f_boundary, q):
    """(strategy, its flag, the shelf in a list or an empty one) for a net bass tilt."""
    if abs(tilt) <= FLAT_TILT_DB:
        return 'flat', BAFFLE_AND_BOUNDARY_BALANCED, []
    if tilt > 0:
        kind, freq, gain = 'Lowshelf', f_boundary, -min(MAX_LOWSHELF_CUT_DB, tilt)
        strategy, flag = 'lowshelf_cut', BOUNDARY_BASS_BLOAT_LOWSHELF_CUT
        reason = 'bass lift of the boundaries'
    else:
        kind, freq, gain = 'Highshelf', f_bs, max(-MAX_HIGHSHELF_CUT_DB, tilt)
        strategy, flag = 'highshelf_cut', BAFFLE_STEP_LOSS_HIGHSHELF_CUT
        reason = 'bass loss of the baffle step, met by lowering what is above it'
    return strategy, flag, assert_cut_only([{'type': kind, 'freq_hz': _tidy(freq), 'q': q, 'gain_db': _tidy(gain),
                                             'reason': reason}])


def _shelf_config(setup, filters):
    """A stereo configuration: subsonic high-pass, at most one shelf, limiter."""
    if setup['enclosure_type'] == 'ported':             # 24 dB per octave, as the cone unloads below the tuning
        highpass = _combo('ButterworthHighpass', setup['sub_hpf_hz'], 4)
    else:
        highpass = {'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': setup['sub_hpf_hz'], 'q': 0.7071}}
    table = {'subsonic_highpass': highpass}
    for item in filters:
        table[f"baffle_{item['type'].lower()}_cut"] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    table['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_db'],
                                                                 'soft_clip': False}}
    return {'title': 'Baffle step and boundary shelf, cut-only', 'devices': _devices(48000, 2), 'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(table)}]}


def analyze_shelf(preset=None, **values):
    """The net bass tilt of a speaker and the one cut-only shelf against it, with a linted CamillaDSP configuration.

    The arguments are the fields of ``SHELF_DEFAULTS`` and replace those of the ``preset`` of ``SHELF_PRESETS``. Unsafe
    values raise BaffleStepSafetyError, so every report that is returned is safe to use as a proposal.
    """
    setup = _shelf_setup(preset, values)
    width, distance, placement = setup['baffle_width_m'], setup['wall_distance_m'], setup['placement']
    f_bs, f_boundary = BAFFLE_STEP_CONSTANT / width, shelf_boundary_frequency_hz(width, distance)
    boundary = shelf_boundary_gain_db(placement, distance)
    tilt = _tidy(setup['passive_bsc_db'] - FULL_BSC_DB + boundary, 6)       # no float noise at the edges of 1 and 6 dB
    strategy, flag, filters = _tilt_strategy(tilt, f_bs, f_boundary, setup['shelf_q'])
    flags, notes = [flag], []
    if placement == 'corner_pi_over_2' and tilt >= HEAVY_TILT_DB:
        flags.append(CORNER_LOADING_HEAVY_TRIM_WARN)
        notes.append('The corner needs a heavy trim: move the speaker out of it before you rely on EQ.')
    if tilt > MAX_LOWSHELF_CUT_DB:
        notes.append(f'The cut is limited to {MAX_LOWSHELF_CUT_DB:g} dB, so {tilt - MAX_LOWSHELF_CUT_DB:.3g} dB of the '
                     'lift stay.')
    if strategy == 'highshelf_cut':
        notes.append('The cut makes the speaker quieter. Turn it up with the volume control, never with a bass boost.')
    if setup['enclosure_type'] == 'sealed' and setup['fb_hz'] is not None:
        notes.append('fb_hz is not used: a sealed enclosure has no port.')
    config = _shelf_config(setup, filters)
    lint = _assert_config_safe(config, port_tuning_hz=setup['fb_hz'] if setup['enclosure_type'] == 'ported' else None)
    flags.append(NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED)
    most, theoretical = SHELF_PLACEMENTS[placement]
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'mode': 'shelf',
        'status': 'WARN' if CORNER_LOADING_HEAVY_TRIM_WARN in flags else 'PASS', 'ok': True, 'preset': preset,
        'inputs': setup, 'f_bs_hz': _tidy(f_bs, 6), 'boundary_gain_db': _tidy(boundary, 6),
        'max_boundary_gain_db': most, 'theoretical_max_boundary_gain_db': theoretical,
        'f_boundary_hz': _tidy(f_boundary, 6), 'net_bass_tilt_db': tilt, 'strategy': strategy, 'filters': filters,
        'flags': flags, 'notes': notes, 'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'config': config, 'yaml': render_yaml(config), 'safety_note': SAFETY_NOTE}


def list_shelf_presets():
    """The values of the presets of the shelf mode by name."""
    return {name: dict(values) for name, values in SHELF_PRESETS.items()}


# ---- input file ----------------------------------------------------------------------------------
def _depth(text):
    """The deepest nesting of a JSON text, without parsing it."""
    depth = deepest = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            deepest = max(deepest, depth)
        elif char in ']}':
            depth -= 1
    return deepest


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise BaffleStepBoundaryError('input: a field is given twice', 'invalid_input')
    return result


def _constant(name):
    raise BaffleStepBoundaryError(f'input: {name} is not a number', 'invalid_input')


def parse_input(data):
    """The object in a JSON text or bytes, with limits on the size and the nesting."""
    def refuse(reason):
        raise BaffleStepBoundaryError(f'input: {reason}', 'invalid_input') from None

    if not isinstance(data, (str, bytes)):
        refuse('must be a text or bytes')
    if len(data) > MAX_INPUT_BYTES:
        refuse(f'is larger than {MAX_INPUT_BYTES} bytes')
    try:
        if isinstance(data, str):
            data = data.encode('utf-8')
            if len(data) > MAX_INPUT_BYTES:
                refuse(f'is larger than {MAX_INPUT_BYTES} bytes')
        text = data.decode('utf-8')
    except UnicodeError:
        refuse('is not UTF-8')
    if _depth(text) > MAX_INPUT_DEPTH:
        refuse(f'is nested deeper than {MAX_INPUT_DEPTH} levels')
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except BaffleStepBoundaryError:
        raise
    except (ValueError, RecursionError):
        refuse('is not valid JSON')
    if type(value) is not dict:
        refuse('must be a JSON object')
    return value


def _read_input(path):
    try:
        # Without blocking, so that a named pipe is refused instead of waited for.
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_CLOEXEC', 0))
        with os.fdopen(fd, 'rb') as file:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise BaffleStepBoundaryError('input: is not a regular file', 'invalid_input')
            data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:
        if isinstance(error, BaffleStepBoundaryError):
            raise
        raise BaffleStepBoundaryError('input: the file cannot be read', 'invalid_input') from None
    return parse_input(data)


def _split_fields(fields):
    """(preset or None, the other fields) of an object from outside."""
    fields = dict(fields)
    preset = fields.pop('preset', None)
    for name in fields:
        if name not in DEFAULTS:            # also keeps a name out that is an argument here
            raise BaffleStepBoundaryError(f'{_label(name)}: is not a known field', 'unknown_field')
    return preset, fields


def _analyze_fields(fields):
    preset, values = _split_fields(fields)
    return analyze_placement(preset, **values)


# ---- command line --------------------------------------------------------------------------------
def _emit(text, stream='stdout'):
    """Print. A reader that left changes neither the exit status nor what is on stderr. False if it left."""
    file = getattr(sys, stream)
    if file is None:                        # closed before the start
        return True
    try:
        print(text, file=file, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)         # for the flush of the interpreter at its end
        os.dup2(sink, file.fileno())
        os.close(sink)
        return False
    return True


def _reader_left():
    """Whether stdout is a pipe that nobody reads any more, found out without writing to it."""
    try:
        poll = select.poll()
        poll.register(sys.stdout.fileno(), 0)
        return any(event & (select.POLLERR | select.POLLHUP) for _, event in poll.poll(0))
    except (AttributeError, OSError, ValueError):       # no poll, no stdout or one without a descriptor
        return False


def _fail(error, as_json):
    """Report an error: JSON on stdout if asked for, and one line on stderr unless the reader of stdout left."""
    left = as_json and not _emit(_json({'code': error.code, 'message': error.message}))
    if not left and not _reader_left():
        _emit(f'error: {error.message}', 'stderr')
    return 2


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """No usage text; ``main`` reports it like every other error."""
        raise BaffleStepBoundaryError(' '.join(message.split()), 'usage')

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _filter_text(item):
    return f"{item['type']} {item['freq_hz']:g} Hz, Q {item['q']:g}, {item['gain_db']:g} dB"


def _line(label, text):
    return f'  {label:<15} {text}'


def _report_text(report):
    step, loading = report['baffle_step'], report['loading']
    lines = [f"Baffle step and boundaries: {report['status']}",
             _line('Baffle step', f"{step['center_hz']:.0f} Hz, from {step['lower_edge_hz']:.0f} to "
                   f"{step['upper_edge_hz']:.0f} Hz"),
             _line('Loading', f"like {loading['regime'].replace('_', ' ')} ({loading['solid_angle']}) at "
                   f"{loading['reference_hz']:g} Hz: {loading['coherent_gain_db']:+.1f} dB coherent, "
                   f"{loading['practical_gain_db']:+.1f} dB in practice")]
    for row in report['boundaries']:
        lines.append(_line(BOUNDARIES[row['boundary'] + '_m'].capitalize(), f"{row['distance_m']:g} m, null "
                           f"{row['null_hz']:.0f} Hz, peak {row['peak_hz']:.0f} Hz"))
    if report['compensation']['refused']:
        lines.append(_line('Cuts', 'refused'))
    else:
        lines += [_line('Cut', f"{_filter_text(item)}: {item['reason']}")
                  for item in report['compensation']['filters']] or [_line('Cuts', 'none needed')]
    lines.append('Checks:')
    for item in report['findings']:
        lines.append(f"  [{item['status']}] {item['code']}: {item['message']}")
        if item['recommendation']:
            lines.append(f"         {item['recommendation']}")
    return '\n'.join([*lines, report['safety_note']])


def _compare_text(report):
    lines = [f"Placements, the best first: {report['status']}"]
    for row in report['placements']:
        nulls = ', '.join(f'{null:.0f}' for null in row['critical_nulls_hz'])
        lines.append(f"  [{row['status']}] {ascii(row['name'])[1:-1]}: like {row['regime'].replace('_', ' ')}, "
                     f"{row['practical_gain_db']:+.1f} dB in practice, "
                     + (f'nulls in the mid-bass at {nulls} Hz' if nulls else 'no null in the mid-bass'))
        lines += [f'         Cut {_filter_text(item)}' for item in row['filters']]
        lines += [f'         {text}' for text in row['refusals']]
    return '\n'.join([*lines, report['safety_note']])


def _thresholds_text(values):
    lines = ['Safety limits (inclusive):']
    for name, item in values['safety'].items():
        sides = [f'{word} {item[key]:g}' for word, key in (('from', 'min'), ('up to', 'max')) if item[key] is not None]
        lines.append(f"  {name:<25} {' '.join(sides)} {item['unit']}")
    low, high = values['critical_band_hz']
    lines += [f'Critical band for a null: {low:g} to {high:g} Hz',
              f"Placement: less than {values['close_m']:.2f} m or more than {values['far_m']:.2f} m",
              'Loading at most:']
    lines += [f"  {name:<14} {item['solid_angle']:<5} {item['max_coherent_gain_db']:+g} dB coherent, "
              f"{item['max_practical_gain_db']:+g} dB in practice" for name, item in values['regimes'].items()]
    return '\n'.join(lines)


def _shelf_text(report):
    given, ported = report['inputs'], report['inputs']['enclosure_type'] == 'ported'
    port = f" for a port at {given['fb_hz']:g} Hz" if ported else ''
    return '\n'.join([
        f"Baffle step and boundary shelf: {report['status']}",
        _line('Baffle step', f"{report['f_bs_hz']:.0f} Hz for a width of {given['baffle_width_m']:g} m"),
        _line('Built-in BSC', f"{given['passive_bsc_db']:g} of {FULL_BSC_DB:g} dB"),
        _line('Boundary', f"{report['boundary_gain_db']:+.2f} dB, {given['placement']} at "
              f"{given['wall_distance_m']:g} m (at most {report['max_boundary_gain_db']:+g} dB, in theory "
              f"{report['theoretical_max_boundary_gain_db']:+g} dB)"),
        _line('Net bass tilt', f"{report['net_bass_tilt_db']:+.2f} dB"),
        *([_line('Cut', f"{_filter_text(item)}: {item['reason']}") for item in report['filters']]
          or [_line('Cut', 'none needed')]),
        _line('Protection', f"high-pass {given['sub_hpf_hz']:g} Hz{port}, limiter {given['limiter_db']:g} dBFS"),
        _line('DSP linter', f"{report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings"),
        *(f'  [{flag}]' for flag in report['flags']), *(f'  Note: {note}' for note in report['notes']),
        report['safety_note']])


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _presets_text(presets, full):
    lines = []
    for name, values in presets.items():
        lines.append(f"{name:<30} {values['description']}")
        if full:
            lines += [f'  {key}: {json.dumps(value)}' for key, value in values.items() if key != 'description']
    return '\n'.join(lines)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.baffle_step_boundary_engine', allow_abbrev=False,
        description='Baffle step, boundary loading and cut-only compensation of a speaker position. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments. Without a COMMAND, options '
               'such as --preset or --list-presets select the shelf mode; see "shelf --help".')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, text in (('analyze', 'judge one placement'), ('compare', 'rank several placements'),
                       ('dsp-config', 'print a CamillaDSP configuration'), ('presets', 'print the presets'),
                       ('thresholds', 'print the limits')):
        command = commands.add_parser(name, allow_abbrev=False, help=text, description=text.capitalize() + '.')
        command.add_argument('--json', action='store_true', help='print JSON')
        if name != 'thresholds':
            command.add_argument('--preset', metavar='NAME', action='append', default=[],
                                 help='a preset' + ('; can be repeated' if name in ('compare', 'presets') else
                                                    '; the fields of --input replace its values'))
        if name in ('compare', 'presets'):
            command.add_argument('--all', action='store_true', help='all presets' + (
                ' with their values' if name == 'presets' else ''))
        if name in ('analyze', 'compare', 'dsp-config'):
            command.add_argument('--input', metavar='FILE', help='a JSON object with ' + (
                '"placements": {name: fields}' if name == 'compare' else 'the fields of one placement'))
    return parser


def _shelf_parser():
    parser = _Parser(
        prog='python3 -m garage_audio.baffle_step_boundary_engine [shelf]', allow_abbrev=False,
        description='Net bass tilt of a baffle step and a boundary, and one cut-only shelf against it. Read-only.',
        epilog='Exit status: 0 analysed, 2 unsafe or invalid values or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help='a shelf preset; the options below replace its values')
    parser.add_argument('--list-presets', action='store_true', help='print the shelf presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    for name, text in (('baffle_width_m', 'width of the front, 0.08 to 1'),
                       ('passive_bsc_db', 'baffle-step compensation of the crossover, 0 to 6'),
                       ('placement', ', '.join(SHELF_PLACEMENTS)), ('wall_distance_m', 'distance to the wall, 0 to 5'),
                       ('shelf_q', 'above 0.1, at most 0.7071 (default)'),
                       ('limiter_db', '-12 to -0.1 dBFS; default -1'),
                       ('enclosure_type', 'sealed (default) or ported'), ('fb_hz', 'port tuning; required if ported'),
                       ('sub_hpf_hz', 'subsonic high-pass; default 18 Hz, or 0.75 of a higher port tuning')):
        number = name in SHELF_INPUT_LIMITS
        parser.add_argument(_option(name), type=float if number else str, metavar='N' if number else 'NAME', help=text)
    parser.add_argument('--boost-baffle-step-bass', action='store_true', default=None, help='always refused')
    return parser


def _option(name):
    return '--' + name.replace('_', '-')


def _is_shelf_request(argv):
    """Whether to use the shelf mode: by its name, or by one of its options where a command would be."""
    options = {'--preset', '--list-presets', '--emit-yaml', *map(_option, SHELF_DEFAULTS)}
    return argv[:1] == ['shelf'] or argv[:1] != [] and argv[0].startswith('--') and any(
        item.split('=', 1)[0] in options for item in argv)


def _run_shelf(argv):
    """(text, exit status) of the shelf mode."""
    options = _shelf_parser().parse_args(argv[1:] if argv[0] == 'shelf' else argv)
    values = {name: getattr(options, name) for name in SHELF_DEFAULTS if getattr(options, name) is not None}
    if options.list_presets:
        if values or options.preset is not None or options.emit_yaml:
            raise BaffleStepBoundaryError('list-presets: can only be given together with --json', 'conflict')
        return _json(list_shelf_presets()) if options.json else '\n'.join(
            f"{name:<51} {preset['description']}" for name, preset in SHELF_PRESETS.items()), 0
    report = analyze_shelf(options.preset, **values)
    if options.emit_yaml:
        return f"{PROPOSAL_NOTE}\n{report['yaml'].rstrip()}", 0
    return (_json if options.json else _shelf_text)(report), 0


def _one_placement(options):
    if len(options.preset) > 1:
        raise BaffleStepBoundaryError('preset: can be given once here')
    if not options.preset and options.input is None:
        raise BaffleStepBoundaryError('preset: --preset or --input is required', 'missing_field')
    preset, values = _split_fields(_read_input(options.input)) if options.input is not None else (None, {})
    if options.preset:
        if preset is not None:
            raise BaffleStepBoundaryError('preset: is given both as an option and in the input', 'conflict')
        preset = options.preset[0]
    return preset, values


def _placements(options):
    if options.all and (options.preset or options.input is not None):
        raise BaffleStepBoundaryError('all: cannot be given together with --preset or --input', 'conflict')
    placements = {name: {'preset': name} for name in (PRESETS if options.all else options.preset)}
    if options.input is not None:
        data = _read_input(options.input)
        if set(data) != {'placements'} or type(data['placements']) is not dict:
            raise BaffleStepBoundaryError('placements: the input must be an object with only "placements", an object',
                                          'invalid_input')
        if set(data['placements']) & set(placements):
            raise BaffleStepBoundaryError('placements: a name is also given with --preset', 'conflict')
        placements.update(data['placements'])
    if not placements:
        raise BaffleStepBoundaryError('placements: --all, --preset or --input is required', 'missing_field')
    return placements


def _run(options):
    """(text, exit status) of one command."""
    if options.command == 'thresholds':
        return (_json if options.json else _thresholds_text)(thresholds()), 0
    if options.command == 'presets':
        if options.all and options.preset:
            raise BaffleStepBoundaryError('all: cannot be given together with --preset', 'conflict')
        chosen = {name: dict(_preset(name)) for name in options.preset} or list_presets()
        return (_json(chosen) if options.json else _presets_text(chosen, options.all or options.preset)), 0
    if options.command == 'compare':
        report = compare_placements(_placements(options))
        return (_json if options.json else _compare_text)(report), 0 if report['ok'] else 1
    preset, values = _one_placement(options)
    if options.command == 'analyze':
        report = analyze_placement(preset, **values)
        return (_json if options.json else _report_text)(report), 0 if report['ok'] else 1
    try:
        config = build_camilladsp_config(preset, **values)
        notes = [item['message'] for item in _shelf_findings(_setup(preset, values))]
        text = render_yaml(config)
    except BaffleStepSafetyError as error:  # on stdout as a comment, which is no configuration to CamillaDSP
        refusal = {'status': 'FAIL', 'ok': False, 'error': {'code': error.code, 'message': error.message},
                   'notes': [], 'config': None, 'yaml': None}
        return (_json(refusal) if options.json else f'# REFUSED: {error.message}'), 1
    if options.json:
        return _json({'status': 'PASS', 'ok': True, 'error': None, 'notes': notes, 'config': config,
                      'yaml': text}), 0
    return (PROPOSAL_NOTE + '\n'
            + ''.join(f'# NOTE: {note}\n' for note in notes) + text.rstrip('\n')), 0


def main(argv=None):
    """Run one command and return the exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        text, status = _run_shelf(argv) if _is_shelf_request(argv) else _run(_parser().parse_args(argv))
    except SystemExit as stop:              # --help
        return stop.code or 0
    except BaffleStepBoundaryError as error:
        return _fail(error, '--json' in argv)
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
