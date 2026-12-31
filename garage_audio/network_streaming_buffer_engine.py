"""Garage network streaming diagnostics: Wi-Fi RSSI, jitter, mDNS discovery and buffer dropouts (stdlib only).

``diagnose`` judges one stream over one link, ``diagnose_preset`` does so for a preset with overrides, and
``emit_camilladsp_yaml`` writes a CamillaDSP configuration with buffers that suit the link.

Bandwidth, with 1 Mbps = 1000 kbps:

* total_mbps = bitrate_kbps * zones / 1000. Every zone gets its own copy (unicast).
* effective_throughput_mbps = nominal usable throughput of the link (LINKS) * RSSI quality. The nominal values are
  planning estimates of what a TCP stream really gets, not the rate on the box: 940 for gigabit Ethernet, 400 for
  5 GHz, 60 for 2.4 GHz, 200 for a mesh with two hops (half of 5 GHz, since each packet is sent twice) and 80 for a
  powerline bridge.
* RSSI quality = (RSSI + 90) / 40, kept within 0 and 1: all of it from -50 dBm, nothing at -90 dBm. Wires have quality 1.
* headroom_mbps = effective - total, and headroom_ratio = headroom / effective, the share of the link that stays free.
  The ratio is null if the link carries nothing.

Buffer, in ms:

* loss_penalty_ms = 200 per 1 % of packet loss, at most 2000. It is the time to notice and resend lost packets.
* recommended_buffer_ms = max(200, 4 * jitter + 3 * round trip + loss_penalty_ms)
* buffer_margin_ms = receiver buffer - recommended buffer

Verdicts. The first that applies counts, and ``verdict_reasons`` names every reason:

* DROPOUT_CRITICAL: RSSI below -80 dBm on Wi-Fi or mesh, loss of 2 % or more, no headroom, or a buffer that is too small
  together with WIFI_RSSI_MARGIN_CRITICAL or PACKET_LOSS_STUTTER_RISK.
* MARGINAL_STUTTER_RISK: any flag, or a headroom ratio below 0.5.
* ROCK_SOLID: everything else.

Values are rounded to 6 decimals before they are judged, so the reported numbers are the ones that decide.

What it cannot know: interference, bursts of loss, roaming, other traffic, clock drift and the buffers inside a closed
speaker. CamillaDSP is behind the receiver: its chunks smooth short stalls of the local feed, but they cannot replace a
receiver buffer that is too small.

Read-only: nothing here uses the network, reads or writes a file, plays audio or applies a setting.
"""
import argparse
import json
import math
import sys

from .crossover_designer_engine import dump_yaml
from .dsp_linter import lint_dsp_config
from .dynamic_range_compressor_engine import parse_yaml

SCHEMA_VERSION = 1
KIND = 'network_streaming_buffer'

ROCK_SOLID, MARGINAL, CRITICAL = 'ROCK_SOLID', 'MARGINAL_STUTTER_RISK', 'DROPOUT_CRITICAL'
RSSI_FLAG, LOSS_FLAG, BUFFER_FLAG = 'WIFI_RSSI_MARGIN_CRITICAL', 'PACKET_LOSS_STUTTER_RISK', 'BUFFER_UNDER_PROVISIONED'
HIRES_FLAG, MDNS_FLAG = 'HIRES_OVER_WEAK_WIFI_MISMATCH', 'MULTICAST_MDNS_DISCOVERY_RISK'

# Usable throughput in Mbps, before the RSSI quality.
LINKS = {'ethernet_1g': 940.0, 'wifi_5ghz': 400.0, 'wifi_2_4ghz': 60.0, 'mesh_backhaul_2hop': 200.0,
         'powerline_bridge': 80.0}
WIRELESS = ('wifi_5ghz', 'wifi_2_4ghz', 'mesh_backhaul_2hop')
PROTOCOLS = ('spotify_connect', 'airplay2', 'snapcast_pcm', 'dlna_flac')

