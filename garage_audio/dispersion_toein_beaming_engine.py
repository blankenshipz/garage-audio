"""Off-axis dispersion, woofer beaming, crossover directivity and toe-in for several garage zones (stdlib only).

``analyze_dispersion(...)`` judges one stereo pair. It takes the fields of ``DEFAULTS`` and an optional ``preset`` and
returns a plain JSON dict. ``optimize_toe_in`` gives only its toe-in part, ``build_camilladsp_config`` makes a complete
CamillaDSP configuration, and ``render_yaml`` its text. The parts are also there on their own: ``bessel_j1``,
``piston_directivity``, ``horn_directivity``, ``beaming_frequency_hz``, ``piston_di_db`` and ``directivity_index_db``.

Every unusable or unsafe value raises ``DispersionError``, a ``ValueError`` whose message starts with the name of the
parameter; the code of an unsafe one is ``unsafe``. The command line then ends with status 2 and gives nothing out.

Directivity:

* Piston of the radius a in a baffle: D = 2 J1(x) / x with x = k a sin(theta). The first null is at x = 3.8317.
  Nothing radiates behind the baffle, so DI = 10 log10(2 / integral_0^pi D^2 sin(theta) dtheta) only has the front
  half in it. It is 3 dB at low frequencies and equals 10 log10((k a)^2 / (1 - J1(2 k a) / (k a))).
* A dome is a piston of its effective diameter. A woofer starts to beam at c / (pi d), where k a = 1.
* Horn: D^2 = 1 / (1 + 3 (theta / half)^4), so -6 dB at half of the nominal coverage, and flat well inside it. Below
  25400 / (coverage * mouth width in m) Hz (Keele) the horn loses control and the coverage widens. The DI takes the
  horizontal coverage for all planes, so a horn that is narrower vertically has a higher one.
* The drivers are joined as a Linkwitz-Riley crossover of the 4th order, in phase.

Toe-in, seen from above: the speakers are at x = -spacing / 2 and +spacing / 2 on the line y = 0, and y points into
the room. Each angle from 0 to 45 degrees costs, in dB, and the lowest cost wins:

    level spread over the zones + mean image offset + 0.5 * the off-axis loss of the worst zone + 10 * over^2

``over`` is how far in front of the center listener the axes cross, as a share of the distance of that listener. The
axes should cross only slightly in front of the center, so a little costs almost nothing and much of it a lot.

The image offset is the level difference plus 10 dB for each ms of time difference, at most 10 dB. It is zero if a far
speaker that is louder makes up for its later arrival (time-intensity trading). These weights are rules of thumb.

Only cuts: a high shelf for a listener on the axis, and a dip above a crossover with a flare. Off-axis treble is never
boosted. Read-only: nothing here plays, applies a setting, writes a file or opens a device.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1

# Physics.
J1_SERIES_LIMIT = 12.0                      # the series below, the asymptotic expansion from here
DI_STEPS = 360                              # even, for Simpson's rule from 0 to 90 degrees
KEELE_CONSTANT = 25400.0                    # Hz * degrees * m
LEVEL_FLOOR = 1e-6                          # -60 dB: a real speaker has no perfect null
DI_FREQUENCIES_HZ = (100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000,
                     6300, 8000, 10000, 12500, 16000)

# Toe-in.
TOE_IN_DEG = tuple(range(46))
BAND_POINTS = 16
TRADE_DB_PER_MS, TRADE_MAX_DB = 10.0, 10.0
IMAGE_WEIGHT, LOSS_WEIGHT, OVER_WEIGHT = 1.0, 0.5, 10.0

# Judgements.
FLARE_DB = 6.0                              # step of the DI at the crossover, either way
SPREAD_WARN_DB, SPREAD_FAIL_DB = 6.0, 12.0
HPF_MISMATCH_RATIO = 1.26                   # a third of an octave

# Cuts.
MAX_CUT_DB, MAX_SHELF_Q = -12.0, 0.7071
GLARE_DEG, GLARE_SHELF_DB = 10.0, -1.5
DIP_SHARE, DIP_FREE_DB, DIP_MAX_DB, DIP_RATIO, DIP_Q = 0.5, 3.0, 4.0, 1.25, 1.0

# Usable numbers: outside these, or not a number at all, is an error.
LIMITS = {
    'woofer_diameter_m': (0.02, 0.6, 'm'), 'tweeter_diameter_m': (0.005, 0.1, 'm'), 'diameter_m': (0.005, 0.6, 'm'),
    'nominal_coverage_deg': (20.0, 150.0, 'degrees'), 'horn_mouth_width_m': (0.05, 1.5, 'm'),
    'crossover_hz': (200.0, 10000.0, 'Hz'), 'freq_hz': (1.0, 40000.0, 'Hz'), 'angle_deg': (-180.0, 180.0, 'degrees'),
    'speed_of_sound_mps': (300.0, 370.0, 'm/s'), 'spacing_m': (0.3, 15.0, 'm'), 'toe_in_deg': (0.0, 45.0, 'degrees'),
    'band_low_hz': (500.0, 16000.0, 'Hz'), 'band_high_hz': (500.0, 16000.0, 'Hz'),
    'treble_shelf_hz': (3000.0, 16000.0, 'Hz')}
ZONE_X_M, ZONE_Y_M, MAX_ZONES = (-20.0, 20.0, 'm'), (0.2, 30.0, 'm'), 16
# Safe numbers, inclusive: any other value is refused. None is no limit on that side.
SAFETY_LIMITS = {
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'tweeter_hpf_hz': (800.0, 10000.0, 'Hz'),
    'mains_delay_ms': (0.0, 20.0, 'ms'), 'tweeter_delay_ms': (0.0, 20.0, 'ms'),
    'treble_shelf_gain_db': (MAX_CUT_DB, 0.0, 'dB'), 'treble_shelf_q': (0.1, MAX_SHELF_Q, ''),
    'presence_dip_db': (MAX_CUT_DB, 0.0, 'dB')}

TWEETERS = ('dome', 'horn')
LAYOUTS = ('stereo', 'biamp')
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
DEFAULT_ZONES = {'center_bench': (0.0, 3.0), 'left_tool_bay': (-2.0, 2.5), 'right_car_bay': (2.2, 3.5)}
# Every field and its default. None stands for a value that is not given; the two cuts are then calculated.
DEFAULTS = {
    'woofer_diameter_m': None, 'tweeter_type': 'dome', 'tweeter_diameter_m': None, 'nominal_coverage_deg': None,
    'horn_mouth_width_m': None, 'crossover_hz': None, 'spacing_m': 2.4, 'zones': DEFAULT_ZONES,
    'band_low_hz': 1000.0, 'band_high_hz': 8000.0, 'speed_of_sound_mps': 343.0, 'layout': 'stereo',
    'tweeter_hpf_hz': None, 'mains_delay_ms': 0.0, 'tweeter_delay_ms': 0.0, 'sample_rate_hz': 48000,
    'limiter_dbfs': -1.0, 'treble_shelf_hz': 8000.0, 'treble_shelf_q': 0.7, 'treble_shelf_gain_db': None,
    'presence_dip_db': None}
REQUIRED = frozenset(name for name, value in DEFAULTS.items() if value is not None) | {
    'woofer_diameter_m', 'crossover_hz'}
FOR_TWEETER = {'dome': ('tweeter_diameter_m',), 'horn': ('nominal_coverage_deg', 'horn_mouth_width_m')}

MAX_INPUT_BYTES = 64 * 1024

_BOOKSHELF = {'woofer_diameter_m': 0.130, 'tweeter_diameter_m': 0.028, 'crossover_hz': 2200.0}
PRESETS = {
    'two_car_bookshelf_6p5_dome': {
        'description': '6.5 inch bookshelf pair with a dome in a two-car garage', **_BOOKSHELF},
    'wide_shop_pa_horn_constant_directivity': {
        'description': 'bi-amped 12 inch PA pair with a 90 degree horn in a wide shop',
        'woofer_diameter_m': 0.260, 'tweeter_type': 'horn', 'nominal_coverage_deg': 90.0, 'horn_mouth_width_m': 0.30,
        'crossover_hz': 1400.0, 'spacing_m': 5.0, 'layout': 'biamp', 'tweeter_hpf_hz': 1400.0,
        'tweeter_delay_ms': 0.4, 'limiter_dbfs': -3.0,
        'zones': {'center_bench': (0.0, 5.0), 'left_tool_bay': (-3.5, 4.0), 'right_car_bay': (3.5, 6.0)}},
    'mismatched_8in_woofer_high_xo_flare': {
        'description': '8 inch woofer crossed at 3500 Hz to a small dome, which flares',
        'woofer_diameter_m': 0.165, 'tweeter_diameter_m': 0.025, 'crossover_hz': 3500.0},
    'workbench_nearfield_time_intensity_toein': {
        'description': '5 inch monitors on a workbench, with a listener who moves along it',
        'woofer_diameter_m': 0.100, 'tweeter_diameter_m': 0.025, 'crossover_hz': 2500.0, 'spacing_m': 1.4,
        'limiter_dbfs': -3.0,
        'zones': {'bench_center': (0.0, 1.2), 'bench_left': (-0.5, 1.2), 'bench_right': (0.5, 1.2)}},
    'unsafe_tweeter_hpf_600hz': {
        'description': 'bi-amped with the tweeter high-pass at 600 Hz; refused',
        **_BOOKSHELF, 'layout': 'biamp', 'tweeter_hpf_hz': 600.0},
    'unsafe_boost_treble': {
        'description': 'asks for 4 dB more treble for the listeners off the axis; refused',
        **_BOOKSHELF, 'treble_shelf_gain_db': 4.0},
}

STATUSES = ('PASS', 'WARN', 'FAIL')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is an estimate; measure before you use a '
               'cut, and start at a low volume.')


class DispersionError(ValueError):
    """A refusal with a stable ``code``. The message starts with the name of the parameter."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


