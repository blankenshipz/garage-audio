"""Voice-coil heating, thermal power compression and a safe long-session drive for garage speakers (stdlib only).

``audit_thermal_compression(...)`` judges one driver at one drive level over one session. It takes the fields of
``ThermalSetup`` and an optional ``preset``, and returns a frozen ``ThermalCompressionReport``; ``to_dict()`` is plain
JSON. The parts are also there on their own: ``wire_alpha``, ``hot_resistance``, ``average_power``, ``rms_voltage``,
``dissipated_power``, ``steady_state_temperature``, ``equilibrium_residual``, ``coil_temperature``,
``power_compression_db``, ``spl_loss_db``, ``q_drift``, ``thermal_verdict``, ``safe_average_power``,
``recommend_limiter``, ``render_camilladsp_yaml``, ``assert_cut_only`` and ``list_presets``.

Every invalid value raises ``ThermalCompressionAdvisorError``, a ``ValueError`` whose message starts with the name of
the parameter. Bools, NaN, infinities and texts are no numbers.

Drive, at a constant voltage:

* P_avg_cold = peak_drive_w * 10^(-crest_factor_db / 10), into the resistance at 20 C. ``peak_drive_w`` is the peak
  power of a signal that just reaches ``limiter_dbfs``, with ``trim_db`` at 0 dB.
* ``trim_db`` then lowers the whole signal: P_diss_cold = P_avg_cold * 10^(trim_db / 10) and
  V_rms = sqrt(P_diss_cold * R_20). ``peq_gains_db`` are checked but not counted as cooling, because the part of the
  power in their bands is not known.

Heat, as one lump (coil to ambient):

* R(T) = R_20 * (1 + alpha * (T - 20 C)), alpha 0.00393 / C for ``copper`` and 0.00403 / C for ``aluminum`` and
  ``ccaw``. P(T) = V_rms^2 / R(T), so a hot coil takes less power and the temperature limits itself.
* Steady state: T_ss - T_amb = P(T_ss) * R_th. With the rise x = T_ss - T_amb, r = 1 + alpha * (T_amb - 20) and
  c = V_rms^2 * R_th / R_20 this is alpha x^2 + r x - c = 0, whose only root that is not negative is
  x = 2 c / (r + sqrt(r^2 + 4 alpha c)). That form loses no digits for a small c.
* On the way there: C_th dT/dt = P(T) - (T - T_amb) / R_th, C_th = tau / R_th and T(0) = T_amb. RK4 integrates it for
  the distance e = T_ss - T, for which it reads de/dt = -e * alpha * (T - T_neg) / (tau * R(T) / R_20) with the other
  root T_neg. So e shrinks at every step, and T rises and never passes T_ss. The steps do not depend on the length of
  the session, so a longer one is never cooler. After about 40 time constants T equals T_ss as a float.

Loss, against 20 C unless stated:

* compression_db = 10 log10(R(T) / R_20), the loss of electrical power.
* worst_case_spl_loss_db = 20 log10(R(T) / R_20), the loss of SPL above the resonance, where the force falls with the
  current. It already contains the electrical part, so the two are never added. ``ambient_compression_db`` and
  ``net_spl_loss_db`` are the same against the coil at ambient temperature, which is what is heard during a session.
* Hot SPL = sensitivity + 10 log10(P_cold) - worst_case_spl_loss_db.
* Q_es(T) = Q_es * R(T) / R_20 and Q_ts(T) = Q_es(T) * Q_ms / (Q_es(T) + Q_ms). In a sealed box Q_tc rises by the
  same factor as Q_ts. 20 log10 of it is the rise of the response at the resonance against the level above it.

Judgements. T is at the end of the session; every limit counts as reached when it is met exactly, except the two on
power, which must be exceeded:

* FAIL: T >= T_max of the former, or compression >= 4.0 dB, or P(T) > 1.25 * aes_power_w.
* WARN: T_max - T <= 20 C, or T_ss >= T_max, or compression >= 2.5 dB, or P_diss_cold > aes_power_w.
* PASS: everything else.
* Copper has 2.5 dB of compression at 218 C and 4 dB at 405 C, so for the formers known here the temperature always
  speaks first or together with it.

Safe drive: the largest cold average power whose steady state stays 0.1 C inside both T_max - 20 C and 2.5 dB, and that
exceeds aes_power_w neither cold nor hot. It holds for any length of session, so a short one can pass and still show a
``derating_db`` for playing on. The trim does the cooling. The limiter is lowered with it, so that turning up the volume
does not bring the old peaks back; on its own it would only cut peaks and hardly the average. It is always from -12.0 to
-0.1 dBFS.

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
KIND = 'thermal_compression_audit'

REFERENCE_C = 20.0
WIRE_ALPHAS = {'copper': 0.00393, 'aluminum': 0.00403, 'ccaw': 0.00403}
FORMER_MAX_C = {'paper_kraft': 130.0, 'nomex_til': 170.0, 'aluminum': 185.0, 'kapton_polyimide': 200.0,
                'fiberglass_high_temp': 230.0}

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    're_cold_ohm': (0.1, 100.0, 'ohm'), 'aes_power_w': (1.0, 20000.0, 'W'), 'peak_drive_w': (0.01, 20000.0, 'W'),
    'sensitivity_db_1w1m': (75.0, 115.0, 'dB'), 'thermal_resistance_c_per_w': (0.01, 20.0, 'C/W'),
    'thermal_time_constant_s': (1.0, 36000.0, 's'), 'qes_cold': (0.05, 10.0, ''), 'qms': (0.1, 100.0, ''),
    'ambient_temp_c': (-20.0, 60.0, 'C'), 'crest_factor_db': (0.0, 24.0, 'dB'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'trim_db': (-60.0, 0.0, 'dB')}
# For the calculations on their own.
MATH_LIMITS = {'coil_temp_c': (-100.0, 20000.0, 'C'), 'reference_c': (-100.0, 20000.0, 'C'),
               'v_rms': (0.0, 2000.0, 'V'), 'time_s': (0.0, 1e9, 's'), 'average_power_w': (0.0, 20000.0, 'W')}
PLAY_CAP_MIN = 240.0
MAX_PEQ_GAINS = 32
MILESTONES_MIN = (0.0, 5.0, 15.0, 30.0, 60.0, 120.0, 240.0)

# Judgements.
SEVERITIES = ('PASS', 'WARN', 'FAIL')
WARN_MARGIN_C = 20.0
WARN_COMPRESSION_DB, FAIL_COMPRESSION_DB = 2.5, 4.0
FAIL_POWER_RATIO = 1.25
SAFE_GUARD_C = 0.1                          # so that the safe drive is inside the limits and not on them
RK4_STEP = 0.02                             # of the fastest time constant at each step

PRESETS = {
    'winter_garage_bookshelf_rock': {
        'description': 'bookshelf woofer with acoustic rock in a garage at -5 C',
        'ambient_temp_c': -5.0, 'crest_factor_db': 12.0, 'peak_drive_w': 200.0, 'aes_power_w': 60.0,
        're_cold_ohm': 5.6, 'sensitivity_db_1w1m': 86.0, 'thermal_resistance_c_per_w': 1.9,
        'thermal_time_constant_s': 420.0, 'wire_material': 'copper', 'former_class': 'nomex_til', 'qes_cold': 0.45,
        'qms': 4.0, 'session_minutes': 120.0},
    'mild_shop_20c_rock': {
        'description': '10 inch woofer with an aluminum coil and rock in a shop at 20 C',
        'ambient_temp_c': 20.0, 'crest_factor_db': 12.0, 'peak_drive_w': 600.0, 'aes_power_w': 150.0,
        're_cold_ohm': 6.0, 'sensitivity_db_1w1m': 91.0, 'thermal_resistance_c_per_w': 1.0,
        'thermal_time_constant_s': 600.0, 'wire_material': 'aluminum', 'former_class': 'nomex_til', 'qes_cold': 0.4,
        'qms': 5.0, 'session_minutes': 180.0},
    'mild_shop_subwoofer_short_set': {
        'description': '12 inch subwoofer for a set of 30 min at 20 C',
        'ambient_temp_c': 20.0, 'crest_factor_db': 9.0, 'peak_drive_w': 1000.0, 'aes_power_w': 400.0,
        're_cold_ohm': 3.6, 'sensitivity_db_1w1m': 87.0, 'thermal_resistance_c_per_w': 0.55,
        'thermal_time_constant_s': 1200.0, 'wire_material': 'copper', 'former_class': 'kapton_polyimide',
        'qes_cold': 0.5, 'qms': 6.0, 'session_minutes': 30.0},
    'summer_garage_40c_sub_edm': {
        'description': '12 inch subwoofer with compressed EDM in a garage at 40 C',
        'ambient_temp_c': 40.0, 'crest_factor_db': 9.0, 'peak_drive_w': 3500.0, 'aes_power_w': 500.0,
        're_cold_ohm': 3.6, 'sensitivity_db_1w1m': 88.0, 'thermal_resistance_c_per_w': 0.55,
        'thermal_time_constant_s': 1200.0, 'wire_material': 'copper', 'former_class': 'kapton_polyimide',
        'qes_cold': 0.5, 'qms': 6.0, 'session_minutes': 180.0},
    'hot_shop_pa_woofer_club_6db': {
        'description': '15 inch PA woofer with club music of 6 dB crest at 35 C, strongly compressed',
        'ambient_temp_c': 35.0, 'crest_factor_db': 6.0, 'peak_drive_w': 2600.0, 'aes_power_w': 700.0,
        're_cold_ohm': 5.5, 'sensitivity_db_1w1m': 97.0, 'thermal_resistance_c_per_w': 0.52,
        'thermal_time_constant_s': 900.0, 'wire_material': 'copper', 'former_class': 'fiberglass_high_temp',
        'qes_cold': 0.35, 'qms': 7.0, 'session_minutes': 120.0},
    'long_session_4h_pop_9db': {
        'description': 'woofer with modern pop for the whole play cap of 4 hours at 30 C',
        'ambient_temp_c': 30.0, 'crest_factor_db': 9.0, 'peak_drive_w': 1300.0, 'aes_power_w': 200.0,
        're_cold_ohm': 5.8, 'sensitivity_db_1w1m': 90.0, 'thermal_resistance_c_per_w': 1.2,
        'thermal_time_constant_s': 1800.0, 'wire_material': 'copper', 'former_class': 'nomex_til', 'qes_cold': 0.42,
        'qms': 4.5, 'session_minutes': 240.0},
    'summer_40c_paper_bookshelf_pushed': {
        'description': 'small bookshelf woofer with a paper former, pushed hard at 40 C',
        'ambient_temp_c': 40.0, 'crest_factor_db': 9.0, 'peak_drive_w': 500.0, 'aes_power_w': 50.0,
        're_cold_ohm': 5.6, 'sensitivity_db_1w1m': 86.0, 'thermal_resistance_c_per_w': 2.2,
        'thermal_time_constant_s': 420.0, 'wire_material': 'ccaw', 'former_class': 'paper_kraft', 'qes_cold': 0.5,
        'qms': 3.5, 'session_minutes': 120.0},
    'compressed_sine_3db_overload': {
        'description': 'test tone of 3 dB crest, far above the rated power',
        'ambient_temp_c': 22.0, 'crest_factor_db': 3.0, 'peak_drive_w': 800.0, 'aes_power_w': 150.0,
        're_cold_ohm': 6.0, 'sensitivity_db_1w1m': 90.0, 'thermal_resistance_c_per_w': 1.0,
        'thermal_time_constant_s': 600.0, 'wire_material': 'copper', 'former_class': 'aluminum', 'qes_cold': 0.4,
        'qms': 3.0, 'session_minutes': 30.0},
    'unconditioned_45c_sub_runaway': {
        'description': 'subwoofer at 45 C, overdriven with music of 6 dB crest until the coil burns',
        'ambient_temp_c': 45.0, 'crest_factor_db': 6.0, 'peak_drive_w': 6000.0, 'aes_power_w': 500.0,
        're_cold_ohm': 3.4, 'sensitivity_db_1w1m': 88.0, 'thermal_resistance_c_per_w': 0.65,
        'thermal_time_constant_s': 1200.0, 'wire_material': 'copper', 'former_class': 'kapton_polyimide',
        'qes_cold': 0.48, 'qms': 6.0, 'session_minutes': 180.0},
}

ASSUMPTIONS = (
    'Coil and magnet are one lump with one time constant. A real coil heats within seconds on top of a magnet that '
    'takes an hour, so short bursts can be hotter than calculated here.',
    'The impedance is taken as the DC resistance, which is the worst case. Near the resonance it is higher and the '
    'coil takes less power.',
    'The thermal resistance is constant. Cooling by the moving cone and a hot room are not calculated.',
    'The force factor Bl is constant. A hot ferrite or neodymium magnet loses some of it, and the SPL with it.',
    'The former classes are typical temperature limits. The data sheet of the driver comes first.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a '
               'speaker smells hot or fades, turn it down and let it cool. Check any snippet before you load it.')


class ThermalCompressionAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a ThermalCompressionAdvisorError."""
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
        raise ThermalCompressionAdvisorError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _session(value):
    if not _is_finite(value) or not 0 < value <= PLAY_CAP_MIN:
        raise ThermalCompressionAdvisorError(
            f'session_minutes: must be a finite number above 0 and up to the play cap of {PLAY_CAP_MIN:g} min')
    return float(value)


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise ThermalCompressionAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _peq_gains(values):
    if type(values) not in (list, tuple) or len(values) > MAX_PEQ_GAINS:
        raise ThermalCompressionAdvisorError(f'peq_gains_db: must be a list of at most {MAX_PEQ_GAINS} gains in dB')
    return tuple(_number(value, 'trim_db', label=f'peq_gains_db[{index}]') for index, value in enumerate(values))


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
    """Down to 0.1 dB: a rounded level is never louder than the exact one."""
    return math.floor(_tidy(value * 10)) / 10 + 0.0


