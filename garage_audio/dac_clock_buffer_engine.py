"""DAC clock, sample rate, buffer latency and USB bandwidth verifier for CamillaDSP on ALSA (stdlib only).

``audit_profile(profile)`` judges one chain of capture device, CamillaDSP and USB DAC. ``tune_profile(profile)`` finds
settings for its ``devices`` section without glitches, and ``emit_yaml(profile)`` writes a whole CamillaDSP
configuration, which is only given out if the audit and ``dsp_linter`` find no failure. A profile is a dict with the
fields of ``Profile`` or a ``Profile``. ``main(argv)`` is the command line:
``python3 -m garage_audio.dac_clock_buffer_engine audit|tune|emit-yaml|presets``.

A value of the wrong type, NaN, an infinity, a bool where a number belongs, or an unknown field raises
``DacClockBufferError``, a ValueError (exit status 2). A finite value that breaks a safety bound is a FAIL finding
(exit status 1), never a silent correction.

Latency, one way, with every buffer full. This is the upper bound, and what the budget is compared with:

* ``capture_alsa`` = capture periods * period frames / capture rate.
* ``usb_polling`` = one (micro)frame: 1 ms at Full Speed and 0.125 ms at High Speed.
* ``resampler`` = half the kernel of the CamillaDSP 4.1 profile, in capture frames: 32 for VeryFast, 64 for Fast, 96 for
  Balanced and 128 for Accurate; 2 for AsyncPoly (Cubic). Synchronous works with FFT blocks of about half a chunk, and
  delays by half a block at the playback rate. These are estimates.
* ``camilladsp_queue`` = 2 * chunksize * queuelimit / samplerate: CamillaDSP has one queue before and one after the
  processing, and queuelimit holds for each.
* ``target_level_excess`` = what target_level asks for beyond one of these queues, normally 0: the target is a fill
  level inside the buffers on the playback side and not one more buffer.
* ``dsp_filters`` = group delay of the slowest output: its biquads in the middle of its pass band, calculated from the
  coefficients, plus (taps - 1) / 2 of a linear-phase FIR filter.
* ``alignment_delay`` = the largest output delay.
* ``playback_alsa`` = playback periods * period frames / samplerate.

``steady_state_ms`` is what to expect while it plays well: one capture period, one chunk, the target level, and the
polling, resampler, filter and alignment delays.

CamillaDSP has no setting for the ALSA periods. Version 4.1 asks for a buffer of the next power of two from 3 chunks and
for 8 periods, and the driver may answer with something else. State here what ``/proc/asound/.../hw_params`` shows.

Xrun margin = playback buffer - one chunk - processing time of a chunk - scheduling jitter of the host - USB interval.
At or below 0 fails, and below the margin wanted for the host warns. The processing time is from a rough estimate of
the load of one core; the capacities and jitters of the host classes are ILLUSTRATIVE and not measurements.

USB = (capture + playback channels) * bit depth * samplerate, each direction at its own rate, against 8.5 Mbit/s usable
at Full Speed (12 raw) and 300 Mbit/s at High Speed (480 raw), and the packet limit of each direction. Capture that is
not on that bus, like the ALSA loopback, is left out with ``capture_on_usb`` false.

Safety bounds, none of which can be switched off: ``Restart=no`` and no fallback output when the DAC is lost, EQ that
only cuts, a limiter from -12.0 to -0.1 dBFS, delays from 0 to 20 ms, and a play cap of at most 240 minutes.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. Only the command line reads
the one file it is given.
"""
from __future__ import annotations

import argparse
import cmath
import copy
import dataclasses
import functools
import json
import math
import os
import re
import stat
import sys
from typing import Optional

from . import dsp_linter

SCHEMA_VERSION = 1
KIND = 'dac_clock_buffer'
SEVERITIES = ('PASS', 'WARN', 'FAIL')

SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 192000)
FORMATS = {16: 'S16_LE', 24: 'S24_3_LE', 32: 'S32_LE'}      # by bits, which are also the bits on the bus
CLOCK_DOMAINS = ('shared', 'independent')

# Raw and usable bit/s, interval in ms, frames per second, bytes per direction and frame, as in sample_rate_advisor.
USB_MODES = {'usb1_full_speed': (12_000_000, 8_500_000, 1.0, 1000, 1023),
             'usb2_high_speed': (480_000_000, 300_000_000, 0.125, 8000, 3072)}
USB_WARN_PCT = 80.0


@dataclasses.dataclass(frozen=True)
class HostClass:
    """ILLUSTRATIVE numbers of a class of hosts: one core at 48 kHz, with a normal kernel."""

    mops: float                 # usable million operations per second of one core
    wakeup_ms: float            # fixed cost of every chunk
    jitter_ms: float            # how late the audio thread may wake up
    min_chunk_48k: int          # smallest chunk that is safe at 48 kHz without a resampler
    margin_ms: float            # wanted xrun margin


HOSTS = {'rpi3': HostClass(600.0, 0.12, 3.0, 512, 5.0), 'rpi4': HostClass(1500.0, 0.06, 1.5, 256, 4.0),
         'rpi5': HostClass(4000.0, 0.03, 0.8, 128, 3.0), 'n100': HostClass(6000.0, 0.02, 0.6, 128, 2.0),
         'x86_desktop': HostClass(16000.0, 0.01, 0.4, 64, 2.0)}
CPU_WARN_PCT, CPU_FAIL_PCT = 50.0, 80.0

# Name: (section for CamillaDSP, kernel in capture frames, points of interpolation, factor for the smallest chunk).
RESAMPLERS = {
    'None': (None, 0, 0, 1.0),
    'AsyncPoly': ({'type': 'AsyncPoly', 'interpolation': 'Cubic'}, 4, 1, 1.0),
    'VeryFast': ({'type': 'AsyncSinc', 'profile': 'VeryFast'}, 64, 2, 1.0),
    'Fast': ({'type': 'AsyncSinc', 'profile': 'Fast'}, 128, 2, 1.0),
    'Balanced': ({'type': 'AsyncSinc', 'profile': 'Balanced'}, 192, 3, 1.5),
    'Accurate': ({'type': 'AsyncSinc', 'profile': 'Accurate'}, 256, 4, 2.0),
    'Synchronous': ({'type': 'Synchronous'}, 0, 0, 1.0)}
ASYNC_RESAMPLERS = ('AsyncPoly', 'VeryFast', 'Fast', 'Balanced', 'Accurate')
_SINC = {name: name for name in ('VeryFast', 'Fast', 'Balanced', 'Accurate')}
RESAMPLER_NAMES = {**{name.lower(): name for name in RESAMPLERS}, 'off': 'None', 'asyncsinc': 'Balanced',
                   'sinc': 'Balanced', **{f'asyncsinc/{name.lower()}': name for name in _SINC},
                   **{f'sinc/{name.lower()}': name for name in _SINC}}

# What the outputs play: (label, sources, role); the sources are of the left or right capture channel, or both.
LAYOUTS = {'stereo': (('main_left', 'L', 'full'), ('main_right', 'R', 'full')),
           '2.1': (('main_left', 'L', 'high'), ('main_right', 'R', 'high'), ('sub', 'LR', 'low')),
           'biamp': (('woofer_left', 'L', 'low'), ('woofer_right', 'R', 'low'), ('tweeter_left', 'L', 'high'),
                     ('tweeter_right', 'R', 'high')),
           'stereo_pairs': ()}              # left and right on every pair of outputs
CROSSOVER_HZ = {'2.1': (40.0, 160.0), 'biamp': (800.0, 6000.0)}
MONO_GAIN_DB = -6.03                        # two of these stay just below 0 dB
REFERENCE_HZ = 1000.0

# Safety.
LIMITER_DBFS, DELAY_MS, PLAY_CAP_MIN = (-12.0, -0.1), (0.0, 20.0), 240.0
EQ_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
EQ_LIMITS = {'freq_hz': (10.0, 20000.0), 'q': (0.1, 20.0)}
MIN_EQ_GAIN_DB = -60.0
MAX_SHELF_Q = 0.7072                        # a cutting shelf above 0.7071 boosts next to its corner
MAX_EQ_FILTERS = 32
RESTART_POLICY, FALLBACK_OUTPUT = 'no', 'none'

