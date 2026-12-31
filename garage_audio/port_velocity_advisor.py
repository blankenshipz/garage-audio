"""Port air velocity, chuffing, pipe resonance and the mandatory subsonic high-pass of a ported subwoofer (stdlib only).

``audit_port_velocity(...)`` judges one ported box with one driver. It takes the fields of ``PortSetup`` and an optional
``preset``, and returns a frozen ``PortVelocityReport``; ``to_dict()`` is plain JSON. The parts are also there on their
own: ``speed_of_sound``, ``circular_area_cm2``, ``slot_area_cm2``, ``equivalent_diameter_cm``, ``slot_aspect_ratio``,
``end_correction_factor``, ``effective_length_m``, ``physical_length_m``, ``peak_volume_velocity``, ``port_velocity``,
``velocity_limits``, ``chuffing_verdict``, ``pipe_resonance_hz``, ``pipe_verdict``, ``aspect_verdict``,
``length_verdict``, ``subsonic_floor_hz``, ``subsonic_verdict``, ``minimum_area_cm2``, ``recommend_trim``,
``render_camilladsp_yaml``, ``assert_cut_only`` and ``list_presets``.

Every invalid value raises ``PortVelocityAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Port and tuning, in SI units:

* c = 331.3 * sqrt(1 + T / 273.15) m/s for the ambient temperature T in C.
* Circular: A_single = pi * (d / 2)^2. Slot: A_single = w * h. A_port = port_count * A_single, and the equivalent
  diameter of one port is d_eq = sqrt(4 * A_single / pi), which is d for a circular one.
* L_eff = c^2 * A_port / (4 * pi^2 * F_b^2 * V_b). All ports have this same length.
* L_phys = L_eff - k * d_eq, where k * d_eq is the correction of both ends together. The canonical names and k are:
  ``unflared`` 0.732 (one flanged and one free end; ``unflared_both`` is another name for it), ``flared_one`` 0.614,
  ``flared_both`` 0.500 and ``slot_boundary`` 2.227 (a slot that shares three walls with the box; for slots only).
  These are conventions, and that of flares and shared walls varies between sources: cut a port long and tune it.

Air velocity:

* V_d = S_d * X_max with the one-way X_max, U_peak = 2 * pi * F_b * V_d * 10^(trim_db / 20), v = U_peak / A_port and
  Mach = v / c. ``trim_db`` counts as voltage, so the cone is taken to just reach X_max at a trim of 0 dB.
* Unflared and slot_boundary: PASS below 14 m/s, WARN from 14 to 17 m/s, FAIL above 17 m/s (about Mach 0.05).
* Flared: PASS below 22 m/s, WARN from 22 to 30 m/s, FAIL above 30 m/s (about Mach 0.085).
* A_min = U_peak / v_pass, with v_pass of 14 or 22 m/s. The recommended port has 5 % more, so that it is below the
  limit and not on it. As a larger port has to be longer, its length and pipe resonance are given as well.

Other judgements:

* Pipe resonance: f_pipe = c / (2 * L_eff). FAIL below 1.5 * crossover_hz, WARN below 2.5 * crossover_hz, else PASS.
* Length: FAIL if L_phys is 0 or less, as no such port exists. WARN below 2 cm, or above 1.5 times the edge of a cube
  of V_b, where the port has to be folded.
* Slot: an aspect ratio above 8:1 warns and one above 16:1 fails, for the friction at the walls.
* Subsonic high-pass: FAIL if it is missing, disabled or below max(18 Hz, 0.75 * F_b), as below the tuning the box no
  longer holds the cone. WARN above 0.95 * F_b, where it takes away the tuned bass.
* The trim may only cut, the limiter is from -12.0 to -0.1 dBFS and the play cap is at most 240 min. Everything else is
  refused.

The CamillaDSP snippet holds the settings that are safe for this box as it is: a trim if one is needed, a Butterworth
high-pass of 4th order (24 dB per octave) and the limiter. It only cuts.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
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
from typing import Optional

SCHEMA_VERSION = 1
KIND = 'port_velocity_audit'

PORT_TYPES = ('circular', 'slot')
# The end-correction factor k of both ends together, times the equivalent diameter, by the canonical flaring.
END_CORRECTIONS = {'unflared': 0.732, 'flared_one': 0.614, 'flared_both': 0.500, 'slot_boundary': 2.227}
FLARING_ALIASES = {'unflared_both': 'unflared'}
FLARINGS = ('unflared', 'unflared_both', 'flared_one', 'flared_both', 'slot_boundary')
DIMENSIONS = {'circular': ('diameter_cm',), 'slot': ('slot_width_cm', 'slot_height_cm')}

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'diameter_cm': (1.0, 100.0, 'cm'), 'slot_width_cm': (0.3, 300.0, 'cm'), 'slot_height_cm': (0.3, 300.0, 'cm'),
    'vb_liters': (1.0, 5000.0, 'l'), 'fb_hz': (10.0, 100.0, 'Hz'), 'sd_cm2': (10.0, 5000.0, 'cm2'),
    'xmax_mm': (0.1, 100.0, 'mm'), 'crossover_hz': (30.0, 250.0, 'Hz'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
    'trim_db': (-60.0, 0.0, 'dB'), 'ambient_temp_c': (-20.0, 60.0, 'C')}
# For the calculations on their own.
MATH_LIMITS = {
    'area_cm2': (0.01, 1e7, 'cm2'), 'd_eq_cm': (0.1, 4000.0, 'cm'), 'l_eff_m': (1e-9, 1e9, 'm'),
    'l_phys_m': (-1e9, 1e9, 'm'), 'u_peak_m3s': (0.0, 1e6, 'm3/s'), 'v_port_mps': (0.0, 1e9, 'm/s'),
    'f_pipe_hz': (0.0, 1e12, 'Hz'), 'aspect_ratio': (1.0, 1e6, '')}
MAX_PORTS = 16
MAX_SUBSONIC_HZ = 250.0
PLAY_CAP_MIN = 240.0

# Judgements.
SEVERITIES = ('PASS', 'WARN', 'FAIL')
UNFLARED_MPS, FLARED_MPS = (14.0, 17.0), (22.0, 30.0)       # (pass below, fail above)
FAIL_PIPE_RATIO, PASS_PIPE_RATIO = 1.5, 2.5
WARN_ASPECT, FAIL_ASPECT = 8.0, 16.0
SHORT_PORT_M, LONG_PORT_EDGES = 0.02, 1.5
MIN_SUBSONIC_HZ, MIN_SUBSONIC_RATIO, MAX_SUBSONIC_RATIO = 18.0, 0.75, 0.95
AREA_MARGIN = 1.05
SLOT_ASPECT = 5.0                           # of a recommended slot
HIGHPASS_ORDER = 4
TOLERANCE = 1e-9                            # so that 0.75 * F_b typed as a decimal number is not below itself

PRESETS = {
    'shop_12in_flared_4in_aero': {
        'description': 'compact 12 inch shop subwoofer with one 4 inch aero port, flared at both ends',
        'port_type': 'circular', 'flaring': 'flared_both', 'diameter_cm': 10.2, 'port_count': 1, 'vb_liters': 60.0,
        'fb_hz': 30.0, 'sd_cm2': 480.0, 'xmax_mm': 12.0, 'crossover_hz': 80.0, 'subsonic_hz': 24.0,
        'ambient_temp_c': 20.0},
    'garage_15in_dual_4in_aero': {
        'description': '15 inch garage subwoofer with two flared 4 inch aero ports',
        'port_type': 'circular', 'flaring': 'flared_both', 'diameter_cm': 10.2, 'port_count': 2, 'vb_liters': 120.0,
        'fb_hz': 28.0, 'sd_cm2': 810.0, 'xmax_mm': 10.0, 'crossover_hz': 80.0, 'subsonic_hz': 22.0,
        'ambient_temp_c': 10.0},
    'birch_18in_slot_port': {
        'description': '18 inch subwoofer of birch plywood with a wide slot along the floor of the box',
        'port_type': 'slot', 'flaring': 'slot_boundary', 'slot_width_cm': 50.0, 'slot_height_cm': 8.0,
        'port_count': 1, 'vb_liters': 200.0, 'fb_hz': 30.0, 'sd_cm2': 1210.0, 'xmax_mm': 12.0, 'crossover_hz': 80.0,
        'subsonic_hz': 24.0, 'ambient_temp_c': 20.0},
    'shop_12in_straight_4in_pipe': {
        'description': '12 inch shop subwoofer with a straight 4 inch pipe, close to chuffing',
        'port_type': 'circular', 'flaring': 'unflared', 'diameter_cm': 10.2, 'port_count': 1, 'vb_liters': 60.0,
        'fb_hz': 30.0, 'sd_cm2': 480.0, 'xmax_mm': 14.0, 'crossover_hz': 80.0, 'subsonic_hz': 24.0,
        'ambient_temp_c': 20.0},
    'garage_15in_thin_slot': {
        'description': '15 inch garage subwoofer with a thin slot of 10:1',
        'port_type': 'slot', 'flaring': 'slot_boundary', 'slot_width_cm': 50.0, 'slot_height_cm': 5.0,
        'port_count': 1, 'vb_liters': 120.0, 'fb_hz': 28.0, 'sd_cm2': 810.0, 'xmax_mm': 10.0, 'crossover_hz': 80.0,
        'subsonic_hz': 22.0, 'ambient_temp_c': 20.0},
    'low_tuned_10in_long_ports': {
        'description': 'low-tuned 10 inch subwoofer with two long, folded 4 inch ports',
        'port_type': 'circular', 'flaring': 'flared_both', 'diameter_cm': 10.2, 'port_count': 2, 'vb_liters': 70.0,
        'fb_hz': 25.0, 'sd_cm2': 330.0, 'xmax_mm': 14.0, 'crossover_hz': 80.0, 'subsonic_hz': 20.0,
        'ambient_temp_c': 20.0},
    'undersized_3in_pvc_12in': {
        'description': '12 inch subwoofer that blows through one straight 3 inch PVC pipe',
        'port_type': 'circular', 'flaring': 'unflared', 'diameter_cm': 7.7, 'port_count': 1, 'vb_liters': 50.0,
        'fb_hz': 32.0, 'sd_cm2': 480.0, 'xmax_mm': 12.0, 'crossover_hz': 80.0, 'subsonic_hz': 25.0,
        'ambient_temp_c': 20.0},
    'long_port_pipe_leak': {
        'description': 'small, very low-tuned box whose long ports ring at the high crossover of 120 Hz',
        'port_type': 'circular', 'flaring': 'flared_both', 'diameter_cm': 10.2, 'port_count': 2, 'vb_liters': 60.0,
        'fb_hz': 24.0, 'sd_cm2': 330.0, 'xmax_mm': 14.0, 'crossover_hz': 120.0, 'subsonic_hz': 20.0,
        'ambient_temp_c': 20.0},
    'missing_subsonic_15in': {
        'description': 'good 15 inch ported box, but without any subsonic high-pass',
        'port_type': 'circular', 'flaring': 'flared_both', 'diameter_cm': 10.2, 'port_count': 2, 'vb_liters': 120.0,
        'fb_hz': 28.0, 'sd_cm2': 810.0, 'xmax_mm': 10.0, 'crossover_hz': 80.0, 'subsonic_hz': None,
        'ambient_temp_c': 20.0},
}

ASSUMPTIONS = (
    'U_peak takes the whole X_max at the tuning. A real cone moves least there, so this is a rule of thumb for sizing '
    'a port and no simulation of the driver in the box.',
    'The box is a lossless Helmholtz resonator. Vb is the net volume, without the driver, the braces and the port '
    'itself; a long or wide port takes away a lot of it.',
    'At a trim of 0 dB the loudest peak is taken to just reach X_max. The limiter is not counted as less velocity, as '
    'its ceiling says nothing about the excursion here.',
    'The end corrections and the velocity limits are conventions. A sharp edge, a bend, a grille or a wall close to '
    'the port makes noise earlier.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never '
               'play a ported box without its subsonic high-pass, and check any snippet before you load it.')


class PortVelocityAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PortVelocityAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, limits=LIMITS, label=None):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = limits[name]
    if not _is_finite(value) or not low <= value <= high:
        raise PortVelocityAdvisorError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _count(value):
    if type(value) is not int or not 1 <= value <= MAX_PORTS:
        raise PortVelocityAdvisorError(f'port_count: must be a whole number from 1 to {MAX_PORTS}')
    return value


def _play_cap(value):
    if not _is_finite(value) or not 0 < value <= PLAY_CAP_MIN:
        raise PortVelocityAdvisorError(
            f'play_cap_min: must be a finite number above 0 and up to the play cap of {PLAY_CAP_MIN:g} min')
    return float(value)


def _subsonic(value):
    """The corner in Hz, or None for no high-pass, which 0 stands for as well."""
    if value is None:
        return None
    if not _is_finite(value) or not 0 <= value <= MAX_SUBSONIC_HZ:
        raise PortVelocityAdvisorError(f'subsonic_hz: must be a finite number from 0 (none) to {MAX_SUBSONIC_HZ:g} Hz')
    return float(value) or None


def _flag(value, name):
    if type(value) is not bool:
        raise PortVelocityAdvisorError(f'{name}: must be true or false')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise PortVelocityAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _flaring(value):
    """The canonical name."""
    return FLARING_ALIASES.get(_choice(value, 'flaring', FLARINGS), value)


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A dataclass value as JSON types, with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _floor(value):
    """Down to 0.1: a rounded level is never louder than the exact one."""
    return math.floor(_tidy(value * 10)) / 10 + 0.0


def _ceil(value):
    """Up to 0.1: a rounded size or corner is never below the exact one."""
    return max(value, math.ceil(_tidy(value * 10)) / 10)


def _worst(levels):
    return max(levels, key=SEVERITIES.index)


# ---- cut-only invariant --------------------------------------------------------------------------
_YAML_KEY = r'''(?<![\w-])["']?{}["']?[^\S\n]*:[^\S\n]*([^\s,}}\]#]*)'''
_YAML_TYPES = ('Filter', 'Gain', 'Limiter', 'BiquadCombo', 'ButterworthHighpass')


def _yaml_values(text, key):
    return [value.strip('"\'') for value in re.findall(_YAML_KEY.format(key), text)]


def _yaml_number(text):
    try:
        return float(text)
    except ValueError:
        return None


def _assert_yaml(text):
    label = 'camilladsp_yaml'
    if type(text) is not str:
        raise PortVelocityAdvisorError(f'{label}: must be a text')
    # Comments count for what is forbidden, but not for the filters that have to be there.
    live = '\n'.join(re.sub(r'(^|\s)#.*', '', line) for line in text.splitlines())
    for key in ('gain', 'gain_db'):
        for value in _yaml_values(text, key):
            _number(_yaml_number(value), 'trim_db', label=f'{label} {key}')
    for value in _yaml_values(text, 'clip_limit'):
        _number(_yaml_number(value), 'limiter_dbfs', label=f'{label} clip_limit')
    if any(value.lower() != 'db' for value in _yaml_values(text, 'scale')):
        raise PortVelocityAdvisorError(f'{label} scale: must be dB, as a linear gain can boost below 0 as well')
    for value in _yaml_values(text, 'type'):
        _choice(value, f'{label} type', _YAML_TYPES)
    types = _yaml_values(live, 'type')
    if not 0 < types.count('Limiter') == len(_yaml_values(live, 'clip_limit')):
        raise PortVelocityAdvisorError(f'{label}: needs a Limiter, and a clip_limit for each one')
    corners = [_yaml_number(value) for value in _yaml_values(live, 'freq')]
    if not 0 < types.count('ButterworthHighpass') == len(corners) or not all(
            _is_finite(value) and MIN_SUBSONIC_HZ <= value <= MAX_SUBSONIC_HZ for value in corners):
        raise PortVelocityAdvisorError(f'{label}: needs a ButterworthHighpass with a freq of at least '
                                       f'{MIN_SUBSONIC_HZ:g} Hz')


def assert_cut_only(trim_db=0.0, limiter_dbfs=None, camilladsp_yaml=None):
    """True if nothing boosts and the limiter is from -12.0 to -0.1 dBFS; raises otherwise.

    ``camilladsp_yaml`` is a snippet as ``render_camilladsp_yaml`` writes it, with its subsonic high-pass. This is a
    strict scan of its gains, clip limits and filter types and no YAML parser: filters that it does not know, which
    could boost, are refused.
    """
    _number(trim_db, 'trim_db')
    if limiter_dbfs is not None:
        _number(limiter_dbfs, 'limiter_dbfs')
    if camilladsp_yaml is not None:
        _assert_yaml(camilladsp_yaml)
    return True


# ---- port and tuning -----------------------------------------------------------------------------
def speed_of_sound(ambient_temp_c=20.0):
    """c = 331.3 * sqrt(1 + T / 273.15) in m/s."""
    return 331.3 * math.sqrt(1.0 + _number(ambient_temp_c, 'ambient_temp_c') / 273.15)


def _circle(diameter):
    return math.pi * (diameter / 2) ** 2


def circular_area_cm2(diameter_cm, port_count=1):
    """The area of all circular ports together in cm2."""
    return _count(port_count) * _circle(_number(diameter_cm, 'diameter_cm'))


def slot_area_cm2(slot_width_cm, slot_height_cm, port_count=1):
    """The area of all slots together in cm2."""
    return (_count(port_count) * _number(slot_width_cm, 'slot_width_cm')
            * _number(slot_height_cm, 'slot_height_cm'))


def equivalent_diameter_cm(area_cm2):
    """The diameter of the circle with the area of one port: sqrt(4 * A_single / pi)."""
    return math.sqrt(4 * _number(area_cm2, 'area_cm2', MATH_LIMITS) / math.pi)


def slot_aspect_ratio(slot_width_cm, slot_height_cm):
    """The longer side over the shorter one, 1 or more."""
    sides = _number(slot_width_cm, 'slot_width_cm'), _number(slot_height_cm, 'slot_height_cm')
    return max(sides) / min(sides)


def end_correction_factor(flaring):
    """k of both ends together; the correction is k * d_eq."""
    return END_CORRECTIONS[_flaring(flaring)]


def effective_length_m(area_cm2, vb_liters, fb_hz, ambient_temp_c=20.0):
    """L_eff = c^2 * A_port / (4 * pi^2 * F_b^2 * V_b) in m, for the area of all ports together."""
    area = _number(area_cm2, 'area_cm2', MATH_LIMITS) / 1e4
    volume, tuning = _number(vb_liters, 'vb_liters') / 1000, _number(fb_hz, 'fb_hz')
    return speed_of_sound(ambient_temp_c) ** 2 * area / (4 * math.pi ** 2 * tuning ** 2 * volume)


def physical_length_m(l_eff_m, d_eq_cm, flaring='unflared'):
    """L_phys = L_eff - k * d_eq in m. It is 0 or less where no port can reach the tuning."""
    return (_number(l_eff_m, 'l_eff_m', MATH_LIMITS)
            - end_correction_factor(flaring) * _number(d_eq_cm, 'd_eq_cm', MATH_LIMITS) / 100)


# ---- air -----------------------------------------------------------------------------------------
def peak_volume_velocity(sd_cm2, xmax_mm, fb_hz, trim_db=0.0):
    """U_peak = 2 * pi * F_b * S_d * X_max * 10^(trim_db / 20) in m3/s."""
    displaced = _number(sd_cm2, 'sd_cm2') / 1e4 * _number(xmax_mm, 'xmax_mm') / 1000
    return 2 * math.pi * _number(fb_hz, 'fb_hz') * displaced * 10 ** (_number(trim_db, 'trim_db') / 20)


def port_velocity(u_peak_m3s, area_cm2):
    """The peak velocity of the air in m/s: U_peak / A_port."""
    return _number(u_peak_m3s, 'u_peak_m3s', MATH_LIMITS) / (_number(area_cm2, 'area_cm2', MATH_LIMITS) / 1e4)


def velocity_limits(flaring):
    """(PASS below this, FAIL above this) in m/s."""
    return FLARED_MPS if _flaring(flaring).startswith('flared') else UNFLARED_MPS


def chuffing_verdict(v_port_mps, flaring='unflared'):
    """PASS, WARN or FAIL for a peak velocity. Both limits themselves warn."""
    velocity, (quiet, loud) = _number(v_port_mps, 'v_port_mps', MATH_LIMITS), velocity_limits(flaring)
    return 'PASS' if velocity < quiet else 'WARN' if velocity <= loud else 'FAIL'


def minimum_area_cm2(u_peak_m3s, flaring='unflared'):
    """A_min = U_peak / v_pass in cm2, for all ports together. It is exactly on the limit, so stay above it."""
    return _number(u_peak_m3s, 'u_peak_m3s', MATH_LIMITS) / velocity_limits(flaring)[0] * 1e4


def recommend_trim(v_port_mps, flaring='unflared', trim_db=0.0):
    """(trim in dB, whether it is enough) that brings the velocity below the PASS limit, rounded down to 0.1 dB.

    ``v_port_mps`` is the velocity with the present ``trim_db``, and the result replaces that. It is never above it.
    """
    velocity, trim = _number(v_port_mps, 'v_port_mps', MATH_LIMITS), _number(trim_db, 'trim_db')
    quiet, lowest = velocity_limits(flaring)[0], LIMITS['trim_db'][0]

    def left(wanted):
        return velocity * 10 ** ((wanted - trim) / 20)
    wanted = _floor(trim + (min(0.0, 20 * math.log10(quiet / velocity)) if velocity else 0.0))
    if left(wanted) >= quiet:               # a trim right on the limit
        wanted = _floor(wanted - 0.1)
    wanted = max(lowest, wanted)
    return wanted, left(wanted) < quiet


# ---- pipe, shape and high-pass -------------------------------------------------------------------
def pipe_resonance_hz(l_eff_m, ambient_temp_c=20.0):
    """The first standing wave along the port in Hz: c / (2 * L_eff)."""
    return speed_of_sound(ambient_temp_c) / (2 * _number(l_eff_m, 'l_eff_m', MATH_LIMITS))


def pipe_verdict(f_pipe_hz, crossover_hz):
    """FAIL below 1.5 times the crossover, WARN below 2.5 times, else PASS."""
    pipe, crossover = _number(f_pipe_hz, 'f_pipe_hz', MATH_LIMITS), _number(crossover_hz, 'crossover_hz')
    return ('FAIL' if pipe < FAIL_PIPE_RATIO * crossover else 'WARN' if pipe < PASS_PIPE_RATIO * crossover else 'PASS')


def aspect_verdict(aspect_ratio):
    """WARN above 8:1 and FAIL above 16:1."""
    ratio = _number(aspect_ratio, 'aspect_ratio', MATH_LIMITS)
    return 'FAIL' if ratio > FAIL_ASPECT + TOLERANCE else 'WARN' if ratio > WARN_ASPECT + TOLERANCE else 'PASS'


def _longest_m(vb_liters):
    """The longest port that is taken to fit without a fold."""
    return LONG_PORT_EDGES * (_number(vb_liters, 'vb_liters') / 1000) ** (1 / 3)


def length_verdict(l_phys_m, vb_liters):
    """FAIL at 0 or less, WARN below 2 cm or above 1.5 edges of a cube of this volume, else PASS."""
    length = _number(l_phys_m, 'l_phys_m', MATH_LIMITS)
    if length <= 0:
        return 'FAIL'
    return 'WARN' if length < SHORT_PORT_M or length > _longest_m(vb_liters) else 'PASS'


def subsonic_floor_hz(fb_hz):
    """The lowest safe corner of the subsonic high-pass: max(18 Hz, 0.75 * F_b)."""
    return max(MIN_SUBSONIC_HZ, MIN_SUBSONIC_RATIO * _number(fb_hz, 'fb_hz'))


def subsonic_verdict(subsonic_hz, fb_hz, subsonic_enabled=True):
    """FAIL without a high-pass or below its floor, WARN above 0.95 * F_b, else PASS. None and 0 mean none."""
    corner, floor = _subsonic(subsonic_hz), subsonic_floor_hz(fb_hz)
    if not _flag(subsonic_enabled, 'subsonic_enabled') or corner is None or corner < floor - TOLERANCE:
        return 'FAIL'
    return 'WARN' if corner > MAX_SUBSONIC_RATIO * fb_hz + TOLERANCE else 'PASS'


def render_camilladsp_yaml(subsonic_hz, limiter_dbfs=-1.0, trim_db=0.0):
    """A checked CamillaDSP snippet: a Gain if ``trim_db`` is below 0, the subsonic high-pass, and the limiter last."""
    trim, ceiling, corner = _number(trim_db, 'trim_db'), _number(limiter_dbfs, 'limiter_dbfs'), _subsonic(subsonic_hz)
    if corner is None or corner < MIN_SUBSONIC_HZ:
        raise PortVelocityAdvisorError(f'subsonic_hz: must be at least {MIN_SUBSONIC_HZ:g} Hz, as a ported box is '
                                       'never played without a subsonic high-pass')
    names, lines = ['port_subsonic', 'port_limiter'], ['filters:']
    if trim < 0:
        names.insert(0, 'port_trim')
        lines += ['  port_trim:', '    type: Gain', '    parameters:',
                  f"      gain: {max(LIMITS['trim_db'][0], _floor(trim)):.1f}", '      scale: dB']
    lines += ['  port_subsonic:', '    type: BiquadCombo', '    parameters:', '      type: ButterworthHighpass',
              f'      freq: {corner!r}', f'      order: {HIGHPASS_ORDER}',
              '  port_limiter:', '    type: Limiter', '    parameters:',
              f"      clip_limit: {max(LIMITS['limiter_dbfs'][0], _floor(ceiling)):.1f}", '      soft_clip: false',
              'pipeline:', '  - type: Filter', '    channels: [0]  # the outputs that play this subwoofer',
              f"    names: [{', '.join(names)}]"]
    text = '\n'.join(lines) + '\n'
    assert_cut_only(trim, ceiling, text)
    return text


# ---- data ----------------------------------------------------------------------------------------
class _Plain:
    """to_dict() for the parts of the report."""

    def to_dict(self):
        """The values as plain JSON, rounded."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class PortSetup:
    """The checked inputs. ``diameter_cm`` belongs to a circular port, the two slot sizes to a slot.

    ``flaring`` is stored under its canonical name. ``subsonic_hz`` of None or 0 means that there is no high-pass.
    """

    port_type: str
    vb_liters: float
    fb_hz: float
    sd_cm2: float
    xmax_mm: float
    diameter_cm: Optional[float] = None
    slot_width_cm: Optional[float] = None
    slot_height_cm: Optional[float] = None
    port_count: int = 1
    flaring: str = 'unflared'
    crossover_hz: float = 80.0
    subsonic_hz: Optional[float] = None
    subsonic_enabled: bool = True
    limiter_dbfs: float = -1.0
    trim_db: float = 0.0
    ambient_temp_c: float = 20.0
    play_cap_min: float = PLAY_CAP_MIN

    def __post_init__(self):
        _choice(self.port_type, 'port_type', PORT_TYPES)
        for kind, names in DIMENSIONS.items():
            for name in names:
                value = getattr(self, name)
                if kind == self.port_type and value is None:
                    raise PortVelocityAdvisorError(f'{name}: is required for a {kind} port', 'missing_field')
                if kind != self.port_type and value is not None:
                    raise PortVelocityAdvisorError(f'{name}: is only for a {kind} port')
        for name in LIMITS:
            if getattr(self, name) is not None or name not in (*DIMENSIONS['circular'], *DIMENSIONS['slot']):
                object.__setattr__(self, name, _number(getattr(self, name), name))
        object.__setattr__(self, 'flaring', _flaring(self.flaring))
        if self.flaring == 'slot_boundary' and self.port_type != 'slot':
            raise PortVelocityAdvisorError('flaring: slot_boundary is only for a slot port')
        _count(self.port_count)
        _flag(self.subsonic_enabled, 'subsonic_enabled')
        object.__setattr__(self, 'subsonic_hz', _subsonic(self.subsonic_hz))
        object.__setattr__(self, 'play_cap_min', _play_cap(self.play_cap_min))
        if self.fb_hz >= self.crossover_hz:
            raise PortVelocityAdvisorError('fb_hz: must be below crossover_hz, or the port has nothing to play')
        if self.subsonic_hz is not None and self.subsonic_hz >= self.crossover_hz:
            raise PortVelocityAdvisorError('subsonic_hz: must be below crossover_hz, or nothing is left to play')

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class PortGeometry(_Plain):
    """The opening. ``aspect_ratio`` is None for a circular port."""

    area_single_cm2: float
    area_total_cm2: float
    equivalent_diameter_cm: float
    aspect_ratio: Optional[float]


