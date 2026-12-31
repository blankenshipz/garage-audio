"""Latency of multi-room zones, their skew at the ear, clock drift and non-negative alignment delays (stdlib only).

``analyze_group(group)`` judges a group of zones as configured and ``align_group(group)`` calculates new delays for it.
Both take a ``Group`` or a dict of its fields and return a frozen report; ``to_dict()`` is plain JSON. The parts are
also there on their own: ``speed_of_sound_m_s``, ``acoustic_delay_ms``, ``buffer_ms``, ``classify_skew``,
``classify_chunk_buffer``, ``drift_ms_per_hour``, ``clock_drift_ms``, ``solve_delays``, ``load_group`` and
``list_presets``.

Every invalid value raises ``MultiroomSyncError``, a ``ValueError`` whose message starts with the name of the field.
Bools, NaN, infinities and texts are no numbers.

Latency of one zone in ms, the sum of:

* network jitter buffer, codec decoding and group delay of the FIR or IIR filters, as stated;
* CamillaDSP chunk buffer, chunksize * queue_depth / sample rate. ``queue_depth`` is the number of chunks that wait at
  the same time and is 1 by default: the chunk that is being filled. CamillaDSP may queue more, typically up to 4; state
  it if they stay filled. The underrun limits below apply to this same product;
* ALSA buffer of the DAC, period_size * periods / sample rate;
* wireless link, a typical value for ``link`` unless ``wireless_latency_ms`` is given;
* the way through the air, distance / c with c = 331.3 + 0.606 * T m/s.

The arrival is this latency plus the configured delays, ``dsp_delay_ms`` and ``player_delay_ms``. A negative DSP delay
fails and counts as 0 here, because no filter can play a sound before it has arrived.

Judgements:

* Skew of two arrivals: up to 1.0 ms COHERENT, up to 10.0 ms COMB_FILTER_RISK, up to 30.0 ms HAAS_PULL, all inclusive,
  and AUDIBLE_ECHO_FAIL above. The middle two warn and the last one fails. Sums are rounded to 1e-9 ms first, so that
  float noise does not move a value over a limit.
* Two zones overlap if both have ``acoustic_overlap``. Other pairs are reported, but never judged.
* Chunk buffer: below 5.0 ms warns and below 2.0 ms fails on a standard kernel without real-time scheduling. Exactly
  5.0 ms is fine and exactly 2.0 ms warns.
* Drift: 1 ppm between two free-running DACs is 3.6 ms per hour (3600 s * 1e-6 = 3.6e-3 s). It is taken over the whole
  play cap, at most 240 min, and judged by the skew limits. ``clock_ppm`` is what is left after any rate correction by
  the player, and is positive for a clock that runs fast.
* Safety: a finite value outside ``SAFETY_LIMITS`` or a DSP delay outside 0.0 to 20.0 ms fails. It is not clamped.

Alignment: delay = largest latency - latency of the zone, never negative, for all zones of the group. These delays
replace the configured ones. Up to 20.0 ms goes into CamillaDSP; a larger one goes as a whole into the player or server
(Music Assistant, Snapcast), with 0 in CamillaDSP. A fixed delay cannot remove drift.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. Only ``--input`` reads a
file. The values are taken as stated.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import itertools
import json
import math
import os
import sys
from typing import Optional

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'sample_rate_hz': (8000.0, 384000.0, 'Hz'), 'network_jitter_ms': (0.0, 10000.0, 'ms'),
    'codec_decode_ms': (0.0, 1000.0, 'ms'), 'filter_delay_ms': (0.0, 2000.0, 'ms'),
    'wireless_latency_ms': (0.0, 5000.0, 'ms'), 'player_delay_ms': (0.0, 10000.0, 'ms'),
    'distance_m': (0.0, 1000.0, 'm'), 'clock_ppm': (-1000.0, 1000.0, 'ppm'), 'temperature_c': (-40.0, 60.0, 'C')}
INTEGER_LIMITS = {'chunksize': (1, 1048576), 'queue_depth': (1, 16), 'period_size': (1, 1048576), 'periods': (1, 64)}
MAX_ZONES = 16
MAX_NAME_LENGTH = 64

# Typical latency of each link in ms, and the range in which it usually is.
LINKS = {'wired': (0.0, 0.0, 0.0), 'snapcast_wifi': (6.0, 2.0, 10.0), 'airplay2': (35.0, 20.0, 50.0),
         'bluetooth': (160.0, 120.0, 200.0)}

# Judgements.
SEVERITIES = ('PASS', 'WARN', 'FAIL')
SKEW_CLASSES = ('COHERENT', 'COMB_FILTER_RISK', 'HAAS_PULL', 'AUDIBLE_ECHO_FAIL')
SKEW_LIMITS_MS = (1.0, 10.0, 30.0)
SKEW_SEVERITY = dict(zip(SKEW_CLASSES, ('PASS', 'WARN', 'WARN', 'FAIL')))
WARN_CHUNK_MS, FAIL_CHUNK_MS = 5.0, 2.0

# Hard safety bounds, all inclusive; None is open.
DSP_DELAY_MS = (0.0, 20.0)
PLAY_CAP_MIN = 240.0
SAFETY_LIMITS = {
    'eq_gain_db': (None, 0.0, 'dB'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'sweep_dbfs': (None, -12.0, 'dBFS'),
    'identify_dbfs': (None, -20.0, 'dBFS'), 'tweeter_hpf_hz': (800.0, None, 'Hz'),
    'play_cap_min': (None, PLAY_CAP_MIN, 'min')}

MAX_INPUT_BYTES = 262144
MAX_INPUT_DEPTH = 8
DIGITS = 9
PLACEMENTS = ('none', 'camilladsp', 'player_server')

PRESETS = {
    'garage-plus-driveway-wired-coherent': {
        'description': 'garage and driveway speakers on one wired DAC at almost the same distance',
        'zones': [{'name': 'garage', 'distance_m': 3.0}, {'name': 'driveway', 'distance_m': 3.3}]},
    'garage-plus-patio-snapcast-aligned': {
        'description': 'wired garage delayed in CamillaDSP to match a Snapcast patio on Wi-Fi',
        'zones': [{'name': 'garage', 'distance_m': 3.0, 'network_jitter_ms': 20.0, 'codec_decode_ms': 1.0,
                   'dsp_delay_ms': 8.9},
                  {'name': 'patio', 'distance_m': 4.0, 'network_jitter_ms': 20.0, 'codec_decode_ms': 1.0,
                   'link': 'snapcast_wifi'}]},
    'garage-fir-vs-kitchen-iir-skew-warn': {
        'description': 'linear-phase FIR of 2049 taps in the garage against IIR filters in the kitchen',
        'zones': [{'name': 'garage', 'distance_m': 3.0, 'filter_delay_ms': 21.333},
                  {'name': 'kitchen', 'distance_m': 3.0, 'filter_delay_ms': 1.0}]},
    'garage-plus-bluetooth-patio-echo-fail': {
        'description': 'wired garage next to a Bluetooth speaker on the patio',
        'zones': [{'name': 'garage', 'distance_m': 3.0},
                  {'name': 'patio', 'distance_m': 4.0, 'codec_decode_ms': 5.0, 'link': 'bluetooth'}]},
    'dual-usb-dac-clock-drift-4hr': {
        'description': 'two free-running USB DACs, 20 ppm apart and without rate correction, for four hours; fails',
        'zones': [{'name': 'garage', 'distance_m': 3.0, 'clock_ppm': 12.0},
                  {'name': 'workshop', 'distance_m': 3.0, 'clock_ppm': -8.0}]},
    'tight-alsa-buffer-underrun-warn': {
        'description': 'chunks of 128 frames and short ALSA periods on a standard kernel',
        'zones': [{'name': 'garage', 'distance_m': 3.0, 'chunksize': 128, 'period_size': 64, 'periods': 2},
                  {'name': 'driveway', 'distance_m': 3.2, 'chunksize': 128, 'period_size': 64, 'periods': 2}]},
    'open-breezeway-three-zone-sync': {
        'description': 'garage, breezeway and kitchen that hear each other, aligned in CamillaDSP',
        'zones': [{'name': 'garage', 'distance_m': 3.0, 'dsp_delay_ms': 11.8},
                  {'name': 'breezeway', 'distance_m': 5.0, 'link': 'snapcast_wifi'},
                  {'name': 'kitchen', 'distance_m': 2.0, 'filter_delay_ms': 4.0, 'dsp_delay_ms': 10.7}]},
    'unsafe-dsp-delay-over-20ms-fail': {
        'description': 'zones in sync, but by a CamillaDSP delay of 25 ms, above the bound of 20 ms',
        'zones': [{'name': 'garage', 'distance_m': 3.0, 'dsp_delay_ms': 25.0},
                  {'name': 'patio', 'distance_m': 3.0, 'filter_delay_ms': 25.0}]},
    'garage-plus-isolated-bedroom-pass': {
        'description': 'AirPlay 2 bedroom that nobody hears together with the garage',
        'zones': [{'name': 'garage', 'distance_m': 3.0},
                  {'name': 'bedroom', 'distance_m': 2.0, 'link': 'airplay2', 'acoustic_overlap': False}]},
    'critical-chunk-underrun-fail': {
        'description': 'chunks of 64 frames, which a standard kernel cannot hold',
        'zones': [{'name': 'garage', 'distance_m': 3.0, 'chunksize': 64},
                  {'name': 'driveway', 'distance_m': 3.2, 'chunksize': 64}]},
}

SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Turn '
               'the volume down before you change a delay, and measure the arrivals afterwards.')


class MultiroomSyncError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a MultiroomSyncError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _finite(value, name):
    if not _is_finite(value):
        raise MultiroomSyncError(f'{name}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def _number(value, name):
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        raise MultiroomSyncError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0


def _integer(value, name):
    low, high = INTEGER_LIMITS[name]
    if type(value) is not int or not low <= value <= high:
        raise MultiroomSyncError(f'{name}: must be a whole number from {low} to {high}')
    return value


def _play_cap(value, name='play_cap_min'):
    """A finite float above 0. Whether it is within the cap is a judgement and not checked here."""
    if not _is_finite(value) or value <= 0:
        raise MultiroomSyncError(f'{name}: must be a finite number above 0 min')
    return float(value)


def _name(value, field='name'):
    if (type(value) is not str or not 0 < len(value) <= MAX_NAME_LENGTH or not value.isprintable()
            or value != value.strip()):
        raise MultiroomSyncError(f'{field}: must be a printable text of 1 to {MAX_NAME_LENGTH} characters without '
                                 'spaces around it')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise MultiroomSyncError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _items(value, name):
    """A list of anything that can be iterated, but not of the keys of a dict or the characters of a text."""
    try:
        if isinstance(value, (dict, str, bytes)):
            raise TypeError
        return list(value)
    except TypeError:
        raise MultiroomSyncError(f'{name}: must be a list') from None


def _build(kind, values, where):
    """A dataclass from a dict; unknown and missing fields are refused."""
    if type(values) is not dict:
        raise MultiroomSyncError(f'{where}: must be an object')
    fields = {field.name: field for field in dataclasses.fields(kind)}
    for name in values:
        if name not in fields:
            shown = repr(name[:MAX_NAME_LENGTH]) if type(name) is str else f'a key of type {type(name).__name__}'
            raise MultiroomSyncError(f'{where}: {shown} is not a known field', 'unknown_field')
    for name, field in fields.items():
        if name not in values and field.default is dataclasses.MISSING:
            raise MultiroomSyncError(f'{where}: {name} is required', 'missing_field')
    return kind(**values)


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value):
    return round(value, DIGITS) + 0.0       # no -0.0


def _plain(value):
    """A dataclass value as JSON types, with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='PASS')


