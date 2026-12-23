"""Quiet hours and one sleep timer: the rules, what applies at a given moment, and their private file (stdlib only).

This module only decides and keeps records; ``control_bridge`` applies the outcome. Nothing here can ask for
playback, a higher volume, or a change of the limiter, protection or a measurement level: a rule has no
field for them. Nothing runs in the background either: a decision is made when ``evaluate`` is called.

A file that cannot be read back exactly is reported and left alone, never overwritten.
"""
import copy
import json
import math
import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import private_records
from .capability_registry import PLAY_CAP_SECONDS, CapabilityError
from .dsp_snapshots import _refused_character
from .listening_scenes import MAX_NAME, SCENE_ID, VOLUME_CEILING

SCHEMA = 1
MAX_RULES = 32
MAX_REASON = 200
MAX_BYTES = 128 * 1024
MAX_TIMER_MINUTES = PLAY_CAP_SECONDS // 60
RULE_ID = '[a-z0-9][a-z0-9_-]{0,39}'
HHMM = '([01][0-9]|2[0-3]):[0-5][0-9]'
DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')  # the order of datetime.weekday()
ACTIONS = ('cap_and_scene', 'stop_playback')
TIMER_ACTIONS = ('pause', 'stop')
RULE_FIELDS = ('id', 'name', 'enabled', 'days', 'start_hhmm', 'end_hhmm', 'max_volume_pct', 'scene_id', 'action')
TIMER_FIELDS = ('duration_minutes', 'started_at', 'expires_at', 'action', 'reason')
EMPTY = {'schema': SCHEMA, 'rules': [], 'sleep_timer': None}


# ---- records ---------------------------------------------------------------------------------
def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _whole(value, low, high):
    return type(value) is int and low <= value <= high


def _text_problem(field, text, longest):
    if not isinstance(text, str) or not text.strip() or len(text) > longest:
        return [f'{field}: 1-{longest} characters, not blank']
    return [f'{field}: contains a control or invisible character'] if _refused_character(text) is not None else []


def problems(rule):
    """Why this is not a valid rule: a list of reasons, empty if it is one."""
    if not isinstance(rule, dict) or set(rule) != set(RULE_FIELDS):
        return ['a rule has exactly the fields ' + ', '.join(RULE_FIELDS)]
    found = []
    if not _matches(RULE_ID, rule['id']):
        found.append('id: 1-40 lower-case letters, digits, "_" or "-", starting with a letter or digit')
    found += _text_problem('name', rule['name'], MAX_NAME)
    if type(rule['enabled']) is not bool:
        found.append('enabled: true or false')
    days = rule['days']
    if not isinstance(days, list) or not days or days != [d for d in DAYS if d in days]:
        found.append('days: "all", or a list of ' + ', '.join(DAYS) + ' without duplicates')
    times = [rule['start_hhmm'], rule['end_hhmm']]
    for field, value in zip(('start_hhmm', 'end_hhmm'), times):
        if not _matches(HHMM, value):
            found.append(f'{field}: a time from 00:00 to 23:59 as HH:MM')
    if times[0] == times[1]:
        found.append('start_hhmm and end_hhmm are equal: the window would be empty')
    if rule['max_volume_pct'] is not None and not _whole(rule['max_volume_pct'], *VOLUME_CEILING):
        found.append(f'max_volume_pct: a whole number from {VOLUME_CEILING[0]} to {VOLUME_CEILING[1]}')
    if rule['scene_id'] is not None and not _matches(SCENE_ID, rule['scene_id']):
        found.append('scene_id: an id from scene_list')
    if rule['action'] not in ACTIONS:
        found.append('action: ' + ' or '.join(ACTIONS))
    return found


def _checked(found, what):
    if found:
        raise CapabilityError('invalid_schedule', f'The {what} is not allowed: ' + '; '.join(found),
                              ['Correct the named fields'], problems=found)