@dataclasses.dataclass(frozen=True)
class Helmholtz(_Plain):
    """The length for the tuning. ``l_phys_m`` is 0 or less where no port can reach it."""

    speed_of_sound_mps: float
    end_correction_k: float
    end_correction_cm: float
    l_eff_m: float
    l_eff_cm: float
    l_phys_m: float
    l_phys_cm: float
    longest_straight_cm: float


@dataclasses.dataclass(frozen=True)
class AirVelocity(_Plain):
    """The air in the port at the tuning, with the trim."""

    displaced_volume_cm3: float
    u_peak_m3s: float
    v_port_mps: float
    mach: float
    pass_below_mps: float
    fail_above_mps: float


@dataclasses.dataclass(frozen=True)
class PipeResonance(_Plain):
    """The standing wave along the port against the crossover."""

    f_pipe_hz: float
    crossover_hz: float
    ratio: float
    max_crossover_hz: float


@dataclasses.dataclass(frozen=True)
class Subsonic(_Plain):
    """The high-pass. ``corner_hz`` is None if there is none or if it is disabled."""

    corner_hz: Optional[float]
    floor_hz: float
    recommended_hz: float


@dataclasses.dataclass(frozen=True)
class SafePort(_Plain):
    """The smallest port that is quiet at this drive.

    ``min_area_cm2`` is exactly on the PASS limit and ``recommended_area_cm2`` has 5 % more, both for all ports
    together. The sizes are rounded up to 0.1 cm and are alternatives: one circular port, ``port_count`` circular ports
    or ``port_count`` slots. ``length_cm`` and ``f_pipe_hz`` belong to ``port_count`` ports of the present type and
    flaring; a length of 0 or less means that they do not fit this box and tuning.
    """

    min_area_cm2: float
    recommended_area_cm2: float
    single_diameter_cm: float
    diameter_per_port_cm: float
    slot_width_cm: float
    slot_height_cm: float
    length_cm: float
    f_pipe_hz: float


