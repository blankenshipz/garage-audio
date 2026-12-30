"""A hash-chained ledger of listening sessions, its hearing-dose and safety summary, and a bundle for issues.

Standard library only and offline. Nothing here plays, stops or configures anything.

* ``SessionLedger`` keeps ``SessionEntry`` records as JSON Lines, one object per session.
* ``summarize_ledger(entries, window_days=7)`` judges them and returns a frozen ``LedgerSummary``.
* ``export_sanitized_bundle(entries, ...)`` returns the same judgement without anything that names a person, a machine
  or a place on a disk.
* ``list_presets()`` and ``get_preset(name)`` have example ledgers.

Every invalid value raises ``SessionLedgerError``, a ``ValueError``. Bools, NaN, infinities and texts are no numbers.

Hash chain: ``entry_hash`` is the SHA-256 of the entry without ``entry_hash`` as canonical JSON (sorted keys, no spaces,
ASCII), and ``prev_hash`` is the ``entry_hash`` of the entry before, or 64 zeros for the first. A changed field, another
order, and entries missing at the front or in the middle all break it. Two things it cannot show by itself: entries
missing at the END, and a file that somebody rewrote with new hashes. Keep the head hash elsewhere and pass it to
``verify_chain(expected_head=...)`` to find those too.

Dose: allowed minutes T = 480 / 2^((L - criterion) / exchange), dose = 100 * duration / T.

* NIOSH REL: criterion 85 dBA, exchange rate 3 dB. OSHA PEL: criterion 90 dBA, exchange rate 5 dB.
* L is the average level of a session. No threshold is applied, so quiet sessions count too.
* A session belongs to the calendar day on which it started, in the UTC offset of its own timestamp. One that passes
  midnight is not split, so its dose is never diluted over two days.
* The window is the last ``window_days`` calendar days up to the newest day in the ledger, not up to today. The chain is
  verified over all entries; everything else is judged inside the window.

Play cap: the length of a session is the larger of ``duration_min`` and the time between its two timestamps. The
timestamps may be up to a minute longer than the cap, for the time that stopping takes.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import types
import unicodedata
from typing import Optional

from . import support_bundle

SCHEMA_VERSION = 1
KIND = 'session_ledger_summary'
BUNDLE_KIND = 'session_ledger_bundle'

PLAY_CAP_MINUTES = 240.0
LIMITER_MIN_DBFS = -12.0
LIMITER_MAX_DBFS = -0.1
STOP_REASONS = ('user_stop', 'play_cap_4h', 'idle_mute', 'policy_stop', 'dac_fault')
CRITERION_MINUTES = 480.0
NIOSH_CRITERION_DBA, NIOSH_EXCHANGE_DB = 85.0, 3.0
OSHA_CRITERION_DBA, OSHA_EXCHANGE_DB = 90.0, 5.0
GENESIS_HASH = '0' * 64
MAX_JSON_DEPTH = 32

SEVERITIES = ('PASS', 'WARN', 'FAIL')
DOSE_WARN_PCT, DOSE_FAIL_PCT = 80.0, 100.0          # warn from, fail above
DUTY_WARN_PCT, DUTY_FAIL_PCT = 15.0, 25.0           # both above
DUTY_WARN_SESSIONS = 2
XRUN_WARN_SESSIONS, XRUN_WARN_TOTAL = 2, 5
XRUN_FAIL_SESSION, XRUN_FAIL_TOTAL = 10, 20
CLOCK_TOLERANCE_MIN = 1.0

DEFAULT_WINDOW_DAYS, MAX_WINDOW_DAYS = 7, 3660
MAX_LEDGER_BYTES = 64 * 1024 * 1024
MAX_TEXT, MAX_NOTES, MAX_METADATA_TEXT = 200, 2000, 2000
MAX_METADATA_NODES = 10000

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {'duration_min': (0.0, 1e6, 'min'), 'avg_spl_dba': (0.0, 200.0, 'dBA'), 'peak_spl_dba': (0.0, 200.0, 'dBA'),
          'limiter_dbfs': (-120.0, 60.0, 'dBFS'), 'limiter_duty_pct': (0.0, 100.0, '%')}
MAX_COUNT = 10 ** 12


class SessionLedgerError(ValueError):
    """An invalid value, ledger or argument."""


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name):
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high:
        raise SessionLedgerError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # 60 and 60.0 hash alike, and there is no -0.0


def _count(value, name):
    if type(value) is not int or not 0 <= value <= MAX_COUNT:
        raise SessionLedgerError(f'{name}: must be a whole number, 0 or more')
    return value


def _text(value, name):
    if type(value) is not str or not value.strip() or len(value) > MAX_TEXT or not value.isprintable():
        raise SessionLedgerError(f'{name}: must be a printable text of 1 to {MAX_TEXT} characters')
    return value


def _notes(value):
    if type(value) is not str or len(value) > MAX_NOTES or not value.replace('\n', '').replace('\t', '').isprintable():
        raise SessionLedgerError(f'notes: must be a printable text of at most {MAX_NOTES} characters')
    return value


_TIMESTAMP = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)', re.ASCII)


def _timestamp(value, name):
    """The datetime of an ISO-8601 text. The offset is required: without it a day and a duration are guesses."""
    if type(value) is str and _TIMESTAMP.fullmatch(value):
        try:
            return datetime.datetime.fromisoformat(value)
        except ValueError:
            pass
    raise SessionLedgerError(f'{name}: must be an ISO-8601 date and time with a UTC offset, '
                             'such as 2026-01-05T19:00:00Z')


def _hash(value, name):
    if type(value) is not str or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise SessionLedgerError(f'{name}: must be 64 lowercase hexadecimal digits')
    return value


def _window_days(value):
    if type(value) is not int or not 1 <= value <= MAX_WINDOW_DAYS:
        raise SessionLedgerError(f'window_days: must be a whole number from 1 to {MAX_WINDOW_DAYS}')
    return value


def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


# ---- JSON depth ----------------------------------------------------------------------------------
# A whole string, also one without an end, or one bracket. The possessive repeat keeps this linear.
_JSON_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*+"?|[\[\]{}]', re.DOTALL)


def _too_deep(where):
    return SessionLedgerError(f'{where}: JSON is nested deeper than {MAX_JSON_DEPTH} levels')


def _check_text_depth(text, where):
    """Refuse deeply nested JSON text before the parser, which is recursive, sees it."""
    depth = 0
    for match in _JSON_TOKEN.finditer(text):
        token = match.group()
        if token in ('[', '{'):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise _too_deep(where)
        elif token in (']', '}'):
            depth -= 1


def _check_value_depth(value, where):
    """The same for a Python value, without recursion. Also ends for a value that contains itself."""
    stack, seen = [(value, 1)], 0
    while stack:
        item, depth = stack.pop()
        seen += 1
        if seen > MAX_METADATA_NODES:
            raise SessionLedgerError(f'{where}: has more than {MAX_METADATA_NODES} values')
        if isinstance(item, (dict, list, tuple)):
            if depth > MAX_JSON_DEPTH:
                raise _too_deep(where)
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, depth + 1) for child in children)


def _unique_keys(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise SessionLedgerError('a key appears twice in one object')
    return found


def _no_constant(name):
    raise SessionLedgerError(f'{name} is not a JSON number')


def _parse_line(line, where):
    _check_text_depth(line, where)
    try:
        value = json.loads(line, object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except json.JSONDecodeError as error:
        raise SessionLedgerError(f'{where}: is not valid JSON ({error.msg} at column {error.colno})') from None
    except (ValueError, RecursionError) as error:           # also an int with thousands of digits
        raise SessionLedgerError(f'{where}: is not valid JSON ({error})') from None
    if not isinstance(value, dict):
        raise SessionLedgerError(f'{where}: must be a JSON object')
    return value


# ---- entries and chain ---------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class SessionEntry:
    """One listening session. The values are validated here; whether the hashes fit is for ``verify_chain``."""
    session_id: str
    started_at: str
    ended_at: str
    duration_min: float
    source: str
    scene: str
    zone: str
    avg_spl_dba: float
    peak_spl_dba: float
    limiter_dbfs: float
    limiter_duty_pct: float
    clip_count: int
    xrun_count: int
    stop_reason: str
    prev_hash: str
    entry_hash: str
    notes: str = ''

    def __post_init__(self):
        for name in ('session_id', 'source', 'scene', 'zone'):
            _text(getattr(self, name), name)
        if _timestamp(self.ended_at, 'ended_at') < _timestamp(self.started_at, 'started_at'):
            raise SessionLedgerError('ended_at: must not be before started_at')
        for name in LIMITS:
            object.__setattr__(self, name, _number(getattr(self, name), name))
        if self.peak_spl_dba < self.avg_spl_dba:
            raise SessionLedgerError('peak_spl_dba: must not be below avg_spl_dba')
        for name in ('clip_count', 'xrun_count'):
            _count(getattr(self, name), name)
        if type(self.stop_reason) is not str or self.stop_reason not in STOP_REASONS:
            raise SessionLedgerError(f"stop_reason: must be one of {', '.join(STOP_REASONS)}")
        for name in ('prev_hash', 'entry_hash'):
            _hash(getattr(self, name), name)
        _notes(self.notes)

    @property
    def day(self):
        """The calendar day on which the session started, in its own UTC offset."""
        return _timestamp(self.started_at, 'started_at').date()

    @property
    def elapsed_min(self):
        """Minutes between the two timestamps."""
        ended, started = _timestamp(self.ended_at, 'ended_at'), _timestamp(self.started_at, 'started_at')
        return (ended - started).total_seconds() / 60

    def to_dict(self):
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, values):
        """An entry from a mapping with exactly the fields of one; ``notes`` may be missing."""
        _check_fields(values, _FIELDS, ('notes',))
        return cls(**values)


_FIELDS = tuple(field.name for field in dataclasses.fields(SessionEntry))
_INPUT_FIELDS = tuple(name for name in _FIELDS if name not in ('prev_hash', 'entry_hash'))


def _check_fields(values, allowed, optional):
    if not isinstance(values, dict):
        raise SessionLedgerError('an entry must be an object')
    unknown = [name for name in values if name not in allowed]
    if unknown:
        raise SessionLedgerError(f'{str(unknown[0])[:80]!r}: is not a known field')
    for name in allowed:
        if name not in values and name not in optional:
            raise SessionLedgerError(f'{name}: is required')


def compute_entry_hash(entry):
    """The SHA-256 that belongs in ``entry_hash``, over every other field including ``prev_hash``."""
    values = entry.to_dict()
    del values['entry_hash']
    text = json.dumps(values, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(text.encode('ascii')).hexdigest()


@dataclasses.dataclass(frozen=True)
class ChainVerificationResult:
    """``broken_index`` counts from 0 and is None if the chain is valid; ``head_hash`` is the hash of the last entry."""
    valid: bool
    entry_count: int
    broken_index: Optional[int]
    reason: str
    head_hash: str

    def to_dict(self):
        return dataclasses.asdict(self)


def _entries(entries):
    if isinstance(entries, SessionLedger):
        return entries.entries
    try:
        found = tuple(entries)
    except TypeError:
        raise SessionLedgerError('entries: must be a ledger or a list of SessionEntry') from None
    if not all(isinstance(item, SessionEntry) for item in found):
        raise SessionLedgerError('entries: must be a ledger or a list of SessionEntry')
    return found


def verify_chain(entries, expected_head=None):
    """Verify every hash and link, and stop at the first that is wrong.

    ``expected_head`` is a head hash that was kept elsewhere. Only with it are entries found that are missing at the
    end, or a chain that was calculated anew.
    """
    found = _entries(entries)
    if expected_head is not None:
        _hash(expected_head, 'expected_head')
    head = found[-1].entry_hash if found else GENESIS_HASH

    def broken(index, reason):
        return ChainVerificationResult(False, len(found), index, reason, head)

    previous = GENESIS_HASH
    for index, entry in enumerate(found):
        if entry.prev_hash != previous:
            return broken(index, 'the first entry does not start the chain: entries before it are missing, or it was '
                          'changed' if index == 0 else 'prev_hash is not the hash of the entry before: entries were '
                          'removed, reordered or changed')
        if compute_entry_hash(entry) != entry.entry_hash:
            return broken(index, 'entry_hash does not fit the fields: the entry was changed')
        previous = entry.entry_hash
    if expected_head is not None and head != expected_head:
        return broken(len(found), 'the head is not the expected one: entries at the end are missing or were added, or '
                      'the chain was calculated anew')
    return ChainVerificationResult(True, len(found), None, 'every hash and link fits', head)


class SessionLedger:
    """An append-only list of sessions. ``SessionLedger(entries)`` takes them as they are, for ``verify_chain``."""

    def __init__(self, entries=()):
        self._entries = list(_entries(entries))

    def __len__(self):
        return len(self._entries)

    def __iter__(self):
        return iter(self.entries)

    @property
    def entries(self):
        return tuple(self._entries)

    @property
    def head_hash(self):
        return self._entries[-1].entry_hash if self._entries else GENESIS_HASH

    def append(self, session=None, /, **values):
        """Add one session and return its entry.

        Takes the fields without the two hashes, as a mapping or as keywords, and calculates the hashes. A finished
        ``SessionEntry`` is also accepted if it continues this chain.
        """
        if isinstance(session, SessionEntry):
            if values:
                raise SessionLedgerError('append: takes a SessionEntry or fields, not both')
            entry = session
            if entry.prev_hash != self.head_hash or compute_entry_hash(entry) != entry.entry_hash:
                raise SessionLedgerError('append: the entry does not continue this chain')
        else:
            if session is not None:
                if not isinstance(session, dict) or values:
                    raise SessionLedgerError('append: takes a SessionEntry, one mapping, or keywords')
                values = session
            _check_fields(values, _INPUT_FIELDS, ('notes',))
            draft = SessionEntry(**values, prev_hash=self.head_hash, entry_hash=GENESIS_HASH)
            entry = dataclasses.replace(draft, entry_hash=compute_entry_hash(draft))
        if any(entry.session_id == item.session_id for item in self._entries):
            raise SessionLedgerError('session_id: is already in the ledger')     # its dose would count twice
        self._entries.append(entry)
        return entry

    def verify_chain(self, expected_head=None):
        return verify_chain(self._entries, expected_head)

    def dumps_jsonl(self):
        return ''.join(json.dumps(entry.to_dict(), sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n'
                       for entry in self._entries)

    @classmethod
    def loads_jsonl(cls, text):
        """Read JSON Lines. Invalid values are refused; a broken chain is not, ``verify_chain`` reports it."""
        if type(text) is not str:
            raise SessionLedgerError('ledger: must be a text')
        found = []
        for number, line in enumerate(text.split('\n'), 1):
            if not line.strip():
                continue
            value = _parse_line(line, f'line {number}')
            try:
                found.append(SessionEntry.from_dict(value))
            except SessionLedgerError as error:
                raise SessionLedgerError(f'line {number}: {error}') from None
        return cls(found)

    def save_jsonl(self, path):
        """Replace the file at once, so that a crash leaves the old or the new ledger but never half of one."""
        temporary = None
        try:
            path = os.path.realpath(os.fspath(path))
            handle, temporary = tempfile.mkstemp(prefix='.session-ledger-', dir=os.path.dirname(path))
            with os.fdopen(handle, 'w', encoding='utf-8', newline='') as stream:
                stream.write(self.dumps_jsonl())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            temporary = None
        except (OSError, TypeError, ValueError) as error:
            raise SessionLedgerError(f'cannot write {_show(path)}: {_problem(error)}') from None
        finally:
            if temporary is not None:
                os.unlink(temporary)

    @classmethod
    def load_jsonl(cls, path):
        try:
            with open(os.fspath(path), 'rb') as stream:
                data = stream.read(MAX_LEDGER_BYTES + 1)
        except (OSError, TypeError, ValueError) as error:   # ValueError: a null byte in the path
            raise SessionLedgerError(f'cannot read {_show(path)}: {_problem(error)}') from None
        if len(data) > MAX_LEDGER_BYTES:
            raise SessionLedgerError(f'{_show(path)}: is larger than {MAX_LEDGER_BYTES} bytes')
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise SessionLedgerError(f'{_show(path)}: is not UTF-8 text') from None
        return cls.loads_jsonl(text)


def _show(path):
    """A path for a message of one line."""
    return ascii(str(path))[1:-1]


def _problem(error):
    return getattr(error, 'strerror', None) or str(error)


# ---- dose ----------------------------------------------------------------------------------------
def _allowed(level, criterion, exchange):
    return CRITERION_MINUTES / 2 ** ((_number(level, 'avg_spl_dba') - criterion) / exchange)


def niosh_allowed_minutes(level_dba):
    return _allowed(level_dba, NIOSH_CRITERION_DBA, NIOSH_EXCHANGE_DB)


def osha_allowed_minutes(level_dba):
    return _allowed(level_dba, OSHA_CRITERION_DBA, OSHA_EXCHANGE_DB)


def niosh_dose_pct(level_dba, duration_min):
    """Percent of the daily NIOSH REL."""
    return 100.0 * _number(duration_min, 'duration_min') / niosh_allowed_minutes(level_dba)


def osha_dose_pct(level_dba, duration_min):
    """Percent of the daily OSHA PEL."""
    return 100.0 * _number(duration_min, 'duration_min') / osha_allowed_minutes(level_dba)


def _dose(function, entries):
    # Rounded, so that a sum of parts that is exactly 80 or 100 % is judged as such.
    return _tidy(math.fsum(function(entry.avg_spl_dba, entry.duration_min) for entry in entries))


def _average_level(entries):
    """The energy average (Leq) weighted by duration, or None without any time."""
    total = math.fsum(entry.duration_min for entry in entries)
    if not total:
        return None
    energy = math.fsum(entry.duration_min * 10 ** (entry.avg_spl_dba / 10) for entry in entries)
    return _tidy(10 * math.log10(energy / total))


# ---- summary -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement. ``entries`` are positions in the ledger, from 0, and ``sessions`` the ids of the same entries."""
    code: str
    check: str
    severity: str
    message: str
    day: Optional[str] = None
    entries: tuple = ()
    sessions: tuple = ()