LIPSYNC_WARN_SHARE = 0.85
MAX_INPUT_BYTES, MAX_DEPTH, MAX_TEXT = 256 * 1024, 20, 128

SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn '
               'the amplifier down before you change a clock, a rate or a buffer, and listen for dropouts.')


class DacClockBufferError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a DacClockBufferError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    """A finite float of any size; a bool, NaN, an infinity or anything that is not a number is refused."""
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int that is too large for a float
        pass
    raise DacClockBufferError(f'{name}: must be a finite number')


def _number(value, name, low, high):
    number = _finite(value, name)
    if not low <= number <= high:
        raise DacClockBufferError(f'{name}: must be a finite number from {low:g} to {high:g}')
    return number


def _whole(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise DacClockBufferError(f'{name}: must be a whole number from {low} to {high}')
    return value


def _choice(value, name, allowed):
    if type(value) not in (str, int) or value not in allowed:
        raise DacClockBufferError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    return value


def _flag(value, name):
    if type(value) is not bool:
        raise DacClockBufferError(f'{name}: must be true or false')
    return value


def _text(value, name):
    if type(value) is not str or not 0 < len(value) <= MAX_TEXT or not value.isprintable():
        raise DacClockBufferError(f'{name}: must be printable text of 1 to {MAX_TEXT} characters')
    return value


def _fields(value, name, allowed):
    if type(value) is not dict:
        raise DacClockBufferError(f'{name}: must be an object')
    for key in value:
        if key not in allowed:
            raise DacClockBufferError(f'{name}: {ascii(key)[:MAX_TEXT]} is not a known field', 'unknown_field')
    return value


def normalize_resampler(value):
    """The name in RESAMPLERS of None, a name in any case, or a ``resampler`` section of CamillaDSP."""
    if value is None:
        return 'None'
    if type(value) is str and value.strip().lower() in RESAMPLER_NAMES:
        return RESAMPLER_NAMES[value.strip().lower()]
    if type(value) is dict:
        for name, (section, *_) in RESAMPLERS.items():
            if value == section:
                return name
    raise DacClockBufferError(f"resampler: must be one of {', '.join(RESAMPLERS)}, or such a section of CamillaDSP")


def _eq_filters(values):
    if type(values) not in (list, tuple) or len(values) > MAX_EQ_FILTERS:
        raise DacClockBufferError(f'eq_filters: must be a list of at most {MAX_EQ_FILTERS} filters')
    found = []
    for index, value in enumerate(values):
        label = f'eq_filters[{index}]'
        if isinstance(value, EqFilter):
            value = dataclasses.asdict(value)
        _fields(value, label, ('type', 'freq_hz', 'q', 'gain_db'))
        for key in ('type', 'freq_hz', 'q', 'gain_db'):
            if key not in value:
                raise DacClockBufferError(f'{label}.{key}: is required', 'missing_field')
        gain = _finite(value['gain_db'], f'{label}.gain_db')
        if gain < MIN_EQ_GAIN_DB:           # a boost is judged and not refused here
            raise DacClockBufferError(f'{label}.gain_db: must not be below {MIN_EQ_GAIN_DB:g}')
        found.append(EqFilter(_choice(value['type'], f'{label}.type', EQ_TYPES),
                              *(_number(value[key], f'{label}.{key}', *EQ_LIMITS[key]) for key in EQ_LIMITS), gain))
    return tuple(found)


@dataclasses.dataclass(frozen=True)
class EqFilter:
    """One EQ filter, for the left and the right input."""

    type: str
    freq_hz: float
    q: float
    gain_db: float


@dataclasses.dataclass(frozen=True)
class Profile:
    """One chain. Every value is checked; ``Profile`` never holds a NaN or a bool as a number."""

    host_cpu: str
    usb_mode: str
    samplerate: int
    capture_channels: int
    playback_channels: int
    bit_depth: int
    chunksize: int
    capture_period_frames: int
    capture_periods: int
    playback_period_frames: int
    playback_periods: int
    capture_samplerate: Optional[int] = None        # None: the same as samplerate
    capture_on_usb: bool = True
    clock_domains: str = 'shared'
    capture_clock_tunable: bool = False             # True for the ALSA loopback and the USB gadget
    queuelimit: int = 4
    target_level: Optional[int] = None              # None: chunksize, the default of CamillaDSP
    adjust_period: float = 10.0
    enable_rate_adjust: bool = False
    resampler: str = 'None'
    fir_taps: int = 0
    layout: str = 'stereo'
    crossover_hz: Optional[float] = None
    eq_filters: tuple = ()
    limiter_dbfs: Optional[float] = None            # None fails: there is no chain without a limiter
    output_delays_ms: tuple = ()
    play_cap_min: float = PLAY_CAP_MIN
    restart_policy: str = RESTART_POLICY
    fallback_output: str = FALLBACK_OUTPUT
    latency_budget_ms: Optional[float] = None

    def __post_init__(self):
        put = functools.partial(object.__setattr__, self)
        _choice(self.host_cpu, 'host_cpu', HOSTS)
        _choice(self.usb_mode, 'usb_mode', USB_MODES)
        _choice(self.samplerate, 'samplerate', SAMPLE_RATES_HZ)
        if self.capture_samplerate is None:
            put('capture_samplerate', self.samplerate)
        _choice(self.capture_samplerate, 'capture_samplerate', SAMPLE_RATES_HZ)
        for name in ('capture_channels', 'playback_channels'):
            _whole(getattr(self, name), name, 1, 64)
        _choice(self.bit_depth, 'bit_depth', FORMATS)
        for name in ('chunksize', 'capture_period_frames', 'playback_period_frames'):
            _whole(getattr(self, name), name, 16, 65536)
        for name in ('capture_periods', 'playback_periods', 'queuelimit'):
            _whole(getattr(self, name), name, 1, 64)
        if self.target_level is None:
            put('target_level', self.chunksize)
        _whole(self.target_level, 'target_level', 0, 65536 * 68)
        for name in ('capture_on_usb', 'capture_clock_tunable', 'enable_rate_adjust'):
            _flag(getattr(self, name), name)
        _choice(self.clock_domains, 'clock_domains', CLOCK_DOMAINS)
        put('adjust_period', _number(self.adjust_period, 'adjust_period', 0.1, 3600.0))
        put('resampler', normalize_resampler(self.resampler))
        _whole(self.fir_taps, 'fir_taps', 0, 262144)
        self._check_outputs(put)
        put('eq_filters', _eq_filters(self.eq_filters))
        if self.limiter_dbfs is not None:
            put('limiter_dbfs', _finite(self.limiter_dbfs, 'limiter_dbfs'))
        put('play_cap_min', _finite(self.play_cap_min, 'play_cap_min'))
        for name in ('restart_policy', 'fallback_output'):
            put(name, _text(getattr(self, name), name).strip().lower())
        if self.latency_budget_ms is not None:
            put('latency_budget_ms', _number(self.latency_budget_ms, 'latency_budget_ms', 0.001, 60000.0))

    def _check_outputs(self, put):
        _choice(self.layout, 'layout', LAYOUTS)
        needed = len(LAYOUTS[self.layout]) or 2
        if self.playback_channels < needed:
            raise DacClockBufferError(f'playback_channels: the layout {self.layout} needs at least {needed}')
        if self.layout in CROSSOVER_HZ:
            if self.crossover_hz is None:
                raise DacClockBufferError(f'crossover_hz: is required for the layout {self.layout}', 'missing_field')
            put('crossover_hz', _number(self.crossover_hz, 'crossover_hz', *CROSSOVER_HZ[self.layout]))
        elif self.crossover_hz is not None:
            raise DacClockBufferError(f'crossover_hz: the layout {self.layout} has no crossover')
        delays, count = self.output_delays_ms, len(self.outputs())
        if type(delays) not in (list, tuple) or len(delays) > count:
            raise DacClockBufferError(f'output_delays_ms: must be a list of at most {count} delays')
        put('output_delays_ms', tuple(_finite(value, f'output_delays_ms[{index}]')
                                      for index, value in enumerate(delays)))

    def outputs(self):
        """(label, sources, role) of every output that plays, from output 0."""
        return LAYOUTS[self.layout] or tuple(
            (f"pair_{index // 2 + 1}_{'right' if index % 2 else 'left'}", 'LR'[index % 2], 'full')
            for index in range(self.playback_channels))

    def to_dict(self):
        """The profile as plain JSON, which gives the same profile again."""
        found = dataclasses.asdict(self)
        return {**found, 'eq_filters': list(found['eq_filters']), 'output_delays_ms': list(self.output_delays_ms)}


def make_profile(value):
    """A Profile of a dict with its fields. ``description`` is allowed and ignored."""
    if isinstance(value, Profile):
        return value
    known = {field.name: field for field in dataclasses.fields(Profile)}
    _fields(value, 'profile', (*known, 'description'))
    if 'description' in value:
        _text(value['description'], 'description')
    for name, field in known.items():
        if field.default is dataclasses.MISSING and name not in value:
            raise DacClockBufferError(f'{name}: is required', 'missing_field')
    return Profile(**{name: item for name, item in value.items() if name != 'description'})


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _power_of_two(value):
    return value > 0 and value & (value - 1) == 0


def _next_power_of_two(value):
    return 1 << max(0, math.ceil(value) - 1).bit_length()


def frames_ms(frames, rate):
    """The time of some frames in ms."""
    return 1000 * frames / rate


# ---- delay ---------------------------------------------------------------------------------------
def resampler_delay(resampler, capture_samplerate, samplerate, chunksize):
    """(frames, rate of these frames, ms) of delay in a resampler: an estimate."""
    name = normalize_resampler(resampler)
    if name == 'Synchronous':
        step = samplerate // math.gcd(capture_samplerate, samplerate)
        block = step * math.ceil(chunksize / 2 / step)
        return block / 2, samplerate, frames_ms(block / 2, samplerate)
    frames = RESAMPLERS[name][1] / 2
    return frames, capture_samplerate, frames_ms(frames, capture_samplerate)


def biquad_coefficients(kind, freq_hz, q, gain_db, rate):
    """(b, a) of a biquad of the RBJ cookbook, as CamillaDSP has them."""
    omega = 2 * math.pi * freq_hz / rate
    cosine, alpha, size = math.cos(omega), math.sin(omega) / (2 * q), 10 ** (gain_db / 40)
    if kind == 'Peaking':
        return (1 + alpha * size, -2 * cosine, 1 - alpha * size), (1 + alpha / size, -2 * cosine, 1 - alpha / size)
    if kind in ('Lowshelf', 'Highshelf'):
        side, root = -1 if kind == 'Lowshelf' else 1, 2 * math.sqrt(size) * alpha
        up, down = size + 1, (size - 1) * side
        return ((size * (up + down * cosine + root), -2 * size * (down + up * cosine),
                 size * (up + down * cosine - root)),
                (up - down * cosine + root, 2 * (down - up * cosine), up - down * cosine - root))
    if kind == 'Highpass':
        return ((1 + cosine) / 2, -(1 + cosine), (1 + cosine) / 2), (1 + alpha, -2 * cosine, 1 - alpha)
    if kind == 'Lowpass':
        return ((1 - cosine) / 2, 1 - cosine, (1 - cosine) / 2), (1 + alpha, -2 * cosine, 1 - alpha)
    raise DacClockBufferError(f'kind: {ascii(kind)[:MAX_TEXT]} is not a known biquad')


def biquad_group_delay(kind, freq_hz, q, gain_db, rate, at_hz):
    """The group delay of one biquad in samples at one frequency, from its coefficients."""
    turn = cmath.exp(-2j * math.pi * at_hz / rate)

    def delay(poly):
        whole = poly[0] + turn * (poly[1] + turn * poly[2])
        return ((turn * (poly[1] + 2 * turn * poly[2])) / whole).real

    above, below = biquad_coefficients(kind, freq_hz, q, gain_db, rate)
    return delay(above) - delay(below)


def fir_group_delay(taps):
    """The group delay of a linear-phase FIR filter in samples."""
    return max(0, taps - 1) / 2


def _role_sections(profile, role):
    """((kind, Hz, Q, dB) of the crossover, Hz in the middle of its pass band) of one output."""
    if role == 'full':
        return (), REFERENCE_HZ
    kind = 'Highpass' if role == 'high' else 'Lowpass'
    at = max(REFERENCE_HZ, 2 * profile.crossover_hz) if role == 'high' else profile.crossover_hz / 2
    return ((kind, profile.crossover_hz, math.sqrt(0.5), 0.0),) * 2, at     # Linkwitz-Riley, 24 dB/octave


@functools.lru_cache(maxsize=512)          # the tuner asks for the same few thousands of times
def _iir_delay(roles, equalizer, rate):
    return max(0.0, *(math.fsum(biquad_group_delay(*section, rate, at) for section in (*sections, *equalizer))
                      for sections, at in roles))


def iir_group_delay(profile):
    """The group delay in samples of all biquads on the slowest output, in the middle of its pass band."""
    # A boost fails anyway, and one of any size cannot be calculated.
    equalizer = tuple((item.type, item.freq_hz, item.q, item.gain_db) for item in profile.eq_filters
                      if item.gain_db <= 0)
    roles = tuple(_role_sections(profile, role) for role in dict.fromkeys(item[2] for item in profile.outputs()))
    return _iir_delay(roles, equalizer, profile.samplerate)


def latency_breakdown(profile):
    """The stages of the one-way latency in ms and in samples at the playback rate, their sum, and the steady state."""
    profile = make_profile(profile)
    rate, chunk, capture = profile.samplerate, profile.chunksize, profile.capture_samplerate
    alignment = max((min(max(value, 0.0), DELAY_MS[1]) for value in profile.output_delays_ms), default=0.0)
    queue = chunk * profile.queuelimit      # one of the two: before and after the processing
    times = {
        'capture_alsa': frames_ms(profile.capture_periods * profile.capture_period_frames, capture),
        'usb_polling': USB_MODES[profile.usb_mode][2],
        'resampler': resampler_delay(profile.resampler, capture, rate, chunk)[2],
        'camilladsp_queue': frames_ms(2 * queue, rate),
        'target_level_excess': frames_ms(max(0, profile.target_level - queue), rate),
        'dsp_filters': frames_ms(iir_group_delay(profile) + fir_group_delay(profile.fir_taps), rate),
        'alignment_delay': alignment,
        'playback_alsa': frames_ms(profile.playback_periods * profile.playback_period_frames, rate)}
    total = _tidy(math.fsum(times.values()))
    steady = _tidy(math.fsum((frames_ms(profile.capture_period_frames, capture),
                              frames_ms(chunk + profile.target_level, rate),
                              *(times[name] for name in ('usb_polling', 'resampler', 'dsp_filters',
                                                         'alignment_delay')))))
    return {'stages': [{'stage': name, 'ms': _tidy(value), 'samples': _tidy(value * rate / 1000, 3)}
                       for name, value in times.items()],
            'total_ms': total, 'total_samples': _tidy(total * rate / 1000, 3), 'steady_state_ms': steady}


# ---- load, margin and bus ------------------------------------------------------------------------
def _operations(profile, rate):
    """Estimated operations per frame."""
    _, kernel, points, _ = RESAMPLERS[profile.resampler]
    block = math.log2(2 * profile.chunksize)
    resampling = 2 * kernel * points
    if profile.resampler == 'Synchronous':
        resampling = 20 * block
    outputs = profile.outputs()
    biquads = len(profile.eq_filters) * min(2, profile.capture_channels) \
        + sum(len(_role_sections(profile, role)[0]) for _, _, role in outputs)
    fir = 0.0
    if profile.fir_taps:                    # partitioned convolution
        fir = len(outputs) * (20 * block + 8 * math.ceil(profile.fir_taps / profile.chunksize))
    return profile.capture_channels * resampling + 10 * biquads + 4 * profile.playback_channels + fir


def cpu_load_pct(profile, samplerate=None):
    """The estimated load of one core in %, at the rate of the profile or another one."""
    profile = make_profile(profile)
    rate, host = samplerate or profile.samplerate, HOSTS[profile.host_cpu]
    return _tidy(100 * (_operations(profile, rate) * rate / (host.mops * 1e6)
                        + host.wakeup_ms / frames_ms(profile.chunksize, rate)), 3)


def cpu_estimate(profile):
    """Load and headroom in %, also at every other rate with the same settings."""
    profile = make_profile(profile)
    load = cpu_load_pct(profile)
    return {'host_cpu': profile.host_cpu, 'load_pct': load, 'headroom_pct': _tidy(100 - load, 3),
            'headroom_pct_by_rate': {str(rate): _tidy(100 - cpu_load_pct(profile, rate), 3)
                                     for rate in SAMPLE_RATES_HZ}}


def minimum_chunksize(host_cpu, samplerate, resampler='None'):
    """The smallest chunk in frames, not rounded, that is safe on this host with this resampler."""
    factor = RESAMPLERS[normalize_resampler(resampler)][3]
    return HOSTS[_choice(host_cpu, 'host_cpu', HOSTS)].min_chunk_48k * factor * samplerate / 48000


def xrun_margin(profile):
    """How late a chunk may come before the DAC runs dry, and what that is made of, in ms."""
    profile = make_profile(profile)
    rate, host = profile.samplerate, HOSTS[profile.host_cpu]
    buffer = frames_ms(profile.playback_periods * profile.playback_period_frames, rate)
    chunk = frames_ms(profile.chunksize, rate)
    busy = chunk * cpu_load_pct(profile) / 100
    return {'margin_ms': _tidy(buffer - chunk - busy - host.jitter_ms - USB_MODES[profile.usb_mode][2]),
            'wanted_ms': host.margin_ms, 'playback_buffer_ms': _tidy(buffer), 'chunk_ms': _tidy(chunk),
            'processing_ms': _tidy(busy), 'host_jitter_ms': host.jitter_ms}


def usb_bandwidth(profile):
    """The payload on the USB bus against what the bus can carry."""
    profile = make_profile(profile)
    raw, usable, _, per_second, limit = USB_MODES[profile.usb_mode]
    capture = profile.capture_channels if profile.capture_on_usb else 0
    streams = (capture, profile.capture_samplerate), (profile.playback_channels, profile.samplerate)
    payload = sum(channels * profile.bit_depth * rate for channels, rate in streams)
    packet = max(channels * profile.bit_depth // 8 * math.ceil(rate / per_second) for channels, rate in streams)
    return {'payload_mbps': _tidy(payload / 1e6), 'usable_mbps': usable / 1e6, 'raw_mbps': raw / 1e6,
            'used_pct': _tidy(100 * payload / usable, 3), 'packet_bytes': packet, 'packet_limit_bytes': limit}


# ---- findings ------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    severity: str
    message: str
    recommendation: Optional[str] = None


def _judge_clock(profile):
    capture, rate, name = profile.capture_samplerate, profile.samplerate, profile.resampler
    found = []
    if capture != rate and name == 'None':
        found.append(Finding('ASRC_RATE_MISMATCH', 'FAIL', f'Capture runs at {capture} Hz and playback at {rate} Hz '
                             'without a resampler.',
                             'Set a resampler and capture_samplerate, or run both at one rate.'))
    if profile.clock_domains == 'independent':
        if not profile.enable_rate_adjust:
            found.append(Finding('ASRC_RATE_MISMATCH', 'FAIL', 'Capture and playback have independent clocks and '
                                 'enable_rate_adjust is off, so the buffer drifts until it runs empty or full.',
                                 'Set enable_rate_adjust to true with an asynchronous resampler.'))
        elif not profile.capture_clock_tunable and name not in ASYNC_RESAMPLERS:
            found.append(Finding('ASRC_RATE_MISMATCH', 'FAIL', 'Capture and playback have independent clocks, and '
                                 f'the resampler {name} cannot follow the drift.', 'Use an AsyncSinc resampler.'))
    elif profile.enable_rate_adjust:
        found.append(Finding('RATE_ADJUST_NEEDLESS', 'WARN', 'enable_rate_adjust is on although capture and playback '
                             'share one clock.', 'Set enable_rate_adjust to false.'))
    return found or [Finding('CLOCK_OK', 'PASS', f"{profile.clock_domains.capitalize()} clocks, {capture} Hz to "
                             f'{rate} Hz, resampler {name}.')]


def _judge_buffers(profile, margin, cpu):
    chunk, rate, host = profile.chunksize, profile.samplerate, profile.host_cpu
    found, least = [], minimum_chunksize(host, rate, profile.resampler)
    bigger = f'Use a chunksize of at least {_next_power_of_two(least)}.'

    def fail(message, advice):
        found.append(Finding('XRUN_RISK_HIGH', 'FAIL', message, advice))

    def warn(message, advice):
        found.append(Finding('XRUN_MARGIN_LOW', 'WARN', message, advice))

    if chunk < least:
        fail(f'A chunk of {chunk} frames is too small for {host} at {rate} Hz with the resampler {profile.resampler}: '
             f'at least {math.ceil(least)} are needed.', bigger)
    if cpu['load_pct'] >= CPU_FAIL_PCT:
        fail(f"The estimated load of {cpu['load_pct']:.1f} % leaves {host} no time for a late chunk.",
             'Use a lower samplerate, a lighter resampler or a faster host.')
    elif cpu['load_pct'] >= CPU_WARN_PCT:
        found.append(Finding('CPU_HEADROOM_LOW', 'WARN', f"The estimated load is {cpu['load_pct']:.1f} % of one core "
                             f'on {host}.', 'Use a lighter resampler or a lower samplerate.'))
    few = [name for name in ('capture', 'playback') if getattr(profile, f'{name}_periods') < 2]
    if few:
        fail(f"Only one ALSA period for {' and '.join(few)}.", 'Use at least 2 periods.')
    low, high = chunk, chunk * profile.queuelimit
    if not low <= profile.target_level <= high:
        fail(f'target_level {profile.target_level} is outside chunksize to chunksize * queuelimit, {low} to {high}.',
             f'Set target_level from {low} to {high}.')
    more = 'Use more playback periods or a smaller chunksize, so that the buffer holds at least two chunks.'
    if margin['margin_ms'] <= 0:
        fail(f"The xrun margin is {margin['margin_ms']:.2f} ms: the DAC runs dry before the next chunk comes.", more)
    elif margin['margin_ms'] < margin['wanted_ms']:
        warn(f"The xrun margin is {margin['margin_ms']:.2f} ms; {margin['wanted_ms']:g} ms are wanted on {host}.", more)
    have = profile.capture_periods * profile.capture_period_frames
    if have * rate < chunk * profile.capture_samplerate:
        warn(f'The capture buffer of {have} frames holds less than one chunk and can overrun.',
             'Use more or larger capture periods.')
    return found or [Finding('XRUN_MARGIN_OK', 'PASS', f"A chunk may come {margin['margin_ms']:.2f} ms late.")]


def _judge_periods(profile):
    chunk, period = profile.chunksize, profile.playback_period_frames
    found = []
    if not _power_of_two(chunk):
        found.append(Finding('NON_POWER_OF_TWO_CHUNKSIZE', 'WARN', f'The chunksize {chunk} is not a power of two.',
                             f'Use {_next_power_of_two(chunk)}.'))
    if chunk % period:
        found.append(Finding('PERIOD_RATIO_WARN', 'WARN', f'A chunk of {chunk} frames is no whole number of playback '
                             f'periods of {period} frames, so chunks and interrupts do not line up.',
                             'Use a period size that divides the chunksize.'))
    return found or [Finding('BUFFER_SHAPE_OK', 'PASS', f'A chunk is {chunk // period} playback periods.')]


def _judge_usb(profile, usb):
    text = (f"{usb['payload_mbps']:.3f} Mbit/s, {usb['used_pct']:.1f} % of the usable {usb['usable_mbps']:g} Mbit/s, "
            f"in packets of {usb['packet_bytes']} of {usb['packet_limit_bytes']} bytes")
    advice = 'Use fewer channels, a lower samplerate, a smaller bit depth or a USB 2.0 High-Speed interface.'
    used = max(usb['used_pct'], 100 * usb['packet_bytes'] / usb['packet_limit_bytes'])
    if used > 100:
        return [Finding('USB_BANDWIDTH_EXCEEDED', 'FAIL', f'{profile.usb_mode} cannot carry this: {text}.', advice)]
    if used > USB_WARN_PCT:
        return [Finding('USB_BANDWIDTH_HIGH', 'WARN', f'{profile.usb_mode} is nearly full: {text}.', advice)]
    return [Finding('USB_BANDWIDTH_OK', 'PASS', f'{profile.usb_mode}: {text}.')]


def _judge_lipsync(profile, latency):
    budget, total = profile.latency_budget_ms, latency['total_ms']
    if budget is None:
        return []
    advice = 'Run tune with this budget. A delay can only make sound later, so the buffers have to shrink.'
    if total > budget:
        return [Finding('LIPSYNC_LATENCY_EXCEEDED', 'FAIL', f'{total:.2f} ms is above the budget of {budget:g} ms.',
                        advice)]
    if total > budget * LIPSYNC_WARN_SHARE:
        return [Finding('LIPSYNC_LATENCY_WARN', 'WARN', f'{total:.2f} ms is close to the budget of {budget:g} ms.',
                        advice)]
    return [Finding('LIPSYNC_LATENCY_OK', 'PASS', f'{total:.2f} ms is within the budget of {budget:g} ms.')]


def _judge_safety(profile):
    found = []

    def fail(code, message, advice):
        found.append(Finding(code, 'FAIL', message, advice))

    if profile.restart_policy != RESTART_POLICY:
        fail('UNSAFE_DAC_FALLBACK_FORBIDDEN', f'The restart policy is {ascii(profile.restart_policy)}: a service that '
             'restarts after the DAC is lost can come up on another output.', 'Set Restart=no and let a person look.')
    if profile.fallback_output != FALLBACK_OUTPUT:
        fail('UNSAFE_DAC_FALLBACK_FORBIDDEN', f'Playback would move to {ascii(profile.fallback_output)} when the DAC '
             'is lost: an output without calibration, crossover or limiter.',
             'Set fallback_output to none. Losing the DAC has to stop playback for good.')
    for index, item in enumerate(profile.eq_filters):
        name = f'eq_filters[{index}] ({item.type} at {item.freq_hz:g} Hz)'
        if item.gain_db > 0:
            fail('EQ_BOOST_FORBIDDEN', f'{name} boosts by {item.gain_db:g} dB.', 'Use only gains of 0 dB or less.')
        elif item.type != 'Peaking' and item.gain_db < 0 and item.q > MAX_SHELF_Q:
            fail('EQ_BOOST_FORBIDDEN', f'{name} has a Q of {item.q:g} and so boosts next to its corner.',
                 'Use a Q of at most 0.7071 for a shelf.')
    low, high = LIMITER_DBFS
    if profile.limiter_dbfs is None:
        fail('LIMITER_MISSING', 'There is no limiter.', f'Set limiter_dbfs from {low} to {high}.')
    elif not low <= profile.limiter_dbfs <= high:
        fail('LIMITER_OUT_OF_BOUNDS', f'The limiter at {profile.limiter_dbfs:g} dBFS is outside {low} to {high} dBFS.',
             f'Set limiter_dbfs from {low} to {high}.')
    for index, value in enumerate(profile.output_delays_ms):
        if not DELAY_MS[0] <= value <= DELAY_MS[1]:
            fail('DELAY_OUT_OF_BOUNDS', f'output_delays_ms[{index}] is {value:g} ms, outside 0 to 20 ms.',
                 'Delay the other outputs instead of a negative delay, and none by more than 20 ms.')
    if not 0 < profile.play_cap_min <= PLAY_CAP_MIN:
        fail('PLAY_CAP_OUT_OF_BOUNDS', f'The play cap of {profile.play_cap_min:g} min is not above 0 and up to 240.',
             'Set play_cap_min to 240 or less.')
    return found or [Finding('SAFETY_BOUNDS_OK', 'PASS', 'Losing the DAC stops playback, EQ only cuts, and limiter, '
                             'delays and play cap are within their bounds.')]


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='PASS')


def _evaluate(profile):
    """(parts of the report, findings) of a Profile."""
    latency, margin, usb = latency_breakdown(profile), xrun_margin(profile), usb_bandwidth(profile)
    cpu = {'load_pct': cpu_load_pct(profile)}
    findings = [*_judge_clock(profile), *_judge_buffers(profile, margin, cpu), *_judge_periods(profile),
                *_judge_usb(profile, usb), *_judge_lipsync(profile, latency), *_judge_safety(profile)]
    return {'latency': latency, 'xrun_margin': margin, 'usb': usb}, findings


def audit_profile(profile, preset=None):
    """The report of one chain, as plain JSON. ``status`` is the worst severity, and ``ok`` that nothing failed."""
    profile = make_profile(profile)
    if preset is not None:                  # it goes into a comment of the YAML, which a line break would end
        _text(preset, 'preset')
    parts, findings = _evaluate(profile)
    status = _worst(item.severity for item in findings)
    order = sorted((item for item in findings if item.recommendation), key=lambda item: item.severity != 'FAIL')
    return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_audit', 'applied': False, 'live_sound_changed': False,
            'ok': status != 'FAIL', 'status': status, 'preset': preset, 'inputs': profile.to_dict(), **parts,
            'cpu': cpu_estimate(profile), 'findings': [dataclasses.asdict(item) for item in findings],
            'recommendations': list(dict.fromkeys(item.recommendation for item in order)), 'safety_note': SAFETY_NOTE}


