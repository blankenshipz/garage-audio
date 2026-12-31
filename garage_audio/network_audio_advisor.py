"""Network audio advisor: stream bandwidth, Wi-Fi link budget and multi-room jitter buffer (stdlib only).

``plan_stream_bandwidth(payload)`` checks whether a link carries the streams of all zones.
``evaluate_wifi_link(payload)`` estimates the signal and the signal-to-noise ratio of a Wi-Fi link into the garage.
``evaluate_jitter_buffer(payload)`` checks a playback buffer against the delay, the jitter and the loss of a network.
``audit_network_audio_plan(inputs, result)`` checks a result of these three against its inputs and never raises.

The first three take one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Bandwidth, in kbps = 1000 bits/s and Mbps = 1000 kbps:

* PCM = sample rate * bit depth * channels / 1000, with the samples packed. A sender that pads 24-bit samples to 32
  bits needs ``bit_depth`` 32 here.
* FLAC = 0.70 * PCM and ALAC = 0.72 * PCM, for loud and dense music; quiet music needs less, and noise can need more.
  AirPlay 2 counts as ALAC at the stated format. It can also send AAC, which needs less, so this is the cautious choice.
* spotify_ogg_320 = 320, opus_256 = 256 and aac_256 = 256 kbps for stereo. Sample rate and bit depth do not change
  them; another number of channels scales them by channels / 2.
* On the wire = encoded rate * 1.08 for the RTP or TCP, IP and link headers. All zones = that * zone_count, since each
  zone gets its own copy (unicast, as with Music Assistant and Snapcast).
* Usable = practical throughput * airtime factor. The practical throughput is the measured one, or else the one from
  PRACTICAL_THROUGHPUT_MBPS. The airtime factor is 0.5 for Wi-Fi and 1 for a wire. Wi-Fi is half-duplex and shared: a
  stream from a server on Wi-Fi is sent twice, to the access point and on to the speaker, and neighbours take airtime
  too. It is used for a measured throughput as well, which is cautious if the server is wired.
* Utilization = all zones / usable. Up to and with 30 % passes, up to and with 50 % warns, and above that fails.

Wi-Fi link, with the distance d in m and the band f in GHz:

* Free-space loss = 20 log10(d) + 20 log10(1000 f) - 27.55 dB from 1 m. Below 1 m it is the exact
  20 log10(4 pi d / wavelength); the two agree within 0.003 dB. Within a few cm of an antenna neither is realistic.
* RSSI = transmit power + both antenna gains - free-space loss - the losses of all obstacles (OBSTACLE_LOSS_DB).
* SNR = RSSI - noise floor. With ``shop_emi_risk`` the noise floor is raised by 10 dB, a planning allowance for welders,
  motor drives, chargers and LED drivers.
* An RSSI below -75 dBm or an SNR below 18 dB fails. Otherwise an RSSI below -65 dBm or an SNR below 25 dB warns.
* Active Bluetooth warns at 2.4 GHz, the band it shares. It does not matter at 5 and 6 GHz.

Jitter buffer, in ms:

* Minimum = the larger of the floor (60 for synchronized rooms, else 30) and 4 * p99 jitter + 2 * round trip + 40 if the
  loss is 0.5 % or more, to leave time for sending again.
* Headroom = configured / minimum. Below 1 fails, and from 1 to below 1.35 warns.
* A loss of 2 % or more fails, and from 0.5 % to below 2 % warns.

Computed values are judged as reported, rounded to 6 decimals, so that a rounding error of the arithmetic does not
decide.

What it cannot know: reflections and fading, interference from neighbours, antenna patterns, the power of the weaker
speaker on the way back, the transmit limits of your country, roaming, mesh hops, other traffic on the link, multicast,
the CPU of a server or a speaker, bursts of loss, and clock drift between rooms. The tables are cautious planning
values and not the rating of any product. A measurement at the place of the speaker is better than all of this.

Read-only: nothing here reads a file or a sensor, uses the network or applies a setting. The values are taken as stated.
"""
import json
import math

