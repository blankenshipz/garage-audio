"""Speaker impedance, EPDR, amplifier damping and long speaker-cable engine (stdlib only).

``analyze`` judges a speaker, an amplifier and a cable run, ``recommend`` finds the thinnest gauge that is good enough,
and ``dsp_config`` gives a cut-only CamillaDSP configuration that ``dsp_linter`` has checked. Each takes a ``preset`` and
keyword values that replace its values. The formulas are there on their own as well.

Impedance model, a smooth curve through the values of a data sheet, not a measurement:

* Up to z_min_freq: |Z| = z_min + (z_peak - z_min) * R(f)^2, where R is the resonance r = 1 / (1 + (Q (f/fs - fs/f))^2),
  Q = 1.5, moved and scaled to be 1 at fs and 0 at z_min_freq, and never below 0.
* Above it: |Z| = sqrt(z_min^2 + (k (sqrt(f) - sqrt(z_min_freq)))^2), the semi-inductance of a voice coil. k is set so
  that |Z| at 20 kHz is 1.5 times nominal, but not below z_min or above z_peak.
* Phase follows the slope of the magnitude, as in a minimum-phase network: positive (inductive) where |Z| rises,
  negative (capacitive) where it falls, 0 at the peak and at the minimum. It is scaled so that the steepest point of the
  curve has exactly max_phase_deg.
* N identical speakers in parallel divide Z by N. They share one cable run.

Amplifier load:

* EPDR = |Z| |cos(phi)| / (1 + |sin(phi)|), equal to |Z| at 0 degrees. This is a closed-form estimate of the resistor that
  would heat the output devices as much. It is not a current. Against the peak dissipation of an ideal class B stage at
  full swing, worked out numerically, it reads higher at moderate angles (0.41 |Z| instead of 0.35 |Z| at 45 degrees)
  and lower above about 60 degrees.
* The peak current is V_peak / Z_eff_min with V_peak = sqrt(2) V_rms, at the speaker terminals, without the help of the
  cable. V_peak / EPDR_min is reported as well, as the current into the equivalent resistor.

Cable:

* DC resistance per length from the annealed copper table at 20 C; CCA has 63 % of the conductivity of copper.
* Loop inductance of two parallel round wires: (mu0 / pi) (acosh(D / d) + 1/4) per metre of run, with the centres
  D = d + 1.6 mm apart, as in zip cord with 0.8 mm of insulation.
* R_amp = 8 / rated damping factor. DF_eff = (Z_nominal / N) / (R_amp + R_cable), with the DC loop resistance.
* Insertion loss = 20 log10((Z + R_cable) / Z), of the cable alone. The one at Z_eff_min is judged, as the worst case.
* Ripple = largest minus smallest 20 log10 |Z_load / (Z_source + Z_load)| from 20 Hz to 20 kHz, complex, with
  Z_source = R_amp + R_cable + j 2 pi f L_cable.

Every invalid value and every refusal raises ``SpeakerImpedanceError``, a ``ValueError``. Nothing here opens a file, a
device or a network connection, plays or applies anything.
"""
from __future__ import annotations

import argparse
import bisect
import cmath
import dataclasses
import json
import math
import os
import sys

from garage_audio import dsp_linter

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.speaker_impedance_amp_damping_engine'

FT_PER_M = 1 / 0.3048
AWGS = (10, 12, 14, 16, 18, 20, 22)
COPPER_OHM_PER_1000FT = {10: 0.9989, 12: 1.588, 14: 2.525, 16: 4.016, 18: 6.385, 20: 10.15, 22: 16.14}
CCA_CONDUCTIVITY = 0.63
MATERIALS = ('copper', 'cca')
INSULATION_M = 0.0008
MU0_OVER_PI = 4e-7

BAND_HZ = (20.0, 20000.0)
STEPS_PER_OCTAVE = 48
RESONANCE_Q = 1.5
AMP_REFERENCE_OHM = 8.0

# Judgements.
MAX_LOSS_DB, MAX_RIPPLE_DB, MIN_DF = 0.5, 0.25, 20.0
SHORT_LOAD_OHM = 2.0            # a load below this is refused with every amplifier
TOLERANCE = 1e-9                # so that float noise does not decide right on a limit

# Hard bounds of the DSP. A value outside is refused, never clamped.
LIMITER_DBFS = (-12.0, -0.1)
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.7
MAX_COMPENSATION_DB = 6.0
PEAKING, SHELVES = 'Peaking', ('Lowshelf', 'Highshelf')

LIMITS = {
    'nominal_ohm': (1.0, 100.0, 'ohm'), 'z_min_ohm': (0.1, 100.0, 'ohm'), 'z_min_freq_hz': (40.0, 20000.0, 'Hz'),
    'z_peak_ohm': (0.1, 1000.0, 'ohm'), 'fs_or_fb_hz': (20.0, 500.0, 'Hz'), 'max_phase_deg': (0.0, 85.0, 'degrees'),
    'length_m': (0.0, 1524.0, 'm'), 'length_ft': (0.0, 5000.0, 'ft'), 'damping_factor_rated': (0.1, 100000.0, ''),
    'amp_power_w': (0.1, 20000.0, 'W'), 'amp_rated_voltage_v': (0.1, 1000.0, 'V RMS'),
    'amp_min_rated_ohm': (0.5, 100.0, 'ohm'), 'amp_max_peak_current_a': (0.1, 1000.0, 'A'),
    'limiter_dbfs': (*LIMITER_DBFS, 'dBFS'), 'port_tuning_hz': (15.0, 100.0, 'Hz'), 'subsonic_hz': (18.0, 200.0, 'Hz')}