@dataclasses.dataclass(frozen=True)
class DailyDose:
    day: str
    session_count: int
    duration_min: float
    niosh_dose_pct: float
    osha_dose_pct: float
    status: str


@dataclasses.dataclass(frozen=True)
class UsageTotal:
    """``avg_spl_dba`` is the energy average weighted by duration, None if the sessions have no duration."""
    name: str
    session_count: int
    duration_min: float
    avg_spl_dba: Optional[float]


@dataclasses.dataclass(frozen=True)
class LedgerSummary:
    """The doses of the window are the sum of its days, and that sum divided by the days of the window."""
    verdict: str
    window_days: int
    window_start: Optional[str]
    window_end: Optional[str]
    session_count: int
    sessions_outside_window: int
    total_duration_min: float
    avg_spl_dba: Optional[float]
    max_peak_spl_dba: Optional[float]
    clip_total: int
    xrun_total: int
    niosh_window_dose_pct: float
    osha_window_dose_pct: float
    niosh_daily_mean_pct: float
    osha_daily_mean_pct: float
    chain: ChainVerificationResult
    days: tuple
    sources: tuple
    scenes: tuple
    findings: tuple

    @property
    def ok(self):
        return self.verdict != 'FAIL'

    def to_dict(self):
        """Plain JSON types."""
        values = dataclasses.asdict(self)
        for name in ('days', 'sources', 'scenes', 'findings'):
            values[name] = list(values[name])
        for item in values['findings']:
            item['entries'], item['sessions'] = list(item['entries']), list(item['sessions'])
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': self.ok, **values}

    def _window_text(self):
        return f'{self.window_start} to {self.window_end} ({self.window_days} days)' if self.days else 'no sessions'

    def render_text(self):
        lines = [f'Session ledger: {self.verdict}',
                 f'  Window    {self._window_text()}',
                 f'  Sessions  {self.session_count} in the window, {self.sessions_outside_window} before it, '
                 f'{self.total_duration_min:.1f} min',
                 f'  Level     average {_level(self.avg_spl_dba)}, peak {_level(self.max_peak_spl_dba)}',
                 f"  Chain     {'valid' if self.chain.valid else 'BROKEN'}, {self.chain.entry_count} entries, head "
                 f'{self.chain.head_hash}',
                 f'  NIOSH     {self.niosh_window_dose_pct:.1f} % in the window, {self.niosh_daily_mean_pct:.1f} % a '
                 'day on average',
                 f'  OSHA      {self.osha_window_dose_pct:.1f} % in the window, {self.osha_daily_mean_pct:.1f} % a day '
                 'on average']
        if self.days:
            lines.append('  Day         sessions      min   NIOSH %    OSHA %')
            lines += [f'  {item.day}  {item.session_count:>8} {item.duration_min:>8.1f} {item.niosh_dose_pct:>9.1f} '
                      f'{item.osha_dose_pct:>9.1f}  {item.status}' for item in self.days]
        for title, totals in (('Sources:', self.sources), ('Scenes:', self.scenes)):
            if totals:
                lines += [title, *(f'  {item.name}: {item.session_count} sessions, {item.duration_min:.1f} min, '
                                   f'{_level(item.avg_spl_dba)}' for item in totals)]
        lines += ['Checks:', *(f'  [{item.severity}] {item.code}: {item.message}{_affected(item)}'
                               for item in self.findings)]
        return '\n'.join(lines)

    def render_markdown(self):
        lines = [f'## Session ledger: {self.verdict}', '',
                 f'- **Window:** {self._window_text()}',
                 f'- **Sessions:** {self.session_count} in the window, {self.sessions_outside_window} before it, '
                 f'{self.total_duration_min:.1f} min',
                 f'- **Level:** average {_level(self.avg_spl_dba)}, peak {_level(self.max_peak_spl_dba)}',
                 f"- **Hash chain:** {'valid' if self.chain.valid else 'BROKEN'}, {self.chain.entry_count} entries, "
                 f'head `{self.chain.head_hash}`',
                 f'- **NIOSH REL:** {self.niosh_window_dose_pct:.1f} % in the window, {self.niosh_daily_mean_pct:.1f} '
                 '% a day on average',
                 f'- **OSHA PEL:** {self.osha_window_dose_pct:.1f} % in the window, {self.osha_daily_mean_pct:.1f} % a '
                 'day on average']
        if self.days:
            lines += ['', '### Daily dose', '', '| Day | Sessions | Minutes | NIOSH % | OSHA % | Status |',
                      '|---|---:|---:|---:|---:|---|']
            lines += [f'| {item.day} | {item.session_count} | {item.duration_min:.1f} | {item.niosh_dose_pct:.1f} | '
                      f'{item.osha_dose_pct:.1f} | {item.status} |' for item in self.days]
        for title, totals in (('Source', self.sources), ('Scene', self.scenes)):
            if totals:
                lines += ['', f'### {title}s', '', f'| {title} | Sessions | Minutes | Average |',
                          '|---|---:|---:|---:|']
                lines += [f'| {_markdown(item.name)} | {item.session_count} | {item.duration_min:.1f} | '
                          f'{_level(item.avg_spl_dba)} |' for item in totals]
        lines += ['', '### Checks', '', '| Severity | Code | Message |', '|---|---|---|']
        lines += [f'| {item.severity} | `{item.code}` | {_markdown(item.message + _affected(item))} |'
                  for item in self.findings]
        return '\n'.join(lines)


