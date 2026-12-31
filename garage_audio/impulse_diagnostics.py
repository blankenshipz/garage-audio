"""Room impulse-response diagnostics: decay, clarity, early reflections, polarity, noise and safe levels (stdlib only).

``audit_impulse(...)`` judges one impulse response (IR). It takes either ``samples`` at ``sample_rate_hz``, or the
arguments of ``synthesize_garage_ir``, plus the levels of the measurement and an optional ``preset``. It returns a
frozen ``ImpulseReport``; ``to_dict()`` is plain JSON. The parts are also there on their own: ``synthesize_garage_ir``,
``find_direct``, ``estimate_noise``, ``energy_decay``, ``clarity``, ``find_reflections``, ``classify_rt60``,
``check_safety``, ``load_json`` and ``list_presets``.

Every invalid value raises ``ImpulseDiagnosticsError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers. A level that is a valid number but unsafe is no error but
a finding with the severity FAIL.

Impulse and noise:

* The direct sound is the sample with the largest magnitude, the first one of equals. Where a reflection is stronger
  than the direct sound, it is taken for the direct sound.
* The noise floor is the RMS of the last 10 % or, if larger, that before the arrival, if there are at least 32 samples.
  Zeros that pad the end are left out, as they would hide the noise.
  snr_db is the peak over that RMS; direct_to_noise_db is the RMS of the direct sound, from 0.5 ms before to 1 ms
  after the peak, over it.

Decay, after ISO 3382-1:

* EDC(t) is the backward integral of the squared IR from the direct sound on, in dB below its start. After Lundeby, a
  line through the late decay gives the time at which it meets the noise. The integral ends there, the noise power is
  subtracted, and the energy that the line has beyond that time is added.
* EDT, T20 and T30 are least-squares lines over 0 to -10, -5 to -25 and -5 to -35 dB, extrapolated to 60 dB. Each
  needs a decay that reaches 10 dB further than its range: 20, 35 and 45 dB. RT60 is the first available one of T30,
  T20 and EDT. If there is none, RT60 is unknown and not guessed.

Clarity: C50 and C80 are early over late energy with the limit at 50 and 80 ms, D50 is the early part in percent. The
late energy ends where the decay meets the noise. C50 and C80 are kept within +-100 dB, as there may be no late energy.

Reflections: local peaks of the magnitude, 1 to 40 ms after the direct sound, above -18 dB relative to it and at least
14 dB above the noise RMS. A peak is the largest within 0.5 ms on both sides, so a reflection counts once. Delays are
whole samples. The first null of the comb is at 1 / (2 delay) and its teeth are 1 / delay apart; this holds for
a reflection of the same polarity as the direct sound.

The classes of RT60, the 2 dB limit of C50 and the limits for reflections are conventions of this module for garages.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. Only ``load_json`` opens a
file, the one that is named, for reading.
"""
from __future__ import annotations

import argparse
import bisect
import copy
import dataclasses
import json
import math
import os
import random
import re
import stat
import sys
from typing import Optional

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'sample_rate_hz': (8000.0, 192000.0, 'Hz'), 'rt60_s': (0.05, 5.0, 's'), 'noise_floor_dbfs': (-160.0, 0.0, 'dBFS'),
    'direct_delay_ms': (0.0, 100.0, 'ms'), 'duration_s': (0.15, 10.0, 's'), 'peak_amplitude': (0.001, 4.0, ''),
    'diffuse_gain': (0.0, 0.5, ''), 'delay_ms': (0.1, 100.0, 'ms'), 'gain_linear': (0.0, 0.99, ''),
    'speed_of_sound_mps': (300.0, 380.0, 'm/s'),
    # Only what is a level at all. Whether it is safe is judged by check_safety.
    'sweep_level_dbfs': (-200.0, 200.0, 'dBFS'), 'identify_level_dbfs': (-200.0, 200.0, 'dBFS'),
    'limiter_ceiling_dbfs': (-200.0, 200.0, 'dBFS'), 'play_cap_minutes': (1.0, 1e6, 'min'),
    'gain_db': (-200.0, 200.0, 'dB')}
MAX_SAMPLES = 1_000_000
MAX_SAMPLE_VALUE = 1000.0
MIN_PEAK = 1e-6
MIN_AFTER_DIRECT_S = 0.1                    # C80 needs some time after its 80 ms
MAX_REFLECTIONS = 32
MAX_EQ_GAINS = 32
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_JSON_DEPTH = 16

SPEED_OF_SOUND_MPS = 343.0
FEET_PER_METRE = 3.280839895013123
DB_FLOOR = -200.0                           # for the logarithm of digital silence
CLARITY_CAP_DB = 100.0

# Judgements.
SEVERITIES = ('PASS', 'WARN', 'FAIL')
CLIP_AMPLITUDE = 0.999
WARN_SNR_DB, FAIL_SNR_DB = 35.0, 20.0
MIN_PRE_ARRIVAL_SAMPLES = 32
MIN_R_SQUARED = 0.90
DRY_RT60_S, IDEAL_RT60_S, LIVE_RT60_S = 0.35, 0.65, 1.10
MIN_C50_DB = 2.0
REFLECTION_WINDOW_MS = (1.0, 40.0)
REFLECTION_THRESHOLD_DB = -18.0
REFLECTION_OVER_NOISE_DB = 14.0             # 5 sigma, so that noise is not taken for reflections
PEAK_WINDOW_MS = 0.5
SEVERE_REFLECTION_DB, SEVERE_REFLECTION_MS = -6.0, 15.0
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = -12.0, -20.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
PLAY_CAP_MIN = 240.0

# Name, start and end of the fit in dB, and the decay in dB that it needs.
DECAY_FITS = (('EDT', 0.0, -10.0, 20.0), ('T20', -5.0, -25.0, 35.0), ('T30', -5.0, -35.0, 45.0))
FIT_POINTS = 4000
BLOCK_S = 0.005
ROOM_CLASSES = ('dry', 'ideal_garage', 'live_warn', 'cavernous_warn')