SCHEMA_VERSION = 1
LIGHT_SPEED_M_S = 299792458.0

# Limits of the input values. SMALLEST stands for "above 0" and keeps every quotient finite.
SMALLEST = 0.001
SAMPLE_RATES_HZ, CHANNELS, ZONES = (44100, 192000), (1, 8), (1, 64)
BIT_DEPTHS = (16, 24, 32)
THROUGHPUT_MBPS = (SMALLEST, 100000.0)
DISTANCE_M = (SMALLEST, 1000.0)
TX_POWER_DBM, GAIN_DBI, NOISE_DBM = (-30.0, 40.0), (-20.0, 40.0), (-120.0, -20.0)
OBSTACLE_COUNT = (1, 64)                    # per type
DELAY_MS, BUFFER_MS, LOSS_PCT = (0.0, 10000.0), (SMALLEST, 100000.0), (0.0, 100.0)

DEFAULT_SAMPLE_RATE_HZ, DEFAULT_BIT_DEPTH, DEFAULT_CHANNELS = 48000, 24, 2
DEFAULT_TX_POWER_DBM, DEFAULT_TX_GAIN_DBI, DEFAULT_RX_GAIN_DBI = 20.0, 3.0, 2.0
DEFAULT_NOISE_FLOOR_DBM = -92.0

# Bandwidth.
PCM_SHARE = {'pcm': 1.0, 'flac': 0.70, 'alac': 0.72, 'airplay2': 0.72}  # of the PCM rate
STEREO_KBPS = {'spotify_ogg_320': 320.0, 'opus_256': 256.0, 'aac_256': 256.0}
CODECS = (*PCM_SHARE, *STEREO_KBPS)
FRAMING_FACTOR = 1.08
# Cautious planning values for the payload one good link really carries, before the airtime factor. They assume: MoCA
# 2.0 without bonding; Wi-Fi 6 and 5 with two streams and 80 MHz in the next room; and Wi-Fi 4 with two streams and
# 20 MHz.
PRACTICAL_THROUGHPUT_MBPS = {'ethernet_1000': 900.0, 'ethernet_100': 94.0, 'wifi_6': 400.0, 'wifi_5': 250.0,
                             'wifi_4': 60.0, 'moca': 400.0}
WIFI_LINKS = ('wifi_6', 'wifi_5', 'wifi_4')
WIFI_AIRTIME_FACTOR = 0.5
MAX_PASS_UTILIZATION_PCT, MAX_WARN_UTILIZATION_PCT = 30.0, 50.0

# Wi-Fi link.
BANDS_GHZ = (2.4, 5.0, 6.0)
# Cautious planning values, the loss in dB of one obstacle at 2.4, 5 and 6 GHz.
OBSTACLE_LOSS_DB = {
    'drywall': (3.0, 4.0, 5.0), 'wood_door': (3.0, 4.0, 5.0), 'insulated_exterior_wall': (6.0, 8.0, 9.0),
    'brick': (8.0, 12.0, 14.0), 'concrete_cmu': (12.0, 18.0, 20.0), 'metal_garage_door': (20.0, 26.0, 28.0),
    'foil_radiant_barrier': (25.0, 30.0, 32.0)}
EMI_NOISE_PENALTY_DB = 10.0
MIN_RSSI_DBM, TARGET_RSSI_DBM = -75.0, -65.0
MIN_SNR_DB, TARGET_SNR_DB = 18.0, 25.0

# Jitter buffer.
SYNC_FLOOR_MS, SINGLE_FLOOR_MS = 60.0, 30.0
JITTER_FACTOR, RTT_FACTOR, LOSS_ALLOWANCE_MS = 4.0, 2.0, 40.0
WARN_LOSS_PCT, FAIL_LOSS_PCT = 0.5, 2.0
TARGET_HEADROOM = 1.35

