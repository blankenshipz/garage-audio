"""Inventory of audio systems, a dry-run planner for profile bundles, and a rollout log (stdlib only).

``FleetStore`` keeps the targets and the log in one private JSON file of the state directory.
``plan_bundle_sync`` tells for each target whether a bundle suits it. Nothing here contacts a target,
opens a socket, plays sound or imports a bundle: a person or an agent does that on the target itself
and then records the outcome with ``record_sync_event``.

FleetProfileError is a refused argument or a damaged file, which is never overwritten. OSError is
storage that cannot be used, a link or a file that others may read included.
"""
from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from . import acoustic_history, audio_config, private_records, profile_bundles

VERSION = 1
FILENAME, LOCK_FILENAME = 'fleet-profiles.json', 'fleet-profiles.lock'
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TARGETS, DEFAULT_MAX_EVENTS, MAX_EVENTS_LIMIT = 32, 128, 1024
DEFAULT_HISTORY_LIMIT = 50
READ_ATTEMPTS = 20
MAX_NAME_CHARS, MAX_NOTES_CHARS, MAX_TAGS, MAX_TAG_CHARS = 120, 2000, 16, 40

TOPOLOGIES = ('2.0', '2.1', 'biamp', 'sub_only', 'custom')
WITH_SUBWOOFER = frozenset({'2.1', 'sub_only'})  # the default of has_subwoofer
DRIFT_STATUSES = ('nominal', 'drift_detected', 'unknown')
SYNC_STATUSES = ('applied', 'failed', 'skipped', 'rolled_back')
SYNC_MODES = profile_bundles.MODES
VERDICTS = ('compatible', 'needs_review', 'incompatible')
TWEETER_FLOOR_HZ = (float(audio_config.TWEETER_HIGHPASS_MIN_HZ), 20000.0)

TARGET_ID_PATTERN = '[a-z0-9][a-z0-9_-]{0,63}'
DIGEST_PATTERN = '[a-f0-9]{64}'
BACKUP_ID_PATTERN = profile_bundles.BACKUP_ID.pattern
_TIMESTAMP = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ')
_EVENT_ID = re.compile('[a-f0-9]{32}')
# What a caller may set, with the default of a new target. None stands for "required" or "derived" below.
_DEFAULTS = {'target_id': None, 'name': None, 'topology': None, 'has_subwoofer': None, 'tweeter_hpf_floor_hz': None,
             'tags': [], 'notes': '', 'current_bundle_digest': None, 'last_drift_status': None}
TARGET_FIELDS = tuple(_DEFAULTS)
_EVENT_FIELDS = {'event_id', 'recorded_at', 'target_id', 'bundle_digest', 'bundle_name', 'backup_id', 'mode',
                 'status', 'notes'}


class FleetProfileError(ValueError):
    """A refused argument or a damaged file. The message never repeats the refused value."""


class TargetNotFound(FleetProfileError):
    """No target has the requested id."""


# ---- validation --------------------------------------------------------------------------------
def _refuse_private(value: str, name: str) -> None:
    """These records describe systems, so they must not say how to reach one or hold its secrets."""
    found = {label for label, _, _ in profile_bundles._host_values(value)}
    if not found and acoustic_history.redact_text(value) != value:
        found = {'credential'}
    if found:
        raise FleetProfileError(f'{name} contains a host-specific or secret value ({", ".join(sorted(found))}); '
                                'use a neutral description')


def _text(value: Any, name: str, low: int, high: int, *, multiline: bool = False) -> str:
    if not isinstance(value, str):
        raise FleetProfileError(f'{name} must be a string')
    # Invisible characters go first, so that they cannot hide an address from the check.
    value = ''.join(c for c in value if c in '\n\t\r' or unicodedata.category(c) not in ('Cc', 'Cf', 'Cs'))
    value = value.replace('\r\n', '\n').replace('\r', '\n').strip() if multiline else ' '.join(value.split())
    if not low <= len(value) <= high:
        raise FleetProfileError(f'{name} must have {low} to {high} characters')
    _refuse_private(value, name)
    return value


