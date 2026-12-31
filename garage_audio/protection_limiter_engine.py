"""Limiter, trim and high-pass that keep a driver inside its thermal and mechanical limits (stdlib only).

``design_protection_limiter(...)`` takes a ``DriverProtectionSetup``, a dict or a ``preset``, with single fields as
keywords, and returns a frozen ``ProtectionLimiterReport``; ``to_dict()`` is plain JSON. The parts are also there on
their own: ``frequency_grid``, ``hpf_magnitude``, ``static_displacement_mm``, ``displacement_transfer``,
``excursion_mm``, ``thermal_ceiling_dbfs``, ``build_camilladsp_config``, ``render_camilladsp_yaml``,
``assert_cut_only``, ``load_setup`` and ``list_presets``.

Every invalid value raises ``ProtectionLimiterError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Voltage, for a sine (0 dBFS is a sine of ``dac_max_vrms``):

* v_thermal = sqrt(pe_rms_w * z_nom_ohm), v_amp_clip = sqrt(amp_rated_watts * z_nom_ohm), v_safe is the smaller one.
* v_full_scale = dac_max_vrms * 10^(amp_gain_db / 20) and thermal_ceiling_dbfs = 20 log10(v_safe / v_full_scale).

Excursion, one-way peak, from the electromechanical model of Thiele and Small without voice-coil inductance:

* Cms = Vas / (rho c^2 Sd^2). At 0 Hz in free air x0 = V_peak Bl Cms / Re = V_peak sqrt(Cms / (ws Qes Re)). Only Qts is
  known, so Qes = Qts is used. Qes is never smaller, so this never gives too little excursion.
* X / x0 = 1 / ((s/ws)^2 + (s/ws)/Qts + 1 + B(s)), with the spring of the box B(s):
  open baffle 0; sealed alpha = Vas / Vb; ported alpha s^2 / (s^2 + s wb/QL + wb^2) with QL = 7 for the losses.
* So sealed is a second-order low-pass at fc = fs sqrt(1 + alpha) with Qtc = Qts sqrt(1 + alpha) and x0 / (1 + alpha).
  Ported has its minimum near fb, and well below fb the box does not hold the cone at all.
* The sweep has 12 points per octave from 15 Hz, and 200 Hz as its last point.

The order of the chain is high-pass, trim, limiter. A limiter holds back only what is above its ceiling, so:

* The level behind it is min(limiter, trim * |H_hpf(f)|) and not the sum of trim and limiter: a trim does not lower what
  a loud signal reaches, unless it is below the ceiling itself. ``max_excursion_mm`` uses this level, for a signal
  that can be 0 dBFS at every frequency.
* ``excursion_ceiling_dbfs`` is the drive level that keeps x(f) with |H_hpf| up to Xmax. A limiter alone at that level
  is not always enough, because loud bass that the high-pass has lowered to just the ceiling passes unchanged. The
  design tests that, and sets the trim to the required ceiling where it matters. The limiter then only backs it up.

Design:

* required = min(thermal ceiling, excursion ceiling, -0.1 dBFS). The limiter is required, rounded down to 0.1 dB, from
  -12.0 to -0.1 dBFS.
* Where -12 dBFS or a limiter alone is not enough, the trim is required, rounded down to 0.1 dB.
  ``recommended_amp_gain_reduction_db`` is how far the amplifier has to go down for a ceiling of -12 dBFS.
* A high-pass that is missing or unsafe is judged as stated, and the emitted chain has the recommended one instead. The
  excursion ceiling then holds for both.

Judgements. With ``limiter_dbfs`` this limiter and ``digital_trim_db`` are judged, otherwise the recommended ones:

* FAIL: a limiter outside -12.0 to -0.1 dBFS; a ported box without a high-pass of at least second order at 0.75 fb or
  above; a tweeter without one at 800 Hz or above; a play cap above 240 min; more voltage than v_thermal; more excursion
  than Xmax or Xmech.
* WARN: at most 1.5 dB left to Xmax; more voltage than the amplifier has; a required ceiling below -12 dBFS; a trim
  that is needed for another reason.

Read-only: only the file of ``--input`` is read. Nothing here opens a device or a network connection, plays or applies a
setting. The values are taken as stated.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import re
import stat
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'protection_limiter_design'

AIR_DENSITY, SPEED_OF_SOUND = 1.204, 343.0  # dry air at 20 C, in kg/m^3 and m/s
PORT_QL = 7.0
SWEEP_HZ, POINTS_PER_OCTAVE = (15.0, 200.0), 12

ROLES = ('subwoofer', 'woofer', 'fullrange', 'tweeter')
ENCLOSURES = ('sealed', 'ported', 'open_baffle')
HPF_TYPES, HPF_ORDERS = ('butterworth', 'linkwitz_riley'), (1, 2, 4)
# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'pe_rms_w': (0.01, 20000.0, 'W'), 're_ohm': (0.1, 100.0, 'ohm'), 'z_nom_ohm': (0.1, 200.0, 'ohm'),
    'xmax_mm': (0.01, 200.0, 'mm'), 'xmech_mm': (0.01, 400.0, 'mm'), 'sd_cm2': (0.1, 10000.0, 'cm^2'),
    'fs_hz': (1.0, 20000.0, 'Hz'), 'qts': (0.01, 20.0, ''), 'vas_l': (1e-5, 20000.0, 'l'),
    'vb_l': (1e-4, 100000.0, 'l'), 'fb_hz': (5.0, 200.0, 'Hz'), 'dac_max_vrms': (0.001, 50.0, 'V'),
    'amp_gain_db': (0.0, 60.0, 'dB'), 'amp_rated_watts': (0.01, 50000.0, 'W'), 'digital_trim_db': (-120.0, 0.0, 'dB'),
    'limiter_dbfs': (-120.0, 60.0, 'dBFS'), 'hpf_hz': (1.0, 20000.0, 'Hz'),
    'play_cap_minutes': (0.001, 100000.0, 'min')}
MATH_LIMITS = {'freq_hz': (0.001, 1e6, 'Hz'), 'v_rms': (0.0, 1e6, 'V')}
LIMITER_DBFS = (-12.0, -0.1)
PLAY_CAP_MIN = 240.0
PORT_HPF_SHARE, PORT_HPF_ADVISED_SHARE, SUBSONIC_FLOOR_HZ = 0.75, 0.80, 18.0
TWEETER_HPF_HZ, TWEETER_HPF_ADVISED_HZ = 800.0, 2000.0
NEAR_XMAX_DB = 1.5
XMECH_FACTOR = 1.25
TOLERANCE = 1e-9
SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
MAX_INPUT_BYTES, MAX_INPUT_DEPTH, MAX_NAME = 256 * 1024, 16, 80
SEVERITIES = ('PASS', 'WARN', 'FAIL')

_SUB_12 = {'role': 'subwoofer', 'pe_rms_w': 400.0, 're_ohm': 3.4, 'z_nom_ohm': 4.0, 'xmax_mm': 14.0, 'xmech_mm': 22.0,
           'sd_cm2': 480.0, 'fs_hz': 26.0, 'qts': 0.38, 'vas_l': 75.0}
_TWEETER = {'role': 'tweeter', 'pe_rms_w': 25.0, 're_ohm': 5.2, 'z_nom_ohm': 6.0, 'xmax_mm': 0.5, 'sd_cm2': 7.0,
            'fs_hz': 900.0, 'qts': 0.8, 'vas_l': 0.01, 'enclosure_type': 'sealed', 'vb_l': 0.05}
PRESETS = {
    'ported-12in-garage-sub': {
        **_SUB_12, 'description': '12 inch ported subwoofer, fb 32 Hz, with a BW4 subsonic filter at 26 Hz',
        'name': '12 inch ported garage subwoofer', 'enclosure_type': 'ported', 'vb_l': 70.0, 'fb_hz': 32.0,
        'dac_max_vrms': 2.0, 'amp_gain_db': 23.0, 'amp_rated_watts': 150.0, 'hpf_hz': 26.0, 'hpf_order': 4},
    'sealed-10in-workbench-sub': {
        'description': 'compact sealed 10 inch subwoofer with excursion and heat well inside the limits',
        'name': '10 inch sealed workbench subwoofer', 'role': 'subwoofer', 'pe_rms_w': 300.0, 're_ohm': 3.4,
        'z_nom_ohm': 4.0, 'xmax_mm': 13.0, 'xmech_mm': 20.0, 'sd_cm2': 330.0, 'fs_hz': 28.0, 'qts': 0.45,
        'vas_l': 35.0, 'enclosure_type': 'sealed', 'vb_l': 20.0, 'dac_max_vrms': 2.0, 'amp_gain_db': 21.0,
        'amp_rated_watts': 100.0},
    'biamp-dome-tweeter-safe': {
        **_TWEETER, 'description': '1 inch dome tweeter with an LR4 high-pass at 2200 Hz and a thermal limiter',
        'name': '1 inch dome tweeter', 'dac_max_vrms': 2.0, 'amp_gain_db': 20.0, 'amp_rated_watts': 50.0,
        'hpf_hz': 2200.0, 'hpf_order': 4, 'hpf_type': 'linkwitz_riley'},
    'overpowered-amp-needs-trim': {
        'description': '800 W PA amplifier on a 250 W woofer: trim and amplifier knob, besides a limiter at -12 dBFS',
        'name': '12 inch PA woofer', 'role': 'woofer', 'pe_rms_w': 250.0, 're_ohm': 5.6, 'z_nom_ohm': 8.0,
        'xmax_mm': 8.0, 'xmech_mm': 14.0, 'sd_cm2': 530.0, 'fs_hz': 45.0, 'qts': 0.35, 'vas_l': 80.0,
        'enclosure_type': 'sealed', 'vb_l': 40.0, 'dac_max_vrms': 8.0, 'amp_gain_db': 32.0, 'amp_rated_watts': 800.0,
        'hpf_hz': 45.0, 'hpf_order': 4},
    'low-tuned-sub-near-xmax': {
        **_SUB_12, 'description': 'low-tuned ported subwoofer within 1.5 dB of Xmax just below its tuning',
        'name': '12 inch low-tuned subwoofer', 'enclosure_type': 'ported', 'vb_l': 110.0, 'fb_hz': 23.0,
        'dac_max_vrms': 2.0, 'amp_gain_db': 25.0, 'amp_rated_watts': 300.0, 'limiter_dbfs': -2.0, 'hpf_hz': 20.7,
        'hpf_order': 4},
    'unprotected-ported-sub': {
        **_SUB_12, 'description': 'ported subwoofer without a subsonic high-pass: beyond Xmech below the tuning',
        'name': '12 inch ported subwoofer without a high-pass', 'enclosure_type': 'ported', 'vb_l': 70.0,
        'fb_hz': 32.0, 'dac_max_vrms': 2.0, 'amp_gain_db': 26.0, 'amp_rated_watts': 400.0, 'limiter_dbfs': -1.0},
    'unprotected-tweeter-500hz': {
        **_TWEETER, 'description': 'bi-amp tweeter with a high-pass at only 500 Hz',
        'name': '1 inch dome tweeter with a low high-pass', 'dac_max_vrms': 2.0, 'amp_gain_db': 20.0,
        'amp_rated_watts': 50.0, 'hpf_hz': 500.0, 'hpf_order': 4, 'hpf_type': 'linkwitz_riley'},
    'unsafe-limiter-and-playcap': {
        'description': 'limiter at 0 dBFS and a play cap of 300 min',
        'name': '10 inch sealed subwoofer without margins', 'role': 'subwoofer', 'pe_rms_w': 300.0, 're_ohm': 3.4,
        'z_nom_ohm': 4.0, 'xmax_mm': 13.0, 'xmech_mm': 20.0, 'sd_cm2': 330.0, 'fs_hz': 28.0, 'qts': 0.45,
        'vas_l': 35.0, 'enclosure_type': 'sealed', 'vb_l': 20.0, 'dac_max_vrms': 2.0, 'amp_gain_db': 20.0,
        'amp_rated_watts': 150.0, 'limiter_dbfs': 0.0, 'play_cap_minutes': 300.0}}

ASSUMPTIONS = (
    'Levels are those of sines. A strongly clipped or compressed signal at the same ceiling heats up to twice as much.',
    'The excursion model is linear, without voice-coil inductance and with Qes = Qts. Data sheet values vary.',
    'The excursion is judged from 15 to 200 Hz only. That of a tweeter near its crossover is not covered.',
    'attack_ms and release_ms are for a compressor or an amplifier with a limiter. The Limiter of CamillaDSP clips at '
    'once and has no such settings.',
    'The amplifier gain is the one stated. Every change of a gain knob or an input sensitivity needs a new design.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is a calculation from stated values and '
               'not a measurement. Check the chain and its devices before you load it, and start with the volume down.')


class ProtectionLimiterError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a ProtectionLimiterError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, limits=None, label=None):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = limits or LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        raise ProtectionLimiterError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise ProtectionLimiterError(f"{name}: must be one of {', '.join(allowed)}")
    return value


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A value as JSON types, with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _floor(value):
    """Down to 0.1 dB: a rounded level is never louder than the exact one."""
    return math.floor(_tidy(value * 10)) / 10 + 0.0


def _db(ratio):
    return 20 * math.log10(ratio)


def _factor(level_db):
    return 10 ** (level_db / 20)


def _worst(levels):
    return max(levels, key=SEVERITIES.index, default='PASS')


# ---- setup ---------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class DriverProtectionSetup:
    """One driver, its box, its signal chain and its session. Checked and completed on creation."""

    name: str
    role: str
    pe_rms_w: float
    re_ohm: float
    z_nom_ohm: float
    xmax_mm: float
    sd_cm2: float
    fs_hz: float
    qts: float
    vas_l: float
    enclosure_type: str
    dac_max_vrms: float
    amp_gain_db: float
    amp_rated_watts: float
    vb_l: Optional[float] = None
    fb_hz: Optional[float] = None
    xmech_mm: Optional[float] = None        # 1.25 * xmax_mm
    digital_trim_db: float = 0.0
    limiter_dbfs: Optional[float] = None
    hpf_hz: Optional[float] = None
    hpf_order: Optional[int] = None         # 4 with a high-pass
    hpf_type: Optional[str] = None          # linkwitz_riley for a tweeter of order 4, else butterworth
    play_cap_minutes: float = 180.0

    def __post_init__(self):
        def put(field, value):
            object.__setattr__(self, field, value)

        if type(self.name) is not str or not 0 < len(self.name.strip()) <= len(self.name) <= MAX_NAME \
                or not self.name.isprintable():
            raise ProtectionLimiterError(f'name: must be a printable text of 1 to {MAX_NAME} characters')
        _choice(self.role, 'role', ROLES)
        _choice(self.enclosure_type, 'enclosure_type', ENCLOSURES)
        optional = {'vb_l', 'fb_hz', 'xmech_mm', 'limiter_dbfs', 'hpf_hz'}
        for field in LIMITS:
            value = getattr(self, field)
            if value is not None or field not in optional:
                put(field, _number(value, field))
        if self.vb_l is None and self.enclosure_type != 'open_baffle':
            raise ProtectionLimiterError(f'vb_l: is required for a {self.enclosure_type} box', 'missing_field')
        if self.enclosure_type == 'ported':
            if self.fb_hz is None:
                raise ProtectionLimiterError('fb_hz: is required for a ported box', 'missing_field')
        elif self.fb_hz is not None:
            raise ProtectionLimiterError('fb_hz: is only for a ported box')
        if self.xmech_mm is None:
            put('xmech_mm', XMECH_FACTOR * self.xmax_mm)
        elif self.xmech_mm < self.xmax_mm:
            raise ProtectionLimiterError('xmech_mm: must be at least xmax_mm')
        self._complete_hpf(put)

    def _complete_hpf(self, put):
        if self.hpf_order is not None and (type(self.hpf_order) is not int or self.hpf_order not in HPF_ORDERS):
            raise ProtectionLimiterError('hpf_order: must be 1, 2 or 4')
        if self.hpf_type is not None:
            _choice(self.hpf_type, 'hpf_type', HPF_TYPES)
        if self.hpf_hz is None:             # without a high-pass its other fields mean nothing
            put('hpf_order', None)
            put('hpf_type', None)
            return
        if self.hpf_order is None:
            put('hpf_order', 4)
        if self.hpf_type is None:
            put('hpf_type', 'linkwitz_riley' if self.role == 'tweeter' and self.hpf_order == 4 else 'butterworth')
        if self.hpf_type == 'linkwitz_riley' and self.hpf_order != 4:
            raise ProtectionLimiterError('hpf_order: must be 4 for linkwitz_riley')

    @property
    def hpf(self):
        """The stated high-pass or None."""
        return None if self.hpf_hz is None else HighPass(self.hpf_hz, self.hpf_order, self.hpf_type)

    def to_dict(self):
        """The setup as plain JSON, not rounded."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class HighPass:
    """A high-pass filter."""

    freq_hz: float
    order: int = 4
    kind: str = 'butterworth'

    def magnitude(self, freq_hz):
        """Its gain as a factor."""
        return hpf_magnitude(freq_hz, self.freq_hz, self.order, self.kind)


