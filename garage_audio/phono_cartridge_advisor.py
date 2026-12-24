"""Phono cartridge loading, tonearm resonance and RIAA headroom advisor for turntables on a line-level ADC (stdlib).

``audit_phono_chain(...)`` judges one chain of cartridge, tonearm, phono preamp and ADC. It takes the fields of
``PhonoChain`` and returns a frozen ``PhonoReport``; ``to_dict()`` is plain JSON. The parts are also there on their own:
``ideal_gain_db``, ``divider_attenuation_db``, ``total_capacitance_pf``, ``lc_resonance_hz``, ``rlc_response_db``,
``rlc_peak``, ``groove_boost_db``, ``tonearm_resonance_hz``, ``compliance_10hz_from_100hz``, ``highpass_response_db``,
``rumble_filters``, ``assert_cut_only`` and ``list_interfaces``.

Every invalid value raises ``PhonoCartridgeAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Only the type, the rated output and the gain are required. A check whose values are missing is listed in ``not_judged``
and never counts as passed; a group of values that is only half given is refused.

Levels and gain:

* dBV = 20 log10(Vrms) and dBu = 20 log10(Vrms / sqrt(0.6)). So -10 dBV = 0.316228 Vrms and +4 dBu = 1.227653 Vrms.
* Delivered output = rated output * R_load / (R_load + R_coil). The rated output is taken as the one without a load.
* Ideal gain = 20 log10(target Vrms / delivered Vrms), and gain error = gain - ideal gain.
* An ADC target is its full scale in dBu plus the nominal level in dBFS, -18 unless given. A stated full scale replaces
  the one of the interface preset, for example because the input gain is not at its minimum.
* Recommended gain = the ideal gain, or less if the peaks of the groove need it to stay at or below -1 dBFS.
* More than 6 dB above the ideal gain warns and more than 12 dB fails. More than 6 dB below the recommended gain warns
  and more than 15 dB fails. A low-output MC at 48 dB or less, or another type at 55 dB or more, also fails as a wrong
  preamp input, but only if the level is wrong in the same direction: a low-output MI can well need 60 dB.

Electrical resonance of coil and cable:

* C = tonearm wire + cable + preamp input, and f_res = 1 / (2 pi sqrt(L C)).
* H(f) = Zp / (R_coil + j w L + Zp), with Zp = R_load || 1 / (j w C), relative to 1 kHz. With a = 1 + R_coil / R_load,
  b = L / R_load + R_coil C and g = L C, |1 / H|^2 = (a - g w^2)^2 + b^2 w^2, so Q = sqrt(a g) / b, and there is a peak
  at w^2 = a / g - b^2 / (2 g^2) if that is above 0.
* Only the part up to 20 kHz is judged: a peak above 3 dB warns and above 6 dB fails; 15 kHz more than 4 dB down warns
  and more than 9 dB down fails. Moving coils resonate far above that, and only warn here.
* This is the electrical part alone. The mechanical resonance of the stylus lifts the treble of many MM cartridges
  again, which is why a moderate loss passes.

Resistive load: below 5 * R_coil warns and below 2 * R_coil fails. 10 to 25 * R_coil is best for a low-output MC, which
warns from 10000 ohm on, as with the 47 kohm of an MM input. High-output MC, MM and MI are made for 47 kohm.

Overload:

* Peak input = delivered output * v_peak / v_ref. Both velocities have to be of the same kind, both peak or both rms.
* Margin = 20 log10(overload / peak input), at 1 kHz. Below 0 dB fails and below 3 dB warns.
* The level at the ADC uses the 1 kHz gain. RIAA playback turns higher frequencies down, so this is cautious for treble.
  From 0 dBFS fails and above -1 dBFS warns. Clicks that are louder than the groove only ever warn.

Tonearm:

* f = 1 / (2 pi sqrt(M C)), with M = arm + cartridge + hardware in kg and C = compliance in 1e-6 cm/dyne * 1e-3 m/N.
* 8 to 12 Hz passes, 7 to 8 and 12 to 14 Hz warn, and below 7 Hz (warps) and above 14 Hz (bass) fail.
* A compliance at 100 Hz is multiplied by 1.7. Real cartridges are at about 1.5 to 2, so this is an estimate.

Rumble filter: a ported subwoofer or an arm resonance below 8 Hz calls for a high-pass, Butterworth of 4th order, at
20 Hz for a ported subwoofer and 18 Hz otherwise. It only cuts. The limiter that goes with it is always from -12.0 to
-0.1 dBFS.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import sys
from typing import Optional

SCHEMA_VERSION = 1

CARTRIDGE_TYPES = ('mm', 'mc_low', 'mc_high', 'mi')
MOVING_COILS = ('mc_low', 'mc_high')
SUBWOOFER_TYPES = ('ported', 'sealed', 'none')

DBU_REFERENCE_VRMS = math.sqrt(0.6)         # 1 mW in 600 ohm
LINE_TARGETS_VRMS = {'consumer_minus10dbv': 10 ** (-10 / 20), 'pro_plus4dbu': DBU_REFERENCE_VRMS * 10 ** (4 / 20)}
TARGETS = (*LINE_TARGETS_VRMS, 'adc')
# Data sheet values of the line inputs at minimum gain. The microphone and instrument inputs differ.
INTERFACES = {
    'scarlett_2i2': {'description': 'Focusrite Scarlett 2i2 (2nd to 4th generation), line input at minimum gain',
                     'adc_full_scale_dbu': 22.0},
    'umc1820': {'description': 'Behringer U-PHORIA UMC1820, line input at minimum gain', 'adc_full_scale_dbu': 11.0}}

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'rated_output_mv': (0.01, 50.0, 'mV'), 'preamp_gain_db': (0.0, 100.0, 'dB'),
    'reference_velocity_cm_s': (0.5, 20.0, 'cm/s'), 'adc_full_scale_dbu': (-20.0, 40.0, 'dBu'),
    'nominal_headroom_dbfs': (-40.0, -6.0, 'dBFS'), 'coil_inductance_mh': (0.0001, 5000.0, 'mH'),
    'coil_resistance_ohm': (0.1, 20000.0, 'ohm'), 'load_resistance_ohm': (1.0, 1000000.0, 'ohm'),
    'tonearm_wire_pf': (0.0, 10000.0, 'pF'), 'cable_pf': (0.0, 10000.0, 'pF'),
    'preamp_input_pf': (0.0, 10000.0, 'pF'), 'recommended_min_pf': (0.0, 10000.0, 'pF'),
    'recommended_max_pf': (1.0, 10000.0, 'pF'), 'total_capacitance_pf': (0.1, 30000.0, 'pF'),
    'preamp_input_overload_mv': (0.1, 5000.0, 'mV'), 'peak_groove_velocity_cm_s': (5.0, 100.0, 'cm/s'),
    'click_above_peak_db': (0.0, 40.0, 'dB'), 'tonearm_effective_mass_g': (1.0, 100.0, 'g'),
    'cartridge_mass_g': (0.5, 50.0, 'g'), 'mounting_hardware_g': (0.0, 30.0, 'g'),
    'compliance_cu': (1.0, 100.0, 'cu'), 'compliance_100hz_cu': (1.0, 100.0, 'cu'),
    'total_mass_g': (1.0, 200.0, 'g'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
    'frequency_hz': (0.1, 1e9, 'Hz'), 'highpass_hz': (18.0, 20.0, 'Hz')}

DEFAULT_REFERENCE_VELOCITY, DEFAULT_PEAK_VELOCITY = 5.0, 30.0
DEFAULT_NOMINAL_DBFS, DEFAULT_LIMITER_DBFS = -18.0, -1.0
DEFAULT_HARDWARE_G, STANDARD_LOAD_OHM, DAMPED_LOAD_OHM = 0.5, 47000.0, 33000.0

# Judgements. A value exactly on a limit still gets the better one, except at 0 dBFS.
GAIN_WARN_DB, OVER_GAIN_FAIL_DB, UNDER_GAIN_FAIL_DB = 6.0, 12.0, 15.0
MM_GAIN_MAX_DB, MC_GAIN_MIN_DB = 48.0, 55.0
MAX_PEAK_DBFS, CLIP_DBFS = -1.0, 0.0
OVERLOAD_WARN_DB, OVERLOAD_FAIL_DB = 3.0, 0.0
REALISTIC_PEAK_VELOCITY = (25.0, 50.0)
AUDIBLE_HZ, NORMAL_HZ, ROLLOFF_HZ = 20000.0, 1000.0, 15000.0
PEAK_WARN_DB, PEAK_FAIL_DB, ROLLOFF_WARN_DB, ROLLOFF_FAIL_DB = 3.0, 6.0, -4.0, -9.0
EXTREME_CAPACITANCE_PF = 1000.0
LOAD_RATIO_WARN, LOAD_RATIO_FAIL, OPTIMAL_LOAD_RATIO = 5.0, 2.0, (10.0, 25.0)
MC_HIGH_LOAD_OHM, MM_LOAD_OHM = 10000.0, (22000.0, 100000.0)
ARM_FAIL_HZ, ARM_IDEAL_HZ = (7.0, 14.0), (8.0, 12.0)
COMPLIANCE_100HZ_FACTOR = 1.7
PORTED_HIGHPASS_HZ, OTHER_HIGHPASS_HZ, HIGHPASS_ORDER = 20.0, 18.0, 4

SEVERITIES = ('PASS', 'WARN', 'FAIL')
ASSUMPTIONS = (
    'The rated output is the one without a load, at 1 kHz and at the reference velocity.',
    'Peak and reference groove velocity are of the same kind, both peak or both rms.',
    'Levels and overload are those at 1 kHz, and 0 dBFS is the level of a sine at full scale.',
    'The treble response is the electrical part alone, without the mechanical resonance of the stylus.',
    'The arm resonance is the one of a rigid arm on an undamped cantilever.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data '
               'sheet nor a measurement. Turn the amplifiers off before you plug a phono cable or change a load, and '
               'start again at a low volume.')


class PhonoCartridgeAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PhonoCartridgeAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise PhonoCartridgeAdvisorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise PhonoCartridgeAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _conflict(name, other):
    raise PhonoCartridgeAdvisorError(f'{name}: cannot be given together with {other}', 'conflict')


def _missing(name, reason=''):
    raise PhonoCartridgeAdvisorError(f'{name}: is required{reason}', 'missing_field')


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


def _db(ratio):
    return 20 * math.log10(ratio)


def _dbu(vrms):
    return _db(vrms / DBU_REFERENCE_VRMS)


def _floor(value, step=0.1):
    return _tidy(math.floor(_tidy(value / step)) * step)


def _ceil(value, step=0.1):
    return _tidy(math.ceil(_tidy(value / step)) * step)


def ideal_gain_db(delivered_mv, target_vrms):
    """The gain at 1 kHz that brings ``delivered_mv`` to ``target_vrms``."""
    for value, name in ((delivered_mv, 'delivered_mv'), (target_vrms, 'target_vrms')):
        if type(value) not in (int, float) or not 0 < value <= 1e6:
            raise PhonoCartridgeAdvisorError(f'{name}: must be a finite number above 0')
    return _db(target_vrms) + 60 - _db(delivered_mv)        # no quotient, which could overflow


def divider_attenuation_db(load_resistance_ohm, coil_resistance_ohm):
    """20 log10(R_load / (R_load + R_coil)), which is 0 dB or less."""
    load = _number(load_resistance_ohm, 'load_resistance_ohm')
    return _db(load / (load + _number(coil_resistance_ohm, 'coil_resistance_ohm')))


def total_capacitance_pf(tonearm_wire_pf, cable_pf, preamp_input_pf):
    """The load capacitance: tonearm wire, cable and preamp input in parallel."""
    return (_number(tonearm_wire_pf, 'tonearm_wire_pf') + _number(cable_pf, 'cable_pf')
            + _number(preamp_input_pf, 'preamp_input_pf'))


def lc_resonance_hz(coil_inductance_mh, capacitance_pf):
    """1 / (2 pi sqrt(L C)) of the coil and the load capacitance."""
    henry = _number(coil_inductance_mh, 'coil_inductance_mh') * 1e-3
    return 1 / (2 * math.pi * math.sqrt(henry * _number(capacitance_pf, 'total_capacitance_pf') * 1e-12))


def _rlc(coil_inductance_mh, coil_resistance_ohm, load_resistance_ohm, capacitance_pf):
    """Validated L, R_coil, R_load and C in SI units."""
    return (_number(coil_inductance_mh, 'coil_inductance_mh') * 1e-3,
            _number(coil_resistance_ohm, 'coil_resistance_ohm'), _number(load_resistance_ohm, 'load_resistance_ohm'),
            _number(capacitance_pf, 'total_capacitance_pf') * 1e-12)


def _transfer(parts, frequency_hz):
    inductance, coil, load, capacitance = parts
    omega = 2 * math.pi * frequency_hz
    parallel = 1 / (1 / load + 1j * omega * capacitance)
    return parallel / (coil + 1j * omega * inductance + parallel)


def rlc_response_db(frequency_hz, coil_inductance_mh, coil_resistance_ohm, load_resistance_ohm, capacitance_pf):
    """The level of the loaded cartridge at one frequency relative to 1 kHz, from the complex transfer function."""
    parts = _rlc(coil_inductance_mh, coil_resistance_ohm, load_resistance_ohm, capacitance_pf)
    return _db(abs(_transfer(parts, _number(frequency_hz, 'frequency_hz'))) / abs(_transfer(parts, NORMAL_HZ)))


def rlc_peak(coil_inductance_mh, coil_resistance_ohm, load_resistance_ohm, capacitance_pf):
    """(Q, peak frequency in Hz, peak in dB relative to 1 kHz); a response without a peak has (Q, None, 0.0)."""
    parts = _rlc(coil_inductance_mh, coil_resistance_ohm, load_resistance_ohm, capacitance_pf)
    inductance, coil, load, capacitance = parts
    a, b, g = 1 + coil / load, inductance / load + coil * capacitance, inductance * capacitance
    q, square = math.sqrt(a * g) / b, a / g - b * b / (2 * g * g)
    if square <= 0:
        return q, None, 0.0
    frequency = math.sqrt(square) / (2 * math.pi)
    return q, frequency, _db(abs(_transfer(parts, frequency)) / abs(_transfer(parts, NORMAL_HZ)))


def groove_boost_db(peak_groove_velocity_cm_s, reference_velocity_cm_s=DEFAULT_REFERENCE_VELOCITY):
    """20 log10(v_peak / v_ref)."""
    return _db(_number(peak_groove_velocity_cm_s, 'peak_groove_velocity_cm_s')
               / _number(reference_velocity_cm_s, 'reference_velocity_cm_s'))


def compliance_10hz_from_100hz(compliance_100hz_cu):
    """The estimated compliance at 10 Hz: 1.7 times the one at 100 Hz."""
    return _number(compliance_100hz_cu, 'compliance_100hz_cu') * COMPLIANCE_100HZ_FACTOR


def _arm_hz(mass_g, compliance_cu):
    return 1 / (2 * math.pi * math.sqrt(mass_g * 1e-3 * compliance_cu * 1e-3))


def _arm_product(frequency_hz):
    """Mass in g times compliance in cu at which the arm resonates at this frequency."""
    return 1e6 / (2 * math.pi * frequency_hz) ** 2


def tonearm_resonance_hz(total_mass_g, compliance_cu):
    """1 / (2 pi sqrt(M C)) for the whole moving mass in g and the compliance at 10 Hz in 1e-6 cm/dyne."""
    return _arm_hz(_number(total_mass_g, 'total_mass_g'), _number(compliance_cu, 'compliance_cu'))


def highpass_response_db(frequency_hz, highpass_hz):
    """The level of the 4th-order Butterworth high-pass at one frequency. It is never above 0 dB."""
    ratio = _number(highpass_hz, 'highpass_hz') / _number(frequency_hz, 'frequency_hz')
    return -10 * math.log10(1 + ratio ** (2 * HIGHPASS_ORDER)) + 0.0


# ---- rumble filter -------------------------------------------------------------------------------
def assert_cut_only(filters):
    """Return CamillaDSP ``filters``, or raise if one is no 18 to 20 Hz high-pass and no limiter within its bounds."""
    if type(filters) is not dict:
        raise PhonoCartridgeAdvisorError('filters: must be an object', 'unsafe_filter')
    for name, item in filters.items():
        parameters = item.get('parameters') if type(item) is dict else None
        if type(parameters) is not dict:
            raise PhonoCartridgeAdvisorError(f'filters: {name} has no parameters', 'unsafe_filter')
        kind = item.get('type')
        if (kind == 'Limiter' and set(parameters) <= {'clip_limit', 'soft_clip'}
                and type(parameters.get('soft_clip', False)) is bool):
            _number(parameters.get('clip_limit'), 'limiter_dbfs')
        elif (kind == 'BiquadCombo' and parameters.get('type') == 'ButterworthHighpass'
              and set(parameters) == {'type', 'freq', 'order'} and type(parameters['order']) is int
              and parameters['order'] == HIGHPASS_ORDER):
            _number(parameters['freq'], 'highpass_hz')
        else:
            raise PhonoCartridgeAdvisorError(f'filters: {name} is not known to only cut', 'unsafe_filter')
    return filters


def rumble_filters(highpass_hz=PORTED_HIGHPASS_HZ, limiter_dbfs=DEFAULT_LIMITER_DBFS):
    """The CamillaDSP filters for the subwoofer: a cut-only 4th-order high-pass and a limiter."""
    return assert_cut_only({
        'phono_rumble_highpass': {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': _number(highpass_hz, 'highpass_hz'), 'order': HIGHPASS_ORDER}},
        'phono_limiter': {'type': 'Limiter', 'parameters': {
            'clip_limit': _number(limiter_dbfs, 'limiter_dbfs'), 'soft_clip': False}}})


# ---- inputs and results --------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class PhonoChain:
    """The stated values of one turntable chain, validated. None stands for a value that is not given.

    ``target`` is ``adc`` if an interface or an ADC full scale is given, and ``consumer_minus10dbv`` otherwise.
    ``adc_full_scale_dbu`` replaces the full scale of ``interface`` if both are given.
    ``click_above_peak_db`` is how much louder than the peak groove velocity a click is. The load is 47000 ohm unless
    given, except for ``mc_low``, where it has to be stated together with the coil resistance.
    """

    cartridge_type: str
    rated_output_mv: float
    preamp_gain_db: float
    reference_velocity_cm_s: float = DEFAULT_REFERENCE_VELOCITY
    target: Optional[str] = None
    interface: Optional[str] = None
    adc_full_scale_dbu: Optional[float] = None
    nominal_headroom_dbfs: Optional[float] = None
    coil_inductance_mh: Optional[float] = None
    coil_resistance_ohm: Optional[float] = None
    load_resistance_ohm: Optional[float] = None
    tonearm_wire_pf: Optional[float] = None
    cable_pf: Optional[float] = None
    preamp_input_pf: Optional[float] = None
    recommended_min_pf: Optional[float] = None
    recommended_max_pf: Optional[float] = None
    preamp_input_overload_mv: Optional[float] = None
    peak_groove_velocity_cm_s: float = DEFAULT_PEAK_VELOCITY
    click_above_peak_db: Optional[float] = None
    tonearm_effective_mass_g: Optional[float] = None
    cartridge_mass_g: Optional[float] = None
    mounting_hardware_g: float = DEFAULT_HARDWARE_G
    compliance_cu: Optional[float] = None
    compliance_100hz_cu: Optional[float] = None
    subwoofer_type: str = 'none'
    has_rumble_filter: bool = False
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS

    def __post_init__(self):
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name in LIMITS and not (value is None and field.default is None):
                object.__setattr__(self, field.name, _number(value, field.name))
        _choice(self.cartridge_type, 'cartridge_type', CARTRIDGE_TYPES)
        _choice(self.subwoofer_type, 'subwoofer_type', SUBWOOFER_TYPES)
        if type(self.has_rumble_filter) is not bool:
            raise PhonoCartridgeAdvisorError('has_rumble_filter: must be true or false')
        self._check_adc()
        self._check_loading()
        if self.peak_groove_velocity_cm_s < self.reference_velocity_cm_s:
            raise PhonoCartridgeAdvisorError('peak_groove_velocity_cm_s: must not be below reference_velocity_cm_s')
        if self.compliance_cu is not None and self.compliance_100hz_cu is not None:
            _conflict('compliance_100hz_cu', 'compliance_cu')
        arm = {'tonearm_effective_mass_g': self.tonearm_effective_mass_g, 'cartridge_mass_g': self.cartridge_mass_g,
               'compliance_cu': self.compliance_cu if self.compliance_100hz_cu is None else self.compliance_100hz_cu}
        self._check_group(arm, ' together with the other values of the tonearm')

    @staticmethod
    def _check_group(values, reason):
        absent = [name for name, value in values.items() if value is None]
        if 0 < len(absent) < len(values):
            _missing(absent[0], reason)

    def _check_adc(self):
        if self.interface is not None:
            _choice(self.interface, 'interface', tuple(INTERFACES))
        if self.target is not None:
            _choice(self.target, 'target', TARGETS)
        if self.resolved_target == 'adc':
            if self.full_scale_dbu is None:
                _missing('adc_full_scale_dbu', ' for the target adc, or an interface')
        elif self.nominal_headroom_dbfs is not None:
            raise PhonoCartridgeAdvisorError('nominal_headroom_dbfs: only applies to the target adc', 'conflict')

    def _check_loading(self):
        self._check_group({'tonearm_wire_pf': self.tonearm_wire_pf, 'cable_pf': self.cable_pf,
                           'preamp_input_pf': self.preamp_input_pf}, ' together with the other capacitances')
        total = self.capacitance_pf
        if total is not None:
            _number(total, 'total_capacitance_pf')
        for name in ('coil_inductance_mh', 'recommended_min_pf', 'recommended_max_pf'):
            if getattr(self, name) is not None and total is None:
                _missing('cable_pf', f' together with {name}')
        if self.coil_inductance_mh is not None and self.coil_resistance_ohm is None:
            _missing('coil_resistance_ohm', ' together with coil_inductance_mh')
        if self.coil_resistance_ohm is not None and self.load_ohm is None:
            _missing('load_resistance_ohm', ' for mc_low')
        if None not in (self.recommended_min_pf, self.recommended_max_pf) \
                and self.recommended_min_pf > self.recommended_max_pf:
            raise PhonoCartridgeAdvisorError('recommended_min_pf: must not be above recommended_max_pf')

    @property
    def is_mc(self):
        """Whether this is a moving coil."""
        return self.cartridge_type in MOVING_COILS

    @property
    def full_scale_dbu(self):
        """The full scale of the ADC in dBu, or None. A stated one goes before the one of the interface."""
        if self.adc_full_scale_dbu is not None or self.interface is None:
            return self.adc_full_scale_dbu
        return INTERFACES[self.interface]['adc_full_scale_dbu']

    @property
    def resolved_target(self):
        """The stated target, or the default one."""
        return self.target or ('consumer_minus10dbv' if self.full_scale_dbu is None else 'adc')

    @property
    def target_vrms(self):
        """The wanted nominal level after the preamp."""
        if self.resolved_target != 'adc':
            return LINE_TARGETS_VRMS[self.resolved_target]
        nominal = DEFAULT_NOMINAL_DBFS if self.nominal_headroom_dbfs is None else self.nominal_headroom_dbfs
        return DBU_REFERENCE_VRMS * 10 ** ((self.full_scale_dbu + nominal) / 20)

    @property
    def load_ohm(self):
        """The stated load, the standard 47000 ohm, or None for a low-output MC."""
        if self.load_resistance_ohm is not None or self.cartridge_type == 'mc_low':
            return self.load_resistance_ohm
        return STANDARD_LOAD_OHM

    @property
    def capacitance_pf(self):
        """The whole load capacitance, or None."""
        if self.cable_pf is None:
            return None
        return total_capacitance_pf(self.tonearm_wire_pf, self.cable_pf, self.preamp_input_pf)


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement: ``severity`` is PASS, WARN or FAIL."""

    code: str
    category: str
    severity: str
    message: str
    recommendation: str