def _level(value):
    return 'not known' if value is None else f'{value:.1f} dBA'


def _affected(finding):
    if not finding.sessions:
        return ''
    more = len(finding.sessions) - 5
    return f" Sessions: {', '.join(finding.sessions[:5])}" + (f' and {more} more' if more > 0 else '') + '.'


def _markdown(text):
    """A text from the ledger that stays text: no table cell, link, HTML or mention."""
    return re.sub(r'[\\`*_{}\[\]<>#|~&@]', lambda match: f'&#{ord(match.group())};', text)


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='PASS')


def _dose_status(dose):
    return 'FAIL' if dose > DOSE_FAIL_PCT else 'WARN' if dose >= DOSE_WARN_PCT else 'PASS'


def _judge(rows, days, chain):
    """All findings. ``rows`` are the (position, entry) pairs of the window."""
    findings = []

    def add(code, check, severity, message, affected=(), day=None):
        findings.append(Finding(code, check, severity, message, day, tuple(index for index, _ in affected),
                                tuple(entry.session_id for _, entry in affected)))

    if chain.valid:
        add('CHAIN_OK', 'hash_chain', 'PASS', f'All {chain.entry_count} entries are linked and unchanged.')
    else:
        add('CHAIN_BROKEN', 'hash_chain', 'FAIL', f'The hash chain breaks at entry {chain.broken_index}: '
            f'{chain.reason}. Do not rely on the other numbers.')
    if not rows:
        add('LEDGER_EMPTY', 'sessions', 'WARN', 'There are no sessions, so nothing was judged.')
        return tuple(findings)

    long = [row for row in rows if row[1].duration_min > PLAY_CAP_MINUTES
            or row[1].elapsed_min > PLAY_CAP_MINUTES + CLOCK_TOLERANCE_MIN]
    if long:
        longest = max(max(entry.duration_min, entry.elapsed_min) for _, entry in long)
        add('PLAY_CAP_EXCEEDED', 'play_cap', 'FAIL', f'{len(long)} session(s) ran longer than the play cap of '
            f'{PLAY_CAP_MINUTES:g} min, up to {longest:.2f} min.', long)
    else:
        add('PLAY_CAP_OK', 'play_cap', 'PASS', f'No session ran longer than {PLAY_CAP_MINUTES:g} min.')
    odd = [row for row in rows if row[1].duration_min > row[1].elapsed_min + CLOCK_TOLERANCE_MIN]
    if odd:
        add('DURATION_MISMATCH', 'timestamps', 'WARN', f'{len(odd)} session(s) state a longer duration than the time '
            'between start and end. Check the clock.', odd)

    high = [row for row in rows if row[1].limiter_dbfs > LIMITER_MAX_DBFS]
    low = [row for row in rows if row[1].limiter_dbfs < LIMITER_MIN_DBFS]
    if high:
        add('LIMITER_TOO_HIGH', 'limiter', 'FAIL', f'{len(high)} session(s) had a limiter above '
            f'{LIMITER_MAX_DBFS:g} dBFS, which does not protect against clipping.', high)
    if low:
        add('LIMITER_TOO_LOW', 'limiter', 'WARN', f'{len(low)} session(s) had a limiter below {LIMITER_MIN_DBFS:g} '
            'dBFS. Lower the gain instead.', low)
    if not high and not low:
        add('LIMITER_OK', 'limiter', 'PASS', f'Every limiter was from {LIMITER_MIN_DBFS:g} to {LIMITER_MAX_DBFS:g} '
            'dBFS.')

    severe = [row for row in rows if row[1].limiter_duty_pct > DUTY_FAIL_PCT]
    busy = [row for row in rows if row[1].limiter_duty_pct > DUTY_WARN_PCT]
    if severe:
        add('LIMITER_DUTY_SEVERE', 'limiter_duty', 'FAIL', f'{len(severe)} session(s) spent more than '
            f'{DUTY_FAIL_PCT:g} % of the time in the limiter.', severe)
    if len(busy) >= DUTY_WARN_SESSIONS:
        add('LIMITER_DUTY_CHRONIC', 'limiter_duty', 'WARN', f'{len(busy)} sessions spent more than {DUTY_WARN_PCT:g} % '
            'of the time in the limiter. Turn the level down.', busy)
    elif not severe:
        add('LIMITER_DUTY_OK', 'limiter_duty', 'PASS', 'The limiter worked for at most '
            f'{max(entry.limiter_duty_pct for _, entry in rows):g} % of a session.')

    clipped = [row for row in rows if row[1].clip_count]
    if clipped:
        add('DIGITAL_CLIPS', 'clipping', 'FAIL', f'{sum(entry.clip_count for _, entry in clipped)} digital clips in '
            f'{len(clipped)} session(s).', clipped)
    else:
        add('CLIPS_OK', 'clipping', 'PASS', 'No digital clips.')

    late = [row for row in rows if row[1].xrun_count]
    total = sum(entry.xrun_count for _, entry in late)
    message = f'{total} xrun(s) in {len(late)} session(s).'
    if total >= XRUN_FAIL_TOTAL or any(entry.xrun_count >= XRUN_FAIL_SESSION for _, entry in late):
        add('XRUNS_SEVERE', 'xruns', 'FAIL', message, late)
    elif total >= XRUN_WARN_TOTAL or len(late) >= XRUN_WARN_SESSIONS:
        add('XRUNS_RECURRING', 'xruns', 'WARN', message, late)
    else:
        add('XRUNS_OK', 'xruns', 'PASS', message)

    for name, check in (('NIOSH', 'niosh_dose_pct'), ('OSHA', 'osha_dose_pct')):
        flagged = False
        for item in days:
            dose = getattr(item, check)
            status = _dose_status(dose)
            if status == 'PASS':
                continue
            flagged = True
            add(f"{name}_DOSE_{'EXCEEDED' if status == 'FAIL' else 'HIGH'}", check, status,
                f'{dose:.2f} % of the daily {name} dose on {item.day}.',
                [row for row in rows if row[1].day.isoformat() == item.day], item.day)
        if not flagged:
            add(f'{name}_DOSE_OK', check, 'PASS', f'Every day is below {DOSE_WARN_PCT:g} % of the daily {name} dose, '
                f'at most {max(getattr(item, check) for item in days):.2f} %.')
    return tuple(findings)


