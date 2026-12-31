"""Integrity, drift and rollback audit of an archive of CamillaDSP snapshots (stdlib only).

``audit_snapshot_archive`` recomputes the SHA-256 of every archived configuration, runs ``dsp_linter`` on each of them
and on the live configuration, and compares the live one with the *active golden snapshot*: the newest golden snapshot
whose SHA-256 is correct. The first rule that applies gives ``classification``:

1. ``CORRUPT_HASH_MISMATCH``: any archived snapshot, golden or not, fails its SHA-256.
2. ``DRIFT_SAFETY_VIOLATION``: the live configuration has a linter violation, even if it equals the golden snapshot.
3. ``MATCH_CLEAN``: the live SHA-256 is that of the active golden snapshot.
4. ``DRIFT_SAFE_CUT_ONLY``: everything else, also if there is no golden snapshot to compare with.

``live_classification`` is the result of rules 2 to 4 alone, and an unsafe live configuration always sets the flag
``SAFETY_REGRESSION_ROLLBACK_REQUIRED``, so that a corrupt archive never hides it.

A rollback target is stricter than the active golden snapshot: it needs a correct SHA-256 and a linter report without
violations and without warnings. The SHA-256 finds damage and careless edits. It is no signature: whoever can change
both the text and the recorded hash is not noticed.

YAML is read with a strict subset reader. What it does not understand is a linter failure, never a guess.

Read-only: nothing here uses the network, writes a file, plays sound or applies a setting.
"""
import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime

from .crossover_designer_engine import dump_yaml
from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'dsp_snapshot_integrity'

CORRUPT_HASH_MISMATCH = 'CORRUPT_HASH_MISMATCH'
DRIFT_SAFETY_VIOLATION = 'DRIFT_SAFETY_VIOLATION'
MATCH_CLEAN = 'MATCH_CLEAN'
DRIFT_SAFE_CUT_ONLY = 'DRIFT_SAFE_CUT_ONLY'
CLASSIFICATIONS = (CORRUPT_HASH_MISMATCH, DRIFT_SAFETY_VIOLATION, MATCH_CLEAN, DRIFT_SAFE_CUT_ONLY)  # by precedence

ARCHIVED_SNAPSHOT_CORRUPT = 'ARCHIVED_SNAPSHOT_CORRUPT'
SAFETY_REGRESSION_ROLLBACK_REQUIRED = 'SAFETY_REGRESSION_ROLLBACK_REQUIRED'
LIVE_LINTER_WARN = 'LIVE_LINTER_WARN'
NO_ACTIVE_GOLDEN_SNAPSHOT = 'NO_ACTIVE_GOLDEN_SNAPSHOT'
LOW_GOLDEN_RETENTION_WARN = 'LOW_GOLDEN_RETENTION_WARN'
NO_VALID_ROLLBACK_TARGET = 'NO_VALID_ROLLBACK_TARGET'
FLAGS = (ARCHIVED_SNAPSHOT_CORRUPT, SAFETY_REGRESSION_ROLLBACK_REQUIRED, LIVE_LINTER_WARN, NO_ACTIVE_GOLDEN_SNAPSHOT,
         LOW_GOLDEN_RETENTION_WARN, NO_VALID_ROLLBACK_TARGET)

DEFAULT_MIN_GOLDEN_RETENTION = 2
RETENTION_FLOOR = 2                         # a smaller request does not lower it
MAX_SNAPSHOTS, MAX_ID, MAX_YAML_BYTES, MAX_YAML_DEPTH = 512, 128, 1024 * 1024, 32

SNAPSHOT_FIELDS = ('snapshot_id', 'created_at_utc', 'is_golden', 'yaml_text', 'recorded_sha256')
REQUIRED_FIELDS = ('snapshots', 'live_yaml_text')
OPTIONAL_FIELDS = ('min_golden_retention', 'allow_delete_last_golden', 'allow_unsafe_drift')