@dataclasses.dataclass(frozen=True)
class GainStage:
    """Gain and nominal level. ``nominal_dbfs`` is None without an ADC."""

    target: str
    target_vrms: float
    target_dbu: float
    target_dbv: float
    delivered_mv: float
    ideal_gain_db: float
    actual_gain_db: float
    gain_error_db: float
    recommended_gain_db: float
    limited_by_peaks: bool
    nominal_vrms: float
    nominal_dbu: float
    nominal_dbv: float
    nominal_dbfs: Optional[float]


@dataclasses.dataclass(frozen=True)
class ResistiveLoad:
    """The voltage divider of coil and load. The optimal range is only given for moving coils."""

    load_resistance_ohm: float
    coil_resistance_ohm: float
    load_to_coil_ratio: float
    attenuation_db: float
    loss_db: float
    optimal_min_ohm: Optional[float]
    optimal_max_ohm: Optional[float]


@dataclasses.dataclass(frozen=True)
class CapacitiveLoad:
    """The load capacitance, and the treble response if the inductance is known. Levels are relative to 1 kHz."""

    total_capacitance_pf: float
    resonance_hz: Optional[float] = None
    q: Optional[float] = None
    peak_hz: Optional[float] = None
    peak_db: Optional[float] = None
    audible_peak_db: Optional[float] = None
    response_10khz_db: Optional[float] = None
    response_15khz_db: Optional[float] = None
    response_20khz_db: Optional[float] = None

    def treble_severity(self):
        """(severity of the audible peak, severity of the loss at 15 kHz)."""
        peak, loss = _tidy(self.audible_peak_db), _tidy(self.response_15khz_db)
        return ('FAIL' if peak > PEAK_FAIL_DB else 'WARN' if peak > PEAK_WARN_DB else 'PASS',
                'FAIL' if loss < ROLLOFF_FAIL_DB else 'WARN' if loss < ROLLOFF_WARN_DB else 'PASS')


