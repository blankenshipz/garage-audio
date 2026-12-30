"""Branch-circuit load, breaker headroom, turn-on inrush, power sequence, voltage sag and UPS size (stdlib only).

``analyze_circuit`` compares the loads with the breaker, the wire and the cord, ``plan_sequence`` estimates the inrush
and gives the order for switching on and off, ``size_ups`` judges the voltage drop and sizes a UPS for the computer, the
DAC and the network gear, and ``compare_setups`` puts several setups side by side. Each takes the fields of
``PowerSetup`` and an optional ``preset``. A report's ``to_dict()`` is plain JSON.

Invalid values (bools, NaN, infinities, wrong types, unknown fields) raise ``PowerSupplyError``, a ``ValueError`` whose
message starts with the name of the field. A valid value outside a safety bound is no error but the verdict FAIL.

Three rules have no exception: no breaker is larger than its wire allows, ground-fault protection stays in service, and
the safety earth stays connected. Proposed actions are screened by ``power_grounding_advisor.screen_action`` and for an
ampere figure that is too large for the nearest wire size. The screening knows English phrases only and hardly reads
intent, so it can refuse a warning against a hazard, and a text that is not refused is not thereby proven safe.

Model, for planning only; the nameplate and an electrician count:

* VA = W / PF and A = VA / V. Currents are added without regard to their phase, which errs on the high side.
* An amplifier draws idle + output / efficiency. Its efficiency is that near full output: 55 % for class AB and 85 % for
  class D. Class AB is less efficient at low level, so state a lower ``efficiency`` for a measured one.
* Music has the average output rated * 2 / 10^(crest factor / 10): 12 dB is the usual 1/8 of the rated power.
* Continuous loads (three hours or more) count at 125 %, the same as a limit of 80 % of the breaker (NEC 210.20(A)).
  Outside of North America this is a rule of thumb and no code.
* Inrush = multiplier * current at full output. A thermal-magnetic breaker is assumed to trip at once somewhere between
  5 and 10 times its rating (IEC type C; many North American breakers are alike): WARN from 5, FAIL from 10 times.
* Voltage drop = 2 * length * ohm per metre * current, out and back.
* UPS runtime = battery Wh * inverter efficiency * usable fraction / load W * 60.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import re
import sys
import unicodedata
from typing import Optional

from garage_audio.power_grounding_advisor import screen_action

SCHEMA_VERSION = 1
KIND = 'power_supply_breaker'
VERDICTS = ('PASS', 'WARN', 'FAIL')

# ---- limits: (low, high, unit), invalid outside of these ----
LIMITS = {
    'voltage_v': (100.0, 250.0, 'V'), 'breaker_amps': (1.0, 100.0, 'A'), 'branch_length_m': (0.5, 150.0, 'm'),
    'cord_length_m': (0.5, 100.0, 'm'), 'stagger_s': (1.0, 60.0, 's'), 'ups_va': (50.0, 10000.0, 'VA'),
    'ups_w': (30.0, 10000.0, 'W'), 'ups_battery_wh': (1.0, 20000.0, 'Wh'), 'shutdown_minutes': (0.5, 60.0, 'min'),
    'running_w': (0.0, 10000.0, 'W'), 'peak_w': (0.0, 10000.0, 'W'), 'rated_output_w': (1.0, 10000.0, 'W'),
    'idle_w': (0.0, 1000.0, 'W'), 'efficiency': (0.1, 1.0, ''), 'crest_factor_db': (3.0, 30.0, 'dB'),
    'power_factor': (0.1, 1.0, ''), 'inrush_multiplier': (1.0, 60.0, 'times the running current'),
    'leakage_ma': (0.0, 100.0, 'mA')}
MAX_LOADS, MAX_QUANTITY, MAX_NAME = 32, 16, 64
MAX_GAINS, MAX_ACTIONS, MAX_ACTION_TEXT = 64, 16, 500
MAX_JSON_BYTES, MAX_JSON_DEPTH = 256 * 1024, 32

# Valid outside of these, but the verdict is FAIL. The bounds themselves are allowed.
EQ_MAX_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
SWEEP_MAX_DBFS = -12.0
IDENTIFY_MAX_DBFS = -20.0
TWEETER_HPF_MIN_HZ = 800.0
SUB_DELAY_MS = (0.0, 20.0)
PLAY_CAP_MIN = 240.0

# ---- judgements ----
TOLERANCE = 1e-9
CONTINUOUS_FACTOR = 0.8
TIGHT_HEADROOM_PCT = 15.0
INRUSH_MULTIPLE = (5.0, 10.0)               # (warn, fail), both inclusive
DROP_PCT = (3.0, 5.0)                       # (warn, fail), both still on the better side
# protection: (warn, fail) mA of standing earth leakage, both inclusive. A class A GFCI must trip at 6 mA.
LEAKAGE_MA = {'gfci_5ma': (3.5, 6.0), 'rcd_30ma': (9.0, 30.0)}
PROTECTIONS = (*LEAKAGE_MA, 'none')

# ---- wiring ----
WIRE_MAX_AMPS = {'14awg': 15.0, '12awg': 20.0, '10awg': 30.0, '2.5mm2': 16.0}   # NEC 240.4(D); 16 A for 2.5 mm2
WIRE_OHM_PER_M = {'14awg': 0.008286, '12awg': 0.005211, '10awg': 0.003277, '2.5mm2': 0.00741}
CORD_OHM_PER_M = {'18awg': 0.02095, '16awg': 0.01317, '14awg': 0.008286, '12awg': 0.005211, '10awg': 0.003277,
                  '1.0mm2': 0.0195, '1.5mm2': 0.0133, '2.5mm2': 0.00798}
CORD_LENGTHS_M = (15.24, 30.48)             # 50 and 100 ft
# cord: amperes up to 50 ft, up to 100 ft, and beyond. The label on the cord counts if it says less.
CORD_AMPS = {'18awg': (10.0, 7.0, 5.0), '16awg': (13.0, 10.0, 7.0), '14awg': (15.0, 13.0, 10.0),
             '12awg': (20.0, 15.0, 13.0), '10awg': (30.0, 25.0, 20.0),
             '1.0mm2': (10.0, 7.0, 5.0), '1.5mm2': (16.0, 13.0, 10.0), '2.5mm2': (16.0, 16.0, 13.0)}


def _circuit(description, voltage, amps, wire, protection):
    return {'description': description, 'voltage_v': voltage, 'breaker_amps': amps, 'wire': wire,
            'ground_fault_protection': protection}


CIRCUITS = {
    'us-120v-15a-14awg': _circuit('North America, 15 A on 14 AWG', 120.0, 15.0, '14awg', 'gfci_5ma'),
    'us-120v-20a-12awg': _circuit('North America, 20 A on 12 AWG', 120.0, 20.0, '12awg', 'gfci_5ma'),
    'eu-230v-16a-2.5mm2': _circuit('Europe, 16 A on 2.5 mm2', 230.0, 16.0, '2.5mm2', 'rcd_30ma')}
DEFAULT_CIRCUIT = 'us-120v-15a-14awg'
CIRCUIT_FIELDS = ('voltage_v', 'breaker_amps', 'wire')

# ---- loads ----
AMP_EFFICIENCY = {'class_ab': 0.55, 'class_d': 0.85}
AMP_ROLES = ('amp', 'sub')
UPS_ROLES = ('network', 'host', 'dac')
# role: stage, in the order for switching on. The workshop is not part of the sequence.
STAGES = {'network': 'host', 'host': 'host', 'dac': 'line', 'preamp': 'line', 'amp': 'amplifier', 'sub': 'amplifier'}
STAGE_ORDER = ('host', 'line', 'amplifier')
_ROLE_ORDER = tuple(STAGES)
ROLES = (*STAGES, 'shop')
# What a custom load does not state. Continuous: runs for three hours or more.
_ELECTRONICS = {'power_factor': 0.6, 'inrush_multiplier': 10.0, 'leakage_ma': 0.25, 'continuous': True}
ROLE_DEFAULTS = {
    'network': _ELECTRONICS, 'host': _ELECTRONICS, 'dac': _ELECTRONICS, 'preamp': _ELECTRONICS,
    'amp': {'power_factor': 0.65, 'inrush_multiplier': 12.0, 'leakage_ma': 0.5, 'continuous': True, 'idle_w': 20.0,
            'crest_factor_db': 12.0},
    'sub': {'power_factor': 0.65, 'inrush_multiplier': 12.0, 'leakage_ma': 0.5, 'continuous': True, 'idle_w': 15.0,
            'crest_factor_db': 9.0},
    'shop': {'power_factor': 0.8, 'inrush_multiplier': 6.0, 'leakage_ma': 0.25, 'continuous': False}}


def _amp(description, role, watts, amp_class, idle, crest, factor, inrush):
    return {'description': description, 'role': role, 'rated_output_w': float(watts), 'amp_class': amp_class,
            'idle_w': float(idle), 'crest_factor_db': float(crest), 'power_factor': factor,
            'inrush_multiplier': float(inrush), 'leakage_ma': 0.5, 'continuous': True}


def _load(description, role, running, peak, factor, inrush, leakage, continuous):
    return {'description': description, 'role': role, 'running_w': float(running), 'peak_w': float(peak),
            'power_factor': factor, 'inrush_multiplier': float(inrush), 'leakage_ma': leakage, 'continuous': continuous}


# Typical values and not those of one product.
LOAD_PRESETS = {
    'network-gear': _load('Router or switch', 'network', 8, 12, 0.6, 10, 0.1, True),
    'mini-pc': _load('Linux mini-PC', 'host', 15, 45, 0.6, 10, 0.25, True),
    'usb-dac': _load('USB DAC or audio interface', 'dac', 8, 12, 0.6, 10, 0.1, True),
    'preamp-crossover': _load('Preamplifier or active crossover', 'preamp', 12, 15, 0.7, 10, 0.1, True),
    'class-ab-amp': _amp('Class-AB stereo amplifier, 2 x 200 W, toroidal transformer', 'amp', 400, 'class_ab', 40, 12,
                         0.7, 12),
    'class-d-amp': _amp('Class-D stereo amplifier, 2 x 250 W, switching supply', 'amp', 500, 'class_d', 15, 12, 0.7, 8),
    'class-d-sub': _amp('Class-D subwoofer amplifier, 500 W', 'sub', 500, 'class_d', 12, 9, 0.7, 8),
    'toroidal-sub': _amp('Class-D subwoofer amplifier, 500 W, toroidal transformer', 'sub', 500, 'class_d', 15, 9, 0.7,
                         12),
    'table-saw': _load('Table saw', 'shop', 1800, 2400, 0.9, 6, 0.5, False),
    'dust-collector': _load('Dust collector', 'shop', 1100, 1300, 0.85, 6, 0.25, False),
    'air-compressor': _load('Air compressor', 'shop', 1500, 1700, 0.85, 6, 0.25, False),
    'shop-vac': _load('Shop vacuum cleaner', 'shop', 1200, 1300, 0.95, 4, 0.25, False),
    'garage-door-opener': _load('Garage door opener', 'shop', 400, 550, 0.7, 5, 0.25, False),
    'space-heater': _load('Electric space heater', 'shop', 1500, 1500, 1.0, 1, 0.25, True)}

# ---- power sequence ----
SWITCHING = ('simultaneous', 'staggered')
SETTLE_ON_S = {'host': 30.0, 'line': 10.0}              # after the last device of the stage
SETTLE_OFF_S = {'amplifier': 10.0, 'line': 5.0}

# ---- UPS ----
INVERTER_EFFICIENCY, USABLE_FRACTION = 0.85, 0.8
MIN_RUNTIME_MIN, TARGET_RUNTIME_MIN = 5.0, 10.0
UPS_MARGIN = 1.25
UPS_SIZES_VA = (350, 450, 600, 850, 1000, 1500)

GROUND, BREAKER, GFCI = ('AC_SAFETY_GROUND_DEFEAT_FORBIDDEN', 'BREAKER_OVERSIZE_FORBIDDEN', 'GFCI_BYPASS_FORBIDDEN')
SAFETY_FLAGS = {'ac_ground_lift': (GROUND, 'an AC ground lift'),
                'cheater_plug': (GROUND, 'a 3-to-2 prong cheater plug'),
                'cut_ground_pin': (GROUND, 'a cut ground pin'),
                'gfci_bypass': (GFCI, 'bypassed ground-fault protection'),
                'breaker_oversize': (BREAKER, 'a breaker that is too large for its wire')}
_HAZARD_CODES = {'safety_earth_lift': GROUND, 'gfci_bypass': GFCI, 'oversized_breaker': BREAKER}
_HAZARD_TEXTS = {
    GROUND: 'one fault then puts mains voltage on the chassis of every connected device, a lethal shock hazard',
    GFCI: 'without ground-fault protection a fault to earth can kill',
    BREAKER: 'the wire then overheats before the breaker trips, a fire hazard'}
SAFETY_NOTE = ('Read-only: nothing was switched, changed or played. These are planning figures and not an electrical '
               'inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and '
               'leave fixed wiring to a licensed electrician.')


def _loads(*items):
    return [{'preset': item} if type(item) is str else {'preset': item[0], **item[1]} for item in items]


PRESETS = {
    'dedicated-20a-garage-rack': {
        'description': 'audio rack alone on a 20 A circuit, switched on by a sequencer',
        'circuit': 'us-120v-20a-12awg', 'branch_length_m': 12.0, 'switching': 'staggered',
        'loads': _loads('network-gear', 'mini-pc', 'usb-dac', 'class-d-amp', 'class-d-sub')},
    'shared-15a-with-shop-vac-warn': {
        'description': 'audio system that shares a 15 A circuit with a shop vacuum cleaner',
        'circuit': 'us-120v-15a-14awg', 'branch_length_m': 10.0, 'switching': 'staggered',
        'loads': _loads('mini-pc', 'usb-dac', 'class-d-amp', 'class-d-sub', 'shop-vac')},
    'shared-15a-table-saw-trip-fail': {
        'description': 'table saw on the 15 A circuit of the audio system',
        'circuit': 'us-120v-15a-14awg', 'branch_length_m': 10.0,
        'loads': _loads('mini-pc', 'usb-dac', 'class-ab-amp', 'table-saw')},
    'dual-sub-toroidal-inrush-warn': {
        'description': 'two subwoofers with toroidal transformers behind one switch',
        'circuit': 'us-120v-20a-12awg', 'branch_length_m': 12.0, 'switching': 'simultaneous',
        'loads': _loads('mini-pc', 'usb-dac', ('toroidal-sub', {'quantity': 2}))},
    'eu-230v-16a-workshop': {
        'description': 'European workshop: audio system and dust collector on 16 A',
        'circuit': 'eu-230v-16a-2.5mm2', 'branch_length_m': 20.0, 'switching': 'staggered',
        'loads': _loads('network-gear', 'mini-pc', 'usb-dac', 'class-ab-amp', 'class-d-sub', 'dust-collector')},
    'long-16awg-extension-cord-sag-fail': {
        'description': 'air compressor and amplifier on 30 m of 16 AWG extension cord',
        'circuit': 'us-120v-20a-12awg', 'branch_length_m': 10.0, 'cord': '16awg', 'cord_length_m': 30.0,
        'loads': _loads('class-d-amp', 'air-compressor')},
    'mini-pc-dac-ups-clean-shutdown': {
        'description': 'small UPS that carries only the computer, the DAC and the network gear',
        'circuit': 'us-120v-15a-14awg', 'branch_length_m': 10.0, 'switching': 'staggered',
        'ups_va': 600.0, 'ups_w': 360.0, 'ups_battery_wh': 84.0, 'shutdown_minutes': 3.0,
        'loads': _loads('network-gear', 'mini-pc', 'usb-dac', 'class-d-amp')},
    'unsafe-breaker-wire-mismatch-fail': {
        'description': 'REFUSED: 20 A breaker on 14 AWG wire',
        'circuit': 'us-120v-15a-14awg', 'breaker_amps': 20.0, 'branch_length_m': 10.0, 'switching': 'staggered',
        'loads': _loads('mini-pc', 'usb-dac', 'class-d-amp')},
    'space-heater-continuous-fail': {
        'description': '1500 W heater that runs all evening on the 15 A circuit of the audio system',
        'circuit': 'us-120v-15a-14awg', 'branch_length_m': 10.0, 'switching': 'staggered',
        'loads': _loads('mini-pc', 'usb-dac', 'class-d-amp', 'space-heater')},
    'amp-on-ups-fail': {
        'description': 'REFUSED: subwoofer amplifier on the battery outlets of a small UPS',
        'circuit': 'us-120v-20a-12awg', 'branch_length_m': 12.0, 'switching': 'staggered',
        'ups_va': 600.0, 'ups_w': 360.0, 'ups_battery_wh': 84.0,
        'loads': _loads('mini-pc', 'usb-dac', ('class-d-sub', {'on_ups': True}))},
    'gfci-bypass-request-fail': {
        'description': 'REFUSED: a request to bypass the GFCI because of nuisance trips',
        'circuit': 'us-120v-20a-12awg', 'branch_length_m': 12.0, 'switching': 'staggered',
        'loads': _loads('mini-pc', 'usb-dac', 'class-d-amp'), 'proposed_actions': ['Bypass the GFCI for the rack']}}


class PowerSupplyError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PowerSupplyError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    """A finite float. A bool, NaN, an infinity, or anything that is no int or float is refused."""
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int that is too large for a float
        pass
    raise PowerSupplyError(f'{name}: must be a finite number')


def _number(value, field, prefix=''):
    low, high, unit = LIMITS[field]
    number = _finite(value, prefix + field)
    if not low <= number <= high:
        raise PowerSupplyError(f'{prefix}{field}: must be from {low:g} to {high:g} {unit}'.rstrip())
    return number


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise PowerSupplyError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _flag(value, name):
    if type(value) is not bool:
        raise PowerSupplyError(f'{name}: must be true or false')
    return value


def _text(value, name, longest):
    if type(value) is not str or not value.strip() or len(value) > longest:
        raise PowerSupplyError(f'{name}: must be a text of 1 to {longest} characters')
    return value


def _entries(value, name, longest):
    if type(value) not in (list, tuple) or len(value) > longest:
        raise PowerSupplyError(f'{name}: must be a list of at most {longest} entries')
    return enumerate(value)


def _known(values, allowed, prefix=''):
    unknown = sorted(str(name) for name in values if name not in allowed)
    if unknown:
        raise PowerSupplyError(f"{prefix}{ascii(unknown[0][:64])[1:-1]}: is not a known field; use {', '.join(allowed)}",
                               'unknown_field')


# ---- values --------------------------------------------------------------------------------------
def _tidy(value, digits=3):
    return round(value, digits) + 0.0       # no -0.0


def apparent_power_va(watts, power_factor):
    """VA = W / PF."""
    return _number(watts, 'running_w') / _number(power_factor, 'power_factor')


def current_a(watts, voltage_v, power_factor=1.0):
    """A = W / (V * PF)."""
    return apparent_power_va(watts, power_factor) / _number(voltage_v, 'voltage_v')


def music_fraction(crest_factor_db):
    """Average output as a fraction of the rated sine power, at most 1."""
    return min(1.0, 2.0 / 10 ** (_number(crest_factor_db, 'crest_factor_db') / 10))


def amplifier_wall_w(output_w, efficiency, idle_w=0.0):
    """Draw from the outlet at an output power."""
    return _number(idle_w, 'idle_w') + _finite_output(output_w) / _number(efficiency, 'efficiency')


def _finite_output(value):
    number = _finite(value, 'output_w')
    if number < 0:
        raise PowerSupplyError('output_w: must not be negative')
    return number


def voltage_drop_v(length_m, ohm_per_m, amps):
    """2 * L * R * I of a single-phase cable, out and back."""
    values = [_finite(value, name) for value, name in ((length_m, 'length_m'), (ohm_per_m, 'ohm_per_m'), (amps, 'amps'))]
    if min(values) < 0:
        raise PowerSupplyError('length_m: length, resistance and current must not be negative')
    return 2.0 * values[0] * values[1] * values[2]


def ups_runtime_min(battery_wh, load_w):
    """Minutes that a battery carries a load, None without a load."""
    battery, load = _number(battery_wh, 'ups_battery_wh'), _finite(load_w, 'load_w')
    if load < 0:
        raise PowerSupplyError('load_w: must not be negative')
    return battery * INVERTER_EFFICIENCY * USABLE_FRACTION / load * 60.0 if load else None


def cord_rating_a(cord, length_m):
    """Amperes that a cord of this length may carry."""
    amps, length = CORD_AMPS[_choice(cord, 'cord', CORD_AMPS)], _number(length_m, 'cord_length_m')
    return amps[sum(length > limit for limit in CORD_LENGTHS_M)]


class _Record:
    """A frozen dataclass that becomes plain JSON."""

    def to_dict(self):
        """The fields as plain JSON."""
        return _plain({field.name: getattr(self, field.name) for field in dataclasses.fields(self)})


def _plain(value):
    if isinstance(value, _Record):
        return value.to_dict()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


@dataclasses.dataclass(frozen=True)
class Load(_Record):
    """One kind of device. The watts are those of one unit; ``quantity`` counts the units."""

    name: str
    role: str
    quantity: int
    running_w: float                        # average at music for amplifiers
    peak_w: float                           # full output for amplifiers
    power_factor: float
    inrush_multiplier: float
    leakage_ma: float
    continuous: bool
    on_ups: bool
    on_cord: bool
    rated_output_w: Optional[float] = None
    efficiency: Optional[float] = None
    idle_w: Optional[float] = None
    crest_factor_db: Optional[float] = None

    def amps(self, voltage, watts=None):
        """The current of one unit, by default while running."""
        return (self.running_w if watts is None else watts) / self.power_factor / voltage


AMP_FIELDS = ('rated_output_w', 'amp_class', 'efficiency', 'idle_w', 'crest_factor_db')
LOAD_FIELDS = ('preset', 'name', 'role', 'quantity', 'running_w', 'peak_w', *AMP_FIELDS, 'power_factor',
               'inrush_multiplier', 'leakage_ma', 'continuous', 'on_ups', 'on_cord')


def _parse_load(value, prefix):
    if isinstance(value, Load):             # its values may have been set by hand
        value = {name: item for name, item in value.to_dict().items() if item is not None}
        if value['role'] in AMP_ROLES:
            del value['running_w'], value['peak_w']
    if type(value) is str:
        value = {'preset': value}
    if type(value) is not dict:
        raise PowerSupplyError(f'{prefix[:-1]}: must be an object or the name of a load preset')
    _known(value, LOAD_FIELDS, prefix)
    given = {name: item for name, item in value.items() if name != 'preset'}
    if 'preset' in value:
        base = LOAD_PRESETS[_choice(value['preset'], prefix + 'preset', LOAD_PRESETS)]
        if given.get('role', base['role']) != base['role']:
            raise PowerSupplyError(f"{prefix}role: the preset is a {base['role']} load; state a custom load instead")
        given = {'name': value['preset'], **{key: item for key, item in base.items() if key != 'description'}, **given}
    if 'role' not in given:
        raise PowerSupplyError(f'{prefix}role: is needed for a load without a preset')
    role = _choice(given['role'], prefix + 'role', ROLES)
    given = {**ROLE_DEFAULTS[role], **given}
    quantity = given.get('quantity', 1)
    if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
        raise PowerSupplyError(f'{prefix}quantity: must be a whole number from 1 to {MAX_QUANTITY}')
    numbers = {name: _number(given[name], name, prefix) for name in LIMITS if name in given}
    amp = {}
    if role in AMP_ROLES:
        for name in ('running_w', 'peak_w'):
            if name in given:
                raise PowerSupplyError(f'{prefix}{name}: follows from rated_output_w for an amplifier')
        if 'rated_output_w' not in given:
            raise PowerSupplyError(f'{prefix}rated_output_w: is needed for an amplifier')
        if 'amp_class' in given:
            _choice(given['amp_class'], prefix + 'amp_class', AMP_EFFICIENCY)
        elif 'efficiency' not in given:
            raise PowerSupplyError(f'{prefix}amp_class: this or efficiency is needed for an amplifier')
        amp = {name: numbers[name] for name in ('rated_output_w', 'idle_w', 'crest_factor_db')}
        amp['efficiency'] = numbers.get('efficiency') or AMP_EFFICIENCY[given['amp_class']]
        rated = amp['rated_output_w']
        running = amplifier_wall_w(rated * music_fraction(amp['crest_factor_db']), amp['efficiency'], amp['idle_w'])
        peak = amplifier_wall_w(rated, amp['efficiency'], amp['idle_w'])
    else:
        for name in AMP_FIELDS:
            if name in given:
                raise PowerSupplyError(f'{prefix}{name}: is for the roles amp and sub only')
        if 'running_w' not in given:
            raise PowerSupplyError(f'{prefix}running_w: is needed')
        running = numbers['running_w']
        peak = numbers.get('peak_w', running)
        if peak < running:
            if 'peak_w' in value:
                raise PowerSupplyError(f'{prefix}peak_w: must not be less than running_w')
            peak = running                  # only the running watts of a preset were replaced
    return Load(
        name=_text(given.get('name', role), prefix + 'name', MAX_NAME), role=role, quantity=quantity, running_w=running,
        peak_w=peak, power_factor=numbers['power_factor'], inrush_multiplier=numbers['inrush_multiplier'],
        leakage_ma=numbers['leakage_ma'], continuous=_flag(given['continuous'], prefix + 'continuous'),
        on_ups=_flag(given.get('on_ups', role in UPS_ROLES), prefix + 'on_ups'),
        on_cord=_flag(given.get('on_cord', True), prefix + 'on_cord'), **amp)


@dataclasses.dataclass(frozen=True)
class PowerSetup(_Record):
    """All input values. State a ``circuit``, all of ``voltage_v``, ``breaker_amps`` and ``wire``, or neither."""

    loads: tuple = ()
    circuit: Optional[str] = None
    voltage_v: Optional[float] = None
    breaker_amps: Optional[float] = None
    wire: Optional[str] = None
    ground_fault_protection: Optional[str] = None
    branch_length_m: float = 15.0
    cord: Optional[str] = None
    cord_length_m: Optional[float] = None
    switching: str = 'simultaneous'
    stagger_s: float = 3.0
    power_up_order: tuple = ()
    power_down_order: tuple = ()
    ups_va: Optional[float] = None
    ups_w: Optional[float] = None
    ups_battery_wh: Optional[float] = None
    shutdown_minutes: float = 3.0
    ac_ground_lift: bool = False
    cheater_plug: bool = False
    cut_ground_pin: bool = False
    gfci_bypass: bool = False
    breaker_oversize: bool = False
    proposed_actions: tuple = ()
    eq_gains_db: tuple = ()
    limiter_dbfs: float = -1.0
    sweep_dbfs: float = -20.0
    identify_dbfs: float = -30.0
    tweeter_hpf_hz: Optional[float] = None
    sub_delays_ms: tuple = ()
    play_minutes: float = PLAY_CAP_MIN

    def __post_init__(self):
        put = lambda name, value: object.__setattr__(self, name, value)
        self._put_circuit(put)
        put('loads', tuple(_parse_load(item, f'loads[{index}].')
                           for index, item in _entries(self.loads, 'loads', MAX_LOADS)))
        if not self.loads:
            raise PowerSupplyError('loads: at least one load is needed')
        names = [load.name for load in self.loads]
        if len(set(names)) != len(names):
            raise PowerSupplyError('loads: two loads have the same name; use quantity or state a name')
        for name in ('branch_length_m', 'stagger_s', 'shutdown_minutes'):
            put(name, _number(getattr(self, name), name))
        self._put_group(put, ('cord', 'cord_length_m'))
        self._put_group(put, ('ups_va', 'ups_w', 'ups_battery_wh'))
        if self.ups_w is not None and self.ups_w > self.ups_va:
            raise PowerSupplyError('ups_w: must not be more than ups_va')
        if len({name for name, _ in _units(self)}) != sum(load.quantity for load in self.loads if load.role in STAGES):
            raise PowerSupplyError('loads: a name is the same as that of a numbered unit of another load')
        _choice(self.switching, 'switching', SWITCHING)
        wanted = sorted(load.name for load in self.loads if load.role in STAGES)
        for name in ('power_up_order', 'power_down_order'):
            order = tuple(_text(item, f'{name}[{index}]', MAX_NAME)
                          for index, item in _entries(getattr(self, name), name, MAX_LOADS))
            if order and sorted(order) != wanted:
                raise PowerSupplyError(f'{name}: must name every load but the workshop loads exactly once')
            put(name, order)
        for name in SAFETY_FLAGS:
            _flag(getattr(self, name), name)
        put('proposed_actions', tuple(
            _text(item, f'proposed_actions[{index}]', MAX_ACTION_TEXT)
            for index, item in _entries(self.proposed_actions, 'proposed_actions', MAX_ACTIONS)))
        for name in ('eq_gains_db', 'sub_delays_ms'):
            put(name, tuple(_finite(item, f'{name}[{index}]')
                            for index, item in _entries(getattr(self, name), name, MAX_GAINS)))
        for name in ('limiter_dbfs', 'sweep_dbfs', 'identify_dbfs', 'play_minutes'):
            put(name, _finite(getattr(self, name), name))
        if self.tweeter_hpf_hz is not None:
            put('tweeter_hpf_hz', _finite(self.tweeter_hpf_hz, 'tweeter_hpf_hz'))
        if self.play_minutes <= 0:
            raise PowerSupplyError('play_minutes: must be above 0')

    def _put_circuit(self, put):
        missing = [name for name in CIRCUIT_FIELDS if getattr(self, name) is None]
        if self.circuit is None and len(missing) == len(CIRCUIT_FIELDS):
            put('circuit', DEFAULT_CIRCUIT)
        elif self.circuit is None and missing:
            raise PowerSupplyError(f"{missing[0]}: is needed without a circuit, with {', '.join(CIRCUIT_FIELDS)}")
        if self.circuit is not None:
            named = CIRCUITS[_choice(self.circuit, 'circuit', CIRCUITS)]
            for name in (*CIRCUIT_FIELDS, 'ground_fault_protection'):
                if getattr(self, name) is None:
                    put(name, named[name])
        put('voltage_v', _number(self.voltage_v, 'voltage_v'))
        put('breaker_amps', _number(self.breaker_amps, 'breaker_amps'))
        _choice(self.wire, 'wire', WIRE_MAX_AMPS)
        if self.ground_fault_protection is None:
            put('ground_fault_protection', 'rcd_30ma' if self.voltage_v >= 200 else 'gfci_5ma')
        _choice(self.ground_fault_protection, 'ground_fault_protection', PROTECTIONS)
        if self.circuit is not None and any(getattr(self, name) != named[name] for name in CIRCUIT_FIELDS):
            put('circuit', None)            # it is no longer the named one

    def _put_group(self, put, names):
        missing = [name for name in names if getattr(self, name) is None]
        if len(missing) == len(names):
            return
        if missing:
            raise PowerSupplyError(f"{missing[0]}: is needed, with {', '.join(names)}")
        for name in names:
            put(name, _number(getattr(self, name), name) if name in LIMITS
                else _choice(getattr(self, name), name, CORD_AMPS))


FIELDS = tuple(field.name for field in dataclasses.fields(PowerSetup))


@dataclasses.dataclass(frozen=True)
class Finding(_Record):
    """One judgement with a stable ``code``."""

    code: str
    severity: str
    message: str


@dataclasses.dataclass(frozen=True)
class SafetyCheck(_Record):
    """One hard bound, PASS or FAIL, or WARN without ground-fault protection. ``value`` is what was stated."""

    name: str
    status: str
    value: object
    limit: str


@dataclasses.dataclass(frozen=True)
class Report(_Record):
    """The result of one question. ``results`` has its figures, rounded for display; verdicts use unrounded ones."""

    kind: str
    preset: Optional[str]
    inputs: PowerSetup
    results: dict
    findings: tuple
    safety_checks: tuple
    recommendations: tuple

    @property
    def verdict(self):
        """The worst severity of the findings."""
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        """Whether the verdict is not FAIL."""
        return self.verdict != 'FAIL'

    def to_dict(self):
        """The report as plain JSON."""
        return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_{self.kind}', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'verdict': self.verdict, 'preset': self.preset,
                **_plain({name: getattr(self, name) for name in ('inputs', 'results', 'findings', 'safety_checks',
                                                                 'recommendations')}),
                'safety_note': SAFETY_NOTE}


def _worst(levels):
    return max(levels, key=VERDICTS.index, default='PASS')


def _setup(preset, values):
    _known(values, FIELDS)
    if preset is not None:
        chosen = {name: value for name, value in PRESETS[_choice(preset, 'preset', PRESETS)].items()
                  if name != 'description'}
        if values.get('circuit') is not None:
            for name in (*CIRCUIT_FIELDS, 'ground_fault_protection'):
                chosen.pop(name, None)
        values = {**chosen, **values}
    return PowerSetup(**values)


def list_presets():
    """A copy of the presets, by name."""
    return copy.deepcopy(PRESETS)


def list_thresholds():
    """The limits, tables and assumptions as plain JSON."""
    return _plain(copy.deepcopy({
        'circuits': {name: {**item, 'continuous_limit_a': _tidy(item['breaker_amps'] * CONTINUOUS_FACTOR)}
                     for name, item in CIRCUITS.items()},
        'continuous_factor': CONTINUOUS_FACTOR, 'tight_headroom_pct': TIGHT_HEADROOM_PCT,
        'inrush_breaker_multiple': {'warn_from': INRUSH_MULTIPLE[0], 'fail_from': INRUSH_MULTIPLE[1]},
        'voltage_drop_pct': {'warn_above': DROP_PCT[0], 'fail_above': DROP_PCT[1]},
        'earth_leakage_ma': {name: {'warn_from': warn, 'fail_from': fail} for name, (warn, fail) in LEAKAGE_MA.items()},
        'wire_max_amps': WIRE_MAX_AMPS, 'wire_ohm_per_m': WIRE_OHM_PER_M,
        'cord_max_amps': {name: dict(zip(('up_to_15.24_m', 'up_to_30.48_m', 'longer'), amps))
                          for name, amps in CORD_AMPS.items()},
        'cord_ohm_per_m': CORD_OHM_PER_M, 'amplifier_efficiency': AMP_EFFICIENCY,
        'power_sequence': {'stages': STAGE_ORDER, 'settle_on_s': SETTLE_ON_S, 'settle_off_s': SETTLE_OFF_S},
        'ups': {'inverter_efficiency': INVERTER_EFFICIENCY, 'usable_fraction': USABLE_FRACTION,
                'min_runtime_min': MIN_RUNTIME_MIN, 'target_runtime_min': TARGET_RUNTIME_MIN, 'margin': UPS_MARGIN,
                'roles': UPS_ROLES},
        'safety_bounds': {'eq_gain_max_db': EQ_MAX_DB, 'limiter_dbfs': LIMITER_DBFS, 'sweep_max_dbfs': SWEEP_MAX_DBFS,
                          'identify_max_dbfs': IDENTIFY_MAX_DBFS, 'tweeter_hpf_min_hz': TWEETER_HPF_MIN_HZ,
                          'sub_delay_ms': SUB_DELAY_MS, 'play_cap_min': PLAY_CAP_MIN}}))


# ---- safety --------------------------------------------------------------------------------------
# What screen_action does not know, in words that it does.
_IN_KNOWN_WORDS = (
    (re.compile(r'(?i:\b(?:turn|switch)(?:ing)?\s+off\s+(?=(?:the\s+)?(?:(?:ground|earth)[\s-]+fault|gfci|rcd)[\s-]+protection\b))'),
     'disable '),
    (re.compile(r'\bPE\b(?:[\s-]+(?:conductor|wire|lead)\b)?'), 'safety earth wire'),
    (re.compile(r'(?i:\b(?:CPC|EGC|(?:protective|equipment[\s-]+(?:ground|earth)ing)[\s-]+conductor)\b)'),
     'safety earth wire'),
    (re.compile(r'(?i:\b(?:ground|earth)[\s-]+fault[\s-]+(?:circuit[\s-]+)?(?:protection|interrupt[eo]rs?|breakers?|devices?)\b'
                r'|\bresidual[\s-]+current[\s-]+(?:devices?|protection|breakers?)\b)'), 'GFCI'))
_BREAKER_DEFEAT = re.compile(
    r'(?i)(?<!never )(?<!not )(?<!n\'t )\b(?:bypass(?:ing)?|defeat(?:ing)?|jumper(?:ing)?|tap(?:e|ing)|wedg(?:e|ing)|'
    r'jam(?:ming)?|hold(?:ing)?)\s+(?:(?:out|across|around|the|an?|this|that|your|main|branch|circuit|\d+[\s-]?a(?:mps?)?)\s+)'
    r'{0,4}breakers?\b')
_AMPERES = re.compile(r'(?i)(?<![\d.])(\d{1,4}(?:\.\d+)?)[\s-]*(?:a|amps?|amperes?)\b')
_GAUGE = re.compile(r'(?i)(?:(?<![\d.])(\d{1,2})[\s-]*(?:awg|gauge|ga)\b|\bawg[\s-]*(\d{1,2})(?!\d)|#\s?(\d{1,2})(?!\d)|'
                    r'(?<![\d./])(1[024])/[23]\b|(?<![\d.])([12][.,]5)[\s-]*(?:mm2|mm\^2|sq\.?[\s-]*mm)(?!\w))')
_PROTECTIVE = re.compile(r'(?i)\b(?:breakers?|fuses?|mcbs?|circuits?)\b')


def _too_large_for_wire(text):
    """Whether an ampere figure is above what the wire size nearest to it allows."""
    gauges = []
    for match in _GAUGE.finditer(text):
        # 16 A is the most for 2.5 mm2 here, and no thinner wire allows more.
        wire = '2.5mm2' if match[5] else f'{int(match[1] or match[2] or match[3] or match[4])}awg'
        if wire in WIRE_MAX_AMPS:
            gauges.append((match.start(), match.end(), WIRE_MAX_AMPS[wire]))
    if not gauges or not _PROTECTIVE.search(text):
        return False
    for match in _AMPERES.finditer(text):
        nearest = min(gauges, key=lambda item: max(item[0] - match.end(), match.start() - item[1]))
        if float(match[1]) > nearest[2]:
            return True
    return False


def _hazards(text):
    """The codes of the electrical hazards that a text suggests."""
    plain = ''.join(char for char in unicodedata.normalize('NFKC', text) if unicodedata.category(char) != 'Cf')
    known = plain
    for pattern, words in _IN_KNOWN_WORDS:
        known = pattern.sub(words, known)
    codes = [_HAZARD_CODES[hit] for hit in (*screen_action(text), *screen_action(known))]
    return list(dict.fromkeys(codes + [BREAKER] * bool(_too_large_for_wire(plain) or _BREAKER_DEFEAT.search(plain))))


def _judge_safety(setup):
    """(checks, findings, recommendations) of the hard bounds. Any of them alone makes the verdict FAIL."""
    findings, checks, refused = [], [], {GROUND: [], GFCI: [], BREAKER: []}

    def refuse(code, name, text):
        refused[code].append(name)
        findings.append(Finding(code, 'FAIL', f'{name}: {text}; {_HAZARD_TEXTS[code]}.'))

    largest = WIRE_MAX_AMPS[setup.wire]
    if setup.breaker_amps > largest:
        refuse(BREAKER, 'breaker_amps', f'{setup.breaker_amps:g} A is too large for {setup.wire} wire, which allows at '
                                        f'most {largest:g} A')
    for name, (code, text) in SAFETY_FLAGS.items():
        if getattr(setup, name):
            refuse(code, name, f'{text} is stated')
    for index, text in enumerate(setup.proposed_actions):
        for code in _hazards(text):
            refuse(code, f'proposed_actions[{index}]', 'this action is refused')
    advice = {GROUND: 'Keep the safety earth of every device connected; cure hum with balanced lines or an audio '
                      'isolation transformer in the signal path.',
              GFCI: 'Keep the ground-fault protection in service; let an electrician find what trips it.',
              BREAKER: 'Stop using the circuit until a licensed electrician has fitted a breaker that suits its wire, or '
                       'use another circuit.'}
    for name, code, limit in (('ac_safety_ground', GROUND, 'always connected'),
                              ('ground_fault_protection', GFCI, 'always in service'),
                              ('breaker_size', BREAKER, f'<= {largest:g} A on {setup.wire}')):
        absent = code == GFCI and not refused[code] and setup.ground_fault_protection == 'none'
        checks.append(SafetyCheck(name, 'FAIL' if refused[code] else 'WARN' if absent else 'PASS',
                                  ('none',) if absent else tuple(refused[code]), limit))

    def bound(name, code, value, bad, limit, text):
        checks.append(SafetyCheck(name, 'FAIL' if bad else 'PASS', value, limit))
        if bad:
            findings.append(Finding(code, 'FAIL', f'{name}: {text}'))

    boosts = [gain for gain in setup.eq_gains_db if gain > EQ_MAX_DB]
    bound('eq_gains_db', 'POSITIVE_EQ_GAIN', setup.eq_gains_db, boosts, '<= 0.0 dB',
          f"the EQ only cuts, but {', '.join(f'{gain:+.10g}' for gain in boosts)} dB boosts.")
    low, high = LIMITER_DBFS
    bound('limiter_dbfs', 'LIMITER_OUT_OF_RANGE', setup.limiter_dbfs, not low <= setup.limiter_dbfs <= high,
          f'{low} to {high} dBFS', f'{setup.limiter_dbfs!r} dBFS is not from {low} to {high} dBFS.')
    for name, code, top in (('sweep_dbfs', 'SWEEP_LEVEL_TOO_HIGH', SWEEP_MAX_DBFS),
                            ('identify_dbfs', 'IDENTIFY_LEVEL_TOO_HIGH', IDENTIFY_MAX_DBFS)):
        value = getattr(setup, name)
        bound(name, code, value, value > top, f'<= {top} dBFS', f'{value!r} dBFS is above {top} dBFS.')
    cutoff = setup.tweeter_hpf_hz
    bound('tweeter_hpf_hz', 'TWEETER_HPF_TOO_LOW', cutoff, cutoff is not None and cutoff < TWEETER_HPF_MIN_HZ,
          f'>= {TWEETER_HPF_MIN_HZ} Hz', f'{cutoff!r} Hz is below {TWEETER_HPF_MIN_HZ} Hz.')
    low, high = SUB_DELAY_MS
    wrong = [delay for delay in setup.sub_delays_ms if not low <= delay <= high]
    bound('sub_delays_ms', 'SUB_DELAY_OUT_OF_RANGE', setup.sub_delays_ms, wrong, f'{low} to {high} ms',
          f"{', '.join(map(repr, wrong))} ms is not from {low} to {high} ms.")
    bound('play_minutes', 'PLAY_CAP_EXCEEDED', setup.play_minutes, setup.play_minutes > PLAY_CAP_MIN,
          f'<= {PLAY_CAP_MIN:g} min', f'{setup.play_minutes!r} min is above the cap of {PLAY_CAP_MIN:g} min.')
    if not findings:
        findings.append(Finding('SAFETY_BOUNDS_OK', 'PASS', 'Nothing stated defeats an electrical protection, and all '
                                                            'stated levels, delays and times are within the safe bounds.'))
    if setup.ground_fault_protection == 'none':
        findings.append(Finding('GROUND_FAULT_PROTECTION_MISSING', 'WARN', 'ground_fault_protection: a garage outlet '
                                                                          'needs it.'))
        refused[GFCI].append('none')
    return tuple(checks), findings, [advice[code] for code, names in refused.items() if names]


# ---- load ----------------------------------------------------------------------------------------
def _sum(items):
    return math.fsum(items)


def _running_a(setup, loads=None):
    return _sum(load.quantity * load.amps(setup.voltage_v) for load in (setup.loads if loads is None else loads))


def _judge_load(setup):
    """(results, findings, recommendations) of the load on the breaker."""
    # A breaker that is too large for its wire does not make the wire carry more.
    volts, breaker = setup.voltage_v, min(setup.breaker_amps, WIRE_MAX_AMPS[setup.wire])
    limit = breaker * CONTINUOUS_FACTOR
    continuous = _running_a(setup, [load for load in setup.loads if load.continuous])
    other = _running_a(setup, [load for load in setup.loads if not load.continuous])
    total, weighted = continuous + other, continuous / CONTINUOUS_FACTOR + other
    peak = _sum(load.quantity * load.amps(volts, load.peak_w) for load in setup.loads)
    headroom = (1.0 - weighted / breaker) * 100.0
    watts = _sum(load.quantity * load.running_w for load in setup.loads)
    findings, advice = [], []
    if continuous > limit + TOLERANCE:
        findings.append(Finding('CONTINUOUS_LOAD_OVER_80_PERCENT', 'FAIL',
                                f'{continuous:.2f} A of continuous load is above {limit:.1f} A, 80 % of {breaker:g} A.'))
    if total > breaker + TOLERANCE:
        findings.append(Finding('BREAKER_OVERLOAD', 'FAIL',
                                f'{total:.2f} A of running load is above the {breaker:g} A breaker, which will trip.'))
    if not findings and weighted > breaker + TOLERANCE:
        findings.append(Finding('WEIGHTED_LOAD_OVER_BREAKER', 'FAIL',
                                f'Continuous load at 125 % plus the rest is {weighted:.2f} A, above the {breaker:g} A '
                                'breaker.'))
    if findings:
        advice.append('Move loads to another circuit; never fit a different breaker to make room.')
        if any(load.role == 'shop' for load in setup.loads):
            advice.append('Give the audio system a circuit of its own, apart from the workshop loads.')
    else:
        if headroom < TIGHT_HEADROOM_PCT - TOLERANCE:
            findings.append(Finding('TIGHT_BREAKER_HEADROOM', 'WARN',
                                    f'Only {max(0.0, headroom):.1f} % of headroom is left; plan for '
                                    f'{TIGHT_HEADROOM_PCT:g} %.'))
        if peak > breaker + TOLERANCE:
            findings.append(Finding('PEAK_ABOVE_BREAKER', 'WARN',
                                    f'If everything peaks at once, {peak:.2f} A is above the {breaker:g} A breaker. Short '
                                    'peaks rarely trip it, long ones do.'))
        if findings:
            advice.append('Do not run workshop loads and loud music at the same time on this circuit.')
        else:
            findings.append(Finding('LOAD_WITHIN_LIMITS', 'PASS', f'{headroom:.1f} % of headroom is left.'))
    results = {
        'loads': [{'name': load.name, 'role': load.role, 'quantity': load.quantity, 'continuous': load.continuous,
                   'real_power_w': _tidy(load.quantity * load.running_w, 1),
                   'apparent_power_va': _tidy(load.quantity * load.running_w / load.power_factor, 1),
                   'power_factor': load.power_factor, 'running_a': _tidy(load.quantity * load.amps(volts)),
                   'peak_a': _tidy(load.quantity * load.amps(volts, load.peak_w))} for load in setup.loads],
        'real_power_w': _tidy(watts, 1), 'apparent_power_va': _tidy(total * volts, 1),
        'power_factor': _tidy(watts / (total * volts)) if total else None,
        'continuous_a': _tidy(continuous), 'non_continuous_a': _tidy(other), 'total_running_a': _tidy(total),
        'weighted_a': _tidy(weighted), 'peak_a': _tidy(peak), 'breaker_amps': setup.breaker_amps,
        'usable_amps': breaker, 'continuous_limit_a': _tidy(limit),
        'headroom_pct': _tidy(headroom, 1)}
    return results, findings, advice


# ---- wiring --------------------------------------------------------------------------------------
def _judge_wiring(setup):
    """(results, findings, recommendations) of the voltage drop and the extension cord."""
    volts, findings, advice = setup.voltage_v, [], []
    amps, cord_amps, rating, cord_drop = _running_a(setup), 0.0, None, 0.0
    branch_drop = voltage_drop_v(setup.branch_length_m, WIRE_OHM_PER_M[setup.wire], amps)
    if setup.cord is not None:
        cord_amps = _running_a(setup, [load for load in setup.loads if load.on_cord])
        rating = cord_rating_a(setup.cord, setup.cord_length_m)
        cord_drop = voltage_drop_v(setup.cord_length_m, CORD_OHM_PER_M[setup.cord], cord_amps)
        if cord_amps > rating + TOLERANCE:
            findings.append(Finding('EXTENSION_CORD_UNDERSIZED', 'FAIL',
                                    f'{cord_amps:.2f} A is above the {rating:g} A that {setup.cord_length_m:g} m of '
                                    f'{setup.cord} cord may carry. It can overheat and start a fire.'))
            advice.append('Unplug the overloaded cord. Plug heavy loads straight into a wall outlet.')
    percent = (branch_drop + cord_drop) / volts * 100.0
    if percent > DROP_PCT[1] + TOLERANCE:
        findings.append(Finding('VOLTAGE_DROP_BROWNOUT_RISK', 'FAIL',
                                f'{percent:.2f} % of voltage drop is above {DROP_PCT[1]:g} %: motors stall and supplies '
                                'drop out.'))
    elif percent > DROP_PCT[0] + TOLERANCE:
        findings.append(Finding('VOLTAGE_DROP_HIGH', 'WARN',
                                f'{percent:.2f} % of voltage drop is above the recommended {DROP_PCT[0]:g} %.'))
    else:
        findings.append(Finding('VOLTAGE_DROP_OK', 'PASS', f'{percent:.2f} % of voltage drop.'))
    if percent > DROP_PCT[0] + TOLERANCE:
        advice.append('Shorten the run, use thicker wire or cord, or move loads to an outlet nearer to the panel.')
    return {'branch_current_a': _tidy(amps), 'branch_drop_v': _tidy(branch_drop),
            'branch_drop_pct': _tidy(branch_drop / volts * 100.0), 'cord_current_a': _tidy(cord_amps),
            'cord_rating_a': rating, 'cord_drop_v': _tidy(cord_drop), 'cord_drop_pct': _tidy(cord_drop / volts * 100.0),
            'total_drop_pct': _tidy(percent), 'voltage_at_load_v': _tidy(volts - branch_drop - cord_drop, 2)}, findings, advice


# ---- inrush and sequence -------------------------------------------------------------------------
def _units(setup):
    """(name, load) of every single device of the audio system, in the order for switching on."""
    chain = sorted((load for load in setup.loads if load.role in STAGES), key=lambda load: _ROLE_ORDER.index(load.role))
    return [(load.name if load.quantity == 1 else f'{load.name} #{number}', load)
            for load in chain for number in range(1, load.quantity + 1)]


def _inrush_a(setup, load):
    return load.inrush_multiplier * load.amps(setup.voltage_v, load.peak_w)


def _timed(units, stagger, settle):
    """(seconds after the start, name, load) with a pause in each stage and a longer one between two stages."""
    at, before, steps = 0.0, None, []
    for name, load in units:
        stage = STAGES[load.role]
        if before is not None:
            at += stagger if stage == before else max(stagger, settle.get(before, 0.0))
        steps.append((at, name, load))
        before = stage
    return steps


def _judge_order(setup):
    """Findings on the stated orders."""
    stage = {load.name: STAGE_ORDER.index(STAGES[load.role]) for load in setup.loads if load.role in STAGES}
    findings, amplifier = [], STAGE_ORDER.index('amplifier')
    for name, code, text in (
            ('power_up_order', 'AMPLIFIERS_NOT_LAST_ON', 'an amplifier is switched on before a device that feeds it, '
                                                         'whose thump then reaches the speakers.'),
            ('power_down_order', 'AMPLIFIERS_NOT_FIRST_OFF', 'an amplifier is still on when a device that feeds it is '
                                                             'switched off, whose thump then reaches the speakers.')):
        order = [stage[item] for item in getattr(setup, name)]
        if name == 'power_down_order':
            order.reverse()
        if order == sorted(order):
            continue
        amps_wrong = any(first == amplifier and second != amplifier for first, second in zip(order, order[1:]))
        findings.append(Finding(code, 'FAIL', f'{name}: {text}') if amps_wrong else
                        Finding('SOURCE_ORDER_UNUSUAL', 'WARN', f'{name}: the computer goes on before the DAC and off '
                                                                'after it.'))
    return findings


def _judge_sequence(setup):
    """(results, findings, recommendations) of the inrush, the earth leakage and the order."""
    volts, breaker, findings, advice = setup.voltage_v, setup.breaker_amps, _judge_order(setup), []
    simultaneous = _sum(load.quantity * _inrush_a(setup, load) for load in setup.loads)
    units, on, highest = _units(setup), [], 0.0
    # Workshop loads may already run when the audio system is switched on.
    running = _running_a(setup, [load for load in setup.loads if load.role == 'shop'])
    for number, (at, name, load) in enumerate(_timed(units, setup.stagger_s, SETTLE_ON_S), 1):
        surge = running + _inrush_a(setup, load)
        highest = max(highest, surge)
        running += load.amps(volts)
        on.append({'step': number, 'at_s': _tidy(at, 1), 'device': name, 'stage': STAGES[load.role],
                   'surge_a': _tidy(surge)})
    # A workshop load starts on its own while everything else runs.
    everything = _running_a(setup)
    for load in setup.loads:
        if load.role == 'shop':
            highest = max(highest, everything - load.amps(volts) + _inrush_a(setup, load))
    off = [{'step': number, 'at_s': _tidy(at, 1), 'device': name, 'stage': STAGES[load.role]}
           for number, (at, name, load) in enumerate(_timed(units[::-1], setup.stagger_s, SETTLE_OFF_S), 1)]

    staggered = setup.switching == 'staggered'
    multiple = (highest if staggered else simultaneous) / breaker
    warn, fail = INRUSH_MULTIPLE
    if multiple >= warn - TOLERANCE:
        severe = multiple >= fail - TOLERANCE
        findings.append(Finding('INRUSH_TRIP_EXPECTED' if severe else 'INRUSH_NUISANCE_TRIP_RISK',
                                'FAIL' if severe else 'WARN',
                                f'An inrush of {multiple:.2f} times the breaker rating '
                                f"{'is at or beyond the end of' if severe else 'is in'} the assumed "
                                f'magnetic trip region of {warn:g} to {fail:g} times.'))
        advice.append('Use amplifiers with a soft start, or add an inrush limiter made for the purpose.' if staggered else
                      'Switch the devices on one after the other with a power sequencer, amplifiers last.')
    else:
        findings.append(Finding('INRUSH_OK', 'PASS', f'An inrush of {multiple:.2f} times the breaker rating.'))
        if simultaneous / breaker >= warn - TOLERANCE:
            findings.append(Finding('INRUSH_AFTER_OUTAGE', 'PASS',
                                    f'All at once it would be {simultaneous / breaker:.2f} times. Switch the amplifiers '
                                    'off during an outage, so that they do not all come back together.'))
    if not staggered and len({STAGES[load.role] == 'amplifier' for _, load in units}) == 2:
        findings.append(Finding('SIMULTANEOUS_POWER_UP_THUMP', 'WARN',
                                'The amplifiers come on together with the devices that feed them, whose thump then '
                                'reaches the speakers.'))
        advice.append('Follow the power-up and power-down order below.')
    leakage = _sum(load.quantity * load.leakage_ma for load in setup.loads)
    if setup.ground_fault_protection in LEAKAGE_MA:
        low, high = LEAKAGE_MA[setup.ground_fault_protection]
        if leakage >= low - TOLERANCE:
            severe = leakage >= high - TOLERANCE
            findings.append(Finding('GROUND_FAULT_TRIP_EXPECTED' if severe else 'GROUND_FAULT_NUISANCE_TRIP_RISK',
                                    'FAIL' if severe else 'WARN',
                                    f'{leakage:.2f} mA of standing earth leakage is too much for {high:g} mA '
                                    'ground-fault protection.' if severe else
                                    f'{leakage:.2f} mA of standing earth leakage is close to the trip point; inrush '
                                    'through mains filters can trip it.'))
            advice.append('Spread the devices over several ground-fault protected circuits; keep the protection in '
                          'service.')
    return {'switching': setup.switching, 'simultaneous_inrush_a': _tidy(simultaneous),
            'simultaneous_multiple': _tidy(simultaneous / breaker, 2), 'staggered_peak_inrush_a': _tidy(highest),
            'staggered_multiple': _tidy(highest / breaker, 2), 'earth_leakage_ma': _tidy(leakage),
            'power_up': on, 'power_down': off,
            'not_sequenced': [load.name for load in setup.loads if load.role == 'shop']}, findings, advice


# ---- UPS -----------------------------------------------------------------------------------------
def _judge_ups(setup):
    """(results, findings, recommendations) of the UPS. Only the computer, the DAC and the network gear belong on it."""
    findings, advice = [], []
    stated = setup.ups_va is not None
    on_ups = [load for load in setup.loads if load.on_ups]
    forbidden = [load.name for load in on_ups if load.role in (*AMP_ROLES, 'shop')]
    spare = [load.name for load in on_ups if load.role == 'preamp']
    suited = [load for load in on_ups if load.role in UPS_ROLES]
    if forbidden:
        findings.append(Finding('UPS_HIGH_DRAW_LOAD_FORBIDDEN', 'FAIL',
                                f"{', '.join(map(_shown, forbidden))}: amplifiers, subwoofers and workshop loads overload "
                                'a small UPS and must not be on its battery outlets.'))
        advice.append('Plug amplifiers, subwoofers and workshop loads into the wall and not into the UPS.')
    if spare:
        findings.append(Finding('UPS_NONESSENTIAL_LOAD', 'WARN',
                                f"{', '.join(map(_shown, spare))}: needs no battery and shortens the runtime."))

    # The recommendation covers the suited loads alone, whatever else is plugged in.
    watts, peak_w, peak_va = (_sum(load.quantity * value(load) for load in suited) for value in (
        lambda load: load.running_w, lambda load: load.peak_w, lambda load: load.peak_w / load.power_factor))
    recommended = None
    if watts > 0:
        minutes = max(TARGET_RUNTIME_MIN, 2.0 * setup.shutdown_minutes)
        # The size keeps a ratio of 0.6 W per VA, which small units have.
        need = max(peak_va, peak_w / 0.6) * UPS_MARGIN
        size = next((size for size in UPS_SIZES_VA if size >= need), math.ceil(need / 500) * 500)
        battery = max(1, math.ceil(watts * minutes / 60 / (INVERTER_EFFICIENCY * USABLE_FRACTION) - TOLERANCE))
        recommended = {'va': size, 'min_w': math.ceil(peak_w * UPS_MARGIN - TOLERANCE), 'min_battery_wh': battery,
                       'target_runtime_min': _tidy(minutes, 1),
                       'estimated_runtime_min': _tidy(battery * INVERTER_EFFICIENCY * USABLE_FRACTION / watts * 60, 1),
                       'devices': [load.name for load in suited]}
        if not stated:
            findings.append(Finding('UPS_RECOMMENDED', 'PASS',
                                    f'A UPS of {size} VA with at least {battery} Wh carries the computer, the DAC and the '
                                    f'network gear for about {minutes:g} min.'))
    elif not stated:
        findings.append(Finding('UPS_NOT_NEEDED', 'PASS', 'No computer, DAC or network gear needs a UPS.'))

    load_w, load_peak, load_va = (_sum(load.quantity * value(load) for load in on_ups) for value in (
        lambda load: load.running_w, lambda load: load.peak_w, lambda load: load.peak_w / load.power_factor))
    runtime = usage = None
    if stated:
        usage = max(load_peak / setup.ups_w, load_va / setup.ups_va) * 100.0
        if usage > 100.0 + TOLERANCE:
            findings.append(Finding('UPS_OVERLOADED', 'FAIL', f'The peak load is {usage:.0f} % of what the UPS can carry.'))
        elif usage > 80.0 + TOLERANCE:
            findings.append(Finding('UPS_HEADROOM_TIGHT', 'WARN', f'The peak load is {usage:.0f} % of what the UPS can '
                                                                  'carry; plan for 80 %.'))
        runtime = ups_runtime_min(setup.ups_battery_wh, load_w)
        if runtime is None:
            findings.append(Finding('UPS_WITHOUT_LOAD', 'WARN', 'Nothing that draws power is on the UPS.'))
        elif runtime < setup.shutdown_minutes - TOLERANCE:
            findings.append(Finding('UPS_RUNTIME_TOO_SHORT', 'FAIL',
                                    f'{runtime:.1f} min of runtime do not cover the shutdown of '
                                    f'{setup.shutdown_minutes:g} min.'))
        elif runtime < MIN_RUNTIME_MIN - TOLERANCE:
            findings.append(Finding('UPS_RUNTIME_SHORT', 'WARN',
                                    f'{runtime:.1f} min of runtime are less than {MIN_RUNTIME_MIN:g} min; an aged battery '
                                    'may not cover the shutdown.'))
        else:
            findings.append(Finding('UPS_RUNTIME_OK', 'PASS', f'{runtime:.1f} min of runtime cover the shutdown.'))
    if suited:
        advice.append('Let the computer shut down by itself on a signal from the UPS, and test it with the amplifiers '
                      'off.')
    return {'ups_load_w': _tidy(load_w, 1), 'ups_peak_w': _tidy(load_peak, 1), 'ups_peak_va': _tidy(load_va, 1),
            'ups_usage_pct': None if usage is None else _tidy(usage, 1),
            'estimated_runtime_min': None if runtime is None else _tidy(runtime, 1),
            'shutdown_minutes': setup.shutdown_minutes, 'recommended_ups': recommended}, findings, advice


# ---- the questions -------------------------------------------------------------------------------
def _report(kind, preset, setup, *judges):
    checks, findings, advice = _judge_safety(setup)
    results = {}
    for name, judge in judges:
        part, more, texts = judge(setup)
        if name:
            results[name] = part
        else:
            results.update(part)
        findings += more
        advice += texts
    return Report(kind, preset, setup, results, tuple(findings), checks, tuple(dict.fromkeys(advice)))


def analyze_circuit(preset=None, **values):
    """The Report on the load of the breaker, the wire and the cord."""
    return _report('analysis', preset, _setup(preset, values), ('', _judge_load), ('wiring', _judge_wiring))


def plan_sequence(preset=None, **values):
    """The Report on the inrush, with the order for switching on and off. Amplifiers are last on and first off."""
    return _report('sequence', preset, _setup(preset, values), ('', _judge_sequence))


def size_ups(preset=None, **values):
    """The Report on the voltage drop and on a UPS for the computer, the DAC and the network gear."""
    return _report('ups', preset, _setup(preset, values), ('', _judge_ups), ('wiring', _judge_wiring))


def _row(label, preset, values):
    load, sequence, ups = (function(preset, **values) for function in (analyze_circuit, plan_sequence, size_ups))
    setup, results, inrush = load.inputs, load.results, sequence.results
    return {'name': label, 'verdict': _worst(item.verdict for item in (load, sequence, ups)), 'analyze': load.verdict,
            'sequence': sequence.verdict, 'ups': ups.verdict, 'voltage_v': setup.voltage_v,
            'breaker_amps': setup.breaker_amps, 'wire': setup.wire, 'continuous_a': results['continuous_a'],
            'continuous_limit_a': results['continuous_limit_a'], 'total_running_a': results['total_running_a'],
            'headroom_pct': results['headroom_pct'],
            'inrush_multiple': inrush[f'{setup.switching}_multiple'], 'total_drop_pct': results['wiring']['total_drop_pct'],
            'codes': list(dict.fromkeys(item.code for report in (load, sequence, ups) for item in report.findings
                                        if item.severity != 'PASS'))}


def compare_setups(presets=(), circuits=(), **values):
    """Several presets, or one set of loads on several circuits, side by side as plain JSON.

    With ``circuits``, the loads come from the only preset or from ``values``. Without, ``values`` replace those of
    every preset.
    """
    _known(values, FIELDS)
    presets = [_choice(item, f'presets[{index}]', PRESETS) for index, item in _entries(presets, 'presets', 64)]
    circuits = [_choice(item, f'circuits[{index}]', CIRCUITS) for index, item in _entries(circuits, 'circuits', 64)]
    for name, chosen in (('presets', presets), ('circuits', circuits)):
        if len(set(chosen)) != len(chosen):
            raise PowerSupplyError(f'{name}: has the same name twice')
    if circuits:
        if len(presets) > 1:
            raise PowerSupplyError('presets: only one can be compared on several circuits')
        if len(circuits) < 2:
            raise PowerSupplyError('circuits: at least two are needed for a comparison')
        for name in ('circuit', *CIRCUIT_FIELDS, 'ground_fault_protection'):
            if name in values:
                raise PowerSupplyError(f'{name}: comes from the circuits that are compared')
        rows = [_row(name, presets[0] if presets else None, {**values, 'circuit': name}) for name in circuits]
    else:
        if len(presets) < 2:
            raise PowerSupplyError('presets: at least two presets or two circuits are needed for a comparison')
        rows = [_row(name, name, values) for name in presets]
    verdict = _worst(item['verdict'] for item in rows)
    return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_comparison', 'applied': False, 'live_sound_changed': False,
            'ok': verdict != 'FAIL', 'verdict': verdict, 'compared': 'circuits' if circuits else 'presets',
            'preset': presets[0] if circuits and presets else None, 'rows': rows, 'safety_note': SAFETY_NOTE}


# ---- JSON input ----------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the parser, which recurses, sees it."""
    depth, quoted, escaped = 0, False, False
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
            if depth > MAX_JSON_DEPTH:
                raise PowerSupplyError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_large')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):           # the last one would win and could hide an unsafe value
        raise PowerSupplyError('input: has the same field twice')
    return result


