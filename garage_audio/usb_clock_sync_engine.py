"""USB audio clock drift, rate-adjust and bus-contention diagnostics (stdlib only).

``analyze(spec)`` takes one dict with the stated values of a capture device, a playback device and the USB port they
share. It reports the drift between their clocks, the CamillaDSP rate-adjust settings that absorb it, the load on the
bus and its power, and a linted CamillaDSP configuration. ``emit_camilladsp_yaml(spec)`` returns only that text.

Clock drift:

* ``drift_ppm`` is the capture clock relative to the playback clock. Positive: capture is faster and the playback buffer
  fills. Negative: capture is slower and the buffer drains.
* ``drift_frames_per_sec`` = samplerate_hz * abs(drift_ppm) / 1e6.
* The model buffer holds 4 * chunksize frames and starts at ``target_level``. The headroom is what is left to the
  boundary the drift moves towards: buffer - target_level if it fills (overrun), target_level if it drains (underrun).
* Seconds to the xrun = headroom / drift_frames_per_sec, or None without drift. ``time_to_xrun_s`` is also None while
  rate adjust absorbs the drift; ``uncorrected_time_to_xrun_s`` always says what would happen without it.

Clock domains: ``same_hardware_clock``, ``word_clock_synced`` and ``spdif_adat_synced`` are one clock. The other two are
asynchronous. ``independent_usb_crystals`` needs an asynchronous resampler, because nothing else can be steered.
``alsa_loopback_software`` has no crystal: snd-aloop copies samples at the pace of a kernel timer. By default that is the
system timer and not the DAC, so it drifts against a USB DAC. CamillaDSP can steer the loopback itself, so rate adjust
also works there without a resampler. If snd-aloop is given the DAC as its ``timer_source``, both sides share one clock:
state ``same_hardware_clock``.

USB: ``bandwidth_mbps`` = (capture_channels + playback_channels) * bit_depth * samplerate_hz / 1e6, the audio payload
without protocol overhead. The power budget is that of the port, and much smaller behind an unpowered hub: see
``power_budget_ma``.

Read-only, offline and deterministic: nothing here plays sound, opens a device or applies a setting. It calculates from
stated values and measures nothing.
"""
import argparse
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
KIND = 'usb_clock_sync'
MAX_INPUT_BYTES = 65536

SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
BIT_DEPTHS = {16: 'S16_LE', 24: 'S24_3_LE', 32: 'S32_LE'}      # and the ALSA format in the spelling of CamillaDSP
CHANNELS, CHUNKSIZE = (1, 32), (64, 16384)
MAX_DRIFT_PPM = 5000.0
MAX_DEVICE_MA = 3000.0
MAX_ADJUST_PERIOD_S = 3600.0
MIN_GAIN_DB, MAX_GAIN_DB = -150.0, 0.0
LIMITER_DBFS = (-12.0, -0.1)

SYNC_DOMAINS = ('same_hardware_clock', 'word_clock_synced', 'spdif_adat_synced')
ASYNC_DOMAINS = ('independent_usb_crystals', 'alsa_loopback_software')
CLOCK_DOMAINS = SYNC_DOMAINS + ASYNC_DOMAINS
ASYNC_RESAMPLERS = ('AsyncSinc', 'AsyncPoly')
RESAMPLERS = ASYNC_RESAMPLERS + ('Synchronous',)

BUFFER_CHUNKS = 4
XRUN_IMMINENT_S = 3600.0
FAULT_DRIFT_PPM = 500.0
# Largest |drift_ppm| -> adjust_period in seconds. More drift is corrected more often.
ADJUST_PERIODS = ((50.0, 10.0), (200.0, 5.0), (MAX_DRIFT_PPM, 3.0))
IDLE_ADJUST_PERIOD_S = 10.0
ASYNC_TARGET_CHUNKS, SYNC_TARGET_CHUNKS = 2.0, 1.5

# USB 2.0 high speed: about 300 of its 480 Mbps are usable for audio, as in the sample rate advisor.
USABLE_MBPS, BANDWIDTH_WARN_PCT = 300.0, 80.0
TOPOLOGIES = ('dedicated_root_port', 'powered_usb2_hub', 'unpowered_usb3_hub_shared_with_storage')
STORAGE_HUB = TOPOLOGIES[2]
USB_VERSIONS = ('2.0', '3.0')
PORT_MA = {'2.0': 500.0, '3.0': 900.0}
HUB_OWN_MA, STORAGE_RESERVE_MA = 100.0, 500.0
USB2_UNPOWERED_HUB_PORT_MA = 100.0

