#!/usr/bin/env python3
"""Audit a streaming setup for the garage: stream bandwidth, Wi-Fi link and jitter buffer of AirPlay 2, Spotify Connect,
Snapcast or Dante/AoIP.

Read-only and standard library only: nothing uses the network and no file is written. The result is printed.

  python3 examples/network-audio/audit_network_audio.py --preset wired-gigabit-garage-hub
  python3 examples/network-audio/audit_network_audio.py --preset wifi-mesh-hop-jitter --configured-buffer-ms 1000
  python3 examples/network-audio/audit_network_audio.py --preset weak-detached-garage-24ghz --obstacles drywall,brick:2
  python3 examples/network-audio/audit_network_audio.py --preset cross-vlan-no-mdns-reflector --json

The values of the presets are ILLUSTRATIVE and not measurements. Replace them with your own by the options.
Every figure and verdict comes from garage_audio.network_audio_advisor, whose docstring has the formulas and limits, and
audit_network_audio_plan checks every result. The overall status is the worst status of the advisor.

What the advisor does NOT judge: discovery by multicast or mDNS, VLANs, IGMP snooping, QoS, mesh hops as such, Dante
clocking and clock drift. Presets state such conditions, and the report lists them as "not checked". They never change
the status: a FAIL always comes from the stated throughput, signal, jitter, loss or buffer.

A Wi-Fi link is judged only if --link-type is Wi-Fi. With a wire the section is left out, and Wi-Fi options are refused.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input (or if the audit refuses a result), with one line
"error: ..." on stderr.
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
DEFAULT_PRESET = 'wired-gigabit-garage-hub'
SEVERITY = ('pass', 'warn', 'fail')

ILLUSTRATIVE_NOTE = 'The preset values are ILLUSTRATIVE and not measurements. Replace them with your own readings.'
NOT_CHECKED_LABEL = 'NOT CHECKED by the advisor (only stated by the preset, no effect on the status)'
ADVISOR_LIMITS = (
    'The advisor does not model multicast, mDNS/Bonjour discovery, VLANs, IGMP snooping, QoS/DSCP, mesh hops as such, '
    'Dante/AoIP clocking or clock drift between rooms. Nothing here has tested them. They only show indirectly, '
    'through the throughput, the jitter and the loss that you state.',
    'It does not check whether the options fit together, for example --band-ghz and --link-type.',
    'All results are planning figures from stated values, not measurements.')

# Section: (title, function of the advisor), in the order of the output.
SECTIONS = {'stream_bandwidth': ('Stream bandwidth', advisor.plan_stream_bandwidth),
            'wifi_link': ('Wi-Fi link (estimate)', advisor.evaluate_wifi_link),
            'jitter_buffer': ('Jitter buffer', advisor.evaluate_jitter_buffer)}

# ILLUSTRATIVE values, not measurements: the payloads for the three functions, None for no Wi-Fi link. 'stated' lists
# conditions that the advisor cannot judge, and 'stated_wifi' those that only matter on Wi-Fi.
PRESETS = {
    'wired-gigabit-garage-hub': {
        'protocol': 'Snapcast',
        'description': 'Server and four synchronized players in the garage, all on one gigabit switch.',
        'stream_bandwidth': {'codec': 'flac', 'sample_rate_hz': 48000, 'bit_depth': 24, 'channels': 2,
                             'zone_count': 4, 'link_type': 'ethernet_1000'},
        'wifi_link': None,
        'jitter_buffer': {'rtt_ms': 1, 'jitter_p99_ms': 1, 'packet_loss_pct': 0, 'configured_buffer_ms': 1000,
                          'multi_room_sync': True},
        'stated': ['Network: one flat LAN, so discovery crosses no VLAN', 'Switch QoS: none'],
    },
    'wifi-mesh-hop-jitter': {
        'protocol': 'Snapcast',
        'description': 'Three synchronized players behind a wireless Wi-Fi 5/6 mesh hop, with the buffer shortened to '
                       '250 ms. The signal to the mesh node is good, but the hop adds jitter and some loss.',
        'stream_bandwidth': {'codec': 'flac', 'sample_rate_hz': 48000, 'bit_depth': 24, 'channels': 2,
                             'zone_count': 3, 'link_type': 'wifi_5', 'measured_throughput_mbps': 60},
        'wifi_link': {'band_ghz': 5, 'distance_m': 9, 'obstacles': ['drywall', 'insulated_exterior_wall']},
        'jitter_buffer': {'rtt_ms': 12, 'jitter_p99_ms': 40, 'packet_loss_pct': 0.6, 'configured_buffer_ms': 250,
                          'multi_room_sync': True},
        'stated': ['Mesh backhaul: wireless. Only its effect on throughput, jitter and loss is judged, and the signal '
                   'is that of the last hop alone'],
    },
    'hires-six-zones-wifi': {
        'protocol': 'Snapcast',
        'description': 'Six players with 96 kHz / 24 bit FLAC on Wi-Fi 5. Signal and buffer are fine; the airtime gets '
                       'tight.',
        'stream_bandwidth': {'codec': 'flac', 'sample_rate_hz': 96000, 'bit_depth': 24, 'channels': 2,
                             'zone_count': 6, 'link_type': 'wifi_5', 'measured_throughput_mbps': 100},
        'wifi_link': {'band_ghz': 5, 'distance_m': 7, 'obstacles': ['drywall']},
        'jitter_buffer': {'rtt_ms': 5, 'jitter_p99_ms': 12, 'packet_loss_pct': 0.1, 'configured_buffer_ms': 1000,
                          'multi_room_sync': True},
        'stated': ['Wi-Fi QoS (WMM): not known'],
    },
    'weak-detached-garage-24ghz': {
        'protocol': 'Spotify Connect',
        'description': 'One speaker in a detached garage on the 2.4 GHz Wi-Fi of the house, through two inner walls, '
                       'the outer wall and the closed metal door.',
        'stream_bandwidth': {'codec': 'spotify_ogg_320', 'sample_rate_hz': 44100, 'bit_depth': 16, 'channels': 2,
                             'zone_count': 1, 'link_type': 'wifi_4', 'measured_throughput_mbps': 6},
        'wifi_link': {'band_ghz': 2.4, 'distance_m': 28,
                      'obstacles': ['drywall', 'drywall', 'insulated_exterior_wall', 'metal_garage_door']},
        'jitter_buffer': {'rtt_ms': 20, 'jitter_p99_ms': 60, 'packet_loss_pct': 4, 'configured_buffer_ms': 500,
                          'multi_room_sync': False},
        'stated': ['Internet connection and the Spotify service: not known. The speaker fetches the stream from the '
                   'internet by itself'],
    },
    'cross-vlan-no-mdns-reflector': {
        'protocol': 'AirPlay 2',
        'description': 'Phone and two speakers in different VLANs, without an mDNS reflector. The path through the '
                       'busy router and the Wi-Fi also loses packets.',
        'stream_bandwidth': {'codec': 'airplay2', 'sample_rate_hz': 44100, 'bit_depth': 16, 'channels': 2,
                             'zone_count': 2, 'link_type': 'wifi_5', 'measured_throughput_mbps': 12},
        'wifi_link': {'band_ghz': 5, 'distance_m': 10, 'obstacles': ['drywall', 'wood_door']},
        'jitter_buffer': {'rtt_ms': 15, 'jitter_p99_ms': 45, 'packet_loss_pct': 2.5, 'configured_buffer_ms': 2000,
                          'multi_room_sync': True},
        'stated': ['mDNS reflector: none. mDNS does not cross VLANs by itself, so the phone is not expected to find '
                   'the speakers, however good the link is',
                   'Firewall rules between the VLANs: not known'],
    },
    'cross-vlan-good-link-no-mdns': {
        'protocol': 'AirPlay 2',
        'description': 'The same two VLANs without an mDNS reflector, but on a good link. The link figures pass, and '
                       'the speakers are still not expected to show up on the phone.',
        'stream_bandwidth': {'codec': 'airplay2', 'sample_rate_hz': 44100, 'bit_depth': 16, 'channels': 2,
                             'zone_count': 2, 'link_type': 'wifi_5', 'measured_throughput_mbps': 150},
        'wifi_link': {'band_ghz': 5, 'distance_m': 6, 'obstacles': ['drywall']},
        'jitter_buffer': {'rtt_ms': 4, 'jitter_p99_ms': 8, 'packet_loss_pct': 0.1, 'configured_buffer_ms': 2000,
                          'multi_room_sync': True},
        'stated': ['mDNS reflector: none. mDNS does not cross VLANs by itself, so a PASS here says nothing about '
                   'whether the phone finds the speakers',
                   'Firewall rules between the VLANs: not known'],
    },
    'dante-aoip-over-wifi': {
        'protocol': 'Dante/AoIP',
        'description': 'Two receivers with 8 channels of uncompressed audio each over Wi-Fi 6, at a receive latency of '
                       '5 ms. The signal is good, but the p99 jitter alone is longer than that.',
        'stream_bandwidth': {'codec': 'pcm', 'sample_rate_hz': 48000, 'bit_depth': 24, 'channels': 8,
                             'zone_count': 2, 'link_type': 'wifi_6', 'measured_throughput_mbps': 200},
        'wifi_link': {'band_ghz': 5, 'distance_m': 5, 'obstacles': ['drywall']},
        'jitter_buffer': {'rtt_ms': 4, 'jitter_p99_ms': 8, 'packet_loss_pct': 0.3, 'configured_buffer_ms': 5,
                          'multi_room_sync': True},
        'stated': ['PTP clock sync, IGMP snooping and DSCP priority: not known',
                   'The advisor is made for buffered streaming. Its buffer floor of '
                   f'{advisor.SINGLE_FLOOR_MS:g} ms ({advisor.SYNC_FLOOR_MS:g} ms in sync) fails every AoIP latency of '
                   'a few ms, on a good wired network too. For AoIP, compare the buffer with "Network need" instead, and '
                   'take a recommended buffer as a sign that the network does not fit and not as a Dante setting',
                   'AoIP sends small packets with more header overhead than the '
                   f'{advisor.FRAMING_FACTOR:g} of the advisor, so the real load is higher'],
        'stated_wifi': ['Dante over Wi-Fi: not supported by vendor guidance'],
    },
}


class AuditInputError(ValueError):
    """Options that do not go together, or a result that the audit refuses."""


# ---- audit ---------------------------------------------------------------------------------------
def option(name):
    return '--' + name.replace('_', '-')


def build_payloads(preset, overrides):
    """({section: payload or None}, notes on what was dropped). The preset itself is not changed."""
    source, notes = PRESETS[preset], []
    payloads = {section: dict(source[section] or {}) for section in SECTIONS}
    stream = payloads['stream_bandwidth']
    if overrides.get('link_type', stream['link_type']) != stream['link_type']:
        if stream.pop('measured_throughput_mbps', None) and 'measured_throughput_mbps' not in overrides:
            notes.append('The measured throughput of the preset was dropped, because it belongs to another link type. '
                         'The jitter and the loss are still those of the preset, unless you replaced them.')
    for name, value in overrides.items():
        payloads[FIELDS[name]][name] = value
    # The buffer needs the rate only to count its frames.
    if 'sample_rate_hz' in stream:
        payloads['jitter_buffer']['sample_rate_hz'] = stream['sample_rate_hz']

    link, wifi = stream['link_type'], payloads['wifi_link']
    if link not in advisor.WIFI_LINKS:
        given = [option(name) for name in overrides if FIELDS[name] == 'wifi_link']
        if given:
            raise AuditInputError(f"{', '.join(given)}: the link type {link} is a wire; add a --link-type of "
                                  f"{', '.join(advisor.WIFI_LINKS)}")
        payloads['wifi_link'] = None
    else:
        missing = [option(name) for name in ('band_ghz', 'distance_m') if name not in wifi]
        if missing:
            raise AuditInputError(f'--link-type {link}: preset {preset} has no Wi-Fi link; add '
                                  + ' and '.join(missing))
    return payloads, notes


def run_audit(preset, overrides=None):
    """The whole result as plain JSON data."""
    overrides = dict(overrides or {})
    payloads, changes = build_payloads(preset, overrides)
    results, audits = {}, {}
    for section, (_, function) in SECTIONS.items():
        payload = payloads[section]
        if payload is None:
            results[section] = audits[section] = None
            continue
        results[section] = function(payload)
        audits[section] = advisor.audit_network_audio_plan({'function': function.__name__, 'payload': payload},
                                                           results[section])
        if not audits[section]['ok']:
            raise AuditInputError(f"the audit refuses the result of {section}: "
                                  f"{' '.join(audits[section]['violations'])}")
    reports = {section: report for section, report in results.items() if report is not None}
    overall = max((report['status'] for report in reports.values()), key=SEVERITY.index)
    source = PRESETS[preset]
    stated = [*source['stated'], *(source.get('stated_wifi', ()) if payloads['wifi_link'] is not None else ())]
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'network_audio_audit', 'read_only': True,
        'overall_status': overall.upper(), 'exit_code': 1 if overall == 'fail' else 0,
        'status_from': [] if overall == 'pass' else [
            f"{section}.{check['name']}" for section, report in reports.items() for check in report['checks']
            if check['status'] == overall],
        'preset': {'name': preset, 'protocol': source['protocol'], 'description': source['description']},
        'overrides': overrides, 'inputs': payloads, 'results': results, 'audits': audits,
        'recommendations': list(dict.fromkeys(text for report in reports.values()
                                              for text in report['recommendations'])),
        'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'changes': changes,
                  'not_checked': {'label': NOT_CHECKED_LABEL, 'conditions': stated},
                  'advisor_limits': list(ADVISOR_LIMITS), 'safety': advisor.SAFETY_NOTE}}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_on_hyphens=False)


def _yes(value):
    return 'yes' if value else 'no'


def _obstacle_text(items):
    return ', '.join(f"{item['count']} x {item['type']}" for item in items) or 'none'


def _stream_rows(report):
    given = report['inputs']
    source = {'lookup': 'planning table of the advisor', 'measured': 'stated'}[report['throughput_source']]
    return [('Streams', f"{given['zone_count']} x {given['codec']}, {given['sample_rate_hz']} Hz, "
                        f"{given['bit_depth']} bit, {given['channels']} channels"),
            ('Link type', given['link_type']),
            ('Practical throughput', f"{report['practical_throughput_mbps']:.10g} Mbps ({source})"),
            ('Usable throughput', f"{report['usable_throughput_mbps']:.10g} Mbps (airtime factor "
                                  f"{report['airtime_factor']:g})"),
            ('One stream on the wire', f"{report['wire_kbps_per_stream']:.2f} kbps"),
            ('All zones', f"{report['aggregate_mbps']:.2f} Mbps, headroom {report['headroom_mbps']:.2f} Mbps"),
            ('Limits', f"pass up to {report['max_pass_utilization_pct']:g} %, warn up to "
                       f"{report['max_warn_utilization_pct']:g} %")]


def _wifi_rows(report):
    given = report['inputs']
    return [('Band and distance', f"{given['band_ghz']:g} GHz, {given['distance_m']:.10g} m"),
            ('Transmitter', f"{given['tx_power_dbm']:.10g} dBm, antenna gains {given['tx_gain_dbi']:.10g} dBi (tx) and "
                            f"{given['rx_gain_dbi']:.10g} dBi (rx)"),
            ('Obstacles', _obstacle_text(given['obstacles'])),
            ('Losses', f"{report['fspl_db']:.2f} dB free space, {report['obstacle_loss_db']:.10g} dB obstacles"),
            ('Noise floor', f"{report['effective_noise_floor_dbm']:.10g} dBm, including "
                            f"{report['emi_noise_penalty_db']:g} dB for shop EMI"),
            ('Bluetooth active', _yes(given['bluetooth_coexistence'])),
            ('Limits', f"RSSI at least {report['minimum_rssi_dbm']:g}, better {report['target_rssi_dbm']:g} dBm; SNR "
                       f"at least {report['minimum_snr_db']:g}, better {report['target_snr_db']:g} dB")]


def _buffer_rows(report):
    given = report['inputs']
    return [('Round trip, p99 jitter', f"{given['rtt_ms']:.10g} ms, {given['jitter_p99_ms']:.10g} ms"),
            ('Packet loss', f"{given['packet_loss_pct']:.10g} %"),
            ('Multi-room sync', _yes(given['multi_room_sync'])),
            ('Configured buffer', f"{given['configured_buffer_ms']:.10g} ms ({report['configured_buffer_frames']:.10g} "
                                  f"frames at {given['sample_rate_hz']} Hz)"),
            ('Network need', f"{report['network_need_ms']:.10g} ms"),
            ('Safe minimum', f"{report['min_safe_buffer_ms']:.10g} ms, the larger of the need and the floor of "
                             f"{report['buffer_floor_ms']:g} ms"),
            ('Recommended', f"{report['recommended_buffer_ms']} ms or more")]


ROWS = {'stream_bandwidth': _stream_rows, 'wifi_link': _wifi_rows, 'jitter_buffer': _buffer_rows}


def _value_text(value):
    if isinstance(value, bool):
        return _yes(value)
    if isinstance(value, list):
        return _obstacle_text(value)
    return f'{value:.10g}' if isinstance(value, float) else str(value)


def render_text(data):
    preset, notes = data['preset'], data['notes']
    lines = ['Network audio streaming audit', '', f"Preset:   {preset['name']}", f"Protocol: {preset['protocol']}",
             *_wrap(preset['description'], '  '), *_wrap(notes['illustrative'], '  ')]
    if data['overrides']:
        lines.append('Overrides:')
        for name, value in data['overrides'].items():
            lines += _wrap(f'{option(name)} = {_value_text(value)}', '  ', '    ')
    for text in notes['changes']:
        lines += _wrap(text, '  ')
    lines += ['', f"OVERALL STATUS: {data['overall_status']} (figures of the advisor only, see NOT CHECKED)"]
    if data['status_from']:
        lines += _wrap(f"From: {', '.join(data['status_from'])}", '  ', '    ')
    lines += ['', f"{notes['not_checked']['label']}:"]
    for text in notes['not_checked']['conditions']:
        lines += _wrap(text, '  - ', '    ')

    for section, (title, _) in SECTIONS.items():
        report = data['results'][section]
        if report is None:
            lines += ['', f'{title}: not judged, the streams use a wire']
            continue
        lines += ['', f"{title}: {report['status'].upper()}"]
        for label, value in ROWS[section](report):
            lines += _wrap(value, f'  {label:<24}', ' ' * 26)
        for check in report['checks']:
            lines += _wrap(f"{check['status'].upper()}  {check['name']}: {check['message']}", '  - ', '    ')
        lines.append(f"  Audit of this result: {'ok' if data['audits'][section]['ok'] else 'REFUSED'}")

    for title, texts in (('Recommendations', data['recommendations']),
                         ('Limits of the advisor', [*notes['advisor_limits'], notes['safety']])):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit):
    """An argparse type: a finite decimal number within the limits of the advisor. Refuses NaN and infinities."""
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


def one_of(allowed):
    """An argparse type: one of a few numbers, returned as the advisor has it."""
    def parse(text):
        value = number((min(allowed), max(allowed)), '')(text)
        if value not in allowed:
            raise argparse.ArgumentTypeError(f"{text[:20]!r} is not one of {', '.join(f'{x:g}' for x in allowed)}")
        return allowed[allowed.index(value)]
    return parse


def obstacle_list(text):
    """TYPE or TYPE:COUNT, separated by commas; ``none`` stands for no obstacle."""
    if text.strip() == 'none':
        return []
    items = []
    for part in text.split(','):
        kind, colon, count = part.strip().partition(':')
        if kind not in advisor.OBSTACLE_LOSS_DB:
            raise argparse.ArgumentTypeError(
                f"{kind[:40]!r} is not one of {', '.join(advisor.OBSTACLE_LOSS_DB)}, or none")
        items.append({'type': kind, 'count': whole_number(advisor.OBSTACLE_COUNT)(count) if colon else 1})
    return items


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')


FLAG = argparse.BooleanOptionalAction
# Section: {field of the advisor: arguments of its option}. The limits are the advisor's.
OPTIONS = {
    'stream_bandwidth': {
        'codec': {'choices': advisor.CODECS},
        'sample_rate_hz': {'type': whole_number(advisor.SAMPLE_RATES_HZ), 'metavar': 'HZ',
                           'help': 'also used for the frames of the jitter buffer'},
        'bit_depth': {'type': one_of(advisor.BIT_DEPTHS), 'metavar': 'BITS',
                      'help': f"{', '.join(map(str, advisor.BIT_DEPTHS))}"},
        'channels': {'type': whole_number(advisor.CHANNELS), 'metavar': 'N', 'help': 'channels per stream'},
        'zone_count': {'type': whole_number(advisor.ZONES), 'metavar': 'N', 'help': 'each zone gets its own copy'},
        'link_type': {'choices': tuple(advisor.PRACTICAL_THROUGHPUT_MBPS),
                      'help': 'the slowest link that all streams share'},
        'measured_throughput_mbps': {'type': number(advisor.THROUGHPUT_MBPS, 'Mbps'), 'metavar': 'MBPS',
                                     'help': 'replaces the table value for the link type'}},
    'wifi_link': {
        'band_ghz': {'type': one_of(advisor.BANDS_GHZ), 'metavar': 'GHZ',
                     'help': f"{', '.join(f'{x:g}' for x in advisor.BANDS_GHZ)}"},
        'distance_m': {'type': number(advisor.DISTANCE_M, 'm'), 'metavar': 'M',
                       'help': 'from the access point to the speaker'},
        'tx_power_dbm': {'type': number(advisor.TX_POWER_DBM, 'dBm'), 'metavar': 'DBM', 'help': 'transmit power'},
        'tx_gain_dbi': {'type': number(advisor.GAIN_DBI, 'dBi'), 'metavar': 'DBI',
                        'help': 'antenna gain of the access point'},
        'rx_gain_dbi': {'type': number(advisor.GAIN_DBI, 'dBi'), 'metavar': 'DBI',
                        'help': 'antenna gain of the speaker'},
        'obstacles': {'type': obstacle_list, 'metavar': 'LIST',
                      'help': f"like drywall,brick:2, or none. Types: {', '.join(advisor.OBSTACLE_LOSS_DB)}"},
        'noise_floor_dbm': {'type': number(advisor.NOISE_DBM, 'dBm'), 'metavar': 'DBM',
                            'help': 'noise floor without shop equipment'},
        'bluetooth_coexistence': {'action': FLAG, 'help': 'whether Bluetooth is active nearby'},
        'shop_emi_risk': {'action': FLAG, 'help': 'whether shop equipment runs; raises the noise floor by '
                                                  f'{advisor.EMI_NOISE_PENALTY_DB:g} dB'}},
    'jitter_buffer': {
        'rtt_ms': {'type': number(advisor.DELAY_MS, 'ms'), 'metavar': 'MS', 'help': 'round trip'},
        'jitter_p99_ms': {'type': number(advisor.DELAY_MS, 'ms'), 'metavar': 'MS', 'help': 'p99 jitter'},
        'packet_loss_pct': {'type': number(advisor.LOSS_PCT, '%'), 'metavar': 'PCT', 'help': 'packet loss'},
        'configured_buffer_ms': {'type': number(advisor.BUFFER_MS, 'ms'), 'metavar': 'MS',
                                 'help': 'playback buffer'},
        'multi_room_sync': {'action': FLAG, 'help': 'whether several rooms play in sync'}},
}
FIELDS = {name: section for section, options in OPTIONS.items() for name in options}


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name} ({preset['protocol']}): {preset['description']}", WIDTH,
                                      initial_indent='  ', subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Audit a streaming setup for the garage: bandwidth, Wi-Fi link and jitter buffer.\n'
                    'Read-only: uses no network, writes no file.',
        epilog=f'presets (illustrative values, not measurements):\n{presets}\n\n'
               + '\n'.join(textwrap.fill(text, WIDTH) for text in ADVISOR_LIMITS)
               + '\n\nexit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    parser.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                        help=f'the starting values (default: {DEFAULT_PRESET})')
    parser.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='print JSON')
    for section, text in (
            ('stream_bandwidth', 'Another --link-type drops the measured throughput of the preset.'),
            ('wifi_link', 'Only with a --link-type of ' + ', '.join(advisor.WIFI_LINKS) + '.'),
            ('jitter_buffer', None)):
        group = parser.add_argument_group(f'overrides: {SECTIONS[section][0]}', text)
        for name, arguments in OPTIONS[section].items():
            group.add_argument(option(name), **arguments)
    return parser


def list_presets(as_json):
    rows = []
    for name in PRESETS:
        data = run_audit(name)
        rows.append({**data['preset'], 'overall_status': data['overall_status'], 'exit_code': data['exit_code'],
                     'not_checked': data['notes']['not_checked']['conditions']})
    if as_json:
        return json.dumps({'schema_version': SCHEMA_VERSION, 'kind': 'network_audio_presets',
                           'illustrative': ILLUSTRATIVE_NOTE, 'default': DEFAULT_PRESET, 'presets': rows},
                          indent=2, allow_nan=False)
    lines = _wrap(ILLUSTRATIVE_NOTE)
    for row in rows:
        lines += _wrap(f"{row['name']} [{row['overall_status']}] {row['protocol']}: {row['description']}",
                       '  ', '      ')
    return '\n'.join(lines + _wrap('The status covers the figures of the advisor only, not discovery, VLANs or QoS.'))


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    overrides = {name: getattr(args, name) for name in FIELDS if getattr(args, name) is not None}
    if args.list_presets:
        given = [option(name) for name in (['preset'] if args.preset else []) + list(overrides)]
        if given:
            parser.error(f"--list-presets: cannot be combined with {', '.join(given)}")
        print(list_presets(args.json))
        return 0
    try:
        data = run_audit(args.preset or DEFAULT_PRESET, overrides)
    except (AuditInputError, advisor.NetworkAudioAdvisorError) as error:
        parser.error(str(error))
    print(json.dumps(data, indent=2, allow_nan=False) if args.json else render_text(data))
    return data['exit_code']


if __name__ == '__main__':
    sys.exit(main())