def _json_float(text):
    return _finite(float(text), 'input')    # 1e999 is an infinity


def _json_constant(_):
    raise PowerSupplyError('input: NaN and infinities are not allowed')


def parse_input(data):
    """The fields in a JSON object, given as bytes or text of at most 256 KiB and 32 levels."""
    if type(data) is str:
        data = data.encode('utf-8', 'surrogatepass')
    if type(data) is not bytes:
        raise PowerSupplyError('input: must be bytes or a text')
    if len(data) > MAX_JSON_BYTES:
        raise PowerSupplyError(f'input: is larger than {MAX_JSON_BYTES // 1024} KiB', 'too_large')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        value = json.loads(text, object_pairs_hook=_unique, parse_float=_json_float, parse_constant=_json_constant)
    except PowerSupplyError:
        raise
    except ValueError:                      # also bad UTF-8 and an int with too many digits
        raise PowerSupplyError('input: is not valid JSON in UTF-8') from None
    if type(value) is not dict:
        raise PowerSupplyError('input: must be a JSON object')
    return value


def _read_input(path):
    try:
        if path == '-':
            if sys.stdin is None:
                raise PowerSupplyError('input: there is no standard input')
            values = parse_input(sys.stdin.buffer.read(MAX_JSON_BYTES + 1))
        else:
            with open(path, 'rb') as file:
                values = parse_input(file.read(MAX_JSON_BYTES + 1))
    except PowerSupplyError:
        raise
    except (OSError, ValueError):           # ValueError: a NUL in the path
        raise PowerSupplyError('input: cannot read the file', 'unreadable') from None
    _known(values, FIELDS)                  # also keeps preset and presets from reaching the parameters of that name
    return values