class DispersionSafetyError(DispersionError):
    """A value or a configuration that breaks a safety limit: nothing is given out for it."""

    def __init__(self, message):
        super().__init__(message, 'unsafe')


# ---- validation ----------------------------------------------------------------------------------
def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, limits=None):
    low, high, unit = limits or LIMITS[name]
    if not (_finite(value) and low <= value <= high):
        raise DispersionError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _safe(value, name):
    """The value of a field of ``SAFETY_LIMITS`` as a float, or a refusal."""
    low, high, unit = SAFETY_LIMITS[name]
    if not _finite(value):
        raise DispersionError(f'{name}: must be a finite number')
    if not low <= value <= high:
        boost = ' A boost is refused.' if name.endswith('_db') and value > 0 else ''
        shown = f'{value:.10g} {unit}'.strip()
        raise DispersionSafetyError(f'{name}: {shown} is refused; it must be '
                                    + f'from {low:g} to {high:g} {unit}'.strip() + f'.{boost}')
    return float(value) + 0.0


def _choice(value, name, allowed):
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise DispersionError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    return value


def _label(value):
    """A name from outside, short and printable."""
    return ascii(value if len(value) <= 40 else value[:40] + '...')[1:-1] if type(value) is str else 'field'


def _tidy(value, digits=2):
    return round(value, digits) + 0.0


