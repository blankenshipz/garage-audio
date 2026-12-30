"""Turntable phono stage engine: cartridge loading, arm resonance, gain staging and a safe rumble DSP config (stdlib).

``analyze_chain(chain)`` judges one turntable chain, ``analyze_loading``, ``analyze_tonearm``, ``analyze_gain`` and
``analyze_rumble`` judge one part of it, ``build_dsp_config(chain, dsp)`` makes the CamillaDSP 4.1 configuration and
``to_yaml(config)`` its text. All of them take plain values and return plain JSON types. Invalid values raise
``PhonoStageError``, a ``ValueError`` with a stable ``code``. Bools, NaN and infinities are no numbers.

Electrical loading (coil, cable and preamp input):

* C = tonearm wire + cable + preamp input, and f_res = 1 / (2 pi sqrt(L C)).
* H(f) = Zp / (R_cart + j w L + Zp), with Zp = R_load || 1 / (j w C). Levels are relative to 1 kHz.
* With a = 1 + R_cart / R_load, b = L / R_load + R_cart C and g = L C: Q = sqrt(a g) / b, and the response peaks at
  w^2 = a / g - b^2 / (2 g^2) if that is above 0.
* A peak within 20 kHz of +3 dB or more warns and one above +6 dB fails. 15 kHz more than 3 dB down or 20 kHz more than
  6 dB down warns, and so does an MM resonance below 12 kHz.
* Recommended capacitance: all values from 50 to 500 pF without one of these findings, and as the target the one with
  the smallest deviation from flat between 1 and 20 kHz.
* This is the electrical part alone; the mechanical resonance of the stylus comes on top.

Tonearm: f = 1000 / (2 pi sqrt(M C)), with M = arm + cartridge + hardware in g and C in 1e-6 cm/dyne at 10 Hz. 8 to
12 Hz passes. Everything else warns: 7 to 8 and 12 to 14 Hz as marginal, below 7 Hz for warps that pump the woofers and
bottom a ported subwoofer, above 14 Hz for muddy bass.

Gain and headroom:

* V = output at 5 cm/s * 10^(gain / 20), dBu = 20 log10(V / sqrt(0.6)), dBV = 20 log10(V), dBFS = dBu - ADC ceiling.
  0 dBFS is a sine at full scale. The output is taken as stated: the loss of the load divider is reported, not applied,
  so the level is never understated.
* Music peaks are ``crest_db`` above the nominal level (12 dB unless given) and clicks ``click_allowance_db`` (20 dB
  unless given). Both are assumptions, on the same sine scale.
* Click headroom = the distance from the nominal level to clipping, of the ADC or of the preamp, whichever is less.
  Below 18 dB warns; below 12 dB fails, and so do music peaks above clipping. From 18 dB on, clicks may still clip for a
  moment if the allowance is larger: that is reported as ``clicks_clip`` and does not change the verdict.

Rumble: a ported subwoofer without a high-pass, or with one below 18 Hz or below 0.65 of the port tuning, fails.

The DSP configuration always has a 4th-order rumble high-pass at 20 to 30 Hz in front of everything and a limiter at the
end of every output. It only ever cuts. It passes ``dsp_linter`` without a warning or is not returned at all. A limiter
or high-pass in the DSP comes after the ADC and cannot undo clipping in front of it.

Read-only: nothing here opens a device or a network connection, plays or applies a setting.
"""
from __future__ import annotations

import argparse
import cmath
import json
import math
import os
import stat
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1

CARTRIDGE_TYPES = ('mm', 'mc')
ENCLOSURES = ('ported', 'sealed', 'none')
TOPOLOGIES = ('stereo', '2.1', 'biamp')
HPF_TYPES = {'lr4': 'LinkwitzRileyHighpass', 'butterworth4': 'ButterworthHighpass'}
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)

DBU_REFERENCE_VRMS = math.sqrt(0.6)         # 1 mW in 600 ohm, 0.774597 V
RESPONSE_HZ = (1000.0, 2000.0, 5000.0, 8000.0, 10000.0, 12000.0, 15000.0, 18000.0, 20000.0)
REFERENCE_HZ, AUDIBLE_HZ = 1000.0, 20000.0

# Judgements. A value exactly on a limit gets the better verdict, except for the +3 dB peak.
PEAK_WARN_DB, PEAK_FAIL_DB, DROOP_15K_DB, DROOP_20K_DB = 3.0, 6.0, -3.0, -6.0
RESONANCE_HZ, PRACTICAL_PF, NOT_CRITICAL_DB = 12000.0, (50.0, 500.0), 0.5
LOAD_OHM = {'mm': (22000.0, 100000.0), 'mc': (50.0, 1000.0)}
DEFAULT_LOAD_OHM = {'mm': 47000.0, 'mc': 100.0}
ARM_SEVERE_HZ, ARM_IDEAL_HZ = (7.0, 14.0), (8.0, 12.0)
HEADROOM_WARN_DB, HEADROOM_FAIL_DB = 18.0, 12.0
PORTED_HPF_MIN_HZ, PORT_SHARE, HIGH_HPF_HZ = 18.0, 0.65, 30.0

# Hard limits of what is emitted or stated for a session. They are never relaxed.
MAX_EQ_GAIN_DB, MAX_SHELF_Q = 0.0, 0.7071
LIMITER_DBFS = (-12.0, -0.1)
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = -12.0, -20.0
MIN_TWEETER_HPF_HZ, MAX_SUB_DELAY_MS, MAX_PLAY_MINUTES = 800.0, 20.0, 240.0
RUMBLE_HPF_HZ = (20.0, 30.0)
DEFAULT_RUMBLE_HPF_HZ = 25.0
HF_CUT_HZ, HF_CUT_Q = (2000.0, 18000.0), (0.1, 4.0)      # of the fitted cut
SUB_SUM_DB = -6.03                          # two channels into one subwoofer never add up to a boost

MAX_JSON_BYTES, MAX_JSON_DEPTH = 65536, 8

# name: (lowest, highest, unit, default, help). Both ends are allowed.
CHAIN_NUMBERS = {
    'l_cart_mh': (0.0001, 5000.0, 'mH', None, 'inductance of the coil'),
    'r_cart_ohm': (0.1, 20000.0, 'ohm', None, 'resistance of the coil'),
    'r_load_ohm': (1.0, 1e6, 'ohm', None, 'load of the preamp input (default 47000 for mm, 100 for mc)'),
    'c_arm_pf': (0.0, 10000.0, 'pF', None, 'capacitance of the tonearm wire'),
    'c_cable_pf': (0.0, 10000.0, 'pF', None, 'capacitance of the interconnect'),
    'c_preamp_pf': (0.0, 10000.0, 'pF', None, 'capacitance of the preamp input'),
    'm_arm_g': (1.0, 100.0, 'g', None, 'effective mass of the tonearm'),
    'm_cart_g': (0.5, 50.0, 'g', None, 'mass of the cartridge'),
    'm_hardware_g': (0.0, 30.0, 'g', 0.5, 'mass of screws and nuts'),
    'compliance_cu': (1.0, 100.0, 'cu', None, 'dynamic compliance at 10 Hz in 1e-6 cm/dyne'),
    'output_mv': (0.01, 50.0, 'mV', None, 'output of the cartridge at 5 cm/s'),
    'gain_db': (0.0, 100.0, 'dB', None, 'gain of the phono stage at 1 kHz'),
    'preamp_overload_margin_db': (-40.0, 80.0, 'dB', None, 'overload of the phono stage above the nominal level'),
    'adc_ceiling_dbu': (4.0, 24.0, 'dBu', None, 'line input level at 0 dBFS'),
    'crest_db': (0.0, 30.0, 'dB', 12.0, 'music peaks above the nominal level'),
    'click_allowance_db': (0.0, 40.0, 'dB', 20.0, 'clicks above the nominal level'),
    'rumble_hpf_hz': (1.0, 200.0, 'Hz', None, 'high-pass that is in place now; leave it out if there is none'),
    'port_tuning_hz': (10.0, 80.0, 'Hz', None, 'tuning of the port')}
CHAIN_CHOICES = {
    'cartridge_type': (CARTRIDGE_TYPES, 'mm', 'type of the cartridge'),
    'enclosure': (ENCLOSURES, None, 'subwoofer enclosure')}