PRESETS = {
    'treated-2car-garage': {
        'description': 'two-car garage with absorbers at the first reflections',
        'rt60_s': 0.45, 'noise_floor_dbfs': -85.0, 'seed': 1,
        'early_reflections': ({'delay_ms': 4.0, 'gain_linear': 0.2, 'surface': 'floor'},
                              {'delay_ms': 9.0, 'gain_linear': 0.16, 'surface': 'side wall'})},
    'nearfield-workbench-desk': {
        'description': 'small speakers close to the listener in a well-damped corner',
        'rt60_s': 0.3, 'noise_floor_dbfs': -90.0, 'direct_delay_ms': 2.5, 'diffuse_gain': 0.05, 'seed': 2,
        'early_reflections': ({'delay_ms': 1.5, 'gain_linear': 0.35, 'surface': 'desk'},)},
    'bare-concrete-cavern': {
        'description': 'empty garage with bare concrete and strong floor and wall reflections',
        'rt60_s': 1.8, 'noise_floor_dbfs': -85.0, 'direct_delay_ms': 9.0, 'seed': 3,
        'early_reflections': ({'delay_ms': 2.5, 'gain_linear': 0.75, 'surface': 'concrete floor'},
                              {'delay_ms': 8.0, 'gain_linear': 0.6, 'surface': 'side wall'},
                              {'delay_ms': 21.0, 'gain_linear': 0.45, 'surface': 'rear wall'})},
    'workbench-comb-bounce': {
        'description': 'treated garage with a -3.5 dB bounce off the workbench after 3.2 ms',
        'rt60_s': 0.45, 'noise_floor_dbfs': -85.0, 'seed': 4,
        'early_reflections': ({'delay_ms': 3.2, 'gain_linear': 10 ** (-3.5 / 20), 'surface': 'workbench'},)},
    'inverted-wiring-sub': {
        'description': 'subwoofer with swapped wires in a live garage with low clarity',
        'rt60_s': 0.95, 'noise_floor_dbfs': -85.0, 'polarity': -1, 'seed': 5,
        'early_reflections': ({'delay_ms': 12.0, 'gain_linear': 0.3, 'surface': 'garage door'},)},
    'unsafe-sweep-level-6dbfs': {
        'description': 'good room, but the sweep is played at -6 dBFS',
        'rt60_s': 0.45, 'noise_floor_dbfs': -85.0, 'sweep_level_dbfs': -6.0, 'seed': 6},
    'clipped-mic-preamp': {
        'description': 'microphone preamplifier that clips and hisses',
        'rt60_s': 0.5, 'noise_floor_dbfs': -15.0, 'peak_amplitude': 1.4, 'seed': 7},
    'unsafe-limiter-and-playcap': {
        'description': 'good room, but the limiter is at 0 dBFS and the play cap at 300 min',
        'rt60_s': 0.45, 'noise_floor_dbfs': -85.0, 'limiter_ceiling_dbfs': 0.0, 'play_cap_minutes': 300, 'seed': 8}}

ASSUMPTIONS = (
    'The impulse response is linear, uncompressed and taken with one omnidirectional microphone at one position.',
    'All bands are judged together; ISO 3382-1 uses octave bands, and bass decays longer than the rest.',
    'An inverted main lobe may also come from the microphone or the interface; check them before the speaker wires.')
SAFETY_NOTE = ('Read-only: nothing was played, measured or changed. EQ advice is cut-only; a comb null must never be '
               'filled with a boost.')


class ImpulseDiagnosticsError(ValueError):
    """An invalid value. ``message`` starts with the name of the parameter; ``code`` is stable."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    """{'code', 'message'} of an ImpulseDiagnosticsError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name, label=None):
    """A finite float within LIMITS[name]."""
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        raise ImpulseDiagnosticsError(
            f'{label or name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _sample_rate(value):
    rate = _number(value, 'sample_rate_hz')
    if not rate.is_integer():
        raise ImpulseDiagnosticsError('sample_rate_hz: must be a whole number')
    return int(rate)


def _samples(values, sample_rate_hz):
    """The checked samples as a tuple of floats."""
    if type(values) not in (list, tuple):
        raise ImpulseDiagnosticsError('samples: must be a list of numbers')
    least = math.ceil(MIN_AFTER_DIRECT_S * sample_rate_hz)
    if not least <= len(values) <= MAX_SAMPLES:
        raise ImpulseDiagnosticsError(f'samples: must be {least} to {MAX_SAMPLES} values at {sample_rate_hz} Hz')
    for index, value in enumerate(values):
        if not _is_finite(value) or abs(value) > MAX_SAMPLE_VALUE:
            raise ImpulseDiagnosticsError(
                f'samples[{index}]: must be a finite number from {-MAX_SAMPLE_VALUE:g} to {MAX_SAMPLE_VALUE:g}')
    return tuple(map(float, values))


def _gains(values, name):
    if type(values) not in (list, tuple) or len(values) > MAX_EQ_GAINS:
        raise ImpulseDiagnosticsError(f'{name}: must be a list of at most {MAX_EQ_GAINS} numbers')
    return tuple(_number(value, 'gain_db', f'{name}[{index}]') for index, value in enumerate(values))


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


def _db(amplitude):
    """An amplitude in dB, not below DB_FLOOR."""
    return max(DB_FLOOR, 20 * math.log10(amplitude)) if amplitude > 0 else DB_FLOOR


def _power(values):
    return math.fsum(value * value for value in values) / len(values)


class _Plain:
    """to_dict() for the dataclasses here."""

    def to_dict(self):
        """The values as plain JSON."""
        return _plain(dataclasses.asdict(self))


# ---- synthesis -----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class EarlyReflection(_Plain):
    """One mirror-like reflection of a synthetic room, relative to the direct sound."""

    delay_ms: float
    gain_linear: float
    surface: str = 'unknown'


def _reflections(values):
    if type(values) not in (list, tuple) or len(values) > MAX_REFLECTIONS:
        raise ImpulseDiagnosticsError(f'early_reflections: must be a list of at most {MAX_REFLECTIONS} reflections')
    found = []
    for index, value in enumerate(values):
        label = f'early_reflections[{index}]'
        if isinstance(value, EarlyReflection):
            value = dataclasses.asdict(value)
        if type(value) is not dict or not {'delay_ms', 'gain_linear'} <= set(value) <= {
                'delay_ms', 'gain_linear', 'surface'}:
            raise ImpulseDiagnosticsError(f'{label}: must have delay_ms, gain_linear and optionally surface')
        surface = value.get('surface', 'unknown')
        if type(surface) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}', surface):
            raise ImpulseDiagnosticsError(f'{label}.surface: must be 1 to 40 letters, digits, spaces or _ . -')
        found.append(EarlyReflection(_number(value['delay_ms'], 'delay_ms', f'{label}.delay_ms'),
                                     _number(value['gain_linear'], 'gain_linear', f'{label}.gain_linear'), surface))
    return tuple(found)