SEVERITIES = {
    'RATE_ADJUST_DISABLED_ASYNC_DOMAINS': 'risk', 'RATE_ADJUST_WITHOUT_ASYNC_RESAMPLER': 'risk',
    'CLOCK_DRIFT_XRUN_IMMINENT': 'risk', 'EXCESSIVE_DRIFT_HARDWARE_FAULT': 'fault', 'SYNC_LOCK_SUSPECT': 'risk',
    'SAME_CLOCK_UNNECESSARY_RESAMPLING': 'info', 'USB_HUB_CONTENTION_RISK': 'risk', 'USB_POWER_BROWNOUT_RISK': 'risk'}
SAFETY_NOTE = ('Read-only: nothing was changed or measured. Turn the amplifier down before you change a buffer, a rate '
               'or a cable, and change one thing at a time.')

_REQUIRED = ('samplerate_hz', 'clock_domain', 'drift_ppm', 'enable_rate_adjust', 'chunksize', 'capture_channels',
             'playback_channels', 'bit_depth', 'usb_topology', 'device_ma')
_OPTIONAL = ('resampler', 'adjust_period', 'target_level', 'port_usb_version', 'gain_db', 'limiter_dbfs')


class UsbClockSyncError(ValueError):
    """A value that is invalid or unsafe. ``code`` is for programs."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': False, 'status': 'REFUSED', 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- presets -------------------------------------------------------------------------------------
def _preset(description, **changes):
    spec = {'samplerate_hz': 48000, 'clock_domain': 'independent_usb_crystals', 'drift_ppm': 0.0,
            'enable_rate_adjust': True, 'resampler': 'AsyncSinc', 'adjust_period': 5.0, 'chunksize': 1024,
            'target_level': 2048, 'capture_channels': 2, 'playback_channels': 2, 'bit_depth': 24,
            'usb_topology': 'dedicated_root_port', 'port_usb_version': '2.0', 'device_ma': 300.0,
            'gain_db': -3.0, 'limiter_dbfs': -1.0}
    return {'description': description, 'spec': {**spec, **changes}}


PRESETS = {
    'umik1_and_usb_dac_async_drift_tuned': _preset(
        'USB measurement mic and USB DAC, two crystals 62 ppm apart, rate adjust tuned', drift_ppm=62.0,
        gain_db=-20.0),
    'loopback_to_usb_dac_no_rate_adjust_xrun': _preset(
        'ALSA loopback into a USB DAC with rate adjust off, 45 ppm slow', samplerate_hz=44100,
        clock_domain='alsa_loopback_software', drift_ppm=-45.0, enable_rate_adjust=False, resampler=None,
        adjust_period=10.0, target_level=1024, bit_depth=32, device_ma=250.0),
    'shared_unpowered_hub_brownout_risk': _preset(
        'Two bus-powered interfaces and a disk on one unpowered USB 3 hub', samplerate_hz=96000, drift_ppm=35.0,
        adjust_period=10.0, chunksize=2048, target_level=4096, capture_channels=8, playback_channels=8,
        usb_topology=STORAGE_HUB, port_usb_version='3.0', device_ma=780.0),
    'same_interface_synced_zero_drift': _preset(
        'Inputs and outputs of one interface on one crystal', clock_domain='same_hardware_clock',
        enable_rate_adjust=False, resampler=None, adjust_period=10.0, target_level=1536, capture_channels=8,
        playback_channels=8, device_ma=450.0),
    'faulty_crystal_800ppm_hardware_fault': _preset(
        'A failing crystal, 800 ppm fast', drift_ppm=800.0, adjust_period=3.0),
    'unsafe_drift_9000ppm': _preset('Refused: a drift of 9000 ppm is a wrong sample rate', drift_ppm=9000.0),
    'unsafe_limiter_positive': _preset('Refused: a limiter above 0 dBFS protects nothing', limiter_dbfs=3.0)}
UNSAFE_PRESETS = ('unsafe_drift_9000ppm', 'unsafe_limiter_positive')
SAFE_PRESETS = tuple(name for name in PRESETS if name not in UNSAFE_PRESETS)


def get_preset(name):
    """A copy of the values of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise UsbClockSyncError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name]['spec'])


