"""Measurement stimulus for the device worker: validation and rendering. Standard library only.

A *program* is a list of 1-4 segments. Each segment is a log sweep or a tone, placed at
``start_s`` on a subset of three logical channels (0 left, 1 right, 2 sub):

    {'kind': 'sweep'|'tone', 'start_s': s, 'f1': Hz, 'f2': Hz|None, 'seconds': s,
     'level_dbfs': dBFS peak, 'channels': [0, 1, 2]}

Clients send only these numbers, never samples: the worker renders the signal itself, so
what reaches the DAC is bounded by ``validate_program`` and nothing else. The formulas and
fade constants equal ``ops_mcp/measure_math.py`` (which needs numpy and builds the
reference for deconvolution); ``tests/measurement_stimulus.py`` checks the parity.
"""
import array
import hashlib
import json
import math
import struct
import sys

RATE = 48000
CHANNELS = 3  # logical left, right, sub
SUB_CHANNEL = 2
MAX_SEGMENTS = 4
MAX_SECONDS = 45.0  # whole program, including gaps
MIN_SEGMENT_SECONDS = 0.1
FREQ_LIMITS = (10.0, 22000.0)
SUB_FREQ_MAX = 300.0  # any segment that reaches the sub stays at or below this
MIN_LEVEL_DBFS = -120.0
MAX_FRAME_BYTES = 4096  # the worker's public socket frame limit
SEGMENT_KEYS = frozenset({'kind', 'start_s', 'f1', 'f2', 'seconds', 'level_dbfs', 'channels'})
FADE_IN_S = 0.05
FADE_OUT_S = 0.01
TONE_FADE_S = 0.02
IDENTIFY_STARTS_S = (0.0, 0.7, 1.4)  # three bursts, easy to tell from any other sound
IDENTIFY_SECONDS = 0.4
CHUNK_FRAMES = 4096

SEGMENT_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': sorted(SEGMENT_KEYS), 'properties': {
    'kind': {'enum': ['sweep', 'tone']},
    'start_s': {'type': 'number', 'minimum': 0, 'maximum': MAX_SECONDS},
    'f1': {'type': 'number', 'minimum': FREQ_LIMITS[0], 'maximum': FREQ_LIMITS[1]},
    'f2': {'anyOf': [{'type': 'null'}, {'type': 'number', 'minimum': FREQ_LIMITS[0], 'maximum': FREQ_LIMITS[1]}]},
    'seconds': {'type': 'number', 'minimum': MIN_SEGMENT_SECONDS, 'maximum': MAX_SECONDS},
    'level_dbfs': {'type': 'number', 'minimum': MIN_LEVEL_DBFS, 'maximum': 0},
    'channels': {'type': 'array', 'minItems': 1, 'maxItems': CHANNELS, 'uniqueItems': True,
                 'items': {'type': 'integer', 'minimum': 0, 'maximum': CHANNELS - 1}}}}
PROGRAM_SCHEMA = {'type': 'array', 'minItems': 1, 'maxItems': MAX_SEGMENTS, 'items': SEGMENT_SCHEMA}


def _number(value, low, high, what):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{what} must be a number from {low:g} to {high:g}')
    return float(value)


def _frames(seconds, rate):
    return int(round(seconds * rate))


def validate_program(program, cap_dbfs, rate=RATE):
    """Return a normalised copy of ``program`` or raise ValueError. ``cap_dbfs`` is the
    highest peak level any segment may ask for (the caller's policy/approval cap)."""
    if type(cap_dbfs) not in (int, float) or not math.isfinite(cap_dbfs) or cap_dbfs > 0:
        raise ValueError('a finite level cap at or below 0 dBFS is required')
    if not isinstance(program, list) or not 1 <= len(program) <= MAX_SEGMENTS:
        raise ValueError(f'a program is a list of 1 to {MAX_SEGMENTS} segments')
    result, previous_end = [], 0
    for segment in program:
        if not isinstance(segment, dict) or set(segment) != SEGMENT_KEYS:
            raise ValueError('exact segment fields required: ' + ', '.join(sorted(SEGMENT_KEYS)))
        kind = segment['kind']
        if kind not in ('sweep', 'tone'):
            raise ValueError('segment kind must be sweep or tone')
        start = _number(segment['start_s'], 0, MAX_SECONDS, 'start_s')
        seconds = _number(segment['seconds'], MIN_SEGMENT_SECONDS, MAX_SECONDS, 'seconds')
        f1 = _number(segment['f1'], *FREQ_LIMITS, 'f1')
        if kind == 'sweep':
            f2 = _number(segment['f2'], *FREQ_LIMITS, 'f2')
            if f2 <= f1:
                raise ValueError('a sweep needs f2 above f1')
        elif segment['f2'] is not None:
            raise ValueError('a tone has f2 null')
        else:
            f2 = None
        level = _number(segment['level_dbfs'], MIN_LEVEL_DBFS, 0, 'level_dbfs')
        if level > cap_dbfs:
            raise ValueError(f'level {level:g} dBFS is above the allowed {cap_dbfs:g} dBFS')
        channels = segment['channels']
        if not isinstance(channels, list) or not channels or any(type(c) is not int for c in channels) \
                or sorted(set(channels)) != channels or not set(channels) <= set(range(CHANNELS)):
            raise ValueError('channels must be an ascending non-empty subset of [0, 1, 2]')
        if SUB_CHANNEL in channels and (f1 if f2 is None else f2) > SUB_FREQ_MAX:
            raise ValueError(f'a segment that includes the sub must stay at or below {SUB_FREQ_MAX:g} Hz')
        first, count = _frames(start, rate), _frames(seconds, rate)
        if first < previous_end:
            raise ValueError('segments must be in time order and must not overlap')
        previous_end = first + count
        result.append({'kind': kind, 'start_s': start, 'f1': f1, 'f2': f2, 'seconds': seconds,
                       'level_dbfs': level, 'channels': list(channels)})
    if previous_end > _frames(MAX_SECONDS, rate):
        raise ValueError(f'a program lasts at most {MAX_SECONDS:g} s')
    return result


