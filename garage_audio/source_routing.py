"""Source-aware routing rules: which scene and limits suit a source at a time of the week (stdlib only).

A rule is data: a source, an optional weekly time window and actions (a scene, volume limits, a play time
and a cut). ``evaluate_source`` says which rule wins and with what limits, ``detect_conflicts`` finds rules
that get in each other's way, ``simulate_matrix`` shows a whole day. Nothing here plays sound, sets a volume
or contacts anything; a caller that applies the result goes through its own checks as well.

The rules live in one private file, ``source-routing.json`` in the state directory, replaced as a whole.
A file that is not valid is reported and left alone, never overwritten.

Order: the lowest ``priority`` number wins; the same number is decided by ``id``, ascending.

Windows: ``start_hhmm`` is included, ``end_hhmm`` is not, so 22:00-07:00 ends with the minute 06:59. A window
whose end is before its start runs past midnight, and ``days`` names the days on which it *starts*: with
``['fri']`` that window covers Friday 22:00-23:59 and Saturday 00:00-06:59, but not Friday 00:00-06:59.
Without ``days`` it applies every day; without a window the rule always applies.
"""
import contextlib
import copy
import datetime
import fcntl
import json
import os
import re
import stat
import time
from pathlib import Path

from . import listening_scenes, private_records
from .capability_registry import PLAY_CAP_SECONDS, CapabilityError
from .dsp_snapshots import _refused_character
from .profile_bundles import _host_values, _part