def create_rule(id, name, days, start_hhmm, end_hhmm, enabled=True, max_volume_pct=None, scene_id=None,
                action='cap_and_scene'):
    """A checked rule with its days in week order, or CapabilityError. Nothing is clamped.

    That the scene exists is for the caller to check; the scenes are not known here.
    """
    if days == 'all':
        days = list(DAYS)
    elif isinstance(days, list) and all(isinstance(d, str) and d in DAYS for d in days):
        days = sorted(days, key=DAYS.index)  # a duplicate stays, and is refused below
    rule = dict(zip(RULE_FIELDS, (id, name, enabled, days, start_hhmm, end_hhmm, max_volume_pct, scene_id, action)))
    _checked(problems(rule), 'rule')
    return rule


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def timer_problems(timer):
    if not isinstance(timer, dict) or set(timer) != set(TIMER_FIELDS):
        return ['a sleep timer has exactly the fields ' + ', '.join(TIMER_FIELDS)]
    found = []
    if not _whole(timer['duration_minutes'], 1, MAX_TIMER_MINUTES):
        found.append(f'duration_minutes: a whole number from 1 to {MAX_TIMER_MINUTES}')
    elif not (_number(timer['started_at']) and _number(timer['expires_at'])
              and timer['expires_at'] == timer['started_at'] + timer['duration_minutes'] * 60):
        found.append('expires_at: started_at plus the duration')
    if timer['action'] not in TIMER_ACTIONS:
        found.append('action: ' + ' or '.join(TIMER_ACTIONS))
    if timer['reason'] is not None:
        found += _text_problem('reason', timer['reason'], MAX_REASON)
    return found


def create_timer(started_at, duration_minutes, action='pause', reason=None):
    seconds = duration_minutes * 60 if type(duration_minutes) is int else 0
    timer = dict(zip(TIMER_FIELDS, (duration_minutes, started_at, started_at + seconds, action, reason)))
    _checked(timer_problems(timer), 'sleep timer')
    return timer


def public_timer(timer, now):
    """The timer with its state at ``now`` (seconds since the epoch), or None."""
    if timer is None:
        return None
    # A clock that was set back must not make the timer longer than it was.
    left = min(timer['duration_minutes'] * 60, max(0, timer['expires_at'] - now))
    return {**timer, 'active': left > 0, 'expired': left <= 0, 'remaining_seconds': round(left, 1)}


# ---- decision --------------------------------------------------------------------------------
def local_time(now, zone=None):
    """An aware datetime in ``zone`` (an IANA name; None: the zone of this host).

    ``now``: seconds since the epoch, or ISO 8601 text that includes a UTC offset.
    """
    if zone is not None:
        try:
            zone = ZoneInfo(zone)
        except (KeyError, ValueError, OSError):  # unknown, malformed, or a directory of the database
            raise CapabilityError('timezone_unknown', 'This host does not know that time zone',
                                  ['Use an IANA name such as Europe/Berlin, or leave timezone out']) from None
    try:
        moment = datetime.fromisoformat(now) if isinstance(now, str) else datetime.fromtimestamp(now, timezone.utc)
        if moment.utcoffset() is None:
            raise ValueError('no UTC offset')
        return moment.astimezone(zone)
    except (ValueError, OverflowError, OSError):
        raise CapabilityError('invalid_time', 'now must be an ISO 8601 date and time with a UTC offset',
                              ['Use a form such as 2026-01-05T22:30:00+01:00, or leave now out']) from None


def is_active(rule, moment):
    """Whether the rule applies at this local time. The start is included and the end is not.

    A window past midnight belongs to the day on which it starts. Only the wall clock counts, so a
    window is an hour shorter or longer in the night of a daylight saving change.
    """
    clock, start, end = f'{moment:%H:%M}', rule['start_hhmm'], rule['end_hhmm']
    today, yesterday = DAYS[moment.weekday()], DAYS[moment.weekday() - 1]
    if not rule['enabled']:
        return False
    if start < end:
        return today in rule['days'] and start <= clock < end
    return (today in rule['days'] and clock >= start) or (yesterday in rule['days'] and clock < end)