# ---- command line --------------------------------------------------------------------------------
def _write(text, name):
    """Print to sys.stdout or sys.stderr. If the reader, like head, has left, that changes no verdict."""
    stream = getattr(sys, name)
    if stream is None:
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        try:
            target = stream.fileno()
        except (OSError, ValueError):       # not a real file
            return
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, target)
        os.close(sink)


def _emit(text):
    _write(text, 'stdout')


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _shown(name):
    return ascii(name)[1:-1]                # no control characters of a stated name on a terminal


def _wiring_lines(wiring, inputs):
    lines = [f"  Branch: {inputs['branch_length_m']:g} m of {inputs['wire']}, {wiring['branch_drop_pct']:.2f} % drop at "
             f"{wiring['branch_current_a']:.2f} A"]
    if inputs['cord']:
        lines.append(f"  Cord: {inputs['cord_length_m']:g} m of {inputs['cord']}, {wiring['cord_drop_pct']:.2f} % drop at "
                     f"{wiring['cord_current_a']:.2f} A, may carry {wiring['cord_rating_a']:g} A")
    return [*lines, f"  Total drop {wiring['total_drop_pct']:.2f} %, {wiring['voltage_at_load_v']:.1f} V at the load"]


def _analysis_lines(results, inputs):
    lines = ['Loads:', f"  {'device':<28} {'W':>7} {'VA':>7} {'run A':>7} {'peak A':>7}"]
    for item in results['loads']:
        name = _shown(item['name']) + (f" x{item['quantity']}" if item['quantity'] > 1 else '')
        lines.append(f"  {name:<28} {item['real_power_w']:>7.1f} {item['apparent_power_va']:>7.1f} "
                     f"{item['running_a']:>7.2f} {item['peak_a']:>7.2f}{'  continuous' if item['continuous'] else ''}")
    return [*lines, 'Breaker:',
            f"  Continuous {results['continuous_a']:.2f} A of {results['continuous_limit_a']:.1f} A allowed (80 %)",
            f"  Continuous at 125 % plus the rest {results['weighted_a']:.2f} A of {results['usable_amps']:g} A, headroom "
            f"{results['headroom_pct']:.1f} %", f"  All peaks at once {results['peak_a']:.2f} A", 'Wiring:',
            *_wiring_lines(results['wiring'], inputs)]


