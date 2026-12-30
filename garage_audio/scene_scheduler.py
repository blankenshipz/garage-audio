"""Scene scheduler: which listening scene and which limits apply at a moment, and why (stdlib only).

A ``SchedulePolicy`` is data: quiet hours, scene rules, defaults and limits for an open garage door.
``validate_policy`` checks it against the hard bounds, ``evaluate_policy`` decides one moment and explains the decision,
``simulate_schedule`` walks through a day or a week, and ``build_camilladsp_override_patch`` turns a decision into a
cut-only CamillaDSP snippet. Nothing here plays sound, sets a volume or contacts a device.

Two kinds of refusal:

* A value that is malformed (a wrong type, NaN, an unknown field, a volume of 0) raises ``SceneSchedulerError``, a
  ``ValueError``.
* A well-formed value outside a hard safety bound (limiter, positive gain, play cap) can be loaded, so that it can be
  explained, but the verdict is FAIL. The limits that a decision reports are inside the bounds even then.

Which scene wins: the tier (emergency_override, quiet_hours, door_open_spill, scheduled_scene, default_fallback), then
the lowest ``priority`` number, then the id, ascending. Quiet-hours windows have priority 0, before every rule.

Which limits apply: the strictest of all matching windows and rules and of the defaults, whoever wins the scene. Bass
cuts are not added up: the deepest one applies, at the highest shelf frequency of all rules that cut. An emergency
override chooses the scene and loosens no limit. An open door always applies the ``door_open_*`` limits; only a rule of
the tier door_open_spill also changes the scene.

Windows: the start is included, the end is not. A window whose end is before its start runs past midnight, and ``days``
names the days on which it *starts*: 21:00-07:00 on ``fri`` covers Friday 22:00 and Saturday 03:00, but not Friday
03:00. A rule with days and without times covers those days from midnight to midnight.

Time zones: with ``local`` the clock time counts as it is written, also in a timestamp with an offset, so that a result
does not depend on the host. With a zone name or an offset, a timestamp with an offset is converted first. Simulations
count clock minutes and know no change to or from daylight saving time.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import functools
import json
import math
import os
import re
import stat
import sys
import tempfile
import zoneinfo
from decimal import Decimal
from pathlib import Path
from typing import Optional

from .capability_registry import PLAY_CAP_SECONDS
from .dsp_snapshots import _refused_character
from .listening_scenes import BUILTIN_IDS, SCENE_ID
from .source_routing import CANONICAL_SOURCES, DAY_MINUTES, DAYS, WEEK_MINUTES

SCHEMA = 1
SCHEMA_VERSION = 1
KIND = 'scene_schedule'
PLAY_CAP_MAX_MIN = PLAY_CAP_SECONDS // 60       # 240: the 4-hour play cap of the device worker
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
VOLUME_PCT = (1, 100)
IDLE_MINUTES = (1, DAY_MINUTES)
SHELF_HZ = (20.0, 500.0)
AMBIENT_DB = (0.0, 200.0)
PRIORITY = (1, 1000)
DEFAULT_PRIORITY = 100
DEFAULT_SHELF_HZ, SHELF_Q = 100.0, 0.7
DEEP_CUT_DB = -24.0
# The only filters of a patch, with exactly these parameters: a linear scale, for example, would make -3 a boost.
PATCH_FILTERS = {'Biquad': {'type', 'freq', 'q', 'gain'}, 'Gain': {'gain', 'inverted', 'mute'},
                 'Limiter': {'clip_limit', 'soft_clip'}}
MAX_NUMBER = 1000.0                             # a limiter or gain beyond this is a typing error
MAX_MINUTES = 1_000_000
MAX_NAME, MAX_DESCRIPTION = 60, 300
MAX_RULES, MAX_QUIET_HOURS = 64, 16
MAX_POLICY_BYTES = 256 * 1024
MAX_JSON_DEPTH = 16
MAX_NODES = 20000

TIERS = ('emergency_override', 'quiet_hours', 'door_open_spill', 'scheduled_scene', 'default_fallback')
TIER_RANK = {tier: rank for rank, tier in enumerate(TIERS)}     # the lowest rank wins
DAY_MASKS = {'weekday': DAYS[:5], 'weekend': DAYS[5:], 'daily': DAYS, 'all': DAYS}
SEVERITIES = ('PASS', 'WARN', 'FAIL')
ACTIONS = ('AUTO_STOP_PLAY_CAP', 'AUTO_IDLE_MUTE', 'DOOR_OPEN_SPILL_GUARD', 'QUIET_HOURS_ACTIVE')

# The loudness of a custom scene is not known, so one with a high volume ceiling counts as loud.
HIGH_SPL_SCENES = frozenset({'garage_party'})
HIGH_SPL_VOLUME_PCT = 80
NIGHT = ('22:00', '07:00')                      # when a loud scene needs quiet hours
EMERGENCY_SCENE = 'speech_podcast'              # for an emergency override without a rule: clear voices

# Names of what is no rule. The colon keeps them apart from rule ids.
QUIET_PREFIX = 'quiet_hours:'
DOOR_GUARD, EMERGENCY_BUILTIN = 'builtin:door_open_spill', 'builtin:emergency_override'
POLICY_DEFAULT = 'policy:default'

SPANS = {'24h': DAY_MINUTES, '7d': WEEK_MINUTES}
REFERENCE_START = datetime.datetime(2026, 1, 5)  # a Monday: where a simulation starts by default
FLAP_LIMIT, FLAP_WINDOW_MIN = 4, 60             # more transitions than this within an hour are flapping
MIN_DWELL_MIN = 10                              # a state that interrupts another one for less is an alternation

SLUG = re.compile(SCENE_ID)
HHMM = re.compile('(?:[01][0-9]|2[0-3]):[0-5][0-9]')
OFFSET = re.compile('(?:UTC)?([+-])([01][0-9]|2[0-3]):([0-5][0-9])')
GAIN_KEY = re.compile('(?:.*_)?(?:gains?|trims?|cuts?|boosts?|loudness_override)(?:_db)?', re.IGNORECASE)
PLAIN_YAML = re.compile('[A-Za-z_][A-Za-z0-9_]*')
YAML_WORDS = frozenset({'y', 'n', 'yes', 'no', 'on', 'off', 'true', 'false', 'null', 'nan', 'inf'})

SAFETY_NOTE = 'Read-only: nothing was changed on a device. Check any snippet before you load it.'


class SceneSchedulerError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SceneSchedulerError."""
    return {'code': error.code, 'message': error.message}


# ---- validation of single values -----------------------------------------------------------------
def _shown(value):
    """A foreign value for an error message: one short line."""
    text = ascii(value) if isinstance(value, (str, int, float, bool, type(None))) else type(value).__name__
    return text if len(text) <= 40 else text[:37] + '...'