DSP_NUMBERS = {
    'hpf_hz': (*RUMBLE_HPF_HZ, 'Hz', None, 'rumble high-pass (default 25, or more if the port tuning needs it)'),
    'crossover_hz': (40.0, 200.0, 'Hz', 80.0, 'crossover to the subwoofer, for 2.1'),
    'tweeter_hpf_hz': (MIN_TWEETER_HPF_HZ, 10000.0, 'Hz', 2500.0, 'crossover to the tweeter, for biamp'),
    'hf_shelf_db': (-12.0, MAX_EQ_GAIN_DB, 'dB', 0.0, 'gain of the treble shelf, which can only cut'),
    'hf_shelf_hz': (2000.0, 18000.0, 'Hz', 10000.0, 'corner of the treble shelf'),
    'hf_shelf_q': (0.1, MAX_SHELF_Q, '', MAX_SHELF_Q, 'Q of the treble shelf'),
    'limiter_dbfs': (*LIMITER_DBFS, 'dBFS', -1.0, 'ceiling of the limiter'),
    'sub_delay_ms': (0.0, MAX_SUB_DELAY_MS, 'ms', 0.0, 'alignment delay of the subwoofer, for 2.1'),
    'sweep_dbfs': (-90.0, MAX_SWEEP_DBFS, 'dBFS', MAX_SWEEP_DBFS, 'ceiling of measurement sweeps'),
    'identify_dbfs': (-90.0, MAX_IDENTIFY_DBFS, 'dBFS', MAX_IDENTIFY_DBFS, 'ceiling of direct identification'),
    'play_cap_minutes': (1.0, MAX_PLAY_MINUTES, 'min', MAX_PLAY_MINUTES, 'longest session')}
DSP_CHOICES = {
    'topology': (TOPOLOGIES, '2.1', 'outputs of the configuration'),
    'hpf_type': (tuple(HPF_TYPES), 'butterworth4', 'shape of the rumble high-pass'),
    'sample_rate_hz': (SAMPLE_RATES, 48000, 'sample rate')}
DSP_FLAGS = {'auto_hf_compensation': 'fit a cut to the calculated electrical treble peak'}

# The values that a part needs. One of them alone is refused instead of being ignored.
GROUPS = {
    'loading': ('l_cart_mh', 'r_cart_ohm', 'c_arm_pf', 'c_cable_pf', 'c_preamp_pf'),
    'tonearm': ('m_arm_g', 'm_cart_g', 'compliance_cu'),
    'gain': ('output_mv', 'gain_db', 'adc_ceiling_dbu'),
    'rumble': ('enclosure',)}
# Values that mean nothing without their group.
DEPENDENTS = {'loading': ('r_load_ohm',), 'tonearm': (), 'gain': ('preamp_overload_margin_db',),
              'rumble': ('port_tuning_hz', 'rumble_hpf_hz')}

VERDICTS = ('PASS', 'WARN', 'FAIL')
SAFETY_NOTE = ('Read-only: nothing was changed. These are estimates from stated values and do not replace a '
               'measurement. Turn the amplifiers off before you change cables, loads or a DSP configuration, and start '
               'again at a low volume.')


def _preset(description, chain, **dsp):
    return {'description': description, 'chain': chain, 'dsp': dsp}


_MM = {'cartridge_type': 'mm', 'l_cart_mh': 500.0, 'r_cart_ohm': 800.0, 'r_load_ohm': 47000.0, 'c_arm_pf': 30.0,
       'c_cable_pf': 70.0, 'c_preamp_pf': 50.0, 'm_arm_g': 11.0, 'm_cart_g': 6.5, 'm_hardware_g': 0.5,
       'compliance_cu': 15.0, 'output_mv': 5.0, 'gain_db': 40.0, 'preamp_overload_margin_db': 24.0,
       'adc_ceiling_dbu': 18.0, 'enclosure': 'sealed', 'rumble_hpf_hz': 20.0}
PRESETS = {
    'mm-cartridge-ideal-150pf': _preset(
        'MM cartridge, 150 pF in all, medium arm, 40 dB gain and a sealed subwoofer', _MM),
    'mm-long-cable-500pf-bright-warn': _preset(
        'The same MM cartridge on a long cable, 500 pF in all: a treble peak near 9 kHz',
        {**_MM, 'c_cable_pf': 370.0, 'c_preamp_pf': 100.0}, auto_hf_compensation=True),
    'mc-low-output-62db-gain': _preset(
        'Low-output MC with 100 ohm load, 62 dB gain and a heavier arm',
        {**_MM, 'cartridge_type': 'mc', 'l_cart_mh': 0.05, 'r_cart_ohm': 10.0, 'r_load_ohm': 100.0,
         'c_cable_pf': 100.0, 'c_preamp_pf': 100.0, 'm_arm_g': 14.0, 'm_cart_g': 8.5, 'compliance_cu': 12.0,
         'output_mv': 0.3, 'gain_db': 62.0, 'adc_ceiling_dbu': 16.0}),
    'heavy-tonearm-subsonic-warp-warn': _preset(
        'Soft MM cartridge on a heavy arm: the resonance is at the frequency of record warps',
        {**_MM, 'm_arm_g': 25.0, 'm_cart_g': 7.0, 'm_hardware_g': 1.0, 'compliance_cu': 25.0, 'enclosure': 'ported',
         'port_tuning_hz': 30.0, 'rumble_hpf_hz': 25.0}),
    'hot-preamp-adc-clipping-fail': _preset(
        'Loud MM cartridge with 55 dB of gain into a +10 dBu line input',
        {**_MM, 'output_mv': 7.0, 'gain_db': 55.0, 'adc_ceiling_dbu': 10.0}),
    'ported-garage-sub-rumble-hpf': _preset(
        'MM chain into a ported garage subwoofer tuned to 32 Hz, with a 25 Hz rumble high-pass',
        {**_MM, 'enclosure': 'ported', 'port_tuning_hz': 32.0, 'rumble_hpf_hz': 25.0}, hpf_type='lr4', hpf_hz=25.0),
    'dj-high-output-mm-pro-interface': _preset(
        'High-output DJ cartridge into an interface with a +22 dBu line input',
        {**_MM, 'r_cart_ohm': 900.0, 'c_cable_pf': 90.0, 'm_arm_g': 13.0, 'compliance_cu': 12.0, 'output_mv': 9.5,
         'gain_db': 38.0, 'preamp_overload_margin_db': 20.5, 'adc_ceiling_dbu': 22.0}, topology='biamp'),
    'unsafe-missing-rumble-hpf-fail': _preset(
        'MM chain into a ported subwoofer without any rumble high-pass',
        {**{key: value for key, value in _MM.items() if key != 'rumble_hpf_hz'}, 'enclosure': 'ported',
         'port_tuning_hz': 30.0})}


class PhonoStageError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PhonoStageError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name, low, high, unit=''):
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise PhonoStageError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _chain_number(value, name):
    return _finite(value, name, *CHAIN_NUMBERS[name][:3])


def _choice(value, name, allowed):
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise PhonoStageError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    return value


def _checked(values, what, numbers, choices, flags=()):
    if type(values) is not dict:
        raise PhonoStageError(f'{what}: must be an object')
    for name in values:
        if name not in numbers and name not in choices and name not in flags:
            raise PhonoStageError(f'{what}: {ascii(name)[:60]} is not a known field', 'unknown_field')
    checked = {}
    for name, (low, high, unit, default, _) in numbers.items():
        value = values.get(name)
        checked[name] = default if value is None else _finite(value, name, low, high, unit)
    for name, (allowed, default, _) in choices.items():
        value = values.get(name)
        checked[name] = default if value is None else _choice(value, name, allowed)
    for name in flags:
        value = values.get(name)
        checked[name] = False if value is None else value
        if type(checked[name]) is not bool:
            raise PhonoStageError(f'{name}: must be true or false')
    return checked


def validate_chain(values):
    """All fields of a chain with their defaults. None stands for a value that is not given."""
    chain = _checked(values, 'chain', CHAIN_NUMBERS, CHAIN_CHOICES)
    for group, names in GROUPS.items():
        missing = [name for name in names if chain[name] is None]
        given = [name for name in (*names, *DEPENDENTS[group]) if chain[name] is not None]
        if missing and given:
            raise PhonoStageError(f"{missing[0]}: is required together with {given[0]}", 'missing_field')
    if chain['r_load_ohm'] is None:
        chain['r_load_ohm'] = DEFAULT_LOAD_OHM[chain['cartridge_type']]
    if chain['l_cart_mh'] is not None:
        total_capacitance_pf(chain['c_arm_pf'], chain['c_cable_pf'], chain['c_preamp_pf'])
    return chain