# ---- tuner ---------------------------------------------------------------------------------------
TUNER_CHUNKS = tuple(2 ** power for power in range(6, 14))
TUNER_PERIODS, TUNER_QUEUES = (2, 3, 4), (4, 3, 2, 1)
ENOUGH_MARGIN_MS = 15.0                     # more than this is not worth a longer delay
ADJUST_PERIOD_S, DEFAULT_ADJUST_PERIOD_S = 5.0, 10.0


def _tuner_rates(profile):
    """The stated rate, then lower ones, those of the same family first."""
    lower = [rate for rate in SAMPLE_RATES_HZ if rate < profile.samplerate]
    return [profile.samplerate, *sorted(lower, key=lambda rate: (profile.samplerate % rate != 0, -rate))]


def _tuner_resamplers(profile, rate, capture):
    """(names, best first; rate adjust) for a pair of rates."""
    independent = profile.clock_domains == 'independent'
    if independent and not profile.capture_clock_tunable:
        names = ['Balanced', 'Fast', 'VeryFast']
        if profile.resampler == 'Accurate':
            names.insert(0, 'Accurate')
    elif rate == capture:
        return ['None'], independent
    else:
        names = ['Synchronous', 'Balanced', 'Fast']
    if profile.resampler in names:
        names = names[names.index(profile.resampler):]
    return names, independent


