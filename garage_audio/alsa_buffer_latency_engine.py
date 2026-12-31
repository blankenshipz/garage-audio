"""ALSA buffer latency, USB Audio Class 2 (UAC2) sample rates, resampling and xrun risk (stdlib only).

``evaluate`` takes the buffer settings of a CamillaDSP host and calculates, with frames as the unit of every buffer:

    chunk_duration_ms        1000 * chunksize / samplerate
    wakeup_rate_hz           samplerate / chunksize
    total_buffer_latency_ms  1000 * (chunksize + target_level) / samplerate
    max_queued_latency_ms    1000 * chunksize * (queuelimit + 1) / samplerate
    usb_bandwidth_mbps       playback_channels * (bit_depth / 8) * samplerate * 8 / 1e6        payload only
    asrc_ratio               samplerate / capture_samplerate

An xrun is a buffer that ran empty (underrun) or full (overrun) because the host was too late. The risk is judged from
the chunk duration, which is the time the host has for each chunk, with one threshold per host tier. It is a rule of
thumb and no measurement: ``HIGH_XRUN_RISK`` is advice, not a refusal.

What is refused (exit status 2) are values outside the hard limits, any gain above 0 dB, and a missing or weak limiter.
Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .hardware_profile import alsa_to_camilla_format
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1

# ---- hard safety limits; no option relaxes them, and both ends are allowed
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 192000)
CHUNKSIZE_FRAMES = (64, 8192)
QUEUELIMIT_CHUNKS = (1, 16)
CHANNELS = (1, 32)
BIT_DEPTHS = (16, 24, 32)
TRIM_DB = (-60.0, 0.0)

# ---- advisory thresholds
HOST_TIERS = ('sbc_pi', 'mini_pc', 'desktop_rt')
USE_CASES = ('streaming_music', 'measurement_sweep', 'video_lip_sync')
MIN_CHUNK_MS = {'sbc_pi': 10.0, 'mini_pc': 4.0, 'desktop_rt': 1.5}      # a shorter chunk is a high risk
MAX_WAKEUP_HZ = {'sbc_pi': 100.0}
MODERATE_FACTOR = 1.5                       # a chunk shorter than this many times the threshold is a moderate risk
USB_BUDGET_MBPS = 196.0                     # about one high-bandwidth endpoint: 3 x 1024 bytes, 8000 times a second
HIGH_LATENCY_MS = 200.0
LIP_SYNC_LATENCY_MS = 45.0

HIGH_XRUN_RISK, MODERATE_XRUN_RISK, LOW_XRUN_RISK = 'HIGH_XRUN_RISK', 'MODERATE_XRUN_RISK', 'LOW_XRUN_RISK'
RISKS = (LOW_XRUN_RISK, MODERATE_XRUN_RISK, HIGH_XRUN_RISK)
USB_BANDWIDTH_EXCEEDED = 'USB_BANDWIDTH_EXCEEDED'
ASRC_RATE_ADJUST_REQUIRED = 'ASRC_RATE_ADJUST_REQUIRED'
RESAMPLER_REQUIRED = 'RESAMPLER_REQUIRED'
RESAMPLER_WITHOUT_RATE_ADJUST = 'RESAMPLER_WITHOUT_RATE_ADJUST'
HIGH_INTERACTIVE_LATENCY = 'HIGH_INTERACTIVE_LATENCY'
LIP_SYNC_LATENCY = 'LIP_SYNC_LATENCY'

# ---- tuner: chunksize at 48 kHz, scaled to other rates so that a chunk keeps about the same duration
TUNER_CHUNKSIZE = {
    'streaming_music': {'sbc_pi': 2048, 'mini_pc': 1024, 'desktop_rt': 512},
    'measurement_sweep': {'sbc_pi': 2048, 'mini_pc': 1024, 'desktop_rt': 1024},
    'video_lip_sync': {'sbc_pi': 1024, 'mini_pc': 512, 'desktop_rt': 256},
}
TUNER_QUEUELIMIT = 4
SBC_MAX_RATE_HZ, SBC_FALLBACK_RATE_HZ = 96000, 48000    # above the first, the tuner takes the second on sbc_pi

DEFAULTS = {
    'name': 'custom', 'samplerate': 48000, 'chunksize': 1024, 'queuelimit': 4, 'target_level': None,
    'capture_samplerate': None, 'capture_channels': 2, 'playback_channels': 2, 'bit_depth': 32,
    'host_tier': 'mini_pc', 'use_case': 'streaming_music', 'trim_db': None, 'limiter_dbfs': -1.0,
    'enable_rate_adjust': False, 'resampler': False, 'synchronous_capture': False,
}
UNSAFE_OPTIONS = {
    'allow_xrun_storm': 'the chunksize limits cannot be switched off',
    'allow_positive_eq': 'every gain stays at 0 dB or below',
    'bypass_limiter': 'the limiter on every output is mandatory',
}
PLAYBACK_FORMATS = {16: 'S16_LE', 24: 'S24_3LE', 32: 'S32_LE'}      # ALSA names; 24 bit is packed in 3 bytes
LOOPBACK_DEVICE, INTERFACE_DEVICE, DAC_DEVICE = 'hw:Loopback,1,0', 'hw:AudioInterface,0', 'hw:USB_DAC,0'
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class BufferLatencyError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(BufferLatencyError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


# ---- input ---------------------------------------------------------------------------------------
def _whole(value, field, limits):
    if type(value) is not int:              # type() on purpose: True and 1024.0 are no frame counts
        raise BufferLatencyError(f'{field}: must be a whole number')
    if not limits[0] <= value <= limits[1]:
        raise UnsafeRequestError(f'{field}: must be from {limits[0]} to {limits[1]}')
    return value


def _level(value, field, limits):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise BufferLatencyError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise UnsafeRequestError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0               # no -0.0


def _choice(value, field, allowed):
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise BufferLatencyError(f"{field}: must be one of {', '.join(map(str, allowed))}")
    return value


def _rate(value, field):
    if type(value) is not int or value not in SAMPLE_RATES_HZ:
        raise UnsafeRequestError(f"{field}: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))} Hz")
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise BufferLatencyError(f'{field}: must be true or false')
    return value


def parse_params(params=None):
    """The checked settings with every default filled in. ``params`` is a dict with any of the keys of DEFAULTS."""
    params = {} if params is None else params
    if not isinstance(params, dict):
        raise BufferLatencyError('params: must be an object')
    for name, reason in UNSAFE_OPTIONS.items():
        if params.get(name, False) is not False:
            raise UnsafeRequestError(f'{name}: {reason}')
    if any(key not in DEFAULTS and key not in UNSAFE_OPTIONS for key in params):
        raise BufferLatencyError(f"params: has an unknown field; allowed: {', '.join(DEFAULTS)}", 'unknown_field')
    value = {key: params.get(key, default) for key, default in DEFAULTS.items()}
    name = value['name']
    if not isinstance(name, str) or not 1 <= len(name) <= 64 or not name.isascii() or not name.isprintable():
        raise BufferLatencyError('name: must be 1 to 64 printable ASCII characters')
    rate = _rate(value['samplerate'], 'samplerate')
    chunk = _whole(value['chunksize'], 'chunksize', CHUNKSIZE_FRAMES)
    queue = _whole(value['queuelimit'], 'queuelimit', QUEUELIMIT_CHUNKS)
    target = value['target_level']
    if value['limiter_dbfs'] is None:
        raise UnsafeRequestError(f"limiter_dbfs: {UNSAFE_OPTIONS['bypass_limiter']}")
    return {
        'name': name, 'samplerate': rate, 'chunksize': chunk, 'queuelimit': queue,
        # The buffers cannot hold more than this, so a higher level would never be reached.
        'target_level': chunk if target is None else _whole(target, 'target_level', (1, chunk * (queue + 1))),
        'capture_samplerate': (rate if value['capture_samplerate'] is None
                               else _rate(value['capture_samplerate'], 'capture_samplerate')),
        'capture_channels': _whole(value['capture_channels'], 'capture_channels', CHANNELS),
        'playback_channels': _whole(value['playback_channels'], 'playback_channels', CHANNELS),
        'bit_depth': _choice(value['bit_depth'], 'bit_depth', BIT_DEPTHS),
        'host_tier': _choice(value['host_tier'], 'host_tier', HOST_TIERS),
        'use_case': _choice(value['use_case'], 'use_case', USE_CASES),
        'trim_db': None if value['trim_db'] is None else _level(value['trim_db'], 'trim_db', TRIM_DB),
        'limiter_dbfs': _level(value['limiter_dbfs'], 'limiter_dbfs', LIMITER_DBFS),
        **{key: _flag(value[key], key) for key in ('enable_rate_adjust', 'resampler', 'synchronous_capture')},
    }


# ---- equations -----------------------------------------------------------------------------------
def chunk_duration_ms(chunksize, samplerate):
    """The time the host has for one chunk."""
    return 1000.0 * chunksize / samplerate


def wakeup_rate_hz(chunksize, samplerate):
    """How often a second the host has to deliver a chunk."""
    return samplerate / chunksize


def total_buffer_latency_ms(chunksize, target_level, samplerate):
    """The chunk that is being collected plus the playback buffer that is kept filled."""
    return 1000.0 * (chunksize + target_level) / samplerate


def max_queued_latency_ms(chunksize, queuelimit, samplerate):
    """The worst case: a full queue and the chunk in work."""
    return 1000.0 * (chunksize * (queuelimit + 1)) / samplerate


def usb_bandwidth_mbps(channels, bit_depth, samplerate):
    """The audio payload of one direction, without the overhead of USB."""
    return channels * (bit_depth / 8) * samplerate * 8 / 1e6


def asrc_ratio(samplerate, capture_samplerate):
    """Output samples for each captured sample."""
    return samplerate / capture_samplerate


def xrun_risk(host_tier, chunksize, samplerate):
    """The class of the xrun risk on a host tier. A chunk exactly at a threshold belongs to the lower risk."""
    duration, limit = chunk_duration_ms(chunksize, samplerate), MIN_CHUNK_MS[_choice(host_tier, 'host_tier', HOST_TIERS)]
    if duration < limit or wakeup_rate_hz(chunksize, samplerate) > MAX_WAKEUP_HZ.get(host_tier, math.inf):
        return HIGH_XRUN_RISK
    return MODERATE_XRUN_RISK if duration < MODERATE_FACTOR * limit else LOW_XRUN_RISK


# ---- tuner ---------------------------------------------------------------------------------------
def scaled_chunksize(chunksize_48k, samplerate):
    """The power of two nearest (in octaves) to the chunksize with the duration it has at 48 kHz, within the limits."""
    low, high = CHUNKSIZE_FRAMES
    return min(high, max(low, 2 ** round(math.log2(chunksize_48k * samplerate / 48000))))


def recommend(host_tier='mini_pc', use_case='streaming_music', samplerate=48000):
    """The Garage Sweet-Spot Tuner: buffer settings for a host tier and a use case, with what they give.

    The sample rate stays, except that a single-board computer above 96 kHz is sent back to 48 kHz.
    """
    _choice(host_tier, 'host_tier', HOST_TIERS)
    _choice(use_case, 'use_case', USE_CASES)
    _rate(samplerate, 'samplerate')
    if host_tier == 'sbc_pi' and samplerate > SBC_MAX_RATE_HZ:
        samplerate = SBC_FALLBACK_RATE_HZ
    chunk = scaled_chunksize(TUNER_CHUNKSIZE[use_case][host_tier], samplerate)
    return {'samplerate': samplerate, 'chunksize': chunk, 'queuelimit': TUNER_QUEUELIMIT, 'target_level': chunk,
            'chunk_duration_ms': round(chunk_duration_ms(chunk, samplerate), 4),
            'total_buffer_latency_ms': round(total_buffer_latency_ms(chunk, chunk, samplerate), 4),
            'xrun_risk': xrun_risk(host_tier, chunk, samplerate)}


# ---- configuration -------------------------------------------------------------------------------
def _mixer(captured, played):
    """Repeat the inputs over more outputs, or fold them into fewer, turned down so that no sum exceeds 0 dB."""
    mapping = []
    for dest in range(played):
        sources = [dest % captured] if played > captured else list(range(dest, captured, played))
        gain = -math.ceil(20 * math.log10(len(sources)) * 1e4) / 1e4 + 0.0
        mapping.append({'dest': dest, 'sources': [{'channel': channel, 'gain': gain, 'inverted': False}
                                                  for channel in sources]})
    return {'channels': {'in': captured, 'out': played}, 'mapping': mapping}


def build_config(params=None):
    """A CamillaDSP starter configuration as a dict: rate adjust if needed, routing, trim, and the limiter last."""
    value = parse_params(params)
    rate, captured, played = value['samplerate'], value['capture_channels'], value['playback_channels']
    asynchronous = not value['synchronous_capture']
    devices = {'samplerate': rate, 'chunksize': value['chunksize'], 'queuelimit': value['queuelimit'],
               'target_level': value['target_level'], 'volume_limit': 0.0}
    if asynchronous or value['enable_rate_adjust']:
        devices['enable_rate_adjust'] = True
    if asynchronous or value['resampler'] or value['capture_samplerate'] != rate:
        devices['capture_samplerate'] = value['capture_samplerate']
        devices['resampler'] = {'type': 'AsyncSinc', 'profile': 'Balanced'}
    # One clock for both directions means one interface.
    source, sink = (LOOPBACK_DEVICE, DAC_DEVICE) if asynchronous else (INTERFACE_DEVICE, INTERFACE_DEVICE)
    devices['capture'] = {'type': 'Alsa', 'channels': captured, 'device': source, 'format': 'S32_LE'}
    devices['playback'] = {'type': 'Alsa', 'channels': played, 'device': sink,
                           'format': alsa_to_camilla_format(PLAYBACK_FORMATS[value['bit_depth']])}
    filters = {}
    if value['trim_db'] is not None:
        filters['trim'] = {'type': 'Gain', 'parameters': {'gain': value['trim_db'], 'scale': 'dB'}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': value['limiter_dbfs'], 'soft_clip': False}}
    config, pipeline = {'devices': devices, 'filters': filters}, []
    if captured != played:
        config['mixers'] = {'route': _mixer(captured, played)}
        pipeline.append({'type': 'Mixer', 'name': 'route'})
    pipeline += [{'type': 'Filter', 'channels': [index], 'names': list(filters)} for index in range(played)]
    return {**config, 'pipeline': pipeline}


def render_yaml(params=None):
    """The commented YAML text of ``build_config``."""
    value = parse_params(params)
    notes = [f"ALSA buffer starter: {value['name']}",
             'Replace both device names, and set the formats and channel counts of your interface.',
             'Never boost, and never remove the limiter: it is the last filter of every output.']
    if value['playback_channels'] != value['capture_channels']:
        notes.append('The mixer only copies or sums full-range channels. There is no crossover: do not connect a bare '
                     'tweeter.')
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(build_config(value)), ''])


def audit_yaml(text):
    """(lint result, every broken rule) of an emitted text, read back from the text itself."""
    config = parse_emitted_yaml(text)
    outputs = config['devices']['playback']['channels']
    report = lint_dsp_config(config, speaker_mode='stereo' if outputs == 2 else None)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    table, limited = config['filters'], set()
    for name, item in table.items():
        if item['type'] == 'Gain' and item['parameters']['gain'] > 0:
            found.append(f'{name}: boosts.')
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= item['parameters']['clip_limit'] <= LIMITER_DBFS[1]:
            found.append(f'{name}: the limiter is outside its range.')
    for step in config['pipeline']:
        if step['type'] == 'Mixer':
            if limited:
                found.append('pipeline: no mixer may follow a limiter.')
            continue
        if [table[name]['type'] for name in step['names']].index('Limiter') != len(step['names']) - 1:
            found.append('pipeline: the limiter must be last.')
        limited.update(step['channels'])
    if limited != set(range(outputs)):
        found.append('pipeline: every output needs the limiter.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- report --------------------------------------------------------------------------------------
def _advice(value, metrics, risk, asrc):
    """(flag, text) of everything that needs attention."""
    found, use_case = [], value['use_case']
    if risk != LOW_XRUN_RISK:
        found.append((risk, f"{metrics['chunk_duration_ms']:.2f} ms per chunk is "
                            f"{'too short' if risk == HIGH_XRUN_RISK else 'close to the limit'} for {value['host_tier']}. "
                            'Use a larger chunksize.'))
    if metrics['usb_bandwidth_mbps'] > USB_BUDGET_MBPS:
        found.append((USB_BANDWIDTH_EXCEEDED, f"{metrics['usb_bandwidth_mbps']:.1f} Mbps of playback is over the USB 2.0 "
                                              f'budget of {USB_BUDGET_MBPS:g} Mbps. Use fewer channels or a lower rate.'))
    if asrc['rate_conversion_required'] and not value['resampler']:
        found.append((RESAMPLER_REQUIRED, f"Capture runs at {value['capture_samplerate']} Hz and playback at "
                                          f"{value['samplerate']} Hz. Enable the resampler."))
    if asrc['clocks_asynchronous'] and not value['enable_rate_adjust']:
        if value['resampler']:
            found.append((RESAMPLER_WITHOUT_RATE_ADJUST, 'The resampler keeps a fixed ratio on its own. Enable rate '
                                                         'adjust, so that it follows the clock drift.'))
        else:
            found.append((ASRC_RATE_ADJUST_REQUIRED, 'The capture and DAC clocks drift apart. Enable rate adjust and '
                                                     'the asynchronous resampler.'))
    total = metrics['total_buffer_latency_ms']
    if total > HIGH_LATENCY_MS:
        found.append((HIGH_INTERACTIVE_LATENCY, f'{total:.1f} ms is more than {HIGH_LATENCY_MS:g} ms: controls feel slow.'))
    if use_case == 'video_lip_sync' and total > LIP_SYNC_LATENCY_MS:
        found.append((LIP_SYNC_LATENCY, f'{total:.1f} ms is more than {LIP_SYNC_LATENCY_MS:g} ms: delay the picture, or use '
                                        'smaller buffers if the host allows it.'))
    return found


def evaluate(params=None):
    """The report of a dict of settings, or of the name of a preset. Raises BufferLatencyError if it is refused."""
    value = parse_params(preset_params(params) if isinstance(params, str) else params)
    rate, chunk = value['samplerate'], value['chunksize']
    metrics = {
        'chunk_duration_ms': chunk_duration_ms(chunk, rate),
        'wakeup_rate_hz': wakeup_rate_hz(chunk, rate),
        'total_buffer_latency_ms': total_buffer_latency_ms(chunk, value['target_level'], rate),
        'max_queued_latency_ms': max_queued_latency_ms(chunk, value['queuelimit'], rate),
        'usb_bandwidth_mbps': usb_bandwidth_mbps(value['playback_channels'], value['bit_depth'], rate),
        'capture_bandwidth_mbps': usb_bandwidth_mbps(value['capture_channels'], value['bit_depth'],
                                                     value['capture_samplerate']),
    }
    differs = value['capture_samplerate'] != rate
    asrc = {'asrc_ratio': asrc_ratio(rate, value['capture_samplerate']), 'rate_conversion_required': differs,
            'clocks_asynchronous': not value['synchronous_capture'],
            'asrc_required': differs or not value['synchronous_capture']}
    risk = xrun_risk(value['host_tier'], chunk, rate)
    advice = _advice(value, metrics, risk, asrc)
    text = render_yaml(value)
    lint, broken = audit_yaml(text)
    if broken:                              # never hand out a configuration that did not pass
        raise UnsafeRequestError(f"configuration: {' '.join(broken)}")
    flags = [flag for flag, _ in advice]
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'verdict': 'warn' if flags else 'pass', 'name': value['name'],
        'settings': {key: item for key, item in value.items() if key != 'name'},
        'metrics': {key: round(item, 4) for key, item in metrics.items()},
        'asrc': {**asrc, 'asrc_ratio': round(asrc['asrc_ratio'], 6)},
        'xrun_risk': risk, 'flags': flags, 'advice': [message for _, message in advice],
        'recommendation': recommend(value['host_tier'], value['use_case'], rate),
        'lint': lint, 'safety_note': SAFETY_NOTE, 'yaml': text}


# ---- presets -------------------------------------------------------------------------------------
_FOLLOW = {'enable_rate_adjust': True, 'resampler': True}
PRESETS = {
    'mini_pc_48k_streaming_sweet_spot': (
        'Mini PC at 48 kHz, streaming to four outputs',
        {'host_tier': 'mini_pc', 'samplerate': 48000, 'chunksize': 1024, 'queuelimit': 4, 'target_level': 1024,
         'playback_channels': 4, **_FOLLOW}),
    'sbc_pi_48k_high_stability_streaming': (
        'Single-board computer at 48 kHz, large chunks for stable streaming',
        {'host_tier': 'sbc_pi', 'samplerate': 48000, 'chunksize': 2048, 'queuelimit': 4, 'target_level': 2048,
         **_FOLLOW}),
    'measurement_96k_low_jitter_sweep': (
        'Sweeps at 96 kHz on one interface, so one clock and no resampler; limiter at -12 dBFS',
        {'host_tier': 'mini_pc', 'samplerate': 96000, 'chunksize': 1024, 'queuelimit': 4, 'target_level': 1024,
         'use_case': 'measurement_sweep', 'limiter_dbfs': -12.0, 'synchronous_capture': True}),
    'sbc_pi_192k_small_chunk_xrun_advisory': (
        'Single-board computer at 192 kHz with tiny chunks: works on paper, clicks in practice',
        {'host_tier': 'sbc_pi', 'samplerate': 192000, 'chunksize': 256, **_FOLLOW}),
    'unsafe_chunksize_below_64_xrun_storm': (
        'Refused: 32 frames per chunk is an xrun storm', {'chunksize': 32}),
    'unsafe_unsupported_samplerate': (
        'Refused: 32000 Hz is not a supported UAC2 rate', {'samplerate': 32000}),
    'unsafe_limiter_bypass': (
        'Refused: a limiter at 0 dBFS protects nothing', {'limiter_dbfs': 0.0}),
}


def preset_params(name):
    """A new dict of a preset for ``evaluate``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise BufferLatencyError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]}