_FIELDS = {field.name: field for field in dataclasses.fields(DriverProtectionSetup)}


def setup_from_dict(values):
    """A DriverProtectionSetup of a dict. None stands for a value that is not given."""
    if not isinstance(values, dict):
        raise ProtectionLimiterError('setup: must be an object with the fields of one driver')
    for name in values:
        if name not in _FIELDS:
            raise ProtectionLimiterError(f'{str(name)[:MAX_NAME]!r}: is not a known field', 'unknown_field')
    stated = {name: value for name, value in values.items() if value is not None}
    for name, field in _FIELDS.items():
        if name not in stated and field.default is dataclasses.MISSING:
            raise ProtectionLimiterError(f'{name}: is required', 'missing_field')
    return DriverProtectionSetup(**stated)


def preset_setup(name):
    """The DriverProtectionSetup of a preset."""
    values = dict(PRESETS[_choice(name, 'preset', PRESETS)])
    del values['description']
    return DriverProtectionSetup(**values)


def list_presets():
    """The values of all presets by name, as a copy."""
    return {name: copy.deepcopy(values) for name, values in PRESETS.items()}


def _as_setup(setup):
    return setup if isinstance(setup, DriverProtectionSetup) else setup_from_dict(setup)


# ---- high-pass -----------------------------------------------------------------------------------
def hpf_magnitude(freq_hz, corner_hz, order=4, kind='butterworth'):
    """The gain of a high-pass as a factor: 1 far above the corner, Butterworth -3 dB and LR4 -6 dB at it."""
    freq = _number(freq_hz, 'freq_hz', MATH_LIMITS['freq_hz'])
    corner = _number(corner_hz, 'hpf_hz')
    _choice(kind, 'hpf_type', HPF_TYPES)
    if type(order) is not int or order not in HPF_ORDERS or kind == 'linkwitz_riley' and order != 4:
        raise ProtectionLimiterError('hpf_order: must be 1, 2 or 4, and 4 for linkwitz_riley')
    ratio = corner / freq
    return 1 / (1 + ratio ** 4) if kind == 'linkwitz_riley' else 1 / math.sqrt(1 + ratio ** (2 * order))


