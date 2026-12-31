"""Harmonic and intermodulation distortion, clean SPL ceilings and safe crossover settings (stdlib only).

``audit_distortion_ceiling(...)`` judges one driver at one SPL. It takes the fields of ``DistortionSetup`` and an
optional ``preset``, and returns a frozen ``DistortionReport``; ``to_dict()`` is plain JSON. The parts are also there on
their own: ``cone_excursion_mm``, ``highpass_gain``, ``harmonics``, ``thd_percent``, ``sinad_db``, ``doppler_imd_pct``,
``amplitude_imd_pct``, ``imd_percent``, ``ceiling_spl``, ``subsonic_floor_hz``, ``build_camilladsp_config``,
``render_camilladsp_yaml``, ``lint_options``, ``assert_cut_only`` and ``list_presets``.

Every invalid or unsafe value raises ``DistortionCeilingError``, a ``ValueError`` whose message starts with the name of
the parameter. Bools, NaN, infinities and texts are no numbers.

Level: L_1m = L + 20 log10(distance), one speaker without a room. L is the SPL of a sine at the listening distance.

Excursion of a piston in half space, as a peak, for the pressure p = 20 uPa * 10^(L_1m / 20) at r = 1 m:

* x(f) = sqrt(2) * p * r * |H(f)| / (2 pi * rho * f^2 * Sd) / 10^(horn_gain_db / 20), with rho = 1.2 kg/m^3.
* At the same SPL it rises with 1 / f^2 as the frequency falls. |H| is the high-pass: Butterworth for ``hpf_hz`` and
  ``subsonic_hpf_hz``, 4th order Linkwitz-Riley for ``tweeter_hpf_hz``. u = x / Xmax.

Harmonics in percent of the fundamental, with g = |H| * 10^((L_1m - knee_spl_db_1m) / 20):

* H2 = 6 u + 0.8 g and H3 = 8 u^2 + 0.6 g^2; THD = sqrt(H2^2 + H3^2). The 2nd order rises with the level and the 3rd
  with its square, as for y = x + a x^2 + b x^3. The factors are chosen so that the excursion alone gives 10 % at Xmax,
  the usual definition of Xmax, and the rest of the motor alone gives 1 % at ``knee_spl_db_1m``.
* SINAD = 10 log10((1 + d^2) / d^2), d^2 = (THD / 100)^2 + (0.01 %)^2 for the noise.

Intermodulation of a low tone, the one with the largest excursion in the band, and a tone at ``probe_hz``, in percent of
the latter:

* Amplitude: the same polynomial gives sidebands of 2 sqrt(2) H2 at probe +- low and 3 sqrt(2) H3 at probe +- 2 low.
* Doppler: 100 * sqrt(2) * pi * probe * x / c, c = 343 m/s. This is the 0.033 * inch * Hz of Klipsch.
* IMD = sqrt(amplitude^2 + Doppler^2), because the Doppler sidebands are in quadrature.

The clean ceilings are the SPL at which the worst THD from ``bass_hz`` to 20 kHz reaches 1, 3 and 10 %, by bisection.
THD rises strictly with the level, so they are always in this order.

Settings: the high-pass is the stated one if the target is clean with it, else the lowest usual corner that makes it
clean. If none does, a low shelf cuts as well. The limiter goes to the level at which a full-scale sine reaches the
ceiling. Where that is below -12 dBFS, the limiter stays there and a trim lowers the signal by the whole amount.

Safety: limiter from -12.0 to -0.1 dBFS, no gain above 0 dB, shelf Q up to 0.7071, a tweeter high-pass of at least
800 Hz and for a ported box a subsonic high-pass of at least max(18 Hz, 0.7 * Fb). Anything else is refused.

Read-only: nothing here opens a file or a device, uses the network, plays sound or applies a setting.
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

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'thd_imd_distortion_ceiling_audit'

AIR_DENSITY, SPEED_OF_SOUND, REFERENCE_PA = 1.2, 343.0, 20e-6
H2_EXCURSION, H3_EXCURSION = 6.0, 8.0       # % at Xmax: together 10 %
H2_LEVEL, H3_LEVEL = 0.8, 0.6               # % at the knee: together 1 %
NOISE_PCT = 0.01

DRIVER_CLASSES = ('midwoofer', 'woofer', 'subwoofer', 'tweeter')
THD_TARGETS = (1.0, 3.0, 10.0)
HPF_ORDERS = (2, 4)
MAX_SHELF_Q = 0.7071
TWEETER_FLOOR_HZ = 800.0
MIN_SUBSONIC_HZ, MIN_SUBSONIC_RATIO = 18.0, 0.7
CROSSOVER_ORDER = 4

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'sd_cm2': (0.5, 5000.0, 'cm2'), 'xmax_mm': (0.05, 60.0, 'mm'), 'sensitivity_db_1w1m': (70.0, 120.0, 'dB'),
    'amp_power_w': (1.0, 20000.0, 'W'), 'knee_spl_db_1m': (70.0, 140.0, 'dB'),
    'target_spl_db': (50.0, 130.0, 'dB'), 'listening_distance_m': (0.25, 30.0, 'm'),
    'bass_hz': (20.0, 5000.0, 'Hz'), 'probe_hz': (200.0, 20000.0, 'Hz'), 'horn_gain_db': (0.0, 20.0, 'dB'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'shelf_gain_db': (-24.0, 0.0, 'dB'), 'shelf_q': (0.1, MAX_SHELF_Q, '')}
OPTIONAL_LIMITS = {
    'hpf_hz': (20.0, 500.0, 'Hz'), 'tweeter_hpf_hz': (TWEETER_FLOOR_HZ, 10000.0, 'Hz'),
    'port_tuning_hz': (10.0, 200.0, 'Hz'), 'subsonic_hpf_hz': (MIN_SUBSONIC_HZ, 200.0, 'Hz'),
    'shelf_freq_hz': (20.0, 20000.0, 'Hz')}
# For the calculations on their own.
MATH_LIMITS = {'spl_db_1m': (-300.0, 300.0, 'dB'), 'freq_hz': (1.0, 40000.0, 'Hz'),
               'corner_hz': (1.0, 40000.0, 'Hz'), 'excursion_mm': (0.0, 1e12, 'mm'),
               'excursion_ratio': (0.0, 1e12, ''), 'level_ratio': (0.0, 1e12, ''), 'thd_pct': (0.0, 1e30, '%'),
               'h2_pct': (0.0, 1e30, '%'), 'h3_pct': (0.0, 1e30, '%'), 'trim_db': (-150.0, 0.0, 'dB')}
_UNSAFE = ('limiter_dbfs', 'shelf_gain_db', 'shelf_q', 'tweeter_hpf_hz', 'subsonic_hpf_hz', 'trim_db')

# The corners that are tried, from the lowest.
HPF_STEPS = {'midwoofer': (80.0, 90.0, 100.0, 120.0, 150.0), 'woofer': (40.0, 50.0, 60.0, 80.0, 100.0, 120.0),
             'subwoofer': (20.0, 25.0, 30.0, 35.0, 40.0),
             'tweeter': (800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0, 4000.0)}
CURVE_HZ = (20.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0,
            20000.0)
TOP_HZ, STEPS_PER_OCTAVE = 20000.0, 24

# Judgements.
SEVERITIES = ('PASS', 'WARN', 'FAIL')
FAIL_THD_PCT = 10.0
WARN_EXCURSION_RATIO, FAIL_EXCURSION_RATIO = 0.7, 1.0
WARN_IMD_PCT = 10.0
MAX_SHELF_CUT_DB = -12.0

_COMPACT = {'driver_class': 'midwoofer', 'sd_cm2': 90.0, 'xmax_mm': 4.0, 'sensitivity_db_1w1m': 86.0,
            'amp_power_w': 50.0, 'knee_spl_db_1m': 96.0, 'target_spl_db': 80.0, 'listening_distance_m': 2.0,
            'bass_hz': 50.0, 'probe_hz': 1000.0}
_HORN = {'driver_class': 'tweeter', 'sd_cm2': 10.0, 'xmax_mm': 0.4, 'sensitivity_db_1w1m': 107.0,
         'amp_power_w': 60.0, 'knee_spl_db_1m': 115.0, 'target_spl_db': 100.0, 'listening_distance_m': 3.0,
         'bass_hz': 500.0, 'probe_hz': 8000.0, 'horn_gain_db': 10.0, 'bi_amped': True}
PRESETS = {
    'compact_5in_fullrange_imd_warning': {
        'description': '5.25 inch bookshelf that plays the bass itself, 80 dB at 2 m', **_COMPACT},
    'compact_5in_with_80hz_sub_hpf': {
        'description': 'the same bookshelf with a subwoofer and a high-pass at 80 Hz', **_COMPACT, 'hpf_hz': 80.0},
    'pro_12in_pa_high_spl': {
        'description': 'ported 12 inch PA woofer above a subwoofer, 100 dB at 3 m',
        'driver_class': 'woofer', 'sd_cm2': 530.0, 'xmax_mm': 7.0, 'sensitivity_db_1w1m': 97.0, 'amp_power_w': 500.0,
        'knee_spl_db_1m': 112.0, 'target_spl_db': 100.0, 'listening_distance_m': 3.0, 'bass_hz': 45.0,
        'probe_hz': 1000.0, 'hpf_hz': 80.0, 'port_tuning_hz': 50.0, 'subsonic_hpf_hz': 40.0},
    'biamp_horn_tweeter_clean_ceiling': {
        'description': 'bi-amped 1 inch compression driver on a horn, crossed at 1600 Hz', **_HORN,
        'tweeter_hpf_hz': 1600.0},
    'unsafe_tweeter_hpf_500hz': {
        'description': 'REFUSED: the same horn crossed at 500 Hz', **_HORN, 'tweeter_hpf_hz': 500.0},
    'unsafe_limiter': {
        'description': 'REFUSED: the bookshelf with its limiter at 0 dBFS', **_COMPACT, 'hpf_hz': 80.0,
        'limiter_dbfs': 0.0},
}
UNSAFE_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))

ASSUMPTIONS = (
    'The harmonics follow a simple polynomial with typical factors. A real driver can be several times better or '
    'worse; only a measurement shows it.',
    'Every tone is at the target SPL, also the lowest one. Music with less bass is cleaner than calculated here.',
    'One speaker in half space without a room. A second speaker and the room gain add SPL without more excursion.',
    'A ported box is calculated like a closed one. Near its tuning the cone moves less, below it far more, which is '
    'why the subsonic high-pass is mandatory.',
    'Above Xmax the figures only say that it is too much. They are no forecast.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a '
               'speaker sounds harsh, turn it down. Check any snippet before you load it.')


class DistortionCeilingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a DistortionCeilingError."""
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
        raise DistortionCeilingError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip(),
            'unsafe_config' if name in _UNSAFE and _is_finite(value) else 'invalid_argument')
    return float(value) + 0.0               # no -0.0