@dataclasses.dataclass(frozen=True)
class Headroom:
    """Peak levels. The preamp margins are None without its overload level, the dBFS values without an ADC."""

    peak_groove_boost_db: float
    cartridge_peak_mv: float
    preamp_margin_nominal_db: Optional[float]
    preamp_margin_peak_db: Optional[float]
    peak_output_vrms: float
    peak_output_dbu: float
    adc_peak_dbfs: Optional[float]
    preamp_margin_click_db: Optional[float]
    adc_click_dbfs: Optional[float]


@dataclasses.dataclass(frozen=True)
class TonearmResonance:
    """The resonance of arm mass and cartridge compliance, and the whole mass for 12 to 8 Hz."""

    total_effective_mass_g: float
    compliance_cu: float
    compliance_estimated_from_100hz: bool
    resonance_hz: float
    ideal_min_mass_g: float
    ideal_max_mass_g: float


@dataclasses.dataclass(frozen=True)
class RumbleProtection:
    """The recommended high-pass. ``camilladsp_filters`` is a proposal and is never applied."""

    subwoofer_type: str
    recommended: bool
    highpass_hz: float
    highpass_order: int
    attenuation_at_arm_resonance_db: Optional[float]
    limiter_dbfs: float
    camilladsp_filters: Optional[dict]


