"""USB DAC clock drift, ALSA XRUN and CamillaDSP buffer headroom estimates (stdlib only).

``analyze(preset=None, **values)`` takes the fields of ``DEFAULTS`` and returns a plain JSON dict: the timing of the
buffers, the drift between the two clocks, a CPU estimate, flags, recommended buffer settings, and a linted CamillaDSP
configuration. ``build_camilladsp_config`` returns only the configuration and ``render_yaml`` its text.

* period_ms = 1000 * chunksize / fs; queue_ms = queuelimit * period_ms; target_level_ms = 1000 * target_level / fs.
* drift_samples_per_sec = fs * ppm / 10^6. Without rate adjust a margin of max(chunksize, target_level) frames is used
  up at that rate, which gives minutes_until_clock_xrun. With rate adjust the drift is absorbed and the value is None.
* CPU: see ``estimate_compute_ms``. The costs are deliberately rough estimates, not benchmarks of a host.

The configuration has the requested buffer settings, or the recommended ones if the requested settings carry
CLOCK_DRIFT_XRUN_RISK, XRUN_CPU_BUDGET_RISK or NON_RT_TINY_CHUNK_WARN. A target_level that CamillaDSP rejects, or one
below a chunk with rate adjust on, is replaced by 2 * chunksize. ``config_notes`` names every such replacement.

Unusable or unsafe values raise ``AlsaXrunHeadroomError``; the command line then exits with 2. Read-only: nothing here
opens an audio device, plays, writes a file or applies a setting.
"""
from __future__ import annotations

import argparse
import json
import math
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 192000)
ENCLOSURE_TYPES = ('sealed', 'ported')
MAX_SESSION_MINUTES = 240.0                 # the 4-hour play cap
CPU_BUDGET_PCT = 35.0
MIN_NON_RT_PERIOD_MS = 5.0
TINY_CHUNK = 512
MAX_CHUNKSIZE, MAX_QUEUELIMIT = 16384, 16
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE, SEALED_HPF_HZ = 18.0, 0.75, 20.0

# Estimated time on sbc_arm, in ns, and the time of each tier relative to it.
IIR_NS = 10.0                               # one biquad, one sample
FFT_NS = 2.0                                # one point and one of the log2(N) stages
MAC_NS = 4.0                                # one complex multiply-add of one frequency bin
TIER_TIME = {'sbc_arm': 1.0, 'mini_pc_n100': 0.35, 'desktop_x86': 0.15}
TIER_MIN_CHUNKSIZE = {'sbc_arm': 1024, 'mini_pc_n100': 512, 'desktop_x86': 256}     # with real-time priority
NON_RT_MIN_CHUNKSIZE = 1024

SAFE_FLAG, DRIFT_FLAG, CPU_FLAG = 'ALSA_BUFFER_HEADROOM_SAFE', 'CLOCK_DRIFT_XRUN_RISK', 'XRUN_CPU_BUDGET_RISK'
TINY_FLAG, PLAY_CAP_FLAG = 'NON_RT_TINY_CHUNK_WARN', 'PLAY_CAP_4HR_COMPLIANT'

DEFAULTS = {
    'sample_rate_hz': 48000, 'chunksize': 1024, 'queuelimit': 4, 'target_level': 2048, 'enable_rate_adjust': True,
    'async_clock_drift_ppm': 50.0, 'session_minutes': 120.0, 'host_cpu_tier': 'mini_pc_n100', 'rt_prio_enabled': True,
    'channel_count': 4, 'biquad_count': 16, 'fir_taps': 0, 'limiter_db': -1.0, 'enclosure_type': 'sealed',
    'fb_hz': None, 'sub_hpf_hz': None, 'allow_xrun_unsafe_buffer': False}
