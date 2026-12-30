"""Cut-only FIR filters for CamillaDSP, and the pre-ringing, latency and safety of any FIR kernel (stdlib only).

``analyze_fir_taps(taps, sample_rate_hz, **context)`` judges a kernel and returns a frozen ``FIRAnalysis``.
``check_design(preset, **values)`` designs a windowed-sinc kernel and judges it, also an unsafe one, and returns a
``FIRDesign``. ``design_safe_fir`` does the same but raises ``FIRSafetyError`` instead of returning an unsafe one.
``build_camilladsp_config`` and ``emit_camilladsp_yaml`` turn a kernel that did not fail into a CamillaDSP 4.1
configuration, and ``verify_camilladsp_config`` hands that to ``dsp_linter``. The parts are also there on their own:
``fft``, ``ifft``, ``rfft``, ``bessel_i0``, ``window_values``, ``minimum_phase_taps``, ``magnitude_db``,
``convolution_cost`` and ``list_presets``.

Every invalid value raises ``FIRFilterEngineError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Level. The spectrum is sampled from 0 Hz to half the sample rate with a zero-padded FFT, and the highest points are then
refined between its bins with the exact transform, so a peak between two bins is not missed. More than 0.001 dB fails.

Time, with h the kernel and p the index of its highest absolute value:

* group_delay_ms = p / fs, pre_ringing_energy_ratio = sum(h[n]^2, n < p) / sum(h[n]^2).
* pre_ringing_duration_ms goes from the first sample before p that is at most 60 dB below h[p] up to p.
* A minimum-phase low-pass also has energy before p: its causal rise, which cannot be shorter for that magnitude. This
  is no pre-ringing, so it is reported but does not warn. A kernel counts as minimum phase if its energy arrives on
  average as early as that of the minimum-phase kernel with the same magnitude, within 1 sample and 10 %.

Minimum phase: the logarithm of the magnitude is transformed to the real cepstrum, its negative times are folded onto
the positive ones, and the exponential of the result is the spectrum of the new kernel.

Protection. A tweeter needs a high-pass at 800 Hz or above, and the kernel itself has to fall below 800 Hz: a stated
corner alone proves nothing. A ported box needs a subsonic high-pass at max(18 Hz, 0.7 * tuning) or above; it is stated
here, and the emitted configuration contains it as a Butterworth filter.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
from __future__ import annotations

import argparse
import cmath
import contextlib
import copy
import dataclasses
import functools
import json
import math
import os
import stat
import sys
from typing import Optional

from . import dsp_linter

SCHEMA_VERSION = 1
KIND = 'fir_filter'

SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000)
FILTER_TYPES = ('lowpass', 'highpass', 'bandpass', 'cut_only_shelf')
SHELF_TYPES = ('low', 'high')
WINDOWS = ('hann', 'hamming', 'blackman', 'kaiser')
PHASES = ('linear', 'minimum')
ROLES = ('full_range', 'tweeter', 'midrange', 'woofer', 'subwoofer')
ENCLOSURES = ('sealed', 'ported')
SEVERITIES = ('PASS', 'WARN', 'FAIL')

# The smallest and the largest value of each number, both allowed, and the unit. A gain above 0 dB and a high-pass that
# is too low are inside the limits on purpose: they are judged, and fail.
LIMITS = {
    'cutoff_hz': (5.0, 47000.0, 'Hz'), 'high_cutoff_hz': (5.0, 47000.0, 'Hz'), 'target_cutoff_hz': (5.0, 47000.0, 'Hz'),
    'gain_db': (-60.0, 24.0, 'dB'), 'kaiser_beta': (0.0, 30.0, ''), 'port_tuning_hz': (5.0, 200.0, 'Hz'),
    'subsonic_hpf_hz': (5.0, 500.0, 'Hz'), 'latency_budget_ms': (0.0, 1000.0, 'ms'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'delay_ms': (0.0, 20.0, 'ms'), 'play_cap_minutes': (1.0, 240.0, 'min')}
MAX_TAPS, MIN_DESIGN_TAPS = 65536, 3
MAX_TAP, MIN_PEAK_TAP = 1000.0, 1e-9
MAX_CHANNELS = 32
MAX_INPUT_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 32
LINTER_MAX_TAPS = dsp_linter.MAX_TAPS

# Transform sizes. Below 8 times the number of taps the peaks between the bins get harder to rank.
MIN_FFT, MAX_FFT = 2048, 262144
PEAK_CANDIDATES = 12
CEPSTRUM_FLOOR = 1e-5                       # -100 dB: a zero of the spectrum has no logarithm

# Judgements.
GAIN_EPSILON_DB = 0.001
HEADROOM = 1e-6                             # below 0 dB: of many equal ripples, one that was not refined can be higher
WARN_PRERINGING_RATIO, WARN_PRERINGING_MS = 0.05, 5.0
PRERINGING_FLOOR = 10 ** (-60 / 20)
TWEETER_FLOOR_HZ = 800.0
TWEETER_TOLERANCE_DB, TWEETER_MAX_FALL_DB = 4.0, 30.0
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE, SUBSONIC_ORDER = 18.0, 0.7, 4
MINIMUM_PHASE_SAMPLES, MINIMUM_PHASE_SHARE = 1.0, 0.1   # how much later than the earliest its energy may arrive
AUDIO_BAND_HZ = (20.0, 20000.0)
FLOOR_DB = -300.0
RPI4_CORE_MFLOPS = 1500.0                   # what one core sustains, rounded down
TOLERANCE = 1e-9

PRESETS = {
    'linear_phase_2k_tweeter_hpf_safe': {
        'description': 'linear-phase high-pass at 2 kHz for an active tweeter, short enough for the linter',
        'filter_type': 'highpass', 'cutoff_hz': 2000.0, 'num_taps': 255, 'phase': 'linear', 'window': 'kaiser',
        'kaiser_beta': 5.0, 'role': 'tweeter'},
    'min_phase_80hz_sub_lpf_safe': {
        'description': 'minimum-phase low-pass at 80 Hz for a sealed subwoofer',
        'filter_type': 'lowpass', 'cutoff_hz': 80.0, 'num_taps': 2047, 'phase': 'minimum', 'window': 'kaiser',
        'kaiser_beta': 5.0, 'role': 'subwoofer', 'enclosure_type': 'sealed'},
    'low_latency_tv_fir_safe': {
        'description': 'minimum-phase high-pass at 100 Hz for TV speakers, inside a budget of 10 ms',
        'filter_type': 'highpass', 'cutoff_hz': 100.0, 'num_taps': 1023, 'phase': 'minimum', 'window': 'hann',
        'latency_budget_ms': 10.0},
    'high_taps_preringing_warn': {
        'description': 'steep linear-phase low-pass at 80 Hz, which rings before every kick',
        'filter_type': 'lowpass', 'cutoff_hz': 80.0, 'num_taps': 4095, 'phase': 'linear', 'window': 'blackman',
        'role': 'subwoofer', 'enclosure_type': 'sealed'},
    'lip_sync_latency_exceeded_warn': {
        'description': 'long linear-phase high-pass at 96 kHz behind a TV, over a budget of 15 ms',
        'filter_type': 'highpass', 'cutoff_hz': 2000.0, 'num_taps': 4095, 'sample_rate_hz': 96000, 'phase': 'linear',
        'window': 'kaiser', 'kaiser_beta': 8.0, 'latency_budget_ms': 15.0},
    'too_few_taps_40hz_warn': {
        'description': '255 taps for a low-pass at 40 Hz, far too few to resolve it',
        'filter_type': 'lowpass', 'cutoff_hz': 40.0, 'num_taps': 255, 'phase': 'minimum', 'window': 'hamming',
        'role': 'subwoofer', 'enclosure_type': 'sealed'},
    'positive_passband_boost_fail': {
        'description': 'high-pass at 100 Hz with 3 dB of make-up gain, which clips',
        'filter_type': 'highpass', 'cutoff_hz': 100.0, 'num_taps': 1023, 'phase': 'minimum', 'window': 'hann',
        'gain_db': 3.0},
    'unsafe_tweeter_hpf_fail': {
        'description': 'tweeter with a high-pass at only 500 Hz',
        'filter_type': 'highpass', 'cutoff_hz': 500.0, 'num_taps': 255, 'phase': 'linear', 'window': 'hann',
        'role': 'tweeter'},
    'unsafe_ported_subsonic_fail': {
        'description': 'subwoofer in a box tuned to 32 Hz with a subsonic high-pass at only 15 Hz',
        'filter_type': 'lowpass', 'cutoff_hz': 80.0, 'num_taps': 2047, 'phase': 'minimum', 'window': 'kaiser',
        'kaiser_beta': 5.0, 'role': 'subwoofer', 'enclosure_type': 'ported', 'port_tuning_hz': 32.0,
        'subsonic_hpf_hz': 15.0},
}

ASSUMPTIONS = (
    'The latency is that of the kernel and the Delay filter. CamillaDSP adds at least one chunk of buffer, and the DAC '
    'and a TV add their own.',
    'The load is an estimate for one channel: partitioned convolution in double precision on one core of a Raspberry '
    f'Pi 4 that sustains {RPI4_CORE_MFLOPS:g} MFLOPS.',
    'Audible pre-ringing depends on the music and the room. The limits here are cautious.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is a calculation and not a measurement. '
               'Check any configuration before you load it, and start with the amplifiers turned down.')


class FIRFilterEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class FIRSafetyError(FIRFilterEngineError):
    """A kernel that failed a safety check. ``code`` is that of the first failure; ``findings`` has all of them."""

    def __init__(self, findings):
        self.findings = tuple(item for item in findings if item.severity == 'FAIL')
        super().__init__(' '.join(f'{item.code}: {item.message}' for item in self.findings), self.findings[0].code)


def error_payload(error):
    """{'code', 'message'} of a FIRFilterEngineError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _within(value, name, low, high, unit=''):
    if not _is_finite(value) or not low <= value <= high:
        raise FIRFilterEngineError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _number(value, name):
    """A finite float inside its limits; a bool, NaN, an infinity or anything that is not a number is refused."""
    return _within(value, name, *LIMITS[name])


