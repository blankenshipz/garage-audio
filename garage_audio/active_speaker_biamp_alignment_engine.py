"""Active bi-amp and tri-amp driver alignment, time of flight and acoustic crossover engine (stdlib only).

``analyze(values)`` judges one speaker, ``dsp_config(values)`` gives a cut-only CamillaDSP 4.1 configuration and
``render_yaml(config)`` its text. ``values`` is a dict with the fields in FIELDS; ``preset_values`` returns those of a
preset. An invalid or unsafe value raises ``AlignmentError``.

Geometry. A driver is a point source at its acoustic center: ``offset_mm`` behind the baffle plane, larger is farther from
the listener, and at its height. The highest driver is at ``tweeter_height_m``, each other one ``spacing_mm`` or
``lower_spacing_mm`` below the next. With the listening distance D from the baffle plane:

* path = sqrt((D + offset)^2 + (height - ear height)^2), c = 331.3 sqrt(1 + T / 273.15), time of flight = path / c.
* delay = (longest path - path) / c. The driver that is farthest away gets 0, so no delay is negative.
* level pad = lowest sensitivity - sensitivity, in dB at 2.83 V: 0 or less, the quieter driver is never boosted. A
  sensitivity at 1 W is converted with 10 log10(8 / impedance). Equal amplifier gains are assumed.

Summation. At a crossover both neighbors are added as complex numbers: the analog prototypes of their filters, their level
and exp(-j 2 pi f t) for what is left of the arrival times. The phase between the two filters of a crossover is 180 degrees
for LR2 and BW2, which need one driver inverted, and 0 (or 360, or 720) for LR4, LR8 and BW4.

* Reverse null depth = level with the polarity of the topology - level with the opposite one, in dB, at the crossover.
  It is limited to 60 dB. For equal levels and a phase error p it is 20 log10(cot(p / 2)).
* Phase loss = level of a sum in phase - level of the real sum.

With three ways the drivers above a crossover also pass its high-pass, and those below pass an all-pass with the phase of
the next crossover. So every pair keeps its phase. For LR2, LR4 and LR8 this is exact. For BW2 and BW4 it is
within 12 degrees for crossovers one octave apart, and within 3 degrees from two octaves on. The subsonic high-pass is on
every output for the same reason.

Lobing. At angle a from the horizontal, far away, the path of the lower driver less that of the upper one is
R sin(a + b), with R and b the distance and direction between both acoustic centers. The lobe is where the pair is in
phase and a null where it is in opposite phase; both are given relative to the direction of the ear. For drivers above each
other this is asin(c t / d) for the lobe and asin((c t +- wavelength / 2) / d) for the nulls. Positive is up.

Verdicts: warn for a phase error above 15 degrees, a null depth below 20 dB, a phase loss above 1 dB, a lobe tilted by more
than 5 degrees or a null closer than 15 degrees to the ear. Fail for a phase error above 120 degrees or a phase loss above 6
dB. ``delay``, ``null-check`` and ``lobing`` judge only their own part, ``analyze`` and ``dsp-config`` everything.

Refused, never adjusted: a tweeter high-pass below 800 Hz, a pad, EQ or shelf gain above 0 dB, a shelf Q above 0.7071, a
limiter outside -12.0 to -0.1 dBFS, a sweep above -12 dBFS, an identify tone above -20 dBFS, a delay outside 0 to 20 ms,
also a calculated one, a subsonic high-pass below max(18 Hz, 0.7 times the port tuning), playback above 240 min, and
every value outside LIMITS, NaN and infinity.

Not modelled: the response and phase of the drivers themselves, their directivity, reflections and the room. Measure.

Read-only: nothing here opens a device, plays sound or applies a setting. Only ``--input`` reads a file. Exit status of the
command: 0 pass, 1 warn, 2 fail, refused or invalid. A reader that stops early, such as head, does not change it.
"""
import argparse
import cmath
import json
import math
import os
import sys

from .crossover_advisor import SLOPES, filter_response
from .dsp_linter import lint_dsp_config
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
PASS, WARN, FAIL = 'pass', 'warn', 'fail'
EXIT_STATUS = {PASS: 0, WARN: 1, FAIL: 2}

LAYOUTS = {'bi-amp-2way': ('woofer', 'tweeter'), 'bi-amp-2way-plus-sub': ('sub', 'woofer', 'tweeter'),
           'tri-amp-3way': ('woofer', 'mid', 'tweeter')}                      # from low to high
DRIVERS = ('sub', 'woofer', 'mid', 'tweeter')
TOPOLOGIES = tuple(SLOPES)
INVERTING = ('LR2', 'BW2')
# (all-pass type, corner relative to the crossover, Q): the phase of a whole crossover, for the drivers below it.
_PHASE_MATCH = {
    'LR2': (('AllpassFO', 1.0, None),), 'LR4': (('Allpass', 1.0, math.sqrt(0.5)),),
    'LR8': tuple(('Allpass', 1.0, 0.5 / math.sin(math.pi * step / 8)) for step in (1, 3)),
    'BW2': (('AllpassFO', math.sqrt(2.0), None),),
    'BW4': (('AllpassFO', 1.0 / (math.sin(math.pi / 8) + math.sin(3 * math.pi / 8)), None),)}

TOLERANCE = 1e-9                            # so that float noise does not decide right on a limit
CAP_DB = 60.0                               # a perfect null is minus infinity, which JSON cannot hold
WARN_PHASE_DEG, FAIL_PHASE_DEG = 15.0, 120.0
WARN_LOSS_DB, FAIL_LOSS_DB = 1.0, 6.0
WARN_NULL_DEPTH_DB = 20.0
WARN_TILT_DEG, WARN_NULL_ANGLE_DEG = 5.0, 15.0
RIPPLE_POINTS = 97

# Safety bounds, all inclusive.
MIN_TWEETER_HPF_HZ = 800.0
MAX_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071                        # sqrt(0.5) = 0.70710678... is above this
LIMITER_DBFS = (-12.0, -0.1)
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = -12.0, -20.0
DELAY_MS = (0.0, 20.0)
MIN_SUBSONIC_HZ, SUBSONIC_FACTOR = 18.0, 0.7
MAX_PLAY_CAP_MIN = 240.0