# ---- excursion -----------------------------------------------------------------------------------
def frequency_grid():
    """The frequencies of the sweep: 12 per octave from 15 Hz, and 200 Hz."""
    low, high = SWEEP_HZ
    steps = math.floor(math.log2(high / low) * POINTS_PER_OCTAVE)
    return tuple(low * 2 ** (step / POINTS_PER_OCTAVE) for step in range(steps + 1)) + (high,)


def static_displacement_mm(setup, v_rms):
    """The displacement in free air towards 0 Hz, for the peak of a sine of ``v_rms``."""
    setup = _as_setup(setup)
    volts = _number(v_rms, 'v_rms', MATH_LIMITS['v_rms'])
    area = setup.sd_cm2 * 1e-4
    compliance = setup.vas_l * 1e-3 / (AIR_DENSITY * SPEED_OF_SOUND ** 2 * area ** 2)
    per_volt = math.sqrt(compliance / (2 * math.pi * setup.fs_hz * setup.qts * setup.re_ohm))
    return math.sqrt(2) * volts * per_volt * 1000


def displacement_transfer(setup, freq_hz):
    """The complex displacement over the static one in free air, without the high-pass."""
    setup = _as_setup(setup)
    freq = _number(freq_hz, 'freq_hz', MATH_LIMITS['freq_hz'])
    s = 1j * freq / setup.fs_hz
    total = s * s + s / setup.qts + 1
    if setup.enclosure_type != 'open_baffle':
        spring = setup.vas_l / setup.vb_l
        if setup.enclosure_type == 'ported':
            p = 1j * freq / setup.fb_hz
            spring *= p * p / (p * p + p / PORT_QL + 1)
        total += spring
    return 1 / total


