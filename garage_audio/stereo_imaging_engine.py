"""Stereo imaging, phantom centre and left/right matching of a pair of garage speakers (stdlib only).

``analyze_stereo_imaging(...)`` judges a pair from two measured responses and their arrival times, or the positions of
speakers and listener. It takes the fields of ``StereoSetup`` and an optional ``preset`` and returns a frozen
``StereoImagingReport``. ``solve_stereo_recenter(...)`` takes the same and returns a ``RecenterSolution``: a cut-only
correction, its predicted result and a CamillaDSP 4.1 configuration. ``to_dict()`` of both is plain JSON.

Every invalid value raises ``StereoImagingError``, a ``ValueError`` whose message starts with the name of the parameter.
Bools, NaN, infinities and texts are no numbers. A usable number outside a hard safety bound is not an error but a FAIL
finding, and the solver then emits nothing.

Signs: everything is positive toward the left speaker.

* ILD = L - R in dB: positive if the left is louder.
* ITD = t_right_ms - t_left_ms: positive if the left arrives first.
* phantom_pull_deg: positive if the image moves to the left.

Settings: trims, delays, polarity and PEQ that are given are not part of the measurement. They are calculated on top of
it, so the metrics are those of the pair with them. The solver keeps the given trims and PEQ and adds cuts, and it
solves the delays anew.

Level: the response is interpolated linearly in dB over log frequency and averaged as power in each of the 25
third-octave bands from 63 Hz to 16 kHz. Broadband is the mean over the bands. The vocal bands are 315 Hz to 2.5 kHz
(300 Hz to 3 kHz) and the boundary bands 63 to 250 Hz; the boundary spread is the largest |ILD| in the latter.

Phase: ``phase_deg`` falls with a delay, by 360 * f * t. With ``phase_reference`` ``common`` both phases contain the
time of flight; with ``arrival`` each one is relative to its own arrival, as in tools that put the peak at t = 0.

* The time of flight is taken out of each channel before anything is interpolated, so no turns are lost.
* aligned: d = phase_L - phase_R without the time of flight. This shows polarity and phase of the speakers alone.
* raw: d + 360 * f * ITD, as it meets at the seat.
* r_LR is the mean of cos(d), each octave with the same weight: 1 in phase, 0 in quadrature, -1 inverted.

Phantom centre, an estimate for vocals from a simple summing localization law:

* Time alone: sin(90 deg * |ITD| / 1.0 ms) of the angle of the speaker, all of it from 1.0 ms (precedence effect).
* Level alone: sin(90 deg * |ILD| / 16.5 dB) of it, with the mean ILD of the vocal bands.
* If both point to the same side they add up, to at most the whole angle. If they oppose each other, 1 dB first takes
  back 0.125 ms, and what is left counts alone.

Correction: delay only for the closer speaker, trim only for the louder one (the median ILD, which a boundary peak
hardly moves), then peaking cuts, in each band only on the channel that is louder there. Nothing ever boosts.

Read-only: nothing here plays, opens a device or applies a setting. Only the command line reads a file, with --input.
"""
from __future__ import annotations

import argparse
import bisect
import cmath
import copy
import dataclasses
import json
import math
import os
import re
import stat
import statistics
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND, SOLUTION_KIND = 'stereo_imaging_analysis', 'stereo_recenter_solution'

# Hard safety bounds. What lies outside is a FAIL and is never emitted.
MAX_GAIN_DB = 0.0
DELAY_MS = (0.0, 20.0)
LIMITER_DBFS = (-12.0, -0.1)
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = -12.0, -20.0
PLAY_CAP_MIN = 240.0

# What is accepted as a number at all: smallest, largest, unit.
LIMITS = {
    't_left_ms': (0.0, 2000.0, 'ms'), 't_right_ms': (0.0, 2000.0, 'ms'),
    'speed_of_sound_mps': (300.0, 370.0, 'm/s'), 'half_angle_deg': (1.0, 90.0, 'deg'),
    'limiter_dbfs': (-200.0, 200.0, 'dBFS'), 'sweep_ceiling_dbfs': (-200.0, 200.0, 'dBFS'),
    'identify_ceiling_dbfs': (-200.0, 200.0, 'dBFS'), 'play_cap_minutes': (0.001, 1e6, 'min'),
    'left_trim_db': (-60.0, 60.0, 'dB'), 'right_trim_db': (-60.0, 60.0, 'dB'),
    'left_delay_ms': (-1000.0, 1000.0, 'ms'), 'right_delay_ms': (-1000.0, 1000.0, 'ms')}
POINT_LIMITS = {'freq_hz': (1.0, 100000.0, 'Hz'), 'spl_db': (-200.0, 200.0, 'dB'), 'phase_deg': (-1e7, 1e7, 'deg')}
PEQ_LIMITS = {'freq_hz': (20.0, 20000.0, 'Hz'), 'q': (0.1, 20.0, ''), 'gain_db': (-60.0, 60.0, 'dB')}
POSITION_LIMITS = {'position': (-100.0, 100.0, 'm')}
MATH_LIMITS = {'itd_ms': (-2000.0, 2000.0, 'ms'), 'ild_db': (-400.0, 400.0, 'dB'),
               'half_angle_deg': (0.0, 90.0, 'deg'), 'delta_deg': (-1e12, 1e12, 'deg')}
SAMPLE_RATE_HZ = (44100, 384000)
PHASE_REFERENCES = ('common', 'arrival')
MAX_POINTS, MAX_PEQ = 16384, 16
MAX_GAP_RATIO = 2.05                        # an octave, also between nominal centres
MIN_HORIZONTAL_M = 0.05

# ISO 266 names; the calculation uses the exact centres 10^(n/10).
BANDS_HZ = (63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0, 630.0, 800.0, 1000.0, 1250.0, 1600.0,
            2000.0, 2500.0, 3150.0, 4000.0, 5000.0, 6300.0, 8000.0, 10000.0, 12500.0, 16000.0)
FIRST_BAND = 18
CENTRES_HZ = tuple(10 ** ((FIRST_BAND + index) / 10) for index in range(len(BANDS_HZ)))
BOUNDARY_BANDS, VOCAL_BANDS = slice(0, 7), slice(7, 17)
SAMPLES_PER_BAND = 9
RANGES_HZ = {'bass': (63.0, 250.0), 'vocal': (300.0, 3000.0), 'treble': (3000.0, 16000.0),
             'vocal_bass': (63.0, 3000.0), 'broadband': (63.0, 16000.0)}
PHASE_POINTS_PER_OCTAVE = 24

# Judgements.
SEVERITIES = ('INFO', 'WARN', 'FAIL')
HAAS_LIMIT_MS, VOCAL_ILD_LIMIT_DB, BOUNDARY_LIMIT_DB = 1.0, 1.5, 3.0
INVERTED_COHERENCE, INVERTED_MEDIAN_DEG = -0.5, 135.0
FULL_PAN_ITD_MS, FULL_PAN_ILD_DB, TRADING_MS_PER_DB = 1.0, 16.5, 0.125

# Solver.
MAX_ADDED_TRIM_DB = 24.0
PEQ_QS = (1.5, 2.0, 3.0, 4.3, 6.0)
MAX_ADDED_PEQ, MAX_CUT_DB, MAX_TOTAL_CUT_DB = 6, 12.0, 24.0     # of the added filters, for each channel
MIN_CUT_DB, PEQ_START_DB, MIN_GAIN_RATIO = 0.3, 0.5, 0.98

CHUNKSIZE = 1024
CHANNELS = ('left', 'right')
MAX_INPUT_BYTES, MAX_DEPTH, MAX_YAML_LINES = 1024 * 1024, 32, 4096

SAFETY_CODES = frozenset({
    'POSITIVE_GAIN_FAIL', 'NEGATIVE_DELAY_FAIL', 'EXCESSIVE_DELAY_FAIL', 'LIMITER_OUT_OF_BOUNDS_FAIL',
    'SWEEP_CEILING_FAIL', 'IDENTIFY_CEILING_FAIL', 'PLAY_CAP_FAIL'})
ASSUMPTIONS = (
    'The responses were measured at the listening position, both with the same level, gain and microphone position.',
    'The phantom pull is an estimate for vocals from a simple law. Ears, room and programme change it.',
    'One microphone position is matched. Narrow differences at high frequencies move with the head.',
    'Which of two speakers is inverted cannot be told from their difference. Check the wiring first.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is a calculation from stated values. '
               'Check any configuration before you load it, and start with the volume turned down.')


class StereoImagingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a StereoImagingError."""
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
        raise StereoImagingError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _sample_rate(value):
    if not _is_finite(value) or value != int(value) or not SAMPLE_RATE_HZ[0] <= value <= SAMPLE_RATE_HZ[1]:
        raise StereoImagingError('sample_rate_hz: must be a whole number from {} to {} Hz'.format(*SAMPLE_RATE_HZ))
    return int(value)


def _flag(value, name):
    if type(value) is not bool:
        raise StereoImagingError(f'{name}: must be true or false')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise StereoImagingError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _record(value, label, limits):
    """The checked numbers of a list, or of an object with exactly these names."""
    if isinstance(value, dict):
        if set(value) != set(limits):
            raise StereoImagingError(f"{label}: must have exactly {', '.join(limits)}")
        value = [value[name] for name in limits]
    if type(value) not in (list, tuple) or len(value) != len(limits):
        raise StereoImagingError(f"{label}: must be a list of {', '.join(limits)}")
    return tuple(_number(item, name, limits, f'{label} {name}') for item, name in zip(value, limits))


def _response(values, name):
    """Sorted (freq_hz, spl_db, phase_deg) points that cover 63 Hz to 16 kHz without a hole."""
    if type(values) not in (list, tuple) or not 2 <= len(values) <= MAX_POINTS:
        raise StereoImagingError(f'{name}: must be a list of 2 to {MAX_POINTS} points of freq_hz, spl_db, phase_deg')
    points = tuple(_record(value, f'{name}[{index}]', POINT_LIMITS) for index, value in enumerate(values))
    for index, (before, after) in enumerate(zip(points, points[1:]), 1):
        if after[0] <= before[0]:
            raise StereoImagingError(f'{name}[{index}]: the frequencies must rise from point to point')
        if after[0] > BANDS_HZ[0] and before[0] < BANDS_HZ[-1] and after[0] > MAX_GAP_RATIO * before[0]:
            raise StereoImagingError(f'{name}[{index}]: the gap above {before[0]:g} Hz is wider than an octave')
    if points[0][0] > BANDS_HZ[0] or points[-1][0] < BANDS_HZ[-1]:
        raise StereoImagingError(f'{name}: must reach from {BANDS_HZ[0]:g} Hz or below to {BANDS_HZ[-1]:g} Hz or above')
    return points


def _position(value, name):
    if type(value) not in (list, tuple) or len(value) != 3:
        raise StereoImagingError(f'{name}: must be a list of x, y and z in m')
    return tuple(_number(item, 'position', POSITION_LIMITS, f'{name}[{index}]') for index, item in enumerate(value))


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


def _status(findings):
    """PASS, WARN or FAIL."""
    worst = max((SEVERITIES.index(item.severity) for item in findings), default=0)
    return ('PASS', 'WARN', 'FAIL')[worst]


def _side(value):
    """The side of a signed value: positive is left."""
    return 'left' if value > 0 else 'right' if value < 0 else 'center'


# ---- data ----------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class PeqFilter:
    """One peaking filter. A gain above 0 can be stated, so that it can be judged, but is never emitted."""

    freq_hz: float
    q: float
    gain_db: float

    def __post_init__(self):
        for name in PEQ_LIMITS:
            object.__setattr__(self, name, _number(getattr(self, name), name, PEQ_LIMITS, f'peq {name}'))

    def to_dict(self):
        """The filter as plain JSON."""
        return dataclasses.asdict(self)


def _peq(values, name):
    if type(values) not in (list, tuple) or len(values) > MAX_PEQ:
        raise StereoImagingError(f'{name}: must be a list of at most {MAX_PEQ} filters of freq_hz, q, gain_db')
    return tuple(value if isinstance(value, PeqFilter) else PeqFilter(*_record(value, f'{name}[{index}]', PEQ_LIMITS))
                 for index, value in enumerate(values))


@dataclasses.dataclass(frozen=True)
class ChannelChain:
    """All settings of one channel."""

    trim_db: float = 0.0
    delay_ms: float = 0.0
    inverted: bool = False
    peq: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, 'trim_db', _number(self.trim_db, 'left_trim_db', label='trim_db'))
        object.__setattr__(self, 'delay_ms', _number(self.delay_ms, 'left_delay_ms', label='delay_ms'))
        _flag(self.inverted, 'inverted')
        object.__setattr__(self, 'peq', _peq(self.peq, 'peq'))

    def to_dict(self):
        """The settings as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Geometry:
    """Arrival times without any delay setting, and the angles of the speakers against the direction of their middle."""

    source: str
    t_left_ms: float
    t_right_ms: float
    half_angle_deg: float
    left_azimuth_deg: float
    right_azimuth_deg: float
    left_distance_m: Optional[float] = None
    right_distance_m: Optional[float] = None

    @property
    def itd_ms(self):
        """t_right - t_left of the speakers alone."""
        return _tidy(self.t_right_ms - self.t_left_ms)

    def to_dict(self):
        """The geometry as plain JSON."""
        return _plain(dataclasses.asdict(self))


def geometry_from_positions(left_pos_m, right_pos_m, listener_pos_m, speed_of_sound_mps=343.0):
    """The Geometry of two speakers and a listener, each at [x, y, z] in m.

    The listener looks at the middle between the speakers. The angles are horizontal, the distances are not. The left
    angle is positive and the right one negative, whichever way the axes point.
    """
    left, right, seat = (_position(value, name) for value, name in (
        (left_pos_m, 'left_pos_m'), (right_pos_m, 'right_pos_m'), (listener_pos_m, 'listener_pos_m')))
    speed = _number(speed_of_sound_mps, 'speed_of_sound_mps')
    away = [(point[0] - seat[0], point[1] - seat[1])
            for point in (left, right, [(a + b) / 2 for a, b in zip(left, right)])]
    if min(math.hypot(*item) for item in away) < MIN_HORIZONTAL_M:
        raise StereoImagingError('listener_pos_m: must be beside both speakers and the middle between them, seen from '
                                 'above')
    middle = away[2]
    angles = [math.degrees(abs(math.atan2(middle[0] * y - middle[1] * x, middle[0] * x + middle[1] * y)))
              for x, y in away[:2]]
    if sum(angles) / 2 < LIMITS['half_angle_deg'][0]:
        raise StereoImagingError('listener_pos_m: both speakers are in the same direction from here, so there is no '
                                 'stereo image')
    distances = [math.dist(point, seat) for point in (left, right)]
    return Geometry('positions', *(item / speed * 1000 for item in distances), min(sum(angles) / 2, 90.0),
                    angles[0], -angles[1], *distances)


@dataclasses.dataclass(frozen=True)
class StereoSetup:
    """The checked inputs. Give either both arrival times or all three positions."""

    left_response: tuple
    right_response: tuple
    t_left_ms: Optional[float] = None
    t_right_ms: Optional[float] = None
    left_pos_m: Optional[tuple] = None
    right_pos_m: Optional[tuple] = None
    listener_pos_m: Optional[tuple] = None
    speed_of_sound_mps: float = 343.0
    half_angle_deg: Optional[float] = None  # 30 without positions
    phase_reference: str = 'common'
    sample_rate_hz: int = 48000
    limiter_dbfs: float = -1.0
    sweep_ceiling_dbfs: float = -18.0
    identify_ceiling_dbfs: float = -24.0
    play_cap_minutes: float = PLAY_CAP_MIN
    left_trim_db: float = 0.0
    right_trim_db: float = 0.0
    left_delay_ms: float = 0.0
    right_delay_ms: float = 0.0
    left_inverted: bool = False
    right_inverted: bool = False
    left_peq: tuple = ()
    right_peq: tuple = ()

    def __post_init__(self):
        def put(name, value):
            object.__setattr__(self, name, value)

        for name in LIMITS:
            if getattr(self, name) is not None or name not in ('t_left_ms', 't_right_ms', 'half_angle_deg'):
                put(name, _number(getattr(self, name), name))
        put('sample_rate_hz', _sample_rate(self.sample_rate_hz))
        _choice(self.phase_reference, 'phase_reference', PHASE_REFERENCES)
        for side in CHANNELS:
            put(f'{side}_response', _response(getattr(self, f'{side}_response'), f'{side}_response'))
            _flag(getattr(self, f'{side}_inverted'), f'{side}_inverted')
            put(f'{side}_peq', _peq(getattr(self, f'{side}_peq'), f'{side}_peq'))
        for name in _POSITIONS:
            if getattr(self, name) is not None:
                put(name, _position(getattr(self, name), name))
        times = [getattr(self, name) is not None for name in _TIMES]
        places = [getattr(self, name) is not None for name in _POSITIONS]
        if any(times) and any(places):
            raise StereoImagingError('t_left_ms: give either the arrival times or the positions, not both')
        if not all(times) and not all(places):
            raise StereoImagingError('t_left_ms: needs t_left_ms and t_right_ms, or left_pos_m, right_pos_m and '
                                     'listener_pos_m', 'missing_field')
        if any(places) and self.half_angle_deg is not None:
            raise StereoImagingError('half_angle_deg: follows from the positions, give only one of them')
        self.geometry()

    def geometry(self):
        """The Geometry of the stated times or positions."""
        if self.t_left_ms is None:
            return geometry_from_positions(self.left_pos_m, self.right_pos_m, self.listener_pos_m,
                                           self.speed_of_sound_mps)
        half = 30.0 if self.half_angle_deg is None else self.half_angle_deg
        return Geometry('arrival_times', self.t_left_ms, self.t_right_ms, half, half, -half)

    def chains(self):
        """The stated settings as the ChannelChain of the left and of the right channel."""
        return tuple(ChannelChain(*(getattr(self, f'{side}_{name}')
                                    for name in ('trim_db', 'delay_ms', 'inverted', 'peq'))) for side in CHANNELS)

    def to_dict(self):
        """The inputs as plain JSON, not rounded; they can be used as inputs again."""
        def plain(value):
            return [plain(item) for item in value] if isinstance(value, (list, tuple)) else value
        return {name: plain(value) for name, value in dataclasses.asdict(self).items() if value is not None}