@dataclasses.dataclass(frozen=True)
class SafeSettings(_Plain):
    """The settings for the box as it is. ``recommended_trim_db`` replaces ``trim_db`` and is never above it.

    ``trim_reaches`` is False where even -60 dB would not be quiet.
    """

    recommended_trim_db: float
    trim_reaches: bool
    subsonic_hz: float
    limiter_dbfs: float
    camilladsp_yaml: str


@dataclasses.dataclass(frozen=True)
class Finding(_Plain):
    """One judgement."""

    code: str
    category: str
    severity: str
    message: str
    recommendations: tuple = ()


@dataclasses.dataclass(frozen=True)
class PortVelocityReport:
    """The judged port."""

    preset: Optional[str]
    setup: PortSetup
    port: PortGeometry
    helmholtz: Helmholtz
    air: AirVelocity
    pipe: PipeResonance
    subsonic: Subsonic
    safe_port: SafePort
    safe_settings: SafeSettings
    findings: tuple

    @property
    def status(self):
        """The worst severity of all findings."""
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    def recommendations(self):
        """What to do about everything that did not pass, the failures first and nothing twice."""
        return tuple(dict.fromkeys(text for level in ('FAIL', 'WARN') for item in self.findings
                                   if item.severity == level for text in item.recommendations))

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
                'ok': self.ok, 'status': self.status, 'preset': self.preset, 'inputs': self.setup.to_dict(),
                **{name: getattr(self, name).to_dict() for name in ('port', 'helmholtz', 'air', 'pipe', 'subsonic',
                                                                    'safe_port', 'safe_settings')},
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