BOOLEANS = ('enable_rate_adjust', 'rt_prio_enabled', 'allow_xrun_unsafe_buffer')
INTEGERS = {'chunksize': (64, MAX_CHUNKSIZE), 'queuelimit': (1, MAX_QUEUELIMIT), 'target_level': (0, 32768),
            'channel_count': (1, 32), 'biquad_count': (0, 256), 'fir_taps': (0, 131072)}
NUMBERS = {'async_clock_drift_ppm': (0.0, 500.0), 'limiter_db': (-12.0, -0.1), 'fb_hz': (5.0, 200.0),
           'sub_hpf_hz': (10.0, 200.0)}

DEFAULT_PRESET = 'mini_pc_48k_1024_rate_adjust_rock_solid'
PRESETS = {
    DEFAULT_PRESET: {
        'description': 'N100 mini-PC, 48 kHz, chunksize 1024, rate adjust on: no risk'},
    'no_rate_adjust_50ppm_4hr_clock_xrun_warn': {
        'description': 'rate adjust off with 50 ppm of drift in a 4-hour session: clock XRUN',
        'enable_rate_adjust': False, 'session_minutes': 240.0},
    'sbc_arm_tiny_128_chunk_65k_fir_cpu_xrun_warn': {
        'description': 'ARM board, chunksize 128 and 65536 FIR taps: over the CPU budget',
        'host_cpu_tier': 'sbc_arm', 'chunksize': 128, 'target_level': 256, 'fir_taps': 65536},
    'desktop_x86_rt_512_low_latency_ported_safe': {
        'description': 'desktop with real-time priority, chunksize 512, ported woofers: no risk',
        'host_cpu_tier': 'desktop_x86', 'chunksize': 512, 'target_level': 1024, 'enclosure_type': 'ported',
        'fb_hz': 32.0},
    'unsafe_6hr_session_exceeds_play_cap': {
        'description': 'REFUSED: 6 hours is above the 4-hour play cap', 'session_minutes': 360.0},
    'unsafe_chunksize_16_too_small': {
        'description': 'REFUSED: chunksize 16 is below the minimum of 64', 'chunksize': 16}}