def evaluate(data, moment):
    """What the stored rules and the sleep timer ask for at ``moment`` (an aware local datetime).

    The lowest volume cap counts. A stop wins over a pause and over a scene. Of several scenes, the one of the
    first rule in the list counts.
    """
    active = [r for r in data['rules'] if is_active(r, moment)]
    timer = public_timer(data['sleep_timer'], moment.timestamp())
    expired = timer is not None and timer['expired']
    stopping = [r['id'] for r in active if r['action'] == 'stop_playback']
    playback = 'stop' if stopping else timer['action'] if expired else None
    capped = [r for r in active if r['max_volume_pct'] is not None]
    ceiling = min((r['max_volume_pct'] for r in capped), default=None)
    scenes = [r for r in active if r['scene_id'] is not None]
    return {'active_rules': copy.deepcopy(active), 'sleep_timer': timer, 'playback_action': playback,
            'playback_sources': stopping + ['sleep_timer'] * expired,
            'volume_ceiling_pct': ceiling, 'volume_sources': [r['id'] for r in capped if r['max_volume_pct'] == ceiling],
            'scene_id': scenes[0]['scene_id'] if scenes else None, 'scene_sources': [r['id'] for r in scenes[:1]],
            'scenes_not_used': sorted({r['scene_id'] for r in scenes} - {r['scene_id'] for r in scenes[:1]})}


# ---- storage ---------------------------------------------------------------------------------
def _usable(data):
    if not isinstance(data, dict) or set(data) != set(EMPTY) or data['schema'] != SCHEMA:
        return False
    rules, timer = data['rules'], data['sleep_timer']
    return (isinstance(rules, list) and len(rules) <= MAX_RULES and not any(map(problems, rules))
            and len({r['id'] for r in rules}) == len(rules) and (timer is None or not timer_problems(timer)))


class ScheduleStore:
    """``{'schema', 'rules', 'sleep_timer'}`` in one private file, replaced as a whole."""

    def __init__(self, path):
        self.path, self.lock = Path(path), threading.Lock()

    @contextmanager
    def _directory(self):
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            private_records.check(os.fstat(fd), True)
            yield fd
        finally:
            os.close(fd)

    def _read(self):
        """Only an absent file (or directory) counts as empty."""
        try:
            try:
                with self._directory() as fd:
                    data = private_records.read(fd, self.path.name, MAX_BYTES)
            except FileNotFoundError:
                return copy.deepcopy(EMPTY)
            if not _usable(data):
                raise ValueError('Schedule file invalid')
            return data
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise CapabilityError('schedules_unreadable', 'The schedule file cannot be read; it was left as it is',
                                  [f'The owner checks {self.path.name} in the dashboard state directory: a private '
                                   'file (mode 600) with valid content, in a private directory (mode 700). Move a '
                                   'damaged file away to start again']) from None

    def _write(self, data):
        try:
            encoded = json.dumps(data, allow_nan=False).encode()
            if not _usable(data) or len(encoded) > MAX_BYTES:  # it would make the whole file unreadable
                raise ValueError('Schedule file invalid')
            with self._directory() as fd:
                private_records.write(fd, self.path.name, encoded)  # temporary file, fsync, rename; mode 0600
        except (OSError, ValueError, TypeError):
            raise CapabilityError('schedules_not_saved', 'The schedule file could not be written; it was left as it is',
                                  ['Check the free space and permissions of the dashboard state directory']) from None

    def read(self):
        with self.lock:
            return self._read()

    def save(self, rule):
        """Create or replace a rule. True if it is new."""
        with self.lock:
            data = self._read()
            index = next((i for i, r in enumerate(data['rules']) if r['id'] == rule['id']), None)
            if index is not None:
                data['rules'][index] = rule
            elif len(data['rules']) >= MAX_RULES:
                raise CapabilityError('schedule_limit', 'The schedule store is full; nothing is deleted automatically',
                                      ['Delete a rule that is no longer needed with schedule_delete'], maximum=MAX_RULES)
            else:
                data['rules'].append(rule)
            self._write(data)
            return index is None

    def delete(self, identifier):
        with self.lock:
            data = self._read()
            rule = next((r for r in data['rules'] if r['id'] == identifier), None)
            if rule is None:
                raise CapabilityError('schedule_not_found', 'No such rule', ['Use an id from schedule_list'])
            data['rules'].remove(rule)
            self._write(data)
            return rule

    def set_timer(self, timer):
        """Replace the sleep timer, or remove it with None. Returns the previous one."""
        with self.lock:
            data = self._read()
            previous = data['sleep_timer']
            if timer != previous:
                self._write({**data, 'sleep_timer': timer})
            return previous

    def finish_timer(self, timer):
        """Remove this timer. One that was set in the meantime stays."""
        with self.lock:
            data = self._read()
            if data['sleep_timer'] == timer:
                self._write({**data, 'sleep_timer': None})