# Lowest and highest value of each number, both allowed, and the unit.
LIMITS = {
    'crossover_hz': (MIN_TWEETER_HPF_HZ, 10000.0, 'Hz'), 'lower_crossover_hz': (30.0, 5000.0, 'Hz'),
    'spacing_mm': (0.0, 2000.0, 'mm'), 'lower_spacing_mm': (0.0, 5000.0, 'mm'),
    'temperature_c': (-30.0, 60.0, 'C'), 'speed_of_sound_mps': (300.0, 370.0, 'm/s'),
    'listening_distance_m': (0.3, 50.0, 'm'), 'ear_height_m': (0.0, 5.0, 'm'), 'tweeter_height_m': (0.0, 5.0, 'm'),
    'port_tuning_hz': (5.0, 120.0, 'Hz'), 'subsonic_hpf_hz': (MIN_SUBSONIC_HZ, 200.0, 'Hz'),
    'eq_gain_db': (-40.0, MAX_GAIN_DB, 'dB'), 'eq_freq_hz': (20.0, 20000.0, 'Hz'), 'eq_q': (0.1, 10.0, ''),
    'shelf_gain_db': (-40.0, MAX_GAIN_DB, 'dB'), 'shelf_freq_hz': (20.0, 500.0, 'Hz'),
    'shelf_q': (0.1, MAX_SHELF_Q, ''), 'limiter_dbfs': (*LIMITER_DBFS, 'dBFS'),
    'sweep_dbfs': (-120.0, MAX_SWEEP_DBFS, 'dBFS'), 'identify_dbfs': (-120.0, MAX_IDENTIFY_DBFS, 'dBFS'),
    'play_cap_min': (1.0, MAX_PLAY_CAP_MIN, 'min')}
DRIVER_LIMITS = {'offset_mm': (-15000.0, 15000.0, 'mm'), 'sensitivity_db': (60.0, 130.0, 'dB'),
                 'impedance_ohm': (1.0, 32.0, 'ohm'), 'delay_ms': (*DELAY_MS, 'ms'), 'pad_db': (-60.0, MAX_GAIN_DB, 'dB')}
LIMITS |= {f'{driver}_{name}': limit for driver in DRIVERS for name, limit in DRIVER_LIMITS.items()}
CHOICES = {'layout': tuple(LAYOUTS), 'topology': TOPOLOGIES, 'polarity': ('auto', 'normal', 'inverted'),
           'lower_polarity': ('auto', 'normal', 'inverted'), 'sensitivity_basis': ('2.83v', '1w')}
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
FIELDS = (*CHOICES, *LIMITS, 'sample_rate_hz')
LOWER_FIELDS = ('lower_crossover_hz', 'lower_spacing_mm', 'lower_polarity')     # only with three ways
DEFAULTS = {
    'layout': 'bi-amp-2way', 'topology': 'LR4', 'polarity': 'auto', 'sensitivity_basis': '2.83v',
    'listening_distance_m': 3.0, 'ear_height_m': 1.0, 'tweeter_height_m': 1.0, 'eq_gain_db': 0.0, 'eq_freq_hz': 100.0,
    'eq_q': 1.0, 'shelf_gain_db': 0.0, 'shelf_freq_hz': 100.0, 'shelf_q': MAX_SHELF_Q, 'limiter_dbfs': -1.0,
    'sweep_dbfs': -18.0, 'identify_dbfs': -30.0, 'play_cap_min': 180.0, 'sample_rate_hz': 48000}
DEFAULT_TEMPERATURE_C = 20.0
MAX_INPUT_BYTES = 65536
SAFETY_NOTE = 'Calculated from entered values: measure before playing loud. Nothing was played or changed.'


def _preset(description, **values):
    return {'description': description, 'values': values}


PRESETS = {
    'pa-12in-horn-biamp-lr4': _preset(
        'PA top, 12 inch woofer under a horn with a recessed compression driver', layout='bi-amp-2way', topology='LR4',
        crossover_hz=1200.0, spacing_mm=330.0, woofer_offset_mm=60.0, tweeter_offset_mm=145.0,
        woofer_sensitivity_db=97.0, tweeter_sensitivity_db=108.0, temperature_c=15.0, listening_distance_m=4.0,
        ear_height_m=1.2, tweeter_height_m=1.4, limiter_dbfs=-3.0),
    'bookshelf-6p5in-dome-biamp': _preset(
        'Bookshelf speaker, 6.5 inch woofer and dome tweeter on a flat baffle', layout='bi-amp-2way', topology='LR4',
        crossover_hz=2500.0, spacing_mm=160.0, woofer_offset_mm=35.0, tweeter_offset_mm=5.0,
        woofer_sensitivity_db=87.0, tweeter_sensitivity_db=91.0, temperature_c=22.0, listening_distance_m=2.5,
        ear_height_m=1.1, tweeter_height_m=1.1),
    'garage-2way-plus-ported-sub': _preset(
        'Two-way garage speakers with a ported subwoofer closer to the listener', layout='bi-amp-2way-plus-sub',
        topology='LR4', crossover_hz=2200.0, lower_crossover_hz=80.0, spacing_mm=180.0, lower_spacing_mm=600.0,
        sub_offset_mm=-300.0, woofer_offset_mm=40.0, tweeter_offset_mm=8.0, sub_sensitivity_db=92.0,
        woofer_sensitivity_db=89.0, tweeter_sensitivity_db=93.0, port_tuning_hz=28.0, temperature_c=10.0,
        listening_distance_m=3.0, ear_height_m=1.1, tweeter_height_m=1.1),
    'triamp-3way-shop-monitor': _preset(
        'Shop monitor with a ported woofer, midrange and horn tweeter', layout='tri-amp-3way', topology='LR4',
        crossover_hz=3000.0, lower_crossover_hz=400.0, spacing_mm=150.0, lower_spacing_mm=280.0, woofer_offset_mm=70.0,
        mid_offset_mm=40.0, tweeter_offset_mm=55.0, woofer_sensitivity_db=93.0, mid_sensitivity_db=95.0,
        tweeter_sensitivity_db=105.0, port_tuning_hz=35.0, temperature_c=18.0, listening_distance_m=3.0,
        ear_height_m=1.3, tweeter_height_m=1.4, limiter_dbfs=-2.0),
    'wide-spacing-vertical-lobing-warn': _preset(
        'Horn on a stand far above its woofer: aligned, but with a null close to the ear', layout='bi-amp-2way',
        topology='LR4', crossover_hz=2000.0, spacing_mm=600.0, woofer_offset_mm=50.0, tweeter_offset_mm=20.0,
        woofer_sensitivity_db=95.0, tweeter_sensitivity_db=106.0, temperature_c=20.0, listening_distance_m=3.0,
        ear_height_m=1.2, tweeter_height_m=1.5),
    'lr2-polarity-invert-check': _preset(
        'LR2 crossover, which is only flat with the tweeter inverted', layout='bi-amp-2way', topology='LR2',
        crossover_hz=2800.0, spacing_mm=150.0, woofer_offset_mm=30.0, tweeter_offset_mm=4.0,
        woofer_sensitivity_db=88.0, tweeter_sensitivity_db=91.0, temperature_c=20.0, listening_distance_m=2.5),
    'unsafe-tweeter-hpf-600hz-fail': _preset(
        'Counterexample: a tweeter crossed over at 600 Hz, refused', layout='bi-amp-2way', topology='LR4',
        crossover_hz=600.0, spacing_mm=160.0, woofer_offset_mm=35.0, tweeter_offset_mm=5.0, woofer_sensitivity_db=87.0,
        tweeter_sensitivity_db=91.0),
    'unsafe-positive-pad-fail': _preset(
        'Counterexample: a +3 dB pad that boosts the woofer, refused', layout='bi-amp-2way', topology='LR4',
        crossover_hz=2500.0, spacing_mm=160.0, woofer_offset_mm=35.0, tweeter_offset_mm=5.0, woofer_sensitivity_db=87.0,
        tweeter_sensitivity_db=91.0, woofer_pad_db=3.0)}


