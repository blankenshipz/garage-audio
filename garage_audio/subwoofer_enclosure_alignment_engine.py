"""Sealed and ported subwoofer alignments from Thiele-Small parameters, with mandatory protection (stdlib only).

``analyze(system)`` works out one driver in one box and judges it, ``sweep(system)`` adds a table from 15 to 120 Hz, and
``emit_camilladsp_yaml(system)`` writes the protection as a CamillaDSP configuration. ``load_system`` makes a ``System``
from plain JSON data and ``preset_system`` from a preset.

Lumped model at small signals, with alpha = Vas / Vb and h = Fb / Fs:

* Sealed: Qtc = Qts sqrt(1 + alpha), Fc = Fs sqrt(1 + alpha) and H = s^2 / (s^2 + s / Qtc + 1) with s = j f / Fc.
  F3 = Fc sqrt(b + sqrt(b^2 + 1)) with b = (1 / Qtc^2 - 2) / 2.
* Ported: H = s^4 / (s^4 + a3 s^3 + a2 s^2 + a1 s + 1) with s = j f / F0 and F0 = sqrt(Fs Fb), the network of Small with
  the leakage loss QL. With s = j f / Fs the last term would be h^2 and not 1; both forms agree only for Fb = Fs.
  a3 = (QL + h Qts) / (sqrt(h) QL Qts), a2 = (h + (alpha + 1 + h^2) QL Qts) / (h QL Qts),
  a1 = (h QL + Qts) / (sqrt(h) QL Qts). F3 is the highest frequency at which the level is 3 dB down.
* Group delay = Re(D'(s) / D(s)) / (2 pi F) for the denominator D and the F that s refers to. It is the exact derivative
  of the phase of the box alone, without the filters.
* Cone: X_peak = sqrt(2) p 2 pi / (rho0 omega^2 Sd) |C|, one-way, with the RMS pressure p at 1 m in half space of the
  power. C = H for a sealed box. For a ported one C = H (1 + h / (QL s) + h^2 / s^2) with s = j f / Fs: a minimum at Fb,
  where the air in the box holds the cone, and a rise below it, where the port is only a hole.
* Sensitivity: as stated, or 4 pi^2 Fs^3 Vas / (c^3 Qes) as efficiency, with Qts where Qes is not known.

Port, with the area Sp of all ports together, the diameter d of one, and c = 343 m/s:

* L_eff = c^2 Sp / ((2 pi Fb)^2 Vb) and the length to cut is L = L_eff - k d, all in SI units and reported in cm.
  k = 0.732 for one flanged and one free end (``one_flanged``) and 0.85 for two flanged ends (``both_flanged``).
* Peak air velocity = omega Sd X_peak |V| / Sp with V = h^2 / (s^2 + s h / QL + h^2), s = j f / Fs. It warns from 17 m/s
  or Mach 0.05, where a port starts to chuff, and fails from Mach 0.10, where it compresses.
* Pipe resonance = c / (2 L_eff). It warns below 3 times the crossover.

Level at the driver: the power at 0 dBFS, less gain, EQ, shelf and high-pass, then the limiter. That of a limiter that
clips a sine is counted too. The highest SPL is where Xmax or the rated power is reached, whichever comes first; it is a
limit of the driver in its box and does not depend on the filters.

Refused with exit status 2 and never clamped: a ported box with no subsonic high-pass, or one below the higher of 18 Hz
and 0.7 Fb; a gain above 0 dB; a shelf Q above 0.7071; a limiter outside -12.0 to -0.1 dBFS; and every other value that
is not a finite number within its limits. A design that is valid but too much for the driver has the verdict fail (exit
status 1), and there is no configuration for it.

Not covered: room gain, heat over time, a nonlinear motor and suspension, and the crossover filters.

Read-only: nothing here opens an audio device or a network connection, plays sound or applies a setting. Only
``--input`` reads a file.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import stat
import sys
from typing import Optional

from .driver_excursion_advisor import AIR_DENSITY, REFERENCE_PA
from .dsp_linter import lint_dsp_config
from .subwoofer_excursion_protection_engine import highpass_db, limited_dbfs, low_shelf_db, parse_yaml, peaking_db

SCHEMA_VERSION = 1
KIND = 'subwoofer_enclosure_alignment'

SPEED_OF_SOUND_MPS = 343.0
TOLERANCE = 1e-9                                    # so that float noise does not decide right on a limit
ENCLOSURES = ('sealed', 'ported')
END_CORRECTIONS = {'one_flanged': 0.732, 'both_flanged': 0.85}      # both ends together, times the diameter
DEFAULT_QL = 7.0

HPF_FLOOR_HZ, HPF_FLOOR_SHARE = 18.0, 0.7           # the share is of the tuning; the higher one counts
MAX_GAIN_DB, MIN_GAIN_DB = 0.0, -40.0
MIN_SHELF_Q, MAX_SHELF_Q = 0.1, 0.7071
MIN_LIMITER_DBFS, MAX_LIMITER_DBFS = -12.0, -0.1

EBP_SEALED_BELOW, EBP_PORTED_ABOVE = 50.0, 90.0
CHUFFING_MPS, CHUFFING_MACH, COMPRESSION_MACH = 17.0, 0.05, 0.10
PIPE_CROSSOVER_RATIO = 3.0
WARN_XMAX_SHARE = 0.8
WARN_QTC = 1.2
WARN_SENSITIVITY_DB = 3.0
WARN_LENGTH_EDGES = 1.5                             # longer than this times the edge of a cube, a port must be folded

SWEEP_LOW_HZ, SWEEP_HIGH_HZ = 15.0, 120.0
JUDGE_LOW_HZ, JUDGE_POINTS_PER_OCTAVE = 5.0, 96     # the judgement also covers what is below hearing
SWEEP_POINTS_PER_OCTAVE = (1, 2, 3, 6, 12, 24)
SAMPLE_RATE_HZ, CHUNK_SIZE, CHANNELS = 48000, 1024, 2
SUM_GAIN_DB = -6.0206                               # two equal inputs together stay at 0 dB

MAX_INPUT_BYTES, MAX_EQ, MAX_NAME = 65536, 16, 60
SAFETY_NOTE = ('Read-only: nothing was played or applied. This is a calculation from stated values and not a '
               'measurement. Start with the volume down.')


class EnclosureAlignmentError(ValueError):
    """A refusal with a stable ``code``. The message starts with the name of the field."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeDesignError(EnclosureAlignmentError):
    """There is no configuration, because the verdict on a valid design is fail."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_design')


def error_payload(error):
    """The JSON of a refusal."""
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'verdict': 'fail', 'ok': False,
            'refused': not isinstance(error, UnsafeDesignError),
            'error': {'code': error.code, 'message': error.message}}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                           # an int that is too large for a float
        return False


def _number(value, label, low, high, unit='', reason=''):
    if not _is_finite(value) or not low <= value <= high:
        message = f'{label}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip()
        if reason and _is_finite(value):
            raise EnclosureAlignmentError(f'{message}; {reason}', 'unsafe_setting')
        raise EnclosureAlignmentError(message)
    return float(value) + 0.0                       # no -0.0


def _positive(value, label):
    if not _is_finite(value) or value <= 0:
        raise EnclosureAlignmentError(f'{label}: must be a finite number above 0')
    return float(value)


def _choice(value, label, allowed):
    if type(value) is not str or value not in allowed:
        raise EnclosureAlignmentError(f"{label}: must be one of {', '.join(allowed)}")
    return value


def _whole(value, label, allowed):
    if type(value) is not int or value not in allowed:
        raise EnclosureAlignmentError(f"{label}: must be one of {', '.join(map(str, allowed))}")
    return value


# ---- inputs --------------------------------------------------------------------------------------
_CUT = (MIN_GAIN_DB, MAX_GAIN_DB, 'dB', 'only cuts are allowed, as a boost multiplies the excursion')


class _Section:
    """Checks every field of a frozen dataclass with the tables of its class. None is only valid as a default."""

    SECTION, LIMITS, WHOLE, CHOICES = '', {}, {}, {}

    def __post_init__(self):
        for field in dataclasses.fields(self):
            name, value, label = field.name, getattr(self, field.name), f'{self.SECTION}.{field.name}'
            if value is None and field.default is None:
                continue
            if name in self.LIMITS:
                value = _number(value, label, *self.LIMITS[name])
            elif name in self.WHOLE:
                value = _whole(value, label, self.WHOLE[name])
            elif name in self.CHOICES:
                value = _choice(value, label, self.CHOICES[name])
            object.__setattr__(self, name, value)
        self._check()

    def _check(self):
        """What concerns more than one field."""

    def to_dict(self):
        """The checked values as plain JSON, without those that are not stated."""
        return {key: list(value) if isinstance(value, tuple) else value
                for key, value in dataclasses.asdict(self).items() if value is not None}


@dataclasses.dataclass(frozen=True)
class Driver(_Section):
    """The Thiele-Small parameters of one driver. Xmax is one-way."""

    fs_hz: float
    qts: float
    vas_liters: float
    xmax_mm: float
    sd_cm2: float
    pe_rms_watts: float
    re_ohm: float
    qes: Optional[float] = None
    sensitivity_db_1w1m: Optional[float] = None

    SECTION = 'driver'
    LIMITS = {'fs_hz': (8.0, 120.0, 'Hz'), 'qts': (0.1, 2.0), 'vas_liters': (1.0, 2000.0, 'L'),
              'xmax_mm': (0.5, 60.0, 'mm'), 'sd_cm2': (20.0, 5000.0, 'cm^2'), 'pe_rms_watts': (5.0, 10000.0, 'W'),
              're_ohm': (0.5, 32.0, 'ohm'), 'qes': (0.1, 5.0), 'sensitivity_db_1w1m': (70.0, 105.0, 'dB')}

    def _check(self):
        if self.qes is not None and self.qes < self.qts:
            raise EnclosureAlignmentError('driver.qes: must not be below qts, as 1 / Qts = 1 / Qes + 1 / Qms')


@dataclasses.dataclass(frozen=True)
class Enclosure(_Section):
    """The box. Its volume is the net one, without driver, port and braces. A port has a diameter or an area."""

    type: str
    volume_liters: float
    tuning_hz: Optional[float] = None
    port_diameter_cm: Optional[float] = None
    port_area_cm2: Optional[float] = None
    port_count: Optional[int] = None
    port_ends: Optional[str] = None
    ql: Optional[float] = None

    SECTION = 'enclosure'
    LIMITS = {'volume_liters': (2.0, 3000.0, 'L'), 'tuning_hz': (10.0, 80.0, 'Hz'),
              'port_diameter_cm': (2.0, 60.0, 'cm'), 'port_area_cm2': (3.0, 3000.0, 'cm^2'), 'ql': (2.0, 1e6)}
    WHOLE = {'port_count': tuple(range(1, 9))}
    CHOICES = {'type': ENCLOSURES, 'port_ends': tuple(END_CORRECTIONS)}

    def _check(self):
        if self.type == 'sealed':
            for field in dataclasses.fields(self)[2:]:
                if getattr(self, field.name) is not None:
                    raise EnclosureAlignmentError(f'enclosure.{field.name}: cannot be given for a sealed box', 'conflict')
            return
        if self.tuning_hz is None:
            raise EnclosureAlignmentError('enclosure.tuning_hz: is required for a ported box', 'missing_field')
        if (self.port_diameter_cm is None) == (self.port_area_cm2 is None):
            raise EnclosureAlignmentError('enclosure.port_diameter_cm: state either this or port_area_cm2 for a ported '
                                          'box, for one port', 'missing_field' if self.port_area_cm2 is None else 'conflict')
        for name, value in (('port_count', 1), ('port_ends', 'one_flanged'), ('ql', DEFAULT_QL)):
            if getattr(self, name) is None:
                object.__setattr__(self, name, value)

    @property
    def one_port_diameter_cm(self):
        """The diameter of one port, or that of a round one with the same area."""
        return self.port_diameter_cm or math.sqrt(4 * self.port_area_cm2 / math.pi)

    @property
    def total_port_area_cm2(self):
        """The area of all ports together."""
        return self.port_count * math.pi * self.one_port_diameter_cm ** 2 / 4


@dataclasses.dataclass(frozen=True)
class EqCut(_Section):
    """One peaking filter, which can only cut."""

    freq_hz: float
    gain_db: float
    q: float = 1.0

    SECTION = 'dsp.eq'
    LIMITS = {'freq_hz': (10.0, 500.0, 'Hz'), 'gain_db': _CUT, 'q': (0.1, 10.0)}


@dataclasses.dataclass(frozen=True)
class Dsp(_Section):
    """The signal. ``amp_watts`` is the power at 0 dBFS, by default the rated one. A high-pass of 0 or None is none."""

    amp_watts: Optional[float] = None
    crossover_hz: float = 80.0
    gain_db: float = 0.0
    eq: tuple = ()
    shelf_freq_hz: float = 40.0
    shelf_gain_db: float = 0.0
    shelf_q: float = 0.7071
    subsonic_hpf_hz: Optional[float] = None
    subsonic_hpf_order: int = 4
    limiter_dbfs: float = -1.0

    SECTION = 'dsp'
    LIMITS = {'amp_watts': (1.0, 20000.0, 'W'), 'crossover_hz': (30.0, 250.0, 'Hz'), 'gain_db': _CUT,
              'shelf_freq_hz': (10.0, 200.0, 'Hz'), 'shelf_gain_db': _CUT,
              'shelf_q': (MIN_SHELF_Q, MAX_SHELF_Q, '', 'a shelf with a higher Q overshoots'),
              'limiter_dbfs': (MIN_LIMITER_DBFS, MAX_LIMITER_DBFS, 'dBFS', 'the limiter is mandatory in this range')}
    WHOLE = {'subsonic_hpf_order': (2, 4)}

    def _check(self):
        cuts = self.eq
        if type(cuts) not in (list, tuple) or len(cuts) > MAX_EQ:
            raise EnclosureAlignmentError(f'dsp.eq: must be a list of at most {MAX_EQ} cuts')
        object.__setattr__(self, 'eq', tuple(
            cut if isinstance(cut, EqCut) else _section(EqCut, cut, f'dsp.eq[{index}]')
            for index, cut in enumerate(cuts)))


def hpf_floor_hz(tuning_hz):
    """The lowest subsonic high-pass for a ported box: the higher of 18 Hz and 0.7 of its tuning."""
    return max(HPF_FLOOR_HZ, HPF_FLOOR_SHARE * _positive(tuning_hz, 'tuning_hz'))


def check_subsonic_hpf(enclosure_type, subsonic_hpf_hz, tuning_hz=None):
    """Return the high-pass in Hz, 0.0 for none, or refuse it. It is never moved to a safe value."""
    ported = _choice(enclosure_type, 'enclosure.type', ENCLOSURES) == 'ported'
    off = subsonic_hpf_hz is None or _is_finite(subsonic_hpf_hz) and subsonic_hpf_hz == 0
    if ported:
        floor = hpf_floor_hz(tuning_hz)
        rule = (f'must be at least {floor:.10g} Hz, the higher of {HPF_FLOOR_HZ:g} Hz and {HPF_FLOOR_SHARE:g} of the '
                f'tuning of {tuning_hz:.10g} Hz')
        if off:
            raise EnclosureAlignmentError(f'dsp.subsonic_hpf_hz: is mandatory for a ported box and {rule}',
                                          'unsafe_highpass')
        if _is_finite(subsonic_hpf_hz) and subsonic_hpf_hz < floor - TOLERANCE:
            raise EnclosureAlignmentError(f'dsp.subsonic_hpf_hz: {subsonic_hpf_hz:.10g} Hz is refused, it {rule}',
                                          'unsafe_highpass')
    return 0.0 if off else _number(subsonic_hpf_hz, 'dsp.subsonic_hpf_hz', 10.0, 80.0, 'Hz')


@dataclasses.dataclass(frozen=True)
class System:
    """One driver in one box with its signal. An unsafe one cannot be made."""

    driver: Driver
    enclosure: Enclosure
    dsp: Dsp = Dsp()
    name: Optional[str] = None

    def __post_init__(self):
        for key, kind in _SECTIONS.items():
            if not isinstance(getattr(self, key), kind):
                raise EnclosureAlignmentError(f'{key}: must be of the type {kind.__name__}')
        name = self.name
        if name is not None and (type(name) is not str or not 0 < len(name) <= MAX_NAME
                                 or not (name.isascii() and name.isprintable())):
            raise EnclosureAlignmentError(f'name: must be 1 to {MAX_NAME} printable ASCII characters')
        corner = check_subsonic_hpf(self.enclosure.type, self.dsp.subsonic_hpf_hz, self.enclosure.tuning_hz)
        amp = self.driver.pe_rms_watts if self.dsp.amp_watts is None else self.dsp.amp_watts
        object.__setattr__(self, 'dsp', dataclasses.replace(self.dsp, subsonic_hpf_hz=corner, amp_watts=amp))

    @property
    def ported(self):
        """Whether the box has a port."""
        return self.enclosure.type == 'ported'

    def to_dict(self):
        """The checked inputs with their defaults as plain JSON; ``load_system`` takes them again."""
        return {**({} if self.name is None else {'name': self.name}),
                **{key: getattr(self, key).to_dict() for key in _SECTIONS}}


_SECTIONS = {'driver': Driver, 'enclosure': Enclosure, 'dsp': Dsp}


def _section(kind, value, label):
    if type(value) is not dict:
        raise EnclosureAlignmentError(f'{label}: must be a JSON object')
    fields = {field.name: field for field in dataclasses.fields(kind)}
    for name, item in value.items():
        if name not in fields:
            raise EnclosureAlignmentError(f'{label}: unknown field {ascii(name)[:60]}')
        if item is None and name != 'subsonic_hpf_hz':
            raise EnclosureAlignmentError(f'{label}.{name}: must not be null; leave it out instead')
    for name, field in fields.items():
        if field.default is dataclasses.MISSING and name not in value:
            raise EnclosureAlignmentError(f'{label}.{name}: is required', 'missing_field')
    return kind(**value)


def load_system(data):
    """A System from a dict with ``driver``, ``enclosure`` and optionally ``dsp`` and ``name``."""
    if type(data) is not dict:
        raise EnclosureAlignmentError('input: must be a JSON object')
    for key in data:
        if key != 'name' and key not in _SECTIONS:
            raise EnclosureAlignmentError(f"input: unknown section {ascii(key)[:60]}; known are name, "
                                          f"{', '.join(_SECTIONS)}")
    for key in ('driver', 'enclosure'):
        if key not in data:
            raise EnclosureAlignmentError(f'{key}: is required', 'missing_field')
    return System(name=data.get('name'),
                  **{key: _section(kind, data[key], key) for key, kind in _SECTIONS.items() if key in data})


# ---- JSON ----------------------------------------------------------------------------------------
def _refuse_constant(name):
    raise EnclosureAlignmentError(f'input: {name} is not a finite number', 'invalid_json')


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise EnclosureAlignmentError('input: an object has the same key twice', 'invalid_json')
    return found


def parse_json(data):
    """The value of JSON given as bytes."""
    if len(data) > MAX_INPUT_BYTES:
        raise EnclosureAlignmentError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_json')
    try:
        return json.loads(data.decode('utf-8'), parse_constant=_refuse_constant, object_pairs_hook=_unique)
    except EnclosureAlignmentError:
        raise
    except (ValueError, RecursionError):            # also what is not UTF-8
        raise EnclosureAlignmentError('input: not valid JSON', 'invalid_json') from None


def read_system(path):
    """The System in a JSON file, or in the standard input for ``-``."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise EnclosureAlignmentError('input: the standard input is closed', 'file_unreadable')
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise EnclosureAlignmentError('input: not a regular file; use - for a pipe', 'file_unreadable')
                data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise EnclosureAlignmentError(f"input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except EnclosureAlignmentError:
        raise
    except ValueError:                              # a null byte in the path
        raise EnclosureAlignmentError('input: not a usable path', 'file_unreadable') from None
    return load_system(parse_json(data))


# ---- driver --------------------------------------------------------------------------------------
def efficiency_bandwidth_product(fs_hz, qes):
    """EBP = Fs / Qes in Hz."""
    return _positive(fs_hz, 'fs_hz') / _positive(qes, 'qes')


def recommend_enclosure(ebp):
    """``sealed`` below an EBP of 50, ``ported`` above 90, ``either`` from 50 to 90, and ``unknown`` for None."""
    if ebp is None:
        return 'unknown'
    ebp = _positive(ebp, 'ebp')
    return 'sealed' if ebp < EBP_SEALED_BELOW else 'ported' if ebp > EBP_PORTED_ABOVE else 'either'


def implied_sensitivity_db(fs_hz, q, vas_liters):
    """The half-space level at 1 W and 1 m that Fs, Vas and Qes (or Qts in its place) imply."""
    efficiency = (4 * math.pi ** 2 / SPEED_OF_SOUND_MPS ** 3 * _positive(fs_hz, 'fs_hz') ** 3
                  * _positive(vas_liters, 'vas_liters') / 1000 / _positive(q, 'q'))
    return _db(math.sqrt(efficiency * AIR_DENSITY * SPEED_OF_SOUND_MPS / (2 * math.pi)) / REFERENCE_PA)


def _sensitivity(driver):
    """(dB at 1 W and 1 m, where it is from)"""
    if driver.sensitivity_db_1w1m is not None:
        return driver.sensitivity_db_1w1m, 'stated'
    source = 'qts' if driver.qes is None else 'qes'
    return implied_sensitivity_db(driver.fs_hz, getattr(driver, source), driver.vas_liters), f'from_{source}'


def _db(ratio):
    return 20 * math.log10(max(ratio, 1e-15))


# ---- sealed box ----------------------------------------------------------------------------------
def sealed_alignment(fs_hz, qts, vas_liters, volume_liters):
    """(alpha, Qtc, Fc in Hz) of a sealed box."""
    alpha = _positive(vas_liters, 'vas_liters') / _positive(volume_liters, 'volume_liters')
    return alpha, _positive(qts, 'qts') * math.sqrt(1 + alpha), _positive(fs_hz, 'fs_hz') * math.sqrt(1 + alpha)


def sealed_response(frequency_hz, fc_hz, qtc):
    """H as a complex number."""
    s = 1j * frequency_hz / fc_hz
    return s ** 2 / (s ** 2 + s / qtc + 1)


def sealed_f3_hz(fc_hz, qtc):
    """The exact -3 dB frequency; it is Fc for a Qtc of 1 / sqrt(2)."""
    b = (1 / _positive(qtc, 'qtc') ** 2 - 2) / 2
    return _positive(fc_hz, 'fc_hz') * math.sqrt(b + math.sqrt(b ** 2 + 1))


def sealed_group_delay_s(frequency_hz, fc_hz, qtc):
    """-d(phase) / d(omega) in seconds."""
    s = 1j * frequency_hz / fc_hz
    return ((2 * s + 1 / qtc) / (s ** 2 + s / qtc + 1)).real / (2 * math.pi * fc_hz)


def sealed_peak_db(qtc):
    """The highest level over that of the passband; 0 for a Qtc up to 1 / sqrt(2)."""
    qtc = _positive(qtc, 'qtc')
    return _db(qtc ** 2 / math.sqrt(qtc ** 2 - 0.25)) if qtc ** 2 > 0.5 else 0.0


# ---- ported box ----------------------------------------------------------------------------------
def ported_coefficients(fs_hz, qts, vas_liters, volume_liters, tuning_hz, ql=DEFAULT_QL):
    """(F0 in Hz, a3, a2, a1) of H = s^4 / (s^4 + a3 s^3 + a2 s^2 + a1 s + 1) with s = j f / F0."""
    fs, q, ql = _positive(fs_hz, 'fs_hz'), _positive(qts, 'qts'), _positive(ql, 'ql')
    h = _positive(tuning_hz, 'tuning_hz') / fs
    alpha = _positive(vas_liters, 'vas_liters') / _positive(volume_liters, 'volume_liters')
    root = math.sqrt(h) * ql * q
    return fs * math.sqrt(h), (ql + h * q) / root, (h + (alpha + 1 + h ** 2) * ql * q) / (h * ql * q), (h * ql + q) / root


def ported_response(frequency_hz, coefficients):
    """H as a complex number, for what ``ported_coefficients`` gives."""
    f0, a3, a2, a1 = coefficients
    s = 1j * frequency_hz / f0
    return s ** 4 / ((((s + a3) * s + a2) * s + a1) * s + 1)


def ported_group_delay_s(frequency_hz, coefficients):
    """-d(phase) / d(omega) in seconds."""
    f0, a3, a2, a1 = coefficients
    s = 1j * frequency_hz / f0
    below = (((s + a3) * s + a2) * s + a1) * s + 1
    return ((((4 * s + 3 * a3) * s + 2 * a2) * s + a1) / below).real / (2 * math.pi * f0)


def ported_f3_hz(coefficients):
    """The highest frequency at which the level is 3 dB down (half the power), found by bisection."""
    def above(frequency):
        return abs(ported_response(frequency, coefficients)) ** 2 >= 0.5

    high = 100 * coefficients[0]
    while not above(high):                          # a very damped driver
        high *= 2
    step = 2 ** (1 / 96)
    while above(high / step):
        high /= step
    low = high / step
    for _ in range(60):
        middle = math.sqrt(low * high)
        low, high = (low, middle) if above(middle) else (middle, high)
    return high


# ---- port ----------------------------------------------------------------------------------------
def port_effective_length_m(port_area_cm2, tuning_hz, volume_liters):
    """c^2 Sp / ((2 pi Fb)^2 Vb) in metres, with the area of all ports together."""
    return (SPEED_OF_SOUND_MPS ** 2 * _positive(port_area_cm2, 'port_area_cm2') * 1e-4
            / ((2 * math.pi * _positive(tuning_hz, 'tuning_hz')) ** 2
               * _positive(volume_liters, 'volume_liters') * 1e-3))


def port_length_cm(port_area_cm2, tuning_hz, volume_liters, diameter_cm, port_ends='one_flanged'):
    """The length to cut in cm, which is less than the effective one by k d. Zero or less cannot be built."""
    k = END_CORRECTIONS[_choice(port_ends, 'port_ends', tuple(END_CORRECTIONS))]
    return 100 * port_effective_length_m(port_area_cm2, tuning_hz, volume_liters) - k * _positive(
        diameter_cm, 'diameter_cm')


def pipe_resonance_hz(effective_length_m):
    """c / (2 L_eff), the first resonance of a pipe that is open at both ends."""
    return SPEED_OF_SOUND_MPS / (2 * _positive(effective_length_m, 'effective_length_m'))


def port_risk(velocity_mps):
    """``none``, ``chuffing`` from 17 m/s or Mach 0.05, or ``compression`` from Mach 0.10."""
    if not _is_finite(velocity_mps) or velocity_mps < 0:
        raise EnclosureAlignmentError('velocity_mps: must be a finite number of 0 or more')
    mach = velocity_mps / SPEED_OF_SOUND_MPS
    if mach >= COMPRESSION_MACH - TOLERANCE:
        return 'compression'
    return 'chuffing' if velocity_mps >= CHUFFING_MPS - TOLERANCE or mach >= CHUFFING_MACH - TOLERANCE else 'none'


# ---- everything at one frequency -----------------------------------------------------------------
def _box(system):
    """The parts of the model that are the same at every frequency."""
    driver, box = system.driver, system.enclosure
    values = driver.fs_hz, driver.qts, driver.vas_liters, box.volume_liters
    if system.ported:
        return ported_coefficients(*values, box.tuning_hz, box.ql)
    _, qtc, fc = sealed_alignment(*values)
    return fc, qtc


def _motion(system, box, frequency):
    """(H, C of the cone, port volume over cone volume) as complex numbers."""
    if not system.ported:
        response = sealed_response(frequency, *box)
        return response, response, 0j
    s, h = 1j * frequency / system.driver.fs_hz, system.enclosure.tuning_hz / system.driver.fs_hz
    response, air = ported_response(frequency, box), s ** 2 + s * h / system.enclosure.ql + h ** 2
    return response, response * air / s ** 2, h ** 2 / air


def _levels(dsp, frequency):
    """(without, with the subsonic high-pass) in dBFS after the limiter."""
    level = (dsp.gain_db + sum(peaking_db(frequency, cut.freq_hz, cut.gain_db, cut.q) for cut in dsp.eq)
             + low_shelf_db(frequency, dsp.shelf_freq_hz, dsp.shelf_gain_db, dsp.shelf_q))
    cut = highpass_db(frequency, dsp.subsonic_hpf_hz, dsp.subsonic_hpf_order)
    return tuple(limited_dbfs(value, dsp.limiter_dbfs) for value in (level, level + cut))


def _point(system, box, frequency):
    """Everything at one frequency, not rounded."""
    driver, dsp = system.driver, system.dsp
    response, cone, port = _motion(system, box, frequency)
    sensitivity = _sensitivity(driver)[0]
    omega = 2 * math.pi * frequency
    # The excursion in mm that 1 W gives.
    one_watt = 1000 * abs(cone) * REFERENCE_PA * 10 ** (sensitivity / 20) * 2 * math.pi * math.sqrt(2) / (
        AIR_DENSITY * omega ** 2 * driver.sd_cm2 * 1e-4)
    before, after = (dsp.amp_watts * 10 ** (level / 10) for level in _levels(dsp, frequency))
    level = sensitivity + _db(abs(response))
    by_xmax, by_power = _db(driver.xmax_mm / one_watt), 10 * math.log10(driver.pe_rms_watts)
    delay = ported_group_delay_s(frequency, box) if system.ported else sealed_group_delay_s(frequency, *box)
    point = {
        'frequency_hz': frequency, 'response_db': _db(abs(response)), 'group_delay_ms': 1000 * delay, 'power_w': after,
        'spl_db': level + _db(math.sqrt(after)), 'excursion_mm': one_watt * math.sqrt(after),
        'unprotected_excursion_mm': one_watt * math.sqrt(before), 'excursion_limited_spl_db': level + by_xmax,
        'max_spl_db': level + min(by_xmax, by_power), 'limited_by': 'xmax' if by_xmax < by_power else 'rated_power'}
    if system.ported:
        point['port_velocity_mps'] = (omega * driver.sd_cm2 * point['excursion_mm'] / 1000 * abs(port)
                                      / system.enclosure.total_port_area_cm2)
        point['port_mach'] = point['port_velocity_mps'] / SPEED_OF_SOUND_MPS
    return point


def _frequencies(system, low, per_octave):
    """Up to 120 Hz in equal steps of an octave, with the tuning where it is in the range."""
    count = math.ceil(math.log2(SWEEP_HIGH_HZ / low) * per_octave - TOLERANCE)
    found = {low * 2 ** (step / per_octave) for step in range(count)} | {SWEEP_HIGH_HZ}
    tuning = system.enclosure.tuning_hz
    return sorted(found | ({tuning} if tuning and tuning >= low else set()))


# ---- judging -------------------------------------------------------------------------------------
def _measure(system):
    """The results, not rounded."""
    driver, box, fixed = system.driver, system.enclosure, _box(system)
    ebp = None if driver.qes is None else efficiency_bandwidth_product(driver.fs_hz, driver.qes)
    sensitivity, source = _sensitivity(driver)
    result = {'ebp_hz': ebp, 'recommended_enclosure': recommend_enclosure(ebp),
              'sensitivity_db_1w1m': sensitivity, 'sensitivity_source': source,
              'alpha': driver.vas_liters / box.volume_liters}
    if system.ported:
        area, diameter = box.total_port_area_cm2, box.one_port_diameter_cm
        effective = port_effective_length_m(area, box.tuning_hz, box.volume_liters)
        length = port_length_cm(area, box.tuning_hz, box.volume_liters, diameter, box.port_ends)
        f0, a3, a2, a1 = fixed
        result.update(
            tuning_ratio_h=box.tuning_hz / driver.fs_hz, f0_hz=f0, a3=a3, a2=a2, a1=a1, f3_hz=ported_f3_hz(fixed),
            hpf_floor_hz=hpf_floor_hz(box.tuning_hz), port_area_cm2=area, port_diameter_cm=diameter,
            port_length_cm=length, port_effective_length_cm=100 * effective,
            port_air_liters=area * max(length, 0.0) / 1000, pipe_resonance_hz=pipe_resonance_hz(effective))
    else:
        fc, qtc = fixed
        result.update(fc_hz=fc, qtc=qtc, f3_hz=sealed_f3_hz(fc, qtc), peak_db=sealed_peak_db(qtc))
    points = [_point(system, fixed, item) for item in _frequencies(system, JUDGE_LOW_HZ, JUDGE_POINTS_PER_OCTAVE)]
    audible = [point for point in points if point['frequency_hz'] >= SWEEP_LOW_HZ]

    def worst(field, name, among=points, pick=max):
        point = pick(among, key=lambda item: item[field])
        result[name], result[name + '_at_hz'] = point[field], point['frequency_hz']

    worst('excursion_mm', 'peak_excursion_mm')
    worst('unprotected_excursion_mm', 'unprotected_peak_excursion_mm')
    worst('group_delay_ms', 'peak_group_delay_ms', audible)
    worst('max_spl_db', 'lowest_max_spl_db', audible, min)
    result['peak_power_w'] = max(point['power_w'] for point in points)
    result['peak_voltage_vrms'] = math.sqrt(result['peak_power_w'] * driver.re_ohm)
    result['max_amp_watts'] = min((driver.xmax_mm / result['peak_excursion_mm']) ** 2,
                                  driver.pe_rms_watts / result['peak_power_w']) * system.dsp.amp_watts
    if system.ported:
        tuning = box.tuning_hz
        near = [point for point in points if tuning / 1.4 <= point['frequency_hz'] <= tuning * 1.4]
        worst('unprotected_excursion_mm', 'excursion_dip_mm', near, min)
        worst('unprotected_excursion_mm', 'unloading_excursion_mm',
              [point for point in points if point['frequency_hz'] < tuning])
        worst('port_velocity_mps', 'peak_port_velocity_mps')
        result['peak_port_mach'] = result['peak_port_velocity_mps'] / SPEED_OF_SOUND_MPS
        result['port_risk'] = port_risk(result['peak_port_velocity_mps'])
        result['quiet_port_area_cm2'] = result['port_area_cm2'] * result['peak_port_velocity_mps'] / CHUFFING_MPS
    return result


def _worst(verdicts):
    return max(verdicts, key=('pass', 'warn', 'fail').index, default='pass')


def _findings(system, result):
    driver, box, dsp, found = system.driver, system.enclosure, system.dsp, []

    def add(check, verdict, message, advice):
        found.append({'check': check, 'verdict': verdict, 'message': message,
                      'advice': None if verdict == 'pass' else advice})

    wanted, ebp = result['recommended_enclosure'], result['ebp_hz']
    add('enclosure_type', 'warn' if wanted in ENCLOSURES and wanted != box.type else 'pass',
        'The EBP is unknown without Qes.' if ebp is None else f'The EBP of {ebp:.1f} Hz suggests: {wanted}. The box is '
        f'{box.type}.', f'Compare with a {wanted} box before you cut wood.')
    if not system.ported:
        add('sealed_qtc', 'warn' if result['qtc'] > WARN_QTC else 'pass',
            f"Qtc is {result['qtc']:.3f}, with a peak of {result['peak_db']:.1f} dB.",
            'Use a larger box, or cut the peak with the EQ. Never boost below it.')
    share = result['peak_excursion_mm'] / driver.xmax_mm
    add('cone_excursion', 'fail' if share > 1 + TOLERANCE else 'warn' if share >= WARN_XMAX_SHARE - TOLERANCE else 'pass',
        f"The cone moves {result['peak_excursion_mm']:.1f} mm one-way at {result['peak_excursion_mm_at_hz']:.1f} Hz, "
        f'{100 * share:.0f} % of Xmax ({driver.xmax_mm:g} mm).',
        f"Use at most {math.floor(result['max_amp_watts'])} W at 0 dBFS, lower the gain or the limiter, or raise the "
        'subsonic high-pass.')
    over = result['peak_power_w'] > driver.pe_rms_watts * (1 + TOLERANCE)
    add('rated_power', 'fail' if over else 'pass',
        f"The driver gets up to {result['peak_power_w']:.0f} W and is rated for {driver.pe_rms_watts:g} W.",
        f"Use at most {math.floor(result['max_amp_watts'])} W at 0 dBFS, or lower the gain or the limiter.")
    if driver.sensitivity_db_1w1m is not None:
        q = driver.qts if driver.qes is None else driver.qes
        gap = driver.sensitivity_db_1w1m - implied_sensitivity_db(driver.fs_hz, q, driver.vas_liters)
        add('driver_parameters', 'warn' if abs(gap) > WARN_SENSITIVITY_DB + TOLERANCE else 'pass',
            f'The stated sensitivity is {gap:+.1f} dB from the one that Fs, Vas and Q imply.',
            'Check the data sheet: it must be for 1 W, not for 2.83 V into a low impedance.')
    if not system.ported:
        return found
    tuning = box.tuning_hz
    add('subsonic_highpass', 'warn' if dsp.subsonic_hpf_hz > tuning else 'pass',
        f"The high-pass at {dsp.subsonic_hpf_hz:g} Hz meets the floor of {result['hpf_floor_hz']:g} Hz. Without it the "
        f"cone would move {result['unloading_excursion_mm']:.1f} mm at {result['unloading_excursion_mm_at_hz']:.1f} Hz, "
        f'below the tuning of {tuning:g} Hz.', 'Above the tuning it takes away the bass that the port is for.')
    fast = result['peak_port_velocity_mps']
    add('port_velocity', {'none': 'pass', 'chuffing': 'warn', 'compression': 'fail'}[result['port_risk']],
        f"The air in the port reaches {fast:.1f} m/s (Mach {result['peak_port_mach']:.3f}) at "
        f"{result['peak_port_velocity_mps_at_hz']:.1f} Hz; it can chuff from {CHUFFING_MPS:g} m/s.",
        f"Use more than {math.ceil(result['quiet_port_area_cm2'])} cm^2 of port, made longer for the same tuning, or "
        'less power.')
    length, edge = result['port_length_cm'], 10 * box.volume_liters ** (1 / 3)
    add('port_length', 'fail' if length <= 0 else 'warn' if length > WARN_LENGTH_EDGES * edge else 'pass',
        f'Each port is {length:.1f} cm long.' if length > 0 else 'The end corrections alone are longer than the port.',
        'Use a larger port area or a lower tuning.' if length <= 0 else 'It has to be folded: use a smaller port area, '
        'or a larger box.')
    pipe, limit = result['pipe_resonance_hz'], PIPE_CROSSOVER_RATIO * dsp.crossover_hz
    add('pipe_resonance', 'warn' if pipe < limit - TOLERANCE else 'pass',
        f'The port resonates like an organ pipe at {pipe:.0f} Hz; {PIPE_CROSSOVER_RATIO:g} times the crossover is '
        f'{limit:.0f} Hz.', 'Use a shorter port with less area, a lower crossover, or place the port at the back.')
    return found


def _tidy(values):
    return {name: round(value, 6) + 0.0 if type(value) is float else value for name, value in values.items()}


def analyze(system):
    """The report of a System as plain JSON types."""
    result = _measure(system)
    findings = _findings(system, result)
    verdict = _worst(item['verdict'] for item in findings)
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'name': system.name, 'verdict': verdict,
            'ok': verdict != 'fail', 'refused': False, 'applied': False, 'live_sound_changed': False,
            'inputs': system.to_dict(), 'results': _tidy(result), 'findings': findings, 'safety_note': SAFETY_NOTE}