def _db(ratio):
    return 10 * math.log10(ratio)


# ---- cut-only invariant --------------------------------------------------------------------------
_YAML_KEY = r'''(?<![\w-])["']?{}["']?[^\S\n]*:[^\S\n]*([^\s,}}\]#]*)'''
# No shelves: with a high Q they boost next to their corner, also with a negative gain.
_YAML_TYPES = ('Filter', 'Gain', 'Limiter', 'Biquad', 'Peaking')
_YAML_COMPLEX_KEY = r'^\s*\?|[\s\[{,-]\?(?:\s|$)'
_YAML_SECTION = r'''^["']?{}["']?[ ]*:(.*(?:\n[ -].*)*)'''
# A list in brackets, or one with an item on each line, all at the same indentation.
_YAML_NAMES = r'''(?<![\w-])["']?names["']?[ ]*:(?:[ ]*\[([^\[\]{}]*)\]|[ ]*\n([ ]*)(-[ ]+.*(?:\n\2-[ ]+.*)*))?'''
_YAML_LIMITER_LINE = r'''([ ]*)["']?type["']?[ ]*:[ ]*["']?Limiter["']?[ ]*'''
_YAML_KEY_LINE = r'''[ ]*["']?([^\s"':,{}\[\]]+)["']?[ ]*:[ ]*'''
_YAML_LIMITER_FLOW = (r'''["']?([^\s"':,{}\[\]]+)["']?[ ]*:[ ]*\{(?:[^{}]|\{[^{}]*\})*'''
                      r'''(?<![\w-])["']?type["']?[ ]*:[ ]*["']?Limiter["']?\s*[,}]''')


