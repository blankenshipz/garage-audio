"""Speaker wire gauge, damping factor and impedance-tilt loss engine (stdlib only).

``analyze`` judges a run of speaker wire, ``recommend`` finds the thinnest gauge that is good enough, and ``compare``
judges every gauge for the same run. Each takes the fields below as keyword arguments, and an optional ``preset``. They
return plain JSON types. The formulas are there on their own as well. Every invalid value raises
``SpeakerWireDampingError``, a ``ValueError`` whose message starts with the name of the field.

Wire:

* COPPER_OHM_PER_1000FT is the DC resistance of ONE conductor in ohm per 1000 ft at 20 C, from the standard annealed
  copper wire table (100 % IACS, 1.7241e-8 ohm m). ohm per m = ohm per 1000 ft / 304.8. The diameter
  d = 0.127 mm * 92^((36 - AWG) / 39) with R = rho / (pi d^2 / 4) gives the same numbers within 0.1 %.
  ``ofhc`` and ``etp`` are copper: the difference of about 1 % is less than the tolerance of a cable.
* CCA (copper-clad aluminum) has about 63 % IACS, so R = copper / 0.63, which is 1.587 times copper, for every gauge.
* R(T) = R_20 * (1 + alpha * (T - 20)), alpha 0.00393 / C for copper and 0.00403 / C for CCA, which is mostly aluminum.
  T is the ambient temperature, from -20 C to 60 C. The heating of the wire by its own current is not added.
* R_loop = 2 * length * R(T) per length + R_connectors, the length being one way. R_connectors is the sum of all contacts.

Speaker and amplifier:

* R_amp = Z_nominal / damping factor of the amplifier, or as given. R_s = R_amp + R_loop.
* Insertion loss at an impedance Z = 20 log10((Z + R_s) / Z) dB, a positive number, against an ideal amplifier. Z_min is
  the one that is judged, as the worst case. The losses at Z_nominal and Z_max, and the one of R_loop alone, are reported.
* Power lost = 100 * R_loop / (Z_min + R_loop), the percentage of the power into the cable that only heats it.
* DF_eff = Z_nominal / (R_amp + R_loop). It is None (unlimited) if both are zero.
* Ripple = 20 log10((Z_max / (Z_max + R_s)) / (Z_min / (Z_min + R_s))) dB: how much louder the speaker gets where its
  impedance is highest than where it is lowest. It equals the loss at Z_min less the loss at Z_max.
* Impedances are taken as resistive, which a speaker nearly is at the peak and at the dips of its impedance.
* Z_min must not be above Z_nominal or Z_max. Without a Z_min, 0.8 * Z_nominal is assumed, the least that IEC 60268
  allows, and without a Z_max 5 * Z_nominal.

Current:

* I = sqrt(P_rms / Z_min), only judged if the power is given.
* COPPER_AMPACITY_A holds conservative limits chosen for this engine, far below the usual chassis wiring ratings (55 A
  for 10 AWG and 16 A for 18 AWG). For 14, 12 and 10 AWG copper they are the 15, 20 and 30 A to which NEC 240.4(D)
  limits the overcurrent protection. All others, which are 16 to 22 AWG copper and every CCA value, are chosen here and
  are not a code rating. CCA_AMPACITY_A is at most sqrt(0.63) of copper, for the same heat. Above 30 C both are
  multiplied with sqrt((75 - T) / 45), for insulation rated for 75 C. Below 30 C nothing is added. Neither table
  replaces the rating of the cable or the local code.

Verdicts, from values that are not rounded; meeting a limit exactly is within it:

* Loss at Z_min: above 0.5 dB (0.25 dB with the target ``reference``) WARN, above 1.0 dB FAIL.
* DF_eff: below 20 WARN, below 10 FAIL.
* Ripple: above 0.25 dB WARN, above 0.5 dB FAIL.
* Current: above the ampacity FAIL.
* The verdict is the worst of these. A recommended gauge is the thinnest that is PASS in all of them; if none is, the
  verdict of ``recommend`` is FAIL. The verdict of ``compare`` is that of its best wire.

A longer run, a hotter one, a lower Z_min, or a whole impedance curve scaled down never gets a thinner recommendation.
Lowering Z_nominal alone at a fixed damping factor describes a better amplifier (a lower R_amp), so give
``amp_output_ohm`` to compare speakers on the same amplifier.

Safety: EQ only cuts, the limiter is from -12.0 to -0.1 dBFS, sweeps are at most -12.0 dBFS, identify tones at most
-20.0 dBFS, the high-pass of a bi-amped tweeter is at least 800 Hz, the alignment delay is 0 to 20 ms and playback at most
240 min. These fields are optional and change no number here, but a value outside is refused as invalid.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. Only ``--input`` reads a
file. Exit status of the command: 0 pass or warn, 1 fail, 2 invalid input, also if the reader of the output leaves early.
It is 2 as well if the output cannot be written, for example to a full disk.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys

SCHEMA_VERSION = 1
KIND = 'speaker_wire'
FT_PER_M = 1 / 0.3048
REFERENCE_C = 20.0

AWGS = (10, 12, 14, 16, 18, 20, 22)
COPPER_OHM_PER_1000FT = {10: 0.9989, 12: 1.588, 14: 2.525, 16: 4.016, 18: 6.385, 20: 10.15, 22: 16.14}
COPPER_RHO_OHM_M = 1.7241e-8
CCA_CONDUCTIVITY = 0.63
MATERIALS = {'copper': 'copper', 'ofhc': 'copper', 'etp': 'copper', 'cca': 'cca'}
ALPHAS = {'copper': 0.00393, 'cca': 0.00403}
COPPER_AMPACITY_A = {10: 30.0, 12: 20.0, 14: 15.0, 16: 10.0, 18: 7.0, 20: 5.0, 22: 3.0}
CCA_AMPACITY_A = {10: 23.0, 12: 15.0, 14: 10.0, 16: 7.5, 18: 5.5, 20: 3.9, 22: 2.3}
AMPACITY_BASE_C, INSULATION_C = 30.0, 75.0
AMPACITY_BASIS = ('Conservative values chosen for this engine. Copper 14, 12 and 10 AWG equal the overcurrent limits of NEC '
                  '240.4(D); all others are not a code rating.')

VERDICTS = ('PASS', 'WARN', 'FAIL')
TARGETS = {'standard': 0.5, 'reference': 0.25}      # the loss in dB above which there is a warning
FAIL_LOSS_DB = 1.0
WARN_DF, FAIL_DF = 20.0, 10.0
WARN_RIPPLE_DB, FAIL_RIPPLE_DB = 0.25, 0.5
TOLERANCE = 1e-9                                    # so that float noise does not decide right on a limit

ASSUMED_Z_MIN, ASSUMED_Z_MAX = 0.8, 5.0             # of the nominal impedance
DEFAULTS = {'material': 'copper', 'connector_ohm': 0.01, 'ambient_c': 20.0, 'target': 'standard'}
DEFAULT_AMP_DF = 100.0

# The smallest and the largest value of each number, both allowed, and the unit. Those in ABOVE must exceed the smallest.
LIMITS = {
    'length_ft': (0.0, 5000.0, 'ft'), 'length_m': (0.0, 1524.0, 'm'), 'nominal_ohm': (0.5, 1000.0, 'ohm'),
    'z_min_ohm': (0.4, 1000.0, 'ohm'), 'z_max_ohm': (0.5, 10000.0, 'ohm'),
    'amp_damping_factor': (0.1, 100000.0, ''), 'amp_output_ohm': (0.0, 100.0, 'ohm'),
    'connector_ohm': (0.0, 10.0, 'ohm'), 'ambient_c': (-20.0, 60.0, 'C'), 'power_w': (0.0, 20000.0, 'W')}
SAFETY_LIMITS = {
    'eq_gain_db': (-120.0, 0.0, 'dB'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'sweep_dbfs': (-120.0, -12.0, 'dBFS'),
    'identify_dbfs': (-120.0, -20.0, 'dBFS'), 'tweeter_hpf_hz': (800.0, 40000.0, 'Hz'),
    'sub_delay_ms': (0.0, 20.0, 'ms'), 'playback_minutes': (0.0, 240.0, 'min')}
MATH_LIMITS = {'load_ohm': (0.0, 10000.0, 'ohm'), 'source_ohm': (0.0, 100000.0, 'ohm')}
ABOVE = ('length_ft', 'length_m', 'power_w', 'playback_minutes', 'load_ohm')
NUMBERS = {**LIMITS, **SAFETY_LIMITS}
FIELDS = ('label', 'awg', 'material', 'target', *NUMBERS)
EITHER = (('length_ft', 'length_m'), ('amp_damping_factor', 'amp_output_ohm'))

MAX_INPUT_BYTES = 65536
MAX_DEPTH = 8
MAX_RUNS = 64

PRESETS = {
    'short-bench-14awg-copper': {
        'description': '8 ohm bookshelf speaker on the workbench, 6 ft of 14 AWG',
        'runs': ({'length_ft': 6.0, 'awg': 14, 'material': 'copper', 'nominal_ohm': 8.0, 'z_min_ohm': 5.5,
                  'z_max_ohm': 28.0, 'amp_damping_factor': 200.0, 'power_w': 50.0},)},
    'rafter-run-50ft-12awg-copper': {
        'description': '8 ohm main speaker over the rafters, 50 ft of 12 AWG',
        'runs': ({'length_ft': 50.0, 'awg': 12, 'material': 'copper', 'nominal_ohm': 8.0, 'z_min_ohm': 6.2,
                  'z_max_ohm': 30.0, 'amp_damping_factor': 200.0, 'power_w': 100.0},)},
    'rafter-run-50ft-16awg-cca-warn': {
        'description': 'sealed 8 ohm speaker with a flat impedance over the rafters, 50 ft of cheap 16 AWG CCA',
        'runs': ({'length_ft': 50.0, 'awg': 16, 'material': 'cca', 'nominal_ohm': 8.0, 'z_min_ohm': 7.0,
                  'z_max_ohm': 14.0, 'amp_damping_factor': 200.0, 'power_w': 60.0},)},
    'driveway-90ft-4ohm-18awg-fail': {
        'description': '4 ohm speaker out on the driveway, 90 ft of 18 AWG',
        'runs': ({'length_ft': 90.0, 'awg': 18, 'material': 'copper', 'nominal_ohm': 4.0, 'z_min_ohm': 3.2,
                  'z_max_ohm': 24.0, 'amp_damping_factor': 100.0, 'power_w': 75.0},)},
    'passive-subwoofer-40ft-10awg': {
        'description': 'passive 4 ohm subwoofer with 500 W, 40 ft of 10 AWG',
        'runs': ({'length_ft': 40.0, 'awg': 10, 'material': 'copper', 'nominal_ohm': 4.0, 'z_min_ohm': 3.4,
                  'z_max_ohm': 20.0, 'amp_damping_factor': 400.0, 'power_w': 500.0},)},
    'biamp-tweeter-vs-woofer-split': {
        'description': 'bi-amped speaker, 25 ft: 12 AWG for the 4 ohm woofer, 16 AWG for the 8 ohm tweeter',
        'runs': ({'label': 'woofer', 'length_ft': 25.0, 'awg': 12, 'material': 'copper', 'nominal_ohm': 4.0,
                  'z_min_ohm': 3.6, 'z_max_ohm': 22.0, 'amp_damping_factor': 200.0, 'power_w': 150.0},
                 {'label': 'tweeter', 'length_ft': 25.0, 'awg': 16, 'material': 'copper', 'nominal_ohm': 8.0,
                  'z_min_ohm': 6.0, 'z_max_ohm': 14.0, 'amp_damping_factor': 200.0, 'power_w': 30.0,
                  'tweeter_hpf_hz': 2000.0, 'limiter_dbfs': -6.0})},
    'hot-attic-55c-derating': {
        'description': '8 ohm speaker through a summer attic at 55 C, 30 ft of 14 AWG',
        'runs': ({'length_ft': 30.0, 'awg': 14, 'material': 'copper', 'nominal_ohm': 8.0, 'z_min_ohm': 6.4,
                  'z_max_ohm': 28.0, 'amp_damping_factor': 200.0, 'ambient_c': 55.0, 'power_w': 100.0},)},
    'overcurrent-ampacity-fail': {
        'description': '4 ohm subwoofer with 1000 W on 6 ft of 18 AWG: hardly any loss, but far too much current',
        'runs': ({'length_ft': 6.0, 'awg': 18, 'material': 'copper', 'nominal_ohm': 4.0, 'z_min_ohm': 3.2,
                  'z_max_ohm': 20.0, 'amp_damping_factor': 400.0, 'power_w': 1000.0},)},
}

EXPLANATION = (
    'The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not '
    'flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.',
    'A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the '
    'grip (damping factor) that stops the cone.',
    'The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple '
    'cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The '
               'local electrical code decides on wire inside walls and ceilings.')


class SpeakerWireDampingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SpeakerWireDampingError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                           # an int that is too large for a float
        return False


def _number(value, name):
    low, high, unit = NUMBERS.get(name) or MATH_LIMITS[name]
    above = name in ABOVE
    if not _is_finite(value) or not low <= value <= high or (above and value == low):
        bounds = f'above {low:.10g} and up to {high:.10g}' if above else f'from {low:.10g} to {high:.10g}'
        raise SpeakerWireDampingError(f'{name}: must be a finite number {bounds} {unit}'.rstrip())
    return float(value) + 0.0                       # no -0.0


def _finite(value, name):
    """A value to judge. A NaN is neither above nor below a limit and would pass."""
    if not _is_finite(value):
        raise SpeakerWireDampingError(f'{name}: must be a finite number')
    return value


def _awg(value):
    if type(value) is not int or value not in AWGS:
        raise SpeakerWireDampingError(f"awg: must be one of {', '.join(map(str, AWGS))}")
    return value


def _material(value):
    if type(value) is not str or value.lower() not in MATERIALS:
        raise SpeakerWireDampingError(f"material: must be one of {', '.join(MATERIALS)}")
    return value.lower()


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise SpeakerWireDampingError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _label(value):
    if type(value) is not str or not 0 < len(value) <= 60 or not (value.isascii() and value.isprintable()):
        raise SpeakerWireDampingError('label: must be 1 to 60 printable ASCII characters')
    return value


def _setup(values, wire):
    """The checked fields with the defaults, and the names of those that are assumed. ``wire``: whether awg is needed."""
    setup = {}
    for name in FIELDS:
        value = values.get(name)
        if value is None:
            continue
        if name in NUMBERS:
            setup[name] = _number(value, name)
        elif name == 'awg':
            setup[name] = _awg(value)
        elif name == 'material':
            setup[name] = _material(value)
        elif name == 'label':
            setup[name] = _label(value)
        else:
            setup[name] = _choice(value, name, TARGETS)
    for first, second in EITHER:
        if first in setup and second in setup:
            raise SpeakerWireDampingError(f'{second}: cannot be given together with {first}')
    missing = [name for name in ('nominal_ohm', *(('awg',) if wire else ())) if name not in setup]
    if 'length_ft' not in setup and 'length_m' not in setup:
        missing.insert(0, 'length_ft')
    if missing:
        raise SpeakerWireDampingError(f'{missing[0]}: is required without a preset', 'missing_field')
    defaults = dict(DEFAULTS, z_min_ohm=ASSUMED_Z_MIN * setup['nominal_ohm'],
                    z_max_ohm=ASSUMED_Z_MAX * setup['nominal_ohm'])
    if 'amp_output_ohm' not in setup:
        defaults['amp_damping_factor'] = DEFAULT_AMP_DF
    if not wire:
        setup.pop('awg', None)
        setup.pop('material', None)
        del defaults['material']
    assumed = [name for name in defaults if name not in setup]
    setup = {**defaults, **setup}
    for name in ('nominal_ohm', 'z_max_ohm'):
        if setup['z_min_ohm'] > setup[name]:
            raise SpeakerWireDampingError(f"z_min_ohm: must not be above {name} ({setup['z_min_ohm']:g} and "
                                          f'{setup[name]:g} ohm)')
    return {name: setup[name] for name in FIELDS if name in setup}, assumed


# ---- wire ----------------------------------------------------------------------------------------
def awg_diameter_mm(awg):
    """0.127 * 92^((36 - AWG) / 39) mm."""
    return 0.127 * 92 ** ((36 - _awg(awg)) / 39)


def awg_area_mm2(awg):
    """The cross section of the conductor in mm^2."""
    return math.pi * awg_diameter_mm(awg) ** 2 / 4


def resistance_per_1000ft(awg, material='copper', ambient_c=REFERENCE_C):
    """The DC resistance of one conductor in ohm per 1000 ft at this temperature."""
    value = COPPER_OHM_PER_1000FT[_awg(awg)]
    if MATERIALS[_material(material)] == 'cca':
        value /= CCA_CONDUCTIVITY
    return value * temperature_factor(ambient_c, material)


def resistance_per_m(awg, material='copper', ambient_c=REFERENCE_C):
    """The DC resistance of one conductor in ohm per m at this temperature."""
    return resistance_per_1000ft(awg, material, ambient_c) / 304.8


def temperature_factor(ambient_c, material='copper'):
    """R(T) / R_20 = 1 + alpha * (T - 20)."""
    return 1 + ALPHAS[MATERIALS[_material(material)]] * (_number(ambient_c, 'ambient_c') - REFERENCE_C)


def loop_resistance(length_ft, awg, material='copper', ambient_c=REFERENCE_C, connector_ohm=0.0):
    """There and back, with the connectors, in ohm. ``length_ft`` is one way."""
    return (2 * _number(length_ft, 'length_ft') / 1000 * resistance_per_1000ft(awg, material, ambient_c)
            + _number(connector_ohm, 'connector_ohm'))


def ampacity(awg, material='copper', ambient_c=REFERENCE_C):
    """The allowed RMS current in A; less above 30 C."""
    table = CCA_AMPACITY_A if MATERIALS[_material(material)] == 'cca' else COPPER_AMPACITY_A
    ambient = max(AMPACITY_BASE_C, _number(ambient_c, 'ambient_c'))
    return table[_awg(awg)] * math.sqrt((INSULATION_C - ambient) / (INSULATION_C - AMPACITY_BASE_C))


# ---- speaker and amplifier -----------------------------------------------------------------------
def insertion_loss_db(load_ohm, source_ohm):
    """20 log10((Z + R_s) / Z), a positive number."""
    return 20 * math.log10(1 + _number(source_ohm, 'source_ohm') / _number(load_ohm, 'load_ohm'))


def power_lost_pct(load_ohm, loop_ohm):
    """The percentage of the power into the cable that heats it: 100 * R_loop / (Z + R_loop)."""
    loop = _number(loop_ohm, 'source_ohm')
    return 100 * loop / (_number(load_ohm, 'load_ohm') + loop)


def amp_output_resistance(nominal_ohm, amp_damping_factor):
    """Z_nominal / damping factor of the amplifier, in ohm."""
    return _number(nominal_ohm, 'nominal_ohm') / _number(amp_damping_factor, 'amp_damping_factor')


def effective_damping_factor(nominal_ohm, amp_ohm, loop_ohm):
    """Z_nominal / (R_amp + R_loop); None if both are zero, or less than 1e-9 ohm."""
    total = _number(amp_ohm, 'source_ohm') + _number(loop_ohm, 'source_ohm')
    return _number(nominal_ohm, 'nominal_ohm') / total if total > TOLERANCE else None


def ripple_db(z_min_ohm, z_max_ohm, source_ohm):
    """The peak-to-peak variation of the level in dB between Z_min and Z_max."""
    low, high = _number(z_min_ohm, 'z_min_ohm'), _number(z_max_ohm, 'z_max_ohm')
    if low > high:
        raise SpeakerWireDampingError('z_min_ohm: must not be above z_max_ohm')
    source = _number(source_ohm, 'source_ohm')
    return 20 * math.log10((high / (high + source)) / (low / (low + source))) + 0.0


def rms_current(power_w, z_min_ohm):
    """sqrt(P_rms / Z_min) in A."""
    return math.sqrt(_number(power_w, 'power_w') / _number(z_min_ohm, 'z_min_ohm'))


# ---- verdicts ------------------------------------------------------------------------------------
def _worst(verdicts):
    return max(verdicts, key=VERDICTS.index)


def _above(value, warn, fail):
    return 'FAIL' if value > fail + TOLERANCE else 'WARN' if value > warn + TOLERANCE else 'PASS'


def loss_verdict(loss_db, target='standard'):
    """Above 0.5 dB (reference: 0.25 dB) WARN, above 1.0 dB FAIL."""
    return _above(_finite(loss_db, 'loss_db'), TARGETS[_choice(target, 'target', TARGETS)], FAIL_LOSS_DB)


def damping_verdict(damping_factor):
    """Below 20 WARN, below 10 FAIL. None is a source without any resistance."""
    if damping_factor is None:
        return 'PASS'
    return _above(-_finite(damping_factor, 'damping_factor'), -WARN_DF, -FAIL_DF)


def ripple_verdict(value_db):
    """Above 0.25 dB WARN, above 0.5 dB FAIL."""
    return _above(_finite(value_db, 'ripple_db'), WARN_RIPPLE_DB, FAIL_RIPPLE_DB)


def current_verdict(current_a, ampacity_a):
    """Above the ampacity FAIL."""
    limit = _finite(ampacity_a, 'ampacity_a')
    return _above(_finite(current_a, 'current_a'), limit, limit)


def thresholds():
    """All tables and limits as plain JSON."""
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND + '_thresholds',
        'loss_db': {'judged_at': 'z_min_ohm', 'warn_above': dict(TARGETS), 'fail_above': FAIL_LOSS_DB},
        'effective_damping_factor': {'warn_below': WARN_DF, 'fail_below': FAIL_DF},
        'ripple_db': {'warn_above': WARN_RIPPLE_DB, 'fail_above': FAIL_RIPPLE_DB},
        'current_a': {'fail_above': 'ampacity_a', 'derated_above_c': AMPACITY_BASE_C, 'insulation_c': INSULATION_C,
                      'basis': AMPACITY_BASIS},
        'wires': [{'awg': awg, 'diameter_mm': _tidy(awg_diameter_mm(awg)), 'area_mm2': _tidy(awg_area_mm2(awg)),
                   **{f'{name}_ohm_per_1000ft': _tidy(resistance_per_1000ft(awg, name)) for name in ALPHAS},
                   **{f'{name}_ohm_per_m': _tidy(resistance_per_m(awg, name), 9) for name in ALPHAS},
                   **{f'{name}_ampacity_a': ampacity(awg, name) for name in ALPHAS}} for awg in AWGS],
        'alpha_per_c': dict(ALPHAS),
        'input_limits': {name: {'min': low, 'max': high, 'unit': unit, 'min_allowed': name not in ABOVE}
                         for name, (low, high, unit) in LIMITS.items()},
        'safety_limits': {name: {'min': low, 'max': high, 'unit': unit, 'min_allowed': name not in ABOVE}
                          for name, (low, high, unit) in SAFETY_LIMITS.items()}}


# ---- reports -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0 if type(value) is float else value


def _length_ft(setup):
    return setup['length_ft'] if 'length_ft' in setup else setup['length_m'] * FT_PER_M


def _amp_ohm(setup):
    if 'amp_output_ohm' in setup:
        return setup['amp_output_ohm']
    return amp_output_resistance(setup['nominal_ohm'], setup['amp_damping_factor'])


def _wire_ohm(setup, awg, material):
    """There and back without the connectors. The length can be a hair over its limit after the conversion from m."""
    return 2 * _length_ft(setup) / 1000 * resistance_per_1000ft(awg, material, setup['ambient_c'])


def _measure(setup, loop):
    """The numbers that depend on the loop, and their verdicts."""
    amp = _amp_ohm(setup)
    source, low, high, nominal = amp + loop, setup['z_min_ohm'], setup['z_max_ohm'], setup['nominal_ohm']
    result = {'loop_ohm': loop, 'amp_output_ohm': amp, 'source_ohm': source,
              'loss_z_min_db': insertion_loss_db(low, source), 'loss_nominal_db': insertion_loss_db(nominal, source),
              'loss_z_max_db': insertion_loss_db(high, source), 'cable_only_loss_z_min_db': insertion_loss_db(low, loop),
              'power_lost_pct': power_lost_pct(low, loop),
              'effective_damping_factor': effective_damping_factor(nominal, amp, loop),
              'ripple_db': ripple_db(low, high, source)}
    checks = {'loss': loss_verdict(result['loss_z_min_db'], setup['target']),
              'damping': damping_verdict(result['effective_damping_factor']),
              'ripple': ripple_verdict(result['ripple_db'])}
    return result, checks


def _evaluate(setup, awg, material):
    """The exact numbers and the verdict of each check for one wire."""
    result, checks = _measure(setup, _wire_ohm(setup, awg, material) + setup['connector_ohm'])
    result['ampacity_a'] = ampacity(awg, material, setup['ambient_c'])
    result['current_a'] = None
    if 'power_w' in setup:
        result['current_a'] = rms_current(setup['power_w'], setup['z_min_ohm'])
        checks['current'] = current_verdict(result['current_a'], result['ampacity_a'])
    return result, checks


def _thinnest(setup, material):
    """The thinnest gauge that passes every check, and the checks that rule out the next thinner one (or all)."""
    missed = []
    for awg in reversed(AWGS):
        checks = _evaluate(setup, awg, material)[1]
        if _worst(checks.values()) == 'PASS':
            return awg, missed
        missed = [name for name, verdict in checks.items() if verdict != 'PASS']
    return None, missed


def _head(name, verdict, setup, assumed, preset):
    return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_{name}', 'applied': False, 'live_sound_changed': False,
            'ok': verdict != 'FAIL', 'verdict': verdict, 'preset': preset, 'label': setup.get('label'), 'inputs': setup,
            'assumed': assumed}


def _wire_free_limits(setup):
    """The checks that even a wire without resistance would not pass, because of the amplifier and the connectors."""
    return [name for name, verdict in _measure(setup, setup['connector_ohm'])[1].items() if verdict != 'PASS']


def _advice(setup):
    copper, cca = _thinnest(setup, 'copper')[0], _thinnest(setup, 'cca')[0]
    if copper is not None:
        text = f'Use {copper} AWG copper or thicker'
        return [text + (f', or {cca} AWG CCA or thicker.' if cca is not None else '. No CCA gauge is thick enough.')]
    texts, blocked = [], _wire_free_limits(setup)
    if _evaluate(setup, AWGS[0], 'copper')[1].get('current') == 'FAIL':     # which no shorter run would change
        texts.append(f'The current is too much even for {AWGS[0]} AWG copper. Use less power, a speaker of higher '
                     'impedance, or a cooler place for the wire.')
    if blocked:
        texts.append(f"No wire can meet the limit for {', '.join(blocked)}: the output resistance of the amplifier and "
                     'the connectors are already too much. Improve those first.')
    if texts:
        return texts
    return ['No gauge from 10 to 22 AWG is good enough. Shorten the run, for example with the amplifier next to the '
            'speaker, or use a speaker of higher impedance.']


def _findings(setup, result, checks):
    df = result['effective_damping_factor']
    texts = {
        'loss': f"{result['loss_z_min_db']:.2f} dB are lost at the minimum impedance of {setup['z_min_ohm']:g} ohm "
                f"(limit {TARGETS[setup['target']]:g} dB), and {result['power_lost_pct']:.1f} % of the power heats the "
                'cable.',
        'damping': f"The damping factor at the speaker is {'unlimited' if df is None else format(df, '.1f')} "
                   f'(limit {WARN_DF:g}).',
        'ripple': f"The level follows the impedance from {setup['z_min_ohm']:g} to {setup['z_max_ohm']:g} ohm by "
                  f"{result['ripple_db']:.2f} dB (limit {WARN_RIPPLE_DB:g} dB).",
        'current': f"{result['current_a'] or 0:.1f} A RMS of {result['ampacity_a']:.1f} A allowed."}
    return [{'check': name, 'verdict': verdict, 'message': texts[name]} for name, verdict in checks.items()]


def _analyze_run(values, preset):
    setup, assumed = _setup(values, True)
    wire = MATERIALS[setup['material']]
    result, checks = _evaluate(setup, setup['awg'], wire)
    verdict = _worst(checks.values())
    length = _length_ft(setup)
    advice = [] if verdict == 'PASS' else _advice(setup)
    if checks.get('current') == 'FAIL':
        advice.insert(0, 'Do not use this wire at this power: it can overheat.')
    results = {'length_ft': length, 'length_m': length / FT_PER_M, 'conductor': wire,
               'ohm_per_1000ft_20c': resistance_per_1000ft(setup['awg'], wire),
               'ohm_per_1000ft': resistance_per_1000ft(setup['awg'], wire, setup['ambient_c']),
               'temperature_factor': temperature_factor(setup['ambient_c'], wire),
               'wire_ohm': _wire_ohm(setup, setup['awg'], wire), **result}
    return {**_head('analysis', verdict, setup, assumed, preset),
            'results': {name: _tidy(value) for name, value in results.items()},
            'findings': _findings(setup, result, checks), 'recommendations': advice,
            'not_judged': [] if 'power_w' in setup else ['current: power_w is not given.'],
            'explanation': list(EXPLANATION), 'safety_note': SAFETY_NOTE}


def _row(setup, awg, material):
    result, checks = _evaluate(setup, awg, material)
    return {'awg': awg, 'material': material, 'verdict': _worst(checks.values()),
            **{name: _tidy(result[name]) for name in ('loop_ohm', 'loss_z_min_db', 'power_lost_pct',
                                                      'effective_damping_factor', 'ripple_db', 'current_a',
                                                      'ampacity_a')},
            'missed': [name for name, verdict in checks.items() if verdict != 'PASS']}


def _recommend_run(values, preset):
    setup, assumed = _setup(values, False)
    found = {}
    for material in ALPHAS:
        awg, missed = _thinnest(setup, material)
        found[material] = {'awg': awg, 'verdict': 'FAIL' if awg is None else 'PASS',
                           'thinner_misses': missed, 'wire': _row(setup, AWGS[0] if awg is None else awg, material)}
    verdict = min((item['verdict'] for item in found.values()), key=VERDICTS.index)
    return {**_head('recommendation', verdict, setup, assumed, preset),
            'criteria': {'max_loss_db': TARGETS[setup['target']], 'min_effective_damping_factor': WARN_DF,
                         'max_ripple_db': WARN_RIPPLE_DB, 'current_within_ampacity': 'power_w' in setup},
            'recommended': found, 'recommendations': _advice(setup),
            'not_judged': [] if 'power_w' in setup else ['current: power_w is not given.'],
            'explanation': list(EXPLANATION), 'safety_note': SAFETY_NOTE}


def _compare_run(values, preset):
    setup, assumed = _setup(values, False)
    rows = [_row(setup, awg, material) for material in ALPHAS for awg in AWGS]
    verdict = min((row['verdict'] for row in rows), key=VERDICTS.index)
    return {**_head('comparison', verdict, setup, assumed, preset), 'wires': rows, 'recommendations': _advice(setup),
            'not_judged': [] if 'power_w' in setup else ['current: power_w is not given.'],
            'explanation': list(EXPLANATION), 'safety_note': SAFETY_NOTE}


_ACTIONS = {'analyze': (_analyze_run, 'analysis'), 'recommend': (_recommend_run, 'recommendation'),
            'compare': (_compare_run, 'comparison')}


# ---- requests ------------------------------------------------------------------------------------
def _known(values, allowed=FIELDS):
    for name in values:
        if name not in allowed:
            raise SpeakerWireDampingError(f'{ascii(name)[:60]}: is not a known field', 'unknown_field')


def _merge(base, stated):
    """The stated values over the others. One of two exclusive fields also replaces the other."""
    stated = {name: value for name, value in stated.items() if value is not None}
    dropped = {name for pair in EITHER for name in pair if any(other in stated for other in pair)}
    return {**{name: value for name, value in base.items() if name not in dropped}, **stated}


def _runs(request):
    """(preset, values) of every run of a request, which has fields and either ``preset``, ``runs`` or none of them."""
    if type(request) is not dict:
        raise SpeakerWireDampingError('input: must be a JSON object')
    _known(request, ('preset', 'runs', *FIELDS))
    shared = {name: value for name, value in request.items() if name in FIELDS}
    preset, runs = request.get('preset'), request.get('runs')
    if preset is not None and runs is not None:
        raise SpeakerWireDampingError('runs: cannot be given together with preset')
    if preset is not None:
        runs = PRESETS[_choice(preset, 'preset', PRESETS)]['runs']
    elif runs is None:
        runs = [{}]
    elif type(runs) not in (list, tuple) or not 0 < len(runs) <= MAX_RUNS or any(type(run) is not dict for run in runs):
        raise SpeakerWireDampingError(f'runs: must be a list of 1 to {MAX_RUNS} objects')
    for run in runs:
        _known(run)
    # What a run of the caller states is more specific than the shared fields; a preset is only the starting point.
    return [(preset, _merge(shared, run) if preset is None else _merge(run, shared)) for run in runs]


def _report(action, runs, many=False):
    function, name = _ACTIONS[action]
    reports = [function(values, preset) for preset, values in runs]
    if len(reports) == 1 and not many:
        return reports[0]
    verdict = _worst(item['verdict'] for item in reports)
    return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_{name}_set', 'applied': False,
            'live_sound_changed': False, 'ok': verdict != 'FAIL', 'verdict': verdict, 'reports': reports}


def analyze(preset=None, **values):
    """Judge a run of wire. A preset or ``runs`` with several runs gives a set with ``reports`` and the worst verdict."""
    return _report('analyze', _runs({'preset': preset, **values}))


def recommend(preset=None, **values):
    """The thinnest gauge of copper and of CCA that passes every check. ``awg`` and ``material`` are ignored."""
    return _report('recommend', _runs({'preset': preset, **values}))


def compare(preset=None, **values):
    """Every gauge of copper and of CCA for the same run. ``awg`` and ``material`` are ignored."""
    return _report('compare', _runs({'preset': preset, **values}))


def list_presets():
    """The description and the runs of all presets by name, as a copy."""
    return {name: {'description': item['description'], 'runs': copy.deepcopy(list(item['runs']))}
            for name, item in PRESETS.items()}


# ---- JSON input ----------------------------------------------------------------------------------
def _refuse_input(reason):
    raise SpeakerWireDampingError(f'input: {reason}', 'invalid_input')


def _check_depth(text):
    """Refuse deep nesting before the parser, which is recursive, sees it."""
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
            if depth > MAX_DEPTH:
                _refuse_input(f'must not be nested deeper than {MAX_DEPTH} levels')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    found = {}
    for name, value in pairs:
        if name in found:
            _refuse_input(f'has the key {ascii(name)[:60]} twice')
        found[name] = value
    return found


def parse_request(data):
    """The request in these bytes of JSON, with the limits on size and depth and without keys that are there twice."""
    if len(data) > MAX_INPUT_BYTES:
        _refuse_input(f'must not have more than {MAX_INPUT_BYTES} bytes')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        return json.loads(text, object_pairs_hook=_unique,
                          parse_constant=lambda name: _refuse_input(f'{name} is not a finite number'))
    except SpeakerWireDampingError:
        raise
    except (ValueError, RecursionError):            # also bad UTF-8 and an int with thousands of digits
        _refuse_input('is not valid JSON')


def _read_request(path):
    try:
        if path == '-':
            if sys.stdin is None:
                _refuse_input('there is no standard input')
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        _refuse_input(f"cannot be read ({error.strerror or 'input error'})")
    except ValueError:                              # a NUL in the path
        _refuse_input('is not a valid file name')
    return parse_request(data)


# ---- command line --------------------------------------------------------------------------------
def _write(text, stream):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, file=stream, flush=True)        # to sys.stdout if the stream is None, which does nothing if closed
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not isinstance(error, BrokenPipeError) and stream is not sys.stderr:     # such as a full disk
            _complain(f"output: cannot be written ({error.strerror or 'output error'})")
            sys.exit(2)


def _emit(text):
    if sys.stdout is not None:
        _write(text, sys.stdout)


def _complain(message):
    if sys.stderr is not None:                      # an argument can have escape sequences for the terminal
        text = ' '.join(message.split())
        _write('error: ' + ''.join(char if char.isprintable() else '?' for char in text), sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(message)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_HELP = {
    'label': 'a name for the run', 'awg': f"wire gauge: {', '.join(map(str, AWGS))}",
    'material': 'copper, ofhc, etp or cca, in any case (default copper)',
    'target': 'loss that is accepted: standard 0.5 dB (default) or reference 0.25 dB',
    'length_ft': 'length one way in feet', 'length_m': 'length one way in meters, instead of --length-ft',
    'nominal_ohm': 'nominal impedance of the speaker', 'z_min_ohm': 'its lowest impedance (default 0.8 of nominal)',
    'z_max_ohm': 'its highest impedance, at the bass resonance (default 5 times nominal)',
    'amp_damping_factor': 'damping factor of the amplifier at the nominal impedance (default 100)',
    'amp_output_ohm': 'output resistance of the amplifier, instead of --amp-damping-factor',
    'connector_ohm': 'resistance of all contacts together (default 0.01)',
    'ambient_c': 'temperature around the wire, -20 to 60 (default 20)', 'power_w': 'RMS power, for the current check',
    'eq_gain_db': 'highest EQ gain, at most 0', 'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1',
    'sweep_dbfs': 'level of measurement sweeps, at most -12', 'identify_dbfs': 'level of identify tones, at most -20',
    'tweeter_hpf_hz': 'high-pass of a bi-amped tweeter, at least 800',
    'sub_delay_ms': 'alignment delay of the subwoofer, 0 to 20', 'playback_minutes': 'length of playback, at most 240'}


def _parser():
    epilog = 'Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.'
    parser = _Parser(prog='python3 -m garage_audio.speaker_wire_damping_engine', allow_abbrev=False, epilog=epilog,
                     description='Calculate loss, damping factor, response ripple and current of speaker wire. '
                                 'Read-only.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for command, text in (('analyze', 'judge one wire'), ('recommend', 'find the thinnest gauge that is good enough'),
                          ('compare', 'judge every gauge for the same run')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False,
                                  epilog=epilog)
        which = sub.add_mutually_exclusive_group()
        which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        which.add_argument('--all', action='store_true', help='every preset; other options replace their values')
        which.add_argument('--input', metavar='FILE', help='JSON object with the same fields, or a list of them as '
                                                           '"runs"; - is stdin; other options replace its values')
        for name in FIELDS:
            kind = int if name == 'awg' else float if name in NUMBERS else str
            sub.add_argument('--' + name.replace('_', '-'), dest=name, type=kind,
                             metavar='NAME' if kind is str else 'N', help=_HELP[name])
        sub.add_argument('--json', action='store_true', help='print JSON')
    for command, text in (('presets', 'list the presets and their verdicts'),
                          ('thresholds', 'print the limits and the wire tables')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False)
        if command == 'presets':
            which = sub.add_mutually_exclusive_group()
            which.add_argument('--preset', metavar='NAME', help='only this one')
            which.add_argument('--all', action='store_true', help='all of them (default)')
        sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _title(report, what):
    names = ' / '.join(name for name in (report['preset'], report['label']) if name)
    return f"{what}: {report['verdict']}" + (f' ({names})' if names else '')


def _run_lines(report):
    setup = report['inputs']
    amp = (f"{setup['amp_output_ohm']:g} ohm output resistance" if 'amp_output_ohm' in setup
           else f"damping factor {setup['amp_damping_factor']:g}")
    lines = [f"  Run          {_length_ft(setup):g} ft one way at {setup['ambient_c']:g} C, connectors "
             f"{setup['connector_ohm']:g} ohm",
             f"  Speaker      {setup['nominal_ohm']:g} ohm nominal, {setup['z_min_ohm']:g} to {setup['z_max_ohm']:g} ohm"
             + (f", {setup['power_w']:g} W RMS" if 'power_w' in setup else ''), f'  Amplifier    {amp}']
    return lines + ([f"  Assumed      {', '.join(report['assumed'])}"] if report['assumed'] else [])


def _df_text(value):
    return 'unlimited' if value is None else f'{value:.1f}'


def _table(rows):
    lines = ['  AWG  material  loop ohm  loss dB  heat %         DF  ripple dB  verdict']
    return lines + [f"  {row['awg']:>3}  {row['material']:<8}  {row['loop_ohm']:>8.4f}  {row['loss_z_min_db']:>7.3f}  "
                    f"{row['power_lost_pct']:>6.2f}  {_df_text(row['effective_damping_factor']):>9}  "
                    f"{row['ripple_db']:>9.3f}  {row['verdict']}"
                    + (f" ({', '.join(row['missed'])})" if row['missed'] else '') for row in rows]


def _tail_lines(report):
    lines = []
    for title, name in (('Not judged:', 'not_judged'), ('Recommendations:', 'recommendations'),
                        ('Why it matters:', 'explanation')):
        if report[name]:
            lines += [title, *(f'  - {text}' for text in report[name])]
    return [*lines, report['safety_note']]


def _analysis_text(report):
    setup, result = report['inputs'], report['results']
    lines = [_title(report, 'Speaker wire'), *_run_lines(report),
             f"  Wire         {setup['awg']} AWG {setup['material']}, {result['ohm_per_1000ft']:.4g} ohm per 1000 ft "
             f"({result['temperature_factor']:.3f} of 20 C)",
             f"  Resistance   loop {result['loop_ohm']:.4f} ohm, with the amplifier {result['source_ohm']:.4f} ohm",
             f"  Loss         {result['loss_z_min_db']:.3f} dB at Z min, {result['loss_nominal_db']:.3f} dB nominal, "
             f"{result['loss_z_max_db']:.3f} dB at Z max",
             f"  Power lost   {result['power_lost_pct']:.2f} % at Z min",
             f"  Damping      {_df_text(result['effective_damping_factor'])} at the speaker",
             f"  Ripple       {result['ripple_db']:.3f} dB peak to peak"]
    if result['current_a'] is not None:
        lines.append(f"  Current      {result['current_a']:.2f} A RMS, {result['ampacity_a']:.2f} A allowed")
    lines += ['Checks:', *(f"  [{item['verdict']}] {item['check']}: {item['message']}" for item in report['findings'])]
    return '\n'.join(lines + _tail_lines(report))


def _recommendation_text(report):
    limits = report['criteria']
    lines = [_title(report, 'Speaker wire recommendation'), *_run_lines(report),
             f"  Criteria     loss <= {limits['max_loss_db']:g} dB, damping factor >= "
             f"{limits['min_effective_damping_factor']:g}, ripple <= {limits['max_ripple_db']:g} dB"
             + (', current within the ampacity' if limits['current_within_ampacity'] else '')]
    for material, item in report['recommended'].items():
        missed = ', '.join(item['thinner_misses'])
        text = (f'no gauge is good enough; 10 AWG misses {missed}' if item['awg'] is None
                else f"{item['awg']} AWG" + (f'; thinner misses {missed}' if missed else ''))
        lines.append(f'  {material:<11}  {text}')
    return '\n'.join(lines + _table([item['wire'] for item in report['recommended'].values()]) + _tail_lines(report))


def _comparison_text(report):
    return '\n'.join([_title(report, 'Speaker wire comparison, best wire'), *_run_lines(report),
                      *_table(report['wires']), *_tail_lines(report)])


_TEXTS = {'analyze': _analysis_text, 'recommend': _recommendation_text, 'compare': _comparison_text}


def _set_text(action, report):
    if 'reports' not in report:
        return _TEXTS[action](report)
    lines = ['\n\n'.join(map(_TEXTS[action], report['reports'])), '', f"Summary: {report['verdict']}"]
    for number, item in enumerate(report['reports'], 1):
        names = ' / '.join(name for name in (item['preset'], item['label']) if name)
        lines.append(f"  {item['verdict']}  {names or f'run {number}'}")
    return '\n'.join(lines)


def _preset_list(name):
    chosen = PRESETS if name is None else (_choice(name, 'preset', PRESETS),)
    presets = list_presets()
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets',
            'presets': [{'name': item, 'verdict': analyze(item)['verdict'], **presets[item]} for item in chosen]}


def _thresholds_text(limits):
    lines = ['Verdicts:',
             f"  Loss at Z min    WARN above {TARGETS['standard']:g} dB ({TARGETS['reference']:g} dB for reference), "
             f'FAIL above {FAIL_LOSS_DB:g} dB',
             f'  Damping factor   WARN below {WARN_DF:g}, FAIL below {FAIL_DF:g}',
             f'  Ripple           WARN above {WARN_RIPPLE_DB:g} dB, FAIL above {FAIL_RIPPLE_DB:g} dB',
             f'  Current          FAIL above the ampacity, which is derated above {AMPACITY_BASE_C:g} C',
             'Wire at 20 C, one conductor:',
             '  AWG      mm     mm2  copper ohm/1000 ft  CCA ohm/1000 ft  copper A  CCA A']
    lines += [f"  {row['awg']:>3}  {row['diameter_mm']:>6.3f}  {row['area_mm2']:>6.3f}  "
              f"{row['copper_ohm_per_1000ft']:>18.4f}  {row['cca_ohm_per_1000ft']:>15.4f}  "
              f"{row['copper_ampacity_a']:>8g}  {row['cca_ampacity_a']:>5g}" for row in limits['wires']]
    lines.append(f'Ampacity: {AMPACITY_BASIS}')
    lines.append('Accepted values (outside is an error):')
    for name, item in {**limits['input_limits'], **limits['safety_limits']}.items():
        lines.append(f"  {name:<19}{'' if item['min_allowed'] else 'above '}{item['min']:g} to {item['max']:g} "
                     f"{item['unit']}".rstrip())
    return '\n'.join(lines)


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _execute(options):
    """The text to print and the exit status."""
    command, as_json = options.pop('command'), options.pop('json')
    if command == 'thresholds':
        return _dump(thresholds()) if as_json else _thresholds_text(thresholds()), 0
    if command == 'presets':
        found = _preset_list(options['preset'])
        return (_dump(found) if as_json else '\n'.join(
            f"{item['verdict']}  {item['name']:<32} {item['description']}" for item in found['presets'])), 0
    every, path, preset = (options.pop(name) for name in ('all', 'input', 'preset'))
    if every:
        runs = [run for name in PRESETS for run in _runs({'preset': name, **options})]
    elif path is not None:
        runs = [(name, _merge(values, options)) for name, values in _runs(_read_request(path))]
    else:
        runs = _runs({'preset': preset, **options})
    report = _report(command, runs, every)
    return _dump(report) if as_json else _set_text(command, report), 0 if report['ok'] else 1


def main(argv=None):
    """Run a command and print its result. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        text, status = _execute(options)
    except SpeakerWireDampingError as error:
        if as_json:
            _emit(_dump(error_payload(error)))
        _complain(error.message)
        return 2
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