class AlsaXrunHeadroomError(ValueError):
    """A value that is unusable or refused for safety. The message starts with the name of the field."""


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    if type(value) not in (int, float):     # a bool is an int to isinstance
        raise AlsaXrunHeadroomError(f'{name}: must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise AlsaXrunHeadroomError(f'{name}: must be a finite number')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise AlsaXrunHeadroomError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _in_range(value, name, limits):
    if not limits[0] <= value <= limits[1]:
        raise AlsaXrunHeadroomError(f'{name}: must be from {limits[0]} to {limits[1]}')
    return value


def _integer(value, name):
    if type(value) is not int:
        raise AlsaXrunHeadroomError(f'{name}: must be a whole number')
    return value


def subsonic_floor_hz(fb_hz):
    """The lowest subsonic high-pass for a port tuned to ``fb_hz``."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * _number(fb_hz, 'fb_hz'))


def validate(preset=None, **values):
    """Every field, checked, with the preset under the given values. Raises AlsaXrunHeadroomError."""
    setup = dict(DEFAULTS)
    if preset is not None:
        _choice(preset, 'preset', tuple(PRESETS))
        setup.update({name: value for name, value in PRESETS[preset].items() if name != 'description'})
    for name in values:
        if name not in DEFAULTS:
            raise AlsaXrunHeadroomError(f'{name}: is not a known field')
    setup.update(values)

    for name in BOOLEANS:
        if type(setup[name]) is not bool:
            raise AlsaXrunHeadroomError(f'{name}: must be true or false')
    if setup['allow_xrun_unsafe_buffer']:
        raise AlsaXrunHeadroomError('allow_xrun_unsafe_buffer: unsafe buffers cannot be allowed')
    if _integer(setup['sample_rate_hz'], 'sample_rate_hz') not in SAMPLE_RATES_HZ:
        raise AlsaXrunHeadroomError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}")
    for name, limits in INTEGERS.items():
        _in_range(_integer(setup[name], name), name, limits)
    for name, limits in NUMBERS.items():
        if setup[name] is not None or name not in ('fb_hz', 'sub_hpf_hz'):
            setup[name] = _in_range(_number(setup[name], name), name, limits)
    minutes = setup['session_minutes'] = _number(setup['session_minutes'], 'session_minutes')
    if minutes <= 0:
        raise AlsaXrunHeadroomError('session_minutes: must be above 0')
    if minutes > MAX_SESSION_MINUTES:
        raise AlsaXrunHeadroomError('session_minutes: is above the 4-hour play cap of 240 minutes')
    _choice(setup['host_cpu_tier'], 'host_cpu_tier', tuple(TIER_TIME))

    if _choice(setup['enclosure_type'], 'enclosure_type', ENCLOSURE_TYPES) == 'ported':
        if setup['fb_hz'] is None:
            raise AlsaXrunHeadroomError('fb_hz: the port tuning is required for a ported enclosure')
        floor = subsonic_floor_hz(setup['fb_hz'])
        if setup['sub_hpf_hz'] is None:
            setup['sub_hpf_hz'] = floor
        elif setup['sub_hpf_hz'] < floor:
            raise AlsaXrunHeadroomError(f"sub_hpf_hz: must be at least {floor:g} Hz for a port tuned to "
                                        f"{setup['fb_hz']:g} Hz")
    else:
        setup['fb_hz'] = None               # for example left over from a ported preset
        if setup['sub_hpf_hz'] is None:
            setup['sub_hpf_hz'] = SEALED_HPF_HZ
    return setup


# ---- estimates -----------------------------------------------------------------------------------
def estimate_compute_ms(host_cpu_tier, chunksize, channel_count, biquad_count, fir_taps):
    """Estimated time to process one chunk, in ms, on one core.

    IIR: channels * biquads * chunksize * IIR_NS. FIR, per channel, with uniform partitions of one chunk: a forward and
    an inverse FFT of N = 2 * chunksize points, 2 * N * log2(N) * FFT_NS, and ceil(taps / chunksize) partitions of
    (chunksize + 1) bins at MAC_NS. The sum is multiplied by TIER_TIME.
    """
    per_channel = biquad_count * chunksize * IIR_NS
    if fir_taps:
        points = 2 * chunksize
        partitions = -(-fir_taps // chunksize)
        per_channel += 2 * points * math.log2(points) * FFT_NS + partitions * (chunksize + 1) * MAC_NS
    return channel_count * per_channel * TIER_TIME[host_cpu_tier] / 1e6


def _utilization_pct(setup, chunksize):
    compute = estimate_compute_ms(setup['host_cpu_tier'], chunksize, setup['channel_count'], setup['biquad_count'],
                                  setup['fir_taps'])
    return 100.0 * compute / ((chunksize / setup['sample_rate_hz']) * 1000.0)


def _recommend(setup, utilization):
    """The minimum of the tier; with a high load now, at least doubled, and on until the estimate is in budget."""
    chunk = TIER_MIN_CHUNKSIZE[setup['host_cpu_tier']]
    if not setup['rt_prio_enabled']:
        chunk = max(chunk, NON_RT_MIN_CHUNKSIZE)
    if utilization > CPU_BUDGET_PCT:
        chunk *= 2
        while chunk < MAX_CHUNKSIZE and _utilization_pct(setup, chunk) > CPU_BUDGET_PCT:
            chunk *= 2
    return {'recommended_chunksize': chunk, 'recommended_queuelimit': max(setup['queuelimit'], 4),
            'recommended_target_level': 2 * chunk,
            'recommended_enable_rate_adjust': setup['async_clock_drift_ppm'] > 0.0,
            'recommended_cpu_period_utilization_pct': _utilization_pct(setup, chunk)}


def _measure(setup):
    rate, chunk, target = setup['sample_rate_hz'], setup['chunksize'], setup['target_level']
    period_ms = (chunk / rate) * 1000.0
    drift = rate * (setup['async_clock_drift_ppm'] / 1e6)
    minutes = None
    if not setup['enable_rate_adjust'] and drift > 0.0:
        minutes = (max(chunk, target) / drift) / 60.0
        if not math.isfinite(minutes):      # a drift that is practically zero
            minutes = None
    compute = estimate_compute_ms(setup['host_cpu_tier'], chunk, setup['channel_count'], setup['biquad_count'],
                                  setup['fir_taps'])
    utilization = 100.0 * compute / period_ms

    flags = []
    if minutes is not None and minutes < setup['session_minutes']:
        flags.append(DRIFT_FLAG)
    if utilization > CPU_BUDGET_PCT or (period_ms < MIN_NON_RT_PERIOD_MS and not setup['rt_prio_enabled']):
        flags.append(CPU_FLAG)
    if not flags:                           # a short period without real-time priority is already CPU_FLAG
        flags.append(SAFE_FLAG)
    if not setup['rt_prio_enabled'] and chunk < TINY_CHUNK:
        flags.append(TINY_FLAG)
    if setup['session_minutes'] <= MAX_SESSION_MINUTES:
        flags.append(PLAY_CAP_FLAG)
    return {
        'period_ms': period_ms, 'queue_ms': (setup['queuelimit'] * chunk / rate) * 1000.0,
        'target_level_ms': (target / rate) * 1000.0, 'drift_samples_per_sec': drift,
        'session_drift_samples': drift * (setup['session_minutes'] * 60.0), 'minutes_until_clock_xrun': minutes,
        'est_compute_ms': compute, 'cpu_period_utilization_pct': utilization, **_recommend(setup, utilization),
        'flags': flags}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _emitted_buffers(setup, measured):
    """(the buffer settings for the configuration, notes on what was changed)."""
    names = ('chunksize', 'queuelimit', 'target_level', 'enable_rate_adjust')
    risks = [flag for flag in measured['flags'] if flag in (DRIFT_FLAG, CPU_FLAG, TINY_FLAG)]
    notes = []
    if risks:
        buffers = {name: measured[f'recommended_{name}'] for name in names}
        notes.append(f"Recommended buffer settings are used because of {', '.join(risks)}.")
        if measured['recommended_cpu_period_utilization_pct'] > CPU_BUDGET_PCT:
            notes.append(f'No chunksize brings the estimated CPU load under {CPU_BUDGET_PCT:g} %: use fewer filters '
                         'or channels, or a faster host.')
        return buffers, notes
    buffers = {name: setup[name] for name in names}
    target, chunk = buffers['target_level'], buffers['chunksize']
    limit = (4 + buffers['queuelimit']) * chunk         # checked by CamillaDSP 4.1 for ALSA playback
    if target > limit:
        notes.append(f'target_level {target} is above the {limit} that CamillaDSP accepts here; {2 * chunk} is used.')
    elif target < chunk and buffers['enable_rate_adjust']:
        notes.append(f'target_level {target} is less than one chunk; {2 * chunk} is used.')
    if notes:
        buffers['target_level'] = 2 * chunk
    return buffers, notes


def _config(setup, buffers):
    outputs = setup['channel_count']
    config = {
        'title': 'ALSA buffer headroom, cut-only',
        'devices': {
            'samplerate': setup['sample_rate_hz'], **buffers,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': {
            'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
                'type': 'ButterworthHighpass', 'freq': setup['sub_hpf_hz'], 'order': 4}},
            'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': setup['limiter_db'],
                                                                 'soft_clip': False}}}}
    steps = []
    if outputs != 2:                        # left and right in turn; the sum for one output stays below 0 dB
        routes = [[(0, -6.1), (1, -6.1)]] if outputs == 1 else [[(index % 2, 0.0)] for index in range(outputs)]
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': outputs},
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain, 'inverted': False}
                                                   for channel, gain in sources]}
                        for dest, sources in enumerate(routes)]}}
        steps.append({'type': 'Mixer', 'name': 'outputs'})
    steps.append({'type': 'Filter', 'channels': list(range(outputs)), 'names': ['subsonic_highpass',
                                                                                'output_limiter']})
    config['pipeline'] = steps
    return config


def _assert_config_safe(config, fb_hz=None):
    """Refuse a boost, a limiter that is out of range or not last, and any linter finding. Returns the lint report."""
    try:
        filters, outputs = config['filters'], config['devices']['playback']['channels']
        gains = [source.get('gain', 0.0) for mixer in config.get('mixers', {}).values()
                 for target in mixer['mapping'] for source in target['sources']]
        gains += [item['parameters']['gain'] for item in filters.values() if 'gain' in item['parameters']]
        limits = [item['parameters']['clip_limit'] for item in filters.values() if item['type'] == 'Limiter']
        last = {channel: step['names'][-1] for step in config['pipeline'] if step['type'] == 'Filter'
                for channel in step['channels']}
        limited = all(filters[last[index]]['type'] == 'Limiter' for index in range(outputs))
    except (KeyError, IndexError, TypeError, AttributeError):
        raise AlsaXrunHeadroomError('config: is not a configuration of build_camilladsp_config') from None
    if any(_number(gain, 'config') > 0 for gain in gains):
        raise AlsaXrunHeadroomError('config: a boost is refused')
    for limit in limits:
        _in_range(_number(limit, 'config'), 'config: clip_limit', NUMBERS['limiter_db'])
    if not limited:
        raise AlsaXrunHeadroomError('config: every output must end with a limiter')
    ported = {} if fb_hz is None else {'ported_sub_channels': list(range(outputs)), 'port_tuning_hz': fb_hz}
    try:
        lint = lint_dsp_config(config, **ported)
    except DspLinterError as error:
        raise AlsaXrunHeadroomError(f'config: {error}') from None
    if lint['verdict'] != 'pass':
        raise AlsaXrunHeadroomError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    return json.dumps(value, allow_nan=False)           # a JSON scalar is a YAML scalar


def _yaml_lines(value, indent=0):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def render_yaml(config, fb_hz=None):
    """The YAML text of a configuration. It is checked again first; give ``fb_hz`` for a ported enclosure."""
    _assert_config_safe(config, fb_hz)
    return '\n'.join(_yaml_lines(config)) + '\n'


def analyze(preset=None, **values):
    """The full report of one setup, with the linted configuration, as a dict for strict JSON."""
    setup = validate(preset, **values)
    measured = _measure(setup)
    buffers, notes = _emitted_buffers(setup, measured)
    config = _config(setup, buffers)
    lint = _assert_config_safe(config, setup['fb_hz'])
    return {
        'schema_version': SCHEMA_VERSION, 'status': 'pass' if measured['flags'][0] == SAFE_FLAG
        and TINY_FLAG not in measured['flags'] else 'warn', 'preset': preset, 'inputs': setup, **measured,
        'config_notes': notes, 'dsp_linter': {key: lint[key] for key in ('verdict', 'safe', 'violations', 'warnings')},
        'camilladsp_config': config, 'camilladsp_yaml': render_yaml(config, setup['fb_hz'])}


def build_camilladsp_config(preset=None, **values):
    """Only the CamillaDSP configuration of ``analyze``, as a dict."""
    return analyze(preset, **values)['camilladsp_config']


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    setup, minutes = report['inputs'], report['minutes_until_clock_xrun']
    if minutes is not None:
        clock = f'in {minutes:.1f} minutes'
    elif setup['enable_rate_adjust']:
        clock = 'none, rate adjust absorbs the drift'
    else:
        clock = 'none, no drift'
    rows = (
        ('Host', f"{setup['host_cpu_tier']}, real-time priority {'on' if setup['rt_prio_enabled'] else 'off'}"),
        ('Period', f"{report['period_ms']:.2f} ms ({setup['chunksize']} frames at {setup['sample_rate_hz']} Hz)"),
        ('Queue', f"{report['queue_ms']:.2f} ms, target level {report['target_level_ms']:.2f} ms"),
        ('Clock drift', f"{report['drift_samples_per_sec']:.2f} samples/s, {report['session_drift_samples']:.0f} in "
                        f"{setup['session_minutes']:g} minutes"),
        ('Clock XRUN', clock),
        ('CPU (estimate)', f"{report['est_compute_ms']:.3f} ms, {report['cpu_period_utilization_pct']:.1f} % of the "
                           'period'),
        ('Recommended', f"chunksize {report['recommended_chunksize']}, queuelimit {report['recommended_queuelimit']}, "
                        f"target_level {report['recommended_target_level']}, enable_rate_adjust "
                        f"{json.dumps(report['recommended_enable_rate_adjust'])}"),
        ('DSP linter', report['dsp_linter']['verdict']))
    return '\n'.join([f"ALSA XRUN headroom: {report['status'].upper()}",
                      *(f'  {label:<15} {text}' for label, text in rows), 'Flags:',
                      *(f'  {flag}' for flag in report['flags']),
                      *(f'Note: {note}' for note in report['config_notes'])])


def _yaml_text(report):
    return '\n'.join([
        '# Offline proposal: replace both device placeholders, and check the channel order with the amplifiers off.',
        '# Every output is full-range above the subsonic high-pass: there is no crossover for a bare tweeter.',
        *(['# Rate adjust needs a capture device with a tunable clock (ALSA Loopback, USB gadget) or an async resampler.']
          if report['camilladsp_config']['devices']['enable_rate_adjust'] else []),
        *(f'# NOTE: {note}' for note in report['config_notes']), report['camilladsp_yaml'].rstrip('\n')])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.alsa_xrun_headroom_engine', allow_abbrev=False,
        description='USB DAC clock drift, ALSA XRUN and CamillaDSP buffer headroom. Read-only.',
        epilog='Exit status: 0 for a report, also one with warnings; 2 for refused or invalid values.')
    parser.add_argument('--preset', metavar='NAME', help=f'default: {DEFAULT_PRESET}; other options override its values')
    parser.add_argument('--list-presets', action='store_true', help='print the presets')
    parser.add_argument('--json', action='store_true', help='print JSON, which includes the YAML text')
    parser.add_argument('--emit-yaml', action='store_true', help='print a CamillaDSP configuration')
    for name in DEFAULTS:
        option = '--' + name.replace('_', '-')
        if name == 'allow_xrun_unsafe_buffer':
            parser.add_argument(option, action='store_true', default=None, help='always refused')
        elif name in BOOLEANS:
            parser.add_argument(option, action=argparse.BooleanOptionalAction, default=None)
        elif name in ('host_cpu_tier', 'enclosure_type'):
            parser.add_argument(option, metavar='NAME',
                                help=', '.join(TIER_TIME if name == 'host_cpu_tier' else ENCLOSURE_TYPES))
        else:
            whole = name in INTEGERS or name == 'sample_rate_hz'
            parser.add_argument(option, type=int if whole else float, metavar='N')
    return parser


def main(argv=None):
    """Run the command line and return the exit status."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        if options.json:
            print(json.dumps(PRESETS, indent=2, allow_nan=False))
        else:
            print('\n'.join(f"{name:<46} {item['description']}" for name, item in PRESETS.items()))
        return 0
    values = {name: getattr(options, name) for name in DEFAULTS if getattr(options, name) is not None}
    try:
        report = analyze(DEFAULT_PRESET if options.preset is None else options.preset, **values)
    except AlsaXrunHeadroomError as error:
        print(f'error: refused: {error}', file=sys.stderr)
        return 2
    if options.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print(_yaml_text(report) if options.emit_yaml else _report_text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