class SnapshotIntegrityError(ValueError):
    """A refusal with a stable ``code``. The command line turns it into exit status 2."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class YamlSubsetError(ValueError):
    """YAML outside the subset of ``parse_yaml``."""


# ---- YAML ----------------------------------------------------------------------------------------
_KEY = re.compile(r'''("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|\w[^:"'\[\]{}#]*?)\s*:(?:\s+(.*))?''')
_FLOW_ITEM = re.compile(r'''\s*("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,"'\[\]{}]+?)\s*(,|$)''')
_NUMBER = re.compile(r'[-+]?(?:(?:0|[1-9]\d*)(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?')
_NUMBER_LIKE = re.compile(r'[-+]?\.?\d[\d_]*(?:[.:]\d*)*|0[xXoO]\w+|[-+]?\.(?:inf|nan)', re.IGNORECASE)


def _without_comment(line):
    quote, at = None, 0
    while at < len(line):
        char, before = line[at], line[at - 1] if at else ' '
        if quote:
            if char == '\\' and quote == '"':
                at += 1
            elif char == quote:
                quote = None
        elif char in '"\'' and before in ' [,':
            quote = char
        elif char == '#' and before == ' ':
            return line[:at].rstrip()
        at += 1
    return line.rstrip()


def _scalar(text):
    if text.startswith('['):
        if not text.endswith(']'):
            raise YamlSubsetError('a list has to end on its own line')
        inner, items, at = text[1:-1].strip(), [], 0
        while at < len(inner):
            match = _FLOW_ITEM.match(inner, at)
            if not match or match[2] and match.end() == len(inner):
                raise YamlSubsetError('this list is not supported')
            items.append(_scalar(match[1]))
            at = match.end()
        return items
    if text == '{}':
        return {}
    if text.startswith('"'):
        try:
            return json.loads(text)
        except ValueError:
            raise YamlSubsetError('this quoted text is not supported') from None
    if text.startswith("'"):
        if not re.fullmatch(r"'(?:[^']|'')*'", text):
            raise YamlSubsetError('this quoted text is not supported')
        return text[1:-1].replace("''", "'")
    if text in ('true', 'True', 'TRUE', 'false', 'False', 'FALSE'):
        return text.lower() == 'true'
    if text in ('null', 'Null', 'NULL', '~'):
        return None
    if re.fullmatch(r'[-+]?(?:0|[1-9]\d{0,17})', text):
        return int(text)
    if _NUMBER.fullmatch(text):
        value = float(text)
        if not math.isfinite(value):
            raise YamlSubsetError('a number is too large')
        return value
    if _NUMBER_LIKE.fullmatch(text):        # octal, hexadecimal, 1_000: readers disagree about these
        raise YamlSubsetError(f'{text[:40]!r} is not a plain decimal number')
    if text[0] in '&*!|>{}]%@`,?#' or text[0] in '-:' and text[1:2] in ('', ' ') or ': ' in text \
            or ' #' in text or text[-1] == ':':
        raise YamlSubsetError(f'{text[:40]!r} is not supported')
    return text


def parse_yaml(text):
    """The dict of a CamillaDSP configuration in block style.

    Supported are nested maps and lists, ``[a, b]`` on one line, quoted and plain scalars, and comments. Anchors, tags,
    flow maps, multi-line text, tabs, duplicate keys and more than one document raise YamlSubsetError.
    """
    lines = []                              # [indent, content, line number]
    for number, raw in enumerate(text.split('\n'), 1):
        raw = raw[:-1] if raw.endswith('\r') else raw
        if not raw.isprintable():
            raise YamlSubsetError(f'line {number}: a tab or control character')
        line = _without_comment(raw)
        if line and not (line == '---' and not lines):
            lines.append([len(line) - len(line.lstrip(' ')), line.lstrip(' '), number])
    if not lines:
        raise YamlSubsetError('there is no content')

    def fail(at, reason):
        raise YamlSubsetError(f'line {lines[at][2]}: {reason}')

    def is_item(at):
        return lines[at][1] == '-' or lines[at][1].startswith('- ')

    def scalar(at, value):
        try:
            return _scalar(value)
        except YamlSubsetError as error:
            fail(at, error)

    def block(at, depth):
        if depth > MAX_YAML_DEPTH:
            fail(at, 'nested too deeply')
        indent = lines[at][0]
        if is_item(at):
            items = []
            while at < len(lines) and lines[at][0] == indent and is_item(at):
                rest = lines[at][1][1:].lstrip(' ')
                if not rest:
                    at += 1
                    if at == len(lines) or lines[at][0] <= indent:
                        fail(at - 1, 'an empty list item')
                    item, at = block(at, depth + 1)
                elif _KEY.fullmatch(rest) or rest.startswith('- '):
                    lines[at][0], lines[at][1] = indent + len(lines[at][1]) - len(rest), rest
                    item, at = block(at, depth + 1)
                else:
                    item, at = scalar(at, rest), at + 1
                items.append(item)
            return items, at
        found = {}
        while at < len(lines) and lines[at][0] == indent and not is_item(at):
            match = _KEY.fullmatch(lines[at][1])
            if not match:
                fail(at, 'not a "key: value" line')
            key = scalar(at, match[1]) if match[1][0] in '"\'' else match[1]
            if key in found:
                fail(at, f'the key {key[:40]!r} is there twice')
            if match[2]:
                found[key], at = scalar(at, match[2]), at + 1
                continue
            at += 1
            if at < len(lines) and (lines[at][0] > indent or lines[at][0] == indent and is_item(at)):
                found[key], at = block(at, depth + 1)
            else:
                found[key] = None
        return found, at

    config, end = block(0, 0)
    if end != len(lines):
        fail(end, 'the indentation does not fit')
    if not isinstance(config, dict):
        raise YamlSubsetError('the configuration is not a map')
    return config


# ---- hash and linter -----------------------------------------------------------------------------
def sha256_text(text):
    """The SHA-256 of the UTF-8 bytes of ``text``, exactly as it is: line ends and comments count."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def lint_yaml_text(text):
    """The ``violations`` and ``warnings`` of the DSP linter. Text that cannot be read is a violation, not an error."""
    try:
        report = lint_dsp_config(parse_yaml(text), max_gain_db=0.0)
    except YamlSubsetError as error:
        return {'violations': [f'The YAML cannot be read: {error}.'], 'warnings': []}
    except Exception as error:              # fail closed: what cannot be checked is not safe
        return {'violations': [f'The configuration cannot be checked ({type(error).__name__}).'], 'warnings': []}
    violations = list(report['violations'])
    if not report['ok'] and not violations:
        violations.append('The DSP linter does not pass this configuration.')
    return {'violations': violations, 'warnings': list(report['warnings'])}