def _tag(value: Any) -> str:
    return _text(value, 'each tag', 1, MAX_TAG_CHARS).lower()


def _tags(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)) or len(value) > MAX_TAGS:
        raise FleetProfileError(f'tags must be a list of at most {MAX_TAGS} strings')
    return list(dict.fromkeys(map(_tag, value)))


def _target_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(TARGET_ID_PATTERN, value):
        raise FleetProfileError('target_id must have 1 to 64 lower-case letters, digits, "_" or "-", '
                                'and start with a letter or digit')
    _refuse_private(value, 'target_id')
    return value


def _choice(value: Any, name: str, choices: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in choices:
        raise FleetProfileError(f'{name} must be one of {", ".join(choices)}')
    return value


def _digest(value: Any, name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(DIGEST_PATTERN, value):
        raise FleetProfileError(f'{name} must be a SHA-256 digest of 64 lower-case hexadecimal characters')
    return value


def _count(value: Any, name: str, high: int) -> int:
    if type(value) is not int or not 1 <= value <= high:
        raise FleetProfileError(f'{name} must be a whole number from 1 to {high}')
    return value


def _floor(value: Any) -> float | None:
    if value is None:
        return None
    low, high = TWEETER_FLOOR_HZ
    if type(value) not in (int, float) or not low <= value <= high:  # also refuses NaN
        raise FleetProfileError(f'tweeter_hpf_floor_hz must be null or a number from {low:g} to {high:g}')
    return float(value)


def _clean_target(target: dict[str, Any]) -> dict[str, Any]:
    """A checked copy of the fields of TARGET_FIELDS."""
    if type(target['has_subwoofer']) is not bool:
        raise FleetProfileError('has_subwoofer must be true or false')
    current, drift = target['current_bundle_digest'], target['last_drift_status']
    return {
        'target_id': _target_id(target['target_id']),
        'name': _text(target['name'], 'name', 1, MAX_NAME_CHARS),
        'topology': _choice(target['topology'], 'topology', TOPOLOGIES),
        'has_subwoofer': target['has_subwoofer'],
        'tweeter_hpf_floor_hz': _floor(target['tweeter_hpf_floor_hz']),
        'tags': _tags(target['tags']),
        'notes': _text(target['notes'], 'notes', 0, MAX_NOTES_CHARS, multiline=True),
        'current_bundle_digest': None if current is None else _digest(current, 'current_bundle_digest'),
        'last_drift_status': None if drift is None else _choice(drift, 'last_drift_status', DRIFT_STATUSES)}


def _clean_event(event: dict[str, Any]) -> dict[str, Any]:
    """A checked copy of an entry of the log without its id and time."""
    backup, name = event['backup_id'], event['bundle_name']
    if backup is not None and (not isinstance(backup, str) or not re.fullmatch(BACKUP_ID_PATTERN, backup)):
        raise FleetProfileError('backup_id must be null or the backup id that a bundle import returned')
    return {
        'target_id': _target_id(event['target_id']),
        'bundle_digest': _digest(event['bundle_digest'], 'bundle_digest'),
        'bundle_name': None if name is None else _text(name, 'bundle_name', 1, profile_bundles.MAX_NAME),
        'backup_id': backup,
        'mode': _choice(event['mode'], 'mode', SYNC_MODES),
        'status': _choice(event['status'], 'status', SYNC_STATUSES),
        'notes': _text(event['notes'], 'notes', 0, MAX_NOTES_CHARS, multiline=True)}


def _check_document(document: Any) -> dict[str, Any]:
    """The document, or FleetProfileError when this module could not have written it."""
    def require(condition: bool) -> None:
        if not condition:
            raise FleetProfileError('The fleet registry has an invalid structure; it was left as it is')

    def is_time(value: Any) -> bool:
        return isinstance(value, str) and bool(_TIMESTAMP.fullmatch(value))

    require(isinstance(document, dict) and set(document) == {'version', 'targets', 'events'})
    require(type(document['version']) is int and document['version'] == VERSION)
    targets, events = document['targets'], document['events']
    require(isinstance(targets, list) and len(targets) <= MAX_TARGETS)
    require(isinstance(events, list) and len(events) <= MAX_EVENTS_LIMIT)
    for target in targets:
        require(isinstance(target, dict) and set(target) == {*TARGET_FIELDS, 'updated_at'})
        require(is_time(target['updated_at']))
    for event in events:
        require(isinstance(event, dict) and set(event) == _EVENT_FIELDS and is_time(event['recorded_at']))
        require(isinstance(event['event_id'], str) and bool(_EVENT_ID.fullmatch(event['event_id'])))
    try:
        valid = (all(_clean_target(t) == {k: t[k] for k in TARGET_FIELDS} for t in targets)
                 and all(_clean_event(e).items() <= e.items() for e in events))
    except FleetProfileError:
        valid = False
    require(valid and len({target['target_id'] for target in targets}) == len(targets))
    return document


# ---- storage -----------------------------------------------------------------------------------
def _find(document: dict[str, Any], target_id: str) -> dict[str, Any]:
    for target in document['targets']:
        if target['target_id'] == target_id:
            return target
    raise TargetNotFound('Fleet target not found')


@contextmanager
def _private_storage() -> Iterator[None]:
    """private_records reports links, foreign owners and open modes as ValueError."""
    try:
        yield
    except ValueError:
        raise PermissionError(errno.EPERM, 'The fleet registry is not private storage') from None


class FleetStore:
    """The registry of one state directory, read again for every call. Reading creates nothing.

    A lock file keeps other threads and processes out while a change is made. ``clock`` returns
    seconds since the epoch.
    """

    def __init__(self, state_dir: str | os.PathLike[str], *, max_events: int = DEFAULT_MAX_EVENTS,
                 clock: Callable[[], float] = time.time) -> None:
        self.state_dir = state_dir
        self.max_events = _count(max_events, 'max_events', MAX_EVENTS_LIMIT)
        self.clock = clock

    def _now(self) -> str:
        return datetime.fromtimestamp(int(self.clock()), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    @staticmethod
    def _read(fd: int) -> dict[str, Any]:
        try:
            document = private_records.read(fd, FILENAME, MAX_FILE_BYTES)
        except FileNotFoundError:
            return {'version': VERSION, 'targets': [], 'events': []}
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError, private_records.RecordLimit):
            raise FleetProfileError('The fleet registry is not valid JSON or is too large; '
                                    'it was left as it is') from None
        except ValueError:
            raise PermissionError(errno.EPERM, 'The fleet registry is not private storage') from None
        return _check_document(document)

    def load(self) -> dict[str, Any]:
        """The whole document. It takes no lock, because a change replaces the file in one step.

        A file that is replaced just after it was opened has no name left, and private_records refuses
        it like one with several links. So a refusal counts only if it stays.
        """
        try:
            with _private_storage():
                fd = private_records.open_root(self.state_dir)
        except FileNotFoundError:
            return {'version': VERSION, 'targets': [], 'events': []}
        try:
            for _ in range(READ_ATTEMPTS - 1):
                try:
                    return self._read(fd)
                except PermissionError:
                    time.sleep(.001)
            return self._read(fd)
        finally:
            os.close(fd)

    @contextmanager
    def _change(self) -> Iterator[dict[str, Any]]:
        """The document to change; it is written when the block ends without an exception."""
        with _private_storage():
            fd = private_records.open_root(self.state_dir, create=True)
        lock = None
        try:
            lock = os.open(LOCK_FILENAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=fd)
            with _private_storage():
                private_records.check(os.fstat(lock))
            fcntl.flock(lock, fcntl.LOCK_EX)
            document = self._read(fd)
            yield document
            data = json.dumps(document, allow_nan=False).encode()
            if len(data) > MAX_FILE_BYTES:
                raise FleetProfileError('The fleet registry is full; shorten notes or keep fewer log entries')
            with _private_storage():
                private_records.write(fd, FILENAME, data)
        finally:
            if lock is not None:
                os.close(lock)  # releases the lock
            os.close(fd)

    def list_targets(self, tag: str | None = None) -> dict[str, Any]:
        """In the order they were added. ``total`` counts all of them, whatever the filter."""
        wanted = None if tag is None else _tag(tag)
        targets = self.load()['targets']
        return {'total': len(targets), 'max_targets': MAX_TARGETS,
                'targets': [target for target in targets if wanted is None or wanted in target['tags']]}

    def upsert_target(self, target: dict[str, Any]) -> dict[str, Any]:
        """Add a target, or change the given fields of the one with this id; the stored target.

        An omitted field keeps its stored value, so an update cannot drop a tweeter floor, a drift
        status or a digest by accident; null clears an optional one. A new target needs name and
        topology. has_subwoofer follows the topology when it is omitted for a new target or
        together with a new topology.
        """
        if not isinstance(target, dict):
            raise FleetProfileError('target must be an object')
        if set(target) - set(TARGET_FIELDS):
            raise FleetProfileError(f'target may have only these fields: {", ".join(TARGET_FIELDS)}')
        identifier = _target_id(target.get('target_id'))
        with self._change() as document:
            targets = document['targets']
            index = next((i for i, old in enumerate(targets) if old['target_id'] == identifier), None)
            if index is None and len(targets) >= MAX_TARGETS:
                raise FleetProfileError(f'at most {MAX_TARGETS} targets are allowed; delete one first')
            if index is None and not {'name', 'topology'} <= set(target):
                raise FleetProfileError('a new target needs name and topology')
            old = _DEFAULTS if index is None else {key: targets[index][key] for key in TARGET_FIELDS}
            new = {**old, **target}
            if 'has_subwoofer' not in target and new['topology'] != old['topology']:
                new['has_subwoofer'] = _choice(new['topology'], 'topology', TOPOLOGIES) in WITH_SUBWOOFER
            new = {**_clean_target(new), 'updated_at': self._now()}
            if index is None:
                targets.append(new)
            else:
                targets[index] = new
        return new

    def delete_target(self, target_id: str) -> dict[str, Any]:
        """The rollout log keeps the entries of the target."""
        identifier = _target_id(target_id)
        with self._change() as document:
            document['targets'].remove(_find(document, identifier))
        return {'deleted': True, 'target_id': identifier}

    def record_sync_event(self, target_id: str, bundle_digest: str, backup_id: str | None, status: str,
                          mode: str = 'merge', bundle_name: str | None = None,
                          notes: str | None = None) -> dict[str, Any]:
        """Log what happened on a target: ``{'event', 'target'}``. It does not check that it is true.

        ``applied`` makes this digest the current one of the target. ``rolled_back`` clears the
        current digest if it is this one, because the target no longer has that bundle.
        """
        event = _clean_event({'target_id': target_id, 'bundle_digest': bundle_digest, 'bundle_name': bundle_name,
                              'backup_id': backup_id, 'mode': mode, 'status': status,
                              'notes': '' if notes is None else notes})
        with self._change() as document:
            target = _find(document, event['target_id'])
            event = {'event_id': uuid.uuid4().hex, 'recorded_at': self._now(), **event}
            document['events'].append(event)
            del document['events'][:-self.max_events]
            digest = target['current_bundle_digest']
            if status == 'applied':
                digest = bundle_digest
            elif status == 'rolled_back' and digest == bundle_digest:
                digest = None
            if digest != target['current_bundle_digest']:
                target.update(current_bundle_digest=digest, updated_at=event['recorded_at'])
        return {'event': event, 'target': target}

    def list_sync_history(self, target_id: str | None = None, limit: int = DEFAULT_HISTORY_LIMIT) -> dict[str, Any]:
        """Newest first, of deleted targets too. ``total`` counts the whole log."""
        wanted = None if target_id is None else _target_id(target_id)
        _count(limit, 'limit', MAX_EVENTS_LIMIT)
        events = self.load()['events']
        return {'total': len(events), 'max_events': self.max_events,
                'events': [event for event in reversed(events) if wanted in (None, event['target_id'])][:limit]}

    def plan_bundle_sync(self, bundle: dict[str, Any], target_ids: list[str] | None = None) -> dict[str, Any]:
        """See the function of the same name."""
        # validate_bundle would open a string as a path; a plan never reads a file the caller names.
        report = profile_bundles.validate_bundle(bundle if isinstance(bundle, dict) else None)
        if not report['ok']:
            return {'ok': False, 'bundle_validation': report, 'targets': [], 'summary': _summary([])}
        document = self.load()
        if target_ids is None:
            targets = document['targets']
        else:
            if not isinstance(target_ids, (list, tuple)) or not 1 <= len(target_ids) <= MAX_TARGETS:
                raise FleetProfileError(f'target_ids must be a list of 1 to {MAX_TARGETS} ids')
            targets = [_find(document, key) for key in dict.fromkeys(map(_target_id, target_ids))]
        needs = _requirements(bundle['sections'])
        planned = [_evaluate(target, needs, bundle['digest'], report['counts']) for target in targets]
        return {'ok': True, 'bundle_name': bundle['bundle_name'], 'digest': bundle['digest'],
                'bundle_validation': report, 'targets': planned, 'summary': _summary(planned)}


# ---- planning ----------------------------------------------------------------------------------
def _fields(value: Any, parents: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], str, Any]]:
    """(keys above, key, value) of every field at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield parents, key, item
            yield from _fields(item, (*parents, key))
    elif isinstance(value, list):
        for item in value:
            yield from _fields(item, parents)


def _requirements(sections: dict[str, Any]) -> dict[str, Any]:
    """What the records of a valid bundle need: {'biamp', 'sub'} are the sections that hold such
    settings, ``corner`` is the lowest tweeter high-pass and ``layouts`` are canonical."""
    biamp, sub, corners, layouts = [], [], [], set()
    for section in profile_bundles.SECTIONS:
        has_biamp = has_sub = False
        for parents, key, value in _fields(sections[section]):
            if key == 'layout' and isinstance(value, str):
                layout = audio_config.LAYOUT_ALIASES.get(value, value)
                layouts.add(layout)
                has_biamp |= layout == 'bi-amp'
                has_sub |= layout in ('2.1', '2.2')
            elif key in audio_config.BIAMP_CROSSOVER_LIMITS:
                has_biamp = True
                # The same key in ``protection`` is the floor of the source system, not a corner.
                if key == 'tweeter_highpass_hz' and parents[-1:] == ('crossover',):
                    corners.append(value)
            elif key == 'channels':
                has_sub |= isinstance(value, list) and 'sub' in value
            elif key == 'sub' or key.startswith('sub_'):
                # Every protection record has a sub high-pass, whether or not there is a sub.
                has_sub |= 'protection' not in parents and value not in (None, [], {})
        if has_biamp: biamp.append(section)
        if has_sub: sub.append(section)
    return {'biamp': biamp, 'sub': sub, 'corner': min(corners, default=None), 'layouts': layouts}


def _evaluate(target: dict[str, Any], needs: dict[str, Any], digest: str, counts: dict[str, int]) -> dict[str, Any]:
    blocking, review, notes = [], [], []

    def add(reasons: list[dict[str, str]], code: str, message: str) -> None:
        reasons.append({'code': code, 'message': message})

    is_biamp = target['topology'] == 'biamp'
    floor = max(TWEETER_FLOOR_HZ[0], target['tweeter_hpf_floor_hz'] or 0)
    if needs['biamp'] and not is_biamp:
        add(blocking, 'biamp_topology_mismatch',
            f"The bundle holds bi-amp crossover settings ({', '.join(needs['biamp'])}); this target is not bi-amped")
    if needs['corner'] is not None and needs['corner'] < floor:
        add(blocking, 'tweeter_highpass_below_floor',
            f"The bundle has a tweeter high-pass of {needs['corner']:g} Hz, below the {floor:g} Hz floor of this target")
    foreign = sorted(needs['layouts'] - {'bi-amp'})
    if is_biamp and foreign:
        add(review, 'non_biamp_layout_for_biamp_target',
            f"The bundle holds configurations for the layout {', '.join(foreign)}. Do not apply one to a "
            'bi-amped system: its outputs can feed tweeters without a high-pass')
    if needs['sub'] and not target['has_subwoofer']:
        add(review, 'sub_content_without_subwoofer',
            f"The bundle holds subwoofer settings ({', '.join(needs['sub'])}); this target has no subwoofer")
    if target['last_drift_status'] == 'drift_detected':
        add(review, 'target_drift_detected',
            'The last check of this target found drift; find the cause before changing its tuning')
    if target['current_bundle_digest'] == digest:
        add(review, 'already_synced', 'This bundle is already the current one of the target; nothing needs to be synced')

    if target['topology'] == 'sub_only' and any(counts.values()):
        notes.append('This target has only a subwoofer; settings for the main speakers do not suit it')
    if target['topology'] == 'custom':
        notes.append('The topology is custom, so only general rules were checked; compare the outputs by hand')
    if target['last_drift_status'] in (None, 'unknown'):
        notes.append('The drift status of this target is not known')
    if any(counts.values()):
        notes.append('A correction made in another room can be wrong here; measure again after importing it')
    reasons = blocking + review
    return {'target_id': target['target_id'], 'name': target['name'], 'topology': target['topology'],
            'status': 'incompatible' if blocking else 'needs_review' if review else 'compatible',
            'reasons': reasons, 'sections': dict(counts), 'risk_notes': notes,
            'backup_recommended': not blocking and [reason['code'] for reason in reasons] != ['already_synced']}


def _summary(planned: list[dict[str, Any]]) -> dict[str, int]:
    return {**{verdict: sum(item['status'] == verdict for item in planned) for verdict in VERDICTS},
            'total': len(planned)}


# ---- functions on a state directory --------------------------------------------------------------
def list_targets(state_dir, tag=None):
    return FleetStore(state_dir).list_targets(tag)


def upsert_target(state_dir, target, *, clock=time.time):
    return FleetStore(state_dir, clock=clock).upsert_target(target)


def delete_target(state_dir, target_id):
    return FleetStore(state_dir).delete_target(target_id)


def plan_bundle_sync(state_dir, bundle, target_ids=None):
    """Whether a bundle (the parsed document) suits each target. A dry run: it reads the registry only.

    A bundle that validate_bundle refuses gives ``ok: False`` with the report and no targets.
    TargetNotFound when one of ``target_ids`` is unknown.
    """
    return FleetStore(state_dir).plan_bundle_sync(bundle, target_ids)


def record_sync_event(state_dir, target_id, bundle_digest, backup_id, status, mode='merge', bundle_name=None,
                      notes=None, *, max_events=DEFAULT_MAX_EVENTS, clock=time.time):
    return FleetStore(state_dir, max_events=max_events, clock=clock).record_sync_event(
        target_id, bundle_digest, backup_id, status, mode, bundle_name, notes)


def list_sync_history(state_dir, target_id=None, limit=DEFAULT_HISTORY_LIMIT):
    return FleetStore(state_dir).list_sync_history(target_id, limit)