_TIMES, _POSITIONS = ('t_left_ms', 't_right_ms'), ('left_pos_m', 'right_pos_m', 'listener_pos_m')


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement: ``value`` of the ``metric`` against its ``threshold``."""

    code: str
    severity: str
    message: str
    metric: str
    value: Optional[float]
    threshold: Optional[float]
    recommendation: str = ''

    def to_dict(self):
        """The finding as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class BandLevel:
    """One third-octave band."""

    band_hz: float
    left_db: float
    right_db: float
    ild_db: float

    def to_dict(self):
        """The band as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class PhantomPull:
    """Where the image of a centred voice goes; positive is left. The two parts are those of each cue alone."""

    pull_deg: float
    direction: str
    magnitude_deg: float
    itd_alone_deg: float
    ild_alone_deg: float
    half_angle_deg: float

    def to_dict(self):
        """The pull as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class ImagingMetrics:
    """Everything measured or predicted between the two channels. The dicts have one value for each of RANGES_HZ."""

    itd_ms: float
    abs_itd_ms: float
    itd_samples: float
    first_arrival: str
    bands: tuple
    broadband_ild_db: float
    vocal_ild_db: float
    vocal_mean_abs_ild_db: float
    vocal_max_abs_ild_db: float
    boundary_mean_abs_ild_db: float
    boundary_max_abs_ild_db: float
    coherence_aligned: dict
    coherence_raw: dict
    median_phase_deg: dict
    phantom: PhantomPull

    def to_dict(self):
        """The metrics as plain JSON."""
        return _plain(dataclasses.asdict(self))


# ---- physics -------------------------------------------------------------------------------------
def wrap_deg(angle_deg):
    """The same angle from -180 (excluded) to 180."""
    angle = -math.remainder(-_number(angle_deg, 'delta_deg', MATH_LIMITS), 360.0)
    return 180.0 if angle == -180.0 else angle + 0.0


def itd_samples(itd_ms, sample_rate_hz=48000):
    """An ITD in samples."""
    return _number(itd_ms, 'itd_ms', MATH_LIMITS) * _sample_rate(sample_rate_hz) / 1000


def phase_coherence(delta_phase_deg):
    """r_LR: the mean of the cosine of some phase differences, from -1 to 1."""
    if type(delta_phase_deg) not in (list, tuple) or not delta_phase_deg:
        raise StereoImagingError('delta_phase_deg: must be a list of phase differences in degrees')
    values = [math.cos(math.radians(_number(value, 'delta_deg', MATH_LIMITS))) for value in delta_phase_deg]
    return min(max(math.fsum(values) / len(values), -1.0), 1.0)


def _share(value, full):
    return math.sin(math.pi / 2 * min(value / full, 1.0))


def phantom_pull(itd_ms, ild_db, half_angle_deg=30.0):
    """The PhantomPull of a time and a level difference; see the top of this module for the law."""
    itd, ild = _number(itd_ms, 'itd_ms', MATH_LIMITS), _number(ild_db, 'ild_db', MATH_LIMITS)
    half = _number(half_angle_deg, 'half_angle_deg', MATH_LIMITS)
    time_part = math.copysign(_share(abs(itd), FULL_PAN_ITD_MS), itd)
    level_part = math.copysign(_share(abs(ild), FULL_PAN_ILD_DB), ild)
    if itd * ild >= 0:
        total = min(max(time_part + level_part, -1.0), 1.0)
    else:
        left = abs(itd) - TRADING_MS_PER_DB * abs(ild)
        total = (math.copysign(_share(left, FULL_PAN_ITD_MS), itd) if left >= 0
                 else math.copysign(_share(-left / TRADING_MS_PER_DB, FULL_PAN_ILD_DB), ild))
    pull = _tidy(total * half)
    return PhantomPull(pull, _side(pull), abs(pull), time_part * half + 0.0, level_part * half + 0.0, half)


def peaking_response(freq_hz, q, gain_db, at_hz, sample_rate_hz=48000):
    """The complex response at ``at_hz`` of the peaking filter of CamillaDSP (RBJ)."""
    item, rate = PeqFilter(freq_hz, q, gain_db), _sample_rate(sample_rate_hz)
    at = _number(at_hz, 'freq_hz', POINT_LIMITS, 'at_hz')
    return _peaking(item, rate, cmath.exp(-2j * math.pi * at / rate))


def _peaking(item, rate, z):
    omega = 2 * math.pi * item.freq_hz / rate
    alpha, size, middle = math.sin(omega) / (2 * item.q), 10 ** (item.gain_db / 40), -2 * math.cos(omega) * z
    square = z * z
    return ((1 + alpha * size + middle + (1 - alpha * size) * square)
            / (1 + alpha / size + middle + (1 - alpha / size) * square))


def _peq_response(filters, rate, freq):
    z, total = cmath.exp(-2j * math.pi * freq / rate), 1.0
    for item in filters:
        total *= _peaking(item, rate, z)
    return total


def _interpolate(logs, values, at, turning=False):
    """Linear over log frequency; angles take the short way round."""
    index = min(max(bisect.bisect_right(logs, at), 1), len(logs) - 1)
    low, high = values[index - 1], values[index]
    part = min(max((at - logs[index - 1]) / (logs[index] - logs[index - 1]), 0.0), 1.0)
    return low + part * (math.remainder(high - low, 360.0) if turning else high - low)


def _phase_grid():
    low, high = RANGES_HZ['broadband']
    count = math.ceil(math.log2(high / low) * PHASE_POINTS_PER_OCTAVE)
    return tuple(low * (high / low) ** (index / count) for index in range(count + 1))


PHASE_GRID_HZ = _phase_grid()
_IN_RANGE = {name: tuple(index for index, freq in enumerate(PHASE_GRID_HZ) if low * 0.999999 <= freq <= high * 1.000001)
             for name, (low, high) in RANGES_HZ.items()}


class _Pair:
    """The two measured channels at the frequencies that are needed, and what settings make of them."""

    def __init__(self, setup):
        self.rate, self.geometry = setup.sample_rate_hz, setup.geometry()
        responses = setup.left_response, setup.right_response
        lowest = max(points[0][0] for points in responses)
        highest = min(points[-1][0] for points in responses)
        self.band_hz = []
        for centre in CENTRES_HZ:           # at the ends of the data, only what was measured of a band counts
            low, high = max(centre * 10 ** -0.05, lowest), min(centre * 10 ** 0.05, highest)
            self.band_hz.append([low * (high / low) ** ((index + 0.5) / SAMPLES_PER_BAND)
                                 for index in range(SAMPLES_PER_BAND)])
        self.levels, self.phases = [], []
        for points, arrival in zip(responses, (self.geometry.t_left_ms, self.geometry.t_right_ms)):
            logs = [math.log(point[0]) for point in points]
            spl = [point[1] for point in points]
            flight = arrival if setup.phase_reference == 'common' else 0.0
            own = [math.remainder(point[2] + 0.36 * point[0] * flight, 360.0) for point in points]
            self.levels.append([[_interpolate(logs, spl, math.log(freq)) for freq in band] for band in self.band_hz])
            self.phases.append([_interpolate(logs, own, math.log(freq), True) for freq in PHASE_GRID_HZ])

    def _bands(self, side, chain):
        result = []
        for freqs, levels in zip(self.band_hz, self.levels[side]):
            if chain.peq:
                levels = [level + 20 * math.log10(abs(_peq_response(chain.peq, self.rate, freq)))
                          for freq, level in zip(freqs, levels)]
            top = max(levels)               # so that the power of a uniform band is exact
            mean = math.fsum(10 ** ((level - top) / 10) for level in levels) / len(levels)
            result.append(top + 10 * math.log10(mean) + chain.trim_db)
        return result

    def _phase(self, side, chain):
        turn = 180.0 if chain.inverted else 0.0
        if not chain.peq:
            return [value + turn for value in self.phases[side]]
        return [value + turn + math.degrees(cmath.phase(_peq_response(chain.peq, self.rate, freq)))
                for value, freq in zip(self.phases[side], PHASE_GRID_HZ)]

    def metrics(self, chains):
        """The ImagingMetrics with these settings."""
        left, right = (self._bands(side, chain) for side, chain in enumerate(chains))
        ild = [_tidy(a - b) for a, b in zip(left, right)]
        itd = _tidy(self.geometry.t_right_ms + chains[1].delay_ms - self.geometry.t_left_ms - chains[0].delay_ms)
        aligned = [wrap_deg(a - b) for a, b in zip(*(self._phase(side, chain) for side, chain in enumerate(chains)))]
        raw = [value + 0.36 * freq * itd for value, freq in zip(aligned, PHASE_GRID_HZ)]
        vocal, boundary = ild[VOCAL_BANDS], ild[BOUNDARY_BANDS]
        vocal_size, boundary_size = [abs(value) for value in vocal], [abs(value) for value in boundary]
        vocal_ild = _tidy(statistics.fmean(vocal))
        return ImagingMetrics(
            itd, abs(itd), itd * self.rate / 1000, _side(itd).replace('center', 'both'),
            tuple(BandLevel(*item) for item in zip(BANDS_HZ, left, right, ild)), _tidy(statistics.fmean(ild)),
            vocal_ild, _tidy(statistics.fmean(vocal_size)), max(vocal_size), _tidy(statistics.fmean(boundary_size)),
            max(boundary_size),
            *({name: _tidy(phase_coherence([values[index] for index in indexes]), 9)
               for name, indexes in _IN_RANGE.items()} for values in (aligned, raw)),
            {name: _tidy(statistics.median(abs(aligned[index]) for index in indexes))
             for name, indexes in _IN_RANGE.items()},
            phantom_pull(itd, vocal_ild, self.geometry.half_angle_deg))


