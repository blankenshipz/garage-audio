"""Weekly schedule policy, quiet hours, garage-door interlock and 4-hour play cap (stdlib only, offline).

``audit(schedule)`` checks all 10,080 minutes of a week, ``resolve(schedule, query)`` gives the policy of one minute,
``dsp_config(policy)`` makes its CamillaDSP configuration and ``report(schedule)`` does all three. A schedule is a plain
dict, as ``--input`` reads it: ``{"slots": [...], "label": "...", "query": {...}}``. A refused value raises
``ScheduleEngineError``, whose message starts with the name of the value.

This engine decides and reports. It never starts or stops playback, opens a device, writes a file or applies a setting.

Time:

* A slot covers [start, end): the minute equal to the end belongs to the next slot.
* ``days`` are the days on which the slot *starts*: a list such as ["mon", "tue"], or a range such as "mon..fri". A
  range may pass the end of the week: "sun..thu" is sun, mon, tue, wed, thu.
* An end at or before the start is on the next day. Sunday 22:00 to 07:00 ends on Monday. Start equal to end is 24 h.
* The end, and only the end, may be "24:00". In reported ranges an end at midnight is also written as 24:00.

Overlaps: the most restrictive slot wins, and all its settings are used. The order is: blocked before allowed, lowest
effective master trim (with the door as in the query), lowest limiter, shortest play cap, deepest bass cut, then name.

Stop reasons, in order of priority: QUIET_HOURS_BLOCKED (the slot blocks playback), NO_SCHEDULE_COVERAGE (no slot, which
is never permission to play), PLAY_CAP_REACHED. ``remaining_play_minutes`` is only cap minus elapsed time, also in a
blocked slot, and does not know when the slot ends. The caller counts the elapsed minutes of continuous playback.

Command line exit codes: 0 report made, also with audit status WARNING or blocked playback; 2 refused input or wrong
usage. An error is a JSON object, on stdout with ``--json`` and otherwise on stderr.
"""
import argparse
import copy
from itertools import groupby
import json
import math
import re
import sys

from .dsp_linter import lint_dsp_config
from .listening_fatigue_hearing_engine import FatigueEngineError, read_input, to_yaml

SCHEMA_VERSION = 1
ENGINE = 'schedule_quiet_hours_engine'
DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
DAY_MINUTES = 24 * 60
WEEK_MINUTES = 7 * DAY_MINUTES
HHMM = re.compile('(?:[01][0-9]|2[0-3]):[0-5][0-9]')

MAX_PLAY_MINUTES = 240.0
MAX_SHELF_Q = 0.7071                        # above 1 / sqrt(2) a cut-only shelf overshoots into a boost
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
MIN_TRIM_DB, MIN_SHELF_DB = -60.0, -24.0
BASS_SHELF_HZ = 100.0
MAX_SLOTS = 64

QUIET, GAP, CAP = 'QUIET_HOURS_BLOCKED', 'NO_SCHEDULE_COVERAGE', 'PLAY_CAP_REACHED'

# Smallest and largest value, both allowed, and the default.
LIMITS = {
    'master_trim_db': (MIN_TRIM_DB, 0.0, 0.0),
    'bass_shelf_cut_db': (MIN_SHELF_DB, 0.0, 0.0),
    'bass_shelf_q': (0.1, MAX_SHELF_Q, MAX_SHELF_Q),
    'limiter_dbfs': (LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, -1.0),
    'play_cap_minutes': (None, MAX_PLAY_MINUTES, MAX_PLAY_MINUTES),     # above 0
    'door_open_extra_trim_db': (MIN_TRIM_DB, 0.0, 0.0),
    'neighbor_limit_dba': (None, 140.0, None),                          # above 0
}
REQUIRED = ('name', 'days', 'start_hhmm', 'end_hhmm', 'playback_allowed')
OVERRIDE = 'allow_play_cap_override'
SETTINGS = ('master_trim_db', 'bass_shelf_cut_db', 'bass_shelf_q', 'limiter_dbfs', 'play_cap_minutes',
            'door_open_extra_trim_db', 'neighbor_limit_dba')