RSSI_FULL_DBM, RSSI_NONE_DBM = -50.0, -90.0
CRITICAL_RSSI_DBM, WARN_RSSI_DBM, HIRES_RSSI_DBM = -80.0, -75.0, -70.0
CRITICAL_LOSS_PCT, WARN_LOSS_PCT = 2.0, 0.5
HIRES_KBPS, STEP_DOWN_KBPS = 1411.0, 320
MIN_HEADROOM_RATIO = 0.5
MIN_BUFFER_MS, BUFFER_STEP_MS = 200.0, 50
LOSS_PENALTY_MS_PER_PCT, MAX_LOSS_PENALTY_MS = 200.0, 2000.0

SAMPLE_RATE_HZ = 48000
# (chunksize, queuelimit) of CamillaDSP by how rough the link is.
SMOOTHING = {'calm': (1024, 4), 'elevated': (2048, 4), 'severe': (4096, 8)}
ELEVATED_JITTER_MS, SEVERE_JITTER_MS = 10.0, 50.0

# name: (low, high, low itself is allowed, code of the refusal). The high limits without a physical meaning only keep
# the arithmetic finite.
NUMBERS = {
    'rssi_dbm': (-120.0, 0.0, True, 'rssi_out_of_range'),
    'packet_loss_pct': (0.0, 100.0, True, 'packet_loss_out_of_range'),
    'jitter_ms': (0.0, 60_000.0, True, 'jitter_out_of_range'),
    'rtt_ms': (0.0, 60_000.0, True, 'rtt_out_of_range'),
    'bitrate_kbps': (0.0, 1_000_000.0, False, 'bitrate_out_of_range'),
    'receiver_buffer_ms': (0.0, 600_000.0, False, 'receiver_buffer_out_of_range'),
    'dsp_gain_db': (-60.0, 0.0, True, 'unsafe_gain'),
    'limiter_dbfs': (-12.0, -0.1, True, 'unsafe_limiter')}
MAX_ZONES = 16
FLAGS_BOOL = ('cross_vlan', 'mdns_reflector_enabled')
DEFAULTS = {'cross_vlan': False, 'mdns_reflector_enabled': False, 'dsp_gain_db': 0.0, 'limiter_dbfs': -1.0}
FIELDS = ('link_type', 'rssi_dbm', 'packet_loss_pct', 'jitter_ms', 'rtt_ms', 'protocol', 'bitrate_kbps', 'zones',
          'receiver_buffer_ms', *FLAGS_BOOL, 'dsp_gain_db', 'limiter_dbfs')

_WIRED = {'link_type': 'ethernet_1g', 'packet_loss_pct': 0.0, 'jitter_ms': 1.0, 'rtt_ms': 1.0,
          'protocol': 'snapcast_pcm', 'bitrate_kbps': 1536.0, 'zones': 4, 'receiver_buffer_ms': 1000.0,
          'dsp_gain_db': -3.0}
