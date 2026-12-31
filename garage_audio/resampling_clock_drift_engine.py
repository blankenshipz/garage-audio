"""Clock drift, sample-rate conversion and jitter-buffer sizing for CamillaDSP (stdlib only).

A stream (Spotify, AirPlay, an ALSA loopback) and a USB DAC each count samples with their own crystal. ``analyze``
says how fast the two run apart, how long the playback buffer survives that without ``enable_rate_adjust``, which
``target_level`` and ``adjust_period`` are safe, what the AsyncSinc profiles cost, and writes a cut-only CamillaDSP
configuration that ``dsp_linter`` passes without a warning.

* Drift: rate * ppm * 1e-6 samples per second. The ppm are a size without a direction, so both ends of the buffer are
  judged: it runs empty if the DAC is the faster one and full if it is the slower one.
* Capacity: chunksize * queuelimit frames, the convention of ``dsp_pipeline_budget_engine``. It leaves out the device
  buffers of ALSA, which add some reserve.
* Safe target_level: one chunk, the scheduling jitter and SETTLE_PERIODS adjust periods of drift away from both ends.
* Latency: (chunksize + target_level + taps / 2) / playback rate. Converters, drivers and the source are not in it.

CPU, aliasing rejection, resampler latency and jitter are ESTIMATES from the constants below. They were not measured
on any hardware. Rejection is a planning value for the profile names, not a specification of CamillaDSP.

Read-only: nothing here opens a device or the network, plays sound or applies a setting.
"""
import argparse
import copy
import json
import math
import os
import sys

from . import dsp_pipeline_budget_engine as budget
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'resampling_clock_drift'
MODULE = 'garage_audio.resampling_clock_drift_engine'

# ---- inputs. Both ends are allowed; anything outside is refused, never clamped.
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
DRIFT_PPM, MIN_NONZERO_PPM = (0.0, 1000.0), 0.001
CHANNELS, CHUNKSIZE, QUEUELIMIT = (2, 8), (16, 65536), (1, 64)
ADJUST_PERIOD_S = (0.1, 600.0)

# ---- the estimate model
# tier: (tier of dsp_pipeline_budget_engine, allowance for late wake-ups in ms)
HOST_TIERS = {'pi4': ('raspberry-pi-4', 4.0), 'pi5': ('raspberry-pi-5', 2.5),
              'n100': ('intel-n100-mini-pc', 2.0), 'x86_desktop': ('x86-64-desktop', 1.0)}
# profile: (sinc length, interpolation points), as in dsp_pipeline_budget_engine, which has no VeryFast.
PROFILES = {'VeryFast': (64, 2), **{name: budget.RESAMPLERS[name][:2] for name in ('Fast', 'Balanced', 'Accurate')}}
REJECTION_DB = {'VeryFast': 90.0, 'Fast': 110.0, 'Balanced': 130.0, 'Accurate': 150.0}
CPU_WARN_PERCENT = budget.CPU_WARN_PERCENT

# ---- the safe window
SETTLE_PERIODS = 4                          # adjust periods that the drift may go on before the correction holds
MIN_PERIOD_S, MIN_PERIOD_CHUNKS = 0.5, 20   # the level moves by a chunk at a time and has to be averaged
MAX_PERIOD_S = 30.0
REFERENCE_PPM = 50.0                        # for the warning when no drift is stated

# ---- hard speaker protection bounds, all inclusive
LIMITER_DBFS = (-12.0, -0.1)
EQ_GAIN_DB = (-24.0, 0.0)
SHELF_Q = (0.1, 0.7071)
DELAY_MS = (0.0, 20.0)
PORT_TUNING_HZ = (10.0, 100.0)
SUBSONIC_MIN_HZ, SUBSONIC_SHARE, SUBSONIC_MAX_HZ = 18.0, 0.7, 100.0
PEQ_FREQS_HZ = (63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)     # where the peq_gains_db go, in order
PEQ_Q, SHELF_HZ, HEADROOM_DB = 1.0, 80.0, -3.0