def excursion_mm(setup, freq_hz, v_rms, hpf=None):
    """The one-way peak excursion for a sine of ``v_rms`` ahead of the ``hpf``, a HighPass or None."""
    setup = _as_setup(setup)
    through = 1.0 if hpf is None else hpf.magnitude(freq_hz)
    return static_displacement_mm(setup, v_rms) * abs(displacement_transfer(setup, freq_hz)) * through


def _sweep(setup, v_full_scale, hpf, limiter_dbfs, trim_db):
    """((frequency, excursion), ...) behind the limiter, for a signal of 0 dBFS at every frequency."""
    ceiling, trim = _factor(limiter_dbfs), _factor(trim_db)
    static = static_displacement_mm(setup, v_full_scale)
    return tuple((freq, static * abs(displacement_transfer(setup, freq))
                  * min(ceiling, trim * (1.0 if hpf is None else hpf.magnitude(freq))))
                 for freq in frequency_grid())


def _peak(sweep):
    return max(sweep, key=lambda point: point[1])


# ---- voltage -------------------------------------------------------------------------------------
def thermal_ceiling_dbfs(pe_rms_w, z_nom_ohm, amp_rated_watts, dac_max_vrms, amp_gain_db):
    """The level at which a sine reaches the rated power of the driver or of the amplifier, the smaller one."""
    ohm = _number(z_nom_ohm, 'z_nom_ohm')
    safe = math.sqrt(min(_number(pe_rms_w, 'pe_rms_w'), _number(amp_rated_watts, 'amp_rated_watts')) * ohm)
    return _db(safe / full_scale_voltage(dac_max_vrms, amp_gain_db))


def full_scale_voltage(dac_max_vrms, amp_gain_db):
    """The voltage at the driver for 0 dBFS, if the amplifier had it."""
    return _number(dac_max_vrms, 'dac_max_vrms') * _factor(_number(amp_gain_db, 'amp_gain_db'))


# ---- cut-only invariant --------------------------------------------------------------------------
_YAML_KEY = r'''(?<![\w-])["']?{}["']?[^\S\n]*:[^\S\n]*([^\s,}}\]#]*)'''
_YAML_TYPES = ('Filter', 'Gain', 'Limiter', 'BiquadCombo', 'ButterworthHighpass', 'LinkwitzRileyHighpass', 'Stdin',
               'Stdout')


def _yaml_values(text, key):
    return [value.strip('"\'') for value in re.findall(_YAML_KEY.format(key), text)]


def _yaml_number(text, name, limits, label):
    try:
        value = float(text)
    except ValueError:
        value = None
    return _number(value, name, limits, label)


def _limiter_ceiling(value, label='limiter_dbfs'):
    return _number(value, 'limiter_dbfs', (*LIMITER_DBFS, 'dBFS'), label)


def _assert_yaml(text):
    label = 'camilladsp_yaml'
    if type(text) is not str:
        raise ProtectionLimiterError(f'{label}: must be a text')
    # Comments count for what is forbidden, but not for the limiter that has to be there.
    live = '\n'.join(re.sub(r'(^|\s)#.*', '', line) for line in text.splitlines())
    for value in _yaml_values(text, 'gain'):
        _yaml_number(value, 'digital_trim_db', None, f'{label} gain')
    for value in _yaml_values(text, 'clip_limit'):
        _yaml_number(value, 'limiter_dbfs', (*LIMITER_DBFS, 'dBFS'), f'{label} clip_limit')
    if any(value.lower() != 'db' for value in _yaml_values(text, 'scale')):
        raise ProtectionLimiterError(f'{label} scale: must be dB, as a linear gain can boost below 0 as well')
    for value in _yaml_values(text, 'type'):
        _choice(value, f'{label} type', _YAML_TYPES)
    if not 0 < _yaml_values(live, 'type').count('Limiter') == len(_yaml_values(live, 'clip_limit')):
        raise ProtectionLimiterError(f'{label}: needs a Limiter, and a clip_limit for each one')
    limiters = set(re.findall(r'^\s*([\w-]+):\s*\n\s+type: Limiter\s*$', live, re.MULTILINE))
    steps = re.findall(r'\bnames: \[([^\]\n]*)\]', live)
    if not steps or any(step.split(',')[-1].strip() not in limiters for step in steps):
        raise ProtectionLimiterError(f'{label}: the last name of every pipeline step must be a Limiter')


