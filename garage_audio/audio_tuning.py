"""Root-owned tuning policy and human approval records, read by the device worker.

Standard library only. Two inputs decide whether an agent-requested change may reach the
hardware; both are written by root on the host and are read-only to everything else:

* the tuning policy (``/etc/garage-audio/tuning/tuning.json``, mounted at
  ``/tuning-policy``): the two switches (``hardware_apply``, ``measurement``), the dead-man
  window, the measurement level cap and the protection settings;
* approval records (``/var/lib/garage-audio/approvals/*.json``, mounted at ``/approvals``):
  short-lived records written by ``scripts/approve-audio-change`` when a human approves
  one apply, a measurement session or a legacy DSP session.

Failure semantics:

* policy file absent: defaults, ``status: 'absent'``; apply and measurement are disabled
  and the default protection applies. An owner-set protection value, such as a raised
  ``tweeter_highpass_hz``, does NOT survive removal of the file, and nothing here can tell
  "removed" from "never written". In deployment the policy directory must therefore be
  root-owned, not group/other writable, and mounted read-only;
* policy file present but unusable (symlink, not a regular file, wrong owner, group/other
  writable, oversize, bad schema): ``PermissionError``. Callers treat that as apply
  disabled, measurement disabled AND playback refused, so a broken file can never silently
  drop an owner-set protective high-pass;
* approvals: every failure is "no approval" (``None`` / ``[]`` / ``False``), never an
  exception.

``protection.tweeter_highpass_hz`` (optional, 800 to 8000 Hz) is the lowest tweeter high-pass a
bi-amp proposal may use. It can only raise the built-in 800 Hz floor; when the key or the whole
file is absent, that built-in floor applies.

Nothing is cached: the files are re-read on every call, so a fix needs no restart.
Records and the policy are not secrets, but error messages still name keys only.
"""
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

from garage_audio.host_config import strict_json

TUNING_POLICY = Path('/tuning-policy/tuning.json')
APPROVALS = Path('/approvals')
HOST_TUNING_POLICY = Path('/etc/garage-audio/tuning/tuning.json')
HOST_APPROVALS = Path('/var/lib/garage-audio/approvals')
LEDGER_NAME = 'approvals-consumed.json'
MAX_BYTES = 4096
VERSION = 1

# Worker hard cap for a measurement stimulus; the policy may only lower it.
MEASUREMENT_HARD_CAP_DBFS = -12.0
MEASUREMENT_MIN_DBFS = -60.0
CONFIRM_SECONDS = (60, 3600)
LIMITER_DB = (-12.0, -0.1)
MAINS_HIGHPASS_HZ = (20.0, 120.0)
SUB_HIGHPASS_HZ = (10.0, 40.0)
# Lowest tweeter high-pass a bi-amp proposal may use. The minimum is the built-in floor, so the
# policy can only raise it.
TWEETER_HIGHPASS_HZ = (800.0, 8000.0)

POLICY_KEYS = frozenset({'version', 'hardware_apply', 'measurement', 'confirm_seconds',
                         'measurement_max_dbfs', 'protection'})
PROTECTION_KEYS = frozenset({'limiter_db', 'soft_clip', 'mains_highpass_hz', 'sub_highpass_hz'})
# Absent in policy files written before bi-amp support; absent means the built-in floor.
PROTECTION_OPTIONAL = frozenset({'tweeter_highpass_hz'})

ACTIONS = ('apply', 'measure', 'dsp')
# Longest lifetime (expires - issued) a record of each action may have, in seconds.
MAX_LIFETIME = {'apply': 900, 'measure': 1800, 'dsp': 1800}
# How often one record may be consumed. A dsp record is a session grant: it is looked up,
# never consumed.
MAX_USES = {'apply': 1, 'measure': 200}
RECORD_KEYS = {'apply': frozenset({'version', 'action', 'nonce', 'issued', 'expires', 'proposal_id'}),
               'measure': frozenset({'version', 'action', 'nonce', 'issued', 'expires', 'max_level_dbfs'}),
               'dsp': frozenset({'version', 'action', 'nonce', 'issued', 'expires'})}