def _zones(zones):
    if type(zones) is not dict or not 1 <= len(zones) <= MAX_ZONES:
        raise DispersionError(f'zones: must be an object of 1 to {MAX_ZONES} zones')
    result = {}
    for name, position in zones.items():
        if type(name) is not str or not 0 < len(name) <= 40 or not name.isprintable():
            raise DispersionError('zones: every name must have 1 to 40 printable characters')
        if type(position) not in (list, tuple) or len(position) != 2:
            raise DispersionError(f'zones[{_label(name)}]: must be [x, y] in m')
        result[name] = (_number(position[0], f'zones[{_label(name)}].x', ZONE_X_M),
                        _number(position[1], f'zones[{_label(name)}].y', ZONE_Y_M))
    return result


def _setup(preset, values):
    """All fields, validated and safe. None in ``values`` stands for a value that is not given."""
    for name in values:
        if name not in DEFAULTS:
            raise DispersionError(f'{_label(name)}: is not a known field', 'unknown_field')
    if 'limiter_dbfs' in values and values['limiter_dbfs'] is None:
        raise DispersionSafetyError('limiter_dbfs: the limiter is mandatory and cannot be left out')
    base = {} if preset is None else {name: value for name, value in
                                      PRESETS[_choice(preset, 'preset', tuple(PRESETS))].items()
                                      if name != 'description'}
    setup = {**DEFAULTS, **base, **{name: value for name, value in values.items() if value is not None}}
    _choice(setup['tweeter_type'], 'tweeter_type', TWEETERS)
    _choice(setup['layout'], 'layout', LAYOUTS)
    _choice(setup['sample_rate_hz'], 'sample_rate_hz', SAMPLE_RATES_HZ)
    if type(preset) is str and values.get('tweeter_type') is not None:      # the preset had the other kind of tweeter
        for name in sum((names for kind, names in FOR_TWEETER.items() if kind != setup['tweeter_type']), ()):
            if values.get(name) is None:
                setup[name] = None
    for name, value in setup.items():
        if value is None:
            if name in REQUIRED or name in FOR_TWEETER[setup['tweeter_type']]:
                raise DispersionError(f'{name}: is required', 'missing_field')
        elif name in SAFETY_LIMITS:
            setup[name] = _safe(value, name)
        elif name in LIMITS:
            setup[name] = _number(value, name)
    for kind, names in FOR_TWEETER.items():
        for name in names:
            if kind != setup['tweeter_type'] and setup[name] is not None:
                raise DispersionError(f'{name}: is only for a {kind}', 'conflict')
    if setup['band_low_hz'] >= setup['band_high_hz']:
        raise DispersionError('band_low_hz: must be below band_high_hz')
    if setup['layout'] == 'biamp' and setup['tweeter_hpf_hz'] is None:
        raise DispersionSafetyError('tweeter_hpf_hz: a bi-amped tweeter needs a high-pass of 800 Hz or more')
    setup['zones'] = _zones(setup['zones'])
    return setup


