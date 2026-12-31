"""Subwoofer excursion, port noise and subsonic protection engine for garage enclosures (stdlib only).

``analyze`` judges a sealed, ported or passive-radiator subwoofer with its protection, ``sweep`` tabulates it from 10 to
120 Hz, and ``dsp_config`` builds a CamillaDSP 4.1 configuration. Each takes the fields in FIELDS as keyword arguments,
and an optional ``preset``. They return plain JSON types.

Lumped model at small signals, for a sine of frequency f, with s = f / Fs and the compliance ratio a = Vas / Vb:

* Vent: V = -(Fb^2 - Fr^2) / (Fb^2 - f^2 + j f Fb / Qb) is the air volume that the port or radiator moves, over that of
  the cone. Fb is the tuning, Qb = 7 stands for all losses of the box, and Fr is the free-air resonance of a passive
  radiator (0 for a port, and for a radiator unless given, which is the worst case for the cone). Sealed: V = 0.
* Cone: G = s^2 / (1 - s^2 + j s / Qts + a (1 + V)). For a sealed box this is the 2nd-order high-pass with
  Fc = Fs sqrt(1 + a) and Qtc = Qts sqrt(1 + a). For a vented one it is of 4th order: near Fb the air in the box holds
  the cone, and far below V goes to -1, the box has no spring left and the cone is unloaded.
* X_peak = p * 2 pi * sqrt(2) / (rho0 * omega^2 * Sd) * |G|, one-way, with the RMS pressure p at 1 m in half space that
  the sensitivity gives for the power. These are the conventions of ``driver_excursion_advisor``. X goes with the square
  root of the power.
* Port air velocity (peak) = omega * Sd * X * |V| / Sp, Mach = velocity / 343 m/s. Excursion of a
  radiator = Sd * X * |V| / Srad.
* The power is that of a sine into the nominal impedance; ``amp_power_watts`` is the one at 0 dBFS.

Level: drive_dbfs + EQ cut + shelf + high-pass, then the limiter. A limiter that clips a sine lets through a fundamental
of up to 2.1 dB above its ceiling (a square wave), and this is counted. "Unprotected" is the same without the high-pass.

Verdicts, from the highest value from 10 to 120 Hz, with the protection:

* Cone, and radiator: from 80 % of Xmax WARN, above Xmax FAIL. Less than 3 dB below Xmech WARN, above Xmech FAIL.
* Port: from Mach 0.05 WARN (caution), from 0.08 WARN (chuffing), from 0.10 FAIL (port compression).
* Power: from 80 % of the rated power WARN, above it FAIL.
* Parameters: WARN if the sensitivity is more than 3 dB from the one that Fs, Vas and Qts imply.

Refused as invalid with exit status 2, never clamped and never a mere FAIL: for ported and passive-radiator boxes no
subsonic high-pass, or one below the higher of 18 Hz and 0.7 Fb; an EQ or shelf gain above 0 dB; a shelf Q above 0.7071;
a limiter outside -12.0 to -0.1 dBFS; and every other value outside LIMITS, a bool, a text, NaN or infinity for a number.
With several runs, such as ``--all``, a refused run has the verdict ``fail`` and ``refused``, and the exit status is 2.

CamillaDSP: both input channels are mixed to each output at -6.02 dB, then come the high-pass (Butterworth), the cuts,
and the Limiter as the last step of every output. There are no processors, and volume_limit is 0 dB. The configuration is
checked by the DSP linter of this repository. There is none for a verdict of FAIL.

Not covered: room gain, voice-coil heat over time, nonlinear suspension and motor, and the crossover to the main
speakers.

Read-only: nothing here opens an audio device or a network connection, plays or applies a setting. Only ``--input``
reads a file. Exit status of the command: 0 pass or warn, 1 fail, 2 invalid input, or output that cannot be written.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

from .driver_excursion_advisor import AIR_DENSITY, REFERENCE_PA, piston_area
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'subwoofer_excursion_protection'

TOLERANCE = 1e-9                                    # so that float noise does not decide right on a limit
SPEED_OF_SOUND_MPS = 343.0
BOX_LOSS_Q = 7.0                                    # the usual value for a vented box of average tightness
SWEEP_LOW_HZ, SWEEP_HIGH_HZ = 10.0, 120.0
JUDGE_POINTS_PER_OCTAVE = 96
SWEEP_POINTS_PER_OCTAVE = (1, 2, 3, 6, 12, 24, 48)

HPF_FLOOR_HZ, HPF_FLOOR_SHARE = 18.0, 0.7           # the share is of the tuning; the higher one counts
WARN_XMAX_SHARE = 0.8
WARN_XMECH_HEADROOM_DB = 3.0
CAUTION_MACH, CHUFFING_MACH, FAIL_MACH = 0.05, 0.08, 0.10
WARN_POWER_SHARE = 0.8
WARN_SENSITIVITY_DB = 3.0

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'driver_diameter_in': (4.0, 24.0, 'inch'), 'sd_cm2': (20.0, 5000.0, 'cm^2'), 'xmax_mm': (0.5, 60.0, 'mm'),
    'xmech_mm': (0.5, 100.0, 'mm'), 'fs_hz': (8.0, 100.0, 'Hz'), 'qts': (0.1, 1.5, ''),
    'vas_liters': (1.0, 2000.0, 'L'), 'enclosure_volume_liters': (3.0, 2000.0, 'L'),
    'port_tuning_hz': (10.0, 80.0, 'Hz'), 'port_area_cm2': (5.0, 5000.0, 'cm^2'),
    'radiator_sd_cm2': (20.0, 5000.0, 'cm^2'), 'radiator_xmax_mm': (0.5, 100.0, 'mm'),
    'radiator_fs_hz': (0.0, 79.0, 'Hz'), 'rated_rms_watts': (5.0, 10000.0, 'W'),
    'sensitivity_db_1w1m': (70.0, 105.0, 'dB'), 'nominal_impedance_ohm': (1.0, 16.0, 'ohm'),
    'amp_power_watts': (1.0, 10000.0, 'W'), 'drive_dbfs': (-60.0, 0.0, 'dBFS'), 'eq_freq_hz': (10.0, 200.0, 'Hz'),
    'eq_q': (0.1, 10.0, ''), 'shelf_freq_hz': (10.0, 200.0, 'Hz')}
SAFETY_LIMITS = {
    'subsonic_hpf_hz': (10.0, 80.0, 'Hz'), 'eq_gain_db': (-40.0, 0.0, 'dB'), 'shelf_gain_db': (-40.0, 0.0, 'dB'),
    'shelf_q': (0.1, 0.7071, ''), 'limiter_dbfs': (-12.0, -0.1, 'dBFS')}
NUMBERS = {**LIMITS, **SAFETY_LIMITS}
CHOICES = {'enclosure': ('sealed', 'ported', 'passive_radiator'), 'sample_format': ('S16_LE', 'S24_3_LE', 'S32_LE')}
WHOLE = {'subsonic_hpf_order': (2, 4), 'output_channels': (1, 2),
         'sample_rate_hz': (44100, 48000, 88200, 96000, 176400, 192000)}
FIELDS = ('label', 'enclosure', *NUMBERS, *WHOLE, 'sample_format')
# Without a default on purpose: the box, the driver, and the high-pass of a vented box must be stated.
DEFAULTS = {
    'drive_dbfs': 0.0, 'eq_freq_hz': 40.0, 'eq_q': 1.0, 'eq_gain_db': 0.0, 'shelf_freq_hz': 40.0, 'shelf_gain_db': 0.0,
    'shelf_q': 0.7071, 'limiter_dbfs': -1.0, 'subsonic_hpf_order': 4, 'output_channels': 1, 'sample_rate_hz': 48000,
    'sample_format': 'S32_LE'}
DRIVER_FIELDS = ('enclosure', 'xmax_mm', 'xmech_mm', 'fs_hz', 'qts', 'vas_liters', 'enclosure_volume_liters',
                 'rated_rms_watts', 'sensitivity_db_1w1m', 'nominal_impedance_ohm')
RADIATOR_FIELDS = ('radiator_sd_cm2', 'radiator_xmax_mm', 'radiator_fs_hz')
# What a box must have, and what it cannot have.
NEEDED = {'sealed': (), 'ported': ('port_tuning_hz', 'port_area_cm2'),
          'passive_radiator': ('port_tuning_hz', 'radiator_sd_cm2', 'radiator_xmax_mm')}
FOREIGN = {'sealed': ('port_tuning_hz', 'port_area_cm2', *RADIATOR_FIELDS), 'ported': RADIATOR_FIELDS,
           'passive_radiator': ('port_area_cm2',)}

UNSAFE_REASONS = {
    'eq_gain_db': 'the EQ only cuts, as a boost multiplies the excursion',
    'shelf_gain_db': 'the shelf only cuts, as a boost multiplies the excursion',
    'shelf_q': 'a shelf with a higher Q overshoots', 'limiter_dbfs': 'the limiter is mandatory in this range'}

MAX_INPUT_BYTES = 65536
MAX_DEPTH = 8
MAX_RUNS = 64
SAFETY_NOTE = 'Read-only: nothing was changed and no sound was played.'

_SHOP_SUB = {
    'enclosure': 'ported', 'driver_diameter_in': 12.0, 'sd_cm2': 480.0, 'xmax_mm': 14.0, 'xmech_mm': 22.0,
    'fs_hz': 24.0, 'qts': 0.38, 'vas_liters': 120.0, 'enclosure_volume_liters': 85.0, 'port_tuning_hz': 27.0,
    'port_area_cm2': 200.0, 'rated_rms_watts': 300.0, 'sensitivity_db_1w1m': 88.0, 'nominal_impedance_ohm': 4.0,
    'amp_power_watts': 250.0, 'subsonic_hpf_hz': 24.0, 'limiter_dbfs': -2.0}
PRESETS = {
    '10in-sealed-compact-garage': ('10 inch driver in a small sealed box under the bench.', {
        'enclosure': 'sealed', 'driver_diameter_in': 10.0, 'sd_cm2': 330.0, 'xmax_mm': 13.0, 'xmech_mm': 20.0,
        'fs_hz': 28.0, 'qts': 0.45, 'vas_liters': 45.0, 'enclosure_volume_liters': 28.0, 'rated_rms_watts': 250.0,
        'sensitivity_db_1w1m': 85.0, 'nominal_impedance_ohm': 4.0, 'amp_power_watts': 150.0, 'subsonic_hpf_hz': 18.0,
        'subsonic_hpf_order': 2, 'limiter_dbfs': -1.5}),
    '12in-ported-shop': ('12 inch ported shop subwoofer with a generous port.', _SHOP_SUB),
    '15in-ported-high-output': ('15 inch ported subwoofer for a big garage, with a low shelf cut.', {
        'enclosure': 'ported', 'driver_diameter_in': 15.0, 'sd_cm2': 820.0, 'xmax_mm': 16.0, 'xmech_mm': 26.0,
        'fs_hz': 22.0, 'qts': 0.36, 'vas_liters': 240.0, 'enclosure_volume_liters': 180.0, 'port_tuning_hz': 25.0,
        'port_area_cm2': 450.0, 'rated_rms_watts': 600.0, 'sensitivity_db_1w1m': 90.0, 'nominal_impedance_ohm': 4.0,
        'amp_power_watts': 500.0, 'subsonic_hpf_hz': 22.0, 'shelf_freq_hz': 40.0, 'shelf_gain_db': -2.0,
        'limiter_dbfs': -2.0}),
    '12in-passive-radiator': ('12 inch driver with a 15 inch passive radiator: no port noise.', {
        'enclosure': 'passive_radiator', 'driver_diameter_in': 12.0, 'sd_cm2': 480.0, 'xmax_mm': 16.0, 'xmech_mm': 25.0,
        'fs_hz': 22.0, 'qts': 0.36, 'vas_liters': 100.0, 'enclosure_volume_liters': 60.0, 'port_tuning_hz': 27.0,
        'radiator_sd_cm2': 820.0, 'radiator_xmax_mm': 25.0, 'radiator_fs_hz': 14.0, 'rated_rms_watts': 350.0,
        'sensitivity_db_1w1m': 86.5, 'nominal_impedance_ohm': 4.0, 'amp_power_watts': 300.0, 'subsonic_hpf_hz': 24.0,
        'limiter_dbfs': -2.0}),
    '12in-ported-small-port-warn': ('The shop subwoofer with a narrow slot port of 60 cm^2, which chuffs.', {
        **_SHOP_SUB, 'port_area_cm2': 60.0, 'amp_power_watts': 200.0}),
    'unsafe-ported-hpf-below-floor': ('Subsonic high-pass at 15 Hz, below the floor. It is refused.', {
        **_SHOP_SUB, 'subsonic_hpf_hz': 15.0}),
    'unsafe-ported-hpf-disabled': ('Ported box with the subsonic high-pass off. It is refused.', {
        **_SHOP_SUB, 'subsonic_hpf_hz': 0.0}),
    'unsafe-positive-eq': ('Bass boost of +6 dB at 30 Hz. It is refused.', {
        **_SHOP_SUB, 'eq_freq_hz': 30.0, 'eq_gain_db': 6.0}),
    'unsafe-shelf-q': ('Low shelf with a Q of 1.2, which overshoots. It is refused.', {
        **_SHOP_SUB, 'shelf_gain_db': -3.0, 'shelf_q': 1.2}),
    'unsafe-limiter': ('Limiter at 0 dBFS, which protects nothing. It is refused.', {
        **_SHOP_SUB, 'limiter_dbfs': 0.0})}


class SubwooferProtectionError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SubwooferProtectionError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                           # an int that is too large for a float
        return False


def _finite(value, name):
    if not _is_finite(value):
        raise SubwooferProtectionError(f'{name}: must be a finite number')
    return float(value) + 0.0


def _number(value, name):
    low, high, unit = NUMBERS[name]
    if not _is_finite(value) or not low <= value <= high:
        message = f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip()
        if _is_finite(value) and name in UNSAFE_REASONS:
            raise SubwooferProtectionError(f'{message}; {UNSAFE_REASONS[name]}', 'unsafe_setting')
        raise SubwooferProtectionError(message)
    return float(value) + 0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise SubwooferProtectionError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _whole(value, name):
    if type(value) is not int or value not in WHOLE[name]:
        raise SubwooferProtectionError(f"{name}: must be one of {', '.join(map(str, WHOLE[name]))}")
    return value


def _label(value):
    if type(value) is not str or not 0 < len(value) <= 60 or not (value.isascii() and value.isprintable()):
        raise SubwooferProtectionError('label: must be 1 to 60 printable ASCII characters')
    return value


def _known(values):
    for name in values:
        if name not in FIELDS:
            raise SubwooferProtectionError(f'{ascii(name)[:60]}: is not a known field')


def _merge(preset, values):
    """The stated values, on top of those of the preset. None counts as not stated.

    A stated value also replaces what it contradicts in the preset: another enclosure its vent, a diameter its Sd.
    """
    _known(values)
    base = {} if preset is None else dict(PRESETS[_choice(preset, 'preset', PRESETS)][1])
    stated = {name: value for name, value in values.items() if value is not None}
    if 'driver_diameter_in' in stated:
        base.pop('sd_cm2', None)
    if stated.get('enclosure') in CHOICES['enclosure']:
        for name in FOREIGN[stated['enclosure']]:
            base.pop(name, None)
    return {**base, **stated}


def hpf_floor_hz(port_tuning_hz):
    """The lowest subsonic high-pass for a vented box, the higher of 18 Hz and 0.7 of its tuning."""
    return max(HPF_FLOOR_HZ, HPF_FLOOR_SHARE * _number(port_tuning_hz, 'port_tuning_hz'))


def check_subsonic_hpf(enclosure, subsonic_hpf_hz, port_tuning_hz=None):
    """Return the high-pass in Hz, 0.0 for none, or refuse it. It is never moved to a safe value."""
    vented = _choice(enclosure, 'enclosure', CHOICES['enclosure']) != 'sealed'
    if vented:
        floor = hpf_floor_hz(port_tuning_hz)
        rule = (f'the floor of {floor:.10g} Hz, the higher of {HPF_FLOOR_HZ:g} Hz and {HPF_FLOOR_SHARE:g} of the tuning '
                f'of {port_tuning_hz:.10g} Hz')
        if subsonic_hpf_hz is None:
            raise SubwooferProtectionError(
                f'subsonic_hpf_hz: is mandatory for a {enclosure} enclosure, at or above {rule}', 'unsafe_highpass')
    off = subsonic_hpf_hz is None or _is_finite(subsonic_hpf_hz) and subsonic_hpf_hz == 0
    if off and not vented:
        return 0.0
    if off:
        raise SubwooferProtectionError(
            f'subsonic_hpf_hz: cannot be disabled for a {enclosure} enclosure, it must be at or above {rule}',
            'unsafe_highpass')
    if vented and _is_finite(subsonic_hpf_hz) and subsonic_hpf_hz < floor - TOLERANCE:
        raise SubwooferProtectionError(f'subsonic_hpf_hz: {subsonic_hpf_hz:.10g} Hz is refused, as it is below {rule}',
                                          'unsafe_highpass')
    return _number(subsonic_hpf_hz, 'subsonic_hpf_hz')


def _setup(stated):
    """The checked fields with the defaults, and the names of those that are assumed."""
    for name in DRIVER_FIELDS:
        if name not in stated:
            raise SubwooferProtectionError(f'{name}: is required', 'missing_field')
    enclosure = _choice(stated['enclosure'], 'enclosure', CHOICES['enclosure'])
    for name in FOREIGN[enclosure]:
        if name in stated:
            raise SubwooferProtectionError(f'{name}: cannot be given for a {enclosure} enclosure', 'conflict')
    for name in NEEDED[enclosure]:
        if name not in stated:
            raise SubwooferProtectionError(f'{name}: is required for a {enclosure} enclosure', 'missing_field')
    if 'sd_cm2' not in stated and 'driver_diameter_in' not in stated:
        raise SubwooferProtectionError('sd_cm2: is required, or driver_diameter_in', 'missing_field')
    setup, defaults = {}, dict(DEFAULTS)
    defaults['amp_power_watts'] = stated['rated_rms_watts']
    if enclosure == 'passive_radiator':
        defaults['radiator_fs_hz'] = 0.0
    for name in FIELDS:
        value = stated.get(name, defaults.get(name))
        if value is None or name == 'subsonic_hpf_hz':
            continue
        if name in NUMBERS:
            setup[name] = _number(value, name)
        elif name in CHOICES:
            setup[name] = _choice(value, name, CHOICES[name])
        else:
            setup[name] = _whole(value, name) if name in WHOLE else _label(value)
    assumed = [name for name in defaults if name not in stated]
    if 'sd_cm2' not in setup:
        setup['sd_cm2'] = _number(round(piston_area(setup['driver_diameter_in']), 6), 'sd_cm2')
        assumed.append('sd_cm2')
    if setup['xmech_mm'] < setup['xmax_mm']:
        raise SubwooferProtectionError('xmech_mm: must not be below xmax_mm')
    if setup.get('radiator_fs_hz', 0.0) > 0.9 * setup.get('port_tuning_hz', math.inf):
        raise SubwooferProtectionError('radiator_fs_hz: must not be above 0.9 of port_tuning_hz')
    setup['subsonic_hpf_hz'] = check_subsonic_hpf(enclosure, stated.get('subsonic_hpf_hz'), setup.get('port_tuning_hz'))
    if 'subsonic_hpf_hz' not in stated:
        assumed.append('subsonic_hpf_hz')
    return setup, assumed


# ---- enclosure -----------------------------------------------------------------------------------
def closed_box(fs_hz, qts, vas_liters, enclosure_volume_liters):
    """(Fc in Hz, Qtc) of a sealed box."""
    ratio = math.sqrt(1 + _number(vas_liters, 'vas_liters')
                      / _number(enclosure_volume_liters, 'enclosure_volume_liters'))
    return _number(fs_hz, 'fs_hz') * ratio, _number(qts, 'qts') * ratio


def implied_sensitivity_db(fs_hz, qts, vas_liters):
    """The half-space level at 1 W and 1 m from 4 pi^2 Fs^3 Vas / (c^3 Qes), with Qes taken as Qts."""
    efficiency = (4 * math.pi ** 2 / SPEED_OF_SOUND_MPS ** 3 * _number(fs_hz, 'fs_hz') ** 3
                  * _number(vas_liters, 'vas_liters') / 1000 / _number(qts, 'qts'))
    pressure = math.sqrt(efficiency * AIR_DENSITY * SPEED_OF_SOUND_MPS / (2 * math.pi))
    return 20 * math.log10(pressure / REFERENCE_PA)


def _vent(setup, frequency):
    """The air volume that the port or radiator moves over that of the cone, as a complex number."""
    if setup['enclosure'] == 'sealed':
        return 0j
    tuning, free = setup['port_tuning_hz'], setup.get('radiator_fs_hz', 0.0)
    return -(tuning ** 2 - free ** 2) / complex(tuning ** 2 - frequency ** 2, frequency * tuning / BOX_LOSS_Q)


def _motion(setup, frequency):
    """(cone excursion in mm, vent excursion times its area over Sd in mm, SPL in dB), all for 1 W."""
    vent, share = _vent(setup, frequency), frequency / setup['fs_hz']
    stiffness = setup['vas_liters'] / setup['enclosure_volume_liters']
    cone = share ** 2 / (1 - share ** 2 + 1j * share / setup['qts'] + stiffness * (1 + vent))
    pressure = REFERENCE_PA * 10 ** (setup['sensitivity_db_1w1m'] / 20)
    free = pressure * 2 * math.pi * math.sqrt(2) / (
        AIR_DENSITY * (2 * math.pi * frequency) ** 2 * setup['sd_cm2'] * 1e-4)
    excursion = 1000 * free * abs(cone)
    return excursion, excursion * abs(vent), setup['sensitivity_db_1w1m'] + _db(abs(cone * (1 + vent)))


def _db(ratio):
    return 20 * math.log10(max(ratio, 1e-15))


# ---- signal --------------------------------------------------------------------------------------
def highpass_db(frequency_hz, corner_hz, order):
    """The magnitude of a Butterworth high-pass. A corner of 0 is none."""
    if corner_hz == 0:
        return 0.0
    return -10 * math.log10(1 + (corner_hz / frequency_hz) ** (2 * order))


def peaking_db(frequency_hz, freq, gain, q):
    """The magnitude of the RBJ peaking filter, as an analog one, which is the same at these frequencies."""
    s, amp = 1j * frequency_hz / freq, 10 ** (gain / 40)
    return _db(abs((s * s + s * amp / q + 1) / (s * s + s / (amp * q) + 1)))


def low_shelf_db(frequency_hz, freq, gain, q):
    """The magnitude of the RBJ low shelf, as an analog one."""
    s, amp = 1j * frequency_hz / freq, 10 ** (gain / 40)
    slope = s * math.sqrt(amp) / q
    return _db(abs(amp * (s * s + slope + amp) / (amp * s * s + slope + 1)))


def limited_dbfs(level_dbfs, limiter_dbfs):
    """The fundamental of a sine after a limiter that clips it. It is up to 2.1 dB above the ceiling."""
    if level_dbfs <= limiter_dbfs:
        return level_dbfs
    ratio = 10 ** ((limiter_dbfs - level_dbfs) / 20)
    return level_dbfs + _db(2 / math.pi * (math.asin(ratio) + ratio * math.sqrt(1 - ratio ** 2)))


def _levels(setup, frequency):
    """(level without the high-pass, level with it) in dBFS after the limiter."""
    level = (setup['drive_dbfs'] + peaking_db(frequency, setup['eq_freq_hz'], setup['eq_gain_db'], setup['eq_q'])
             + low_shelf_db(frequency, setup['shelf_freq_hz'], setup['shelf_gain_db'], setup['shelf_q']))
    cut = highpass_db(frequency, setup['subsonic_hpf_hz'], setup['subsonic_hpf_order'])
    return tuple(limited_dbfs(value, setup['limiter_dbfs']) for value in (level, level + cut))


# ---- sweep ---------------------------------------------------------------------------------------
def _frequencies(setup, per_octave):
    """10 to 120 Hz in equal steps of an octave, with the tuning and the high-pass."""
    count = math.ceil(math.log2(SWEEP_HIGH_HZ / SWEEP_LOW_HZ) * per_octave)
    found = {SWEEP_LOW_HZ * 2 ** (step / per_octave) for step in range(count)} | {SWEEP_HIGH_HZ}
    return sorted(found | {setup[name] for name in ('port_tuning_hz', 'subsonic_hpf_hz') if setup.get(name)})


def mach_risk(mach):
    """``none``, ``caution``, ``chuffing`` or ``compression`` for the peak air speed in a port."""
    mach = _finite(mach, 'mach')
    for limit, name in ((FAIL_MACH, 'compression'), (CHUFFING_MACH, 'chuffing'), (CAUTION_MACH, 'caution')):
        if mach >= limit - TOLERANCE:
            return name
    return 'none'


def _point(setup, frequency):
    """Everything at one frequency, not rounded."""
    cone, vent, spl = _motion(setup, frequency)
    before, after = (setup['amp_power_watts'] * 10 ** (level / 10) for level in _levels(setup, frequency))
    drive = math.sqrt(after)
    point = {
        'frequency_hz': frequency, 'unprotected_excursion_mm': cone * math.sqrt(before), 'excursion_mm': cone * drive,
        'power_w': after, 'spl_db': spl + _db(drive)}
    point['xmax_headroom_db'] = -_db(point['excursion_mm'] / setup['xmax_mm'])
    point['xmech_headroom_db'] = -_db(point['excursion_mm'] / setup['xmech_mm'])
    limits = {'rated_power': setup['rated_rms_watts'], 'xmax': (setup['xmax_mm'] / cone) ** 2}
    if setup['enclosure'] == 'ported':
        velocity = 2 * math.pi * frequency * vent * drive / 1000 * setup['sd_cm2'] / setup['port_area_cm2']
        point.update(port_velocity_mps=velocity, port_mach=velocity / SPEED_OF_SOUND_MPS)
        point['port_risk'] = mach_risk(point['port_mach'])
    elif setup['enclosure'] == 'passive_radiator':
        travel = vent * setup['sd_cm2'] / setup['radiator_sd_cm2']
        point['radiator_excursion_mm'] = travel * drive
        limits['radiator_xmax'] = (setup['radiator_xmax_mm'] / travel) ** 2
    point['power_limited_by'] = min(limits, key=limits.get)
    point['safe_power_w'] = limits[point['power_limited_by']]
    return point


def _measure(setup):
    """The results that are not rounded, from the worst frequency of each."""
    points = [_point(setup, frequency) for frequency in _frequencies(setup, JUDGE_POINTS_PER_OCTAVE)]
    result = {}

    def worst(field, name, pick=max):
        point = pick(points, key=lambda item: item[field])
        result[name], result[name + '_at_hz'] = point[field], point['frequency_hz']
        return point

    worst('excursion_mm', 'peak_excursion_mm')
    worst('unprotected_excursion_mm', 'unprotected_peak_excursion_mm')
    for limit in ('xmax', 'xmech'):
        result[limit + '_headroom_db'] = -_db(result['peak_excursion_mm'] / setup[limit + '_mm'])
        most = setup[limit + '_mm'] / result['unprotected_peak_excursion_mm']
        result[f'unprotected_{limit}_headroom_db'] = _db(most)
    worst('power_w', 'peak_power_w')
    result['peak_voltage_vrms'] = math.sqrt(result['peak_power_w'] * setup['nominal_impedance_ohm'])
    result['safe_power_limited_by'] = worst('safe_power_w', 'lowest_safe_power_w', min)['power_limited_by']
    shares = [(result['peak_excursion_mm'] / setup['xmax_mm']) ** 2]
    if setup['enclosure'] == 'sealed':
        result['system_fc_hz'], result['system_qtc'] = closed_box(
            *(setup[name] for name in ('fs_hz', 'qts', 'vas_liters', 'enclosure_volume_liters')))
    else:
        tuning = setup['port_tuning_hz']
        result['hpf_floor_hz'] = hpf_floor_hz(tuning)
        near = [item for item in points if 0.7 * tuning <= item['frequency_hz'] <= 1.4 * tuning]
        result['excursion_dip_at_hz'] = min(near, key=lambda item: item['unprotected_excursion_mm'])['frequency_hz']
    if setup['enclosure'] == 'ported':
        worst('port_velocity_mps', 'peak_port_velocity_mps')
        result['peak_port_mach'] = result['peak_port_velocity_mps'] / SPEED_OF_SOUND_MPS
        result['port_risk'] = mach_risk(result['peak_port_mach'])
        result['quiet_port_area_cm2'] = setup['port_area_cm2'] * result['peak_port_mach'] / CAUTION_MACH
    elif setup['enclosure'] == 'passive_radiator':
        worst('radiator_excursion_mm', 'peak_radiator_excursion_mm')
        result['radiator_headroom_db'] = -_db(result['peak_radiator_excursion_mm'] / setup['radiator_xmax_mm'])
        shares.append((result['peak_radiator_excursion_mm'] / setup['radiator_xmax_mm']) ** 2)
    power_share = result['peak_power_w'] / setup['rated_rms_watts']
    result['max_amp_power_w'] = setup['amp_power_watts'] / max(*shares, power_share)
    result['advised_amp_power_w'] = setup['amp_power_watts'] / max(
        *(share / WARN_XMAX_SHARE ** 2 for share in shares), power_share / WARN_POWER_SHARE)
    result['implied_sensitivity_db'] = implied_sensitivity_db(setup['fs_hz'], setup['qts'], setup['vas_liters'])
    return result


# ---- judging -------------------------------------------------------------------------------------
def _worst(verdicts):
    return max(verdicts, key=('pass', 'warn', 'fail').index, default='pass')


def _share_verdict(share, warn):
    return 'fail' if share > 1 + TOLERANCE else 'warn' if share >= warn - TOLERANCE else 'pass'


def excursion_verdict(excursion_mm, xmax_mm):
    """WARN from 80 % of Xmax and FAIL above it."""
    return _share_verdict(_finite(excursion_mm, 'excursion_mm') / _number(xmax_mm, 'xmax_mm'), WARN_XMAX_SHARE)


def port_verdict(mach):
    return {'none': 'pass', 'compression': 'fail'}.get(mach_risk(mach), 'warn')


def _shown(value):
    """One decimal, and never -0.0."""
    return f'{round(value, 1) + 0.0:.1f}'


def _findings(setup, result):
    most = math.floor(result['advised_amp_power_w'])
    less = f'Limit the amplifier to {most} W at 0 dBFS, lower the limiter, or raise the subsonic high-pass.'
    peak, xmax, xmech = result['peak_excursion_mm'], setup['xmax_mm'], setup['xmech_mm']
    mechanical = result['xmech_headroom_db']
    found = [
        ('cone_excursion', excursion_verdict(peak, xmax),
         f"The cone moves {_shown(peak)} mm one-way at {_shown(result['peak_excursion_mm_at_hz'])} Hz, "
         f'{_shown(100 * peak / xmax)} % of Xmax ({xmax:g} mm).', less),
        ('mechanical_limit', 'fail' if mechanical < -TOLERANCE else
         'warn' if mechanical < WARN_XMECH_HEADROOM_DB - TOLERANCE else 'pass',
         f'The cone stays {_shown(mechanical)} dB below Xmech ({xmech:g} mm).' if mechanical >= 0 else
         f'The cone goes {_shown(-mechanical)} dB beyond Xmech ({xmech:g} mm).',
         'Turn down now: at Xmech the coil hits the back plate or the suspension tears.')]
    if setup['enclosure'] == 'ported':
        risk = result['port_risk']
        found.append((
            'port_velocity', port_verdict(result['peak_port_mach']),
            f"The air in the port reaches {_shown(result['peak_port_velocity_mps'])} m/s (Mach "
            f"{result['peak_port_mach']:.3f}) at {_shown(result['peak_port_velocity_mps_at_hz'])} Hz"
            + {'none': '.', 'caution': ', where noise can start.', 'chuffing': ', and the port chuffs.',
               'compression': ', and the port compresses.'}[risk],
            f"Use at least {math.floor(result['quiet_port_area_cm2']) + 1} cm^2 of port, made longer for the same "
            'tuning, or less power.'))
    elif setup['enclosure'] == 'passive_radiator':
        travel, limit = result['peak_radiator_excursion_mm'], setup['radiator_xmax_mm']
        found.append((
            'radiator_excursion', excursion_verdict(travel, limit),
            f"The radiator moves {_shown(travel)} mm one-way at {_shown(result['peak_radiator_excursion_mm_at_hz'])} Hz, "
            f'{_shown(100 * travel / limit)} % of its Xmax ({limit:g} mm).',
            f'Limit the amplifier to {most} W at 0 dBFS, or use a larger or a second radiator.'))
    share = result['peak_power_w'] / setup['rated_rms_watts']
    gap = setup['sensitivity_db_1w1m'] - result['implied_sensitivity_db']
    found += [
        ('rated_power', _share_verdict(share, WARN_POWER_SHARE),
         f"The driver gets up to {_shown(result['peak_power_w'])} W, {_shown(100 * share)} % of the rated "
         f"{setup['rated_rms_watts']:g} W.", 'Lower the limiter or use less amplifier power.'),
        ('driver_parameters', 'warn' if abs(gap) > WARN_SENSITIVITY_DB + TOLERANCE else 'pass',
         f"The sensitivity of {setup['sensitivity_db_1w1m']:g} dB is {_shown(abs(gap))} dB "
         f"{'above' if gap >= 0 else 'below'} the one that Fs, Vas and Qts imply.",
         'Check the data sheet: the sensitivity must be for 1 W, not for 2.83 V into a low impedance. The excursion '
         'follows it.')]
    return [{'check': check, 'verdict': verdict, 'message': message, 'advice': None if verdict == 'pass' else advice}
            for check, verdict, message, advice in found]


def _tidy(values):
    return {name: round(value, 6) + 0.0 if type(value) is float else value for name, value in values.items()}


def _judge(stated, preset):
    """(setup, report) of one run."""
    setup, assumed = _setup(stated)
    result = _measure(setup)
    findings = _findings(setup, result)
    verdict = _worst([item['verdict'] for item in findings])
    return setup, {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'label': setup.get('label'),
        'verdict': verdict, 'ok': verdict != 'fail', 'refused': False, 'inputs': setup, 'assumed': assumed,
        'results': _tidy(result), 'findings': findings,
        'recommendations': [item['advice'] for item in findings if item['advice']], 'safety_note': SAFETY_NOTE}


def analyze(preset=None, **values):
    """The report of one subwoofer with its protection."""
    return _judge(_merge(preset, values), preset)[1]


def sweep(preset=None, points_per_octave=3, **values):
    """The report of ``analyze`` with a table from 10 to 120 Hz as ``points``, which has the tuning and the high-pass too."""
    if type(points_per_octave) is not int or points_per_octave not in SWEEP_POINTS_PER_OCTAVE:
        raise SubwooferProtectionError(
            f"points_per_octave: must be one of {', '.join(map(str, SWEEP_POINTS_PER_OCTAVE))}")
    setup, report = _judge(_merge(preset, values), preset)
    points = [_tidy(_point(setup, frequency)) for frequency in _frequencies(setup, points_per_octave)]
    return {**report, 'points_per_octave': points_per_octave, 'points': points}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _filter(kind, **parameters):
    return {'type': kind, 'parameters': {name: round(value, 6) + 0.0 if type(value) is float else value
                                         for name, value in parameters.items()}}


def build_camilladsp_config(setup):
    """The configuration of a checked setup as a dict."""
    count, filters = setup['output_channels'], {}
    if setup['subsonic_hpf_hz']:
        filters['subsonic_highpass'] = _filter('BiquadCombo', type='ButterworthHighpass', freq=setup['subsonic_hpf_hz'],
                                               order=setup['subsonic_hpf_order'])
    if setup['eq_gain_db'] < 0:
        filters['eq_cut'] = _filter('Biquad', type='Peaking', freq=setup['eq_freq_hz'], gain=setup['eq_gain_db'],
                                    q=setup['eq_q'])
    if setup['shelf_gain_db'] < 0:
        filters['low_shelf_cut'] = _filter('Biquad', type='Lowshelf', freq=setup['shelf_freq_hz'],
                                           gain=setup['shelf_gain_db'], q=setup['shelf_q'])
    filters['output_limiter'] = _filter('Limiter', clip_limit=setup['limiter_dbfs'], soft_clip=False)
    sources = [{'channel': 0, 'gain': -6.0206}, {'channel': 1, 'gain': -6.0206}]
    return {
        'devices': {
            'samplerate': setup['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': setup['sample_format']},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:0', 'format': setup['sample_format']}},
        'filters': filters,
        'mixers': {'to_subwoofer': {'channels': {'in': 2, 'out': count}, 'mapping': [
            {'dest': number, 'sources': [dict(source) for source in sources]} for number in range(count)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'to_subwoofer'}] + [
            {'type': 'Filter', 'channels': [channel], 'names': list(filters)} for channel in range(count)]}


def lint_config(config, port_tuning_hz=None):
    """The report of the DSP linter of this repository. With a tuning, every output feeds a vented subwoofer."""
    options = {}
    if port_tuning_hz is not None:
        options = {'ported_sub_channels': list(range(config['devices']['playback']['channels'])),
                   'port_tuning_hz': port_tuning_hz}
    return lint_dsp_config(config, max_gain_db=0.0, **options)


def _require(condition, message):
    if not condition:
        raise SubwooferProtectionError(f'camilladsp: {message}', 'unsafe_config')


def _allowed(value, field):
    low, high, _ = NUMBERS[field]
    return _is_finite(value) and low <= value <= high


def assert_safe_config(config, port_tuning_hz=None):
    """Check the rules of this engine on a finished configuration, whatever it was built from."""
    floor = None if port_tuning_hz is None else hpf_floor_hz(port_tuning_hz)
    try:
        _check_config(config, floor)
    except (AttributeError, IndexError, KeyError, TypeError):       # a part is missing or of another type
        _require(False, 'the configuration is not complete')


def _check_config(config, floor):
    devices, filters, steps = config['devices'], config['filters'], config['pipeline']
    _require('processors' not in config, 'processors are not allowed')
    limit = devices.get('volume_limit')
    _require(_is_finite(limit) and limit <= 0, 'volume_limit must be 0 dB or below')
    for side in ('capture', 'playback'):
        _require(devices[side]['format'] in CHOICES['sample_format'], f'the {side} format is not a known one')
    for name, item in filters.items():
        kind, parameters = item['type'], item['parameters']
        _require(kind in ('Biquad', 'BiquadCombo', 'Limiter'), f'{name}: {kind} is not allowed')
        if kind == 'Biquad':
            _require(parameters['type'] in ('Peaking', 'Lowshelf'), f'{name}: is not a cut')
            _require(_allowed(parameters.get('gain'), 'eq_gain_db'), f'{name}: the gain must be 0 dB or below')
            if parameters['type'] == 'Lowshelf':
                _require(_allowed(parameters.get('q'), 'shelf_q'), f'{name}: the Q of a shelf must be 0.7071 or below')
        elif kind == 'BiquadCombo':
            _require(parameters['type'] == 'ButterworthHighpass' and parameters['order'] in WHOLE['subsonic_hpf_order']
                     and _allowed(parameters.get('freq'), 'subsonic_hpf_hz'), f'{name}: is not a subsonic high-pass')
        else:
            _require(_allowed(parameters.get('clip_limit'), 'limiter_dbfs'), f'{name}: must be from -12 to -0.1 dBFS')
    for name, mixer in config['mixers'].items():
        for output in mixer['mapping']:
            gains = [source['gain'] for source in output['sources']]
            _require(all(_allowed(gain, 'eq_gain_db') for gain in gains)
                     and not any('scale' in source for source in output['sources'])
                     and sum(10 ** (gain / 20) for gain in gains) <= 1 + 1e-5, f'{name}: the sum can be above 0 dB')
    _require(not any('bypassed' in step for step in steps), 'no step may be bypassed')
    _require(all(step['type'] in ('Mixer', 'Filter') for step in steps), 'only mixers and filters are allowed')
    split = max((index for index, step in enumerate(steps) if step['type'] == 'Mixer'), default=-1)
    for channel in range(devices['playback']['channels']):
        names = [name for step in steps[split + 1:] if channel in step['channels'] for name in step['names']]
        _require(names and filters[names[-1]]['type'] == 'Limiter', f'output {channel}: a Limiter must be the last step')
        corners = [filters[name]['parameters']['freq'] for name in names if filters[name]['type'] == 'BiquadCombo']
        _require(floor is None or corners and max(corners) >= floor - 1e-6,     # the YAML has six decimals
                 f'output {channel}: a vented subwoofer needs a high-pass at or above {floor or 0:.6g} Hz')


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, float):                    # never with an exponent
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, str) and not re.fullmatch(r'[A-Za-z_]\w*', value):
        return json.dumps(value)
    return str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f'{pad}{key}:')
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                lines += [f'{pad}  - {first.lstrip()}', *rest]
        else:
            lines.append(f'{pad}{key}: {_yaml_scalar(item)}')
    return lines


def _parse_scalar(text):
    if text.startswith('['):
        inner = text[1:-1].strip()
        return [_parse_scalar(part.strip()) for part in inner.split(',')] if inner else []
    if text.startswith('"'):
        return json.loads(text)
    if text in ('true', 'false'):
        return text == 'true'
    if re.fullmatch(r'-?\d+', text):
        return int(text)
    return float(text) if re.fullmatch(r'-?\d+\.\d+', text) else text


def parse_yaml(text):
    """Read back the YAML of ``render_camilladsp_yaml``. This is only the subset that it writes, no general reader."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]

    def block(at, indent):
        if lines[at][1].startswith('- '):
            items = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = indent + 2, lines[at][1][2:]
                item, at = block(at, indent + 2)
                items.append(item)
            return items, at
        found = {}
        while at < len(lines) and lines[at][0] == indent:
            key, colon, rest = lines[at][1].partition(':')
            _require(colon and key not in found, 'the YAML cannot be read back')
            at += 1
            if rest.strip():
                found[key] = _parse_scalar(rest.strip())
            else:
                _require(at < len(lines) and lines[at][0] > indent, 'the YAML cannot be read back')
                found[key], at = block(at, lines[at][0])
        return found, at

    _require(lines, 'the YAML is empty')
    config, end = block(0, 0)
    _require(end == len(lines) and isinstance(config, dict), 'the YAML cannot be read back')
    return config