def _yaml_values(text, key):
    return [value.strip('"\'') for value in re.findall(_YAML_KEY.format(key), text)]


def _yaml_number(text, name, label):
    try:
        value = float(text)
    except ValueError:
        value = None
    return _number(value, name, label=label)


def _yaml_section(live, key):
    """The text below a top-level key, or '' unless the key is there exactly once."""
    found = re.findall(_YAML_SECTION.format(key), live, re.MULTILINE)
    return found[0] if len(found) == 1 else ''


def _yaml_limiters(filters):
    """The names of the Limiter filters that the filters section defines."""
    found, lines = set(re.findall(_YAML_LIMITER_FLOW, filters)), filters.split('\n')
    for number, line in enumerate(lines):
        match = re.fullmatch(_YAML_LIMITER_LINE, line)
        if match:
            parent = next((item for item in reversed(lines[:number])
                           if len(item) - len(item.lstrip(' ')) < len(match[1])), '')
            name = re.fullmatch(_YAML_KEY_LINE, parent)
            if name:
                found.add(name[1])
    return found


def _yaml_last_names(pipeline):
    """The last filter of each names list in the pipeline section; '' for a list that cannot be read."""
    return [(flow.split(',') if flow else re.sub(r'(?m)^[ ]*-', '', block).split('\n'))[-1].strip().strip('"\'')
            for flow, _, block in re.findall(_YAML_NAMES, pipeline)]


def _assert_yaml(text):
    label = 'camilladsp_yaml'
    if type(text) is not str:
        raise ThermalCompressionAdvisorError(f'{label}: must be a text')
    if '\\' in text or re.search(_YAML_COMPLEX_KEY, text, re.MULTILINE):
        raise ThermalCompressionAdvisorError(f'{label}: must have no backslash and no "?" key, which can hide a gain')
    # Comments count for what is forbidden, but not for the limiter that has to be there.
    live = '\n'.join(re.sub(r'(^|\s)#.*', '', line) for line in text.splitlines())
    for value in _yaml_values(text, 'gain'):
        _yaml_number(value, 'trim_db', f'{label} gain')
    for value in _yaml_values(text, 'clip_limit'):
        _yaml_number(value, 'limiter_dbfs', f'{label} clip_limit')
    if any(value.lower() != 'db' for value in _yaml_values(text, 'scale')):
        raise ThermalCompressionAdvisorError(f'{label} scale: must be dB, as a linear gain can boost below 0 as well')
    for value in _yaml_values(text, 'type'):
        _choice(value, f'{label} type', _YAML_TYPES)
    if not 0 < _yaml_values(live, 'type').count('Limiter') == len(_yaml_values(live, 'clip_limit')):
        raise ThermalCompressionAdvisorError(f'{label}: needs a Limiter, and a clip_limit for each one')
    live = '\n'.join(line for line in live.split('\n') if line.strip())
    limiters, last = _yaml_limiters(_yaml_section(live, 'filters')), _yaml_last_names(_yaml_section(live, 'pipeline'))
    if not last or not limiters.issuperset(last):
        raise ThermalCompressionAdvisorError(
            f'{label}: needs a Limiter as the last of the names in every pipeline step')