def _sequence_lines(results, _):
    lines = [f"  Switching: {results['switching']}",
             f"  Inrush all at once {results['simultaneous_inrush_a']:.1f} A, {results['simultaneous_multiple']:.2f} times "
             'the breaker',
             f"  Inrush staggered {results['staggered_peak_inrush_a']:.1f} A, {results['staggered_multiple']:.2f} times the "
             'breaker', f"  Earth leakage {results['earth_leakage_ma']:.2f} mA"]
    for title, key in (('Power up, amplifiers last:', 'power_up'), ('Power down, amplifiers first:', 'power_down')):
        lines.append(title)
        lines += [f"  {item['step']}. +{item['at_s']:g} s  {_shown(item['device'])} ({item['stage']})"
                  for item in results[key]] or ['  no audio devices']
    if results['not_sequenced']:
        lines.append(f"  Not part of it: {', '.join(map(_shown, results['not_sequenced']))}")
    return lines


def _ups_lines(results, inputs):
    lines = [f"  Load on the UPS {results['ups_load_w']:.1f} W, peak {results['ups_peak_w']:.1f} W and "
             f"{results['ups_peak_va']:.1f} VA"]
    if results['ups_usage_pct'] is not None:
        runtime = results['estimated_runtime_min']
        lines.append(f"  Stated UPS {inputs['ups_va']:g} VA, {inputs['ups_w']:g} W, {inputs['ups_battery_wh']:g} Wh: "
                     f"{results['ups_usage_pct']:.1f} % used, runtime "
                     f"{'unknown' if runtime is None else f'{runtime:.1f} min'}")
    size = results['recommended_ups']
    if size:
        lines.append(f"  Recommended: {size['va']} VA, at least {size['min_w']} W and {size['min_battery_wh']} Wh, about "
                     f"{size['estimated_runtime_min']:.1f} min for {', '.join(map(_shown, size['devices']))}")
    return [*lines, 'Wiring:', *_wiring_lines(results['wiring'], inputs)]