# ---- request -------------------------------------------------------------------------------------
def _refuse(code, message):
    raise SnapshotIntegrityError(code, message)


def _fields(value, where, required, optional=()):
    if type(value) is not dict:
        _refuse('invalid_request', f'{where}: must be an object')
    unknown = [key for key in value if key not in required and key not in optional]
    if unknown:
        _refuse('unknown_field', f'{where}: unknown field {str(unknown[0])[:80]!r}')
    missing = [key for key in required if key not in value]
    if missing:
        _refuse('missing_field', f'{where}: {missing[0]} is missing')


def _yaml_text(value, where):
    if type(value) is not str:
        _refuse('invalid_request', f'{where}: must be a string')
    try:
        size = len(value.encode('utf-8'))
    except UnicodeEncodeError:
        _refuse('invalid_request', f'{where}: is not valid Unicode')
    if size > MAX_YAML_BYTES:
        _refuse('invalid_request', f'{where}: is larger than {MAX_YAML_BYTES} bytes')
    return value


def _check_snapshot(record, where):
    _fields(record, where, SNAPSHOT_FIELDS)
    name, created, recorded = record['snapshot_id'], record['created_at_utc'], record['recorded_sha256']
    if type(name) is not str or not name.strip() or len(name) > MAX_ID or not name.isprintable():
        _refuse('invalid_snapshot', f'{where}.snapshot_id: must be 1 to {MAX_ID} printable characters')
    try:
        if type(created) is not str or not re.fullmatch(r'[0-9]{4}(-[0-9]{2}){2}T[0-9]{2}(:[0-9]{2}){2}Z', created):
            raise ValueError
        datetime.strptime(created, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        _refuse('invalid_snapshot', f'{where}.created_at_utc: must be a UTC time such as 2026-01-31T18:30:00Z')
    if type(record['is_golden']) is not bool:
        _refuse('invalid_snapshot', f'{where}.is_golden: must be true or false')
    _yaml_text(record['yaml_text'], f'{where}.yaml_text')
    if type(recorded) is not str or not re.fullmatch(r'[0-9a-f]{64}', recorded):
        _refuse('malformed_sha256', f'{where}.recorded_sha256: must be exactly 64 lowercase hexadecimal digits')


def _check_request(payload):
    """The minimum retention of a valid request."""
    _fields(payload, 'request', REQUIRED_FIELDS, OPTIONAL_FIELDS)
    for name, why in (('allow_delete_last_golden', 'the last golden snapshot is the only way back'),
                      ('allow_unsafe_drift', 'a configuration that fails the DSP linter is never accepted')):
        value = payload.get(name, False)
        if type(value) is not bool:
            _refuse('invalid_request', f'{name}: must be true or false')
        if value:
            _refuse(f'{name}_refused', f'{name}: refused, {why}')
    retention = payload.get('min_golden_retention', DEFAULT_MIN_GOLDEN_RETENTION)
    if type(retention) is not int or retention < 1:
        _refuse('invalid_retention', 'min_golden_retention: must be a whole number of at least 1')
    snapshots = payload['snapshots']
    if type(snapshots) is not list:
        _refuse('invalid_request', 'snapshots: must be a list')
    if not snapshots:
        _refuse('empty_archive', 'snapshots: the archive is empty, so there is nothing to audit or to go back to')
    if len(snapshots) > MAX_SNAPSHOTS:
        _refuse('invalid_request', f'snapshots: more than {MAX_SNAPSHOTS}')
    seen = set()
    for index, record in enumerate(snapshots):
        _check_snapshot(record, f'snapshots[{index}]')
        if record['snapshot_id'] in seen:
            _refuse('duplicate_snapshot_id',
                    f"snapshots[{index}].snapshot_id: {record['snapshot_id']!r} is there twice")
        seen.add(record['snapshot_id'])
    if not _yaml_text(payload['live_yaml_text'], 'live_yaml_text').strip():
        _refuse('empty_live_config', 'live_yaml_text: is empty')
    return retention


# ---- audit ---------------------------------------------------------------------------------------
def _recommend(classification, live_state, active, target, corrupt, warned, low, wanted):
    back = f'roll back to {target}' if target else 'there is no valid golden snapshot to roll back to'
    parts = []
    if classification == CORRUPT_HASH_MISMATCH:
        parts.append(f"Do not restore {', '.join(corrupt)}: the SHA-256 does not match. Restore the file from another "
                     'backup or retire it, and find out what changed it.')
    if live_state == DRIFT_SAFETY_VIOLATION:
        parts.append(f'The live configuration fails the DSP linter: lower the volume and {back}.' if target else
                     f'The live configuration fails the DSP linter, and {back}: mute the system and repair the '
                     'configuration by hand until the linter passes.')
    elif live_state == DRIFT_SAFE_CUT_ONLY:
        parts.append(('The live configuration is not the active golden snapshot, but passes the DSP linter. ' if active
                      else 'There is no golden snapshot with a correct SHA-256 to compare the live configuration with; '
                           'it passes the DSP linter. ')
                     + 'Listen and measure, then promote it to a new golden snapshot'
                     + (f', or {back}.' if target else '.'))
    else:
        parts.append(f'The live configuration is the active golden snapshot {active}; no rollback is needed.')
        if warned:
            parts.append('It has linter warnings, though, so it does not count as a valid rollback target. Fix them '
                         'and archive the result as a new golden snapshot.')
    if low:
        parts.append(f'Keep at least {wanted} valid golden snapshots, and delete none until then.')
    return ' '.join(parts)


def audit_snapshot_archive(payload):
    """Audit an archive of snapshots and the live configuration; the module text has the rules.

    Required are ``snapshots``, a list of dicts with exactly SNAPSHOT_FIELDS, and ``live_yaml_text``. Optional are
    ``min_golden_retention`` (2; the floor stays 2) and ``allow_delete_last_golden`` and ``allow_unsafe_drift``, which
    are refused unless false. An unsafe or malformed request raises SnapshotIntegrityError.

    Snapshots are reported in the given order. The newest one has the highest ``created_at_utc``, then the highest id.
    """
    retention = _check_request(payload)
    wanted = max(RETENTION_FLOOR, retention)
    rows, goldens = [], []
    for record in payload['snapshots']:
        computed, lint = sha256_text(record['yaml_text']), lint_yaml_text(record['yaml_text'])
        sha_ok, lint_ok = computed == record['recorded_sha256'], not lint['violations'] and not lint['warnings']
        rows.append({'id': record['snapshot_id'], 'created_at_utc': record['created_at_utc'],
                     'is_golden': record['is_golden'], 'sha256_ok': sha_ok,
                     'recorded_sha256': record['recorded_sha256'], 'computed_sha256': computed,
                     'linter_ok': lint_ok, 'linter_violations': len(lint['violations']),
                     'linter_warnings': len(lint['warnings']), 'linter_messages': lint['violations'] + lint['warnings'],
                     'valid': sha_ok and lint_ok})
    for row in sorted(rows, key=lambda row: (row['created_at_utc'], row['id']), reverse=True):
        if row['is_golden']:
            goldens.append(row)
    active = next((row for row in goldens if row['sha256_ok']), None)
    valid = [row for row in goldens if row['valid']]
    target = valid[0]['id'] if valid else None
    corrupt = [row['id'] for row in rows if not row['sha256_ok']]

    live_sha, live = sha256_text(payload['live_yaml_text']), lint_yaml_text(payload['live_yaml_text'])
    if live['violations']:
        live_state = DRIFT_SAFETY_VIOLATION
    elif active and live_sha == active['computed_sha256']:
        live_state = MATCH_CLEAN
    else:
        live_state = DRIFT_SAFE_CUT_ONLY
    classification = CORRUPT_HASH_MISMATCH if corrupt else live_state
    raised = {ARCHIVED_SNAPSHOT_CORRUPT: corrupt, SAFETY_REGRESSION_ROLLBACK_REQUIRED: live['violations'],
              LIVE_LINTER_WARN: live['warnings'], NO_ACTIVE_GOLDEN_SNAPSHOT: active is None,
              LOW_GOLDEN_RETENTION_WARN: len(valid) < wanted, NO_VALID_ROLLBACK_TARGET: not valid}
    return {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'classification': classification,
        'live_classification': live_state, 'flags': [flag for flag in FLAGS if raised[flag]],
        'live_sha256': live_sha, 'live_linter_violations': len(live['violations']),
        'live_linter_warnings': len(live['warnings']), 'live_linter_messages': live['violations'] + live['warnings'],
        'active_golden_snapshot_id': active and active['id'],
        'active_golden_sha256': active and active['computed_sha256'],
        'snapshots': rows, 'corrupt_snapshot_ids': corrupt, 'valid_golden_count': len(valid),
        'required_golden_count': wanted, 'recommended_rollback_target_id': target,
        'recommendation': _recommend(classification, live_state, active and active['id'], target, corrupt,
                                     bool(live['warnings']), len(valid) < wanted, wanted),
        'read_only': True, 'applied': False}


def rollback_yaml(payload):
    """The text of the recommended rollback target, unchanged. Without one this raises ``no_valid_rollback_target``."""
    target = audit_snapshot_archive(payload)['recommended_rollback_target_id']
    if target is None:
        _refuse('no_valid_rollback_target', 'no golden snapshot has both a correct SHA-256 and a clean linter report')
    return next(record['yaml_text'] for record in payload['snapshots'] if record['snapshot_id'] == target)


# ---- presets -------------------------------------------------------------------------------------
def _garage_yaml(cuts, delay_ms=4.5, ceiling_dbfs=-3.0):
    """Two main speakers and a subwoofer: cuts, an 80 Hz crossover, and a limiter at the end of every output."""
    def filters(kind, **parameters):
        return {'type': kind, 'parameters': parameters}

    names = [f'room_cut_{index}' for index in range(1, len(cuts) + 1)]
    bank = {name: filters('Biquad', type='Peaking', freq=freq, gain=gain, q=q)
            for name, (freq, gain, q) in zip(names, cuts)}
    bank['main_highpass'] = filters('BiquadCombo', type='LinkwitzRileyHighpass', freq=80.0, order=4)
    bank['sub_lowpass'] = filters('BiquadCombo', type='LinkwitzRileyLowpass', freq=80.0, order=4)
    bank['sub_delay'] = filters('Delay', delay=delay_ms, unit='ms')
    bank['output_limiter'] = filters('Limiter', clip_limit=ceiling_dbfs, soft_clip=False)
    steps = [(0, names), (1, names), None, (0, ['main_highpass', 'output_limiter']),
             (1, ['main_highpass', 'output_limiter']), (2, ['sub_lowpass', 'sub_delay', 'output_limiter'])]
    routes = ({0: 0.0}, {1: 0.0}, {0: -6.0206, 1: -6.0206})
    return dump_yaml({
        'devices': {'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': 'S32_LE'},
                    'playback': {'type': 'Alsa', 'channels': 3, 'device': 'hw:0', 'format': 'S32_LE'}},
        'filters': bank,
        'mixers': {'split': {'channels': {'in': 2, 'out': 3}, 'mapping': [
            {'dest': dest, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in route.items()]}
            for dest, route in enumerate(routes)]}},
        'pipeline': [{'type': 'Filter', 'channels': [step[0]], 'names': list(step[1])} if step
                     else {'type': 'Mixer', 'name': 'split'} for step in steps]})