def assert_cut_only(trim_db=0.0, peq_gains_db=(), limiter_dbfs=None, camilladsp_yaml=None):
    """True if nothing boosts and the limiter is from -12.0 to -0.1 dBFS; raises otherwise.

    ``camilladsp_yaml`` is a snippet as ``render_camilladsp_yaml`` writes it. This is a strict scan of its gains, clip
    limits and filter types and no YAML parser: filters that could boost, like shelves, and notations that could hide a
    gain are refused. Every ``names`` list of the pipeline has to end with a Limiter.
    """
    _number(trim_db, 'trim_db')
    _peq_gains(peq_gains_db)
    if limiter_dbfs is not None:
        _number(limiter_dbfs, 'limiter_dbfs')
    if camilladsp_yaml is not None:
        _assert_yaml(camilladsp_yaml)
    return True


# ---- electricity ---------------------------------------------------------------------------------
def wire_alpha(wire_material):
    """The temperature coefficient of resistance in 1 / C, at 20 C."""
    return WIRE_ALPHAS[_choice(wire_material, 'wire_material', WIRE_ALPHAS)]


def _ratio(coil_c, alpha):
    return 1 + alpha * (coil_c - REFERENCE_C)


def _coil_ratio(coil_temp_c, wire_material):
    return _ratio(_number(coil_temp_c, 'coil_temp_c', MATH_LIMITS), wire_alpha(wire_material))


def hot_resistance(re_cold_ohm, coil_temp_c, wire_material='copper'):
    """R(T) = R_20 * (1 + alpha * (T - 20 C)) in ohm."""
    return _number(re_cold_ohm, 're_cold_ohm') * _coil_ratio(coil_temp_c, wire_material)


def average_power(peak_drive_w, crest_factor_db):
    """The cold average power in W: peak * 10^(-crest / 10)."""
    return _number(peak_drive_w, 'peak_drive_w') * 10 ** (-_number(crest_factor_db, 'crest_factor_db') / 10)


def rms_voltage(average_power_w, re_cold_ohm):
    """The RMS voltage that gives this average power in the resistance at 20 C."""
    return math.sqrt(_number(average_power_w, 'average_power_w', MATH_LIMITS) * _number(re_cold_ohm, 're_cold_ohm'))


def dissipated_power(v_rms, re_cold_ohm, coil_temp_c, wire_material='copper'):
    """V_rms^2 / R(T) in W."""
    return _number(v_rms, 'v_rms', MATH_LIMITS) ** 2 / hot_resistance(re_cold_ohm, coil_temp_c, wire_material)


# ---- heat ----------------------------------------------------------------------------------------
def _rise(heat, start, alpha):
    """The steady rise x of alpha x^2 + start x - heat = 0."""
    return 2 * heat / (start + math.sqrt(start * start + 4 * alpha * heat))


def _heat_values(v_rms, re_cold_ohm, thermal_resistance_c_per_w, ambient_temp_c, wire_material):
    """(heat in C, ambient, R(ambient) / R_20, alpha); heat is the rise that the power at 20 C would give."""
    volts, resistance = _number(v_rms, 'v_rms', MATH_LIMITS), _number(re_cold_ohm, 're_cold_ohm')
    heat = volts * volts / resistance * _number(thermal_resistance_c_per_w, 'thermal_resistance_c_per_w')
    ambient, alpha = _number(ambient_temp_c, 'ambient_temp_c'), wire_alpha(wire_material)
    return heat, ambient, _ratio(ambient, alpha), alpha


def steady_state_temperature(v_rms, re_cold_ohm, thermal_resistance_c_per_w, ambient_temp_c=REFERENCE_C,
                             wire_material='copper'):
    """The exact coil temperature in C after an endless time at a constant voltage."""
    heat, ambient, start, alpha = _heat_values(v_rms, re_cold_ohm, thermal_resistance_c_per_w, ambient_temp_c,
                                               wire_material)
    return ambient + _rise(heat, start, alpha)


def equilibrium_residual(coil_temp_c, v_rms, re_cold_ohm, thermal_resistance_c_per_w, ambient_temp_c=REFERENCE_C,
                         wire_material='copper'):
    """T - T_amb - P(T) * R_th in C: 0 in the steady state and negative as long as the coil still heats up."""
    heat, ambient, _, _ = _heat_values(v_rms, re_cold_ohm, thermal_resistance_c_per_w, ambient_temp_c, wire_material)
    coil = _number(coil_temp_c, 'coil_temp_c', MATH_LIMITS)
    return coil - ambient - heat / _coil_ratio(coil, wire_material)


def coil_temperature(time_s, v_rms, re_cold_ohm, thermal_resistance_c_per_w, thermal_time_constant_s,
                     ambient_temp_c=REFERENCE_C, wire_material='copper'):
    """The coil temperature in C after ``time_s`` at a constant voltage, from ambient temperature, by RK4."""
    heat, ambient, start, alpha = _heat_values(v_rms, re_cold_ohm, thermal_resistance_c_per_w, ambient_temp_c,
                                               wire_material)
    left = _number(time_s, 'time_s', MATH_LIMITS) / _number(thermal_time_constant_s, 'thermal_time_constant_s')
    if left == 0 or heat == 0:
        return ambient
    rise = _rise(heat, start, alpha)
    hot, both = start + alpha * rise, start + 2 * alpha * rise

    def slope(gap):                         # of the distance to the steady state, per time constant
        return -gap * (both - alpha * gap) / (hot - alpha * gap)

    gap = rise
    while left > 0 and gap > rise * 1e-18:
        # The steps depend only on the state, so every session runs over the same ones and ends within the last.
        step = min(left, RK4_STEP / (1 + alpha * heat / (hot - alpha * gap) ** 2))
        first = slope(gap)
        second = slope(gap + step / 2 * first)
        third = slope(gap + step / 2 * second)
        gap += step / 6 * (first + 2 * second + 2 * third + slope(gap + step * third))
        left -= step
    return max(ambient, ambient + (rise - gap))