def _number(value, name, limits=(-MAX_NUMBER, MAX_NUMBER)):
    """A finite float in the limits; a bool, NaN, an infinity or a text is no number."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:      # NaN fails every comparison
        raise SceneSchedulerError(f'{name}: must be a finite number from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0                   # no -0.0


def _whole(value, name, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise SceneSchedulerError(f'{name}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _boolean(value, name):
    if type(value) is not bool:
        raise SceneSchedulerError(f'{name}: must be true or false')
    return value


def _text(value, name, longest, shortest=1):
    if type(value) is not str or not shortest <= len(value.strip()) <= len(value) <= longest:
        raise SceneSchedulerError(f'{name}: must be a text of {shortest} to {longest} characters, not blank')
    if _refused_character(value) is not None:
        raise SceneSchedulerError(f'{name}: contains a control or invisible character')
    return value


def _slug(value, name):
    if type(value) is not str or not SLUG.fullmatch(value):
        raise SceneSchedulerError(f'{name}: must be 1 to 40 lower-case letters, digits, "_" or "-", starting with a '
                                  'letter or digit')
    return value


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise SceneSchedulerError(f"{name}: must be one of {', '.join(allowed)}, not {_shown(value)}")
    return value


def _hhmm(value, name):
    if type(value) is not str or not HHMM.fullmatch(value):
        raise SceneSchedulerError(f'{name}: must be a time from 00:00 to 23:59, as HH:MM')
    return value


def _optional(check, value, *args):
    return None if value is None else check(value, *args)


def _minute(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def parse_days(value, name='days'):
    """The days as a tuple in the order of the week. Takes a day, weekday, weekend, daily, all, or a list of them."""
    items = [value] if type(value) is str else value
    if not isinstance(items, (list, tuple)) or not items:
        raise SceneSchedulerError(f'{name}: must be a day or a list with at least one day')
    chosen = set()
    for item in items:
        _choice(item, name, (*DAYS, *DAY_MASKS))
        chosen.update(DAY_MASKS.get(item, (item,)))
    return tuple(day for day in DAYS if day in chosen)


def _sources(value, name):
    if not isinstance(value, (list, tuple)) or not value:
        raise SceneSchedulerError(f'{name}: must be a list with at least one source')
    chosen = {_choice(item, name, CANONICAL_SOURCES) for item in value}
    return tuple(source for source in CANONICAL_SOURCES if source in chosen)


def _window(start, end, name):
    """Check a start and an end, which must both be there."""
    _hhmm(start, f'{name}.start_hhmm')
    _hhmm(end, f'{name}.end_hhmm')
    if start == end:
        raise SceneSchedulerError(f'{name}: start_hhmm and end_hhmm must differ')


def _zone(label):
    """The tzinfo of a time zone label, or None for ``local``."""
    _text(label, 'timezone', MAX_NAME)
    if label == 'local':
        return None
    if label == 'UTC':
        return datetime.timezone.utc
    if match := OFFSET.fullmatch(label):
        minutes = int(match[2]) * 60 + int(match[3])
        return datetime.timezone(datetime.timedelta(minutes=-minutes if match[1] == '-' else minutes))
    try:
        return zoneinfo.ZoneInfo(label)
    except (ValueError, OSError, zoneinfo.ZoneInfoNotFoundError):
        raise SceneSchedulerError(f'timezone: must be local, UTC, an offset such as -04:00 or a known zone name, not '
                                  f'{_shown(label)}') from None


# ---- data ----------------------------------------------------------------------------------------
def _plain(value):
    """Tuples as lists and dataclasses as dicts, for JSON."""
    if dataclasses.is_dataclass(value):
        return {field.name: _plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


class _Record:
    """The JSON form of a frozen dataclass."""

    REQUIRED = ()                               # needed in JSON although it has a default

    def _set(self, name, value):
        object.__setattr__(self, name, value)

    def to_dict(self):
        """This record as plain JSON."""
        return _plain(self)

    @classmethod
    def from_dict(cls, data, name=None):
        """The record from its JSON form. Unknown and missing fields are refused."""
        name = name or cls.__name__
        if not isinstance(data, dict):
            raise SceneSchedulerError(f'{name}: must be an object')
        fields = {field.name: field for field in dataclasses.fields(cls)}
        for key in data:
            if key not in fields:
                raise SceneSchedulerError(f'{name}: unknown field {_shown(key)}', 'unknown_field')
        missing = [key for key, field in fields.items() if key not in data
                   and (key in cls.REQUIRED or field.default is dataclasses.MISSING)]
        if missing:
            raise SceneSchedulerError(f"{name}: missing {', '.join(missing)}", 'missing_field')
        return cls(**data)


@dataclasses.dataclass(frozen=True)
class ContextSignals(_Record):
    """What is known about the garage at the moment of a decision."""

    garage_door_open: bool = False
    ambient_noise_db: Optional[float] = None
    active_source: str = 'any'
    session_elapsed_min: float = 0.0
    idle_minutes: float = 0.0
    emergency_override: bool = False

    def __post_init__(self):
        _boolean(self.garage_door_open, 'garage_door_open')
        _boolean(self.emergency_override, 'emergency_override')
        self._set('ambient_noise_db', _optional(_number, self.ambient_noise_db, 'ambient_noise_db', AMBIENT_DB))
        _choice(self.active_source, 'active_source', CANONICAL_SOURCES)
        for name in ('session_elapsed_min', 'idle_minutes'):
            self._set(name, _number(getattr(self, name), name, (0, MAX_MINUTES)))


@dataclasses.dataclass(frozen=True)
class QuietHoursWindow(_Record):
    """A weekly quiet time. ``days`` are the days on which it starts."""

    name: str
    start_hhmm: str
    end_hhmm: str
    days: tuple = DAYS
    limiter_dbfs: float = -6.0
    bass_cut_db: float = -4.0
    max_volume_pct: int = 40
    scene_id: str = 'late_night'

    def __post_init__(self):
        _text(self.name, 'quiet_hours.name', MAX_NAME)
        label = f'quiet_hours {self.name}'
        _window(self.start_hhmm, self.end_hhmm, label)
        self._set('days', parse_days(self.days, f'{label}.days'))
        self._set('limiter_dbfs', _number(self.limiter_dbfs, f'{label}.limiter_dbfs'))
        self._set('bass_cut_db', _number(self.bass_cut_db, f'{label}.bass_cut_db'))
        _whole(self.max_volume_pct, f'{label}.max_volume_pct', VOLUME_PCT)
        _slug(self.scene_id, f'{label}.scene_id')

    @property
    def rule_id(self):
        """The name of this window in a decision."""
        return QUIET_PREFIX + self.name


@dataclasses.dataclass(frozen=True)
class SceneRule(_Record):
    """A scene and limits under conditions. A condition that is None always holds."""

    id: str
    name: str
    priority_tier: str
    scene_id: str
    priority: int = DEFAULT_PRIORITY
    start_hhmm: Optional[str] = None
    end_hhmm: Optional[str] = None
    days: Optional[tuple] = None
    sources: Optional[tuple] = None
    require_door_open: Optional[bool] = None
    min_ambient_db: Optional[float] = None
    max_ambient_db: Optional[float] = None
    limiter_dbfs: Optional[float] = None
    bass_cut_db: float = 0.0
    bass_shelf_hz: float = DEFAULT_SHELF_HZ
    max_volume_pct: Optional[int] = None
    play_cap_min: Optional[int] = None
    auto_idle_mute_min: Optional[int] = None
    enabled: bool = True

    def __post_init__(self):
        _slug(self.id, 'rule.id')
        label = f'rule {self.id}'
        _text(self.name, f'{label}.name', MAX_NAME)
        _choice(self.priority_tier, f'{label}.priority_tier', TIERS)
        _slug(self.scene_id, f'{label}.scene_id')
        _whole(self.priority, f'{label}.priority', PRIORITY)
        if self.start_hhmm is not None or self.end_hhmm is not None:
            _window(self.start_hhmm, self.end_hhmm, label)
        self._set('days', _optional(parse_days, self.days, f'{label}.days'))
        self._set('sources', _optional(_sources, self.sources, f'{label}.sources'))
        _optional(_boolean, self.require_door_open, f'{label}.require_door_open')
        for name in ('min_ambient_db', 'max_ambient_db'):
            self._set(name, _optional(_number, getattr(self, name), f'{label}.{name}', AMBIENT_DB))
        if None not in (self.min_ambient_db, self.max_ambient_db) and self.min_ambient_db > self.max_ambient_db:
            raise SceneSchedulerError(f'{label}: min_ambient_db must not be above max_ambient_db')
        self._set('limiter_dbfs', _optional(_number, self.limiter_dbfs, f'{label}.limiter_dbfs'))
        self._set('bass_cut_db', _number(self.bass_cut_db, f'{label}.bass_cut_db'))
        self._set('bass_shelf_hz', _number(self.bass_shelf_hz, f'{label}.bass_shelf_hz', SHELF_HZ))
        _optional(_whole, self.max_volume_pct, f'{label}.max_volume_pct', VOLUME_PCT)
        _optional(_whole, self.play_cap_min, f'{label}.play_cap_min', (-MAX_MINUTES, MAX_MINUTES))
        _optional(_whole, self.auto_idle_mute_min, f'{label}.auto_idle_mute_min', IDLE_MINUTES)
        _boolean(self.enabled, f'{label}.enabled')


@dataclasses.dataclass(frozen=True, kw_only=True)
class SchedulePolicy(_Record):
    """A whole schedule. The hard safety bounds are checked by ``validate_policy``."""

    REQUIRED = ('schema',)

    schema: int = SCHEMA
    name: str
    description: str = ''
    timezone: str = 'local'
    default_scene_id: str = 'reference'
    default_limiter_dbfs: float = -1.0
    default_max_volume_pct: int = 70
    play_cap_min: int = PLAY_CAP_MAX_MIN
    auto_idle_mute_min: Optional[int] = None
    quiet_hours: tuple = ()
    rules: tuple = ()
    door_open_bass_cut_db: float = 0.0
    door_open_limiter_dbfs: Optional[float] = None

    def __post_init__(self):
        if type(self.schema) is not int or self.schema != SCHEMA:
            raise SceneSchedulerError(f'schema: must be {SCHEMA}')
        _text(self.name, 'name', MAX_NAME)
        _text(self.description, 'description', MAX_DESCRIPTION, 0)
        _zone(self.timezone)
        _slug(self.default_scene_id, 'default_scene_id')
        self._set('default_limiter_dbfs', _number(self.default_limiter_dbfs, 'default_limiter_dbfs'))
        _whole(self.default_max_volume_pct, 'default_max_volume_pct', VOLUME_PCT)
        _whole(self.play_cap_min, 'play_cap_min', (-MAX_MINUTES, MAX_MINUTES))
        _optional(_whole, self.auto_idle_mute_min, 'auto_idle_mute_min', IDLE_MINUTES)
        self._set('door_open_bass_cut_db', _number(self.door_open_bass_cut_db, 'door_open_bass_cut_db'))
        self._set('door_open_limiter_dbfs', _optional(_number, self.door_open_limiter_dbfs, 'door_open_limiter_dbfs'))
        for name, kind, most in (('quiet_hours', QuietHoursWindow, MAX_QUIET_HOURS), ('rules', SceneRule, MAX_RULES)):
            items = getattr(self, name)
            if not isinstance(items, (list, tuple)) or len(items) > most:
                raise SceneSchedulerError(f'{name}: must be a list of at most {most}')
            for item in items:
                if not isinstance(item, kind):
                    raise SceneSchedulerError(f'{name}: must hold only {kind.__name__}')
            self._set(name, tuple(items))
        for name, keys in (('quiet_hours', [item.name for item in self.quiet_hours]),
                           ('rules', [item.id for item in self.rules])):
            if len(set(keys)) != len(keys):
                raise SceneSchedulerError(f'{name}: two entries have the same name or id')

    @classmethod
    def from_dict(cls, data, name='policy'):
        """The policy from its JSON form, with everything inside."""
        _walk(data)
        if isinstance(data, dict):
            data = dict(data)
            for key, kind in (('quiet_hours', QuietHoursWindow), ('rules', SceneRule)):
                if isinstance(data.get(key), (list, tuple)):
                    data[key] = tuple(kind.from_dict(item, f'{key}[{index}]') for index, item in enumerate(data[key]))
        return super().from_dict(data, name)


@dataclasses.dataclass(frozen=True)
class Finding(_Record):
    """One judgement and what to do about it."""

    code: str
    severity: str
    subject: str
    message: str
    remediation: str = ''


@dataclasses.dataclass(frozen=True)
class ValidationResult(_Record):
    """The judgement of a policy."""

    policy_name: str
    findings: tuple

    @property
    def verdict(self):
        """PASS, WARN or FAIL: the worst severity of all findings."""
        return _worst(self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.verdict != 'FAIL'

    def codes(self):
        """The codes of all findings, as a set."""
        return {item.code for item in self.findings}

    def to_dict(self):
        """The judgement as plain JSON."""
        return {'policy_name': self.policy_name, 'ok': self.ok, 'verdict': self.verdict,
                'findings': _plain(self.findings)}


@dataclasses.dataclass(frozen=True)
class SafetyEnvelope(_Record):
    """The strictest limits of everything that matches. Always within the hard bounds."""

    effective_limiter_dbfs: float
    effective_bass_cut_db: float
    bass_shelf_hz: float
    effective_max_volume_pct: int
    effective_play_cap_min: int
    remaining_play_cap_min: float
    effective_auto_idle_mute_min: Optional[int]
    muted: bool
    playback_allowed: bool


@dataclasses.dataclass(frozen=True)
class RuleEvaluation(_Record):
    """Whether one window, rule or built-in protection matched, and why."""

    rule_id: str
    kind: str
    priority_tier: str
    tier_rank: int
    priority: int
    scene_id: Optional[str]
    matched: bool
    won: bool
    reason: str


@dataclasses.dataclass(frozen=True)
class DecisionTrace(_Record):
    """One decision with all its reasons."""

    policy_name: str
    at: str
    day: str
    hhmm: str
    context: ContextSignals
    winning_scene_id: str
    winning_rule_id: str
    winning_tier: str
    safety_envelope: SafetyEnvelope
    actions: tuple
    verdict: str
    findings: tuple
    rule_evaluations: tuple
    bound_sources: dict

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.verdict != 'FAIL'

    def to_dict(self):
        """The decision as plain JSON."""
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_decision', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, **_plain(self), 'safety_note': SAFETY_NOTE}


@dataclasses.dataclass(frozen=True)
class Segment(_Record):
    """A time in which nothing changes."""

    start_at: str
    day: str
    start_hhmm: str
    offset_min: int
    duration_min: int
    scene_id: str
    rule_id: str
    tier: str
    safety_envelope: SafetyEnvelope
    actions: tuple


@dataclasses.dataclass(frozen=True)
class Transition(_Record):
    """A change from one segment to the next."""

    at: str
    day: str
    hhmm: str
    offset_min: int
    from_scene_id: str
    to_scene_id: str
    from_rule_id: str
    to_rule_id: str


@dataclasses.dataclass(frozen=True)
class SimulationReport(_Record):
    """What a schedule does over a day or a week."""

    policy_name: str
    span: str
    start_at: str
    context: ContextSignals
    segments: tuple
    transitions: tuple
    coverage_gaps: tuple
    summary: dict
    findings: tuple

    @property
    def verdict(self):
        """PASS, WARN or FAIL: the worst severity of all findings."""
        return _worst(self.findings)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.verdict != 'FAIL'

    @property
    def warnings(self):
        """The messages of everything that did not pass."""
        return tuple(item.message for item in self.findings if item.severity != 'PASS')

    def codes(self):
        """The codes of all findings, as a set."""
        return {item.code for item in self.findings}

    def to_dict(self):
        """The simulation as plain JSON."""
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_simulation', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'verdict': self.verdict, **_plain(self),
                'warnings': list(self.warnings), 'safety_note': SAFETY_NOTE}


def _worst(findings):
    return max((item.severity for item in findings), key=SEVERITIES.index, default='PASS')


# ---- cut-only ------------------------------------------------------------------------------------
def _walk(root):
    """[(path, value, whether it is a gain)] of everything inside, without recursion."""
    def holds_fields(value):                    # which say themselves whether they are gains
        return isinstance(value, dict) or dataclasses.is_dataclass(value)

    found, stack = [], [('value', root, not holds_fields(root), 1)]
    while stack:
        path, value, gain, depth = stack.pop()
        found.append((path, value, gain))
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            value = {field.name: getattr(value, field.name) for field in dataclasses.fields(value)}
        if not isinstance(value, (dict, list, tuple)):
            continue
        if depth > MAX_JSON_DEPTH:
            raise SceneSchedulerError(f'the value is nested deeper than {MAX_JSON_DEPTH} levels', 'too_large')
        if len(found) + len(stack) + len(value) > MAX_NODES:
            raise SceneSchedulerError(f'the value has more than {MAX_NODES} parts', 'too_large')
        if isinstance(value, dict):
            stack += [(str(key), item, GAIN_KEY.fullmatch(str(key)) is not None and not holds_fields(item), depth + 1)
                      for key, item in value.items() if key != 'bound_sources']     # that holds names of rules
        else:
            stack += [(path, item, gain and not holds_fields(item), depth + 1) for item in value]
    return found


def assert_cut_only(value):
    """True if nothing inside boosts; raises SceneSchedulerError otherwise.

    ``value`` is a gain, a list of gains, or anything with gains inside: a policy, a window, a rule, a decision or a
    CamillaDSP patch. A gain is every field named gain, trim, cut, boost or loudness_override, also with a prefix or
    ``_db``. A gain that is None is not set. A gain that is no finite number is refused.
    """
    for path, item, gain in _walk(value):
        if not gain or item is None or isinstance(item, (list, tuple)):
            continue
        if type(item) not in (int, float) or not item <= 0 or item == -math.inf:
            raise SceneSchedulerError(f'{_shown(path)[1:-1]}: a gain must be a finite number of at most 0 dB, not '
                                      f'{_shown(item)}', 'not_cut_only')
    return True


# ---- time ----------------------------------------------------------------------------------------
ALWAYS = (1 << WEEK_MINUTES) - 1


@functools.lru_cache(maxsize=1024)
def _coverage(start_hhmm, end_hhmm, days):
    """The minutes of the week, from Monday 00:00, inside a window: one bit for each."""
    if start_hhmm is None:
        start, length = 0, DAY_MINUTES
    else:
        start = _minute(start_hhmm)
        length = (_minute(end_hhmm) - start) % DAY_MINUTES
    mask = 0
    for day in days or DAYS:
        mask |= ((1 << length) - 1) << DAYS.index(day) * DAY_MINUTES + start
    return (mask | mask >> WEEK_MINUTES) & ALWAYS       # Sunday night continues on Monday


def _covers(item):
    return _coverage(item.start_hhmm, item.end_hhmm, item.days)


def _boundaries(mask):
    """The minutes of the week at which a window opens or closes."""
    changes = mask ^ ((mask << 1 | mask >> WEEK_MINUTES - 1) & ALWAYS)
    found = []
    while changes:
        lowest = changes & -changes
        found.append(lowest.bit_length() - 1)
        changes ^= lowest
    return found


def _moment(at, policy):
    """The datetime of a decision, in the time zone of the policy."""
    zone = _zone(policy.timezone)
    if at is None:
        return datetime.datetime.now(zone)
    if type(at) is str:
        try:
            # Refuse a date alone and compact forms, which are easy to get wrong. Python takes any separator and would
            # read the offset in 2026-07-11-04:00 as the time.
            if ':' not in at or at[10:11] not in ('T', 't', ' '):
                raise ValueError
            at = datetime.datetime.fromisoformat(at)
        except ValueError:
            raise SceneSchedulerError(f'at: must be an ISO 8601 date and time such as 2026-07-11T22:30:00, not '
                                      f'{_shown(at)}') from None
    if not isinstance(at, datetime.datetime):
        raise SceneSchedulerError('at: must be a datetime or an ISO 8601 text')
    if not 1970 <= at.year <= 9998:
        raise SceneSchedulerError('at: the year must be from 1970 to 9998')
    if zone is None:
        return at
    return at.replace(tzinfo=zone) if at.tzinfo is None else at.astimezone(zone)


def _week_minute(moment):
    return moment.weekday() * DAY_MINUTES + moment.hour * 60 + moment.minute


def _clock(moment):
    return f'{moment.hour:02d}:{moment.minute:02d}'


# ---- validation of a policy ----------------------------------------------------------------------
def _is_loud(scene_id, max_volume_pct):
    return scene_id in HIGH_SPL_SCENES or (scene_id not in BUILTIN_IDS and max_volume_pct >= HIGH_SPL_VOLUME_PCT)


def _bound_findings(policy):
    """Everything outside the hard bounds, also in disabled rules."""
    limiters = [('default_limiter_dbfs', policy.default_limiter_dbfs),
                ('door_open_limiter_dbfs', policy.door_open_limiter_dbfs)]
    gains = [('door_open_bass_cut_db', policy.door_open_bass_cut_db)]
    caps = [('play_cap_min', policy.play_cap_min)]
    for item in (*policy.quiet_hours, *policy.rules):
        label = item.rule_id if isinstance(item, QuietHoursWindow) else item.id
        limiters.append((label, item.limiter_dbfs))
        gains.append((label, item.bass_cut_db))
        if isinstance(item, SceneRule):
            caps.append((label, item.play_cap_min))
    for label, value in limiters:
        if value is not None and not LIMITER_MIN_DBFS <= value <= LIMITER_MAX_DBFS:
            yield Finding('LIMITER_OUT_OF_BOUNDS', 'FAIL', label,
                          f'{label}: a limiter ceiling of {value:g} dBFS is outside {LIMITER_MIN_DBFS:g} to '
                          f'{LIMITER_MAX_DBFS:g} dBFS.',
                          f'Set it from {LIMITER_MIN_DBFS:g} to {LIMITER_MAX_DBFS:g} dBFS.')
    for label, value in gains:
        if value > 0:
            yield Finding('POSITIVE_GAIN', 'FAIL', label, f'{label}: a bass gain of {value:+g} dB is a boost.',
                          'Set it to 0 dB or less; a schedule can only cut.')
        elif value < DEEP_CUT_DB:
            yield Finding('BASS_CUT_VERY_DEEP', 'WARN', label, f'{label}: a bass cut of {value:g} dB removes the bass.',
                          f'Check it; {DEEP_CUT_DB:g} dB is already inaudible in most rooms.')
    for label, value in caps:
        if value is not None and not 1 <= value <= PLAY_CAP_MAX_MIN:
            yield Finding('PLAY_CAP_OUT_OF_BOUNDS', 'FAIL', label,
                          f'{label}: a play cap of {value} min is outside 1 to {PLAY_CAP_MAX_MIN} min.',
                          f'Set it from 1 to {PLAY_CAP_MAX_MIN} min.')


def _quiet_findings(policy):
    """How a loud scene could get past the quiet hours."""
    quiet = 0
    for window in policy.quiet_hours:
        quiet |= _covers(window)
        if _is_loud(window.scene_id, window.max_volume_pct):
            yield Finding('QUIET_HOURS_LOUD_SCENE', 'FAIL', window.rule_id,
                          f'{window.rule_id}: plays the loud scene {window.scene_id} in the quiet hours.',
                          'Use late_night or another quiet scene.')
        if window.limiter_dbfs > policy.default_limiter_dbfs:
            yield Finding('QUIET_LIMITER_LOOSER', 'WARN', window.rule_id,
                          f'{window.rule_id}: its limiter of {window.limiter_dbfs:g} dBFS is above the default of '
                          f'{policy.default_limiter_dbfs:g} dBFS and has no effect.',
                          'Set the limiter of the quiet hours below the default.')
    night = _coverage(*NIGHT, None)
    loud = [(rule.id, rule.scene_id, rule.priority_tier, _covers(rule), rule.require_door_open) for rule in policy.rules
            if rule.enabled and _is_loud(rule.scene_id, rule.max_volume_pct or policy.default_max_volume_pct)]
    if _is_loud(policy.default_scene_id, policy.default_max_volume_pct):
        loud.append((POLICY_DEFAULT, policy.default_scene_id, 'default_fallback', ALWAYS, None))
    for label, scene, tier, mask, door in loud:
        if TIER_RANK[tier] <= TIER_RANK['quiet_hours']:
            yield Finding('QUIET_HOURS_BYPASS', 'FAIL', label,
                          f'{label}: the loud scene {scene} has the tier {tier} and so competes with the quiet hours.',
                          'Use the tier scheduled_scene for it.')
        elif mask & quiet and label != POLICY_DEFAULT:
            yield Finding('LOUD_SCENE_OVERLAPS_QUIET_HOURS', 'WARN', label,
                          f'{label}: the loud scene {scene} is scheduled into the quiet hours. They win, so it is cut '
                          'off when they start.', 'End it before the quiet hours start.')
        if mask & night & ~quiet:
            yield Finding('LATE_PARTY_UNPROTECTED', 'WARN', label,
                          f'{label}: the loud scene {scene} can run between {NIGHT[0]} and {NIGHT[1]} without quiet '
                          'hours.', 'Add quiet hours for the night, or end the scene earlier.')
        if door is not False and policy.door_open_bass_cut_db >= 0 and policy.door_open_limiter_dbfs is None:
            yield Finding('DOOR_SPILL_UNGUARDED', 'WARN', label,
                          f'{label}: the loud scene {scene} has no limits for an open garage door.',
                          'Set door_open_bass_cut_db below 0 dB or a door_open_limiter_dbfs.')


def _can_meet(one, two):
    """Whether two rules can match at the same moment."""
    sources = [set(CANONICAL_SOURCES) if rule.sources is None or 'any' in rule.sources else set(rule.sources)
               for rule in (one, two)]
    low, high = (max(rule.min_ambient_db or 0 for rule in (one, two)),
                 min(AMBIENT_DB[1] if rule.max_ambient_db is None else rule.max_ambient_db for rule in (one, two)))
    return (sources[0] & sources[1] and low <= high and {one.require_door_open, two.require_door_open} != {True, False}
            and _covers(one) & _covers(two))


def _order_findings(policy):
    rules = [rule for rule in policy.rules if rule.enabled]
    for index, one in enumerate(rules):
        if one.priority_tier == 'door_open_spill' and one.require_door_open is False:
            yield Finding('RULE_NEVER_MATCHES', 'WARN', one.id,
                          f'{one.id}: is for an open door and requires a closed one.',
                          'Remove require_door_open, or use another tier.')
        for two in rules[index + 1:]:
            if (one.priority_tier, one.priority) == (two.priority_tier, two.priority) \
                    and one.scene_id != two.scene_id and _can_meet(one, two):
                first, second = sorted((one.id, two.id))
                yield Finding('PRIORITY_TIE', 'WARN', first,
                              f'{first} and {second} can match together with the same priority {one.priority}; {first} '
                              'wins only because its id sorts first.', 'Give them different priorities.')


def _checked_policy(policy):
    if not isinstance(policy, SchedulePolicy):
        raise SceneSchedulerError('policy: must be a SchedulePolicy')
    return policy


def validate_policy(policy):
    """Judge a policy against the hard safety bounds and look for ways past the quiet hours. Changes nothing."""
    _checked_policy(policy)
    found = [*_bound_findings(policy), *_quiet_findings(policy), *_order_findings(policy)]
    found.sort(key=lambda item: -SEVERITIES.index(item.severity))
    if _worst(found) != 'FAIL':
        found.append(Finding('SAFETY_BOUNDS_OK', 'PASS', 'policy',
                             'All limiters, gains and play caps are within the hard bounds.'))
    return ValidationResult(policy.name, tuple(found))


# ---- decision ------------------------------------------------------------------------------------
def _when(item):
    times = 'all day' if item.start_hhmm is None else f'{item.start_hhmm}-{item.end_hhmm}'
    return f"{times} starting {','.join(item.days) if item.days else 'daily'}"


def _misses(rule, context, bit):
    """Why a rule does not match: a list of reasons, empty if it does."""
    if not rule.enabled:
        return ['disabled']
    found = []
    if not _covers(rule) & bit:
        found.append(f'outside its time {_when(rule)}')
    if rule.sources and not {'any', context.active_source} & set(rule.sources):
        found.append(f"source {context.active_source} is not {' or '.join(rule.sources)}")
    if rule.priority_tier == 'emergency_override' and not context.emergency_override:
        found.append('no emergency override')
    if rule.priority_tier == 'door_open_spill' and not context.garage_door_open:
        found.append('the garage door is closed')
    elif rule.require_door_open is not None and rule.require_door_open != context.garage_door_open:
        found.append(f"requires {'an open' if rule.require_door_open else 'a closed'} garage door")
    noise = context.ambient_noise_db
    if rule.min_ambient_db is not None or rule.max_ambient_db is not None:
        if noise is None:
            found.append('the ambient noise is not known')
        elif rule.min_ambient_db is not None and noise < rule.min_ambient_db:
            found.append(f'ambient noise {noise:g} dB is below {rule.min_ambient_db:g} dB')
        elif rule.max_ambient_db is not None and noise > rule.max_ambient_db:
            found.append(f'ambient noise {noise:g} dB is above {rule.max_ambient_db:g} dB')
    return found


def _evaluations(policy, context, bit):
    """[(RuleEvaluation, its window or rule or None)], in the order in which they win."""
    found = []

    def add(rule_id, kind, tier, priority, scene_id, matched, reason, item=None):
        found.append((RuleEvaluation(rule_id, kind, tier, TIER_RANK[tier], priority, scene_id, matched, False, reason),
                      item))

    for window in policy.quiet_hours:
        matched = bool(_covers(window) & bit)
        add(window.rule_id, 'quiet_hours', 'quiet_hours', 0, window.scene_id, matched,
            f"{'inside' if matched else 'outside'} its time {_when(window)}", window)
    for rule in policy.rules:
        misses = _misses(rule, context, bit)
        add(rule.id, 'rule', rule.priority_tier, rule.priority, rule.scene_id, not misses,
            '; '.join(misses) or 'all conditions hold', rule)
    add(EMERGENCY_BUILTIN, 'builtin', 'emergency_override', PRIORITY[1] + 1, EMERGENCY_SCENE,
        context.emergency_override, 'the emergency override is set' if context.emergency_override
        else 'no emergency override')
    add(DOOR_GUARD, 'protection', 'door_open_spill', PRIORITY[1] + 1, None, context.garage_door_open,
        'the garage door is open; adds limits and no scene' if context.garage_door_open
        else 'the garage door is closed')
    add(POLICY_DEFAULT, 'default', 'default_fallback', PRIORITY[1] + 1, policy.default_scene_id, True,
        'always applies')
    return sorted(found, key=lambda pair: (pair[0].tier_rank, pair[0].priority, pair[0].rule_id))


def _clamp(value, low, high):
    return min(max(value, low), high)


def _strictest(limits):
    """(the lowest value, the names of those that set it) of [(name, value)]; None is no limit."""
    given = [(name, value) for name, value in limits if value is not None]
    lowest = min((value for _, value in given), default=None)
    return lowest, [name for name, value in given if value == lowest]


def _envelope(policy, context, matched):
    """(SafetyEnvelope, bound_sources, actions). Values outside the hard bounds are pulled inside first."""
    items = [(evaluation.rule_id, item) for evaluation, item in matched if item is not None]
    rules = [(name, item) for name, item in items if isinstance(item, SceneRule)]
    door = context.garage_door_open
    limiters = [(POLICY_DEFAULT, policy.default_limiter_dbfs), *((name, item.limiter_dbfs) for name, item in items),
                *([(DOOR_GUARD, policy.door_open_limiter_dbfs)] if door else [])]
    limiter, limiter_from = _strictest([
        (name, None if value is None else _clamp(value, LIMITER_MIN_DBFS, LIMITER_MAX_DBFS))
        for name, value in limiters])
    cuts = [(name, item.bass_cut_db, getattr(item, 'bass_shelf_hz', DEFAULT_SHELF_HZ)) for name, item in items]
    if door:
        cuts.append((DOOR_GUARD, policy.door_open_bass_cut_db, DEFAULT_SHELF_HZ))
    cuts = [cut for cut in cuts if cut[1] < 0]
    cut, cut_from = _strictest([(name, value) for name, value, _ in cuts])
    volume, volume_from = _strictest([(POLICY_DEFAULT, policy.default_max_volume_pct),
                                      *((name, item.max_volume_pct) for name, item in items)])
    caps = [(POLICY_DEFAULT, policy.play_cap_min), *((name, item.play_cap_min) for name, item in rules)]
    cap, cap_from = _strictest([(name, None if value is None else _clamp(value, 1, PLAY_CAP_MAX_MIN))
                                for name, value in caps])
    idle, idle_from = _strictest([(POLICY_DEFAULT, policy.auto_idle_mute_min),
                                  *((name, item.auto_idle_mute_min) for name, item in rules)])

    stopped = context.session_elapsed_min >= cap
    idling = idle is not None and context.idle_minutes >= idle
    quiet = any(evaluation.priority_tier == 'quiet_hours' for evaluation, _ in matched)
    actions = tuple(name for name, active in zip(ACTIONS, (stopped, idling, door, quiet)) if active)
    shelf = max((hz for _, _, hz in cuts), default=DEFAULT_SHELF_HZ)
    envelope = SafetyEnvelope(limiter, cut or 0.0, shelf, volume, cap,
                              max(0.0, cap - context.session_elapsed_min), idle, stopped or idling, not stopped)
    assert_cut_only(envelope)
    return envelope, {'limiter': limiter_from, 'bass_cut': cut_from, 'max_volume': volume_from, 'play_cap': cap_from,
                      'auto_idle_mute': idle_from}, actions


def _leaks(matched, winner, envelope):
    """What is too loud for the quiet hours that are active."""
    windows = [(evaluation.rule_id, item) for evaluation, item in matched if evaluation.priority_tier == 'quiet_hours']
    if not windows:
        return []
    found = []
    if _is_loud(winner.scene_id, envelope.effective_max_volume_pct):
        found.append(Finding('QUIET_HOURS_LEAK', 'FAIL', winner.rule_id,
                             f'{winner.rule_id}: the loud scene {winner.scene_id} wins during '
                             f'{windows[0][0]}.', 'Use the tier scheduled_scene for loud scenes.'))
    ceiling = min((item.limiter_dbfs for _, item in windows if item.limiter_dbfs is not None), default=0.0)
    if envelope.effective_limiter_dbfs > ceiling:
        found.append(Finding('QUIET_HOURS_LIMITER_LEAK', 'FAIL', windows[0][0],
                             f'The limiter of {envelope.effective_limiter_dbfs:g} dBFS is above the {ceiling:g} dBFS '
                             'of the quiet hours.', 'Set the limiter of the quiet hours inside the hard bounds.'))
    return found


def _decide(policy, moment, context, validation):
    evaluated = _evaluations(policy, context, 1 << _week_minute(moment))
    matched = [pair for pair in evaluated if pair[0].matched]
    winner = next(evaluation for evaluation, _ in matched if evaluation.scene_id is not None)
    envelope, bound_sources, actions = _envelope(policy, context, matched)
    findings = (*validation.findings, *_leaks(matched, winner, envelope))
    return DecisionTrace(
        policy.name, moment.isoformat(), DAYS[moment.weekday()], _clock(moment), context, winner.scene_id,
        winner.rule_id, winner.priority_tier, envelope, actions, _worst(findings), findings,
        tuple(dataclasses.replace(item, won=item is winner) for item, _ in evaluated), bound_sources)


def _context(context):
    if context is None:
        return ContextSignals()
    if isinstance(context, dict):
        return ContextSignals.from_dict(context, 'context')
    if not isinstance(context, ContextSignals):
        raise SceneSchedulerError('context: must be a ContextSignals')
    return context


def evaluate_policy(policy, at=None, context=None):
    """Decide one moment and return a DecisionTrace. Changes nothing.

    ``at`` is an ISO 8601 text or a datetime; the default is now. The verdict includes that of ``validate_policy``.
    """
    _checked_policy(policy)
    return _decide(policy, _moment(at, policy), _context(context), validate_policy(policy))


# ---- simulation ----------------------------------------------------------------------------------
def _busiest_hour(offsets):
    """(the most transitions within an hour, the offset at which that hour starts)"""
    best, first = (0, 0), 0
    for last, offset in enumerate(offsets):
        while offset - offsets[first] >= FLAP_WINDOW_MIN:
            first += 1
        best = max(best, (last - first + 1, -offsets[first]))
    return best[0], -best[1]


def _state(trace):
    return trace.winning_scene_id, trace.winning_rule_id, trace.winning_tier, trace.safety_envelope, trace.actions


def simulate_schedule(policy, span='24h', start_at=None, context=None):
    """Walk through 24h or 7d and return a SimulationReport. Changes nothing.

    Every minute at which a window opens or closes is evaluated, so no change is missed. ``start_at`` defaults to
    Monday 2026-01-05 00:00. The context stays the same all the time: the session and the idle time do not grow.
    """
    _checked_policy(policy)
    _choice(span, 'span', SPANS)
    context, validation = _context(context), validate_policy(policy)
    start = _moment(REFERENCE_START if start_at is None else start_at, policy).replace(second=0, microsecond=0)
    total, origin = SPANS[span], _week_minute(start)
    minutes = {(minute - origin) % WEEK_MINUTES for item in (*policy.quiet_hours, *policy.rules)
               for minute in _boundaries(_covers(item))}

    states, findings = [], list(validation.findings)
    for offset in sorted({0} | {minute for minute in minutes if minute < total}):
        trace = _decide(policy, start + datetime.timedelta(minutes=offset), context, validation)
        findings += [item for item in trace.findings if item not in findings]
        if not states or _state(states[-1][1]) != _state(trace):
            states.append((offset, trace))
    ends = [offset for offset, _ in states[1:]] + [total]
    segments = tuple(Segment(trace.at, trace.day, trace.hhmm, offset, end - offset, *_state(trace))
                     for (offset, trace), end in zip(states, ends))
    transitions = tuple(Transition(new.start_at, new.day, new.start_hhmm, new.offset_min, old.scene_id, new.scene_id,
                                   old.rule_id, new.rule_id) for old, new in zip(segments, segments[1:]))

    gaps = tuple({'start_at': item.start_at, 'day': item.day, 'start_hhmm': item.start_hhmm,
                  'offset_min': item.offset_min, 'duration_min': item.duration_min}
                 for item in segments if item.rule_id == POLICY_DEFAULT)
    fallback = sum(gap['duration_min'] for gap in gaps)
    if gaps:
        findings.append(Finding('COVERAGE_GAPS', 'PASS', POLICY_DEFAULT,
                                f'Only the default scene {policy.default_scene_id} applies for {fallback} of {total} '
                                f'min, in {len(gaps)} parts. This is for information.'))
    most, first = _busiest_hour([item.offset_min for item in transitions])
    if most > FLAP_LIMIT:
        begin = start + datetime.timedelta(minutes=first)
        findings.append(Finding('FLAPPING', 'WARN', 'schedule', f'{most} transitions within an hour from '
                                f'{DAYS[begin.weekday()]} {_clock(begin)}; more than {FLAP_LIMIT} are too many.',
                                'Join or remove short windows.'))
    short = [now for before, now, after in zip(segments, segments[1:], segments[2:])
             if now.duration_min < MIN_DWELL_MIN and before.scene_id == after.scene_id != now.scene_id]
    if short:
        findings.append(Finding('RAPID_ALTERNATION', 'WARN', short[0].rule_id,
                                f'{short[0].rule_id}: interrupts another scene for only {short[0].duration_min} min on '
                                f'{short[0].day} at {short[0].start_hhmm}.', 'Lengthen or remove this window.'))
    scenes = {}
    for item in segments:
        scenes[item.scene_id] = scenes.get(item.scene_id, 0) + item.duration_min
    limiters = [item.safety_envelope.effective_limiter_dbfs for item in segments]
    summary = {'total_min': total, 'segment_count': len(segments), 'transition_count': len(transitions),
               'max_transitions_per_hour': most, 'scene_minutes': dict(sorted(scenes.items())),
               'quiet_hours_min': sum(item.duration_min for item in segments if 'QUIET_HOURS_ACTIVE' in item.actions),
               'fallback_min': fallback, 'strictest_limiter_dbfs': min(limiters), 'loosest_limiter_dbfs': max(limiters),
               'deepest_bass_cut_db': min(item.safety_envelope.effective_bass_cut_db for item in segments)}
    findings.sort(key=lambda item: -SEVERITIES.index(item.severity))
    return SimulationReport(policy.name, span, start.isoformat(), context, segments, transitions, gaps, summary,
                            tuple(findings))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _assert_patch(patch):
    """Refuse a patch that boosts, has no safe limiter at its end, or holds a filter that is not known here."""
    if not isinstance(patch, dict) or set(patch) != {'metadata', 'filters', 'pipeline'} \
            or not isinstance(patch['metadata'], dict) or not isinstance(patch['filters'], dict):
        raise SceneSchedulerError('patch: must have exactly metadata, filters and pipeline')
    assert_cut_only(patch)
    limiters = set()
    for name, item in patch['filters'].items():
        parameters = item.get('parameters') if isinstance(item, dict) else None
        if type(name) is not str or not PLAIN_YAML.fullmatch(name) or not isinstance(parameters, dict):
            raise SceneSchedulerError('patch: a filter needs a plain name and parameters')
        kind = item.get('type')
        if type(kind) is not str or kind not in PATCH_FILTERS or kind == 'Biquad' \
                and parameters.get('type') != 'Lowshelf':
            raise SceneSchedulerError(f'patch.{name}: only Lowshelf, Gain and Limiter filters are allowed')
        if set(item) != {'type', 'parameters'} or set(parameters) != PATCH_FILTERS[kind]:
            raise SceneSchedulerError(f"patch.{name}: must have exactly {', '.join(sorted(PATCH_FILTERS[kind]))}")
        if kind == 'Limiter':
            _number(parameters['clip_limit'], f'patch.{name}.clip_limit', (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS))
            limiters.add(name)
        else:
            _number(parameters['gain'], f'patch.{name}.gain', (-MAX_NUMBER, 0))
        if kind == 'Biquad':
            _number(parameters['freq'], f'patch.{name}.freq', SHELF_HZ)
            _number(parameters['q'], f'patch.{name}.q', (0.1, SHELF_Q))         # a higher Q boosts beside the shelf
        for key in {'inverted', 'mute', 'soft_clip'} & set(parameters):
            _boolean(parameters[key], f'patch.{name}.{key}')
    steps = patch['pipeline']
    if not isinstance(steps, list) or not steps or not all(
            isinstance(step, dict) and set(step) == {'type', 'channels', 'names'} and step['type'] == 'Filter'
            and isinstance(step['channels'], list) and step['channels']
            and all(type(channel) is int and channel >= 0 for channel in step['channels'])
            and isinstance(step['names'], list) and step['names']
            and set(map(str, step['names'])) <= set(patch['filters']) and step['names'][-1] in limiters
            for step in steps):
        raise SceneSchedulerError('patch: every pipeline step must be a Filter for some channels, and end with the '
                                  'limiter')


def build_camilladsp_override_patch(trace, channels=(0, 1)):
    """The limits of a decision as a dict: ``filters`` and ``pipeline`` for CamillaDSP, and ``metadata``.

    The pipeline is a cut-only Lowshelf, a muting Gain if the decision mutes, and the limiter. CamillaDSP has no field
    for a volume ceiling, so that is only in the metadata; it is 0 if and only if the decision mutes.
    """
    if not isinstance(trace, DecisionTrace):
        raise SceneSchedulerError('trace: must be a DecisionTrace')
    if not isinstance(channels, (list, tuple)) or not channels:
        raise SceneSchedulerError('channels: must be a list with at least one channel')
    envelope = trace.safety_envelope
    filters = {'scene_bass_trim': {'type': 'Biquad', 'parameters': {
        'type': 'Lowshelf', 'freq': envelope.bass_shelf_hz, 'q': SHELF_Q, 'gain': envelope.effective_bass_cut_db}}}
    if envelope.muted:
        filters['scene_mute'] = {'type': 'Gain', 'parameters': {'gain': 0.0, 'inverted': False, 'mute': True}}
    filters['scene_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': envelope.effective_limiter_dbfs, 'soft_clip': False}}
    patch = {'metadata': {'policy': trace.policy_name, 'at': trace.at, 'verdict': trace.verdict,
                          'scene_id': trace.winning_scene_id, 'rule_id': trace.winning_rule_id,
                          'volume_ceiling_pct': 0 if envelope.muted else envelope.effective_max_volume_pct,
                          'mute': envelope.muted, 'playback_allowed': envelope.playback_allowed,
                          'remaining_play_cap_min': envelope.remaining_play_cap_min, 'actions': list(trace.actions)},
             'filters': filters,
             'pipeline': [{'type': 'Filter', 'channels': [_whole(item, 'channels', (0, 255)) for item in channels],
                           'names': list(filters)}]}
    _assert_patch(patch)
    return patch


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if value is None:
        return 'null'
    if type(value) is float:                    # never as 1e-05, which some YAML readers take for a text
        text = format(Decimal(repr(value)), 'f')
        return text if '.' in text else text + '.0'
    if type(value) is int:
        return str(value)
    if type(value) is not str:
        raise SceneSchedulerError(f'patch: a {type(value).__name__} cannot be written')
    plain = PLAIN_YAML.fullmatch(value) and value.lower() not in YAML_WORDS
    return value if plain else json.dumps(value)


def _yaml_lines(value, indent=0):
    """The lines of a dict. The depth is limited by ``assert_cut_only`` before."""
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{_scalar(key)}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, (list, tuple)) and any(isinstance(part, dict) for part in item):
            yield f'{pad}{_scalar(key)}:'
            for part in item:
                lines = list(_yaml_lines(part, indent + 4))
                yield f'{pad}  - {lines[0].lstrip()}'
                yield from lines[1:]
        elif isinstance(item, (list, tuple)):
            yield f"{pad}{_scalar(key)}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f'{pad}{_scalar(key)}: {_scalar(item)}'


def format_camilladsp_yaml(patch):
    """A checked patch as YAML. The metadata are comments, because CamillaDSP refuses fields that it does not know."""
    _assert_patch(patch)
    lines = ['# Scene schedule override: cut-only, not applied. Merge it as the last steps of the output channels.']
    lines += [f'# {line}' for line in _yaml_lines(patch['metadata'])]
    lines += _yaml_lines({key: patch[key] for key in ('filters', 'pipeline')})
    return '\n'.join(lines) + '\n'


# ---- policy files --------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deeply nested JSON before the parser, which is recursive, sees it."""
    depth, quoted, escaped = 0, False, False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == '\\':
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in '[{':
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise SceneSchedulerError(f'policy: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_large')
        elif character in ']}':
            depth -= 1