def _refusal(name):
    """Why a preset is refused, or None."""
    try:
        parse_params(preset_params(name))
    except BufferLatencyError as error:
        return error.message
    return None


def list_presets():
    """Every preset with its description and whether it is refused."""
    return [{'name': name, 'refused': _refusal(name) is not None, 'description': description}
            for name, (description, _) in PRESETS.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    value, found, asrc, best = report['settings'], report['metrics'], report['asrc'], report['recommendation']
    needed = 'required' if asrc['asrc_required'] else 'not required'
    return '\n'.join([
        f"{report['name']}: {report['verdict']}, {report['xrun_risk']}",
        f"  {value['host_tier']}, {value['use_case']}, {value['samplerate']} Hz, {value['capture_channels']} in / "
        f"{value['playback_channels']} out, {value['bit_depth']} bit",
        f"  chunksize {value['chunksize']}, queuelimit {value['queuelimit']}, target_level {value['target_level']}",
        f"  Chunk duration       {found['chunk_duration_ms']:>8.2f} ms",
        f"  Wakeup rate          {found['wakeup_rate_hz']:>8.2f} Hz",
        f"  Total buffer latency {found['total_buffer_latency_ms']:>8.2f} ms",
        f"  Max queued latency   {found['max_queued_latency_ms']:>8.2f} ms",
        f"  USB payload          {found['usb_bandwidth_mbps']:>8.2f} Mbps out, "
        f"{found['capture_bandwidth_mbps']:.2f} Mbps in",
        f"  ASRC ratio           {asrc['asrc_ratio']:>8.4f} ({needed})",
        *(f'  {flag}: {message}' for flag, message in zip(report['flags'], report['advice'])),
        f"  Recommended: {best['samplerate']} Hz, chunksize {best['chunksize']}, queuelimit {best['queuelimit']}, "
        f"target_level {best['target_level']} ({best['total_buffer_latency_ms']:.2f} ms, {best['xrun_risk']})",
        f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
        f"{len(report['lint']['warnings'])} warnings"])


def _cli_number(text):
    """An int or a float, so that ``parse_params`` can judge it as it would judge a value from Python."""
    try:
        return int(text)
    except ValueError:
        return float(text)


_cli_number.__name__ = 'number'             # argparse shows it in its message


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise BufferLatencyError(' '.join(message.split()), 'usage')


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.alsa_buffer_latency_engine', allow_abbrev=False,
        description='Buffer latency, xrun risk, resampling and USB bandwidth of an ALSA playback host. Read-only.',
        epilog='Without a preset the defaults are evaluated. An option given with --preset replaces its value. '
               'Exit status: 0 evaluated, also with advisories, 2 refused.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    source.add_argument('--all-presets', action='store_true', help='evaluate the safe presets and list the refused ones')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON, with the configuration in the field yaml')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    for name, text in {
            'samplerate': f"playback rate in Hz: {', '.join(map(str, SAMPLE_RATES_HZ))}",
            'chunksize': 'frames, {} to {}'.format(*CHUNKSIZE_FRAMES),
            'queuelimit': 'chunks, {} to {}'.format(*QUEUELIMIT_CHUNKS),
            'target_level': 'frames, default: the chunksize',
            'capture_samplerate': 'rate of the source in Hz, default: the playback rate',
            'capture_channels': '{} to {}'.format(*CHANNELS), 'playback_channels': '{} to {}'.format(*CHANNELS),
            'bit_depth': ', '.join(map(str, BIT_DEPTHS)),
            'trim_db': 'gain on every output, {:g} to {:g} dB'.format(*TRIM_DB),
            'limiter_dbfs': '{:g} to {:g} dBFS'.format(*LIMITER_DBFS)}.items():
        parser.add_argument(f"--{name.replace('_', '-')}", type=_cli_number, metavar='N', help=text)
    parser.add_argument('--host-tier', metavar='TIER', help=', '.join(HOST_TIERS))
    parser.add_argument('--use-case', metavar='CASE', help=', '.join(USE_CASES))
    for name, text in {'enable_rate_adjust': 'CamillaDSP rate adjust is on', 'resampler': 'an async resampler is on',
                       'synchronous_capture': 'capture and playback share one clock'}.items():
        parser.add_argument(f"--{name.replace('_', '-')}", action='store_true', default=None, help=text)
    for name in UNSAFE_OPTIONS:
        parser.add_argument(f"--{name.replace('_', '-')}", action='store_true', help='always refused')
    return parser


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _run(argv):
    options = vars(_parser().parse_args(argv))
    for name, reason in UNSAFE_OPTIONS.items():
        if options[name]:
            raise UnsafeRequestError(f"--{name.replace('_', '-')}: {reason}")
    given = {key: options[key] for key in DEFAULTS if options.get(key) is not None}
    if options['list_presets'] or options['all_presets']:
        if given or options['emit_yaml']:
            raise BufferLatencyError('--list-presets and --all-presets take no setting and no --emit-yaml', 'usage')
    if options['list_presets']:
        found = list_presets()
        print(_json({'schema_version': SCHEMA_VERSION, 'presets': found}) if options['json'] else
              '\n'.join(f"{item['name']:<38} {item['description']}" for item in found))
    elif options['all_presets']:
        refused = {name: reason for name in PRESETS if (reason := _refusal(name)) is not None}
        reports = [evaluate(name) for name in PRESETS if name not in refused]
        if options['json']:
            print(_json({'schema_version': SCHEMA_VERSION, 'reports': reports,
                         'refused': [{'name': name, 'message': reason} for name, reason in refused.items()]}))
        else:
            print('\n\n'.join(format_report(report) for report in reports))
            print('\nRefused with exit status 2:')
            print('\n'.join(f'  {name}: {reason}' for name, reason in refused.items()))
            print(SAFETY_NOTE)
    else:
        base = {} if options['preset'] is None else preset_params(options['preset'])
        if 'chunksize' in given:
            base.pop('target_level', None)  # it follows the new chunksize, unless it is given too
        report = evaluate({**base, **given})
        if options['emit_yaml']:
            print(report['yaml'], end='')
        else:
            print(_json(report) if options['json'] else f'{format_report(report)}\n{SAFETY_NOTE}')
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished evaluation, also with advisories, 2 a refusal."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        try:
            code = _run(argv)
        except BufferLatencyError as error:
            if '--json' in argv:
                print(_json({'ok': False, 'error': {'code': error.code, 'message': error.message}}))
            print(f'refused: {error.message}', file=sys.stderr)
            code = 2
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