def list_presets():
    return [{'name': name, 'refused': name in UNSAFE_PRESETS, 'description': item['description']}
            for name, item in PRESETS.items()]


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, low, high):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise UsbClockSyncError(f'{field}: must be a finite number')
    if not low <= value <= high:
        raise UsbClockSyncError(f'{field}: must be from {low:g} to {high:g}', 'unsafe_value')
    return float(value) + 0.0                   # no negative zero


def _integer(value, field, low, high):
    if type(value) is not int:
        raise UsbClockSyncError(f'{field}: must be a whole number')
    if not low <= value <= high:
        raise UsbClockSyncError(f'{field}: must be from {low} to {high}', 'unsafe_value')
    return value


def _choice(value, field, allowed):
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise UsbClockSyncError(f"{field}: must be one of {', '.join(map(str, allowed))}", 'unsupported_value')
    return value


def validate(spec):
    """The complete values of a spec, with defaults, or UsbClockSyncError. An unknown field is refused."""
    if not isinstance(spec, dict):
        raise UsbClockSyncError('spec: must be an object')
    if any(name not in _REQUIRED + _OPTIONAL for name in spec):
        raise UsbClockSyncError(f"spec: has an unknown field; allowed are {', '.join(_REQUIRED + _OPTIONAL)}")
    missing = [name for name in _REQUIRED if name not in spec]
    if missing:
        raise UsbClockSyncError(f"spec: is missing {', '.join(missing)}")
    adjust = spec['enable_rate_adjust']
    if type(adjust) is not bool:
        raise UsbClockSyncError('enable_rate_adjust: must be true or false')
    chunk = _integer(spec['chunksize'], 'chunksize', *CHUNKSIZE)
    if chunk & (chunk - 1):
        raise UsbClockSyncError('chunksize: must be a power of two', 'unsafe_value')
    period = _number(spec.get('adjust_period', IDLE_ADJUST_PERIOD_S), 'adjust_period', 0.0, MAX_ADJUST_PERIOD_S)
    if period == 0:
        raise UsbClockSyncError('adjust_period: must be above 0', 'unsafe_value')
    topology = _choice(spec['usb_topology'], 'usb_topology', TOPOLOGIES)
    resampler = spec.get('resampler', 'AsyncSinc' if adjust else None)
    return {
        'samplerate_hz': _choice(spec['samplerate_hz'], 'samplerate_hz', SAMPLE_RATES_HZ),
        'clock_domain': _choice(spec['clock_domain'], 'clock_domain', CLOCK_DOMAINS),
        'drift_ppm': _number(spec['drift_ppm'], 'drift_ppm', -MAX_DRIFT_PPM, MAX_DRIFT_PPM),
        'enable_rate_adjust': adjust,
        'resampler': None if resampler is None else _choice(resampler, 'resampler', RESAMPLERS),
        'adjust_period': period,
        'chunksize': chunk,
        'target_level': _integer(spec.get('target_level', chunk), 'target_level', 0, BUFFER_CHUNKS * chunk),
        'capture_channels': _integer(spec['capture_channels'], 'capture_channels', *CHANNELS),
        'playback_channels': _integer(spec['playback_channels'], 'playback_channels', *CHANNELS),
        'bit_depth': _choice(spec['bit_depth'], 'bit_depth', tuple(BIT_DEPTHS)),
        'usb_topology': topology,
        'port_usb_version': _choice(spec.get('port_usb_version', '3.0' if topology == STORAGE_HUB else '2.0'),
                                    'port_usb_version', USB_VERSIONS),
        'device_ma': _number(spec['device_ma'], 'device_ma', 0.0, MAX_DEVICE_MA),
        'gain_db': _number(spec.get('gain_db', 0.0), 'gain_db', MIN_GAIN_DB, MAX_GAIN_DB),
        'limiter_dbfs': _number(spec.get('limiter_dbfs', -1.0), 'limiter_dbfs', *LIMITER_DBFS)}


# ---- calculations --------------------------------------------------------------------------------
def drift_frames_per_sec(samplerate_hz, drift_ppm):
    return samplerate_hz * abs(drift_ppm) / 1e6


def buffer_headroom_frames(chunksize, target_level, drift_ppm):
    """Frames from ``target_level`` to the boundary that the drift moves towards; without drift, to the nearer one."""
    above = BUFFER_CHUNKS * chunksize - target_level
    return above if drift_ppm > 0 else target_level if drift_ppm < 0 else min(above, target_level)