def sweep(system, points_per_octave=3):
    """The report of ``analyze`` with ``points`` from 15 to 120 Hz, and at the tuning."""
    _whole(points_per_octave, 'points_per_octave', SWEEP_POINTS_PER_OCTAVE)
    box = _box(system)
    points = [_tidy(_point(system, box, item)) for item in _frequencies(system, SWEEP_LOW_HZ, points_per_octave)]
    return {**analyze(system), 'points_per_octave': points_per_octave, 'points': points}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _down(value):
    """To six decimals, as in the YAML, and never above the value."""
    return math.floor(round(value * 1e6, 3)) / 1e6 + 0.0


def _filter(kind, **parameters):
    return {'type': kind, 'parameters': parameters}


def camilladsp_config(system):
    """The configuration as a dict. It mixes two inputs to a mono subwoofer signal on both outputs, limiter last.

    What is rounded for the YAML is rounded to the safe side: gains and limiter down, the high-pass up.
    """
    dsp, filters = system.dsp, {}
    if dsp.subsonic_hpf_hz:
        filters['subsonic_highpass'] = _filter('BiquadCombo', type='ButterworthHighpass',
                                               freq=-_down(-dsp.subsonic_hpf_hz), order=dsp.subsonic_hpf_order)
    if dsp.gain_db < 0:
        filters['level_trim'] = _filter('Gain', gain=_down(dsp.gain_db), scale='dB', inverted=False, mute=False)
    for number, cut in enumerate(dsp.eq, 1):
        if cut.gain_db < 0:
            filters[f'eq_cut_{number}'] = _filter('Biquad', type='Peaking', freq=round(cut.freq_hz, 6),
                                                  gain=_down(cut.gain_db), q=round(cut.q, 6))
    if dsp.shelf_gain_db < 0:
        filters['low_shelf_cut'] = _filter('Biquad', type='Lowshelf', freq=round(dsp.shelf_freq_hz, 6),
                                           gain=_down(dsp.shelf_gain_db), q=_down(dsp.shelf_q))
    filters['output_limiter'] = _filter('Limiter', clip_limit=_down(dsp.limiter_dbfs), soft_clip=False)
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': CHANNELS, 'format': 'S32_LE'},
                    'playback': {'type': 'Stdout', 'channels': CHANNELS, 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'to_subwoofer': {'channels': {'in': CHANNELS, 'out': CHANNELS}, 'mapping': [
            {'dest': output, 'sources': [{'channel': source, 'gain': SUM_GAIN_DB} for source in range(CHANNELS)]}
            for output in range(CHANNELS)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'to_subwoofer'},
                     {'type': 'Filter', 'channels': list(range(CHANNELS)), 'names': list(filters)}]}