def _tuner_candidates(profile, rate):
    capture = rate if profile.capture_samplerate == profile.samplerate else profile.capture_samplerate
    names, adjust = _tuner_resamplers(profile, rate, capture)
    for rank, name in enumerate(names):
        for chunk in TUNER_CHUNKS:
            for periods in TUNER_PERIODS:
                for queue in TUNER_QUEUES:
                    yield rank, dataclasses.replace(
                        profile, samplerate=rate, capture_samplerate=capture, resampler=name, chunksize=chunk,
                        queuelimit=queue, target_level=chunk * (min(2, queue) if adjust else 1),
                        enable_rate_adjust=adjust,
                        adjust_period=ADJUST_PERIOD_S if adjust else DEFAULT_ADJUST_PERIOD_S,
                        capture_period_frames=_next_power_of_two(chunk * capture / rate), capture_periods=2,
                        playback_period_frames=chunk, playback_periods=periods)


def _tuner_score(rank, profile):
    parts, findings = _evaluate(profile)
    levels = [item.severity for item in findings]
    return (levels.count('FAIL'), levels.count('WARN'), rank,
            -min(parts['xrun_margin']['margin_ms'], ENOUGH_MARGIN_MS), -profile.queuelimit,
            parts['latency']['total_ms'], profile.chunksize)