def assert_cut_only(digital_trim_db=0.0, limiter_dbfs=None, camilladsp_yaml=None):
    """True if nothing boosts and the limiter is from -12.0 to -0.1 dBFS; raises otherwise.

    ``camilladsp_yaml`` is a text as ``render_camilladsp_yaml`` writes it. This is a strict scan of its gains, clip
    limits, filter types and the order of the pipeline and no YAML parser: what it does not know is refused.
    """
    _number(digital_trim_db, 'digital_trim_db')
    if limiter_dbfs is not None:
        _limiter_ceiling(limiter_dbfs)
    if camilladsp_yaml is not None:
        _assert_yaml(camilladsp_yaml)
    return True


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(limiter_dbfs, digital_trim_db=0.0, hpf=None, channels=1):
    """A complete cut-only configuration as a dict: ``hpf`` (a HighPass or None), trim if below 0, and the limiter."""
    ceiling, trim = _limiter_ceiling(limiter_dbfs), _number(digital_trim_db, 'digital_trim_db')
    if hpf is not None and not isinstance(hpf, HighPass):
        raise ProtectionLimiterError('hpf: must be a HighPass or None')
    if type(channels) is not int or channels not in (1, 2):
        raise ProtectionLimiterError('channels: must be 1 or 2')
    filters = {}
    if hpf is not None:
        hpf.magnitude(1000.0)               # checks its fields
        kind = 'LinkwitzRileyHighpass' if hpf.kind == 'linkwitz_riley' else 'ButterworthHighpass'
        filters['protection_highpass'] = {
            'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': float(hpf.freq_hz), 'order': hpf.order}}
    if trim < 0:
        filters['protection_trim'] = {'type': 'Gain', 'parameters': {'gain': trim, 'scale': 'dB'}}
    filters['protection_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {'type': 'Stdin', 'channels': channels, 'format': 'S32_LE'},
                        'playback': {'type': 'Stdout', 'channels': channels, 'format': 'S32_LE'}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': list(range(channels)), 'names': list(filters)}]}


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
    lines = []
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f"{' ' * indent}{key}:", *_yaml_lines(item, indent + 2)]
        else:
            lines.append(f"{' ' * indent}{key}: {_yaml_scalar(item)}")
    return lines


def render_camilladsp_yaml(config):
    """The checked YAML text of a configuration of ``build_camilladsp_config``."""
    lines = []
    for section in ('devices', 'filters'):
        lines += [f'{section}:', *_yaml_lines(config[section], 2)]
    lines.append('pipeline:')
    for step in config['pipeline']:
        first, *rest = _yaml_lines(step, 4)
        lines += ['  - ' + first.lstrip(), *rest]
    text = '\n'.join(lines) + '\n'
    assert_cut_only(camilladsp_yaml=text)
    return text


def lint_config(setup, config):
    """The report of the DSP linter with the role of this driver."""
    setup = _as_setup(setup)
    channels = list(range(config['devices']['playback']['channels']))
    options = {}
    if setup.role == 'tweeter':             # its floor of 800 Hz is far above every port
        options = {'tweeter_channels': channels}
    elif setup.enclosure_type == 'ported':
        options = {'ported_sub_channels': channels, 'port_tuning_hz': setup.fb_hz}
    return lint_dsp_config(config, max_gain_db=0.0, **options)


# ---- high-pass rules -----------------------------------------------------------------------------
def recommend_highpass(setup):
    """The recommended protective HighPass. It is required for a ported box and a tweeter, and optional for others."""
    setup = _as_setup(setup)
    if setup.role == 'tweeter':
        # The floor is only the least that is accepted, and below the resonance of many domes: no advice.
        safe = setup.hpf_hz is not None and setup.hpf_hz >= TWEETER_HPF_HZ
        return HighPass(setup.hpf_hz if safe else TWEETER_HPF_ADVISED_HZ, 4, 'linkwitz_riley')
    if setup.enclosure_type == 'ported':
        return HighPass(max(SUBSONIC_FLOOR_HZ, round(PORT_HPF_ADVISED_SHARE * setup.fb_hz, 1)))
    share = 0.8 if setup.enclosure_type == 'open_baffle' else 0.5
    return HighPass(max(SUBSONIC_FLOOR_HZ, round(share * setup.fs_hz, 1)))


def _hpf_findings(setup):
    found, hpf = [], setup.hpf
    state = ('no high-pass' if hpf is None
             else f'a high-pass of {6 * hpf.order} dB/octave at {hpf.freq_hz:g} Hz')

    def add(code, floor, subject, why):
        if hpf is None or hpf.order < 2 or hpf.freq_hz < floor - TOLERANCE:
            advised = recommend_highpass(setup)
            name = 'Linkwitz-Riley' if advised.kind == 'linkwitz_riley' else 'Butterworth'
            found.append(Finding(
                code, 'FAIL', f'{subject} has {state}; it needs at least {floor:g} Hz and 12 dB/octave. {why}',
                f'Set a {name} high-pass of 24 dB/octave at {advised.freq_hz:g} Hz, then run the design again.'))

    if setup.enclosure_type == 'ported':
        add('UNPROTECTED_PORTED_SUB', PORT_HPF_SHARE * setup.fb_hz, f'The box tuned to {setup.fb_hz:g} Hz',
            'Below its tuning a ported box does not hold the cone.')
    if setup.role == 'tweeter':
        add('UNPROTECTED_TWEETER_HPF', TWEETER_HPF_HZ, 'The tweeter',
            'Bass and mids can destroy a tweeter at once.')
    return found