def identify_program(freq_hz, level_dbfs, channel):
    """Three short tone bursts on one logical channel. Still goes through ``validate_program``."""
    return [{'kind': 'tone', 'start_s': start, 'f1': freq_hz, 'f2': None, 'seconds': IDENTIFY_SECONDS,
             'level_dbfs': level_dbfs, 'channels': [channel]} for start in IDENTIFY_STARTS_S]


def program_seconds(program, rate=RATE):
    return program_frames(program, rate) / rate


def program_frames(program, rate=RATE):
    return max(_frames(s['start_s'], rate) + _frames(s['seconds'], rate) for s in program)


def program_sha256(program):
    """Identity of a validated program (canonical JSON)."""
    return hashlib.sha256(json.dumps(program, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def uses_sub(program):
    return any(SUB_CHANNEL in segment['channels'] for segment in program)


def _amplitude(level_dbfs, bounded):
    amplitude = 10.0 ** (level_dbfs / 20.0)
    if bounded:
        # Largest float32 not above the amplitude: rounding a sample to float32 can then
        # never exceed the requested peak.
        bits = struct.unpack('<I', struct.pack('<f', amplitude))[0]
        single = struct.unpack('<f', struct.pack('<I', bits))[0]
        if single > amplitude:  # positive float: the next lower one is the previous bit pattern
            single = struct.unpack('<f', struct.pack('<I', bits - 1))[0]
        amplitude = single
    return amplitude


def _sweep(f1, f2, seconds, rate, level_dbfs, first=0, last=None, bounded=False):
    n = _frames(seconds, rate)
    last = n if last is None else min(last, n)
    constant = seconds / math.log(f2 / f1)
    scale = 2.0 * math.pi * f1 * constant
    amplitude = _amplitude(level_dbfs, bounded)
    fade_in = max(2, int(min(FADE_IN_S, seconds / 10.0) * rate))
    fade_out = max(2, int(min(FADE_OUT_S, seconds / 20.0) * rate))
    out = array.array('d', bytes(8 * max(0, last - first)))
    sin, exp, cos, pi = math.sin, math.exp, math.cos, math.pi
    for index in range(first, last):
        value = sin(scale * (exp(index / rate / constant) - 1.0))
        if index < fade_in:
            value *= 0.5 - 0.5 * cos(pi * index / fade_in)
        if index >= n - fade_out:
            value *= 0.5 + 0.5 * cos(pi * (index - (n - fade_out)) / fade_out)
        out[index - first] = value * amplitude
    return out


def _tone(freq, seconds, rate, level_dbfs, first=0, last=None, bounded=False):
    n = _frames(seconds, rate)
    last = n if last is None else min(last, n)
    amplitude = _amplitude(level_dbfs, bounded)
    fade = max(2, int(TONE_FADE_S * rate))
    step = 2.0 * math.pi * freq
    out = array.array('d', bytes(8 * max(0, last - first)))
    sin, cos, pi = math.sin, math.cos, math.pi
    for index in range(first, last):
        value = sin(step * index / rate)
        if index < fade:
            value *= 0.5 - 0.5 * cos(pi * index / fade)
        if index >= n - fade:
            # measure_math applies the fade-in ramp reversed, so the last sample is ramp[0] = 0.
            value *= 0.5 - 0.5 * cos(pi * (n - 1 - index) / fade)
        out[index - first] = value * amplitude
    return out


def log_sweep(f1, f2, seconds, rate, level_dbfs):
    """Exponential sine sweep f1..f2 with short raised-cosine fades; peak = level_dbfs."""
    return _sweep(f1, f2, seconds, rate, level_dbfs)


def tone(freq, seconds, rate, level_dbfs):
    return _tone(freq, seconds, rate, level_dbfs)


def silence(frames):
    """``frames`` frames of 3-channel float32 silence."""
    return bytes(4 * CHANNELS * frames)


def render(program, rate=RATE, chunk_frames=CHUNK_FRAMES):
    """Yield the program as interleaved 3-channel little-endian float32 chunks (bytes).

    ``program`` must come from ``validate_program``. Gaps and unused channels are exact zeros.
    """
    total = program_frames(program, rate)
    placed = [(_frames(s['start_s'], rate), _frames(s['seconds'], rate), s) for s in program]
    for start in range(0, total, chunk_frames):
        stop = min(start + chunk_frames, total)
        chunk = array.array('f', bytes(4 * CHANNELS * (stop - start)))
        for first, count, segment in placed:
            low, high = max(start, first), min(stop, first + count)
            if low >= high:
                continue
            if segment['kind'] == 'sweep':
                mono = _sweep(segment['f1'], segment['f2'], segment['seconds'], rate, segment['level_dbfs'],
                              low - first, high - first, bounded=True)
            else:
                mono = _tone(segment['f1'], segment['seconds'], rate, segment['level_dbfs'],
                             low - first, high - first, bounded=True)
            single = array.array('f', mono)
            for channel in segment['channels']:
                chunk[(low - start) * CHANNELS + channel:(high - start) * CHANNELS:CHANNELS] = single
        if sys.byteorder != 'little':
            chunk.byteswap()
        yield chunk.tobytes()