def _usage(entries, field):
    groups = {}
    for entry in entries:
        groups.setdefault(getattr(entry, field), []).append(entry)
    return tuple(UsageTotal(name, len(group), _tidy(math.fsum(entry.duration_min for entry in group)),
                            _average_level(group)) for name, group in sorted(groups.items()))


def summarize_ledger(entries, window_days=DEFAULT_WINDOW_DAYS):
    """Judge a ledger, or a list of its entries from the first on, and return a LedgerSummary.

    The verdict is the worst severity of all findings.
    """
    found, span = _entries(entries), _window_days(window_days)
    chain = verify_chain(found)
    dated = [(index, entry, entry.day) for index, entry in enumerate(found)]
    last = max((day for _, _, day in dated), default=None)
    first = None if last is None else datetime.date.fromordinal(max(1, last.toordinal() - span + 1))
    groups = {}
    rows = []
    for index, entry, day in dated:
        if day >= first:
            rows.append((index, entry))
            groups.setdefault(day, []).append(entry)
    inside = [entry for _, entry in rows]

    days = []
    for day, group in sorted(groups.items()):
        niosh, osha = _dose(niosh_dose_pct, group), _dose(osha_dose_pct, group)
        days.append(DailyDose(day.isoformat(), len(group), _tidy(math.fsum(entry.duration_min for entry in group)),
                              niosh, osha, _worst((_dose_status(niosh), _dose_status(osha)))))
    niosh, osha = _dose(niosh_dose_pct, inside), _dose(osha_dose_pct, inside)
    findings = _judge(rows, days, chain)
    return LedgerSummary(
        _worst(item.severity for item in findings), span, first and first.isoformat(), last and last.isoformat(),
        len(rows), len(found) - len(rows), _tidy(math.fsum(entry.duration_min for entry in inside)),
        _average_level(inside), max((entry.peak_spl_dba for entry in inside), default=None),
        sum(entry.clip_count for entry in inside), sum(entry.xrun_count for entry in inside), niosh, osha,
        _tidy(niosh / span), _tidy(osha / span), chain, tuple(days), _usage(inside, 'source'), _usage(inside, 'scene'),
        findings)