# ---- report --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement that did not pass."""

    code: str
    severity: str
    message: str
    recommendation: str

    def to_dict(self):
        """The finding as plain JSON."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class ProtectionLimiterReport:
    """The judged driver and the recommended chain. Excursions are one-way peaks."""

    preset: Optional[str]
    setup: DriverProtectionSetup
    v_thermal_rms: float
    v_amp_clip_rms: float
    v_safe_rms: float
    v_full_scale_rms: float
    thermal_limited_by: str                 # driver or amplifier
    thermal_ceiling_dbfs: float
    drive_basis: str                        # configured_limiter or recommended_limiter
    drive_limiter_dbfs: float
    drive_trim_db: float
    drive_level_dbfs: float                 # the smaller one of both
    v_drive_rms: float
    max_excursion_mm: float
    worst_case_freq_hz: float
    xmax_margin_db: float
    xmech_margin_db: float
    excursion_ceiling_dbfs: float
    required_ceiling_dbfs: float
    limited_by: str                         # thermal, excursion or headroom
    recommended_limiter_dbfs: float
    clip_limit_dbfs: float
    recommended_digital_trim_db: float
    recommended_amp_gain_reduction_db: float
    recommended_subsonic_hpf_hz: float
    recommended_subsonic_hpf_order: int
    recommended_subsonic_hpf_type: str
    recommended_subsonic_hpf_required: bool
    attack_ms: float
    release_ms: float
    excursion_sweep: tuple                  # of (Hz, mm)
    dsp_lint: dict
    camilladsp_config: dict
    camilladsp_yaml: str
    findings: tuple

    @property
    def verdict(self):
        """The worst severity of all findings, or PASS."""
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.verdict != 'FAIL'

    @property
    def dsp_lint_ok(self):
        """Whether the DSP linter takes the emitted chain."""
        return self.dsp_lint['ok']

    @property
    def dsp_lint_verdict(self):
        """The verdict of the DSP linter on the emitted chain."""
        return self.dsp_lint['verdict']

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same report again."""
        special = {'preset', 'setup', 'excursion_sweep', 'dsp_lint', 'camilladsp_config', 'camilladsp_yaml', 'findings'}
        ordered = sorted(self.findings, key=lambda item: -SEVERITIES.index(item.severity))
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
                'ok': self.ok, 'verdict': self.verdict, 'preset': self.preset, 'inputs': self.setup.to_dict(),
                **{field.name: _plain(getattr(self, field.name)) for field in dataclasses.fields(self)
                   if field.name not in special},
                'excursion_sweep': [{'freq_hz': _tidy(freq), 'excursion_mm': _tidy(value)}
                                    for freq, value in self.excursion_sweep],
                'findings': [item.to_dict() for item in ordered],
                'recommendations': list(dict.fromkeys(item.recommendation for item in ordered)),
                'dsp_lint_ok': self.dsp_lint_ok, 'dsp_lint_verdict': self.dsp_lint_verdict,
                'dsp_lint_violations': list(self.dsp_lint['violations']),
                'dsp_lint_warnings': list(self.dsp_lint['warnings']),
                'camilladsp_config': copy.deepcopy(self.camilladsp_config), 'camilladsp_yaml': self.camilladsp_yaml,
                'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


# ---- design --------------------------------------------------------------------------------------
def _times(setup, hpf):
    """(attack, release) in ms: a quarter and eight periods of the lowest frequency that matters, within limits."""
    if hpf is not None:
        freq = hpf.freq_hz
    elif setup.enclosure_type == 'sealed':
        freq = setup.fs_hz * math.sqrt(1 + setup.vas_l / setup.vb_l)
    else:
        freq = setup.fs_hz
    return min(20.0, max(0.5, _tidy(250 / freq, 1))), min(500.0, max(50.0, _tidy(8000 / freq, 0)))


def _judge_drive(setup, report):
    """The findings on voltage and excursion."""
    found, advised = [], (f"Set the limiter to {report['recommended_limiter_dbfs']:.1f} dBFS and the trim to "
                          f"{report['recommended_digital_trim_db']:.1f} dB.")
    volts, level = report['v_drive_rms'], report['drive_level_dbfs']
    if volts > report['v_thermal_rms'] * (1 + TOLERANCE):
        found.append(Finding('THERMAL_OVERLOAD', 'FAIL', f'{level:.1f} dBFS stands for {volts:.1f} V, and the driver '
                             f"takes {report['v_thermal_rms']:.1f} V for {setup.pe_rms_w:g} W.", advised))
    if volts > report['v_amp_clip_rms'] * (1 + TOLERANCE):
        found.append(Finding('AMP_CLIPPING', 'WARN', f'{level:.1f} dBFS asks for {volts:.1f} V, and the amplifier '
                             f"clips at {report['v_amp_clip_rms']:.1f} V before the limiter acts.", advised))
    reach, where = report['max_excursion_mm'], f"at {report['worst_case_freq_hz']:.1f} Hz"
    text = f'The cone moves up to {reach:.1f} mm {where}'
    if report['xmech_margin_db'] < -TOLERANCE:
        found.append(Finding('EXCURSION_OVER_XMECH', 'FAIL', f'{text}, beyond Xmech of {setup.xmech_mm:g} mm. This can '
                             'destroy the driver.', advised))
    elif report['xmax_margin_db'] < -TOLERANCE:
        found.append(Finding('EXCURSION_OVER_XMAX', 'FAIL', f'{text}, beyond Xmax of {setup.xmax_mm:g} mm.', advised))
    elif report['xmax_margin_db'] <= NEAR_XMAX_DB:
        found.append(Finding('EXCURSION_NEAR_XMAX', 'WARN', f'{text}, only {report["xmax_margin_db"]:.2f} dB below '
                             f'Xmax of {setup.xmax_mm:g} mm.', 'Do not add bass or gain. A lower level helps.'))
    return found


def _judge_headroom(report, refill):
    required, trim = report['required_ceiling_dbfs'], report['recommended_digital_trim_db']
    down = report['recommended_amp_gain_reduction_db']
    if required < LIMITER_DBFS[0]:
        return [Finding(
            'AMP_HEADROOM_EXCESS', 'WARN', f'The driver needs a ceiling of {required:.1f} dBFS, below the lowest '
            f'limiter of {LIMITER_DBFS[0]:g} dBFS: the amplifier has far too much gain.',
            f'Load the trim of {trim:.1f} dB with the limiter at {LIMITER_DBFS[0]:g} dBFS. Better: turn the amplifier '
            f'down by at least {down:.1f} dB, state its new gain and run the design again before you change the trim.')]
    if refill and report['drive_basis'] == 'recommended_limiter':
        return [Finding(
            'NEEDS_TRIM_OR_GAIN_REDUCTION', 'WARN', 'A limiter alone does not hold the cone: loud bass that the '
            'high-pass has only lowered to the ceiling passes it unchanged.',
            f'Load the trim of {trim:.1f} dB together with the limiter, or turn the amplifier down by {-trim:.1f} dB, '
            'state its new gain and run the design again.')]
    return []


