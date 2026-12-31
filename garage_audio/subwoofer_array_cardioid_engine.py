"""Directional subwoofer arrays: gradient cardioid and 2- or 3-element end-fire (stdlib only).

``analyze_array(...)`` takes the fields of ``ArraySetup`` and an optional ``preset``, and returns a JSON-ready dict.
``build_dsp_config(...)`` returns the CamillaDSP configuration of the same setup, checked with ``dsp_linter``.

Model: identical omnidirectional sources on one axis, free field and far field. The axis points to the listening bay
(0 degrees); 180 degrees is the rear, towards the house wall. An element at position x (metres towards the listener),
with delay t and signed amplitude a, adds a * exp(j 2 pi f (x cos(angle) / c - t)). Levels are relative to one
element. Room boundaries, reflections, the enclosures and the unequal level of near-field coupling are not modeled, so
no number here is a measured in-room result.

* Gradient cardioid: the rear sub is inverted and delayed by d / c. Forward |H| = 2 |sin(2 pi f d / c)|, rear 0.
* End-fire: every sub is delayed by its distance from the rear sub over c. Forward is coherent, and with two subs the
  rear is 2 |cos(2 pi f d / c)|.

A perfect null has an infinite front-to-back ratio; it is reported as ``RATIO_CAP_DB``. Every value outside the safety
limits raises ``ArrayError``; nothing is ever clamped. Read-only: nothing here writes a file, opens a device or
changes live sound.
"""
from __future__ import annotations

import argparse
import cmath
import copy
import dataclasses
import json
import math
import os
import sys
from typing import Optional

from .audio_config import TWEETER_HIGHPASS_MAX_HZ
from .audio_device import LIMITER_DB, TWEETER_FLOOR_HZ
from .crossover_advisor import MAX_PLAY_MINUTES
from .dsp_linter import lint_dsp_config
from .multisub_optimizer import SUBSONIC_FACTOR
from .ops_mcp.room import to_yaml
from .sbir_reflection_advisor import LIMITS as SBIR_LIMITS, speed_of_sound
from .sweep_advisor import IDENTIFY_CEILING_DBFS, MEASUREMENT_CEILING_DBFS

SCHEMA_VERSION = 1
TOPOLOGIES = ('gradient-cardioid', 'endfire-2', 'endfire-3')
LAYOUTS = ('2.2', '2.3', 'bi-amp-cardioid')
ENCLOSURES = ('sealed', 'ported')

MAX_DELAY_MS = 20.0
MAX_SHELF_Q = 0.7071
SUBSONIC_MIN_PORTED_HZ = 18.0
SEALED_SUBSONIC_HZ = 20.0
SAMPLE_RATE_HZ = 48000
# 10 * log10(2), so that the edges of a gradient pair are exactly c / (8 d) and 3 c / (8 d).
HALF_POWER_DB = 10 * math.log10(2)
ANALYSIS_HZ = (20.0, 160.0)
GRID_STEP_HZ = 0.5
RATIO_CAP_DB = 60.0
LEVEL_FLOOR_DB = -60.0
POLAR_STEP_DEG = 15
DEFAULT_POLAR_HZ = (40.0, 60.0, 80.0)
DEFAULT_SPACING_HZ = 60.0
MAX_FILTERS_EACH = 8

# Conventions of this engine for a warning, not physical limits.
WARN_HEADROOM_DB = 4.0          # output lost at the low edge of the passband
WARN_FORWARD_DROP_DB = 6.0      # forward level in the passband below its highest
WARN_REJECTION_DB = 6.0         # average rear rejection in the passband
WARN_DELAY_ERROR_MS = 0.2       # delay set at one temperature, used at another

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'spacing_m': (0.1, 10.0, 'm'),
    'temperature_c': SBIR_LIMITS['temperature_c'],
    'delay_temperature_c': SBIR_LIMITS['temperature_c'],
    'rear_trim_db': (-24.0, 0.0, 'dB'),
    'band_low_hz': (ANALYSIS_HZ[0], ANALYSIS_HZ[1], 'Hz'),
    'band_high_hz': (ANALYSIS_HZ[0], ANALYSIS_HZ[1], 'Hz'),
    'port_tuning_hz': (10.0, 80.0, 'Hz'),
    'subsonic_hz': (10.0, 120.0, 'Hz'),
    'crossover_hz': (40.0, 160.0, 'Hz'),
    'tweeter_hpf_hz': (float(TWEETER_FLOOR_HZ), float(TWEETER_HIGHPASS_MAX_HZ), 'Hz'),
    'limiter_dbfs': (*LIMITER_DB, 'dBFS'),
    'sweep_ceiling_dbfs': (-60.0, float(MEASUREMENT_CEILING_DBFS), 'dBFS'),
    'identify_ceiling_dbfs': (-60.0, float(IDENTIFY_CEILING_DBFS), 'dBFS'),
    'play_cap_min': (1.0, float(MAX_PLAY_MINUTES), 'min'),
}
EQ_LIMITS = {'freq_hz': (20.0, 200.0, 'Hz'), 'q': (0.3, 10.0, ''), 'gain_db': (-24.0, 0.0, 'dB')}
SHELF_LIMITS = {'freq_hz': (20.0, 200.0, 'Hz'), 'q': (0.1, MAX_SHELF_Q, ''), 'gain_db': (-24.0, 0.0, 'dB')}

ASSUMPTIONS = (
    'Free field and far field with identical omnidirectional subwoofers; walls, room modes and reflections are not '
    'modeled.',
    'Modeled rejection is not a measured in-room result. Measure at the listening bay and behind the array.',
    'Crossover, subsonic high-pass, EQ and shelves are the same on every sub, so they leave the ratios unchanged.',
    'The time alignment of the whole array against the mains is not calculated.',
)
SAFETY_NOTE = 'Read-only: nothing was applied and no sound was played.'