# ---- sanitizer -----------------------------------------------------------------------------------
# It rather hides too much than too little: a file name such as `song.flac` looks like a host name and goes too.
_PART = r'[^\s"/\\]'
_PATH = re.compile(
    r'(?i)(?:(?<![\w>])~[\w.-]*(?=[/\\])'                       # ~/music, ~name/music
    r'|(?<![\w>])(?=/[\w.~$%<-])|(?<![\w>])(?=\\\\' + _PART + ')'   # any absolute path, \\server\share
    r'|(?<![a-z0-9])[a-z]:(?=[/\\])'                            # C:\
    # Also in the middle of a word or of a relative path.
    r'|(?=[/\\](?:home|users|root|srv|etc|var|opt|mnt|media|volumes|documents and settings)[/\\]))'
    rf'(?:[/\\]{_PART}*)+'
    # Names with spaces, as long as a separator or the extension of a file follows within a few words.
    rf'(?:(?:[ ]{_PART}+){{1,4}}[/\\]{_PART}*(?:[/\\]{_PART}*)*)*'
    rf'(?:(?:[ ]{_PART}+){{0,3}}[ ]{_PART}*\.[a-z]\w{{1,4}}(?!\w))?')
_IPV6 = (r'(?i)(?<![0-9a-z:])(?:(?:[0-9a-f]{1,4}:){7,}[0-9a-f]{1,4}'
         r'|(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?::(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?)'
         r'(?:%[\w.-]+)?(?:/\d{1,3})?:*')
_ACCOUNT = re.compile(r'([^\s@<>"\'/\\,;:()\[\]=]{1,254})(?:@|%40)([^\s@<>"\'/\\,;:()\[\]]+)')
_DOMAIN = re.compile(r'(?i)(?<![\w-])(?:[\w-]+\.)+(?:xn--[\w-]+|[^\W\d_]{2}[\w-]*)')
_NAMED = re.compile(
    r'(?i)((?<![^\W_])(?:(?:user|login|account|host|server|machine)(?:[ _-]?name)?|owner|operator|fqdn|ssid)'
    rf'{support_bundle.SEPARATOR}|(?<![^\W_])(?:username|hostname|fqdn)\s+(?:is\s+)?)'
    rf'({support_bundle.QUOTED}|[^\s,;&]+(?-i:\ [A-Z][\w\'-]*)*)')
_SECRET_LABELS = {'JSON web token', 'GitHub token', 'AWS access key', 'Tailscale key', 'Spotify account', 'credential',
                  'key or session', 'passphrase', 'bearer token'}