FILE_NAME, SCHEMA = 'source-routing.json', 1
MAX_RULES, MAX_BYTES = 32, 256 * 1024
MAX_NAME, MAX_NOTES = 120, 240
CANONICAL_SOURCES = ('spotify', 'airplay', 'music_assistant', 'line_in', 'optical', 'bluetooth', 'any')
SPECIFIC_SOURCES = tuple(source for source in CANONICAL_SOURCES if source != 'any')
DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
DEFAULT_TIMES = ('08:00', '13:00', '19:00', '23:00')
DEFAULT_PRIORITY = 100
PRIORITY, VOLUME_PCT = (1, 1000), (1, 100)
PLAY_MINUTES = (1, PLAY_CAP_SECONDS // 60)  # the 4-hour play cap of the device worker
TRIM_DB = (-24.0, 0.0)
RULE_FIELDS = ('id', 'name', 'enabled', 'priority', 'source', 'window', 'actions')
WINDOW_FIELDS = ('start_hhmm', 'end_hhmm', 'days')
ACTION_FIELDS = ('scene_id', 'max_volume_pct', 'default_volume_pct', 'max_play_minutes', 'cut_only_trim_db', 'notes')
CAP_FIELDS = ('max_volume_pct', 'max_play_minutes', 'cut_only_trim_db')  # the lowest value is the strictest
RULE_ID = re.compile('[a-z0-9][a-z0-9_-]{0,63}')
SCENE_ID = re.compile(listening_scenes.SCENE_ID)
HHMM = re.compile('(?:[01][0-9]|2[0-3]):[0-5][0-9]')
DAY_MINUTES = 24 * 60
WEEK_MINUTES = 7 * DAY_MINUTES
ALWAYS = (1 << WEEK_MINUTES) - 1
# In addition to what profile_bundles looks for.
PRIVATE_TEXT = (
    ('file path', re.compile(r'(?<![\w.])(?:~[\w.-]*/|\.{1,2}/|file:/|[A-Za-z]:\\|\\\\)\S+')),
    ('file path', re.compile(r'(?<![\w./~<-])/(?:bin|boot|dev|etc|home|lib|media|mnt|opt|proc|root|run|srv|sys|tmp|'
                             r'usr|var|Users)\b')),
    ('access token', re.compile(r'(?<![A-Za-z0-9])(?:xox[a-z]-|glpat-|AIza)[A-Za-z0-9_-]{8,}')),
    ('long random text', re.compile(r'(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{32,}')),
)


class RoutingError(ValueError):
    """A refusal with a stable ``code``. The message never repeats a private value."""

    def __init__(self, message, code='invalid_rule'):
        super().__init__(message)
        self.code = code


class RuleNotFound(KeyError):
    code = 'rule_not_found'

    def __init__(self, what, identifier):
        named = isinstance(identifier, str) and RULE_ID.fullmatch(identifier) and not _private(identifier)
        super().__init__(f'There is no {what} {identifier}' if named else f'There is no such {what}')

    def __str__(self):  # KeyError would print the message in quotes
        return self.args[0]


# ---- validation ----------------------------------------------------------------------------------
def _private(text):
    """What in a text belongs to one host or looks like a secret: a sorted list of labels."""
    return sorted({label for label, _, _ in _host_values(text)}
                  | {label for label, pattern in PRIVATE_TEXT if pattern.search(text)})


def _public_text(value, field):
    if found := _private(value):
        raise RoutingError(f'{field}: contains a host-specific or secret value ({", ".join(found)})')
    return value


def _text(value, field, maximum):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise RoutingError(f'{field}: 1 to {maximum} characters, not blank')
    if _refused_character(value) is not None:
        raise RoutingError(f'{field}: contains a control or invisible character')
    return _public_text(value.strip(), field)


def _slug(value, field, pattern, maximum):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise RoutingError(f'{field}: 1 to {maximum} lower-case letters, digits, "_" or "-", '
                           'starting with a letter or digit')
    return _public_text(value, field)


def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise RoutingError(f'{field}: a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    text = value.strip().lower() if isinstance(value, str) else None
    if text not in allowed:
        raise RoutingError(f'{field}: must be one of ' + ', '.join(allowed))
    return text


def _fields(value, field, allowed):
    if not isinstance(value, dict):
        raise RoutingError(f'{field}: must be an object')
    if unknown := [key for key in value if key not in allowed]:
        names = ', '.join(sorted({'?' if part == '?' or _private(part) else part for part in map(_part, unknown)}))
        raise RoutingError(f'{field}: unknown field {names}; allowed: ' + ', '.join(allowed))


def _hhmm(value, field):
    if not isinstance(value, str) or not HHMM.fullmatch(value):
        raise RoutingError(f'{field}: a time from 00:00 to 23:59, as HH:MM')
    return value


def _window(value):
    if value is None:
        return None
    _fields(value, 'window', WINDOW_FIELDS)
    start, end = (_hhmm(value.get(field), f'window.{field}') for field in ('start_hhmm', 'end_hhmm'))
    if start == end:
        raise RoutingError('window: start_hhmm and end_hhmm must differ; leave the window out for a rule that '
                           'always applies')
    days = value.get('days')
    if days is not None:
        if not isinstance(days, (list, tuple)) or not days:
            raise RoutingError('window.days: a list with at least one day, or null for every day')
        chosen = {_choice(day, 'window.days', DAYS) for day in days}
        days = [day for day in DAYS if day in chosen]
    return {'start_hhmm': start, 'end_hhmm': end, 'days': days}


def _actions(value):
    _fields(value, 'actions', ACTION_FIELDS)
    given = {field: value[field] for field in ACTION_FIELDS if value.get(field) is not None}
    if not given:
        raise RoutingError('actions: at least one is required: ' + ', '.join(ACTION_FIELDS))
    if 'scene_id' in given:
        _slug(given['scene_id'], 'actions.scene_id', SCENE_ID, 40)
    for field, limits in (('max_volume_pct', VOLUME_PCT), ('default_volume_pct', VOLUME_PCT),
                          ('max_play_minutes', PLAY_MINUTES)):
        if field in given:
            _whole(given[field], f'actions.{field}', limits)
    if given.get('default_volume_pct', 0) > given.get('max_volume_pct', VOLUME_PCT[1]):
        raise RoutingError('actions.default_volume_pct: must not be above max_volume_pct')
    if 'cut_only_trim_db' in given:
        trim = given['cut_only_trim_db']
        if type(trim) not in (int, float) or not TRIM_DB[0] <= trim <= TRIM_DB[1]:  # also refuses NaN
            raise RoutingError('actions.cut_only_trim_db: a number from %g to %g dB; it can only cut' % TRIM_DB)
        given['cut_only_trim_db'] = float(trim) or 0.0  # no -0.0
    if 'notes' in given:
        given['notes'] = _text(given['notes'], 'actions.notes', MAX_NOTES)
    return given


def validate_rule(rule):
    """A complete, normalized copy of a rule, or RoutingError. Nothing is clamped.

    ``enabled`` (true), ``priority`` (100) and ``window`` (none) may be left out; an action that is null
    counts as left out.
    """
    _fields(rule, 'rule', RULE_FIELDS)
    if missing := [field for field in ('id', 'name', 'source', 'actions') if field not in rule]:
        raise RoutingError('rule: missing ' + ', '.join(missing))
    enabled = rule.get('enabled', True)
    if type(enabled) is not bool:
        raise RoutingError('enabled: must be true or false')
    return {'id': _slug(rule['id'], 'id', RULE_ID, 64), 'name': _text(rule['name'], 'name', MAX_NAME),
            'enabled': enabled, 'priority': _whole(rule.get('priority', DEFAULT_PRIORITY), 'priority', PRIORITY),
            'source': _choice(rule['source'], 'source', CANONICAL_SOURCES), 'window': _window(rule.get('window')),
            'actions': _actions(rule['actions'])}


# ---- storage -------------------------------------------------------------------------------------
def _order(rule):
    return rule['priority'], rule['id']


@contextlib.contextmanager
def _directory(state_dir, create=False):
    """The state directory. It is created private (0700); an existing one is used as it is."""
    if create:
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
    fd = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def _lock(fd):
    """Keep other writers out, also those of other processes, until the directory is closed."""
    for attempt in range(20):
        try:
            return fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            time.sleep(.1)
    raise RoutingError('Another program is using the state directory; nothing was changed. Try again', 'state_busy')


def _load(fd):
    try:
        data = private_records.read(fd, FILE_NAME, MAX_BYTES)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError):
        raise RoutingError(f'{FILE_NAME} cannot be read; it was left as it is. It must be a private file (mode 600) '
                           'of this user with valid JSON', 'rules_unreadable') from None
    try:
        if not isinstance(data, dict) or set(data) != {'schema', 'rules'} or type(data['schema']) is not int \
                or data['schema'] != SCHEMA:
            raise RoutingError(f'not a rule file of version {SCHEMA}')
        if not isinstance(data['rules'], list) or len(data['rules']) > MAX_RULES:
            raise RoutingError(f'rules must be a list of at most {MAX_RULES}')
        rules = [validate_rule(rule) for rule in data['rules']]
        if len({rule['id'] for rule in rules}) != len(rules):
            raise RoutingError('two rules have the same id')
    except RoutingError as error:
        raise RoutingError(f'{FILE_NAME} is not valid and was left as it is: {error}', 'rules_unreadable') from None
    return sorted(rules, key=_order)


def _store(fd, rules):
    data = json.dumps({'schema': SCHEMA, 'rules': sorted(rules, key=_order)}, indent=2, allow_nan=False).encode()
    try:
        private_records.write(fd, FILE_NAME, data)  # temporary file, fsync, rename; mode 0600
    except ValueError:
        raise RoutingError(f'{FILE_NAME} is not a private file of this user; it was left as it is',
                           'rules_unreadable') from None


def list_rules(state_dir):
    """All rules by (priority, id). Without a file or directory there are none."""
    try:
        with _directory(state_dir) as fd:
            return _load(fd)
    except FileNotFoundError:
        return []


def get_rule(state_dir, rule_id):
    return next((rule for rule in list_rules(state_dir) if rule['id'] == rule_id), None)


def _save(state_dir, rule):
    """(the saved rule, whether it is new)"""
    rule = validate_rule(rule)
    with _directory(state_dir, create=True) as fd:
        _lock(fd)
        before = _load(fd)
        rules = [item for item in before if item['id'] != rule['id']]
        if len(rules) >= MAX_RULES:
            raise RoutingError(f'There are already {MAX_RULES} rules, which is the maximum; remove one first',
                               'rule_limit')
        _store(fd, [*rules, rule])
        return rule, len(rules) == len(before)


def upsert_rule(state_dir, rule):
    """Save a rule. One with the same id is replaced as a whole."""
    return _save(state_dir, rule)[0]


def _change(state_dir, rule_id, change):
    """Replace one stored rule by ``change(rule)``, or remove it if that is None. Returns the old and new rule."""
    try:
        with _directory(state_dir) as fd:
            _lock(fd)
            rules = _load(fd)
            old = next((rule for rule in rules if rule['id'] == rule_id), None)
            if old is None:
                raise RuleNotFound('rule', rule_id)
            new = change(old)
            _store(fd, [rule for rule in rules if rule is not old] + ([] if new is None else [new]))
            return old, new
    except FileNotFoundError:
        raise RuleNotFound('rule', rule_id) from None


def delete_rule(state_dir, rule_id):
    return _change(state_dir, rule_id, lambda rule: None)[0]


def set_rule_enabled(state_dir, rule_id, enabled):
    if type(enabled) is not bool:
        raise RoutingError('enabled: must be true or false')
    return _change(state_dir, rule_id, lambda rule: {**rule, 'enabled': enabled})[1]


def scene_warnings(state_dir, rules):
    """Rules whose scene does not exist (yet). Not a refusal: a scene can be made, or imported, later."""
    try:
        custom = listening_scenes.SceneStore(Path(state_dir) / 'listening-scenes.json').read()['scenes']
    except CapabilityError:
        return []  # unknown, so nothing can be said about it
    known = listening_scenes.BUILTIN_IDS | {scene['id'] for scene in custom}
    return [{'code': 'unknown_scene', 'rule_id': rule['id'], 'scene_id': rule['actions']['scene_id'],
             'message': f"Rule {rule['id']}: there is no scene {rule['actions']['scene_id']} yet"}
            for rule in rules if 'scene_id' in rule['actions'] and rule['actions']['scene_id'] not in known]


# ---- templates -----------------------------------------------------------------------------------
def _template(identifier, name, priority, source, window, **actions):
    return validate_rule({'id': identifier, 'name': name, 'priority': priority, 'source': source,
                          'window': window and dict(zip(WINDOW_FIELDS, window)), 'actions': actions})


TEMPLATES = (
    _template('late-night-spotify', 'Late-night Spotify', 20, 'spotify', ('22:00', '07:00', None),
              scene_id='late_night', max_volume_pct=35, default_volume_pct=20, max_play_minutes=90,
              cut_only_trim_db=-6, notes='Quiet, with less bass and a limited play time, while others sleep'),
    _template('vinyl-reference', 'Vinyl reference', 50, 'line_in', None,
              scene_id='reference', max_volume_pct=70, default_volume_pct=40, max_play_minutes=180,
              notes='No correction EQ, for a turntable with its own phono preamp on the line input'),
    _template('tv-speech-clarity', 'TV speech clarity', 40, 'optical', None,
              scene_id='speech_podcast', max_volume_pct=60, default_volume_pct=35, max_play_minutes=240,
              cut_only_trim_db=-3, notes='Clear voices for a television on the optical input'),
    _template('daytime-workshop', 'Daytime workshop', 100, 'any', ('08:00', '18:00', ['mon', 'tue', 'wed', 'thu', 'fri']),
              scene_id='background_ambient', max_volume_pct=55, default_volume_pct=30, max_play_minutes=240,
              notes='Background music that is easy to talk over on working days'),
)


def list_templates():
    """The built-in templates. Each one is a complete rule, whose id is the template id."""
    return copy.deepcopy(list(TEMPLATES))


def get_template(template_id):
    found = next((rule for rule in TEMPLATES if rule['id'] == template_id), None)
    if found is None:
        raise RuleNotFound('template', template_id)
    return copy.deepcopy(found)


def from_template(template_id, overrides=None):
    """A rule from a template. ``overrides`` has rule fields; ``window`` and ``actions`` are merged by field.

    A null window or action removes it.
    """
    rule, overrides = get_template(template_id), {} if overrides is None else overrides
    _fields(overrides, 'overrides', RULE_FIELDS)
    for field, value in overrides.items():
        merge = field in ('window', 'actions') and isinstance(value, dict)
        rule[field] = {**(rule[field] or {}), **value} if merge else value
    return validate_rule(rule)


def install_template(state_dir, template_id, overrides=None):
    return upsert_rule(state_dir, from_template(template_id, overrides))


# ---- evaluation ----------------------------------------------------------------------------------
def _minute(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def _coverage(rule):
    """The minutes of the week, from Monday 00:00, in which a rule applies: one bit for each."""
    window = rule['window']
    if window is None:
        return ALWAYS
    start, end = _minute(window['start_hhmm']), _minute(window['end_hhmm'])
    run = (1 << (end - start) % DAY_MINUTES) - 1
    mask = 0
    for day in window['days'] or DAYS:
        mask |= run << DAYS.index(day) * DAY_MINUTES + start
    return (mask | mask >> WEEK_MINUTES) & ALWAYS  # Sunday night continues on Monday


def _source_covers(rule, other):
    return rule['source'] in ('any', other['source'])


def _moment(at_time, day):
    """(HH:MM, day). What is missing comes from one reading of the local clock, or from a given datetime."""
    now = datetime.datetime.now()
    if isinstance(at_time, datetime.datetime):
        now = at_time.astimezone().replace(tzinfo=None) if at_time.tzinfo else at_time
        at_time = None
    elif isinstance(at_time, datetime.time):
        at_time = f'{at_time:%H:%M}'
    return (f'{now:%H:%M}' if at_time is None else _hhmm(at_time, 'at_time'),
            DAYS[now.weekday()] if day is None else _choice(day, 'day', DAYS))


def _merge_caps(actions, matched):
    """Tighten ``actions`` to the strictest cap of every matched rule. Returns what was changed."""
    clamps = []
    for field in CAP_FIELDS:
        values = {rule['id']: rule['actions'][field] for rule in matched if field in rule['actions']}
        if not values:
            continue
        strictest = min(values.values())
        if actions.get(field) != strictest:
            clamps.append({'field': field, 'from': actions.get(field), 'to': strictest,
                           'rule_ids': [key for key, value in values.items() if value == strictest],
                           'reason': 'the strictest limit of all matching rules applies'})
            actions[field] = strictest
        if field == 'max_volume_pct' and actions.get('default_volume_pct', 0) > strictest:
            clamps.append({'field': 'default_volume_pct', 'from': actions['default_volume_pct'], 'to': strictest,
                           'rule_ids': [key for key, value in values.items() if value == strictest],
                           'reason': 'the default volume cannot be above the volume limit'})
            actions['default_volume_pct'] = strictest
    return clamps


def _evaluate(rules, source, at_time, day, merge_safety_caps):
    bit = 1 << DAYS.index(day) * DAY_MINUTES + _minute(at_time)
    matched = [rule for rule in rules if rule['enabled'] and rule['source'] in ('any', source) and _coverage(rule) & bit]
    winner = matched[0] if matched else None
    actions = dict(winner['actions']) if winner else {}
    clamps = _merge_caps(actions, matched) if merge_safety_caps and len(matched) > 1 else []
    when = f'{source} on {day} at {at_time}'
    if winner is None:
        text = f'No enabled rule matches {when}.'
    else:
        text = f"Rule {winner['id']} (priority {winner['priority']}) applies to {when}"
        text += f', first of {len(matched)} matching rules.' if len(matched) > 1 else '; no other rule matches.'
        text += ''.join(f" {clamp['field']} is {clamp['to']:g} instead of "
                        + ('unset' if clamp['from'] is None else f"{clamp['from']:g}")
                        + f" because of {', '.join(clamp['rule_ids'])}." for clamp in clamps)
    return {'source': source, 'at_time': at_time, 'day': day, 'merge_safety_caps': merge_safety_caps,
            'matched_rules': copy.deepcopy(matched), 'winning_rule': copy.deepcopy(winner),
            'effective_actions': actions, 'safety_clamps': clamps, 'explanation': text}


def _boolean(value, field):
    if type(value) is not bool:
        raise RoutingError(f'{field}: must be true or false')
    return value


def evaluate_source(state_dir, source, at_time=None, day=None, merge_safety_caps=True):
    """Which rule applies to a source, and with what limits. Changes nothing.

    A specific source matches its own rules and those for ``any``; ``any`` matches only the latter.
    ``at_time`` is HH:MM, a time or a datetime (which also supplies the day); the default is now.
    """
    source = _choice(source, 'source', CANONICAL_SOURCES)
    at_time, day = _moment(at_time, day)
    _boolean(merge_safety_caps, 'merge_safety_caps')
    return _evaluate(list_rules(state_dir), source, at_time, day, merge_safety_caps)


def _conflict(first, second):
    """What is wrong between two enabled rules, the first of which comes first in the order; or None."""
    one, two = _coverage(first), _coverage(second)
    if not (_source_covers(first, second) or _source_covers(second, first)) or not one & two:
        return None
    high, low = first['id'], second['id']
    if first['priority'] == second['priority']:
        kind, severity = 'priority_tie', 'info' if first['actions'] == second['actions'] else 'warning'
        summary = (f"{high} and {low} overlap and both have priority {first['priority']}; "
                   f'{high} wins only because its id sorts first')
        advice = f'Give {high} and {low} different priorities'
    elif _source_covers(first, second) and one | two == one:
        kind, severity = 'shadowed_rule', 'warning'
        summary = (f"{low} (priority {second['priority']}) never wins: {high} (priority {first['priority']}) "
                   'always applies when it does')
        advice = (f"Give {low} a priority number below {first['priority']}, narrow {high}, or disable {low}. Until "
                  f'then {low} only adds its limits, when safety caps are merged')
    else:
        return None
    return {'kind': kind, 'severity': severity, 'rule_ids': [high, low], 'higher_rule_id': high, 'lower_rule_id': low,
            'sources': list(dict.fromkeys((first['source'], second['source']))), 'summary': summary,
            'recommendation': advice}


def detect_conflicts(state_dir):
    """Ties and shadowed rules among the enabled rules. Rules are compared in pairs: one that is only
    shadowed by several others together is not reported."""
    rules = list_rules(state_dir)
    enabled = [rule for rule in rules if rule['enabled']]
    conflicts = [found for index, first in enumerate(enabled) for second in enabled[index + 1:]
                 if (found := _conflict(first, second))]
    return {'rule_count': len(rules), 'enabled_count': len(enabled), 'conflict_count': len(conflicts),
            'conflicts': conflicts}


def _several(values, default, field, check):
    if values is None:
        return list(default)
    if not isinstance(values, (list, tuple)) or not values:
        raise RoutingError(f'{field}: a list with at least one value')
    return list(dict.fromkeys(map(check, values)))


def simulate_matrix(state_dir, sources=None, times=None, day=None, merge_safety_caps=True):
    """The result for every source at every time of one day (default: today). Changes nothing."""
    sources = _several(sources, SPECIFIC_SOURCES, 'sources', lambda item: _choice(item, 'sources', CANONICAL_SOURCES))
    times = _several(times, DEFAULT_TIMES, 'times', lambda item: _hhmm(item, 'times'))
    day = _moment(None, day)[1]
    _boolean(merge_safety_caps, 'merge_safety_caps')
    rules, matrix = list_rules(state_dir), []
    for source in sources:
        for at_time in times:
            result = _evaluate(rules, source, at_time, day, merge_safety_caps)
            winner, actions = result['winning_rule'] or {}, result['effective_actions']
            matrix.append({'source': source, 'time': at_time, 'winning_rule_id': winner.get('id'),
                           'winning_rule_name': winner.get('name'),
                           **{field: actions.get(field) for field in ACTION_FIELDS if field != 'notes'},
                           'safety_clamps': result['safety_clamps']})
    return {'day': day, 'sources': sources, 'times': times, 'matrix': matrix}


# ---- command line --------------------------------------------------------------------------------
def read_rule_file(path):
    """The JSON value in a file. RoutingError if there is none."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise RoutingError('--file: not a regular file', 'file_unreadable')
            data = stream.read(MAX_BYTES + 1)
    except OSError as error:
        raise RoutingError(f'--file: {error.strerror}', 'file_unreadable') from None
    if len(data) > MAX_BYTES:
        raise RoutingError(f'--file: larger than {MAX_BYTES} bytes', 'file_unreadable')
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise RoutingError('--file: not valid JSON', 'file_unreadable') from None


def rule_from_options(options, template=None):
    """A rule from flat options (those that are None were not given), on top of a template if there is one."""
    given = {key: value for key, value in options.items() if value is not None}
    rule = {key: given[key] for key in ('id', 'name', 'enabled', 'priority', 'source') if key in given}
    for group, fields in (('window', WINDOW_FIELDS), ('actions', ACTION_FIELDS)):
        if values := {key: given[key] for key in fields if key in given}:
            rule[group] = values
    return validate_rule(rule) if template is None else from_template(template, rule)


def error_payload(error):
    """{'code', 'message'} of an exception that ``run_action`` can raise."""
    if isinstance(error, OSError):
        return {'code': 'storage_failed', 'message': f'The state directory cannot be used: {error.strerror or "failed"}'}
    return {'code': getattr(error, 'code', 'invalid_rule'), 'message': str(error)}


def _split(text):
    return None if text is None else [item.strip() for item in text.split(',')]


def run_action(action, state_dir, args):
    """The JSON-ready report of one ``garage-audio routing`` action. Raises ValueError, LookupError or OSError."""
    if action == 'templates':
        return {'ok': True, 'templates': list_templates()}
    if action == 'list':
        rules = list_rules(state_dir)
        return {'ok': True, 'rule_count': len(rules), 'rules': rules, 'warnings': scene_warnings(state_dir, rules)}
    if action == 'add':
        options = {**args.rule_options(args), 'days': _split(args.days)}
        rule = read_rule_file(args.file) if args.file is not None else rule_from_options(options, args.template)
        saved, created = _save(state_dir, rule)
        return {'ok': True, 'created': created, 'rule': saved, 'warnings': scene_warnings(state_dir, [saved])}
    if action == 'remove':
        return {'ok': True, 'removed': delete_rule(state_dir, args.rule_id)}
    if action in ('enable', 'disable'):
        return {'ok': True, 'rule': set_rule_enabled(state_dir, args.rule_id, action == 'enable')}
    if action == 'conflicts':
        return {'ok': True, **detect_conflicts(state_dir)}
    merge = not args.no_merge_safety_caps
    if action == 'evaluate':
        return {'ok': True, **evaluate_source(state_dir, args.source, args.time, args.day, merge)}
    return {'ok': True, **simulate_matrix(state_dir, _split(args.sources), _split(args.times), args.day, merge)}


def _describe_actions(actions):
    parts = []
    if actions.get('scene_id') is not None: parts.append(f"scene {actions['scene_id']}")
    if actions.get('default_volume_pct') is not None: parts.append(f"volume {actions['default_volume_pct']}%")
    if actions.get('max_volume_pct') is not None: parts.append(f"at most {actions['max_volume_pct']}%")
    if actions.get('max_play_minutes') is not None: parts.append(f"{actions['max_play_minutes']} min")
    if actions.get('cut_only_trim_db') is not None: parts.append(f"{actions['cut_only_trim_db']:g} dB")
    return ', '.join(parts) or 'notes only'


def _describe_rule(rule):
    window, when = rule['window'], 'always'
    if window:
        when = f"{window['start_hhmm']}-{window['end_hhmm']} " + (','.join(window['days']) if window['days'] else 'daily')
    lines = [f"{rule['priority']:>4}  {rule['id']}  {rule['source']}  {when}" + ('' if rule['enabled'] else '  (disabled)'),
             f"      {rule['name']}: {_describe_actions(rule['actions'])}"]
    return lines + ([f"      {rule['actions']['notes']}"] if 'notes' in rule['actions'] else [])


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    lines = []
    if action in ('list', 'templates'):
        rules = report['rules' if action == 'list' else 'templates']
        lines = [line for rule in rules for line in _describe_rule(rule)] or ['There are no routing rules.']
    elif action == 'add':
        lines = ['Added:' if report['created'] else 'Replaced:', *_describe_rule(report['rule'])]
    elif action == 'remove':
        lines = [f"Removed {report['removed']['id']}."]
    elif action in ('enable', 'disable'):
        lines = [f"{report['rule']['id']} is {action}d."]
    elif action == 'evaluate':
        lines = [report['explanation']]
        if report['winning_rule']: lines.append(f"  {_describe_actions(report['effective_actions'])}")
    elif action == 'conflicts':
        lines = [f"{report['conflict_count']} conflicts among {report['enabled_count']} enabled rules "
                 f"({report['rule_count']} in total)."]
        for item in report['conflicts']:
            lines += [f"  {item['severity']}: {item['summary']} [{item['kind']}]", f"    {item['recommendation']}."]
    else:
        lines = [f"Dry run for {report['day']}. Nothing was changed."]
        for cell in report['matrix']:
            result = f"{cell['winning_rule_id']}: {_describe_actions(cell)}" if cell['winning_rule_id'] else 'no rule'
            limited = ' (limited by other rules)' if cell['safety_clamps'] else ''
            lines.append(f"  {cell['source']:<16}{cell['time']}  {result}{limited}")
    return '\n'.join(lines + [f"Note: {item['message']}." for item in report.get('warnings', ())])