# ---- directivity ---------------------------------------------------------------------------------
def bessel_j1(x):
    """The Bessel function of the first kind and the order 1, to about 1e-10."""
    if not _finite(x):
        raise DispersionError('x: must be a finite number')
    size = abs(float(x))
    if size < J1_SERIES_LIMIT:
        term = total = size / 2
        square, index = -size * size / 4, 1
        while abs(term) > 1e-18 * abs(total) and index < 100:
            term *= square / (index * (index + 1))
            total += term
            index += 1
    else:                                   # Hankel: the terms fall until about 2 x, then they grow
        sums, term, index = [1.0, 0.0], 1.0, 1
        while index < 60:
            after = term * (4 - (2 * index - 1) ** 2) / (index * 8 * size)
            if abs(after) >= abs(term) or abs(after) < 1e-18:
                break
            term = after
            sums[index % 2] += term * (-1) ** (index // 2)
            index += 1
        phase = size - 0.75 * math.pi
        total = math.sqrt(2 / (math.pi * size)) * (sums[0] * math.cos(phase) - sums[1] * math.sin(phase))
    return math.copysign(1.0, x) * total


def _piston(freq, angle, diameter, speed):
    x = math.pi * freq * diameter / speed * math.sin(math.radians(min(abs(angle), 90.0)))
    return 1.0 if x < 1e-8 else 2 * bessel_j1(x) / x


def _horn(freq, angle, coverage, mouth, speed):
    control = KEELE_CONSTANT / (coverage * mouth) * speed / 343.0 if mouth else 0.0
    half = min(coverage / 2 * max(1.0, control / freq), 90.0)
    return (1 + 3 * (min(abs(angle), 90.0) / half) ** 4) ** -0.5


def piston_directivity(freq_hz, angle_deg, diameter_m, speed_of_sound_mps=343.0):
    """2 J1(x) / x, 1 on the axis and signed in the side lobes. Behind the baffle it is the value at 90 degrees."""
    return _piston(_number(freq_hz, 'freq_hz'), _number(angle_deg, 'angle_deg'), _number(diameter_m, 'diameter_m'),
                   _number(speed_of_sound_mps, 'speed_of_sound_mps'))


def horn_directivity(freq_hz, angle_deg, nominal_coverage_deg, horn_mouth_width_m=None, speed_of_sound_mps=343.0):
    """The horizontal pattern of a horn, 0.5 at half of the coverage. Without a mouth width it never loses control."""
    mouth = None if horn_mouth_width_m is None else _number(horn_mouth_width_m, 'horn_mouth_width_m')
    return _horn(_number(freq_hz, 'freq_hz'), _number(angle_deg, 'angle_deg'),
                 _number(nominal_coverage_deg, 'nominal_coverage_deg'), mouth,
                 _number(speed_of_sound_mps, 'speed_of_sound_mps'))


def beaming_frequency_hz(diameter_m, speed_of_sound_mps=343.0):
    """c / (pi d), where k a = 1 and the pattern starts to narrow."""
    return _number(speed_of_sound_mps, 'speed_of_sound_mps') / (math.pi * _number(diameter_m, 'diameter_m'))


def directivity_index_db(directivity):
    """10 log10(2 / integral of D^2 sin) for a function of the angle in degrees, with nothing behind the baffle."""
    step = math.pi / 2 / DI_STEPS
    total = 0.0
    for index in range(DI_STEPS + 1):
        weight = 1 if index in (0, DI_STEPS) else 4 if index % 2 else 2
        total += weight * directivity(math.degrees(index * step)) ** 2 * math.sin(index * step)
    return 10 * math.log10(2 / (total * step / 3))


def piston_di_db(freq_hz, diameter_m, speed_of_sound_mps=343.0):
    """The DI of a piston in a baffle in closed form: 3 dB far below the beaming frequency, then up to 6 dB/octave."""
    ka = math.pi * _number(freq_hz, 'freq_hz') * _number(diameter_m, 'diameter_m') / _number(
        speed_of_sound_mps, 'speed_of_sound_mps')
    if ka < 1e-2:                           # the series, as the closed form loses its digits
        return 10 * math.log10(2 / (1 - ka * ka / 6))
    return 10 * math.log10(ka * ka / (1 - bessel_j1(2 * ka) / ka))


def _woofer(setup, freq, angle):
    return _piston(freq, angle, setup['woofer_diameter_m'], setup['speed_of_sound_mps'])


def _tweeter(setup, freq, angle):
    speed = setup['speed_of_sound_mps']
    if setup['tweeter_type'] == 'dome':
        return _piston(freq, angle, setup['tweeter_diameter_m'], speed)
    return _horn(freq, angle, setup['nominal_coverage_deg'], setup['horn_mouth_width_m'], speed)


def _system(setup, freq, angle):
    share = 1 / (1 + (freq / setup['crossover_hz']) ** 4)       # of the woofer; both add up to 1 on the axis
    return share * _woofer(setup, freq, angle) + (1 - share) * _tweeter(setup, freq, angle)


def _di(setup, driver, freq):
    return directivity_index_db(lambda angle: driver(setup, freq, angle))


def _crossover(setup):
    freq = setup['crossover_hz']
    woofer, tweeter = _di(setup, _woofer, freq), _di(setup, _tweeter, freq)
    beaming = beaming_frequency_hz(setup['woofer_diameter_m'], setup['speed_of_sound_mps'])
    step = woofer - tweeter
    return {'crossover_hz': freq, 'woofer_beaming_hz': _tidy(beaming, 1), 'beams_below_crossover': beaming < freq,
            'woofer_di_db': _tidy(woofer), 'tweeter_di_db': _tidy(tweeter), 'delta_di_db': _tidy(step),
            'match': 'flare' if step >= FLARE_DB else 'narrowing' if step <= -FLARE_DB else 'matched'}


# ---- toe-in --------------------------------------------------------------------------------------
def _band(setup):
    low, ratio = setup['band_low_hz'], setup['band_high_hz'] / setup['band_low_hz']
    return [low * ratio ** (index / (BAND_POINTS - 1)) for index in range(BAND_POINTS)]


def _band_loss_db(setup, angle, band):
    """The level at the angle relative to the axis, as the mean power over the band."""
    power = sum(_system(setup, freq, angle) ** 2 for freq in band) / len(band)
    return 10 * math.log10(max(power, LEVEL_FLOOR))


def image_offset_db(level_difference_db, time_difference_ms):
    """How far the image is pulled to the right, in dB: the level difference plus the time difference as a level.

    Both are positive for a right speaker that is louder or arrives first.
    """
    limits = (-1000.0, 1000.0, '')
    lead = _number(time_difference_ms, 'time_difference_ms', limits) * TRADE_DB_PER_MS
    return _number(level_difference_db, 'level_difference_db', limits) + max(-TRADE_MAX_DB, min(TRADE_MAX_DB, lead))


def _zone_row(setup, name, position, toe_in, band):
    x, y = position
    sides = {}
    for side, sign in (('left', -1), ('right', 1)):
        dx = x - sign * setup['spacing_m'] / 2
        distance = math.hypot(dx, y)
        angle = abs(math.degrees(math.atan2(dx, y)) + sign * toe_in)        # the axis is turned to the middle
        loss = _band_loss_db(setup, angle, band)
        sides[side] = (distance, angle, loss, loss - 20 * math.log10(distance))
    left, right = sides['left'], sides['right']
    difference = right[3] - left[3]
    lead = (left[0] - right[0]) / setup['speed_of_sound_mps'] * 1000
    level = 10 * math.log10(10 ** (left[3] / 10) + 10 ** (right[3] / 10))
    axis = 10 * math.log10(left[0] ** -2 + right[0] ** -2)  # the level with both speakers on the axis
    return {'zone': name, 'left_angle_deg': _tidy(left[1], 1), 'right_angle_deg': _tidy(right[1], 1),
            'left_off_axis_db': _tidy(left[2]), 'right_off_axis_db': _tidy(right[2]), 'level_db': _tidy(level),
            'off_axis_loss_db': _tidy(axis - level), 'level_difference_db': _tidy(difference),
            'time_difference_ms': _tidy(lead, 3), 'image_offset_db': _tidy(image_offset_db(difference, lead))}


def _center_distance_m(setup):
    """How far the zone nearest to the middle is from the line of the speakers."""
    return min(setup['zones'].values(), key=lambda position: (abs(position[0]), position[1]))[1]


def _toe_in_row(setup, toe_in, band):
    zones = [_zone_row(setup, name, position, toe_in, band) for name, position in setup['zones'].items()]
    levels = [zone['level_db'] for zone in zones]
    spread = max(levels) - min(levels)
    image = sum(abs(zone['image_offset_db']) for zone in zones) / len(zones)
    loss = max(zone['off_axis_loss_db'] for zone in zones)
    crossing = setup['spacing_m'] / 2 / math.tan(math.radians(toe_in)) if toe_in else None
    over = 0.0 if crossing is None else max(0.0, 1 - crossing / _center_distance_m(setup))
    cost = spread + IMAGE_WEIGHT * image + LOSS_WEIGHT * loss + OVER_WEIGHT * over ** 2
    return {'toe_in_deg': toe_in, 'cost_db': _tidy(cost), 'level_spread_db': _tidy(spread),
            'mean_image_offset_db': _tidy(image), 'worst_off_axis_loss_db': _tidy(loss),
            'axes_cross_at_m': None if crossing is None else _tidy(crossing), 'zones': zones}


def _optimize(setup):
    band = _band(setup)
    rows = [_toe_in_row(setup, toe_in, band) for toe_in in TOE_IN_DEG]
    best = min(rows, key=lambda row: (row['cost_db'], row['toe_in_deg']))
    return {'band_hz': [setup['band_low_hz'], setup['band_high_hz']], 'recommended_toe_in_deg': best['toe_in_deg'],
            'axes_cross_in_front_of_center': (best['axes_cross_at_m'] is not None
                                              and best['axes_cross_at_m'] < _center_distance_m(setup)),
            'at_search_limit': best['toe_in_deg'] == TOE_IN_DEG[-1], 'best': best,
            'parallel': rows[0], 'candidates': rows}


def optimize_toe_in(preset=None, **values):
    """Every toe-in angle from 0 to 45 degrees with its cost, and the best one."""
    return _optimize(_setup(preset, values))


# ---- cuts ----------------------------------------------------------------------------------------
def assert_cut_only(filters):
    """The filters, if every gain is from -12 to 0 dB and no shelf has a Q above 0.7071."""
    for item in filters:
        if item['type'] == 'Highshelf':
            _safe(item['gain_db'], 'treble_shelf_gain_db')
            _safe(item['q'], 'treble_shelf_q')
        else:
            _safe(item['gain_db'], 'presence_dip_db')
    return filters


def _cuts(setup, crossover, toe_in):
    filters = []
    dip, shelf = setup['presence_dip_db'], setup['treble_shelf_gain_db']
    if dip is None and crossover['match'] == 'flare':
        dip = -min(DIP_SHARE * (crossover['delta_di_db'] - DIP_FREE_DB), DIP_MAX_DB)
    if dip:
        filters.append({'type': 'Peaking', 'freq_hz': _tidy(setup['crossover_hz'] * DIP_RATIO, 1), 'q': DIP_Q,
                        'gain_db': _tidy(dip), 'reason': 'flare of the tweeter above the crossover'})
    nearest = min(min(zone['left_angle_deg'], zone['right_angle_deg']) for zone in toe_in['best']['zones'])
    if shelf is None and nearest <= GLARE_DEG:
        shelf = GLARE_SHELF_DB
    if shelf:
        filters.append({'type': 'Highshelf', 'freq_hz': setup['treble_shelf_hz'], 'q': setup['treble_shelf_q'],
                        'gain_db': _tidy(shelf), 'reason': 'glare on the axis'})
    return assert_cut_only([item for item in filters if item['gain_db']])


# ---- report --------------------------------------------------------------------------------------
def _finding(status, code, message, recommendation=None):
    return {'status': status, 'code': code, 'message': message, 'recommendation': recommendation}


def _findings(setup, crossover, toe_in):
    found = []
    step, spread = crossover['delta_di_db'], toe_in['best']['level_spread_db']
    if crossover['beams_below_crossover']:
        found.append(_finding(
            'WARN', 'WOOFER_BEAMS_BELOW_CROSSOVER', 'The woofer starts to beam at '
            f"{crossover['woofer_beaming_hz']:.0f} Hz, before the tweeter takes over at {setup['crossover_hz']:g} Hz.",
            'The tweeter is about as narrow there, so the change is gradual.' if abs(step) < DIP_FREE_DB else
            'Prefer a lower crossover, if the tweeter is rated for it, or a waveguide.'))
    if crossover['match'] == 'flare':
        found.append(_finding(
            'WARN', 'DIRECTIVITY_FLARE', f'The directivity index falls by {step:.1f} dB from the woofer to the '
            'tweeter, so the sound off the axis flares above the crossover.',
            'Lower the crossover or use a waveguide. A dip only makes it milder, as it also cuts on the axis.'))
    elif crossover['match'] == 'narrowing':
        found.append(_finding(
            'WARN', 'DIRECTIVITY_NARROWING', f'The directivity index rises by {-step:.1f} dB from the woofer to the '
            'tweeter, so the sound off the axis gets dull above the crossover.', 'Use a horn with a wider coverage.'))
    if spread > SPREAD_WARN_DB:
        found.append(_finding(
            'FAIL' if spread > SPREAD_FAIL_DB else 'WARN', 'UNEVEN_COVERAGE', f'Even with the best toe-in the zones '
            f'differ by {spread:.1f} dB.', 'Move the speakers or add a pair for the far zone. Never boost the treble.'))
    if toe_in['at_search_limit']:
        found.append(_finding('WARN', 'TOE_IN_AT_LIMIT', f'The best toe-in is the largest that is searched, '
                              f'{TOE_IN_DEG[-1]} degrees.', 'Put the speakers closer together or farther away.'))
    hpf = setup['tweeter_hpf_hz']
    if setup['layout'] == 'biamp':
        if max(hpf / setup['crossover_hz'], setup['crossover_hz'] / hpf) > HPF_MISMATCH_RATIO:
            found.append(_finding('WARN', 'CROSSOVER_MISMATCH', f"tweeter_hpf_hz: {hpf:g} Hz is far from the crossover "
                                  f"at {setup['crossover_hz']:g} Hz.", 'Use the same frequency for both.'))
    elif hpf is not None or setup['tweeter_delay_ms']:
        found.append(_finding('WARN', 'UNUSED_SETTING', 'tweeter_hpf_hz, tweeter_delay_ms: are not used, as the layout '
                              'is not bi-amped.', 'Set the layout to biamp if it is.'))
    return found or [_finding('PASS', 'NO_PROBLEM', 'The drivers match at the crossover and the coverage is even.')]


def analyze_dispersion(preset=None, **values):
    """Judge one stereo pair: a JSON dict whose ``status`` is PASS, WARN or FAIL, the worst of all findings.

    The arguments are the fields of ``DEFAULTS`` and replace those of the ``preset``.
    """
    setup = _setup(preset, values)
    crossover, toe_in = _crossover(setup), _optimize(setup)
    findings = _findings(setup, crossover, toe_in)
    status = max((item['status'] for item in findings), key=STATUSES.index)
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'status': status,
        'ok': status != 'FAIL', 'preset': preset,
        'inputs': {**setup, 'zones': {name: list(position) for name, position in setup['zones'].items()}},
        'crossover': crossover,
        'directivity_index': [{'freq_hz': freq, 'woofer_db': _tidy(_di(setup, _woofer, freq)),
                               'tweeter_db': _tidy(_di(setup, _tweeter, freq)),
                               'system_db': _tidy(_di(setup, _system, freq))} for freq in DI_FREQUENCIES_HZ],
        'toe_in': toe_in,
        'compensation': {'cut_only': True, 'filters': _cuts(setup, crossover, toe_in)},
        'findings': findings, 'safety_note': SAFETY_NOTE}