OPTIONAL = ('amp_max_peak_current_a', 'port_tuning_hz', 'subsonic_hz')
EITHER = (('length_m', 'length_ft'), ('amp_power_w', 'amp_rated_voltage_v'))
DEFAULTS = {
    'nominal_ohm': 8.0, 'fs_or_fb_hz': 60.0, 'z_min_freq_hz': 250.0, 'max_phase_deg': 40.0, 'speakers_in_parallel': 1,
    'awg': 14, 'material': 'copper', 'length_m': 7.62, 'damping_factor_rated': 100.0, 'amp_power_w': 50.0,
    'amp_min_rated_ohm': 4.0, 'limiter_dbfs': -1.0, 'eq': (), 'shelves': ()}
ASSUMED_Z_MIN, ASSUMED_Z_PEAK = 0.8, 4.0        # of the nominal impedance

PRESETS = {
    'two_car_14awg_8ohm_bookshelf': {
        'description': '8 ohm bookshelf speaker in a two-car garage, 25 ft of 14 AWG copper',
        'nominal_ohm': 8.0, 'z_min_ohm': 6.4, 'z_min_freq_hz': 220.0, 'z_peak_ohm': 28.0, 'fs_or_fb_hz': 62.0,
        'max_phase_deg': 35.0, 'awg': 14, 'length_ft': 25.0, 'damping_factor_rated': 200.0, 'amp_power_w': 60.0,
        'amp_max_peak_current_a': 12.0},
    'long_rafter_18awg_cca_warning': {
        'description': '8 ohm speaker over the rafters, 80 ft of cheap 18 AWG CCA',
        'nominal_ohm': 8.0, 'z_min_ohm': 6.2, 'z_min_freq_hz': 200.0, 'z_peak_ohm': 32.0, 'fs_or_fb_hz': 55.0,
        'max_phase_deg': 35.0, 'awg': 18, 'material': 'cca', 'length_ft': 80.0, 'damping_factor_rated': 200.0,
        'amp_power_w': 100.0},
    'reactive_4ohm_tower_epdr': {
        'description': '4 ohm ported tower with a steep phase, EPDR below the 2 ohm amplifier rating',
        'nominal_ohm': 4.0, 'z_min_ohm': 3.2, 'z_min_freq_hz': 110.0, 'z_peak_ohm': 14.0, 'fs_or_fb_hz': 45.0,
        'max_phase_deg': 60.0, 'awg': 12, 'length_ft': 15.0, 'damping_factor_rated': 400.0, 'amp_power_w': 100.0,
        'amp_min_rated_ohm': 2.0, 'amp_max_peak_current_a': 20.0, 'port_tuning_hz': 32.0},
    'patio_parallel_pair_safe_2ohm_amp': {
        'description': 'two 8 ohm patio speakers in parallel on an amplifier rated for 2 ohm',
        'nominal_ohm': 8.0, 'z_min_ohm': 6.4, 'z_min_freq_hz': 300.0, 'z_peak_ohm': 24.0, 'fs_or_fb_hz': 80.0,
        'max_phase_deg': 25.0, 'speakers_in_parallel': 2, 'awg': 12, 'length_ft': 20.0, 'damping_factor_rated': 300.0,
        'amp_power_w': 50.0, 'amp_min_rated_ohm': 2.0, 'amp_max_peak_current_a': 20.0},
    'parallel_pair_on_8ohm_amp': {
        'description': 'unsafe: two 8 ohm speakers in parallel on an amplifier rated for 8 ohm only',
        'nominal_ohm': 8.0, 'z_min_ohm': 6.4, 'z_peak_ohm': 28.0, 'speakers_in_parallel': 2, 'length_ft': 25.0,
        'amp_min_rated_ohm': 8.0},
    'unsafe_limiter': {
        'description': 'unsafe: a limiter ceiling of 0 dBFS',
        'nominal_ohm': 8.0, 'z_min_ohm': 6.4, 'z_peak_ohm': 28.0, 'length_ft': 25.0, 'limiter_dbfs': 0.0},
}


class SpeakerImpedanceError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low=-math.inf, high=math.inf, unit='', code='invalid_argument'):
    """A finite float from low to high; a bool, NaN, an infinity or a text is refused."""
    try:
        good = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:
        good = False
    if not good:
        bounds = '' if low == -math.inf and high == math.inf else f' from {low:g} to {high:g} {unit}'.rstrip()
        raise SpeakerImpedanceError(f'{name}: must be a finite number{bounds}', code)
    return float(value) + 0.0


def _positive(value, name):
    value = _number(value, name, 0.0)
    if not value:
        raise SpeakerImpedanceError(f'{name}: must be above 0')
    return value


def _awg(value):
    if type(value) is not int or value not in AWGS:
        raise SpeakerImpedanceError(f"awg: must be one of {', '.join(map(str, AWGS))}")
    return value


def _material(value):
    if type(value) is not str or value not in MATERIALS:
        raise SpeakerImpedanceError(f"material: must be one of {', '.join(MATERIALS)}")
    return value


def _count(value):
    if type(value) is not int or not 1 <= value <= 16:
        raise SpeakerImpedanceError('speakers_in_parallel: must be a whole number from 1 to 16')
    return value


def _filters_in(value, name, shelf):
    """((type, freq, gain, q), ...) of the filters asked for. A boost or a steep shelf is refused."""
    if type(value) not in (list, tuple) or len(value) > 16:
        raise SpeakerImpedanceError(f'{name}: must be a list of at most 16 filters')
    result = []
    for index, item in enumerate(value):
        where, size = f'{name}[{index}]', 4 if shelf else 3
        if type(item) not in (list, tuple) or len(item) != size:
            raise SpeakerImpedanceError(f'{where}: must have {size} values')
        kind, (freq, gain, q) = (item[0], item[1:]) if shelf else (PEAKING, item)
        if shelf and kind not in SHELVES:
            raise SpeakerImpedanceError(f"{where}: the type must be one of {', '.join(SHELVES)}")
        freq = _number(freq, f'{where}.freq', *BAND_HZ, 'Hz')
        gain = _number(gain, f'{where}.gain', -40.0, MAX_EQ_GAIN_DB, 'dB (cut only)', 'unsafe_dsp')
        q = _number(q, f'{where}.q', 0.1, MAX_SHELF_Q if shelf else 20.0, code='unsafe_dsp')
        result.append((kind, freq, gain, q))
    return tuple(result)