NONCE = re.compile(r'[0-9a-f]{32}')
PROPOSAL_ID = re.compile(r'[0-9a-f]{64}')
RECORD_NAME = re.compile(r'(apply|measure|dsp)-([0-9a-f]{32})\.json')
MAX_RECORDS = 256
LEDGER_MAX_BYTES = 1 << 20
# A ledger entry outlives its record by this long, so a clock stepped back by less than
# this cannot make a consumed record usable again.
LEDGER_RETENTION = 86400
# One lock for the whole process: callers make a new Approvals for every request, so a lock per
# instance would let two of them read the same ledger and lose one of the updates.
_LEDGER_LOCK = threading.Lock()


def default_tuning():
    """The policy used when no file exists: everything off, default protection on."""
    return {'version': VERSION, 'hardware_apply': False, 'measurement': False,
            'confirm_seconds': 900, 'measurement_max_dbfs': -18.0,
            'protection': {'limiter_db': -1.0, 'soft_clip': False,
                           'mains_highpass_hz': None, 'sub_highpass_hz': 20.0}}


def _exact_keys(value, keys, where):
    if type(value) is not dict:
        raise ValueError(f'{where}: JSON object required')
    missing, unknown = sorted(keys - set(value)), sorted(set(value) - keys)
    if missing:
        raise ValueError(f'{where}: missing key(s) ' + ', '.join(missing))
    if unknown:
        raise ValueError(f'{where}: unknown key(s) ' + ', '.join(repr(k)[:40] for k in unknown))


def _boolean(value, key):
    if type(value) is not bool:
        raise ValueError(f'{key}: true or false required')
    return value