def lint_config(config, tuning_hz=None):
    """The report of the DSP linter of this repository. With a tuning, every output feeds a ported subwoofer."""
    options = {} if tuning_hz is None else {'ported_sub_channels': list(range(CHANNELS)), 'port_tuning_hz': tuning_hz}
    return lint_dsp_config(config, max_gain_db=0.0, **options)


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):                    # never as 1e-05, which YAML 1.1 reads as text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, list):
        return f"[{', '.join(map(_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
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
        else:
            yield f'{pad}{key}: {_scalar(item)}'


_YAML_HEAD = ('# Subwoofer protection: cut-only, limiter last. Calculated, not measured, and not applied.',
              '# The devices are neutral pipes: put your own capture and playback devices in their place.',
              '# There is no crossover in it. Keep the limiter as the last filter, and start with the volume down.')


def render_yaml(config):
    """The text of a configuration as ``camilladsp_config`` makes it."""
    return '\n'.join([*_YAML_HEAD, *_yaml_lines(config)]) + '\n'


def dsp_report(system):
    """The report of ``analyze`` with ``camilladsp_yaml``, ``camilladsp_config`` and ``linter``.

    It raises UnsafeDesignError if the verdict is fail. The text is read back, and what it says is what is checked.
    """
    report = analyze(system)
    if not report['ok']:
        failed = ', '.join(item['check'] for item in report['findings'] if item['verdict'] == 'fail')
        raise UnsafeDesignError(f'design: there is no configuration, because the verdict is fail: {failed}')
    config = camilladsp_config(system)
    text = render_yaml(config)
    again = parse_yaml(text)
    linted = lint_config(again, system.enclosure.tuning_hz)
    if again != config or linted['verdict'] != 'pass' or linted['violations'] or linted['warnings']:
        raise EnclosureAlignmentError('camilladsp: the configuration did not pass the DSP linter', 'unsafe_config')
    return {**report, 'camilladsp_yaml': text, 'camilladsp_config': config,
            'linter': {key: linted[key] for key in ('verdict', 'violations', 'warnings')}}