@dataclasses.dataclass(frozen=True)
class PhonoReport:
    """The judged chain. A part whose values are missing is None and is explained in ``not_judged``."""

    status: str
    chain: PhonoChain
    gain: GainStage
    resistive_load: Optional[ResistiveLoad]
    capacitive_load: Optional[CapacitiveLoad]
    headroom: Headroom
    tonearm: Optional[TonearmResonance]
    rumble: RumbleProtection
    findings: tuple
    not_judged: tuple

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    def recommendations(self):
        """What to do, the failures first and every text once."""
        return tuple(dict.fromkeys(item.recommendation for level in ('FAIL', 'WARN') for item in self.findings
                                   if item.severity == level))

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same report again."""
        parts = {name: None if part is None else _plain(dataclasses.asdict(part)) for name, part in (
            ('gain', self.gain), ('resistive_load', self.resistive_load), ('capacitive_load', self.capacitive_load),
            ('headroom', self.headroom), ('tonearm', self.tonearm), ('rumble', self.rumble))}
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        return {'schema_version': SCHEMA_VERSION, 'kind': 'phono_cartridge', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'status': self.status,
                'inputs': dataclasses.asdict(self.chain), **parts,
                'findings': [dataclasses.asdict(item) for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'not_judged': list(self.not_judged), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


# ---- calculation ---------------------------------------------------------------------------------
def _gain_stage(chain, delivered):
    ideal = ideal_gain_db(delivered, chain.target_vrms)
    nominal_dbv = _db(delivered / 1000) + chain.preamp_gain_db
    vrms = 10 ** (nominal_dbv / 20)
    recommended, full_scale = ideal, chain.full_scale_dbu
    if full_scale is not None:
        # The gain at which the peaks of the groove, and those of the clicks, just reach -1 dBFS.
        peaks = (full_scale + MAX_PEAK_DBFS - _dbu(delivered / 1000)
                 - groove_boost_db(chain.peak_groove_velocity_cm_s, chain.reference_velocity_cm_s))
        recommended = min(ideal, peaks)
        clicks = peaks - (chain.click_above_peak_db or 0.0)
        if clicks >= recommended - GAIN_WARN_DB:    # clicks are only worth a gain that is not noisy
            recommended = min(recommended, clicks)
    return GainStage(
        target=chain.resolved_target, target_vrms=chain.target_vrms, target_dbu=_dbu(chain.target_vrms),
        target_dbv=_db(chain.target_vrms), delivered_mv=delivered, ideal_gain_db=ideal,
        actual_gain_db=chain.preamp_gain_db, gain_error_db=chain.preamp_gain_db - ideal,
        recommended_gain_db=recommended, limited_by_peaks=_tidy(recommended) < _tidy(ideal), nominal_vrms=vrms,
        nominal_dbu=_dbu(vrms), nominal_dbv=nominal_dbv,
        nominal_dbfs=None if full_scale is None else _dbu(vrms) - full_scale)


def _resistive_load(chain):
    coil, load = chain.coil_resistance_ohm, chain.load_ohm
    if coil is None:
        return None
    attenuation = divider_attenuation_db(load, coil)
    low, high = (ratio * coil if chain.is_mc else None for ratio in OPTIMAL_LOAD_RATIO)
    return ResistiveLoad(load, coil, load / coil, attenuation, -attenuation, low, high)


def _capacitive_load(chain, capacitance):
    if capacitance is None or chain.coil_inductance_mh is None:
        return None if capacitance is None else CapacitiveLoad(capacitance)
    parts = (chain.coil_inductance_mh, chain.coil_resistance_ohm, chain.load_ohm, capacitance)
    q, peak_hz, peak_db = rlc_peak(*parts)
    at = [rlc_response_db(frequency, *parts) for frequency in (10000.0, 15000.0, AUDIBLE_HZ)]
    audible = 0.0
    if peak_hz is not None:
        audible = max(0.0, peak_db if peak_hz <= AUDIBLE_HZ else at[2])
    return CapacitiveLoad(capacitance, lc_resonance_hz(chain.coil_inductance_mh, capacitance), q, peak_hz, peak_db,
                          audible, *at)


def _headroom(chain, gain):
    boost = groove_boost_db(chain.peak_groove_velocity_cm_s, chain.reference_velocity_cm_s)
    peak_mv = gain.delivered_mv * 10 ** (boost / 20)
    overload, click = chain.preamp_input_overload_mv, chain.click_above_peak_db
    margin = None if overload is None else _db(overload / peak_mv)
    peak_dbfs = None if gain.nominal_dbfs is None else gain.nominal_dbfs + boost
    return Headroom(
        peak_groove_boost_db=boost, cartridge_peak_mv=peak_mv,
        preamp_margin_nominal_db=None if overload is None else _db(overload / gain.delivered_mv),
        preamp_margin_peak_db=margin, peak_output_vrms=gain.nominal_vrms * 10 ** (boost / 20),
        peak_output_dbu=gain.nominal_dbu + boost, adc_peak_dbfs=peak_dbfs,
        preamp_margin_click_db=None if None in (margin, click) else margin - click,
        adc_click_dbfs=None if None in (peak_dbfs, click) else peak_dbfs + click)


def _tonearm(chain):
    if chain.cartridge_mass_g is None:
        return None
    mass = chain.tonearm_effective_mass_g + chain.cartridge_mass_g + chain.mounting_hardware_g
    estimated = chain.compliance_cu is None
    compliance = compliance_10hz_from_100hz(chain.compliance_100hz_cu) if estimated else chain.compliance_cu
    heavy, light = (_arm_product(frequency) / compliance for frequency in ARM_IDEAL_HZ)
    return TonearmResonance(mass, compliance, estimated, _arm_hz(mass, compliance), light, heavy)


def _rumble(chain, tonearm):
    ported = chain.subwoofer_type == 'ported'
    low = tonearm is not None and _tidy(tonearm.resonance_hz) < ARM_IDEAL_HZ[0]
    corner = PORTED_HIGHPASS_HZ if ported else OTHER_HIGHPASS_HZ
    recommended = (ported or low) and not chain.has_rumble_filter
    return RumbleProtection(
        chain.subwoofer_type, recommended, corner, HIGHPASS_ORDER,
        None if tonearm is None else highpass_response_db(tonearm.resonance_hz, corner), chain.limiter_dbfs,
        rumble_filters(corner, chain.limiter_dbfs) if recommended else None)


# ---- judgement -----------------------------------------------------------------------------------
class _Findings:
    """The judgements of one report, and what could not be judged."""

    def __init__(self):
        self.items, self.not_judged = [], []

    def add(self, category, severity, code, message, recommendation='No change is needed for this check.'):
        self.items.append(Finding(code, category, severity, message, recommendation))

    def status(self):
        return max((item.severity for item in self.items), key=SEVERITIES.index, default='PASS')


def _wanted_gain(gain, resistive):
    """The one gain that every advice names."""
    wanted = f'about {_floor(gain.recommended_gain_db):.1f} dB'
    if resistive is not None and resistive.load_to_coil_ratio < LOAD_RATIO_WARN:
        wanted += ' at the present load, and correct the load first: less loss there needs less gain'
    return wanted


def _judge_gain(found, chain, gain, wanted):
    over, under = _tidy(gain.gain_error_db), _tidy(gain.recommended_gain_db - gain.actual_gain_db)
    level = (f'The nominal level is {gain.nominal_dbu:.1f} dBu, {abs(over):.1f} dB '
             f'{"above" if over > 0 else "below"} the target')
    if over > GAIN_WARN_DB:
        found.add('gain', 'FAIL' if over > OVER_GAIN_FAIL_DB else 'WARN', 'OVER_GAIN',
                  f'{level}: too much gain leaves too little headroom.',
                  f'Lower the gain of the phono preamp to {wanted}.')
    elif under > GAIN_WARN_DB:
        found.add('gain', 'FAIL' if under > UNDER_GAIN_FAIL_DB else 'WARN', 'UNDER_GAIN',
                  f'{level}: too little gain brings up the noise of everything after the preamp.',
                  f'Raise the gain of the phono preamp to {wanted}.')
    else:
        found.add('gain', 'PASS', 'GAIN_OK', level + (', as the peaks need it.' if over < -GAIN_WARN_DB else '.'))
    if chain.cartridge_type == 'mc_low' and gain.actual_gain_db <= MM_GAIN_MAX_DB and under > GAIN_WARN_DB:
        found.add('gain', 'FAIL', 'MC_INTO_MM_INPUT',
                  f'A low-output MC runs into a gain of {gain.actual_gain_db:g} dB, which is made for MM.',
                  f'Use an MC input or a step-up transformer for a whole gain of {wanted}.')
    elif chain.cartridge_type != 'mc_low' and gain.actual_gain_db >= MC_GAIN_MIN_DB and over > GAIN_WARN_DB:
        found.add('gain', 'FAIL', 'MM_INTO_MC_INPUT',
                  f'A high-output cartridge runs into a gain of {gain.actual_gain_db:g} dB, which is made for '
                  'low-output MC.', f'Use the MM input, with a gain of {wanted}.')


def _judge_resistance(found, chain, load):
    ohm = chain.load_ohm
    unmatched = chain.cartridge_type == 'mc_low' and ohm is not None and ohm >= MC_HIGH_LOAD_OHM
    if load is None and not unmatched:
        found.not_judged.append('resistive_load: the coil resistance is not given.')
        return
    if chain.cartridge_type == 'mc_low':
        advice = 'Load the MC with 10 to 25 times its coil resistance'
        advice += '.' if load is None else f', {load.optimal_min_ohm:.4g} to {load.optimal_max_ohm:.4g} ohm.'
    elif chain.cartridge_type == 'mm':
        advice = 'Use the standard MM load of 47000 ohm.'
    else:
        advice = (f'Use at least 10 times the coil resistance, {10 * load.coil_resistance_ohm:.4g} ohm; 47000 ohm is '
                  'usual.')
    if unmatched and (load is None or load.load_to_coil_ratio > OPTIMAL_LOAD_RATIO[1]):
        found.add('resistive_load', 'WARN', 'MC_LOAD_TOO_HIGH',
                  f'A load of {ohm:g} ohm hardly damps a low-output MC: its ultrasonic resonance can ring and pick up '
                  'radio.', advice)
        return
    text = (f'The load of {ohm:g} ohm is {load.load_to_coil_ratio:.4g} times the coil resistance and costs '
            f'{load.loss_db:.2f} dB')
    if load.load_to_coil_ratio < LOAD_RATIO_WARN:
        found.add('resistive_load', 'FAIL' if load.load_to_coil_ratio < LOAD_RATIO_FAIL else 'WARN', 'LOAD_TOO_LOW',
                  f'{text}: too low, it overdamps the cartridge.', advice)
    elif chain.cartridge_type == 'mm' and not MM_LOAD_OHM[0] <= ohm <= MM_LOAD_OHM[1]:
        found.add('resistive_load', 'WARN', 'MM_LOAD_UNUSUAL', f'{text}, but it is far from the 47000 ohm that MM '
                  'cartridges are made for.', advice)
    else:
        found.add('resistive_load', 'PASS', 'LOAD_OK', f'{text}.')


def _treble_advice(chain, total, peaking):
    """One advice for peak and loss, so that they never disagree."""
    load, coil = chain.load_ohm, chain.coil_resistance_ohm
    scarce = not chain.is_mc and chain.recommended_min_pf is not None and total <= chain.recommended_min_pf
    if not chain.is_mc and peaking and load > STANDARD_LOAD_OHM:
        return 'Set the load to 47000 ohm first, which damps the resonance.'
    if chain.is_mc and not peaking and load < OPTIMAL_LOAD_RATIO[0] * coil:
        return f'Raise the load to at least 10 times the coil resistance, {OPTIMAL_LOAD_RATIO[0] * coil:.4g} ohm.'
    if not chain.is_mc and not peaking and load < STANDARD_LOAD_OHM:
        return 'Raise the load towards 47000 ohm, which gives the treble back.'
    if scarce and peaking and load > DAMPED_LOAD_OHM:
        return f'Lower the load to about {DAMPED_LOAD_OHM:g} ohm, which damps the resonance.'
    if scarce:
        return ('Leave the capacitance alone, it is not above the range of the maker. Check the stated inductance and '
                'resistance of the coil, or use another cartridge.')
    return 'Reduce the capacitance: a shorter or low-capacitance cable, or a lower setting of the preamp.'


def _judge_treble(found, chain, load):
    if load is None or load.resonance_hz is None:
        found.not_judged.append('treble_response: the coil inductance and the load capacitance are not all given.')
        return False
    peak, loss = load.treble_severity()
    if chain.is_mc:                         # the resonance of a coil of some uH is ultrasonic
        peak, loss = ('WARN' if level == 'FAIL' else level for level in (peak, loss))
    text = f'Coil and {load.total_capacitance_pf:g} pF resonate at {load.resonance_hz / 1000:.1f} kHz'
    advice = _treble_advice(chain, load.total_capacitance_pf, peak != 'PASS')
    if peak != 'PASS':
        found.add('treble_response', peak, 'TREBLE_PEAK',
                  f'{text} and lift the treble by up to {load.audible_peak_db:.1f} dB, which sounds harsh.', advice)
    if loss != 'PASS':
        found.add('treble_response', loss, 'TREBLE_ROLLOFF',
                  f'{text}, and 15 kHz is {-load.response_15khz_db:.1f} dB down.', advice)
    if peak == loss == 'PASS':
        found.add('treble_response', 'PASS', 'TREBLE_OK',
                  f'{text}; the peak in the audible band is {load.audible_peak_db:.1f} dB and 15 kHz is at '
                  f'{load.response_15khz_db:+.1f} dB.')
        return False
    return True


def _judge_capacitance(found, chain, load, treble_trouble):
    if load is None:
        found.not_judged.append('capacitance: the capacitances of tonearm wire, cable and preamp input are not given.')
        return
    total, low, high = load.total_capacitance_pf, chain.recommended_min_pf, chain.recommended_max_pf
    text = f'The load capacitance is {total:g} pF'
    if high is not None and _tidy(total) > high:
        found.add('capacitance', 'WARN', 'CAPACITANCE_TOO_HIGH', f'{text}, above the {high:g} pF of the maker.',
                  f'Take away at least {_ceil(total - high, 1.0):g} pF: a shorter or low-capacitance cable, or a lower '
                  'setting of the preamp.')
    elif high is None and total > EXTREME_CAPACITANCE_PF:
        found.add('capacitance', 'WARN', 'CAPACITANCE_EXTREME', f'{text}, far more than a normal phono cable has.',
                  'Check the stated values, and use a shorter or low-capacitance cable.')
    elif not chain.is_mc and low is not None and _tidy(total) < low:
        # More capacitance must not be the advice if the treble is off already, or would be then.
        filled = _capacitive_load(chain, low)
        if treble_trouble or (filled.resonance_hz is not None and filled.treble_severity() != ('PASS', 'PASS')):
            advice = ('Do not add capacitance yet: the calculated treble does not allow it. Check the stated '
                      'inductance, load and range of the maker first.')
        else:
            advice = f'Add {_ceil(low - total, 1.0):g} pF with the setting or the loading plugs of the preamp.'
        found.add('capacitance', 'WARN', 'CAPACITANCE_TOO_LOW', f'{text}, below the {low:g} pF of the maker.', advice)
    elif chain.is_mc or low is not None or high is not None:
        found.add('capacitance', 'PASS', 'CAPACITANCE_OK', f'{text}, which suits this cartridge.')
    else:
        found.not_judged.append('capacitance: the range of the maker is not given.')


def _judge_headroom(found, chain, gain, peaks, wanted):
    velocity = f'{chain.peak_groove_velocity_cm_s:g} cm/s'
    margin, dbfs = peaks.preamp_margin_peak_db, peaks.adc_peak_dbfs
    if chain.peak_groove_velocity_cm_s < REALISTIC_PEAK_VELOCITY[0]:
        found.add('headroom', 'WARN', 'PEAK_VELOCITY_LOW',
                  f'A peak of {velocity} is less than loud records have, so the headroom looks better than it is.',
                  'Judge the headroom with 25 to 50 cm/s.')
    if margin is None:
        found.not_judged.append('preamp_overload: the input overload of the preamp is not given.')
    else:
        text = f'A peak of {velocity} gives {peaks.cartridge_peak_mv:.3g} mV'
        advice = 'Use a phono input with a higher overload level. Turning down after the preamp does not help.'
        if _tidy(margin) < OVERLOAD_FAIL_DB:
            found.add('headroom', 'FAIL', 'PREAMP_OVERLOAD',
                      f'{text} and overloads the preamp by {-margin:.1f} dB.', advice)
        elif _tidy(margin) < OVERLOAD_WARN_DB:
            found.add('headroom', 'WARN', 'PREAMP_MARGIN_LOW',
                      f'{text}, only {margin:.1f} dB below the overload.', advice)
        else:
            found.add('headroom', 'PASS', 'PREAMP_MARGIN_OK', f'{text}, {margin:.1f} dB below the overload.')
    if dbfs is None:
        found.not_judged.append('adc_headroom: neither an interface nor the full scale of the ADC is given.')
    else:
        text = f'A peak of {velocity} reaches {dbfs:.1f} dBFS'
        advice = (f'Lower the gain of the phono preamp to {wanted}. A limiter in the DSP comes after the ADC and '
                  'cannot undo this.')
        if _tidy(dbfs) >= CLIP_DBFS:
            found.add('headroom', 'FAIL', 'ADC_CLIPPING', f'{text}: the ADC clips.', advice)
        elif _tidy(dbfs) > MAX_PEAK_DBFS:
            found.add('headroom', 'WARN', 'ADC_MARGIN_LOW', f'{text}, above {MAX_PEAK_DBFS:g} dBFS.', advice)
        else:
            found.add('headroom', 'PASS', 'ADC_MARGIN_OK', f'{text}.')
    _judge_clicks(found, chain, gain, peaks, wanted)


def _judge_clicks(found, chain, gain, peaks, wanted):
    if chain.click_above_peak_db is None:
        return
    if peaks.preamp_margin_click_db is None and peaks.adc_click_dbfs is None:
        found.not_judged.append('clicks: neither the input overload of the preamp nor an ADC is given.')
        return
    text = f'Clicks {chain.click_above_peak_db:g} dB above the groove peaks'
    clipped = False
    if peaks.preamp_margin_click_db is not None and _tidy(peaks.preamp_margin_click_db) < 0:
        clipped = True
        found.add('headroom', 'WARN', 'CLICK_PREAMP_OVERLOAD', f'{text} overload the preamp for a moment.',
                  'Clean the record. A phono input with a higher overload level keeps clicks short.')
    if peaks.adc_click_dbfs is not None and _tidy(peaks.adc_click_dbfs) >= CLIP_DBFS:
        clipped = True
        fits = _tidy(gain.recommended_gain_db + peaks.adc_click_dbfs - gain.actual_gain_db) < CLIP_DBFS
        advice = (f'Lower the gain of the phono preamp to {wanted}. Such clicks fit in then.' if fits else
                  'Clean the record and accept that such clicks clip for a moment: a gain that is low enough for them '
                  'would be too noisy.')
        found.add('headroom', 'WARN', 'CLICK_ADC_CLIPPING', f'{text} reach {peaks.adc_click_dbfs:.1f} dBFS.', advice)
    if not clipped:
        judged = [name for name, value in (('the preamp input', peaks.preamp_margin_click_db),
                                           ('the ADC', peaks.adc_click_dbfs)) if value is not None]
        found.add('headroom', 'PASS', 'CLICKS_OK', f"{text} do not clip {' or '.join(judged)}.")


def _judge_tonearm(found, arm):
    if arm is None:
        found.not_judged.append('tonearm_resonance: masses and compliance are not given.')
        return
    frequency = _tidy(arm.resonance_hz)
    text = f'Arm and cartridge resonate at {arm.resonance_hz:.1f} Hz'
    if frequency < ARM_IDEAL_HZ[0]:
        most = _floor(_arm_product(ARM_IDEAL_HZ[0]) / arm.total_effective_mass_g)
        found.add('tonearm', 'FAIL' if frequency < ARM_FAIL_HZ[0] else 'WARN', 'ARM_RESONANCE_LOW',
                  f'{text}, where warped records excite it.',
                  f'Bring the whole mass down to at most {_floor(arm.ideal_max_mass_g):g} g with a lighter arm or '
                  f'headshell, or use a cartridge of at most {most:g} cu.')
    elif frequency > ARM_IDEAL_HZ[1]:
        least = _ceil(_arm_product(ARM_IDEAL_HZ[1]) / arm.total_effective_mass_g)
        found.add('tonearm', 'FAIL' if frequency > ARM_FAIL_HZ[1] else 'WARN', 'ARM_RESONANCE_HIGH',
                  f'{text}, too close to the bass of the music.',
                  f'Bring the whole mass up to at least {_ceil(arm.ideal_min_mass_g):g} g with a heavier headshell or '
                  f'a spacer, or use a cartridge of at least {least:g} cu.')
    else:
        found.add('tonearm', 'PASS', 'ARM_RESONANCE_OK', f'{text}, within 8 to 12 Hz.')


def _judge_rumble(found, chain, rumble):
    if chain.has_rumble_filter:
        found.add('rumble', 'PASS', 'RUMBLE_FILTER_PRESENT', 'A rumble filter is stated to be in place.')
    elif rumble.recommended:
        reason = ('A ported subwoofer does not control its cone below the tuning, and warps can drive it past its '
                  'excursion limit' if chain.subwoofer_type == 'ported'
                  else 'The low arm resonance sends large warp signals to the woofers')
        found.add('rumble', 'WARN', 'RUMBLE_FILTER_MISSING', f'{reason}. No rumble filter is stated.',
                  f'Add a cut-only high-pass at {rumble.highpass_hz:g} Hz (Butterworth, 4th order) in CamillaDSP '
                  f'before the woofers, with a limiter at {rumble.limiter_dbfs:g} dBFS. Do not make up for it with a '
                  'bass boost.')
    else:
        found.add('rumble', 'PASS', 'RUMBLE_OK', 'Nothing here calls for a rumble filter; one at 18 Hz does no harm.')


def audit_phono_chain(**values):
    """Judge one turntable chain and return a PhonoReport.

    The arguments are the fields of ``PhonoChain``; ``cartridge_type``, ``rated_output_mv`` and ``preamp_gain_db`` are
    required. The status is the worst of all findings. Raises ValueError for invalid values.
    """
    fields = {field.name: field for field in dataclasses.fields(PhonoChain)}
    for name in values:
        if name not in fields:
            raise PhonoCartridgeAdvisorError(f'{name}: is not a known argument', 'unknown_field')
    for name, field in fields.items():
        if field.default is dataclasses.MISSING and values.get(name) is None:
            _missing(name)
    chain = PhonoChain(**values)

    resistive = _resistive_load(chain)
    delivered = chain.rated_output_mv * (1.0 if resistive is None else 10 ** (resistive.attenuation_db / 20))
    gain = _gain_stage(chain, delivered)
    capacitive, peaks = _capacitive_load(chain, chain.capacitance_pf), _headroom(chain, gain)
    arm = _tonearm(chain)
    rumble = _rumble(chain, arm)

    found = _Findings()
    wanted = _wanted_gain(gain, resistive)
    _judge_gain(found, chain, gain, wanted)
    _judge_resistance(found, chain, resistive)
    trouble = _judge_treble(found, chain, capacitive)
    _judge_capacitance(found, chain, capacitive, trouble)
    _judge_headroom(found, chain, gain, peaks, wanted)
    _judge_tonearm(found, arm)
    _judge_rumble(found, chain, rumble)
    return PhonoReport(found.status(), chain, gain, resistive, capacitive, peaks, arm, rumble, tuple(found.items),
                       tuple(found.not_judged))


def list_interfaces():
    """The values of all interface presets by name."""
    return {name: dict(values) for name, values in INTERFACES.items()}


# ---- command line --------------------------------------------------------------------------------
def _interfaces_text():
    return '\n'.join(['Interface presets:', *(
        f"  {name:<14} {values['adc_full_scale_dbu']:+5.1f} dBu  {values['description']}"
        for name, values in INTERFACES.items())])


def _report_text(report):
    gain, peaks, arm = report['gain'], report['headroom'], report['tonearm']
    resistive, capacitive, rumble = report['resistive_load'], report['capacitive_load'], report['rumble']

    def dbfs(value):
        return '' if value is None else f', {value:.1f} dBFS'
    lines = [f"Phono chain: {report['status']}",
             f"  Gain               {gain['actual_gain_db']:.1f} dB, ideal {gain['ideal_gain_db']:.1f} dB, error "
             f"{gain['gain_error_db']:+.1f} dB, recommended {_floor(gain['recommended_gain_db']):.1f} dB",
             f"  Nominal output     {gain['nominal_vrms']:.4g} Vrms, {gain['nominal_dbu']:.1f} dBu, "
             f"{gain['nominal_dbv']:.1f} dBV{dbfs(gain['nominal_dbfs'])}",
             f"  Peak output        {peaks['peak_output_vrms']:.4g} Vrms, {peaks['peak_output_dbu']:.1f} dBu"
             f"{dbfs(peaks['adc_peak_dbfs'])}"]
    if peaks['preamp_margin_peak_db'] is not None:
        lines.append(f"  Preamp margin      {peaks['preamp_margin_nominal_db']:.1f} dB nominal, "
                     f"{peaks['preamp_margin_peak_db']:.1f} dB at the peaks")
    if resistive is not None:
        lines.append(f"  Resistive load     {resistive['load_to_coil_ratio']:.4g} times the coil, loss "
                     f"{resistive['loss_db']:.2f} dB")
    if capacitive is not None:
        lines.append(f"  Capacitance        {capacitive['total_capacitance_pf']:g} pF")
        if capacitive['resonance_hz'] is not None:
            lines += [f"  LC resonance       {capacitive['resonance_hz']:.0f} Hz, Q {capacitive['q']:.2f}, audible "
                      f"peak {capacitive['audible_peak_db']:.1f} dB",
                      '  Treble             ' + ', '.join(
                          f"{capacitive[f'response_{k}khz_db']:+.1f} dB at {k} kHz" for k in (10, 15, 20))]
    if arm is not None:
        estimated = ' (estimated)' if arm['compliance_estimated_from_100hz'] else ''
        lines.append(f"  Arm resonance      {arm['resonance_hz']:.2f} Hz with {arm['total_effective_mass_g']:g} g and "
                     f"{arm['compliance_cu']:g} cu{estimated}")
    if rumble['recommended']:
        lines.append(f"  Rumble filter      high-pass {rumble['highpass_hz']:g} Hz, order {rumble['highpass_order']}, "
                     f"limiter {rumble['limiter_dbfs']:g} dBFS")
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, name in (('Not judged:', 'not_judged'), ('Recommendations:', 'recommendations'),
                        ('Assumptions:', 'assumptions')):
        if report[name]:
            lines += [title, *(f'  - {text}' for text in report[name])]
    return '\n'.join([*lines, report['safety_note']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


_HELP = {
    'cartridge_type': ', '.join(CARTRIDGE_TYPES), 'rated_output_mv': 'rated output at 1 kHz',
    'preamp_gain_db': 'gain of the phono preamp at 1 kHz', 'reference_velocity_cm_s': 'velocity of the rated output',
    'target': f"{', '.join(TARGETS)} (default: adc with an ADC, else consumer_minus10dbv)",
    'interface': f"ADC preset: {', '.join(INTERFACES)}",
    'adc_full_scale_dbu': 'replaces the preset: level of a sine at 0 dBFS',
    'nominal_headroom_dbfs': f'nominal level in the ADC (default {DEFAULT_NOMINAL_DBFS:g})',
    'coil_inductance_mh': 'inductance of the coil', 'coil_resistance_ohm': 'resistance of the coil',
    'load_resistance_ohm': 'load of the preamp input (default 47000, none for mc_low)',
    'tonearm_wire_pf': 'capacitance of the tonearm wire', 'cable_pf': 'capacitance of the cable',
    'preamp_input_pf': 'capacitance of the preamp input', 'recommended_min_pf': 'least capacitance of the maker',
    'recommended_max_pf': 'most capacitance of the maker', 'preamp_input_overload_mv': 'input overload at 1 kHz, rms',
    'peak_groove_velocity_cm_s': 'loudest groove, 25 to 50 is realistic',
    'click_above_peak_db': 'clicks above the loudest groove', 'tonearm_effective_mass_g': 'effective mass of the arm',
    'cartridge_mass_g': 'mass of the cartridge', 'mounting_hardware_g': 'mass of screws and nuts',
    'compliance_cu': 'dynamic compliance at 10 Hz', 'compliance_100hz_cu': 'compliance at 100 Hz instead',
    'subwoofer_type': ', '.join(SUBWOOFER_TYPES), 'has_rumble_filter': 'a rumble filter is already in place',
    'limiter_dbfs': 'limiter ceiling of the proposal, -12.0 to -0.1'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.phono_cartridge_advisor', allow_abbrev=False,
        description='Judge gain, loading, headroom and arm resonance of a turntable on a line-level ADC. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    for field in dataclasses.fields(PhonoChain):
        name, text = field.name, _HELP[field.name]
        flag = '--' + name.replace('_', '-')
        if name == 'has_rumble_filter':
            parser.add_argument(flag, action='store_true', help=text)
            continue
        default = None if field.default is dataclasses.MISSING else field.default
        if name in LIMITS:
            text += f' in {LIMITS[name][2]}' + ('' if default is None else f' (default {default:g})')
        parser.add_argument(flag, dest=name, type=float if name in LIMITS else str, default=default,
                            metavar='N' if name in LIMITS else 'NAME', help=text)
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--list-interfaces', action='store_true', help='print the interface presets and exit')
    return parser


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing = options.pop('json'), options.pop('list_interfaces')
    if listing:
        print(json.dumps(list_interfaces(), indent=2, allow_nan=False) if as_json else _interfaces_text())
        return 0
    try:
        report = audit_phono_chain(**options).to_dict()
    except PhonoCartridgeAdvisorError as error:
        if as_json:
            print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