class AlignmentError(ValueError):
    """A refusal with a stable ``code``. Its message is one line."""

    def __init__(self, message, code='invalid_argument'):
        message = ' '.join(message.split())
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': FAIL, 'refused': True,
            'error': {'code': error.code, 'message': error.message}}


# ---- validation ----------------------------------------------------------------------------------
def _number(name, value, limits=None):
    """The value as a finite float inside its limits; bools, texts, NaN and infinities are refused."""
    low, high, unit = limits or LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:             # NaN fails every comparison
        given = f', not {value}' if type(value) is float else ''
        rule = ' (tweeter protection)' if name == 'crossover_hz' else ''
        raise AlignmentError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip() + given + rule,
                             'out_of_range')
    return float(value) + 0.0               # no -0.0


def subsonic_floor_hz(port_tuning_hz=None):
    """The lowest subsonic high-pass: 18 Hz, and for a ported box at least 0.7 times its tuning."""
    return MIN_SUBSONIC_HZ if port_tuning_hz is None else max(
        MIN_SUBSONIC_HZ, SUBSONIC_FACTOR * _number('port_tuning_hz', port_tuning_hz))


def validate(values):
    """All fields, checked and with defaults. What does not apply or is to be calculated is None."""
    if type(values) is not dict:
        raise AlignmentError('input: must be a JSON object', 'invalid_input')
    for key in values:
        if key not in FIELDS:
            raise AlignmentError(f'input: unknown field {ascii(key)[:60]}', 'unknown_field')
    result = dict.fromkeys(FIELDS) | DEFAULTS
    for name, value in values.items():
        if name in CHOICES:
            if type(value) is not str or value not in CHOICES[name]:
                raise AlignmentError(f"{name}: must be one of {', '.join(CHOICES[name])}")
            result[name] = value
        elif name == 'sample_rate_hz':
            if type(value) not in (int, float) or value not in SAMPLE_RATES:
                raise AlignmentError(f"{name}: must be one of {', '.join(map(str, SAMPLE_RATES))}")
            result[name] = int(value)
        else:
            result[name] = _number(name, value)

    drivers = LAYOUTS[result['layout']]
    unused = [f'{driver}_{name}' for driver in DRIVERS if driver not in drivers for name in DRIVER_LIMITS]
    for name in (*unused, *(LOWER_FIELDS if len(drivers) == 2 else ())):
        if name in values:
            raise AlignmentError(f"{name}: does not apply to the layout {result['layout']}", 'conflict')
    required = ['crossover_hz', 'spacing_mm', *(f'{driver}_sensitivity_db' for driver in drivers)]
    if len(drivers) == 3:
        required += LOWER_FIELDS[:2]
        result['lower_polarity'] = result['lower_polarity'] or 'auto'
    for name in required:
        if result[name] is None:
            raise AlignmentError(f'{name}: is required', 'missing_field')
    for driver in drivers:
        for name, default in (('offset_mm', 0.0), ('impedance_ohm', 8.0)):
            if result[f'{driver}_{name}'] is None:
                result[f'{driver}_{name}'] = default
    if result['speed_of_sound_mps'] is None:
        if result['temperature_c'] is None:
            result['temperature_c'] = DEFAULT_TEMPERATURE_C
    elif result['temperature_c'] is not None:
        raise AlignmentError('speed_of_sound_mps: cannot be given together with temperature_c', 'conflict')

    lowest = result['crossover_hz']
    if len(drivers) == 3:
        if 2 * result['lower_crossover_hz'] > lowest:
            raise AlignmentError('lower_crossover_hz: must be at least one octave below crossover_hz')
        lowest = result['lower_crossover_hz']
    floor = subsonic_floor_hz(result['port_tuning_hz'])
    if result['subsonic_hpf_hz'] is None:
        if result['port_tuning_hz'] is not None:        # rounded up, so that the text of it is not below the floor
            result['subsonic_hpf_hz'] = math.ceil(floor * 1000 - 1e-6) / 1000
    elif result['subsonic_hpf_hz'] < floor - TOLERANCE:
        raise AlignmentError(f'subsonic_hpf_hz: must be at least {floor:.4g} Hz for a port tuned to '
                             f"{result['port_tuning_hz']:g} Hz", 'out_of_range')
    if 2 * (result['subsonic_hpf_hz'] or 0.0) > lowest:
        raise AlignmentError('subsonic_hpf_hz: must be at least one octave below the lowest crossover')
    if _heights(result)[drivers[0]] < -TOLERANCE:
        raise AlignmentError(f'tweeter_height_m: too low for the spacing, the {drivers[0]} would be below the floor')
    for driver in drivers:
        if result['listening_distance_m'] + result[f'{driver}_offset_mm'] / 1000 < 0.1:
            raise AlignmentError(f'{driver}_offset_mm: places the driver at or behind the listener')
    return result