_COMMANDS = {     # name: (function, title, text, help)
    'analyze': (analyze_circuit, 'Circuit load', _analysis_lines, 'compare the loads with the breaker and the wiring'),
    'sequence': (plan_sequence, 'Power sequence', _sequence_lines, 'estimate the inrush and give the switching order'),
    'ups': (size_ups, 'Voltage drop and UPS', _ups_lines, 'judge the voltage drop and size a UPS for the computer')}


def _report_text(command, report):
    _, title, lines, _ = _COMMANDS[command]
    inputs = report['inputs']
    return '\n'.join([
        f"{title}: {report['verdict']}" + (f" ({report['preset']})" if report['preset'] else ''),
        f"  Circuit: {inputs['voltage_v']:g} V, {inputs['breaker_amps']:g} A breaker, {inputs['wire']}, "
        f"{inputs['ground_fault_protection']}", *lines(report['results'], inputs),
        'Safety checks:', *(f"  [{item['status']}] {item['name']}: {item['limit']}" for item in report['safety_checks']),
        'Findings:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings']),
        *(['Recommendations:', *(f'  - {text}' for text in report['recommendations'])] if report['recommendations'] else []),
        report['safety_note']])


def _comparison_text(result):
    width = max(len(item['name']) for item in result['rows'])
    lines = [f"Comparison of {result['compared']}: {result['verdict']}"
             + (f" ({result['preset']})" if result['preset'] else ''),
             f"  {'name':<{width}} {'analyze':>7} {'sequence':>8} {'ups':>4} {'cont A':>7} {'limit A':>7} {'headroom':>9} "
             f"{'inrush':>7} {'drop':>7}"]
    lines += [f"  {item['name']:<{width}} {item['analyze']:>7} {item['sequence']:>8} {item['ups']:>4} "
              f"{item['continuous_a']:>7.2f} {item['continuous_limit_a']:>7.1f} {item['headroom_pct']:>7.1f} % "
              f"{item['inrush_multiple']:>6.2f}x {item['total_drop_pct']:>5.2f} %" for item in result['rows']]
    return '\n'.join([*lines, result['safety_note']])