def _pairs(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise SceneSchedulerError('policy: a field is given twice', 'invalid_json')
    return found


def _constant(name):
    raise SceneSchedulerError(f'policy: {name} is not a finite number', 'invalid_json')


def _read_file(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise SceneSchedulerError('policy: is not a regular file', 'file_unreadable')
            return stream.read(MAX_POLICY_BYTES + 1)
    except (OSError, ValueError) as error:      # a ValueError for a NUL in the path
        if isinstance(error, SceneSchedulerError):
            raise
        reason = getattr(error, 'strerror', None) or 'the path is not valid'
        raise SceneSchedulerError(f'policy: cannot be read: {reason}', 'file_unreadable') from None


def load_policy_json(path_or_text):
    """The policy in a file, or in a text that starts with a bracket. Raises SceneSchedulerError if there is none."""
    if isinstance(path_or_text, str) and path_or_text.lstrip()[:1] in ('{', '['):
        data = path_or_text.encode('utf-8', 'surrogatepass')
    elif isinstance(path_or_text, (str, os.PathLike)):
        data = _read_file(path_or_text)
    else:
        raise SceneSchedulerError('policy: must be a path or a JSON text')
    if len(data) > MAX_POLICY_BYTES:
        raise SceneSchedulerError(f'policy: is larger than {MAX_POLICY_BYTES} bytes', 'too_large')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        found = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except SceneSchedulerError:
        raise
    except (ValueError, RecursionError):
        raise SceneSchedulerError('policy: is not valid JSON', 'invalid_json') from None
    return SchedulePolicy.from_dict(found)


def save_policy_json(policy, path):
    """Write a policy to a private file (mode 0600), replaced as a whole. Only a regular file is replaced."""
    text = json.dumps(_checked_policy(policy).to_dict(), indent=2, allow_nan=False) + '\n'
    temporary = None
    try:
        path = Path(path)
        if path.is_symlink() or path.exists() and not path.is_file():
            raise SceneSchedulerError('save: the target is not a regular file', 'file_unwritable')
        handle, temporary = tempfile.mkstemp(prefix='.policy-', suffix='.tmp', dir=path.parent)
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError) as error:
        if isinstance(error, SceneSchedulerError):
            raise
        reason = getattr(error, 'strerror', None) or 'the path is not valid'
        raise SceneSchedulerError(f'save: cannot be written: {reason}', 'file_unwritable') from None
    finally:
        if temporary is not None:
            os.unlink(temporary)


# ---- presets -------------------------------------------------------------------------------------
def _scheduled(identifier, name, scene_id, start, end, days=None, **more):
    return SceneRule(identifier, name, more.pop('priority_tier', 'scheduled_scene'), scene_id, start_hhmm=start,
                     end_hhmm=end, days=days, **more)


_PRESETS = (
    SchedulePolicy(
        name='suburban-quiet-hours', description='quiet from 21:00 to 07:00, work music on weekdays, weekend party',
        default_limiter_dbfs=-1.5, auto_idle_mute_min=30, door_open_bass_cut_db=-4.0, door_open_limiter_dbfs=-3.0,
        quiet_hours=(QuietHoursWindow('night', '21:00', '07:00', 'daily', -6.0, -6.0, 35),),
        rules=(_scheduled('weekday-workshop', 'Weekday workshop', 'background_ambient', '08:00', '18:00', 'weekday',
                          max_volume_pct=50),
               _scheduled('weekday-evening', 'Weekday evening', 'reference', '18:00', '21:00', 'weekday',
                          max_volume_pct=60),
               _scheduled('weekend-party', 'Weekend party', 'garage_party', '13:00', '20:00', 'weekend',
                          limiter_dbfs=-2.0))),
    SchedulePolicy(
        name='weekend-shop-door-guard', description='weekend work with an open door: less bass and a tighter limiter',
        default_limiter_dbfs=-2.0, auto_idle_mute_min=45, door_open_bass_cut_db=-6.0, door_open_limiter_dbfs=-5.0,
        quiet_hours=(QuietHoursWindow('night', '21:00', '08:00', 'daily', -8.0, -8.0, 30),),
        rules=(_scheduled('weekend-wrenching', 'Weekend wrenching', 'garage_party', '09:00', '19:00', 'weekend',
                          max_volume_pct=80),
               SceneRule('door-open-ambient', 'Door open', 'door_open_spill', 'background_ambient',
                         require_door_open=True, limiter_dbfs=-5.0, bass_cut_db=-6.0, bass_shelf_hz=120.0,
                         max_volume_pct=45))),
    SchedulePolicy(
        name='late-night-wrenching', description='speech and quiet music late at night, never above -6 dBFS',
        default_scene_id='speech_podcast', default_limiter_dbfs=-6.0, default_max_volume_pct=45, play_cap_min=180,
        auto_idle_mute_min=20, door_open_bass_cut_db=-9.0, door_open_limiter_dbfs=-9.0,
        quiet_hours=(QuietHoursWindow('deep-night', '23:00', '06:00', 'daily', -6.0, -8.0, 25),),
        rules=(_scheduled('evening-ambient', 'Evening ambient', 'background_ambient', '19:00', '23:00',
                          max_volume_pct=40, bass_cut_db=-3.0),)),
    SchedulePolicy(
        name='multi-zone-auto-idle', description='garage and patio, a scene for each source, muted after 15 idle min',
        default_scene_id='background_ambient', default_limiter_dbfs=-2.0, auto_idle_mute_min=15,
        door_open_bass_cut_db=-5.0, door_open_limiter_dbfs=-4.0,
        quiet_hours=(QuietHoursWindow('night', '22:00', '07:00', 'daily', -7.0, -6.0, 30),),
        rules=(_scheduled('garage-vinyl', 'Garage turntable', 'reference', '09:00', '22:00', sources=('line_in',)),
               _scheduled('garage-tv', 'Garage television', 'speech_podcast', '07:00', '22:00', sources=('optical',),
                          max_volume_pct=60),
               _scheduled('patio-stream', 'Patio streaming', 'background_ambient', '10:00', '21:00',
                          sources=('spotify', 'airplay', 'music_assistant'), max_volume_pct=50),
               _scheduled('patio-bluetooth', 'Patio guests', 'background_ambient', '10:00', '21:00',
                          sources=('bluetooth',), max_volume_pct=40, play_cap_min=120, auto_idle_mute_min=10))),
    SchedulePolicy(
        name='daytime-reference-calibration', description='flat sound for calibration by day, a strict end at night',
        default_scene_id='background_ambient', default_limiter_dbfs=-3.0, default_max_volume_pct=60, play_cap_min=120,
        auto_idle_mute_min=30, door_open_bass_cut_db=-3.0, door_open_limiter_dbfs=-6.0,
        quiet_hours=(QuietHoursWindow('night-cutoff', '20:00', '08:00', 'daily', -10.0, -10.0, 20),),
        rules=(_scheduled('calibration', 'Calibration', 'reference', '10:00', '16:00', 'weekday',
                          require_door_open=False, max_ambient_db=55.0, limiter_dbfs=-6.0),)),
    SchedulePolicy(
        name='tight-suburban-warn', description='a party that runs into the quiet hours, no limits for an open door',
        default_limiter_dbfs=-0.5, default_max_volume_pct=90, auto_idle_mute_min=60,
        quiet_hours=(QuietHoursWindow('night', '21:30', '06:30', 'daily', -4.0, -3.0, 45),),
        rules=(_scheduled('long-party', 'Long party', 'garage_party', '12:00', '22:00', 'weekend', max_volume_pct=90),
               _scheduled('weekend-reference', 'Weekend listening', 'reference', '11:00', '13:00', 'weekend'))),
    SchedulePolicy(
        name='fail-quiet-hours-bypass', description='wrong on purpose: a party above the quiet hours, and a bass boost',
        default_limiter_dbfs=-1.0, door_open_bass_cut_db=-3.0,
        quiet_hours=(QuietHoursWindow('night', '21:00', '07:00', 'daily', -6.0, -6.0, 35),),
        rules=(_scheduled('party-override', 'Party above all', 'garage_party', '20:00', '02:00', ('fri', 'sat'),
                          priority_tier='emergency_override', priority=1, limiter_dbfs=0.0, bass_cut_db=3.0,
                          max_volume_pct=100),)),
    SchedulePolicy(
        name='fail-play-cap-exceeded', description='wrong on purpose: 6 hours without a stop and a limiter at 0 dBFS',
        default_limiter_dbfs=0.0, play_cap_min=360, door_open_bass_cut_db=-3.0,
        quiet_hours=(QuietHoursWindow('night', '22:00', '07:00', 'daily', -6.0, -4.0, 40),),
        rules=(_scheduled('marathon', 'Marathon', 'background_ambient', '10:00', '22:00', 'weekend',
                          play_cap_min=300),)),
)
PRESETS = {policy.name: policy for policy in _PRESETS}


def get_preset(name):
    """The policy of a preset."""
    return PRESETS[_choice(name, 'preset', PRESETS)]


def list_presets():
    """The JSON form of all preset policies by name."""
    return {name: policy.to_dict() for name, policy in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f'  {validate_policy(policy).verdict}  {name:<31} {policy.description}'
                                    for name, policy in PRESETS.items())])