def time_to_xrun_s(samplerate_hz, drift_ppm, chunksize, target_level):
    """Seconds until uncorrected drift empties or fills the buffer, or None if it never does."""
    rate = drift_frames_per_sec(samplerate_hz, drift_ppm)
    seconds = buffer_headroom_frames(chunksize, target_level, drift_ppm) / rate if rate else math.inf
    return seconds if math.isfinite(seconds) else None


def bandwidth_mbps(capture_channels, playback_channels, bit_depth, samplerate_hz):
    return (capture_channels + playback_channels) * bit_depth * samplerate_hz / 1e6


def power_budget_ma(topology, port_usb_version):
    """What the audio devices may draw together.

    A root port gives 500 mA (USB 2.0) or 900 mA (USB 3.0), and a port of a powered USB 2.0 hub 500 mA. An unpowered hub
    has only what its upstream port gives: 900 mA less 100 mA for itself and 500 mA kept for the storage leaves 300 mA.
    On a USB 2.0 port, a bus-powered hub gives each device just 100 mA.
    """
    if topology == STORAGE_HUB:
        return (PORT_MA['3.0'] - HUB_OWN_MA - STORAGE_RESERVE_MA if port_usb_version == '3.0'
                else USB2_UNPOWERED_HUB_PORT_MA)
    return PORT_MA['2.0' if topology == 'powered_usb2_hub' else port_usb_version]


def _recommend(given):
    chunk, drift = given['chunksize'], abs(given['drift_ppm'])
    if given['clock_domain'] in SYNC_DOMAINS:
        return {'enable_rate_adjust': False, 'adjust_period': IDLE_ADJUST_PERIOD_S,
                'target_level': int(chunk * SYNC_TARGET_CHUNKS), 'resampler': None,
                'reason': 'Both sides share one clock: there is nothing to correct, and no resampler is needed.'}
    reason = ('Two free-running clocks: steer the asynchronous resampler to the playback clock.'
              if given['clock_domain'] == 'independent_usb_crystals' else
              'The loopback runs on a kernel timer, not on the DAC clock. CamillaDSP steers the loopback itself, so the '
              'resampler may be left out to save CPU time.')
    return {'enable_rate_adjust': True,
            'adjust_period': next(period for limit, period in ADJUST_PERIODS if drift <= limit),
            'target_level': int(chunk * ASYNC_TARGET_CHUNKS),
            'resampler': {'type': 'AsyncSinc', 'profile': 'Balanced'}, 'reason': reason}


def _clock(given):
    domain, drift = given['clock_domain'], given['drift_ppm']
    args = given['samplerate_hz'], drift, given['chunksize'], given['target_level']
    seconds = time_to_xrun_s(*args)
    absorbed = given['enable_rate_adjust'] and (
        domain == 'alsa_loopback_software' or given['resampler'] in ASYNC_RESAMPLERS)
    shown = None if seconds is None else round(seconds, 3)
    return {'domain': domain, 'asynchronous': domain in ASYNC_DOMAINS, 'drift_ppm': drift,
            'drift_frames_per_sec': round(drift_frames_per_sec(*args[:2]), 9),
            'buffer_frames': BUFFER_CHUNKS * given['chunksize'],
            'headroom_frames': buffer_headroom_frames(*args[2:], drift),
            'direction': 'overrun' if drift > 0 else 'underrun' if drift < 0 else None,
            'drift_absorbed': absorbed, 'time_to_xrun_s': None if absorbed else shown,
            'uncorrected_time_to_xrun_s': shown}


def _usb(given):
    load = bandwidth_mbps(given['capture_channels'], given['playback_channels'], given['bit_depth'],
                          given['samplerate_hz'])
    budget = power_budget_ma(given['usb_topology'], given['port_usb_version'])
    return {'topology': given['usb_topology'], 'port_usb_version': given['port_usb_version'],
            'bandwidth_mbps': round(load, 6), 'usable_mbps': USABLE_MBPS,
            'load_pct': round(100 * load / USABLE_MBPS, 3), 'shared_with_storage': given['usb_topology'] == STORAGE_HUB,
            'device_ma': given['device_ma'], 'budget_ma': budget, 'margin_ma': round(budget - given['device_ma'], 6)}