def render_camilladsp_yaml(config, port_tuning_hz=None):
    """The YAML of a configuration. It is read back and checked again, so that the text itself is what was verified."""
    text = '\n'.join(_yaml_lines(config)) + '\n'
    again = parse_yaml(text)
    _require(again == config, 'the YAML does not say the same as the configuration')
    assert_safe_config(again, port_tuning_hz)
    return text


def _lint_summary(report):
    return {'verdict': report['verdict'], 'violations': report['violations'], 'warnings': report['warnings']}


def dsp_config(preset=None, **values):
    """The report of ``analyze`` with ``camilladsp_yaml``, ``camilladsp_config`` and what the DSP linter says to it."""
    setup, report = _judge(_merge(preset, values), preset)
    if not report['ok']:
        return {**report, 'camilladsp_yaml': None, 'camilladsp_config': None, 'linter': None, 'notes': [
            'There is no configuration, because the verdict is fail.']}
    tuning = setup.get('port_tuning_hz')
    config = build_camilladsp_config(setup)
    text = render_camilladsp_yaml(config, tuning)
    linter = lint_config(config, tuning)
    _require(linter['verdict'] == 'pass' and not linter['violations'] and not linter['warnings'],
             'the configuration does not pass the DSP linter')
    notes = ['The DSP linter passes this configuration without violations and warnings.',
             'There is no crossover in it: set the low-pass of the subwoofer in the amplifier or before this.',
             f"It protects only while the amplifier gives at most {setup['amp_power_watts']:g} W at 0 dBFS.",
             'Set the device names and check with camilladsp --check before use.']
    return {**report, 'camilladsp_yaml': text, 'camilladsp_config': config, 'linter': _lint_summary(linter),
            'notes': notes}