def _findings_text(findings):
    lines = ['Checks:']
    for item in findings:
        lines.append(f'  [{item.severity}] {item.code}: {item.message}')
        if item.remediation:
            lines.append(f'         {item.remediation}')
    return lines


def _limits_text(envelope):
    idle = envelope.effective_auto_idle_mute_min
    return (f'limiter {envelope.effective_limiter_dbfs:g} dBFS, bass {envelope.effective_bass_cut_db:g} dB, volume at '
            f'most {envelope.effective_max_volume_pct} %, play cap {envelope.effective_play_cap_min} min, idle mute '
            + ('off' if idle is None else f'{idle} min'))


def _trace_text(trace):
    envelope = trace.safety_envelope
    lines = [f'Scene schedule: {trace.verdict} ({trace.policy_name})',
             f'  At         {trace.day} {trace.at}',
             f'  Scene      {trace.winning_scene_id}, from {trace.winning_rule_id} ({trace.winning_tier})',
             f'  Limits     {_limits_text(envelope)}',
             f'  Remaining  {envelope.remaining_play_cap_min:g} min of play time'
             + ('' if envelope.playback_allowed else '; playback has to stop') + ('; muted' if envelope.muted else ''),
             f"  Actions    {', '.join(trace.actions) or 'none'}", 'Set by:']
    lines += [f"  {name:<15} {', '.join(names) or 'nothing'}" for name, names in trace.bound_sources.items()]
    lines.append('Rules, in the order in which they win:')
    lines += [f"  {'*' if item.won else '+' if item.matched else '-'} {item.rule_id} ({item.priority_tier}): "
              f'{item.reason}' for item in trace.rule_evaluations]
    return '\n'.join([*lines, *_findings_text(trace.findings), SAFETY_NOTE])