def speed_of_sound_m_s(temperature_c=20.0):
    """331.3 + 0.606 * T, the speed of sound in air."""
    return 331.3 + 0.606 * _number(temperature_c, 'temperature_c')


def acoustic_delay_ms(distance_m, temperature_c=20.0):
    """The time that sound takes over a distance."""
    return _number(distance_m, 'distance_m') / speed_of_sound_m_s(temperature_c) * 1000


def buffer_ms(frames, count, sample_rate_hz):
    """The length of ``count`` buffers of ``frames`` each."""
    frames, count = _integer(frames, 'period_size'), _integer(count, 'periods')
    return frames * count * 1000 / _number(sample_rate_hz, 'sample_rate_hz')


def classify_skew(skew_ms):
    """COHERENT, COMB_FILTER_RISK, HAAS_PULL or AUDIBLE_ECHO_FAIL. The sign does not matter."""
    size = abs(_finite(skew_ms, 'skew_ms'))
    return next((name for name, limit in zip(SKEW_CLASSES, SKEW_LIMITS_MS) if size <= limit), SKEW_CLASSES[-1])


def classify_chunk_buffer(chunk_ms):
    """FAIL below 2.0 ms, WARN below 5.0 ms, else PASS."""
    size = _finite(chunk_ms, 'chunk_ms')
    if size < 0:
        raise MultiroomSyncError('chunk_ms: must not be negative')
    return 'FAIL' if size < FAIL_CHUNK_MS else 'WARN' if size < WARN_CHUNK_MS else 'PASS'