MAX_DEPTH, MAX_KEY, MAX_INT_BITS, MAX_TEXT = 12, 64, 64, 10000
MAX_INPUT_NODES, MAX_NODES, MAX_BYTES = 1000, 5000, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated values with cautious planning figures and is no '
               'measurement. Measure the throughput, the signal and the loss at the place of the speaker before you '
               'rely on it, and turn the volume down before you change a network or a buffer that is playing.')


class NetworkAudioAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a NetworkAudioAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name, max_nodes, finite=True):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [(name, None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise NetworkAudioAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise NetworkAudioAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise NetworkAudioAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise NetworkAudioAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if finite and not math.isfinite(value):
                raise NetworkAudioAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise NetworkAudioAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise NetworkAudioAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise NetworkAudioAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise NetworkAudioAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise NetworkAudioAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise NetworkAudioAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise NetworkAudioAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise NetworkAudioAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise NetworkAudioAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                       'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='payload'):
    if name not in given:
        raise NetworkAudioAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _optional_number(given, name, default, limits, unit=''):
    return _number(given.get(name, default), f'payload.{name}', limits, unit)


def _optional_count(given, name, default, limits):
    return _count(given.get(name, default), f'payload.{name}', limits)


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _cut(value, up=False):
    """The number for a message, cut and not rounded: 24.999 must not read as 25.00, nor with ``up`` 30.001 as 30.00."""
    scaled = _tidy(value * 100)             # 1.15 * 100 is just below 115
    return f'{(math.ceil(scaled) if up else math.floor(scaled)) / 100:.2f}'


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def judge(self, name, level, message, advice=None):
        """One check with one message, whatever its status is."""
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'checks': findings.checks,
            'recommendations': findings.recommendations, 'warnings': findings.warnings,
            'violations': findings.violations, 'safety_note': SAFETY_NOTE}


# ---- stream bandwidth ----------------------------------------------------------------------------
_STREAM_FIELDS = ('codec', 'sample_rate_hz', 'bit_depth', 'channels', 'zone_count', 'link_type',
                  'measured_throughput_mbps')


def _stream_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _STREAM_FIELDS)
    depth = given.get('bit_depth', DEFAULT_BIT_DEPTH)
    if type(depth) is not int or depth not in BIT_DEPTHS:
        raise NetworkAudioAdvisorError(f"payload.bit_depth: must be one of {', '.join(map(str, BIT_DEPTHS))}")
    measured = given.get('measured_throughput_mbps')
    return {
        'codec': _choice(_required(given, 'codec'), 'payload.codec', CODECS),
        'sample_rate_hz': _optional_count(given, 'sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ, SAMPLE_RATES_HZ),
        'bit_depth': depth,
        'channels': _optional_count(given, 'channels', DEFAULT_CHANNELS, CHANNELS),
        'zone_count': _count(_required(given, 'zone_count'), 'payload.zone_count', ZONES),
        'link_type': _choice(_required(given, 'link_type'), 'payload.link_type', tuple(PRACTICAL_THROUGHPUT_MBPS)),
        'measured_throughput_mbps': None if measured is None else _number(
            measured, 'payload.measured_throughput_mbps', THROUGHPUT_MBPS, ' Mbps')}


def plan_stream_bandwidth(payload):
    """plan_stream_bandwidth(payload: dict) -> dict: whether a link carries the streams of all zones.

    Required:

    * ``codec``: ``pcm``, ``flac``, ``alac``, ``airplay2`` (counted as ALAC), ``spotify_ogg_320``, ``opus_256`` or
      ``aac_256``.
    * ``zone_count``: from 1 to 64. Each zone gets its own copy of the stream.
    * ``link_type``: ``ethernet_1000``, ``ethernet_100``, ``wifi_6``, ``wifi_5``, ``wifi_4`` or ``moca``; the slowest
      link that all these streams share.

    Optional are ``sample_rate_hz`` (48000; a whole number from 44100 to 192000), ``bit_depth`` (24; or 16 or 32),
    ``channels`` (2; from 1 to 8) and ``measured_throughput_mbps``, which replaces the practical throughput of the
    table. Sample rate and bit depth do not matter for the last three codecs, and channels scale them by channels / 2.

    The airtime factor of 0.5 is used for every Wi-Fi link, also with a measured throughput. A utilization of up to and
    with 30 % passes, up to and with 50 % warns, and above that fails.
    """
    inputs, findings = _stream_inputs(payload), _Findings()
    codec, rate, depth, channels, zones, link, measured = inputs.values()
    pcm = rate * depth * channels / 1000.0
    encoded = PCM_SHARE[codec] * pcm if codec in PCM_SHARE else STEREO_KBPS[codec] * channels / 2
    wire = encoded * FRAMING_FACTOR
    aggregate = wire * zones / 1000.0
    wifi = link in WIFI_LINKS
    practical = PRACTICAL_THROUGHPUT_MBPS[link] if measured is None else measured
    airtime = WIFI_AIRTIME_FACTOR if wifi else 1.0
    usable = practical * airtime
    utilization = _tidy(aggregate / usable * 100)

    message = (f'{zones} x {codec} needs {_cut(aggregate, up=True)} Mbps, which is {_cut(utilization, up=True)} % of '
               f'the {usable:.10g} Mbps that {link} can use')
    if utilization > MAX_WARN_UTILIZATION_PCT:
        level, message = 'fail', f'{message}, above the maximum of {MAX_WARN_UTILIZATION_PCT:g} %.'
    elif utilization > MAX_PASS_UTILIZATION_PCT:
        level, message = 'warn', f'{message}; at most {MAX_PASS_UTILIZATION_PCT:g} % is recommended.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('utilization', level, message)
    if level != 'pass':
        if wifi:
            findings.advise('Connect the server and as many speakers as possible by wired Ethernet, or by MoCA over '
                            'existing coax.')
        elif link != 'ethernet_1000':
            findings.advise('Use gigabit Ethernet for the link that all streams share.')
        if zones > 1:
            findings.advise('Play to fewer zones at once over this link, or split the zones between links.')
        if codec in PCM_SHARE:
            findings.advise('Use a lossy codec such as opus_256 for the zones where it is good enough'
                            + (', or FLAC instead of PCM.' if codec == 'pcm' else '.'))
    if measured is None:
        findings.advise('The throughput comes from a cautious table; measure it at the place of the speaker, for '
                        'example with iperf3, and check again.')

    return _report(
        'stream_bandwidth', findings, pcm_kbps=_tidy(pcm), encoded_kbps_per_stream=_tidy(encoded),
        framing_factor=FRAMING_FACTOR, wire_kbps_per_stream=_tidy(wire), aggregate_mbps=_tidy(aggregate),
        practical_throughput_mbps=practical, throughput_source='lookup' if measured is None else 'measured',
        half_duplex=wifi, airtime_factor=airtime, usable_throughput_mbps=_tidy(usable), utilization_pct=utilization,
        headroom_mbps=_tidy(usable - aggregate), max_pass_utilization_pct=MAX_PASS_UTILIZATION_PCT,
        max_warn_utilization_pct=MAX_WARN_UTILIZATION_PCT, inputs=inputs)


# ---- Wi-Fi link ----------------------------------------------------------------------------------
_WIFI_FIELDS = ('band_ghz', 'distance_m', 'tx_power_dbm', 'tx_gain_dbi', 'rx_gain_dbi', 'obstacles',
                'noise_floor_dbm', 'bluetooth_coexistence', 'shop_emi_risk')


def _obstacles(value):
    """[{'type', 'count'}] with each type once, in the order of the table."""
    field, types = 'payload.obstacles', tuple(OBSTACLE_LOSS_DB)
    if isinstance(value, dict):
        pairs = [(kind, _count(count, f'{field}.{kind}', OBSTACLE_COUNT))
                 for kind, count in _object(value, field, types).items()]
    elif isinstance(value, (list, tuple)):
        pairs = []
        for index, item in enumerate(value):
            path = f'{field}[{index}]'
            if isinstance(item, dict):
                given = _object(item, path, ('type', 'count'))
                pairs.append((_choice(_required(given, 'type', path), f'{path}.type', types),
                              _count(given.get('count', 1), f'{path}.count', OBSTACLE_COUNT)))
            else:
                pairs.append((_choice(item, path, types), 1))
    else:
        raise NetworkAudioAdvisorError(f'{field}: must be a list, or an object of type and count')
    totals = {kind: sum(count for name, count in pairs if name == kind) for kind in types}
    return [{'type': kind, 'count': _count(total, f'{field}: the total of {kind}', OBSTACLE_COUNT)}
            for kind, total in totals.items() if total]


def _wifi_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _WIFI_FIELDS)
    band = _required(given, 'band_ghz')
    if type(band) not in (int, float) or band not in BANDS_GHZ:
        raise NetworkAudioAdvisorError(f"payload.band_ghz: must be one of {', '.join(map(str, BANDS_GHZ))}")
    return {
        'band_ghz': float(band),
        'distance_m': _number(_required(given, 'distance_m'), 'payload.distance_m', DISTANCE_M, ' m'),
        'tx_power_dbm': _optional_number(given, 'tx_power_dbm', DEFAULT_TX_POWER_DBM, TX_POWER_DBM, ' dBm'),
        'tx_gain_dbi': _optional_number(given, 'tx_gain_dbi', DEFAULT_TX_GAIN_DBI, GAIN_DBI, ' dBi'),
        'rx_gain_dbi': _optional_number(given, 'rx_gain_dbi', DEFAULT_RX_GAIN_DBI, GAIN_DBI, ' dBi'),
        'obstacles': _obstacles(given.get('obstacles', [])),
        'noise_floor_dbm': _optional_number(given, 'noise_floor_dbm', DEFAULT_NOISE_FLOOR_DBM, NOISE_DBM, ' dBm'),
        'bluetooth_coexistence': _flag(given.get('bluetooth_coexistence', False), 'payload.bluetooth_coexistence'),
        'shop_emi_risk': _flag(given.get('shop_emi_risk', False), 'payload.shop_emi_risk')}