# ---- judgement -----------------------------------------------------------------------------------
def _is_inverted(metrics):
    """The name of the range that shows an inversion, or None."""
    return next((name for name in ('broadband', 'vocal_bass')
                 if metrics.coherence_aligned[name] <= INVERTED_COHERENCE
                 or metrics.median_phase_deg[name] >= INVERTED_MEDIAN_DEG), None)


def _judge_image(metrics):
    found, inverted = [], _is_inverted(metrics)
    if inverted:
        by_mean = metrics.coherence_aligned[inverted] <= INVERTED_COHERENCE
        found.append(Finding(
            'LR_POLARITY_INVERTED_FAIL', 'FAIL',
            f'Without the time of flight the speakers work against each other ({inverted}: r_LR '
            f'{metrics.coherence_aligned[inverted]:+.2f}, median phase difference '
            f'{metrics.median_phase_deg[inverted]:.0f} deg). Bass and voices in the centre cancel.',
            *((f'coherence_aligned.{inverted}', metrics.coherence_aligned[inverted], INVERTED_COHERENCE) if by_mean
              else (f'median_phase_deg.{inverted}', metrics.median_phase_deg[inverted], INVERTED_MEDIAN_DEG)),
            'Check the wires of both speakers for swapped + and -. If the wiring cannot be changed, '
            'invert one channel.'))
    if metrics.abs_itd_ms > HAAS_LIMIT_MS:
        found.append(Finding(
            'HAAS_PRECEDENCE_COLLAPSE_WARN', 'WARN',
            f'The {metrics.first_arrival} speaker arrives {metrics.abs_itd_ms:.3g} ms first, so the whole stage '
            'collapses into it (precedence effect).', 'abs_itd_ms', metrics.abs_itd_ms, HAAS_LIMIT_MS,
            f'Delay the {metrics.first_arrival} speaker or sit at the same distance from both.'))
    if metrics.vocal_mean_abs_ild_db > VOCAL_ILD_LIMIT_DB:
        side = _side(metrics.vocal_ild_db)
        found.append(Finding(
            'PHANTOM_CENTER_PULL_WARN', 'WARN',
            f'From 300 Hz to 3 kHz the speakers differ by {metrics.vocal_mean_abs_ild_db:.2f} dB on average'
            + (', in both directions, which smears voices.' if side == 'center'
               else f', mostly louder on the {side}, which pulls voices off the centre.'),
            'vocal_mean_abs_ild_db', metrics.vocal_mean_abs_ild_db, VOCAL_ILD_LIMIT_DB,
            'Turn the louder speaker down and point both at the seat in the same way.'))
    if metrics.boundary_max_abs_ild_db > BOUNDARY_LIMIT_DB:
        worst = max(metrics.bands[BOUNDARY_BANDS], key=lambda item: abs(item.ild_db))
        text = (f'At {worst.band_hz:g} Hz the {_side(worst.ild_db)} speaker is {abs(worst.ild_db):.2f} dB louder, as '
                'if it alone stood in a corner or at a wall.')
        if metrics.vocal_mean_abs_ild_db > VOCAL_ILD_LIMIT_DB:
            text += ' The voices differ too, so a part of this can be the level of the whole speaker.'
        found.append(Finding(
            'ASYMMETRIC_BOUNDARY_LOADING_WARN', 'WARN', text, 'boundary_max_abs_ild_db',
            metrics.boundary_max_abs_ild_db, BOUNDARY_LIMIT_DB,
            'Give both speakers the same distance to walls and corners, then cut what is left on the louder one.'))
    if not inverted:
        name = min(('bass', 'vocal', 'treble'), key=metrics.coherence_aligned.get)
        if metrics.coherence_aligned[name] < 0:
            found.append(Finding(
                'LOW_PHASE_COHERENCE_INFO', 'INFO', f'Only in one range ({name}) the phases oppose each other: r_LR '
                f'{metrics.coherence_aligned[name]:+.2f}. Inverting a whole channel would not mend that.',
                f'coherence_aligned.{name}', metrics.coherence_aligned[name], 0.0,
                'Compare crossovers and the polarity of the single drivers of both speakers.'))
    if all(item.severity == 'INFO' for item in found):
        found.append(Finding('STEREO_IMAGE_OK_INFO', 'INFO', 'Time, level and polarity of both speakers match.',
                             'phantom_pull_deg', metrics.phantom.pull_deg, None))
    return found


def _judge_safety(setup, required_ms):
    found = []

    def fail(code, message, metric, value, threshold, advice):
        found.append(Finding(code, 'FAIL', message, metric, value, threshold, advice))

    for side, chain in zip(CHANNELS, setup.chains()):
        gains = [(f'{side}_trim_db', chain.trim_db)]
        gains += [(f'{side}_peq[{index}].gain_db', item.gain_db) for index, item in enumerate(chain.peq)]
        for metric, gain in gains:
            if gain > MAX_GAIN_DB:
                fail('POSITIVE_GAIN_FAIL', f'{metric} boosts by {gain:g} dB. Only cuts are allowed.', metric, gain,
                     MAX_GAIN_DB, 'Set it to 0 dB or below and turn the other speaker down instead.')
        if chain.delay_ms < DELAY_MS[0]:
            fail('NEGATIVE_DELAY_FAIL', f'{side}_delay_ms is negative ({chain.delay_ms:g} ms).', f'{side}_delay_ms',
                 chain.delay_ms, DELAY_MS[0], 'Delay the other speaker instead.')
        if chain.delay_ms > DELAY_MS[1]:
            fail('EXCESSIVE_DELAY_FAIL', f'{side}_delay_ms is {chain.delay_ms:g} ms, above the limit of '
                 f'{DELAY_MS[1]:g} ms.', f'{side}_delay_ms', chain.delay_ms, DELAY_MS[1],
                 'Move the speakers or the seat closer together.')
    if required_ms > DELAY_MS[1]:
        fail('EXCESSIVE_DELAY_FAIL', f'Aligning the speakers takes {required_ms:.4g} ms of delay, above the limit of '
             f'{DELAY_MS[1]:g} ms.', 'required_delay_ms', required_ms, DELAY_MS[1],
             'Move the speakers or the seat, or treat the two as separate zones.')
    if not LIMITER_DBFS[0] <= setup.limiter_dbfs <= LIMITER_DBFS[1]:
        low = setup.limiter_dbfs < LIMITER_DBFS[0]
        fail('LIMITER_OUT_OF_BOUNDS_FAIL', f'The limiter at {setup.limiter_dbfs:g} dBFS is outside '
             f'{LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.', 'limiter_dbfs', setup.limiter_dbfs,
             LIMITER_DBFS[0 if low else 1], 'Use -1 dBFS unless the amplifier needs less.')
    for code, metric, threshold, name in (
            ('SWEEP_CEILING_FAIL', 'sweep_ceiling_dbfs', MAX_SWEEP_DBFS, 'measurement sweep'),
            ('IDENTIFY_CEILING_FAIL', 'identify_ceiling_dbfs', MAX_IDENTIFY_DBFS, 'signal that identifies a speaker')):
        value = getattr(setup, metric)
        if value > threshold:
            fail(code, f'The {name} may reach {value:g} dBFS; the limit is {threshold:g} dBFS.', metric, value,
                 threshold, f'Set {metric} to {threshold:g} or below.')
    if setup.play_cap_minutes > PLAY_CAP_MIN:
        fail('PLAY_CAP_FAIL', f'The play cap of {setup.play_cap_minutes:g} min is above {PLAY_CAP_MIN:g} min.',
             'play_cap_minutes', setup.play_cap_minutes, PLAY_CAP_MIN, f'Set it to {PLAY_CAP_MIN:g} min or less.')
    return found