# ---- audit ---------------------------------------------------------------------------------------
def _geometry(setup):
    if setup.port_type == 'circular':
        single, ratio = circular_area_cm2(setup.diameter_cm), None
    else:
        single = slot_area_cm2(setup.slot_width_cm, setup.slot_height_cm)
        ratio = slot_aspect_ratio(setup.slot_width_cm, setup.slot_height_cm)
    return PortGeometry(single, single * setup.port_count, equivalent_diameter_cm(single), ratio)


def _helmholtz(setup, port):
    factor = end_correction_factor(setup.flaring)
    effective = effective_length_m(port.area_total_cm2, setup.vb_liters, setup.fb_hz, setup.ambient_temp_c)
    physical = physical_length_m(effective, port.equivalent_diameter_cm, setup.flaring)
    return Helmholtz(speed_of_sound(setup.ambient_temp_c), factor, factor * port.equivalent_diameter_cm, effective,
                     effective * 100, physical, physical * 100, _longest_m(setup.vb_liters) * 100)


def _safe_port(setup, air):
    smallest = minimum_area_cm2(air.u_peak_m3s, setup.flaring)
    wanted = smallest * AREA_MARGIN
    each = wanted / setup.port_count
    single, per_port = (_ceil(math.sqrt(4 * area / math.pi)) for area in (wanted, each))
    height = _ceil(math.sqrt(each / SLOT_ASPECT))
    width = _ceil(max(height, each / height))
    # The sizes as they are built, which are rounded up.
    built = _circle(per_port) if setup.port_type == 'circular' else width * height
    volume = setup.vb_liters / 1000
    effective = (speed_of_sound(setup.ambient_temp_c) ** 2 * built * setup.port_count / 1e4
                 / (4 * math.pi ** 2 * setup.fb_hz ** 2 * volume))
    correction = end_correction_factor(setup.flaring) * math.sqrt(4 * built / math.pi)
    return SafePort(smallest, wanted, single, per_port, width, height, effective * 100 - correction,
                    speed_of_sound(setup.ambient_temp_c) / (2 * effective))