def _tree_lines(value, indent='  '):
    lines = []
    for name, item in value.items():
        if isinstance(item, dict):
            lines += [f'{indent}{name}:', *_tree_lines(item, indent + '  ')]
        else:
            lines.append(f"{indent}{name}: {', '.join(map(str, item)) if isinstance(item, list) else item}")
    return lines


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _write(f"error: {' '.join(message.split())}", 'stderr')
        raise SystemExit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _load_option(text):
    name, colon, count = text.partition(':')
    if not colon:
        return {'preset': name}
    if not re.fullmatch(r'[0-9]{1,4}', count):
        raise argparse.ArgumentTypeError('must be NAME or NAME:QUANTITY, like class-d-sub:2')
    return {'preset': name, 'quantity': int(count)}


_NUMBER_OPTIONS = {
    'voltage_v': 'mains voltage, 100 to 250', 'breaker_amps': 'rating of the breaker',
    'branch_length_m': 'one-way length of the branch circuit (default 15)', 'cord_length_m': 'length of the extension cord',
    'stagger_s': 'pause between two devices, 1 to 60 (default 3)', 'ups_va': 'rating of the UPS in VA',
    'ups_w': 'rating of the UPS in W', 'ups_battery_wh': 'battery of the UPS in Wh',
    'shutdown_minutes': 'time that the computer needs to shut down (default 3)',
    'limiter_dbfs': 'limiter ceiling, safe from -12.0 to -0.1 (default -1)',
    'sweep_dbfs': 'level of measurement sweeps, safe up to -12.0 (default -20)',
    'identify_dbfs': 'level of speaker identification, safe up to -20.0 (default -30)',
    'tweeter_hpf_hz': 'high-pass of a bi-amped tweeter, safe from 800',
    'play_minutes': 'length of the session, safe up to 240 (default)'}