# ---- cable and amplifier -------------------------------------------------------------------------
def wire_ohm_per_m(awg, material='copper'):
    """DC resistance of ONE conductor at 20 C."""
    copper = COPPER_OHM_PER_1000FT[_awg(awg)] / 304.8
    return copper if _material(material) == 'copper' else copper / CCA_CONDUCTIVITY


def cable_resistance(awg, length_m, material='copper'):
    """Round-trip DC resistance of a run of this one-way length."""
    return 2 * _number(length_m, 'length_m', *LIMITS['length_m']) * wire_ohm_per_m(awg, material)


def cable_inductance(awg, length_m):
    """Loop inductance in henry of a run of this one-way length."""
    diameter = 0.000127 * 92 ** ((36 - _awg(awg)) / 39)
    per_m = MU0_OVER_PI * (math.acosh((diameter + 2 * INSULATION_M) / diameter) + 0.25)
    return per_m * _number(length_m, 'length_m', *LIMITS['length_m'])


def amp_output_ohm(damping_factor):
    return AMP_REFERENCE_OHM / _number(damping_factor, 'damping_factor_rated', *LIMITS['damping_factor_rated'])


def effective_damping_factor(nominal_ohm, amp_ohm, cable_ohm):
    """Z_nominal / (R_amp + R_cable)."""
    source = _number(amp_ohm, 'amp_ohm', 0.0) + _number(cable_ohm, 'cable_ohm', 0.0)
    return _positive(nominal_ohm, 'nominal_ohm') / _positive(source, 'amp_ohm + cable_ohm')


def insertion_loss(load_ohm, cable_ohm):
    """(dB, percent of the power into the speaker) lost by the cable, both positive."""
    ratio = 1 + _number(cable_ohm, 'cable_ohm', 0.0) / _positive(load_ohm, 'load_ohm')
    return 20 * math.log10(ratio), 100 * (1 - ratio ** -2)


def divider_db(load, source):
    """Level at the speaker in dB, 20 log10 |Z_load / (Z_source + Z_load)|, for complex impedances."""
    try:
        level = abs(load / (source + load))
        return 20 * math.log10(level)
    except (ArithmeticError, TypeError, ValueError):
        raise SpeakerImpedanceError('divider: needs finite impedances that are not 0') from None


# ---- speaker -------------------------------------------------------------------------------------
def epdr(magnitude_ohm, phase_deg):
    """|Z| |cos(phi)| / (1 + |sin(phi)|)."""
    phase = math.radians(_number(phase_deg, 'phase_deg', -90.0, 90.0, 'degrees'))
    return _positive(magnitude_ohm, 'magnitude_ohm') * abs(math.cos(phase)) / (1 + abs(math.sin(phase)))


def _grid(*extra):
    count = math.ceil(math.log2(BAND_HZ[1] / BAND_HZ[0]) * STEPS_PER_OCTAVE)
    points = {BAND_HZ[0] * (BAND_HZ[1] / BAND_HZ[0]) ** (index / count) for index in range(count)}
    return sorted(points | {BAND_HZ[1]} | {freq for freq in extra if BAND_HZ[0] <= freq <= BAND_HZ[1]})


class ImpedanceCurve:
    """Z(f) of one speaker; see the module text for the model."""

    def __init__(self, nominal_ohm, z_min_ohm, z_min_freq_hz, z_peak_ohm, fs_or_fb_hz, max_phase_deg):
        given = dict(nominal_ohm=nominal_ohm, z_min_ohm=z_min_ohm, z_min_freq_hz=z_min_freq_hz, z_peak_ohm=z_peak_ohm,
                     fs_or_fb_hz=fs_or_fb_hz, max_phase_deg=max_phase_deg)
        given = {name: _number(value, name, *LIMITS[name]) for name, value in given.items()}
        self.z_min, self.f_min = given['z_min_ohm'], given['z_min_freq_hz']
        self.z_peak, self.fs = given['z_peak_ohm'], given['fs_or_fb_hz']
        self.max_phase = given['max_phase_deg']
        if self.z_peak < 1.01 * self.z_min - TOLERANCE:
            raise SpeakerImpedanceError('z_peak_ohm: must be at least 1 % above z_min_ohm')
        if self.f_min < 1.2 * self.fs:
            raise SpeakerImpedanceError('z_min_freq_hz: must be at least 1.2 times fs_or_fb_hz')
        self._floor = self._resonance(self.f_min)
        top = max(self.z_min, min(1.5 * given['nominal_ohm'], self.z_peak))
        span = math.sqrt(BAND_HZ[1]) - math.sqrt(self.f_min)
        self._k = math.sqrt(top ** 2 - self.z_min ** 2) / span if span > 0 else 0.0
        self.frequencies = _grid(self.fs, self.f_min)
        self._steepest = max(abs(self._slope(freq)) for freq in self.frequencies)

    def _resonance(self, freq):
        return 1 / (1 + (RESONANCE_Q * (freq / self.fs - self.fs / freq)) ** 2)

    def magnitude(self, freq):
        if freq <= self.f_min:
            share = max(0.0, (self._resonance(freq) - self._floor) / (1 - self._floor))
            return self.z_min + (self.z_peak - self.z_min) * share ** 2
        return math.hypot(self.z_min, self._k * (math.sqrt(freq) - math.sqrt(self.f_min)))

    def _slope(self, freq):
        """d ln|Z| / d ln f; exactly 0 at the peak and at the minimum."""
        if freq in (self.fs, self.f_min):
            return 0.0
        step = 1e-4
        return math.log(self.magnitude(freq * math.exp(step)) / self.magnitude(freq * math.exp(-step))) / (2 * step)

    def phase_deg(self, freq):
        phase = self.max_phase * self._slope(freq) / self._steepest
        return max(-self.max_phase, min(self.max_phase, phase))

    def impedance(self, freq):
        return cmath.rect(self.magnitude(freq), math.radians(self.phase_deg(freq)))