def design_protection_limiter(setup=None, preset=None, **values):
    """Judge one driver and design its protection. Returns a ProtectionLimiterReport.

    Give a ``setup`` (a DriverProtectionSetup or a dict) or a ``preset``; fields as keywords replace those of it, and
    None takes a value away. Raises ProtectionLimiterError for invalid values.
    """
    if setup is not None and preset is not None:
        raise ProtectionLimiterError('preset: give a setup or a preset and not both')
    if preset is not None:                  # the raw values, so that what follows from a replaced one follows it
        setup = {name: value for name, value in PRESETS[_choice(preset, 'preset', PRESETS)].items()
                 if name != 'description'}
    if values or setup is None:
        base = setup.to_dict() if isinstance(setup, DriverProtectionSetup) else {} if setup is None else setup
        setup = setup_from_dict({**base, **values} if isinstance(base, dict) else base)
    setup = _as_setup(setup)

    ohm = setup.z_nom_ohm
    v_thermal, v_clip = math.sqrt(setup.pe_rms_w * ohm), math.sqrt(setup.amp_rated_watts * ohm)
    v_full = full_scale_voltage(setup.dac_max_vrms, setup.amp_gain_db)
    thermal = thermal_ceiling_dbfs(setup.pe_rms_w, ohm, setup.amp_rated_watts, setup.dac_max_vrms, setup.amp_gain_db)

    hpf_findings, stated, advised = _hpf_findings(setup), setup.hpf, recommend_highpass(setup)
    chain_hpf = advised if hpf_findings else stated
    judged = {stated, chain_hpf}
    # With a limiter that never acts, this is the plain x(f) * |H(f)|.
    excursion = min(_db(setup.xmax_mm / _peak(_sweep(setup, v_full, hpf, 0.0, 0.0))[1]) for hpf in judged)
    required = min(thermal, excursion, LIMITER_DBFS[1])
    if required < LIMITS['digital_trim_db'][0]:
        raise ProtectionLimiterError('amp_gain_db: this driver would need more than 120 dB of attenuation, so check '
                                     'the values')
    limiter, trim = max(LIMITER_DBFS[0], _floor(required)), _floor(setup.digital_trim_db)
    # Whether a limiter alone, behind the high-pass, lets more than the required level or more than Xmax through.
    refill = any(_peak(_sweep(setup, v_full, hpf, limiter, trim))[1] > setup.xmax_mm * (1 + TOLERANCE)
                 for hpf in judged)
    if refill or min(limiter, trim) > required + TOLERANCE:
        trim = min(trim, _floor(required))

    configured = setup.limiter_dbfs is not None
    drive_limiter, drive_trim = (setup.limiter_dbfs, setup.digital_trim_db) if configured else (limiter, trim)
    level = min(drive_limiter, drive_trim)
    sweep = _sweep(setup, v_full, stated, drive_limiter, drive_trim)
    worst_freq, reach = _peak(sweep)
    attack, release = _times(setup, chain_hpf)
    config = build_camilladsp_config(limiter, trim, chain_hpf)
    text = render_camilladsp_yaml(config)
    assert_cut_only(trim, limiter, text)
    lint = lint_config(setup, config)
    report = {
        'v_thermal_rms': v_thermal, 'v_amp_clip_rms': v_clip, 'v_safe_rms': min(v_thermal, v_clip),
        'v_full_scale_rms': v_full, 'thermal_limited_by': 'driver' if v_thermal <= v_clip else 'amplifier',
        'thermal_ceiling_dbfs': thermal, 'drive_basis': 'configured_limiter' if configured else 'recommended_limiter',
        'drive_limiter_dbfs': drive_limiter, 'drive_trim_db': drive_trim, 'drive_level_dbfs': level,
        'v_drive_rms': v_full * _factor(level), 'max_excursion_mm': reach, 'worst_case_freq_hz': worst_freq,
        'xmax_margin_db': _db(setup.xmax_mm / reach), 'xmech_margin_db': _db(setup.xmech_mm / reach),
        'excursion_ceiling_dbfs': excursion, 'required_ceiling_dbfs': required,
        'limited_by': ('headroom' if required == LIMITER_DBFS[1] else
                       'thermal' if thermal <= excursion else 'excursion'),
        'recommended_limiter_dbfs': limiter, 'clip_limit_dbfs': limiter, 'recommended_digital_trim_db': trim,
        'recommended_amp_gain_reduction_db': max(0.0, -_floor(required - LIMITER_DBFS[0])) + 0.0,
        'recommended_subsonic_hpf_hz': advised.freq_hz, 'recommended_subsonic_hpf_order': advised.order,
        'recommended_subsonic_hpf_type': advised.kind,
        'recommended_subsonic_hpf_required': setup.role == 'tweeter' or setup.enclosure_type == 'ported',
        'attack_ms': attack, 'release_ms': release}

    findings = []
    if configured and not LIMITER_DBFS[0] <= setup.limiter_dbfs <= LIMITER_DBFS[1]:
        findings.append(Finding('UNSAFE_LIMITER_CEILING', 'FAIL', f'The limiter is at {setup.limiter_dbfs:g} dBFS; it '
                                f'must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.',
                                f'Set the limiter to {limiter:.1f} dBFS.'))
    findings += hpf_findings
    if setup.play_cap_minutes > PLAY_CAP_MIN:
        findings.append(Finding('PLAY_CAP_EXCEEDED', 'FAIL', f'The play cap of {setup.play_cap_minutes:g} min is above '
                                f'{PLAY_CAP_MIN:g} min.', f'Set the play cap to at most {PLAY_CAP_MIN:g} min.'))
    findings += _judge_drive(setup, report) + _judge_headroom(report, refill)
    if not lint['ok']:                      # fail closed
        findings.append(Finding('DSP_LINT_FAILED', 'FAIL', 'The DSP linter refuses the emitted chain: '
                                + ' '.join(lint['violations']), 'Do not load the emitted chain.'))
    return ProtectionLimiterReport(preset=preset, setup=setup, **report, excursion_sweep=sweep, dsp_lint=lint,
                                   camilladsp_config=config, camilladsp_yaml=text, findings=tuple(findings))


# ---- input file ----------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the JSON parser recurses into it."""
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
            if depth > MAX_INPUT_DEPTH:
                raise ProtectionLimiterError(f'input: is nested deeper than {MAX_INPUT_DEPTH} levels', 'too_large')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise ProtectionLimiterError(f'input: {key[:MAX_NAME]!r} is there twice', 'invalid_file')
        found[key] = value
    return found


def _refuse_constant(name):
    raise ProtectionLimiterError(f'input: {name} is not a finite number', 'invalid_file')


def parse_setup(data):
    """The DriverProtectionSetup of JSON as bytes, of limited size and depth."""
    if len(data) > MAX_INPUT_BYTES:
        raise ProtectionLimiterError(f'input: is larger than {MAX_INPUT_BYTES} bytes', 'too_large')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        values = json.loads(text, object_pairs_hook=_unique, parse_constant=_refuse_constant)
    except ProtectionLimiterError:
        raise
    except (ValueError, RecursionError):
        raise ProtectionLimiterError('input: is not valid JSON', 'invalid_file') from None
    return setup_from_dict(values)