# (label, pattern, replacement), applied in this order: a rule that needs the whole value must see it unbroken.
_RULES = (
    ('URL', re.compile(r'(?i)(?<![a-z0-9])[a-z][a-z0-9+.-]{0,30}://[^\s"]*'), '<url>'),
    *(rule for rule in support_bundle.EXTRA if rule[0] in _SECRET_LABELS),
    ('secret key', re.compile(r'(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}'), '<token>'),
    ('path', _PATH, '<path>'),
    ('MAC address', re.compile(r'(?i)(?<![0-9a-f])(?:[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5,}'
                               r'|[0-9a-f]{4}(?:\.[0-9a-f]{4}){2}|(?=\d*[a-f])[0-9a-f]{12})(?![0-9a-f])'), '<mac>'),
    ('e-mail address or account', _ACCOUNT, '<account>'),
    ('IPv4 address', re.compile(r'(?<!\d)\d{1,3}(?:(?:\.\d{1,3}){3,}|(?:-\d{1,3}){3})(?!\d)(?:/\d{1,2})?'), '<ip>'),
    ('IPv6 address', re.compile(_IPV6), '<ip>'),
    ('host name', _DOMAIN, '<host>'),
    ('hexadecimal token', re.compile(r'(?i)(?<![0-9a-z])[0-9a-f]{24,}(?![0-9a-z])'), '<hex>'),
    ('account or host name', _NAMED, r'\1<redacted>'),
    ('home directory', re.compile(r'(?<![\w>])~[^\W\d][\w-]*'), '<path>'),
)
# Words of a metadata key. Its value goes: any value for a secret, a text for a name or a place.
_SECRET_WORDS = {'token', 'password', 'passwd', 'passphrase', 'pwd', 'psk', 'secret', 'secrets', 'credential',
                 'credentials', 'apikey', 'key', 'cookie', 'auth', 'authorization', 'serial', 'phone', 'pin', 'ssid'}
_NAME_WORDS = {'user', 'users', 'username', 'login', 'account', 'owner', 'operator', 'author', 'contact', 'email',
               'mail', 'host', 'hosts', 'hostname', 'hostnames',
               'fqdn', 'server', 'machine', 'node', 'domain',
               'tailnet', 'ip', 'ipv4', 'ipv6', 'address', 'addresses', 'mac', 'path', 'paths', 'directory',
               'dir', 'url', 'uri'}
# Those whose value is a name that may stand alone elsewhere.
_LEARN_WORDS = {'user', 'users', 'username', 'login', 'account', 'owner', 'operator', 'author', 'host', 'hosts',
                'hostname', 'hostnames', 'fqdn', 'server', 'machine', 'node', 'tailnet'}
_PRIVATE_DOMAIN = re.compile(r'(?i)\.(?:ts\.net|local|localdomain|lan|home|internal|intranet|private|corp|arpa)$')
_HOME_OWNER = re.compile(r'(?i)[/\\](?:home|users)[/\\]+([^\s"/\\<>]+)')
_URL_OWNER = re.compile(r'://([^\s/@:"]+)(?::[^\s@"]*)?@')
_GENERIC = support_bundle.GENERIC | {'account', 'admin', 'audio', 'name', 'none', 'path', 'unknown', 'url', 'shared'}