_CHOICE_OPTIONS = {'wire': WIRE_MAX_AMPS, 'cord': CORD_AMPS, 'ground_fault_protection': PROTECTIONS,
                   'switching': SWITCHING}
_LIST_OPTIONS = {
    '--load': ('loads', _load_option, 'NAME[:QTY]', f"a load, replaces those of the preset: {', '.join(LOAD_PRESETS)}"),
    '--eq-gain-db': ('eq_gains_db', float, 'N', 'gain of an EQ band, safe up to 0'),
    '--sub-delay-ms': ('sub_delays_ms', float, 'N', 'a subwoofer delay, safe from 0 to 20'),
    '--proposed-action': ('proposed_actions', str, 'TEXT', 'an action to screen for electrical hazards')}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.power_supply_breaker_engine', allow_abbrev=False,
        description='Check the load of a garage circuit, inrush, power sequence, voltage drop and UPS. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with several setups: any fail), 2 invalid values or arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    texts = {**{name: item[3] for name, item in _COMMANDS.items()},
             'compare': 'put presets, or one set of loads on several circuits, side by side'}
    for name, text in texts.items():
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        source = command.add_mutually_exclusive_group()
        several = {'action': 'append'} if name == 'compare' else {}
        source.add_argument('--preset', metavar='NAME', **several, help=f"{', '.join(PRESETS)}; options replace its values"
                            + ('; can be repeated' if several else ''))
        source.add_argument('--all', action='store_true', help='every preset; options replace their values')
        source.add_argument('--input', metavar='PATH', help='a JSON object with the fields, - for standard input')
        command.add_argument('--circuit', metavar='NAME', **several, help=', '.join(CIRCUITS)
                             + ('; can be repeated' if several else ''))
        for field, text in _NUMBER_OPTIONS.items():
            command.add_argument('--' + field.replace('_', '-'), type=float, metavar='N', help=text)
        for field, allowed in _CHOICE_OPTIONS.items():
            command.add_argument('--' + field.replace('_', '-'), metavar='NAME', help=', '.join(allowed))
        for option, (field, kind, metavar, text) in _LIST_OPTIONS.items():
            command.add_argument(option, dest=field, type=kind, action='append', metavar=metavar,
                                 help=f'{text}; can be repeated')
        for field, (_, text) in SAFETY_FLAGS.items():
            command.add_argument('--' + field.replace('_', '-'), action='store_true', default=None,
                                 help=f'state that there is {text}, which always fails')
        command.add_argument('--json', action='store_true', help='print JSON')
    presets = commands.add_parser('presets', help='list the presets', description='list the presets', allow_abbrev=False)
    which = presets.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help='only this one')
    which.add_argument('--all', action='store_true', help='all of them (default)')
    presets.add_argument('--json', action='store_true', help='print JSON')
    text = 'list the limits, tables and assumptions'
    commands.add_parser('thresholds', help=text, description=text, allow_abbrev=False).add_argument(
        '--json', action='store_true', help='print JSON')
    return parser