def preset_values(name):
    """A copy of the values of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise AlignmentError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name]['values'])


# ---- time of flight and level --------------------------------------------------------------------
def speed_of_sound(temperature_c):
    """In m/s, for dry air."""
    return 331.3 * math.sqrt(1.0 + _number('temperature_c', temperature_c) / 273.15)


def _heights(inputs):
    """The height of every driver in m."""
    drivers = LAYOUTS[inputs['layout']]
    result = {'tweeter': inputs['tweeter_height_m'], drivers[-2]: inputs['tweeter_height_m'] - inputs['spacing_mm'] / 1000}
    if len(drivers) == 3:
        result[drivers[0]] = result[drivers[1]] - inputs['lower_spacing_mm'] / 1000
    return result


def alignment_delays_ms(paths_m, speed_mps):
    """The delay of every driver, so that all arrive with the farthest one. Never negative; above 20 ms is refused."""
    farthest = max(paths_m.values())
    delays = {driver: (farthest - path) / speed_mps * 1000 for driver, path in paths_m.items()}
    for driver, delay in delays.items():
        if not DELAY_MS[0] <= delay <= DELAY_MS[1]:
            raise AlignmentError(f'{driver}: needs a delay of {delay:.3f} ms, outside {DELAY_MS[0]:g} to {DELAY_MS[1]:g} '
                                 'ms; move the drivers closer together', 'delay_out_of_range')
    return delays


def level_pads_db(sensitivities_db):
    """The cut that brings every driver to the quietest one: 0 dB or less."""
    quietest = min(sensitivities_db.values())
    return {driver: quietest - value + 0.0 for driver, value in sensitivities_db.items()}


def _drivers(inputs, speed):
    names, heights = LAYOUTS[inputs['layout']], _heights(inputs)
    paths = {name: math.hypot(inputs['listening_distance_m'] + inputs[f'{name}_offset_mm'] / 1000,
                              heights[name] - inputs['ear_height_m']) for name in names}
    sensitivities = {name: inputs[f'{name}_sensitivity_db'] + (
        0.0 if inputs['sensitivity_basis'] == '2.83v' else 10 * math.log10(8 / inputs[f'{name}_impedance_ohm']))
        for name in names}
    needed, pads = alignment_delays_ms(paths, speed), level_pads_db(sensitivities)
    quietest, rows = min(sensitivities.values()), []
    for name in names:
        delay, pad = (needed[name] if inputs[f'{name}_delay_ms'] is None else inputs[f'{name}_delay_ms'],
                      pads[name] if inputs[f'{name}_pad_db'] is None else inputs[f'{name}_pad_db'])
        _number(f'{name}_pad_db', pad)
        flight = paths[name] / speed * 1000
        rows.append({'driver': name, 'offset_mm': inputs[f'{name}_offset_mm'], 'height_m': heights[name],
                     'path_m': paths[name], 'flight_ms': flight, 'needed_delay_ms': needed[name], 'delay_ms': delay,
                     'arrival_ms': flight + delay, 'sensitivity_db': sensitivities[name], 'needed_pad_db': pads[name],
                     'pad_db': pad, 'level_db': sensitivities[name] + pad - quietest})
    return rows


# ---- filters and summation -----------------------------------------------------------------------
def recommended_polarity(topology):
    """'inverted' for LR2 and BW2, whose two filters are 180 degrees apart, else 'normal'."""
    if topology not in TOPOLOGIES:
        raise AlignmentError(f"topology: must be one of {', '.join(TOPOLOGIES)}")
    return 'inverted' if topology in INVERTING else 'normal'


def _corners(inputs):
    """The crossover frequencies from low to high."""
    return [item for item in (inputs['lower_crossover_hz'], inputs['crossover_hz']) if item is not None]


def _stages(inputs):
    """For every driver its filters as (kind, corner in Hz, Q). The kinds highpass and lowpass have the topology."""
    corners = _corners(inputs)
    result = {}
    for index, name in enumerate(LAYOUTS[inputs['layout']]):
        stages = [('highpass', corner, None) for corner in corners[:index]]
        if index < len(corners):
            stages.append(('lowpass', corners[index], None))
        for corner in corners[index + 1:]:
            stages += [(kind, corner * factor, q) for kind, factor, q in _PHASE_MATCH[inputs['topology']]]
        result[name] = stages
    return result


def _stage_response(topology, stage, freq):
    kind, corner, q = stage
    if kind in ('highpass', 'lowpass'):
        return filter_response(topology, kind, corner, freq)
    s = 1j * freq / corner
    return (1 - s) / (1 + s) if kind == 'AllpassFO' else (1 - s / q + s * s) / (1 + s / q + s * s)


def _signs(inputs, polarities):
    """+1 or -1 for every driver. A crossover inverts everything above it relative to what is below."""
    signs = [1]
    for polarity in polarities:
        signs.append(-signs[-1] if polarity == 'inverted' else signs[-1])
    return dict(zip(LAYOUTS[inputs['layout']], signs, strict=True))


def _db(value):
    return max(-CAP_DB, 20 * math.log10(abs(value))) if value else -CAP_DB


def _turn(degrees):
    """The same angle from -180 to 180."""
    return math.remainder(degrees, 360.0)


def summation(lower, upper, topology):
    """What two complex amplitudes at a crossover add up to, ``upper`` without any inversion.

    Levels are relative to the louder driver on its own; the filters at the crossover are part of the amplitudes.
    """
    levels = {'normal': _db(lower + upper), 'inverted': _db(lower - upper)}
    best = recommended_polarity(topology)
    other = 'normal' if best == 'inverted' else 'inverted'
    return {'in_phase_sum_db': levels['normal'], 'inverted_sum_db': levels['inverted'], 'recommended_polarity': best,
            'reverse_null_depth_db': max(-CAP_DB, min(CAP_DB, levels[best] - levels[other]))}


def _lobing(inputs, pair, freq, speed, phase_deg):
    """Directions of the lobe and the nulls of two neighbors, relative to the ear; None where there are none.

    ``phase_deg`` is the phase of the upper driver relative to the lower one at the ear.
    """
    lower, upper = pair
    rise = upper['height_m'] - lower['height_m']
    wavelength = speed / freq
    result = {'spacing_mm': rise * 1000, 'wavelength_mm': wavelength * 1000, 'spacing_wavelengths': rise / wavelength,
              'lobe_tilt_deg': None, 'first_null_deg': None, 'null_above_deg': None, 'null_below_deg': None}
    if rise * 1000 < 1e-6:                  # coaxial: no vertical lobing
        return result
    depth = (lower['offset_mm'] - upper['offset_mm']) / 1000
    size, turn = math.hypot(rise, depth), math.atan2(depth, rise)
    ear = math.atan2(inputs['ear_height_m'] - (upper['height_m'] + lower['height_m']) / 2, inputs['listening_distance_m'])

    def angles(offset):
        """Every direction within 90 degrees where the phase is ``offset`` turns, plus any number of whole ones."""
        found = []
        reach = math.ceil(2 * size / wavelength) + 1
        for number in range(-reach, reach + 1):
            sine = math.sin(ear + turn) + wavelength * (number + offset - phase_deg / 360) / size
            if abs(sine) <= 1:
                for angle in (math.asin(sine), math.pi - math.asin(sine)):
                    relative = math.degrees(math.remainder(angle - turn - ear, 2 * math.pi))
                    if abs(relative) <= 90:
                        found.append(relative)
        return found

    def nearest(found):                     # of two equally near ones, the upper
        return min(found, key=lambda angle: (round(abs(angle), 9), -angle), default=None)

    nulls = angles(0.5)
    result['lobe_tilt_deg'], result['first_null_deg'] = nearest(angles(0.0)), nearest(nulls)
    result['null_above_deg'] = min((angle for angle in nulls if angle >= 0), default=None)
    result['null_below_deg'] = max((angle for angle in nulls if angle < 0), default=None)
    return result


def _ripple_db(inputs, rows, signs, corner):
    """Highest minus lowest level of all drivers together, from one octave below a crossover to one above."""
    stages, levels = _stages(inputs), []
    for index in range(RIPPLE_POINTS):
        freq = corner * 2 ** (2 * index / (RIPPLE_POINTS - 1) - 1)
        levels.append(_db(sum(signs[row['driver']] * _amplitude(inputs, row, stages, freq, rows[0]['arrival_ms'])
                              for row in rows)))
    return max(levels) - min(levels)


def _amplitude(inputs, row, stages, freq, reference_ms, arrival='arrival_ms'):
    """The complex pressure of a driver at the ear, without its polarity."""
    value = 10 ** (row['level_db'] / 20) * cmath.exp(-2j * math.pi * freq * (row[arrival] - reference_ms) / 1000)
    for stage in stages[row['driver']]:
        value *= _stage_response(inputs['topology'], stage, freq)
    return value


def _junctions(inputs, rows, speed):
    corners, stages = _corners(inputs), _stages(inputs)
    best = recommended_polarity(inputs['topology'])
    chosen = [inputs['lower_polarity'], inputs['polarity']][-len(corners):]
    chosen = [best if item == 'auto' else item for item in chosen]
    signs, result = _signs(inputs, chosen), []
    for index, (corner, polarity) in enumerate(zip(corners, chosen, strict=True)):
        lower, upper = pair = rows[index], rows[index + 1]
        full = 10 ** (max(lower['level_db'], upper['level_db']) / 20)

        def added(arrival):
            low, high = (_amplitude(inputs, row, stages, corner, lower[arrival], arrival) / full for row in pair)
            return low, high, summation(low, high, inputs['topology'])

        low, high, total = added('arrival_ms')
        used = -high if polarity == 'inverted' else high
        residual = upper['arrival_ms'] - lower['arrival_ms']
        phase = _turn(math.degrees(cmath.phase(used / low)))
        result.append({
            'lower': lower['driver'], 'upper': upper['driver'], 'crossover_hz': corner, 'polarity': polarity, **total,
            'sum_db': total['inverted_sum_db' if polarity == 'inverted' else 'in_phase_sum_db'],
            'phase_loss_db': min(CAP_DB, _db(abs(low) + abs(high)) - _db(low + used)),
            'residual_delay_ms': residual, 'residual_phase_deg': -0.36 * corner * residual, 'phase_deg': phase,
            'ripple_db': _ripple_db(inputs, rows, signs, corner), 'without_delay': added('flight_ms')[2],
            'lobing': _lobing(inputs, pair, corner, speed, phase)})
    return result, signs


# ---- judgement -----------------------------------------------------------------------------------
def worst(verdicts):
    return max((PASS, *verdicts), key=EXIT_STATUS.__getitem__)


def _shown(value, digits=1, unit=''):
    return 'none' if value is None else f'{round(value, digits) + 0.0:.{digits}f}{unit}'


def _checks(junctions):
    """(scope, name, verdict, message, advice) of every check."""
    for item in junctions:
        pair = f"{item['lower']}-{item['upper']}"

        def row(scope, name, warn, fail, message, advice):
            return {'scope': scope, 'name': f'{name} {pair}', 'verdict': FAIL if fail else WARN if warn else PASS,
                    'message': message, 'advice': advice}

        phase, loss, depth = abs(item['residual_phase_deg']), item['phase_loss_db'], item['reverse_null_depth_db']
        yield row('delay', 'alignment', phase > WARN_PHASE_DEG + TOLERANCE, phase > FAIL_PHASE_DEG + TOLERANCE,
                  f"{_shown(item['residual_delay_ms'], 3)} ms left between the arrivals, {_shown(phase)} degrees at "
                  f"{item['crossover_hz']:g} Hz", 'Use the calculated delays and pads.')
        best = item['recommended_polarity']
        yield row('null-check', 'summation', loss > WARN_LOSS_DB + TOLERANCE, loss > FAIL_LOSS_DB + TOLERANCE,
                  f"{item['polarity']} polarity adds up to {_shown(item['sum_db'])} dB, {_shown(loss)} dB lost to phase",
                  f"Set the {item['upper']} to {best} polarity relative to the {item['lower']}."
                  if item['polarity'] != best else
                  'Use the calculated delays and pads.')
        yield row('null-check', 'reverse-null', depth < WARN_NULL_DEPTH_DB - TOLERANCE, False,
                  f"{'inverted' if best == 'normal' else 'normal'} polarity is {_shown(abs(depth))} dB "
                  f"{'louder' if depth < 0 else 'quieter'} than {best}", 'Use the calculated delays and pads.')
        tilt, null = item['lobing']['lobe_tilt_deg'], item['lobing']['first_null_deg']
        yield row('lobing', 'lobing', abs(tilt or 0.0) > WARN_TILT_DEG + TOLERANCE
                  or null is not None and abs(null) < WARN_NULL_ANGLE_DEG - TOLERANCE, False,
                  f"lobe tilt {_shown(tilt, 1, ' degrees')}, first null {_shown(null, 1, ' degrees')}",
                  f"Move the {item['lower']} and {item['upper']} closer together or lower the crossover, and keep the "
                  'ear at the design height.')


def _notes(inputs, signs):
    if inputs['topology'] in INVERTING:
        yield f"{inputs['topology']} protects a driver with only 12 dB per octave; LR4 protects it better."
    flipped = [name for name, sign in signs.items() if sign < 0]
    if flipped:
        yield f"Inverted here: {', '.join(flipped)}. Invert in the DSP or at the terminals, never at both."


def analyze(values, scope=None):
    """The report for one speaker, as a dict ready for JSON.

    ``scope`` is None for everything, or one of 'delay', 'null-check' and 'lobing' to judge only that part.
    """
    inputs = validate(values)
    speed = inputs['speed_of_sound_mps'] or speed_of_sound(inputs['temperature_c'])
    rows = _drivers(inputs, speed)
    junctions, signs = _junctions(inputs, rows, speed)
    for row in rows:
        row['polarity'] = 'inverted' if signs[row['driver']] < 0 else 'normal'
    checks = [item for item in _checks(junctions) if scope in (None, item['scope'])]
    advice = [item['advice'] for item in checks if item['verdict'] != PASS]
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'verdict': worst(item['verdict'] for item in checks), 'refused': False, 'scope': scope or 'all',
            'layout': inputs['layout'], 'topology': inputs['topology'], 'speed_of_sound_mps': speed,
            'temperature_c': inputs['temperature_c'], 'drivers': rows, 'junctions': junctions,
            'checks': [{key: item[key] for key in ('name', 'verdict', 'message')} for item in checks],
            'recommendations': list(dict.fromkeys([*advice, *(_notes(inputs, signs) if scope is None else ())])),
            'inputs': inputs, 'safety_note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _biquad(kind, freq, **more):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, **more}}


def _combo(topology, kind, freq):
    family, order = SLOPES[topology]
    return {'type': 'BiquadCombo', 'parameters': {'type': family + kind.capitalize(), 'freq': freq, 'order': order}}


def _tidy(value, digits=6):
    """Rounded floats, without -0.0. Judgement always comes before this."""
    if type(value) is float:
        return round(value, digits) + 0.0
    if type(value) is dict:
        return {key: _tidy(item, digits) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item, digits) for item in value]
    return value


def _build(inputs, rows):
    """The configuration for checked inputs: stereo in, a pair of outputs per driver, one output for a sub."""
    names, stages = LAYOUTS[inputs['layout']], _stages(inputs)
    filters = {}
    if inputs['subsonic_hpf_hz'] is not None:
        filters['subsonic_highpass'] = _biquad('Highpass', inputs['subsonic_hpf_hz'], q=MAX_SHELF_Q)
    if inputs['shelf_gain_db'] < 0:
        filters['shelf_cut'] = _biquad('Lowshelf', inputs['shelf_freq_hz'], q=inputs['shelf_q'],
                                       gain=inputs['shelf_gain_db'])
    if inputs['eq_gain_db'] < 0:
        filters['eq_cut'] = _biquad('Peaking', inputs['eq_freq_hz'], q=inputs['eq_q'], gain=inputs['eq_gain_db'])
    shared, outputs, routes, steps = list(filters), {}, [], []
    # A single sub comes last, behind the pairs of the other drivers.
    for name in sorted(names, key=lambda item: item == 'sub'):
        first = len(routes)
        routes += [[(0, -6.0206), (1, -6.0206)]] if name == 'sub' else [[(0, 0.0)], [(1, 0.0)]]
        outputs[name] = list(range(first, len(routes)))
        row = next(item for item in rows if item['driver'] == name)
        chain = list(shared)
        for kind, corner, q in stages[name]:
            label = f'{name}_{kind.lower()}'
            label += f'_{sum(item.startswith(label) for item in chain) + 1}' if label in chain else ''
            if kind in ('highpass', 'lowpass'):
                filters[label] = _combo(inputs['topology'], kind, corner)
            else:
                filters[label] = _biquad(kind, corner, **({} if q is None else {'q': q}))
            chain.append(label)
        filters[f'{name}_level'] = {'type': 'Gain', 'parameters': {
            'gain': row['pad_db'], 'inverted': row['polarity'] == 'inverted', 'mute': False}}
        filters[f'{name}_delay'] = {'type': 'Delay', 'parameters': {
            'delay': row['delay_ms'], 'unit': 'ms', 'subsample': True}}
        steps.append({'type': 'Filter', 'channels': outputs[name],
                      'names': [*chain, f'{name}_level', f'{name}_delay', 'limiter']})
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_dbfs']}}
    mapping = [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]}
               for dest, sources in enumerate(routes)]
    return _tidy({
        'devices': {'samplerate': inputs['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': len(routes), 'format': 'F32_LE'}},
        'mixers': {'drivers': {'channels': {'in': 2, 'out': len(routes)}, 'mapping': mapping}},
        'filters': filters, 'pipeline': [{'type': 'Mixer', 'name': 'drivers'}, *steps]}), outputs


def check_config(config, outputs, port_tuning_hz=None):
    """The report of the DSP linter, after every bound was checked again. Raises unless it passes without a warning."""
    for name, entry in config['filters'].items():
        kind, parameters = entry['type'], entry['parameters']
        if 'gain' in parameters:
            _number(f'filters.{name}.gain', parameters['gain'], (-60.0, MAX_GAIN_DB, 'dB'))
        if kind == 'Delay':
            _number(f'filters.{name}.delay', parameters['delay'], (*DELAY_MS, 'ms'))
        elif kind == 'Limiter':
            _number(f'filters.{name}.clip_limit', parameters['clip_limit'], (*LIMITER_DBFS, 'dBFS'))
        elif parameters.get('type') in ('Highpass', 'Lowshelf', 'Highshelf'):
            _number(f'filters.{name}.q', parameters['q'], (0.1, MAX_SHELF_Q, ''))
        if name == 'subsonic_highpass':
            _number(f'filters.{name}.freq', parameters['freq'], (subsonic_floor_hz(port_tuning_hz) - TOLERANCE, 200.0, 'Hz'))
    options = {'speaker_mode': 'biamp', 'tweeter_channels': outputs['tweeter'],
               'tweeter_hpf_floor_hz': MIN_TWEETER_HPF_HZ}
    if port_tuning_hz is not None:
        options |= {'ported_sub_channels': outputs.get('sub', outputs['woofer']), 'port_tuning_hz': port_tuning_hz}
    report = lint_dsp_config(config, **options)
    if report['verdict'] != PASS or report['warnings']:
        found = [*report['violations'], *report['warnings']]
        raise AlignmentError(f"dsp-config: the DSP linter refuses it: {' '.join(found)}", 'unsafe_config')
    return report


def dsp_config(values):
    """{'verdict', 'config', 'outputs', 'lint', 'recommendations'}. A speaker with the verdict fail is refused."""
    report = analyze(values)
    if report['verdict'] == FAIL:
        found = '; '.join(f"{item['name']}: {item['message']}" for item in report['checks'] if item['verdict'] == FAIL)
        raise AlignmentError(f'dsp-config: no configuration for a failed alignment: {found}', 'failed_alignment')
    config, outputs = _build(report['inputs'], report['drivers'])
    lint = check_config(config, outputs, report['inputs']['port_tuning_hz'])
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'verdict': report['verdict'], 'refused': False, 'layout': report['layout'], 'outputs': outputs,
            'config': config, 'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
            'checks': report['checks'], 'recommendations': report['recommendations'], 'safety_note': SAFETY_NOTE}


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is int:
        return str(value)
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{round(value, 6) + 0.0:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is str and value and all(c.isascii() and (c.isalnum() or c == '_') for c in value):
        return value
    raise AlignmentError('yaml: unsupported value', 'internal')


def _yaml(value, indent):
    pad, lines = ' ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) is dict or type(item) is list and item and type(item[0]) is dict:
                lines += [f'{pad}{_scalar(key)}:', *_yaml(item, indent + 2)]
            elif type(item) is list:
                lines.append(f"{pad}{_scalar(key)}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{_scalar(key)}: {_scalar(item)}')
    else:
        for item in value:
            block = _yaml(item, indent + 2)
            lines += [f'{pad}- {block[0].lstrip()}', *block[1:]]
    return lines


def render_yaml(config):
    """A configuration of ``dsp_config`` as YAML text."""
    return '\n'.join(_yaml(config, 0)) + '\n'


def format_config(report):
    """The YAML text with comments that name the outputs and every warning."""
    lines = [f"# Cut-only {report['layout']} crossover for CamillaDSP 4.1. Set the devices before use. Not applied.",
             '# Outputs: ' + ', '.join(f"{name} {' and '.join(map(str, channels))}"
                                      for name, channels in report['outputs'].items())]
    lines += [f"# WARNING {item['name']}: {item['message']}" for item in report['checks'] if item['verdict'] != PASS]
    return '\n'.join(lines) + '\n' + render_yaml(report['config'])


# ---- text ----------------------------------------------------------------------------------------
def thresholds():
    return {'schema_version': SCHEMA_VERSION,
            'safety': {'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ, 'max_eq_shelf_pad_gain_db': MAX_GAIN_DB,
                       'max_shelf_q': MAX_SHELF_Q, 'limiter_dbfs': list(LIMITER_DBFS), 'max_sweep_dbfs': MAX_SWEEP_DBFS,
                       'max_identify_dbfs': MAX_IDENTIFY_DBFS, 'delay_ms': list(DELAY_MS),
                       'min_subsonic_hpf_hz': MIN_SUBSONIC_HZ, 'min_subsonic_port_ratio': SUBSONIC_FACTOR,
                       'max_play_cap_min': MAX_PLAY_CAP_MIN},
            'verdicts': {'warn_phase_deg': WARN_PHASE_DEG, 'fail_phase_deg': FAIL_PHASE_DEG,
                         'warn_phase_loss_db': WARN_LOSS_DB, 'fail_phase_loss_db': FAIL_LOSS_DB,
                         'warn_null_depth_db': WARN_NULL_DEPTH_DB, 'warn_lobe_tilt_deg': WARN_TILT_DEG,
                         'warn_null_angle_deg': WARN_NULL_ANGLE_DEG},
            'inputs': {name: [low, high] for name, (low, high, _) in LIMITS.items()}}


def format_thresholds():
    report = thresholds()
    lines = ['Safety bounds (inclusive, outside is refused):']
    lines += [f"  {name:<25} {f'{value[0]:g} to {value[1]:g}' if type(value) is list else f'{value:g}'}"
              for name, value in report['safety'].items()]
    lines += ['Verdict limits:', *(f'  {name:<25} {value:g}' for name, value in report['verdicts'].items())]
    return '\n'.join([*lines, 'Input ranges (inclusive):', *(
        f'  {name:<25} {low:g} to {high:g} {unit}'.rstrip() for name, (low, high, unit) in LIMITS.items())])


def _format_delay(report):
    source = '' if report['temperature_c'] is None else f" at {report['temperature_c']:g} C"
    yield f"  Speed of sound {report['speed_of_sound_mps']:.2f} m/s{source}"
    yield '  Driver    Path m  Delay ms  Pad dB  Polarity'
    for row in report['drivers']:
        yield (f"  {row['driver']:<8} {row['path_m']:>7.4f} {_shown(row['delay_ms'], 4):>9} {_shown(row['pad_db'], 2):>7}  "
               f"{row['polarity']}")


def _pairs(report):
    return [(item, f"{item['lower']}-{item['upper']} at {item['crossover_hz']:g} Hz") for item in report['junctions']]


def _format_null(report):
    for item, pair in _pairs(report):
        before = item['without_delay']
        yield f"  {report['topology']} {pair}, recommended polarity {item['recommended_polarity']}, used {item['polarity']}"
        yield (f"    In phase {_shown(item['in_phase_sum_db'])} dB, inverted {_shown(item['inverted_sum_db'])} dB, "
               f"reverse null {_shown(item['reverse_null_depth_db'])} dB deep")
        yield (f"    Without delays: in phase {_shown(before['in_phase_sum_db'])} dB, inverted "
               f"{_shown(before['inverted_sum_db'])} dB, reverse null {_shown(before['reverse_null_depth_db'])} dB deep")
        yield f"    Ripple within an octave {_shown(item['ripple_db'], 2)} dB"


def _format_lobing(report):
    for item, pair in _pairs(report):
        lobe = item['lobing']
        yield (f"  Lobing {pair}: spacing {lobe['spacing_mm']:.0f} mm, {lobe['spacing_wavelengths']:.2f} wavelengths")
        yield (f"    Lobe tilt {_shown(lobe['lobe_tilt_deg'], 1, ' deg')}, null above "
               f"{_shown(lobe['null_above_deg'], 1, ' deg')}, null below {_shown(lobe['null_below_deg'], 1, ' deg')}")


_SECTIONS = {'delay': (_format_delay,), 'null-check': (_format_null,), 'lobing': (_format_lobing,),
             'all': (_format_delay, _format_null, _format_lobing)}


def format_report(name, report):
    lines = [f"{report['verdict'].upper()}: {name} ({report['layout']})"]
    for section in _SECTIONS[report['scope']]:
        lines += section(report)
    lines += ['Checks:', *(f"  {item['verdict']:<5} {item['name']}: {item['message']}" for item in report['checks'])]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _comparison_row(name, values):
    """One line of a comparison; a refused setup is a line too, with its reason."""
    try:
        report = analyze(values)
    except AlignmentError as error:
        return {'name': name, 'verdict': FAIL, 'refused': True, 'error': {'code': error.code, 'message': error.message}}
    top = report['junctions'][-1]
    nulls = [abs(item['lobing']['first_null_deg']) for item in report['junctions']
             if item['lobing']['first_null_deg'] is not None]
    return {'name': name, 'verdict': report['verdict'], 'refused': False, 'topology': report['topology'],
            'crossover_hz': top['crossover_hz'], 'max_delay_ms': max(row['delay_ms'] for row in report['drivers']),
            'min_pad_db': min(row['pad_db'] for row in report['drivers']), 'sum_db': top['sum_db'],
            'reverse_null_depth_db': min(item['reverse_null_depth_db'] for item in report['junctions']),
            'nearest_null_deg': min(nulls, default=None), 'polarity': top['polarity']}


def format_comparison(rows):
    width = max(len('Name'), *(len(row['name']) for row in rows))
    lines = [f"{'Name':<{width}}  Verdict  Type  Delay ms  Pad dB  Sum dB  Null dB  Null deg"]
    for row in rows:
        lines.append(f"{row['name']:<{width}}  {row['verdict']:<7}  " + (
            f"refused: {row['error']['message']}" if row['refused'] else
            f"{row['topology']:<4} {_shown(row['max_delay_ms'], 4):>9} {_shown(row['min_pad_db'], 1):>7} "
            f"{_shown(row['sum_db']):>7} {_shown(row['reverse_null_depth_db']):>8} {_shown(row['nearest_null_deg']):>9}"))
    return '\n'.join([*lines, SAFETY_NOTE])


# ---- command line --------------------------------------------------------------------------------
def read_input(path):
    """The JSON object in a file, or on the standard input for '-'."""
    try:
        if path != '-':
            value = read_json_file(path, 'input', MAX_INPUT_BYTES)
        else:
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1) if sys.stdin else b''
            if len(data) > MAX_INPUT_BYTES:
                raise AlignmentError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_input')
            value = json.loads(data)
    except TargetCurveError as error:
        raise AlignmentError(str(error), error.code) from None
    except AlignmentError:
        raise
    except (OSError, ValueError, RecursionError):
        raise AlignmentError('input: not valid JSON', 'invalid_input') from None
    if type(value) is not dict:
        raise AlignmentError('input: must be a JSON object', 'invalid_input')
    return value


def _silence(stream):
    """Point a broken stream at the null device, so that the flush at exit does not fail again."""
    try:
        sink = os.open(os.devnull, os.O_WRONLY)
        os.dup2(sink, stream.fileno())
        os.close(sink)
    except (OSError, ValueError):           # no file behind the stream
        pass


def _emit(text, stream_name='stdout'):
    """Print. False if it could not be written; a reader that left is no error."""
    stream = getattr(sys, stream_name)
    if stream is None:                      # a closed descriptor
        return True
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        _silence(stream)
        return isinstance(error, BrokenPipeError)
    return True


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise AlignmentError(f'arguments: {message}', 'usage')

    def print_help(self, file=None):
        _emit(self.format_help().rstrip('\n'))


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.active_speaker_biamp_alignment_engine', allow_abbrev=False,
                     description='Driver alignment and crossover summation of an active speaker. Read-only.',
                     epilog='Exit status: 0 pass, 1 warn, 2 fail, refused or invalid.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True, parser_class=_Parser)
    for command, text in (('analyze', 'judge everything: delays, pads, summation and lobing'),
                          ('delay', 'time of flight, delays and pads'),
                          ('null-check', 'summation and reverse null in both polarities'),
                          ('lobing', 'vertical lobe tilt and nulls'),
                          ('compare', 'compare setups, or the five topologies for one setup'),
                          ('dsp-config', 'cut-only CamillaDSP 4.1 YAML'), ('presets', 'list the presets'),
                          ('thresholds', 'list the safety bounds and limits')):
        sub = commands.add_parser(command, help=text, description=text, allow_abbrev=False)
        sub.add_argument('--json', action='store_true', help='print JSON')
        if command in ('presets', 'thresholds'):
            continue
        sub.add_argument('--preset', action='append', metavar='NAME', help='a preset (see presets)'
                         + ('; repeatable' if command == 'compare' else ''))
        sub.add_argument('--input', metavar='FILE', help="JSON object, '-' for stdin; replaces fields of the preset")
        if command == 'compare':
            sub.add_argument('--all', action='store_true', help='all presets')
            sub.add_argument('--topologies', action='store_true', help='one setup with each topology')
        fields = sub.add_argument_group('fields', 'Each replaces the value of the preset or file.')
        for name in FIELDS:
            low_high = LIMITS.get(name)
            choices = CHOICES.get(name) or SAMPLE_RATES
            fields.add_argument('--' + name.replace('_', '-'), type=str if name in CHOICES else float, metavar='VALUE',
                                help=f'{low_high[0]:g} to {low_high[1]:g} {low_high[2]}'.rstrip() if low_high else
                                ', '.join(map(str, choices)))
    return parser


def _setups(args):
    """[(name, values)] of the presets, each with the fields of --input and the options."""
    given = {} if args.input is None else read_input(args.input)
    given |= {name: getattr(args, name) for name in FIELDS if getattr(args, name) is not None}
    names = args.preset or []
    if not names and not given:
        raise AlignmentError('arguments: give --preset NAME, --input FILE or the fields', 'usage')
    result = []
    for name in names or [None]:
        values = {} if name is None else preset_values(name)
        if 'speed_of_sound_mps' in given:   # one replaces the other
            values.pop('temperature_c', None)
        result.append(((name or 'input') + (' (changed)' if name and given else ''), values | given))
    return result


def _run(args):
    """(verdict, report for JSON, text)"""
    if args.command == 'presets':
        rows = [{'name': name, 'verdict': _comparison_row(name, preset_values(name))['verdict'], **entry}
                for name, entry in PRESETS.items()]
        return PASS, {'schema_version': SCHEMA_VERSION, 'presets': rows}, '\n'.join(
            f"{row['verdict']:<5} {row['name']:<34} {row['description']}" for row in rows)
    if args.command == 'thresholds':
        return PASS, thresholds(), format_thresholds()
    if args.command == 'compare':
        if args.all:
            if args.preset or args.topologies:
                raise AlignmentError('arguments: --all cannot be given with --preset or --topologies', 'usage')
            args.preset = list(PRESETS)
        setups = _setups(args)
        if args.topologies:
            if len(setups) != 1:
                raise AlignmentError('arguments: --topologies needs exactly one setup', 'usage')
            setups = [(f'{setups[0][0]} {topology}', setups[0][1] | {'topology': topology}) for topology in TOPOLOGIES]
        elif len(setups) < 2:
            raise AlignmentError('arguments: compare needs two --preset, --all or --topologies', 'usage')
        rows = [_comparison_row(*setup) for setup in setups]
        verdict = worst(row['verdict'] for row in rows)
        return verdict, {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'rows': rows}, format_comparison(rows)
    setups = _setups(args)
    if len(setups) != 1:
        raise AlignmentError('arguments: give --preset at most once', 'usage')
    name, values = setups[0]
    if args.command == 'dsp-config':
        report = dsp_config(values)
        text = format_config(report)
        return report['verdict'], {'name': name, **report, 'yaml': text}, text.rstrip('\n')
    report = analyze(values, None if args.command == 'analyze' else args.command)
    return report['verdict'], {'name': name, **report}, format_report(name, report)


def main(argv=None):
    """0 is pass, 1 warn, 2 fail, refused or invalid."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        args = _parser().parse_args(argv)
        verdict, report, text = _run(args)
    except AlignmentError as error:
        if '--json' in argv:
            _emit(json.dumps(error_payload(error), indent=2))
        _emit('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), 'stderr')
        return 2
    except KeyboardInterrupt:               # such as at --input - without a pipe
        return 130
    if not _emit(json.dumps(_tidy(report), indent=2, allow_nan=False) if args.json else text):
        _emit('refused: output: cannot be written', 'stderr')
        return 2
    return EXIT_STATUS[verdict]


if __name__ == '__main__':
    sys.exit(main())