def validate_dsp(values):
    """All fields of the DSP request with their defaults. Every value outside the safety limits is refused."""
    dsp = _checked(values, 'dsp', DSP_NUMBERS, DSP_CHOICES, DSP_FLAGS)
    if dsp['auto_hf_compensation'] and dsp['hf_shelf_db'] < 0:
        raise PhonoStageError('hf_shelf_db: cannot be given together with auto_hf_compensation', 'conflict')
    if dsp['sub_delay_ms'] > 0 and dsp['topology'] != '2.1':
        raise PhonoStageError('sub_delay_ms: only the topology 2.1 has a subwoofer output', 'conflict')
    return dsp


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """The same with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _db(ratio):
    return 20 * math.log10(ratio)


def _positive(value, name):
    return _finite(value, name, 1e-12, 1e12)


def vrms_to_dbu(vrms):
    """20 log10(Vrms / 0.774597)."""
    return _db(_positive(vrms, 'vrms') / DBU_REFERENCE_VRMS)


def vrms_to_dbv(vrms):
    """20 log10(Vrms)."""
    return _db(_positive(vrms, 'vrms'))


def dbu_to_vrms(dbu):
    """0.774597 * 10^(dBu / 20)."""
    return DBU_REFERENCE_VRMS * 10 ** (_finite(dbu, 'dbu', -200.0, 200.0, 'dBu') / 20)


def dbu_to_dbfs(dbu, adc_ceiling_dbu):
    """The level of a sine relative to one at the full scale of the ADC."""
    return _finite(dbu, 'dbu', -200.0, 200.0, 'dBu') - _chain_number(adc_ceiling_dbu, 'adc_ceiling_dbu')


def total_capacitance_pf(c_arm_pf, c_cable_pf, c_preamp_pf):
    """Tonearm wire, cable and preamp input in parallel. A sum below 0.1 pF is refused."""
    total = (_chain_number(c_arm_pf, 'c_arm_pf') + _chain_number(c_cable_pf, 'c_cable_pf')
             + _chain_number(c_preamp_pf, 'c_preamp_pf'))
    return _finite(total, 'total capacitance', 0.1, 30000.0, 'pF')


def _rlc(l_cart_mh, r_cart_ohm, r_load_ohm, c_total_pf):
    """Validated L, R_cart, R_load and C in SI units."""
    return (_chain_number(l_cart_mh, 'l_cart_mh') * 1e-3, _chain_number(r_cart_ohm, 'r_cart_ohm'),
            _chain_number(r_load_ohm, 'r_load_ohm'), _finite(c_total_pf, 'c_total_pf', 0.1, 30000.0, 'pF') * 1e-12)


def electrical_resonance_hz(l_cart_mh, c_total_pf):
    """1 / (2 pi sqrt(L C))."""
    inductance, _, _, capacitance = _rlc(l_cart_mh, 1.0, 1.0, c_total_pf)
    return 1 / (2 * math.pi * math.sqrt(inductance * capacitance))


def _transfer(parts, frequency_hz):
    inductance, coil, load, capacitance = parts
    omega = 2 * math.pi * frequency_hz
    parallel = 1 / (1 / load + 1j * omega * capacitance)
    return parallel / (coil + 1j * omega * inductance + parallel)


def transfer_function(frequency_hz, l_cart_mh, r_cart_ohm, r_load_ohm, c_total_pf):
    """The complex H(f) = Zp / (R_cart + j w L + Zp), not normalized."""
    return _transfer(_rlc(l_cart_mh, r_cart_ohm, r_load_ohm, c_total_pf),
                     _finite(frequency_hz, 'frequency_hz', 0.1, 1e9, 'Hz'))


def response_db(frequency_hz, l_cart_mh, r_cart_ohm, r_load_ohm, c_total_pf):
    """The level at one frequency relative to 1 kHz."""
    values = l_cart_mh, r_cart_ohm, r_load_ohm, c_total_pf
    return _db(abs(transfer_function(frequency_hz, *values)) / abs(transfer_function(REFERENCE_HZ, *values)))


def loaded_q_and_peak(l_cart_mh, r_cart_ohm, r_load_ohm, c_total_pf):
    """(Q, peak frequency in Hz, peak in dB relative to 1 kHz). Without a peak: (Q, None, 0.0)."""
    parts = _rlc(l_cart_mh, r_cart_ohm, r_load_ohm, c_total_pf)
    inductance, coil, load, capacitance = parts
    a, b, g = 1 + coil / load, inductance / load + coil * capacitance, inductance * capacitance
    q, square = math.sqrt(a * g) / b, a / g - b * b / (2 * g * g)
    if square <= 0:
        return q, None, 0.0
    frequency = math.sqrt(square) / (2 * math.pi)
    return q, frequency, _db(abs(_transfer(parts, frequency)) / abs(_transfer(parts, REFERENCE_HZ)))


def _audible_peak(values, at_20k):
    """(frequency, level) of the highest point within 20 kHz, or (None, 0.0) if nothing is above 1 kHz."""
    _, peak_hz, peak_db = loaded_q_and_peak(*values)
    if peak_hz is not None and peak_hz <= AUDIBLE_HZ:
        return peak_hz, peak_db
    return (AUDIBLE_HZ, at_20k) if at_20k > 0 else (None, 0.0)      # it still rises at 20 kHz, or never does


def _droops(at_15k, at_20k):
    return _tidy(at_15k) < DROOP_15K_DB or _tidy(at_20k) < DROOP_20K_DB


def recommend_capacitance(l_cart_mh, r_cart_ohm, r_load_ohm):
    """{'min_pf', 'max_pf', 'target_pf', 'reason'}; the numbers are None if capacitance cannot do it or hardly matters.

    The range has every whole value from 50 to 500 pF whose resonance is at 12 kHz or above and whose response has no
    peak or droop that ``analyze_loading`` would warn of. The target is the one that deviates least from flat between 1
    and 20 kHz. A resonance above 20 kHz is fine: forcing it below that would only add a peak.
    """
    def result(reason, first=None, last=None, target=None):
        return {'min_pf': first, 'max_pf': last, 'target_pf': target, 'reason': reason}
    if electrical_resonance_hz(l_cart_mh, PRACTICAL_PF[0]) < RESONANCE_HZ:
        _rlc(l_cart_mh, r_cart_ohm, r_load_ohm, 1.0)
        return result('The inductance is so high that the resonance is below 12 kHz even at 50 pF: keep the '
                      'capacitance as low as possible.')
    deviations, good = {}, []
    for capacitance in range(int(PRACTICAL_PF[0]), int(PRACTICAL_PF[1]) + 1):
        values = l_cart_mh, r_cart_ohm, r_load_ohm, float(capacitance)
        parts = _rlc(*values)
        reference = abs(_transfer(parts, REFERENCE_HZ))
        levels = {hz: _db(abs(_transfer(parts, hz)) / reference) for hz in RESPONSE_HZ}
        deviations[capacitance] = max(map(abs, levels.values()))
        if (_tidy(electrical_resonance_hz(l_cart_mh, values[3])) >= RESONANCE_HZ
                and _tidy(_audible_peak(values, levels[AUDIBLE_HZ])[1]) < PEAK_WARN_DB
                and not _droops(levels[15000.0], levels[AUDIBLE_HZ])):
            good.append(capacitance)
    if not good:
        return result('No capacitance from 50 to 500 pF gives this coil an even treble with this load: check the '
                      'stated inductance and the load resistance first.')
    if len(good) == len(deviations) and max(deviations.values()) < NOT_CRITICAL_DB:
        return result('The treble is even with any normal cable: the capacitance is not critical.')
    return result('Every value in the range keeps the treble even; the target deviates least from flat between 1 and '
                  '20 kHz.', float(good[0]), float(good[-1]), float(min(good, key=deviations.get)))


def tonearm_resonance_hz(m_eff_g, compliance_cu):
    """1000 / (2 pi sqrt(M C)) for the whole moving mass in g and the compliance in 1e-6 cm/dyne."""
    mass = _finite(m_eff_g, 'm_eff_g', 1.0, 200.0, 'g')
    return 1000 / (2 * math.pi * math.sqrt(mass * _chain_number(compliance_cu, 'compliance_cu')))


def highpass_db(frequency_hz, hpf_hz, hpf_type='butterworth4'):
    """The level of the 4th-order rumble high-pass, which is never above 0 dB."""
    _choice(hpf_type, 'hpf_type', tuple(HPF_TYPES))
    ratio = (_finite(hpf_hz, 'hpf_hz', 1.0, 200.0, 'Hz') / _finite(frequency_hz, 'frequency_hz', 0.1, 1e6, 'Hz')) ** 4
    return (-20 * math.log10(1 + ratio) if hpf_type == 'lr4' else -10 * math.log10(1 + ratio * ratio)) + 0.0


def highshelf_db(frequency_hz, shelf_hz, gain_db, q=MAX_SHELF_Q, sample_rate_hz=48000):
    """The level of the cut-only CamillaDSP Highshelf (RBJ cookbook) at one frequency."""
    rate = _choice(sample_rate_hz, 'sample_rate_hz', SAMPLE_RATES)
    frequency = _finite(frequency_hz, 'frequency_hz', 0.1, rate * 0.499, 'Hz')
    corner = _finite(shelf_hz, 'hf_shelf_hz', *DSP_NUMBERS['hf_shelf_hz'][:3])
    gain = _finite(gain_db, 'hf_shelf_db', *DSP_NUMBERS['hf_shelf_db'][:3])
    q = _finite(q, 'hf_shelf_q', *DSP_NUMBERS['hf_shelf_q'][:3])
    # The bilinear transform maps the frequency exactly like this.
    s = 1j * math.tan(math.pi * frequency / rate) / math.tan(math.pi * corner / rate)
    root = 10 ** (gain / 40)
    slope = math.sqrt(root) / q
    return _db(abs(root * (root * s * s + slope * s + 1) / (s * s + slope * s + root)))


# ---- judgements ----------------------------------------------------------------------------------
def worst(verdicts):
    """The worst of some verdicts, PASS for none."""
    return max(verdicts, key=VERDICTS.index, default='PASS')


def _finding(verdict, code, message, advice=None):
    return {'verdict': verdict, 'code': code, 'message': message, 'advice': advice}


def _part(findings, **values):
    return {'verdict': worst(item['verdict'] for item in findings), **_plain(values), 'findings': findings}


def _need(chain, group):
    chain = validate_chain(chain)
    if chain[GROUPS[group][0]] is None:
        raise PhonoStageError(f'{GROUPS[group][0]}: is required for {group}', 'missing_field')
    return chain


def _capacitance_advice(chain, total, wanted):
    if wanted['target_pf'] is None:
        most = PRACTICAL_PF[1]
        return wanted['reason'] + (f' Now it is {total:.0f} pF: bring it below {most:.0f} pF.' if total > most else '')
    target, fixed = wanted['target_pf'], chain['c_arm_pf'] + chain['c_preamp_pf']
    text = (f"Aim for {target:.0f} pF in all ({wanted['min_pf']:.0f} to {wanted['max_pf']:.0f} pF); now it is "
            f'{total:.0f} pF.')
    if total <= target:
        return text + ' Add the difference with the capacitance setting of the preamp.'
    if target > fixed:
        return text + f' That leaves {target - fixed:.0f} pF for the cable: use a shorter or low-capacitance one.'
    if wanted['max_pf'] > fixed:
        return text + (f' Arm wire and preamp input alone have {fixed:.0f} pF: use the shortest cable, of at most '
                       f"{wanted['max_pf'] - fixed:.0f} pF, and lower the setting of the preamp if it has one.")
    return text + ' Arm wire and preamp input alone take that up: lower the capacitance setting of the preamp first.'


def analyze_loading(chain):
    """The electrical resonance, damping and treble response of the loaded cartridge."""
    chain = _need(chain, 'loading')
    total = total_capacitance_pf(chain['c_arm_pf'], chain['c_cable_pf'], chain['c_preamp_pf'])
    values = chain['l_cart_mh'], chain['r_cart_ohm'], chain['r_load_ohm'], total
    resonance = electrical_resonance_hz(chain['l_cart_mh'], total)
    q, peak_hz, peak_db = loaded_q_and_peak(*values)
    table = []
    for hz in RESPONSE_HZ:
        ratio = transfer_function(hz, *values)
        table.append({'hz': hz, 'db': response_db(hz, *values), 'phase_deg': math.degrees(cmath.phase(ratio)),
                      'real': ratio.real, 'imag': ratio.imag})
    at_15k, at_20k = response_db(15000.0, *values), response_db(20000.0, *values)
    audible_hz, audible_db = _audible_peak(values, at_20k)
    wanted = recommend_capacitance(*values[:3])
    advice, kind, found = _capacitance_advice(chain, total, wanted), chain['cartridge_type'], []
    text = f'{total:.0f} pF and {chain["l_cart_mh"]:g} mH resonate at {resonance / 1000:.1f} kHz with a Q of {q:.2f}'
    if _tidy(audible_db) >= PEAK_WARN_DB:
        found.append(_finding('FAIL' if _tidy(audible_db) > PEAK_FAIL_DB else 'WARN', 'HF_PEAK',
                              f'{text}: the treble peaks by {audible_db:+.1f} dB at {audible_hz / 1000:.1f} kHz, which '
                              'sounds harsh.', advice))
    if _droops(at_15k, at_20k):
        found.append(_finding('WARN', 'HF_ROLLOFF', f'The treble falls early: {at_15k:+.1f} dB at 15 kHz and '
                              f'{at_20k:+.1f} dB at 20 kHz.', advice))
    if kind == 'mm' and _tidy(resonance) < RESONANCE_HZ:
        found.append(_finding('WARN', 'RESONANCE_IN_BAND', f'{text}, below the 12 kHz that keep it out of the music.',
                              advice))
    if not found:
        found.append(_finding('PASS', 'LOADING_OK', f'{text}; 15 kHz is at {at_15k:+.1f} dB.'))
    low, high = LOAD_OHM[kind]
    if not low <= chain['r_load_ohm'] <= high:
        found.append(_finding('WARN', 'LOAD_UNUSUAL', f"A load of {chain['r_load_ohm']:g} ohm is unusual for a "
                              f'{kind.upper()} cartridge.', f'Use {low:g} to {high:g} ohm, as its maker states.'))
    return _part(found, total_capacitance_pf=total, resonance_hz=resonance, q=q, peak_hz=peak_hz, peak_db=peak_db,
                 audible_peak_hz=audible_hz, audible_peak_db=audible_db, response_15khz_db=at_15k,
                 response_20khz_db=at_20k,
                 loading_loss_db=_db(chain['r_load_ohm'] / (chain['r_load_ohm'] + chain['r_cart_ohm'])),
                 recommended_capacitance=wanted, response=table)


def analyze_tonearm(chain):
    """The resonance of the arm mass on the compliance of the stylus."""
    chain = _need(chain, 'tonearm')
    mass = chain['m_arm_g'] + chain['m_cart_g'] + chain['m_hardware_g']
    resonance = tonearm_resonance_hz(mass, chain['compliance_cu'])
    exact = _tidy(resonance)
    ideal = [1e6 / ((2 * math.pi * hz) ** 2 * chain['compliance_cu']) for hz in reversed(ARM_IDEAL_HZ)]
    text = f"{mass:g} g and {chain['compliance_cu']:g} cu resonate at {resonance:.1f} Hz"
    range_text = f'{ideal[0]:.1f} to {ideal[1]:.1f} g'
    lighter = f'Use a lighter arm or headshell, or a stiffer cartridge: {range_text} in all suit this one.'
    heavier = f'Use a heavier headshell, or a softer cartridge: {range_text} in all suit this one.'
    if exact < ARM_SEVERE_HZ[0]:
        grade, found = 'low', _finding(
            'WARN', 'ARM_RESONANCE_LOW', f'{text}: warped records excite it, which pumps the woofers and can bottom a '
            'ported subwoofer.', f'{lighter} Keep a rumble high-pass in place.')
    elif exact < ARM_IDEAL_HZ[0]:
        grade, found = 'marginal_low', _finding(
            'WARN', 'ARM_RESONANCE_MARGINAL_LOW', f'{text}, a little below 8 to 12 Hz.', lighter)
    elif exact > ARM_SEVERE_HZ[1]:
        grade, found = 'high', _finding(
            'WARN', 'ARM_RESONANCE_HIGH', f'{text}: it reaches into the music and muddies the bass.', heavier)
    elif exact > ARM_IDEAL_HZ[1]:
        grade, found = 'marginal_high', _finding(
            'WARN', 'ARM_RESONANCE_MARGINAL_HIGH', f'{text}, a little above 8 to 12 Hz.', heavier)
    else:
        grade, found = 'ideal', _finding('PASS', 'ARM_RESONANCE_OK', f'{text}, within 8 to 12 Hz.')
    return _part([found], effective_mass_g=mass, resonance_hz=resonance, grade=grade, ideal_min_mass_g=ideal[0],
                 ideal_max_mass_g=ideal[1])


def analyze_gain(chain):
    """Levels at the ADC and the headroom that clicks have, in the ADC and in the phono stage."""
    chain = _need(chain, 'gain')
    volts = chain['output_mv'] / 1000 * 10 ** (chain['gain_db'] / 20)
    dbu, ceiling = vrms_to_dbu(volts), chain['adc_ceiling_dbu']
    nominal = dbu_to_dbfs(dbu, ceiling)
    margin, crest, clicks = chain['preamp_overload_margin_db'], chain['crest_db'], chain['click_allowance_db']
    stage, headroom = 'adc', -nominal
    if margin is not None and margin < headroom:
        stage, headroom = 'preamp', margin
    exact, where = _tidy(headroom), 'ADC' if stage == 'adc' else 'phono stage'
    most = chain['gain_db'] - HEADROOM_WARN_DB - nominal
    advice = ('Use a phono stage with a higher overload level or a cartridge with less output.' if stage == 'preamp'
              else f'Use at most {math.floor(_tidy(most) * 10) / 10:g} dB of gain, or an input that takes a higher '
              'level. A limiter in the DSP comes after the ADC and cannot undo clipping.')
    side = 'above' if headroom >= 0 else 'below'
    text = f'Nominal level {nominal:.1f} dBFS; the {where} clips {abs(headroom):.1f} dB {side} it'
    clipping = _tidy(crest - headroom) > 0
    if clipping:
        found = _finding('FAIL', 'MUSIC_CLIPS', f'{text}, and music peaks need {crest:g} dB.', advice)
    elif exact < HEADROOM_FAIL_DB:
        found = _finding('FAIL', 'HEADROOM_TOO_LOW', f'{text}, less than 12 dB.', advice)
    elif exact < HEADROOM_WARN_DB:
        found = _finding('WARN', 'HEADROOM_LOW', f'{text}, less than the 18 dB that clicks and pops need.', advice)
    else:
        found = _finding('PASS', 'HEADROOM_OK', f'{text}.')
        if _tidy(clicks - headroom) > 0:
            found['message'] += f' Clicks of {clicks:g} dB still clip for a moment.'
    return _part([found], nominal_vrms=volts, nominal_dbu=dbu, nominal_dbv=vrms_to_dbv(volts), nominal_dbfs=nominal,
                 music_peak_dbfs=nominal + crest, click_peak_dbfs=nominal + clicks, adc_headroom_db=-nominal,
                 preamp_headroom_db=margin, click_headroom_db=headroom, click_margin_db=headroom - clicks,
                 limiting_stage=stage, music_clips=clipping, clicks_clip=_tidy(clicks - headroom) > 0,
                 max_gain_db_for_18db_adc_headroom=most)


def analyze_rumble(chain):
    """Whether the woofers are protected from warps and rumble below the bass."""
    chain = _need(chain, 'rumble')
    corner, tuning, ported = chain['rumble_hpf_hz'], chain['port_tuning_hz'], chain['enclosure'] == 'ported'
    least = max(PORTED_HPF_MIN_HZ, PORT_SHARE * (tuning or 0.0)) if ported else None
    arm = None
    if chain['compliance_cu'] is not None:
        arm = tonearm_resonance_hz(chain['m_arm_g'] + chain['m_cart_g'] + chain['m_hardware_g'],
                                   chain['compliance_cu'])
    if least is not None and _tidy(least) > HIGH_HPF_HZ:     # a high port tuning, which dsp-config refuses
        highest, wanted = tuning, f'{least:.1f} to {tuning:g} Hz'
        advice = f'Use a high-pass at {wanted}. dsp-config stops at 30 Hz and refuses this port tuning.'
    else:
        highest, wanted = HIGH_HPF_HZ, f'{max(RUMBLE_HPF_HZ[0], least or 0.0):.4g} to 30 Hz'
        advice = 'Use the configuration of dsp-config, which always has a rumble high-pass at 20 to 30 Hz.'
    if ported and corner is None:
        found = _finding('FAIL', 'RUMBLE_HPF_MISSING', 'A ported subwoofer without a rumble high-pass: below the port '
                         'tuning nothing holds the cone back, and record warps can bottom it.', advice)
    elif ported and _tidy(corner) < _tidy(least):
        found = _finding('FAIL', 'RUMBLE_HPF_TOO_LOW', f'A high-pass at {corner:g} Hz is too low for this ported '
                         f'subwoofer, which needs at least {least:.1f} Hz.', advice)
    elif corner is None and chain['enclosure'] == 'sealed' and arm is not None and _tidy(arm) < ARM_IDEAL_HZ[0]:
        found = _finding('WARN', 'RUMBLE_HPF_ADVISED', f'The arm resonates at {arm:.1f} Hz and no rumble high-pass is '
                         'stated: warps pump the woofer.', advice)
    elif corner is not None and corner > highest:
        found = _finding('WARN', 'RUMBLE_HPF_HIGH', f'A high-pass at {corner:g} Hz takes away bass of the music.',
                         f'Use {wanted}.')
    else:
        found = _finding('PASS', 'RUMBLE_OK', 'Nothing here calls for a rumble high-pass.' if corner is None else
                         f'A rumble high-pass at {corner:g} Hz is in place.')
    return _part([found], enclosure=chain['enclosure'], rumble_hpf_hz=corner, port_tuning_hz=tuning,
                 required_hpf_hz=least)


_ANALYZERS = {'loading': analyze_loading, 'tonearm': analyze_tonearm, 'gain': analyze_gain, 'rumble': analyze_rumble}


def analyze_chain(chain):
    """Judge every part of the chain whose values are given. The others are in ``not_judged`` and never count as passed.
    """
    checked = validate_chain(chain)
    parts = {name: analyze(chain) for name, analyze in _ANALYZERS.items() if checked[GROUPS[name][0]] is not None}
    if not parts:
        raise PhonoStageError('chain: has nothing to judge; give the values of loading, tonearm, gain or rumble',
                              'missing_field')
    verdict = worst(part['verdict'] for part in parts.values())
    return {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'ok': verdict != 'FAIL', 'inputs': checked,
            'not_judged': [name for name in _ANALYZERS if name not in parts], **parts, 'safety_note': SAFETY_NOTE}


# ---- DSP configuration ---------------------------------------------------------------------------
def rumble_hpf_for(port_tuning_hz=None, hpf_hz=None):
    """The corner of the rumble high-pass, from 20 to 30 Hz and at least 0.65 of the port tuning."""
    least = 0.0 if port_tuning_hz is None else PORT_SHARE * _chain_number(port_tuning_hz, 'port_tuning_hz')
    if _tidy(least) > RUMBLE_HPF_HZ[1]:
        raise PhonoStageError(f'port_tuning_hz: needs a high-pass at {least:.1f} Hz, above the 30 Hz of a rumble '
                              'filter', 'unsafe_setting')
    if hpf_hz is None:
        return min(max(DEFAULT_RUMBLE_HPF_HZ, math.ceil(_tidy(least) * 10) / 10), RUMBLE_HPF_HZ[1])
    corner = _finite(hpf_hz, 'hpf_hz', *RUMBLE_HPF_HZ, 'Hz')
    if _tidy(corner) < _tidy(least):
        raise PhonoStageError(f'hpf_hz: must be at least {least:.4g} Hz for this port tuning', 'unsafe_setting')
    return corner


def peaking_db(frequency_hz, center_hz, gain_db, q, sample_rate_hz=48000):
    """The level of a cut-only CamillaDSP Peaking filter (RBJ cookbook) at one frequency."""
    rate = _choice(sample_rate_hz, 'sample_rate_hz', SAMPLE_RATES)
    frequency = _finite(frequency_hz, 'frequency_hz', 0.1, rate * 0.499, 'Hz')
    center = _finite(center_hz, 'center_hz', *HF_CUT_HZ, 'Hz')
    gain, q = _finite(gain_db, 'gain_db', -12.0, MAX_EQ_GAIN_DB, 'dB'), _finite(q, 'q', *HF_CUT_Q)
    s = 1j * math.tan(math.pi * frequency / rate) / math.tan(math.pi * center / rate)
    root = 10 ** (gain / 40)
    return _db(abs((s * s + s * root / q + 1) / (s * s + s / (root * q) + 1)))


def fit_hf_cut(chain, sample_rate_hz=48000):
    """(center in Hz, gain in dB, Q) of the Peaking cut that flattens the electrical resonance best, or None.

    A resonance falls again above its peak, so a shelf would make the top octave worse. The fit minimizes the rms
    deviation from flat over the response table. None if the peak within 20 kHz is below 1 dB or outside of 2 to 18 kHz.
    """
    loading = analyze_loading(chain)
    peak_hz, peak_db = loading['audible_peak_hz'], loading['audible_peak_db']
    if peak_db < 1.0 or not HF_CUT_HZ[0] <= peak_hz <= HF_CUT_HZ[1]:
        return None
    levels = [(row['hz'], row['db']) for row in loading['response']]
    centers = {min(max(round(peak_hz * share, -1), HF_CUT_HZ[0]), HF_CUT_HZ[1]) for share in (0.9, 0.95, 1.0, 1.05)}
    candidates = [(center, -step / 2, q) for center in sorted(centers)
                  for step in range(1, min(math.floor(2 * peak_db), 24) + 1) for q in (0.5, 0.7071, 1.0, 1.4, 2.0)]
    return min(candidates, key=lambda item: sum(
        (level + peaking_db(hz, *item, sample_rate_hz=sample_rate_hz)) ** 2 for hz, level in levels))


def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def assert_safe_config(config):
    """Return the configuration, or raise PhonoStageError if it breaks one of the hard limits.

    It checks what ``build_dsp_config`` emits: the first step is the rumble high-pass on both inputs, every gain cuts, a
    shelf has a Q of at most 0.7071, mixed inputs never add up to a boost, a delay is 0 to 20 ms, both tweeters of a
    bi-amp have a high-pass at 800 Hz or above and the last step is the limiter on every output.
    """
    def refuse(text):
        raise PhonoStageError(f'config: {text}', 'unsafe_config')
    try:
        filters, pipeline, outputs = config['filters'], config['pipeline'], config['devices']['playback']['channels']
        for name, item in filters.items():
            kind, values = item['type'], item['parameters']
            if kind == 'Limiter':
                _finite(values['clip_limit'], 'clip_limit', *LIMITER_DBFS, 'dBFS')
            elif kind == 'Delay':
                if values['unit'] != 'ms':
                    refuse(f'{name} is not in ms')
                _finite(values['delay'], 'delay', 0.0, MAX_SUB_DELAY_MS, 'ms')
            elif kind == 'Biquad' and values['type'] == 'Highshelf':
                _finite(values['gain'], 'gain', -12.0, MAX_EQ_GAIN_DB, 'dB')
                _finite(values['q'], 'q', 0.1, MAX_SHELF_Q)
            elif kind == 'Biquad' and values['type'] == 'Peaking':
                _finite(values['gain'], 'gain', -12.0, MAX_EQ_GAIN_DB, 'dB')
                _finite(values['q'], 'q', *HF_CUT_Q)
            elif not (kind == 'BiquadCombo' and values['order'] == 4 and values['type'] in (
                    *HPF_TYPES.values(), 'LinkwitzRileyLowpass')):
                refuse(f'{name} is not known to only cut')
        for mixer in config.get('mixers', {}).values():
            for target in mixer['mapping']:
                if any(source.get('scale') not in (None, 'dB') for source in target['sources']):
                    refuse('has a mixer gain that is not in dB')
                total = sum(10 ** (_finite(source['gain'], 'mixer gain', -100.0, MAX_EQ_GAIN_DB, 'dB') / 20)
                            for source in target['sources'])
                if total > 1.0:
                    refuse('has a mixer output that can add up to a boost')
        first, last = pipeline[0], pipeline[-1]
        rumble = filters[first['names'][0]]['parameters']
        if first['channels'] != [0, 1] or rumble['type'] not in HPF_TYPES.values():
            refuse('does not start with the rumble high-pass')
        _finite(rumble['freq'], 'rumble high-pass', *RUMBLE_HPF_HZ, 'Hz')
        if sorted(last['channels']) != list(range(outputs)) or filters[last['names'][-1]]['type'] != 'Limiter':
            refuse('does not end with a limiter on every output')
        for step in pipeline:
            if step.get('bypassed'):
                refuse('has a bypassed step')
            if step['type'] not in ('Filter', 'Mixer'):
                refuse('has a step that is neither a filter nor a mixer')
        if outputs == 4:                    # bi-amp: the tweeters are outputs 2 and 3
            mixed = [step['type'] for step in pipeline].index('Mixer')
            for channel in (2, 3):
                corners = [filters[name]['parameters']['freq'] for step in pipeline[mixed + 1:] if channel in
                           step['channels'] for name in step['names'] if filters[name]['type'] == 'BiquadCombo'
                           and filters[name]['parameters']['type'] in HPF_TYPES.values()]
                if not corners:
                    refuse('has a tweeter without a high-pass')
                _finite(max(corners), 'tweeter high-pass', *DSP_NUMBERS['tweeter_hpf_hz'][:3])
    except (KeyError, IndexError, TypeError, AttributeError):
        refuse('is not one of this engine')
    return config


def _mixer(outputs):
    """A mixer from two inputs. Each output is (label, inputs)."""
    return {'channels': {'in': 2, 'out': len(outputs)}, 'labels': [label for label, _ in outputs], 'mapping': [
        {'dest': index, 'sources': [{'channel': channel, 'gain': 0.0 if len(inputs) == 1 else SUB_SUM_DB,
                                     'inverted': False} for channel in inputs]}
        for index, (_, inputs) in enumerate(outputs)]}


def build_dsp_config(chain=None, dsp=None):
    """The CamillaDSP configuration for the outputs of ``dsp['topology']``, checked by ``dsp_linter``.

    Returns {'config', 'settings', 'lint', 'notes', ...}. From the chain only the port tuning, the enclosure and, for the
    compensation of the treble, the loading are used. A chain that fails still gets its configuration, since that is
    safe and may be the remedy; ``chain_verdict``, ``chain_failures`` and the notes say so.
    """
    chain, dsp = {} if chain is None else chain, validate_dsp({} if dsp is None else dsp)
    checked, topology, rate = validate_chain(chain), dsp['topology'], dsp['sample_rate_hz']
    tuning = checked['port_tuning_hz'] if checked['enclosure'] == 'ported' else None
    corner = rumble_hpf_for(tuning, dsp['hpf_hz'])
    dsp['hpf_hz'], notes = corner, []
    report = analyze_chain(chain) if any(checked[names[0]] is not None for names in GROUPS.values()) else None
    failures = [] if report is None else [(name, item['code']) for name in _ANALYZERS if name in report
                                          for item in report[name]['findings'] if item['verdict'] == 'FAIL']
    if any(name == 'rumble' for name, _ in failures):
        notes.append('The chain FAILS without this high-pass: keep it in place whenever the turntable plays.')
    unsolved = [code for name, code in failures if name != 'rumble']
    if unsolved:
        notes.append(f"The chain FAILS ({', '.join(unsolved)}) in front of the ADC, which no DSP can repair: run "
                     'analyze and correct it first.')
    cut = None
    if dsp['auto_hf_compensation']:
        cut = fit_hf_cut(chain, rate)
        notes.append('No treble cut: the electrical response has no peak that calls for one.' if cut is None else
                     'The treble cut is fitted to the electrical response alone. Correct the capacitance instead if you '
                     'can.')

    filters = {'rumble_highpass': _combo(HPF_TYPES[dsp['hpf_type']], corner)}
    front, middle, mixer = ['rumble_highpass'], [], None
    if dsp['hf_shelf_db'] < 0:
        filters['treble_shelf'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highshelf', 'freq': dsp['hf_shelf_hz'], 'q': dsp['hf_shelf_q'], 'gain': dsp['hf_shelf_db']}}
        front.append('treble_shelf')
    if cut:
        filters['treble_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': cut[0], 'q': cut[2], 'gain': cut[1]}}
        front.append('treble_cut')
    woofers, tweeters = [0, 1], None
    if topology == '2.1':
        mixer, woofers = _mixer((('left', (0,)), ('right', (1,)), ('subwoofer', (0, 1)))), [2]
        filters['mains_highpass'] = _combo('LinkwitzRileyHighpass', dsp['crossover_hz'])
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', dsp['crossover_hz'])
        sub = ['sub_lowpass']
        if dsp['sub_delay_ms'] > 0:
            filters['sub_delay'] = {'type': 'Delay', 'parameters': {
                'delay': dsp['sub_delay_ms'], 'unit': 'ms', 'subsample': False}}
            sub.append('sub_delay')
        middle = [([0, 1], ['mains_highpass']), ([2], sub)]
    elif topology == 'biamp':
        mixer = _mixer((('left_woofer', (0,)), ('right_woofer', (1,)), ('left_tweeter', (0,)), ('right_tweeter', (1,))))
        tweeters = [2, 3]
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', dsp['tweeter_hpf_hz'])
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', dsp['tweeter_hpf_hz'])
        middle = [([0, 1], ['woofer_lowpass']), (tweeters, ['tweeter_highpass'])]
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': dsp['limiter_dbfs'], 'soft_clip': False}}
    outputs = mixer['channels']['out'] if mixer else 2

    def step(channels, names):
        return {'type': 'Filter', 'channels': channels, 'names': names}
    config = {
        'title': f'Turntable input, {topology}',
        'devices': {
            'samplerate': rate, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters, **({'mixers': {'phono_outputs': mixer}} if mixer else {}),
        'pipeline': [step([0, 1], front), *([{'type': 'Mixer', 'name': 'phono_outputs'}] if mixer else []),
                     *(step(channels, names) for channels, names in middle),
                     step(list(range(outputs)), ['output_limiter'])]}
    assert_safe_config(config)
    # Without a tuning the claim is about the highest one that this corner covers. A sealed one is checked like that too.
    covered = corner / PORT_SHARE
    lint = lint_dsp_config(config, tweeter_channels=tweeters, ported_sub_channels=woofers,
                           port_tuning_hz=covered if tuning is None else tuning)
    if lint['verdict'] != 'pass':           # never hand out what is not clean
        raise PhonoStageError(f"config: the linter objects: {(lint['violations'] + lint['warnings'])[0]}",
                              'unsafe_config')
    if tuning is None and checked['enclosure'] in (None, 'ported'):
        notes.append(f'No port tuning is given: this high-pass suits ports tuned to at most {covered:.1f} Hz.')
    notes.append('Replace both device placeholders, and keep the volume down for the first start.')
    return {'config': config, 'settings': _plain(dsp), 'chain_verdict': report and report['verdict'],
            'chain_failures': [code for _, code in failures], 'covers_port_tuning_up_to_hz': _tidy(covered),
            'rumble_attenuation_db': {f'{hz:g}': _tidy(highpass_db(hz, corner, dsp['hpf_type']))
                                      for hz in (5.0, 8.0, 10.0, 20.0, 40.0)},
            'lint': {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']},
            'notes': notes}


def _yaml_lines(value, indent):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:                               # a JSON scalar or list of scalars is valid YAML
            yield f'{pad}{key}: {json.dumps(item, allow_nan=False)}'


def to_yaml(config):
    """The YAML text of a configuration of ``build_dsp_config``. It refuses every other one."""
    try:
        return '\n'.join(_yaml_lines(assert_safe_config(config), 0)) + '\n'
    except PhonoStageError:
        raise
    except (TypeError, ValueError):         # NaN, or no JSON type, somewhere else in it
        raise PhonoStageError('config: is not one of this engine', 'unsafe_config') from None


def dsp_yaml(built):
    """The YAML text with the limits of the session and the notes as comments in front."""
    values = built['settings']
    comments = [
        f"Turntable rumble high-pass and limiter for CamillaDSP 4.1, topology {values['topology']}.",
        'Cut-only. Checked by dsp_linter: 0 warnings.',
        f"Session limits: sweeps at most {values['sweep_dbfs']:g} dBFS, direct identification at most "
        f"{values['identify_dbfs']:g} dBFS, {values['play_cap_minutes']:g} minutes.", *built['notes']]
    return ''.join(f'# {line}\n' for line in comments) + to_yaml(built['config'])


# ---- presets, thresholds and files ---------------------------------------------------------------
def get_preset(name):
    """A copy of one preset: {'description', 'chain', 'dsp'}."""
    if type(name) is not str or name not in PRESETS:
        raise PhonoStageError(f"preset: {ascii(name)[:60]} is not one of {', '.join(PRESETS)}", 'unknown_preset')
    preset = PRESETS[name]
    return {'description': preset['description'], 'chain': dict(preset['chain']), 'dsp': dict(preset['dsp'])}


def thresholds():
    """Every limit of a judgement and every hard safety limit."""
    return {
        'loading': {'peak_warn_db': PEAK_WARN_DB, 'peak_fail_above_db': PEAK_FAIL_DB,
                    'droop_15khz_warn_below_db': DROOP_15K_DB, 'droop_20khz_warn_below_db': DROOP_20K_DB,
                    'mm_resonance_warn_below_hz': RESONANCE_HZ, 'practical_capacitance_pf': list(PRACTICAL_PF),
                    'mm_load_ohm': list(LOAD_OHM['mm']), 'mc_load_ohm': list(LOAD_OHM['mc'])},
        'tonearm': {'ideal_hz': list(ARM_IDEAL_HZ), 'marginal_hz': list(ARM_SEVERE_HZ)},
        'gain': {'click_headroom_warn_below_db': HEADROOM_WARN_DB, 'click_headroom_fail_below_db': HEADROOM_FAIL_DB,
                 'default_crest_db': CHAIN_NUMBERS['crest_db'][3],
                 'default_click_allowance_db': CHAIN_NUMBERS['click_allowance_db'][3],
                 'adc_ceiling_dbu': list(CHAIN_NUMBERS['adc_ceiling_dbu'][:2])},
        'rumble': {'ported_hpf_min_hz': PORTED_HPF_MIN_HZ, 'port_tuning_share': PORT_SHARE,
                   'emitted_hpf_hz': list(RUMBLE_HPF_HZ)},
        'safety': {'max_eq_gain_db': MAX_EQ_GAIN_DB, 'max_shelf_q': MAX_SHELF_Q, 'limiter_dbfs': list(LIMITER_DBFS),
                   'max_sweep_dbfs': MAX_SWEEP_DBFS, 'max_identify_dbfs': MAX_IDENTIFY_DBFS,
                   'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ, 'sub_delay_ms': [0.0, MAX_SUB_DELAY_MS],
                   'max_play_minutes': MAX_PLAY_MINUTES}}


def _nesting(text):
    """The deepest nesting of brackets outside of strings."""
    depth = deepest = 0
    inside = escaped = False
    for char in text:
        if inside:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                inside = False
        elif char == '"':
            inside = True
        elif char in '[{':
            depth += 1
            deepest = max(deepest, depth)
        elif char in ']}':
            depth -= 1
    return deepest


def _unique(pairs):
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError('duplicate key')
    return dict(pairs)


def _no_constant(name):
    raise ValueError(name)


def parse_request(data):
    """{'description', 'chain', 'dsp'} of JSON bytes or text: the fields of a chain and, optionally, ``dsp``."""
    raw = data.encode('utf-8', 'surrogatepass') if isinstance(data, str) else data
    if type(raw) is not bytes:
        raise PhonoStageError('input: must be JSON text or bytes', 'invalid_input')
    if len(raw) > MAX_JSON_BYTES:
        raise PhonoStageError(f'input: is larger than {MAX_JSON_BYTES} bytes', 'invalid_input')
    try:
        text = raw.decode('utf-8')
        if _nesting(text) > MAX_JSON_DEPTH:
            raise PhonoStageError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'invalid_input')
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except PhonoStageError:
        raise
    except (ValueError, RecursionError):    # also bad UTF-8, NaN, a duplicate key and a huge integer
        raise PhonoStageError('input: is not valid JSON with finite numbers and unique keys', 'invalid_input') from None
    if type(value) is not dict:
        raise PhonoStageError('input: must be an object', 'invalid_input')
    dsp = value.pop('dsp', None)
    dsp = {} if dsp is None else dsp
    validate_chain(value)
    validate_dsp(dsp)
    return {'description': 'input', 'chain': value, 'dsp': dsp}


def read_request(path):
    """``parse_request`` of a regular file, or of stdin for ``-``."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise PhonoStageError('input: stdin is closed', 'input_unreadable')
            return parse_request(sys.stdin.buffer.read(MAX_JSON_BYTES + 1) or b'')
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise PhonoStageError('input: is not a regular file', 'input_unreadable')
            data = stream.read(MAX_JSON_BYTES + 1)
    except OSError as error:
        raise PhonoStageError(f"input: {error.strerror or 'cannot be read'}", 'input_unreadable') from None
    except PhonoStageError:
        raise
    except ValueError:                      # a null byte in the path
        raise PhonoStageError('input: is not a usable path', 'input_unreadable') from None
    return parse_request(data)