DEFAULT_PRESET = 'wired_ethernet_snapcast_4zone_solid'
PRESETS = {
    DEFAULT_PRESET: ('Four Snapcast PCM zones on gigabit Ethernet.', _WIRED),
    'weak_detached_garage_wifi_flac_dropouts': ('Hi-res FLAC to a detached garage at the edge of the 5 GHz range.', {
        'link_type': 'wifi_5ghz', 'rssi_dbm': -79.0, 'packet_loss_pct': 2.4, 'jitter_ms': 35.0, 'rtt_ms': 18.0,
        'protocol': 'dlna_flac', 'bitrate_kbps': 2800.0, 'zones': 1, 'receiver_buffer_ms': 500.0,
        'dsp_gain_db': -3.0}),
    'cross_vlan_spotify_connect_mdns_missing': ('A Spotify speaker on another VLAN without an mDNS reflector.', {
        'link_type': 'wifi_5ghz', 'rssi_dbm': -58.0, 'packet_loss_pct': 0.1, 'jitter_ms': 6.0, 'rtt_ms': 5.0,
        'protocol': 'spotify_connect', 'bitrate_kbps': 320.0, 'zones': 1, 'receiver_buffer_ms': 1000.0,
        'cross_vlan': True, 'mdns_reflector_enabled': False, 'dsp_gain_db': -3.0}),
    'congested_2_4ghz_airplay_buffer_tight': ('AirPlay 2 to two zones on a busy 2.4 GHz channel with a short buffer.', {
        'link_type': 'wifi_2_4ghz', 'rssi_dbm': -66.0, 'packet_loss_pct': 0.4, 'jitter_ms': 45.0, 'rtt_ms': 20.0,
        'protocol': 'airplay2', 'bitrate_kbps': 1000.0, 'zones': 2, 'receiver_buffer_ms': 250.0,
        'dsp_gain_db': -3.0}),
    'unsafe_packet_loss_150pct': ('Refused: a packet loss of 150 % is impossible.', {
        **_WIRED, 'packet_loss_pct': 150.0}),
    'unsafe_zero_buffer_ms': ('Refused: a receiver cannot play without a buffer.', {
        **_WIRED, 'receiver_buffer_ms': 0.0})}

SAFETY_NOTE = ('Read-only: nothing was sent, played, written or applied. Check a configuration with camilladsp --check '
               'and start at a low volume.')


class NetworkStreamingBufferError(ValueError):
    """A refused request. ``code`` is stable, ``field`` is the input at fault or None."""

    def __init__(self, code, message, field=None):
        super().__init__(message)
        self.code, self.message, self.field = code, message, field


# ---- inputs --------------------------------------------------------------------------------------
def _number(value, field):
    low, high, closed, code = NUMBERS[field]
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError
        value = float(value) + 0.0                  # no negative zero
    except (ValueError, OverflowError):
        raise NetworkStreamingBufferError('invalid_number', f'{field}: must be a finite number', field) from None
    if value > high or value < low or value == low and not closed:
        raise NetworkStreamingBufferError(
            code, f"{field}: must be {'from' if closed else 'above'} {low:g} {'to' if closed else 'and at most'} {high:g}",
            field)
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise NetworkStreamingBufferError(f'unknown_{field}', f"{field}: must be one of {', '.join(allowed)}", field)
    return value


def _zones(value):
    whole = isinstance(value, int) or isinstance(value, float) and value.is_integer()
    if isinstance(value, bool) or not whole or not 1 <= value <= MAX_ZONES:
        raise NetworkStreamingBufferError('zones_out_of_range', f'zones: must be a whole number from 1 to {MAX_ZONES}',
                                          'zones')
    return int(value)


def validate_inputs(inputs):
    """The inputs in a fixed order with the defaults filled in. ``None`` stands for a value that is not given."""
    if not isinstance(inputs, dict):
        raise NetworkStreamingBufferError('invalid_input', 'inputs: must be an object')
    unknown = sorted(ascii(name)[:60] for name in inputs if name not in FIELDS)
    if unknown:
        raise NetworkStreamingBufferError('unknown_field', f"inputs: unknown field {', '.join(unknown)}")
    given = {**DEFAULTS, **{name: value for name, value in inputs.items() if value is not None}}
    checked = {}
    for name in FIELDS:
        if name not in given:
            if name != 'rssi_dbm':
                raise NetworkStreamingBufferError('missing_field', f'{name}: is required', name)
            if checked['link_type'] in WIRELESS:
                raise NetworkStreamingBufferError(
                    'missing_rssi', f"rssi_dbm: is required for {checked['link_type']}", name)
            checked[name] = None
        elif name in NUMBERS:
            checked[name] = _number(given[name], name)
        elif name == 'zones':
            checked[name] = _zones(given[name])
        elif name in FLAGS_BOOL:
            if not isinstance(given[name], bool):
                raise NetworkStreamingBufferError('invalid_boolean', f'{name}: must be true or false', name)
            checked[name] = given[name]
        else:
            checked[name] = _choice(given[name], name, LINKS if name == 'link_type' else PROTOCOLS)
    return checked