# ---- losses --------------------------------------------------------------------------------------
def power_compression_db(coil_temp_c, wire_material='copper', reference_c=REFERENCE_C):
    """10 log10(R(T) / R(reference)): the loss of electrical power. Negative for a coil below the reference."""
    reference = _ratio(_number(reference_c, 'reference_c', MATH_LIMITS), wire_alpha(wire_material))
    return _db(_coil_ratio(coil_temp_c, wire_material) / reference)


def spl_loss_db(coil_temp_c, wire_material='copper', reference_c=REFERENCE_C):
    """20 log10(R(T) / R(reference)): the loss of SPL at a constant voltage, above the resonance."""
    return 2 * power_compression_db(coil_temp_c, wire_material, reference_c)


@dataclasses.dataclass(frozen=True)
class QDrift:
    """The Q of the driver at 20 C and hot, and ``peaking_shift_db``, its rise at the resonance."""

    qes_cold: float
    qes_hot: float
    qts_cold: float
    qts_hot: float
    delta_qes_pct: float
    delta_qts_pct: float
    peaking_shift_db: float

    def to_dict(self):
        """The drift as plain JSON."""
        return _plain(dataclasses.asdict(self))


def q_drift(qes_cold, qms, coil_temp_c, wire_material='copper'):
    """The QDrift of a driver whose coil is at ``coil_temp_c``."""
    cold, mechanical = _number(qes_cold, 'qes_cold'), _number(qms, 'qms')
    ratio = _coil_ratio(coil_temp_c, wire_material)
    hot = cold * ratio
    qts = [value * mechanical / (value + mechanical) for value in (cold, hot)]
    return QDrift(cold, hot, *qts, 100 * (ratio - 1), 100 * (qts[1] / qts[0] - 1), 2 * _db(qts[1] / qts[0]))


# ---- verdict -------------------------------------------------------------------------------------
def _temperature_status(coil_c, steady_c, limit_c):
    if coil_c >= limit_c:
        return 'FAIL'
    return 'WARN' if limit_c - coil_c <= WARN_MARGIN_C or steady_c >= limit_c else 'PASS'


def _compression_status(compression_db):
    if compression_db >= FAIL_COMPRESSION_DB:
        return 'FAIL'
    return 'WARN' if compression_db >= WARN_COMPRESSION_DB else 'PASS'


def _power_status(hot_w, cold_w, rated_w):
    if hot_w > FAIL_POWER_RATIO * rated_w:
        return 'FAIL'
    return 'WARN' if cold_w > rated_w else 'PASS'


def _worst(levels):
    return max(levels, key=SEVERITIES.index)


def thermal_verdict(t_vc_c, t_ss_c, former_class, compression_db, p_diss_hot_w, p_diss_cold_w, aes_power_w):
    """PASS, WARN or FAIL from the results alone, with exactly the limits of the audit."""
    for name, value in (('t_vc_c', t_vc_c), ('t_ss_c', t_ss_c), ('compression_db', compression_db),
                        ('p_diss_hot_w', p_diss_hot_w), ('p_diss_cold_w', p_diss_cold_w)):
        if not _is_finite(value):
            raise ThermalCompressionAdvisorError(f'{name}: must be a finite number')
    limit = FORMER_MAX_C[_choice(former_class, 'former_class', FORMER_MAX_C)]
    return _worst((_temperature_status(t_vc_c, t_ss_c, limit), _compression_status(compression_db),
                   _power_status(p_diss_hot_w, p_diss_cold_w, _number(aes_power_w, 'aes_power_w'))))


# ---- safe drive ----------------------------------------------------------------------------------
def safe_average_power(aes_power_w, thermal_resistance_c_per_w, former_class, ambient_temp_c=REFERENCE_C,
                       wire_material='copper'):
    """(largest safe cold average power in W, what limits it), for a session of any length.

    The second is ``former_temperature``, ``compression`` or ``rated_power``.
    """
    rated, resistance = _number(aes_power_w, 'aes_power_w'), _number(thermal_resistance_c_per_w,
                                                                     'thermal_resistance_c_per_w')
    ambient, alpha = _number(ambient_temp_c, 'ambient_temp_c'), wire_alpha(wire_material)
    former = FORMER_MAX_C[_choice(former_class, 'former_class', FORMER_MAX_C)] - WARN_MARGIN_C
    compressed = REFERENCE_C + (10 ** (WARN_COMPRESSION_DB / 10) - 1) / alpha

    def power(coil_c):
        """The power at 20 C whose voltage holds the coil at this temperature."""
        return (coil_c - ambient) / resistance * _ratio(coil_c, alpha)
    # A coil that stays below 20 C takes more than its power at 20 C, so the rating has to hold there as well.
    return min((power(former - SAFE_GUARD_C), 'former_temperature'),
               (power(compressed - SAFE_GUARD_C), 'compression'),
               (rated * min(1.0, _ratio(ambient + rated * resistance, alpha)), 'rated_power'))


def recommend_limiter(limiter_dbfs, change_db):
    """The ceiling lowered by ``change_db`` (0 or less), rounded down to 0.1 dB, always from -12.0 to -0.1 dBFS."""
    if not _is_finite(change_db) or change_db > 0:
        raise ThermalCompressionAdvisorError('change_db: must be a finite number of at most 0 dB')
    low, high, _ = LIMITS['limiter_dbfs']
    return min(high, max(low, _floor(_number(limiter_dbfs, 'limiter_dbfs') + change_db)))


def render_camilladsp_yaml(trim_db=0.0, limiter_dbfs=-1.0):
    """A checked CamillaDSP snippet: the limiter as the last filter, after a Gain if ``trim_db`` is below 0."""
    trim, ceiling = _number(trim_db, 'trim_db'), _number(limiter_dbfs, 'limiter_dbfs')
    names, lines = ['thermal_limiter'], ['filters:']
    if trim < 0:
        names.insert(0, 'thermal_trim')
        lines += ['  thermal_trim:', '    type: Gain', '    parameters:', f'      gain: {_floor(trim):.1f}',
                  '      scale: dB']
    lines += ['  thermal_limiter:', '    type: Limiter', '    parameters:',
              f'      clip_limit: {recommend_limiter(ceiling, 0.0):.1f}', '      soft_clip: false', 'pipeline:',
              '  - type: Filter', '    channels: [0]  # the outputs that play this driver',
              f"    names: [{', '.join(names)}]"]
    text = '\n'.join(lines) + '\n'
    assert_cut_only(trim, (), ceiling, text)
    return text


