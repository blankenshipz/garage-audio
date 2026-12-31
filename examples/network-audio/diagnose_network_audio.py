#!/usr/bin/env python3
"""Diagnose dropouts of network speakers in a garage: Wi-Fi link, stream bandwidth and jitter buffer.

Read-only and standard library only: nothing uses the network and no file is written. The result is printed.

  python3 examples/network-audio/diagnose_network_audio.py --preset detached-garage-weak-wifi
  python3 examples/network-audio/diagnose_network_audio.py --preset congested-24ghz-shop --rssi-dbm -71 --jitter-ms 25
  python3 examples/network-audio/diagnose_network_audio.py --preset wired-gigabit --format json

The values of a preset are ILLUSTRATIVE ASSUMPTIONS and not measurements. Replace them with your own by the options.
Every figure and verdict comes from garage_audio.network_audio_advisor: plan_stream_bandwidth, evaluate_wifi_link and
evaluate_jitter_buffer. audit_network_audio_plan checks each of the three results.

A measured RSSI: the advisor estimates the signal and has no input for a measured one. With --rssi-dbm this script
judges your reading itself, as a separate check with the limits of the advisor. The estimate stays as it is, and both
count in the overall status.

Not modelled by the advisor: clock drift between rooms. Channel width and congestion are no inputs either; they only
enter through --link-type and --measured-throughput-mbps.

Exit status: 0 if the overall status is pass or warn; 1 if it is fail; 2 on invalid arguments.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import network_audio_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
DEFAULT_PRESET = 'wired-gigabit'
SEVERITY = ('pass', 'warn', 'fail')
# The advisor has no limits for a measured RSSI. This is a choice of this script against typing errors: from the lowest
# noise floor that the advisor accepts up to 0 dBm, so that a forgotten minus sign is refused.
MEASURED_RSSI_DBM = (advisor.NOISE_DBM[0], 0.0)

ASSUMPTIONS_NOTE = ('The values of the preset are illustrative assumptions, not measurements. Replace them with your '
                    'own readings before you decide anything.')
PLANNING_NOTE = 'All results are planning figures, not measurements.'
CLOCK_DRIFT_NOTE = ('Clock drift between rooms is not modelled by the advisor. Dropouts are judged through packet '
                    'loss, buffer and link status only.')
CHANNEL_NOTE = ('Channel width and congestion are no inputs of the advisor. They only enter through link_type and '
                'measured_throughput_mbps.')
WIRED_NOTE = ('The streams use a wire, so this Wi-Fi link does not carry them. It stands for other devices, such as '
              'the phone that controls the music, and still counts in the overall status.')
MEASURED_NOTE = ('Measured override, judged by this script with the thresholds of the advisor. The advisor itself only '
                 'estimates the RSSI. The estimate is unchanged, and both count in the overall status.')

# Section: function of the advisor. In the order of the output.
FUNCTIONS = {'wifi_link': advisor.evaluate_wifi_link, 'stream_bandwidth': advisor.plan_stream_bandwidth,
             'jitter_buffer': advisor.evaluate_jitter_buffer}

# ILLUSTRATIVE ASSUMPTIONS, not measurements: the payloads for the three functions.
PRESETS = {
    'wired-gigabit': {
        'description': 'Four zones of uncompressed audio on gigabit Ethernet; Wi-Fi only for the phone in the garage.',
        'wifi_link': {'band_ghz': 5, 'distance_m': 6, 'obstacles': ['drywall']},
        'stream_bandwidth': {'codec': 'pcm', 'sample_rate_hz': 48000, 'bit_depth': 24, 'zone_count': 4,
                             'link_type': 'ethernet_1000'},
        'jitter_buffer': {'rtt_ms': 1, 'jitter_p99_ms': 1, 'packet_loss_pct': 0, 'configured_buffer_ms': 150,
                          'multi_room_sync': True, 'sample_rate_hz': 48000},
    },
    'detached-garage-weak-wifi': {
        'description': 'Two speakers in a detached garage on the 2.4 GHz Wi-Fi of the house, through two inner walls, '
                       'the outer wall and the closed metal door.',
        'wifi_link': {'band_ghz': 2.4, 'distance_m': 30,
                      'obstacles': ['drywall', 'drywall', 'insulated_exterior_wall', 'metal_garage_door']},
        'stream_bandwidth': {'codec': 'flac', 'sample_rate_hz': 44100, 'bit_depth': 16, 'zone_count': 2,
                             'link_type': 'wifi_4', 'measured_throughput_mbps': 10},
        'jitter_buffer': {'rtt_ms': 12, 'jitter_p99_ms': 35, 'packet_loss_pct': 3, 'configured_buffer_ms': 150,
                          'multi_room_sync': True, 'sample_rate_hz': 44100},
    },
    'congested-24ghz-shop': {
        'description': 'Two speakers on busy 2.4 GHz Wi-Fi in a shop, with Bluetooth and electrical noise from tools.',
        'wifi_link': {'band_ghz': 2.4, 'distance_m': 8, 'obstacles': ['drywall'], 'bluetooth_coexistence': True,
                      'shop_emi_risk': True},
        'stream_bandwidth': {'codec': 'flac', 'sample_rate_hz': 48000, 'bit_depth': 24, 'zone_count': 2,
                             'link_type': 'wifi_4', 'measured_throughput_mbps': 20},
        'jitter_buffer': {'rtt_ms': 8, 'jitter_p99_ms': 15, 'packet_loss_pct': 0.8, 'configured_buffer_ms': 150,
                          'multi_room_sync': True, 'sample_rate_hz': 48000},
    },
}

# Name of the option in argparse: the (section, field) pairs that it replaces.
OVERRIDES = {
    'band_ghz': [('wifi_link', 'band_ghz')],
    'distance_m': [('wifi_link', 'distance_m')],
    'obstacles': [('wifi_link', 'obstacles')],
    'noise_floor_dbm': [('wifi_link', 'noise_floor_dbm')],
    'bluetooth': [('wifi_link', 'bluetooth_coexistence')],
    'shop_emi': [('wifi_link', 'shop_emi_risk')],
    'codec': [('stream_bandwidth', 'codec')],
    'zone_count': [('stream_bandwidth', 'zone_count')],
    'link_type': [('stream_bandwidth', 'link_type')],
    'measured_throughput_mbps': [('stream_bandwidth', 'measured_throughput_mbps')],
    'sample_rate_hz': [('stream_bandwidth', 'sample_rate_hz'), ('jitter_buffer', 'sample_rate_hz')],
    'rtt_ms': [('jitter_buffer', 'rtt_ms')],
    'jitter_ms': [('jitter_buffer', 'jitter_p99_ms')],
    'packet_loss_pct': [('jitter_buffer', 'packet_loss_pct')],
    'buffer_ms': [('jitter_buffer', 'configured_buffer_ms')],
    'multi_room_sync': [('jitter_buffer', 'multi_room_sync')],
}


# ---- diagnosis -----------------------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=SEVERITY.index)


def build_payloads(preset, overrides):
    """{section: payload} of a preset with the overrides on top. The preset itself is not changed."""
    payloads = {section: dict(PRESETS[preset][section]) for section in FUNCTIONS}
    if 'link_type' in overrides:    # the throughput of the preset belongs to the link of the preset
        payloads['stream_bandwidth'].pop('measured_throughput_mbps', None)
    for name, value in overrides.items():
        for section, field in OVERRIDES[name]:
            payloads[section][field] = value
    return payloads


def check_measured_rssi(rssi, wifi):
    """Judge a measured RSSI with the limits of the advisor and the noise floor of its result ``wifi``."""
    noise = wifi['effective_noise_floor_dbm']
    snr = round(rssi - noise, 6) + 0.0      # as the advisor rounds
    checks = []
    for name, label, value, unit, minimum, target in (
            ('measured_rssi', 'measured signal (RSSI)', rssi, 'dBm', advisor.MIN_RSSI_DBM, advisor.TARGET_RSSI_DBM),
            ('measured_snr', 'signal-to-noise ratio from the measured signal', snr, 'dB', advisor.MIN_SNR_DB,
             advisor.TARGET_SNR_DB)):
        status, message = 'pass', f'The {label} is {value:.10g} {unit}'
        if value < minimum:
            status, message = 'fail', f'{message}, below the minimum of {minimum:.10g} {unit}'
        elif value < target:
            status, message = 'warn', f'{message}; at least {target:.10g} {unit} is recommended'
        checks.append({'name': name, 'status': status, 'message': message + '.'})
    return {'source': 'measured_override', 'note': MEASURED_NOTE, 'status': worst(row['status'] for row in checks),
            'measured_rssi_dbm': rssi, 'effective_noise_floor_dbm': noise, 'measured_snr_db': snr,
            'estimated_rssi_dbm': wifi['rssi_dbm'],
            'measured_minus_estimated_db': round(rssi - wifi['rssi_dbm'], 6) + 0.0,
            'minimum_rssi_dbm': advisor.MIN_RSSI_DBM, 'target_rssi_dbm': advisor.TARGET_RSSI_DBM,
            'minimum_snr_db': advisor.MIN_SNR_DB, 'target_snr_db': advisor.TARGET_SNR_DB, 'checks': checks,
            'warnings': [row['message'] for row in checks if row['status'] == 'warn'],
            'violations': [row['message'] for row in checks if row['status'] == 'fail']}


def diagnose(preset, overrides=None, measured_rssi_dbm=None):
    """The whole diagnosis as plain JSON data."""
    overrides = overrides or {}
    payloads = build_payloads(preset, overrides)
    results = {section: function(payloads[section]) for section, function in FUNCTIONS.items()}
    audits = {section: advisor.audit_network_audio_plan(
        {'function': function.__name__, 'payload': payloads[section]}, results[section])
        for section, function in FUNCTIONS.items()}
    measured = None if measured_rssi_dbm is None else check_measured_rssi(measured_rssi_dbm, results['wifi_link'])
    judged = [*results.values(), *([measured] if measured else [])]
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'network_audio_diagnosis', 'applied': False,
        'live_sound_changed': False, 'module': advisor.__name__, 'preset': preset,
        'preset_description': PRESETS[preset]['description'], 'overrides': overrides, 'inputs': payloads,
        'overall_status': worst(report['status'] for report in judged), 'results': results,
        'measured_rssi_check': measured, 'audits': audits, 'assumptions_note': ASSUMPTIONS_NOTE,
        'planning_note': PLANNING_NOTE, 'clock_drift_note': CLOCK_DRIFT_NOTE, 'channel_note': CHANNEL_NOTE}


# ---- table ---------------------------------------------------------------------------------------
def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_long_words=False, break_on_hyphens=False)


def _yes(value):
    return 'yes' if value else 'no'


def _section(title, status, rows):
    return ['', f'{title}: {status.upper()}', *(f'  {label:<27}{value}' for label, value in rows)]


def _wifi_rows(report, audit):
    given = report['inputs']
    obstacles = [f"{row['count']} x {row['type']} ({row['loss_db']:.10g} dB)" for row in report['obstacle_breakdown']]
    return [('Band and distance', f"{given['band_ghz']:.10g} GHz, {given['distance_m']:.10g} m"),
            ('Free-space loss', f"{report['fspl_db']:.2f} dB"),
            ('Obstacle loss', f"{report['obstacle_loss_db']:.10g} dB"),
            *(('', text) for text in obstacles),
            ('Estimated RSSI', f"{report['rssi_dbm']:.2f} dBm (minimum {report['minimum_rssi_dbm']:.10g}, target "
                               f"{report['target_rssi_dbm']:.10g})"),
            ('Effective noise floor', f"{report['effective_noise_floor_dbm']:.10g} dBm (including "
                                      f"{report['emi_noise_penalty_db']:.10g} dB for shop EMI)"),
            ('Estimated SNR', f"{report['snr_db']:.2f} dB (minimum {report['minimum_snr_db']:.10g}, target "
                              f"{report['target_snr_db']:.10g})"),
            ('Bluetooth active', _yes(given['bluetooth_coexistence'])),
            ('Audit ok', _yes(audit['ok']))]


def _measured_rows(check):
    return [('Measured RSSI', f"{check['measured_rssi_dbm']:.10g} dBm (minimum {check['minimum_rssi_dbm']:.10g}, "
                              f"target {check['target_rssi_dbm']:.10g})"),
            ('SNR from it', f"{check['measured_snr_db']:.10g} dB (minimum {check['minimum_snr_db']:.10g}, target "
                            f"{check['target_snr_db']:.10g})"),
            ('Measured minus estimated', f"{check['measured_minus_estimated_db']:+.2f} dB")]


def _stream_rows(report, audit, stated):
    """``stated`` says whether the user gave the measured throughput, and not the preset."""
    given = report['inputs']
    source = {'lookup': 'planning table of the advisor',
              'measured': 'measured' if stated else 'assumed reading of the preset'}[report['throughput_source']]
    return [('Streams', f"{given['zone_count']} x {given['codec']}, {given['sample_rate_hz']} Hz, "
                        f"{given['bit_depth']} bit, {given['channels']} channels"),
            ('Link type', given['link_type']),
            ('One stream on the wire', f"{report['wire_kbps_per_stream']:.2f} kbps"),
            ('All zones', f"{report['aggregate_mbps']:.2f} Mbps"),
            ('Practical throughput', f"{report['practical_throughput_mbps']:.10g} Mbps ({source})"),
            ('Usable throughput', f"{report['usable_throughput_mbps']:.10g} Mbps (airtime factor "
                                  f"{report['airtime_factor']:.10g})"),
            ('Utilization', f"{report['utilization_pct']:.2f} % (pass up to {report['max_pass_utilization_pct']:.10g}, "
                            f"warn up to {report['max_warn_utilization_pct']:.10g})"),
            ('Headroom', f"{report['headroom_mbps']:.2f} Mbps"),
            ('Audit ok', _yes(audit['ok']))]


def _buffer_rows(report, audit):
    given = report['inputs']
    return [('Round trip / p99 jitter', f"{given['rtt_ms']:.10g} ms / {given['jitter_p99_ms']:.10g} ms"),
            ('Packet loss', f"{given['packet_loss_pct']:.10g} %"),
            ('Multi-room sync', _yes(given['multi_room_sync'])),
            ('Configured buffer', f"{given['configured_buffer_ms']:.10g} ms ({report['configured_buffer_frames']:.10g} "
                                  f"frames at {given['sample_rate_hz']} Hz)"),
            ('Minimum safe buffer', f"{report['min_safe_buffer_ms']:.10g} ms"),
            ('Recommended buffer', f"{report['recommended_buffer_ms']} ms or more"),
            ('Headroom ratio', f"{report['headroom_ratio']:.2f} (target {report['target_headroom_ratio']:.10g})"),
            ('Audit ok', _yes(audit['ok']))]


def render_table(data):
    results, audits, measured = data['results'], data['audits'], data['measured_rssi_check']
    lines = ['Network audio diagnosis', '', f"Preset: {data['preset']}", *_wrap(data['preset_description'], '  '),
             *_wrap(f'ILLUSTRATIVE ASSUMPTIONS: {ASSUMPTIONS_NOTE}', '  ')]
    changed = dict(data['overrides'])
    if measured:
        changed['rssi_dbm'] = measured['measured_rssi_dbm']
    if changed:
        lines.append('Overrides:')
        for name, value in changed.items():
            shown = _yes(value) if isinstance(value, bool) else \
                ', '.join(value) or 'none' if isinstance(value, list) else value
            lines += _wrap(f'{name} = {shown}', '  ', '    ')
    lines += ['', f"OVERALL STATUS: {data['overall_status'].upper()}"]

    lines += _section('Wi-Fi RF link (estimate)', results['wifi_link']['status'],
                      _wifi_rows(results['wifi_link'], audits['wifi_link']))
    if data['inputs']['stream_bandwidth']['link_type'] not in advisor.WIFI_LINKS:
        lines += _wrap(WIRED_NOTE, '  ')
    if measured:
        lines += _section('Measured RSSI (override)', measured['status'], _measured_rows(measured))
        lines += _wrap(MEASURED_NOTE, '  ')
    lines += _section('Stream bandwidth', results['stream_bandwidth']['status'],
                      _stream_rows(results['stream_bandwidth'], audits['stream_bandwidth'],
                                   'measured_throughput_mbps' in data['overrides']))
    lines += _section('Jitter buffer', results['jitter_buffer']['status'],
                      _buffer_rows(results['jitter_buffer'], audits['jitter_buffer']))

    judged = [*results.values(), *([measured] if measured else [])]
    advice = dict.fromkeys(text for report in results.values() for text in report['recommendations'])
    for title, texts in (('Violations', [text for report in judged for text in report['violations']]),
                         ('Warnings', [text for report in judged for text in report['warnings']]),
                         ('Recommendations', advice),
                         ('Notes', [PLANNING_NOTE, CLOCK_DRIFT_NOTE, CHANNEL_NOTE, advisor.SAFETY_NOTE])):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines) + '\n'


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit):
    """An argparse type: a finite decimal number within ``limits``. Refuses NaN and infinities."""
    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not limits[0] <= value <= limits[1]:     # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {limits[0]:.10g} to {limits[1]:.10g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


def whole_number(limits):
    def parse(text):
        if not re.fullmatch('[0-9]{1,9}', text) or not limits[0] <= int(text) <= limits[1]:
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a whole number from {limits[0]} to {limits[1]}')
        return int(text)
    return parse


def band(text):
    value = number((0.0, max(advisor.BANDS_GHZ)), 'GHz')(text)
    if value not in advisor.BANDS_GHZ:
        raise argparse.ArgumentTypeError(
            f"{text[:20]!r} is not one of {', '.join(f'{item:.10g}' for item in advisor.BANDS_GHZ)}")
    return value


def obstacle_list(text):
    """A comma list of obstacle types; ``none`` stands for no obstacle."""
    if text == 'none':
        return []
    names = [name.strip() for name in text.split(',')]
    for name in names:
        if name not in advisor.OBSTACLE_LOSS_DB:
            raise argparse.ArgumentTypeError(
                f"{name[:40]!r} is not one of {', '.join(advisor.OBSTACLE_LOSS_DB)}, or none")
    return names


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, f'error: {message}\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Diagnose dropouts of network speakers in a garage. Read-only: uses no network, writes no file.',
        epilog=f'presets (illustrative assumptions, not measurements):\n{presets}\n\n'
               'Overrides replace single values of the preset. They are not checked against each other, for example\n'
               '--band-ghz against --link-type. With --link-type, the measured throughput of the preset is dropped,\n'
               'because it belongs to the old link.\n\n'
               f'{textwrap.fill(CLOCK_DRIFT_NOTE, WIDTH)}\n{textwrap.fill(CHANNEL_NOTE, WIDTH)}\n\n'
               'exit status:\n  0  the overall status is pass or warn\n  1  the overall status is fail\n'
               '  2  invalid arguments')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the starting values (default: %(default)s)')
    parser.add_argument('--format', choices=('table', 'json'), default='table',
                        help='the output format (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and exit')

    flag = argparse.BooleanOptionalAction
    group = parser.add_argument_group('overrides: Wi-Fi link')
    group.add_argument('--rssi-dbm', type=number(MEASURED_RSSI_DBM, 'dBm'), metavar='DBM',
                       help='a MEASURED signal at the speaker, judged in addition to the estimate with the thresholds '
                            'of the advisor')
    group.add_argument('--noise-floor-dbm', type=number(advisor.NOISE_DBM, 'dBm'), metavar='DBM',
                       help='noise floor without shop equipment')
    group.add_argument('--band-ghz', type=band, metavar='GHZ', help='2.4, 5 or 6')
    group.add_argument('--distance-m', type=number(advisor.DISTANCE_M, 'm'), metavar='M',
                       help='from the access point to the speaker')
    group.add_argument('--obstacles', type=obstacle_list, metavar='LIST',
                       help=f"comma list, a type can be repeated: {', '.join(advisor.OBSTACLE_LOSS_DB)}; or none")
    group.add_argument('--bluetooth', action=flag, help='whether Bluetooth is active nearby')
    group.add_argument('--shop-emi', action=flag,
                       help=f'whether shop equipment runs; raises the noise floor by '
                            f'{advisor.EMI_NOISE_PENALTY_DB:.10g} dB')

    group = parser.add_argument_group('overrides: stream bandwidth')
    group.add_argument('--codec', choices=advisor.CODECS)
    group.add_argument('--zone-count', type=whole_number(advisor.ZONES), metavar='N')
    group.add_argument('--link-type', choices=tuple(advisor.PRACTICAL_THROUGHPUT_MBPS),
                       help='the slowest link that all streams share')
    group.add_argument('--measured-throughput-mbps', type=number(advisor.THROUGHPUT_MBPS, 'Mbps'), metavar='MBPS',
                       help='replaces the table value for the link type')
    group.add_argument('--sample-rate-hz', type=whole_number(advisor.SAMPLE_RATES_HZ), metavar='HZ',
                       help='also used for the frames of the jitter buffer')

    group = parser.add_argument_group('overrides: jitter buffer')
    group.add_argument('--jitter-ms', type=number(advisor.DELAY_MS, 'ms'), metavar='MS', help='p99 jitter')
    group.add_argument('--rtt-ms', type=number(advisor.DELAY_MS, 'ms'), metavar='MS', help='round trip')
    group.add_argument('--packet-loss-pct', type=number(advisor.LOSS_PCT, '%'), metavar='PCT')
    group.add_argument('--buffer-ms', type=number(advisor.BUFFER_MS, 'ms'), metavar='MS',
                       help='configured playback buffer')
    group.add_argument('--multi-room-sync', action=flag, help='whether several rooms play in sync')
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_presets:
        for name, preset in PRESETS.items():
            print(f"{name}: {preset['description']}")
        return 0
    overrides = {name: getattr(args, name) for name in OVERRIDES if getattr(args, name) is not None}
    try:
        data = diagnose(args.preset, overrides, args.rssi_dbm)
    except advisor.NetworkAudioAdvisorError as error:
        parser.error(error.message)
    if args.format == 'json':
        print(json.dumps(data, indent=2, allow_nan=False))
    else:
        print(render_table(data), end='')
    return 1 if data['overall_status'] == 'fail' else 0


if __name__ == '__main__':
    sys.exit(main())