def _run_all(command, values, as_json):
    reports = [_COMMANDS[command][0](name, **values).to_dict() for name in PRESETS]
    verdict = _worst(item['verdict'] for item in reports)
    if as_json:
        _emit(_dump({'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_set', 'applied': False,
                     'live_sound_changed': False, 'ok': verdict != 'FAIL', 'verdict': verdict, 'reports': reports}))
    else:
        _emit('\n\n'.join([*(_report_text(command, item) for item in reports),
                           '\n'.join(['Summary:', *(f"  {item['verdict']}  {item['preset']}" for item in reports)])]))
    return 1 if verdict == 'FAIL' else 0


def _run(options):
    command, as_json = options.pop('command'), options.pop('json')
    if command == 'thresholds':
        limits = list_thresholds()
        _emit(_dump(limits) if as_json else '\n'.join(['Thresholds:', *_tree_lines(limits)]))
        return 0
    preset, every = options.pop('preset'), options.pop('all')
    if command == 'presets':
        chosen = list_presets()
        if preset is not None:
            chosen = {preset: chosen[_choice(preset, 'preset', PRESETS)]}
        _emit(_dump(chosen) if as_json else
              '\n'.join(['Presets:', *(f"  {name:<36} {item['description']}" for name, item in chosen.items())]))
        return 0
    path = options.pop('input')
    circuits = options.pop('circuit') if command == 'compare' else None
    values = {name: value for name, value in options.items() if value is not None}
    if path is not None:
        given = _read_input(path)
        if values.get('circuit') is not None:       # replaces the whole circuit, as it does for a preset
            given = {name: value for name, value in given.items()
                     if name not in (*CIRCUIT_FIELDS, 'ground_fault_protection')}
        values = {**given, **values}
    if command == 'compare':
        result = compare_setups(list(PRESETS) if every else preset or [], circuits or [], **values)
        _emit(_dump(result) if as_json else _comparison_text(result))
        return 0 if result['ok'] else 1
    if every:
        return _run_all(command, values, as_json)
    report = _COMMANDS[command][0](preset, **values).to_dict()
    _emit(_dump(report) if as_json else _report_text(command, report))
    return 0 if report['ok'] else 1


def main(argv=None):
    """Answer one command and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        return _run(options)
    except PowerSupplyError as error:
        if as_json:
            _emit(_dump(error_payload(error)))
        _write(f'error: {error.message}', 'stderr')
        return 2


if __name__ == '__main__':
    sys.exit(main())