def emit_camilladsp_yaml(system):
    """The checked CamillaDSP configuration of a System as text."""
    return dsp_report(system)['camilladsp_yaml']


# ---- presets -------------------------------------------------------------------------------------
_PORTED_12 = {
    'driver': {'fs_hz': 28.0, 'qts': 0.36, 'qes': 0.39, 'vas_liters': 100.0, 'xmax_mm': 14.0, 'sd_cm2': 490.0,
               'pe_rms_watts': 400.0, 're_ohm': 3.4},
    'enclosure': {'type': 'ported', 'volume_liters': 85.0, 'tuning_hz': 28.0, 'port_diameter_cm': 14.0},
    'dsp': {'amp_watts': 250.0, 'subsonic_hpf_hz': 23.0, 'limiter_dbfs': -2.0}}
PRESETS = {
    'sealed_12in_compact_qtc071': {
        'description': '12 inch driver in a sealed box of 61.3 L with a flat Butterworth alignment',
        'driver': {'fs_hz': 24.0, 'qts': 0.45, 'qes': 0.49, 'vas_liters': 90.0, 'xmax_mm': 14.0, 'sd_cm2': 480.0,
                   'pe_rms_watts': 300.0, 're_ohm': 3.4},
        'enclosure': {'type': 'sealed', 'volume_liters': 61.3},
        'dsp': {'amp_watts': 100.0, 'limiter_dbfs': -1.5}},
    'ported_12in_garage_28hz_tuning': {
        'description': '12 inch driver in a ported box of 85 L, tuned to 28 Hz', **_PORTED_12},
    'ported_15in_high_output_24hz': {
        'description': '15 inch driver in a ported box of 190 L with two ports, tuned to 24 Hz',
        'driver': {'fs_hz': 24.0, 'qts': 0.32, 'qes': 0.34, 'vas_liters': 260.0, 'xmax_mm': 16.0, 'sd_cm2': 840.0,
                   'pe_rms_watts': 700.0, 're_ohm': 3.2},
        'enclosure': {'type': 'ported', 'volume_liters': 190.0, 'tuning_hz': 24.0, 'port_diameter_cm': 13.0,
                      'port_count': 2},
        'dsp': {'amp_watts': 400.0, 'crossover_hz': 70.0, 'subsonic_hpf_hz': 21.0,
                'shelf_freq_hz': 35.0, 'shelf_gain_db': -2.0, 'limiter_dbfs': -2.0}},
    'sealed_10in_under_bench_high_qtc': {
        'description': '10 inch driver in a small sealed box of 16 L under a bench, with its peak cut',
        'driver': {'fs_hz': 30.0, 'qts': 0.50, 'qes': 0.62, 'vas_liters': 40.0, 'xmax_mm': 12.0, 'sd_cm2': 330.0,
                   'pe_rms_watts': 200.0, 're_ohm': 3.6},
        'enclosure': {'type': 'sealed', 'volume_liters': 16.0},
        'dsp': {'amp_watts': 150.0, 'eq': [{'freq_hz': 75.0, 'gain_db': -1.5, 'q': 0.7}], 'limiter_dbfs': -1.5}},
    'unsafe_ported_no_subsonic': {
        'description': 'the ported 12 inch box without a subsonic high-pass. It is refused', **_PORTED_12,
        'dsp': {'amp_watts': 250.0, 'subsonic_hpf_hz': 0.0, 'limiter_dbfs': -2.0}},
    'unsafe_ported_subsonic_below_floor': {
        'description': 'the ported 12 inch box with the high-pass at 15 Hz, below the floor. It is refused', **_PORTED_12,
        'dsp': {'amp_watts': 250.0, 'subsonic_hpf_hz': 15.0, 'limiter_dbfs': -2.0}},
}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_system(name):
    """The System of a preset. The unsafe ones raise EnclosureAlignmentError."""
    values = copy.deepcopy(PRESETS[_choice(name, 'preset', tuple(PRESETS))])
    del values['description']
    return load_system({'name': name, **values})


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    driver, box, dsp = (report['inputs'][key] for key in _SECTIONS)
    result = report['results']
    title = f"Subwoofer enclosure alignment: {report['verdict'].upper()}"
    ebp = 'unknown' if result['ebp_hz'] is None else f"{result['ebp_hz']:.1f} Hz"
    lines = [
        title + (f" ({report['name']})" if report['name'] else ''),
        f"  Driver           Fs {driver['fs_hz']:g} Hz, Qts {driver['qts']:g}, Vas {driver['vas_liters']:g} L, Xmax "
        f"{driver['xmax_mm']:g} mm, {driver['pe_rms_watts']:g} W",
        f"  EBP              {ebp}, recommended box: {result['recommended_enclosure']}"]
    if box['type'] == 'sealed':
        lines += [f"  Box              sealed, {box['volume_liters']:g} L, alpha {result['alpha']:.3f}",
                  f"  Alignment        Qtc {result['qtc']:.3f}, Fc {result['fc_hz']:.1f} Hz, F3 {result['f3_hz']:.1f} Hz, "
                  f"peak {result['peak_db']:.1f} dB"]
    else:
        lines += [f"  Box              ported, {box['volume_liters']:g} L, Fb {box['tuning_hz']:g} Hz, alpha "
                  f"{result['alpha']:.3f}, h {result['tuning_ratio_h']:.3f}, QL {box['ql']:g}",
                  f"  Alignment        F3 {result['f3_hz']:.1f} Hz",
                  f"  Port             {box['port_count']} x {result['port_diameter_cm']:.1f} cm, "
                  f"{result['port_length_cm']:.1f} cm long, pipe resonance {result['pipe_resonance_hz']:.0f} Hz",
                  f"  Port air         {result['peak_port_velocity_mps']:.1f} m/s (Mach {result['peak_port_mach']:.3f}) at "
                  f"{result['peak_port_velocity_mps_at_hz']:.1f} Hz"]
    corner = dsp['subsonic_hpf_hz']
    without = (f"; without high-pass {result['unprotected_peak_excursion_mm']:.1f} mm at "
               f"{result['unprotected_peak_excursion_mm_at_hz']:.1f} Hz") if corner else ''
    lines += [
        f"  Group delay      at most {result['peak_group_delay_ms']:.1f} ms at "
        f"{result['peak_group_delay_ms_at_hz']:.1f} Hz (box alone)",
        f"  Cone             {result['peak_excursion_mm']:.1f} mm at {result['peak_excursion_mm_at_hz']:.1f} Hz{without}",
        f"  Protection       high-pass {f'{corner:g} Hz' if corner else 'none'}, limiter {dsp['limiter_dbfs']:g} dBFS, "
        f"{dsp['amp_watts']:g} W at 0 dBFS",
        'Checks:']
    for item in report['findings']:
        lines.append(f"  [{item['verdict'].upper()}] {item['check']}: {item['message']}")
        if item['advice']:
            lines.append(f"         -> {item['advice']}")
    if 'points' in report:
        ported = box['type'] == 'ported'
        lines.append('      Hz  box dB  delay ms  cone mm  no HPF mm  max SPL  limited by' + ('   port m/s' if ported else ''))
        lines += [f"  {item['frequency_hz']:>6.1f} {round(item['response_db'], 1) + 0.0:>7.1f} {item['group_delay_ms']:>9.1f} "
                  f"{item['excursion_mm']:>8.2f} {item['unprotected_excursion_mm']:>10.2f} {item['max_spl_db']:>8.1f}  "
                  + (f"{item['limited_by']:<11} {item['port_velocity_mps']:>9.1f}" if ported else item['limited_by'])
                  for item in report['points']]
    return '\n'.join([*lines, report['safety_note']])