ACTIONS = {'analyze': analyze, 'sweep': sweep, 'dsp-config': dsp_config}


def _refusal(error, preset=None, label=None):
    """The report of a refused run. A preset or label that is not valid itself is left out."""
    preset = preset if type(preset) is str and preset in PRESETS else None
    try:
        label = None if label is None else _label(label)
    except SubwooferProtectionError:
        label = None
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'label': label, 'verdict': 'fail',
            'ok': False, 'refused': True, 'error': error_payload(error), 'safety_note': SAFETY_NOTE}


def _attempt(action, preset, values):
    """The report of one run of several, also if it is refused."""
    try:
        return ACTIONS[action](preset, **values)
    except SubwooferProtectionError as error:
        return _refusal(error, preset, values.get('label'))


def list_presets():
    """Every preset with its description, verdict and values."""
    found = []
    for name, (description, values) in PRESETS.items():
        report = _attempt('analyze', name, {})
        found.append({'name': name, 'description': description, 'verdict': report['verdict'],
                      'refused': report['refused'], 'values': dict(values)})
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'presets': found}


def thresholds():
    """Every limit of the verdicts and of the accepted values."""
    def table(limits):
        return {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in limits.items()}

    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND + '_thresholds',
        'verdicts': {
            'xmax_share': {'warn_from': WARN_XMAX_SHARE, 'fail_above': 1.0},
            'xmech_headroom_db': {'warn_below': WARN_XMECH_HEADROOM_DB, 'fail_below': 0.0},
            'port_mach': {'caution_from': CAUTION_MACH, 'chuffing_from': CHUFFING_MACH, 'fail_from': FAIL_MACH},
            'rated_power_share': {'warn_from': WARN_POWER_SHARE, 'fail_above': 1.0},
            'sensitivity_difference_db': {'warn_above': WARN_SENSITIVITY_DB}},
        'subsonic_hpf_floor': {'min_hz': HPF_FLOOR_HZ, 'tuning_share': HPF_FLOOR_SHARE,
                               'enclosures': ['ported', 'passive_radiator']},
        'input_limits': table(LIMITS), 'safety_limits': table(SAFETY_LIMITS),
        'choices': {name: list(allowed) for name, allowed in {**CHOICES, **WHOLE}.items()}, 'defaults': dict(DEFAULTS)}