def _free_space_loss(distance, band):
    if distance >= 1:
        return 20 * math.log10(distance) + 20 * math.log10(band * 1000) - 27.55
    return 20 * math.log10(4 * math.pi * distance * band * 1e9 / LIGHT_SPEED_M_S)


def evaluate_wifi_link(payload):
    """evaluate_wifi_link(payload: dict) -> dict: the signal and the signal-to-noise ratio at a Wi-Fi speaker.

    Required are ``band_ghz`` (2.4, 5 or 6) and ``distance_m`` (above 0, up to 1000).

    Optional are ``tx_power_dbm`` (20), ``tx_gain_dbi`` (3), ``rx_gain_dbi`` (2), ``noise_floor_dbm`` (-92),
    ``bluetooth_coexistence`` (false), ``shop_emi_risk`` (false; true raises the noise floor by 10 dB) and
    ``obstacles`` (none). The obstacles are a list of types, or of {``type``, ``count``} with a count of 1 if it is not
    given, or one object of type and count. The types are those of OBSTACLE_LOSS_DB: ``drywall``, ``wood_door``,
    ``insulated_exterior_wall``, ``brick``, ``concrete_cmu``, ``metal_garage_door`` and ``foil_radiant_barrier``. The
    same type given twice is added up.

    An RSSI below -75 dBm or an SNR below 18 dB fails. Otherwise an RSSI below -65 dBm or an SNR below 25 dB warns.
    Bluetooth warns at 2.4 GHz only.
    """
    inputs, findings = _wifi_inputs(payload), _Findings()
    band, distance, power, tx_gain, rx_gain, obstacles, noise, bluetooth, emi = inputs.values()
    column = BANDS_GHZ.index(band)
    breakdown = [{'type': item['type'], 'count': item['count'], 'loss_each_db': OBSTACLE_LOSS_DB[item['type']][column],
                  'loss_db': OBSTACLE_LOSS_DB[item['type']][column] * item['count']} for item in obstacles]
    obstacle_loss = sum((item['loss_db'] for item in breakdown), 0.0)
    path_loss = _free_space_loss(distance, band)
    rssi = _tidy(power + tx_gain + rx_gain - path_loss - obstacle_loss)
    penalty = EMI_NOISE_PENALTY_DB if emi else 0.0
    effective_noise = _tidy(noise + penalty)
    snr = _tidy(rssi - effective_noise)

    wired = ('Do not rely on this link: use wired Ethernet, MoCA over existing coax, or a dedicated access point '
             'inside the garage that is itself wired.')
    closer = ('Move the access point closer or away from metal and masonry, or use a wire; lossless and multi-room '
              'playback can drop out on this link.')
    for name, label, value, unit, minimum, target in (
            ('rssi', 'signal (RSSI)', rssi, 'dBm', MIN_RSSI_DBM, TARGET_RSSI_DBM),
            ('snr', 'signal-to-noise ratio', snr, 'dB', MIN_SNR_DB, TARGET_SNR_DB)):
        message = f'The {label} is {_cut(value)} {unit}'
        if value < minimum:
            findings.judge(name, 'fail', f'{message}, below the minimum of {minimum:g} {unit}.', wired)
        elif value < target:
            findings.judge(name, 'warn', f'{message}; at least {target:g} {unit} is recommended for lossless and '
                                         'multi-room playback.', closer)
        else:
            findings.judge(name, 'pass', message + '.')
    shared = bluetooth and band == 2.4
    findings.judge('bluetooth_coexistence', 'warn' if shared else 'pass',
                   'Bluetooth shares the 2.4 GHz band and can cause dropouts.' if shared else
                   f'Bluetooth is active, but it does not use the {band:g} GHz band.' if bluetooth else
                   'No active Bluetooth is stated.',
                   'Use 5 or 6 GHz for the speaker if the signal allows it, or a wire, or turn Bluetooth off.')
    if emi:
        findings.advise(f'The noise floor was raised by {penalty:g} dB for shop equipment; measure the signal while '
                        'the welder, the compressor, the chargers and the lights are on.')

    return _report(
        'wifi_link', findings, eirp_dbm=_tidy(power + tx_gain), fspl_db=_tidy(path_loss),
        obstacle_loss_db=_tidy(obstacle_loss), obstacle_breakdown=breakdown, rssi_dbm=rssi,
        emi_noise_penalty_db=penalty, effective_noise_floor_dbm=effective_noise, snr_db=snr,
        minimum_rssi_dbm=MIN_RSSI_DBM, target_rssi_dbm=TARGET_RSSI_DBM, minimum_snr_db=MIN_SNR_DB,
        target_snr_db=TARGET_SNR_DB, inputs=inputs)