# ---- command line --------------------------------------------------------------------------------
def _write(text, stream):
    """Write one text and flush it. Returns the OSError if that fails, and nothing is written there any more."""
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        return error
    return None


def _complain(message):
    """One ASCII line on stderr. Whether somebody reads it does not change the exit status."""
    if sys.stderr is not None:                      # print would use stdout instead
        _write(f"error: {' '.join(message.split()).encode('ascii', 'backslashreplace').decode()}", sys.stderr)


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    error = None if sys.stdout is None else _write(text, sys.stdout)
    if error is not None and not isinstance(error, BrokenPipeError):        # such as a full disk
        _complain(f"output: {error.strerror or 'cannot be written'}")
        sys.exit(2)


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


def _kilohertz(value):
    return '-' if value is None else f'{value / 1000:.2f} kHz'


def _numbers_text(name, part):
    if name == 'loading':
        lines = [f"  {part['total_capacitance_pf']:g} pF, resonance {_kilohertz(part['resonance_hz'])}, Q "
                 f"{part['q']:.2f}, peak {part['peak_db']:+.2f} dB at {_kilohertz(part['peak_hz'])}",
                 '  ' + ', '.join(f"{row['hz'] / 1000:g}k {row['db']:+.1f}" for row in part['response']) + ' (dB)']
        wanted = part['recommended_capacitance']
        if wanted['target_pf'] is not None:
            lines.append(f"  Target capacitance {wanted['target_pf']:.0f} pF ({wanted['min_pf']:.0f} to "
                         f"{wanted['max_pf']:.0f} pF)")
        return lines
    if name == 'tonearm':
        return [f"  {part['effective_mass_g']:g} g, resonance {part['resonance_hz']:.2f} Hz, {part['grade']}"]
    if name == 'gain':
        return [f"  Nominal {part['nominal_vrms']:.4g} Vrms, {part['nominal_dbu']:+.1f} dBu, "
                f"{part['nominal_dbv']:+.1f} dBV, {part['nominal_dbfs']:.1f} dBFS",
                f"  Music peaks {part['music_peak_dbfs']:+.1f} dBFS, clicks {part['click_peak_dbfs']:+.1f} dBFS, click "
                f"headroom {part['click_headroom_db']:.1f} dB ({part['limiting_stage']})"]
    return []