def devices_settings(profile):
    """The settings that the tuner chooses in the ``devices`` section of CamillaDSP."""
    found = {'samplerate': profile.samplerate, 'chunksize': profile.chunksize, 'queuelimit': profile.queuelimit,
             'target_level': profile.target_level, 'adjust_period': profile.adjust_period,
             'enable_rate_adjust': profile.enable_rate_adjust,
             'resampler': copy.deepcopy(RESAMPLERS[profile.resampler][0])}
    if found['resampler']:
        found['capture_samplerate'] = profile.capture_samplerate
    return found


def _alsa_settings(profile):
    return {name: getattr(profile, name) for name in ('capture_period_frames', 'capture_periods',
                                                      'playback_period_frames', 'playback_periods')}


def tuned_profile(profile):
    """The profile with the best clock and buffer settings. Everything that is a matter of safety stays as it is.

    The fewest failures win, then the stated samplerate, the fewest warnings, the best resampler, the xrun margin up to
    15 ms, the longest queue and at last the lowest latency. A lower samplerate is only taken if the stated one fails.
    """
    profile = make_profile(profile)
    unavoidable = sum(item.severity == 'FAIL' for item in _judge_safety(profile))
    best = None
    for rate in _tuner_rates(profile):
        for rank, candidate in _tuner_candidates(profile, rate):
            score = _tuner_score(rank, candidate)
            # The rate counts right after the failures, so an equal number of them keeps the higher rate.
            if best is None or score[0] < best[0][0] or best[1].samplerate == rate and score < best[0]:
                best = score, candidate
        if best[0][0] == unavoidable:
            break
    return best[1]