def _refusal_text(report):
    return f"Subwoofer enclosure alignment: REFUSED ({report['name']})\n  {report['error']['message']}"


def _emit(text, name='stdout'):
    """Print a text. A reader that has stopped, like head, is no error; another loss of a report is one."""
    stream = getattr(sys, name)
    if stream is None:                              # as with a closed descriptor
        return
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if name == 'stdout' and not isinstance(error, BrokenPipeError):
            raise EnclosureAlignmentError(f"output: {error.strerror or 'cannot be written'}",
                                          'file_unwritable') from None


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """Refuse wrong arguments like every other input."""
        raise EnclosureAlignmentError(f"arguments: {ascii(' '.join(message.split()))[1:-1]}", 'invalid_arguments')


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.subwoofer_enclosure_alignment_engine', allow_abbrev=False,
        description='Work out a sealed or ported subwoofer box and its protection. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 refused or wrong arguments (with --all: the highest).')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for name, text in (('analyze', 'alignment, port, excursion and checks'),
                       ('sweep', 'the same with a table from 15 to 120 Hz'),
                       ('emit-yaml', 'the protection as a CamillaDSP configuration')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        which = command.add_mutually_exclusive_group(required=True)
        which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        which.add_argument('--input', metavar='FILE', help='JSON file, or - for the standard input')
        if name != 'emit-yaml':
            which.add_argument('--all', action='store_true', help='every preset, also the unsafe ones')
        if name == 'sweep':
            command.add_argument('--points-per-octave', type=int, default=3, metavar='N',
                                 help=f"{', '.join(map(str, SWEEP_POINTS_PER_OCTAVE))} (default 3)")
        command.add_argument('--json', action='store_true', help='print JSON')
    command = commands.add_parser('presets', help='list the presets', description='list the presets',
                                  allow_abbrev=False)
    command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _run_all(options, report_of):
    reports, code = [], 0
    for name in PRESETS:
        try:
            reports.append(report_of(preset_system(name)))
            code = max(code, 0 if reports[-1]['ok'] else 1)
        except EnclosureAlignmentError as error:
            reports.append({**error_payload(error), 'name': name})
            code = 2
    if options.json:
        _emit(_json({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'ok': code == 0, 'reports': reports}))
    else:
        _emit('\n\n'.join(_refusal_text(item) if item['refused'] else _report_text(item) for item in reports))
    return code


def _run(options):
    if options.command == 'presets':
        _emit(_json(list_presets()) if options.json else '\n'.join(
            ['Presets:', *(f"  {name:<36} {values['description']}" for name, values in PRESETS.items())]))
        return 0

    def report_of(system):
        if options.command == 'emit-yaml':
            return dsp_report(system)
        return sweep(system, options.points_per_octave) if options.command == 'sweep' else analyze(system)

    if getattr(options, 'all', False):
        return _run_all(options, report_of)
    report = report_of(read_system(options.input) if options.input is not None else preset_system(options.preset))
    if options.json:
        _emit(_json(report))
    else:
        _emit(report['camilladsp_yaml'].rstrip('\n') if options.command == 'emit-yaml' else _report_text(report))
    return 0 if report['ok'] else 1


def main(argv=None):
    """Run one command. 0 is pass or warn, 1 fail, 2 refused."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        return _run(_parser().parse_args(argv))
    except EnclosureAlignmentError as error:
        if '--json' in argv and error.code != 'file_unwritable':
            _emit(_json(error_payload(error)))
        _emit(f'error: {error.message}', 'stderr')
        return 1 if isinstance(error, UnsafeDesignError) else 2


if __name__ == '__main__':
    sys.exit(main())