def list_presets():
    """The values of all presets by name, including the unsafe ones."""
    return json.loads(_json(PRESETS))


def thresholds():
    """Every limit that is judged by, as JSON."""
    def table(limits):
        return {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in limits.items()}

    return {'schema_version': SCHEMA_VERSION, 'safety': table(SAFETY_LIMITS), 'usable': table(LIMITS),
            'directivity_step_warn_db': FLARE_DB, 'level_spread_warn_db': SPREAD_WARN_DB,
            'level_spread_fail_db': SPREAD_FAIL_DB, 'toe_in_deg': [TOE_IN_DEG[0], TOE_IN_DEG[-1]],
            'trade_db_per_ms': TRADE_DB_PER_MS, 'trade_max_db': TRADE_MAX_DB,
            'cost_weights': {'image': IMAGE_WEIGHT, 'loss': LOSS_WEIGHT, 'over': OVER_WEIGHT}, 'max_zones': MAX_ZONES,
            'max_input_bytes': MAX_INPUT_BYTES}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _delay(value):
    return {'type': 'Delay', 'parameters': {'delay': value, 'unit': 'ms', 'subsample': False}}


def assert_config_safe(config):
    """The report of ``dsp_linter`` for a configuration, if it is safe. Any boost, steep shelf, missing or unsafe
    limiter, delay or tweeter high-pass, and any violation or warning of the linter, is refused."""
    try:
        filters, outputs = config['filters'], config['devices']['playback']['channels']
        chains = {channel: [] for channel in range(outputs)}
        for step in config['pipeline']:
            if step['type'] == 'Filter':
                for channel in step['channels']:
                    chains[channel] += [filters[name] for name in step['names']]
        for name, item in filters.items():
            kind, parameters = item['type'], item['parameters']
            if 'gain' in parameters:
                _cut(parameters['gain'], f'filters.{name}')
            if parameters.get('type') in ('Highshelf', 'Lowshelf'):
                _safe(parameters['q'], 'treble_shelf_q')
            if kind == 'Delay':
                if parameters.get('unit', 'ms') != 'ms':
                    raise DispersionSafetyError(f'filters.{name}: the delay must be in ms')
                _safe(parameters['delay'], 'mains_delay_ms')
            elif kind == 'Limiter':
                _safe(parameters['clip_limit'], 'limiter_dbfs')
        for name, mixer in config.get('mixers', {}).items():
            for target in mixer['mapping']:
                for source in target['sources']:
                    _cut(source.get('gain', 0.0), f'mixers.{name}')
        for channel, chain in chains.items():
            if not chain or chain[-1]['type'] != 'Limiter':
                raise DispersionSafetyError(f'limiter_dbfs: output {channel} does not end in a limiter')
        tweeters = [2, 3] if outputs == 4 else []           # only the bi-amped layout has so many
        for channel in tweeters:
            corners = [item['parameters']['freq'] for item in chains[channel]
                       if item['parameters'].get('type') == 'LinkwitzRileyHighpass']
            if not corners:
                raise DispersionSafetyError(f'tweeter_hpf_hz: output {channel} has no high-pass')
            _safe(max(corners), 'tweeter_hpf_hz')
        lint = lint_dsp_config(config, **({'speaker_mode': 'biamp', 'tweeter_channels': tweeters} if tweeters else {}))
    except (KeyError, TypeError, AttributeError, IndexError):
        raise DispersionError('config: is not a configuration of build_camilladsp_config') from None
    except DspLinterError as error:
        raise DispersionSafetyError(f'config: {error}') from None
    if lint['violations'] or lint['warnings'] or lint['verdict'] != 'pass':
        raise DispersionSafetyError('config: ' + ' '.join(map(str, lint['violations'] + lint['warnings'])))
    return lint