PRESETS = {
    'gradient-cardioid-house-wall': {
        'description': 'Two sealed subs, cardioid null towards the house wall',
        'topology': 'gradient-cardioid', 'spacing_m': 1.4},
    'endfire-2sub-deep-bay': {
        'description': 'Two subs in a line along a deep bay',
        'topology': 'endfire-2', 'spacing_m': 1.4},
    'endfire-3sub-shop-floor': {
        'description': 'Three subs in a line on the shop floor',
        'topology': 'endfire-3', 'spacing_m': 1.0, 'layout': '2.3'},
    'compact-gradient-1m-warn': {
        'description': 'Cardioid pair only 1 m apart: loses too much deep bass',
        'topology': 'gradient-cardioid', 'spacing_m': 1.0},
    'cold-winter-garage-detune-warn': {
        'description': 'Delays set at 20 C, garage at -20 C',
        'topology': 'gradient-cardioid', 'spacing_m': 1.4, 'temperature_c': -20.0, 'delay_temperature_c': 20.0},
    'ported-cardioid-subsonic': {
        'description': 'Ported cardioid pair tuned to 30 Hz, with its subsonic high-pass',
        'topology': 'gradient-cardioid', 'spacing_m': 1.4, 'enclosure': 'ported', 'port_tuning_hz': 30.0},
    'excessive-spacing-delay-fail': {
        'description': 'Three subs 4 m apart: the front one would need more than 20 ms',
        'topology': 'endfire-3', 'spacing_m': 4.0},
    'unsafe-positive-trim-fail': {
        'description': 'Cardioid pair with a +3 dB boost on the rear sub',
        'topology': 'gradient-cardioid', 'spacing_m': 1.4, 'rear_trim_db': 3.0},
}