def _flags(given, clock, usb):
    found = []

    def flag(code, message):
        found.append({'code': code, 'severity': SEVERITIES[code], 'message': message})

    if clock['asynchronous'] and not given['enable_rate_adjust']:
        flag('RATE_ADJUST_DISABLED_ASYNC_DOMAINS',
             'The two sides run on different clocks and nothing corrects the drift. Set enable_rate_adjust to true.')
    if (given['clock_domain'] == 'independent_usb_crystals' and given['enable_rate_adjust']
            and not clock['drift_absorbed']):
        flag('RATE_ADJUST_WITHOUT_ASYNC_RESAMPLER',
             'Rate adjust is on but has nothing to steer. Add an AsyncSinc resampler.')
    if clock['time_to_xrun_s'] is not None and clock['time_to_xrun_s'] < XRUN_IMMINENT_S:
        flag('CLOCK_DRIFT_XRUN_IMMINENT',
             f"The buffer reaches an {clock['direction']} after about {clock['time_to_xrun_s']:.1f} s, and again and "
             'again after that.')
    if abs(given['drift_ppm']) > FAULT_DRIFT_PPM:
        flag('EXCESSIVE_DRIFT_HARDWARE_FAULT',
             f"{given['drift_ppm']:g} ppm is far beyond a working crystal (usually within 100 ppm). Measure again, "
             'check the configured sample rates, then suspect the device. Rate adjust only hides this.')
    if not clock['asynchronous'] and given['drift_ppm']:
        flag('SYNC_LOCK_SUSPECT',
             'Devices on one clock cannot drift. The clock lock is lost, or the clock domain is stated wrong.')
    if not clock['asynchronous'] and (given['enable_rate_adjust'] or given['resampler']):
        flag('SAME_CLOCK_UNNECESSARY_RESAMPLING',
             'Both sides share one clock. Turn rate adjust off and take the resampler out.')
    if usb['shared_with_storage']:
        flag('USB_HUB_CONTENTION_RISK',
             'Storage shares the hub with the audio devices, and its bursts can delay them. Move audio to its own '
             'root port.')
    elif usb['load_pct'] > BANDWIDTH_WARN_PCT:
        flag('USB_HUB_CONTENTION_RISK',
             f"The audio alone takes {usb['load_pct']:.0f} % of what USB 2.0 can carry. Use fewer channels or a lower "
             'rate, or split the devices over two controllers.')
    if usb['margin_ma'] < 0:
        flag('USB_POWER_BROWNOUT_RISK',
             f"The devices draw {usb['device_ma']:g} mA and the budget is {usb['budget_ma']:g} mA. Use a powered hub or "
             'the supply of the interface.')
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(spec):
    """The recommended configuration as a dict: every output gets the cut and, last, the limiter."""
    given = validate(spec)
    plan, inputs, outputs = _recommend(given), given['capture_channels'], given['playback_channels']
    device = {'type': 'Alsa', 'format': BIT_DEPTHS[given['bit_depth']]}
    devices = {'samplerate': given['samplerate_hz'], 'chunksize': given['chunksize'],
               'enable_rate_adjust': plan['enable_rate_adjust'], 'adjust_period': plan['adjust_period'],
               'target_level': plan['target_level'], 'volume_limit': 0.0}
    if plan['resampler']:
        devices['resampler'] = plan['resampler']
    devices['capture'] = {**device, 'channels': inputs, 'device': 'hw:CAPTURE_PLACEHOLDER'}
    devices['playback'] = {**device, 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER'}
    config = {'devices': devices, 'filters': {
        'safety_cut': {'type': 'Gain', 'parameters': {'gain': given['gain_db'], 'inverted': False, 'mute': False}},
        'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': given['limiter_dbfs'], 'soft_clip': False}}}}
    pipeline = []
    if inputs != outputs:
        config['mixers'] = {'route': {'channels': {'in': inputs, 'out': outputs}, 'mapping': [
            {'dest': index, 'sources': [{'channel': index % inputs, 'gain': 0.0, 'inverted': False}]}
            for index in range(outputs)]}}
        pipeline.append({'type': 'Mixer', 'name': 'route'})
    config['pipeline'] = [*pipeline, {'type': 'Filter', 'channels': list(range(outputs)),
                                      'names': ['safety_cut', 'limiter']}]
    return config