# ---- JSON input ----------------------------------------------------------------------------------
def _refuse_input(reason):
    raise SubwooferProtectionError(f'input: {reason}', 'invalid_input')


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
    except SubwooferProtectionError:
        raise
    except (ValueError, RecursionError):            # also bad UTF-8 and an int with thousands of digits
        _refuse_input('is not valid JSON')


def _requested(request):
    """[(preset, values)] of a request: an object with fields, or one with a list of these as ``runs``."""
    if type(request) is not dict:
        _refuse_input('must be a JSON object')
    runs = [request]
    if 'runs' in request:
        runs = request['runs']
        if len(request) > 1 or type(runs) is not list or not 1 <= len(runs) <= MAX_RUNS:
            _refuse_input(f'runs must be a list of 1 to {MAX_RUNS} objects, and the only key')
    found = []
    for run in runs:
        if type(run) is not dict:
            _refuse_input('every run must be a JSON object')
        _known(name for name in run if name != 'preset')
        for name, value in run.items():
            if value is None:
                _refuse_input(f'{name} must not be null')
        found.append((run.get('preset'), {name: value for name, value in run.items() if name != 'preset'}))
    return found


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
        print(text, file=stream, flush=True)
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
    'label': 'a name for the run', 'enclosure': 'type of the box', 'driver_diameter_in': 'nominal size, gives Sd if that '
    'is not stated', 'sd_cm2': 'piston area', 'xmax_mm': 'one-way linear excursion', 'xmech_mm': 'one-way excursion '
    'that breaks the driver', 'port_tuning_hz': 'tuning Fb of the port or the radiator in the box',
    'port_area_cm2': 'area of all ports', 'radiator_sd_cm2': 'piston area of all passive radiators',
    'radiator_xmax_mm': 'their one-way excursion', 'radiator_fs_hz': 'their resonance in free air',
    'amp_power_watts': 'power at 0 dBFS, the rated power if not stated', 'drive_dbfs': 'highest level of the signal',
    'subsonic_hpf_hz': 'subsonic high-pass, mandatory unless sealed, where 0 is none', 'eq_gain_db': 'gain of a peaking '
    'cut', 'shelf_gain_db': 'gain of a low shelf cut', 'subsonic_hpf_order': 'order of the subsonic high-pass',
    'output_channels': 'outputs with the same subwoofer signal'}