def _safe_settings(setup, air, subsonic):
    trim, reaches = recommend_trim(air.v_port_mps, setup.flaring, setup.trim_db)
    ceiling = max(LIMITS['limiter_dbfs'][0], _floor(setup.limiter_dbfs))
    return SafeSettings(trim, reaches, subsonic.recommended_hz, ceiling,
                        render_camilladsp_yaml(subsonic.recommended_hz, ceiling, trim))


def _judge_chuffing(setup, air, safe, settings):
    level = chuffing_verdict(air.v_port_mps, setup.flaring)
    text = f'The air in the port reaches {air.v_port_mps:.2f} m/s (Mach {air.mach:.3f}) at {setup.fb_hz:g} Hz'
    if level == 'PASS':
        return Finding('PORT_VELOCITY_OK', 'chuffing', level, f'{text}, below {air.pass_below_mps:g} m/s.')
    count = setup.port_count
    size = (f'{safe.diameter_per_port_cm:.1f} cm diameter' if setup.port_type == 'circular' else
            f'{safe.slot_width_cm:.1f} x {safe.slot_height_cm:.1f} cm')
    rebuild = (f'Use at least {safe.recommended_area_cm2:.0f} cm2 of port, for example {count} of {size}')
    if safe.length_cm <= 0:
        rebuild += '. That does not fit this tuning, so it also needs a smaller box or a lower tuning.'
    else:
        rebuild += f', each {safe.length_cm:.1f} cm long.'
        if (pipe_verdict(safe.f_pipe_hz, setup.crossover_hz) != 'PASS'
                or safe.length_cm / 100 > _longest_m(setup.vb_liters)):
            rebuild += (f' That port is long and resonates at {safe.f_pipe_hz:.0f} Hz, so less drive or a larger box '
                        'is the better way.')
    trim = (f'If the port has to stay, set the trim to {settings.recommended_trim_db:.1f} dB (now {setup.trim_db:g} '
            'dB).' if settings.trim_reaches else 'No trim makes this port quiet: it has to be rebuilt.')
    advice = [rebuild, trim]
    if velocity_limits(setup.flaring) == UNFLARED_MPS and chuffing_verdict(air.v_port_mps, 'flared_both') == 'PASS':
        advice.insert(1, f'Flares at both ends would also do, as they are quiet up to {FLARED_MPS[0]:g} m/s.')
    if level == 'WARN':
        return Finding('PORT_NEAR_CHUFFING', 'chuffing', level, f'{text}, from {air.pass_below_mps:g} to '
                       f'{air.fail_above_mps:g} m/s: it can chuff on loud, low notes.', tuple(advice))
    return Finding('PORT_CHUFFING', 'chuffing', level, f'{text}, above {air.fail_above_mps:g} m/s: it chuffs audibly '
                   'and compresses the bass.', tuple(advice))