# ---- data ----------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class ThermalSetup:
    """The checked inputs. The fields without a default come from the data sheet of the driver and the amplifier."""

    re_cold_ohm: float
    aes_power_w: float
    peak_drive_w: float
    sensitivity_db_1w1m: float
    thermal_resistance_c_per_w: float
    thermal_time_constant_s: float
    qes_cold: float
    qms: float
    former_class: str
    wire_material: str = 'copper'
    crest_factor_db: float = 9.0
    ambient_temp_c: float = REFERENCE_C
    session_minutes: float = PLAY_CAP_MIN
    limiter_dbfs: float = -1.0
    trim_db: float = 0.0
    peq_gains_db: tuple = ()

    def __post_init__(self):
        for name in LIMITS:
            object.__setattr__(self, name, _number(getattr(self, name), name))
        _choice(self.former_class, 'former_class', FORMER_MAX_C)
        _choice(self.wire_material, 'wire_material', WIRE_ALPHAS)
        object.__setattr__(self, 'session_minutes', _session(self.session_minutes))
        object.__setattr__(self, 'peq_gains_db', _peq_gains(self.peq_gains_db))

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return {**dataclasses.asdict(self), 'peq_gains_db': list(self.peq_gains_db)}


@dataclasses.dataclass(frozen=True)
class Drive:
    """The electrical side. ``p_avg_cold_w`` is without the trim, everything after it includes the trim."""

    p_avg_cold_w: float
    v_rms: float
    p_diss_cold_w: float
    p_diss_ambient_w: float
    p_diss_hot_w: float
    p_diss_ss_w: float
    re_ambient_ohm: float
    re_hot_ohm: float
    resistance_ratio: float

    def to_dict(self):
        """The drive as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Temperature:
    """The coil at the end of the session (``t_vc_c``) and in the steady state (``t_ss_c``), against the former."""

    ambient_temp_c: float
    t_vc_c: float
    delta_t_c: float
    t_ss_c: float
    former_max_c: float
    margin_c: float
    steady_margin_c: float
    thermal_capacitance_j_per_c: float
    equilibrium_residual_c: float

    def to_dict(self):
        """The temperatures as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Compression:
    """The losses at the end of the session, against 20 C and (``ambient_``, ``net_``) against the start."""

    compression_db: float
    worst_case_spl_loss_db: float
    ambient_compression_db: float
    net_spl_loss_db: float
    steady_compression_db: float

    def to_dict(self):
        """The losses as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Spl:
    """The SPL at 1 m without the room: average and peak, ideal and with the hot coil."""

    cold_rms_db: float
    hot_rms_db: float
    cold_peak_db: float
    hot_peak_db: float

    def to_dict(self):
        """The levels as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class TimelinePoint:
    """The coil at one time of the session."""

    minutes: float
    t_vc_c: float
    p_diss_w: float
    compression_db: float

    def to_dict(self):
        """The point as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class SafeDrive:
    """The drive that is safe for any length of session.

    ``derating_db`` is the exact further cut from the present drive. ``recommended_trim_db`` replaces ``trim_db`` and is
    rounded down to 0.1 dB. ``limiter_reaches`` is False where the ceiling would have to be below -12 dBFS.
    """

    p_safe_avg_w: float
    p_safe_peak_w: float
    v_safe_rms: float
    limited_by: str
    derating_db: float
    recommended_trim_db: float
    recommended_limiter_dbfs: float
    limiter_reaches: bool
    camilladsp_yaml: str

    def to_dict(self):
        """The safe drive as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    category: str
    severity: str
    message: str
    recommendations: tuple = ()

    def to_dict(self):
        """The finding as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class ThermalCompressionReport:
    """The judged driver."""

    preset: Optional[str]
    setup: ThermalSetup
    drive: Drive
    temperature: Temperature
    compression: Compression
    spl: Spl
    q_drift: QDrift
    timeline: tuple
    safe_drive: SafeDrive
    findings: tuple
    not_judged: tuple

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
                **{name: getattr(self, name).to_dict() for name in ('drive', 'temperature', 'compression', 'spl',
                                                                    'q_drift', 'safe_drive')},
                'timeline': [item.to_dict() for item in self.timeline],
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'not_judged': list(self.not_judged), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


# ---- audit ---------------------------------------------------------------------------------------
def _timeline(setup, volts):
    alpha, points = wire_alpha(setup.wire_material), []
    for minutes in (*(item for item in MILESTONES_MIN if item < setup.session_minutes), setup.session_minutes):
        coil = coil_temperature(minutes * 60, volts, setup.re_cold_ohm, setup.thermal_resistance_c_per_w,
                                setup.thermal_time_constant_s, setup.ambient_temp_c, setup.wire_material)
        ratio = _ratio(coil, alpha)
        points.append(TimelinePoint(minutes, coil, volts * volts / (setup.re_cold_ohm * ratio), _db(ratio)))
    return tuple(points)


def _safe_drive(setup, nominal_w, cold_w):
    power, reason = safe_average_power(setup.aes_power_w, setup.thermal_resistance_c_per_w, setup.former_class,
                                       setup.ambient_temp_c, setup.wire_material)
    derating = min(0.0, _db(power / cold_w))
    # Where a cut is needed, the ceiling goes to the level at which the peaks have the safe peak power.
    change = min(0.0, _db(power / nominal_w)) if derating < 0 else 0.0
    trim, ceiling = _floor(setup.trim_db + derating), recommend_limiter(setup.limiter_dbfs, change)
    if derating < 0 and nominal_w * 10 ** (trim / 10) > power:
        trim = _floor(trim - 0.1)           # a trim right on the safe power can end a float above it
    return SafeDrive(power, power * 10 ** (setup.crest_factor_db / 10), rms_voltage(power, setup.re_cold_ohm), reason,
                     derating, trim, ceiling, setup.limiter_dbfs + change >= LIMITS['limiter_dbfs'][0],
                     render_camilladsp_yaml(trim, ceiling))


def _derating_advice(setup, safe):
    if safe.derating_db == 0:
        return ()
    text = (f'Set the trim to {safe.recommended_trim_db:.1f} dB (now {setup.trim_db:g} dB) and the limiter to '
            f'{safe.recommended_limiter_dbfs:.1f} dBFS. That is at most {safe.p_safe_avg_w:.1f} W average and '
            f'{safe.p_safe_peak_w:.1f} W peak at {setup.crest_factor_db:g} dB crest.')
    if not safe.limiter_reaches:
        text += (' The limiter cannot go low enough on its own, so the trim has to stay, or turn the gain of the '
                 'amplifier down.')
    return (text,)


def _judge(setup, drive, heat, losses, drift, safe):
    advice, rated = _derating_advice(setup, safe), setup.aes_power_w
    minutes = f'{setup.session_minutes:g} min'

    level = _temperature_status(heat.t_vc_c, heat.t_ss_c, heat.former_max_c)
    text = (f'After {minutes} the coil is at {heat.t_vc_c:.1f} C, {abs(heat.margin_c):.1f} C '
            f"{'below' if heat.margin_c > 0 else 'above'} the {heat.former_max_c:g} C of the {setup.former_class} "
            f'former; it ends at {heat.t_ss_c:.1f} C')
    code = {'PASS': 'COIL_TEMPERATURE_OK', 'WARN': 'COIL_NEAR_LIMIT', 'FAIL': 'COIL_OVER_LIMIT'}[level]
    if level == 'WARN' and heat.margin_c > WARN_MARGIN_C:
        code, text = 'COIL_OVER_LIMIT_LATER', text + ', so only the end of the session saves it'
    findings = [Finding(code, 'temperature', level, text + '.', () if level == 'PASS' else advice)]

    level = _compression_status(losses.compression_db)
    code = {'PASS': 'COMPRESSION_OK', 'WARN': 'COMPRESSION_HIGH', 'FAIL': 'COMPRESSION_SEVERE'}[level]
    findings.append(Finding(code, 'compression', level, f'The hot coil costs {losses.compression_db:.2f} dB of power '
                            f'and up to {losses.worst_case_spl_loss_db:.2f} dB of SPL.',
                            () if level == 'PASS' else (*advice, 'Turning up the volume against the loss only heats '
                                                        'the coil further.')))

    level = _power_status(drive.p_diss_hot_w, drive.p_diss_cold_w, rated)
    code = {'PASS': 'POWER_OK', 'WARN': 'POWER_OVER_RATING', 'FAIL': 'POWER_OVERLOAD'}[level]
    findings.append(Finding(code, 'power', level, f'The coil takes {drive.p_diss_cold_w:.1f} W at 20 C and '
                            f'{drive.p_diss_hot_w:.1f} W hot, of {rated:g} W rated.',
                            () if level == 'PASS' else advice))

    findings.append(Finding('Q_DRIFT', 'q_drift', 'PASS', f'Qts moves from {drift.qts_cold:.3f} to '
                            f'{drift.qts_hot:.3f} ({drift.delta_qts_pct:+.1f} %), and Qtc of a sealed box by the same '
                            f'factor: {drift.peaking_shift_db:+.2f} dB at the resonance against the level above it. '
                            'This is for information.'))
    findings.append(Finding('LIMITS_OK', 'limits', 'PASS', f'Trim and EQ only cut, the limiter at '
                            f'{setup.limiter_dbfs:g} dBFS and the session of {minutes} are within the safe bounds.'))
    return tuple(findings)


def _not_judged(setup, status, safe):
    found = []
    if any(setup.peq_gains_db):
        found.append('peq_gains_db: they only cut, but how much power that saves depends on the music. It is not '
                     'counted.')
    if status == 'PASS' and safe.derating_db < 0:
        found.append(f'derating_db: this session passes, and the cut of {-safe.derating_db:.2f} dB is only for playing '
                     'on without an end.')
    return tuple(found)


def _merge_preset(preset, stated):
    """The stated values over those of the preset."""
    if preset is None:
        return stated
    base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
    del base['description']
    return {**base, **stated}


def audit_thermal_compression(preset=None, **values):
    """Judge one driver and return a ThermalCompressionReport.

    The arguments are the fields of ``ThermalSetup``; they replace those of the ``preset``. None stands for a value that
    is not given. ``rated_thermal_power_w`` is another name for ``aes_power_w``. The status is the worst severity of all
    findings. Raises ValueError for invalid values.
    """
    fields = {field.name: field for field in dataclasses.fields(ThermalSetup)}
    alias = values.pop('rated_thermal_power_w', None)
    if alias is not None:
        if values.get('aes_power_w') is not None:
            raise ThermalCompressionAdvisorError('rated_thermal_power_w: is the same as aes_power_w, give only one')
        values['aes_power_w'] = _number(alias, 'aes_power_w', label='rated_thermal_power_w')
    for name in values:
        if name not in fields:
            raise ThermalCompressionAdvisorError(f'{name}: is not a known argument', 'unknown_field')
    merged = _merge_preset(preset, {name: value for name, value in values.items() if value is not None})
    for name, field in fields.items():
        if name not in merged and field.default is dataclasses.MISSING:
            raise ThermalCompressionAdvisorError(f'{name}: is required without a preset', 'missing_field')
    setup = ThermalSetup(**merged)

    wire, ambient, resistance = setup.wire_material, setup.ambient_temp_c, setup.re_cold_ohm
    nominal = average_power(setup.peak_drive_w, setup.crest_factor_db)
    trimmed = 10 ** (setup.trim_db / 10)
    cold = nominal * trimmed
    volts = rms_voltage(cold, resistance)
    timeline = _timeline(setup, volts)
    coil = timeline[-1].t_vc_c
    steady = steady_state_temperature(volts, resistance, setup.thermal_resistance_c_per_w, ambient, wire)
    limit = FORMER_MAX_C[setup.former_class]
    drive = Drive(nominal, volts, cold, *(dissipated_power(volts, resistance, item, wire)
                                          for item in (ambient, coil, steady)),
                  hot_resistance(resistance, ambient, wire), hot_resistance(resistance, coil, wire),
                  _coil_ratio(coil, wire))
    heat = Temperature(ambient, coil, coil - ambient, steady, limit, limit - coil, limit - steady,
                       setup.thermal_time_constant_s / setup.thermal_resistance_c_per_w,
                       equilibrium_residual(steady, volts, resistance, setup.thermal_resistance_c_per_w, ambient, wire))
    losses = Compression(power_compression_db(coil, wire), spl_loss_db(coil, wire),
                         power_compression_db(coil, wire, ambient), spl_loss_db(coil, wire, ambient),
                         power_compression_db(steady, wire))
    average, peak = (setup.sensitivity_db_1w1m + _db(power) for power in (cold, setup.peak_drive_w * trimmed))
    levels = Spl(average, average - losses.worst_case_spl_loss_db, peak, peak - losses.worst_case_spl_loss_db)
    drift = q_drift(setup.qes_cold, setup.qms, coil, wire)
    safe = _safe_drive(setup, nominal, cold)
    findings = _judge(setup, drive, heat, losses, drift, safe)
    return ThermalCompressionReport(preset, setup, drive, heat, losses, levels, drift, timeline, safe, findings,
                                    _not_judged(setup, _worst(item.severity for item in findings), safe))


def list_presets():
    """The values of all presets by name, as a copy."""
    return {name: copy.deepcopy(values) for name, values in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<34} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    inputs, drive, heat = report['inputs'], report['drive'], report['temperature']
    losses, levels, drift, safe = report['compression'], report['spl'], report['q_drift'], report['safe_drive']
    lines = [f"Thermal compression: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Driver             {inputs['re_cold_ohm']:g} ohm {inputs['wire_material']}, {inputs['former_class']} "
             f"former, {inputs['aes_power_w']:g} W rated",
             f"  Drive              {inputs['peak_drive_w']:g} W peak, {inputs['crest_factor_db']:g} dB crest, trim "
             f"{inputs['trim_db']:g} dB, {drive['v_rms']:.1f} V RMS",
             f"  Session            {inputs['session_minutes']:g} min at {inputs['ambient_temp_c']:g} C",
             f"  Coil               {heat['t_vc_c']:.1f} C at the end, {heat['t_ss_c']:.1f} C steady, limit "
             f"{heat['former_max_c']:g} C",
             f"  Resistance         {drive['re_ambient_ohm']:.2f} ohm at the start, {drive['re_hot_ohm']:.2f} ohm hot "
             f"({drive['resistance_ratio']:.3f} of 20 C)",
             f"  Power in the coil  {drive['p_diss_cold_w']:.1f} W at 20 C, {drive['p_diss_hot_w']:.1f} W hot",
             f"  Compression        {losses['compression_db']:.2f} dB of power, up to "
             f"{losses['worst_case_spl_loss_db']:.2f} dB of SPL ({losses['net_spl_loss_db']:.2f} dB since the start)",
             f"  SPL at 1 m         average {levels['cold_rms_db']:.1f} -> {levels['hot_rms_db']:.1f} dB, peak "
             f"{levels['cold_peak_db']:.1f} -> {levels['hot_peak_db']:.1f} dB",
             f"  Q                  Qes {drift['qes_cold']:.3f} -> {drift['qes_hot']:.3f}, Qts "
             f"{drift['qts_cold']:.3f} -> {drift['qts_hot']:.3f}",
             f"  Safe drive         {safe['p_safe_avg_w']:.1f} W average, {safe['p_safe_peak_w']:.1f} W peak, limited "
             f"by {safe['limited_by']}; derating {safe['derating_db']:.2f} dB",
             '  Minutes    coil C   power W   loss dB']
    lines += [f"  {item['minutes']:<7g} {item['t_vc_c']:>9.1f} {item['p_diss_w']:>9.1f} {item['compression_db']:>9.2f}"
              for item in report['timeline']]
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Not judged:', report['not_judged']), ('Recommendations:', report['recommendations']),
                         ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    lines += ['CamillaDSP snippet for playing without an end (cut-only, not applied):',
              *('  ' + line for line in safe['camilladsp_yaml'].splitlines())]
    return '\n'.join([*lines, report['safety_note']])


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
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


_HELP = {
    'ambient_temp_c': 'garage temperature, -20 to 60 (default 20)',
    'crest_factor_db': 'crest factor of the music, 0 to 24 (default 9)',
    'peak_drive_w': 'peak power of the amplifier into the resistance at 20 C',
    'aes_power_w': 'rated continuous power of the driver', 're_cold_ohm': 'DC resistance at 20 C',
    'sensitivity_db_1w1m': 'sensitivity at 1 W and 1 m, 75 to 115',
    'thermal_resistance_c_per_w': 'thermal resistance from the coil to the air',
    'thermal_time_constant_s': 'thermal time constant',
    'wire_material': f"{', '.join(WIRE_ALPHAS)} (default copper)", 'former_class': ', '.join(FORMER_MAX_C),
    'qes_cold': 'electrical Q at 20 C', 'qms': 'mechanical Q',
    'session_minutes': 'length of the session, at most 240 (default)',
    'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1 (default -1)', 'trim_db': 'trim, 0 or less (default 0)'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.thermal_compression_advisor', allow_abbrev=False,
        description='Calculate how hot a voice coil gets and what that costs in level. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    which.add_argument('--all', action='store_true', help='audit every preset; other options replace their values')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    for name, text in _HELP.items():
        number = name in LIMITS or name == 'session_minutes'
        parser.add_argument('--' + name.replace('_', '-'), dest=name, type=float if number else str,
                            metavar='N' if number else 'NAME', help=text)
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _run_all(options, as_json):
    reports = [audit_thermal_compression(**{**options, 'preset': name}).to_dict() for name in PRESETS]
    status = _worst(item['status'] for item in reports)
    if as_json:
        text = json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                           'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports},
                          indent=2, allow_nan=False)
    else:
        text = '\n'.join(['\n\n'.join(map(_report_text, reports)), '', 'Summary:',
                          *(f"  {item['status']}  {item['preset']:<34} {item['temperature']['t_vc_c']:>6.1f} C  "
                            f"{item['compression']['compression_db']:>5.2f} dB" for item in reports)])
    _emit(text)
    return 1 if status == 'FAIL' else 0


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing, every = (options.pop(name) for name in ('json', 'list_presets', 'all'))
    if listing:
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        if every:
            return _run_all(options, as_json)
        report = audit_thermal_compression(**options).to_dict()
    except ThermalCompressionAdvisorError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