def _snapshot(name, created, text, golden=True):
    return {'snapshot_id': name, 'created_at_utc': created, 'is_golden': golden, 'yaml_text': text,
            'recorded_sha256': sha256_text(text)}


def _archive():
    """Three golden snapshots and a work in progress, oldest first."""
    first, second = (57.2, -5.0, 4.0), (114.3, -3.5, 5.0)
    return [_snapshot('golden-2026-01-first-tune', '2026-01-10T18:00:00Z', _garage_yaml([first])),
            _snapshot('golden-2026-03-second-mode', '2026-03-14T17:30:00Z', _garage_yaml([first, second])),
            _snapshot('trial-2026-04-longer-delay', '2026-04-02T20:15:00Z',
                      _garage_yaml([first, second], delay_ms=5.25), golden=False),
            _snapshot('golden-2026-05-harshness-cut', '2026-05-23T16:45:00Z',
                      _garage_yaml([first, second, (3150.0, -2.0, 1.4)]))]


def _match_clean():
    archive = _archive()
    return {'snapshots': archive, 'live_yaml_text': archive[-1]['yaml_text']}


def _safe_drift():
    return {'snapshots': _archive(), 'live_yaml_text': _garage_yaml(
        [(57.2, -6.0, 4.0), (114.3, -3.5, 5.0), (3150.0, -2.0, 1.4)])}