def _judge_length(setup, tuning):
    level, length = length_verdict(tuning.l_phys_m, setup.vb_liters), tuning.l_phys_cm
    text = (f'For {setup.fb_hz:g} Hz in {setup.vb_liters:g} l each port has to be {length:.1f} cm long '
            f'({tuning.l_eff_cm:.1f} cm effective)')
    if level == 'PASS':
        return Finding('PORT_LENGTH_OK', 'port_length', level, text + '.')
    larger = ('Use a larger port, a smaller box or a lower tuning.',)
    if level == 'FAIL':
        return Finding('PORT_IMPOSSIBLE', 'port_length', level, f'{text}: the end correction alone is longer, so no '
                       'port of this size reaches this tuning.', larger)
    if tuning.l_phys_m < SHORT_PORT_M:
        return Finding('PORT_TOO_SHORT', 'port_length', level, f'{text}, hardly more than a hole in the panel. The '
                       'end correction decides the tuning then, and that is not exact.', larger)
    return Finding('PORT_TOO_LONG', 'port_length', level, f'{text}, more than the {tuning.longest_straight_cm:.0f} cm '
                   'that go into a box of this size without a fold.',
                   ('Fold the port with wide bends and add its volume to the box, or use a larger box or a higher '
                    'tuning.',))


def _judge_pipe(pipe):
    level = pipe_verdict(pipe.f_pipe_hz, pipe.crossover_hz)
    text = (f'The port resonates as a pipe at {pipe.f_pipe_hz:.0f} Hz, {pipe.ratio:.2f} times the crossover at '
            f'{pipe.crossover_hz:g} Hz')
    if level == 'PASS':
        return Finding('PIPE_RESONANCE_OK', 'pipe_resonance', level, text + '.')
    advice = ['Make the port shorter: a larger box, a higher tuning, or a smaller port as far as the velocity allows.']
    if pipe.max_crossover_hz >= LIMITS['crossover_hz'][0]:
        advice.insert(0, f'Lower the crossover to {pipe.max_crossover_hz:g} Hz or less, if the main speakers reach '
                      'that far down.')
    if level == 'WARN':
        return Finding('PIPE_RESONANCE_NEAR', 'pipe_resonance', level, f'{text}: the crossover damps it only a little.',
                       tuple(advice))
    return Finding('PIPE_RESONANCE_LEAK', 'pipe_resonance', level, f'{text}: it leaks right into the passband.',
                   tuple(advice))