def _synthesis(rt60_s, early_reflections=(), noise_floor_dbfs=-90.0, polarity=1, direct_delay_ms=5.0,
               sample_rate_hz=48000, duration_s=None, peak_amplitude=0.5, seed=0, diffuse_gain=0.1):
    """The checked arguments of synthesize_garage_ir."""
    rate, rt60 = _sample_rate(sample_rate_hz), _number(rt60_s, 'rt60_s')
    delay = _number(direct_delay_ms, 'direct_delay_ms')
    if not _is_finite(polarity) or polarity not in (1, -1):
        raise ImpulseDiagnosticsError('polarity: must be 1 or -1')
    if type(seed) is not int or not 0 <= seed < 2 ** 63:
        raise ImpulseDiagnosticsError('seed: must be a whole number from 0 to 2^63 - 1')
    duration = delay / 1000 + max(0.3, 1.25 * rt60) if duration_s is None else _number(duration_s, 'duration_s')
    count = round(duration * rate)
    if count > MAX_SAMPLES:
        raise ImpulseDiagnosticsError(f'duration_s: gives more than {MAX_SAMPLES} samples at {rate} Hz')
    reflections = _reflections(early_reflections)
    for index, item in enumerate(reflections):
        if round(delay * rate / 1000) + round(item.delay_ms * rate / 1000) >= count:
            raise ImpulseDiagnosticsError(f'early_reflections[{index}].delay_ms: is after the end of the response')
    if round(delay * rate / 1000) >= count:
        raise ImpulseDiagnosticsError('direct_delay_ms: is after the end of the response')
    return {'rt60_s': rt60, 'early_reflections': reflections,
            'noise_floor_dbfs': _number(noise_floor_dbfs, 'noise_floor_dbfs'), 'polarity': int(polarity),
            'direct_delay_ms': delay, 'sample_rate_hz': rate, 'duration_s': duration,
            'peak_amplitude': _number(peak_amplitude, 'peak_amplitude'), 'seed': seed,
            'diffuse_gain': _number(diffuse_gain, 'diffuse_gain')}


def synthesize_garage_ir(rt60_s, early_reflections=(), noise_floor_dbfs=-90.0, polarity=1, direct_delay_ms=5.0,
                         sample_rate_hz=48000, duration_s=None, peak_amplitude=0.5, seed=0, diffuse_gain=0.1):
    """A synthetic impulse response as a list of floats; the same arguments always give the same samples.

    It is a direct impulse of ``peak_amplitude``, the reflections, and a diffuse tail: noise that starts within
    +-``diffuse_gain`` of the direct sound and decays by 60 dB in ``rt60_s``. Gaussian noise with the RMS
    ``noise_floor_dbfs`` is added, and all is clipped at full scale as in a converter. Delays are rounded to samples.
    The default duration lasts until the tail has decayed by 75 dB, and at least 0.3 s.
    """
    return _render(_synthesis(rt60_s, early_reflections, noise_floor_dbfs, polarity, direct_delay_ms, sample_rate_hz,
                              duration_s, peak_amplitude, seed, diffuse_gain))


def _render(plan):
    rate, rng = plan['sample_rate_hz'], random.Random(plan['seed'])
    count, start = round(plan['duration_s'] * rate), round(plan['direct_delay_ms'] * rate / 1000)
    room = [0.0] * count
    step, level = 10 ** (-3 / (plan['rt60_s'] * rate)), plan['diffuse_gain']
    for index in range(start + 1, count):
        level *= step
        room[index] = level * (2 * rng.random() - 1)
    # The diffuse tail is left out at these samples, so that a reflection has exactly its gain.
    peaks = {start: 1.0}
    for item in plan['early_reflections']:
        index = start + round(item.delay_ms * rate / 1000)
        peaks[index] = peaks.get(index, 0.0) + item.gain_linear
    for index, gain in peaks.items():
        room[index] = gain
    scale, noise = plan['polarity'] * plan['peak_amplitude'], 10 ** (plan['noise_floor_dbfs'] / 20)
    return [min(1.0, max(-1.0, scale * value + rng.gauss(0.0, noise))) for value in room]


# ---- direct sound and noise ----------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class DirectSound(_Plain):
    """The peak of the impulse response."""

    index: int
    arrival_ms: float
    peak: float
    peak_dbfs: float
    polarity: str
    clipped: bool
    crest_factor_db: float


def find_direct(samples, sample_rate_hz=48000):
    """The DirectSound: the first of the samples with the largest magnitude."""
    rate = _sample_rate(sample_rate_hz)
    return _direct(_samples(samples, rate), rate)


def _direct(values, rate):
    size = max(max(values), -min(values))
    if size < MIN_PEAK:
        raise ImpulseDiagnosticsError(f'samples: are silent, with no peak of at least {MIN_PEAK:g}')
    index = next(index for index, value in enumerate(values) if abs(value) == size)
    if len(values) - index < math.ceil(MIN_AFTER_DIRECT_S * rate):
        raise ImpulseDiagnosticsError(
            f'samples: must last at least {1000 * MIN_AFTER_DIRECT_S:g} ms from the peak on, which is at sample {index}')
    return DirectSound(index, 1000 * index / rate, values[index], _db(size),
                       'positive' if values[index] >= 0 else 'inverted', size >= CLIP_AMPLITUDE,
                       _db(size) - _db(math.sqrt(_power(values))))


@dataclasses.dataclass(frozen=True)
class NoiseEstimate(_Plain):
    """The noise floor and what stands out of it."""

    tail_rms_dbfs: float
    pre_arrival_rms_dbfs: Optional[float]
    noise_floor_dbfs: float
    source: str
    snr_db: float
    direct_to_noise_db: float


def estimate_noise(samples, sample_rate_hz=48000):
    """The NoiseEstimate from the last 10 % and, if it is long enough, the time before the direct sound."""
    rate = _sample_rate(sample_rate_hz)
    values = _samples(samples, rate)
    return _noise(values, rate, _direct(values, rate))