def _simulation_text(report):
    summary = report.summary
    lines = [f'Scene schedule simulation: {report.verdict} ({report.policy_name})',
             f'  {report.span} from {report.start_at}: {summary["transition_count"]} transitions, quiet hours '
             f'{summary["quiet_hours_min"]} min, only the default {summary["fallback_min"]} min', 'Timeline:']
    lines += [f'  {item.day} {item.start_hhmm}  {item.duration_min:>5} min  {item.scene_id} ({item.rule_id}): '
              f'{_limits_text(item.safety_envelope)}' for item in report.segments]
    return '\n'.join([*lines, *_findings_text(report.findings), SAFETY_NOTE])


def _emit(text, file=None):
    """Print a text. If the reader, like head, has stopped, that is no error, and the exit status still counts."""
    stream = sys.stdout if file is None else file
    try:
        try:
            print(text, file=file, flush=True)  # does nothing if sys.stdout is None, as with a closed stdout
        except UnicodeEncodeError:              # a name that the terminal cannot show; nothing was printed yet
            print(text.encode(stream.encoding, 'backslashreplace').decode(stream.encoding), file=file, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)  # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", sys.stderr)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.scene_scheduler', allow_abbrev=False,
        description='Decide which listening scene and limits a schedule gives, and explain it. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--policy', metavar='PATH', help='a policy file in JSON')
    which.add_argument('--all', action='store_true', help='evaluate every preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    parser.add_argument('--save-policy', metavar='PATH', help='also write the policy to this file')
    parser.add_argument('--at', metavar='ISO_TIMESTAMP',
                        help='such as 2026-07-11T22:30:00 (default: now; a simulation starts on a Monday at 00:00)')
    parser.add_argument('--simulate', choices=tuple(SPANS), help='walk through a day or a week')
    parser.add_argument('--door-open', action='store_true', help='the garage door is open')
    parser.add_argument('--ambient-db', type=float, metavar='N', help='ambient noise')
    parser.add_argument('--source', default='any', metavar='NAME', help=', '.join(CANONICAL_SOURCES))
    parser.add_argument('--elapsed-min', type=float, default=0.0, metavar='N', help='length of the session until now')
    parser.add_argument('--idle-min', type=float, default=0.0, metavar='N', help='time without a signal until now')
    parser.add_argument('--emergency-override', action='store_true', help='choose the emergency scene')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print only the CamillaDSP snippet; with --json add it to the report')
    return parser


def _run(options):
    """(the text to print, the exit status)"""
    if options.save_policy is not None and (options.all or options.list_presets):
        raise SceneSchedulerError('--save-policy: needs --preset or --policy')
    if options.emit_yaml and (options.all or options.list_presets or options.simulate):
        raise SceneSchedulerError('--emit-yaml: is for one decision, not with --all, --list-presets or --simulate')
    if options.list_presets:
        return _dump(list_presets()) if options.json else _presets_text(), 0
    context = ContextSignals(options.door_open, options.ambient_db, options.source, options.elapsed_min,
                             options.idle_min, options.emergency_override)

    def judge(policy):
        if options.simulate:
            return simulate_schedule(policy, options.simulate, options.at, context)
        return evaluate_policy(policy, options.at, context)

    as_text = _simulation_text if options.simulate else _trace_text
    if options.all:
        reports = {name: judge(policy) for name, policy in PRESETS.items()}
        verdict = max((item.verdict for item in reports.values()), key=SEVERITIES.index)
        if options.json:
            text = _dump({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                          'live_sound_changed': False, 'ok': verdict != 'FAIL', 'verdict': verdict,
                          'reports': [item.to_dict() for item in reports.values()]})
        else:
            text = '\n\n'.join(map(as_text, reports.values())) + '\n\nSummary:\n' + '\n'.join(
                f'  {item.verdict}  {name}' for name, item in reports.items())
        return text, 1 if verdict == 'FAIL' else 0

    policy = load_policy_json(Path(options.policy)) if options.policy is not None else get_preset(options.preset)
    report = judge(policy)
    if options.save_policy is not None:         # last, so that wrong arguments write nothing
        save_policy_json(policy, options.save_policy)
    snippet = format_camilladsp_yaml(build_camilladsp_override_patch(report)) if options.emit_yaml else None
    if options.json:
        text = _dump({**report.to_dict(), **({'camilladsp_yaml': snippet} if snippet else {})})
    else:
        text = snippet.rstrip('\n') if snippet else as_text(report)
    return text, 0 if report.ok else 1


def main(argv=None):
    """Evaluate or simulate a schedule and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = _parser().parse_args(argv)
    try:
        text, status = _run(options)
    except SceneSchedulerError as error:
        if options.json:
            _emit(_dump(error_payload(error)))
        _emit(f"error: {' '.join(error.message.split())}", sys.stderr)
        return 2
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