def _judge_aspect(ratio):
    level, text = aspect_verdict(ratio), f'The slot has an aspect ratio of {ratio:.1f}:1'
    if level == 'PASS':
        return Finding('SLOT_ASPECT_OK', 'slot_aspect', level, text + '.')
    advice = (f'Use a slot of the same area with at most {WARN_ASPECT:g}:1.',)
    if level == 'WARN':
        return Finding('SLOT_THIN', 'slot_aspect', level, f'{text}, above {WARN_ASPECT:g}:1: friction at the walls '
                       'takes away some of its area.', advice)
    return Finding('SLOT_PINCHED', 'slot_aspect', level, f'{text}, above {FAIL_ASPECT:g}:1: friction at the walls '
                   'chokes it.', advice)


def _judge_subsonic(setup, subsonic):
    level = subsonic_verdict(setup.subsonic_hz, setup.fb_hz, setup.subsonic_enabled)
    advice = (f'Set a subsonic high-pass of 24 dB per octave at {subsonic.recommended_hz:g} Hz before anything is '
              'played.',)
    if subsonic.corner_hz is None:
        return Finding('SUBSONIC_MISSING', 'subsonic', level, 'There is no active subsonic high-pass: below '
                       f'{setup.fb_hz:g} Hz nothing holds the cone, and it leaves its safe excursion.', advice)
    text = f'The subsonic high-pass is at {subsonic.corner_hz:g} Hz'
    if level == 'FAIL':
        return Finding('SUBSONIC_TOO_LOW', 'subsonic', level, f'{text}, below the {subsonic.floor_hz:g} Hz that a box '
                       f'tuned to {setup.fb_hz:g} Hz needs: the cone unloads below the tuning.', advice)
    if level == 'WARN':
        if subsonic.recommended_hz >= subsonic.corner_hz:
            advice = (f'Keep it: {MIN_SUBSONIC_HZ:g} Hz is the lowest safe corner. Only a higher tuning gives the bass '
                      'back.',)
        return Finding('SUBSONIC_TOO_HIGH', 'subsonic', level, f'{text}, above {MAX_SUBSONIC_RATIO:g} of the tuning '
                       f'at {setup.fb_hz:g} Hz: it takes away the bass that the port is for.', advice)
    return Finding('SUBSONIC_OK', 'subsonic', level, f'{text}, at or above its floor of {subsonic.floor_hz:g} Hz.')


def _merge_preset(preset, stated):
    """The stated values over those of the preset, which loses what does not go with another port type."""
    if preset is None:
        return stated
    base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
    del base['description']
    kind = stated.get('port_type', base['port_type'])
    if kind != base['port_type']:
        for name in DIMENSIONS[base['port_type']]:
            del base[name]
        if base['flaring'] == 'slot_boundary':
            del base['flaring']
    return {**base, **stated}


def audit_port_velocity(preset=None, **values):
    """Judge one ported box and return a PortVelocityReport.

    The arguments are the fields of ``PortSetup``; they replace those of the ``preset``. None stands for a value that is
    not given, except for ``subsonic_hz``, where None and 0 say that there is no high-pass. The status is the worst
    severity of all findings. Raises ValueError for invalid values.
    """
    fields = {field.name: field for field in dataclasses.fields(PortSetup)}
    for name in values:
        if name not in fields:
            raise PortVelocityAdvisorError(f'{name}: is not a known argument', 'unknown_field')
    merged = _merge_preset(preset, {name: value for name, value in values.items()
                                    if value is not None or name == 'subsonic_hz'})
    for name, field in fields.items():
        if name not in merged and field.default is dataclasses.MISSING:
            raise PortVelocityAdvisorError(f'{name}: is required without a preset', 'missing_field')
    setup = PortSetup(**merged)

    port = _geometry(setup)
    tuning = _helmholtz(setup, port)
    flow = peak_volume_velocity(setup.sd_cm2, setup.xmax_mm, setup.fb_hz, setup.trim_db)
    velocity = port_velocity(flow, port.area_total_cm2)
    air = AirVelocity(setup.sd_cm2 * setup.xmax_mm / 10, flow, velocity, velocity / tuning.speed_of_sound_mps,
                      *velocity_limits(setup.flaring))
    resonance = pipe_resonance_hz(tuning.l_eff_m, setup.ambient_temp_c)
    pipe = PipeResonance(resonance, setup.crossover_hz, resonance / setup.crossover_hz,
                         _floor(resonance / PASS_PIPE_RATIO))
    corner, floor = setup.subsonic_hz if setup.subsonic_enabled else None, subsonic_floor_hz(setup.fb_hz)
    good = subsonic_verdict(setup.subsonic_hz, setup.fb_hz, setup.subsonic_enabled) == 'PASS'
    subsonic = Subsonic(corner, floor, max(corner, floor) if good else _ceil(floor))
    safe = _safe_port(setup, air)
    settings = _safe_settings(setup, air, subsonic)

    findings = [_judge_chuffing(setup, air, safe, settings), _judge_length(setup, tuning), _judge_pipe(pipe)]
    if port.aspect_ratio is not None:
        findings.append(_judge_aspect(port.aspect_ratio))
    findings += [_judge_subsonic(setup, subsonic),
                 Finding('LIMITS_OK', 'limits', 'PASS', f'The trim of {setup.trim_db:g} dB only cuts, and the limiter '
                         f'at {setup.limiter_dbfs:g} dBFS and the play cap of {setup.play_cap_min:g} min are within '
                         'the safe bounds.')]
    return PortVelocityReport(preset, setup, port, tuning, air, pipe, subsonic, safe, settings, tuple(findings))