def _tail_power(values):
    return _power(values[-max(1, len(values) // 10):])


def _recorded(values, direct):
    """The samples without zeros that pad the end, which would hide the noise of the recording."""
    end = next(index for index in range(len(values), 0, -1) if values[index - 1] != 0)
    size = min(end // 10, end - direct.index - 1)
    # Single pulses in digital silence have no noise. Their last pulse must not pass for it.
    if size < MIN_PRE_ARRIVAL_SAMPLES or 2 * values[end - size:end].count(0.0) > size:
        return values
    return values[:end]


def _noise(values, rate, direct):
    tail = _db(math.sqrt(_tail_power(_recorded(values, direct))))
    before = None
    if direct.index >= MIN_PRE_ARRIVAL_SAMPLES:
        # Without the rise of the direct sound itself.
        guard = min(direct.index // 4, round(PEAK_WINDOW_MS * rate / 1000))
        before = _db(math.sqrt(_power(values[:direct.index - guard])))
    floor = tail if before is None else max(tail, before)
    window = values[max(0, direct.index - round(rate * 0.0005)):direct.index + round(rate * 0.001) + 1]
    return NoiseEstimate(tail, before, floor, 'tail' if floor == tail else 'pre_arrival', direct.peak_dbfs - floor,
                         _db(math.sqrt(_power(window))) - floor)


# ---- decay ---------------------------------------------------------------------------------------
def _line(xs, ys):
    """Slope, offset and r squared of the least-squares line, or None if all ``xs`` are equal."""
    count = len(xs)
    if count < 2:
        return None
    x_mean, y_mean = math.fsum(xs) / count, math.fsum(ys) / count
    sxx = math.fsum((x - x_mean) ** 2 for x in xs)
    syy = math.fsum((y - y_mean) ** 2 for y in ys)
    sxy = math.fsum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    if sxx == 0:
        return None
    slope = sxy / sxx
    return slope, y_mean - slope * x_mean, sxy * sxy / (sxx * syy) if syy > 0 else 0.0


def _truncation(squares, noise_power, rate):
    """(samples until the decay meets the noise, energy of the decay beyond them or None without a decay)."""
    size = max(8, round(BLOCK_S * rate))
    levels = [10 * math.log10(max(math.fsum(part) / len(part), 1e-20))
              for part in (squares[start:start + size] for start in range(0, len(squares), size))]
    floor = 10 * math.log10(max(noise_power, 1e-20))
    above = [index for index, level in enumerate(levels) if level > floor + 5]
    if not above:
        return len(squares), None
    first = next((index for index, level in enumerate(levels) if level <= floor + 5), len(levels))
    signal_end = min(len(squares), (above[-1] + 1) * size)
    # Without the block of the direct sound. The late decay counts most, as in Lundeby's method.
    decay = range(1, first)
    late = [index for index in decay if levels[index] <= floor + 25]
    blocks = late if len(late) >= 3 else decay
    line = _line([(index + 0.5) * size for index in blocks], [levels[index] for index in blocks]) \
        if len(blocks) >= 3 else None
    if line is None or line[0] >= 0:
        return signal_end, None
    slope, offset, _ = line
    end = min(len(squares), max(signal_end, math.ceil((floor - offset) / slope)))
    beyond = 10 ** ((slope * end + offset) / 10) * 10 / (math.log(10) * -slope)
    return end, beyond


@dataclasses.dataclass(frozen=True)
class DecayFit(_Plain):
    """One line through a part of the decay curve, extrapolated to 60 dB."""

    name: str
    rt60_s: float
    r_squared: float


@dataclasses.dataclass(frozen=True)
class Decay(_Plain):
    """The energy decay and its reverberation times; those that the noise does not allow are None."""

    edt_s: Optional[float]
    t20_s: Optional[float]
    t30_s: Optional[float]
    rt60_s: Optional[float]
    rt60_source: Optional[str]
    r_squared: Optional[float]
    room_class: Optional[str]
    decay_range_db: float
    truncation_ms: float
    curve: tuple


def _level(energy, total):
    return 10 * math.log10(energy / total) if energy > 0 else DB_FLOOR


def _energy_curve(squares, noise_power, end, beyond):
    """The energy from each sample on until ``end``, without the noise; it never rises."""
    curve, total, largest = [0.0] * end, beyond or 0.0, beyond or 0.0
    for index in range(end - 1, -1, -1):
        total += squares[index] - noise_power
        largest = max(largest, total)
        curve[index] = largest
    return curve


def _fit(name, curve, high, low, rate):
    """The DecayFit of the curve from ``high`` to ``low`` dB."""
    total = curve[0]
    # The curve falls, so that it rises when negated.
    first = bisect.bisect_left(curve, -total * 10 ** (high / 10), key=lambda value: -value)
    last = bisect.bisect_right(curve, -total * 10 ** (low / 10), key=lambda value: -value)
    points = range(first, last, max(1, (last - first) // FIT_POINTS))
    if len(points) < 3:
        return None
    line = _line([index / rate for index in points], [_level(curve[index], total) for index in points])
    if line is None or line[0] >= 0:
        return None
    return DecayFit(name, -60 / line[0], line[2])


def energy_decay(samples, sample_rate_hz=48000):
    """The Decay of an impulse response from its direct sound on."""
    rate = _sample_rate(sample_rate_hz)
    values = _samples(samples, rate)
    direct = _direct(values, rate)
    return _decay(values, rate, direct, _noise(values, rate, direct))


def _decay(values, rate, direct, noise):
    after = values[direct.index:]
    # Zeros at the end are padding. They must not pass for a noise floor that the decay has reached.
    filled = next(index for index in range(len(after), 0, -1) if after[index - 1] != 0)
    after = after[:filled]
    squares = [value * value for value in after]
    noise_power = max(10 ** (noise.noise_floor_dbfs / 10), _tail_power(after))
    end, beyond = _truncation(squares, noise_power, rate)
    if beyond is None:
        return Decay(None, None, None, None, None, None, None, 0.0, 1000 * end / rate, ())
    curve = _energy_curve(squares, noise_power, end, beyond)
    reach = -_level(beyond, curve[0])
    fits = {name: _fit(name, curve, high, low, rate) if reach >= need else None
            for name, high, low, need in DECAY_FITS}
    best = fits['T30'] or fits['T20'] or fits['EDT']
    points = []
    for level in range(0, -65, -5):
        index = bisect.bisect_left(curve, -curve[0] * 10 ** (level / 10), key=lambda value: -value)
        if -level > reach or index >= len(curve):
            break
        points.append({'level_db': float(level), 'time_ms': 1000 * index / rate})
    return Decay(*(fits[name] and fits[name].rt60_s for name in ('EDT', 'T20', 'T30')), best and best.rt60_s,
                 best and best.name, best and best.r_squared, best and classify_rt60(best.rt60_s), reach,
                 1000 * end / rate, tuple(points))


def classify_rt60(rt60_s):
    """``dry``, ``ideal_garage``, ``live_warn`` or ``cavernous_warn``."""
    if not _is_finite(rt60_s) or rt60_s <= 0:
        raise ImpulseDiagnosticsError('rt60_s: must be a finite number above 0 s')
    value = _tidy(rt60_s)
    if value < DRY_RT60_S:
        return 'dry'
    return 'ideal_garage' if value <= IDEAL_RT60_S else 'live_warn' if value <= LIVE_RT60_S else 'cavernous_warn'


# ---- clarity -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Clarity(_Plain):
    """Early against late energy."""

    c50_db: float
    c80_db: float
    d50_percent: float


def clarity(samples, sample_rate_hz=48000):
    """The Clarity of an impulse response from its direct sound on."""
    rate = _sample_rate(sample_rate_hz)
    values = _samples(samples, rate)
    direct = _direct(values, rate)
    return _clarity(values, rate, direct, _noise(values, rate, direct))


def _clarity(values, rate, direct, noise):
    squares = [value * value for value in values[direct.index:]]
    end = _truncation(squares, 10 ** (noise.noise_floor_dbfs / 10), rate)[0]

    def split(milliseconds):
        limit = min(end, math.ceil(_tidy(milliseconds * rate / 1000)))
        return math.fsum(squares[:limit]), math.fsum(squares[limit:end])

    def ratio_db(parts):
        early, late = parts                 # early has the peak and is never 0
        return CLARITY_CAP_DB if late == 0 else max(-CLARITY_CAP_DB, min(CLARITY_CAP_DB, 10 * math.log10(early / late)))

    speech = split(50)
    return Clarity(ratio_db(speech), ratio_db(split(80)), 100 * speech[0] / sum(speech))


# ---- reflections ---------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Reflection(_Plain):
    """One reflection that was found, with the comb filter that it makes together with the direct sound."""

    delay_ms: float
    rel_db: float
    delta_m: float
    delta_ft: float
    f_null_hz: float
    f_comb_hz: float
    severe: bool
    surface: Optional[str] = None


def find_reflections(samples, sample_rate_hz=48000, speed_of_sound_mps=SPEED_OF_SOUND_MPS):
    """The Reflections from 1 to 40 ms after the direct sound, in the order of their arrival."""
    rate = _sample_rate(sample_rate_hz)
    values, speed = _samples(samples, rate), _number(speed_of_sound_mps, 'speed_of_sound_mps')
    direct = _direct(values, rate)
    return _find_reflections(values, rate, direct, _noise(values, rate, direct), speed)


def _find_reflections(values, rate, direct, noise, speed, known=()):
    sizes = [abs(value) for value in values]
    reach, peak = max(1, round(PEAK_WINDOW_MS * rate / 1000)), sizes[direct.index]
    noise_gate = 10 ** ((noise.noise_floor_dbfs + REFLECTION_OVER_NOISE_DB) / 20)
    low, high = (_tidy(limit * rate / 1000) for limit in REFLECTION_WINDOW_MS)
    found = []
    for offset in range(math.ceil(low), math.floor(high) + 1):
        index = direct.index + offset
        size = sizes[index] if index < len(sizes) else 0.0
        if size <= 0 or size < noise_gate:
            continue
        rel_db = _tidy(20 * math.log10(size / peak), 9)
        # The first of equal samples counts, and only once.
        if (rel_db <= REFLECTION_THRESHOLD_DB or max(sizes[index - reach:index]) >= size
                or max(sizes[index + 1:index + reach + 1], default=0.0) > size):
            continue
        delay = offset / rate
        near = min(known, key=lambda item: abs(item.delay_ms - 1000 * delay), default=None)
        surface = near.surface if near and abs(near.delay_ms - 1000 * delay) <= PEAK_WINDOW_MS else None
        found.append(Reflection(
            1000 * delay, rel_db, delay * speed, delay * speed * FEET_PER_METRE, 1 / (2 * delay), 1 / delay,
            rel_db >= SEVERE_REFLECTION_DB and _tidy(1000 * delay) <= SEVERE_REFLECTION_MS, surface))
    return tuple(found)


# ---- safety --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding(_Plain):
    """One judgement; ``code`` is stable."""

    code: str
    category: str
    severity: str
    message: str
    recommendation: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class MeasurementLevels(_Plain):
    """The levels at which a measurement is to be played. They are checked for being numbers, not for being safe."""

    sweep_level_dbfs: float = -20.0
    identify_level_dbfs: float = -30.0
    limiter_ceiling_dbfs: float = -1.0
    play_cap_minutes: float = PLAY_CAP_MIN
    eq_cuts_db: tuple = ()
    peq_gains_db: tuple = ()

    def __post_init__(self):
        for name in ('sweep_level_dbfs', 'identify_level_dbfs', 'limiter_ceiling_dbfs', 'play_cap_minutes'):
            object.__setattr__(self, name, _number(getattr(self, name), name))
        for name in ('eq_cuts_db', 'peq_gains_db'):
            object.__setattr__(self, name, _gains(getattr(self, name), name))


def check_safety(**levels):
    """The Findings for the fields of ``MeasurementLevels``: one FAIL for each unsafe value, else one PASS."""
    fields = {field.name for field in dataclasses.fields(MeasurementLevels)}
    for name in levels:
        if name not in fields:
            raise ImpulseDiagnosticsError(f'{name}: is not a known argument', 'unknown_field')
    return _check_safety(MeasurementLevels(**levels))


def _check_safety(levels):
    found = []

    def fail(code, message, recommendation):
        found.append(Finding(code, 'safety', 'FAIL', message, recommendation))

    if levels.sweep_level_dbfs > MAX_SWEEP_DBFS:
        fail('UNSAFE_SWEEP_LEVEL', f'The sweep at {levels.sweep_level_dbfs:g} dBFS is above {MAX_SWEEP_DBFS:g} dBFS.',
             f'Do not play it. Use at most {MAX_SWEEP_DBFS:g} dBFS and start lower.')
    if levels.identify_level_dbfs > MAX_IDENTIFY_DBFS:
        fail('UNSAFE_IDENTIFY_LEVEL', f'The identification signal at {levels.identify_level_dbfs:g} dBFS is above '
             f'{MAX_IDENTIFY_DBFS:g} dBFS.', f'Do not play it. Use at most {MAX_IDENTIFY_DBFS:g} dBFS.')
    low, high = LIMITER_RANGE_DBFS
    if not low <= levels.limiter_ceiling_dbfs <= high:
        fail('UNSAFE_LIMITER_CEILING', f'The limiter ceiling of {levels.limiter_ceiling_dbfs:g} dBFS is not within '
             f'{low:.1f} to {high:.1f} dBFS.', f'Set the limiter from {low:.1f} to {high:.1f} dBFS.')
    if levels.play_cap_minutes > PLAY_CAP_MIN:
        fail('PLAY_CAP_EXCEEDED', f'The play cap of {levels.play_cap_minutes:g} min is above {PLAY_CAP_MIN:g} min.',
             f'Set the play cap to at most {PLAY_CAP_MIN:g} min.')
    for name in ('eq_cuts_db', 'peq_gains_db'):
        boosts = [f'{gain:g}' for gain in getattr(levels, name) if gain > 0]
        if boosts:
            fail('POSITIVE_EQ_GAIN', f"{name} has boosts: {', '.join(boosts)} dB.",
                 'Use cuts only, with gains of 0 dB or less.')
    return tuple(found) or (Finding('SAFETY_OK', 'safety', 'PASS', 'Sweep, identification, limiter, play cap and EQ '
                                    'gains are within the safe bounds.'),)


# ---- judgement -----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class EqCut(_Plain):
    """A recommended cut. A gain above 0 dB is refused."""

    freq_hz: float
    q: float
    gain_db: float
    reason: str

    def __post_init__(self):
        if not _is_finite(self.gain_db) or self.gain_db > 0:
            raise ImpulseDiagnosticsError('gain_db: must be a finite number of at most 0 dB')


@dataclasses.dataclass(frozen=True)
class ImpulseReport:
    """The result of audit_impulse."""

    preset: Optional[str]
    source: str
    inputs: dict
    direct: DirectSound
    noise: NoiseEstimate
    decay: Decay
    clarity: Clarity
    reflections: tuple
    findings: tuple
    recommended_eq_cuts: tuple

    @property
    def status(self):
        """The worst severity of all findings."""
        return max((item.severity for item in self.findings), key=SEVERITIES.index)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    def to_dict(self):
        """The report as plain JSON."""
        return {'schema_version': SCHEMA_VERSION, 'preset': self.preset, 'status': self.status, 'ok': self.ok,
                'source': self.source, 'inputs': _plain(self.inputs), 'direct': self.direct.to_dict(),
                'noise': self.noise.to_dict(), 'decay': self.decay.to_dict(), 'clarity': self.clarity.to_dict(),
                'reflections': [item.to_dict() for item in self.reflections],
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': [item.recommendation for item in self.findings if item.recommendation],
                'recommended_eq_cuts': [item.to_dict() for item in self.recommended_eq_cuts],
                'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


def _judge_direct(direct):
    found = []
    if direct.clipped:
        found.append(Finding('CLIPPED_IMPULSE', 'impulse', 'FAIL', f'The peak of {abs(direct.peak):.3f} is at full '
                             'scale, so the response is distorted.', 'Lower the gain of the microphone preamplifier, '
                             'not the limiter, and measure again.'))
    if direct.polarity == 'inverted':
        found.append(Finding('INVERTED_POLARITY_WARN', 'impulse', 'WARN', 'The main lobe is negative.',
                             'Check the polarity of the microphone chain, then of the speaker wires at both ends.'))
    return found or [Finding('IMPULSE_OK', 'impulse', 'PASS', 'The main lobe is positive and not clipped.')]


def _judge_noise(noise):
    snr = _tidy(noise.snr_db)
    text = f'The peak is {snr:.1f} dB above the noise floor'
    if snr < FAIL_SNR_DB:
        return Finding('UNUSABLE_SNR_FAIL', 'noise', 'FAIL', f'{text}, less than {FAIL_SNR_DB:g} dB.', 'Discard this '
                       'measurement. Remove the noise, such as fans and compressors, and measure again.')
    if snr < WARN_SNR_DB:
        return Finding('LOW_SNR_WARN', 'noise', 'WARN', f'{text}, less than {WARN_SNR_DB:g} dB.', 'Use a longer sweep '
                       f'or a quieter room; do not raise the sweep above {MAX_SWEEP_DBFS:g} dBFS.')
    return Finding('SNR_OK', 'noise', 'PASS', f'{text}.')


def _judge_decay(decay):
    """The Findings and EqCuts for the reverberation time."""
    if decay.rt60_s is None:
        return [Finding('RT60_UNAVAILABLE_WARN', 'decay', 'WARN', f'The decay reaches {decay.decay_range_db:.1f} dB '
                        'above the noise; even EDT needs 20 dB, so RT60 is unknown.',
                        'Measure with less noise and record until the decay has ended.')], []
    found, cuts = [], []
    text = f'RT60 is {decay.rt60_s:.2f} s from {decay.rt60_source}'
    if decay.room_class in ('live_warn', 'cavernous_warn'):
        cavernous = decay.room_class == 'cavernous_warn'
        # After Sabine, RT60 is inversely proportional to the absorption.
        factor = math.ceil(10 * _tidy(decay.rt60_s / IDEAL_RT60_S)) / 10
        where = ('at least two walls, the garage door and the ceiling' if cavernous
                 else 'the first reflection points and one large bare wall')
        found.append(Finding(
            'RT60_CAVERNOUS_WARN' if cavernous else 'RT60_LIVE_WARN', 'decay', 'WARN',
            f"{text}, above {LIVE_RT60_S if cavernous else IDEAL_RT60_S:g} s.",
            f'Raise the total absorption to about {factor:g} times for {IDEAL_RT60_S:g} s: broadband absorbers of '
            f'100 mm on {where}. EQ does not shorten the decay; only cut, never boost.'))
        cuts.append(EqCut(250.0, 0.7, -3.0 if cavernous else -2.0,
                          'broad cut as a starting point, against the build-up of the lower mids; check by ear'))
    else:
        found.append(Finding('RT60_OK', 'decay', 'PASS', f'{text}, {decay.room_class}.'))
    if decay.r_squared < MIN_R_SQUARED:
        found.append(Finding('NON_EXPONENTIAL_DECAY_WARN', 'decay', 'WARN', f'The fit has an r squared of '
                             f'{decay.r_squared:.3f}, less than {MIN_R_SQUARED:g}, so RT60 is not reliable.',
                             'Look for a coupled space, an open door or a disturbance, and measure again.'))
    return found, cuts


def _judge_clarity(result):
    if _tidy(result.c50_db) < MIN_C50_DB:
        return Finding('LOW_CLARITY_WARN', 'clarity', 'WARN', f'C50 is {result.c50_db:.1f} dB, less than '
                       f'{MIN_C50_DB:g} dB, so speech is hard to follow.',
                       'Move the speakers closer to the listener or add absorption.')
    return Finding('CLARITY_OK', 'clarity', 'PASS', f'C50 is {result.c50_db:.1f} dB.')


def _judge_reflections(reflections):
    found = []
    for item in reflections:
        if item.severe:
            place = f' ({item.surface})' if item.surface else ''
            found.append(Finding(
                'SEVERE_EARLY_REFLECTION_WARN', 'reflections', 'WARN', f'A reflection{place} of {item.rel_db:.1f} dB '
                f'comes {item.delay_ms:.2f} ms after the direct sound, on a path that is {item.delta_m:.2f} m '
                f'({item.delta_ft:.2f} ft) longer. Its first null is at {item.f_null_hz:.0f} Hz.',
                f'Absorb it at that surface, or move the speaker or listener. Do not boost at {item.f_null_hz:.0f} '
                'Hz: EQ cannot fill a null.'))
    return found or [Finding('REFLECTIONS_OK', 'reflections', 'PASS', f'None of {len(reflections)} early reflections '
                             'is severe.')]


_SYNTHESIS_FIELDS = ('rt60_s', 'early_reflections', 'noise_floor_dbfs', 'polarity', 'direct_delay_ms',
                     'sample_rate_hz', 'duration_s', 'peak_amplitude', 'seed', 'diffuse_gain')
_LEVEL_FIELDS = tuple(field.name for field in dataclasses.fields(MeasurementLevels))


def audit_impulse(preset=None, **values):
    """Judge one impulse response and return an ImpulseReport.

    The arguments are ``samples`` with an optional ``sample_rate_hz``, or those of ``synthesize_garage_ir``; the fields
    of ``MeasurementLevels``; and ``speed_of_sound_mps``. They replace those of the ``preset``. None stands for a value
    that is not given. Raises ValueError for invalid values.
    """
    for name in values:
        if name not in ('samples', 'speed_of_sound_mps', *_SYNTHESIS_FIELDS, *_LEVEL_FIELDS):
            raise ImpulseDiagnosticsError(f'{name!a}: is not a known argument', 'unknown_field')
    if preset is not None:
        if type(preset) is not str or preset not in PRESETS:
            raise ImpulseDiagnosticsError(f"preset: must be one of {', '.join(PRESETS)}")
        base = {name: value for name, value in PRESETS[preset].items() if name != 'description'}
    else:
        base = {}
    stated = {**base, **{name: value for name, value in values.items() if value is not None}}

    speed = _number(stated.pop('speed_of_sound_mps', SPEED_OF_SOUND_MPS), 'speed_of_sound_mps')
    levels = MeasurementLevels(**{name: stated.pop(name) for name in _LEVEL_FIELDS if name in stated})
    known = ()
    if 'samples' in stated:
        extra = [name for name in stated if name not in ('samples', 'sample_rate_hz')]
        if extra:
            raise ImpulseDiagnosticsError(f"samples: cannot be combined with {', '.join(extra)}")
        rate = _sample_rate(stated.get('sample_rate_hz', 48000))
        samples, source, inputs = _samples(stated['samples'], rate), 'samples', {'sample_rate_hz': rate}
    elif 'rt60_s' in stated:
        plan = _synthesis(**stated)
        rate, known = plan['sample_rate_hz'], plan['early_reflections']
        samples, source = tuple(_render(plan)), 'synthetic'
        inputs = {**plan, 'early_reflections': [item.to_dict() for item in known]}
    else:
        raise ImpulseDiagnosticsError('samples: is required, or rt60_s for a synthetic response')
    inputs = {**inputs, 'sample_count': len(samples), 'speed_of_sound_mps': speed, **dataclasses.asdict(levels)}

    direct = _direct(samples, rate)
    noise = _noise(samples, rate, direct)
    decay, balance = _decay(samples, rate, direct, noise), _clarity(samples, rate, direct, noise)
    reflections = _find_reflections(samples, rate, direct, noise, speed, known)
    decay_findings, cuts = _judge_decay(decay)
    findings = (*_check_safety(levels), *_judge_direct(direct), _judge_noise(noise), *decay_findings,
                _judge_clarity(balance), *_judge_reflections(reflections))
    return ImpulseReport(preset, source, inputs, direct, noise, decay, balance, reflections, findings, tuple(cuts))


def list_presets():
    """The values of all presets by name, as a copy."""
    return {name: copy.deepcopy(values) for name, values in PRESETS.items()}


# ---- JSON input ----------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the parser, which is recursive, sees it."""
    depth = 0
    for match in re.finditer(r'"(?:[^"\\]|\\.)*"?|[\[{]|[\]}]', text, re.DOTALL):
        if match[0] in ('[', '{'):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ImpulseDiagnosticsError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'invalid_input')
        elif match[0] in (']', '}'):
            depth -= 1


def _refuse_constant(name):
    raise ImpulseDiagnosticsError(f'input: {name} is not a finite number', 'invalid_input')


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ImpulseDiagnosticsError('input: has a name twice in one object', 'invalid_input')
    return found


def parse_json(data):
    """The arguments of audit_impulse from the bytes of a JSON object."""
    if type(data) is not bytes:
        raise ImpulseDiagnosticsError('input: must be bytes', 'invalid_input')
    if len(data) > MAX_JSON_BYTES:
        raise ImpulseDiagnosticsError(f'input: is larger than {MAX_JSON_BYTES} bytes', 'invalid_input')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        found = json.loads(text, parse_constant=_refuse_constant, object_pairs_hook=_unique)
    except ImpulseDiagnosticsError:
        raise
    except ValueError:                      # also for wrong UTF-8 and for integers with too many digits
        raise ImpulseDiagnosticsError('input: is not valid JSON in UTF-8', 'invalid_input') from None
    if type(found) is not dict:
        raise ImpulseDiagnosticsError('input: must be a JSON object', 'invalid_input')
    if 'preset' in found:
        raise ImpulseDiagnosticsError("'preset': is not a known argument", 'unknown_field')
    return found


def load_json(path):
    """The arguments of audit_impulse from a JSON file. Only a regular file is read, and no more than the limit."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise ImpulseDiagnosticsError('input: is not a regular file', 'invalid_input')
        with open(path, 'rb') as source:
            data = source.read(MAX_JSON_BYTES + 1)
    except (OSError, ValueError) as error:  # ValueError for a NUL in the path
        if isinstance(error, ImpulseDiagnosticsError):
            raise
        raise ImpulseDiagnosticsError(f"input: cannot be read, {getattr(error, 'strerror', None) or 'invalid path'}",
                                      'invalid_input') from None
    return parse_json(data)


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<28} {values['description']}" for name, values in PRESETS.items())])


def _or_none(value, form, unit):
    return 'not available' if value is None else f'{value:{form}} {unit}'


def _report_text(report):
    direct, noise, decay = report['direct'], report['noise'], report['decay']
    balance, inputs = report['clarity'], report['inputs']
    title = f" ({report['preset']})" if report['preset'] else ''
    fits = ', '.join(f"{name} {_or_none(decay[key], '.3f', 's')}"
                     for name, key in (('EDT', 'edt_s'), ('T20', 't20_s'), ('T30', 't30_s')))
    source = f" from {decay['rt60_source']}, {decay['room_class']}, r squared {decay['r_squared']:.3f}" \
        if decay['rt60_source'] else ''
    lines = [f"Impulse response{title}: {report['status']}",
             f"  Source        {report['source']}, {inputs['sample_count']} samples at {inputs['sample_rate_hz']} Hz",
             f"  Direct sound  {direct['peak_dbfs']:.1f} dBFS at {direct['arrival_ms']:.2f} ms, {direct['polarity']}, "
             f"crest factor {direct['crest_factor_db']:.1f} dB",
             f"  Noise         {noise['noise_floor_dbfs']:.1f} dBFS ({noise['source']}), SNR {noise['snr_db']:.1f} dB, "
             f"direct sound {noise['direct_to_noise_db']:.1f} dB",
             f"  RT60          {_or_none(decay['rt60_s'], '.3f', 's')}{source}",
             f'  Fits          {fits}',
             f"  Clarity       C50 {balance['c50_db']:.1f} dB, C80 {balance['c80_db']:.1f} dB, "
             f"D50 {balance['d50_percent']:.1f} %",
             f"  Levels        sweep {inputs['sweep_level_dbfs']:g} dBFS, identify {inputs['identify_level_dbfs']:g} "
             f"dBFS, limiter {inputs['limiter_ceiling_dbfs']:g} dBFS, play cap {inputs['play_cap_minutes']:g} min"]
    if report['reflections']:
        lines.append('Reflections:')
        lines += [f"  {item['delay_ms']:6.2f} ms {item['rel_db']:6.1f} dB  path +{item['delta_m']:.2f} m "
                  f"({item['delta_ft']:.2f} ft)  first null {item['f_null_hz']:.0f} Hz  spacing "
                  f"{item['f_comb_hz']:.0f} Hz" + (f"  {item['surface']}" if item['surface'] else '')
                  for item in report['reflections']]
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    if report['recommendations']:
        lines += ['Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    lines += [f"  - EQ: {cut['gain_db']:g} dB at {cut['freq_hz']:g} Hz, Q {cut['q']:g}: {cut['reason']}"
              for cut in report['recommended_eq_cuts']]
    return '\n'.join([*lines, 'Assumptions:', *(f'  - {text}' for text in report['assumptions']),
                      report['safety_note']])


def _emit(text, stream=None):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    stream = stream or sys.stdout
    if stream is None:                              # as with a closed stdout
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


def _complain(message):
    if sys.stderr is not None:
        _emit('error: ' + ' '.join(message.split()), sys.stderr)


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


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.impulse_diagnostics', allow_abbrev=False,
        description='Judge the impulse response of a room: decay, clarity, reflections, polarity, noise and levels. '
                    'Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments. With --all it is that of the '
               'worst preset.')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    action.add_argument('--all', action='store_true', help='judge all presets')
    action.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    action.add_argument('--input', metavar='JSON_PATH',
                        help='a JSON object with samples and sample_rate_hz, or with rt60_s and the other values of a '
                             'synthetic response')
    parser.add_argument('--json', action='store_true', help='print JSON, also for invalid values')
    return parser


def _dumps(value):
    return json.dumps(value, indent=2, allow_nan=False)


def main(argv=None):
    """Judge an impulse response and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        _emit(_dumps(list_presets()) if options.json else _presets_text())
        return 0
    try:
        if options.all:
            reports = [audit_impulse(name).to_dict() for name in PRESETS]
        elif options.input is not None:
            reports = [audit_impulse(**load_json(options.input)).to_dict()]
        else:
            reports = [audit_impulse(options.preset).to_dict()]
    except ImpulseDiagnosticsError as error:
        if options.json:
            _emit(_dumps({'schema_version': SCHEMA_VERSION, 'ok': False, 'error': error_payload(error)}))
        else:
            _complain(error.message)
        return 2
    ok = all(report['ok'] for report in reports)
    if not options.json:
        _emit('\n\n'.join(map(_report_text, reports)))
    elif options.all:
        _emit(_dumps({'schema_version': SCHEMA_VERSION, 'ok': ok, 'reports': reports}))
    else:
        _emit(_dumps(reports[0]))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
