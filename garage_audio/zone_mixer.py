"""N-source by M-zone mixing matrix with priority ducking, safety checks and a CamillaDSP compiler (stdlib only).

``evaluate_routing(matrix, active_event, target_channel)`` says what every zone plays during one event and judges the
matrix. ``compile_camilladsp`` and ``compile_camilladsp_yaml`` turn the same state into a CamillaDSP configuration, and
refuse a matrix that fails. A matrix is a ``ZoneMatrix`` or the equivalent dict, see ``matrix_from_dict``. Also public:
``assert_cut_only``, ``summing_headroom_db``, ``list_presets`` and ``get_preset``.

An invalid value raises ``ZoneMixerError``, a ``ValueError`` whose message starts with the place of the value. A valid
but unsafe matrix raises nothing: its verdict is FAIL. All channels are 0-based, as in CamillaDSP.

Events, the highest priority first. Only the sources named here play, all others are silent:

1. ``direct_identify``: the first unmuted direct_identify source on one DAC channel, at most -20 dBFS. It needs no send,
   but a muted send to the zone of that channel keeps it silent.
2. ``measurement_sweep``: measurement_sweep sources through their sends, at most -12 dBFS.
3. ``intercom``, ``intercom_announce``, ``doorbell``, ``phone_call``: in zones with ``duck_subscribe``, music is lowered
   by ``duck_db`` and intercom sources play. Zones without it stay exactly as in ``normal``, so an intercom source is
   not heard there, whatever its sends say.
4. ``normal``: music, which is every kind except intercom, measurement_sweep and direct_identify.

Summing: k sources that play in one zone are each lowered by 20 log10(k) dB (``coherent``, the sum cannot exceed 0 dBFS)
or 10 log10(k) dB (``uncorrelated``, peaks can exceed it, which warns). Overrides 1 and 2 always use ``coherent``.

Channels: a mono source feeds every channel of a zone. A stereo source feeds left and right in turn; a leftover last
channel, and every channel of a subwoofer zone, gets the sum of both at -6.02 dB each.

The compiled graph is one static state per event. CamillaDSP has no ducker, so whoever switches between the states has
to apply the attack, hold and release times. The devices are Stdin and Stdout: bind them to the reviewed hardware
elsewhere. There is no low-pass here either: a subwoofer or woofer needs its own.

Read-only: nothing here plays sound, opens a device or applies a setting. The command reads the file it is given.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import re
import sys
from typing import Optional

SCHEMA_VERSION = 1

# Safety limits. tests/zone_mixer.py compares them with the modules that enforce them.
LIMITER_DBFS = (-12.0, -0.1)                # audio_device.LIMITER_DB
MAX_PLAY_MINUTES = 240                      # capability_registry.PLAY_CAP_SECONDS // 60
TWEETER_HPF_MIN_HZ = 800.0                  # audio_config.TWEETER_HIGHPASS_MIN_HZ
IDENTIFY_CEILING_DBFS = -20.0               # audio_measure.IDENTIFY_MAX_DBFS
SWEEP_CEILING_DBFS = -12.0                  # audio_measure.HARD_CAP_DBFS
MAX_CHANNELS = 32                           # audio_config.MAX_CHANNELS
SUBSONIC_RATIO = 0.75                       # of the port tuning
DUCK_DB = (-24.0, -12.0)

SOURCE_KINDS = ('spotify', 'airplay', 'phono_aux', 'intercom', 'measurement_sweep', 'direct_identify', 'custom')
SPECIAL_KINDS = ('intercom', 'measurement_sweep', 'direct_identify')    # all others are music
ZONE_ROLES = ('fullrange', 'subwoofer', 'tweeter', 'headphone')
SUMMING_MODES = ('coherent', 'uncorrelated')
DUCK_EVENTS = ('intercom', 'intercom_announce', 'doorbell', 'phone_call')
EVENTS = ('normal', *DUCK_EVENTS, 'measurement_sweep', 'direct_identify')
PRIORITY = {'direct_identify': 1, 'measurement_sweep': 2, **dict.fromkeys(DUCK_EVENTS, 3), 'normal': 4}
CEILINGS = {'direct_identify': IDENTIFY_CEILING_DBFS, 'measurement_sweep': SWEEP_CEILING_DBFS}

# Limits of what is accepted at all.
MIN_GAIN_DB, MAX_FREQ_HZ, MAX_TIME_MS = -120.0, 20000.0, 60000.0
MAX_SOURCES, MAX_ZONES, MAX_NAME, MAX_NOTES = 32, 32, 120, 1000
MAX_DEPTH, MAX_NODES, MAX_INPUT_BYTES = 16, 50_000, 1024 * 1024
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}')

SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
MIXER = 'route'                             # the name that audio_config and audio_device use
CAMILLA_MIN_GAIN_DB = -150.0                # CamillaDSP refuses a lower one
MONO_SUM_DB = -20.0 * math.log10(2)
BUTTERWORTH_Q = math.sqrt(0.5)
TOLERANCE = 1e-9

SEVERITIES = ('PASS', 'WARN', 'FAIL')
SAFETY_NOTE = 'Read-only: nothing was changed and no sound was played.'


class ZoneMixerError(ValueError):
    """A value that is not valid, or a structure that is not safe, with a stable ``code``."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """The JSON object for a refused input."""
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'error': {'code': error.code, 'message': error.message}}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    if type(value) not in (int, float):     # so a bool is no number
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _number(value, name, low=None, high=None, above=None):
    """``value`` as a float from ``low`` to ``high``, and greater than ``above``."""
    if not _is_finite(value):
        raise ZoneMixerError(f'{name}: must be a finite number')
    value = float(value) + 0.0              # no negative zero
    if low is not None and value < low:
        raise ZoneMixerError(f'{name}: must be at least {low:g}')
    if above is not None and value <= above:
        raise ZoneMixerError(f'{name}: must be greater than {above:g}')
    if high is not None and value > high:
        raise ZoneMixerError(f'{name}: must be at most {high:g}')
    return value


def _integer(value, name, low, high=None):
    if type(value) is not int:
        raise ZoneMixerError(f'{name}: must be an integer')
    if value < low or (high is not None and value > high):
        raise ZoneMixerError(f'{name}: must be ' + (f'at least {low}' if high is None else f'from {low} to {high}'))
    return value


def _flag(value, name):
    if type(value) is not bool:
        raise ZoneMixerError(f'{name}: must be true or false')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise ZoneMixerError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _identifier(value, name):
    if type(value) is not str or not _ID.fullmatch(value):
        raise ZoneMixerError(f'{name}: must be 1 to 48 letters, digits, "-" or "_", and start with a letter or digit')
    return value


def _text(value, name, limit):
    if type(value) is not str or not value.strip() or len(value) > limit or not value.isprintable():
        raise ZoneMixerError(f'{name}: must be a printable text of 1 to {limit} characters on one line')
    return value


def _channel_list(value, name):
    if type(value) not in (list, tuple) or not value:
        raise ZoneMixerError(f'{name}: must be a list with at least one channel')
    if len(value) > MAX_CHANNELS:
        raise ZoneMixerError(f'{name}: must have at most {MAX_CHANNELS} channels')
    found = tuple(_integer(item, f'{name}[{index}]', 0, MAX_CHANNELS - 1) for index, item in enumerate(value))
    if len(set(found)) != len(found):
        raise ZoneMixerError(f'{name}: has the same channel twice')
    return found


def _frequency(value, name):
    """None and 0 both stand for no filter."""
    if value is None:
        return None
    value = _number(value, name, 0.0, MAX_FREQ_HZ)
    if 0 < value < 1:
        raise ZoneMixerError(f'{name}: must be 0 for none, or at least 1')
    return value or None


def _check_shape(value, name):
    """Refuse what is nested too deeply, endless or too large. Iterative, so that no depth can exhaust the stack."""
    stack, nodes = [(value, 1)], 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if depth > MAX_DEPTH:
            raise ZoneMixerError(f'{name}: is nested too deeply, more than {MAX_DEPTH} levels', 'too_deep')
        if nodes > MAX_NODES:
            raise ZoneMixerError(f'{name}: is too large', 'too_large')
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend((child, depth + 1) for child in item)


# ---- data model ----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Source:
    """One input. ``live_mic`` is true for an intercom unless it is stated otherwise."""

    id: str
    kind: str
    capture_channels: tuple
    channels: Optional[int] = None          # the number of capture channels
    live_mic: Optional[bool] = None
    muted: bool = False
    max_play_minutes: int = MAX_PLAY_MINUTES

    def __post_init__(self):
        _identifier(self.id, 'id')
        _choice(self.kind, 'kind', SOURCE_KINDS)
        capture = _channel_list(self.capture_channels, 'capture_channels')
        count = len(capture) if self.channels is None else _integer(self.channels, 'channels', 1, 2)
        if len(capture) > 2:
            raise ZoneMixerError('capture_channels: must have 1 or 2 channels')
        if len(capture) != count:
            raise ZoneMixerError(f'capture_channels: has {len(capture)} entries, but channels is {count}')
        object.__setattr__(self, 'capture_channels', capture)
        object.__setattr__(self, 'channels', count)
        live = self.kind == 'intercom' if self.live_mic is None else _flag(self.live_mic, 'live_mic')
        object.__setattr__(self, 'live_mic', live)
        _flag(self.muted, 'muted')
        _integer(self.max_play_minutes, 'max_play_minutes', 1)      # above the cap is a FAIL, not invalid

    @property
    def is_music(self):
        return self.kind not in SPECIAL_KINDS


@dataclasses.dataclass(frozen=True)
class Zone:
    """One group of DAC channels with its protection. Unsafe values are kept here and judged later."""

    id: str
    name: str
    role: str
    dac_channels: tuple
    trim_db: float = 0.0
    limiter_dbfs: float = -1.0
    co_located_mic: bool = False
    hpf_hz: Optional[float] = None
    ported: bool = False
    port_tune_hz: Optional[float] = None
    subsonic_hpf_hz: Optional[float] = None
    duck_subscribe: bool = True
    duck_db: float = -18.0
    duck_attack_ms: float = 50.0
    duck_hold_ms: float = 500.0
    duck_release_ms: float = 800.0

    def __post_init__(self):
        def put(name, value):
            object.__setattr__(self, name, value)

        _identifier(self.id, 'id')
        _text(self.name, 'name', MAX_NAME)
        _choice(self.role, 'role', ZONE_ROLES)
        put('dac_channels', _channel_list(self.dac_channels, 'dac_channels'))
        put('trim_db', _number(self.trim_db, 'trim_db', MIN_GAIN_DB))
        put('limiter_dbfs', _number(self.limiter_dbfs, 'limiter_dbfs'))
        for name in ('co_located_mic', 'ported', 'duck_subscribe'):
            _flag(getattr(self, name), name)
        for name in ('hpf_hz', 'port_tune_hz', 'subsonic_hpf_hz'):
            put(name, _frequency(getattr(self, name), name))
        put('duck_db', _number(self.duck_db, 'duck_db'))
        # A positive one is valid input and a hard FAIL, like every other boost.
        if self.duck_db <= 0 and not DUCK_DB[0] <= self.duck_db <= DUCK_DB[1]:
            raise ZoneMixerError(f'duck_db: must be from {DUCK_DB[0]:g} to {DUCK_DB[1]:g}')
        put('duck_attack_ms', _number(self.duck_attack_ms, 'duck_attack_ms', above=0.0, high=MAX_TIME_MS))
        put('duck_hold_ms', _number(self.duck_hold_ms, 'duck_hold_ms', low=0.0, high=MAX_TIME_MS))
        put('duck_release_ms', _number(self.duck_release_ms, 'duck_release_ms', above=0.0, high=MAX_TIME_MS))


@dataclasses.dataclass(frozen=True)
class Send:
    """One source into one zone."""

    source_id: str
    zone_id: str
    gain_db: float = 0.0
    muted: bool = False

    def __post_init__(self):
        _identifier(self.source_id, 'source_id')
        _identifier(self.zone_id, 'zone_id')
        object.__setattr__(self, 'gain_db', _number(self.gain_db, 'gain_db', MIN_GAIN_DB))
        _flag(self.muted, 'muted')


@dataclasses.dataclass(frozen=True)
class ZoneMatrix:
    """Sources, zones and the sends between them. The lists may hold objects or the equivalent dicts."""

    name: str
    sources: tuple
    zones: tuple
    sends: tuple = ()
    summing_mode: str = 'coherent'
    dac_total_channels: Optional[int] = None
    notes: Optional[str] = None

    def __post_init__(self):
        _text(self.name, 'name', MAX_NAME)
        for field, kind, low, high in (('sources', Source, 1, MAX_SOURCES), ('zones', Zone, 1, MAX_ZONES),
                                       ('sends', Send, 0, MAX_SOURCES * MAX_ZONES)):
            object.__setattr__(self, field, _items(getattr(self, field), field, kind, low, high))
        for field in ('sources', 'zones'):
            ids = [item.id for item in getattr(self, field)]
            for index, name in enumerate(ids):
                if name in ids[:index]:
                    raise ZoneMixerError(f'{field}[{index}].id: "{name}" is used twice')
        sources, zones, pairs = {item.id for item in self.sources}, {item.id for item in self.zones}, set()
        for index, send in enumerate(self.sends):
            if send.source_id not in sources:
                raise ZoneMixerError(f'sends[{index}].source_id: there is no source "{send.source_id}"')
            if send.zone_id not in zones:
                raise ZoneMixerError(f'sends[{index}].zone_id: there is no zone "{send.zone_id}"')
            if (send.source_id, send.zone_id) in pairs:
                raise ZoneMixerError(f'sends[{index}]: "{send.source_id}" already has a send to "{send.zone_id}"')
            pairs.add((send.source_id, send.zone_id))
        _choice(self.summing_mode, 'summing_mode', SUMMING_MODES)
        needed = max(channel for zone in self.zones for channel in zone.dac_channels) + 1
        total = needed if self.dac_total_channels is None else self.dac_total_channels
        object.__setattr__(self, 'dac_total_channels', _integer(total, 'dac_total_channels', needed, MAX_CHANNELS))
        if self.notes is not None:
            _text(self.notes, 'notes', MAX_NOTES)

    def to_dict(self):
        """Plain JSON that ``matrix_from_dict`` takes again."""
        return _plain(self)


def _plain(value):
    if dataclasses.is_dataclass(value):
        return {field.name: _plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _build(kind, value, place):
    """A dataclass from a dict. ``place`` is put in front of the name of the field in an error."""
    if type(value) is not dict:
        raise ZoneMixerError(f"{place or 'matrix'}: must be an object")
    prefix = place + '.' if place else ''
    fields = {field.name: field for field in dataclasses.fields(kind)}
    for key in value:
        if key not in fields:
            shown = repr(key) if len(repr(key)) <= 60 else repr(key)[:57] + '...'
            raise ZoneMixerError(f'{prefix or "matrix: "}{shown} is not a known field', 'unknown_field')
    for name, field in fields.items():
        if name not in value and field.default is dataclasses.MISSING:
            raise ZoneMixerError(f'{prefix}{name}: is required', 'missing_field')
    try:
        return kind(**value)
    except ZoneMixerError as error:
        raise ZoneMixerError(prefix + error.message, error.code) from None


def _items(value, name, kind, low, high):
    if type(value) not in (list, tuple):
        raise ZoneMixerError(f'{name}: must be a list')
    if not low <= len(value) <= high:
        raise ZoneMixerError(f'{name}: must have from {low} to {high} entries')
    return tuple(item if type(item) is kind else _build(kind, item, f'{name}[{index}]')
                 for index, item in enumerate(value))


def matrix_from_dict(value):
    """A validated ZoneMatrix from plain data, such as parsed JSON."""
    _check_shape(value, 'matrix')
    return _build(ZoneMatrix, value, '')


def _matrix(value):
    return value if isinstance(value, ZoneMatrix) else matrix_from_dict(value)


def _unique_keys(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ZoneMixerError('input: an object has the same key twice', 'invalid_json')
    return found


def _no_constant(name):
    raise ZoneMixerError(f'input: {name} is not a finite number', 'invalid_json')


def parse_matrix_json(text):
    """A validated ZoneMatrix from JSON text. Every fault, also an extreme depth, raises ZoneMixerError."""
    try:
        value = json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except ZoneMixerError:
        raise
    except RecursionError:
        raise ZoneMixerError('input: is nested too deeply', 'too_deep') from None
    except ValueError as error:
        raise ZoneMixerError(f'input: is not valid JSON ({error})', 'invalid_json') from None
    return matrix_from_dict(value)


# ---- cut-only ------------------------------------------------------------------------------------
GAIN_KEYS = frozenset({'gain', 'gain_db', 'trim_db', 'duck_db', 'send_gain_db', 'summing_db', 'override_db',
                       'output_gain_db', 'limiter_dbfs', 'ceiling_dbfs', 'clip_limit', 'volume_limit', 'makeup_gain'})
_GAIN_LINE = re.compile(r'(?<![\w.-])["\']?(' + '|'.join(sorted(GAIN_KEYS)) + r')["\']?\s*:\s*([^\s,}\]#]*)')
_QUOTED = re.compile(r'("(?:[^"\\]|\\.)*"|(?<![^\s\[{,:])\'(?:[^\']|\'\')*\')(\s*:)?')
_LINEAR = re.compile(r'(?<![\w.-])["\']?scale["\']?\s*:\s*(?!["\']?dB\b|null\b|~)\S')


def _unquoted(match):
    """Keep a quoted key, and hide a quoted value: a gain in quotes is a text, and a text may say anything."""
    return match[0] if match[2] or match[1][1:-1] == 'dB' else '""'


def _check_gain(value, place):
    if not _is_finite(value):
        raise ZoneMixerError(f'{place}: must be a finite number', 'unsafe_gain')
    if value > 0:
        raise ZoneMixerError(f'{place}: {value:g} dB is a boost, only cuts are allowed', 'unsafe_gain')


def assert_cut_only(value):
    """Return ``value`` unchanged, or raise ZoneMixerError if any gain or ceiling in it is above 0 dB.

    ``value`` is a ZoneMatrix, a RoutingReport, plain data such as a CamillaDSP configuration, or CamillaDSP YAML text.
    A gain that is not a finite number is refused too, and so is a linear scale. In YAML text, a gain has to stand on
    the same line as its key. This looks at stated gains only: it does not calculate what filters or sums do.
    """
    if isinstance(value, str):
        for number, line in enumerate(value.splitlines(), 1):
            line = re.sub(r'(^|\s)#.*', '', _QUOTED.sub(_unquoted, line))
            if _LINEAR.search(line):
                raise ZoneMixerError(f'line {number}: scale must be dB', 'unsafe_gain')
            for key, text in _GAIN_LINE.findall(line):
                if text in ('null', '~'):   # CamillaDSP takes it as 0 dB
                    continue
                try:
                    gain = float(text)
                except ValueError:
                    gain = None
                _check_gain(gain, f'line {number}: {key}')
        return value
    if not isinstance(value, (dict, list, tuple)) and not dataclasses.is_dataclass(value):
        raise ZoneMixerError('assert_cut_only: needs a matrix, a configuration or YAML text')
    plain = value if isinstance(value, (dict, list, tuple)) else _plain(value)
    _check_shape(plain, 'configuration')
    stack = [(plain, '')]
    while stack:
        item, place = stack.pop()
        if isinstance(item, dict):
            if item.get('scale') not in (None, 'dB'):
                raise ZoneMixerError(f'{place}.scale: must be dB'.lstrip('.'), 'unsafe_gain')
            for key, child in item.items():
                where = f'{place}.{key}'.lstrip('.')
                # An object named like a gain, such as a filter called "gain", is looked into instead.
                if key in GAIN_KEYS and child is not None and not isinstance(child, (dict, list, tuple)):
                    _check_gain(child, where)
                stack.append((child, where))
        elif isinstance(item, (list, tuple)):
            stack.extend((child, f'{place}[{index}]') for index, child in enumerate(item))
    return value


# ---- routing -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Route:
    """One source that plays in one zone. ``gain_db`` is the sum of send, summing, duck and override gain."""

    source_id: str
    kind: str
    purpose: str                            # music, announcement, sweep or identify
    send_gain_db: float
    summing_db: float
    duck_db: float
    override_db: float
    gain_db: float
    output_gain_db: float                   # with the zone trim
    channel_map: tuple                      # {'dac_channel', 'capture_channel', 'gain_db'}, with gain_db for that way


@dataclasses.dataclass(frozen=True)
class ZoneState:
    """What one zone plays. The peaks are for full-scale signals that all add up; None if the zone is silent."""

    id: str
    name: str
    role: str
    dac_channels: tuple
    active_channels: tuple
    active_source_count: int
    summing_mode: str
    summing_db: float
    ducked: bool
    duck: Optional[dict]
    trim_db: float
    limiter_dbfs: float
    ceiling_dbfs: float                     # the lower one of limiter and override ceiling
    bus_peak_dbfs: Optional[float]
    output_peak_dbfs: Optional[float]
    routes: tuple


@dataclasses.dataclass(frozen=True)
class Finding:
    code: str
    category: str
    severity: str
    message: str
    zones: tuple = ()
    sources: tuple = ()


@dataclasses.dataclass(frozen=True)
class RoutingReport:
    """The routing during one event, and the verdict on the matrix."""

    matrix: ZoneMatrix
    event: str
    target_channel: Optional[int]
    zones: tuple
    silent_sources: tuple                   # {'source_id', 'reason'}
    findings: tuple
    notes: tuple

    @property
    def verdict(self):
        return max((item.severity for item in self.findings), key=SEVERITIES.index, default='PASS')

    @property
    def ok(self):
        return self.verdict != 'FAIL'

    @property
    def active_channels(self):
        return tuple(sorted({channel for zone in self.zones for channel in zone.active_channels}))

    def zone(self, zone_id):
        """The state of one zone."""
        for item in self.zones:
            if item.id == zone_id:
                return item
        raise ZoneMixerError('zone_id: there is no such zone')

    def to_dict(self):
        return {'schema_version': SCHEMA_VERSION, 'kind': 'zone_mixer_report', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'verdict': self.verdict, 'name': self.matrix.name,
                'event': self.event, 'priority': PRIORITY[self.event],
                'override_ceiling_dbfs': CEILINGS.get(self.event), 'target_channel': self.target_channel,
                'active_channels': list(self.active_channels), 'zones': _plain(self.zones),
                'silent_sources': _plain(self.silent_sources), 'findings': _plain(self.findings),
                'notes': list(self.notes), 'matrix': self.matrix.to_dict(), 'safety_note': SAFETY_NOTE}


def summing_headroom_db(count, mode='coherent'):
    """The gain, 0 dB or less, for each of ``count`` sources that play in one zone."""
    _integer(count, 'count', 0)
    _choice(mode, 'mode', SUMMING_MODES)
    return 0.0 if count <= 1 else (-20.0 if mode == 'coherent' else -10.0) * math.log10(count)


def _tidy(value):
    return round(value, 6) + 0.0


def _ways(source, zone, only=None):
    """[(DAC channel, capture channel, gain)] of a source in a zone, or on one DAC channel ``only``."""
    def summed(channel):
        return [(channel, capture, MONO_SUM_DB) for capture in source.capture_channels]

    outputs = zone.dac_channels if only is None else (only,)
    if source.channels == 1:
        return [(channel, source.capture_channels[0], 0.0) for channel in outputs]
    found, paired = [], len(outputs) - len(outputs) % 2
    for index, channel in enumerate(outputs):
        if zone.role == 'subwoofer' or index >= paired:
            found += summed(channel)
        else:
            found.append((channel, source.capture_channels[index % 2], 0.0))
    return found


def _target(matrix, event, target_channel):
    """(zone, channel) for direct_identify, else (None, None)."""
    if event != 'direct_identify':
        if target_channel is not None:
            raise ZoneMixerError('target_channel: is only for direct_identify')
        return None, None
    if target_channel is not None:
        _integer(target_channel, 'target_channel', 0)
        for zone in matrix.zones:
            if target_channel in zone.dac_channels:
                return zone, target_channel
        raise ZoneMixerError('target_channel: belongs to no zone, so nothing would protect it')
    source = _identify_source(matrix)
    wanted = {send.zone_id for send in matrix.sends if source and send.source_id == source.id and not send.muted}
    zone = next((zone for zone in matrix.zones if zone.id in wanted), matrix.zones[0])
    return zone, zone.dac_channels[0]


def _identify_source(matrix):
    return next((item for item in matrix.sources if item.kind == 'direct_identify' and not item.muted), None)


def _playing(matrix, zone, event, target_zone, sends):
    """[(source, send gain, purpose)] of a zone during an event."""
    if event == 'direct_identify':
        source = _identify_source(matrix)
        if source is None or zone is not target_zone:
            return []
        send = sends.get((source.id, zone.id))
        if send is not None and send.muted:
            return []
        return [(source, 0.0 if send is None else send.gain_db, 'identify')]
    found = []
    for source in matrix.sources:
        send = sends.get((source.id, zone.id))
        if source.muted or send is None or send.muted:
            continue
        if event == 'measurement_sweep':
            purpose = 'sweep' if source.kind == 'measurement_sweep' else None
        elif source.is_music:
            purpose = 'music'
        else:
            announced = source.kind == 'intercom' and event in DUCK_EVENTS and zone.duck_subscribe
            purpose = 'announcement' if announced else None
        if purpose:
            found.append((source, send.gain_db, purpose))
    return found


def _zone_state(matrix, zone, event, target_zone, target_channel, sends):
    playing = _playing(matrix, zone, event, target_zone, sends)
    override = CEILINGS.get(event)
    mode = matrix.summing_mode if override is None else 'coherent'
    summing = summing_headroom_db(len(playing), mode)
    ducked = event in DUCK_EVENTS and zone.duck_subscribe
    routes, levels = [], {}
    for source, send_gain, purpose in playing:
        duck = zone.duck_db if ducked and purpose == 'music' else 0.0
        lowered = 0.0 if override is None else min(0.0, override - send_gain)
        gain = send_gain + summing + duck + lowered
        ways = _ways(source, zone, target_channel)
        for channel, _, extra in ways:
            levels[channel] = levels.get(channel, 0.0) + 10 ** ((gain + extra) / 20)
        routes.append(Route(source.id, source.kind, purpose, send_gain, summing, duck, lowered, gain,
                            gain + zone.trim_db, tuple({'dac_channel': channel, 'capture_channel': capture,
                                                        'gain_db': gain + extra} for channel, capture, extra in ways)))
    ceiling = zone.limiter_dbfs if override is None else min(zone.limiter_dbfs, override)
    bus = _tidy(20 * math.log10(max(levels.values()))) if levels else None
    return ZoneState(
        zone.id, zone.name, zone.role, zone.dac_channels, tuple(sorted(levels)), len(playing), mode, summing, ducked,
        {'duck_db': zone.duck_db, 'attack_ms': zone.duck_attack_ms, 'hold_ms': zone.duck_hold_ms,
         'release_ms': zone.duck_release_ms} if ducked else None,
        zone.trim_db, zone.limiter_dbfs, ceiling, bus, None if bus is None else _tidy(min(bus + zone.trim_db, ceiling)),
        tuple(routes))


# ---- judgement -----------------------------------------------------------------------------------
def _shared(items, channels):
    """{channel: ids} of the channels that more than one item uses."""
    users = {}
    for item in items:
        for channel in channels(item):
            users.setdefault(channel, []).append(item.id)
    return {channel: tuple(ids) for channel, ids in sorted(users.items()) if len(ids) > 1}


def _judge_channels(matrix):
    for channel, ids in _shared(matrix.zones, lambda zone: zone.dac_channels).items():
        yield Finding('DAC_CHANNEL_COLLISION', 'dac_channels', 'FAIL',
                      f"DAC channel {channel} is claimed by {len(ids)} zones: {', '.join(ids)}.", zones=ids)
    # Neither muting nor ducking could tell such sources apart.
    for channel, ids in _shared(matrix.sources, lambda source: source.capture_channels).items():
        yield Finding('CAPTURE_CHANNEL_COLLISION', 'capture_channels', 'FAIL',
                      f"Capture channel {channel} is shared by {len(ids)} sources: {', '.join(ids)}. One cannot be "
                      'muted or ducked without the other.', sources=ids)


def _judge_feedback(matrix, sends, states):
    routed = {pair for pair, send in sends.items() if not send.muted}
    routed |= {(route.source_id, state.id) for state in states for route in state.routes}
    for source in matrix.sources:
        for zone in matrix.zones:
            if source.live_mic and not source.muted and zone.co_located_mic and (source.id, zone.id) in routed:
                yield Finding('MIC_FEEDBACK_LOOP', 'feedback', 'FAIL',
                              f'The live microphone "{source.id}" feeds zone "{zone.id}", which has a microphone in '
                              'the same room. It can howl: mute this send.', (zone.id,), (source.id,))


def _judge_filters(matrix):
    for zone in matrix.zones:
        if zone.role == 'tweeter' and (zone.hpf_hz is None or zone.hpf_hz < TWEETER_HPF_MIN_HZ):
            stated = 'no high-pass' if zone.hpf_hz is None else f'a high-pass at only {zone.hpf_hz:g} Hz'
            yield Finding('TWEETER_UNPROTECTED', 'tweeter_highpass', 'FAIL',
                          f'Tweeter zone "{zone.id}" has {stated}. It needs hpf_hz of {TWEETER_HPF_MIN_HZ:g} or more.',
                          (zone.id,))
        # A stated tuning means a port, also where "ported" was forgotten.
        if zone.role != 'subwoofer' or not (zone.ported or zone.port_tune_hz is not None):
            continue
        if zone.port_tune_hz is None:
            yield Finding('PORT_TUNING_MISSING', 'subsonic_highpass', 'FAIL',
                          f'Ported subwoofer zone "{zone.id}" has no port_tune_hz, so its subsonic high-pass cannot be '
                          'checked.', (zone.id,))
            continue
        floor = SUBSONIC_RATIO * zone.port_tune_hz
        if zone.subsonic_hpf_hz is None or zone.subsonic_hpf_hz < floor - TOLERANCE:
            stated = 'no subsonic high-pass' if zone.subsonic_hpf_hz is None else \
                f'a subsonic high-pass at only {zone.subsonic_hpf_hz:g} Hz'
            yield Finding('SUBSONIC_UNPROTECTED', 'subsonic_highpass', 'FAIL',
                          f'Ported subwoofer zone "{zone.id}" has {stated}. Tuned to {zone.port_tune_hz:g} Hz, it needs '
                          f'subsonic_hpf_hz of {floor:g} or more.', (zone.id,))


def _judge_gains(matrix):
    for send in matrix.sends:
        if send.gain_db > 0:
            yield Finding('POSITIVE_SEND_GAIN', 'cut_only', 'FAIL',
                          f'The send from "{send.source_id}" to "{send.zone_id}" boosts by {send.gain_db:g} dB. Only '
                          'cuts are allowed.', (send.zone_id,), (send.source_id,))
    for zone in matrix.zones:
        for name, code in (('trim_db', 'POSITIVE_TRIM'), ('duck_db', 'POSITIVE_DUCK')):
            if getattr(zone, name) > 0:
                yield Finding(code, 'cut_only', 'FAIL', f'{name} of zone "{zone.id}" is a boost of '
                              f'{getattr(zone, name):g} dB. Only cuts are allowed.', (zone.id,))


def _judge_limits(matrix):
    low, high = LIMITER_DBFS
    for zone in matrix.zones:
        if not low <= zone.limiter_dbfs <= high:
            yield Finding('LIMITER_OUT_OF_RANGE', 'limiter', 'FAIL',
                          f'The limiter of zone "{zone.id}" is at {zone.limiter_dbfs:g} dBFS. It must be from {low:g} '
                          f'to {high:g} dBFS.', (zone.id,))
    for source in matrix.sources:
        if source.max_play_minutes > MAX_PLAY_MINUTES:
            yield Finding('PLAY_CAP_EXCEEDED', 'play_cap', 'FAIL',
                          f'Source "{source.id}" may play longer than the 4-hour cap of {MAX_PLAY_MINUTES} minutes.',
                          sources=(source.id,))


def _judge_headroom(matrix, states):
    for state in states:
        if state.summing_mode != 'uncorrelated' or state.active_source_count < 2:
            continue
        text = (f'{state.active_source_count} sources in zone "{state.id}" are lowered by {-state.summing_db:.2f} dB '
                f'each, for signals that do not add up. The worst-case peak is {state.bus_peak_dbfs:+.2f} dBFS')
        if state.bus_peak_dbfs > 0:
            yield Finding('UNCORRELATED_OVERS', 'headroom', 'WARN', f'{text}, so the limiter can clip. Use coherent, '
                          'or lower the sends.', (state.id,))
        else:
            yield Finding('UNCORRELATED_HEADROOM_OK', 'headroom', 'PASS', f'{text}, which fits.', (state.id,))


def _judge_event(matrix, event, target_channel, sends, states):
    routes = [route for state in states for route in state.routes]
    if event in CEILINGS and not routes:
        where = '' if target_channel is None else f' on DAC channel {target_channel}'
        yield Finding('EVENT_SOURCE_MISSING', 'event', 'WARN',
                      f'No unmuted {event} source is routed{where}, so everything is silent.')
    if event in ('intercom', 'intercom_announce') and not any(item.purpose == 'announcement' for item in routes):
        yield Finding('EVENT_SOURCE_MISSING', 'event', 'WARN',
                      'No unmuted intercom source reaches a zone with duck_subscribe, so music is lowered for nothing.')
    if event not in DUCK_EVENTS:
        return
    for source in matrix.sources:
        lost = tuple(zone.id for zone in matrix.zones if source.kind == 'intercom' and not source.muted
                     and not zone.duck_subscribe and (source.id, zone.id) in sends
                     and not sends[source.id, zone.id].muted)
        if lost:
            yield Finding('ANNOUNCEMENT_NOT_HEARD', 'event', 'WARN',
                          f"\"{source.id}\" is not heard in {', '.join(lost)}, which must stay unchanged without "
                          'duck_subscribe.', lost, (source.id,))


_CHECKS = {
    'dac_channels': 'Every DAC channel belongs to one zone at most.',
    'capture_channels': 'Every capture channel belongs to one source at most.',
    'feedback': 'No live microphone feeds a zone with a microphone in the same room.',
    'tweeter_highpass': f'Every tweeter zone has a high-pass of {TWEETER_HPF_MIN_HZ:g} Hz or more.',
    'subsonic_highpass': 'Every ported subwoofer zone has a subsonic high-pass that fits its tuning.',
    'cut_only': 'No send, trim or duck gain is above 0 dB.',
    'limiter': f'Every limiter is from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.',
    'play_cap': f'No source may play longer than {MAX_PLAY_MINUTES} minutes.'}


def _silent(matrix, event, states, sends):
    """Why each source that plays nowhere is silent."""
    heard = {route.source_id for state in states for route in state.routes}
    for source in matrix.sources:
        if source.id in heard:
            continue
        connected = any(send.source_id == source.id and not send.muted for send in matrix.sends)
        if source.muted:
            reason = 'muted'
        elif event in CEILINGS and source.kind != event:
            reason = f'muted_by_{event}'
        elif not connected:
            reason = 'no_unmuted_send'
        else:
            reason = 'not_part_of_event'
        yield {'source_id': source.id, 'reason': reason}


def _notes(matrix, event, target_channel):
    if matrix.notes is not None:
        yield matrix.notes
    if event in CEILINGS:
        yield (f'{event} overrides everything else: music is muted, and a ceiling of {CEILINGS[event]:g} dBFS applies.')
    if target_channel is not None:
        yield f'Only DAC channel {target_channel} may play.'
    if event in DUCK_EVENTS:
        yield 'Whoever switches the routing has to apply the attack, hold and release times: the graph is static.'
    if any(zone.role == 'subwoofer' for zone in matrix.zones):
        yield 'No low-pass is part of this matrix: the subwoofer needs its own.'


def evaluate_routing(matrix, active_event='normal', target_channel=None):
    """The RoutingReport of a matrix during one event.

    ``target_channel`` is the DAC channel for direct_identify. Without it, that is the first channel of the first zone
    with a send from the direct_identify source, or else of the first zone.
    """
    matrix = _matrix(matrix)
    _choice(active_event, 'active_event', EVENTS)
    target_zone, target_channel = _target(matrix, active_event, target_channel)
    sends = {(send.source_id, send.zone_id): send for send in matrix.sends}
    states = tuple(_zone_state(matrix, zone, active_event, target_zone, target_channel, sends)
                   for zone in matrix.zones)
    findings = [*_judge_channels(matrix), *_judge_feedback(matrix, sends, states), *_judge_filters(matrix),
                *_judge_gains(matrix), *_judge_limits(matrix), *_judge_headroom(matrix, states),
                *_judge_event(matrix, active_event, target_channel, sends, states)]
    failed = {item.category for item in findings}
    findings += [Finding(f'{name.upper()}_OK', name, 'PASS', text) for name, text in _CHECKS.items()
                 if name not in failed]
    findings.sort(key=lambda item: -SEVERITIES.index(item.severity))
    return RoutingReport(matrix, active_event, target_channel, states,
                         tuple(_silent(matrix, active_event, states, sends)), tuple(findings),
                         tuple(_notes(matrix, active_event, target_channel)))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _cut(value):
    """A gain with at most 6 decimals, rounded down so that a sum of sources stays below 0 dBFS."""
    rounded = round(value, 6)
    if rounded > value + 1e-12:
        rounded = round(rounded - 1e-6, 6)
    return max(CAMILLA_MIN_GAIN_DB, rounded) + 0.0


def _zone_filters(zone, override):
    """({name: filter}, [names of each pipeline step]). The first step is the high-pass, the last the limiter."""
    filters, steps = {}, []

    def add(suffix, kind, parameters):
        # No suffix has an underscore, so two zones can never get the same name.
        filters[f'{zone.id}_{suffix}'] = {'type': kind, 'parameters': parameters}
        return f'{zone.id}_{suffix}'

    highpass = []
    if zone.hpf_hz is not None:             # twice is Linkwitz-Riley with 24 dB/octave, as in audio_config
        highpass += [add('hpf', 'Biquad', {'type': 'Highpass', 'freq': zone.hpf_hz, 'q': BUTTERWORTH_Q})] * 2
    if zone.subsonic_hpf_hz is not None:
        highpass.append(add('subsonic', 'BiquadCombo', {'type': 'ButterworthHighpass', 'freq': zone.subsonic_hpf_hz,
                                                        'order': 4}))
    if highpass:
        steps.append(highpass)
    steps.append([add('trim', 'Gain', {'gain': _cut(zone.trim_db), 'inverted': False, 'scale': 'dB'})])
    if override is not None:
        steps[-1].append(add('ceiling', 'Limiter', {'clip_limit': override, 'soft_clip': False}))
    steps.append([add('limiter', 'Limiter', {'clip_limit': zone.limiter_dbfs, 'soft_clip': False})])
    return filters, steps


def _graph(report):
    if not report.ok:
        codes = ', '.join(dict.fromkeys(item.code for item in report.findings if item.severity == 'FAIL'))
        raise ZoneMixerError(f'matrix: is not safe and was not compiled ({codes})', 'unsafe_matrix')
    matrix = assert_cut_only(report.matrix)
    inputs = max(channel for source in matrix.sources for channel in source.capture_channels) + 1
    outputs = matrix.dac_total_channels
    mapping, filters, pipeline = {}, {}, [{'type': 'Mixer', 'name': MIXER}]
    for state in report.zones:
        for route in state.routes:
            for way in route.channel_map:
                mapping.setdefault(way['dac_channel'], []).append(
                    {'channel': way['capture_channel'], 'gain': _cut(way['gain_db']), 'inverted': False,
                     'scale': 'dB'})
    for zone in matrix.zones:
        found, steps = _zone_filters(zone, CEILINGS.get(report.event))
        filters.update(found)
        pipeline += [{'type': 'Filter', 'channels': list(zone.dac_channels), 'names': names} for names in steps]
    return assert_cut_only({
        'title': matrix.name, 'description': f'garage_audio.zone_mixer, event {report.event}',
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': inputs, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': outputs, 'format': 'F32_LE'}},
        'mixers': {MIXER: {'channels': {'in': inputs, 'out': outputs},
                           'mapping': [{'dest': dest, 'sources': mapping[dest]} for dest in sorted(mapping)]}},
        'filters': filters, 'pipeline': pipeline})


def compile_camilladsp(matrix, active_event='normal', target_channel=None):
    """The CamillaDSP configuration of a matrix during one event, as a dict. Raises for a matrix that fails.

    A DAC channel without a playing source is left out of the mixer, which makes it silent.
    """
    return _graph(evaluate_routing(matrix, active_event, target_channel))


_PLAIN = re.compile(r'[A-Za-z][A-Za-z0-9_]*|[A-Za-z0-9][A-Za-z0-9_-]*_(?:hpf|subsonic|trim|ceiling|limiter)')
_RESERVED = frozenset({'null', 'true', 'false', 'yes', 'no', 'on', 'off', 'y', 'n'})


def _scalar(value):
    if value is None:
        return 'null'
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is int:
        return str(value)
    if type(value) is float and math.isfinite(value):
        text = f'{value + 0.0:.10f}'.rstrip('0')        # no exponent, which some parsers read as a text
        return text + '0' if text.endswith('.') else text
    if type(value) is str:
        if _PLAIN.fullmatch(value) and value.lower() not in _RESERVED:
            return value
        return json.dumps(value, ensure_ascii=False)    # a JSON string is a YAML string
    raise ZoneMixerError('yaml: a value of this type cannot be written')


def to_yaml(value, indent=0):
    """Dicts, lists and scalars as block-style YAML."""
    pad, lines = ' ' * indent, []
    entries = [(f'{_scalar(key)}:', item) for key, item in value.items()] if isinstance(value, dict) else \
        [('-', item) for item in value]
    for head, item in entries:
        if not isinstance(item, (dict, list, tuple)):
            lines.append(f'{pad}{head} {_scalar(item)}\n')
        elif not item:
            lines.append(f"{pad}{head} {'{}' if isinstance(item, dict) else '[]'}\n")
        elif head == '-':
            lines.append(f'{pad}- {to_yaml(item, indent + 2).lstrip(" ")}')
        else:
            lines.append(f'{pad}{head}\n{to_yaml(item, indent + 2)}')
    return ''.join(lines)


def _yaml(report):
    lines = [f'# Generated by garage_audio.zone_mixer for the event {report.event}. Cut-only.',
             '# Stdin and Stdout are placeholders for the reviewed capture and playback devices.']
    lines += [f'# {state.id}: music ducked by {-state.duck["duck_db"]:g} dB, attack {state.duck["attack_ms"]:g} ms, '
              f'hold {state.duck["hold_ms"]:g} ms, release {state.duck["release_ms"]:g} ms, applied by the switcher.'
              for state in report.zones if state.duck]
    return assert_cut_only('\n'.join(lines) + '\n' + to_yaml(_graph(report)))


def compile_camilladsp_yaml(matrix, active_event='normal', target_channel=None):
    """``compile_camilladsp`` as YAML text."""
    return _yaml(evaluate_routing(matrix, active_event, target_channel))


# ---- presets -------------------------------------------------------------------------------------
def _send(source, zone, gain=0.0, **more):
    return {'source_id': source, 'zone_id': zone, 'gain_db': gain, **more}


_SPOTIFY = {'id': 'spotify', 'kind': 'spotify', 'channels': 2, 'capture_channels': [0, 1]}
_AIRPLAY = {'id': 'airplay', 'kind': 'airplay', 'channels': 2, 'capture_channels': [2, 3]}
_PHONO = {'id': 'phono', 'kind': 'phono_aux', 'channels': 2, 'capture_channels': [4, 5]}
_MAIN = {'id': 'main_shop', 'name': 'Main Shop', 'role': 'fullrange', 'dac_channels': [0, 1], 'trim_db': -3.0,
         'limiter_dbfs': -1.0}
_BENCH = {'id': 'workbench', 'name': 'Workbench Nearfield', 'role': 'fullrange', 'dac_channels': [2, 3],
          'trim_db': -6.0, 'limiter_dbfs': -3.0}

_PRESETS = {
    'workshop-3zone': ('PASS', 'three music sources in three zones, with summing headroom', {
        'name': 'Workshop with three zones',
        'sources': [_SPOTIFY, _AIRPLAY, _PHONO],
        'zones': [{**_MAIN, 'name': 'Main Shop 2.1', 'dac_channels': [0, 1, 2]},
                  {**_BENCH, 'dac_channels': [3, 4]},
                  {'id': 'driveway', 'name': 'Outdoor Driveway', 'role': 'fullrange', 'dac_channels': [5, 6],
                   'trim_db': -9.0, 'limiter_dbfs': -6.0, 'hpf_hz': 80.0}],
        'sends': [_send('spotify', 'main_shop'), _send('airplay', 'main_shop', -3.0), _send('phono', 'main_shop'),
                  _send('spotify', 'workbench', -3.0), _send('phono', 'workbench', -3.0),
                  _send('airplay', 'driveway', -6.0)],
        'dac_total_channels': 8,
        'notes': 'The third channel of the main shop feeds a powered subwoofer, which has its own low-pass.'}),
    'intercom-ducking-rig': ('PASS', 'intercom and doorbell over music; try --simulate-event intercom', {
        'name': 'Shop with intercom and doorbell',
        'sources': [_SPOTIFY, _AIRPLAY,
                    {'id': 'shop_intercom', 'kind': 'intercom', 'channels': 1, 'capture_channels': [4]},
                    {'id': 'doorbell', 'kind': 'intercom', 'channels': 1, 'capture_channels': [5], 'live_mic': False}],
        'zones': [{**_MAIN, 'duck_db': -18.0, 'duck_attack_ms': 40.0, 'duck_hold_ms': 800.0,
                   'duck_release_ms': 1200.0},
                  {**_BENCH, 'duck_db': -14.0, 'duck_attack_ms': 60.0, 'duck_hold_ms': 600.0,
                   'duck_release_ms': 900.0},
                  {'id': 'driveway', 'name': 'Outdoor Driveway', 'role': 'fullrange', 'dac_channels': [4, 5],
                   'trim_db': -9.0, 'limiter_dbfs': -6.0, 'duck_subscribe': False},
                  {'id': 'headphones', 'name': 'Headphones', 'role': 'headphone', 'dac_channels': [6, 7],
                   'trim_db': -12.0, 'limiter_dbfs': -9.0, 'duck_subscribe': False}],
        'sends': [_send('spotify', 'main_shop'), _send('spotify', 'workbench', -3.0), _send('airplay', 'driveway'),
                  _send('spotify', 'headphones', -6.0), _send('airplay', 'headphones', -6.0),
                  _send('shop_intercom', 'main_shop', -3.0), _send('shop_intercom', 'workbench', -3.0),
                  _send('doorbell', 'main_shop', -6.0), _send('doorbell', 'workbench', -6.0)],
        'dac_total_channels': 8,
        'notes': 'The intercom microphone is in the house, not in one of these zones.'}),
    'biamp-shop-sub-headphones': ('PASS', 'bi-amp mains, a ported subwoofer and a headphone monitor', {
        'name': 'Bi-amp shop with subwoofer and headphones',
        'sources': [_SPOTIFY, _PHONO | {'capture_channels': [2, 3]}],
        'zones': [{**_MAIN, 'id': 'woofers', 'name': 'Main Shop Woofers', 'hpf_hz': 40.0},
                  {'id': 'tweeters', 'name': 'Main Shop Tweeters', 'role': 'tweeter', 'dac_channels': [2, 3],
                   'trim_db': -6.0, 'limiter_dbfs': -6.0, 'hpf_hz': 2000.0},
                  {'id': 'sub', 'name': 'Ported Subwoofer', 'role': 'subwoofer', 'dac_channels': [4], 'trim_db': -4.0,
                   'limiter_dbfs': -3.0, 'ported': True, 'port_tune_hz': 32.0, 'subsonic_hpf_hz': 25.0},
                  {'id': 'headphones', 'name': 'Headphone Monitor', 'role': 'headphone', 'dac_channels': [6, 7],
                   'trim_db': -12.0, 'limiter_dbfs': -9.0, 'duck_subscribe': False}],
        'sends': [_send(source, zone) for zone in ('woofers', 'tweeters', 'sub', 'headphones')
                  for source in ('spotify', 'phono')],
        'dac_total_channels': 8,
        'notes': 'The woofers need a low-pass at the crossover frequency, which is not part of this matrix.'}),
    'measurement-sweep-override': ('PASS', 'sweep and identify over music; try --simulate-event measurement_sweep', {
        'name': 'Shop ready for measurement',
        'sources': [_SPOTIFY, _AIRPLAY,
                    {'id': 'sweep', 'kind': 'measurement_sweep', 'channels': 1, 'capture_channels': [4],
                     'max_play_minutes': 10},
                    {'id': 'identify', 'kind': 'direct_identify', 'channels': 1, 'capture_channels': [5],
                     'max_play_minutes': 5}],
        'zones': [_MAIN, _BENCH,
                  {'id': 'sub', 'name': 'Sealed Subwoofer', 'role': 'subwoofer', 'dac_channels': [4], 'trim_db': -4.0,
                   'limiter_dbfs': -3.0}],
        'sends': [_send('spotify', 'main_shop'), _send('airplay', 'main_shop'), _send('spotify', 'workbench', -3.0),
                  _send('spotify', 'sub'), _send('sweep', 'main_shop'), _send('sweep', 'sub', -15.0),
                  _send('identify', 'main_shop')],
        'dac_total_channels': 8}),
    'fail-dac-channel-collision': ('FAIL', 'two zones claim the same DAC channel', {
        'name': 'Two zones on one DAC channel',
        'sources': [_SPOTIFY],
        'zones': [_MAIN, {**_BENCH, 'dac_channels': [1, 2]}],
        'sends': [_send('spotify', 'main_shop'), _send('spotify', 'workbench', -3.0)]}),
    'fail-mic-feedback-loop': ('FAIL', 'a live intercom microphone plays in its own room', {
        'name': 'Intercom into its own room',
        'sources': [_SPOTIFY, {'id': 'shop_intercom', 'kind': 'intercom', 'channels': 1, 'capture_channels': [2]}],
        'zones': [{**_MAIN, 'co_located_mic': True}, _BENCH],
        'sends': [_send('spotify', 'main_shop'), _send('shop_intercom', 'main_shop', -6.0),
                  _send('shop_intercom', 'workbench', -6.0)]}),
    'fail-unprotected-tweeter': ('FAIL', 'a tweeter zone without a high-pass', {
        'name': 'Tweeters without a high-pass',
        'sources': [_SPOTIFY],
        'zones': [_MAIN, {'id': 'tweeters', 'name': 'Tweeters', 'role': 'tweeter', 'dac_channels': [2, 3],
                          'trim_db': -6.0, 'limiter_dbfs': -6.0}],
        'sends': [_send('spotify', 'main_shop'), _send('spotify', 'tweeters')]}),
    'fail-positive-gain-bad-limiter': ('FAIL', 'a send that boosts, and a limiter at 0 dBFS', {
        'name': 'Boost and no working limiter',
        'sources': [_SPOTIFY],
        'zones': [{**_MAIN, 'limiter_dbfs': 0.0}],
        'sends': [_send('spotify', 'main_shop', 3.0)]})}


def list_presets():
    """{name: {'description', 'expected_verdict', 'matrix'}}, with the matrix as a dict."""
    return {name: {'description': text, 'expected_verdict': verdict, 'matrix': copy.deepcopy(matrix)}
            for name, (verdict, text, matrix) in _PRESETS.items()}


def get_preset(name):
    """The ZoneMatrix of a preset."""
    return matrix_from_dict(_PRESETS[_choice(name, 'preset', tuple(_PRESETS))][2])


# ---- command line --------------------------------------------------------------------------------
def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    text = text.rstrip('\n').encode(encoding, 'backslashreplace').decode(encoding)
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def _emit_json(value):
    _emit(json.dumps(value, indent=2, allow_nan=False))


def _presets_text():
    return '\n'.join(['Presets:', *(f'  {name:<31} {verdict}  {text}' for name, (verdict, text, _) in
                                    _PRESETS.items())])


def _report_text(report):
    lines = [f'Zone mixer: {report.verdict}', f'  Matrix  {report.matrix.name}',
             f'  Event   {report.event} (priority {PRIORITY[report.event]})']
    for state in report.zones:
        channels = ', '.join(map(str, state.dac_channels))
        lines.append(f'Zone {state.id} ({state.role}, DAC {channels}): {state.active_source_count} playing, summing '
                     f'{state.summing_db:.2f} dB, trim {state.trim_db:g} dB, ceiling {state.ceiling_dbfs:g} dBFS')
        for route in state.routes:
            parts = [f'send {route.send_gain_db:g}']
            parts += [f'{name} {value:g}' for name, value in (('duck', route.duck_db), ('override', route.override_db))
                      if value]
            used = ', '.join(str(channel) for channel in dict.fromkeys(way['dac_channel'] for way in route.channel_map))
            lines.append(f"  {route.source_id:<16} {route.purpose:<13} {route.output_gain_db:7.2f} dB with trim "
                         f"({', '.join(parts)}) on DAC {used}")
        if state.duck:
            lines.append(f"  duck: attack {state.duck['attack_ms']:g} ms, hold {state.duck['hold_ms']:g} ms, release "
                         f"{state.duck['release_ms']:g} ms")
    if report.silent_sources:
        lines.append('Silent: ' + ', '.join(f"{item['source_id']} ({item['reason']})"
                                            for item in report.silent_sources))
    lines += ['Checks:', *(f'  [{item.severity}] {item.code}: {item.message}' for item in report.findings)]
    if report.notes:
        lines += ['Notes:', *(f'  - {text}' for text in report.notes)]
    return '\n'.join([*lines, SAFETY_NOTE])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help())
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.zone_mixer', allow_abbrev=False,
        description='Check a source and zone matrix, and compile it for CamillaDSP. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid input or wrong arguments.')
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument('--preset', metavar='NAME', help=', '.join(_PRESETS))
    what.add_argument('--all', action='store_true', help='evaluate all presets; the worst verdict counts')
    what.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    what.add_argument('--input', metavar='FILE', help='a matrix as JSON; - reads stdin')
    parser.add_argument('--simulate-event', default='normal', choices=EVENTS, metavar='EVENT',
                        help=f"{', '.join(EVENTS)} (default normal)")
    parser.add_argument('--target-channel', type=int, metavar='N', help='0-based DAC channel for direct_identify')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print the CamillaDSP configuration; with --json, as a field of the report')
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _read_input(path):
    try:
        if path == '-':
            if sys.stdin is None:
                raise ZoneMixerError('input: stdin is closed', 'unreadable')
            data = getattr(sys.stdin, 'buffer', sys.stdin).read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise ZoneMixerError(f'input: is larger than {MAX_INPUT_BYTES} bytes', 'too_large')
        text = data if isinstance(data, str) else data.decode('utf-8')
    except OSError as error:
        raise ZoneMixerError(f"input: cannot be read ({error.strerror or 'error'})", 'unreadable') from None
    except UnicodeDecodeError:
        raise ZoneMixerError('input: is not UTF-8 text', 'invalid_json') from None
    except ValueError as error:
        if isinstance(error, ZoneMixerError):
            raise
        raise ZoneMixerError('input: is not a valid file name', 'unreadable') from None
    return parse_matrix_json(text)


def _run_all(options):
    reports = {name: evaluate_routing(get_preset(name), options.simulate_event) for name in _PRESETS}
    verdict = max((report.verdict for report in reports.values()), key=SEVERITIES.index)
    if options.json:
        _emit_json({'schema_version': SCHEMA_VERSION, 'kind': 'zone_mixer_reports', 'ok': verdict != 'FAIL',
                    'verdict': verdict, 'event': options.simulate_event,
                    'reports': {name: report.to_dict() for name, report in reports.items()}})
    else:
        _emit('\n\n'.join(f'== {name}\n{_report_text(report)}' for name, report in reports.items()))
    return verdict


def _run_one(options):
    matrix = get_preset(options.preset) if options.preset is not None else _read_input(options.input)
    report = evaluate_routing(matrix, options.simulate_event, options.target_channel)
    text = _yaml(report) if options.emit_yaml and report.ok else None
    if options.json:
        _emit_json({**report.to_dict(), **({'camilladsp_yaml': text} if options.emit_yaml else {})})
    elif text is not None:
        _emit(text)
    elif options.emit_yaml:
        codes = ', '.join(dict.fromkeys(item.code for item in report.findings if item.severity == 'FAIL'))
        print(f'error: the verdict is FAIL, so no YAML was written ({codes})', file=sys.stderr)
    else:
        _emit(_report_text(report))
    return report.verdict


def main(argv=None):
    """Evaluate a matrix and print the report or the YAML. 0 is pass or warn, 1 fail, 2 invalid input."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets:
        if options.json:
            _emit_json(list_presets())
        else:
            _emit(_presets_text())
        return 0
    if options.all and (options.emit_yaml or options.target_channel is not None):
        parser.error('--emit-yaml and --target-channel need a single matrix, not --all')
    try:
        verdict = _run_all(options) if options.all else _run_one(options)
    except ZoneMixerError as error:
        if options.json:
            _emit_json(error_payload(error))
        print(f"error: {' '.join(error.message.split())}", file=sys.stderr)
        return 2
    return 1 if verdict == 'FAIL' else 0


if __name__ == '__main__':
    sys.exit(main())