def list_presets():
    """The values of all presets by name, as a copy."""
    return {name: copy.deepcopy(values) for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<30} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    inputs, port, tuning, air = report['inputs'], report['port'], report['helmholtz'], report['air']
    pipe, subsonic, safe, settings = (report[name] for name in ('pipe', 'subsonic', 'safe_port', 'safe_settings'))
    size = (f"{inputs['diameter_cm']:g} cm" if inputs['port_type'] == 'circular' else
            f"{inputs['slot_width_cm']:g} x {inputs['slot_height_cm']:g} cm")
    per_port = (f"{inputs['port_count']} x {safe['diameter_per_port_cm']:.1f} cm, or " if inputs['port_count'] > 1
                else '')
    corner = 'none' if subsonic['corner_hz'] is None else f"{subsonic['corner_hz']:g} Hz"
    lines = [f"Port velocity: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Box                {inputs['vb_liters']:g} l tuned to {inputs['fb_hz']:g} Hz, crossover at "
             f"{inputs['crossover_hz']:g} Hz, {inputs['ambient_temp_c']:g} C",
             f"  Driver             Sd {inputs['sd_cm2']:g} cm2, Xmax {inputs['xmax_mm']:g} mm, trim "
             f"{inputs['trim_db']:g} dB",
             f"  Port               {inputs['port_count']} x {inputs['port_type']} {size}, {inputs['flaring']}, "
             f"{port['area_total_cm2']:.1f} cm2 in total",
             f"  Length             {tuning['l_phys_cm']:.1f} cm each, {tuning['l_eff_cm']:.1f} cm effective "
             f"(k {tuning['end_correction_k']:.3f})",
             f"  Air velocity       {air['v_port_mps']:.2f} m/s, Mach {air['mach']:.3f}; pass below "
             f"{air['pass_below_mps']:g}, fail above {air['fail_above_mps']:g} m/s",
             f"  Pipe resonance     {pipe['f_pipe_hz']:.0f} Hz, {pipe['ratio']:.2f} times the crossover",
             f"  Subsonic           {corner}, at least {subsonic['floor_hz']:g} Hz needed",
             f"  Smallest area      {safe['min_area_cm2']:.1f} cm2 for this drive, {safe['recommended_area_cm2']:.1f} "
             'cm2 recommended:',
             f"                     1 x {safe['single_diameter_cm']:.1f} cm, or {per_port}{inputs['port_count']} x "
             f"{safe['slot_width_cm']:.1f} x {safe['slot_height_cm']:.1f} cm",
             f"  Limits             limiter {inputs['limiter_dbfs']:g} dBFS, play cap {inputs['play_cap_min']:g} min",
             'Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Recommendations:', report['recommendations']), ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    lines += ['CamillaDSP snippet for this box as it is (cut-only, not applied):',
              *('  ' + line for line in settings['camilladsp_yaml'].splitlines())]
    return '\n'.join([*lines, report['safety_note']])


def _write(text, stream):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    if stream is None:                              # closed from the start
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


def _emit(text):
    _write(text, sys.stdout)


def _complain(message):
    """One line on stderr."""
    _write(f'error: {message}', sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(' '.join(message.split()))
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _subsonic_option(text):
    try:
        return None if text.lower() == 'none' else float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be a number or none, not {text!r}') from None


_HELP = {
    'port_type': ', '.join(PORT_TYPES),
    'flaring': 'unflared (default; unflared_both is the same), flared_one, flared_both, or slot_boundary for a slot '
               'that shares three walls with the box',
    'diameter_cm': 'inner diameter of a circular port', 'slot_width_cm': 'inner width of a slot',
    'slot_height_cm': 'inner height of a slot', 'port_count': f'number of equal ports, 1 to {MAX_PORTS} (default 1)',
    'vb_liters': 'net volume of the box', 'fb_hz': 'tuning of the port, 10 to 100',
    'sd_cm2': 'effective area of the cone', 'xmax_mm': 'linear excursion of the cone, one way',
    'crossover_hz': 'crossover to the main speakers, 30 to 250 (default 80)',
    'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1 (default -1)', 'trim_db': 'trim, 0 or less (default 0)',
    'ambient_temp_c': 'garage temperature, -20 to 60 (default 20)',
    'play_cap_min': 'play cap, at most 240 (default)'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.port_velocity_advisor', allow_abbrev=False,
        description='Calculate the air velocity, length and pipe resonance of a subwoofer port, and check its subsonic '
                    'high-pass. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments. '
               'It stays the same if the reader of the output, like head, leaves early.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    which.add_argument('--all', action='store_true', help='audit every preset; other options replace their values')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    for name, text in _HELP.items():
        kind = int if name == 'port_count' else float if name in LIMITS or name == 'play_cap_min' else str
        parser.add_argument('--' + name.replace('_', '-'), dest=name, type=kind,
                            metavar='NAME' if kind is str else 'N', help=text)
    highpass = parser.add_mutually_exclusive_group()
    highpass.add_argument('--subsonic-hz', type=_subsonic_option, metavar='N', default=argparse.SUPPRESS,
                          help='corner of the subsonic high-pass; 0 or none if there is none, which fails')
    highpass.add_argument('--no-subsonic', dest='subsonic_enabled', action='store_const', const=False,
                          help='the subsonic high-pass is disabled, which fails')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true',
                        help='print only the cut-only CamillaDSP snippet of one audit; the exit status stays that of '
                             'the audit')
    return parser


def _run_all(options, as_json):
    reports = [audit_port_velocity(**{**options, 'preset': name}).to_dict() for name in PRESETS]
    status = _worst(item['status'] for item in reports)
    if as_json:
        _emit(json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                          'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports},
                         indent=2, allow_nan=False))
    else:
        summary = [f"  {item['status']}  {item['preset']:<30} {item['air']['v_port_mps']:>6.2f} m/s  "
                   f"{item['helmholtz']['l_phys_cm']:>6.1f} cm  {item['pipe']['f_pipe_hz']:>5.0f} Hz"
                   for item in reports]
        _emit('\n'.join(['\n\n'.join(map(_report_text, reports)), '\nSummary:', *summary]))
    return 1 if status == 'FAIL' else 0


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values.

    That holds also if the reader of the output leaves early.
    """
    parser = _parser()
    options = vars(parser.parse_args(argv))
    as_json, as_yaml, listing, every = (options.pop(name) for name in ('json', 'emit_yaml', 'list_presets', 'all'))
    if as_yaml and (listing or every):
        parser.error('--emit-yaml needs one audit, not --all or --list-presets')
    if listing:
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        if every:
            return _run_all(options, as_json)
        report = audit_port_velocity(**options)
        if as_yaml:
            text = report.safe_settings.camilladsp_yaml
            assert_cut_only(camilladsp_yaml=text)
    except PortVelocityAdvisorError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        _complain(error.message)
        return 2
    if as_yaml:
        _emit(text.rstrip('\n'))
    else:
        values = report.to_dict()
        _emit(json.dumps(values, indent=2, allow_nan=False) if as_json else _report_text(values))
    return 0 if report.ok else 1


if __name__ == '__main__':
    sys.exit(main())