def tune_profile(profile, preset=None):
    """Recommended settings with the audit of the chain before and after, as plain JSON."""
    profile = make_profile(profile)
    tuned = tuned_profile(profile)
    before, after = audit_profile(profile, preset), audit_profile(tuned, preset)
    old, new = (({**devices_settings(item), 'capture_samplerate': item.capture_samplerate, **_alsa_settings(item)})
                for item in (profile, tuned))
    return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_tune', 'applied': False, 'live_sound_changed': False,
            'ok': after['ok'], 'status': after['status'], 'status_before': before['status'], 'preset': preset,
            'latency_budget_ms': profile.latency_budget_ms, 'devices': devices_settings(tuned),
            'alsa': _alsa_settings(tuned),
            'changes': [{'field': name, 'from': old[name], 'to': new[name]} for name in new if old[name] != new[name]],
            'total_ms_before': before['latency']['total_ms'], 'total_ms': after['latency']['total_ms'],
            'margin_ms_before': before['xrun_margin']['margin_ms'], 'margin_ms': after['xrun_margin']['margin_ms'],
            'findings': after['findings'], 'recommendations': after['recommendations'],
            'tuned_profile': tuned.to_dict(), 'safety_note': SAFETY_NOTE}


# ---- CamillaDSP configuration --------------------------------------------------------------------
def camilladsp_config(profile):
    """The CamillaDSP configuration of a chain as a dict. The names of the devices are placeholders.

    A chain that breaks a safety bound is refused with the code ``unsafe_profile``.
    """
    profile = make_profile(profile)
    for item in _judge_safety(profile):
        if item.severity == 'FAIL':
            raise DacClockBufferError(f'{item.code}: {item.message}', 'unsafe_profile')
    outputs, spare = profile.outputs(), range(len(profile.outputs()), profile.playback_channels)
    settings = devices_settings(profile)
    device = {'type': 'Alsa', 'format': FORMATS[profile.bit_depth]}
    filters, pipeline = {}, []
    for index, item in enumerate(profile.eq_filters):
        filters[f'eq_{index + 1}'] = {'type': 'Biquad', 'parameters': {
            'type': item.type, 'freq': item.freq_hz, 'q': item.q, 'gain': item.gain_db}}
    if filters:
        pipeline.append({'type': 'Filter', 'channels': list(range(min(2, profile.capture_channels))),
                         'names': list(filters)})
    inputs = {'L': 0, 'R': min(1, profile.capture_channels - 1)}
    mapping = [{'dest': index, 'sources': [
        {'channel': channel, 'gain': 0.0 if len(sources) == 1 or profile.capture_channels == 1 else MONO_GAIN_DB}
        for channel in dict.fromkeys(inputs[side] for side in sources)]}
        for index, (_, sources, _) in enumerate(outputs)]
    pipeline.append({'type': 'Mixer', 'name': 'route'})
    chains = [[] for _ in outputs]
    for index, (_, _, role) in enumerate(outputs):
        if role != 'full':
            name, kind = f'crossover_{role}pass', 'Highpass' if role == 'high' else 'Lowpass'
            filters[name] = {'type': 'BiquadCombo', 'parameters': {
                'type': f'LinkwitzRiley{kind}', 'freq': profile.crossover_hz, 'order': 4}}
            chains[index].append(name)
    for index, value in enumerate(profile.output_delays_ms):
        if value:
            filters[f'delay_{outputs[index][0]}'] = {'type': 'Delay', 'parameters': {
                'delay': value, 'unit': 'ms', 'subsample': False}}
            chains[index].append(f'delay_{outputs[index][0]}')
    pipeline += [{'type': 'Filter', 'channels': [index], 'names': names} for index, names in enumerate(chains) if names]
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': profile.limiter_dbfs, 'soft_clip': False}}
    pipeline.append({'type': 'Filter', 'channels': list(range(profile.playback_channels)),
                     'names': ['output_limiter']})
    return {'devices': {**settings, 'volume_limit': 0.0,
                        'capture': {**device, 'channels': profile.capture_channels, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'channels': profile.playback_channels,
                                     'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters,
            'mixers': {'route': {'channels': {'in': profile.capture_channels, 'out': profile.playback_channels},
                                 'labels': [*(label for label, _, _ in outputs),
                                            *(f'unused_{index}' for index in spare)],
                                 'mapping': mapping}},
            'pipeline': pipeline}


_PLAIN = re.compile(r'[A-Za-z][A-Za-z0-9_]*')
_YAML_WORDS = {'null', 'true', 'false', 'yes', 'no', 'on', 'off', 'y', 'n', 'nan', 'inf', 'none'}


def _scalar(value):
    if type(value) is str and _PLAIN.fullmatch(value) and value.lower() not in _YAML_WORDS:
        return value
    text = json.dumps(value, allow_nan=False)       # JSON scalars and quoted texts are YAML too
    if type(value) is float and '.' not in text:    # but YAML 1.1 reads 1e-05 as a text and 1.0e-05 as a number
        text = text.replace('e', '.0e')
    return text


def _yaml_lines(value, indent=0):
    pad = '  ' * indent
    pairs = value.items() if isinstance(value, dict) else ((None, item) for item in value)
    for key, item in pairs:
        head = f'{pad}- ' if key is None else f'{pad}{_scalar(key)}:'
        if isinstance(item, dict) and item:
            lines = [*_yaml_lines(item, indent + 1)]
            if key is None:                 # the first field goes behind the dash
                yield head + lines[0].lstrip()
                yield from lines[1:]
            else:
                yield head
                yield from lines
        elif isinstance(item, list) and any(isinstance(part, (dict, list)) for part in item):
            yield head
            yield from _yaml_lines(item, indent + 1)
        else:
            text = ('[' + ', '.join(map(_scalar, item)) + ']' if isinstance(item, list)
                    else '{}' if item == {} else _scalar(item))
            yield f'{head} {text}' if key is not None else head + text


def render_yaml(config):
    """A configuration of dicts, lists and scalars as YAML, in the order of its keys."""
    return '\n'.join(_yaml_lines(config)) + '\n'


def _yaml_header(profile, preset, tuned):
    alsa = _alsa_settings(profile)
    lines = ['CamillaDSP configuration' + (f' for {preset}' if preset else '') + (', tuned' if tuned else '')
             + '. Not applied: check it before you load it.',
             'Replace both device placeholders. Turn the amplifiers down for the first start.',
             f'ALSA periods in this calculation: capture {alsa["capture_periods"]} x {alsa["capture_period_frames"]}, '
             f'playback {alsa["playback_periods"]} x {alsa["playback_period_frames"]} frames.',
             'CamillaDSP chooses its ALSA periods itself: compare hw_params and audit again.',
             'The service needs Restart=no and no fallback output: losing the DAC stops playback.',
             f'Play cap: {profile.play_cap_min:g} minutes, kept outside of CamillaDSP.']
    if profile.fir_taps:
        lines.append(f'NOT INCLUDED: the FIR filter of {profile.fir_taps} taps, whose coefficients are not known here.')
    return ''.join(f'# {line}\n' for line in lines)


def emit_yaml(profile, preset=None, tuned=False):
    """A report with the ``config`` and its ``yaml``. Both are None if the audit or ``dsp_linter`` finds a failure."""
    profile = make_profile(profile)
    if tuned:
        profile = tuned_profile(profile)
    audit = audit_profile(profile, preset)
    config = verdict = None
    reasons = [f"{item['code']}: {item['message']}" for item in audit['findings'] if item['severity'] == 'FAIL']
    if not reasons:
        config, options = camilladsp_config(profile), {}
        if profile.layout == 'biamp':
            options = {'speaker_mode': 'biamp', 'tweeter_channels': ['tweeter_left', 'tweeter_right']}
        lint = dsp_linter.lint_dsp_config(config, **options)
        verdict, reasons = lint['verdict'], [f'DSP_LINT_FAILED: {text}' for text in lint['violations']]
    good = not reasons
    return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_yaml', 'applied': False, 'live_sound_changed': False,
            'ok': good, 'status': audit['status'] if good else 'FAIL', 'preset': preset, 'tuned': tuned,
            'dsp_linter_verdict': verdict, 'refused_because': reasons, 'config': config if good else None,
            'yaml': _yaml_header(profile, preset, tuned) + render_yaml(config) if good else None,
            'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
_ROOM_CUT = {'type': 'Peaking', 'freq_hz': 63.0, 'q': 4.0, 'gain_db': -4.0}
_TREBLE_CUT = {'type': 'Highshelf', 'freq_hz': 6000.0, 'q': 0.7, 'gain_db': -1.5}


def _preset(description, chunk, capture, playback, **values):
    """``capture`` and ``playback`` are (periods, frames)."""
    return {'description': description, 'chunksize': chunk, 'capture_periods': capture[0],
            'capture_period_frames': capture[1], 'playback_periods': playback[0], 'playback_period_frames': playback[1],
            'limiter_dbfs': -1.0, 'play_cap_min': 240.0, 'restart_policy': 'no', 'fallback_output': 'none', **values}


# ILLUSTRATIVE channel counts and formats: state those of your own device.
PRESETS = {
    'umc1820_2_1_48k': _preset(
        '2.1 on a UMC1820 at 48 kHz, line input and output on the same interface', 1024, (2, 1024), (3, 1024),
        host_cpu='rpi4', usb_mode='usb2_high_speed', samplerate=48000, capture_channels=18, playback_channels=20,
        bit_depth=32, layout='2.1', crossover_hz=80.0, eq_filters=[_ROOM_CUT], output_delays_ms=[2.5, 2.5, 0.0]),
    'umc1820_biamp_96k': _preset(
        'active two-way speakers on a UMC1820 at 96 kHz', 2048, (2, 2048), (4, 1024),
        host_cpu='rpi5', usb_mode='usb2_high_speed', samplerate=96000, capture_channels=8, playback_channels=8,
        bit_depth=32, layout='biamp', crossover_hz=2000.0, eq_filters=[_ROOM_CUT], output_delays_ms=[0.0, 0.0, .1, .1]),
    'motu_ultralite_mk5_8ch': _preset(
        'four stereo pairs on a MOTU UltraLite mk5 at 96 kHz', 1024, (2, 1024), (3, 1024),
        host_cpu='n100', usb_mode='usb2_high_speed', samplerate=96000, capture_channels=8, playback_channels=8,
        bit_depth=24, layout='stereo_pairs', eq_filters=[_TREBLE_CUT]),
    'focusrite_18i20_workshop': _preset(
        'workshop 2.1 on a Focusrite 18i20 at 48 kHz, played through the ALSA loopback', 1024, (2, 1024), (4, 512),
        host_cpu='x86_desktop', usb_mode='usb2_high_speed', samplerate=48000, capture_channels=2, playback_channels=20,
        bit_depth=32, capture_on_usb=False, clock_domains='independent', capture_clock_tunable=True,
        enable_rate_adjust=True, adjust_period=5.0, target_level=2048, layout='2.1', crossover_hz=90.0,
        eq_filters=[_ROOM_CUT, _TREBLE_CUT]),
    'rpi4_usb1_stereo_48k': _preset(
        'stereo on a USB 1.1 sound card at a Raspberry Pi 4', 1024, (2, 1024), (3, 1024),
        host_cpu='rpi4', usb_mode='usb1_full_speed', samplerate=48000, capture_channels=2, playback_channels=2,
        bit_depth=24, eq_filters=[_ROOM_CUT]),
    'rpi3_spdif_44k1_to_48k': _preset(
        'S/PDIF input with a clock of its own at 44.1 kHz, resampled to 48 kHz on a Raspberry Pi 3', 1024, (3, 512),
        (3, 1024), host_cpu='rpi3', usb_mode='usb2_high_speed', samplerate=48000, capture_samplerate=44100,
        capture_channels=2, playback_channels=2, bit_depth=24, clock_domains='independent', enable_rate_adjust=True,
        adjust_period=5.0, target_level=2048, resampler='Balanced'),
    'n100_low_latency_tv': _preset(
        'TV sound with a budget of 45 ms, optical input with a clock of its own', 256, (3, 128), (3, 256),
        host_cpu='n100', usb_mode='usb2_high_speed', samplerate=48000, capture_channels=2, playback_channels=2,
        bit_depth=24, clock_domains='independent', enable_rate_adjust=True, adjust_period=5.0, queuelimit=1,
        target_level=256, resampler='Fast', latency_budget_ms=45.0),
    'usb1_bandwidth_overload_fail': _preset(
        'UNSAFE example: 2 in and 8 out with 24 bits over USB 1.1', 1024, (2, 1024), (3, 1024),
        host_cpu='rpi4', usb_mode='usb1_full_speed', samplerate=48000, capture_channels=2, playback_channels=8,
        bit_depth=24, layout='stereo_pairs'),
    'unsafe_fallback_fail': _preset(
        'UNSAFE example: a service that restarts on the HDMI output when the DAC is unplugged', 1024, (2, 1024),
        (3, 1024), host_cpu='rpi4', usb_mode='usb2_high_speed', samplerate=48000, capture_channels=2,
        playback_channels=4, bit_depth=24, layout='2.1', crossover_hz=80.0, restart_policy='always',
        fallback_output='hdmi')}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_profile(name):
    """The Profile of a preset."""
    return make_profile(PRESETS[_choice(name, 'preset', PRESETS)])


# ---- input ---------------------------------------------------------------------------------------
def _too_deep(text):
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            quoted, escaped = escaped or char != '"', not escaped and char == '\\'
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif char in ']}':
            depth -= 1
    return False


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):            # the last one would win and could hide a safe value
        raise DacClockBufferError('input: an object has the same field twice', 'invalid_file')
    return found


def _no_constant(text):
    raise DacClockBufferError(f'input: {text} is not a finite number', 'invalid_file')


def parse_json(data):
    """The JSON value in some bytes: at most 256 KiB, 20 levels deep, without NaN, Infinity and repeated fields."""
    if len(data) > MAX_INPUT_BYTES:
        raise DacClockBufferError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    try:
        text = data.decode('utf-8')
        if _too_deep(text):                 # before the parser can recurse
            raise DacClockBufferError(f'input: nested deeper than {MAX_DEPTH} levels', 'invalid_file')
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except DacClockBufferError:
        raise
    except (ValueError, RecursionError):
        raise DacClockBufferError('input: not valid JSON', 'invalid_file') from None


def read_input(path):
    """The Profile in a JSON file of limited size, or on the standard input for ``-``."""
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise DacClockBufferError('input: not a regular file', 'file_unreadable')
                data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise DacClockBufferError(f'input: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    except DacClockBufferError:
        raise
    except (AttributeError, ValueError):    # no standard input, or a null byte in the path
        raise DacClockBufferError('input: cannot be read', 'file_unreadable') from None
    return make_profile(parse_json(data))


# ---- text ----------------------------------------------------------------------------------------
def _finding_lines(findings):
    return [f"  [{item['severity']}] {item['code']}: {item['message']}" for item in findings]


def _advice_lines(texts):
    return ['Recommendations:', *(f'  - {text}' for text in texts)] if texts else []


def _audit_text(report):
    inputs, latency, margin = report['inputs'], report['latency'], report['xrun_margin']
    usb, cpu = report['usb'], report['cpu']
    lines = [f"DAC clock and buffers: {report['status']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Chain     {inputs['host_cpu']}, {inputs['usb_mode']}, {inputs['capture_channels']} in at "
             f"{inputs['capture_samplerate']} Hz, {inputs['playback_channels']} out at {inputs['samplerate']} Hz, "
             f"{inputs['bit_depth']} bit",
             f"  Buffers   chunksize {inputs['chunksize']}, queuelimit {inputs['queuelimit']}, target_level "
             f"{inputs['target_level']}, resampler {inputs['resampler']}",
             '  Stage                       ms      samples']
    lines += [f"  {item['stage']:<20} {item['ms']:>9.3f} {item['samples']:>12.1f}" for item in latency['stages']]
    lines += [f"  {'total, buffers full':<20} {latency['total_ms']:>9.3f} {latency['total_samples']:>12.1f}",
              f"  {'steady state':<20} {latency['steady_state_ms']:>9.3f}",
              f"  Margin    {margin['margin_ms']:.2f} ms before an xrun, {margin['wanted_ms']:g} ms wanted",
              f"  USB       {usb['payload_mbps']:.3f} of {usb['usable_mbps']:g} Mbit/s usable "
              f"({usb['used_pct']:.1f} %)",
              f"  CPU       {cpu['headroom_pct']:.1f} % headroom (estimate); "
              + ', '.join(f'{rate}: {value:.0f} %' for rate, value in cpu['headroom_pct_by_rate'].items()),
              'Checks:', *_finding_lines(report['findings']), *_advice_lines(report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _tune_text(report):
    alsa = report['alsa']
    lines = [f"Tuned settings: {report['status']}" + (f" ({report['preset']})" if report['preset'] else '')
             + f", before {report['status_before']}", 'devices:',
             *('  ' + line for line in _yaml_lines(report['devices'])),
             f"ALSA periods: capture {alsa['capture_periods']} x {alsa['capture_period_frames']}, playback "
             f"{alsa['playback_periods']} x {alsa['playback_period_frames']} frames",
             f"Latency: {report['total_ms_before']:.2f} -> {report['total_ms']:.2f} ms; xrun margin: "
             f"{report['margin_ms_before']:.2f} -> {report['margin_ms']:.2f} ms",
             'Changes: ' + (', '.join(item['field'] for item in report['changes']) or 'none'),
             'Checks:', *_finding_lines(report['findings']), *_advice_lines(report['recommendations'])]
    return '\n'.join([*lines, report['safety_note']])


def _yaml_text(report):
    if report['ok']:
        return report['yaml'].rstrip('\n')
    # Only comments: a file that this was written to has no configuration that could be loaded.
    return '\n'.join(['# REFUSED: no configuration was written.', *(f'# {text}' for text in report['refused_because'])])


def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<30} {values['description']}" for name, values in PRESETS.items())])


# ---- command line --------------------------------------------------------------------------------
def _silence(stream):
    sink = os.open(os.devnull, os.O_WRONLY)         # for the flush of the interpreter at its end
    os.dup2(sink, stream.fileno())
    os.close(sink)


def _emit(text):
    """Print a text, and say whether somebody read it. If the reader, like head, has stopped, that is no error, and
    the verdict still counts. A report that cannot be written, as on a full disk, ends with the exit status 2."""
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        _silence(sys.stdout)
        return False
    except OSError as error:
        _silence(sys.stdout)
        _complain(f'output: {error.strerror or "cannot be written"}')
        sys.exit(2)
    return True


def _complain(message):
    if sys.stderr is None:                          # closed, and print would take stdout instead
        return
    try:
        print(f'error: {message}', file=sys.stderr, flush=True)
    except OSError:                                 # a broken pipe or a full disk
        _silence(sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(' '.join(message.split()))
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.dac_clock_buffer_engine', allow_abbrev=False,
                     description='Verify clocks, buffers, latency and USB bandwidth of a CamillaDSP chain. Read-only.',
                     epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values, input or '
                            'arguments.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, text in (('audit', 'judge a chain'), ('tune', 'recommend devices settings without glitches'),
                       ('emit-yaml', 'write a whole CamillaDSP configuration'), ('presets', 'list the presets')):
        command = commands.add_parser(name, help=text, description=text.capitalize() + '.', allow_abbrev=False)
        if name != 'presets':
            which = command.add_mutually_exclusive_group(required=True)
            which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
            if name != 'emit-yaml':
                which.add_argument('--all', action='store_true', help='every preset')
            which.add_argument('--input', metavar='PATH', help='JSON file with a profile, or - for standard input')
        if name == 'tune':
            command.add_argument('--latency-budget-ms', type=float, metavar='MS',
                                 help='upper bound of the latency; replaces the one of the profile')
        if name == 'emit-yaml':
            command.add_argument('--tuned', action='store_true', help='with the settings of tune')
        command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _load(options):
    """[(name of the preset or None, Profile)] of the command line."""
    if getattr(options, 'all', False):
        found = [(name, preset_profile(name)) for name in PRESETS]
    elif options.preset is not None:
        found = [(options.preset, preset_profile(options.preset))]
    else:
        found = [(None, read_input(options.input))]
    budget = getattr(options, 'latency_budget_ms', None)
    if budget is None:
        return found
    return [(name, dataclasses.replace(profile, latency_budget_ms=budget)) for name, profile in found]


def _run(options):
    """(report, text) of a command."""
    if options.command == 'presets':
        return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_presets', 'ok': True,
                'presets': list_presets()}, _presets_text()
    if options.command == 'emit-yaml':
        (name, profile), = _load(options)
        report = emit_yaml(profile, name, options.tuned)
        return report, _yaml_text(report)
    action, show = (audit_profile, _audit_text) if options.command == 'audit' else (tune_profile, _tune_text)
    reports = [action(profile, name) for name, profile in _load(options)]
    if not options.all:
        return reports[0], show(reports[0])
    status = _worst(item['status'] for item in reports)
    summary = ['', 'Summary:', *(f"  {item['status']}  {item['preset']}" for item in reports)]
    return ({'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_{options.command}_set', 'applied': False,
             'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports},
            '\n\n'.join(map(show, reports)) + '\n'.join(['', *summary]))


def main(argv=None):
    """Run one command and print its report. 0 is pass or warn, 1 fail, 2 invalid values, input or arguments."""
    options = _parser().parse_args(argv)
    try:
        report, text = _run(options)
    except DacClockBufferError as error:
        if not options.json or _emit(json.dumps(error_payload(error), indent=2, allow_nan=False)):
            _complain(error.message)
        return 2
    _emit(json.dumps(report, indent=2, allow_nan=False) if options.json else text)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