def _math(value, name):
    return _number(value, name, MATH_LIMITS)


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise DistortionCeilingError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _one_of(value, name, allowed):
    if not _is_finite(value) or value not in allowed:
        raise DistortionCeilingError(f"{name}: must be one of {', '.join(f'{item:g}' for item in allowed)}")
    return type(allowed[0])(value)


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


def _worst(levels):
    return max(levels, key=SEVERITIES.index)


# ---- physics -------------------------------------------------------------------------------------
def _butterworth(freq, corner, order):
    return 1 / math.sqrt(1 + (corner / freq) ** (2 * order))


def highpass_gain(freq_hz, corner_hz, order=4, linkwitz_riley=False):
    """|H(f)| of a Butterworth high-pass, or of a Linkwitz-Riley one, which is half the order twice."""
    freq, corner, order = _math(freq_hz, 'freq_hz'), _math(corner_hz, 'corner_hz'), _one_of(order, 'order', HPF_ORDERS)
    return _butterworth(freq, corner, order // 2) ** 2 if linkwitz_riley else _butterworth(freq, corner, order)


def _excursion_mm(level, freq, sd_cm2, horn_gain_db):
    pascal = REFERENCE_PA * 10 ** ((level - horn_gain_db) / 20)
    return 1000 * math.sqrt(2) * pascal / (2 * math.pi * AIR_DENSITY * freq * freq * sd_cm2 / 1e4)


def cone_excursion_mm(spl_db_1m, freq_hz, sd_cm2, horn_gain_db=0.0):
    """The peak excursion in mm that gives this SPL at 1 m in half space. It falls with 1 / f^2."""
    return _excursion_mm(_math(spl_db_1m, 'spl_db_1m'), _math(freq_hz, 'freq_hz'), _number(sd_cm2, 'sd_cm2'),
                         _number(horn_gain_db, 'horn_gain_db'))


def _harmonics(ratio, level):
    return H2_EXCURSION * ratio + H2_LEVEL * level, H3_EXCURSION * ratio ** 2 + H3_LEVEL * level ** 2


def harmonics(excursion_ratio, level_ratio=0.0):
    """(H2, H3) in percent, from u = x / Xmax and the level against the knee as a factor."""
    return _harmonics(_math(excursion_ratio, 'excursion_ratio'), _math(level_ratio, 'level_ratio'))


def thd_percent(h2_pct, h3_pct):
    """sqrt(H2^2 + H3^2) in percent."""
    return math.hypot(_math(h2_pct, 'h2_pct'), _math(h3_pct, 'h3_pct'))


def sinad_db(thd_pct):
    """10 log10((1 + d^2) / d^2) in dB, where d is the THD and the noise together."""
    unwanted = (_math(thd_pct, 'thd_pct') / 100) ** 2 + (NOISE_PCT / 100) ** 2
    return 10 * math.log10(1 + 1 / unwanted)


def doppler_imd_pct(excursion_mm, probe_hz):
    """The Doppler sidebands in percent of the tone at ``probe_hz``, for a peak excursion in mm."""
    return (100 * math.sqrt(2) * math.pi * _number(probe_hz, 'probe_hz')
            * _math(excursion_mm, 'excursion_mm') / 1000 / SPEED_OF_SOUND)


def amplitude_imd_pct(h2_pct, h3_pct):
    """The sidebands of the polynomial that gives the low tone these harmonics, in percent of the high tone."""
    return math.hypot(2 * math.sqrt(2) * _math(h2_pct, 'h2_pct'), 3 * math.sqrt(2) * _math(h3_pct, 'h3_pct'))


def imd_percent(h2_pct, h3_pct, excursion_mm, probe_hz):
    """Amplitude and Doppler intermodulation together, in percent."""
    return math.hypot(amplitude_imd_pct(h2_pct, h3_pct), doppler_imd_pct(excursion_mm, probe_hz))


def subsonic_floor_hz(port_tuning_hz):
    """The lowest safe corner of the subsonic high-pass: max(18 Hz, 0.7 * Fb)."""
    return max(MIN_SUBSONIC_HZ, MIN_SUBSONIC_RATIO * _number(port_tuning_hz, 'port_tuning_hz', OPTIONAL_LIMITS))


# ---- data ----------------------------------------------------------------------------------------
class _Plain:
    """to_dict() for the parts of the report."""

    def to_dict(self):
        """This part as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class DistortionSetup:
    """The checked inputs. ``hpf_hz`` of None or 0 means no high-pass; a tweeter has ``tweeter_hpf_hz`` instead."""

    driver_class: str
    sd_cm2: float
    xmax_mm: float
    sensitivity_db_1w1m: float
    amp_power_w: float
    knee_spl_db_1m: float
    target_spl_db: float
    listening_distance_m: float = 2.0
    target_thd_pct: float = 3.0
    bass_hz: float = 40.0
    probe_hz: float = 1000.0
    horn_gain_db: float = 0.0
    hpf_hz: Optional[float] = None
    hpf_order: int = 4
    bi_amped: bool = False
    tweeter_hpf_hz: Optional[float] = None
    port_tuning_hz: Optional[float] = None
    subsonic_hpf_hz: Optional[float] = None
    shelf_gain_db: float = 0.0
    shelf_freq_hz: Optional[float] = None
    shelf_q: float = MAX_SHELF_Q
    limiter_dbfs: float = -1.0

    def __post_init__(self):
        def put(name, value):
            object.__setattr__(self, name, value)
        _choice(self.driver_class, 'driver_class', DRIVER_CLASSES)
        if type(self.bi_amped) is not bool:
            raise DistortionCeilingError('bi_amped: must be true or false')
        for name in LIMITS:
            put(name, _number(getattr(self, name), name))
        if _is_finite(self.hpf_hz) and self.hpf_hz == 0:
            put('hpf_hz', None)
        for name in OPTIONAL_LIMITS:
            if getattr(self, name) is not None:
                put(name, _number(getattr(self, name), name, OPTIONAL_LIMITS))
        put('target_thd_pct', _one_of(self.target_thd_pct, 'target_thd_pct', THD_TARGETS))
        put('hpf_order', _one_of(self.hpf_order, 'hpf_order', HPF_ORDERS))
        self._check_protection()
        if self.probe_hz < 2 * max(self.bass_hz, self.corner_hz or 0.0):
            raise DistortionCeilingError('probe_hz: must be at least twice bass_hz and the high-pass')

    def _check_protection(self):
        if self.is_tweeter:
            for name in ('hpf_hz', 'port_tuning_hz', 'subsonic_hpf_hz'):
                if getattr(self, name) is not None:
                    raise DistortionCeilingError(f'{name}: is not for a tweeter, use tweeter_hpf_hz')
        if self.tweeter_hpf_hz is None:
            if self.is_tweeter or self.bi_amped:
                raise DistortionCeilingError(f'tweeter_hpf_hz: a tweeter on its own amplifier needs a high-pass of at '
                                             f'least {TWEETER_FLOOR_HZ:g} Hz', 'unsafe_config')
        elif not self.is_tweeter and not self.bi_amped:
            raise DistortionCeilingError('tweeter_hpf_hz: is only for a tweeter or with bi_amped')
        if self.port_tuning_hz is None:
            if self.subsonic_hpf_hz is not None:
                raise DistortionCeilingError('subsonic_hpf_hz: needs port_tuning_hz')
        else:
            floor = subsonic_floor_hz(self.port_tuning_hz)
            if self.subsonic_hpf_hz is None or self.subsonic_hpf_hz < floor - 1e-9:
                raise DistortionCeilingError(f'subsonic_hpf_hz: a box tuned to {self.port_tuning_hz:g} Hz needs a '
                                             f'subsonic high-pass of at least {floor:g} Hz', 'unsafe_config')

    @property
    def is_tweeter(self):
        """Whether the judged driver is the tweeter."""
        return self.driver_class == 'tweeter'

    @property
    def corner_hz(self):
        """The high-pass that relieves the judged driver, or None."""
        return self.tweeter_hpf_hz if self.is_tweeter else self.hpf_hz

    def with_corner(self, corner_hz):
        """The same setup with another high-pass on the judged driver."""
        return dataclasses.replace(self, **{'tweeter_hpf_hz' if self.is_tweeter else 'hpf_hz': corner_hz})

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class OperatingPoint(_Plain):
    """The distortion at one SPL. H2, H3, THD and SINAD are the worst in the band, at ``worst_hz``."""

    spl_db: float
    spl_db_1m: float
    excursion_mm: float
    excursion_ratio: float
    excursion_hz: float
    h2_pct: float
    h3_pct: float
    thd_pct: float
    worst_hz: float
    sinad_db: float
    amplitude_imd_pct: float
    doppler_imd_pct: float
    imd_pct: float


@dataclasses.dataclass(frozen=True)
class Ceilings(_Plain):
    """The clean SPL at the listening distance and the margin of the target below it."""

    spl_1pct_db: float
    spl_3pct_db: float
    spl_10pct_db: float
    margin_1pct_db: float
    margin_3pct_db: float
    margin_10pct_db: float
    target_thd_pct: float
    headroom_margin_db: float
    amplifier_max_spl_db: float


@dataclasses.dataclass(frozen=True)
class HighpassRelief(_Plain):
    """The same SPL with two high-passes. ``before_hz`` is None for none; a tweeter starts at the 800 Hz floor."""

    before_hz: Optional[float]
    after_hz: float
    excursion_ratio_before: float
    excursion_ratio_after: float
    thd_pct_before: float
    thd_pct_after: float
    doppler_imd_pct_before: float
    doppler_imd_pct_after: float
    imd_pct_before: float
    imd_pct_after: float
    imd_reduction_pct: float
    ceiling_gain_db: float


@dataclasses.dataclass(frozen=True)
class CurvePoint(_Plain):
    """One tone at the target SPL. ``ceiling_spl_db`` is for the target THD, at most what the amplifier can do."""

    freq_hz: float
    excursion_ratio: float
    h2_pct: float
    h3_pct: float
    thd_pct: float
    ceiling_spl_db: float


@dataclasses.dataclass(frozen=True)
class SafeSettings(_Plain):
    """The settings that keep a full-scale signal below the target distortion.

    ``target_reached`` says whether the target SPL is clean with this high-pass, without counting the shelf.
    ``limiter_reaches`` is False where the ceiling would have to be below -12 dBFS, so that the trim has to stay.
    """

    highpass_hz: Optional[float]
    highpass_order: int
    shelf_freq_hz: Optional[float]
    shelf_gain_db: float
    shelf_q: float
    trim_db: float
    limiter_dbfs: float
    limiter_reaches: bool
    clean_spl_db: float
    target_reached: bool
    lint_verdict: str
    lint_violations: int
    lint_warnings: int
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
class DistortionReport:
    """The judged driver."""

    preset: Optional[str]
    setup: DistortionSetup
    operating_point: OperatingPoint
    ceilings: Ceilings
    highpass_relief: HighpassRelief
    knee_hz: Optional[float]
    curve: tuple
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
                **{name: getattr(self, name).to_dict() for name in ('operating_point', 'ceilings', 'highpass_relief',
                                                                    'safe_settings')},
                'knee_hz': _plain(self.knee_hz), 'curve': [item.to_dict() for item in self.curve],
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


# ---- one driver over the band --------------------------------------------------------------------
def _distance_db(setup):
    return 20 * math.log10(setup.listening_distance_m)


def _gain_at(setup, freq):
    """What the high-passes leave of a tone."""
    if setup.is_tweeter:
        return highpass_gain(freq, setup.tweeter_hpf_hz, CROSSOVER_ORDER, True)
    gain = highpass_gain(freq, setup.hpf_hz, setup.hpf_order) if setup.hpf_hz else 1.0
    return gain * (highpass_gain(freq, setup.subsonic_hpf_hz, 4) if setup.subsonic_hpf_hz else 1.0)


def _factors(setup, freq):
    """(freq, u, g) at 0 dB SPL at 1 m; both rise by the same factor as the pressure."""
    gain = _gain_at(setup, freq)
    return (freq, gain * _excursion_mm(0.0, freq, setup.sd_cm2, setup.horn_gain_db) / setup.xmax_mm,
            gain * 10 ** (-setup.knee_spl_db_1m / 20))


def _band(setup):
    count = math.ceil(math.log2(TOP_HZ / setup.bass_hz) * STEPS_PER_OCTAVE)
    points = {setup.bass_hz * (TOP_HZ / setup.bass_hz) ** (index / count) for index in range(count)} | {TOP_HZ}
    points |= {corner for corner in (setup.corner_hz, setup.subsonic_hpf_hz) if corner and corner > setup.bass_hz}
    return tuple(_factors(setup, freq) for freq in sorted(points))


def _thd(factors, level):
    scale = 10 ** (level / 20)
    return math.hypot(*_harmonics(factors[1] * scale, factors[2] * scale))


def _solve(band, thd_pct):
    """The level at 1 m at which the worst THD reaches this, from below, by bisection."""
    ceiling = 300.0
    # The largest excursion first: most other tones are then clean at its ceiling and need no bisection.
    for item in sorted(band, key=lambda factors: factors[1], reverse=True):
        if _thd(item, ceiling) <= thd_pct:
            continue
        low, high = -100.0, ceiling
        for _ in range(60):
            middle = (low + high) / 2
            if _thd(item, middle) <= thd_pct:
                low = middle
            else:
                high = middle
        ceiling = low
    return ceiling


def ceiling_spl(setup, thd_pct):
    """The SPL at the listening distance at which the worst THD in the band reaches ``thd_pct`` (1, 3 or 10)."""
    return _solve(_band(setup), _one_of(thd_pct, 'thd_pct', THD_TARGETS)) - _distance_db(setup)


def operating_point(setup, spl_db=None):
    """The OperatingPoint of this setup, at ``target_spl_db`` unless another SPL is given."""
    spl = setup.target_spl_db if spl_db is None else _number(spl_db, 'target_spl_db', label='spl_db')
    level, band = spl + _distance_db(setup), _band(setup)
    scale = 10 ** (level / 20)
    worst = max(band, key=lambda item: _thd(item, level))
    second, third = harmonics(worst[1] * scale, worst[2] * scale)
    low = max((item for item in band if item[0] < setup.probe_hz), key=lambda item: item[1])
    ratio, pair = low[1] * scale, harmonics(low[1] * scale, low[2] * scale)
    excursion, thd = ratio * setup.xmax_mm, thd_percent(second, third)
    return OperatingPoint(spl, level, excursion, ratio, low[0], second, third, thd, worst[0], sinad_db(thd),
                          amplitude_imd_pct(*pair), doppler_imd_pct(excursion, setup.probe_hz),
                          imd_percent(*pair, excursion, setup.probe_hz))


def _amplifier_level(setup):
    """The SPL at 1 m of a full-scale sine."""
    return setup.sensitivity_db_1w1m + 10 * math.log10(setup.amp_power_w)


def _ceilings(setup):
    levels = [ceiling_spl(setup, item) for item in THD_TARGETS]
    margins = [level - setup.target_spl_db for level in levels]
    return Ceilings(*levels, *margins, setup.target_thd_pct, margins[THD_TARGETS.index(setup.target_thd_pct)],
                    _amplifier_level(setup) - _distance_db(setup))


def _curve(setup):
    level, away, points = setup.target_spl_db + _distance_db(setup), _distance_db(setup), []
    for freq in CURVE_HZ:
        item = _factors(setup, freq)
        ratio, motor = (value * 10 ** (level / 20) for value in item[1:])
        second, third = harmonics(ratio, motor)
        top = min(_solve((item,), setup.target_thd_pct), _amplifier_level(setup)) - away
        points.append(CurvePoint(freq, ratio, second, third, thd_percent(second, third), top))
    return tuple(points)


def _knee_hz(setup):
    """The frequency from which everything above is clean at the target SPL; None if the top is not."""
    knee, level = None, setup.target_spl_db + _distance_db(setup)
    for item in reversed(_band(setup)):
        if _thd(item, level) > setup.target_thd_pct:
            break
        knee = item[0]
    return knee


def highpass_relief(setup, corner_hz):
    """The HighpassRelief of this corner against no high-pass, or for a tweeter against one at the 800 Hz floor."""
    first = setup.with_corner(TWEETER_FLOOR_HZ if setup.is_tweeter else None)
    second = setup.with_corner(corner_hz)
    if second.corner_hz is None:
        raise DistortionCeilingError('corner_hz: must be above 0')
    before, after = operating_point(first), operating_point(second)
    return HighpassRelief(
        first.corner_hz, second.corner_hz, before.excursion_ratio, after.excursion_ratio, before.thd_pct,
        after.thd_pct, before.doppler_imd_pct, after.doppler_imd_pct, before.imd_pct, after.imd_pct,
        100 * (1 - after.imd_pct / before.imd_pct),
        ceiling_spl(second, setup.target_thd_pct) - ceiling_spl(first, setup.target_thd_pct))


# ---- CamillaDSP ----------------------------------------------------------------------------------
_YAML_KEY = r'''(?<![\w-])["']?{}["']?[^\S\n]*:[^\S\n]*([^\s,}}\]#]*)'''
_YAML_TYPES = ('Filter', 'Gain', 'Limiter', 'Biquad', 'Lowshelf', 'BiquadCombo', 'ButterworthHighpass',
               'LinkwitzRileyHighpass', 'LinkwitzRileyLowpass')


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
        raise DistortionCeilingError(f'{label}: must be a text')
    if '\\' in text or re.search(r'^\s*\?|[\s\[{,-]\?(?:\s|$)', text, re.MULTILINE):
        raise DistortionCeilingError(f'{label}: must have no backslash and no "?" key, which can hide a gain')
    # Comments count for what is forbidden, but not for the limiter that has to be there.
    live = '\n'.join(re.sub(r'(^|\s)#.*', '', line) for line in text.splitlines())
    for key, name, limits in (('gain', 'trim_db', MATH_LIMITS), ('clip_limit', 'limiter_dbfs', LIMITS),
                              ('q', 'shelf_q', LIMITS)):
        for value in _yaml_values(text, key):
            _number(_yaml_number(value), name, limits, f'{label} {key}')
    if any(value.lower() != 'db' for value in _yaml_values(text, 'scale')):
        raise DistortionCeilingError(f'{label} scale: must be dB, as a linear gain can boost below 0 as well')
    for value in _yaml_values(text, 'type'):
        _choice(value, f'{label} type', _YAML_TYPES)
    types = _yaml_values(live, 'type')
    if not 0 < types.count('Limiter') == len(_yaml_values(live, 'clip_limit')):
        raise DistortionCeilingError(f'{label}: needs a Limiter, and a clip_limit for each one')
    if types.count('Lowshelf') != len(_yaml_values(live, 'q')):
        raise DistortionCeilingError(f'{label}: needs a q for each Lowshelf')
    names = re.findall(r'(?m)^ *names: \[([^\[\]]*)\]\s*$', live)
    if not names or any(item.split(',')[-1].strip() != 'distortion_limiter' for item in names):
        raise DistortionCeilingError(f'{label}: needs the limiter as the last of the names in every pipeline step')


def assert_cut_only(gains_db=(), shelf_q=None, limiter_dbfs=None, camilladsp_yaml=None):
    """True if nothing boosts, the shelf Q is up to 0.7071 and the limiter from -12.0 to -0.1 dBFS; raises otherwise.

    ``camilladsp_yaml`` is a snippet as ``render_camilladsp_yaml`` writes it. This is a strict scan and no YAML parser:
    filter types that it does not know are refused.
    """
    if type(gains_db) not in (list, tuple):
        raise DistortionCeilingError('gains_db: must be a list of gains in dB')
    for index, value in enumerate(gains_db):
        _number(value, 'trim_db', MATH_LIMITS, f'gains_db[{index}]')
    if shelf_q is not None:
        _number(shelf_q, 'shelf_q')
    if limiter_dbfs is not None:
        _number(limiter_dbfs, 'limiter_dbfs')
    if camilladsp_yaml is not None:
        _assert_yaml(camilladsp_yaml)
    return True


def _combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def build_camilladsp_config(setup, limiter_dbfs=None, trim_db=0.0):
    """The filters and the pipeline of this setup as a dict, with the limiter last on every output.

    Channel 0 is the judged driver. A bi-amped woofer has its tweeter on channel 1; other woofers are a pair.
    """
    ceiling = _number(setup.limiter_dbfs if limiter_dbfs is None else limiter_dbfs, 'limiter_dbfs')
    trim = _math(trim_db, 'trim_db')
    filters, common = {}, []
    if trim < 0:
        filters['distortion_trim'] = {'type': 'Gain', 'parameters': {'gain': trim, 'scale': 'dB'}}
        common.append('distortion_trim')
    names = list(common)

    def add(name, spec):
        filters[name] = spec
        names.append(name)
    if setup.is_tweeter:
        add('tweeter_highpass', _combo('LinkwitzRileyHighpass', setup.tweeter_hpf_hz, CROSSOVER_ORDER))
    if setup.subsonic_hpf_hz:
        add('port_subsonic', _combo('ButterworthHighpass', setup.subsonic_hpf_hz, 4))
    if setup.hpf_hz:
        add('excursion_highpass', _combo('ButterworthHighpass', setup.hpf_hz, setup.hpf_order))
    if setup.shelf_gain_db < 0:
        add('bass_relief_shelf', {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': _shelf_freq(setup), 'gain': setup.shelf_gain_db, 'q': setup.shelf_q}})
    pair = setup.bi_amped and not setup.is_tweeter
    if pair:
        add('woofer_lowpass', _combo('LinkwitzRileyLowpass', setup.tweeter_hpf_hz, CROSSOVER_ORDER))
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', setup.tweeter_hpf_hz, CROSSOVER_ORDER)
    filters['distortion_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
    pipeline = [{'type': 'Filter', 'channels': [0] if pair or setup.is_tweeter else [0, 1],
                 'names': [*names, 'distortion_limiter']}]
    if pair:
        pipeline.append({'type': 'Filter', 'channels': [1],
                         'names': [*common, 'tweeter_highpass', 'distortion_limiter']})
    return {'filters': filters, 'pipeline': pipeline}


def _shelf_freq(setup):
    return setup.shelf_freq_hz or min(TOP_HZ, 2 * (setup.corner_hz or setup.bass_hz))


def lint_options(setup):
    """The options that ``dsp_linter.lint_dsp_config`` needs to check the protection of this setup."""
    options = {'speaker_mode': 'biamp' if setup.bi_amped or setup.is_tweeter else 'stereo'}
    if setup.is_tweeter or setup.bi_amped:
        options['tweeter_channels'] = [0] if setup.is_tweeter else [1]
    if setup.port_tuning_hz:
        options.update(ported_sub_channels=[0] if setup.bi_amped else [0, 1], port_tuning_hz=setup.port_tuning_hz)
    return options


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is list:
        return f"[{', '.join(map(_scalar, value))}]"
    return repr(value) if type(value) is float else str(value)


def render_camilladsp_yaml(setup, limiter_dbfs=None, trim_db=0.0):
    """``build_camilladsp_config`` as a checked CamillaDSP snippet."""
    config, lines = build_camilladsp_config(setup, limiter_dbfs, trim_db), ['filters:']
    for name, spec in config['filters'].items():
        lines += [f'  {name}:', f"    type: {spec['type']}", '    parameters:',
                  *(f'      {key}: {_scalar(value)}' for key, value in spec['parameters'].items())]
    lines.append('pipeline:')
    for step in config['pipeline']:
        role = 'tweeter' if setup.is_tweeter or step['channels'] == [1] else setup.driver_class
        lines += [f"  - type: {step['type']}", f"    channels: {_scalar(step['channels'])}  # {role}",
                  f"    names: {_scalar(step['names'])}"]
    text = '\n'.join(lines) + '\n'
    assert_cut_only((), None, None, text)
    return text


def _safe_settings(setup):
    def deficit(item):
        return max(0.0, setup.target_spl_db - ceiling_spl(item, setup.target_thd_pct))
    best, missing = setup, deficit(setup)
    for corner in HPF_STEPS[setup.driver_class]:
        if missing == 0 or 2 * corner > setup.probe_hz:
            break
        if corner > (setup.corner_hz or 0.0) and deficit(setup.with_corner(corner)) < missing:
            best = setup.with_corner(corner)
            missing = deficit(best)
    if missing > 0:                         # a cut on top, which is not counted in the ceiling
        cut = max(MAX_SHELF_CUT_DB, -float(math.ceil(missing)))
        best = dataclasses.replace(best, shelf_gain_db=min(best.shelf_gain_db, cut))
    clean = ceiling_spl(best, setup.target_thd_pct)
    wanted = _floor(clean + _distance_db(setup) - _amplifier_level(setup))
    low = LIMITS['limiter_dbfs'][0]
    ceiling = max(low, min(setup.limiter_dbfs, wanted))
    trim = max(MATH_LIMITS['trim_db'][0], wanted) if wanted < low else 0.0
    lint = lint_dsp_config(build_camilladsp_config(best, ceiling, trim), **lint_options(best))
    if lint['violations'] or lint['warnings']:
        raise DistortionCeilingError('camilladsp_yaml: the DSP linter does not accept these settings: '
                                     + ' '.join(map(str, (*lint['violations'], *lint['warnings']))), 'unsafe_config')
    return best, SafeSettings(
        best.corner_hz, CROSSOVER_ORDER if best.is_tweeter else best.hpf_order,
        _shelf_freq(best) if best.shelf_gain_db < 0 else None, best.shelf_gain_db, best.shelf_q, trim, ceiling,
        wanted >= low, clean, missing == 0, lint['verdict'], len(lint['violations']), len(lint['warnings']),
        render_camilladsp_yaml(best, ceiling, trim))


# ---- audit ---------------------------------------------------------------------------------------
def distortion_verdict(thd_pct, excursion_ratio, imd_pct, target_thd_pct=3.0):
    """PASS, WARN or FAIL of the THD, the excursion and the IMD, as a tuple in this order."""
    thd, ratio = _math(thd_pct, 'thd_pct'), _math(excursion_ratio, 'excursion_ratio')
    imd = _number(imd_pct, 'thd_pct', MATH_LIMITS, 'imd_pct')
    target = _one_of(target_thd_pct, 'target_thd_pct', THD_TARGETS)
    return ('FAIL' if thd > FAIL_THD_PCT else 'WARN' if thd > target else 'PASS',
            'FAIL' if ratio > FAIL_EXCURSION_RATIO else 'WARN' if ratio > WARN_EXCURSION_RATIO else 'PASS',
            'WARN' if imd > WARN_IMD_PCT else 'PASS')


def _advice(setup, ceilings, safe):
    texts = []
    if safe.highpass_hz != setup.corner_hz:
        texts.append(f'Set the high-pass to {safe.highpass_hz:g} Hz'
                     + (' and leave what is below it to a subwoofer.' if not setup.is_tweeter
                        and setup.driver_class != 'subwoofer' else '.'))
    if not safe.target_reached:
        texts.append(f'Also with these settings {setup.target_spl_db:g} dB is not clean: play at most '
                     f'{_floor(safe.clean_spl_db):.1f} dB, sit closer or use a larger driver.')
    texts.append(f'As it is, stay at or below {_floor(setup.target_spl_db + ceilings.headroom_margin_db):.1f} dB '
                 f'for {setup.target_thd_pct:g} % THD.')
    return tuple(texts)


def _judge(setup, point, ceilings, safe):
    advice = _advice(setup, ceilings, safe) if ceilings.headroom_margin_db < 0 else (
        f'Turn it down: {setup.target_spl_db:g} dB is within the THD target but leaves little reserve.',)
    thd, excursion, imd = distortion_verdict(point.thd_pct, point.excursion_ratio, point.imd_pct,
                                             setup.target_thd_pct)
    where = f'{setup.target_spl_db:g} dB at {setup.listening_distance_m:g} m'

    def finding(level, codes, category, text, extra=()):
        return Finding(dict(zip(SEVERITIES, codes))[level], category, level, text,
                       () if level == 'PASS' else (*extra, *advice))
    short = setup.target_spl_db - ceilings.amplifier_max_spl_db
    return (
        finding(thd, ('THD_OK', 'THD_ABOVE_TARGET', 'THD_SEVERE'), 'thd',
                f'{where} gives {point.thd_pct:.2f} % THD at {point.worst_hz:.0f} Hz, the target is '
                f'{setup.target_thd_pct:g} %.'),
        finding(excursion, ('EXCURSION_OK', 'EXCURSION_HIGH', 'EXCURSION_OVER_XMAX'), 'excursion',
                f'The cone moves {point.excursion_mm:.2f} mm at {point.excursion_hz:.0f} Hz, '
                f'{100 * point.excursion_ratio:.0f} % of its Xmax of {setup.xmax_mm:g} mm.'),
        finding(imd, ('IMD_OK', 'IMD_HIGH'), 'imd',
                f'The bass modulates a tone at {setup.probe_hz:g} Hz by {point.imd_pct:.2f} %, of which '
                f'{point.doppler_imd_pct:.2f} % is Doppler.'),
        Finding('AMPLIFIER_SHORT', 'amplifier', 'WARN', f'The amplifier ends {short:.1f} dB below the target.',
                (f'Play at most {_floor(ceilings.amplifier_max_spl_db):.1f} dB, or the amplifier clips.',))
        if short > 0 else
        Finding('AMPLIFIER_OK', 'amplifier', 'PASS', f'The amplifier can do {ceilings.amplifier_max_spl_db:.1f} dB.'),
        Finding('LIMITS_OK', 'limits', 'PASS', 'The limiter, the EQ and the high-passes are within the safe bounds.'))


def audit_distortion_ceiling(preset=None, **values):
    """Judge one driver and return a DistortionReport.

    The arguments are the fields of ``DistortionSetup``; they replace those of the ``preset``. None stands for a value
    that is not given. The status is the worst severity of all findings. Raises ValueError for invalid and for unsafe
    values.
    """
    fields = {field.name: field for field in dataclasses.fields(DistortionSetup)}
    for name in values:
        if name not in fields:
            raise DistortionCeilingError(f'{name}: is not a known argument', 'unknown_field')
    merged = dict(PRESETS[_choice(preset, 'preset', PRESETS)]) if preset is not None else {}
    merged.pop('description', None)
    merged.update({name: value for name, value in values.items() if value is not None})
    for name, field in fields.items():
        if name not in merged and field.default is dataclasses.MISSING:
            raise DistortionCeilingError(f'{name}: is required without a preset', 'missing_field')
    setup = DistortionSetup(**merged)
    point, ceilings = operating_point(setup), _ceilings(setup)
    best, safe = _safe_settings(setup)
    # Without any high-pass in use or needed, the relief shows the first usual one.
    corner = best.corner_hz or HPF_STEPS[setup.driver_class][0]
    return DistortionReport(preset, setup, point, ceilings, highpass_relief(setup, corner), _knee_hz(setup),
                            _curve(setup), safe, _judge(setup, point, ceilings, safe))


def list_presets():
    """The values of all presets by name, as a copy. Those that start with ``unsafe_`` are refused by the audit."""
    return copy.deepcopy(PRESETS)


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<34} {values['description']}" for name, values in PRESETS.items())])


def _hz(value):
    return 'none' if value is None else f'{value:g} Hz'


def _report_text(report):
    inputs, point, tops = report['inputs'], report['operating_point'], report['ceilings']
    relief, safe = report['highpass_relief'], report['safe_settings']
    corner = inputs['tweeter_hpf_hz'] if inputs['driver_class'] == 'tweeter' else inputs['hpf_hz']
    knee = 'nowhere' if report['knee_hz'] is None else f"{report['knee_hz']:.0f} Hz"
    ceilings = ', '.join(f"{tops[f'spl_{item}pct_db']:.1f} dB ({item} %)" for item in (1, 3, 10))
    lines = [f"Distortion ceiling: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Driver             {inputs['driver_class']}, Sd {inputs['sd_cm2']:g} cm2, Xmax "
             f"{inputs['xmax_mm']:g} mm, high-pass {_hz(corner)}",
             f"  Target             {inputs['target_spl_db']:g} dB at {inputs['listening_distance_m']:g} m, "
             f"{inputs['target_thd_pct']:g} % THD, lowest tone {inputs['bass_hz']:g} Hz",
             f"  Excursion          {point['excursion_mm']:.2f} mm at {point['excursion_hz']:.0f} Hz, X/Xmax "
             f"{point['excursion_ratio']:.2f}",
             f"  Harmonics          H2 {point['h2_pct']:.2f} %, H3 {point['h3_pct']:.2f} %, THD "
             f"{point['thd_pct']:.2f} % at {point['worst_hz']:.0f} Hz, SINAD {point['sinad_db']:.1f} dB",
             f"  IMD                {point['imd_pct']:.2f} % at {inputs['probe_hz']:g} Hz (amplitude "
             f"{point['amplitude_imd_pct']:.2f} %, Doppler {point['doppler_imd_pct']:.2f} %)",
             f"  Clean from         {knee} at the target SPL",
             f'  Ceilings           {ceilings}',
             f"  Headroom           {tops['headroom_margin_db']:+.1f} dB to {inputs['target_thd_pct']:g} % THD, "
             f"amplifier up to {tops['amplifier_max_spl_db']:.1f} dB",
             f"  High-pass relief   {_hz(relief['before_hz'])} -> {_hz(relief['after_hz'])}: X/Xmax "
             f"{relief['excursion_ratio_before']:.2f} -> {relief['excursion_ratio_after']:.2f}, IMD "
             f"{relief['imd_pct_before']:.2f} -> {relief['imd_pct_after']:.2f} %",
             f"                     Doppler {relief['doppler_imd_pct_before']:.2f} -> "
             f"{relief['doppler_imd_pct_after']:.2f} %, clean SPL {relief['ceiling_gain_db']:+.1f} dB",
             f"  Safe settings      high-pass {_hz(safe['highpass_hz'])}, shelf {safe['shelf_gain_db']:g} dB, trim "
             f"{safe['trim_db']:g} dB, limiter {safe['limiter_dbfs']:.1f} dBFS",
             f"  DSP linter         {safe['lint_violations']} violations, {safe['lint_warnings']} warnings",
             '  Tone Hz   X/Xmax    THD %  ceiling dB']
    lines += [f"  {item['freq_hz']:<7g} {item['excursion_ratio']:>8.3f} {item['thd_pct']:>8.2f} "
              f"{item['ceiling_spl_db']:>11.1f}" for item in report['curve']]
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Recommendations:', report['recommendations']), ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    lines += ['CamillaDSP snippet with the safe settings (cut-only, not applied):',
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
    'driver_class': ', '.join(DRIVER_CLASSES), 'sd_cm2': 'effective cone area', 'xmax_mm': 'linear excursion, one way',
    'sensitivity_db_1w1m': 'sensitivity at 1 W and 1 m, 70 to 120', 'amp_power_w': 'power of a full-scale sine',
    'knee_spl_db_1m': 'SPL at 1 m where the motor alone gives 1 %% THD, 70 to 140',
    'target_spl_db': 'wanted SPL at the listening distance, 50 to 130',
    'listening_distance_m': 'distance, 0.25 to 30 (default 2)', 'target_thd_pct': '1, 3 or 10 (default 3)',
    'bass_hz': 'lowest tone of the music for this driver (default 40)',
    'probe_hz': 'tone that the bass modulates (default 1000)', 'horn_gain_db': 'gain of a horn, 0 to 20 (default 0)',
    'hpf_hz': 'high-pass of the woofer, 20 to 500; 0 for none', 'hpf_order': '2 or 4 (default 4)',
    'tweeter_hpf_hz': 'high-pass of the tweeter, at least 800', 'port_tuning_hz': 'tuning of a ported box',
    'subsonic_hpf_hz': 'subsonic high-pass, at least 18 and 0.7 * tuning',
    'shelf_gain_db': 'low shelf, 0 or less (default 0)', 'shelf_freq_hz': 'low shelf (default twice the high-pass)',
    'shelf_q': 'low shelf, at most 0.7071 (default)', 'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1 (default -1)'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.thd_imd_distortion_ceiling_engine', allow_abbrev=False,
        description='Calculate the distortion of a loudspeaker and how loud it stays clean. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid or unsafe values or wrong '
               'arguments.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    which.add_argument('--all', action='store_true', help='audit every preset; the unsafe ones are listed as refused')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    for name, text in _HELP.items():
        number = name != 'driver_class'
        parser.add_argument('--' + name.replace('_', '-'), dest=name, type=float if number else str,
                            metavar='N' if number else 'NAME', help=text)
    parser.add_argument('--bi-amped', dest='bi_amped', action=argparse.BooleanOptionalAction, default=None,
                        help='woofer and tweeter have their own amplifiers')
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _run_all(options, as_json):
    reports, refused = [], []
    for name in PRESETS:
        try:
            reports.append(audit_distortion_ceiling(name, **options).to_dict())
        except DistortionCeilingError as error:
            if name not in UNSAFE_PRESETS:
                raise
            refused.append({'preset': name, **error_payload(error)})
    status = _worst(item['status'] for item in reports)
    if as_json:
        text = json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                           'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports,
                           'refused': refused}, indent=2, allow_nan=False)
    else:
        text = '\n'.join(['\n\n'.join(map(_report_text, reports)), '', 'Summary:',
                          *(f"  {item['status']}     {item['preset']:<34} THD "
                            f"{item['operating_point']['thd_pct']:>5.2f} %  IMD "
                            f"{item['operating_point']['imd_pct']:>5.2f} %  headroom "
                            f"{item['ceilings']['headroom_margin_db']:>+5.1f} dB" for item in reports),
                          *(f"  REFUSED  {item['preset']:<34} {item['message']}" for item in refused)])
    _emit(text)
    return 1 if status == 'FAIL' else 0


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid or unsafe values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing, every = (options.pop(name) for name in ('json', 'list_presets', 'all'))
    if listing:
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        if every:
            del options['preset']
            return _run_all(options, as_json)
        report = audit_distortion_ceiling(**options).to_dict()
    except DistortionCeilingError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