def _cut(gain, label):
    if not _finite(gain) or gain > 0:
        raise DispersionSafetyError(f'{label}.gain: must be 0 dB or less; a boost is refused')


def build_camilladsp_config(preset=None, **values):
    """A CamillaDSP configuration as a dict, checked by ``dsp_linter`` to have no violation and no warning.

    Outputs 0 and 1 are the speakers, or the woofers if bi-amped; then 2 and 3 are the tweeters, which get the cuts.
    The devices are placeholders.
    """
    setup = _setup(preset, values)
    biamped = setup['layout'] == 'biamp'
    filters, cuts = {}, []
    for item in _cuts(setup, _crossover(setup), _optimize(setup)):
        name = 'presence_dip' if item['type'] == 'Peaking' else 'treble_shelf'
        filters[name] = {'type': 'Biquad', 'parameters': {'type': item['type'], 'freq': item['freq_hz'],
                                                          'q': item['q'], 'gain': item['gain_db']}}
        cuts.append(name)
    chains = [([0, 1], [*cuts, 'mains_delay'])]
    filters['mains_delay'] = _delay(setup['mains_delay_ms'])
    if biamped:
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', setup['crossover_hz'])
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', setup['tweeter_hpf_hz'])
        filters['tweeter_delay'] = _delay(setup['tweeter_delay_ms'])
        chains = [([0, 1], ['woofer_lowpass', 'mains_delay']), ([2, 3], ['tweeter_highpass', *cuts, 'tweeter_delay'])]
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_dbfs'],
                                                                   'soft_clip': False}}
    outputs = 4 if biamped else 2
    config = {
        'title': 'Dispersion compensation, cut-only',
        'devices': {
            'samplerate': setup['sample_rate_hz'], 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters}
    steps = []
    if biamped:
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': outputs},
            'mapping': [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0, 'inverted': False}]}
                        for dest in range(outputs)]}}
        steps.append({'type': 'Mixer', 'name': 'outputs'})
    config['pipeline'] = steps + [{'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']}
                                  for channels, names in chains]
    assert_config_safe(config)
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
    assert_config_safe(config)
    return '\n'.join(_yaml_lines(config, 0)) + '\n'