# ---- model ---------------------------------------------------------------------------------------
def _tidy(value):
    return round(value, 6) + 0.0


def total_bandwidth_mbps(bitrate_kbps, zones):
    return _tidy(bitrate_kbps * zones / 1000.0)


def rssi_quality(link_type, rssi_dbm=None):
    """The share of the nominal throughput that is left at this signal strength, from 0 to 1."""
    if link_type not in WIRELESS:
        return 1.0
    return min(1.0, max(0.0, (rssi_dbm - RSSI_NONE_DBM) / (RSSI_FULL_DBM - RSSI_NONE_DBM)))


def effective_throughput_mbps(link_type, rssi_dbm=None):
    return _tidy(LINKS[link_type] * rssi_quality(link_type, rssi_dbm))


def loss_penalty_ms(packet_loss_pct):
    return _tidy(min(MAX_LOSS_PENALTY_MS, LOSS_PENALTY_MS_PER_PCT * packet_loss_pct))


def recommended_buffer_ms(jitter_ms, rtt_ms, packet_loss_pct):
    return _tidy(max(MIN_BUFFER_MS, 4.0 * jitter_ms + 3.0 * rtt_ms + loss_penalty_ms(packet_loss_pct)))


def buffer_target_ms(recommended_ms):
    """The recommended buffer, rounded up to the next step that is easy to set."""
    return math.ceil(recommended_ms / BUFFER_STEP_MS) * BUFFER_STEP_MS


def smoothing(packet_loss_pct, jitter_ms):
    """(severity, chunksize, queuelimit) for CamillaDSP."""
    if packet_loss_pct >= CRITICAL_LOSS_PCT or jitter_ms >= SEVERE_JITTER_MS:
        severity = 'severe'
    elif packet_loss_pct >= WARN_LOSS_PCT or jitter_ms >= ELEVATED_JITTER_MS:
        severity = 'elevated'
    else:
        severity = 'calm'
    return (severity, *SMOOTHING[severity])


def _flags(setup, recommended):
    wireless, loss = setup['link_type'] in WIRELESS, setup['packet_loss_pct']
    found = (
        (RSSI_FLAG, wireless and setup['rssi_dbm'] < WARN_RSSI_DBM),
        (LOSS_FLAG, loss >= WARN_LOSS_PCT),
        (BUFFER_FLAG, setup['receiver_buffer_ms'] < recommended),
        (HIRES_FLAG, wireless and setup['bitrate_kbps'] >= HIRES_KBPS
         and (setup['rssi_dbm'] < HIRES_RSSI_DBM or loss >= WARN_LOSS_PCT)),
        (MDNS_FLAG, setup['cross_vlan'] and not setup['mdns_reflector_enabled']))
    return [name for name, raised in found if raised]


def _verdict(setup, flags, headroom, ratio):
    """(verdict, the reasons for it)."""
    critical = [name for name, applies in (
        ('RSSI_BELOW_MINUS_80_DBM', setup['link_type'] in WIRELESS and setup['rssi_dbm'] < CRITICAL_RSSI_DBM),
        ('PACKET_LOSS_2_PCT_OR_MORE', setup['packet_loss_pct'] >= CRITICAL_LOSS_PCT),
        ('HEADROOM_EXHAUSTED', headroom <= 0),
        ('SMALL_BUFFER_ON_BAD_LINK', BUFFER_FLAG in flags and (RSSI_FLAG in flags or LOSS_FLAG in flags))) if applies]
    if critical:
        return CRITICAL, critical + flags
    low = ['LOW_HEADROOM'] if ratio < MIN_HEADROOM_RATIO else []
    return (MARGINAL, low + flags) if low or flags else (ROCK_SOLID, [])