def _report_text(name, report):
    lines = [f"{name}: {report['verdict']}"]
    for part_name in _ANALYZERS:
        part = report.get(part_name)
        if part is None:
            continue
        lines += [f"{part_name.capitalize()}: {part['verdict']}", *_numbers_text(part_name, part)]
        for item in part['findings']:
            lines.append(f"  [{item['verdict']}] {item['code']}: {item['message']}")
            if item['advice']:
                lines.append(f"         {item['advice']}")
    if report.get('not_judged'):
        lines.append(f"Not judged: {', '.join(report['not_judged'])}")
    return '\n'.join(lines)


COMPARED = {'resonance_hz': ('loading', 'resonance_hz'), 'q': ('loading', 'q'),
            'audible_peak_db': ('loading', 'audible_peak_db'), 'response_15khz_db': ('loading', 'response_15khz_db'),
            'arm_hz': ('tonearm', 'resonance_hz'), 'nominal_dbfs': ('gain', 'nominal_dbfs'),
            'click_headroom_db': ('gain', 'click_headroom_db')}


def compare_chains(chains):
    """Compare (name, chain) pairs. Every row has its numbers and their differences from the first row."""
    chains = list(chains) if isinstance(chains, (list, tuple)) else []
    if any(type(item) not in (list, tuple) or len(item) != 2 or type(item[0]) is not str for item in chains):
        raise PhonoStageError('compare: takes (name, chain) pairs')
    if len(chains) < 2:
        raise PhonoStageError('compare: needs at least two chains', 'missing_field')
    rows = []
    for name, chain in chains:
        report = analyze_chain(chain)
        values = {key: report[part][field] if part in report else None for key, (part, field) in COMPARED.items()}
        base = rows[0]['values'] if rows else values
        rows.append({'name': name, 'verdict': report['verdict'], 'values': values, 'difference': {
            key: None if value is None or base[key] is None else _tidy(value - base[key])
            for key, value in values.items()}})
    verdict = worst(row['verdict'] for row in rows)
    return {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'ok': verdict != 'FAIL', 'rows': rows}