def lint_yaml(text):
    """What the linter says about an emitted text, which is read back so that the text itself is checked."""
    report = lint_dsp_config(parse_emitted_yaml(text))
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def _emit_config(given, flags):
    notes = ['Made by garage_audio.usb_clock_sync_engine. It was not applied.',
             'Replace both device names, and check the formats and channel counts of your devices.',
             'This plays the capture device. If that is a microphone, keep the amplifier off: it can howl.',
             'Never boost, and keep the limiter last.',
             *(f"Not cured by this file: {item['code']}" for item in flags
               if item['code'].startswith('USB_') or item['code'] in (
                   'EXCESSIVE_DRIFT_HARDWARE_FAULT', 'SYNC_LOCK_SUSPECT'))]
    text = '\n'.join([*(f'# {note}' for note in notes), '---', to_yaml(build_camilladsp_config(given)), ''])
    lint = lint_yaml(text)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise UsbClockSyncError('camilladsp: the linter does not pass this configuration', 'lint_failed')
    return text, lint


def emit_camilladsp_yaml(spec):
    """The linted CamillaDSP YAML with the recommended settings."""
    return analyze(spec)['camilladsp_yaml']


# ---- report --------------------------------------------------------------------------------------
def analyze(spec):
    """The whole report for a spec. Risks and faults are results; only invalid or unsafe values raise."""
    given = validate(spec)
    clock, usb, plan = _clock(given), _usb(given), _recommend(given)
    flags = _flags(given, clock, usb)
    text, lint = _emit_config(given, flags)
    severities = {item['severity'] for item in flags}
    wanted = {**plan, 'resampler': plan['resampler'] and plan['resampler']['type']}
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': True,
            'status': 'FAULT' if 'fault' in severities else 'RISK' if 'risk' in severities else 'OK',
            'applied': False, 'live_sound_changed': False, 'inputs': given, 'clock': clock, 'recommendation': plan,
            'changes': [name for name in ('enable_rate_adjust', 'adjust_period', 'target_level', 'resampler')
                        if given[name] != wanted[name]],
            'usb': usb, 'flags': flags, 'lint': lint, 'camilladsp_yaml': text, 'note': SAFETY_NOTE}


def analyze_preset(name):
    return {'preset': name, **analyze(get_preset(name))}


def _seconds(value):
    return 'none' if value is None else f'{value:.1f} s'


def _report_text(report):
    clock, usb, plan = report['clock'], report['usb'], report['recommendation']
    resampler = plan['resampler']
    return '\n'.join([
        f"{report['status']}: {report.get('preset', 'input')}",
        f"Clock:   {clock['domain']}, {clock['drift_ppm']:+g} ppm = {clock['drift_frames_per_sec']:.4f} frames/s",
        f"Xrun in: {_seconds(clock['time_to_xrun_s'])} with these settings, "
        f"{_seconds(clock['uncorrected_time_to_xrun_s'])} without rate adjust",
        f"Set:     enable_rate_adjust={str(plan['enable_rate_adjust']).lower()} adjust_period={plan['adjust_period']:g} "
        f"target_level={plan['target_level']} resampler="
        + (f"{resampler['type']}/{resampler['profile']}" if resampler else 'none'),
        f"USB:     {usb['bandwidth_mbps']:.3f} Mbps ({usb['load_pct']:.1f} % of usable), {usb['device_ma']:g} of "
        f"{usb['budget_ma']:g} mA, {usb['topology']}",
        f"Lint:    {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
        f"{len(report['lint']['warnings'])} warnings",
        'Flags:' + ('' if report['flags'] else '   none'),
        *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['flags']),
        report['note']])


# ---- command line --------------------------------------------------------------------------------
def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.usb_clock_sync_engine', allow_abbrev=False,
        description='Diagnose USB audio clock drift, rate adjust and bus contention. Read-only.',
        epilog='Exit status: 0 analyzed, also with risks or faults; 2 invalid or unsafe values.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help='analyze a preset')
    source.add_argument('--input', metavar='PATH', help='analyze the values in a JSON file')
    source.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML')
    return parser


def _read_input(path):
    try:
        return read_json_file(path, '--input', MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise UsbClockSyncError(str(error), error.code) from None


def main(argv=None):
    """Print a report. 0 is analyzed, whatever was found, and 2 invalid or unsafe values."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        if options.emit_yaml:
            parser.error('--emit-yaml needs --preset or --input')
        rows = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'presets': rows}, indent=2)
              if options.json else '\n'.join(f"{row['name']:<41}{row['description']}" for row in rows))
        return 0
    try:
        report = (analyze_preset(options.preset) if options.preset is not None
                  else analyze(_read_input(options.input)))
    except UsbClockSyncError as error:
        if options.json:
            print(json.dumps(error_payload(error), indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['camilladsp_yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else _report_text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