_BUFFER_PLACES = {
    'snapcast_pcm': 'On Snapcast this is "buffer" in the [stream] section of snapserver.conf; it applies to every room.',
    'airplay2': 'On an open receiver this is its output buffer setting. A closed AirPlay speaker has none, so improve the '
                'link instead.',
    'spotify_connect': 'On an open receiver this is its output or player buffer. A closed speaker has none, so improve '
                       'the link instead.',
    'dlna_flac': 'On a DLNA renderer this is its cache or prebuffer setting.'}


def _step_down(setup):
    after = total_bandwidth_mbps(STEP_DOWN_KBPS, setup['zones'])
    how = {'snapcast_pcm': 'set codec=opus on the Snapcast stream', 'dlna_flac': 'transcode FLAC to 320 kbps on the server',
           }.get(setup['protocol'], 'choose the 320 kbps quality instead of lossless in the player')
    return (f"Step the bitrate down for now, FLAC/PCM -> {STEP_DOWN_KBPS} kbps: {how}. The total falls from "
            f"{total_bandwidth_mbps(setup['bitrate_kbps'], setup['zones']):g} to {after:g} Mbps.")


def _remediation(setup, flags, recommended, ratio, smooth):
    """[{action, flags, message}], the most useful first."""
    found, wireless = [], setup['link_type'] in WIRELESS
    low = ratio is None or ratio < MIN_HEADROOM_RATIO

    def add(action, causes, message):
        found.append({'action': action, 'flags': [name for name in causes if name in flags], 'message': message})

    if wireless and (low or any(name != MDNS_FLAG for name in flags)):
        band = ' Or move the speaker to 5 GHz, if that is strong enough there.' if setup['link_type'] == 'wifi_2_4ghz' else ''
        add('upgrade_link', (RSSI_FLAG, LOSS_FLAG, BUFFER_FLAG, HIRES_FLAG),
            f"Run Ethernet to the garage, or put an access point with a wired uplink inside it.{band} The signal is "
            f"{setup['rssi_dbm']:g} dBm; aim for -65 dBm or better at the speaker.")
    elif LOSS_FLAG in flags or low:
        add('check_wired_link', (LOSS_FLAG,),
            'Replace the powerline bridge with Ethernet, or move it to an outlet on the same circuit without motors or '
            'chargers.' if setup['link_type'] == 'powerline_bridge' else
            'A wired link should lose nothing: replace the cable, try another switch port, and check that both ends '
            'negotiate 1 Gbps full duplex.')
    if BUFFER_FLAG in flags:
        target = buffer_target_ms(recommended)
        add('increase_receiver_buffer', (BUFFER_FLAG,),
            f"Raise the receiver buffer from {setup['receiver_buffer_ms']:g} ms to {target} ms or more "
            f"(+{target - setup['receiver_buffer_ms']:g} ms; the calculated minimum is {recommended:g} ms). "
            f"{_BUFFER_PLACES[setup['protocol']]}")
    if setup['bitrate_kbps'] > STEP_DOWN_KBPS and (HIRES_FLAG in flags or RSSI_FLAG in flags or LOSS_FLAG in flags or low):
        add('step_down_bitrate', (HIRES_FLAG, RSSI_FLAG, LOSS_FLAG), _step_down(setup))
    if MDNS_FLAG in flags:
        if setup['protocol'] == 'dlna_flac':
            text = ('DLNA finds devices with SSDP and not with mDNS, so relay SSDP multicast (UDP port 1900) between the two '
                    'VLANs, or put the renderer on the VLAN of the server. An mDNS reflector alone does not help here.')
        else:
            text = ('Turn on an mDNS reflector between the two VLANs (on the router, or Avahi with enable-reflector=yes on a '
                    'host that is in both), and allow UDP port 5353 to it. Also allow the player to open connections to the '
                    'speaker, since the reflector only carries the discovery.')
        add('enable_mdns_reflector', (MDNS_FLAG,), text)
    severity, chunksize, queuelimit = smooth
    if severity != 'calm':
        add('smooth_camilladsp', (LOSS_FLAG, BUFFER_FLAG),
            f'Set chunksize: {chunksize} and queuelimit: {queuelimit} in CamillaDSP. One chunk is then '
            f'{chunksize * 1000 / SAMPLE_RATE_HZ:.1f} ms at {SAMPLE_RATE_HZ} Hz. This smooths short stalls of the local feed '
            'and adds delay; it does not replace the receiver buffer.')
    return found