def _whole(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise FIRFilterEngineError(f'{name}: must be a whole number from {low} to {high}')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise FIRFilterEngineError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _sample_rate(value):
    if not _is_finite(value) or value not in SAMPLE_RATES_HZ:
        raise FIRFilterEngineError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
    return int(value)


def _taps(values):
    """The kernel as a tuple of floats."""
    if type(values) not in (list, tuple) or not 1 <= len(values) <= MAX_TAPS:
        raise FIRFilterEngineError(f'taps: must be a list of 1 to {MAX_TAPS} numbers')
    taps = tuple(_within(value, f'taps[{index}]', -MAX_TAP, MAX_TAP) for index, value in enumerate(values))
    if max(map(abs, taps)) < MIN_PEAK_TAP:
        raise FIRFilterEngineError('taps: the kernel is silent')
    return taps


# ---- numbers -------------------------------------------------------------------------------------
def _plain(value):
    """A value as JSON types, with floats of 10 significant digits."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return float(f'{value:.10g}') + 0.0 if type(value) is float else value


def _db(magnitude):
    return max(20 * math.log10(magnitude), FLOOR_DB) if magnitude > 0 else FLOOR_DB


def _power_db(ratio):
    return max(10 * math.log10(ratio), FLOOR_DB) if ratio > 0 else FLOOR_DB


def _shown(gain):
    return f'{round(gain, 3) + 0.0:.3f}'     # no -0.000


def _next_power(count):
    return 1 << max(count - 1, 0).bit_length()


# ---- transforms ----------------------------------------------------------------------------------
@functools.lru_cache(maxsize=24)
def _twiddles(size):
    return tuple(cmath.exp(-2j * math.pi * index / size) for index in range(size // 2))


def _transform(values):
    """Radix-2 Cooley-Tukey, decimation in time. The length is a power of two."""
    size = len(values)
    if size == 1:
        return list(values)
    if size == 2:
        return [values[0] + values[1], values[0] - values[1]]
    even = _transform(values[::2])
    odd = [turn * value for turn, value in zip(_twiddles(size), _transform(values[1::2]))]
    return [a + b for a, b in zip(even, odd)] + [a - b for a, b in zip(even, odd)]


def _signal(values, size):
    """The values as complex numbers with zeros up to ``size``, or up to the next power of two."""
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_FFT:
        raise FIRFilterEngineError(f'values: must be a list of 1 to {MAX_FFT} numbers')
    found = []
    for index, value in enumerate(values):
        if not (cmath.isfinite(value) if type(value) is complex else _is_finite(value)):
            raise FIRFilterEngineError(f'values[{index}]: must be a finite number')
        found.append(complex(value))
    if size is None:
        size = _next_power(len(found))
    elif type(size) is not int or not len(found) <= size <= MAX_FFT or size & (size - 1):
        raise FIRFilterEngineError(f'size: must be a power of two from the number of values to {MAX_FFT}')
    return found + [0j] * (size - len(found))


def fft(values, size=None):
    """The discrete Fourier transform, after zero-padding to ``size`` or to the next power of two."""
    return _transform(_signal(values, size))


def ifft(values):
    """The inverse of ``fft``, with the factor 1 / N. The number of values has to be a power of two."""
    return _inverse(_signal(values, len(values) if isinstance(values, (list, tuple)) else None))


def _inverse(values):
    size = len(values)
    return [value.conjugate() / size for value in _transform([value.conjugate() for value in values])]


def _real_transform(values, size):
    """Bins 0 to size / 2 of real values, from one complex transform of half the length."""
    padded = [*values, *([0.0] * (size - len(values)))]
    if size < 4:
        return _transform(padded)[:size // 2 + 1]
    half = _transform(list(map(complex, padded[::2], padded[1::2])))
    mirror = [half[0], *reversed(half)]     # half[-k]
    found = []
    for value, other, turn in zip(half, mirror, _twiddles(size)):
        other = other.conjugate()
        found.append((value + other) / 2 - 0.5j * turn * (value - other))
    found.append(complex(half[0].real - half[0].imag))
    return found


def rfft(values, size=None):
    """Bins 0 to N / 2 of the transform of real values."""
    padded = _signal(values, size)
    if any(value.imag for value in padded):
        raise FIRFilterEngineError('values: must be real')
    return _real_transform([value.real for value in padded], len(padded))


def _at(taps, turns):
    """H at a frequency in cycles per sample, exactly."""
    step, total = cmath.exp(-2j * math.pi * turns), 0j
    for tap in reversed(taps):
        total = total * step + tap
    return total


def magnitude_db(taps, freqs_hz, sample_rate_hz=48000):
    """|H(f)| in dB at the given frequencies, calculated exactly and not from FFT bins."""
    taps, rate = _taps(taps), _sample_rate(sample_rate_hz)
    if type(freqs_hz) not in (list, tuple):
        raise FIRFilterEngineError('freqs_hz: must be a list of frequencies')
    return tuple(_db(abs(_at(taps, _within(freq, f'freqs_hz[{index}]', 0.0, rate / 2, 'Hz') / rate)))
                 for index, freq in enumerate(freqs_hz))


def _fft_size(count):
    return min(max(_next_power(count * 8), MIN_FFT), MAX_FFT)


def _spectrum(taps):
    """(magnitudes from 0 Hz to half the sample rate, the size of the transform)."""
    size = _fft_size(len(taps))
    return [abs(value) for value in _real_transform(taps, size)], size


def _peak(taps, levels, size):
    """(highest magnitude, its frequency in cycles per sample), also between the bins."""
    index = max(range(len(levels)), key=levels.__getitem__)
    best, ranked = (levels[index], index / size), []
    for index in range(1, len(levels) - 1):
        middle = levels[index]
        if middle >= levels[index - 1] and middle >= levels[index + 1]:
            low, middle, high = levels[index - 1] ** 2, middle ** 2, levels[index + 1] ** 2
            curve = low - 2 * middle + high
            ranked.append((middle - (low - high) ** 2 / (8 * curve) if curve < 0 else middle, index))
    for _, index in sorted(ranked, reverse=True)[:PEAK_CANDIDATES]:
        centre, step = index / size, 1 / size
        values = [levels[index + offset] ** 2 for offset in (-1, 0, 1)]
        for _ in range(4):                  # parabolas through three points that move closer to the peak
            curve = values[0] - 2 * values[1] + values[2]
            if curve >= 0:
                break
            centre += step * min(max((values[0] - values[2]) / (2 * curve), -1.0), 1.0)
            step /= 8
            values = [abs(_at(taps, centre + offset * step)) ** 2 for offset in (-1, 0, 1)]
            best = max(best, *((math.sqrt(value), centre + offset * step)
                               for offset, value in zip((-1, 0, 1), values)))
    return best[0], min(max(best[1], 0.0), 0.5)


def peak_gain(taps, sample_rate_hz=48000):
    """(highest gain in dB, its frequency in Hz) from 0 Hz to half the sample rate."""
    taps, rate = _taps(taps), _sample_rate(sample_rate_hz)
    level, turns = _peak(taps, *_spectrum(taps))
    return _db(level), turns * rate


# ---- windows -------------------------------------------------------------------------------------
def bessel_i0(x):
    """The modified Bessel function of the first kind and order 0, from its power series."""
    square = _within(x, 'x', -700.0, 700.0) ** 2 / 4
    total = term = 1.0
    index = 0
    while term > total * 1e-17:
        index += 1
        term *= square / (index * index)
        total += term
    return total


def window_values(window, count, kaiser_beta=5.0):
    """A symmetric window of ``count`` values. ``kaiser_beta`` is only for the Kaiser window."""
    _choice(window, 'window', WINDOWS)
    last, beta = _whole(count, 'num_taps', 1, MAX_TAPS) - 1, _number(kaiser_beta, 'kaiser_beta')
    if last == 0:
        return (1.0,)
    if window == 'kaiser':
        scale = bessel_i0(beta)
        half = [bessel_i0(beta * math.sqrt(max(0.0, 1 - (2 * index / last - 1) ** 2))) / scale
                for index in range(last // 2 + 1)]
    else:
        parts = {'hann': (0.5, 0.5, 0.0), 'hamming': (0.54, 0.46, 0.0), 'blackman': (0.42, 0.5, 0.08)}[window]
        half = [max(0.0, parts[0] - parts[1] * math.cos(2 * math.pi * index / last)
                    + parts[2] * math.cos(4 * math.pi * index / last)) for index in range(last // 2 + 1)]
    return (*half, *reversed(half[:count - len(half)]))


# ---- phase ---------------------------------------------------------------------------------------
def _minimum_phase(taps):
    if len(taps) == 1:
        return (abs(taps[0]),)
    # Zeros on the unit circle make a long cepstrum, so this takes a longer transform than the level.
    size = min(max(_next_power(len(taps) * 32), MIN_FFT * 8), MAX_FFT)
    levels = [abs(value) for value in _real_transform(taps, size)]
    floor = max(levels) * CEPSTRUM_FLOOR
    logs = [math.log(max(level, floor)) for level in levels]
    # The logarithm is real and even, so its transform is real and even too, and that is the inverse but for 1 / size.
    cepstrum = [value.real / size for value in _real_transform([*logs, *logs[-2:0:-1]], size)]
    folded = [cepstrum[0], *(2 * value for value in cepstrum[1:-1]), cepstrum[-1]]
    half = [cmath.exp(value) for value in _real_transform(folded, size)]
    full = [*half, *(value.conjugate() for value in half[-2:0:-1])]
    return tuple(value.real for value in _inverse(full)[:len(taps)])


def minimum_phase_taps(taps):
    """The minimum-phase kernel with the same magnitude and as many taps, by the real cepstrum."""
    return _minimum_phase(_taps(taps))


def _arrival(taps):
    """The sample at which the energy arrives on average."""
    return math.fsum(index * tap * tap for index, tap in enumerate(taps)) / math.fsum(tap * tap for tap in taps)


def _phase_type(taps):
    """linear_phase, minimum_phase or mixed_phase."""
    used = [index for index, tap in enumerate(taps) if tap]
    core = taps[used[0]:used[-1] + 1]       # zeros around the kernel only delay it
    limit = 1e-9 * max(map(abs, core))
    pairs = tuple(zip(core, reversed(core)))
    if all(abs(a - b) <= limit for a, b in pairs) or all(abs(a + b) <= limit for a, b in pairs):
        return 'linear_phase'
    arrival, earliest = _arrival(core), _arrival(_minimum_phase(core))
    late = arrival > earliest * (1 + MINIMUM_PHASE_SHARE) + MINIMUM_PHASE_SAMPLES
    return 'mixed_phase' if late else 'minimum_phase'


# ---- load ----------------------------------------------------------------------------------------
def convolution_cost(num_taps, sample_rate_hz=48000, partition_size=None):
    """The estimated load of one channel of partitioned FFT convolution, as in CamillaDSP, as a dict.

    ``partition_size`` is the chunksize, by default 1024 up to 48 kHz and 2048 above. Each chunk takes one real
    transform forth and one back, of twice its length, and a complex multiply-add per bin and partition.
    """
    count, rate = _whole(num_taps, 'num_taps', 1, MAX_TAPS), _sample_rate(sample_rate_hz)
    if partition_size is None:
        partition_size = 1024 if rate <= 48000 else 2048
    elif type(partition_size) is not int or not 64 <= partition_size <= 65536 or partition_size & (partition_size - 1):
        raise FIRFilterEngineError('partition_size: must be a power of two from 64 to 65536')
    partitions = -(-count // partition_size)
    size, bins = 2 * partition_size, partition_size + 1
    operations = 2 * 2.5 * size * math.log2(size) + 8 * bins * partitions
    mflops = operations * rate / partition_size / 1e6
    # Complex doubles: the spectra of the kernel and of the last chunks, and two work buffers of doubles.
    memory = 2 * partitions * bins * 16 + 2 * size * 8
    return {'partition_size': partition_size, 'num_partitions': partitions, 'est_mflops': mflops,
            'est_cpu_pct_rpi4': mflops / RPI4_CORE_MFLOPS * 100, 'est_memory_kb': memory / 1024}


# ---- data ----------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement. ``detail`` has the numbers behind it."""

    code: str
    severity: str
    message: str
    detail: dict

    def to_dict(self):
        """The finding as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class FIRContext:
    """Where a kernel is used, checked. ``target_cutoff_hz`` is ``cutoff_hz`` if it is not given."""

    sample_rate_hz: int = 48000
    cutoff_hz: Optional[float] = None
    target_cutoff_hz: Optional[float] = None
    role: str = 'full_range'
    enclosure_type: Optional[str] = None
    port_tuning_hz: Optional[float] = None
    subsonic_hpf_hz: Optional[float] = None
    latency_budget_ms: Optional[float] = None
    latency_severity: str = 'WARN'
    delay_ms: float = 0.0
    limiter_dbfs: float = -1.0
    play_cap_minutes: float = 120.0

    def __post_init__(self):
        object.__setattr__(self, 'sample_rate_hz', _sample_rate(self.sample_rate_hz))
        for field in dataclasses.fields(self):
            value = getattr(self, field.name)
            if field.name in LIMITS and (value is not None or field.default is not None):
                object.__setattr__(self, field.name, _number(value, field.name))
        _choice(self.role, 'role', ROLES)
        _choice(self.latency_severity, 'latency_severity', SEVERITIES[1:])
        if self.enclosure_type is not None:
            _choice(self.enclosure_type, 'enclosure_type', ENCLOSURES)
        if self.enclosure_type == 'sealed' and self.port_tuning_hz is not None:
            raise FIRFilterEngineError('port_tuning_hz: a sealed box has no port')
        for name in ('cutoff_hz', 'target_cutoff_hz', 'high_cutoff_hz'):
            if (getattr(self, name, None) or 0.0) >= self.sample_rate_hz / 2:
                raise FIRFilterEngineError(f'{name}: must be below half the sample rate')

    @property
    def ported(self):
        """Whether the box has a port: it is said to have one, or its tuning is given."""
        return self.enclosure_type == 'ported' or self.port_tuning_hz is not None

    @property
    def subsonic_floor_hz(self):
        """The lowest subsonic high-pass for a ported box, or None."""
        return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * (self.port_tuning_hz or 0.0)) if self.ported else None

    def to_dict(self):
        """The values as plain JSON, not rounded."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class FIRSpec(FIRContext):
    """The checked wishes for a kernel. An even number of taps is lowered by one, for a symmetric type I kernel."""

    filter_type: str = 'lowpass'
    num_taps: int = 255
    high_cutoff_hz: Optional[float] = None
    shelf_type: str = 'low'
    gain_db: float = 0.0
    window: str = 'kaiser'
    kaiser_beta: float = 5.0
    phase: str = 'linear'

    def __post_init__(self):
        super().__post_init__()
        for name, allowed in (('filter_type', FILTER_TYPES), ('shelf_type', SHELF_TYPES), ('window', WINDOWS),
                              ('phase', PHASES)):
            _choice(getattr(self, name), name, allowed)
        count = _whole(self.num_taps, 'num_taps', MIN_DESIGN_TAPS, MAX_TAPS)
        object.__setattr__(self, 'num_taps', count - 1 + count % 2)
        if self.cutoff_hz is None:
            raise FIRFilterEngineError('cutoff_hz: is required', 'missing_field')
        if self.filter_type == 'bandpass':
            if self.high_cutoff_hz is None:
                raise FIRFilterEngineError('high_cutoff_hz: is required for a bandpass', 'missing_field')
            if self.high_cutoff_hz <= self.cutoff_hz:
                raise FIRFilterEngineError('high_cutoff_hz: must be above cutoff_hz')
        elif self.high_cutoff_hz is not None:
            raise FIRFilterEngineError('high_cutoff_hz: is only for a bandpass')


def _verdict(findings):
    return max((item.severity for item in findings), key=SEVERITIES.index)


@dataclasses.dataclass(frozen=True)
class FIRAnalysis:
    """The measured and judged kernel."""

    context: FIRContext
    num_taps: int
    fft_size: int
    max_gain_db: float
    max_gain_hz: float
    audio_band_max_db: float
    audio_band_min_db: float
    main_peak_index: int
    group_delay_ms: float
    total_latency_ms: float
    pre_ringing_energy_ratio: float
    pre_ringing_energy_db: float
    pre_ringing_duration_ms: float
    freq_resolution_hz: float
    phase_type: str
    partition_size: int
    num_partitions: int
    est_mflops: float
    est_cpu_pct_rpi4: float
    est_memory_kb: float
    findings: tuple

    @property
    def verdict(self):
        """The worst severity of all findings."""
        return _verdict(self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.verdict != 'FAIL'

    @property
    def codes(self):
        """The codes of what did not pass."""
        return tuple(item.code for item in self.findings if item.severity != 'PASS')

    def metrics(self):
        """The measured numbers as plain JSON."""
        return _plain({field.name: getattr(self, field.name) for field in dataclasses.fields(self)
                       if field.name not in ('context', 'findings')})

    def to_dict(self):
        """The analysis as plain JSON."""
        return {**_header(KIND + '_analysis', self.verdict), 'inputs': self.context.to_dict(),
                'metrics': self.metrics(), 'findings': [item.to_dict() for item in self.findings],
                'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}


@dataclasses.dataclass(frozen=True)
class FIRDesign:
    """A designed kernel and its analysis. ``preset`` is the name of the preset it started from, or None."""

    preset: Optional[str]
    spec: FIRSpec
    taps: tuple
    analysis: FIRAnalysis

    verdict = property(lambda self: self.analysis.verdict, doc='The worst severity of all findings.')
    ok = property(lambda self: self.analysis.ok, doc='Whether nothing failed.')
    findings = property(lambda self: self.analysis.findings, doc='All judgements.')
    codes = property(lambda self: self.analysis.codes, doc='The codes of what did not pass.')

    def to_dict(self, with_taps=True):
        """The design as plain JSON. The taps are not rounded, and None if the design failed: nobody should load it."""
        found = {**self.analysis.to_dict(), 'kind': KIND + '_design', 'preset': self.preset,
                 'inputs': self.spec.to_dict()}
        if with_taps:
            found['taps'] = list(self.taps) if self.ok else None
        return found


def _header(kind, verdict):
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': verdict != 'FAIL', 'verdict': verdict}


# ---- judgements ----------------------------------------------------------------------------------
def _judge_gain(gain, freq):
    detail = {'max_gain_db': gain, 'freq_hz': freq, 'limit_db': GAIN_EPSILON_DB}
    if gain > GAIN_EPSILON_DB:
        return Finding('FIR_POSITIVE_GAIN_FORBIDDEN', 'FAIL', f'The kernel boosts by {gain:.3f} dB at {freq:.4g} Hz, '
                       'so a loud signal clips. Scale the taps down or remove the boost.', detail)
    return Finding('CUT_ONLY_OK', 'PASS', f'The highest gain is {_shown(gain)} dB, at {freq:.4g} Hz.', detail)


def _judge_preringing(phase, ratio, duration):
    detail = {'pre_ringing_energy_ratio': ratio, 'pre_ringing_duration_ms': duration, 'phase_type': phase,
              'limit_ratio': WARN_PRERINGING_RATIO, 'limit_ms': WARN_PRERINGING_MS}
    text = f'{ratio * 100:.2f} % of the energy and {duration:.2f} ms above -60 dB come before the main peak'
    if phase == 'minimum_phase':
        return Finding('PRERINGING_OK', 'PASS', f'The kernel is minimum phase and does not pre-ring. {text}: this is '
                       'its causal rise.', detail)
    if ratio >= WARN_PRERINGING_RATIO or duration >= WARN_PRERINGING_MS:
        return Finding('FIR_PRERINGING_AUDIBLE_WARN', 'WARN', f'{text}, which can be heard as a swell before a kick or '
                       'a snare. Use the minimum phase, fewer taps or a softer slope.', detail)
    return Finding('PRERINGING_OK', 'PASS', text + '.', detail)


def _judge_latency(context, group, total):
    budget = context.latency_budget_ms
    if budget is None:
        return None
    detail = {'group_delay_ms': group, 'delay_ms': context.delay_ms, 'total_latency_ms': total,
              'latency_budget_ms': budget}
    text = f'The kernel and the Delay filter take {total:.2f} ms of a budget of {budget:g} ms'
    if total > budget + TOLERANCE:
        return Finding('FIR_LATENCY_BUDGET_EXCEEDED', context.latency_severity, f'{text}, so picture and sound drift '
                       'apart. Use the minimum phase or fewer taps, or delay the picture.', detail)
    return Finding('LATENCY_OK', 'PASS', text + '.', detail)


def _judge_resolution(context, count, resolution):
    target = context.target_cutoff_hz or context.cutoff_hz
    if target is None:
        return None
    needed = math.ceil(2 * context.sample_rate_hz / target)
    detail = {'num_taps': count, 'freq_resolution_hz': resolution, 'target_cutoff_hz': target, 'needed_taps': needed}
    text = f'{count} taps resolve {resolution:.4g} Hz, for a corner at {target:g} Hz'
    if resolution > target / 2:
        return Finding('FIR_TAPS_INSUFFICIENT_LOW_FREQ', 'WARN', f'{text}. That is too coarse: at least {needed} taps '
                       'are needed, or a biquad, which costs far less down there.', detail)
    return Finding('TAPS_OK', 'PASS', text + '.', detail)


def _tweeter_leak(levels, size, rate):
    """(Hz, dB relative to the highest level above the floor, dB allowed) where too much is left below, or None.

    The rule is that of the linter: at least the fall of a first-order high-pass, with 4 dB of tolerance. Here 30 dB is
    always enough, because a window leaves a constant rest.
    """
    edge = TWEETER_FLOOR_HZ * size / rate
    top, worst = _db(max(levels[math.ceil(edge):])), None
    for index in range(math.ceil(edge)):
        fall = 10 * math.log10(1 + (edge / index) ** 2) if index else math.inf
        allowed, level = -min(fall - TWEETER_TOLERANCE_DB, TWEETER_MAX_FALL_DB), _db(levels[index]) - top
        if level > allowed and (worst is None or level - allowed > worst[1] - worst[2]):
            worst = index * rate / size, level, allowed
    return worst


def _judge_tweeter(context, levels, size):
    if context.role != 'tweeter':
        return None
    corner, leak = context.cutoff_hz, _tweeter_leak(levels, size, context.sample_rate_hz)
    detail = {'cutoff_hz': corner, 'floor_hz': TWEETER_FLOOR_HZ, 'worst_freq_hz': leak and leak[0],
              'worst_level_db': leak and leak[1], 'allowed_level_db': leak and leak[2]}
    problems = []
    if corner is not None and corner < TWEETER_FLOOR_HZ:
        problems.append(f'its corner is at {corner:g} Hz')
    if leak:
        problems.append(f'it leaves {leak[1]:.1f} dB at {leak[0]:.4g} Hz, where at most {leak[2]:.1f} dB are safe')
    if problems:
        return Finding('UNSAFE_TWEETER_HPF_FAIL', 'FAIL', 'The kernel does not protect a tweeter: '
                       f"{' and '.join(problems)}. Use a high-pass at {TWEETER_FLOOR_HZ:g} Hz or above with enough "
                       'taps.', detail)
    return Finding('TWEETER_HPF_OK', 'PASS', f'The kernel falls below {TWEETER_FLOOR_HZ:g} Hz as a tweeter needs.',
                   detail)


def _judge_subsonic(context):
    floor, corner = context.subsonic_floor_hz, context.subsonic_hpf_hz
    if floor is None:
        return None
    detail = {'subsonic_hpf_hz': corner, 'floor_hz': floor, 'port_tuning_hz': context.port_tuning_hz}
    if corner is None or corner < floor - TOLERANCE:
        state = 'no subsonic high-pass' if corner is None else f'a subsonic high-pass at only {corner:g} Hz'
        return Finding('UNSAFE_PORTED_SUBSONIC_FAIL', 'FAIL', f'The ported box has {state}. Set it to {floor:.4g} Hz '
                       'or above: below its tuning nothing holds the cone back.', detail)
    return Finding('PORTED_SUBSONIC_OK', 'PASS', f'The subsonic high-pass at {corner:g} Hz is at {floor:.4g} Hz or '
                   'above.', detail)


def _judge_limits(context):
    detail = {name: getattr(context, name) for name in ('limiter_dbfs', 'delay_ms', 'play_cap_minutes')}
    return Finding('LIMITS_OK', 'PASS', f'The limiter at {context.limiter_dbfs:g} dBFS, the delay of '
                   f'{context.delay_ms:g} ms and the play cap of {context.play_cap_minutes:g} min are within the safe '
                   'bounds.', detail)


def _analyze(taps, context):
    rate, count = context.sample_rate_hz, len(taps)
    levels, size = _spectrum(taps)
    peak, turns = _peak(taps, levels, size)
    gain, freq = _db(peak), turns * rate
    low, high = (freq_hz * size / rate for freq_hz in AUDIO_BAND_HZ)
    band = levels[math.ceil(low):math.floor(high) + 1]

    main = max(range(count), key=lambda index: abs(taps[index]))
    squares = [tap * tap for tap in taps]
    ratio = math.fsum(squares[:main]) / math.fsum(squares)
    floor = PRERINGING_FLOOR * abs(taps[main])
    first = next(index for index, tap in enumerate(taps) if abs(tap) >= floor)
    group, duration = main / rate * 1000, (main - first) / rate * 1000
    total, resolution, phase = group + context.delay_ms, rate / count, _phase_type(taps)
    findings = (_judge_gain(gain, freq), _judge_tweeter(context, levels, size), _judge_subsonic(context),
                _judge_preringing(phase, ratio, duration), _judge_latency(context, group, total),
                _judge_resolution(context, count, resolution), _judge_limits(context))
    return FIRAnalysis(
        context=context, num_taps=count, fft_size=size, max_gain_db=gain, max_gain_hz=freq,
        audio_band_max_db=_db(max(band)), audio_band_min_db=_db(min(band)), main_peak_index=main, group_delay_ms=group,
        total_latency_ms=total, pre_ringing_energy_ratio=ratio, pre_ringing_energy_db=_power_db(ratio),
        pre_ringing_duration_ms=duration, freq_resolution_hz=resolution, phase_type=phase,
        **convolution_cost(count, rate), findings=tuple(filter(None, findings)))


def _known(values, kind):
    """The stated values; None stands for one that is not given."""
    names = {field.name for field in dataclasses.fields(kind)}
    for name in values:
        if name not in names:
            shown = name if str(name).isidentifier() and name.isascii() else ascii(name)
            raise FIRFilterEngineError(f'{shown[:64]}: is not a known argument', 'unknown_field')
    return {name: value for name, value in values.items() if value is not None}


def analyze_fir_taps(taps, sample_rate_hz=48000, **context):
    """Measure and judge a kernel and return a FIRAnalysis. The other arguments are the fields of ``FIRContext``."""
    return _analyze(_taps(taps), FIRContext(sample_rate_hz=sample_rate_hz, **_known(context, FIRContext)))


# ---- design --------------------------------------------------------------------------------------
def _lowpass(cutoff, weights):
    """A windowed sinc with exactly 0 dB at 0 Hz; ``cutoff`` in cycles per sample."""
    middle = len(weights) // 2
    taps = [weight * (math.sin(2 * math.pi * cutoff * (index - middle)) / (math.pi * (index - middle))
                      if index != middle else 2 * cutoff) for index, weight in enumerate(weights)]
    total = math.fsum(taps)
    return [tap / total for tap in taps]


def _with_middle(taps, scale, extra):
    """scale * taps + extra * (a unit impulse in the middle)."""
    found = [scale * tap for tap in taps]
    found[len(found) // 2] += extra
    return found


def _normalize(taps, up):
    """Scale the highest gain to just below 0 dB. Without ``up``, a kernel that is below it stays as it is."""
    for _ in range(8):
        level = _peak(taps, *_spectrum(taps))[0]
        if level <= 1.0 and not up:
            break
        taps, up = tuple(tap / level * (1 - HEADROOM) for tap in taps), False
    return taps


def _synthesize(spec):
    """The taps. Everything up to 0 dB is cut-only; a gain above 0 dB is applied as stated, so that it is judged."""
    rate, weights = spec.sample_rate_hz, window_values(spec.window, spec.num_taps, spec.kaiser_beta)
    low, gain, shelf = _lowpass(spec.cutoff_hz / rate, weights), 10 ** (spec.gain_db / 20), False
    if spec.filter_type == 'lowpass':
        taps = low
    elif spec.filter_type == 'highpass':
        taps = _with_middle(low, -1.0, 1.0)
    elif spec.filter_type == 'bandpass':
        taps = [b - a for a, b in zip(low, _lowpass(spec.high_cutoff_hz / rate, weights))]
    else:
        shelf = True
        taps = (_with_middle(low, gain - 1, 1.0) if spec.shelf_type == 'low' else _with_middle(low, 1 - gain, gain))
    if max(map(abs, taps)) < MIN_PEAK_TAP:
        raise FIRFilterEngineError('window: leaves nothing of this kernel, use more taps')
    if spec.phase == 'minimum':
        taps = minimum_phase_taps(tuple(taps))
    if shelf:
        return tuple(taps) if spec.gain_db > 0 else _normalize(tuple(taps), False)
    taps = _normalize(tuple(taps), True)
    return tuple(tap * gain for tap in taps) if spec.gain_db else taps


def check_design(preset=None, **values):
    """Design a kernel, judge it and return a FIRDesign, also if it is unsafe: look at its ``verdict``.

    The arguments are the fields of ``FIRSpec``; they replace those of the ``preset``. ``gain_db`` is the gain of a
    shelf and otherwise a trim.
    """
    merged = _known(values, FIRSpec)
    if preset is not None:
        base = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
        del base['description']
        merged = {**base, **merged}
    spec = FIRSpec(**merged)
    taps = _synthesize(spec)
    return FIRDesign(preset, spec, taps, _analyze(taps, spec))


def design_safe_fir(preset=None, **values):
    """Like ``check_design``, but a design that fails raises FIRSafetyError, so what is returned can be used."""
    design = check_design(preset, **values)
    if not design.ok:
        raise FIRSafetyError(design.findings)
    return design


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _checked(kernel, context):
    """(taps, analysis) of a FIRDesign, or of taps in a context. A kernel that fails raises FIRSafetyError."""
    if isinstance(kernel, FIRDesign):
        if context:
            raise FIRFilterEngineError(f'{next(iter(context))}: is already part of the design')
        # Measured again: dataclasses.replace can put other taps next to an analysis that passed.
        taps = _taps(kernel.taps)
        analysis = _analyze(taps, kernel.spec)
    else:
        taps = _taps(kernel)
        analysis = analyze_fir_taps(taps, **context)
    if not analysis.ok:
        raise FIRSafetyError(analysis.findings)
    return taps, analysis


def _configuration(taps, analysis, channels):
    _whole(channels, 'channels', 1, MAX_CHANNELS)
    used, filters = analysis.context, {}
    if used.subsonic_hpf_hz is not None:
        filters['fir_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': used.subsonic_hpf_hz, 'order': SUBSONIC_ORDER}}
    filters['fir_kernel'] = {'type': 'Conv', 'parameters': {'type': 'Values', 'values': list(taps)}}
    if used.delay_ms:
        filters['fir_delay'] = {'type': 'Delay', 'parameters': {'delay': used.delay_ms, 'unit': 'ms'}}
    filters['fir_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': used.limiter_dbfs, 'soft_clip': False}}
    return {
        'devices': {
            'samplerate': used.sample_rate_hz, 'chunksize': analysis.partition_size,
            'capture': {'type': 'Alsa', 'channels': channels, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': channels, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(range(channels)), 'names': list(filters)}]}


def build_camilladsp_config(kernel, channels=1, **context):
    """The CamillaDSP 4.1 configuration of a kernel, as a dict that ``dsp_linter.lint_dsp_config`` can read.

    ``kernel`` is a FIRDesign, or taps with the fields of ``FIRContext``. Every channel gets the subsonic high-pass if
    one is stated, the kernel, the delay if there is one, and last the limiter. A kernel that fails raises
    FIRSafetyError.
    """
    return _configuration(*_checked(kernel, context), channels)


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:
        text = repr(value)                  # reads back as the same number
        mantissa, mark, exponent = text.partition('e')
        return f'{mantissa}.0e{exponent}' if mark and '.' not in mantissa else text     # 1e-05 is a text in YAML 1.1
    return f'"{value}"' if type(value) is str and ':' in value else str(value)


def _yaml_lines(value, indent=''):
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                yield f'{indent}{key}:'
                yield from _yaml_lines(item, indent + '  ')
            else:
                yield f'{indent}{key}: {_scalar(item)}'
    else:
        for item in value:
            if isinstance(item, dict):
                first, *rest = _yaml_lines(item, indent + '  ')
                yield f'{indent}- {first.strip()}'
                yield from rest
            else:
                yield f'{indent}- {_scalar(item)}'


def _yaml_text(config, analysis):
    lines = ['# FIR filter for CamillaDSP 4.1, cut-only and with a limiter. Not applied to anything.',
             '# Replace both devices, lint it again and start with the amplifiers turned down.',
             f'# {analysis.num_taps} taps, {analysis.phase_type}, {analysis.group_delay_ms:.2f} ms, highest gain '
             f'{_shown(analysis.max_gain_db)} dB. Play for at most {analysis.context.play_cap_minutes:g} min.']
    lines += [f'# {item.severity} {item.code}: {item.message}' for item in analysis.findings if item.severity != 'PASS']
    return '\n'.join([*lines, '---', *_yaml_lines(config)]) + '\n'


def emit_camilladsp_yaml(kernel, channels=1, **context):
    """``build_camilladsp_config`` as YAML text, with placeholders for the devices."""
    taps, analysis = _checked(kernel, context)
    return _yaml_text(_configuration(taps, analysis, channels), analysis)


def verify_camilladsp_config(config, **options):
    """What ``dsp_linter.lint_dsp_config`` says about a configuration of ``build_camilladsp_config``, as a dict.

    ``lintable`` is false and ``report`` None above 256 taps, which the linter does not take. The kernel was measured
    here all the same. ``options`` go to the linter. It knows a high-pass only as a biquad: ``tweeter_channels`` fails
    for a tweeter that only this kernel protects, although UNSAFE_TWEETER_HPF_FAIL was checked on the kernel itself.
    """
    try:
        count = len(config['filters']['fir_kernel']['parameters']['values'])
    except (KeyError, TypeError):
        raise FIRFilterEngineError('config: is not from build_camilladsp_config') from None
    if count > LINTER_MAX_TAPS:
        return {'lintable': False, 'safe': None, 'report': None,
                'reason': f'The linter takes at most {LINTER_MAX_TAPS} taps and this kernel has {count}. Its level was '
                          'measured by this module.'}
    try:
        report = dsp_linter.lint_dsp_config(config, **options)
    except dsp_linter.DspLinterError as error:
        raise FIRFilterEngineError(error.message) from None
    return {'lintable': True, 'safe': report['safe'], 'report': report, 'reason': None}


# ---- JSON input ----------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the parser, which is recursive, sees it."""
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
            if depth > MAX_JSON_DEPTH:
                raise FIRFilterEngineError(f'input: nested deeper than {MAX_JSON_DEPTH} levels', 'invalid_input')
        elif char in ']}':
            depth -= 1


def _no_constant(name):
    raise FIRFilterEngineError(f'input: {name} is not a finite number', 'invalid_input')


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise FIRFilterEngineError('input: a key is given twice', 'invalid_input')
    return found


def parse_json_input(data):
    """The value in JSON bytes or text. Size and depth are limited, and NaN and repeated keys are refused."""
    if type(data) is str:
        data = data.encode('utf-8', 'surrogatepass')
    if type(data) is not bytes:
        raise FIRFilterEngineError('input: must be JSON as bytes or text', 'invalid_input')
    if len(data) > MAX_INPUT_BYTES:
        raise FIRFilterEngineError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_input')
    try:
        text = data.decode('utf-8-sig')
        _check_depth(text)
        return json.loads(text, parse_constant=_no_constant, object_pairs_hook=_unique)
    except FIRFilterEngineError:
        raise
    except (ValueError, RecursionError):
        raise FIRFilterEngineError('input: not valid JSON', 'invalid_input') from None


def _read_input(path):
    try:
        if path == '-':
            if sys.stdin is None:
                raise FIRFilterEngineError('input: the standard input is closed', 'file_unreadable')
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise FIRFilterEngineError('input: not a regular file', 'file_unreadable')
                data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise FIRFilterEngineError(f"input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except FIRFilterEngineError:
        raise
    except ValueError:                      # a null byte in the path
        raise FIRFilterEngineError('input: not a usable path', 'file_unreadable') from None
    value = parse_json_input(data)
    if type(value) is list:
        return {'taps': value}
    if type(value) is not dict:
        raise FIRFilterEngineError('input: must be a list of taps or an object', 'invalid_input')
    # The short names of the options: fs, and taps for a number of them.
    aliases = {'fs': 'sample_rate_hz', **({'taps': 'num_taps'} if type(value.get('taps')) in (int, float) else {})}
    for short, name in aliases.items():
        if short in value:
            if name in value:
                raise FIRFilterEngineError(f'{short}: is the same as {name}, give only one')
            value[name] = value.pop(short)
    return value


# ---- command line --------------------------------------------------------------------------------
def _emit(text, name='stdout'):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts.

    A stdout that cannot be written for another reason, like a full disk, is an error: the output is not complete.
    """
    stream = getattr(sys, name)
    if stream is None:                      # closed by the caller
        return
    try:
        print(text, file=stream, flush=True)
    except OSError as error:
        with contextlib.suppress(OSError, ValueError):      # not a real file
            target = stream.fileno()
            sink = os.open(os.devnull, os.O_WRONLY)         # for the flush of the interpreter at its end
            os.dup2(sink, target)
            os.close(sink)
        if name == 'stdout' and not isinstance(error, BrokenPipeError):
            raise FIRFilterEngineError(f"output: {error.strerror or 'cannot be written'}", 'output_failed') from None


def _emit_json(value):
    _emit(json.dumps(value, indent=2, allow_nan=False))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", 'stderr')
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_HELP = {
    'sample_rate_hz': f"sample rate: {', '.join(map(str, SAMPLE_RATES_HZ))} (default 48000)",
    'num_taps': f'number of taps, {MIN_DESIGN_TAPS} to {MAX_TAPS}; an even one is lowered by one (default 255)',
    'filter_type': f"{', '.join(FILTER_TYPES)} (default lowpass)",
    'cutoff_hz': 'corner at -6 dB, the lower one of a bandpass', 'high_cutoff_hz': 'upper corner of a bandpass',
    'target_cutoff_hz': 'lowest corner the taps have to resolve (default: the cutoff)',
    'shelf_type': 'low or high: the side that a shelf cuts (default low)',
    'gain_db': 'gain of a shelf, otherwise a trim; above 0 fails (default 0)',
    'window': f"{', '.join(WINDOWS)} (default kaiser)", 'kaiser_beta': 'beta of the Kaiser window (default 5)',
    'phase': 'linear or minimum (default linear)', 'role': f"{', '.join(ROLES)} (default full_range)",
    'enclosure_type': 'sealed or ported', 'port_tuning_hz': 'tuning of the port',
    'subsonic_hpf_hz': 'subsonic high-pass; a ported box needs one',
    'latency_budget_ms': 'latency allowed for kernel and delay, as for lip sync',
    'latency_severity': 'WARN or FAIL for more than the budget (default WARN)',
    'delay_ms': 'delay filter, 0 to 20 (default 0)', 'limiter_dbfs': 'limiter ceiling, -12.0 to -0.1 (default -1)',
    'play_cap_minutes': 'play cap, 1 to 240 (default 120)'}
_OPTIONS = {'sample_rate_hz': '--fs', 'num_taps': '--taps'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.fir_filter_engine', allow_abbrev=False,
        description='Design and check cut-only FIR filters. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values, wrong arguments '
               'or an output that cannot be written.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for command, text in (('design', 'design a filter; --json prints its taps'),
                          ('analyze', 'judge given taps, or a design without printing its taps'),
                          ('emit-yaml', 'print a CamillaDSP configuration, unless the filter fails'),
                          ('presets', 'list the presets, or judge them with --preset or --all')):
        sub = commands.add_parser(command, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        which = sub.add_mutually_exclusive_group()
        which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
        if command != 'emit-yaml':
            which.add_argument('--all', action='store_true', help='every preset; other options replace their values')
        if command != 'presets':
            sub.add_argument('--input', metavar='FILE', help='JSON object with the same values, or a list of taps to '
                             'judge; - is the standard input')
        for name, help_text in _HELP.items():
            kind = int if name == 'num_taps' else float if name in LIMITS or name == 'sample_rate_hz' else str
            sub.add_argument(_OPTIONS.get(name, '--' + name.replace('_', '-')), dest=name, type=kind,
                             metavar='NAME' if kind is str else 'N', help=help_text)
        if command == 'emit-yaml':
            sub.add_argument('--channels', type=int, default=1, metavar='N', help='channels that get the filter '
                             '(default 1)')
        sub.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _report_text(report):
    metrics, inputs = report['metrics'], report['inputs']
    title = f"FIR filter: {report['verdict']}" + (f" ({report['preset']})" if report.get('preset') else '')
    lines = [title]
    if 'filter_type' in inputs:
        corner = f"{inputs['cutoff_hz']:g}" + (f" to {inputs['high_cutoff_hz']:g}" if inputs['high_cutoff_hz'] else '')
        lines.append(f"  Filter        {inputs['filter_type']}, {corner} Hz, {inputs['phase']} phase, "
                     f"{inputs['window']} window, {inputs['gain_db']:g} dB")
    lines += [
        f"  Kernel        {metrics['num_taps']} taps at {inputs['sample_rate_hz']} Hz, {metrics['phase_type']}, "
        f"resolves {metrics['freq_resolution_hz']:.4g} Hz",
        f"  Highest gain  {_shown(metrics['max_gain_db'])} dB at {metrics['max_gain_hz']:.4g} Hz",
        f"  Latency       {metrics['group_delay_ms']:.2f} ms to the main peak, {metrics['total_latency_ms']:.2f} ms "
        'with the delay',
        f"  Before peak   {metrics['pre_ringing_energy_ratio'] * 100:.2f} % of the energy "
        f"({metrics['pre_ringing_energy_db']:.1f} dB), {metrics['pre_ringing_duration_ms']:.2f} ms",
        f"  Load          {metrics['est_mflops']:.1f} MFLOPS, {metrics['est_cpu_pct_rpi4']:.2f} % of a Raspberry Pi 4 "
        f"core, {metrics['est_memory_kb']:.0f} KB, {metrics['num_partitions']} x {metrics['partition_size']}",
        'Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    return '\n'.join([*lines, report['safety_note']])


def _run_all(command, options, as_json):
    designs = [check_design(name, **options) for name in PRESETS]
    verdict = max((item.verdict for item in designs), key=SEVERITIES.index)
    if as_json:
        _emit_json({**_header(KIND + '_set', verdict),
                    'reports': [item.to_dict(with_taps=command == 'design') for item in designs]})
    else:
        texts = [] if command == 'presets' else [_report_text(item.to_dict(False)) + '\n' for item in designs]
        _emit('\n'.join([*texts, 'Summary:', *(f"  {item.verdict}  {item.preset:<34} {', '.join(item.codes)}".rstrip()
                                              for item in designs)]))
    return 1 if verdict == 'FAIL' else 0


def _emit_config(taps, analysis, channels, as_json):
    config = text = lint = None             # nothing that could be loaded if it fails
    if analysis.ok:
        config = _configuration(taps, analysis, channels)
        text = _yaml_text(config, analysis)
    if as_json:
        used, options = analysis.context, {}
        if config and used.port_tuning_hz is not None:
            options = {'ported_sub_channels': list(range(channels)), 'port_tuning_hz': used.port_tuning_hz}
        lint = verify_camilladsp_config(config, **options) if config else None
        _emit_json({**_header(KIND + '_config', analysis.verdict), 'config': config, 'yaml': text, 'lint': lint,
                    'findings': [item.to_dict() for item in analysis.findings]})
    elif text:
        _emit(text.rstrip('\n'))
    for item in analysis.findings:
        if item.severity == 'FAIL':
            _emit(f'{item.code}: {item.message}', 'stderr')
    return 0 if analysis.ok else 1


def _run(options):
    command, as_json, preset = options.pop('command'), options.pop('json'), options.pop('preset')
    every, path, channels = options.pop('all', False), options.pop('input', None), options.pop('channels', None)
    options = {name: value for name, value in options.items() if value is not None}
    if command == 'emit-yaml':
        _whole(channels, 'channels', 1, MAX_CHANNELS)
    if command == 'presets' and not every and preset is None:
        if options:
            raise FIRFilterEngineError(f'{next(iter(options))}: needs --preset or --all here')
        if as_json:
            _emit_json(list_presets())
        else:
            _emit('\n'.join(['Presets:', *(f"  {name:<34} {values['description']}"
                                          for name, values in PRESETS.items())]))
        return 0
    if every:
        if path is not None:
            raise FIRFilterEngineError('input: cannot be used with --all')
        return _run_all(command, options, as_json)
    if path is not None:
        given = _read_input(path)
        stated = given.pop('preset', None)
        preset = stated if preset is None else preset
        options = {**given, **options}
    if 'taps' in options:
        if command == 'design':
            raise FIRFilterEngineError('taps: are already designed, use analyze')
        if preset is not None:
            raise FIRFilterEngineError('taps: cannot be used with a preset')
        taps = _taps(options.pop('taps'))
        analysis = analyze_fir_taps(taps, **options)
        report = analysis.to_dict()
    else:
        design = check_design(preset, **options)
        taps, analysis, report = design.taps, design.analysis, design.to_dict(with_taps=command == 'design')
    if command == 'emit-yaml':
        return _emit_config(taps, analysis, channels, as_json)
    if as_json:
        _emit_json(report)
    else:
        _emit(_report_text(report))
    return 0 if analysis.ok else 1


def main(argv=None):
    """Run one command and print its result. 0 is pass or warn, 1 fail, 2 invalid values."""
    as_json = False
    try:
        options = vars(_parser().parse_args(argv))
        as_json = options['json']
        return _run(options)
    except FIRFilterEngineError as error:
        if as_json and error.code != 'output_failed':
            with contextlib.suppress(FIRFilterEngineError):     # the first error is the one to report
                _emit_json(error_payload(error))
        _emit(f'error: {error.message}', 'stderr')
        return 2


if __name__ == '__main__':
    sys.exit(main())