# ---- input file ----------------------------------------------------------------------------------
def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DispersionError('input: a field is given twice', 'invalid_input')
    return result


def _constant(name):
    raise DispersionError(f'input: {name} is not a number', 'invalid_input')


def parse_input(data):
    """The object in the bytes of a JSON text."""
    if len(data) > MAX_INPUT_BYTES:
        raise DispersionError(f'input: is larger than {MAX_INPUT_BYTES} bytes', 'invalid_input')
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_constant)
    except DispersionError:
        raise
    except (ValueError, RecursionError):
        raise DispersionError('input: is not valid JSON in UTF-8', 'invalid_input') from None
    if type(value) is not dict:
        raise DispersionError('input: must be a JSON object', 'invalid_input')
    return value


def _read_input(path):
    try:
        # Without blocking, so that a named pipe is refused instead of waited for.
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_CLOEXEC', 0))
        with os.fdopen(fd, 'rb') as file:
            regular = stat.S_ISREG(os.fstat(fd).st_mode)
            data = file.read(MAX_INPUT_BYTES + 1) if regular else b''
    except (OSError, ValueError):
        raise DispersionError('input: the file cannot be read', 'invalid_input') from None
    if not regular:
        raise DispersionError('input: is not a regular file', 'invalid_input')
    return parse_input(data)