def diagnose(inputs, preset=None):
    """The report of one stream. Raises NetworkStreamingBufferError for inputs that are refused."""
    setup = validate_inputs(inputs)
    total = total_bandwidth_mbps(setup['bitrate_kbps'], setup['zones'])
    effective = effective_throughput_mbps(setup['link_type'], setup['rssi_dbm'])
    headroom = _tidy(effective - total)
    ratio = _tidy(headroom / effective) if effective else None
    recommended = recommended_buffer_ms(setup['jitter_ms'], setup['rtt_ms'], setup['packet_loss_pct'])
    flags = _flags(setup, recommended)
    verdict, reasons = _verdict(setup, flags, headroom, ratio)
    smooth = smoothing(setup['packet_loss_pct'], setup['jitter_ms'])
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': True, 'refused': False, 'read_only': True,
        'preset': preset, 'inputs': setup, 'total_mbps': total, 'effective_throughput_mbps': effective,
        'headroom_mbps': headroom, 'headroom_ratio': ratio, 'loss_penalty_ms': loss_penalty_ms(setup['packet_loss_pct']),
        'recommended_buffer_ms': recommended, 'buffer_target_ms': buffer_target_ms(recommended),
        'buffer_margin_ms': _tidy(setup['receiver_buffer_ms'] - recommended), 'verdict': verdict,
        'verdict_reasons': reasons, 'flags': flags, 'remediation': _remediation(setup, flags, recommended, ratio, smooth),
        'smoothing_severity': smooth[0], 'recommended_chunksize': smooth[1], 'recommended_queuelimit': smooth[2],
        'camilladsp_yaml': None, 'safety_note': SAFETY_NOTE}


def preset_inputs(name, overrides=None):
    """The inputs of a preset. Overrides that are not ``None`` replace its values."""
    _choice(name, 'preset', PRESETS)
    return {**PRESETS[name][1], **{field: value for field, value in (overrides or {}).items() if value is not None}}


def diagnose_preset(name=DEFAULT_PRESET, overrides=None):
    return diagnose(preset_inputs(name, overrides), name)


def list_presets():
    found = []
    for name, (description, _) in PRESETS.items():
        try:
            verdict = diagnose_preset(name)['verdict']
        except NetworkStreamingBufferError:
            verdict = 'REFUSED'
        found.append({'name': name, 'verdict': verdict, 'description': description})
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(inputs):
    """The configuration as a dict: a gain that never boosts, and then a limiter, on both channels."""
    setup = validate_inputs(inputs)
    _, chunksize, queuelimit = smoothing(setup['packet_loss_pct'], setup['jitter_ms'])
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': chunksize, 'queuelimit': queuelimit, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': {
            'stream_trim': {'type': 'Gain', 'parameters': {
                'gain': round(setup['dsp_gain_db'], 3) + 0.0, 'scale': 'dB', 'inverted': False}},
            'safety_limiter': {'type': 'Limiter', 'parameters': {
                'clip_limit': round(setup['limiter_dbfs'], 3), 'soft_clip': False}}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['stream_trim', 'safety_limiter']}]}