def _parser():
    epilog = 'Exit status: 0 pass or warn, 1 fail, 2 invalid or unsafe values or wrong arguments.'
    parser = _Parser(prog='python3 -m garage_audio.subwoofer_excursion_protection_engine', allow_abbrev=False,
                     epilog=epilog, description='Subwoofer excursion, port noise and subsonic protection. Read-only.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for command, text in (('analyze', 'judge a subwoofer with its protection'),
                          ('sweep', 'print excursion, port velocity and safe power from 10 to 120 Hz'),
                          ('dsp-config', 'print a CamillaDSP 4.1 configuration')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False,
                                  epilog=epilog)
        which = sub.add_mutually_exclusive_group()
        which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        which.add_argument('--all', action='store_true', help='every preset; other options replace their values')
        which.add_argument('--input', metavar='FILE', help='JSON object with the same fields, or a list of them as '
                                                           '"runs"; - is stdin; other options replace its values')
        for name in FIELDS:
            kind = float if name in NUMBERS else int if name in WHOLE else str
            if name in NUMBERS:
                low, high, unit = NUMBERS[name]
                about = f'{low:g} to {high:g} {unit}'.rstrip()
            else:
                about = ', '.join(map(str, {**CHOICES, **WHOLE}.get(name, ('ASCII',))))
            sub.add_argument('--' + name.replace('_', '-'), dest=name, type=kind, metavar='N' if kind is not str else 'NAME',
                             help=f'{_HELP[name]}: {about}' if name in _HELP else about)
        if command == 'sweep':
            sub.add_argument('--points-per-octave', type=int, default=3, metavar='N',
                             help=f"{', '.join(map(str, SWEEP_POINTS_PER_OCTAVE))} (default 3)")
        sub.add_argument('--json', action='store_true', help='print JSON')
    for command, text in (('presets', 'list the presets and their verdicts'), ('thresholds', 'print all limits')):
        sub = commands.add_parser(command, help=text, description=text.capitalize() + '.', allow_abbrev=False)
        if command == 'presets':
            which = sub.add_mutually_exclusive_group()
            which.add_argument('--preset', metavar='NAME', help='only this one')
            which.add_argument('--all', action='store_true', help='all of them (default)')
        sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _name(report):
    return ' / '.join(name for name in (report['preset'], report['label']) if name)