class ScheduleEngineError(ValueError):
    """A refused value. ``code`` is a short name for programs."""

    def __init__(self, message, code='refused'):
        super().__init__(message)
        self.code = code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'ok': False,
            'error': {'code': error.code, 'message': str(error)}}


# ---- validation ----------------------------------------------------------------------------------
def _finite(field, value):
    if type(value) not in (int, float):
        raise ScheduleEngineError(f'{field}: must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise ScheduleEngineError(f'{field}: must be a finite number')
    return value + 0.0                      # -0.0 becomes 0.0


def _setting(field, value, where):
    low, high, _ = LIMITS[field]
    name = f'{where}{field}'
    value = _finite(name, value)
    if value > high or (value <= 0 if low is None else value < low):
        lower = 'above 0' if low is None else f'{low:g} or more'
        raise ScheduleEngineError(f'{name}: must be {lower} and {high:g} or less, not {value!r}', 'unsafe_value')
    return value


def _boolean(field, value):
    if type(value) is not bool:
        raise ScheduleEngineError(f'{field}: must be true or false')
    return value


def _fields(value, where, allowed):
    if type(value) is not dict:
        raise ScheduleEngineError(f'{where}: must be an object')
    unknown = [key for key in value if key not in allowed]
    if unknown:
        raise ScheduleEngineError(f'{where}: unknown field {ascii(unknown[0])}')


def _no_override(value, where):
    if OVERRIDE in value and _boolean(where + OVERRIDE, value[OVERRIDE]):
        raise ScheduleEngineError(f'{where}{OVERRIDE}: the {MAX_PLAY_MINUTES:g} minute play cap cannot be overridden',
                                  'play_cap_override')


def _text(field, value):
    if type(value) is not str or not value.strip() or len(value) > 80 or not value.isprintable():
        raise ScheduleEngineError(f'{field}: must be 1 to 80 printable characters')
    return value


def parse_hhmm(value, field='time', end=False):
    """Minutes since midnight of a strict HH:MM. Only an end may be 24:00."""
    if end and value == '24:00':
        return DAY_MINUTES
    if type(value) is not str or not HHMM.fullmatch(value):
        raise ScheduleEngineError(f"{field}: must be HH:MM from 00:00 to {'24:00' if end else '23:59'}",
                                  'invalid_time')
    return int(value[:2]) * 60 + int(value[3:])


def _day(value, field='day'):
    if type(value) is not str or value not in DAYS:
        raise ScheduleEngineError(f"{field}: must be one of {', '.join(DAYS)}", 'invalid_day')
    return value


def parse_days(value, field='days'):
    """Days in the order mon to sun, from a list of days or a range such as 'mon..fri'."""
    if type(value) is str:
        first, dots, last = value.partition('..')
        if not dots:
            raise ScheduleEngineError(f'{field}: must be a list of days or a range such as mon..fri', 'invalid_day')
        start, stop = DAYS.index(_day(first, field)), DAYS.index(_day(last, field))
        chosen = {DAYS[(start + step) % 7] for step in range((stop - start) % 7 + 1)}
    elif type(value) is list and value:
        chosen = {_day(item, field) for item in value}
        if len(chosen) != len(value):
            raise ScheduleEngineError(f'{field}: a day is there twice', 'invalid_day')
    else:
        raise ScheduleEngineError(f'{field}: must be a list of days or a range such as mon..fri', 'invalid_day')
    return [day for day in DAYS if day in chosen]


def validate_slot(slot, where='slot'):
    """A slot with every field, defaults included."""
    _fields(slot, where, (*REQUIRED, *SETTINGS, OVERRIDE))
    where += '.'
    for field in REQUIRED:
        if field not in slot:
            raise ScheduleEngineError(f'{where}{field}: is required')
    _no_override(slot, where)
    parse_hhmm(slot['start_hhmm'], where + 'start_hhmm')
    parse_hhmm(slot['end_hhmm'], where + 'end_hhmm', end=True)
    result = {'name': _text(where + 'name', slot['name']), 'days': parse_days(slot['days'], where + 'days'),
              'start_hhmm': slot['start_hhmm'], 'end_hhmm': slot['end_hhmm'],
              'playback_allowed': _boolean(where + 'playback_allowed', slot['playback_allowed'])}
    for field in SETTINGS:
        value = slot.get(field, LIMITS[field][2])
        advisory_absent = field == 'neighbor_limit_dba' and value is None
        result[field] = None if advisory_absent else _setting(field, value, where)
    return result


def validate_query(query):
    _fields(query, 'query', ('day', 'time', 'door_open', 'elapsed_play_minutes'))
    for field in ('day', 'time'):
        if field not in query:
            raise ScheduleEngineError(f'query.{field}: is required; a query needs a day and a time')
    parse_hhmm(query['time'], 'query.time')
    elapsed = _finite('query.elapsed_play_minutes', query.get('elapsed_play_minutes', 0.0))
    if elapsed < 0:
        raise ScheduleEngineError('query.elapsed_play_minutes: must be 0 or more', 'unsafe_value')
    return {'day': _day(query['day'], 'query.day'), 'time': query['time'],
            'door_open': _boolean('query.door_open', query.get('door_open', False)), 'elapsed_play_minutes': elapsed}


def validate_schedule(schedule):
    """A checked copy: label, slots with every field, and the query or None. An empty slot list is refused."""
    _fields(schedule, 'schedule', ('label', 'slots', 'query', OVERRIDE))
    _no_override(schedule, '')
    slots = schedule.get('slots')
    if type(slots) is not list or not 1 <= len(slots) <= MAX_SLOTS:
        raise ScheduleEngineError(f'slots: must be a list of 1 to {MAX_SLOTS} slots')
    slots = [validate_slot(slot, f'slots[{index}]') for index, slot in enumerate(slots)]
    seen = set()
    for slot in slots:
        if slot['name'] in seen:
            raise ScheduleEngineError(f"slots: the name {ascii(slot['name'])} is there twice", 'duplicate_name')
        seen.add(slot['name'])
    query = schedule.get('query')
    return {'label': _text('label', schedule.get('label', 'custom schedule')), 'slots': slots,
            'query': None if query is None else validate_query(query)}


# ---- week ----------------------------------------------------------------------------------------
def slot_minutes(slot):
    """Length of one occurrence, 1 to 1440 minutes."""
    start, end = parse_hhmm(slot['start_hhmm']), parse_hhmm(slot['end_hhmm'], end=True)
    return end - start if end > start else end - start + DAY_MINUTES


def _covers(slot, minute):
    start, length = parse_hhmm(slot['start_hhmm']), slot_minutes(slot)
    return any((minute - DAYS.index(day) * DAY_MINUTES - start) % WEEK_MINUTES < length for day in slot['days'])


def _timeline(slots):
    """For each minute of the week, the indexes of the slots that cover it."""
    week = [()] * WEEK_MINUTES
    for index, slot in enumerate(slots):
        start, length = parse_hhmm(slot['start_hhmm']), slot_minutes(slot)
        for day in slot['days']:
            first = DAYS.index(day) * DAY_MINUTES + start
            for minute in range(first, first + length):
                week[minute % WEEK_MINUTES] += (index,)
    return week


def _runs(week):
    """[start, length, slot indexes] of equal minutes. A run over the end of the week stays in one piece."""
    runs, minute = [], 0
    for owners, group in groupby(week):
        length = sum(1 for _ in group)
        runs.append([minute, length, owners])
        minute += length
    if len(runs) > 1 and runs[0][2] == runs[-1][2]:
        runs[-1][1] += runs.pop(0)[1]
    return runs


def _clock(minute):
    return f'{DAYS[minute // DAY_MINUTES]} {minute % DAY_MINUTES // 60:02d}:{minute % 60:02d}'


def format_range(start, length):
    """Such as 'fri 22:00-sat 02:00'. An end at midnight is written as 24:00 of the day before."""
    last = (start + length - 1) % WEEK_MINUTES
    end = _clock(last + 1) if (last + 1) % DAY_MINUTES else f'{DAYS[last // DAY_MINUTES]} 24:00'
    return f'{_clock(start)}-{end}'


def effective_trim(slot, door_open):
    """(extra trim, effective master trim). The extra can only lower the master trim."""
    master, extra = slot['master_trim_db'], slot['door_open_extra_trim_db'] if door_open else 0.0
    return extra, min(master, round(master + extra, 6)) if extra else master


def most_restrictive(slots, door_open=False):
    """The slot that wins an overlap; see the rule at the top."""
    return min(slots, key=lambda slot: (slot['playback_allowed'], effective_trim(slot, door_open)[1],
                                        slot['limiter_dbfs'], slot['play_cap_minutes'], slot['bass_shelf_cut_db'],
                                        slot['name']))


def _audit(slots):
    runs = _runs(_timeline(slots))
    conflicts = {}
    for start, length, owners in runs:
        if len(owners) > 1:
            conflicts.setdefault(owners, []).append((start, length))
    overlaps = []
    for owners, parts in conflicts.items():
        group = [slots[index] for index in owners]
        overlaps.append({'code': 'OVERLAP_CONFLICT', 'slots': [slot['name'] for slot in group],
                         'minutes': sum(length for _, length in parts),
                         'ranges': [format_range(*part) for part in parts],
                         'winner_door_closed': most_restrictive(group, False)['name'],
                         'winner_door_open': most_restrictive(group, True)['name']})
    gaps = [{'code': 'UNCOVERED_GAP', 'range': format_range(start, length), 'minutes': length}
            for start, length, owners in runs if not owners]
    gap = sum(item['minutes'] for item in gaps)
    return {'status': 'WARNING' if overlaps or gaps else 'OK', 'minutes_per_week': WEEK_MINUTES,
            'covered_minutes': WEEK_MINUTES - gap, 'overlap_minutes': sum(item['minutes'] for item in overlaps),
            'gap_minutes': gap, 'overlaps': overlaps, 'gaps': gaps,
            'overlap_resolution': 'most restrictive slot wins: blocked, lowest effective master trim, lowest limiter, '
                                  'shortest play cap, deepest bass cut, name'}


def audit(schedule):
    """Coverage, overlaps and gaps of the whole week, minute by minute."""
    return _audit(validate_schedule(schedule)['slots'])


# ---- policy --------------------------------------------------------------------------------------
def _resolve(slots, query):
    minute = DAYS.index(query['day']) * DAY_MINUTES + parse_hhmm(query['time'])
    active = [slot for slot in slots if _covers(slot, minute)]
    policy = {'query': query, 'slot': None, 'matching_slots': [slot['name'] for slot in active],
              'playback_allowed': False, 'stop_reason': GAP, 'remaining_play_minutes': 0.0}
    if not active:
        return {**policy, **dict.fromkeys(SETTINGS), 'door_extra_applied_db': None, 'effective_master_trim_db': None,
                'note': 'No slot covers this minute, so playback is not allowed.'}
    slot = most_restrictive(active, query['door_open'])
    extra, trim = effective_trim(slot, query['door_open'])
    cap = min(slot['play_cap_minutes'], MAX_PLAY_MINUTES)
    elapsed = query['elapsed_play_minutes']
    reason = QUIET if not slot['playback_allowed'] else CAP if elapsed >= cap else None
    return {**policy, 'slot': slot['name'], 'playback_allowed': reason is None, 'stop_reason': reason,
            'remaining_play_minutes': max(0.0, cap - elapsed), **{field: slot[field] for field in SETTINGS},
            'door_extra_applied_db': extra, 'effective_master_trim_db': trim,
            'note': 'neighbor_limit_dba is advisory: nothing here measures or predicts a level.'}


def resolve(schedule, query=None):
    """The policy of one minute. Without ``query`` the one of the schedule is used."""
    checked = validate_schedule(schedule)
    query = checked['query'] if query is None else validate_query(query)
    if query is None:
        raise ScheduleEngineError('query: is required')
    return _resolve(checked['slots'], query)


def dsp_config(policy):
    """The linted CamillaDSP configuration of a policy from ``resolve``, or None in a gap, which has no settings.

    A blocked slot gets one too. A configuration cannot stop playback: ``playback_allowed`` is what counts.
    """
    if policy['slot'] is None:
        return None
    filters = {}
    if policy['effective_master_trim_db'] < 0:
        filters['master_trim'] = {'type': 'Gain', 'parameters': {
            'gain': policy['effective_master_trim_db'], 'scale': 'dB'}}
    if policy['bass_shelf_cut_db'] < 0:
        filters['bass_shelf'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': BASS_SHELF_HZ, 'q': policy['bass_shelf_q'],
            'gain': policy['bass_shelf_cut_db']}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': policy['limiter_dbfs'], 'soft_clip': True}}
    config = {'devices': {
        'samplerate': 48000, 'chunksize': 1024,
        'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}
    lint = lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise ScheduleEngineError('dsp: the linter refuses this configuration: '
                                  + ' '.join([*lint['violations'], *lint['warnings']])[:400], 'lint_failed')
    allowed = policy['playback_allowed']
    text = (f'# Made by garage_audio.{ENGINE}. It was not applied.\n'
            f"# Slot: {json.dumps(policy['slot'])}, playback_allowed: {json.dumps(allowed)}"
            f"{'' if allowed else ' (' + policy['stop_reason'] + ')'}\n"
            '# Replace both device names, keep every gain at 0 dB or below and keep the limiter last.\n---\n'
            + to_yaml(config) + '\n')
    return {'playback_allowed': allowed, 'lint': {'verdict': lint['verdict'], 'violations': 0, 'warnings': 0},
            'config': config, 'yaml': text}


def safety_bounds():
    return {'play_cap_max_minutes': MAX_PLAY_MINUTES, 'play_cap_override_allowed': False, 'gain_max_db': 0.0,
            'master_trim_min_db': MIN_TRIM_DB, 'door_open_extra_trim_min_db': MIN_TRIM_DB,
            'bass_shelf_cut_min_db': MIN_SHELF_DB, 'bass_shelf_q_min': LIMITS['bass_shelf_q'][0],
            'bass_shelf_q_max': MAX_SHELF_Q, 'limiter_min_dbfs': LIMITER_MIN_DBFS,
            'limiter_max_dbfs': LIMITER_MAX_DBFS}


def report(schedule, preset=None, audit_only=False):
    """The audit and, if the schedule has a query, its policy and configuration. No timestamps."""
    checked = validate_schedule(schedule)
    policy = None if audit_only or checked['query'] is None else _resolve(checked['slots'], checked['query'])
    return {'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'ok': True, 'preset': preset,
            'label': checked['label'], 'audit': _audit(checked['slots']), 'resolved': policy,
            'camilladsp': None if policy is None else dsp_config(policy), 'slots': checked['slots'],
            'safety_bounds': safety_bounds()}


# ---- presets -------------------------------------------------------------------------------------
def _slot(name, days, start, end, trim, bass, limiter, cap, door, neighbor, allowed=True):
    return {'name': name, 'days': days, 'start_hhmm': start, 'end_hhmm': end, 'master_trim_db': trim,
            'bass_shelf_cut_db': bass, 'bass_shelf_q': 0.7, 'limiter_dbfs': limiter, 'play_cap_minutes': cap,
            'playback_allowed': allowed, 'door_open_extra_trim_db': door, 'neighbor_limit_dba': neighbor}


def _query(day, time, door_open=False, elapsed=0.0):
    return {'day': day, 'time': time, 'door_open': door_open, 'elapsed_play_minutes': elapsed}


_SUBURBAN = [
    _slot('weekday_day', 'mon..fri', '07:00', '17:00', -3.0, -2.0, -1.0, 240, -3.0, 55),
    _slot('weekday_evening', 'mon..fri', '17:00', '22:00', -6.0, -4.0, -3.0, 180, -6.0, 50),
    _slot('weekend_day', 'sat..sun', '08:00', '20:00', 0.0, 0.0, -1.0, 240, -3.0, 55),
    _slot('weekend_evening', 'sat..sun', '20:00', '22:00', -6.0, -4.0, -3.0, 120, -6.0, 50),
    _slot('school_night_quiet', 'sun..thu', '22:00', '07:00', -24.0, -12.0, -12.0, 30, -12.0, 40, False),
    _slot('weekend_night_quiet', ['fri', 'sat'], '22:00', '08:00', -24.0, -12.0, -12.0, 30, -12.0, 40, False),
]

PRESETS = {
    'suburban_weekday_and_weekend': {
        'label': 'Full week without overlaps or gaps', 'slots': _SUBURBAN, 'query': _query('wed', '10:00')},
    'evening_door_open_interlock_active': {
        'label': 'Friday evening with the garage door open', 'slots': _SUBURBAN,
        'query': _query('fri', '19:30', True, 45.0)},
    'late_night_quiet_hours_blocked': {
        'label': 'Quiet hours from Sunday night into Monday', 'query': _query('mon', '02:30'), 'slots': [
            _slot('daytime', 'mon..sun', '07:00', '22:00', -3.0, -2.0, -1.0, 240, -6.0, 55),
            _slot('late_night_quiet', 'mon..sun', '22:00', '07:00', -24.0, -12.0, -12.0, 30, -12.0, 40, False)]},
    'overlapping_schedule_audit_warning': {
        'label': 'Party slot over quiet hours, and uncovered weekend hours', 'query': _query('fri', '22:30'), 'slots': [
            _slot('daytime', 'mon..sun', '07:00', '17:00', -3.0, -2.0, -1.0, 240, -3.0, 55),
            _slot('weekday_evening', 'mon..fri', '17:00', '22:00', -6.0, -4.0, -3.0, 180, -6.0, 50),
            _slot('party', ['fri', 'sat'], '20:00', '02:00', -2.0, 0.0, -1.0, 240, -9.0, 55),
            _slot('quiet_hours', 'mon..sun', '22:00', '07:00', -24.0, -12.0, -12.0, 30, -12.0, 40, False)]},
    'unsafe_play_cap_300min': {
        'label': 'Refused: 300 minutes without a break', 'slots': [
            _slot('marathon', 'mon..sun', '00:00', '24:00', -3.0, 0.0, -1.0, 300, -6.0, 55)]},
    'unsafe_positive_evening_boost': {
        'label': 'Refused: +3 dB in the evening', 'slots': [
            _slot('boosted_evening', 'mon..sun', '17:00', '22:00', 3.0, 0.0, -1.0, 180, -6.0, 55)]},
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))


def get_preset(name):
    """A copy of the schedule of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise ScheduleEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def list_presets():
    return {'schema_version': SCHEMA_VERSION, 'engine': ENGINE, 'ok': True, 'presets': [
        {'name': name, 'label': item['label'], 'expected': 'report' if name in SAFE_PRESETS else 'refused'}
        for name, item in PRESETS.items()]}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ScheduleEngineError(' '.join(message.split()), 'usage')


def _parser():
    parser = _Parser(prog=f'python3 -m garage_audio.{ENGINE}', allow_abbrev=False,
                     description='Audit a weekly garage audio schedule and resolve the policy of one minute. '
                                 'Nothing is played or applied.',
                     epilog='Exit codes: 0 report made, also with audit status WARNING or blocked playback; '
                            '2 refused input or wrong usage.')
    parser.add_argument('--preset', metavar='NAME', help='a built-in schedule, with its own query')
    parser.add_argument('--input', metavar='FILE',
                        help='schedule as JSON, or - for stdin; its fields replace those of --preset')
    parser.add_argument('--list-presets', action='store_true')
    parser.add_argument('--day', metavar='DAY', help='mon to sun')
    parser.add_argument('--time', metavar='HH:MM')
    door = parser.add_mutually_exclusive_group()
    door.add_argument('--door-open', dest='door_open', action='store_const', const=True)
    door.add_argument('--door-closed', dest='door_open', action='store_const', const=False,
                      help='for a preset or input whose query has the door open')
    parser.add_argument('--elapsed-minutes', dest='elapsed_play_minutes', type=float, metavar='N',
                        help='minutes of continuous playback so far')
    parser.add_argument('--audit', action='store_true', help='only the weekly audit, without a query')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--yaml', action='store_true', help='print the CamillaDSP YAML of the resolved slot')
    return parser


def _schedule(args):
    if args.preset is None and args.input is None:
        raise ScheduleEngineError('--preset, --input or --list-presets is required', 'usage')
    schedule = {} if args.preset is None else get_preset(args.preset)
    if args.input is not None:
        try:
            given = read_input(args.input)
        except FatigueEngineError as error:
            raise ScheduleEngineError(str(error), 'invalid_input') from None
        if type(given) is not dict:
            raise ScheduleEngineError('input: must be an object', 'invalid_input')
        schedule = {**schedule, 'label': 'custom schedule', **given}
    options = {name: getattr(args, name) for name in ('day', 'time', 'door_open', 'elapsed_play_minutes')
               if getattr(args, name) is not None}
    if options:
        if args.audit:
            raise ScheduleEngineError('--audit takes no query options', 'usage')
        base = schedule.get('query')
        if base is not None and type(base) is not dict:
            raise ScheduleEngineError('query: must be an object')
        schedule['query'] = {**(base or {}), **options}
    return schedule


def _report_text(result):
    week, policy = result['audit'], result['resolved']
    lines = [f"Schedule: {result['label']}",
             f"Audit: {week['status']}, {week['covered_minutes']} of {week['minutes_per_week']} minutes covered, "
             f"{week['overlap_minutes']} overlapping, {week['gap_minutes']} uncovered"]
    for item in week['overlaps']:
        winner, opened = item['winner_door_closed'], item['winner_door_open']
        wins = winner if winner == opened else f'{winner} (door open: {opened})'
        lines.append(f"  OVERLAP_CONFLICT {' + '.join(item['slots'])}: {', '.join(item['ranges'])}; {wins} wins")
    lines += [f"  UNCOVERED_GAP {item['range']} ({item['minutes']} min)" for item in week['gaps']]
    if policy is None:
        return '\n'.join(lines)
    query = policy['query']
    lines += [f"Query: {query['day']} {query['time']}, door {'open' if query['door_open'] else 'closed'}, "
              f"{query['elapsed_play_minutes']:g} min played",
              f"Slot: {policy['slot'] or 'none'}",
              f"Playback: {'allowed' if policy['playback_allowed'] else 'STOP, ' + policy['stop_reason']}"]
    if policy['slot'] is not None:
        lines += [f"Master trim: {policy['effective_master_trim_db']:g} dB ({policy['master_trim_db']:g} dB slot, "
                  f"{policy['door_extra_applied_db']:g} dB door)",
                  f"Bass shelf: {policy['bass_shelf_cut_db']:g} dB, Q {policy['bass_shelf_q']:g}",
                  f"Limiter: {policy['limiter_dbfs']:g} dBFS",
                  f"Play cap: {policy['remaining_play_minutes']:g} of {policy['play_cap_minutes']:g} min left"]
        if policy['neighbor_limit_dba'] is not None:
            lines.append(f"Neighbor limit: {policy['neighbor_limit_dba']:g} dBA (advisory)")
    return '\n'.join(lines)


def _run(argv):
    args = _parser().parse_args(argv)
    if args.yaml and (args.audit or args.list_presets):
        raise ScheduleEngineError('--yaml needs a query, so not --audit or --list-presets', 'usage')
    if args.list_presets:
        result = list_presets()
        text = '\n'.join(f"{item['name']:<36}{item['label']}" for item in result['presets'])
    else:
        result = report(_schedule(args), args.preset, args.audit)
        text = _report_text(result)
    if args.yaml:
        if result['resolved'] is None:
            raise ScheduleEngineError('--yaml needs a query: --day and --time', 'usage')
        if result['camilladsp'] is None:
            raise ScheduleEngineError('yaml: no slot covers this minute, so there is no configuration for it',
                                      'no_slot')
        return result['camilladsp']['yaml'].rstrip('\n')
    return json.dumps(result, indent=2, allow_nan=False) if args.json else text


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        text = _run(argv)
    except ScheduleEngineError as error:
        print(json.dumps(error_payload(error), indent=2), file=sys.stdout if '--json' in argv else sys.stderr)
        return 2
    print(text.encode('utf-8', 'backslashreplace').decode('utf-8'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