class ArrayError(ValueError):
    """A refused value; ``code`` is stable."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'status': 'fail',
            'error': {'code': error.code, 'message': error.message},
            'applied': False, 'live_sound_changed': False}


# ---- values --------------------------------------------------------------------------------------
def _number(value, name, limits):
    low, high, unit = limits
    if type(value) not in (int, float) or not -1e12 < value < 1e12:  # NaN and infinities fail the comparison
        raise ArrayError(f'{name}: must be a finite number')
    if not low <= value <= high:
        raise ArrayError(f'{name}: must be from {low:g} to {high:g} {unit}'.rstrip() + f', not {value!r}',
                         'out_of_range')
    return float(value)


def _choice(value, name, choices):
    if not isinstance(value, str) or value not in choices:
        raise ArrayError(f"{name}: must be one of {', '.join(choices)}")
    return value


def check_delay_ms(value, name='delay_ms'):
    """The delay of an element, from 0.0 to 20.0 ms. It is refused, never clamped."""
    if type(value) not in (int, float) or not -1e12 < value < 1e12:
        raise ArrayError(f'{name}: must be a finite number')
    if not 0.0 <= value <= MAX_DELAY_MS:
        raise ArrayError(f'{name}: {value:.3f} ms is outside 0.0 to {MAX_DELAY_MS:.1f} ms; reduce the spacing',
                         'delay_out_of_range')
    return float(value)


def _filters(values, name, limits, shelf=False):
    keys = ({'type'} if shelf else set()) | set(limits)
    if not isinstance(values, (list, tuple)) or len(values) > MAX_FILTERS_EACH:
        raise ArrayError(f'{name}: must be a list of at most {MAX_FILTERS_EACH}')
    result = []
    for index, value in enumerate(values):
        label = f'{name}[{index}]'
        if not isinstance(value, dict) or set(value) != keys:
            raise ArrayError(f"{label}: needs exactly {', '.join(sorted(keys))}")
        item = {key: _number(value[key], f'{label}.{key}', limits[key]) for key in limits}
        if shelf:
            item = {'type': _choice(value['type'], f'{label}.type', ('low', 'high')), **item}
        result.append(item)
    return tuple(result)


@dataclasses.dataclass(frozen=True)
class ArraySetup:
    """The checked inputs. ``spacing_m`` is the distance between neighbouring subs."""

    spacing_m: Optional[float] = None
    topology: str = 'gradient-cardioid'
    temperature_c: float = 20.0
    delay_temperature_c: Optional[float] = None     # default: temperature_c
    rear_trim_db: float = 0.0
    band_low_hz: float = 35.0
    band_high_hz: float = 90.0
    enclosure: str = 'sealed'
    port_tuning_hz: Optional[float] = None
    subsonic_hz: Optional[float] = None
    crossover_hz: float = 80.0
    layout: Optional[str] = None                    # default: 2.3 for endfire-3, else 2.2
    tweeter_hpf_hz: Optional[float] = None
    limiter_dbfs: float = -1.0
    sweep_ceiling_dbfs: float = float(MEASUREMENT_CEILING_DBFS)
    identify_ceiling_dbfs: float = float(IDENTIFY_CEILING_DBFS)
    play_cap_min: float = float(MAX_PLAY_MINUTES)
    eq: tuple = ()
    shelves: tuple = ()

    def __post_init__(self):
        def store(name, value):
            object.__setattr__(self, name, value)

        _choice(self.topology, 'topology', TOPOLOGIES)
        _choice(self.enclosure, 'enclosure', ENCLOSURES)
        if self.spacing_m is None:
            raise ArrayError('spacing_m: is required', 'missing_parameter')
        if self.delay_temperature_c is None:
            store('delay_temperature_c', self.temperature_c)
        for name, limits in LIMITS.items():
            value = getattr(self, name)
            if value is not None:
                store(name, _number(value, name, limits))
            elif name not in ('port_tuning_hz', 'subsonic_hz', 'tweeter_hpf_hz'):
                raise ArrayError(f'{name}: must be a finite number')
        if self.band_low_hz >= self.band_high_hz:
            raise ArrayError('band_low_hz: must be below band_high_hz')
        if self.rear_trim_db and self.topology != 'gradient-cardioid':
            raise ArrayError('rear_trim_db: only applies to gradient-cardioid')

        if self.layout is None:
            store('layout', '2.3' if self.topology == 'endfire-3' else '2.2')
        _choice(self.layout, 'layout', LAYOUTS)
        allowed = {'2.2': ('gradient-cardioid', 'endfire-2'), '2.3': ('endfire-3',),
                   'bi-amp-cardioid': ('gradient-cardioid',)}[self.layout]
        if self.topology not in allowed:
            raise ArrayError(f"layout: {self.layout} takes {' or '.join(allowed)}, not {self.topology}")
        if self.layout == 'bi-amp-cardioid':
            if self.tweeter_hpf_hz is None:
                raise ArrayError(f'tweeter_hpf_hz: is mandatory for bi-amp-cardioid, at least {TWEETER_FLOOR_HZ} Hz',
                                 'missing_parameter')
        elif self.tweeter_hpf_hz is not None:
            raise ArrayError('tweeter_hpf_hz: only applies to the bi-amp-cardioid layout')

        if self.enclosure == 'ported':
            if self.port_tuning_hz is None:
                raise ArrayError('port_tuning_hz: is required for a ported subwoofer', 'missing_parameter')
            floor = max(SUBSONIC_MIN_PORTED_HZ, SUBSONIC_FACTOR * self.port_tuning_hz)
            if self.subsonic_hz is None:
                store('subsonic_hz', math.ceil(floor * 10 - 1e-9) / 10)
            elif self.subsonic_hz < floor - 1e-9:
                raise ArrayError(f'subsonic_hz: a port tuned to {self.port_tuning_hz:g} Hz needs at least {floor:g} Hz',
                                 'out_of_range')
        else:
            if self.port_tuning_hz is not None:
                raise ArrayError('port_tuning_hz: only applies to a ported subwoofer')
            if self.subsonic_hz is None:
                store('subsonic_hz', SEALED_SUBSONIC_HZ)
        if self.subsonic_hz >= self.crossover_hz:
            raise ArrayError('subsonic_hz: must be below crossover_hz')
        store('eq', _filters(self.eq, 'eq', EQ_LIMITS))
        store('shelves', _filters(self.shelves, 'shelves', SHELF_LIMITS, shelf=True))
        array_elements(self)                        # refuses a delay outside the bounds


def make_setup(preset=None, **values):
    """An ``ArraySetup``; the values replace those of the preset, and None stands for a value that is not given."""
    fields = {field.name for field in dataclasses.fields(ArraySetup)}
    for name in values:
        if name not in fields:
            raise ArrayError(f'{name}: is not a known argument', 'unknown_field')
    base = {}
    if preset is not None:
        base = copy.deepcopy(PRESETS[_choice(preset, 'preset', tuple(PRESETS))])
        del base['description']
    return ArraySetup(**{**base, **{name: value for name, value in values.items() if value is not None}})


# ---- physics -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Element:
    name: str
    position_m: float           # towards the listener
    delay_ms: float
    inverted: bool = False
    gain_db: float = 0.0

    @property
    def amplitude(self):
        return (-1 if self.inverted else 1) * 10 ** (self.gain_db / 20)


def array_elements(setup):
    """The subs from front (listener side) to rear (house wall side), with their delays."""
    d = setup.spacing_m
    step = d / speed_of_sound(setup.delay_temperature_c) * 1000

    def delay(steps, name):
        return check_delay_ms(round(steps * step, 6), f'delay of the {name} sub')

    if setup.topology == 'gradient-cardioid':
        return (Element('front', d / 2, 0.0),
                Element('rear', -d / 2, delay(1, 'rear'), True, setup.rear_trim_db))
    if setup.topology == 'endfire-2':
        return (Element('front', d / 2, delay(1, 'front')), Element('rear', -d / 2, 0.0))
    return (Element('front', d, delay(2, 'front')), Element('middle', 0.0, delay(1, 'middle')),
            Element('rear', -d, 0.0))


def pressure(elements, freq_hz, angle_deg, speed_mps):
    """The complex far-field sum relative to one element at unit level."""
    along = math.cos(math.radians(angle_deg)) / speed_mps
    return sum(item.amplitude * cmath.exp(2j * math.pi * freq_hz * (item.position_m * along - item.delay_ms / 1000))
               for item in elements)


def _db(value):
    return max(20 * math.log10(value), LEVEL_FLOOR_DB) if value > 0 else LEVEL_FLOOR_DB


def front_to_back_db(forward, rear):
    """(ratio in dB, whether the cap applies). Two levels that are both at the floor have no ratio: 0 dB."""
    floor = 10 ** (LEVEL_FLOOR_DB / 20)
    if forward <= floor and rear <= floor:          # a null in both directions; what is left is rounding noise
        return 0.0, False
    if rear <= forward * 10 ** (-RATIO_CAP_DB / 20):
        return RATIO_CAP_DB, True
    return (20 * math.log10(forward / rear), False) if forward > 0 else (-RATIO_CAP_DB, True)


def _grid(low, high):
    count = int((high - low) / GRID_STEP_HZ + 1e-9)
    points = [low + index * GRID_STEP_HZ for index in range(count + 1)]
    return points if high - points[-1] < 1e-9 else [*points, high]


def _forward_range(level, low_hz, high_hz, target_hz=None):
    """The first and last grid index of one range within 3 dB of the highest forward level, or None.

    A gradient pair has several such ranges of the same height. With ``target_hz`` it is the one that contains it;
    otherwise the one that shares the most hertz with ``low_hz`` to ``high_hz``, the lower one of equals. The edges
    are located between the grid points, so that the grid does not decide which of two ranges shares more.
    """
    points = _grid(*ANALYSIS_HZ)
    forward = [_db(level(freq)) for freq in points]
    threshold = max(forward) - HALF_POWER_DB - 1e-9
    inside = [value >= threshold for value in forward]

    def edge(index, outer):
        """Where the range that has ``index`` inside ends, towards the grid point ``outer``."""
        if not 0 <= outer < len(points):
            return points[index]
        within, without = points[index], points[outer]
        for _ in range(30):
            middle = (within + without) / 2
            if _db(level(middle)) >= threshold:
                within = middle
            else:
                without = middle
        return within

    best, most = None, 0.0
    for first in range(len(points)):
        if not inside[first] or first and inside[first - 1]:
            continue
        last = first
        while last < len(points) - 1 and inside[last + 1]:
            last += 1
        low, high = edge(first, first - 1), edge(last, last + 1)
        if target_hz is not None:
            if low - 1e-6 <= target_hz <= high + 1e-6:
                return first, last
            continue
        shared = round(min(high, high_hz) - max(low, low_hz), 6)
        if shared > most:
            best, most = (first, last), shared
    return best


def _metrics(setup, elements, target_hz=None):
    c = speed_of_sound(setup.temperature_c)

    def level(freq, angle):
        return abs(pressure(elements, freq, angle, c))

    def ratio(freq):
        return front_to_back_db(level(freq, 0), level(freq, 180))

    ratios = [(*ratio(freq), freq) for freq in _grid(*ANALYSIS_HZ)]
    peak = max(ratios, key=lambda item: item[0])
    band = [ratio(freq) for freq in _grid(setup.band_low_hz, setup.band_high_hz)]

    points = _grid(*ANALYSIS_HZ)
    top = max(_db(level(freq, 0)) for freq in points)
    found = _forward_range(lambda freq: level(freq, 0), setup.band_low_hz, setup.band_high_hz, target_hz)
    sought = 'overlaps {:g} to {:g} Hz'.format(setup.band_low_hz, setup.band_high_hz) if target_hz is None \
        else f'contains {target_hz:g} Hz'
    drop = top - min(_db(level(freq, 0)) for freq in _grid(setup.band_low_hz, setup.band_high_hz))

    coherent = sum(abs(item.amplitude) for item in elements)

    def lost(freq):
        return round(max(_db(coherent) - _db(level(freq, 0)), 0.0), 2)

    knee = c / (6 * setup.spacing_m) if setup.topology == 'gradient-cardioid' else None
    # How far the longest delay is from the one that the air at temperature_c needs.
    error = max(item.delay_ms for item in elements) * abs(1 - speed_of_sound(setup.delay_temperature_c) / c)
    return {
        'peak_front_to_back_db': round(peak[0], 2), 'peak_front_to_back_hz': peak[2],
        'average_rear_rejection_db': round(math.fsum(item[0] for item in band) / len(band), 2),
        'ratio_cap_db': RATIO_CAP_DB,
        'ratio_cap_applied': any(item[1] for item in ratios) or any(item[1] for item in band),
        'forward_bandwidth_hz': None if found is None else [points[found[0]], points[found[1]]],
        'forward_bandwidth_limited_by_range': None if found is None else [found[0] == 0, found[1] == len(points) - 1],
        'forward_bandwidth_note': None if found is not None else f'no -3 dB range {sought}',
        'forward_drop_in_band_db': round(drop, 2),
        'headroom': {'knee_hz': None if knee is None else round(knee, 2),
                     'loss_at_knee_db': 0.0 if knee is None else lost(knee),
                     'loss_at_band_low_db': lost(setup.band_low_hz),
                     'loss_at_20hz_db': lost(ANALYSIS_HZ[0])},
        'delay_error_ms': round(error, 3),
    }


def _findings(setup, metrics):
    found = []

    def warn(code, message):
        found.append({'code': code, 'severity': 'WARN', 'message': message})

    loss = metrics['headroom']['loss_at_band_low_db']
    if loss > WARN_HEADROOM_DB:
        # Only a gradient pair loses forward output. Above its forward maximum at c / (4 d) the pair is too wide.
        peak_hz = speed_of_sound(setup.temperature_c) / (4 * setup.spacing_m)
        advice = 'wider' if setup.band_low_hz < peak_hz else 'narrower'
        warn('LOW_FREQUENCY_LOSS', f'{loss:.2f} dB of output is lost to cancellation at {setup.band_low_hz:g} Hz '
             f'(more than {WARN_HEADROOM_DB:g} dB); use a {advice} spacing.')
    drop = metrics['forward_drop_in_band_db']
    if drop > WARN_FORWARD_DROP_DB:
        warn('FORWARD_RESPONSE', f'The forward level falls {drop:.2f} dB below its highest inside the passband.')
    rejection = metrics['average_rear_rejection_db']
    if rejection < WARN_REJECTION_DB:
        warn('LOW_REJECTION', f'The average rear rejection is only {rejection:.2f} dB.')
    error = metrics['delay_error_ms']
    if error > WARN_DELAY_ERROR_MS:
        warn('TEMPERATURE_DETUNE', f'Delays set for {setup.delay_temperature_c:g} C are off by {error:.3f} ms at '
             f'{setup.temperature_c:g} C; calculate them again for this temperature.')
    return found


def analyze_array(preset=None, **values):
    """The report of one array. ``status`` is pass or warn; a setup that is refused raises ArrayError."""
    return _report(preset, make_setup(preset, **values))


def _report(preset, setup, target_hz=None):
    elements = array_elements(setup)
    metrics = _metrics(setup, elements, target_hz)
    findings = _findings(setup, metrics)
    c = speed_of_sound(setup.temperature_c)
    levels = []
    for freq in sorted({ANALYSIS_HZ[0], 25.0, 31.5, setup.band_low_hz, 50.0, 63.0, 80.0, setup.band_high_hz, 100.0,
                        125.0, ANALYSIS_HZ[1]}):
        front, side, rear = (abs(pressure(elements, freq, angle, c)) for angle in (0, 90, 180))
        ratio, capped = front_to_back_db(front, rear)
        levels.append({'freq_hz': freq, 'front_db': round(_db(front), 2), 'side_db': round(_db(side), 2),
                       'rear_db': round(_db(rear), 2), 'front_to_back_db': round(ratio, 2), 'capped': capped})
    return {
        'schema_version': SCHEMA_VERSION, 'preset': preset, 'status': 'warn' if findings else 'pass', 'ok': True,
        'inputs': json.loads(json.dumps(dataclasses.asdict(setup))), 'speed_of_sound_mps': round(c, 2),
        'elements': [dataclasses.asdict(item) for item in elements], 'metrics': metrics, 'levels': levels,
        'findings': findings, 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE,
        'applied': False, 'live_sound_changed': False,
    }


def polar_response(preset=None, frequencies_hz=None, **values):
    """The levels in all directions in steps of 15 degrees, relative to one element and to 0 degrees."""
    report = analyze_array(preset, **values)
    setup = make_setup(preset, **values)
    elements, c = array_elements(setup), speed_of_sound(setup.temperature_c)
    frequencies = DEFAULT_POLAR_HZ if frequencies_hz is None else frequencies_hz
    if not isinstance(frequencies, (list, tuple)) or not 1 <= len(frequencies) <= 12:
        raise ArrayError('frequencies_hz: must be a list of 1 to 12 numbers')
    frequencies = [_number(value, 'frequencies_hz', (*ANALYSIS_HZ, 'Hz')) for value in frequencies]
    rows = []
    for angle in range(0, 360, POLAR_STEP_DEG):
        levels = [_db(abs(pressure(elements, freq, angle, c))) for freq in frequencies]
        front = [_db(abs(pressure(elements, freq, 0, c))) for freq in frequencies]
        rows.append({'angle_deg': angle, 'level_db': [round(value, 2) for value in levels],
                     'relative_db': [round(value - reference, 2) for value, reference in zip(levels, front)]})
    return {**{key: report[key] for key in ('schema_version', 'preset', 'status', 'ok', 'findings', 'assumptions',
                                           'safety_note', 'applied', 'live_sound_changed')},
            'topology': setup.topology, 'spacing_m': setup.spacing_m, 'frequencies_hz': frequencies,
            'level_floor_db': LEVEL_FLOOR_DB, 'polar': rows}


def _table_values(preset, values, chosen_by_table):
    """The preset and the given values without what the table sets itself, which may not be given."""
    given = {name: value for name, value in values.items() if value is not None}
    for name in chosen_by_table:
        if name in given:
            raise ArrayError(f'{name}: is set by the table itself and cannot be given')
    base = copy.deepcopy(PRESETS[_choice(preset, 'preset', tuple(PRESETS))]) if preset is not None else {}
    base.pop('description', None)
    for name in ('layout', 'tweeter_hpf_hz'):
        base.pop(name, None)
    return {**base, **given}


def recommend_spacing(preset=None, frequency_hz=DEFAULT_SPACING_HZ, **values):
    """For every topology, the spacing that puts its forward maximum (gradient) or rear null (end-fire) there."""
    freq = _number(frequency_hz, 'frequency_hz', (*ANALYSIS_HZ, 'Hz'))
    base = _table_values(preset, values, ('spacing_m', 'layout', 'tweeter_hpf_hz'))
    temperature = _number(base.get('temperature_c', 20.0), 'temperature_c', LIMITS['temperature_c'])
    c = speed_of_sound(temperature)
    chosen = [_choice(base['topology'], 'topology', TOPOLOGIES)] if 'topology' in base else list(TOPOLOGIES)
    rows = []
    for topology in chosen:
        spacing = c / ((6 if topology == 'endfire-3' else 4) * freq)
        setup = {**base, 'topology': topology, 'spacing_m': spacing}
        if topology != 'gradient-cardioid' and 'topology' not in base:
            setup.pop('rear_trim_db', None)
        rows.append(_row(topology, setup, freq))
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, **_overall(rows), 'frequency_hz': freq,
            'speed_of_sound_mps': round(c, 2), 'results': rows, 'assumptions': list(ASSUMPTIONS),
            'safety_note': SAFETY_NOTE, 'applied': False, 'live_sound_changed': False}


def _row(topology, values, target_hz=None):
    """One topology of a table. Only a delay that is too long refuses a single row."""
    try:
        report = _report(None, make_setup(**values), target_hz)
    except ArrayError as error:
        if error.code != 'delay_out_of_range':
            raise
        return {'topology': topology, 'spacing_m': round(values['spacing_m'], 3), 'status': 'fail',
                'message': error.message}
    return {'topology': topology, 'spacing_m': round(values['spacing_m'], 3), 'status': report['status'],
            'delays_ms': {item['name']: item['delay_ms'] for item in report['elements']},
            'metrics': report['metrics'], 'findings': report['findings']}


def _overall(rows):
    worst = max((row['status'] for row in rows), key=('pass', 'warn', 'fail').index)
    return {'status': worst, 'ok': worst != 'fail'}


def compare_topologies(preset=None, **values):
    """All topologies at the same spacing. The status is the worst of them."""
    base = _table_values(preset, values, ('topology', 'layout', 'tweeter_hpf_hz'))
    base.pop('topology', None)
    if base.get('spacing_m') is None:
        raise ArrayError('spacing_m: is required', 'missing_parameter')
    rows = [_row(topology, {**base, 'topology': topology,
                            **({} if topology == 'gradient-cardioid' else {'rear_trim_db': 0.0})})
            for topology in TOPOLOGIES]
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, **_overall(rows), 'results': rows,
            'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE, 'applied': False,
            'live_sound_changed': False}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _pass_filter(kind, freq):
    # Not rounded: rounding could put a high-pass below the floor that its value was checked against.
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def _config(setup, elements):
    biamp = setup.layout == 'bi-amp-cardioid'
    mains = (('left_woofer', 0), ('left_tweeter', 0), ('right_woofer', 1), ('right_tweeter', 1)) if biamp \
        else (('left', 0), ('right', 1))
    labels = [name for name, _ in mains] + [f'sub_{item.name}' for item in elements]
    mapping = [{'dest': index, 'sources': [{'channel': source, 'gain': 0.0}]}
               for index, (_, source) in enumerate(mains)]
    # -6.0206 dB from each side: the same bass on left and right adds up to unity, never above it.
    mapping += [{'dest': len(mains) + index, 'sources': [{'channel': 0, 'gain': -6.0206},
                                                        {'channel': 1, 'gain': -6.0206}]}
                for index in range(len(elements))]

    filters = {'mains_highpass': _pass_filter('LinkwitzRileyHighpass', setup.crossover_hz),
               'sub_subsonic': _pass_filter('ButterworthHighpass', setup.subsonic_hz),
               'sub_lowpass': _pass_filter('LinkwitzRileyLowpass', setup.crossover_hz),
               'output_limiter': {'type': 'Limiter', 'parameters': {
                   'clip_limit': round(setup.limiter_dbfs, 4), 'soft_clip': True}}}
    if biamp:
        filters['tweeter_highpass'] = _pass_filter('LinkwitzRileyHighpass', setup.tweeter_hpf_hz)
        filters['woofer_lowpass'] = _pass_filter('LinkwitzRileyLowpass', setup.tweeter_hpf_hz)
    shared = []
    for index, band in enumerate(setup.eq):
        shared.append(f'sub_eq_{index + 1}')
        filters[shared[-1]] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': round(band['freq_hz'], 4), 'q': round(band['q'], 4),
            'gain': round(band['gain_db'], 4)}}
    for index, shelf in enumerate(setup.shelves):
        shared.append(f'sub_shelf_{index + 1}')
        filters[shared[-1]] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf' if shelf['type'] == 'low' else 'Highshelf', 'freq': round(shelf['freq_hz'], 4),
            'q': round(shelf['q'], 4), 'gain': round(shelf['gain_db'], 4)}}

    pipeline = [{'type': 'Mixer', 'name': 'array_mixer'}]

    def step(channel, names):
        pipeline.append({'type': 'Filter', 'channels': [channel], 'names': [*names, 'output_limiter']})

    for index, (name, _) in enumerate(mains):
        step(index, ['tweeter_highpass'] if name.endswith('tweeter') else
             ['mains_highpass', 'woofer_lowpass'] if biamp else ['mains_highpass'])
    for index, item in enumerate(elements):
        prefix = f'sub_{item.name}'
        names = ['sub_subsonic', 'sub_lowpass', *shared]
        if item.inverted or item.gain_db:
            filters[f'{prefix}_gain'] = {'type': 'Gain', 'parameters': {
                'gain': round(item.gain_db, 4), 'inverted': item.inverted, 'scale': 'dB'}}
            names.append(f'{prefix}_gain')
        filters[f'{prefix}_delay'] = {'type': 'Delay', 'parameters': {
            'delay': item.delay_ms, 'unit': 'ms', 'subsample': True}}
        names.append(f'{prefix}_delay')
        step(len(mains) + index, names)

    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': len(labels), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'array_mixer': {'channels': {'in': 2, 'out': len(labels)}, 'labels': labels, 'mapping': mapping}},
        'pipeline': pipeline,
    }


def lint_options(setup):
    """What ``lint_dsp_config`` must be told to check the tweeters and ported subs of a setup."""
    options = {}
    mains = 4 if setup.layout == 'bi-amp-cardioid' else 2
    if setup.layout == 'bi-amp-cardioid':
        options.update(speaker_mode='biamp', tweeter_channels=[1, 3], tweeter_hpf_floor_hz=setup.tweeter_hpf_hz)
    if setup.enclosure == 'ported':
        options.update(ported_sub_channels=list(range(mains, mains + len(array_elements(setup)))),
                       port_tuning_hz=setup.port_tuning_hz)
    return options


def build_dsp_config(preset=None, **values):
    """The report of the setup with ``config``, ``yaml`` and ``lint``. Raises ArrayError; no config is returned then."""
    report = analyze_array(preset, **values)
    setup = make_setup(preset, **values)
    config = _config(setup, array_elements(setup))
    lint = lint_dsp_config(config, **lint_options(setup))
    if lint['verdict'] != 'pass':
        failed = [item for item in lint['checks'] if item['status'] in ('fail', 'warn')]
        reason = failed[0]['message'] if failed else lint['verdict']
        raise ArrayError(f'dsp-config: the configuration does not pass the DSP linter: {reason}', 'lint_failed')
    header = [f'# {setup.topology}, layout {setup.layout}, {setup.spacing_m:g} m spacing, delays for '
              f'{setup.delay_temperature_c:g} C',
              '# Outputs: ' + ', '.join(f'{index} {name}' for index, name in
                                        enumerate(config['mixers']['array_mixer']['labels'])),
              '# front = listening bay side, rear = house wall side.',
              '# Replace the device names, then lint it again and start with the amplifiers turned down.',
              *(f"# WARNING {item['code']}: {item['message']}" for item in report['findings'])]
    return {**report, 'config': config, 'yaml': '\n'.join([*header, '---', to_yaml(config)]),
            'lint': {'verdict': lint['verdict']}}


def thresholds():
    """The limits that are refused and the conventions that warn."""
    return {
        'schema_version': SCHEMA_VERSION,
        'refused_outside': {name: {'min': low, 'max': high, 'unit': unit}
                            for name, (low, high, unit) in {**LIMITS, 'delay_ms': (0.0, MAX_DELAY_MS, 'ms')}.items()},
        'eq': {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in EQ_LIMITS.items()},
        'shelf': {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in SHELF_LIMITS.items()},
        'ported_subsonic_hz_at_least': f'max({SUBSONIC_MIN_PORTED_HZ:g}, {SUBSONIC_FACTOR:g} * port_tuning_hz)',
        'warn': {'low_frequency_loss_db_above': WARN_HEADROOM_DB, 'forward_drop_db_above': WARN_FORWARD_DROP_DB,
                 'average_rear_rejection_db_below': WARN_REJECTION_DB,
                 'temperature_delay_error_ms_above': WARN_DELAY_ERROR_MS},
        'ratio_cap_db': RATIO_CAP_DB,
        'exit_codes': {'0': 'pass', '1': 'warn', '2': 'fail or refused'},
        'applied': False, 'live_sound_changed': False,
    }


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


# ---- command line --------------------------------------------------------------------------------
def _findings_text(report):
    return [f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings']]


def _tail(report):
    return ['Assumptions:', *(f'  - {text}' for text in report['assumptions']), report['safety_note']]


def _range_text(metrics):
    if metrics['forward_bandwidth_hz'] is None:
        return f"none ({metrics['forward_bandwidth_note']})"
    return '{:g} to {:g} Hz'.format(*metrics['forward_bandwidth_hz'])


def _analyze_text(report):
    inputs, metrics, head = report['inputs'], report['metrics'], report['metrics']['headroom']
    capped = f" (ratios are capped at {metrics['ratio_cap_db']:g} dB)" if metrics['ratio_cap_applied'] else ''
    lines = [f"Subwoofer array: {report['status'].upper()}",
             f"  Topology           {inputs['topology']}, {inputs['spacing_m']:g} m spacing, "
             f"{inputs['temperature_c']:g} C ({report['speed_of_sound_mps']:.1f} m/s)"]
    lines += [f"  Sub {item['name']:<14} {item['delay_ms']:.3f} ms, "
              f"{'inverted' if item['inverted'] else 'normal'} polarity, {item['gain_db']:g} dB"
              for item in report['elements']]
    lines += [f"  Peak front/back    {metrics['peak_front_to_back_db']:.2f} dB at "
              f"{metrics['peak_front_to_back_hz']:g} Hz{capped}",
              f"  Rear rejection     {metrics['average_rear_rejection_db']:.2f} dB average, "
              f"{inputs['band_low_hz']:g} to {inputs['band_high_hz']:g} Hz",
              f"  Forward -3 dB      {_range_text(metrics)} (analysed {ANALYSIS_HZ[0]:g} to {ANALYSIS_HZ[1]:g} Hz)",
              f"  Cancellation loss  {head['loss_at_band_low_db']:.2f} dB at {inputs['band_low_hz']:g} Hz, "
              f"{head['loss_at_20hz_db']:.2f} dB at 20 Hz"
              + ('' if head['knee_hz'] is None else
                 f", {head['loss_at_knee_db']:.2f} dB at c/(6d) = {head['knee_hz']:g} Hz"),
              '  Modeled, dB relative to one sub:',
              '  Hz       front 0  side 90  rear 180  front/back']
    lines += [f"  {item['freq_hz']:<8g} {item['front_db']:>7.2f} {item['side_db']:>8.2f} {item['rear_db']:>9.2f} "
              f"{item['front_to_back_db']:>11.2f}{' (cap)' if item['capped'] else ''}" for item in report['levels']]
    return '\n'.join([*lines, *_findings_text(report), *_tail(report)])


def _polar_text(report):
    lines = [f"Polar, {report['topology']}, {report['spacing_m']:g} m: {report['status'].upper()}",
             f"  dB relative to 0 degrees (levels stop at {report['level_floor_db']:g} dB relative to one sub)",
             '  angle' + ''.join(f'{freq:>7g} Hz' for freq in report['frequencies_hz'])]
    lines += [f"  {row['angle_deg']:>5}" + ''.join(f'{value:>10.2f}' for value in row['relative_db'])
              for row in report['polar']]
    return '\n'.join([*lines, *_findings_text(report), *_tail(report)])


def _table_text(title, report):
    lines = [f"{title}: {report['status'].upper()}"]
    for row in report['results']:
        lines.append(f"  {row['topology']:<18} {row['spacing_m']:g} m: {row['status'].upper()}")
        if 'message' in row:
            lines.append(f"    refused: {row['message']}")
            continue
        metrics = row['metrics']
        lines += ['    delays ' + ', '.join(f'{name} {value:.3f} ms' for name, value in row['delays_ms'].items()),
                  f"    rear rejection {metrics['average_rear_rejection_db']:.2f} dB average, forward -3 dB "
                  f"{_range_text(metrics)}, loss at band low {metrics['headroom']['loss_at_band_low_db']:.2f} dB"]
        lines += ['  ' + line for line in _findings_text(row)]
    return '\n'.join([*lines, *_tail(report)])


def _thresholds_text(report):
    lines = ['Refused outside these limits:']
    for prefix, group in (('', 'refused_outside'), ('eq ', 'eq'), ('shelf ', 'shelf')):
        lines += [f"  {prefix + name:<24} {item['min']:g} to {item['max']:g} {item['unit']}".rstrip()
                  for name, item in report[group].items()]
    lines.append(f"  ported subsonic_hz       at least {report['ported_subsonic_hz_at_least']}")
    lines.append('Warnings:')
    lines += [f'  {name:<34} {value:g}' for name, value in report['warn'].items()]
    lines.append(f"Ratios are capped at {report['ratio_cap_db']:g} dB. Exit: 0 pass, 1 warn, 2 fail or refused.")
    return '\n'.join(lines)


def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<32} {values['description']}" for name, values in PRESETS.items())])


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _eq(text):
    parts = text.split(':')
    try:
        if len(parts) == 3:
            return dict(zip(EQ_LIMITS, map(float, parts)))
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f'must be freq:q:gain_db, such as 45:4:-6, not {text!r}')


def _shelf(text):
    kind, _, rest = text.partition(':')
    try:
        return {'type': kind, **_eq(rest)}
    except argparse.ArgumentTypeError:
        raise argparse.ArgumentTypeError(f'must be low|high:freq:q:gain_db, such as low:40:0.7:-3, not {text!r}')


_OPTIONS = (   # flag, field, type, help
    ('--topology', 'topology', str, f"{', '.join(TOPOLOGIES)} (default gradient-cardioid)"),
    ('--spacing', 'spacing_m', float, 'metres between neighbouring subs'),
    ('--temperature', 'temperature_c', float, 'air temperature in C (default 20)'),
    ('--delay-temperature', 'delay_temperature_c', float, 'temperature the delays are set for'),
    ('--rear-trim', 'rear_trim_db', float, 'cut of the rear cardioid sub, 0 or negative dB'),
    ('--band-low', 'band_low_hz', float, 'lower edge of the passband (default 35)'),
    ('--band-high', 'band_high_hz', float, 'upper edge of the passband (default 90)'),
    ('--enclosure', 'enclosure', str, 'sealed (default) or ported'),
    ('--port-tuning', 'port_tuning_hz', float, 'port tuning of a ported sub in Hz'),
    ('--subsonic', 'subsonic_hz', float, 'subsonic high-pass in Hz'),
    ('--crossover', 'crossover_hz', float, 'crossover to the mains in Hz (default 80)'),
    ('--layout', 'layout', str, f"{', '.join(LAYOUTS)}"),
    ('--tweeter-hpf', 'tweeter_hpf_hz', float, 'tweeter high-pass in Hz, for bi-amp-cardioid'),
    ('--limiter', 'limiter_dbfs', float, 'limiter in dBFS (default -1)'),
    ('--sweep-ceiling', 'sweep_ceiling_dbfs', float, 'measurement sweep ceiling in dBFS (default -12)'),
    ('--identify-ceiling', 'identify_ceiling_dbfs', float, 'identify signal ceiling in dBFS (default -20)'),
    ('--play-cap', 'play_cap_min', float, 'play cap in minutes (default 240)'),
)
_COMMANDS = {
    'analyze': 'levels, rejection and headroom of one array', 'polar': 'levels in all directions',
    'spacing': 'spacing and delays for a frequency', 'compare': 'all topologies at one spacing',
    'dsp-config': 'CamillaDSP configuration', 'presets': 'list the presets', 'thresholds': 'list the limits',
}


_SET_BY_TABLE = {'spacing': ('spacing_m', 'layout', 'tweeter_hpf_hz'),
                 'compare': ('topology', 'layout', 'tweeter_hpf_hz')}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.subwoofer_array_cardioid_engine', allow_abbrev=False,
        description='Model cardioid and end-fire subwoofer arrays. Read-only.',
        epilog='Exit status: 0 pass, 1 warn, 2 fail or refused.')
    commands = parser.add_subparsers(dest='command', required=True, parser_class=_Parser)
    for command, text in _COMMANDS.items():
        sub = commands.add_parser(command, help=text, description=text, allow_abbrev=False)
        sub.add_argument('--json', action='store_true', help='print JSON')
        if command in ('presets', 'thresholds'):
            continue
        sub.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        for flag, field, kind, help_text in _OPTIONS:
            if field in _SET_BY_TABLE.get(command, ()):
                continue
            sub.add_argument(flag, dest=field, type=kind, help=help_text, metavar='N' if kind is float else 'NAME')
        sub.add_argument('--eq', dest='eq', action='append', type=_eq, metavar='FREQ:Q:GAIN_DB',
                         help='a cut on every sub; repeatable')
        sub.add_argument('--shelf', dest='shelves', action='append', type=_shelf, metavar='KIND:FREQ:Q:GAIN_DB',
                         help='a low or high shelf cut on every sub; repeatable')
        if command == 'polar':
            sub.add_argument('--frequency', dest='frequencies_hz', action='append', type=float, metavar='HZ',
                             help='repeatable (default 40, 60, 80)')
        if command == 'spacing':
            sub.add_argument('--frequency', dest='frequency_hz', type=float, default=DEFAULT_SPACING_HZ, metavar='HZ',
                             help='target frequency (default 60)')
    return parser


def main(argv=None):
    """Run one subcommand. 0 is pass, 1 warn, 2 fail or refused."""
    options = vars(_parser().parse_args(argv))
    command, as_json = options.pop('command'), options.pop('json')

    def show(report, text):
        _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else text(report))

    if command == 'presets':
        show(list_presets(), lambda _: _presets_text())
        return 0
    if command == 'thresholds':
        show(thresholds(), _thresholds_text)
        return 0
    run, text = {
        'analyze': (analyze_array, _analyze_text), 'polar': (polar_response, _polar_text),
        'spacing': (recommend_spacing, lambda report: _table_text('Spacing', report)),
        'compare': (compare_topologies, lambda report: _table_text('Compare', report)),
        'dsp-config': (build_dsp_config, lambda report: report['yaml']),
    }[command]
    try:
        report = run(**options)
    except ArrayError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    show(report, text)
    return {'pass': 0, 'warn': 1, 'fail': 2}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