def _unsafe_live():
    return {'snapshots': _archive(), 'live_yaml_text': _garage_yaml(
        [(57.2, 6.0, 4.0), (114.3, -3.5, 5.0), (3150.0, -2.0, 1.4)], ceiling_dbfs=3.0)}


def _corrupt_newest():
    request = _match_clean()
    newest = request['snapshots'][-1]
    newest['yaml_text'] = newest['yaml_text'].replace('clip_limit: -3.0', 'clip_limit: 3.0')
    return request


def _delete_last_golden():
    return {**_match_clean(), 'allow_delete_last_golden': True}


def _malformed_sha256():
    request = _match_clean()
    request['snapshots'][-1]['recorded_sha256'] = request['snapshots'][-1]['recorded_sha256'][:40]
    return request


DEFAULT_PRESET = 'golden_match_clean_3_backups'
_PRESETS = {
    DEFAULT_PRESET: (_match_clean, 'The newest of three golden snapshots is running.'),
    'live_drifted_safe_cut_only': (_safe_drift, 'One room cut was deepened by 1 dB since the last golden snapshot.'),
    'live_safety_violation_needs_rollback': (
        _unsafe_live, 'A cut became a +6 dB boost and the limiter went to +3 dBFS.'),
    'corrupt_archive_fallback_to_older_golden': (
        _corrupt_newest, 'The file of the newest golden snapshot was altered.'),
    'unsafe_delete_last_golden': (_delete_last_golden, 'Asks for permission to delete the last golden snapshot.'),
    'unsafe_malformed_sha256': (_malformed_sha256, 'A recorded SHA-256 was cut off after 40 digits.')}