def _compare_text(report):
    width = max(len(row['name']) for row in report['rows'])
    heads = ('f_res Hz', 'Q', 'peak dB', '15k dB', 'arm Hz', 'dBFS', 'headroom')
    lines = [f"{'':<{width}}  verdict " + ' '.join(f'{head:>9}' for head in heads)]
    for row in report['rows']:
        lines.append(f"{row['name']:<{width}}  {row['verdict']:<7} " + ' '.join(
            f"{'-':>9}" if value is None else f'{value:>9.0f}' if key == 'resonance_hz' else f'{value:>9.2f}'
            for key, value in row['values'].items()))
    return '\n'.join(lines)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.turntable_phono_stage_engine', allow_abbrev=False,
                     description='Loading, arm resonance, headroom and a safe rumble DSP config of a turntable. '
                                 'Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments. dsp-config '
                            'prints a safe configuration for a failing chain too, with a note, and exits with 0.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND', parser_class=_Parser)

    def add_fields(target, numbers, choices, flags=()):
        for name, (low, high, unit, default, text) in numbers.items():
            default = '' if default is None else f', default {default:g}'
            target.add_argument('--' + name.replace('_', '-'), dest=name, type=float, metavar='N',
                                help=f'{text} ({low:.10g} to {high:.10g} {unit}'.rstrip() + f'{default})')
        for name, (allowed, default, text) in choices.items():
            target.add_argument('--' + name.replace('_', '-'), dest=name, type=type(allowed[0]), metavar='NAME',
                                help=f"{text}: {', '.join(map(str, allowed))}"
                                     + ('' if default is None else f' (default {default})'))
        for name in flags:
            target.add_argument('--' + name.replace('_', '-'), dest=name, action='store_true', default=None,
                                help=flags[name])

    for name, text in (('analyze', 'judge the whole chain'), ('loading', 'judge the electrical loading only'),
                       ('compare', 'compare two or more chains'),
                       ('dsp-config', 'print a CamillaDSP configuration with a rumble high-pass'),
                       ('presets', 'list the presets with their verdicts'), ('thresholds', 'list all limits')):
        command = commands.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.',
                                      allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        if name == 'thresholds':
            continue
        command.add_argument('--preset', action='append', default=[], metavar='NAME', help='a preset, see presets')
        if name == 'presets':
            continue
        command.add_argument('--input', action='append', default=[], metavar='FILE',
                             help='a JSON object with the fields below and optionally "dsp"; - is stdin')
        command.add_argument('--all', action='store_true', help='all presets')
        if name != 'compare':
            add_fields(command, CHAIN_NUMBERS, CHAIN_CHOICES)
        if name == 'dsp-config':
            add_fields(command, DSP_NUMBERS, DSP_CHOICES, DSP_FLAGS)
    return parser


