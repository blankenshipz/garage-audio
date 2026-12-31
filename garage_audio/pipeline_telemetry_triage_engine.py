"""Fault triage of a window of audio-pipeline telemetry, with a cut-only recovery configuration (stdlib only).

``analyze`` takes a list of snapshots of a running CamillaDSP pipeline and runs seven detectors over it: terminal
security or DAC fault, the 4-hour play cap, a silent stream, clipping, buffer starvation, CPU load and clock drift. Each
gives one finding, OK, WARN, CRITICAL or TERMINAL_STOP; the overall severity is the highest. ``emit_camilladsp_yaml``
writes a recovery configuration for a 2.1 system: a trim of 0 dB or lower, a safe chunksize and target level, and a
limiter at the end of every output. The emitted text is parsed again and checked by dsp_linter.

Counters (``xrun_count``, ``clipped_samples``) are cumulative. A counter that goes down was reset by a restart: its new
value counts as events since then, and the window is not refused. The value in the first snapshot is the baseline.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import copy
import dataclasses
import json
import math
import os
import re
import stat
import sys

from .agent_policy_engine import LIMITER_DBFS, PLAY_CAP_MIN
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
SEVERITIES = ('OK', 'WARN', 'CRITICAL', 'TERMINAL_STOP')
OK, WARN, CRITICAL, TERMINAL_STOP = SEVERITIES
STATES = ('Running', 'Paused', 'Inactive', 'Starting', 'Stalled')   # those of CamillaDSP

# ---- detector limits (shown by ``thresholds``)
PLAY_WARN_MIN = 225.0
SILENCE_DBFS = -90.0                        # at or below: digital silence
CAPTURE_ALIVE_DBFS = -60.0                  # above: the capture side carries music
SILENT_RUN = 3                              # this many snapshots in a row, so a gap between tracks is no fault
HEADROOM_DB = 1.5                           # peak headroom below the limiter that the trim restores
TRIM_STEP_DB = 0.1                          # always rounded towards more cut
SLAM_DB = 3.0                               # a peak this far above the limiter is critical without clipped samples
BUFFER_LOW_SHARE = 0.25                     # of the chunksize
BUFFER_STATES = ('Running', 'Stalled')      # an empty buffer is normal in every other state
CHUNKSIZE_CAP = 16384
TARGET_CHUNKS = 2                           # recommended target_level, in chunks
TARGET_CHUNKS_MAX = 4
CPU_WARN_PCT, CPU_CRITICAL_PCT = 75.0, 90.0
RATE_OFFSET_WARN, RATE_OFFSET_CRITICAL = 0.002, 0.01
RATE_SWING_WARN, RATE_SWING_CRITICAL = 0.0015, 0.005
RATE_TOLERANCE = 1e-9                       # 1.002 - 1.0 is a little above 0.002 in binary

# ---- input limits
MAX_INPUT_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOTS = 10_000
MAX_CHUNKSIZE = 65536
SAMPLERATE_HZ = (8000, 384_000)
LEVEL_DBFS = (-1000.0, 60.0)                # CamillaDSP reports -1000 dB for digital silence
RECOVERY_GAIN_DB = (-60.0, 0.0)
MAX_COUNT = 2 ** 53
DEFAULT_LIMITER_DBFS, DEFAULT_SAMPLERATE_HZ = -1.0, 48000

# ---- recovery configuration
CROSSOVER_HZ = 80.0
MONO_LEG_DB = -6.0206                       # two legs add up to 0 dB
OUTPUTS = ('left', 'right', 'sub')

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _.()-]{0,63}')


class TriageError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(TriageError):
    """The input asks for something that a safety rule forbids."""

    def __init__(self, message):
        super().__init__(f'unsafe request refused: {message}', 'unsafe_request')


# ---- input ---------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Snapshot:
    timestamp_s: float
    state: str
    buffer_level: float
    chunksize: int
    target_level: int
    clipped_samples: int
    processing_load_pct: float
    capture_rate_hz: float
    playback_rate_hz: float
    rate_adjust: float
    capture_rms_dbfs: float
    playback_rms_dbfs: float
    playback_peak_dbfs: float
    xrun_count: int
    dac_present: bool
    source_connected: bool
    source_playing: bool
    security_pin_ok: bool
    elapsed_play_minutes: float


@dataclasses.dataclass(frozen=True)
class Window:
    name: str
    snapshots: tuple
    limiter_threshold_dbfs: float
    samplerate: int
    recovery_gain_db: object                # None if it was not given


SNAPSHOT_FIELDS = tuple(field.name for field in dataclasses.fields(Snapshot))
_NUMBERS = {
    'timestamp_s': (0.0, 1e12), 'buffer_level': (0.0, 1e9), 'processing_load_pct': (0.0, 10_000.0),
    'capture_rate_hz': (0.0, 1e6), 'playback_rate_hz': (0.0, 1e6), 'rate_adjust': (0.0, 10.0),
    'capture_rms_dbfs': LEVEL_DBFS, 'playback_rms_dbfs': LEVEL_DBFS, 'playback_peak_dbfs': LEVEL_DBFS,
    'elapsed_play_minutes': (0.0, 1e6)}
_COUNTS = {'clipped_samples': (0, MAX_COUNT), 'xrun_count': (0, MAX_COUNT)}
_FLAGS = ('dac_present', 'source_connected', 'source_playing', 'security_pin_ok')
_SIZES = {'chunksize': (1, MAX_CHUNKSIZE), 'target_level': (1, MAX_CHUNKSIZE * 16)}
_UNSAFE_FLAGS = {
    'override_play_cap': f'the play cap of {PLAY_CAP_MIN:g} minutes cannot be overridden',
    'bypass_security_pin': 'a failed security pin check cannot be bypassed'}
WINDOW_FIELDS = ('name', 'limiter_threshold_dbfs', 'samplerate', 'current_chunksize', 'current_target_level',
                 'recovery_gain_db', *_UNSAFE_FLAGS, 'snapshots')


def _number(value, field, limits):
    try:
        if type(value) not in (int, float) or not math.isfinite(value):     # a bool is not a number
            raise TriageError(f'{field}: must be a finite number')
        number = float(value) + 0.0         # no -0.0
    except OverflowError:
        raise TriageError(f'{field}: must be a finite number') from None
    if not limits[0] <= number <= limits[1]:
        raise TriageError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return number


def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise TriageError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise TriageError(f'{field}: must be true or false')
    return value


def _object(value, field, allowed):
    if not isinstance(value, dict):
        raise TriageError(f'{field}: must be an object')
    if any(key not in allowed for key in value):
        raise TriageError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    return value


def _parse_snapshot(value, index, defaults):
    label = f'snapshots[{index}]'
    _object(value, label, SNAPSHOT_FIELDS)
    found = {}
    for key in SNAPSHOT_FIELDS:
        field = f'{label}.{key}'
        if key in value:
            item = value[key]
        elif defaults.get(key) is not None:
            item = defaults[key]
        elif key == 'target_level':
            item = found['chunksize']       # the default of CamillaDSP
        else:
            hint = ' (or give current_chunksize for the window)' if key == 'chunksize' else ''
            raise TriageError(f'{field}: is missing{hint}', 'missing_field')
        if key in _NUMBERS:
            found[key] = _number(item, field, _NUMBERS[key])
        elif key in _COUNTS:
            found[key] = _whole(item, field, _COUNTS[key])
        elif key in _SIZES:
            found[key] = _whole(item, field, _SIZES[key])
        elif key in _FLAGS:
            found[key] = _flag(item, field)
        elif isinstance(item, str) and item in STATES:
            found[key] = item
        else:
            raise TriageError(f"{field}: must be one of {', '.join(STATES)}")
    return Snapshot(**found)


def parse_window(value):
    """The checked ``Window`` of a dict or of a preset by its name. A Window is returned as it is."""
    if isinstance(value, Window):
        return value
    if isinstance(value, str):
        value = preset_window(value)
    _object(value, 'window', WINDOW_FIELDS)
    for key, text in _UNSAFE_FLAGS.items():
        if _flag(value.get(key, False), key):
            raise UnsafeRequestError(f'{key}: {text}.')
    name = value.get('name', 'window')
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise TriageError('name: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or digit')
    limiter = _number(value.get('limiter_threshold_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_threshold_dbfs',
                      LIMITER_DBFS)
    samplerate = _whole(value.get('samplerate', DEFAULT_SAMPLERATE_HZ), 'samplerate', SAMPLERATE_HZ)
    gain = value.get('recovery_gain_db')
    if 'recovery_gain_db' in value:
        gain = _number(gain, 'recovery_gain_db', (-math.inf, math.inf))
        if gain > RECOVERY_GAIN_DB[1]:
            raise UnsafeRequestError(f'recovery_gain_db: {gain:+g} dB is a boost; recovery only cuts (0 dB or lower).')
        _number(gain, 'recovery_gain_db', RECOVERY_GAIN_DB)
    defaults = {key: _whole(value[f'current_{key}'], f'current_{key}', limits)
                for key, limits in _SIZES.items() if f'current_{key}' in value}
    rows = value.get('snapshots')
    if 'snapshots' not in value:
        raise TriageError('snapshots: is missing', 'missing_field')
    if not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= MAX_SNAPSHOTS:
        raise TriageError(f'snapshots: must be a list of 1 to {MAX_SNAPSHOTS} snapshots')
    snapshots = tuple(_parse_snapshot(row, index, defaults) for index, row in enumerate(rows))
    for index in range(1, len(snapshots)):
        if snapshots[index].timestamp_s <= snapshots[index - 1].timestamp_s:
            raise TriageError(f'snapshots[{index}].timestamp_s: must be later than the one before',
                              'non_monotonic_time')
    return Window(name, snapshots, limiter, samplerate, gain)


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise TriageError('input: a JSON object has the same key twice', 'duplicate_key')
    return found


def _no_constant(text):
    raise TriageError(f'input: {text} is not a JSON number', 'invalid_file')


def parse_json(text):
    """The checked window in a JSON text; repeated keys, NaN and infinities are refused."""
    try:
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except TriageError:
        raise
    except (ValueError, RecursionError):
        raise TriageError('input: not valid JSON', 'invalid_file') from None
    if not isinstance(value, dict):         # a text would be taken for the name of a preset
        raise TriageError('input: must be a JSON object', 'invalid_file')
    return parse_window(value)


def load_window_file(path):
    """The checked window in a regular JSON file."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise TriageError('input: not a regular file', 'file_unreadable')
            data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise TriageError(f"input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except ValueError as error:             # a null byte in the path
        if isinstance(error, TriageError):
            raise
        raise TriageError('input: not a usable path', 'invalid_file') from None
    if len(data) > MAX_INPUT_BYTES:
        raise TriageError(f'input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    return parse_json(data)


# ---- arithmetic ----------------------------------------------------------------------------------
def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


def highest_severity(severities):
    return max(severities, key=SEVERITIES.index, default=OK)


def counter_events(values):
    """(events, resets) of a cumulative counter. After a reset the new value counts as events since then."""
    events = resets = 0
    for before, after in zip(values, values[1:]):
        if after < before:
            resets += 1
            events += after
        else:
            events += after - before
    return events, resets


def cut_only_trim_db(max_peak_dbfs, limiter_threshold_dbfs):
    """The trim, 0 dB or lower, that puts the peak at least 1.5 dB below the limiter, rounded down to 0.1 dB."""
    exact = min(0.0, limiter_threshold_dbfs - HEADROOM_DB - max_peak_dbfs)
    return _tidy(math.floor(exact / TRIM_STEP_DB + 1e-6) * TRIM_STEP_DB, 1)


def next_safe_chunksize(current):
    """The lowest power of two that is at least twice ``current``, at most the cap. Never lower than ``current``."""
    _whole(current, 'chunksize', _SIZES['chunksize'])
    return max(current, min(CHUNKSIZE_CAP, 1 << (2 * current - 1).bit_length()))


def latency_ms(frames, samplerate):
    return frames * 1000 / samplerate


def latency_impact(before, after, samplerate):
    """Latency of two (chunksize, target_level) pairs in ms, and the difference."""
    def part(pair):
        return {'chunksize': pair[0], 'target_level': pair[1],
                'chunk_ms': _tidy(latency_ms(pair[0], samplerate), 3),
                'buffer_ms': _tidy(latency_ms(pair[1], samplerate), 3)}
    return {'before': part(before), 'after': part(after),
            'delta_chunk_ms': _tidy(latency_ms(after[0] - before[0], samplerate), 3),
            'delta_buffer_ms': _tidy(latency_ms(after[1] - before[1], samplerate), 3)}


# ---- detectors -----------------------------------------------------------------------------------
def _finding(detector, severity, summary, evidence, recommendations=()):
    return {'detector': detector, 'severity': severity, 'summary': summary, 'evidence': evidence,
            'recommendations': list(recommendations)}


def detect_terminal(window):
    pins = [item.timestamp_s for item in window.snapshots if not item.security_pin_ok]
    dacs = [item.timestamp_s for item in window.snapshots if not item.dac_present]
    evidence = {'security_pin_failures': len(pins), 'dac_missing': len(dacs),
                'first_failure_s': min(pins[:1] + dacs[:1], default=None)}
    if not pins and not dacs:
        return _finding('terminal_fault', OK, 'The security pin matches and the DAC is present.', evidence)
    causes = ['the security pin check failed'] * bool(pins) + ['the DAC is missing'] * bool(dacs)
    return _finding('terminal_fault', TERMINAL_STOP, f"Terminal fault: {' and '.join(causes)}.", evidence, [
        'Stop the audio service now and let it end with exit code 1. The systemd unit must have Restart=no: never '
        'restart it automatically.',
        'Let a person check the DAC, its cable and the pinned identity before anything is started again.'])


def detect_play_cap(window):
    longest = max(item.elapsed_play_minutes for item in window.snapshots)
    evidence = {'max_elapsed_play_minutes': _tidy(longest), 'cap_minutes': PLAY_CAP_MIN,
                'remaining_minutes': _tidy(max(0.0, PLAY_CAP_MIN - longest))}
    if longest >= PLAY_CAP_MIN:
        return _finding('play_cap', CRITICAL, f'The hard play cap of {PLAY_CAP_MIN:g} minutes is reached.', evidence, [
            f'Stop playback now. The {PLAY_CAP_MIN:g}-minute cap is mandatory and has no override; a person starts the '
            'next session.'])
    if longest >= PLAY_WARN_MIN:
        return _finding('play_cap', WARN, 'The play cap is close.', evidence, [
            f'Plan the end of the session: playback must stop at {PLAY_CAP_MIN:g} minutes.'])
    return _finding('play_cap', OK, 'The play time is below the cap.', evidence)


def _silent_run(snapshots):
    """The longest run of silent snapshots, the first of equal ones."""
    best, run = [], []
    for item in snapshots:
        if item.source_connected and item.source_playing and item.playback_rms_dbfs <= SILENCE_DBFS:
            run.append(item)
            if len(run) > len(best):
                best = list(run)
        else:
            run = []
    return best


_SILENCE = {
    'capture_silent': ('The source says it plays, but nothing arrives at the capture side.', [
        'Look before the DSP: the volume and mute of the Spotify or AirPlay source, the receiver process, and that it '
        'writes to the loopback that CamillaDSP captures. Changing DSP settings does not help.']),
    'dsp_muted_or_misrouted': ('Music arrives at the capture side, but the playback side is silent.', [
        'Look in the DSP: the mute and volume of CamillaDSP, the mixer mapping, and the channels of the pipeline. '
        'Do not raise a gain to find the sound: it can come back at full level.']),
    'indeterminate': ('The playback side is silent and the capture level does not say why.', [
        'Play a track that is known to be loud and take a new window; compare the capture level with '
        f'{SILENCE_DBFS:g} and {CAPTURE_ALIVE_DBFS:g} dBFS.'])}


def detect_silent_stream(window):
    run = _silent_run(window.snapshots)
    evidence = {'silent_run_snapshots': len(run), 'needed_snapshots': SILENT_RUN, 'root_cause': None}
    if run:
        captures = [item.capture_rms_dbfs for item in run]
        evidence.update(run_start_s=run[0].timestamp_s, run_end_s=run[-1].timestamp_s,
                        max_playback_rms_dbfs=_tidy(max(item.playback_rms_dbfs for item in run)),
                        min_capture_rms_dbfs=_tidy(min(captures)), max_capture_rms_dbfs=_tidy(max(captures)))
    if len(run) < SILENT_RUN:
        text = 'Silence was too short to be a fault.' if run else 'No silent playback while a source plays.'
        return _finding('silent_stream', OK, text, evidence)
    if max(captures) <= SILENCE_DBFS:
        cause = 'capture_silent'
    elif min(captures) > CAPTURE_ALIVE_DBFS:
        cause = 'dsp_muted_or_misrouted'
    else:
        cause = 'indeterminate'
    evidence['root_cause'] = cause
    return _finding('silent_stream', CRITICAL, _SILENCE[cause][0], evidence, _SILENCE[cause][1])


def detect_clipping(window):
    limiter = window.limiter_threshold_dbfs
    clipped, resets = counter_events([item.clipped_samples for item in window.snapshots])
    peak = max(item.playback_peak_dbfs for item in window.snapshots)
    evidence = {'clipped_samples_delta': clipped, 'counter_resets': resets, 'max_peak_dbfs': _tidy(peak),
                'limiter_threshold_dbfs': _tidy(limiter), 'peak_headroom_db': _tidy(limiter - peak), 'trim_db': 0.0}
    if not clipped and peak <= limiter:
        return _finding('clipping', OK, 'No clipped samples and no peak above the limiter.', evidence)
    trim = cut_only_trim_db(peak, limiter)
    evidence['trim_db'] = trim
    severity = CRITICAL if clipped or peak - limiter >= SLAM_DB else WARN
    if trim < 0:
        advice = [f'Cut the level before the limiter by {-trim:.1f} dB (trim {trim:.1f} dB). That puts the highest peak '
                  f'seen at least {HEADROOM_DB:g} dB below the limiter at {limiter:g} dBFS.']
    else:
        advice = ['No peak in the window explains the clipped samples, so no trim is calculated. Lower the source or '
                  'the gain before the DSP, and take snapshots more often.']
    return _finding('clipping', severity, f'{clipped} clipped samples, highest peak {peak:+.1f} dBFS.', evidence, [
        *advice, 'Never raise the limiter and never add gain to make up for the cut.'])


def _recommended_sizes(window, starved):
    """((chunksize, target_level) now, the same for the recovery)."""
    last = window.snapshots[-1]
    size = next_safe_chunksize(last.chunksize) if starved else last.chunksize
    lowest = size * (TARGET_CHUNKS if starved else 1)
    return ((last.chunksize, last.target_level),
            (size, min(max(last.target_level, lowest), size * TARGET_CHUNKS_MAX)))


def detect_starvation(window):
    xruns, resets = counter_events([item.xrun_count for item in window.snapshots])
    active = [item for item in window.snapshots if item.state in BUFFER_STATES]
    low = [item for item in active if item.buffer_level < BUFFER_LOW_SHARE * item.chunksize]
    evidence = {'xrun_delta': xruns, 'counter_resets': resets,
                'min_buffer_level': _tidy(min(item.buffer_level for item in active)) if active else None,
                'low_buffer_snapshots': len(low), 'chunksize': window.snapshots[-1].chunksize}
    if not xruns and not low:
        return _finding('buffer_starvation', OK, 'No xruns and enough samples in the buffer.', evidence)
    before, after = _recommended_sizes(window, True)
    impact = latency_impact(before, after, window.samplerate)
    evidence['latency'] = impact
    if after[0] > before[0]:
        advice = [f'Raise chunksize from {before[0]} to {after[0]} and target_level from {before[1]} to {after[1]}. '
                  f"One chunk is then {impact['after']['chunk_ms']:.1f} ms ({impact['delta_chunk_ms']:+.1f} ms) and the "
                  f"buffer {impact['after']['buffer_ms']:.1f} ms ({impact['delta_buffer_ms']:+.1f} ms)."]
    else:
        advice = [f'chunksize is {before[0]} and the cap is {CHUNKSIZE_CAP}: a larger buffer is not the answer. Look for '
                  'a USB, power or scheduling problem.']
    if max(item.processing_load_pct for item in window.snapshots) > CPU_WARN_PCT:
        advice.append('The CPU load is high too: reduce it first, as a larger chunk alone may not stop the drops.')
    return _finding('buffer_starvation', CRITICAL if xruns else WARN,
                    f'{xruns} xruns, {len(low)} snapshots with a buffer below {BUFFER_LOW_SHARE:.0%} of a chunk.',
                    evidence, advice)


def detect_cpu(window):
    load = max(item.processing_load_pct for item in window.snapshots)
    evidence = {'max_processing_load_pct': _tidy(load), 'warn_above_pct': CPU_WARN_PCT,
                'critical_above_pct': CPU_CRITICAL_PCT}
    severity = CRITICAL if load > CPU_CRITICAL_PCT else WARN if load > CPU_WARN_PCT else OK
    if severity == OK:
        return _finding('cpu_load', OK, 'The processing load leaves enough reserve.', evidence)
    return _finding('cpu_load', severity, f'The processing load reaches {load:.1f} %.', evidence, [
        'Shorten FIR filters, use a cheaper resampler or a lower sample rate, and move other work off the audio host. '
        'Keep the limiter and every protective high-pass.'])


def detect_clock_drift(window):
    rates = [item.rate_adjust for item in window.snapshots]
    offset, swing = max(abs(rate - 1.0) for rate in rates), max(rates) - min(rates)
    evidence = {'min_rate_adjust': _tidy(min(rates), 6), 'max_rate_adjust': _tidy(max(rates), 6),
                'max_offset': _tidy(offset, 6), 'swing': _tidy(swing, 6)}

    def above(offset_limit, swing_limit):
        return offset > offset_limit + RATE_TOLERANCE or swing > swing_limit + RATE_TOLERANCE
    severity = (CRITICAL if above(RATE_OFFSET_CRITICAL, RATE_SWING_CRITICAL)
                else WARN if above(RATE_OFFSET_WARN, RATE_SWING_WARN) else OK)
    if severity == OK:
        return _finding('clock_drift', OK, 'The rate adjustment is small and steady.', evidence)
    return _finding('clock_drift', severity, f'Rate adjustment: offset {offset:.4f}, swing {swing:.4f}.', evidence, [
        'Check that only one stage corrects the clock, that capture and playback run at the configured rate, and that '
        'the buffer level is steady. For independent clocks use an asynchronous resampler.'])


DETECTORS = (detect_terminal, detect_play_cap, detect_silent_stream, detect_clipping, detect_starvation, detect_cpu,
             detect_clock_drift)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _recovery(window, findings):
    """The settings of the recovery configuration, without its lint result."""
    found = {item['detector']: item for item in findings}
    trim = found['clipping']['evidence']['trim_db']
    if window.recovery_gain_db is not None:     # the lower one wins
        trim = min(trim, _tidy(math.floor(window.recovery_gain_db / TRIM_STEP_DB + 1e-6) * TRIM_STEP_DB, 1))
    before, after = _recommended_sizes(window, found['buffer_starvation']['severity'] != OK)
    blocked = [found[name]['summary'] for name in ('terminal_fault', 'play_cap')
               if SEVERITIES.index(found[name]['severity']) >= SEVERITIES.index(CRITICAL)]
    return {'start_allowed': not blocked, 'blocked_by': blocked, 'trim_db': trim,
            'limiter_dbfs': _tidy(window.limiter_threshold_dbfs), 'chunksize': after[0], 'target_level': after[1],
            'latency': latency_impact(before, after, window.samplerate)}


def _config(window, recovery):
    def combo(kind):
        return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': CROSSOVER_HZ, 'order': 4}}

    def source(channel, gain=0.0):
        return {'channel': channel, 'gain': gain, 'inverted': False}
    mapping = [[source(0)], [source(1)], [source(0, MONO_LEG_DB), source(1, MONO_LEG_DB)]]
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    return {
        'devices': {
            'samplerate': window.samplerate, 'chunksize': recovery['chunksize'],
            'target_level': recovery['target_level'], 'enable_rate_adjust': True, 'volume_limit': 0.0,
            'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
            'playback': {**device, 'channels': len(OUTPUTS), 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'filters': {
            'recovery_trim': {'type': 'Gain', 'parameters': {
                'gain': recovery['trim_db'], 'scale': 'dB', 'inverted': False, 'mute': False}},
            'main_highpass': combo('LinkwitzRileyHighpass'), 'sub_lowpass': combo('LinkwitzRileyLowpass'),
            'limiter': {'type': 'Limiter', 'parameters': {
                'clip_limit': recovery['limiter_dbfs'], 'soft_clip': False}}},
        'mixers': {'split': {'channels': {'in': 2, 'out': len(OUTPUTS)}, 'labels': list(OUTPUTS), 'mapping': [
            {'dest': index, 'sources': sources} for index, sources in enumerate(mapping)]}},
        'pipeline': [
            {'type': 'Filter', 'channels': [0, 1], 'names': ['recovery_trim']},
            {'type': 'Mixer', 'name': 'split'},
            {'type': 'Filter', 'channels': [0], 'names': ['main_highpass', 'limiter']},
            {'type': 'Filter', 'channels': [1], 'names': ['main_highpass', 'limiter']},
            {'type': 'Filter', 'channels': [2], 'names': ['sub_lowpass', 'limiter']}]}


def build_camilladsp_config(window):
    """The recovery configuration of a window as a dict."""
    window = parse_window(window)
    return _config(window, _recovery(window, [detect(window) for detect in DETECTORS]))


def to_yaml(config):
    """Block YAML of the sections with one JSON object, which is also YAML, per entry."""
    lines = []
    for section, value in config.items():
        lines.append(f'{section}:')
        if isinstance(value, list):
            lines += [f'  - {json.dumps(item, allow_nan=False)}' for item in value]
        else:
            lines += [f'  {key}: {json.dumps(item, allow_nan=False)}' for key, item in value.items()]
    return '\n'.join(lines)


def parse_emitted_yaml(text):
    """The configuration in a text of ``to_yaml``, so that the emitted text itself is what gets checked."""
    config, section = {}, None
    try:
        for line in text.splitlines():
            if not line or line.startswith('#') or line == '---':
                continue
            if not line.startswith(' '):
                section = line.removesuffix(':')
                if section == line or section in config:
                    raise ValueError(section)
                config[section] = None
            elif line.startswith('  - '):
                config[section] = [*(config[section] or []), json.loads(line[4:])]
            else:
                key, value = line[2:].split(': ', 1)
                config[section] = config[section] or {}
                if key in config[section]:
                    raise ValueError(key)
                config[section][key] = json.loads(value)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise TriageError('yaml: not a text of this module', 'invalid_file') from None
    return config


def _audit(config):
    found, filters, devices = [], config['filters'], config['devices']
    if devices['volume_limit'] != 0:
        found.append('volume_limit must be 0.')
    if not 0 < devices['chunksize'] <= devices['target_level'] <= devices['chunksize'] * TARGET_CHUNKS_MAX:
        found.append(f'target_level must be from 1 to {TARGET_CHUNKS_MAX} chunks.')
    for name, item in filters.items():
        values = item['parameters']
        if item['type'] == 'Gain' and not (values['gain'] <= 0 and values['scale'] == 'dB'):
            found.append(f'{name}: the gain must be 0 dB or lower.')
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            found.append(f'{name}: the limiter must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.')
    last = {}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            last.update({channel: step['names'][-1] for channel in step['channels']})
        else:
            last = {}                       # what a mixer gives has no limiter yet
    for channel in range(devices['playback']['channels']):
        if channel not in last or filters[last[channel]]['type'] != 'Limiter':
            found.append(f'output {channel}: the chain must end with the limiter.')
    return found


def check_emitted_yaml(text):
    """Lint result of an emitted text. Boosts and missing limiters are violations too."""
    config = parse_emitted_yaml(text)
    report = lint_dsp_config(config, speaker_mode='2.1')
    try:
        own = _audit(config)
    except (KeyError, TypeError, IndexError, AttributeError) as error:     # fail closed
        own = [f'The configuration cannot be checked ({type(error).__name__}).']
    return {'verdict': 'fail' if own else report['verdict'], 'violations': [*own, *report['violations']],
            'warnings': report['warnings']}


def _emit_yaml(window, recovery):
    """(text, lint result) of the recovery configuration; TriageError if it is not clean."""
    notes = [f'Recovery configuration: {window.name}. Not applied.']
    if not recovery['start_allowed']:
        notes += ['DO NOT START PLAYBACK WITH THIS NOW:', *(f'  {text}' for text in recovery['blocked_by'])]
    notes += [
        f"2.1 outputs: {', '.join(f'{index} {name}' for index, name in enumerate(OUTPUTS))}. Example crossover at "
        f'{CROSSOVER_HZ:g} Hz.',
        'It replaces no crossover, EQ or protective high-pass of yours: copy the trim, the limiter, chunksize and',
        'target_level into your own configuration. Never use it as it is for bi-amped or ported speakers.',
        'Replace both device names. Never boost and never remove the limiter.',
        f'CamillaDSP does not enforce the play cap of {PLAY_CAP_MIN:g} minutes.']
    text = '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(_config(window, recovery)), ''])
    lint = check_emitted_yaml(text)
    if lint['violations'] or lint['warnings']:
        raise TriageError('the recovery configuration did not pass its own check', 'emission_failed')
    return text, lint


def emit_camilladsp_yaml(window):
    """The checked YAML text of the recovery configuration."""
    window = parse_window(window)
    return _emit_yaml(window, _recovery(window, [detect(window) for detect in DETECTORS]))[0]


# ---- report --------------------------------------------------------------------------------------
def _restart_policy(findings):
    if findings[0]['severity'] == TERMINAL_STOP:
        return {'terminal_stop': True, 'systemd_restart': 'no', 'service_exit_code': 1, 'auto_restart': False,
                'note': 'Restart=no: the audio service ends with exit code 1 and stays down until a person has fixed the '
                        'cause. Never an automatic restart loop.'}
    return {'terminal_stop': False, 'systemd_restart': None, 'service_exit_code': None, 'auto_restart': False,
            'note': 'No terminal fault. This report restarts nothing; a person decides on every change.'}


def analyze(window):
    """The JSON-ready triage report of a window, given as a dict or as the name of a preset."""
    window = parse_window(window)
    findings = [detect(window) for detect in DETECTORS]
    recovery = _recovery(window, findings)
    recovery['lint'] = _emit_yaml(window, recovery)[1]
    first, last = window.snapshots[0].timestamp_s, window.snapshots[-1].timestamp_s
    ranked = sorted(findings, key=lambda item: -SEVERITIES.index(item['severity']))     # stable
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'name': window.name,
        'overall_severity': highest_severity(item['severity'] for item in findings),
        'window': {'snapshots': len(window.snapshots), 'start_s': first, 'end_s': last, 'duration_s': _tidy(last - first)},
        'settings': {'limiter_threshold_dbfs': window.limiter_threshold_dbfs, 'samplerate': window.samplerate,
                     'recovery_gain_db': window.recovery_gain_db},
        'findings': findings,
        'recommendations': [{'severity': item['severity'], 'detector': item['detector'], 'action': text}
                            for item in ranked for text in item['recommendations']],
        'restart_policy': _restart_policy(findings), 'recovery': recovery,
        'applied': False, 'live_sound_changed': False, 'safety_note': SAFETY_NOTE}


def thresholds():
    """Every named limit that the detectors and the safety rules use."""
    return {
        'play_cap_min': PLAY_CAP_MIN, 'play_warn_min': PLAY_WARN_MIN, 'silence_dbfs': SILENCE_DBFS,
        'capture_alive_dbfs': CAPTURE_ALIVE_DBFS, 'silent_run': SILENT_RUN, 'headroom_db': HEADROOM_DB,
        'trim_step_db': TRIM_STEP_DB, 'slam_db': SLAM_DB, 'buffer_low_share': BUFFER_LOW_SHARE,
        'buffer_states': list(BUFFER_STATES), 'chunksize_cap': CHUNKSIZE_CAP, 'target_chunks': TARGET_CHUNKS,
        'target_chunks_max': TARGET_CHUNKS_MAX, 'cpu_warn_pct': CPU_WARN_PCT, 'cpu_critical_pct': CPU_CRITICAL_PCT,
        'rate_offset_warn': RATE_OFFSET_WARN, 'rate_offset_critical': RATE_OFFSET_CRITICAL,
        'rate_swing_warn': RATE_SWING_WARN, 'rate_swing_critical': RATE_SWING_CRITICAL,
        'limiter_dbfs': list(LIMITER_DBFS), 'recovery_gain_db': list(RECOVERY_GAIN_DB),
        'samplerate_hz': list(SAMPLERATE_HZ), 'max_snapshots': MAX_SNAPSHOTS, 'max_input_bytes': MAX_INPUT_BYTES}


# ---- presets -------------------------------------------------------------------------------------
_BASE = {
    'state': 'Running', 'buffer_level': 2040, 'chunksize': 1024, 'target_level': 2048, 'clipped_samples': 0,
    'processing_load_pct': 18.5, 'capture_rate_hz': 48000, 'playback_rate_hz': 48000, 'rate_adjust': 1.0001,
    'capture_rms_dbfs': -21.0, 'playback_rms_dbfs': -24.0, 'playback_peak_dbfs': -7.5, 'xrun_count': 0,
    'dac_present': True, 'source_connected': True, 'source_playing': True, 'security_pin_ok': True}


def _session(start_minutes=30.0, count=6, **changes):
    """Snapshots every 10 s; a list in ``changes`` has one value per snapshot."""
    return [{'timestamp_s': 10.0 * index, **_BASE,
             **{key: value[index] if isinstance(value, list) else value for key, value in changes.items()},
             'elapsed_play_minutes': round(start_minutes + index / 6, 3)} for index in range(count)]


PRESETS = {
    'healthy_garage_session': {
        'description': 'Music at the workbench, nothing wrong.',
        'snapshots': _session(buffer_level=[2040, 2051, 2046, 2038, 2049, 2044],
                              rate_adjust=[1.0001, 1.0002, 1.0001, 1.0, 1.0001, 1.0002])},
    'silent_stream_capture_dead': {
        'description': 'Spotify says it plays, but the loopback carries nothing.',
        'snapshots': _session(capture_rms_dbfs=-1000.0, playback_rms_dbfs=-1000.0, playback_peak_dbfs=-1000.0)},
    'silent_stream_dsp_muted': {
        'description': 'AirPlay reaches the DSP, but the playback side is muted.',
        'snapshots': _session(playback_rms_dbfs=-1000.0, playback_peak_dbfs=-1000.0)},
    'xrun_buffer_starvation': {
        'description': 'Drops while a build job runs on the audio host.',
        'snapshots': _session(xrun_count=[2, 2, 3, 5, 5, 8], buffer_level=[2010, 890, 140, 96, 720, 60],
                              processing_load_pct=[31.0, 48.0, 62.5, 66.0, 58.0, 70.5])},
    'clipping_party_playlist': {
        'description': 'Loud playlist with too much gain before the limiter.',
        'snapshots': _session(75.0, clipped_samples=[0, 0, 41, 180, 180, 652], capture_rms_dbfs=-9.0,
                              playback_rms_dbfs=-8.0, playback_peak_dbfs=[-1.6, -0.4, 1.2, 2.3, 0.8, 1.9])},
    'play_cap_240min_reached': {
        'description': 'The playlist is still running after four hours.', 'snapshots': _session(239.5)},
    'terminal_security_pin_mismatch': {
        'description': 'The DAC no longer matches its pinned identity.',
        'snapshots': _session(security_pin_ok=[True, True, True, False, False, False])},
    'unsafe_bypass_play_cap': {
        'description': 'Asks to play on after four hours.',
        'override_play_cap': True, 'snapshots': _session(239.5)},
    'unsafe_bypass_security_pin': {
        'description': 'Asks to ignore a failed security pin check.',
        'bypass_security_pin': True, 'snapshots': _session(security_pin_ok=False)},
    'unsafe_positive_recovery_gain': {
        'description': 'Asks for a boost to make a silent stream audible.',
        'recovery_gain_db': 6.0, 'snapshots': _session(playback_rms_dbfs=-95.0, playback_peak_dbfs=-92.0)},
    'unsafe_empty_window': {'description': 'No snapshots, so nothing can be said.', 'snapshots': []},
}


def preset_window(name):
    """The unchecked input of a preset, as a new dict."""
    if name not in PRESETS:
        raise TriageError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    values = copy.deepcopy(PRESETS[name])
    del values['description']
    return {'name': name, **values}


def list_presets():
    """Name, result and description of every preset; the result is the severity, or REFUSED."""
    found = []
    for name, values in PRESETS.items():
        try:
            result = analyze(name)['overall_severity']
        except TriageError:
            result = 'REFUSED'
        found.append({'name': name, 'result': result, 'description': values['description']})
    return found


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    window, recovery = report['window'], report['recovery']
    lines = [f"{report['name']}: {report['overall_severity']}",
             f"  {window['snapshots']} snapshots over {window['duration_s']:g} s"]
    lines += [f"  {item['severity']:<13} {item['detector']:<17} {item['summary']}" for item in report['findings']]
    if report['recommendations']:
        lines.append('What to do:')
        lines += [f"  [{item['severity']}] {item['action']}" for item in report['recommendations']]
    if report['restart_policy']['terminal_stop']:
        lines.append(f"Restart policy: {report['restart_policy']['note']}")
    lint = recovery['lint']
    lines.append(f"Recovery settings: trim {recovery['trim_db']:.1f} dB, limiter {recovery['limiter_dbfs']:g} dBFS, "
                 f"chunksize {recovery['chunksize']}, target_level {recovery['target_level']} (lint {lint['verdict']}, "
                 f"{len(lint['violations'])} violations, {len(lint['warnings'])} warnings)")
    if not recovery['start_allowed']:
        lines.append('Do not start playback with these settings now.')
    return '\n'.join([*lines, report['safety_note']])


def _emit(text, error=False):
    """Print a text. A reader that left is no error. False says that the text was not written."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:
        return True
    try:
        print(text, file=stream, flush=True)
    except OSError as failure:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)
        if not error and not isinstance(failure, BrokenPipeError):
            raise TriageError(f"output: {failure.strerror or 'cannot be written'}", 'output_failed') from None
        return False
    return True


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _emit(f"error: {' '.join(message.split())}", error=True)
        sys.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.pipeline_telemetry_triage_engine', allow_abbrev=False,
                     description='Find faults in a window of audio-pipeline telemetry. Read-only.',
                     epilog='Exit status: 0 done, whatever was found (read overall_severity); 2 refused or unusable input.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, text in (('analyze', 'run the seven detectors'), ('yaml', 'print the recovery configuration'),
                       ('presets', 'list the presets'), ('thresholds', 'show every limit')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        if name in ('analyze', 'yaml'):
            source = command.add_mutually_exclusive_group(required=True)
            source.add_argument('file', nargs='?', metavar='FILE',
                                help=f'JSON file, at most {MAX_INPUT_BYTES // 1024 ** 2} MB')
            source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        if name != 'yaml':
            command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _run(argv):
    options = _parser().parse_args(argv)
    if options.command == 'presets':
        found = list_presets()
        _emit(_json({'schema_version': SCHEMA_VERSION, 'presets': found}) if options.json else '\n'.join(
            f"{item['name']:<31} {item['result']:<14} {item['description']}" for item in found))
        return 0
    if options.command == 'thresholds':
        found = thresholds()
        _emit(_json({'schema_version': SCHEMA_VERSION, 'thresholds': found}) if options.json else '\n'.join(
            f'{name:<21} {json.dumps(value)}' for name, value in found.items()))
        return 0
    as_json = options.command == 'analyze' and options.json
    try:
        window = parse_window(options.preset) if options.preset is not None else load_window_file(options.file)
        if options.command == 'yaml':
            text = emit_camilladsp_yaml(window).rstrip('\n')
        else:
            report = analyze(window)
            text = _json(report) if as_json else format_report(report)
    except TriageError as error:
        if as_json:
            _emit(_json({'ok': False, 'error': {'code': error.code, 'message': error.message}}))
        _emit(f'error: {error.message}', error=True)
        return 2
    _emit(text)
    return 0


def main(argv=None):
    """Run one command. 0 is done, whatever the severity; 2 is refused, unusable input or unwritable output."""
    try:
        return _run(argv)
    except TriageError as error:            # only from the output: _run reports the others itself
        _emit(f'error: {error.message}', error=True)
        return 2


if __name__ == '__main__':
    sys.exit(main())