def _head_lines(report):
    setup, result, name = report['inputs'], report['results'], _name(report)
    box = f"{setup['enclosure'].replace('_', ' ')}, {setup['enclosure_volume_liters']:g} L, "
    if setup['enclosure'] == 'sealed':
        box += f"Fc {_shown(result['system_fc_hz'])} Hz, Qtc {result['system_qtc']:.2f}"
        floor = ''
    else:
        box += f"tuned to {setup['port_tuning_hz']:g} Hz, " + (
            f"port {setup['port_area_cm2']:g} cm^2" if setup['enclosure'] == 'ported' else
            f"radiator {setup['radiator_sd_cm2']:g} cm^2")
        floor = f" (floor {_shown(result['hpf_floor_hz'])} Hz)"
    corner = (f"high-pass {setup['subsonic_hpf_hz']:g} Hz order {setup['subsonic_hpf_order']}{floor}"
              if setup['subsonic_hpf_hz'] else 'no high-pass')
    cuts = [f'{text} {setup[gain]:g} dB at {setup[freq]:g} Hz' for text, gain, freq in (
        ('EQ', 'eq_gain_db', 'eq_freq_hz'), ('shelf', 'shelf_gain_db', 'shelf_freq_hz')) if setup[gain]]
    return [f"Subwoofer: {report['verdict'].upper()}" + (f' ({name})' if name else ''),
            f'  Enclosure    {box}',
            f"  Driver       Sd {setup['sd_cm2']:g} cm^2, Xmax {setup['xmax_mm']:g} mm, Xmech {setup['xmech_mm']:g} mm, "
            f"{setup['rated_rms_watts']:g} W",
            f"  Drive        {setup['drive_dbfs']:g} dBFS, amplifier {setup['amp_power_watts']:g} W at 0 dBFS",
            f"  Protection   {', '.join([corner, *cuts])}, limiter {setup['limiter_dbfs']:g} dBFS"]