def emit_camilladsp_yaml(inputs):
    """The YAML of the configuration. It is read back and linted, so that the text itself is what was verified."""
    config = build_camilladsp_config(inputs)
    text = dump_yaml(config)
    again = parse_yaml(text)
    report = lint_dsp_config(again)
    if again != config or report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise NetworkStreamingBufferError('unsafe_config', 'camilladsp: the configuration does not pass the DSP linter')
    return text


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise NetworkStreamingBufferError('invalid_arguments', message)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.network_streaming_buffer_engine', allow_abbrev=False,
                     description='Why does the stream in the garage stutter or disappear? Read-only diagnostics.',
                     epilog='Exit status: 0 for a diagnosis, whatever its verdict, and 2 for refused values or wrong '
                            'arguments.')
    parser.add_argument('--preset', metavar='NAME', default=DEFAULT_PRESET,
                        help=f"{', '.join(PRESETS)} (default {DEFAULT_PRESET}); the options below replace its values")
    parser.add_argument('--list-presets', action='store_true', help='list the presets and their verdicts')
    parser.add_argument('--json', action='store_true', help='print one JSON object')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print a CamillaDSP configuration; with --json it is in camilladsp_yaml')
    for name in FIELDS:
        option = '--' + name.replace('_', '-')
        if name in FLAGS_BOOL:
            parser.add_argument(option, action=argparse.BooleanOptionalAction, default=None)
        elif name in NUMBERS or name == 'zones':
            low, high = NUMBERS[name][:2] if name in NUMBERS else (1, MAX_ZONES)
            parser.add_argument(option, type=float, metavar='N', help=f'{low:g} to {high:g}')
        else:
            parser.add_argument(option, metavar='NAME', help=', '.join(LINKS if name == 'link_type' else PROTOCOLS))
    return parser


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _text(report):
    setup, ratio = report['inputs'], report['headroom_ratio']
    signal = '' if setup['rssi_dbm'] is None else f" at {setup['rssi_dbm']:g} dBm"
    free = 'nothing' if ratio is None else f'{ratio * 100:.1f} %'
    lines = [f"Stream: {report['verdict']} ({report['preset']})",
             f"  Link       {setup['link_type']}{signal}, loss {setup['packet_loss_pct']:g} %, jitter "
             f"{setup['jitter_ms']:g} ms, round trip {setup['rtt_ms']:g} ms",
             f"  Bandwidth  {report['total_mbps']:g} of {report['effective_throughput_mbps']:g} Mbps for "
             f"{setup['zones']} zone(s) of {setup['protocol']}, {free} free",
             f"  Buffer     {setup['receiver_buffer_ms']:g} ms, recommended {report['recommended_buffer_ms']:g} ms, margin "
             f"{report['buffer_margin_ms']:+g} ms",
             f"  CamillaDSP chunksize {report['recommended_chunksize']}, queuelimit {report['recommended_queuelimit']}",
             f"Flags: {', '.join(report['flags']) or 'none'}"]
    if report['remediation']:
        lines += ['What to do:', *(f"  {number}. {item['message']}"
                                   for number, item in enumerate(report['remediation'], 1))]
    return '\n'.join([*lines, report['safety_note']])


def _execute(options):
    """The text to print."""
    as_json, emit = options.pop('json'), options.pop('emit_yaml')
    if options.pop('list_presets'):
        found = list_presets()
        return _dump({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_presets', 'presets': found}) if as_json else \
            '\n'.join(f"{item['verdict']:<21}  {item['name']:<39}  {item['description']}" for item in found)
    name = options.pop('preset')
    report = diagnose_preset(name, options)
    if emit:
        report['camilladsp_yaml'] = emit_camilladsp_yaml(report['inputs'])
        if not as_json:
            return (f"# {report['verdict']} ({name}). {SAFETY_NOTE}\n# Set both devices and the samplerate of your source.\n"
                    + report['camilladsp_yaml'].rstrip('\n'))
    return _dump(report) if as_json else _text(report)


def main(argv=None):
    """0 for a diagnosis, 2 for a refusal: one line on stderr, or with ``--json`` an object on stdout."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        print(_execute(vars(_parser().parse_args(argv))))
    except NetworkStreamingBufferError as error:
        if '--json' in argv:
            print(_dump({'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': False, 'refused': True, 'read_only': True,
                         'error': {'code': error.code, 'field': error.field, 'message': error.message}}))
        else:
            print(ascii(f'error: {error.code}: {error.message}')[1:-1], file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