# ---- analysis ------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class StereoImagingReport:
    """The judged pair, with the stated settings."""

    preset: Optional[str]
    setup: StereoSetup
    geometry: Geometry
    required_delay_ms: float
    metrics: ImagingMetrics
    findings: tuple

    @property
    def status(self):
        """PASS, WARN or FAIL: the worst severity of all findings."""
        return _status(self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    @property
    def safety_findings(self):
        """The findings that violate a hard bound."""
        return tuple(item for item in self.findings if item.code in SAFETY_CODES)

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
                'ok': self.ok, 'status': self.status, 'preset': self.preset, 'geometry': self.geometry.to_dict(),
                'required_delay_ms': self.required_delay_ms, 'metrics': self.metrics.to_dict(),
                'findings': [item.to_dict() for item in self.findings], 'inputs': self.setup.to_dict(),
                'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


def _setup(preset, values):
    """The stated values over those of the preset. Times replace positions and the other way round."""
    fields = {field.name: field for field in dataclasses.fields(StereoSetup)}
    for name in values:
        if name not in fields:
            raise StereoImagingError(f'{name}: is not a known argument', 'unknown_field')
    stated = {name: value for name, value in values.items() if value is not None}
    base = {}
    if preset is not None:
        base = preset_inputs(preset)
        for names, others in ((_TIMES, _POSITIONS), (_POSITIONS, (*_TIMES, 'half_angle_deg'))):
            if any(name in stated for name in names):
                base = {name: value for name, value in base.items() if name not in others}
    merged = {**base, **stated}
    for name in ('left_response', 'right_response'):
        if name not in merged:
            raise StereoImagingError(f'{name}: is required without a preset', 'missing_field')
    return StereoSetup(**merged)


def _analyze(preset, setup, pair):
    required, metrics = abs(pair.geometry.itd_ms), pair.metrics(setup.chains())
    findings = (*_judge_safety(setup, required), *_judge_image(metrics))
    return StereoImagingReport(preset, setup, pair.geometry, required, metrics, findings)


def analyze_stereo_imaging(preset=None, **values):
    """Judge one pair of speakers and return a StereoImagingReport.

    The arguments are the fields of ``StereoSetup``; they replace those of the ``preset``. None stands for a value that
    is not given. Raises StereoImagingError for invalid values.
    """
    setup = _setup(preset, values)
    return _analyze(preset, setup, _Pair(setup))


# ---- solver --------------------------------------------------------------------------------------
def assert_cut_only(trims_db=(), peq=()):
    """True if no trim and no filter is above 0 dB; raises otherwise."""
    gains = [_number(value, 'left_trim_db', label='trims_db') for value in trims_db]
    gains += [item.gain_db for item in _peq(peq, 'peq')]
    if any(gain > MAX_GAIN_DB for gain in gains):
        raise StereoImagingError('gain_db: only cuts are allowed, a gain must be 0 dB or below', 'unsafe_gain')
    return True


def _shape(index, q, rate, cache):
    """The cut in every band for 1 dB of cut at one band, from a filter of -6 dB."""
    if (index, q) not in cache:
        item = PeqFilter(_tidy(CENTRES_HZ[index], 1), q, -6.0)
        cache[index, q] = [20 * math.log10(abs(_peq_response((item,), rate, freq))) / -6 for freq in CENTRES_HZ]
    return cache[index, q]


def _matching_cuts(ild, rate):
    """Peaking cuts for the left and the right channel that bring the ILD of the bands toward 0.

    Greedy least squares: each step takes the filter that lowers the squared error most and then fits all depths again.
    A filter goes only to the channel that was louder there to begin with, so that no cut mends another one.
    """
    cache, chosen = {}, []                  # chosen: [sign, index, q, depth]; sign 1 cuts the left

    def rest(skip=None):
        left = list(ild)
        for item in chosen:
            if item is not skip:
                left = [value - item[0] * item[3] * part
                        for value, part in zip(left, _shape(item[1], item[2], rate, cache))]
        return left

    def depth(left, sign, index, q, skip=None):
        shape = _shape(index, q, rate, cache)
        spent = sum(item[3] for item in chosen if item[0] == sign and item is not skip)
        wanted = sign * sum(a * b for a, b in zip(left, shape)) / sum(part * part for part in shape)
        return min(max(wanted, 0.0), MAX_CUT_DB, max(MAX_TOTAL_CUT_DB - spent, 0.0))

    def error(left, sign=0, index=0, q=PEQ_QS[0], cut=0.0):
        return sum((value - sign * cut * part) ** 2 for value, part in zip(left, _shape(index, q, rate, cache)))

    while True:
        left = rest()
        if max(map(abs, left)) <= PEQ_START_DB:
            break
        options = []
        for index, value in enumerate(left):
            sign = 1 if value > 0 else -1
            if abs(value) > PEQ_START_DB and sign * ild[index] > PEQ_START_DB \
                    and sum(item[0] == sign for item in chosen) < MAX_ADDED_PEQ:
                for q in PEQ_QS:
                    cut = depth(left, sign, index, q)
                    if cut >= MIN_CUT_DB:
                        options.append((error(left, sign, index, q, cut), [sign, index, q, cut]))
        best = min(options, default=None, key=lambda option: option[0])
        if best is None or best[0] > MIN_GAIN_RATIO * error(left):
            break
        chosen.append(best[1])
        for _ in range(4):
            for item in chosen:
                item[3] = depth(rest(item), item[0], item[1], item[2], item)
    return tuple(tuple(PeqFilter(_tidy(CENTRES_HZ[index], 1), q, -_tidy(math.floor(cut * 100) / 100, 2))
                       for item_sign, index, q, cut in sorted(chosen, key=lambda item: item[1])
                       if item_sign == sign and cut >= MIN_CUT_DB) for sign in (1, -1))


@dataclasses.dataclass(frozen=True)
class RecenterSolution:
    """A correction and its predicted result. If it is ``refused``, there is nothing to use in it."""

    preset: Optional[str]
    before: StereoImagingReport
    refused: bool
    findings: tuple
    left: Optional[ChannelChain] = None
    right: Optional[ChannelChain] = None
    added_trim_db: float = 0.0
    trimmed_channel: Optional[str] = None
    delayed_channel: Optional[str] = None
    polarity_changed: Optional[str] = None
    added_peq_count: int = 0
    after: Optional[ImagingMetrics] = None
    camilladsp_yaml: Optional[str] = None
    verification: Optional[dict] = None

    @property
    def status(self):
        """FAIL if it is refused, otherwise the status of the pair with the correction."""
        return 'FAIL' if self.refused else _status(self.findings)

    @property
    def ok(self):
        """Whether there is a safe correction."""
        return self.status != 'FAIL'

    def improvement(self):
        """{metric: {'before', 'after'}} of the main metrics, or None."""
        if self.after is None:
            return None

        def main(metrics):
            return {'abs_itd_ms': metrics.abs_itd_ms, 'broadband_ild_db': metrics.broadband_ild_db,
                    'vocal_mean_abs_ild_db': metrics.vocal_mean_abs_ild_db,
                    'boundary_max_abs_ild_db': metrics.boundary_max_abs_ild_db,
                    'phantom_pull_deg': metrics.phantom.pull_deg, 'r_lr_raw': metrics.coherence_raw['broadband'],
                    'r_lr_aligned': metrics.coherence_aligned['broadband']}
        after = main(self.after)
        return {name: {'before': value, 'after': after[name]} for name, value in main(self.before.metrics).items()}

    def to_dict(self):
        """The solution as plain JSON."""
        return {'schema_version': SCHEMA_VERSION, 'kind': SOLUTION_KIND, 'applied': False, 'live_sound_changed': False,
                'ok': self.ok, 'status': self.status, 'refused': self.refused, 'preset': self.preset,
                'before_status': self.before.status, 'before': self.before.metrics.to_dict(),
                'before_findings': [item.to_dict() for item in self.before.findings],
                **{name: getattr(self, name) and getattr(self, name).to_dict() for name in ('left', 'right', 'after')},
                **{name: getattr(self, name) for name in ('added_trim_db', 'trimmed_channel', 'delayed_channel',
                                                          'polarity_changed', 'added_peq_count')},
                'findings': [item.to_dict() for item in self.findings], 'improvement': _plain(self.improvement()),
                'operating_limits': {name: getattr(self.before.setup, name) for name in (
                    'limiter_dbfs', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs', 'play_cap_minutes')},
                'camilladsp_yaml': self.camilladsp_yaml, 'verification': copy.deepcopy(self.verification),
                'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


def solve_stereo_recenter(preset=None, **values):
    """A cut-only correction for one pair of speakers as a RecenterSolution; the arguments are those of the analysis.

    It is refused, without any settings or configuration, if the inputs violate a hard safety bound or if the speakers
    are more than 20 ms apart.
    """
    setup = _setup(preset, values)
    pair = _Pair(setup)
    before = _analyze(preset, setup, pair)
    if before.safety_findings:
        return RecenterSolution(preset, before, True, before.safety_findings)

    itd, chains = pair.geometry.itd_ms, list(setup.chains())
    delays = _tidy(max(itd, 0.0), 4), _tidy(max(-itd, 0.0), 4)
    chains = [dataclasses.replace(chain, delay_ms=delay) for chain, delay in zip(chains, delays)]
    flipped = None
    if _is_inverted(before.metrics):
        # An inversion that was stated for one channel only is taken back, otherwise the right one is inverted.
        flipped = 0 if chains[0].inverted and not chains[1].inverted else 1
        chains[flipped] = dataclasses.replace(chains[flipped], inverted=not chains[flipped].inverted)

    ild = [item.ild_db for item in before.metrics.bands]
    middle = statistics.median(ild)
    louder = 0 if middle > 0 else 1
    room = chains[louder].trim_db - LIMITS['left_trim_db'][0]
    cut = _tidy(min(abs(middle), MAX_ADDED_TRIM_DB, room), 2)
    chains[louder] = dataclasses.replace(chains[louder], trim_db=_tidy(chains[louder].trim_db - cut))
    added = _matching_cuts([value - math.copysign(cut, middle) for value in ild], setup.sample_rate_hz)
    # A channel holds at most MAX_PEQ filters; the deepest cuts are the ones worth keeping.
    added = [tuple(sorted(new, key=lambda item: item.gain_db)[:MAX_PEQ - len(chain.peq)])
             for new, chain in zip(added, chains)]
    chains = [dataclasses.replace(chain, peq=chain.peq + tuple(sorted(new, key=lambda item: item.freq_hz)))
              for chain, new in zip(chains, added)]

    after = pair.metrics(chains)
    findings = tuple(_judge_image(after))
    config = build_camilladsp_config(*chains, setup.sample_rate_hz, setup.limiter_dbfs)
    text = render_camilladsp_yaml(config)
    verification = verify_camilladsp_yaml(text)
    if not verification['ok'] or _status(findings) == 'FAIL':
        problem = '; '.join(verification['violations']) or 'the image would still fail'
        return RecenterSolution(preset, before, True, (*findings, Finding(
            'UNSAFE_CORRECTION_FAIL', 'FAIL', f'The correction was refused: {problem}.', 'camilladsp_yaml', None, None,
            'Correct the position, level or wiring of the speakers first.')))
    return RecenterSolution(
        preset, before, False, findings, *chains, -cut + 0.0, CHANNELS[louder] if cut else None,
        CHANNELS[0 if delays[0] else 1] if any(delays) else None, None if flipped is None else CHANNELS[flipped],
        sum(map(len, added)), after, text, verification)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(left, right, sample_rate_hz=48000, limiter_dbfs=-1.0):
    """The CamillaDSP 4.1 configuration of two ChannelChain as a dict; raises if anything is outside a hard bound."""
    rate = _sample_rate(sample_rate_hz)
    ceiling = _number(limiter_dbfs, 'limiter_dbfs', {'limiter_dbfs': (*LIMITER_DBFS, 'dBFS')})
    filters, pipeline = {}, []
    for channel, (side, chain) in enumerate(zip(CHANNELS, (left, right))):
        if not isinstance(chain, ChannelChain):
            raise StereoImagingError(f'{side}: must be a ChannelChain')
        assert_cut_only((chain.trim_db,), chain.peq)
        delay = _number(chain.delay_ms, 'delay', {'delay': (*DELAY_MS, 'ms')}, f'{side} delay_ms')
        own = {}
        if chain.inverted:
            own['polarity'] = {'type': 'Gain', 'parameters': {'gain': 0.0, 'scale': 'dB', 'inverted': True}}
        own['trim'] = {'type': 'Gain', 'parameters': {'gain': chain.trim_db, 'scale': 'dB', 'inverted': False}}
        for index, item in enumerate(chain.peq, 1):
            own[f'match_{index}'] = {'type': 'Biquad', 'parameters': {
                'type': 'Peaking', 'freq': item.freq_hz, 'q': item.q, 'gain': item.gain_db}}
        own['delay'] = {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms', 'subsample': True}}
        own['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
        own = {f'{side}_{name}': item for name, item in own.items()}
        filters.update(own)
        pipeline.append({'type': 'Filter', 'channels': [channel], 'names': list(own)})
    devices = {'samplerate': rate, 'chunksize': CHUNKSIZE, **{
        name: {'type': 'Alsa', 'channels': 2, 'device': f'hw:{name.upper()}_PLACEHOLDER', 'format': 'S32_LE'}
        for name in ('capture', 'playback')}}
    return {'devices': devices, 'filters': filters, 'pipeline': pipeline}


def _yaml_scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is list:
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if type(value) is float:
        text = f'{value + 0.0:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is int or re.fullmatch(r'[A-Za-z_]\w*', value):
        return str(value)
    return f'"{value}"'


def _yaml_lines(mapping, indent):
    for key, value in mapping.items():
        if type(value) is dict:
            yield f'{indent}{key}:'
            yield from _yaml_lines(value, indent + '  ')
        elif type(value) is list and value and type(value[0]) is dict:
            yield f'{indent}{key}:'
            for item in value:
                first, *rest = _yaml_lines(item, '')
                yield f'{indent}  - {first}'
                yield from (f'{indent}    {line}' for line in rest)
        else:
            yield f'{indent}{key}: {_yaml_scalar(value)}'


def render_camilladsp_yaml(config):
    """The YAML text of a configuration from ``build_camilladsp_config``."""
    if type(config) is not dict:
        raise StereoImagingError('config: must be a configuration from build_camilladsp_config')
    return '\n'.join((
        '# Stereo re-centering for CamillaDSP 4.1. Cut-only; not applied.',
        '# Replace both device placeholders, and check the file before loading it with the volume turned down.',
        *_yaml_lines(config, ''))) + '\n'


_YAML_ENTRY = re.compile(r'([A-Za-z_]\w*):(?: +(\S.*))?')
_YAML_NUMBER = re.compile(r'-?\d+(\.\d+)?')


def _yaml_value(text, line):
    if text.startswith('[') and text.endswith(']'):
        return [_yaml_value(item.strip(), line) for item in text[1:-1].split(',')] if text != '[]' else []
    if re.fullmatch(r'"[^"\\]*"', text):
        return text[1:-1]
    if text in ('true', 'false'):
        return text == 'true'
    if _YAML_NUMBER.fullmatch(text) and len(text) <= 32:
        return float(text) if '.' in text else int(text)
    if re.fullmatch(r'[A-Za-z_]\w*', text):
        return text
    raise StereoImagingError(f'camilladsp_yaml: line {line} is not in the form that is written here', 'invalid_yaml')


def parse_camilladsp_yaml(text):
    """The dict of a YAML text as ``render_camilladsp_yaml`` writes it.

    This is no general YAML parser: anything outside that small form is refused and never guessed at.
    """
    if type(text) is not str or len(text) > MAX_INPUT_BYTES or text.count('\n') > MAX_YAML_LINES:
        raise StereoImagingError(f'camilladsp_yaml: must be a text of at most {MAX_YAML_LINES} lines', 'invalid_yaml')
    lines = [(len(line) - len(line.lstrip(' ')), line.strip(' '), number)
             for number, line in enumerate(text.split('\n'), 1) if line.strip(' ') and line.lstrip(' ')[0] != '#']

    def refuse(at):
        number = lines[min(at, len(lines) - 1)][2] if lines else 1
        raise StereoImagingError(f'camilladsp_yaml: line {number} is not in the form that is written here',
                                 'invalid_yaml')

    def block(at, indent):
        if indent > 2 * MAX_DEPTH:
            refuse(at)
        if lines[at][1].startswith('- '):
            items = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = indent + 2, lines[at][1][2:].strip(' '), lines[at][2]
                item, at = block(at, indent + 2)
                items.append(item)
            return items, at
        found = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            entry = _YAML_ENTRY.fullmatch(lines[at][1])
            if not entry or entry[1] in found:
                refuse(at)
            if entry[2] is not None:
                found[entry[1]] = _yaml_value(entry[2], lines[at][2])
                at += 1
            elif at + 1 < len(lines) and lines[at + 1][0] == indent + 2:
                found[entry[1]], at = block(at + 1, indent + 2)
            else:
                refuse(at)
        return found, at

    if not lines:
        refuse(0)
    config, end = block(0, 0)
    if end != len(lines) or type(config) is not dict:
        refuse(end)
    return config


def _own_rules(config):
    """What the linter does not demand but this module does."""
    def number(value, low, high):
        return _is_finite(value) and low <= value <= high

    if set(config) != {'devices', 'filters', 'pipeline'}:
        yield 'The configuration must have devices, filters and pipeline and nothing else'
        return
    for name in ('capture', 'playback'):
        if 'PLACEHOLDER' not in str(config['devices'][name]['device']):
            yield f'devices.{name} names a device instead of a placeholder'
    delays, kinds = {}, {}
    for name, item in config['filters'].items():
        kind, values = item['type'], item['parameters']
        kinds[name] = kind
        if kind == 'Gain' or kind == 'Biquad' and values['type'] == 'Peaking':
            if not number(values['gain'], -150.0, MAX_GAIN_DB) or values.get('scale', 'dB') != 'dB':
                yield f'Filter {name}: the gain must be 0 dB or below, in dB'
        elif kind == 'Delay':
            delays[name] = values['delay']
            if not number(values['delay'], *DELAY_MS) or values['unit'] != 'ms':
                yield f'Filter {name}: the delay must be from {DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms'
        elif kind == 'Limiter':
            if not number(values['clip_limit'], *LIMITER_DBFS):
                yield f'Filter {name}: clip_limit must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS'
        else:
            yield f'Filter {name}: this kind of filter is not written here'
    chains = {0: [], 1: []}
    for step in config['pipeline']:
        if step['type'] != 'Filter' or step.get('bypassed'):
            yield 'The pipeline may only have filter steps that are not bypassed'
            continue
        for channel in step['channels']:
            chains.setdefault(channel, []).extend(step['names'])
    if set(chains) != {0, 1}:
        yield 'The pipeline must use the channels 0 and 1 and no other'
    for channel, names in chains.items():
        if not names or kinds.get(names[-1]) != 'Limiter':
            yield f'Channel {channel} must end with a limiter'
        if math.fsum(delays.get(name, 0.0) for name in names) > DELAY_MS[1]:
            yield f'Channel {channel} is delayed by more than {DELAY_MS[1]:g} ms in all'


def verify_camilladsp_yaml(config):
    """Check an emitted configuration, a YAML text or its dict, with the rules here and with ``lint_dsp_config``.

    Returns {'ok', 'violations', 'warnings', 'lint_verdict'} and never raises for what is in the configuration.
    """
    violations = []
    try:
        if type(config) is str:
            config = parse_camilladsp_yaml(config)
        violations += _own_rules(config)
    except StereoImagingError as error:
        return {'ok': False, 'violations': [error.message], 'warnings': [], 'lint_verdict': None}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        violations.append('The configuration does not have the structure that is written here')
    lint = lint_dsp_config(config, speaker_mode='stereo')
    violations += lint['violations']
    return {'ok': not violations, 'violations': violations, 'warnings': lint['warnings'],
            'lint_verdict': lint['verdict']}


# ---- presets -------------------------------------------------------------------------------------
def _measured(arrival_ms, level_db=84.0, bumps=(), inverted=False, highpass_hz=45.0):
    """A made-up response: a high-pass of second order, bumps of (freq_hz, octaves, dB) and the time of flight."""
    points = []
    for step in range(-26, 27):             # sixth octaves, 50 Hz to 20 kHz
        freq = round(1000 * 2 ** (step / 6), 1)
        x = 1j * freq / highpass_hz
        corner = x * x / (x * x + math.sqrt(2) * x + 1)
        level = level_db + 20 * math.log10(abs(corner)) + math.fsum(
            gain * math.exp(-(math.log2(freq / centre) / width) ** 2) for centre, width, gain in bumps)
        phase = math.degrees(cmath.phase(corner)) - 0.36 * freq * arrival_ms + (180 if inverted else 0)
        points.append((freq, round(level, 3), round(math.remainder(phase, 360.0), 3)))
    return tuple(points)


def _flight_ms(speaker, seat):
    return math.dist(speaker, seat) / 343.0 * 1000


_STUDIO = {'left_pos_m': (-1.0, 0.0, 1.2), 'right_pos_m': (1.0, 0.0, 1.2), 'listener_pos_m': (0.0, -1.732, 1.2)}
_BENCH = {'left_pos_m': (-0.9, 0.0, 1.4), 'right_pos_m': (0.9, 0.0, 1.4), 'listener_pos_m': (-0.5, -1.0, 1.5)}


def _placed(places, left, right):
    return {**places, **{f'{side}_response': _measured(_flight_ms(places[f'{side}_pos_m'], places['listener_pos_m']),
                                                       **options) for side, options in zip(CHANNELS, (left, right))}}


def _timed(left_ms, right_ms, left=None, right=None):
    return {'t_left_ms': left_ms, 't_right_ms': right_ms, 'left_response': _measured(left_ms, **(left or {})),
            'right_response': _measured(right_ms, **(right or {}))}


# name: (description, expected status, inputs)
PRESETS = {
    'symmetric_studio_clean': (
        'equilateral triangle with a matched pair', 'PASS',
        _placed(_STUDIO, {'bumps': ((160.0, 0.5, 0.6),)}, {'bumps': ((2000.0, 0.7, 0.4),)})),
    'off_center_workbench_itd_warn': (
        'listener at the bench, much closer to the left speaker', 'WARN',
        _placed(_BENCH, {'level_db': 86.3}, {'level_db': 84.0})),
    'corner_vs_open_bay_ild_warn': (
        'left speaker in a corner, right one beside the open bay', 'WARN',
        _timed(6.0, 6.1, {'bumps': ((100.0, 0.9, 6.0),)}, {'bumps': ((200.0, 0.4, -1.0),)})),
    'inverted_polarity_right_fail': (
        'right speaker with swapped + and -', 'FAIL', _timed(5.0, 5.3, None, {'inverted': True})),
    'haas_collapse_3ms_warn': (
        'right speaker about 1 m further away', 'WARN', _timed(4.0, 7.0)),
    'excessive_delay_fail': (
        'second speaker 8 m further away, at the open door', 'FAIL', _timed(3.0, 26.5, None, {'level_db': 78.0})),
    'positive_trim_boost_fail': (
        'attempt to boost the quieter speaker', 'FAIL',
        {**_timed(5.0, 5.0, {'level_db': 82.0}), 'left_trim_db': 2.0,
         'left_peq': (PeqFilter(100.0, 1.5, 1.5),)}),
    'balanced_garage_2_1_recentered': (
        'mains above a subwoofer, right one closer, louder and near a wall, already corrected', 'PASS',
        {**_timed(7.4, 5.9, {'highpass_hz': 80.0}, {'highpass_hz': 80.0, 'level_db': 86.0,
                                                   'bumps': ((125.0, 0.5, 3.5),)}),
         'right_delay_ms': 1.5, 'right_trim_db': -2.0, 'right_peq': (PeqFilter(125.0, 1.5, -3.5),)}),
}


def preset_inputs(name):
    """The inputs of one preset, as a copy."""
    return copy.deepcopy(PRESETS[_choice(name, 'preset', PRESETS)][2])


def list_presets():
    """{name: {'description', 'expected_status'}} of all presets."""
    return {name: {'description': text, 'expected_status': status} for name, (text, status, _) in PRESETS.items()}


# ---- JSON input ----------------------------------------------------------------------------------
def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError('a name is there twice')
    return found


# Also a text without an end, up to where it stops: every character is then read only once.
_JSON_TEXT = re.compile(r'"(?:[^"\\]|\\.)*+"?', re.S)


def _no_constant(name):
    raise ValueError(f'{name} is no number')


def parse_input(data):
    """The inputs in JSON bytes or text: at most 1 MiB, at most 32 levels deep, and an object of known fields."""
    if type(data) is str:
        data = data.encode('utf-8', 'surrogatepass')
    if type(data) is not bytes:
        raise StereoImagingError('input: must be JSON text')
    if len(data) > MAX_INPUT_BYTES:
        raise StereoImagingError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'too_large')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise StereoImagingError('input: not valid JSON in UTF-8', 'invalid_json') from None
    depth = 0
    for mark in re.findall(r'[\[\]{}]', _JSON_TEXT.sub('', text)):
        depth += 1 if mark in '[{' else -1
        if depth > MAX_DEPTH:
            raise StereoImagingError(f'input: is nested deeper than {MAX_DEPTH} levels', 'too_large')
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise StereoImagingError('input: not valid JSON, or a name is there twice', 'invalid_json') from None
    if type(value) is not dict:
        raise StereoImagingError('input: must be a JSON object')
    return value


def _read_input(path):
    if path == '-':
        if sys.stdin is None:
            raise StereoImagingError('input: there is no standard input', 'file_unreadable')
        try:
            data = getattr(sys.stdin, 'buffer', sys.stdin).read(MAX_INPUT_BYTES + 1)
        except (OSError, ValueError) as error:  # only open for writing, or closed
            raise StereoImagingError(f'input: {getattr(error, "strerror", None) or "cannot be read"}',
                                     'file_unreadable') from None
        return parse_input(data)
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise StereoImagingError('input: not a regular file', 'file_unreadable')
            data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise StereoImagingError(f'input: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    except ValueError as error:             # a null byte in the path
        if isinstance(error, StereoImagingError):
            raise
        raise StereoImagingError('input: not a usable path', 'file_unreadable') from None
    return parse_input(data)


# ---- command line --------------------------------------------------------------------------------
def _finding_lines(findings):
    for item in findings:
        yield f'  [{item.severity}] {item.code}: {item.message}'
        if item.recommendation:
            yield f'         -> {item.recommendation}'


def _titled(title, item):
    return f'{title}: {item.status}' + (f' ({item.preset})' if item.preset else '')


def _analysis_text(report):
    metrics, geometry = report.metrics, report.geometry
    same, pull = metrics.coherence_aligned, metrics.phantom
    lines = [_titled('Stereo imaging', report),
             f'  Arrival         left {geometry.t_left_ms:.3f} ms, right {geometry.t_right_ms:.3f} ms, without delay '
             'settings',
             f'  ITD             {metrics.itd_ms:+.3f} ms, {metrics.itd_samples:+.1f} samples (+ is left first)',
             f'  ILD             broadband {metrics.broadband_ild_db:+.2f} dB, voices {metrics.vocal_ild_db:+.2f} dB '
             '(+ is left louder)',
             f'  Voices          |ILD| {metrics.vocal_mean_abs_ild_db:.2f} dB mean, {metrics.vocal_max_abs_ild_db:.2f} '
             'dB max',
             f'  63 to 250 Hz    |ILD| {metrics.boundary_mean_abs_ild_db:.2f} dB mean, '
             f'{metrics.boundary_max_abs_ild_db:.2f} dB max',
             f"  r_LR aligned    broadband {same['broadband']:+.2f}, bass {same['bass']:+.2f}, voices "
             f"{same['vocal']:+.2f}, treble {same['treble']:+.2f}",
             f"  r_LR raw        broadband {metrics.coherence_raw['broadband']:+.2f}",
             f'  Phantom centre  {pull.magnitude_deg:.1f} deg toward {pull.direction}, of '
             f'{pull.half_angle_deg:.1f} deg',
             '  Hz        left dB  right dB    ILD dB']
    lines += [f'  {item.band_hz:<7g} {item.left_db:>9.2f} {item.right_db:>9.2f} {item.ild_db:>+9.2f}'
              for item in metrics.bands]
    return '\n'.join([*lines, 'Checks:', *_finding_lines(report.findings), SAFETY_NOTE])


def _solution_text(solution):
    lines = [_titled('Stereo re-centering', solution), f'  Before          {solution.before.status}']
    if solution.refused:
        return '\n'.join([*lines, '  Refused: no settings and no configuration are given.', 'Checks:',
                          *_finding_lines(solution.findings), SAFETY_NOTE])
    for side in CHANNELS:
        chain = getattr(solution, side)
        lines.append(f"  {side:<15} trim {chain.trim_db:.2f} dB, delay {chain.delay_ms:.4f} ms, polarity "
                     f"{'inverted' if chain.inverted else 'normal'}")
        lines += [f'                  cut {item.gain_db:.2f} dB at {item.freq_hz:g} Hz, Q {item.q:g}'
                  for item in chain.peq]
    if solution.polarity_changed:
        lines.append(f'  Polarity of the {solution.polarity_changed} channel was changed. Check the wiring first.')
    lines += [f"  {'':<26}{'before':>10}{'after':>10}"]
    lines += [f"  {name:<26}{item['before']:>10.3f}{item['after']:>10.3f}"
              for name, item in solution.improvement().items()]
    return '\n'.join([*lines, 'Checks with the correction:', *_finding_lines(solution.findings),
                      'Use emit-yaml for the configuration.', SAFETY_NOTE])


def _redirect(stream):
    """Send what is still buffered for a reader that left to nowhere, so that the flush at the end does not fail."""
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, stream.fileno())
    os.close(sink)


def _emit(text, stream=None):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    stream = stream or sys.stdout
    try:
        print(text, file=stream, flush=True)        # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        _redirect(stream)


def _emit_json(value):
    _emit(json.dumps(value, indent=2, allow_nan=False))


def _complain(text):
    """One line on stderr. A name from a file can hold control characters; they never reach the terminal."""
    if sys.stderr is not None:
        line = ''.join(mark if mark.isprintable() else ascii(mark)[1:-1] for mark in ' '.join(text.split()))
        _emit(f'error: {line}', sys.stderr)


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


_OPTIONS = {
    'sample_rate_hz': 'sample rate (default 48000)', 'limiter_dbfs': 'limiter, -12.0 to -0.1 (default -1)',
    'sweep_ceiling_dbfs': 'ceiling of a measurement sweep, at most -12 (default -18)',
    'identify_ceiling_dbfs': 'ceiling of an identify signal, at most -20 (default -24)',
    'play_cap_minutes': 'play cap, at most 240 (default)',
    't_left_ms': 'arrival of the left speaker, instead of positions', 't_right_ms': 'arrival of the right speaker',
    'left_trim_db': 'trim, 0 or less', 'right_trim_db': 'trim, 0 or less', 'left_delay_ms': 'delay setting, 0 to 20',
    'right_delay_ms': 'delay setting, 0 to 20'}
_COMMANDS = {'analyze': 'judge a pair of speakers', 'recenter': 'calculate a cut-only correction and what it brings',
             'emit-yaml': 'print the CamillaDSP configuration of that correction'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.stereo_imaging_engine', allow_abbrev=False,
        description='Judge and correct the stereo image of a pair of speakers. Read-only: nothing is applied.',
        epilog='Exit status: 0 pass or warn, 1 fail (recenter and emit-yaml: refused; with --all: any), 2 invalid '
               'values or wrong arguments.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for command, text in _COMMANDS.items():
        sub = commands.add_parser(command, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        source = sub.add_mutually_exclusive_group(required=True)
        source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        source.add_argument('--all', action='store_true', help='every preset')
        source.add_argument('--input', metavar='FILE', help='JSON object with the inputs; - for standard input')
        for name, words in _OPTIONS.items():
            sub.add_argument('--' + name.replace('_', '-'), dest=name, type=float, metavar='N',
                             help=words + '; replaces the value of the preset or file')
        sub.add_argument('--json', action='store_true', help='print JSON')
    sub = commands.add_parser('presets', help='list the presets', description='List the presets.', allow_abbrev=False)
    sub.add_argument('--preset', metavar='NAME', help='print the inputs of this one as JSON, usable with --input')
    sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _merge_input(values, stated):
    if any(name in stated for name in _TIMES):
        values = {name: value for name, value in values.items() if name not in _POSITIONS}
    return {**values, **stated}


def _yaml_result(solution):
    return {'schema_version': SCHEMA_VERSION, 'kind': 'stereo_recenter_yaml', 'applied': False,
            'live_sound_changed': False, 'ok': solution.ok, 'status': solution.status, 'preset': solution.preset,
            'findings': [item.to_dict() for item in solution.findings], 'camilladsp_yaml': solution.camilladsp_yaml,
            'verification': solution.verification}


def _print_yaml(solutions):
    """The configurations; a refusal goes to stderr, or is a comment between several documents."""
    if len(solutions) == 1:
        if solutions[0].ok:
            _emit(solutions[0].camilladsp_yaml.rstrip('\n'))
        else:
            _complain('refused: ' + ' '.join(item.message for item in solutions[0].findings
                                             if item.severity == 'FAIL'))
        return
    parts = []
    for item in solutions:
        text = item.camilladsp_yaml if item.ok else '# Refused: ' + ', '.join(
            finding.code for finding in item.findings if finding.severity == 'FAIL') + '\n'
        parts.append(f'---\n# Preset: {item.preset}\n{text}')
    _emit(''.join(parts).rstrip('\n'))


def _run(options):
    command, as_json, preset = options.pop('command'), options.pop('json'), options.pop('preset')
    if command == 'presets':
        if preset is not None:
            _emit_json(StereoSetup(**preset_inputs(preset)).to_dict())
        elif as_json:
            _emit_json(list_presets())
        else:
            _emit('\n'.join(['Presets:', *(f"  {item['expected_status']}  {name:<32} {item['description']}"
                                           for name, item in list_presets().items())]))
        return 0
    every, path = options.pop('all'), options.pop('input')
    stated = {name: value for name, value in options.items() if value is not None}
    if path is not None:
        stated = _merge_input(_read_input(path), stated)
        if 'preset' in stated:
            raise StereoImagingError('preset: is not a known argument', 'unknown_field')
    work = analyze_stereo_imaging if command == 'analyze' else solve_stereo_recenter
    results = [work(name, **stated) for name in (PRESETS if every else (preset,))]
    ok = all(item.ok for item in results)
    if as_json:
        reports = [_yaml_result(item) if command == 'emit-yaml' else item.to_dict() for item in results]
        if every:
            worst = max((item.status for item in results), key=('PASS', 'WARN', 'FAIL').index)
            _emit_json({'schema_version': SCHEMA_VERSION, 'kind': reports[0]['kind'] + '_set', 'applied': False,
                        'live_sound_changed': False, 'ok': ok, 'status': worst, 'reports': reports})
        else:
            _emit_json(reports[0])
    elif command == 'emit-yaml':
        _print_yaml(results)
    else:
        text = '\n\n'.join(map(_analysis_text if command == 'analyze' else _solution_text, results))
        if every:
            text += '\n\nSummary:\n' + '\n'.join(f'  {item.status}  {item.preset}' for item in results)
        _emit(text)
    return 0 if ok else 1


def main(argv=None):
    """Run one command. 0 is pass or warn, 1 fail or refused, 2 invalid values, also if the reader left early."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        return _run(options)
    except StereoImagingError as error:
        if as_json:
            _emit_json(error_payload(error))
        _complain(error.message)
        return 2


if __name__ == '__main__':
    sys.exit(main())