def _requests(options):
    """The chosen (name, request) pairs, with the single values of the command line put in."""
    names = list(PRESETS) if options['all'] else options['preset']
    if options['all'] and (options['preset'] or options['input']):
        raise PhonoStageError('--all: cannot be given together with --preset or --input', 'conflict')
    if options['input'].count('-') > 1:
        raise PhonoStageError('--input: stdin can be read only once', 'conflict')
    chosen = [(name, get_preset(name)) for name in names]
    chosen += [('input' if len(options['input']) == 1 else f'input-{index}', read_request(path))
               for index, path in enumerate(options['input'], 1)]
    if options['command'] == 'compare':
        return chosen
    chain, dsp = ({name: options[name] for name in fields if options.get(name) is not None}
                  for fields in ({**CHAIN_NUMBERS, **CHAIN_CHOICES}, {**DSP_NUMBERS, **DSP_CHOICES, **DSP_FLAGS}))
    if options['all']:
        if chain or dsp:
            raise PhonoStageError('--all: cannot be given together with single values', 'conflict')
        return chosen
    if len(chosen) > 1:
        raise PhonoStageError('give one --preset or --input; compare takes more', 'conflict')
    if not chosen:
        chosen = [('chain', {'description': 'chain', 'chain': {}, 'dsp': {}})]
    name, request = chosen[0]
    return [(name, {**request, 'chain': {**request['chain'], **chain}, 'dsp': {**request['dsp'], **dsp}})]