DEFAULTS = {
    'capture_rate_hz': 44100, 'playback_rate_hz': 48000, 'clock_drift_ppm': 50.0, 'channels': 2, 'host_tier': 'pi4',
    'chunksize': 1024, 'queuelimit': 4, 'target_level': 2048, 'adjust_period_s': 1.0, 'enable_rate_adjust': True,
    'resampler_profile': 'Balanced', 'limiter_dbfs': -1.0, 'peq_gains_db': [], 'shelf_gain_db': 0.0,
    'shelf_q': 0.7071, 'delays_ms': [], 'port_tuning_hz': None, 'subsonic_hpf_hz': None}

ESTIMATE_NOTE = ('CPU, aliasing rejection, resampler latency and scheduling jitter are model estimates, not '
                 'measurements on the hardware.')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
STATUSES = ('ok', 'warning')


class ResamplingClockDriftError(ValueError):
    """A refusal. The message starts with the name of the parameter, which is also in ``parameter``."""

    def __init__(self, parameter, message):
        super().__init__(f'{parameter}: {message}')
        self.parameter = parameter
        self.message = str(self)


def error_payload(error):
    return {'status': 'refused', 'parameter': error.parameter, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:      # NaN fails every comparison
        raise ResamplingClockDriftError(name, f'must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0               # no -0.0


def _whole(value, name, limits, why=''):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise ResamplingClockDriftError(name, f'must be a whole number from {limits[0]} to {limits[1]}{why}')
    return value


def _choice(value, name, allowed, kind=str):
    if type(value) is not kind or value not in allowed:
        raise ResamplingClockDriftError(name, f"must be one of {', '.join(map(str, allowed))}")
    return value


def _numbers(value, name, limits, unit, most):
    if not isinstance(value, (list, tuple)) or len(value) > most:
        raise ResamplingClockDriftError(name, f'must be a list of at most {most} numbers')
    return [_number(item, name, limits, unit) for item in value]


def required_subsonic_hz(port_tuning_hz):
    """The lowest subsonic high-pass for a port tuning: max(18, 0.7 * Fb)."""
    return max(SUBSONIC_MIN_HZ, round(SUBSONIC_SHARE * port_tuning_hz, 9))


def validate(**parameters):
    """All parameters, checked and with the defaults filled in. Raises ResamplingClockDriftError."""
    for name in parameters:
        if name not in DEFAULTS:
            raise ResamplingClockDriftError(name, 'is not a parameter of this engine')
    v = {**copy.deepcopy(DEFAULTS), **parameters}
    for name in ('capture_rate_hz', 'playback_rate_hz'):
        _choice(v[name], name, SAMPLE_RATES_HZ, int)
    ppm = v['clock_drift_ppm'] = _number(v['clock_drift_ppm'], 'clock_drift_ppm', DRIFT_PPM, ' ppm')
    if 0 < ppm < MIN_NONZERO_PPM:
        raise ResamplingClockDriftError('clock_drift_ppm', f'must be 0 or at least {MIN_NONZERO_PPM:g} ppm')
    _whole(v['channels'], 'channels', CHANNELS)
    _choice(v['host_tier'], 'host_tier', HOST_TIERS)
    _whole(v['chunksize'], 'chunksize', CHUNKSIZE)
    _whole(v['queuelimit'], 'queuelimit', QUEUELIMIT)
    _whole(v['target_level'], 'target_level', (1, v['chunksize'] * v['queuelimit'] - 1),
           ', below the capacity chunksize * queuelimit')
    v['adjust_period_s'] = _number(v['adjust_period_s'], 'adjust_period_s', ADJUST_PERIOD_S, ' s')
    if type(v['enable_rate_adjust']) is not bool:
        raise ResamplingClockDriftError('enable_rate_adjust', 'must be true or false')
    _choice(v['resampler_profile'], 'resampler_profile', PROFILES)

    v['limiter_dbfs'] = _number(v['limiter_dbfs'], 'limiter_dbfs', LIMITER_DBFS, ' dBFS')
    v['peq_gains_db'] = _numbers(v['peq_gains_db'], 'peq_gains_db', EQ_GAIN_DB, ' dB (EQ only cuts)',
                                 len(PEQ_FREQS_HZ))
    v['shelf_gain_db'] = _number(v['shelf_gain_db'], 'shelf_gain_db', EQ_GAIN_DB, ' dB (EQ only cuts)')
    v['shelf_q'] = _number(v['shelf_q'], 'shelf_q', SHELF_Q)
    v['delays_ms'] = _numbers(v['delays_ms'], 'delays_ms', DELAY_MS, ' ms', v['channels'])
    floor = SUBSONIC_MIN_HZ
    if v['port_tuning_hz'] is not None:
        v['port_tuning_hz'] = _number(v['port_tuning_hz'], 'port_tuning_hz', PORT_TUNING_HZ, ' Hz')
        floor = required_subsonic_hz(v['port_tuning_hz'])
        if v['subsonic_hpf_hz'] is None:
            v['subsonic_hpf_hz'] = floor
    if v['subsonic_hpf_hz'] is not None:
        v['subsonic_hpf_hz'] = _number(v['subsonic_hpf_hz'], 'subsonic_hpf_hz', (floor, SUBSONIC_MAX_HZ),
                                       ' Hz, at least max(18, 0.7 * port tuning)')
    return v


# ---- model ---------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return None if value is None else round(value, digits) + 0.0


def drift_samples_per_s(rate_hz, ppm):
    """How many samples per second two clocks run apart at a rate."""
    return rate_hz * ppm / 1e6


def time_to_dropout(target_level, capacity, drift):
    """Seconds until the buffer is (empty, full) without rate adjustment; (None, None) without drift."""
    return (target_level / drift, (capacity - target_level) / drift) if drift else (None, None)


def resampler_latency_ms(profile, rate_hz):
    """ESTIMATE: half the sinc length, at the playback rate as in ``dsp_pipeline_budget_engine``."""
    return PROFILES[profile][0] * 1000 / (2 * rate_hz)


def buffer_latency(chunksize, target_level, profile, rate_hz):
    """The parts in ms. The total is summed in samples first."""
    return {'chunk_ms': _tidy(chunksize * 1000 / rate_hz), 'target_level_ms': _tidy(target_level * 1000 / rate_hz),
            'resampler_ms': _tidy(resampler_latency_ms(profile, rate_hz)),
            'total_ms': _tidy((chunksize + target_level + PROFILES[profile][0] / 2) * 1000 / rate_hz)}


def estimate_cpu_percent(tier, channels, rate_hz, profile, chunksize=1024, biquads=0):
    """ESTIMATE of the load of one core in percent, with the constants of ``dsp_pipeline_budget_engine``.

    It can be above 100. ``biquads`` counts second-order sections over all channels; every channel has a limiter.
    """
    mflops, wake_us = budget.TIERS[HOST_TIERS[tier][0]][:2]
    taps, points = PROFILES[profile]
    per_sample = (channels * (2 * taps * points + budget.LIMITER_FLOPS + 2 * budget.CONVERSION_FLOPS)
                  + biquads * budget.BIQUAD_FLOPS)
    return 100 * (per_sample * rate_hz / (mflops * 1e6) + wake_us * 1e-6 * rate_hz / chunksize)


def safe_bounds(rate_hz, ppm, tier, chunksize, queuelimit, target_level, adjust_period_s):
    """The safe target_level for this adjust period, and the safe adjust period for this target_level.

    Without a safe window ``target_level_min`` is above ``target_level_max``; a period limit that does
    not exist is None.
    """
    jitter = math.ceil(round(HOST_TIERS[tier][1] * rate_hz / 1000, 6))
    drift, capacity = drift_samples_per_s(rate_hz, ppm), chunksize * queuelimit
    reserve = chunksize + jitter + math.ceil(round(SETTLE_PERIODS * drift * adjust_period_s, 6))
    spare = min(target_level, capacity - target_level) - chunksize - jitter
    longest = None
    if spare >= 0:
        longest = min(MAX_PERIOD_S, spare / (SETTLE_PERIODS * drift)) if drift else MAX_PERIOD_S
        longest = math.floor(round(longest * 1000, 6)) / 1000
    shortest = math.ceil(round(max(MIN_PERIOD_S, MIN_PERIOD_CHUNKS * chunksize / rate_hz) * 1000, 6)) / 1000
    return {'jitter_allowance_ms': HOST_TIERS[tier][1], 'jitter_allowance_samples': jitter,
            'target_level_min': reserve, 'target_level_max': capacity - reserve,
            'recommended_target_level': capacity // 2 if reserve <= capacity // 2 else None,
            'adjust_period_min_s': shortest, 'adjust_period_max_s': longest}


# ---- configuration -------------------------------------------------------------------------------
def build_config(values):
    """The CamillaDSP configuration of checked ``values``: cuts only, and a limiter last on every channel."""
    everything = list(range(values['channels']))
    filters = {'headroom': {'type': 'Gain', 'parameters': {'gain': HEADROOM_DB}}}
    common = ['headroom']

    def add(name, kind, **parameters):
        filters[name] = {'type': kind, 'parameters': parameters}
        common.append(name)

    if values['subsonic_hpf_hz'] is not None:
        add('subsonic', 'BiquadCombo', type='ButterworthHighpass', freq=values['subsonic_hpf_hz'], order=4)
    for number, (freq, gain) in enumerate(zip(PEQ_FREQS_HZ, values['peq_gains_db']), 1):
        add(f'peq_{number}', 'Biquad', type='Peaking', freq=freq, q=PEQ_Q, gain=gain)
    if values['shelf_gain_db']:
        add('shelf', 'Biquad', type='Lowshelf', freq=SHELF_HZ, q=values['shelf_q'], gain=values['shelf_gain_db'])
    pipeline = [{'type': 'Filter', 'channels': everything, 'names': common}]
    for channel, delay in enumerate(values['delays_ms']):
        if delay:
            filters[f'delay_{channel}'] = {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms'}}
            pipeline.append({'type': 'Filter', 'channels': [channel], 'names': [f'delay_{channel}']})
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': values['limiter_dbfs'], 'soft_clip': False}}
    pipeline.append({'type': 'Filter', 'channels': everything, 'names': ['limiter']})

    device = {'type': 'Alsa', 'channels': values['channels'], 'format': 'S32_LE'}
    config = {'devices': {
        'samplerate': values['playback_rate_hz'], 'capture_samplerate': values['capture_rate_hz'],
        'chunksize': values['chunksize'], 'queuelimit': values['queuelimit'], 'target_level': values['target_level'],
        'adjust_period': values['adjust_period_s'], 'enable_rate_adjust': values['enable_rate_adjust'],
        'volume_limit': 0.0, 'resampler': {'type': 'AsyncSinc', 'profile': values['resampler_profile']},
        'capture': {**device, 'device': 'hw:CHANGE_ME_CAPTURE'},
        'playback': {**device, 'device': 'hw:CHANGE_ME_PLAYBACK'}}, 'filters': filters, 'pipeline': pipeline}
    assert_safe_config(config, values['port_tuning_hz'])
    return config


def assert_safe_config(config, port_tuning_hz=None):
    """Refuse a configuration that breaks a hard speaker protection bound. True if it holds them all."""
    filters = config['filters']
    for item in filters.values():
        p, shelf = item['parameters'], item['parameters'].get('type') in ('Lowshelf', 'Highshelf')
        if 'gain' in p:
            _number(p['gain'], 'config', EQ_GAIN_DB, ' dB of gain')
        if shelf:
            _number(p['q'], 'config', SHELF_Q, ' for the Q of a shelf')
        if item['type'] == 'Delay':
            _number(p['delay'], 'config', DELAY_MS, ' ms of delay')
        if item['type'] == 'Limiter':
            _number(p['clip_limit'], 'config', LIMITER_DBFS, ' dBFS for the limiter')
    for channel in range(config['devices']['playback']['channels']):
        chain = [filters[name] for step in config['pipeline'] if channel in step['channels'] for name in step['names']]
        if not chain or chain[-1]['type'] != 'Limiter':
            raise ResamplingClockDriftError('config', f'output {channel} does not end in a limiter')
        if port_tuning_hz is not None and not any(
                item['parameters'].get('type') == 'ButterworthHighpass'
                and item['parameters']['freq'] >= required_subsonic_hz(port_tuning_hz) for item in chain):
            raise ResamplingClockDriftError('config', f'output {channel} has no subsonic high-pass for its port')
    return True


def lint_options(values):
    """The options of ``dsp_linter.lint_dsp_config`` that fit a configuration of these values."""
    if values['port_tuning_hz'] is None:
        return {}
    return {'ported_sub_channels': list(range(values['channels'])), 'port_tuning_hz': values['port_tuning_hz']}


def _scalar(item):
    """A value as JSON that YAML 1.1 reads the same: it takes 1e-05 for a string, not 1.0e-05."""
    text = json.dumps(item, allow_nan=False)
    return text.replace('e', '.0e') if type(item) is float and 'e' in text and '.' not in text else text


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            yield from (f'{pad}  - {json.dumps(entry, allow_nan=False)}' for entry in item)
        else:
            yield f'{pad}{key}: {_scalar(item)}'


def to_yaml(config):
    """YAML of a configuration, written by hand: nested mappings as blocks, values and list entries as JSON."""
    return '\n'.join(_yaml_lines(config)) + '\n'


# ---- report --------------------------------------------------------------------------------------
def _duration(seconds):
    return f'{seconds:.1f} s' if seconds < 120 else f'{seconds / 60:.1f} min' if seconds < 7200 \
        else f'{seconds / 3600:.1f} h'


def _warnings(v, bounds, capacity, first, cpu, lint):
    found = []

    def warn(code, message):
        found.append({'code': code, 'message': message})

    if not v['enable_rate_adjust'] and (v['clock_drift_ppm'] or v['capture_rate_hz'] != v['playback_rate_hz']):
        if first is not None:
            when = f"after {_duration(first)} at {v['clock_drift_ppm']:g} ppm"
        else:
            assumed = min(time_to_dropout(v['target_level'], capacity,
                                          drift_samples_per_s(v['playback_rate_hz'], REFERENCE_PPM)))
            when = f'(at 0 ppm never, but real clocks differ: after {_duration(assumed)} at {REFERENCE_PPM:g} ppm)'
        warn('RATE_ADJUST_DISABLED', 'enable_rate_adjust is off although capture and playback are asynchronous: the '
             f'buffer drifts to an underrun or overrun, the first one {when}. Turn it on.')
    low, high = bounds['target_level_min'], bounds['target_level_max']
    if low > high:
        warn('NO_SAFE_TARGET_LEVEL', f'target_level has no safe value: the buffer of {capacity} frames is too small '
             f'for a reserve of {low} frames at both ends. Raise queuelimit or shorten adjust_period.')
    elif not low <= v['target_level'] <= high:
        warn('TARGET_LEVEL_UNSAFE', f"target_level {v['target_level']} is outside the safe {low} to {high} frames.")
    low, high = bounds['adjust_period_min_s'], bounds['adjust_period_max_s']
    period = v['adjust_period_s']
    if period < low:
        warn('ADJUST_PERIOD_UNSAFE', f'adjust_period {period:g} s is below the safe minimum of {low:g} s: the measured '
             'level is not averaged enough, and the correction hunts.')
    elif high is not None and period > high:
        warn('ADJUST_PERIOD_UNSAFE', f'adjust_period {period:g} s is above the safe maximum of {high:g} s at this '
             'target_level: the correction can come too late.')
    if cpu > CPU_WARN_PERCENT:
        warn('CPU_HIGH', f'The estimated load is {cpu:.1f} % of one core, above {CPU_WARN_PERCENT:g} %. Take a faster '
             'profile, a lower playback rate or fewer channels.')
    if lint['violations'] or lint['warnings']:
        warn('DSP_LINT', 'The DSP linter does not pass this configuration cleanly. Do not load it.')
    return found


def analyze(**parameters):
    """The report for the given parameters, see ``DEFAULTS``. Raises ResamplingClockDriftError for a refused value."""
    v = validate(**parameters)
    rate, capacity, profile = v['playback_rate_hz'], v['chunksize'] * v['queuelimit'], v['resampler_profile']
    drift = drift_samples_per_s(rate, v['clock_drift_ppm'])
    empty, full = time_to_dropout(v['target_level'], capacity, drift)
    first = None if empty is None else min(empty, full)
    bounds = safe_bounds(rate, v['clock_drift_ppm'], v['host_tier'], v['chunksize'], v['queuelimit'],
                         v['target_level'], v['adjust_period_s'])
    config = build_config(v)
    sections = {'Biquad': 1, 'BiquadCombo': 2}          # a fourth-order high-pass is two sections
    biquads = v['channels'] * sum(sections.get(item['type'], 0) for item in config['filters'].values())
    profiles = {name: {'taps': PROFILES[name][0], 'latency_ms': _tidy(resampler_latency_ms(name, rate)),
                       'aliasing_rejection_db': REJECTION_DB[name],
                       'cpu_percent': _tidy(estimate_cpu_percent(v['host_tier'], v['channels'], rate, name,
                                                                 v['chunksize'], biquads), 3)} for name in PROFILES}
    lint = lint_dsp_config(config, **lint_options(v))
    warnings = _warnings(v, bounds, capacity, first, profiles[profile]['cpu_percent'], lint)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'status': 'warning' if warnings else 'ok',
        'applied': False, 'live_sound_changed': False, 'inputs': v,
        'drift': {'asynchronous': bool(drift) or v['capture_rate_hz'] != rate,
                  'conversion_ratio': _tidy(rate / v['capture_rate_hz'], 9),
                  'playback_samples_per_s': _tidy(drift, 9),
                  'capture_samples_per_s': _tidy(drift_samples_per_s(v['capture_rate_hz'], v['clock_drift_ppm']), 9)},
        'without_rate_adjust': {'capacity_frames': capacity, 'time_to_underrun_s': _tidy(empty),
                                'time_to_overrun_s': _tidy(full), 'first_dropout_s': _tidy(first)},
        'safe_bounds': bounds,
        'latency': buffer_latency(v['chunksize'], v['target_level'], profile, rate),
        'resampler': {'type': 'AsyncSinc', 'profile': profile, **profiles[profile]}, 'profiles': profiles,
        'warnings': warnings,
        'lint': {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']},
        'config': config, 'yaml': to_yaml(config), 'estimate_note': ESTIMATE_NOTE, 'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
PRESETS = {
    'pi4_spotify_44k1_to_48k_dac': {
        'description': 'Spotify at 44.1 kHz on a Pi 4 into a 48 kHz USB DAC', 'parameters': {}},
    'n100_hires_96k_balanced': {
        'description': '96 kHz source and DAC on an N100 mini PC', 'parameters': {
            'capture_rate_hz': 96000, 'playback_rate_hz': 96000, 'clock_drift_ppm': 20.0, 'host_tier': 'n100',
            'chunksize': 2048, 'target_level': 4096, 'peq_gains_db': [-3.0, -2.0]}},
    'high_drift_100ppm_loopback_guard': {
        'description': 'ALSA loopback and a DAC 100 ppm apart, with a ported box tuned to 30 Hz', 'parameters': {
            'capture_rate_hz': 48000, 'clock_drift_ppm': 100.0, 'host_tier': 'pi5', 'port_tuning_hz': 30.0,
            'shelf_gain_db': -2.0}},
    'low_latency_video_sync_48k': {
        'description': 'small buffers for lip sync at 48 kHz on an N100', 'parameters': {
            'capture_rate_hz': 48000, 'clock_drift_ppm': 20.0, 'host_tier': 'n100', 'chunksize': 256,
            'target_level': 512, 'resampler_profile': 'Fast', 'delays_ms': [0.0, 0.5]}},
    'unsafe_limiter': {
        'description': 'REFUSED: a limiter ceiling of 0 dBFS', 'parameters': {'limiter_dbfs': 0.0}},
    'invalid_zero_chunksize': {
        'description': 'REFUSED: a chunksize of 0', 'parameters': {'chunksize': 0}}}


def list_presets():
    """Description and stated parameters of every preset by name, as a copy. The rest are the defaults."""
    return copy.deepcopy(PRESETS)


def preset_parameters(name):
    return list_presets()[_choice(name, 'preset', PRESETS)]['parameters']


# ---- command line --------------------------------------------------------------------------------
def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parse(text, name, kind=float):
    try:
        return kind(text)                   # nan and inf are refused by the range checks
    except ValueError:
        raise ResamplingClockDriftError(name, f"must be a {'whole ' if kind is int else ''}number") from None


INTEGERS = ('capture_rate_hz', 'playback_rate_hz', 'channels', 'chunksize', 'queuelimit', 'target_level')
LISTS = ('peq_gains_db', 'delays_ms')
TEXTS = ('host_tier', 'resampler_profile')
HELP = {
    'capture_rate_hz': 'rate of the source: ' + ', '.join(map(str, SAMPLE_RATES_HZ)),
    'playback_rate_hz': 'rate of the USB DAC, same choices', 'clock_drift_ppm': '0 to 1000, typically 5 to 200',
    'channels': '2 to 8', 'host_tier': ', '.join(HOST_TIERS), 'chunksize': 'frames, 16 to 65536',
    'queuelimit': 'chunks, 1 to 64', 'target_level': 'frames, below chunksize * queuelimit',
    'adjust_period_s': '0.1 to 600', 'resampler_profile': 'AsyncSinc: ' + ', '.join(PROFILES),
    'limiter_dbfs': '-12 to -0.1', 'peq_gains_db': 'up to 8 cuts, 0 or less, for 63, 125, ... 8000 Hz; with =, like '
    '--peq-gains-db=-3,-2', 'shelf_gain_db': 'low shelf at 80 Hz, 0 or less; 0 is none', 'shelf_q': '0.1 to 0.7071',
    'delays_ms': 'one per channel, 0 to 20, like 0,0.5', 'port_tuning_hz': 'the box is ported, 10 to 100',
    'subsonic_hpf_hz': 'at least max(18, 0.7 * port tuning), which is the default with a port'}


def _parser():
    parser = _Parser(prog=f'python3 -m {MODULE}', allow_abbrev=False,
                     description='Clock drift, resampling and buffer sizes for CamillaDSP. Read-only.',
                     epilog='Exit status: 0 ok, 1 warnings, 2 refused. Parameters that are not stated come from the '
                            'preset, or else are those of pi4_spotify_44k1_to_48k_dac.')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset; the other flags override it')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print the report as JSON')
    form.add_argument('--yaml', action='store_true', help='print only the CamillaDSP configuration; warnings go to '
                                                          'stderr')
    for name, text in HELP.items():
        parser.add_argument('--' + name.replace('_', '-'), metavar='N' if name not in TEXTS else 'NAME', help=text)
    parser.add_argument('--enable-rate-adjust', action=argparse.BooleanOptionalAction, default=None,
                        help='let CamillaDSP follow the clock of the DAC')
    return parser


def _parameters(options):
    values = {} if options['preset'] is None else preset_parameters(options['preset'])
    for name in DEFAULTS:
        text = options[name]
        if text is None:
            continue
        if name in LISTS:
            values[name] = [_parse(part, name) for part in text.split(',')] if text else []
        elif name in TEXTS or name == 'enable_rate_adjust':
            values[name] = text
        else:
            values[name] = _parse(text, name, int if name in INTEGERS else float)
    return values


def _text(report):
    v, drift, buffer, bounds = (report[key] for key in ('inputs', 'drift', 'without_rate_adjust', 'safe_bounds'))
    latency, lint = report['latency'], report['lint']
    if buffer['first_dropout_s'] is None:
        dropout = 'never at 0 ppm'
    else:
        dropout = (f"underrun after {_duration(buffer['time_to_underrun_s'])} if the DAC is faster, overrun after "
                   f"{_duration(buffer['time_to_overrun_s'])} if slower")
    longest = bounds['adjust_period_max_s']
    window = (f"{bounds['target_level_min']} to {bounds['target_level_max']} frames"
              if bounds['target_level_min'] <= bounds['target_level_max'] else 'none')
    period = 'none' if longest is None or longest < bounds['adjust_period_min_s'] \
        else f"{bounds['adjust_period_min_s']:g} to {longest:g} s"
    lines = [
        f"Resampling and clock drift: {report['status'].upper()}",
        f"  Rates          {v['capture_rate_hz']} Hz to {v['playback_rate_hz']} Hz, {v['channels']} channels, "
        f"{v['host_tier']}",
        f"  Clock drift    {v['clock_drift_ppm']:g} ppm = {drift['playback_samples_per_s']:g} samples/s at the DAC, "
        f"{drift['capture_samples_per_s']:g} at the source",
        f"  Rate adjust    {'on' if v['enable_rate_adjust'] else 'OFF'}; without it: {dropout}",
        f"  Buffer         chunksize {v['chunksize']} x queuelimit {v['queuelimit']} = {buffer['capacity_frames']} "
        'frames',
        f"  target_level   {v['target_level']} frames; safe: {window}",
        f"  adjust_period  {v['adjust_period_s']:g} s; safe: {period}",
        f"  Latency        chunk {latency['chunk_ms']:.2f} + target {latency['target_level_ms']:.2f} + resampler "
        f"{latency['resampler_ms']:.2f} = {latency['total_ms']:.2f} ms",
        '  AsyncSinc      taps  latency ms  rejection dB  CPU % (estimates)']
    lines += [f"  {'*' if name == v['resampler_profile'] else ' '} {name:<10} {row['taps']:>6} "
              f"{row['latency_ms']:>11.2f} {row['aliasing_rejection_db']:>13g} {row['cpu_percent']:>6.1f}"
              for name, row in report['profiles'].items()]
    lines.append(f"  DSP linter     {lint['verdict']}: {len(lint['violations'])} violations, {len(lint['warnings'])} "
                 'warnings')
    if report['warnings']:
        lines += ['Warnings:', *(f"  {item['code']}: {item['message']}" for item in report['warnings'])]
    return '\n'.join([*lines, report['estimate_note'], report['safety_note']])


def main(argv=None):
    """Run the command line. 0 is ok, 1 warnings, 2 refused."""
    options = vars(_parser().parse_args(argv))
    if options['list_presets']:
        _emit(json.dumps(list_presets(), indent=2) if options['json'] else '\n'.join(
            ['Presets:', *(f"  {name:<33} {item['description']}" for name, item in PRESETS.items())]))
        return 0
    try:
        report = analyze(**_parameters(options))
    except ResamplingClockDriftError as error:
        print(f'error: {error.message}', file=sys.stderr)
        if options['json']:
            _emit(json.dumps(error_payload(error), indent=2))
        return 2
    if options['yaml']:
        for item in report['warnings']:
            print(f"warning: {item['code']}: {item['message']}", file=sys.stderr)
        _emit(report['yaml'].rstrip('\n'))
    else:
        _emit(json.dumps(report, indent=2, allow_nan=False) if options['json'] else _text(report))
    return STATUSES.index(report['status'])


if __name__ == '__main__':
    sys.exit(main())