def _number(value, key, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{key}: number from {low} to {high} required')
    return float(value)


def _optional_number(value, key, low, high):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{key}: null or a number from {low} to {high} required')
    return float(value)


def validate_tuning(value):
    """Exact tuning policy schema (pure; no I/O). Returns a normalized copy.

    Every key except PROTECTION_OPTIONAL is required in a file that exists, and unknown keys are
    refused: a typo must not fall back to a default.
    """
    _exact_keys(value, POLICY_KEYS, 'tuning policy')
    if type(value['version']) is not int or value['version'] != VERSION:
        raise ValueError(f'version: exactly {VERSION} required')
    protection = value['protection']
    optional = PROTECTION_OPTIONAL & set(protection) if type(protection) is dict else frozenset()
    _exact_keys(protection, PROTECTION_KEYS | optional, 'protection')
    seconds = value['confirm_seconds']
    if type(seconds) is not int or not CONFIRM_SECONDS[0] <= seconds <= CONFIRM_SECONDS[1]:
        raise ValueError(f'confirm_seconds: integer from {CONFIRM_SECONDS[0]} to {CONFIRM_SECONDS[1]} required')
    return {
        'version': VERSION,
        'hardware_apply': _boolean(value['hardware_apply'], 'hardware_apply'),
        'measurement': _boolean(value['measurement'], 'measurement'),
        'confirm_seconds': seconds,
        'measurement_max_dbfs': _number(value['measurement_max_dbfs'], 'measurement_max_dbfs',
                                        MEASUREMENT_MIN_DBFS, MEASUREMENT_HARD_CAP_DBFS),
        'protection': {
            # The limiter has no "off": null and 0 dB are both outside the range.
            'limiter_db': _number(protection['limiter_db'], 'protection.limiter_db', *LIMITER_DB),
            'soft_clip': _boolean(protection['soft_clip'], 'protection.soft_clip'),
            'mains_highpass_hz': _optional_number(protection['mains_highpass_hz'],
                                                  'protection.mains_highpass_hz', *MAINS_HIGHPASS_HZ),
            'sub_highpass_hz': _optional_number(protection['sub_highpass_hz'],
                                                'protection.sub_highpass_hz', *SUB_HIGHPASS_HZ),
            **{key: _number(protection[key], 'protection.' + key, *TWEETER_HIGHPASS_HZ) for key in optional},
        },
    }


def _read_owned(path, owner_uid, what):
    """Bytes of a regular, non-symlink, owner-held, not group/other-writable, bounded file.

    The checks run on the opened descriptor, so the file that is read is the file that was
    checked. FileNotFoundError passes through; every other refusal is PermissionError.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise
    except OSError:
        raise PermissionError(f'{what}: regular root-owned file required') from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid or info.st_mode & 0o022:
            raise PermissionError(f'{what}: regular root-owned file without group/other write required')
        if info.st_size > MAX_BYTES:
            raise PermissionError(f'{what}: at most {MAX_BYTES} bytes allowed')
        data = os.read(fd, MAX_BYTES + 1)
    except OSError as error:
        if isinstance(error, PermissionError):
            raise
        raise PermissionError(f'{what}: unreadable') from None
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise PermissionError(f'{what}: at most {MAX_BYTES} bytes allowed')
    return data


def load_tuning(path=TUNING_POLICY, owner_uid=0):
    """The tuning policy plus ``status`` ('absent' or 'present').

    Absent file: defaults (apply and measurement disabled, default protection), also when an
    earlier file had stricter protection such as a raised ``tweeter_highpass_hz``. The directory
    is not checked here: deployment must keep it root-owned and read-only to everything else.
    Present but unusable: PermissionError. ``owner_uid`` other than 0 is for tests only.
    """
    path = Path(path)
    try:
        # A dangling symlink is "present": lstat sees it and the open below refuses it.
        path.lstat()
    except FileNotFoundError:
        return {**default_tuning(), 'status': 'absent'}
    except OSError:
        raise PermissionError('tuning policy: unreadable') from None
    try:
        data = _read_owned(path, owner_uid, 'tuning policy')
    except FileNotFoundError:
        # Removed between the two calls: still report it rather than guess.
        raise PermissionError('tuning policy: changed while being read') from None
    try:
        policy = validate_tuning(strict_json(data.decode('utf-8')))
    except (ValueError, RecursionError) as error:
        detail = str(error) if not isinstance(error, (json.JSONDecodeError, UnicodeError, RecursionError)) \
            else 'strict JSON required'
        raise PermissionError(f'tuning policy invalid: {detail}') from None
    return {**policy, 'status': 'present'}


# ---------------------------------------------------------------------------------------
# Approval records


def _timestamp(value, key):
    if type(value) is not int or not 0 < value < 1 << 40:
        raise ValueError(f'{key}: unix seconds (integer) required')
    return value


def validate_record(value):
    """Exact approval record schema and lifetime cap (pure; no clock, no ledger)."""
    if type(value) is not dict or type(value.get('action')) is not str or value['action'] not in ACTIONS:
        raise ValueError('action: one of ' + ', '.join(ACTIONS) + ' required')
    action = value['action']
    _exact_keys(value, RECORD_KEYS[action], 'approval record')
    if type(value['version']) is not int or value['version'] != VERSION:
        raise ValueError(f'version: exactly {VERSION} required')
    if type(value['nonce']) is not str or not NONCE.fullmatch(value['nonce']):
        raise ValueError('nonce: 32 lower-case hex characters required')
    issued, expires = _timestamp(value['issued'], 'issued'), _timestamp(value['expires'], 'expires')
    if not 0 < expires - issued <= MAX_LIFETIME[action]:
        raise ValueError(f'expires: lifetime of 1 to {MAX_LIFETIME[action]} seconds required for {action}')
    record = {'version': VERSION, 'action': action, 'nonce': value['nonce'], 'issued': issued, 'expires': expires}
    if action == 'apply':
        if type(value['proposal_id']) is not str or not PROPOSAL_ID.fullmatch(value['proposal_id']):
            raise ValueError('proposal_id: 64 lower-case hex characters required')
        record['proposal_id'] = value['proposal_id']
    elif action == 'measure':
        record['max_level_dbfs'] = _number(value['max_level_dbfs'], 'max_level_dbfs',
                                           MEASUREMENT_MIN_DBFS, MEASUREMENT_HARD_CAP_DBFS)
    return record


def new_record(action, minutes, proposal_id=None, max_level_dbfs=None, now=None):
    """A fresh validated record (used by scripts/approve-audio-change and tests)."""
    if type(minutes) not in (int, float) or not math.isfinite(minutes) or minutes <= 0:
        raise ValueError('minutes: positive number required')
    issued = int(time.time() if now is None else now)
    value = {'version': VERSION, 'action': action, 'nonce': secrets.token_hex(16),
             'issued': issued, 'expires': issued + int(round(minutes * 60))}
    if action == 'apply':
        value['proposal_id'] = proposal_id
    elif action == 'measure':
        value['max_level_dbfs'] = max_level_dbfs
    return validate_record(value)


def record_name(record):
    return f"{record['action']}-{record['nonce']}.json"


def _directory_ok(directory, owner_uid):
    try:
        info = os.lstat(directory)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == owner_uid and not info.st_mode & 0o022


def write_record(directory, record, owner_uid=0):
    """Atomically write one record as ``<action>-<nonce>.json`` (mode 0644). Returns its path.

    The caller (the root CLI) creates the directory first; a directory that is not a real
    directory held by ``owner_uid`` without group/other write is refused.
    """
    record = validate_record(record)
    directory = Path(directory)
    if not _directory_ok(directory, owner_uid):
        raise PermissionError('approvals directory: root-owned directory without group/other write required')
    target = directory / record_name(record)
    temporary = directory / f".{record['nonce']}.tmp"
    data = (json.dumps(record, indent=2, sort_keys=True) + '\n').encode()
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    try:
        try:
            os.write(fd, data)
            os.fchmod(fd, 0o644)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    _sync_directory(directory)
    return target


def _sync_directory(directory):
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class Approvals:
    """Reader of root-written approval records, with a worker-owned ledger of used nonces.

    ``directory`` holds the records (root-owned, read-only to the worker). ``ledger`` is a
    file the caller can write (the worker's evidence directory); with ``ledger=None``
    nothing can be consumed and consumption is not checked (listing on the host).
    ``owner_uid`` other than 0 and ``clock`` are for tests only.
    """

    def __init__(self, directory=APPROVALS, ledger=None, owner_uid=0, clock=time.time):
        self.directory = Path(directory)
        self.ledger = None if ledger is None else Path(ledger)
        self.owner_uid = owner_uid
        self.clock = clock

    # -- ledger ---------------------------------------------------------------------

    def _read_ledger(self):
        """{nonce: {'uses': n, 'expires': t}}; None when the ledger cannot be trusted."""
        if self.ledger is None:
            return {}
        try:
            fd = os.open(self.ledger, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            return {}
        except OSError:
            return None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > LEDGER_MAX_BYTES:
                return None
            with os.fdopen(os.dup(fd), 'rb') as stream:
                value = strict_json(stream.read(LEDGER_MAX_BYTES + 1).decode('utf-8'))
        except (OSError, ValueError, RecursionError):
            return None
        finally:
            os.close(fd)
        if type(value) is not dict or set(value) != {'version', 'consumed'} or value['version'] != VERSION \
                or type(value['consumed']) is not dict:
            return None
        for nonce, entry in value['consumed'].items():
            if not NONCE.fullmatch(nonce) or type(entry) is not dict or set(entry) != {'uses', 'expires'} \
                    or type(entry['uses']) is not int or entry['uses'] < 1 or type(entry['expires']) is not int:
                return None
        return value['consumed']

    def _write_ledger(self, consumed):
        temporary = self.ledger.with_name(self.ledger.name + '.next')
        data = (json.dumps({'version': VERSION, 'consumed': consumed}, sort_keys=True) + '\n').encode()
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, self.ledger)
        _sync_directory(self.ledger.parent)

    # -- records --------------------------------------------------------------------

    def _load(self, name, now):
        """One record that is valid right now (ledger not consulted), else None."""
        match = RECORD_NAME.fullmatch(name)
        if not match:
            return None
        try:
            record = validate_record(strict_json(
                _read_owned(self.directory / name, self.owner_uid, 'approval record').decode('utf-8')))
        except (OSError, ValueError, RecursionError):
            return None
        if (record['action'], record['nonce']) != match.groups():
            return None
        if not record['issued'] <= now < record['expires']:
            return None
        return record

    def _usable(self, record, consumed):
        limit = MAX_USES.get(record['action'])
        return limit is None or consumed.get(record['nonce'], {'uses': 0})['uses'] < limit

    def records(self, action=None):
        """Every currently valid, not used-up record, newest expiry first. Never raises."""
        try:
            now = self.clock()
            if not _directory_ok(self.directory, self.owner_uid):
                return []
            names = sorted(name for name in os.listdir(self.directory) if RECORD_NAME.fullmatch(name))
            consumed = self._read_ledger()
            if consumed is None or len(names) > MAX_RECORDS:
                return []
            found = []
            for name in names:
                if action is not None and not name.startswith(action + '-'):
                    continue
                record = self._load(name, now)
                if record is not None and self._usable(record, consumed):
                    found.append({**record, 'uses': consumed.get(record['nonce'], {'uses': 0})['uses']})
            return sorted(found, key=lambda item: (-item['expires'], item['nonce']))
        except Exception:  # noqa: BLE001 - every failure is "no approval"
            return []

    def find_apply(self, proposal_id):
        """An unused apply approval for exactly this proposal id, else None."""
        if type(proposal_id) is not str or not PROPOSAL_ID.fullmatch(proposal_id):
            return None
        return next((r for r in self.records('apply') if r['proposal_id'] == proposal_id), None)

    def find_measure(self, max_dbfs=MEASUREMENT_HARD_CAP_DBFS):
        """A measurement grant, else None. ``max_dbfs`` is the policy cap
        (``load_tuning()['measurement_max_dbfs']``); a record above it is not an approval."""
        if type(max_dbfs) not in (int, float) or not math.isfinite(max_dbfs):
            return None
        cap = min(float(max_dbfs), MEASUREMENT_HARD_CAP_DBFS)
        return next((r for r in self.records('measure') if r['max_level_dbfs'] <= cap), None)

    def find_dsp(self):
        """A legacy websocket-path session grant, else None."""
        return next(iter(self.records('dsp')), None)

    def consume(self, nonce):
        """Record one use of the approval with this nonce, durably, BEFORE the action runs.

        The record is re-read from the directory, so a revoked or expired record cannot be
        consumed. Returns the record (with the new ``uses``) or None; on None the caller
        must not act. An apply record allows one use, a measure record 200.
        """
        if self.ledger is None or type(nonce) is not str or not NONCE.fullmatch(nonce):
            return None
        with _LEDGER_LOCK:
            try:
                now = self.clock()
                if not _directory_ok(self.directory, self.owner_uid):
                    return None
                record = next((r for r in (self._load(f'{action}-{nonce}.json', now) for action in MAX_USES)
                               if r is not None), None)
                consumed = self._read_ledger()
                if record is None or consumed is None or not self._usable(record, consumed):
                    return None
                consumed = {key: entry for key, entry in consumed.items()
                            if entry['expires'] + LEDGER_RETENTION > now}
                uses = consumed.get(nonce, {'uses': 0})['uses'] + 1
                consumed[nonce] = {'uses': uses, 'expires': record['expires']}
                self._write_ledger(consumed)
                return {**record, 'uses': uses}
            except Exception:  # noqa: BLE001 - every failure is "no approval"
                return None