# ---- jitter buffer -------------------------------------------------------------------------------
_BUFFER_FIELDS = ('rtt_ms', 'jitter_p99_ms', 'packet_loss_pct', 'configured_buffer_ms', 'multi_room_sync',
                  'sample_rate_hz')


def _buffer_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _BUFFER_FIELDS)
    return {
        'rtt_ms': _number(_required(given, 'rtt_ms'), 'payload.rtt_ms', DELAY_MS, ' ms'),
        'jitter_p99_ms': _number(_required(given, 'jitter_p99_ms'), 'payload.jitter_p99_ms', DELAY_MS, ' ms'),
        'packet_loss_pct': _number(_required(given, 'packet_loss_pct'), 'payload.packet_loss_pct', LOSS_PCT, ' %'),
        'configured_buffer_ms': _number(_required(given, 'configured_buffer_ms'), 'payload.configured_buffer_ms',
                                        BUFFER_MS, ' ms'),
        'multi_room_sync': _flag(given.get('multi_room_sync', True), 'payload.multi_room_sync'),
        'sample_rate_hz': _optional_count(given, 'sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ, SAMPLE_RATES_HZ)}


def evaluate_jitter_buffer(payload):
    """evaluate_jitter_buffer(payload: dict) -> dict: whether a playback buffer is large enough for a network.

    Required are ``rtt_ms`` (round trip), ``jitter_p99_ms``, ``packet_loss_pct`` (from 0 to 100) and
    ``configured_buffer_ms`` (above 0). Optional are ``multi_room_sync`` (true) and ``sample_rate_hz`` (48000).

    A buffer below the minimum fails, and one below 1.35 times the minimum warns. A loss of 2 % or more fails whatever
    the buffer is, and from 0.5 % to below 2 % warns. ``recommended_buffer_ms`` is 1.35 times the minimum, rounded up
    to a whole ms. The frames are samples per channel at ``sample_rate_hz`` and can be fractions.
    """
    inputs, findings = _buffer_inputs(payload), _Findings()
    rtt, jitter, loss, configured, sync, rate = inputs.values()
    floor = SYNC_FLOOR_MS if sync else SINGLE_FLOOR_MS
    allowance = LOSS_ALLOWANCE_MS if loss >= WARN_LOSS_PCT else 0.0
    network = _tidy(JITTER_FACTOR * jitter + RTT_FACTOR * rtt + allowance)
    minimum = max(floor, network)
    headroom = _tidy(configured / minimum)
    recommended = math.ceil(_tidy(minimum * TARGET_HEADROOM))

    message = f'The packet loss is {loss:.10g} %'
    if loss >= FAIL_LOSS_PCT:
        level, message = 'fail', f'{message}; at {FAIL_LOSS_PCT:g} % or more no buffer makes playback reliable.'
    elif loss >= WARN_LOSS_PCT:
        level, message = 'warn', f'{message}; less than {WARN_LOSS_PCT:g} % is recommended.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('packet_loss', level, message,
                   'Find the cause of the loss first: use wired Ethernet or MoCA, a better Wi-Fi signal or a less busy '
                   'channel.')
    message = f'The buffer of {configured:.10g} ms is {_cut(headroom)} times the safe minimum of {minimum:.10g} ms'
    if configured < minimum:
        level, message = 'fail', (f'The buffer of {configured:.10g} ms is below the safe minimum of '
                                  f'{minimum:.10g} ms.')
    elif headroom < TARGET_HEADROOM:
        level, message = 'warn', f'{message}; at least {TARGET_HEADROOM:g} times is recommended.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('buffer_size', level, message,
                   f'Set the buffer to {recommended} ms or more, the same in every synchronized room. A larger buffer '
                   'delays the sound, which matters for video and live monitoring.')

    return _report(
        'jitter_buffer', findings, buffer_floor_ms=floor, loss_allowance_ms=allowance, network_need_ms=network,
        min_safe_buffer_ms=minimum, recommended_buffer_ms=recommended, headroom_ratio=headroom,
        target_headroom_ratio=TARGET_HEADROOM, configured_buffer_frames=_tidy(configured * rate / 1000),
        min_safe_buffer_frames=_tidy(minimum * rate / 1000), inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_FUNCTIONS = {'plan_stream_bandwidth': plan_stream_bandwidth, 'evaluate_wifi_link': evaluate_wifi_link,
              'evaluate_jitter_buffer': evaluate_jitter_buffer}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_VERDICT_FIELDS = ('ok', 'status', 'checks', 'recommendations', 'warnings', 'violations')
_REDO = 'Do not use this result; make a new one from the inputs.'


def _listed(texts, level, advice):
    """The troubles for one check, cut to the first few."""
    found = [(level, text, advice) for text in texts[:MAX_LISTED]]
    if len(texts) > MAX_LISTED:
        found.append((level, f'{len(texts) - MAX_LISTED} more of this kind.', advice))
    return found


def _differences(expected, claimed, path):
    """Yields what is wrong with ``claimed``."""
    if isinstance(expected, dict):
        if not isinstance(claimed, dict):
            yield f'{path}: is not an object.'
            return
        if any(key not in expected for key in claimed):
            yield f'{path}: has an unknown field.'
        for key, value in expected.items():
            if key in claimed:
                yield from _differences(value, claimed[key], f'{path}.{key}')
            else:
                yield f'{path}.{key}: is missing.'
    elif isinstance(expected, list):
        if not isinstance(claimed, (list, tuple)) or len(claimed) != len(expected):
            yield f'{path}: is not a list of {len(expected)} entries.'
            return
        for index, (value, item) in enumerate(zip(expected, claimed)):
            yield from _differences(value, item, f'{path}[{index}]')
    elif type(expected) in (int, float):    # JSON writers can turn 5.0 into 5; a bool is never a number
        if type(claimed) not in (int, float) or claimed != expected:
            yield f'{path}: does not match the recomputed {expected:.10g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _audit(inputs, result, findings, facts):
    # The result comes first and may hold a NaN here, so that its flags are checked whatever the inputs are. A NaN
    # equals nothing, so the comparison below refuses it.
    nodes = _walk(result, 'result', MAX_NODES, finite=False)
    if type(result) is not dict or not result:
        raise NetworkAudioAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', _listed(
        [f'{path[:200]}: must be false; this advisor never changes anything.'
         for path in [*(f'result.{flag}' for flag in _FLAGS if flag not in result),
                      *(path for path, key, value in nodes if key in _FLAGS and value is not False)]],
        'fail', 'Find out what was changed, and check the network and the players by hand.'),
        'The result states that nothing was applied.')

    _walk(inputs, 'inputs', MAX_INPUT_NODES)
    given = _object(inputs, 'inputs', ('function', 'payload'))
    function = _choice(_required(given, 'function', 'inputs'), 'inputs.function', tuple(_FUNCTIONS))
    payload = _required(given, 'payload', 'inputs')
    if type(payload) is not dict:
        raise NetworkAudioAdvisorError('inputs.payload: must be an object')
    facts['audited_function'] = function
    expected = _FUNCTIONS[function](payload)
    facts['recomputed_ok'], facts['recomputed_status'] = expected['ok'], expected['status']

    texts = {'structure': [], 'figures': [], 'verdict': []}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = 'structure' if key in _STRUCTURE_FIELDS else 'verdict' if key in _VERDICT_FIELDS else 'figures'
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {name: _listed(items, 'fail', _REDO) for name, items in texts.items()}
    # A stated risk is an honest result, so it is passed on as a warning.
    found['verdict'] += [('warn', f'Stated risk: {text}', None)
                         for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('figures', 'The figures agree with the inputs.'),
                          ('verdict', 'The verdict and the advice agree with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_network_audio_plan(inputs, result):
    """audit_network_audio_plan(inputs: dict, result: dict) -> dict: check a result of this module against its inputs.

    ``inputs`` is {``function``: the name of the function that made the result, ``payload``: what was given to it},
    and ``result`` is what it returned. The whole result is worked out again. A field that is missing, unknown or
    different fails, and so does anything that says that something was applied. A boolean never counts as a number.

    ``ok`` says that the result is genuine, **not** that the network is good: an honest result that reports a
    failure is ``ok`` with warnings. ``recomputed_ok`` and ``recomputed_status`` are those of the plan itself, or None
    if they could not be worked out.

    This never raises: what cannot be read is an error, and the checks that could not be made are ``skipped``. The
    check ``read_only`` is made even if the inputs are refused, as long as the result itself can be read.
    ``errors`` and ``violations`` have the same content; the latter is the name in the other reports.
    """
    findings = _Findings()
    facts = {'audited_function': None, 'recomputed_ok': None, 'recomputed_status': None}
    try:
        _audit(inputs, result, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, NetworkAudioAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    return _report('audit', findings, errors=list(findings.violations), **facts)