def _key_words(key):
    return {word.lower() for word in re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+\d*|\d+', key)}


def _normal(text):
    """Without colours and invisible characters, which could split an address, and with plain digits and letters."""
    text = unicodedata.normalize('NFKC', support_bundle.COLOUR.sub('', text))
    return ''.join(char for char in text if char in '\n\t' or unicodedata.category(char) not in ('Cc', 'Cf', 'Cs'))


def _host_names(name):
    """What of a host name identifies somebody also without the rest."""
    if '.' not in name:
        return {name}
    private = _PRIVATE_DOMAIN.search(name)
    return set(name[:private.start()].split('.')) if private else set()


def _learn(text):
    """Names of people and machines that a text gives away, which may stand alone elsewhere."""
    text = _normal(text)
    found = {match[1] for pattern in (_HOME_OWNER, _URL_OWNER) for match in pattern.finditer(text)}
    for match in _ACCOUNT.finditer(text):
        found |= {match[1], *_host_names(match[2])}
    for match in _DOMAIN.finditer(text):
        found |= _host_names(match[0]) if _PRIVATE_DOMAIN.search(match[0]) else set()
    for match in _NAMED.finditer(text):
        value = match[2].strip('"\'')
        found |= {value} | _host_names(value)
    return found


def _strings(value, keys=True):
    """Every text in a JSON value, and the keys."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
            if keys:
                yield from item
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, str):
            yield item


def _learn_values(value):
    """The same for metadata, where also the key tells that a text is a name."""
    found, stack = set(), [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, child in item.items():
                if _key_words(key) & _LEARN_WORDS:
                    for word in ' '.join(_strings(child, keys=False)).split():
                        if not re.search(r'[/\\@:]', word):
                            found |= _host_names(_normal(word))
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    for text in _strings(value):
        found |= _learn(text)
    return found


def _name_pattern(names):
    known = sorted((name for name in names if len(name) > 1 and name.lower() not in _GENERIC
                    and re.search(r'[^\W\d_]', name)), key=lambda name: (-len(name), name))
    if not known:
        return None
    return re.compile(rf"(?i)(?<![^\W_])(?:{'|'.join(map(re.escape, known))})(?![^\W_])")


class _Sanitizer:
    def __init__(self, names):
        self.names = _name_pattern(names)

    def _once(self, text):
        for _, pattern, replacement in _RULES:
            text = pattern.sub(replacement, text)
        return self.names.sub('<name>', text) if self.names else text

    def clean(self, text):
        text = _normal(text)
        for _ in range(8):                  # one replacement can uncover another match
            before, text = text, self._once(text)
            if text == before:
                break
        return text

    def value(self, value):
        """Metadata as plain JSON. ``_check_metadata`` has bounded its depth."""
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                words, name = _key_words(key), self.clean(key)
                hidden = words & _SECRET_WORDS or words & _NAME_WORDS and any(_strings(item))
                unique, number = name, 2
                while unique in result:     # two keys may look the same now
                    unique, number = f'{name} ({number})', number + 1
                result[unique] = '<redacted>' if hidden and item is not None else self.value(item)
            return result
        if isinstance(value, (list, tuple)):
            return [self.value(item) for item in value]
        return self.clean(value) if isinstance(value, str) else value

    def leaks(self, text):
        """Labels of the rules that a finished text still matches, never the values."""
        # A placeholder may match its own rule; only a match that would still change counts.
        found = {label for label, pattern, replacement in _RULES if pattern.sub(replacement, text) != text}
        return found | ({'known name'} if self.names and self.names.search(text) else set())


def _check_metadata(metadata):
    if metadata is None:
        return {}
    if not isinstance(metadata, dict):
        raise SessionLedgerError('extra_metadata: must be an object')
    _check_value_depth(metadata, 'extra_metadata')
    stack = [metadata]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if not all(type(key) is str for key in item):
                raise SessionLedgerError('extra_metadata: every key must be a text')
            stack.extend((*item, *item.values()))
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif type(item) is str:
            if len(item) > MAX_METADATA_TEXT:
                raise SessionLedgerError(f'extra_metadata: a text is longer than {MAX_METADATA_TEXT} characters')
        elif item is not None and type(item) is not bool and not _is_finite(item):
            raise SessionLedgerError('extra_metadata: must have only texts, finite numbers, true, false and null')
    return metadata


def _local_names():
    """The names of this machine and of the person at it."""
    return {name for name, _ in support_bundle.names(types.SimpleNamespace(environ=os.environ))}


def export_sanitized_bundle(entries, window_days=DEFAULT_WINDOW_DAYS, extra_metadata=None):
    """The summary as a JSON dict for a public issue.

    Session ids, zones, notes and hashes are left out; findings refer to positions in the ledger. The names of sources
    and scenes and all of ``extra_metadata`` are redacted. A bare name that nothing marks as one, such as a first name
    used as a scene, cannot be recognised: read the bundle before you publish it. Raises SessionLedgerError if the
    finished text still matches a redaction rule.
    """
    found, metadata = _entries(entries), _check_metadata(extra_metadata)
    report = summarize_ledger(found, window_days).to_dict()
    names = _local_names() | _learn_values(metadata)
    for text in {text for entry in found
                 for text in (entry.session_id, entry.source, entry.scene, entry.zone, entry.notes)}:
        names |= _learn(text)
    sanitizer = _Sanitizer(names)

    del report['chain']['head_hash']        # made from the private fields
    for item in report['findings']:
        del item['sessions']
    for group in ('sources', 'scenes'):
        for item in report[group]:
            item['name'] = sanitizer.clean(item['name'])
    bundle = {**report, 'kind': BUNDLE_KIND, 'sanitized': True, 'metadata': sanitizer.value(metadata),
              'note': 'Read this before you publish it.'}

    bundle = json.loads(json.dumps(bundle, allow_nan=False))
    private = [bundle['metadata'], [item['name'] for group in ('sources', 'scenes') for item in bundle[group]]]
    fixed = _Sanitizer(())                  # a user may be called `sessions`, which is also a word of the report
    leaks = {label for text in _strings(bundle) for label in fixed.leaks(text)}
    leaks |= {label for text in _strings(private) for label in sanitizer.leaks(text)}
    if leaks:
        raise SessionLedgerError(f"the bundle still matches these redaction rules: {', '.join(sorted(leaks))}")
    return bundle


def _write_bundle(path, bundle):
    """Write a new private file. One that exists stays as it is: it could be the ledger."""
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise SessionLedgerError(f'{_show(path)}: already exists and was left alone') from None
    except (OSError, ValueError) as error:
        raise SessionLedgerError(f'cannot write {_show(path)}: {_problem(error)}') from None
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps(bundle, indent=2, allow_nan=False) + '\n')
    except BaseException as error:          # half a bundle would also be in the way of the next try
        os.unlink(path)
        if isinstance(error, (OSError, ValueError)):
            raise SessionLedgerError(f'cannot write {_show(path)}: {_problem(error)}') from None
        raise


# ---- presets -------------------------------------------------------------------------------------
def _session(start, minutes, source, scene, average, peak, *, limiter=-1.0, duty=2.0, clips=0, xruns=0,
             stop='user_stop', notes=''):
    begin = datetime.datetime.fromisoformat(start + ':00+00:00')
    end = begin + datetime.timedelta(minutes=minutes)
    return {'session_id': f'{begin:%Y%m%d-%H%M}', 'started_at': f'{begin:%Y-%m-%dT%H:%M:%SZ}',
            'ended_at': f'{end:%Y-%m-%dT%H:%M:%SZ}', 'duration_min': float(minutes), 'source': source, 'scene': scene,
            'zone': 'garage', 'avg_spl_dba': average, 'peak_spl_dba': peak, 'limiter_dbfs': limiter,
            'limiter_duty_pct': duty, 'clip_count': clips, 'xrun_count': xruns, 'stop_reason': stop, 'notes': notes}


# 2026-01-10 is a Saturday.
_PRESETS = {
    'healthy-week': ('PASS', 'an hour or two on five evenings at a moderate level', (
        _session('2026-01-05T18:30', 60, 'spotify', 'evening', 74.0, 88.0),
        _session('2026-01-06T18:45', 90, 'music-assistant', 'evening', 72.5, 87.0),
        _session('2026-01-07T19:00', 45, 'spotify', 'workshop', 76.0, 91.0, xruns=1),
        _session('2026-01-08T18:30', 75, 'line-in', 'evening', 73.0, 89.0, stop='idle_mute'),
        _session('2026-01-10T14:00', 120, 'spotify', 'workshop', 77.0, 92.0))),
    'moderate-weekend-shop': ('PASS', 'long shop days on Saturday and Sunday below 80 dBA', (
        _session('2026-01-10T09:00', 180, 'spotify', 'workshop', 78.0, 93.0, duty=4.0),
        _session('2026-01-10T13:30', 150, 'music-assistant', 'workshop', 79.0, 94.0, duty=6.0),
        _session('2026-01-11T10:00', 240, 'spotify', 'workshop', 77.0, 92.0, duty=3.0, stop='play_cap_4h'))),
    'busy-saturday-niosh-warn': ('WARN', 'three loud sessions on one Saturday, about 85 % of the NIOSH dose', (
        _session('2026-01-09T18:30', 60, 'spotify', 'evening', 74.0, 88.0),
        _session('2026-01-10T09:00', 180, 'spotify', 'workshop', 85.0, 99.0, duty=6.0),
        _session('2026-01-10T13:00', 120, 'music-assistant', 'open-door', 86.0, 101.0, duty=9.0),
        _session('2026-01-10T16:30', 96, 'line-in', 'workshop', 84.0, 98.0, duty=5.0))),
    'chronic-limiter-duty-warn': ('WARN', 'three sessions that work the limiter for 17 to 21 % of the time', (
        _session('2026-01-06T19:00', 60, 'spotify', 'party', 82.0, 96.0, duty=18.0),
        _session('2026-01-08T19:00', 75, 'spotify', 'party', 81.0, 96.0, duty=21.0),
        _session('2026-01-09T19:00', 60, 'music-assistant', 'evening', 75.0, 90.0, duty=5.0),
        _session('2026-01-10T19:00', 90, 'spotify', 'party', 82.0, 97.0, duty=17.0))),
    'daily-niosh-exceeded-fail': ('FAIL', 'two and a half hours at 91 dBA, 125 % of the NIOSH dose', (
        _session('2026-01-09T18:30', 60, 'spotify', 'evening', 74.0, 88.0),
        _session('2026-01-10T15:00', 150, 'spotify', 'party', 91.0, 106.0, duty=12.0))),
    'play-cap-violation-fail': ('FAIL', 'a quiet session of 270 min, past the play cap of 4 hours', (
        _session('2026-01-09T18:30', 60, 'spotify', 'evening', 74.0, 88.0),
        _session('2026-01-10T12:00', 270, 'line-in', 'workshop', 74.0, 89.0, notes='The cap did not stop playback.'))),
    'digital-clips-xruns-fail': ('FAIL', 'digital clips together with a burst of xruns', (
        _session('2026-01-09T18:30', 60, 'spotify', 'evening', 74.0, 88.0, xruns=2),
        _session('2026-01-10T15:00', 90, 'line-in', 'workshop', 79.0, 95.0, duty=8.0, clips=14, xruns=12,
                 stop='dac_fault'))),
    'tampered-hash-chain-fail': ('FAIL', 'a level that was lowered in the file afterwards', (
        _session('2026-01-08T18:30', 60, 'spotify', 'evening', 74.0, 88.0),
        _session('2026-01-09T19:00', 200, 'spotify', 'party', 92.0, 107.0, duty=10.0),
        _session('2026-01-10T14:00', 90, 'line-in', 'workshop', 76.0, 91.0))),
}


def list_presets():
    """{name: {'description', 'expected_verdict'}} of all presets."""
    return {name: {'description': text, 'expected_verdict': verdict} for name, (verdict, text, _) in _PRESETS.items()}


def get_preset(name):
    """A new SessionLedger with the sessions of a preset."""
    if type(name) is not str or name not in _PRESETS:
        raise SessionLedgerError(f"preset: must be one of {', '.join(_PRESETS)}")
    ledger = SessionLedger()
    for values in _PRESETS[name][2]:
        ledger.append(values)
    if name == 'tampered-hash-chain-fail':
        entries = list(ledger.entries)
        entries[1] = dataclasses.replace(entries[1], avg_spl_dba=78.0, peak_spl_dba=93.0)
        return SessionLedger(entries)
    return ledger


# ---- command line --------------------------------------------------------------------------------
def _emit(text):
    """Print to stdout. A closed pipe, such as ``| head``, keeps the exit status and gives no traceback."""
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    try:
        print(text.encode(encoding, 'backslashreplace').decode(encoding), flush=True)
    except BrokenPipeError:
        _discard(sys.stdout)
    except OSError as error:                # such as a full disk: the report is lost, so its status would mislead
        _discard(sys.stdout)
        raise SessionLedgerError(f'cannot write the output: {_problem(error)}') from None


def _discard(stream):
    """Send what is still buffered nowhere, or the flush at exit would fail again."""
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null, stream.fileno())
    except (OSError, ValueError):           # a stream without a descriptor has nothing to flush at exit
        pass
    finally:
        os.close(null)


def _complain(message):
    try:
        print(f"error: {' '.join(str(message).split())}", file=sys.stderr, flush=True)
    except OSError:
        _discard(sys.stderr)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(message)
        self.exit(2)

    def print_help(self, file=None):
        _emit(self.format_help().rstrip('\n'))


def _window_argument(text):
    try:
        return _window_days(int(text))
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be a whole number from 1 to {MAX_WINDOW_DAYS}') from None


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.session_ledger', allow_abbrev=False,
        description='Verify and judge a hash-chained ledger of listening sessions. Offline; the ledger is only read.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid ledger or arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--ledger', metavar='JSONL', help='judge this ledger file')
    which.add_argument('--preset', metavar='NAME', help=f"judge an example: {', '.join(_PRESETS)}")
    which.add_argument('--all', action='store_true', help='judge every example')
    which.add_argument('--list-presets', action='store_true', help='print the examples and exit')
    parser.add_argument('--verify-chain', action='store_true', help='verify only the hash chain')
    parser.add_argument('--sanitize-out', metavar='PATH',
                        help='also write a redacted bundle for an issue to a new file')
    parser.add_argument('--window-days', metavar='N', type=_window_argument, default=DEFAULT_WINDOW_DAYS,
                        help=f'days to judge, up to the newest session (default {DEFAULT_WINDOW_DAYS})')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print JSON')
    form.add_argument('--emit-markdown', action='store_true', help='print Markdown')
    return parser


def _list_text(form):
    presets = list_presets()
    if form == 'json':
        return json.dumps(presets, indent=2, allow_nan=False)
    if form == 'markdown':
        return '\n'.join(['| Preset | Verdict | Description |', '|---|---|---|', *(
            f"| `{name}` | {item['expected_verdict']} | {item['description']} |" for name, item in presets.items())])
    return '\n'.join(['Presets:', *(f"  {name:<27} {item['expected_verdict']}  {item['description']}"
                                    for name, item in presets.items())])


def _report(name, ledger, options, form):
    """(whether it passed, the report as a dict for JSON or else as a text)"""
    if options.verify_chain:
        chain = ledger.verify_chain()
        if form == 'json':
            return chain.valid, {'schema_version': SCHEMA_VERSION, 'kind': 'session_ledger_chain', 'ok': chain.valid,
                                 'preset': name, **chain.to_dict()}
        state = 'valid' if chain.valid else f'BROKEN at entry {chain.broken_index}'
        if form == 'markdown':
            return chain.valid, (f'## Hash chain: {state}\n\n- **Entries:** {chain.entry_count}\n'
                                 f'- **Reason:** {_markdown(chain.reason)}\n- **Head:** `{chain.head_hash}`')
        return chain.valid, (f'Hash chain: {state}\n  Entries  {chain.entry_count}\n  Reason   {chain.reason}\n'
                             f'  Head     {chain.head_hash}')
    summary = summarize_ledger(ledger, options.window_days)
    if form == 'json':
        return summary.ok, {**summary.to_dict(), 'preset': name}
    return summary.ok, summary.render_markdown() if form == 'markdown' else summary.render_text()


def _run(options):
    form = 'json' if options.json else 'markdown' if options.emit_markdown else 'text'
    if options.sanitize_out is not None and (options.all or options.list_presets):
        raise SessionLedgerError('--sanitize-out: needs one ledger, from --ledger or --preset')
    if options.list_presets:
        _emit(_list_text(form))
        return 0
    if options.all:
        reports = [(name, *_report(name, get_preset(name), options, form)) for name in _PRESETS]
        passed = all(ok for _, ok, _ in reports)
        if form == 'json':
            _emit(json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'ok': passed,
                              'reports': [report for _, _, report in reports]}, indent=2, allow_nan=False))
        else:
            title = '# {}\n\n{}' if form == 'markdown' else '{}\n{}'
            _emit('\n\n'.join(title.format(name, report) for name, _, report in reports))
        return 0 if passed else 1

    ledger = get_preset(options.preset) if options.ledger is None else SessionLedger.load_jsonl(options.ledger)
    passed, report = _report(options.preset, ledger, options, form)
    if options.sanitize_out is not None:    # before printing, so that a closed pipe does not lose it
        _write_bundle(options.sanitize_out, export_sanitized_bundle(ledger, options.window_days))
        if form == 'json':
            report['sanitized_bundle'] = options.sanitize_out
        elif form == 'text':
            report += f'\nWrote {_show(options.sanitize_out)}. Read it before you publish it.'
    _emit(json.dumps(report, indent=2, allow_nan=False) if form == 'json' else report)
    return 0 if passed else 1


def main(argv=None):
    """Judge a ledger and print the report. 0 is pass or warn, 1 fail, 2 invalid input."""
    try:
        return _run(_parser().parse_args(argv))
    except SessionLedgerError as error:
        _complain(error)
        return 2


if __name__ == '__main__':
    sys.exit(main())