def load_setup(path):
    """The DriverProtectionSetup in a regular JSON file."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ProtectionLimiterError('input: is not a regular file', 'file_unreadable')
            data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise ProtectionLimiterError(f'input: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    except ProtectionLimiterError:
        raise
    except ValueError:                      # a null byte in the path
        raise ProtectionLimiterError('input: is not a usable path', 'file_unreadable') from None
    return parse_setup(data)


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<28} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    inputs = report['inputs']
    box = {'sealed': 'sealed', 'ported': 'ported', 'open_baffle': 'open baffle'}[inputs['enclosure_type']]
    box += '' if inputs['vb_l'] is None else f", {inputs['vb_l']:g} l"
    box += '' if inputs['fb_hz'] is None else f", tuned to {inputs['fb_hz']:g} Hz"
    stated = ('none' if inputs['hpf_hz'] is None else
              f"{inputs['hpf_type']}, order {inputs['hpf_order']}, {inputs['hpf_hz']:g} Hz")
    lines = [
        f"Protection limiter: {report['verdict']}" + (f" ({report['preset']})" if report['preset'] else ''),
        f"  Driver             {inputs['name']}, {inputs['role']}, {inputs['pe_rms_w']:g} W, Xmax "
        f"{inputs['xmax_mm']:g} mm, Xmech {inputs['xmech_mm']:g} mm",
        f'  Box                {box}',
        f'  Stated high-pass   {stated}',
        f"  Voltage            {report['v_full_scale_rms']:.1f} V at 0 dBFS, {report['v_safe_rms']:.1f} V safe "
        f"(limited by the {report['thermal_limited_by']})",
        f"  Judged drive       {report['drive_level_dbfs']:.1f} dBFS, {report['v_drive_rms']:.1f} V "
        f"({report['drive_basis'].replace('_', ' ')})",
        f"  Excursion          {report['max_excursion_mm']:.2f} mm at {report['worst_case_freq_hz']:.1f} Hz, "
        f"{report['xmax_margin_db']:.2f} dB to Xmax, {report['xmech_margin_db']:.2f} dB to Xmech",
        f"  Ceilings           thermal {report['thermal_ceiling_dbfs']:.2f} dBFS, excursion "
        f"{report['excursion_ceiling_dbfs']:.2f} dBFS",
        f"  Limiter            {report['recommended_limiter_dbfs']:.1f} dBFS, attack {report['attack_ms']:g} ms, "
        f"release {report['release_ms']:g} ms",
        f"  Trim               {report['recommended_digital_trim_db']:.1f} dB",
        f"  Amplifier          down by {report['recommended_amp_gain_reduction_db']:.1f} dB",
        f"  High-pass          {report['recommended_subsonic_hpf_type']}, order "
        f"{report['recommended_subsonic_hpf_order']}, {report['recommended_subsonic_hpf_hz']:g} Hz "
        f"({'required' if report['recommended_subsonic_hpf_required'] else 'optional'})",
        f"  DSP linter         {report['dsp_lint_verdict']}"]
    if report['findings']:
        lines += ['Findings:', *(f"  [{item['severity']}] {item['code']}: {item['message']}"
                                 for item in report['findings'])]
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    lines += ['Assumptions:', *(f'  - {text}' for text in report['assumptions'])]
    lines += ['CamillaDSP chain (cut-only, not applied):',
              *('  ' + line for line in report['camilladsp_yaml'].splitlines())]
    return '\n'.join([*lines, report['safety_note']])


def _yaml_text(report):
    """The YAML of a report, with its verdict as a comment."""
    codes = ', '.join(item['code'] for item in report['findings'])
    head = f"# Not applied. Verdict of the stated setup: {report['verdict']}" + (f' ({codes})' if codes else '')
    if not report['ok']:
        head += '\n# This is the corrected chain, not the stated one.'
    if report['preset']:
        head += f"\n# Preset {report['preset']}"
    return f"{head}\n{report['camilladsp_yaml'].rstrip()}"


def _emit(text, stream=None):
    """Print a text to stdout or ``stream``. If the reader, like head, has stopped, that is no error, and the exit status
    still counts. What the encoding of the stream does not have, as in the name of a driver, is escaped."""
    stream = stream or sys.stdout
    if stream is None:                              # a closed stdout
        return
    try:
        try:
            print(text, file=stream, flush=True)
        except UnicodeEncodeError:
            print(text.encode(stream.encoding, 'backslashreplace').decode(stream.encoding), file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


def _emit_error(message):
    if sys.stderr is not None:
        _emit(f'error: {message}', sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit_error(' '.join(message.split()))
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.protection_limiter_engine', allow_abbrev=False,
        description='Design the limiter, trim and high-pass that protect a driver from heat and excursion. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--all', action='store_true', help='design every preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--input', metavar='FILE', help='JSON file with the fields of one driver')
    parser.add_argument('--json', action='store_true', help='print JSON; it also contains the YAML')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _output(reports, options):
    if options.json:
        if not options.all:
            return json.dumps(reports[0], indent=2, allow_nan=False)
        verdict = _worst(item['verdict'] for item in reports)
        return json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                           'live_sound_changed': False, 'ok': verdict != 'FAIL', 'verdict': verdict,
                           'reports': reports}, indent=2, allow_nan=False)
    if options.emit_yaml:
        return '\n---\n'.join(map(_yaml_text, reports))
    text = '\n\n'.join(map(_report_text, reports))
    if options.all:
        text += '\n\nSummary:' + ''.join(
            f"\n  {item['verdict']}  {item['preset']:<28} limiter {item['recommended_limiter_dbfs']:>5.1f} dBFS  trim "
            f"{item['recommended_digital_trim_db']:>5.1f} dB" for item in reports)
    return text


def main(argv=None):
    """Design for the given driver and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if options.json else _presets_text())
        return 0
    try:
        if options.input is not None:
            reports = [design_protection_limiter(load_setup(options.input))]
        else:
            names = PRESETS if options.all else [options.preset]
            reports = [design_protection_limiter(preset=name) for name in names]
    except ProtectionLimiterError as error:
        if options.json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        _emit_error(error.message)
        return 2
    _emit(_output([item.to_dict() for item in reports], options))
    return 0 if all(item.ok for item in reports) else 1


if __name__ == '__main__':
    sys.exit(main())