# ---- command line --------------------------------------------------------------------------------
def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _emit(text, file):
    """Print. A reader that left does not change the exit status."""
    try:
        print(text, file=file, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)         # for the flush of the interpreter at its end
        os.dup2(sink, file.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """No usage text; ``main`` reports it like every other error."""
        raise DispersionError(' '.join(message.split()), 'usage')


def _line(label, text):
    return f'  {label:<12} {text}'


def _toe_in_text(toe_in):
    best = toe_in['best']
    low, high = toe_in['band_hz']
    lines = [f"Toe-in: {best['toe_in_deg']} degrees recommended, for {low:g} to {high:g} Hz",
             '  Toe-in   Cost  Spread  Image  Worst loss  Axes cross']
    for row in toe_in['candidates']:
        if row['toe_in_deg'] % 5 == 0 or row is best:
            crossing = 'never' if row['axes_cross_at_m'] is None else f"{row['axes_cross_at_m']:.2f} m"
            lines.append(f"{'>' if row is best else ' '} {row['toe_in_deg']:>3} deg {row['cost_db']:>6.2f} "
                         f"{row['level_spread_db']:>7.2f} {row['mean_image_offset_db']:>6.2f} "
                         f"{row['worst_off_axis_loss_db']:>11.2f}  {crossing:>10}")
    width = max(4, *(len(ascii(zone['zone'])) - 2 for zone in best['zones']))
    lines.append(f"Zones at {best['toe_in_deg']} degrees (positive: the right speaker is louder or earlier):")
    lines.append(f"  {'Zone':<{width}}  Left deg  Right deg  Level dB  Level diff  Time diff ms  Image")
    for zone in best['zones']:
        lines.append(f"  {ascii(zone['zone'])[1:-1]:<{width}}  {zone['left_angle_deg']:>8.1f}  "
                     f"{zone['right_angle_deg']:>9.1f}  {zone['level_db']:>8.2f}  "
                     f"{zone['level_difference_db']:>+10.2f}  {zone['time_difference_ms']:>+12.2f}  "
                     f"{zone['image_offset_db']:>+5.1f}")
    return '\n'.join(lines)


def _report_text(report):
    crossover = report['crossover']
    lines = [f"Dispersion and toe-in: {report['status']}",
             _line('Woofer', f"beams from {crossover['woofer_beaming_hz']:.0f} Hz"),
             _line('Crossover', f"{crossover['crossover_hz']:g} Hz: DI {crossover['woofer_di_db']:.1f} dB woofer, "
                   f"{crossover['tweeter_di_db']:.1f} dB tweeter, step {crossover['delta_di_db']:+.1f} dB "
                   f"({crossover['match']})")]
    lines += [_line('Cut', f"{item['type']} {item['freq_hz']:g} Hz, Q {item['q']:g}, {item['gain_db']:g} dB: "
                    f"{item['reason']}")
              for item in report['compensation']['filters']] or [_line('Cuts', 'none needed')]
    lines += [_toe_in_text(report['toe_in']), 'Checks:']
    for item in report['findings']:
        lines.append(f"  [{item['status']}] {item['code']}: {item['message']}")
        if item['recommendation']:
            lines.append(f"         {item['recommendation']}")
    return '\n'.join([*lines, report['safety_note']])


def _thresholds_text(values):
    lines = ['Safety limits (inclusive; anything else is refused):']
    lines += [f"  {name:<21} from {item['min']:g} to {item['max']:g} {item['unit']}".rstrip()
              for name, item in values['safety'].items()]
    return '\n'.join([*lines, f"Step of the directivity index at the crossover: warning from "
                      f"{values['directivity_step_warn_db']:g} dB",
                      f"Level spread of the zones: warning above {values['level_spread_warn_db']:g} dB, fail above "
                      f"{values['level_spread_fail_db']:g} dB"])


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.dispersion_toein_beaming_engine', allow_abbrev=False,
        description='Dispersion, beaming, crossover directivity and toe-in of a stereo pair. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid or unsafe values or wrong arguments.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, aliases, text in (('analyze', [], 'judge one pair of speakers'),
                                ('toe-in', ['optimize'], 'find the best toe-in angle'),
                                ('dsp-config', [], 'print a CamillaDSP configuration'),
                                ('presets', [], 'print the presets'), ('thresholds', [], 'print the limits')):
        command = commands.add_parser(name, aliases=aliases, allow_abbrev=False, help=text,
                                      description=text.capitalize() + '.')
        command.set_defaults(command=name)
        command.add_argument('--json', action='store_true', help='print JSON')
        if name != 'thresholds':
            command.add_argument('--preset', metavar='NAME', help='a preset' + (
                '' if name == 'presets' else '; the fields of --input replace its values'))
        if name not in ('presets', 'thresholds'):
            command.add_argument('--input', metavar='FILE', help='a JSON object with the fields of one pair')
    return parser


def _fields(options):
    values = _read_input(options.input) if options.input is not None else {}
    preset = values.pop('preset', None)
    if options.preset is not None:
        if preset is not None:
            raise DispersionError('preset: is given both as an option and in the input', 'conflict')
        preset = options.preset
    elif options.input is None:
        raise DispersionError('preset: --preset or --input is required', 'missing_field')
    for name in values:                     # before they become arguments
        if name not in DEFAULTS:
            raise DispersionError(f'{_label(name)}: is not a known field', 'unknown_field')
    return preset, values


def _run(options):
    """(text, exit status) of one command."""
    if options.command == 'thresholds':
        return (_json if options.json else _thresholds_text)(thresholds()), 0
    if options.command == 'presets':
        presets = list_presets()
        if options.preset is not None:
            presets = {options.preset: presets[_choice(options.preset, 'preset', tuple(PRESETS))]}
        return _json(presets) if options.json or options.preset is not None else '\n'.join(
            f"{name:<41} {values['description']}" for name, values in presets.items()), 0
    preset, values = _fields(options)
    if options.command == 'dsp-config':
        config = build_camilladsp_config(preset, **values)
        text = render_yaml(config)
        if options.json:
            return _json({'ok': True, 'config': config, 'yaml': text}), 0
        return ('# Offline proposal: replace both device placeholders, and check the channel order with the amplifiers '
                'off.\n' + text.rstrip('\n')), 0
    report = analyze_dispersion(preset, **values)
    status = 0 if report['ok'] else 1
    if options.command == 'analyze':
        return (_json if options.json else _report_text)(report), status
    if options.json:
        return _json({name: report[name] for name in ('schema_version', 'status', 'ok', 'preset', 'toe_in',
                                                      'safety_note')}), status
    return f"{_toe_in_text(report['toe_in'])}\n{SAFETY_NOTE}", status


def main(argv=None):
    """Run one command and return the exit status: 0 pass or warn, 1 fail, 2 invalid or unsafe values."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        text, status = _run(_parser().parse_args(argv))
    except SystemExit as stop:              # --help
        return stop.code or 0
    except DispersionError as error:
        if '--json' in argv:
            _emit(_json({'ok': False, 'code': error.code, 'message': error.message}), sys.stdout)
        _emit(f'error: {error.message}', sys.stderr)
        return 2
    _emit(text, sys.stdout)
    return status


if __name__ == '__main__':
    sys.exit(main())