# ---- setup ---------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Setup:
    nominal_ohm: float
    z_min_ohm: float
    z_min_freq_hz: float
    z_peak_ohm: float
    fs_or_fb_hz: float
    max_phase_deg: float
    speakers_in_parallel: int
    awg: int
    material: str
    length_m: float
    damping_factor_rated: float
    amp_rated_voltage_v: float
    amp_min_rated_ohm: float
    amp_max_peak_current_a: float | None
    limiter_dbfs: float
    port_tuning_hz: float | None
    subsonic_hz: float | None
    eq: tuple
    shelves: tuple


FIELDS = ('speakers_in_parallel', 'awg', 'material', 'eq', 'shelves', *LIMITS)


def subsonic_floor_hz(port_tuning_hz):
    """The lowest subsonic high-pass allowed for a ported speaker: max(18, 0.7 Fb)."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * _number(port_tuning_hz, 'port_tuning_hz', *LIMITS['port_tuning_hz']))


def check_load(z_eff_min_ohm, amp_min_rated_ohm):
    """Refuse a load that is close to a short, or below the rating of the amplifier."""
    if z_eff_min_ohm < SHORT_LOAD_OHM - TOLERANCE:
        raise SpeakerImpedanceError(f'Refused: the load falls to {z_eff_min_ohm:.2f} ohm, below the hard floor of '
                                    f'{SHORT_LOAD_OHM:g} ohm', 'unsafe_load')
    if z_eff_min_ohm < amp_min_rated_ohm - TOLERANCE:
        raise SpeakerImpedanceError(f'Refused: the load falls to {z_eff_min_ohm:.2f} ohm, below the '
                                    f'{amp_min_rated_ohm:g} ohm that the amplifier is rated for', 'unsafe_load')


def make_setup(preset=None, **values):
    """A checked Setup and its ImpedanceCurve. None means not given. Unsafe loads and DSP bounds are refused here, so
    no command accepts them."""
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise SpeakerImpedanceError(f'{unknown[0]}: unknown field')
    given = {name: value for name, value in values.items() if value is not None}
    merged = dict(DEFAULTS)
    layers = [given]
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise SpeakerImpedanceError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
        layers.insert(0, {name: value for name, value in PRESETS[preset].items() if name != 'description'})
    for layer in layers:
        for pair in EITHER:
            if set(pair) <= set(layer):
                raise SpeakerImpedanceError(f'{pair[0]}: give this or {pair[1]}, not both', 'conflict')
            if set(pair) & set(layer):
                for name in pair:
                    merged.pop(name, None)
        merged.update(layer)

    fixed = {name: _number(value, name, *LIMITS[name], 'unsafe_dsp' if name in ('limiter_dbfs', 'subsonic_hz')
                           else 'invalid_argument') for name, value in merged.items() if name in LIMITS}
    nominal = fixed['nominal_ohm']
    fixed.setdefault('z_min_ohm', ASSUMED_Z_MIN * nominal)
    fixed.setdefault('z_peak_ohm', max(ASSUMED_Z_PEAK * nominal, 1.01 * fixed['z_min_ohm']))
    if 'length_ft' in fixed:
        fixed['length_m'] = min(fixed.pop('length_ft') / FT_PER_M, LIMITS['length_m'][1])
    if 'amp_power_w' in fixed:
        fixed['amp_rated_voltage_v'] = math.sqrt(fixed.pop('amp_power_w') * nominal)
    for name in OPTIONAL:
        fixed.setdefault(name, None)
    if fixed['port_tuning_hz'] is not None:
        floor = subsonic_floor_hz(fixed['port_tuning_hz'])
        if fixed['subsonic_hz'] is None:    # rounded up to 0.1 Hz, so that rounding cannot take it below the floor
            fixed['subsonic_hz'] = math.ceil(floor * 10 - 1e-9) / 10
        elif fixed['subsonic_hz'] < floor:
            raise SpeakerImpedanceError(f'subsonic_hz: must be at least max(18, 0.7 Fb) = {floor:g} Hz', 'unsafe_dsp')
    elif fixed['subsonic_hz'] is not None:
        raise SpeakerImpedanceError('subsonic_hz: needs port_tuning_hz', 'missing_field')
    setup = Setup(speakers_in_parallel=_count(merged['speakers_in_parallel']), awg=_awg(merged['awg']),
                  material=_material(merged['material']), eq=_filters_in(merged['eq'], 'eq', False),
                  shelves=_filters_in(merged['shelves'], 'shelves', True), **fixed)
    curve = ImpedanceCurve(*(getattr(setup, name) for name in
                             ('nominal_ohm', 'z_min_ohm', 'z_min_freq_hz', 'z_peak_ohm', 'fs_or_fb_hz', 'max_phase_deg')))
    check_load(setup.z_min_ohm / setup.speakers_in_parallel, setup.amp_min_rated_ohm)
    return setup, curve


# ---- analysis ------------------------------------------------------------------------------------
def _loads(setup, curve):
    """[(freq, complex load of all speakers)]"""
    return [(freq, curve.impedance(freq) / setup.speakers_in_parallel) for freq in curve.frequencies]


def _source(amp_ohm, cable_ohm, inductance_h, freq):
    return complex(amp_ohm + cable_ohm, 2 * math.pi * freq * inductance_h)


def response_ripple(loads, amp_ohm, cable_ohm=0.0, inductance_h=0.0):
    """Peak-to-peak level difference at the speaker over [(freq, complex load)], and where it is lowest and highest."""
    levels = [(divider_db(load, _source(amp_ohm, cable_ohm, inductance_h, freq)), freq) for freq, load in loads]
    low, high = min(levels), max(levels)
    return {'ripple_db': high[0] - low[0], 'lowest_db': low[0], 'lowest_hz': low[1],
            'highest_db': high[0], 'highest_hz': high[1]}


def _cable(setup, loads, awg, material):
    """What one gauge and material does in this setup."""
    amp, resistance = amp_output_ohm(setup.damping_factor_rated), cable_resistance(awg, setup.length_m, material)
    inductance = cable_inductance(awg, setup.length_m)
    nominal, z_min = (value / setup.speakers_in_parallel for value in (setup.nominal_ohm, setup.z_min_ohm))
    loss, power = insertion_loss(z_min, resistance)
    loss_nominal, power_nominal = insertion_loss(nominal, resistance)
    ripple = response_ripple(loads, amp, resistance, inductance)
    return {'awg': awg, 'material': material, 'resistance_ohm': resistance, 'inductance_uh': inductance * 1e6,
            'effective_damping_factor': effective_damping_factor(nominal, amp, resistance),
            'loss_nominal_db': loss_nominal, 'power_loss_nominal_percent': power_nominal,
            'loss_z_min_db': loss, 'power_loss_z_min_percent': power, **ripple,
            'meets_targets': loss <= MAX_LOSS_DB + TOLERANCE and ripple['ripple_db'] <= MAX_RIPPLE_DB + TOLERANCE}


def _thinnest(rows):
    return max((row['awg'] for row in rows if row['meets_targets']), default=None)


def _tidy(value):
    """Plain JSON types with rounded floats."""
    if type(value) is dict:
        return {key: _tidy(item) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item) for item in value]
    return round(value, 5) + 0.0 if type(value) is float else value


def _amplifier(setup, curve):
    """The load that the amplifier sees."""
    count, points = setup.speakers_in_parallel, curve.frequencies
    lowest, where = min((epdr(curve.magnitude(freq) / count, curve.phase_deg(freq)), freq) for freq in points)
    peak_v, z_min = math.sqrt(2) * setup.amp_rated_voltage_v, setup.z_min_ohm / count
    return {'output_ohm': amp_output_ohm(setup.damping_factor_rated), 'rated_voltage_v': setup.amp_rated_voltage_v,
            'peak_voltage_v': peak_v, 'min_rated_ohm': setup.amp_min_rated_ohm,
            'max_peak_current_a': setup.amp_max_peak_current_a, 'z_eff_nominal_ohm': setup.nominal_ohm / count,
            'z_eff_min_ohm': z_min, 'z_eff_min_hz': setup.z_min_freq_hz, 'epdr_min_ohm': lowest, 'epdr_min_hz': where,
            'epdr_min_phase_deg': curve.phase_deg(where), 'epdr_min_magnitude_ohm': curve.magnitude(where) / count,
            'peak_current_a': peak_v / z_min, 'epdr_equivalent_current_a': peak_v / lowest}


def _findings(setup, amplifier, cable):
    found = []

    def warn(code, text):
        found.append({'code': code, 'message': text})

    if amplifier['epdr_min_ohm'] < setup.amp_min_rated_ohm - TOLERANCE:
        warn('epdr_below_rating', f"EPDR falls to {amplifier['epdr_min_ohm']:.2f} ohm at {amplifier['epdr_min_hz']:.0f} "
             f'Hz, below the {setup.amp_min_rated_ohm:g} ohm rating: the amplifier may overheat or trip when played loud.')
    limit = setup.amp_max_peak_current_a
    if limit is not None and amplifier['peak_current_a'] > limit + TOLERANCE:
        warn('peak_current', f"Peak current {amplifier['peak_current_a']:.1f} A at rated voltage is above the "
             f"{limit:g} A limit: stay below {limit * amplifier['z_eff_min_ohm'] / math.sqrt(2):.1f} V RMS.")
    elif limit is not None and amplifier['epdr_equivalent_current_a'] > limit + TOLERANCE:
        warn('epdr_current', f"The EPDR-equivalent current {amplifier['epdr_equivalent_current_a']:.1f} A is above the "
             f'{limit:g} A limit, although the real peak current is not: little thermal reserve.')
    if cable['loss_z_min_db'] > MAX_LOSS_DB + TOLERANCE:
        warn('insertion_loss', f"The cable loses {cable['loss_z_min_db']:.2f} dB at the impedance minimum, above "
             f'{MAX_LOSS_DB:g} dB.')
    if cable['ripple_db'] > MAX_RIPPLE_DB + TOLERANCE:
        warn('response_ripple', f"The frequency response bends by {cable['ripple_db']:.2f} dB, above {MAX_RIPPLE_DB:g} dB.")
    if cable['effective_damping_factor'] < MIN_DF - TOLERANCE:
        warn('damping_factor', f"The effective damping factor is {cable['effective_damping_factor']:.1f}, below "
             f'{MIN_DF:g}: looser bass.')
    if setup.material == 'cca':
        warn('cca', 'CCA has 1.59 times the resistance of copper of the same gauge, and breaks more easily.')
    return found


def _recommendation(setup, loads, material):
    rows = [_cable(setup, loads, awg, material) for awg in AWGS]
    return _thinnest(rows), rows


def _advice(setup, loads, awg):
    if awg is not None:
        return f'Use {awg} AWG {setup.material} or thicker.'
    text = f'No {setup.material} gauge from 10 to 22 AWG meets the targets'
    if response_ripple(loads, amp_output_ohm(setup.damping_factor_rated))['ripple_db'] > MAX_RIPPLE_DB + TOLERANCE:
        return text + ': the output impedance of the amplifier alone breaks them.'
    copper = _recommendation(setup, loads, 'copper')[0] if setup.material == 'cca' else None
    if copper is not None:
        return text + f': use {copper} AWG copper or thicker.'
    return text + ': shorten the run or move the amplifier.'


def analyze(preset=None, **values):
    """The report of a setup, as plain JSON types, or SpeakerImpedanceError for an unsafe or invalid one."""
    setup, curve = make_setup(preset, **values)
    loads = _loads(setup, curve)
    amplifier, cable = _amplifier(setup, curve), _cable(setup, loads, setup.awg, setup.material)
    findings = _findings(setup, amplifier, cable)
    awg, _ = _recommendation(setup, loads, setup.material)
    count, rows = setup.speakers_in_parallel, []
    for freq in curve.frequencies[::STEPS_PER_OCTAVE // 3]:
        load = curve.impedance(freq) / count
        source = _source(amplifier['output_ohm'], cable['resistance_ohm'], cable['inductance_uh'] / 1e6, freq)
        rows.append({'freq_hz': freq, 'magnitude_ohm': abs(load), 'phase_deg': curve.phase_deg(freq),
                     'epdr_ohm': epdr(abs(load), curve.phase_deg(freq)), 'level_db': divider_db(load, source)})
    return _tidy({'schema_version': SCHEMA_VERSION, 'kind': 'speaker_impedance', 'preset': preset,
                  'verdict': 'warn' if findings else 'pass', 'findings': findings, 'setup': dataclasses.asdict(setup),
                  'amplifier': amplifier, 'cable': cable,
                  'recommendation': {'min_awg': awg, 'advice': _advice(setup, loads, awg)}, 'curve': rows})


def recommend(preset=None, **values):
    """Every gauge of both materials for this setup, and the thinnest that meets both targets (None if there is none)."""
    setup, curve = make_setup(preset, **values)
    loads = _loads(setup, curve)
    best, tables = {}, []
    for material in MATERIALS:
        best[material], rows = _recommendation(setup, loads, material)
        tables += rows
    return _tidy({'schema_version': SCHEMA_VERSION, 'kind': 'speaker_impedance_recommendation', 'preset': preset,
                  'length_m': setup.length_m, 'material': setup.material,
                  'targets': {'max_loss_db': MAX_LOSS_DB, 'max_ripple_db': MAX_RIPPLE_DB},
                  'min_awg': best[setup.material], 'min_awg_by_material': best,
                  'advice': _advice(setup, loads, best[setup.material]), 'gauges': tables})


def list_presets(preset=None):
    """Every preset, or one, with its verdict: pass, warn or refused."""
    if preset is not None and preset not in PRESETS:
        make_setup(preset)
    result = {}
    for name in PRESETS if preset is None else (preset,):
        try:
            verdict, reason = analyze(name)['verdict'], None
        except SpeakerImpedanceError as error:
            verdict, reason = 'refused', error.message
        result[name] = {'verdict': verdict, 'refusal': reason, 'values': _tidy(PRESETS[name])}
    return {'schema_version': SCHEMA_VERSION, 'presets': result}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _biquad(kind, freq, gain, q):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': round(freq, 3), 'q': round(q, 4),
                                             'gain': round(gain, 3) + 0.0}}


def _compensation(setup, loads):
    """A cut at the impedance peak that takes back the bump the source impedance makes there, or None."""
    cable = _cable(setup, loads, setup.awg, setup.material)
    if cable['ripple_db'] <= MAX_RIPPLE_DB:
        return None
    amp = amp_output_ohm(setup.damping_factor_rated)
    levels = {freq: divider_db(load, _source(amp, cable['resistance_ohm'], cable['inductance_uh'] / 1e6, freq))
              for freq, load in loads if freq <= setup.z_min_freq_hz}
    base = levels[setup.z_min_freq_hz]
    bump = levels[setup.fs_or_fb_hz] - base
    if bump < 0.1:
        return None
    # The upper side always gets back to the base; the bandwidth is taken as symmetric on a log axis.
    freqs = sorted(freq for freq in levels if freq >= setup.fs_or_fb_hz)
    half = freqs[bisect.bisect_left(freqs, True, key=lambda freq: levels[freq] - base <= bump / 2)]
    ratio = half / setup.fs_or_fb_hz
    return _biquad(PEAKING, setup.fs_or_fb_hz, -min(bump, MAX_COMPENSATION_DB), min(5.0, max(0.3, 1 / (ratio - 1 / ratio))))


def check_bounds(config, port_tuning_hz=None):
    """Refuse a configuration that breaks a hard bound. Only the filter types that this engine writes are allowed, so
    nothing else (Gain, Volume, Loudness, mixers, processors) can add level. A malformed one is refused too."""
    try:
        _check_bounds(config, port_tuning_hz)
    except SpeakerImpedanceError:
        raise
    except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
        raise SpeakerImpedanceError('Refused: the configuration is malformed', 'unsafe_config') from None


def _check_bounds(config, port_tuning_hz):
    def refuse(text):
        raise SpeakerImpedanceError(f'Refused: {text}', 'unsafe_config')

    if set(config) != {'devices', 'filters', 'pipeline'} or \
            set(config['devices']) - {'samplerate', 'chunksize', 'capture', 'playback'}:
        refuse('the configuration has a section that is not allowed')
    for name, item in config['filters'].items():
        kind, values = item['type'], item['parameters']
        if kind == 'Limiter':
            if not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
                refuse(f'{name}: the limiter must be from -12 to -0.1 dBFS')
        elif kind == 'Biquad' and values['type'] in (PEAKING, *SHELVES):
            if not values['gain'] <= MAX_EQ_GAIN_DB:
                refuse(f'{name}: the gain must not be above 0 dB')
            if values['type'] in SHELVES and not 0 < values['q'] <= MAX_SHELF_Q:
                refuse(f'{name}: the shelf Q must not be above {MAX_SHELF_Q:g}')
        elif not (kind == 'BiquadCombo' and values['type'] == 'ButterworthHighpass'):
            refuse(f'{name}: this filter type is not allowed')
    chains = {}
    for step in config['pipeline']:
        if step['type'] != 'Filter' or step.get('bypassed'):
            refuse('the pipeline has a step that is not allowed')
        for channel in step['channels']:
            chains.setdefault(channel, []).extend(config['filters'][name] for name in step['names'])
    for channel in range(config['devices']['playback']['channels']):
        chain = chains.get(channel, [])
        if not chain or chain[-1]['type'] != 'Limiter':
            refuse(f'output {channel} does not end in a limiter')
        highpass = max((item['parameters']['freq'] for item in chain if item['type'] == 'BiquadCombo'), default=0.0)
        if port_tuning_hz is not None and not highpass >= subsonic_floor_hz(port_tuning_hz):
            refuse(f'output {channel}: a ported speaker needs a high-pass of max(18, 0.7 Fb) Hz or more')


def _scalar(value):
    return ('true' if value else 'false') if type(value) is bool else json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """YAML of the dicts, lists, texts, numbers and bools of a CamillaDSP configuration. Texts are quoted."""
    pad, lines = '  ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) in (dict, list):
                lines += [f'{pad}{key}:', to_yaml(item, indent + 1)]
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            if type(item) is dict:
                inner = to_yaml(item, indent + 1).split('\n')
                lines += [f'{pad}- {inner[0].lstrip()}', *inner[1:]]
            else:
                lines.append(f'{pad}- {_scalar(item)}')
    return '\n'.join(lines)


def dsp_config(preset=None, **values):
    """{'schema_version', 'config', 'yaml', 'notes', 'verdict', 'lint_options', 'lint'} for a stereo pair of outputs."""
    setup, curve = make_setup(preset, **values)
    verdict, notes, chain = analyze(preset, **values)['verdict'], [], {}
    if setup.subsonic_hz is not None:
        chain['subsonic'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': setup.subsonic_hz, 'order': 4}}
    cut = _compensation(setup, _loads(setup, curve))
    if cut:
        chain['impedance_peak_cut'] = cut
        notes.append('impedance_peak_cut takes back the bump at the impedance peak. Thicker wire is the better fix.')
    for number, (kind, freq, gain, q) in enumerate(setup.eq + setup.shelves, 1):
        chain[f'user_{number}'] = _biquad(kind, freq, gain, q)
    chain['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': setup.limiter_dbfs, 'soft_clip': True}}
    config = {'devices': {'samplerate': 48000, 'chunksize': 1024,
                          'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER',
                                      'format': 'S32_LE'},
                          'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                       'format': 'S32_LE'}},
              'filters': chain,
              'pipeline': [{'type': 'Filter', 'channels': [channel], 'names': list(chain)} for channel in (0, 1)]}
    check_bounds(config, setup.port_tuning_hz)
    ported = setup.port_tuning_hz is not None
    options = {'speaker_mode': 'stereo', 'ported_sub_channels': [0, 1] if ported else None,
               'port_tuning_hz': setup.port_tuning_hz}
    report = dsp_linter.lint_dsp_config(config, **options)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        problems = '; '.join(map(str, report['violations'] + report['warnings']))
        raise SpeakerImpedanceError(f'Refused by the DSP linter: {problems}', 'lint_failed')
    header = [f'{PROG}: stereo, cut-only. Placeholder device names: replace them.',
              f'Load and cable verdict: {verdict.upper()}. A configuration cannot fix an unsafe load.', *notes]
    text = '\n'.join([*(f'# {line}' for line in header), '---', to_yaml(config)])
    return {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'config': config, 'yaml': text, 'notes': notes,
            'lint_options': options,
            'lint': {name: report[name] for name in ('verdict', 'violations', 'warnings')}}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _write(sys.stderr, f"error: {' '.join(message.split())}")
        self.exit(2)

    def print_help(self, file=None):
        _write(file or sys.stdout, self.format_help().rstrip('\n'))


def _eq_argument(text):
    try:
        freq, gain, q = (float(part) for part in text.split(':'))
    except ValueError:
        raise argparse.ArgumentTypeError('use FREQ:GAIN:Q') from None
    return freq, gain, q


def _shelf_argument(text):
    kind, _, rest = text.partition(':')
    names = {'low': 'Lowshelf', 'high': 'Highshelf'}
    if kind not in names:
        raise argparse.ArgumentTypeError('use low:FREQ:GAIN:Q or high:FREQ:GAIN:Q')
    return names[kind], *_eq_argument(rest)


_HELP = {
    'nominal_ohm': 'nominal impedance of one speaker', 'z_min_ohm': 'its lowest impedance; default 0.8 of nominal',
    'z_min_freq_hz': 'where that is', 'z_peak_ohm': 'its highest impedance; default 4 times nominal',
    'fs_or_fb_hz': 'where that is, near the resonance', 'max_phase_deg': 'largest phase angle, either sign',
    'length_m': 'one-way cable length', 'length_ft': 'one-way cable length',
    'damping_factor_rated': 'of the amplifier, into 8 ohm', 'amp_power_w': 'rated power into the nominal impedance',
    'amp_rated_voltage_v': 'rated RMS voltage, instead of the power', 'amp_min_rated_ohm': 'lowest load it is rated for',
    'amp_max_peak_current_a': 'its peak current limit', 'limiter_dbfs': 'limiter ceiling, -12 to -0.1',
    'port_tuning_hz': 'port tuning Fb of a ported speaker', 'subsonic_hz': 'high-pass, at least max(18, 0.7 Fb)'}


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False,
                     description='Speaker impedance, EPDR, damping factor and cable loss. Calculates only.',
                     epilog='Exit status: 0 pass or warn, 2 refused or invalid.')
    commands = parser.add_subparsers(dest='command', required=True, parser_class=_Parser)
    for name, text in (('analyze', 'judge a speaker, an amplifier and a cable'),
                       ('recommend', 'compare all gauges and find the thinnest good one'),
                       ('presets', 'list the example setups'),
                       ('dsp-config', 'print a cut-only CamillaDSP configuration')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--preset', metavar='NAME', help='start from an example setup')
        command.add_argument('--json', action='store_true', help='print JSON')
        if name == 'presets':
            continue
        for field, about in _HELP.items():
            command.add_argument('--' + field.replace('_', '-'), type=float, metavar='N', help=about)
        command.add_argument('--speakers-in-parallel', type=int, metavar='N', help='identical speakers on one output')
        command.add_argument('--awg', type=int, metavar='N', help=f"one of {', '.join(map(str, AWGS))}")
        command.add_argument('--material', help='copper or cca')
        command.add_argument('--eq', type=_eq_argument, action='append', metavar='FREQ:GAIN:Q', help='a peaking cut')
        command.add_argument('--shelf', type=_shelf_argument, action='append', dest='shelves',
                             metavar='low|high:FREQ:GAIN:Q', help='a shelving cut')
    return parser


def _analyze_lines(report):
    amp, cable, setup = report['amplifier'], report['cable'], report['setup']
    limit = amp['max_peak_current_a']
    return [
        f"Verdict: {report['verdict'].upper()}",
        f"Load: {setup['speakers_in_parallel']} x {setup['nominal_ohm']:g} ohm = {amp['z_eff_nominal_ohm']:g} ohm nominal, "
        f"minimum {amp['z_eff_min_ohm']:.2f} ohm at {amp['z_eff_min_hz']:.0f} Hz",
        f"EPDR: minimum {amp['epdr_min_ohm']:.2f} ohm at {amp['epdr_min_hz']:.0f} Hz "
        f"({amp['epdr_min_magnitude_ohm']:.2f} ohm at {amp['epdr_min_phase_deg']:.1f} degrees)",
        f"Amplifier: rated for {amp['min_rated_ohm']:g} ohm, {amp['rated_voltage_v']:.1f} V RMS, peak current "
        f"{amp['peak_current_a']:.1f} A" + ('' if limit is None else f' of {limit:g} A'),
        f"Cable: {setup['length_m']:.1f} m of {cable['awg']} AWG {cable['material']}, {cable['resistance_ohm']:.3f} ohm "
        f"round trip, {cable['inductance_uh']:.1f} uH",
        f"Damping factor: {setup['damping_factor_rated']:g} rated, {cable['effective_damping_factor']:.1f} at the speaker",
        f"Loss: {cable['loss_nominal_db']:.2f} dB ({cable['power_loss_nominal_percent']:.1f} % of the power) at nominal, "
        f"{cable['loss_z_min_db']:.2f} dB ({cable['power_loss_z_min_percent']:.1f} %) at the minimum",
        f"Response ripple: {cable['ripple_db']:.2f} dB, lowest at {cable['lowest_hz']:.0f} Hz, highest at "
        f"{cable['highest_hz']:.0f} Hz",
        f"Recommendation: {report['recommendation']['advice']}",
        *(f"Warning: {item['message']}" for item in report['findings'])]


def _recommend_lines(report):
    lines = [f"One-way length {report['length_m']:.1f} m. Targets: loss at most {MAX_LOSS_DB:g} dB, ripple at most "
             f'{MAX_RIPPLE_DB:g} dB.', 'AWG  material  loop ohm  loss dB  ripple dB     DF  ok']
    for row in report['gauges']:
        lines.append(f"{row['awg']:>3}  {row['material']:<8}  {row['resistance_ohm']:8.3f}  {row['loss_z_min_db']:7.2f}  "
                     f"{row['ripple_db']:9.2f}  {row['effective_damping_factor']:5.1f}  "
                     f"{'yes' if row['meets_targets'] else 'no'}")
    return [*lines, f"Recommendation: {report['advice']}"]


def _run(options):
    """(text for stdout, exit status)."""
    command, as_json, preset = options.pop('command'), options.pop('json'), options.pop('preset')
    if command == 'presets':
        report = list_presets(preset)
        lines = [f"{name:<34} {item['verdict']:<8} {item['values']['description']}"
                 for name, item in report['presets'].items()]
        status = 2 if preset is not None and report['presets'][preset]['verdict'] == 'refused' else 0
    else:
        status = 0
        if command == 'analyze':
            report = analyze(preset, **options)
            lines = _analyze_lines(report)
        elif command == 'recommend':
            report = recommend(preset, **options)
            lines = _recommend_lines(report)
        else:
            report = dsp_config(preset, **options)
            lines = [report['yaml']]
    return (json.dumps(report, indent=2, allow_nan=False) if as_json else '\n'.join(lines)), status


def _write(stream, text):
    """Print and flush. A closed pipe is not an error; the stream then goes to the null device, so that the flush at
    interpreter shutdown is silent too."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


def main(argv=None):
    """0 pass or warn, 2 refused or invalid."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        text, status = _run(options)
    except SpeakerImpedanceError as error:
        if as_json:
            _write(sys.stdout, json.dumps({'schema_version': SCHEMA_VERSION, 'code': error.code,
                                           'message': error.message}, indent=2))
        _write(sys.stderr, f'error: {error.message}')
        return 2
    _write(sys.stdout, text)
    return status


if __name__ == '__main__':
    sys.exit(main())