def _analysis_text(report):
    result = report['results']
    lines = _head_lines(report)
    for title, name in (('Unprotected', 'unprotected_'), ('Protected', '')):
        lines.append(f"  {title:<12} {_shown(result[name + 'peak_excursion_mm'])} mm at "
                     f"{_shown(result[name + 'peak_excursion_mm_at_hz'])} Hz, headroom "
                     f"{_shown(result[name + 'xmax_headroom_db'])} dB to Xmax, "
                     f"{_shown(result[name + 'xmech_headroom_db'])} dB to Xmech")
    lines += [f"  Amplifier    at most {math.floor(result['max_amp_power_w'])} W at 0 dBFS with this protection",
              'Checks:', *(f"  [{item['verdict'].upper()}] {item['check']}: {item['message']}"
                           for item in report['findings'])]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    if report['assumed']:
        lines.append(f"Assumed: {', '.join(report['assumed'])}")
    return '\n'.join([*lines, report['safety_note']])


def _sweep_text(report):
    kind = report['inputs']['enclosure']
    extra = {'sealed': '', 'ported': '  port m/s   Mach', 'passive_radiator': '  radiator mm'}[kind]
    lines = [*_head_lines(report), f'     Hz  no HPF mm  HPF mm  headroom dB{extra}  safe W  limited by']
    for point in report['points']:
        middle = ''
        if kind == 'ported':
            middle = f"  {point['port_velocity_mps']:>8.1f}  {point['port_mach']:.3f}"
        elif kind == 'passive_radiator':
            middle = f"  {point['radiator_excursion_mm']:>11.1f}"
        risk = point.get('port_risk', 'none')
        lines.append(f"  {point['frequency_hz']:>5.1f}  {point['unprotected_excursion_mm']:>9.1f}  "
                     f"{point['excursion_mm']:>6.1f}  {point['xmax_headroom_db']:>11.1f}{middle}  "
                     f"{point['safe_power_w']:>6.0f}  {point['power_limited_by']}"
                     + (f' ({risk})' if risk != 'none' else ''))
    return '\n'.join([*lines, 'The headroom is to Xmax with the high-pass. Safe W is a sine at the driver.',
                      report['safety_note']])