def _run(options):
    """(exit status, JSON value, text) of one command."""
    command = options['command']
    if command == 'thresholds':
        values = thresholds()
        return 0, {'schema_version': SCHEMA_VERSION, **values}, '\n'.join(
            line for group, items in values.items()
            for line in (f'{group}:', *(f'  {key:<30} {value}' for key, value in items.items())))
    if command == 'presets':
        rows = []
        for name in options['preset'] or PRESETS:
            preset = get_preset(name)
            rows.append({'name': name, 'verdict': analyze_chain(preset['chain'])['verdict'], **preset})
        width = max(map(len, PRESETS))
        return 0, {'schema_version': SCHEMA_VERSION, 'presets': rows}, '\n'.join(
            f"{row['name']:<{width}}  {row['verdict']}  {row['description']}" for row in rows)
    chosen = _requests(options)
    if command == 'compare':
        report = compare_chains([(name, request['chain']) for name, request in chosen])
        return int(not report['ok']), report, _compare_text(report)
    if command == 'dsp-config':
        built = [(name, build_dsp_config(request['chain'], request['dsp'])) for name, request in chosen]
        results = [{'name': name, **item, 'yaml': dsp_yaml(item)} for name, item in built]
        value = {'schema_version': SCHEMA_VERSION, 'ok': True,
                 **({'configs': results} if options['all'] else results[0])}
        return 0, value, '---\n'.join(item['yaml'] for item in results).rstrip('\n')
    reports = []
    for name, request in chosen:
        validate_dsp(request['dsp'])
        if command == 'loading':
            part = analyze_loading(request['chain'])
            report = {'schema_version': SCHEMA_VERSION, 'verdict': part['verdict'], 'ok': part['verdict'] != 'FAIL',
                      'loading': part, 'safety_note': SAFETY_NOTE}
        else:
            report = analyze_chain(request['chain'])
        reports.append({'name': name, **report})
    verdict = worst(report['verdict'] for report in reports)
    text = '\n\n'.join([*(_report_text(report['name'], report) for report in reports), SAFETY_NOTE])
    value = reports[0]
    if options['all']:
        value = {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'ok': verdict != 'FAIL', 'reports': reports}
    return int(verdict == 'FAIL'), value, text


def main(argv=None):
    """Run one command. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    try:
        status, value, text = _run(options)
    except PhonoStageError as error:
        if options['json']:
            _emit(json.dumps({'ok': False, 'error': error_payload(error)}, indent=2, allow_nan=False))
        _complain(error.message)
        return 2
    _emit(json.dumps(value, indent=2, allow_nan=False) if options['json'] else text)
    return status


if __name__ == '__main__':
    sys.exit(main())
