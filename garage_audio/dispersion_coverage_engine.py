"""Speaker dispersion, crossover directivity, listening-zone coverage and aiming for a garage (stdlib only).

* ``evaluate_zone_coverage(speakers, zones)`` calculates the direct level of 1 to 8 aimed speakers in 1 to 16 named
  zones, from 125 Hz to 16 kHz, and judges it.
* ``optimize_speaker_aim(speakers, zones)`` searches for the azimuth and tilt of each speaker that make it most even.
* ``analyze_directivity(speakers)`` judges the handover from woofer to tweeter or horn.
* ``evaluate_preset``, ``optimize_preset`` and ``directivity_preset`` do the same for a preset; ``load_config`` parses
  JSON. The parts are there on their own too: ``bessel_j1``, ``piston_directivity``, ``piston_directivity_db``,
  ``horn_directivity_db``, ``crossover_match``, ``aim_vector``, ``listening_geometry`` and ``distance_loss_db``.

Speakers and zones are dicts, or ``Speaker`` and ``Zone``. All reports are plain JSON values.

Coordinates, in metres and degrees:

* +X is to the right, +Y forward into the depth of the room, +Z up.
* ``azimuth_deg`` 0 looks along +Y and is positive clockwise as seen from above, so 90 looks along +X.
* ``tilt_deg`` 0 is horizontal, and a negative tilt points down.
* Seen from the speaker, ``h_angle_deg`` is positive to the right of its axis and ``v_angle_deg`` above it, as azimuth
  and elevation in its own frame: cos(theta) = cos(h) * cos(v).

Models:

* Woofer and dome: D = 2 J1(ka sin t) / (ka sin t), with k = 2 pi f / c and a = half the effective diameter. Behind the
  baffle, where this formula does not hold, the value at 90 degrees stays and up to 20 dB is taken off for the shadow
  of the box, less at low frequencies.
* Horn and waveguide: -6 dB at half of the nominal included angle, growing with the square of the angle, and horizontal
  and vertical in dB added. Below ``pattern_cutoff_hz`` the pattern widens in proportion to the wavelength.
* No direction is ever below -40 dB, so a null of the Bessel function stays finite.
* Woofer and tweeter are summed in phase with the weights of an LR4 crossover. Speakers are summed by power.
* The level of a zone is the power mean over the eight octave bands; ``hf_tilt_db`` is its 8 kHz less its 1 kHz level.

Safety. An unsafe value is a finding with severity FAIL: any gain above 0 dB, a tweeter high-pass below 800 Hz or none
with active bi-amping, a limiter outside -12.0 to -0.1 dBFS, a delay outside 0 to 20 ms, a play cap of 0 or less or
above 240 min. A forbidden boost is calculated as 0 dB, so it never makes a result look better. Values that are no
finite numbers (bools too), impossible dimensions and unknown fields raise ``DispersionCoverageError``, a ValueError.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import re
import statistics
import sys
from typing import Optional

SCHEMA_VERSION = 1
KIND = 'dispersion_coverage'

BANDS_HZ = (125, 250, 500, 1000, 2000, 4000, 8000, 16000)
TILT_LOW_HZ, TILT_HIGH_HZ = 1000, 8000
SPEED_OF_SOUND_MPS = 343.0
FLOOR_DB = -40.0
BESSEL_SERIES_MAX = 12.0
BEAMWIDTH_EDGE_DB = -6.0
REAR_SHADOW_DB, REAR_SHADOW_HZ = 20.0, 500.0
MIN_DISTANCE_M = 0.25
DOME_TYPES, HORN_TYPES = ('dome', 'piston'), ('horn', 'waveguide')
HF_TYPES = DOME_TYPES + HORN_TYPES

# Judgements.
SEVERITIES = ('PASS', 'WARN', 'FAIL')
MISMATCH_ANGLES_DEG = (30.0, 45.0, 60.0)
WARN_KA, WARN_STEP_DB = 2.0, 4.0
WARN_VERTICAL_DEG, WARN_HF_ROLLOFF_DB, WARN_SPREAD_DB = 35.0, 8.0, 10.0

# Hard bounds. A value outside is a FAIL.
MAX_GAIN_DB = 0.0
MIN_TWEETER_HPF_HZ = 800.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
DELAY_RANGE_MS = (0.0, 20.0)                # audio_config.ALIGNMENT_LIMITS['delay_ms']
PLAY_CAP_MAX_MIN = 240.0

# What is physically plausible, both ends allowed. A value outside is refused.
LIMITS = {
    'x': (-100.0, 100.0, 'm'), 'y': (-100.0, 100.0, 'm'), 'z': (-100.0, 100.0, 'm'), 'z_ear': (-100.0, 100.0, 'm'),
    'azimuth_deg': (-180.0, 180.0, 'degrees'), 'tilt_deg': (-90.0, 90.0, 'degrees'),
    'woofer_diameter_mm': (20.0, 1000.0, 'mm'), 'tweeter_diameter_mm': (5.0, 200.0, 'mm'),
    'diameter_mm': (1.0, 2000.0, 'mm'), 'crossover_hz': (100.0, 20000.0, 'Hz'), 'freq_hz': (1.0, 100000.0, 'Hz'),
    'h_dispersion_deg': (5.0, 180.0, 'degrees'), 'v_dispersion_deg': (5.0, 180.0, 'degrees'),
    'pattern_cutoff_hz': (20.0, 20000.0, 'Hz'), 'spl_1m_db': (40.0, 140.0, 'dB'), 'q': (0.1, 20.0, ''),
    'mount_azimuth_deg': (-180.0, 180.0, 'degrees'), 'azimuth_swing_deg': (0.0, 90.0, 'degrees'),
    'tilt_min_deg': (-90.0, 45.0, 'degrees'), 'tilt_max_deg': (-90.0, 45.0, 'degrees'),
    'speed_of_sound_mps': (300.0, 400.0, 'm/s'), 'angle_deg': (-360.0, 360.0, 'degrees'),
    'distance_m': (0.0, 1000.0, 'm')}
MIN_GAIN_DB = -60.0
MAX_SPEAKERS, MAX_ZONES, MAX_EQ_BANDS, MAX_NAME = 8, 16, 16, 64
MAX_JSON_BYTES, MAX_JSON_DEPTH = 1024 * 1024, 32

# The aiming search.
COARSE_STEP_DEG, FINE_STEPS_DEG, MAX_PASSES = 10.0, (5.0, 2.0, 1.0, 0.5), 6
WEIGHTS = {'spread_db': 1.0, 'hf_spread_db': 0.5, 'worst_hf_rolloff_db': 1.0, 'mean_hf_rolloff_db': 0.5}
TRIM_STEP_DB, MAX_EXTRA_CUT_DB, LOWEST_TRIM_DB, TRIM_COST = 0.5, 6.0, -24.0, 0.05

ASSUMPTIONS = (
    'Only the direct sound is calculated. Reflections make a real garage more even in the bass and mids.',
    'The absorption of air is not counted. At 16 kHz it can cost more than 1 dB in 10 m.',
    'Things in the way, such as a car on the lift, are not known here.',
    'Speakers are summed by power, so comb filtering between them is not shown.',
    'The drivers are ideal pistons and horns. A measured polar plot comes first.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never '
               'boost the treble to reach places off the axis: aim the speaker, or add one.')


class DispersionCoverageError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a DispersionCoverageError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    try:
        good = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        good = False
    if not good:
        raise DispersionCoverageError(f'{name}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def _number(value, name, label=None):
    low, high, unit = LIMITS[name]
    number = _finite(value, label or name)
    if not low <= number <= high:
        raise DispersionCoverageError(f'{label or name}: must be from {low:g} to {high:g} {unit}'.rstrip())
    return number


def _gain(value, label):
    """A gain of any height, as a boost is a finding and no refusal, but not below -60 dB."""
    number = _finite(value, label)
    if number < MIN_GAIN_DB:
        raise DispersionCoverageError(f'{label}: must not be below {MIN_GAIN_DB:g} dB')
    return number


def _text(value, label):
    if type(value) is not str or not 0 < len(value) <= MAX_NAME or not value.isprintable() or not value.strip():
        raise DispersionCoverageError(f'{label}: must be a printable text of 1 to {MAX_NAME} characters')
    return value


def _fields(value, cls, label):
    """A dict with the fields of a dataclass, none missing and none unknown."""
    if type(value) is not dict:
        raise DispersionCoverageError(f'{label}: must be an object')
    fields = {field.name: field for field in dataclasses.fields(cls)}
    for name in value:
        if name not in fields:
            raise DispersionCoverageError(f'{label}: has the unknown field {str(name)[:MAX_NAME]!r}', 'unknown_field')
    for name, field in fields.items():
        if name not in value and field.default is dataclasses.MISSING:
            raise DispersionCoverageError(f'{label}.{name}: is required', 'missing_field')
    return value


@dataclasses.dataclass(frozen=True)
class EqBand:
    """One peaking filter. ``gain_db`` above 0 is accepted here and judged as a FAIL."""
    freq_hz: float
    gain_db: float
    q: float = 1.0

    def __post_init__(self):
        object.__setattr__(self, 'freq_hz', _number(self.freq_hz, 'freq_hz'))
        object.__setattr__(self, 'gain_db', _gain(self.gain_db, 'gain_db'))
        object.__setattr__(self, 'q', _number(self.q, 'q'))


@dataclasses.dataclass(frozen=True)
class Speaker:
    """One two-way speaker: where it is, where it looks, its drivers and its DSP values.

    ``woofer_diameter_mm`` and ``tweeter_diameter_mm`` are effective diameters, about the cone with half of the
    surround. A dome needs ``tweeter_diameter_mm``; a horn needs both dispersion angles. ``spl_1m_db`` is the level at
    1 m on the axis in each band before trim and EQ. The mount can swing ``azimuth_swing_deg`` to both sides of
    ``mount_azimuth_deg`` (default: the present azimuth) and tilt from ``tilt_min_deg`` to ``tilt_max_deg``.
    """
    name: str
    x: float
    y: float
    z: float
    woofer_diameter_mm: float
    crossover_hz: float
    azimuth_deg: float = 0.0
    tilt_deg: float = 0.0
    hf_type: str = 'dome'
    tweeter_diameter_mm: Optional[float] = None
    h_dispersion_deg: Optional[float] = None
    v_dispersion_deg: Optional[float] = None
    pattern_cutoff_hz: Optional[float] = None
    spl_1m_db: float = 90.0
    trim_db: float = 0.0
    eq_bands: tuple = ()
    active_biamp: bool = False
    tweeter_hpf_hz: Optional[float] = None
    limiter_dbfs: float = -1.0
    delay_ms: float = 0.0
    mount_azimuth_deg: Optional[float] = None
    azimuth_swing_deg: float = 45.0
    tilt_min_deg: float = -45.0
    tilt_max_deg: float = 10.0

    def __post_init__(self):
        def put(name, value):
            object.__setattr__(self, name, value)
        put('name', _text(self.name, 'name'))
        if type(self.hf_type) is not str or self.hf_type not in HF_TYPES:
            raise DispersionCoverageError(f"hf_type: must be one of {', '.join(HF_TYPES)}")
        if type(self.active_biamp) is not bool:
            raise DispersionCoverageError('active_biamp: must be true or false')
        horn = self.hf_type in HORN_TYPES
        needed = ('h_dispersion_deg', 'v_dispersion_deg') if horn else ('tweeter_diameter_mm',)
        foreign = ('tweeter_diameter_mm',) if horn else ('h_dispersion_deg', 'v_dispersion_deg', 'pattern_cutoff_hz')
        for name in needed:
            if getattr(self, name) is None:
                raise DispersionCoverageError(f'{name}: is required for a {self.hf_type}', 'missing_field')
        for name in foreign:
            if getattr(self, name) is not None:
                raise DispersionCoverageError(f'{name}: does not belong to a {self.hf_type}')
        optional = {'tweeter_diameter_mm', 'h_dispersion_deg', 'v_dispersion_deg', 'pattern_cutoff_hz',
                    'mount_azimuth_deg'}
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name in LIMITS and not (value is None and field.name in optional):
                put(field.name, _number(value, field.name))
        if self.tilt_min_deg > self.tilt_max_deg:
            raise DispersionCoverageError('tilt_min_deg: must not be above tilt_max_deg')
        put('trim_db', _gain(self.trim_db, 'trim_db'))
        for name in ('limiter_dbfs', 'delay_ms', *(('tweeter_hpf_hz',) if self.tweeter_hpf_hz is not None else ())):
            put(name, _finite(getattr(self, name), name))
        if type(self.eq_bands) not in (list, tuple) or len(self.eq_bands) > MAX_EQ_BANDS:
            raise DispersionCoverageError(f'eq_bands: must be a list of at most {MAX_EQ_BANDS} bands')
        put('eq_bands', tuple(_item(band, EqBand, f'eq_bands[{index}]') for index, band in enumerate(self.eq_bands)))

    @property
    def is_horn(self):
        """Whether the treble comes from a horn or waveguide."""
        return self.hf_type in HORN_TYPES


@dataclasses.dataclass(frozen=True)
class Zone:
    """A named place where somebody listens, at the height of the ears."""
    name: str
    x: float
    y: float
    z_ear: float

    def __post_init__(self):
        object.__setattr__(self, 'name', _text(self.name, 'name'))
        for name in ('x', 'y', 'z_ear'):
            object.__setattr__(self, name, _number(getattr(self, name), name))


def _item(value, cls, label):
    if isinstance(value, cls):
        return value
    _fields(value, cls, label)
    try:
        return cls(**value)
    except DispersionCoverageError as error:
        raise DispersionCoverageError(f'{label}.{error.message}', error.code) from None


def _items(values, cls, label, most):
    if type(values) not in (list, tuple) or not 0 < len(values) <= most:
        raise DispersionCoverageError(f'{label}: must be a list of 1 to {most} items')
    items = tuple(_item(value, cls, f'{label}[{index}]') for index, value in enumerate(values))
    if len({item.name for item in items}) != len(items):
        raise DispersionCoverageError(f'{label}: must have different names')
    return items


# ---- numbers -------------------------------------------------------------------------------------
def _plain(value):
    """JSON types with rounded numbers."""
    if dataclasses.is_dataclass(value):
        return {field.name: _plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return round(value, 6) + 0.0 if type(value) is float else value


def _shown(value, spec='g'):
    """A number for a text, short if that is exact. 799.9999 must not read as 800, nor a trim of -0.25 as -0.2."""
    text = format(value, spec)
    return text if float(text) == value else repr(value)


def _amplitude_db(amplitude):
    """20 log10, never below the floor."""
    return max(FLOOR_DB, 20 * math.log10(amplitude)) if amplitude > 0 else FLOOR_DB


def _power_db(power):
    return 10 * math.log10(power)


# ---- directivity ---------------------------------------------------------------------------------
def bessel_j1(x):
    """The Bessel function J1, with an error below 1e-10.

    The power series up to |x| = 12; above it the expansion of Hankel, stopped at its smallest term.
    """
    x = _finite(x, 'x')
    size = abs(x)
    if size <= BESSEL_SERIES_MAX:
        term = total = size / 2
        square = term * term
        for index in range(1, 80):
            term *= -square / (index * (index + 1))
            total += term
            if abs(term) < 1e-18:
                break
    else:
        # P and Q collect a_k / x^k with the signs + + - -, a_k = a_(k-1) * (4 - (2k-1)^2) / (8k).
        term, parts = 1.0, [1.0, 0.0]
        for index in range(1, 60):
            following = term * (4 - (2 * index - 1) ** 2) / (8 * index * size)
            if abs(following) >= abs(term) or abs(following) < 1e-18:
                break
            term = following
            parts[index % 2] += term if index % 4 < 2 else -term
        sine, cosine = math.sin(size), math.cos(size)
        # cos(x - 3 pi / 4) and sin(x - 3 pi / 4), each times sqrt(2)
        total = (parts[0] * (sine - cosine) + parts[1] * (sine + cosine)) / math.sqrt(math.pi * size)
    return total if x >= 0 else -total


def ka_value(diameter_mm, freq_hz, speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """k * a, the circumference of the piston in wavelengths. From about 2 up it beams."""
    radius = _number(diameter_mm, 'diameter_mm') / 1000 / 2
    return 2 * math.pi * _number(freq_hz, 'freq_hz') / _number(speed_of_sound_mps, 'speed_of_sound_mps') * radius


def _piston(ka, sine):
    x = ka * sine
    return 1.0 if abs(x) < 1e-8 else 2 * bessel_j1(x) / x


def piston_directivity(diameter_mm, freq_hz, theta_deg, speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """D = 2 J1(ka sin t) / (ka sin t), signed: 1 on the axis and negative in every second lobe."""
    angle = math.radians(_number(theta_deg, 'angle_deg', 'theta_deg'))
    return _piston(ka_value(diameter_mm, freq_hz, speed_of_sound_mps), math.sin(angle))


def piston_directivity_db(diameter_mm, freq_hz, theta_deg, speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """20 log10 |D|, from -40 to 0 dB."""
    return _amplitude_db(abs(piston_directivity(diameter_mm, freq_hz, theta_deg, speed_of_sound_mps)))


def _half_angle(dispersion, freq, cutoff):
    if cutoff is not None and freq < cutoff:
        dispersion = min(360.0, dispersion * cutoff / freq)
    return dispersion / 2


def _horn_db(h_angle, v_angle, freq, h_dispersion, v_dispersion, cutoff):
    loss = ((h_angle / _half_angle(h_dispersion, freq, cutoff)) ** 2
            + (v_angle / _half_angle(v_dispersion, freq, cutoff)) ** 2)
    return max(FLOOR_DB, BEAMWIDTH_EDGE_DB * loss) + 0.0


def horn_directivity_db(h_angle_deg, v_angle_deg, freq_hz, h_dispersion_deg, v_dispersion_deg, pattern_cutoff_hz=None):
    """The level of a constant-directivity horn, from -40 to 0 dB; exactly -6 dB at half of a nominal angle."""
    return _horn_db(_number(h_angle_deg, 'angle_deg', 'h_angle_deg'), _number(v_angle_deg, 'angle_deg', 'v_angle_deg'),
                    _number(freq_hz, 'freq_hz'), _number(h_dispersion_deg, 'h_dispersion_deg'),
                    _number(v_dispersion_deg, 'v_dispersion_deg'),
                    None if pattern_cutoff_hz is None else _number(pattern_cutoff_hz, 'pattern_cutoff_hz'))


def _boxed_piston(diameter, freq, theta, speed):
    """|D| in dB of a piston in a box, for a theta from 0 to 180."""
    level = piston_directivity_db(diameter, freq, min(theta, 90.0), speed)
    if theta > 90:
        ratio = (freq / REAR_SHADOW_HZ) ** 2
        level += REAR_SHADOW_DB * math.cos(math.radians(theta)) * ratio / (1 + ratio)
    return max(FLOOR_DB, level)


def _theta(h_angle, v_angle):
    cosine = math.cos(math.radians(h_angle)) * math.cos(math.radians(v_angle))
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _driver_levels(speaker, freq, h_angle, v_angle, theta, speed):
    woofer = _boxed_piston(speaker.woofer_diameter_mm, freq, theta, speed)
    if speaker.is_horn:
        return woofer, _horn_db(h_angle, v_angle, freq, speaker.h_dispersion_deg, speaker.v_dispersion_deg,
                                speaker.pattern_cutoff_hz)
    return woofer, _boxed_piston(speaker.tweeter_diameter_mm, freq, theta, speed)


def _speaker_db(speaker, freq, h_angle, v_angle, theta, speed):
    woofer, treble = _driver_levels(speaker, freq, h_angle, v_angle, theta, speed)
    share = 1 / (1 + (freq / speaker.crossover_hz) ** 4)        # LR4: the two weights add up to 1
    return _amplitude_db(share * 10 ** (woofer / 20) + (1 - share) * 10 ** (treble / 20))


def crossover_match(speaker, speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """How well the woofer hands over to the tweeter or horn at the crossover, as a dict.

    ``steps`` has the level of the tweeter less that of the woofer to the side, and ``vertical_step_db`` the same
    upwards. ``mismatch`` counts ka and the steps to the side.
    """
    speaker = _item(speaker, Speaker, 'speaker')
    speed = _number(speed_of_sound_mps, 'speed_of_sound_mps')
    freq = speaker.crossover_hz
    steps = []
    for angle in MISMATCH_ANGLES_DEG:
        woofer, treble = _driver_levels(speaker, freq, angle, 0.0, angle, speed)
        above_woofer, above_treble = _driver_levels(speaker, freq, 0.0, angle, angle, speed)
        steps.append({'angle_deg': angle, 'woofer_db': woofer, 'hf_db': treble, 'step_db': treble - woofer,
                      'vertical_step_db': above_treble - above_woofer})
    ka = ka_value(speaker.woofer_diameter_mm, freq, speed)
    largest = max(abs(step['step_db']) for step in steps)
    return {'crossover_hz': freq, 'woofer_ka': ka, 'steps': steps, 'max_step_db': largest,
            'mismatch': ka >= WARN_KA or largest >= WARN_STEP_DB}


# ---- geometry ------------------------------------------------------------------------------------
def _axes(azimuth, tilt):
    """The unit vectors to the front, right and top of a speaker."""
    sin_a, cos_a = math.sin(math.radians(azimuth)), math.cos(math.radians(azimuth))
    sin_t, cos_t = math.sin(math.radians(tilt)), math.cos(math.radians(tilt))
    return ((sin_a * cos_t, cos_a * cos_t, sin_t), (cos_a, -sin_a, 0.0), (-sin_a * sin_t, -cos_a * sin_t, cos_t))


def aim_vector(azimuth_deg, tilt_deg):
    """The unit vector (x, y, z) in which a speaker looks."""
    return _axes(_number(azimuth_deg, 'azimuth_deg'), _number(tilt_deg, 'tilt_deg'))[0]


def _geometry(offset, azimuth, tilt):
    distance = math.hypot(*offset)
    if distance < 1e-9:                     # no direction: as on the axis
        return distance, 0.0, 0.0, 0.0
    front, right, up = (sum(a * b for a, b in zip(axis, offset)) / distance for axis in _axes(azimuth, tilt))
    front, right, up = (0.0 if abs(value) < 1e-12 else value for value in (front, right, up))
    return (distance, math.degrees(math.atan2(right, front)), math.degrees(math.atan2(up, math.hypot(front, right))),
            math.degrees(math.atan2(math.hypot(right, up), front)))


def listening_geometry(position, azimuth_deg, tilt_deg, listener):
    """Distance and angles from a speaker at (x, y, z) to a listener at (x, y, z)."""
    points = []
    for label, point in (('position', position), ('listener', listener)):
        if type(point) not in (list, tuple) or len(point) != 3:
            raise DispersionCoverageError(f'{label}: must be x, y and z')
        points.append([_number(value, axis, f'{label}.{axis}') for value, axis in zip(point, 'xyz')])
    offset = [there - here for here, there in zip(*points)]
    found = _geometry(offset, _number(azimuth_deg, 'azimuth_deg'), _number(tilt_deg, 'tilt_deg'))
    return dict(zip(('distance_m', 'h_angle_deg', 'v_angle_deg', 'theta_deg'), found))


def distance_loss_db(distance_m):
    """20 log10(distance / 1 m); below 0.25 m it does not get louder any more."""
    return 20 * math.log10(max(_number(distance_m, 'distance_m'), MIN_DISTANCE_M))


# ---- coverage ------------------------------------------------------------------------------------
def _eq_db(band, freq):
    """The level of a peaking filter; a boost counts as 0 dB."""
    gain = min(MAX_GAIN_DB, band.gain_db)
    ratio, root = freq / band.freq_hz, 10 ** (gain / 40)
    even = (1 - ratio ** 2) ** 2
    return _power_db((even + (ratio * root / band.q) ** 2) / (even + (ratio / root / band.q) ** 2))


def _source_levels(speaker):
    """The level in each band at 1 m on the axis, with every cut and without any boost."""
    base = speaker.spl_1m_db + min(MAX_GAIN_DB, speaker.trim_db)
    return [base + sum(_eq_db(band, freq) for band in speaker.eq_bands) for freq in BANDS_HZ]


def _paths(speaker, zones, source, speed, aim=None):
    """For each zone the geometry and the level in each band, of one speaker."""
    azimuth, tilt = aim or (speaker.azimuth_deg, speaker.tilt_deg)
    paths = []
    for zone in zones:
        found = _geometry((zone.x - speaker.x, zone.y - speaker.y, zone.z_ear - speaker.z), azimuth, tilt)
        loss = 20 * math.log10(max(found[0], MIN_DISTANCE_M))
        paths.append((found, loss, [level - loss + _speaker_db(speaker, freq, *found[1:], speed)
                                    for level, freq in zip(source, BANDS_HZ)]))
    return paths


def _powers(paths):
    return [[10 ** (level / 10) for level in levels] for _, _, levels in paths]


def _zone_levels(powers, cuts=None):
    """For each zone the level in each band, summed over the speakers by power."""
    factors = [10 ** (cut / 10) for cut in cuts or [0.0] * len(powers)]
    return [[_power_db(sum(factor * value for factor, value in zip(factors, values))) for values in zip(*rows)]
            for rows in zip(*powers)]


def _mean_level(levels):
    return _power_db(statistics.fmean(10 ** (level / 10) for level in levels))


def _tilt(levels):
    return levels[BANDS_HZ.index(TILT_HIGH_HZ)] - levels[BANDS_HZ.index(TILT_LOW_HZ)]


def _metrics(levels):
    """Evenness over the zones, from the level in each band of each zone."""
    totals, rolloffs = [_mean_level(item) for item in levels], [max(0.0, -_tilt(item)) for item in levels]
    spreads = [max(band) - min(band) for band in zip(*levels)]
    return {'mean_spl_db': statistics.fmean(totals), 'min_spl_db': min(totals), 'max_spl_db': max(totals),
            'spread_db': max(totals) - min(totals), 'std_dev_db': statistics.pstdev(totals),
            'hf_spread_db': spreads[BANDS_HZ.index(TILT_HIGH_HZ)],
            'worst_hf_rolloff_db': max(rolloffs), 'mean_hf_rolloff_db': statistics.fmean(rolloffs),
            'band_spread_db': {str(freq): spread for freq, spread in zip(BANDS_HZ, spreads)}}


def _bands(levels):
    return {str(freq): level for freq, level in zip(BANDS_HZ, levels)}


def _coverage(speakers, zones, speed):
    paths = [_paths(speaker, zones, _source_levels(speaker), speed) for speaker in speakers]
    levels = _zone_levels([_powers(item) for item in paths])
    rows = []
    for index, zone in enumerate(zones):
        shares = []
        for speaker, item in zip(speakers, paths):
            (distance, h_angle, v_angle, theta), loss, bands = item[index]
            shares.append({'speaker': speaker.name, 'distance_m': distance, 'distance_loss_db': loss,
                           'h_angle_deg': h_angle, 'v_angle_deg': v_angle, 'theta_deg': theta,
                           'spl_db': _mean_level(bands), 'band_spl_db': _bands(bands)})
        main = max(shares, key=lambda share: share['spl_db'])
        rows.append({'zone': zone.name, 'x': zone.x, 'y': zone.y, 'z_ear': zone.z_ear,
                     'spl_db': _mean_level(levels[index]), 'hf_tilt_db': _tilt(levels[index]),
                     'band_spl_db': _bands(levels[index]), 'main_speaker': main['speaker'],
                     'main_v_angle_deg': main['v_angle_deg'], 'speakers': shares})
    metrics = _metrics(levels)
    metrics['worst_vertical_deg'] = max(abs(row['main_v_angle_deg']) for row in rows)
    return rows, metrics


# ---- judgement -----------------------------------------------------------------------------------
def _finding(code, severity, subject, message):
    return {'code': code, 'severity': severity, 'subject': subject, 'message': message}


def _judge_safety(speakers, play_cap):
    found = []

    def fail(code, subject, message):
        found.append(_finding(code, 'FAIL', subject, message))
    if not 0 < play_cap <= PLAY_CAP_MAX_MIN:
        fail('PLAY_CAP_FAIL', 'play_cap_min',
             f'The play cap is {_shown(play_cap)} min. It must be above 0 and at most {PLAY_CAP_MAX_MIN:g} min.')
    for speaker in speakers:
        gains = [('trim', speaker.trim_db)] + [(f'EQ at {band.freq_hz:g} Hz', band.gain_db)
                                               for band in speaker.eq_bands]
        for label, gain in gains:
            if gain > MAX_GAIN_DB:
                fail('POSITIVE_GAIN_FORBIDDEN', speaker.name,
                     f'{label} is {gain:+g} dB. Only cuts are allowed: a boost for places off the axis overloads the '
                     'tweeter and is loudest on the axis. It is calculated as 0 dB here.')
        highpass = speaker.tweeter_hpf_hz
        if highpass is None and speaker.active_biamp:
            fail('UNSAFE_TWEETER_HPF_FAIL', speaker.name,
                 f'Active bi-amping without a tweeter high-pass. It needs one at {MIN_TWEETER_HPF_HZ:g} Hz or higher.')
        elif highpass is not None and highpass < MIN_TWEETER_HPF_HZ:
            fail('UNSAFE_TWEETER_HPF_FAIL', speaker.name,
                 f'The tweeter high-pass is at {_shown(highpass)} Hz. It must be at {MIN_TWEETER_HPF_HZ:g} Hz or '
                 'higher.')
        low, high = LIMITER_RANGE_DBFS
        if not low <= speaker.limiter_dbfs <= high:
            fail('LIMITER_RANGE_FAIL', speaker.name,
                 f'The limiter is at {_shown(speaker.limiter_dbfs)} dBFS. It must be from {low:.1f} to {high:.1f} '
                 'dBFS.')
        low, high = DELAY_RANGE_MS
        if not low <= speaker.delay_ms <= high:
            fail('DELAY_RANGE_FAIL', speaker.name,
                 f'The delay is {_shown(speaker.delay_ms)} ms. It must be from {low:g} to {high:g} ms.')
    return found


def _judge_directivity(speakers, matches):
    found = []
    for speaker, match in zip(speakers, matches):
        if match['mismatch']:
            found.append(_finding(
                'DIRECTIVITY_MISMATCH_WARN', 'WARN', speaker.name,
                f"At {match['crossover_hz']:g} Hz the woofer has ka {match['woofer_ka']:.2f} (limit {WARN_KA:g}) and "
                f"the step to the {speaker.hf_type} is up to {match['max_step_db']:.1f} dB from 30 to 60 degrees off "
                f'the axis (limit {WARN_STEP_DB:g} dB). Cross over lower, but never below what the tweeter allows, or '
                'use a smaller woofer or a matching waveguide.'))
    return found


def _judge_coverage(rows, metrics):
    steep = [row['zone'] for row in rows if abs(row['main_v_angle_deg']) > WARN_VERTICAL_DEG]
    dull = [row['zone'] for row in rows if -row['hf_tilt_db'] > WARN_HF_ROLLOFF_DB]
    reasons = []
    if steep:
        reasons.append(f"{', '.join(steep)}: up to {metrics['worst_vertical_deg']:.0f} degrees above or below the axis "
                       f'(limit {WARN_VERTICAL_DEG:g})')
    if dull:
        reasons.append(f"{', '.join(dull)}: up to {metrics['worst_hf_rolloff_db']:.1f} dB less at 8 kHz than at 1 kHz "
                       f'(limit {WARN_HF_ROLLOFF_DB:g})')
    if metrics['spread_db'] > WARN_SPREAD_DB:
        quiet = min(rows, key=lambda row: row['spl_db'])['zone']
        reasons.append(f"{metrics['spread_db']:.1f} dB between the loudest zone and {quiet} (limit {WARN_SPREAD_DB:g})")
    if metrics['hf_spread_db'] > WARN_SPREAD_DB:
        reasons.append(f"{metrics['hf_spread_db']:.1f} dB between the zones at 8 kHz (limit {WARN_SPREAD_DB:g})")
    if not reasons:
        return []
    advice = ('Mount the speakers lower or tilt them down.' if steep else
              'The height is not the cause here: turn the speakers towards these zones, add one, or ease the EQ cuts '
              'in the treble.')
    return [_finding('EXCESSIVE_HEIGHT_DEADZONE_WARN', 'WARN', 'coverage', f"{'; '.join(reasons)}. {advice}")]


def _worst(findings):
    return max((item['severity'] for item in findings), key=SEVERITIES.index, default='PASS')


def _codes(findings, severity):
    return sorted({item['code'] for item in findings if item['severity'] == severity})


def _report(part, preset, findings, body):
    status = _worst(findings)
    return _plain({
        'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_{part}', 'applied': False, 'live_sound_changed': False,
        'ok': status != 'FAIL', 'status': status, 'preset': preset, **body, 'findings': findings,
        'warnings': _codes(findings, 'WARN'), 'violations': _codes(findings, 'FAIL'),
        'assumptions': ASSUMPTIONS, 'safety_note': SAFETY_NOTE})


def _checked(speakers, zones, play_cap, speed):
    return (_items(speakers, Speaker, 'speakers', MAX_SPEAKERS),
            None if zones is None else _items(zones, Zone, 'zones', MAX_ZONES),
            _finite(play_cap, 'play_cap_min'), _number(speed, 'speed_of_sound_mps'))


def evaluate_zone_coverage(speakers, zones, *, play_cap_min=240.0, speed_of_sound_mps=SPEED_OF_SOUND_MPS, preset=None):
    """The level of each speaker and of all together in each zone, how even it is, and a verdict, as a dict."""
    if zones is None:
        raise DispersionCoverageError('zones: is required', 'missing_field')
    speakers, zones, play_cap, speed = _checked(speakers, zones, play_cap_min, speed_of_sound_mps)
    rows, metrics = _coverage(speakers, zones, speed)
    matches = [crossover_match(speaker, speed) for speaker in speakers]
    findings = (_judge_safety(speakers, play_cap) + _judge_directivity(speakers, matches)
                + _judge_coverage(rows, metrics))
    return _report('coverage', preset, findings, {
        'play_cap_min': play_cap, 'speed_of_sound_mps': speed, 'speakers': speakers, 'zones': rows, 'metrics': metrics,
        'crossovers': [{'speaker': speaker.name, **match} for speaker, match in zip(speakers, matches)]})


POLAR_ANGLES_DEG = (0.0, 15.0, 30.0, 45.0, 60.0, 90.0)


def analyze_directivity(speakers, *, play_cap_min=240.0, speed_of_sound_mps=SPEED_OF_SOUND_MPS, preset=None):
    """The horizontal and vertical pattern of each speaker, its crossover match and a verdict, as a dict."""
    speakers, _, play_cap, speed = _checked(speakers, None, play_cap_min, speed_of_sound_mps)
    matches = [crossover_match(speaker, speed) for speaker in speakers]
    rows = []
    for speaker, match in zip(speakers, matches):
        polar = []
        for freq in BANDS_HZ:
            horizontal, vertical = ([_speaker_db(speaker, freq, *pair, _theta(*pair), speed) for pair in pairs]
                                    for pairs in ([(angle, 0.0) for angle in POLAR_ANGLES_DEG],
                                                  [(0.0, angle) for angle in POLAR_ANGLES_DEG]))
            polar.append({'freq_hz': freq, 'horizontal_db': horizontal, 'vertical_db': vertical})
        rows.append({'speaker': speaker.name, 'hf_type': speaker.hf_type,
                     'woofer_diameter_mm': speaker.woofer_diameter_mm, **match, 'polar': polar})
    return _report('directivity', preset, _judge_safety(speakers, play_cap) + _judge_directivity(speakers, matches), {
        'speed_of_sound_mps': speed, 'polar_angles_deg': POLAR_ANGLES_DEG, 'speakers': rows})


# ---- aiming --------------------------------------------------------------------------------------
def _wrapped(angle):
    """The same direction from -180 up to but not including 180; 180 itself stays."""
    return angle if -180 <= angle <= 180 else (angle + 180) % 360 - 180


def _clamp(value, low, high):
    return max(low, min(high, value))


def _mount_azimuth(speaker):
    return speaker.azimuth_deg if speaker.mount_azimuth_deg is None else speaker.mount_azimuth_deg


def _tidy(speaker, azimuth, tilt):
    """An aim without the noise of floats, but never rounded past a stop of the mount."""
    short, level = round(azimuth, 6), round(tilt, 6)
    if abs((short - _mount_azimuth(speaker) + 180) % 360 - 180) > speaker.azimuth_swing_deg + 1e-9:
        short = azimuth
    return short, level if speaker.tilt_min_deg <= level <= speaker.tilt_max_deg else tilt


class _Search:
    """Improves one speaker after the other. Nothing is random, and an equal result never replaces an earlier one."""

    def __init__(self, speakers, zones, speed):
        self.speakers, self.zones, self.speed = speakers, zones, speed
        self.sources = [_source_levels(speaker) for speaker in speakers]
        present = [(speaker.azimuth_deg, speaker.tilt_deg) for speaker in speakers]
        self.guard = _metrics(_zone_levels([self.powers(index, aim) for index, aim in enumerate(present)]))

    def powers(self, index, aim):
        return _powers(_paths(self.speakers[index], self.zones, self.sources[index], self.speed, aim))

    def key(self, powers, cuts=None):
        """Smaller is better. No gain in one number may make the spread or the worst roll-off worse than before."""
        metrics = _metrics(_zone_levels(powers, cuts))
        worse = sum(max(0.0, metrics[name] - self.guard[name]) for name in ('spread_db', 'worst_hf_rolloff_db'))
        cost = sum(weight * metrics[name] for name, weight in WEIGHTS.items())
        return round(worse, 9), round(cost - TRIM_COST * sum(cuts or ()), 9)

    def aims(self):
        """(offset from the mount azimuth, tilt) of each speaker, translated into (azimuth, tilt)."""
        limits, aims = [], []
        for speaker in self.speakers:
            mount, swing = _mount_azimuth(speaker), speaker.azimuth_swing_deg
            limits.append((mount, swing, speaker.tilt_min_deg, speaker.tilt_max_deg))
            offset = (speaker.azimuth_deg - mount + 180) % 360 - 180
            aims.append((_clamp(offset, -swing, swing),
                         _clamp(speaker.tilt_deg, speaker.tilt_min_deg, speaker.tilt_max_deg)))

        def direction(index, aim):
            return _wrapped(limits[index][0] + aim[0]), aim[1]
        powers = [self.powers(index, direction(index, aim)) for index, aim in enumerate(aims)]
        best = self.key(powers)

        def attempt(index, candidates):
            nonlocal best
            moved = False
            for aim in candidates:
                trial = [*powers[:index], self.powers(index, direction(index, aim)), *powers[index + 1:]]
                key = self.key(trial)
                if key < best:
                    best, aims[index], powers[index], moved = key, aim, trial[index], True
            return moved

        def grid(low, high):
            count = math.ceil((high - low) / COARSE_STEP_DEG)
            return [low + COARSE_STEP_DEG * step for step in range(count)] + [high]
        for index, (_, swing, low, high) in enumerate(limits):
            attempt(index, [(offset, tilt) for offset in grid(-swing, swing) for tilt in grid(low, high)])
        for step in FINE_STEPS_DEG:
            for _ in range(MAX_PASSES):
                moved = False
                for index, (_, swing, low, high) in enumerate(limits):
                    offset, tilt = aims[index]
                    around = dict.fromkeys(
                        (_clamp(offset + step * h, -swing, swing), _clamp(tilt + step * v, low, high))
                        for h in (-1, 0, 1) for v in (-1, 0, 1))
                    moved |= attempt(index, around)
                if not moved:
                    break
        return [direction(index, aim) for index, aim in enumerate(aims)], powers

    def cuts(self, powers):
        """How far to turn each speaker down, 0 dB or less, from the present trims."""
        self.guard = _metrics(_zone_levels(powers))
        cuts = [0.0] * len(powers)
        room = [_clamp(min(MAX_GAIN_DB, speaker.trim_db) - LOWEST_TRIM_DB, 0.0, MAX_EXTRA_CUT_DB)
                for speaker in self.speakers]
        best = self.key(powers, cuts)
        for _ in range(MAX_PASSES if len(powers) > 1 else 0):   # one speaker alone only gets quieter
            before = list(cuts)
            for index, most in enumerate(room):
                for step in range(int(most / TRIM_STEP_DB) + 1):
                    trial = [*cuts[:index], -step * TRIM_STEP_DB, *cuts[index + 1:]]
                    key = self.key(powers, trial)
                    if key < best:
                        best, cuts = key, trial
            if cuts == before:
                break
        loudest = max(cuts)
        return [min(0.0, cut - loudest) for cut in cuts]


def optimize_speaker_aim(speakers, zones, *, recommend_trims=True, play_cap_min=240.0,
                         speed_of_sound_mps=SPEED_OF_SOUND_MPS, preset=None):
    """The azimuth and tilt of each speaker, within its mount, for even sound in all zones, as a dict.

    ``baseline`` and ``optimized`` have the metrics and the findings before and after the aiming, ``improvement`` the
    differences, positive when better. If the present aim is within the mount, neither the spread nor the worst roll-off
    gets worse. ``trims`` are cuts on top of the aiming, never above 0 dB. The status is that after the aiming.
    """
    if type(recommend_trims) is not bool:
        raise DispersionCoverageError('recommend_trims: must be true or false')
    before = evaluate_zone_coverage(speakers, zones, play_cap_min=play_cap_min, speed_of_sound_mps=speed_of_sound_mps)
    speakers, zones, play_cap, speed = _checked(speakers, zones, play_cap_min, speed_of_sound_mps)
    search = _Search(speakers, zones, speed)
    aims, powers = search.aims()
    aims = [_tidy(speaker, *aim) for speaker, aim in zip(speakers, aims)]
    aimed = [dataclasses.replace(speaker, azimuth_deg=azimuth, tilt_deg=tilt, mount_azimuth_deg=_mount_azimuth(speaker))
             for speaker, (azimuth, tilt) in zip(speakers, aims)]
    after = evaluate_zone_coverage(aimed, zones, play_cap_min=play_cap, speed_of_sound_mps=speed)
    names = ('spread_db', 'std_dev_db', 'hf_spread_db', 'worst_hf_rolloff_db', 'mean_hf_rolloff_db')

    def gained(report, reference):
        return {name: reference['metrics'][name] - report['metrics'][name] for name in names}

    def summary(report):
        return {key: report[key] for key in ('status', 'metrics', 'findings')}
    trims = None
    if recommend_trims:
        cuts = search.cuts(powers)
        totals = [min(MAX_GAIN_DB, speaker.trim_db) + cut for speaker, cut in zip(speakers, cuts)]
        trimmed = evaluate_zone_coverage(
            [dataclasses.replace(speaker, trim_db=total) for speaker, total in zip(aimed, totals)], zones,
            play_cap_min=play_cap, speed_of_sound_mps=speed)
        trims = {'speakers': [{'speaker': speaker.name, 'extra_cut_db': cut, 'recommended_trim_db': total}
                              for speaker, cut, total in zip(speakers, cuts, totals)],
                 'metrics': trimmed['metrics'], 'improvement': gained(trimmed, after)}
    report = _report('aim', preset, after['findings'], {
        'baseline': summary(before), 'optimized': summary(after), 'improvement': gained(after, before),
        'speakers': [{'speaker': old.name, 'baseline_azimuth_deg': old.azimuth_deg, 'baseline_tilt_deg': old.tilt_deg,
                      'azimuth_deg': new.azimuth_deg, 'tilt_deg': new.tilt_deg,
                      'azimuth_change_deg': (new.azimuth_deg - old.azimuth_deg + 180) % 360 - 180,
                      'tilt_change_deg': new.tilt_deg - old.tilt_deg} for old, new in zip(speakers, aimed)],
        'trims': trims, 'zones': after['zones']})
    for item, new in zip(report['speakers'], aimed):    # exact: rounding could pass a stop of the mount
        item.update(azimuth_deg=new.azimuth_deg, tilt_deg=new.tilt_deg)
    return report


# ---- presets -------------------------------------------------------------------------------------
def _pair(left, right, **values):
    """Two equal speakers; left and right are (x, y, z, azimuth, tilt)."""
    return [{'name': name, **dict(zip(('x', 'y', 'z', 'azimuth_deg', 'tilt_deg'), place)), **copy.deepcopy(values)}
            for name, place in (('left', left), ('right', right))]


def _zones(**places):
    return [{'name': name, 'x': x, 'y': y, 'z_ear': z} for name, (x, y, z) in places.items()]


_BOOKSHELF = {'woofer_diameter_mm': 110.0, 'crossover_hz': 1800.0, 'hf_type': 'dome', 'tweeter_diameter_mm': 25.0,
              'spl_1m_db': 86.0}
_PA_HORN = {'woofer_diameter_mm': 260.0, 'crossover_hz': 800.0, 'hf_type': 'horn', 'h_dispersion_deg': 90.0,
            'v_dispersion_deg': 60.0, 'pattern_cutoff_hz': 1200.0, 'spl_1m_db': 96.0, 'active_biamp': True,
            'tweeter_hpf_hz': 800.0, 'limiter_dbfs': -3.0}
_GARAGE_ZONES = _zones(workbench=(-1.5, 3.0, 1.5), car_lift=(1.0, 3.5, 1.6), tool_bench=(1.8, 4.5, 1.5),
                       couch=(0.0, 5.0, 1.0))

PRESETS = {
    'two_car_garage_bookshelf_wall': {
        'description': 'bookshelf speakers on the wall of a two-car garage, a little tilted down',
        'speakers': _pair((-1.8, 0.2, 2.1, 10.0, -10.0), (1.8, 0.2, 2.1, -10.0, -10.0), **_BOOKSHELF),
        'zones': _GARAGE_ZONES},
    'workshop_pa_horn_elevated': {
        'description': '12 inch PA speakers with 90 x 60 horns, high up in a workshop and tilted down',
        'speakers': _pair((-2.5, 0.3, 3.0, 12.0, -18.0), (2.5, 0.3, 3.0, -12.0, -18.0), **_PA_HORN),
        'zones': _zones(workbench=(-2.0, 4.0, 1.6), car_lift=(0.0, 5.0, 1.6), tool_bench=(2.5, 6.0, 1.5),
                        couch=(0.0, 7.5, 1.1))},
    'nearfield_workbench_monitors': {
        'description': 'small active monitors on a workbench, turned towards the ears',
        'speakers': _pair((-0.6, 0.0, 1.3, 25.0, 5.0), (0.6, 0.0, 1.3, -25.0, 5.0), woofer_diameter_mm=85.0,
                          crossover_hz=2200.0, hf_type='dome', tweeter_diameter_mm=19.0, spl_1m_db=84.0,
                          active_biamp=True, tweeter_hpf_hz=2200.0),
        'zones': _zones(workbench=(0.0, 1.2, 1.55), tool_bench=(-0.8, 1.6, 1.55), couch=(0.5, 2.2, 1.2))},
    'driveway_outdoor_patio_coverage': {
        'description': 'weatherproof waveguide speakers above the garage door for the driveway and patio',
        'speakers': _pair((-2.4, 0.0, 2.6, 5.0, -12.0), (2.4, 0.0, 2.6, -5.0, -12.0), woofer_diameter_mm=135.0,
                          crossover_hz=1500.0, hf_type='waveguide', h_dispersion_deg=110.0, v_dispersion_deg=80.0,
                          pattern_cutoff_hz=2000.0, spl_1m_db=90.0, trim_db=-2.0),
        'zones': _zones(driveway_apron=(0.0, 4.0, 1.6), patio=(3.5, 5.5, 1.2), driveway_end=(-1.5, 8.0, 1.6))},
    'directivity_mismatch_8in_woofer_warn': {
        'description': '8 inch woofers crossed over to a small dome far too high',
        'speakers': _pair((-1.8, 0.2, 2.0, 10.0, -8.0), (1.8, 0.2, 2.0, -10.0, -8.0),
                          **{**_BOOKSHELF, 'woofer_diameter_mm': 165.0, 'crossover_hz': 2800.0}),
        'zones': _GARAGE_ZONES},
    'excessive_height_deadzone_warn': {
        'description': 'PA horns under a high ceiling that look straight ahead, over the heads',
        'speakers': _pair((-2.0, 0.3, 4.8, 0.0, 0.0), (2.0, 0.3, 4.8, 0.0, 0.0),
                          **{**_PA_HORN, 'v_dispersion_deg': 40.0}),
        'zones': _zones(workbench=(-1.5, 2.5, 1.5), car_lift=(0.5, 4.0, 1.6), couch=(0.0, 7.0, 1.0))},
    'positive_hf_boost_fail': {
        'description': 'bookshelf speakers with +6 dB at 10 kHz to reach the places off the axis',
        'speakers': _pair((-1.8, 0.2, 2.1, 10.0, -10.0), (1.8, 0.2, 2.1, -10.0, -10.0), **_BOOKSHELF,
                          eq_bands=[{'freq_hz': 10000.0, 'gain_db': 6.0, 'q': 0.7}]),
        'zones': _GARAGE_ZONES},
    'unsafe_tweeter_hpf_fail': {
        'description': 'active bi-amp speakers with the tweeter high-pass at only 500 Hz',
        'speakers': _pair((-1.8, 0.2, 2.1, 10.0, -10.0), (1.8, 0.2, 2.1, -10.0, -10.0), **_BOOKSHELF,
                          active_biamp=True, tweeter_hpf_hz=500.0),
        'zones': _GARAGE_ZONES},
}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def _preset(name):
    if type(name) is not str or name not in PRESETS:
        raise DispersionCoverageError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def evaluate_preset(name):
    """``evaluate_zone_coverage`` for a preset."""
    return _run_config('coverage', _preset(name), name)


def optimize_preset(name, recommend_trims=True):
    """``optimize_speaker_aim`` for a preset."""
    return _run_config('optimize-aim', _preset(name), name, recommend_trims=recommend_trims)


def directivity_preset(name):
    """``analyze_directivity`` for a preset."""
    return _run_config('directivity', _preset(name), name)


# ---- JSON input ----------------------------------------------------------------------------------
_CONFIG_KEYS = ('description', 'speakers', 'zones', 'play_cap_min', 'speed_of_sound_mps')


def _check_depth(text):
    depth = 0
    for token in re.finditer(r'"(?:[^"\\]|\\.)*"?|[\[\]{}]', text, re.S):
        if token[0] in ('[', '{'):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise DispersionCoverageError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_deep')
        elif token[0] in (']', '}'):
            depth -= 1


def load_config(data):
    """The object in a JSON text or its bytes: at most 1 MiB and 32 levels, no NaN and no key twice."""
    if type(data) not in (str, bytes):
        raise DispersionCoverageError('input: must be a JSON text')
    try:
        raw = data.encode('utf-8') if type(data) is str else data
        if len(raw) > MAX_JSON_BYTES:
            raise DispersionCoverageError(f'input: is larger than {MAX_JSON_BYTES} bytes', 'too_large')
        text = raw.decode('utf-8-sig')
    except UnicodeError:
        raise DispersionCoverageError('input: is not UTF-8', 'invalid_json') from None
    _check_depth(text)

    def constant(name):
        raise DispersionCoverageError(f'input: has {name}, which is not a finite number', 'invalid_json')

    def pairs(items):
        found = dict(items)
        if len(found) != len(items):
            raise DispersionCoverageError('input: has the same key twice in one object', 'invalid_json')
        return found
    try:
        config = json.loads(text, parse_constant=constant, object_pairs_hook=pairs)
    except DispersionCoverageError:
        raise
    except json.JSONDecodeError as error:
        raise DispersionCoverageError(f'input: is not valid JSON at line {error.lineno}, column {error.colno}',
                                      'invalid_json') from None
    except (ValueError, RecursionError):    # an integer with thousands of digits
        raise DispersionCoverageError('input: is not valid JSON', 'invalid_json') from None
    if type(config) is not dict:
        raise DispersionCoverageError('input: must be an object with speakers and zones')
    return config


def _read_input(path):
    try:
        if path == '-':
            if sys.stdin is None:
                raise DispersionCoverageError('input: there is no standard input', 'unreadable')
            data = sys.stdin.buffer.read(MAX_JSON_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_JSON_BYTES + 1)
    except (OSError, ValueError) as error:  # ValueError: a null byte in the path
        if isinstance(error, DispersionCoverageError):
            raise
        reason = getattr(error, 'strerror', None) or 'invalid path'
        raise DispersionCoverageError(f'input: cannot be read: {reason}', 'unreadable') from None
    return load_config(data)


def _run_config(command, config, preset=None, overrides=None, recommend_trims=True):
    """The report of one subcommand for a config as in the presets."""
    for name in config:
        if name not in _CONFIG_KEYS:
            raise DispersionCoverageError(f'input: has the unknown field {name[:MAX_NAME]!r}', 'unknown_field')
    if type(config.get('description', '')) is not str:
        raise DispersionCoverageError('description: must be a text')
    for name in ('speakers', 'zones'):
        if name not in config and not (name == 'zones' and command == 'directivity'):
            raise DispersionCoverageError(f'{name}: is required', 'missing_field')
    options = {name: config[name] for name in ('play_cap_min', 'speed_of_sound_mps') if name in config}
    speakers = config['speakers']
    if command == 'directivity':
        if 'zones' in config:
            _items(config['zones'], Zone, 'zones', MAX_ZONES)
        if overrides and type(speakers) is list:
            speakers = [_overridden(item, overrides) if type(item) is dict else item for item in speakers]
        return analyze_directivity(speakers, preset=preset, **options)
    if command == 'optimize-aim':
        return optimize_speaker_aim(speakers, config['zones'], preset=preset, recommend_trims=recommend_trims,
                                    **options)
    return evaluate_zone_coverage(speakers, config['zones'], preset=preset, **options)


def _overridden(speaker, overrides):
    """A speaker with the values of the command line. A dispersion angle makes it a horn, a tweeter size a dome."""
    speaker, overrides = dict(speaker), dict(overrides)
    if 'h_dispersion_deg' in overrides or 'v_dispersion_deg' in overrides:
        if speaker.get('hf_type') not in HORN_TYPES:
            speaker['hf_type'] = 'horn'
            either = overrides.get('h_dispersion_deg', overrides.get('v_dispersion_deg'))
            speaker.update(h_dispersion_deg=either, v_dispersion_deg=either)
        speaker.pop('tweeter_diameter_mm', None)
    elif 'tweeter_diameter_mm' in overrides:
        speaker['hf_type'] = 'dome'
        for name in ('h_dispersion_deg', 'v_dispersion_deg', 'pattern_cutoff_hz'):
            speaker.pop(name, None)
    return {**speaker, **overrides}


# ---- command line --------------------------------------------------------------------------------
def _findings_text(findings):
    return ['Checks:', *(f"  [{item['severity']}] {item['code']} ({item['subject']}): {item['message']}"
                         for item in findings)] if findings else ['Checks: nothing found']


def _title(name, report):
    return f"{name}: {report['status']}" + (f" ({report['preset']})" if report['preset'] else '')


def _metrics_text(metrics):
    return (f"spread {metrics['spread_db']:.1f} dB, std dev {metrics['std_dev_db']:.1f} dB, 8 kHz spread "
            f"{metrics['hf_spread_db']:.1f} dB, worst HF roll-off {metrics['worst_hf_rolloff_db']:.1f} dB")


def _coverage_text(report):
    lines = [_title('Zone coverage', report), f"  {_metrics_text(report['metrics'])}",
             '  Zone              SPL dB  8k-1k dB  ' + ' '.join(f'{freq:>6}' for freq in BANDS_HZ)]
    for row in report['zones']:
        lines.append(f"  {row['zone']:<16} {row['spl_db']:>7.1f} {row['hf_tilt_db']:>9.1f}  "
                     + ' '.join(f'{level:>6.1f}' for level in row['band_spl_db'].values()))
        lines += [f"    {share['speaker']:<14} {share['spl_db']:>7.1f} dB at {share['distance_m']:.2f} m, "
                  f"{share['h_angle_deg']:+.0f} H {share['v_angle_deg']:+.0f} V, {share['theta_deg']:.0f} off the axis"
                  for share in row['speakers']]
    return '\n'.join([*lines, *_findings_text(report['findings']), report['safety_note']])


def _aim_text(report):
    lines = [_title('Aiming', report)]
    for name in ('baseline', 'optimized'):
        lines.append(f"  {name:<10} {report[name]['status']}  {_metrics_text(report[name]['metrics'])}")
    lines += [f"  {item['speaker']:<14} azimuth {item['baseline_azimuth_deg']:g} -> "
              f"{_shown(item['azimuth_deg'])}, tilt {item['baseline_tilt_deg']:g} -> {_shown(item['tilt_deg'])} degrees"
              for item in report['speakers']]
    if report['trims']:
        lines += ['Trims on top (cut-only, not applied):',
                  *(f"  {item['speaker']:<14} {_shown(item['recommended_trim_db'], '.1f')} dB"
                    for item in report['trims']['speakers']), f"  {_metrics_text(report['trims']['metrics'])}"]
    return '\n'.join([*lines, *_findings_text(report['findings']), report['safety_note']])


def _directivity_text(report):
    lines = [_title('Directivity', report)]
    for item in report['speakers']:
        lines += [f"  {item['speaker']}: {item['woofer_diameter_mm']:g} mm woofer to {item['hf_type']} at "
                  f"{item['crossover_hz']:g} Hz, ka {item['woofer_ka']:.2f}, largest step {item['max_step_db']:.1f} dB"]
        lines += [f"    {step['angle_deg']:g} degrees: woofer {step['woofer_db']:.1f}, {item['hf_type']} "
                  f"{step['hf_db']:.1f}, step {step['step_db']:+.1f} dB (vertical {step['vertical_step_db']:+.1f})"
                  for step in item['steps']]
        lines.append('    Hz     ' + ' '.join(f'{f"{angle:g}H":>6}' for angle in report['polar_angles_deg']) + '  '
                     + ' '.join(f'{f"{angle:g}V":>6}' for angle in report['polar_angles_deg']))
        lines += [f"    {row['freq_hz']:<6} " + '  '.join(' '.join(f'{level:>6.1f}' for level in row[key])
                                                         for key in ('horizontal_db', 'vertical_db'))
                  for row in item['polar']]
    return '\n'.join([*lines, *_findings_text(report['findings']), report['safety_note']])


_TEXTS = {'coverage': _coverage_text, 'optimize-aim': _aim_text, 'directivity': _directivity_text}


def _silence(stream):
    """Point a stream whose reader has left at nothing, for the flush of the interpreter at its end."""
    try:
        target = stream.fileno()
    except (AttributeError, OSError, ValueError):       # not a real file
        return
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, target)
    os.close(sink)


def _emit(text, stream=None):
    """Print a text. False if the reader, like head, has left; that is no error, and the verdict still counts."""
    stream = stream or sys.stdout
    if stream is None:                      # a closed stdout
        return True
    try:
        try:
            print(text, file=stream, flush=True)
        except UnicodeEncodeError:          # a name that the encoding of the terminal does not have
            print(text.encode('ascii', 'backslashreplace').decode('ascii'), file=stream, flush=True)
    except BrokenPipeError:
        _silence(stream)
        return False
    return True


def _complain(message):
    if sys.stderr is not None:
        _emit(f"error: {' '.join(message.split())}", sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(message)
        raise SystemExit(2)

    def print_help(self, file=None):
        _emit(self.format_help().rstrip('\n'), file)


_OVERRIDES = {'diameter_mm': ('woofer_diameter_mm', 'effective diameter of the woofer'),
              'xo_hz': ('crossover_hz', 'crossover frequency'),
              'tweeter_mm': ('tweeter_diameter_mm', 'diameter of a dome tweeter (default 25)'),
              'h_disp_deg': ('h_dispersion_deg', 'horizontal -6 dB angle of a horn (default: as the vertical)'),
              'v_disp_deg': ('v_dispersion_deg', 'vertical -6 dB angle of a horn (default: as the horizontal)')}


def _parser():
    epilog = 'Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments.'
    parser = _Parser(prog='python3 -m garage_audio.dispersion_coverage_engine', allow_abbrev=False, epilog=epilog,
                     description='Calculate the dispersion, zone coverage and best aim of speakers. Read-only.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, text in (('coverage', 'level and evenness in the listening zones'),
                       ('optimize-aim', 'the best azimuth and tilt of each speaker'),
                       ('directivity', 'patterns, and the match of woofer and tweeter at the crossover')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False, epilog=epilog)
        which = command.add_mutually_exclusive_group(required=name != 'directivity')
        which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        which.add_argument('--all', action='store_true', help='every preset')
        which.add_argument('--input', metavar='FILE',
                           help='JSON with speakers and zones, as "presets --json" shows them; - is standard input')
        command.add_argument('--json', action='store_true', help='print JSON')
        if name == 'optimize-aim':
            command.add_argument('--no-trims', action='store_true', help='only aim, without cuts on top')
        if name == 'directivity':
            for option, (_, words) in _OVERRIDES.items():
                command.add_argument('--' + option.replace('_', '-'), type=float, metavar='N',
                                     help=words + '; replaces that of a preset or input')
    listing = commands.add_parser('presets', help='list the presets', description='List the presets.',
                                  allow_abbrev=False)
    listing.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _standalone(overrides):
    for option, (name, _) in list(_OVERRIDES.items())[:2]:
        if name not in overrides:
            raise DispersionCoverageError(
                f"--{option.replace('_', '-')}: is required without --preset, --all or --input", 'missing_field')
    return {'speakers': [{'name': 'speaker', 'x': 0.0, 'y': 0.0, 'z': 0.0, 'tweeter_diameter_mm': 25.0}]}


def _reports(options):
    command = options.command
    overrides = {}
    if command == 'directivity':
        overrides = {name: getattr(options, option) for option, (name, _) in _OVERRIDES.items()
                     if getattr(options, option) is not None}
        if 'tweeter_diameter_mm' in overrides and overrides.keys() & {'h_dispersion_deg', 'v_dispersion_deg'}:
            raise DispersionCoverageError('--tweeter-mm: is for a dome and --h-disp-deg and --v-disp-deg for a horn')
    if options.all:
        configs = [(name, _preset(name)) for name in PRESETS]
    elif options.preset is not None:
        configs = [(options.preset, _preset(options.preset))]
    elif options.input is not None:
        configs = [(None, _read_input(options.input))]
    else:
        configs = [(None, _standalone(overrides))]
    trims = not getattr(options, 'no_trims', False)
    return [_run_config(command, config, name, overrides, trims) for name, config in configs]


def main(argv=None):
    """Run a subcommand and print its report. 0 is pass or warn, 1 fail, 2 invalid values.

    The status stays the same if the reader of the output leaves early.
    """
    options = _parser().parse_args(argv)
    if options.command == 'presets':
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if options.json else '\n'.join(
            ['Presets:', *(f"  {name:<38} {values['description']}" for name, values in PRESETS.items())]))
        return 0
    try:
        reports = _reports(options)
    except DispersionCoverageError as error:
        # With --json the reader gets the error on stdout as well. If it has left, stderr stays empty too.
        if not options.json or _emit(json.dumps(error_payload(error), indent=2, allow_nan=False)):
            _complain(error.message)
        return 2
    status = max((report['status'] for report in reports), key=SEVERITIES.index)
    if options.json:
        _emit(json.dumps(reports[0] if not options.all else {
            'schema_version': SCHEMA_VERSION, 'kind': f"{reports[0]['kind']}_set", 'applied': False,
            'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports},
            indent=2, allow_nan=False))
    else:
        texts = [_TEXTS[options.command](report) for report in reports]
        if options.all:
            texts.append('\n'.join(['Summary:', *(f"  {report['status']}  {report['preset']}" for report in reports)]))
        _emit('\n\n'.join(texts))
    return 1 if status == 'FAIL' else 0


if __name__ == '__main__':
    sys.exit(main())