PRESETS = tuple(_PRESETS)


def preset_request(name):
    """A new copy of the request of a preset."""
    if type(name) is not str or name not in _PRESETS:
        _refuse('unknown_preset', f"preset: must be one of {', '.join(PRESETS)}")
    return _PRESETS[name][0]()


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _refuse('invalid_argument', message)


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.dsp_snapshot_integrity_engine', allow_abbrev=False,
                     description='Integrity, drift and rollback audit of CamillaDSP snapshots. Read-only.',
                     epilog='Exit status: 0 audited, whatever the result, 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)} (default {DEFAULT_PRESET})")
    parser.add_argument('--json', action='store_true', help='print one JSON object')
    parser.add_argument('--emit-yaml', action='store_true', help='print the YAML of the recommended rollback target')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and their results')
    return parser


def _preset_rows():
    rows = []
    for name, (build, text) in _PRESETS.items():
        try:
            result, code = audit_snapshot_archive(build())['classification'], None
        except SnapshotIntegrityError as error:
            result, code = 'REFUSED', error.code
        rows.append({'name': name, 'result': result, 'error_code': code, 'description': text})
    return rows


def format_report(report):
    """The report as text."""
    active, target = report['active_golden_snapshot_id'], report['recommended_rollback_target_id']
    lines = [f"DSP snapshot integrity: {report['classification']}",
             f"  Flags            {', '.join(report['flags']) or 'none'}",
             f"  Live             {report['live_classification']}, {report['live_linter_violations']} violations, "
             f"{report['live_linter_warnings']} warnings",
             f"  Live SHA-256     {report['live_sha256']}",
             f"  Active golden    {active or 'none'}",
             f"  Golden SHA-256   {report['active_golden_sha256'] or 'none'}",
             f"  Valid golden     {report['valid_golden_count']} of at least {report['required_golden_count']}",
             f"  Rollback target  {target or 'none'}", 'Snapshots:']
    for row in report['snapshots']:
        lines.append(f"  {'VALID' if row['valid'] else 'BAD':<5}  {'golden' if row['is_golden'] else 'other':<6}  "
                     f"{row['created_at_utc']}  {row['id']}  sha256 {'ok' if row['sha256_ok'] else 'MISMATCH'}, "
                     f"{row['linter_violations']} violations, {row['linter_warnings']} warnings")
    if report['live_linter_messages']:
        lines += ['Live linter messages:', *(f'  - {text}' for text in report['live_linter_messages'])]
    return '\n'.join([*lines, f"Recommendation: {report['recommendation']}",
                      'Read-only: nothing was changed and no sound was played.'])


def _run(argv):
    args = _parser().parse_args(argv)
    if args.emit_yaml and (args.json or args.list_presets) or args.list_presets and args.preset is not None:
        _refuse('invalid_argument', '--emit-yaml goes only with --preset, and --list-presets only with --json')
    if args.list_presets:
        rows = _preset_rows()
        if args.json:
            return json.dumps({'presets': rows, 'default': DEFAULT_PRESET, 'read_only': True}, indent=2) + '\n'
        return ''.join(f"{row['name']:<41} {row['result']:<23} {row['description']}\n" for row in rows)
    name = DEFAULT_PRESET if args.preset is None else args.preset
    request = preset_request(name)
    if args.emit_yaml:
        return rollback_yaml(request)
    report = {'preset': name, **audit_snapshot_archive(request)}
    return (json.dumps(report, indent=2) if args.json else format_report(report)) + '\n'


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        text = _run(argv)
    except SnapshotIntegrityError as error:
        if '--json' in argv:
            print(json.dumps({'error': {'code': error.code, 'message': error.message}, 'read_only': True,
                              'applied': False}, indent=2))
        else:
            print(f'error [{error.code}]: {error.message}', file=sys.stderr)
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