def _config_text(report):
    """YAML with everything else as comments, so that it can be written to a file as it is."""
    notes = [*_head_lines(report), *(f"[{item['verdict'].upper()}] {item['check']}: {item['message']}"
                                     for item in report['findings'] if item['verdict'] != 'pass'), *report['notes']]
    return '\n'.join([*(f'# {line}' for line in notes), *(report['camilladsp_yaml'] or '').splitlines()])


_TEXTS = {'analyze': _analysis_text, 'sweep': _sweep_text, 'dsp-config': _config_text}


def _set_text(action, reports, verdict):
    comment = '# ' if action == 'dsp-config' else ''
    texts = [f"{comment}Subwoofer: FAIL ({_name(report) or 'run'})\n{comment}  Refused: {report['error']['message']}"
             if report['refused'] else _TEXTS[action](report).rstrip('\n') for report in reports]
    lines = [('\n---\n' if comment else '\n\n').join(texts), comment.rstrip(), f'{comment}Summary: {verdict.upper()}']
    return '\n'.join(lines + [f"{comment}  {report['verdict'].upper()}  {_name(report) or f'run {number}'}"
                              for number, report in enumerate(reports, 1)])


def _thresholds_text(limits):
    lines = ['Verdicts:',
             f'  Excursion   WARN from {100 * WARN_XMAX_SHARE:g} % of Xmax, FAIL above Xmax, cone and radiator',
             f'  Mechanical  WARN with less than {WARN_XMECH_HEADROOM_DB:g} dB to Xmech, FAIL above Xmech',
             f'  Port        WARN from Mach {CAUTION_MACH:.2f} (caution) and {CHUFFING_MACH:.2f} (chuffing), FAIL from '
             f'{FAIL_MACH:.2f}',
             f'  Power       WARN from {100 * WARN_POWER_SHARE:g} % of the rated power, FAIL above it',
             f'  Parameters  WARN if the sensitivity is more than {WARN_SENSITIVITY_DB:g} dB from Fs, Vas and Qts',
             'Subsonic high-pass of a ported or passive-radiator box (below is an error):',
             f'  at least the higher of {HPF_FLOOR_HZ:g} Hz and {HPF_FLOOR_SHARE:g} of the tuning',
             'Accepted values (outside is an error):']
    lines += [f"  {name:<23} {item['min']:g} to {item['max']:g} {item['unit']}".rstrip()
              for name, item in {**limits['input_limits'], **limits['safety_limits']}.items()]
    lines += [f"  {name:<23} {', '.join(map(str, allowed))}" for name, allowed in limits['choices'].items()]
    return '\n'.join(lines)


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _status(reports):
    return 2 if any(item['refused'] for item in reports) else 0 if all(item['ok'] for item in reports) else 1


def _execute(options):
    """The text to print and the exit status."""
    command, as_json = options.pop('command'), options.pop('json')
    if command == 'thresholds':
        return _dump(thresholds()) if as_json else _thresholds_text(thresholds()), 0
    if command == 'presets':
        found = list_presets()
        if options['preset'] is not None:
            name = _choice(options['preset'], 'preset', PRESETS)
            found['presets'] = [item for item in found['presets'] if item['name'] == name]
        return (_dump(found) if as_json else '\n'.join(
            f"{item['verdict'].upper()}  {item['name']:<33} {item['description']}" for item in found['presets'])), 0
    every, path, preset = (options.pop(name) for name in ('all', 'input', 'preset'))
    stated = {name: value for name, value in options.items() if value is not None}
    runs = [(name, {}) for name in PRESETS] if every else [(preset, {})]
    if path is not None:
        runs = _requested(_read_request(path))
    runs = [(name, {**values, **stated}) for name, values in runs]
    if len(runs) == 1:
        report = ACTIONS[command](runs[0][0], **runs[0][1])
        return _dump(report) if as_json else _TEXTS[command](report), _status([report])
    reports = [_attempt(command, *run) for run in runs]
    verdict = _worst([item['verdict'] for item in reports])
    if as_json:
        return _dump({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'verdict': verdict,
                      'ok': verdict != 'fail', 'reports': reports}), _status(reports)
    return _set_text(command, reports, verdict), _status(reports)


def main(argv=None):
    """Run a command and print its result. 0 is pass or warn, 1 fail, 2 invalid values.

    A refusal is one line on stderr, or with ``--json`` an object on stdout and nothing on stderr.
    """
    options = vars(_parser().parse_args(argv))
    as_json, preset = options['json'], options.get('preset')
    try:
        text, status = _execute(options)
    except SubwooferProtectionError as error:
        if as_json:
            _emit(_dump(_refusal(error, preset, options.get('label'))))
        else:
            _complain(error.message)
        return 2
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