def drift_ms_per_hour(ppm):
    """The drift of two clocks that are ``ppm`` apart: 3600 s * ppm / 1e6 in ms, which is 3.6 ms for each ppm."""
    return _finite(abs(_finite(ppm, 'ppm')) * 3600 * 1000 / 1e6, 'ppm')     # refuses an overflow


def clock_drift_ms(ppm, session_min=PLAY_CAP_MIN):
    """The drift after a session, which may last up to the play cap of 240 min."""
    if _play_cap(session_min, 'session_min') > PLAY_CAP_MIN:
        raise MultiroomSyncError(f'session_min: must be at most {PLAY_CAP_MIN:g} min')
    return _finite(drift_ms_per_hour(ppm) * (session_min / 60), 'ppm')


def _within(value, low, high):
    return (low is None or value >= low) and (high is None or value <= high)


def dsp_delay_is_safe(delay_ms):
    """Whether a delay may be set in CamillaDSP: 0.0 to 20.0 ms."""
    return _within(_finite(delay_ms, 'dsp_delay_ms'), *DSP_DELAY_MS)


# ---- inputs --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Zone:
    """One zone with one DAC. ``dsp_delay_ms`` may be outside its bound, which is a FAIL and no invalid value."""

    name: str
    distance_m: float = 0.0
    sample_rate_hz: float = 48000.0
    network_jitter_ms: float = 0.0
    codec_decode_ms: float = 0.0
    chunksize: int = 1024
    queue_depth: int = 1
    filter_delay_ms: float = 0.0
    period_size: int = 256
    periods: int = 4
    link: str = 'wired'
    wireless_latency_ms: Optional[float] = None
    dsp_delay_ms: float = 0.0
    player_delay_ms: float = 0.0
    clock_ppm: float = 0.0
    acoustic_overlap: bool = True

    def __post_init__(self):
        _name(self.name)
        _choice(self.link, 'link', LINKS)
        for name in INTEGER_LIMITS:
            _integer(getattr(self, name), name)
        for name in LIMITS:
            if hasattr(self, name) and not (name == 'wireless_latency_ms' and self.wireless_latency_ms is None):
                object.__setattr__(self, name, _number(getattr(self, name), name))
        object.__setattr__(self, 'dsp_delay_ms', _finite(self.dsp_delay_ms, 'dsp_delay_ms'))
        if type(self.acoustic_overlap) is not bool:
            raise MultiroomSyncError('acoustic_overlap: must be true or false')

    def to_dict(self):
        """The zone as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Group:
    """Zones that play together, the air temperature and the safety values. ``zones`` may hold dicts."""

    zones: tuple
    name: str = 'group'
    description: str = ''
    temperature_c: float = 20.0
    eq_gain_db: float = 0.0
    limiter_dbfs: float = -1.0
    sweep_dbfs: float = -18.0
    identify_dbfs: float = -24.0
    tweeter_hpf_hz: Optional[float] = None
    play_cap_min: float = PLAY_CAP_MIN

    def __post_init__(self):
        _name(self.name)
        if self.description != '':
            if type(self.description) is not str or len(self.description) > 200 or not self.description.isprintable():
                raise MultiroomSyncError('description: must be a printable text of up to 200 characters')
        if type(self.zones) not in (list, tuple) or not 0 < len(self.zones) <= MAX_ZONES:
            raise MultiroomSyncError(f'zones: must be a list of 1 to {MAX_ZONES} zones')
        zones = []
        for index, zone in enumerate(self.zones):
            try:
                zones.append(zone if isinstance(zone, Zone) else _build(Zone, zone, 'zone'))
            except MultiroomSyncError as error:
                raise MultiroomSyncError(f'zones[{index}].{error.message}', error.code) from None
        names = [zone.name.casefold() for zone in zones]
        if len(set(names)) != len(names):
            raise MultiroomSyncError('zones: every name must be there only once, in any case', 'duplicate_zone')
        object.__setattr__(self, 'zones', tuple(zones))
        object.__setattr__(self, 'temperature_c', _number(self.temperature_c, 'temperature_c'))
        for name in SAFETY_LIMITS:
            value = getattr(self, name)
            if name == 'play_cap_min':
                value = _play_cap(value)
            elif value is not None or name != 'tweeter_hpf_hz':
                value = _finite(value, name)
            object.__setattr__(self, name, value)

    def to_dict(self):
        """The group as plain JSON."""
        return _plain(dataclasses.asdict(self))


def _group(value):
    return value if isinstance(value, Group) else _build(Group, value, 'group')


# ---- reading JSON --------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the parser, which is recursive, sees it."""
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > MAX_INPUT_DEPTH:
                raise MultiroomSyncError(f'input: is nested deeper than {MAX_INPUT_DEPTH} levels', 'input_too_deep')
        elif char in ']}':
            depth -= 1


def _refuse_constant(text):
    raise MultiroomSyncError(f'input: {text} is no JSON number', 'invalid_json')


def _unique_object(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise MultiroomSyncError('input: an object has the same key twice', 'invalid_json')
    return found


def load_group(data):
    """A Group from JSON as bytes or text, with bounds on size and nesting."""
    if type(data) is str:
        data = data.encode('utf-8', 'surrogatepass')
    if type(data) is not bytes:
        raise MultiroomSyncError('input: must be JSON as text or bytes')
    if len(data) > MAX_INPUT_BYTES:
        raise MultiroomSyncError(f'input: is larger than {MAX_INPUT_BYTES} bytes', 'input_too_large')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        values = json.loads(text, parse_constant=_refuse_constant, object_pairs_hook=_unique_object)
    except MultiroomSyncError:
        raise
    except (ValueError, RecursionError):    # also bad UTF-8 and an int with too many digits
        raise MultiroomSyncError('input: is no valid JSON', 'invalid_json') from None
    return _group(values)


def _read_group(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:  # ValueError for a path with a null byte
        reason = getattr(error, 'strerror', None) or 'bad path'
        raise MultiroomSyncError(f'input: cannot be read, {reason}', 'unreadable_input') from None
    return load_group(data)


# ---- calculation ---------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class ZoneLatency:
    """The parts of the latency of one zone, their sum, and the arrival with the configured delays."""

    name: str
    network_jitter_ms: float
    codec_decode_ms: float
    chunk_buffer_ms: float
    filter_delay_ms: float
    alsa_buffer_ms: float
    wireless_ms: float
    acoustic_ms: float
    total_ms: float
    dsp_delay_ms: float
    player_delay_ms: float
    arrival_ms: float
    underrun_status: str

    def to_dict(self):
        """The latency as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class PairSkew:
    """The skew of two zones at the start, their drift over the play cap, and the largest skew until then."""

    zones: tuple
    overlapping: bool
    skew_ms: float
    classification: str
    clock_skew_ppm: float
    drift_ms_per_hour: float
    drift_ms: float
    drift_classification: str
    peak_skew_ms: float
    peak_classification: str

    def to_dict(self):
        """The pair as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class ZoneDelay:
    """The delay that a zone needs, where it is applied, and what is left of the skew."""

    name: str
    latency_ms: float
    required_delay_ms: float
    applied_in: str
    camilladsp_delay_ms: float
    player_delay_ms: float
    aligned_ms: float
    residual_skew_ms: float

    def to_dict(self):
        """The delay as plain JSON."""
        return _plain(dataclasses.asdict(self))


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    severity: str
    message: str

    def to_dict(self):
        """The finding as plain JSON."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class SyncReport:
    """The group as configured (``mode`` analyze) or with solved delays (``mode`` align)."""

    mode: str
    group: Group
    zones: tuple
    pairs: tuple
    delays: tuple
    findings: tuple

    @property
    def status(self):
        """The worst severity of all findings."""
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        """Whether nothing fails."""
        return self.status != 'FAIL'

    @property
    def worst_pair(self):
        """The overlapping pair with the largest skew at the start, or None."""
        return max((pair for pair in self.pairs if pair.overlapping), key=lambda pair: pair.skew_ms, default=None)

    def to_dict(self):
        """The report as plain JSON."""
        report = {'schema_version': SCHEMA_VERSION, 'mode': self.mode, 'name': self.group.name, 'status': self.status,
                  'ok': self.ok, 'inputs': self.group.to_dict(),
                  'speed_of_sound_m_s': _tidy(speed_of_sound_m_s(self.group.temperature_c)),
                  'zones': [item.to_dict() for item in self.zones], 'pairs': [item.to_dict() for item in self.pairs]}
        if self.mode == 'align':
            report['delays'] = [item.to_dict() for item in self.delays]
        return {**report, 'findings': [item.to_dict() for item in self.findings], 'safety_note': SAFETY_NOTE}


def zone_latency(zone, temperature_c=20.0):
    """The ZoneLatency of a Zone or a dict of its fields."""
    zone = zone if isinstance(zone, Zone) else _build(Zone, zone, 'zone')
    wireless = LINKS[zone.link][0] if zone.wireless_latency_ms is None else zone.wireless_latency_ms
    chunk = zone.chunksize * zone.queue_depth * 1000 / zone.sample_rate_hz
    parts = (zone.network_jitter_ms, zone.codec_decode_ms, chunk, zone.filter_delay_ms,
             buffer_ms(zone.period_size, zone.periods, zone.sample_rate_hz), wireless,
             acoustic_delay_ms(zone.distance_m, temperature_c))
    return ZoneLatency(zone.name, *parts, _tidy(math.fsum(parts)), zone.dsp_delay_ms, zone.player_delay_ms,
                       _tidy(math.fsum((*parts, max(0.0, zone.dsp_delay_ms), zone.player_delay_ms))),
                       classify_chunk_buffer(chunk))


def solve_delays(latencies):
    """The ZoneDelay of each (name, latency in ms): the largest latency minus its own, never negative."""
    pairs = [_items(item, 'latencies') for item in _items(latencies, 'latencies')]
    if any(len(pair) != 2 for pair in pairs):
        raise MultiroomSyncError('latencies: must be pairs of a name and a latency')
    items = [(_name(name), _finite(latency, 'latency_ms')) for name, latency in pairs]
    if not items:
        raise MultiroomSyncError('latencies: must not be empty')
    if any(latency < 0 for _, latency in items):
        raise MultiroomSyncError('latency_ms: must not be negative')
    if len({name.casefold() for name, _ in items}) != len(items):
        raise MultiroomSyncError('latencies: every name must be there only once, in any case', 'duplicate_zone')
    target, found = max(latency for _, latency in items), []
    for name, latency in items:
        delay = max(0.0, _tidy(target - latency))
        place = 'none' if delay == 0 else 'camilladsp' if dsp_delay_is_safe(delay) else 'player_server'
        aligned = latency + delay
        found.append(ZoneDelay(name, latency, delay, place, delay if place == 'camilladsp' else 0.0,
                               delay if place == 'player_server' else 0.0, _tidy(aligned), _tidy(target - aligned)))
    return tuple(found)


def _pairs(group, arrivals):
    """The PairSkew of every two zones, in the order of the zones."""
    minutes, found = min(group.play_cap_min, PLAY_CAP_MIN), []
    for (one, first), (two, second) in itertools.combinations(zip(group.zones, arrivals), 2):
        ppm = one.clock_ppm - two.clock_ppm
        drift = _tidy(clock_drift_ms(ppm, minutes))
        start = first - second
        end = start - math.copysign(drift, ppm)             # a fast clock plays earlier and earlier
        skew, peak = _tidy(abs(start)), _tidy(max(abs(start), abs(end)))
        found.append(PairSkew((one.name, two.name), one.acoustic_overlap and two.acoustic_overlap, skew,
                              classify_skew(skew), _tidy(abs(ppm)), _tidy(drift_ms_per_hour(ppm)), drift,
                              classify_skew(drift), peak, classify_skew(peak)))
    return tuple(found)


# ---- judgement -----------------------------------------------------------------------------------
_SKEW_TEXT = {'COHERENT': 'They sound as one.', 'COMB_FILTER_RISK': 'The sum has comb-filter dips.',
              'HAAS_PULL': 'The sound is pulled towards the earlier zone.',
              'AUDIBLE_ECHO_FAIL': 'This is heard as an echo.'}


def _judge_buffers(zones):
    for zone in zones:
        text = f'{zone.name}: the chunk buffer of {zone.chunk_buffer_ms:.3f} ms'
        if zone.underrun_status == 'PASS':
            yield Finding('CHUNK_BUFFER_OK', 'PASS', f'{text} is long enough.')
        else:
            limit, code = ((FAIL_CHUNK_MS, 'CHUNK_UNDERRUN') if zone.underrun_status == 'FAIL'
                           else (WARN_CHUNK_MS, 'CHUNK_UNDERRUN_RISK'))
            yield Finding(code, zone.underrun_status, f'{text} is below {limit:.1f} ms and may run empty on a standard '
                          'kernel. Use a larger chunksize.')


def _judge_pairs(pairs):
    for pair in pairs:
        if not pair.overlapping:
            continue
        names = ' and '.join(pair.zones)
        yield Finding(f'SKEW_{pair.classification}', SKEW_SEVERITY[pair.classification],
                      f'{names}: {pair.skew_ms:.3f} ms apart. {_SKEW_TEXT[pair.classification]}')
        if not pair.drift_ms:
            continue
        kind = pair.drift_classification
        yield Finding(f'DRIFT_{kind}', SKEW_SEVERITY[kind],
                      f'{names}: the clocks drift by {pair.drift_ms_per_hour:.3f} ms per hour, {pair.drift_ms:.3f} ms '
                      f'within the play cap. {_SKEW_TEXT[kind]}'
                      + ('' if kind == 'COHERENT' else ' A fixed delay cannot remove this; use one clock or a player '
                         'that corrects the rate.'))
        peak = pair.peak_classification
        if SKEW_CLASSES.index(peak) > max(map(SKEW_CLASSES.index, (kind, pair.classification))):
            yield Finding(f'PEAK_{peak}', SKEW_SEVERITY[peak],
                          f'{names}: skew and drift add up to {pair.peak_skew_ms:.3f} ms. {_SKEW_TEXT[peak]}')


def _judge_safety(group):
    failed = []
    for zone in group.zones:
        if not dsp_delay_is_safe(zone.dsp_delay_ms):
            failed.append(Finding('UNSAFE_DSP_DELAY', 'FAIL', f'{zone.name}: dsp_delay_ms of {zone.dsp_delay_ms:.10g} '
                                  f'is outside {DSP_DELAY_MS[0]:.1f} to {DSP_DELAY_MS[1]:.1f} ms. Put larger offsets '
                                  'into the player or server.'))
    for name, (low, high, unit) in SAFETY_LIMITS.items():
        value = getattr(group, name)
        if value is not None and not _within(value, low, high):
            bound = (f'at least {low:g}' if high is None else f'at most {high:g}' if low is None
                     else f'from {low:g} to {high:g}')
            failed.append(Finding(f'UNSAFE_{name.upper()}', 'FAIL', f'{name}: {value:.10g} must be {bound} {unit}.'))
    return failed or [Finding('SAFETY_OK', 'PASS', 'DSP delays, EQ, limiter, test levels and play cap are within the '
                              'safe bounds.')]


def _judge_delays(delays):
    for item in delays:
        if item.applied_in == 'player_server':
            yield Finding('DELAY_IN_PLAYER', 'WARN', f'{item.name}: {item.required_delay_ms:.3f} ms is more than '
                          f'{DSP_DELAY_MS[1]:.1f} ms. Set it in the player or server (Music Assistant, Snapcast) and '
                          'not in CamillaDSP.')
        elif item.applied_in == 'camilladsp':
            yield Finding('DELAY_IN_DSP', 'PASS', f'{item.name}: {item.required_delay_ms:.3f} ms in CamillaDSP.')
        else:
            yield Finding('DELAY_NOT_NEEDED', 'PASS', f'{item.name}: is the latest zone and needs no delay.')


def analyze_group(group):
    """Judge a group with its configured delays and return a SyncReport."""
    group = _group(group)
    zones = tuple(zone_latency(zone, group.temperature_c) for zone in group.zones)
    pairs = _pairs(group, [zone.arrival_ms for zone in zones])
    return SyncReport('analyze', group, zones, pairs, (),
                      (*_judge_safety(group), *_judge_buffers(zones), *_judge_pairs(pairs)))


def align_group(group):
    """Solve the delays of a group and judge it with them. An unsafe configured delay still fails."""
    group = _group(group)
    zones = tuple(zone_latency(zone, group.temperature_c) for zone in group.zones)
    delays = solve_delays((zone.name, zone.total_ms) for zone in zones)
    pairs = _pairs(group, [item.aligned_ms for item in delays])
    return SyncReport('align', group, zones, pairs, delays,
                      (*_judge_safety(group), *_judge_buffers(zones), *_judge_delays(delays), *_judge_pairs(pairs)))


def compare_groups(groups):
    """One dict for each group: as configured, and with solved delays."""
    rows = []
    for group in map(_group, _items(groups, 'groups')):
        before, after = analyze_group(group), align_group(group)
        row = {'name': group.name, 'status': before.status, 'aligned_status': after.status,
               'max_latency_ms': max(zone.total_ms for zone in before.zones),
               'max_required_delay_ms': max(item.required_delay_ms for item in after.delays)}
        for key, pair in (('', before.worst_pair), ('aligned_', after.worst_pair)):
            row[f'{key}worst_skew_ms'] = pair and pair.skew_ms
            row[f'{key}classification'] = pair and pair.classification
        row['max_drift_ms'] = max((pair.drift_ms for pair in before.pairs if pair.overlapping), default=None)
        rows.append(row)
    return rows


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_group(name):
    """The Group of a preset."""
    return _build(Group, {'name': name, **copy.deepcopy(PRESETS[_choice(name, 'preset', PRESETS)])}, 'group')


def thresholds():
    """All limits as plain JSON."""
    return _plain({
        'schema_version': SCHEMA_VERSION, 'skew_limits_ms': dict(zip(SKEW_CLASSES, (*SKEW_LIMITS_MS, None))),
        'skew_severity': dict(SKEW_SEVERITY),
        'chunk_buffer_ms': {'warn_below': WARN_CHUNK_MS, 'fail_below': FAIL_CHUNK_MS},
        'dsp_delay_ms': {'min': DSP_DELAY_MS[0], 'max': DSP_DELAY_MS[1]},
        'safety': {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in SAFETY_LIMITS.items()},
        'links_ms': {name: {'default': usual, 'typical_min': low, 'typical_max': high}
                     for name, (usual, low, high) in LINKS.items()},
        'inputs': {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in LIMITS.items()},
        'integer_inputs': {name: {'min': low, 'max': high} for name, (low, high) in INTEGER_LIMITS.items()},
        'max_zones': MAX_ZONES, 'max_input_bytes': MAX_INPUT_BYTES, 'max_input_depth': MAX_INPUT_DEPTH})


# ---- command line --------------------------------------------------------------------------------
def _report_text(report):
    lines = [f"{report['name']}: {report['status']}",
             f"  Air {report['inputs']['temperature_c']:g} C, sound {report['speed_of_sound_m_s']:.2f} m/s",
             'Latency in ms:',
             '  zone              jitter   codec   chunk  filter    alsa   radio     air     total   arrival']
    keys = ('network_jitter_ms', 'codec_decode_ms', 'chunk_buffer_ms', 'filter_delay_ms', 'alsa_buffer_ms',
            'wireless_ms', 'acoustic_ms')
    lines += [f"  {zone['name']:<16}" + ''.join(f' {zone[key]:>7.2f}' for key in keys)
              + f" {zone['total_ms']:>9.3f} {zone['arrival_ms']:>9.3f}" for zone in report['zones']]
    if 'delays' in report:
        lines.append('Delays in ms, instead of the configured ones:')
        lines += [f"  {item['name']:<16} {item['required_delay_ms']:>9.3f}  {item['applied_in']:<13}  residual "
                  f"{item['residual_skew_ms']:.3f}" for item in report['delays']]
    if report['pairs']:
        lines.append('Pairs with these delays:' if 'delays' in report else 'Pairs:')
        lines += [f"  {' / '.join(pair['zones'])}: {pair['skew_ms']:.3f} ms {pair['classification']}, drift "
                  f"{pair['drift_ms']:.3f} ms" + ('' if pair['overlapping'] else ' (not overlapping, not judged)')
                  for pair in report['pairs']]
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    return '\n'.join([*lines, report['safety_note']])


def _compare_text(rows):
    def cell(value):
        return '-' if value is None else f'{value:.3f}'

    lines = [f"{'group':<38} status  aligned  latency ms    skew ms  needs ms   drift ms  class"]
    lines += [f"{row['name']:<38} {row['status']:<7} {row['aligned_status']:<7} {row['max_latency_ms']:>11.3f} "
              f"{cell(row['worst_skew_ms']):>10} {row['max_required_delay_ms']:>9.3f} {cell(row['max_drift_ms']):>10}  "
              f"{row['classification'] or '-'}" for row in rows]
    return '\n'.join(lines)


def _thresholds_text(values):
    lines = []
    for name, value in values.items():
        if isinstance(value, dict):
            lines.append(f'{name}:')
            for key, item in value.items():
                if isinstance(item, dict):
                    item = ', '.join(f"{part} {'open' if number is None else number}" for part, number in item.items())
                lines.append(f"  {key:<20} {'above' if item is None else item}")
        else:
            lines.append(f'{name}: {value}')
    return '\n'.join(lines)


def _emit(text, stream_name='stdout'):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    stream = getattr(sys, stream_name)
    if stream is None:                              # closed from the start; print would take stdout instead
        return
    try:
        try:
            print(text, file=stream, flush=True)
        except UnicodeEncodeError:                  # a name that the terminal cannot show
            print(text.encode('ascii', 'backslashreplace').decode('ascii'), file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", 'stderr')
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.multiroom_clock_sync_engine', allow_abbrev=False,
        description='Calculate latency, skew, clock drift and alignment delays of multi-room zones. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for name, text in (('analyze', 'judge groups as configured'), ('align', 'solve the delays of groups'),
                       ('compare', 'one line for each group, as configured and aligned'),
                       ('presets', 'list the presets'), ('thresholds', 'list all limits')):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        if name in ('analyze', 'align', 'compare'):
            command.add_argument('--preset', action='append', default=[], metavar='NAME',
                                 help=f"{', '.join(PRESETS)}; may be repeated")
            command.add_argument('--input', action='append', default=[], metavar='FILE',
                                 help='JSON file with one group; may be repeated')
            command.add_argument('--all', action='store_true', help='all presets')
        command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _selected(options):
    if options.all and options.preset:
        raise MultiroomSyncError('all: cannot be combined with --preset')
    groups = [preset_group(name) for name in (PRESETS if options.all else options.preset)]
    groups += [_read_group(path) for path in options.input]
    if not groups:
        raise MultiroomSyncError('group: give --preset NAME, --all or --input FILE')
    return groups


def main(argv=None):
    """Run one command and print its result. 0 is pass or warn, 1 fail, 2 invalid values.

    One group is printed as one JSON object; several, or --all, as {'status', 'ok', 'reports'}.
    """
    options = _parser().parse_args(argv)
    code = 0
    if options.command == 'presets':
        result = list_presets()
        text = '\n'.join(['Presets:', *(f"  {name:<38} {values['description']}" for name, values in result.items())])
    elif options.command == 'thresholds':
        result = thresholds()
        text = _thresholds_text(result)
    else:
        try:
            groups = _selected(options)
            if options.command == 'compare':
                found = compare_groups(groups)
            else:
                solve = align_group if options.command == 'align' else analyze_group
                found = [solve(group).to_dict() for group in groups]
        except MultiroomSyncError as error:
            if options.json:
                _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
            else:
                _emit(f'error: {error.message}', 'stderr')
            return 2
        status = _worst(item['status'] for item in found)
        code = 1 if status == 'FAIL' else 0
        if options.command == 'compare':
            result, text = {'status': status, 'ok': not code, 'groups': found}, _compare_text(found)
        else:
            result = found[0] if len(found) == 1 else {'status': status, 'ok': not code, 'reports': found}
            text = '\n\n'.join(map(_report_text, found))
    _emit(json.dumps(result, indent=2, allow_nan=False) if options.json else text)
    return code


if __name__ == '__main__':
    sys.exit(main())
