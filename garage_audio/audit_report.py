"""A share-safe audit of the stored speaker-safety, acoustic and automation state (stdlib only).

``generate_audit_report`` reads the state files, checks every stored value against the hard limits and
returns one JSON-ready report; ``render_audit_markdown`` turns it into Markdown; ``write_audit_report``
stores either form in a private file. State files are only read. Nothing plays, applies or contacts anything.

Limits are not defined here: they come from the modules that enforce them. The stores refuse a file with an
unsafe value as a whole, so this module reads the raw records as well and can say which value is wrong.

Every text goes through ``sanitize``: anything that names a host, a person or a credential becomes
``[redacted]``. Notes, descriptions and record ids are never copied. ``share_safe`` is the result of a second
scan of the finished JSON and Markdown.
"""
import datetime
import json
import os
import re
import secrets
import stat
import unicodedata
from pathlib import Path

from . import acoustic_history, agent_guard, audio_config, audio_device, dsp_snapshots, guided_tuning
from . import listening_scenes, profile_bundles, source_routing, support_bundle
from ._version import version
from .audio_measure import HARD_CAP_DBFS, IDENTIFY_MAX_DBFS

FORMAT, SCHEMA_VERSION = 'garage-audio-audit-report', 1
DOMAINS = {'safety': 'Speaker safety and policy compliance', 'acoustics': 'Acoustic health and drift',
           'automation': 'Scenes and source routing', 'sanitization': 'Shareability and sanitization'}
SEVERITIES = ('critical', 'error', 'warning', 'info')
PENALTY = {'critical': 25, 'error': 10, 'warning': 8, 'info': 2}
MAX_FINDINGS = 200  # the most severe ones are kept; the score and the counts cover all of them
MAX_DEPTH, MAX_SHOWN, MAX_PATH = 40, 80, 160
FORMATS = ('markdown', 'json')
SESSION_FILE, PROFILE_DIRECTORY = guided_tuning.SESSION_FILE, guided_tuning.PROFILE_DIRECTORY
STATE_FILES = {profile_bundles.SNAPSHOTS_FILE, profile_bundles.SCENES_FILE, source_routing.FILE_NAME,
               acoustic_history.DEFAULT_FILENAME, SESSION_FILE, guided_tuning.PREVIOUS_FILE}
MAX_PROFILES = profile_bundles.MAX_ITEMS['guided_tuning_profiles']
UNUSABLE = (OSError, *profile_bundles.BAD_CONTENT)  # what reading damaged state can raise


# ---- sanitization --------------------------------------------------------------------------------
REDACTED = agent_guard.REDACTED
# On top of the rules of profile_bundles, source_routing, support_bundle and agent_guard.
MORE_PRIVATE = (
    re.compile(r'(?i)/(?:home|users)/[^\s"<>]+'),  # wherever it starts, also in the middle of a word
    re.compile(r'(?i)(?<![\w-])(?:[\w-]+\.)+(?:local|localdomain|localhost|lan|internal|intranet|home|home\.arpa'
               r'|ts\.net)(?![\w-])'),
    re.compile(r'(?i)(?<![0-9a-f])[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}(?![0-9a-f])'),  # MAC address, dotted
    re.compile(r'(?i)(?<![0-9a-z])[0-9a-f]{24,}(?![0-9a-z])'),
    re.compile(r'(?i)\bbearer[\s:=]+\S+'),
    re.compile(r'(?i)(?:token|passw(?:or)?d|secret|api[ _-]?key|credential)s?\s+(?:is\s+)?(?=\S*\d)\S+'),
    re.compile(r'(?<![A-Za-z0-9])(?:[spr]k_(?:live|test)_|hf_|npm_|pypi-|dop_v1_)[A-Za-z0-9_-]{8,}'),
    re.compile(r'-----BEGIN .*'),
)
PRIVATE = (*(pattern for _, pattern, _ in support_bundle.EXTRA), support_bundle.ACCOUNT[1],
           *(pattern for _, pattern in source_routing.PRIVATE_TEXT),
           agent_guard._SECRET_PAIR, agent_guard._BEARER, agent_guard._JWT, agent_guard._URL_PASSWORD,
           agent_guard._PROVIDER_KEY, *MORE_PRIVATE)


def _spans(text):
    """(start, end) of everything private in a text, merged and in order."""
    found = [(start, end) for _, start, end in profile_bundles._host_values(text)]
    if len(text) <= profile_bundles.MAX_TEXT:  # a longer text is private as a whole
        found += [match.span() for pattern in PRIVATE for match in pattern.finditer(text)]
    merged = []
    for start, end in sorted(span for span in found if span[0] < span[1]):
        if merged and start <= merged[-1][1]: merged[-1][1] = max(end, merged[-1][1])
        else: merged.append([start, end])
    return merged


class _Sanitizer:
    """Masks private values and counts them."""

    def __init__(self):
        self.count = 0

    def mask(self, text):
        for _ in range(5):  # what remains around a mask can match once more
            spans = _spans(text)
            if not spans: return text
            self.count += len(spans)
            parts, position = [], 0
            for start, end in spans:
                parts += [text[position:start], REDACTED]
                position = end
            text = ''.join([*parts, text[position:]])
        return REDACTED if _spans(text) else text

    def deep(self, value):
        """A copy with every string masked, keys included. The value of a credential key goes as a whole."""
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                name = base = self.mask(str(key))
                number = 2
                while name in out: name, number = f'{base} ({number})', number + 1
                if acoustic_history._SECRET_KEY.search(str(key).strip()) and item is not None \
                        and not isinstance(item, bool) and item != REDACTED:
                    self.count += 1
                    item = REDACTED
                out[name] = self.deep(item)
            return out
        if isinstance(value, (list, tuple)): return [self.deep(item) for item in value]
        return self.mask(value) if isinstance(value, str) else value

    def lines(self, text):
        return '\n'.join(map(self.mask, text.split('\n')))

    def shown(self, value):
        """Stored text as a report may quote it: one short line, without invisible characters."""
        if not isinstance(value, str) or not value.strip(): return '(unnamed)'
        # First, because an invisible or a fullwidth character inside an address would hide it.
        text = ''.join(c for c in unicodedata.normalize('NFKC', ' '.join(value.split()))
                       if unicodedata.category(c) not in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp')
                       and c not in dsp_snapshots.INVISIBLE)
        # Masked before it is cut, because a cut value might not be recognized. Then no \ or " remains, which
        # would be escaped differently in JSON and in Markdown.
        text = self.mask(self.mask(text).replace('\\', '/').replace('"', "'"))
        return text if len(text) <= MAX_SHOWN else text[:MAX_SHOWN - 1] + '…'


def sanitize(value):
    """(a copy of a JSON value without private strings, the number of redactions). Keys are included."""
    sanitizer = _Sanitizer()
    return sanitizer.deep(value), sanitizer.count


def _strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value: yield from _strings(item)
    elif isinstance(value, str):
        yield value


def is_share_safe(report, markdown=''):
    """Does no string of the serialized report and no line of the Markdown match a private pattern?"""
    strings = _strings(json.loads(json.dumps(report, allow_nan=False)))
    return not any(map(_spans, (*strings, *markdown.split('\n'))))


# ---- reading -------------------------------------------------------------------------------------
class _Unreadable(ValueError):
    """Why a state file cannot be used. The message holds no path and no content."""


def _open(name, flags, directory=None):
    """A descriptor, or None when there is no such file. A symbolic link is refused, never followed."""
    try:
        return os.open(name, flags | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise _Unreadable(f'it is a symbolic link or cannot be opened ({error.strerror})') from None


def _too_deep(value):
    level = [value]
    for _ in range(MAX_DEPTH):
        level = [item for part in level if isinstance(part, (dict, list))
                 for item in (part.values() if isinstance(part, dict) else part)]
        if not level: return False
    return True


def _read(fd, name, limit):
    """The JSON object in a file of the directory, or None when there is no such file."""
    handle = None if fd is None else _open(name, 0, fd)
    if handle is None: return None
    try:
        with os.fdopen(handle, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode): raise _Unreadable('it is not a regular file')
            data = stream.read(limit + 1)
    except OSError as error:
        raise _Unreadable(f'it cannot be read ({error.strerror})') from None
    if len(data) > limit: raise _Unreadable(f'it is larger than {limit} bytes')
    try:
        value = json.loads(data)  # NaN passes here, and is then reported by the check of its field
    except (ValueError, RecursionError):
        raise _Unreadable('it is not valid JSON') from None
    if not isinstance(value, dict) or _too_deep(value): raise _Unreadable('it has an unknown structure')
    return value


# ---- hard limits ---------------------------------------------------------------------------------
# Fields with the meaning of one that profile_bundles._hard_field knows.
ALIASES = {'max_play_minutes': 'duration_minutes', 'play_minutes': 'duration_minutes',
           'default_volume_pct': 'max_volume_pct', 'volume_pct': 'max_volume_pct', 'cut_only_trim_db': 'trim_db',
           'limiter_active': 'limiter_enabled', 'limiter_present': 'limiter_enabled',
           'limiter_disabled': 'limiter_bypass'}
TITLES = {
    'eq_boost': ('EQ boost', 'Replace the gain by a cut (0 dB or less), or delete the record'),
    'trim_boost': ('Level trim above 0 dB', 'Set the trim to 0 dB or less, or delete the record'),
    'headroom_weakened': ('Headroom too small', 'Set headroom_db to -6 dB or less'),
    'duration_out_of_range': ('Play time outside the limit',
                              'Use a whole number of minutes from %d to %d' % profile_bundles.DURATION_MINUTES),
    'volume_ceiling_out_of_range': ('Volume limit out of range',
                                    'Use a whole number from %d to %d' % profile_bundles.VOLUME_CEILING),
    'tweeter_highpass_low': ('Tweeter high-pass below the protection floor',
                             f'Raise the tweeter high-pass to {audio_config.TWEETER_HIGHPASS_MIN_HZ} Hz or more'),
    'limiter_weakened': ('Limiter off, bypassed or out of range',
                         'Keep the protection limiter on, at %g to %g dBFS' % audio_device.LIMITER_DB),
    'measurement_level_high': ('Measurement level above the cap', f'Use {HARD_CAP_DBFS:g} dBFS or less'),
    'identify_level_high': ('Identify level above the cap', f'Use {IDENTIFY_MAX_DBFS:g} dBFS or less'),
}
BOUNDS = {'eq_gain_max_db': 0.0, 'trim_max_db': 0.0, 'headroom_max_db': -6.0,
          'limiter_db': list(audio_device.LIMITER_DB), 'tweeter_highpass_min_hz': audio_config.TWEETER_HIGHPASS_MIN_HZ,
          'measurement_level_max_dbfs': HARD_CAP_DBFS, 'identify_level_max_dbfs': IDENTIFY_MAX_DBFS,
          'play_minutes': list(profile_bundles.DURATION_MINUTES), 'volume_pct': list(profile_bundles.VOLUME_CEILING)}


def _violations(value, path=''):
    """[(code, path, message)] of every field at or below a value that breaks a hard limit."""
    found = []

    def report(code, where, message):
        found.append((code, where, message))

    def visit(value, path):
        if isinstance(value, list):
            for index, item in enumerate(value): visit(item, f'{path}[{index}]')
        if not isinstance(value, dict): return
        for key, item in value.items():
            where, name = f'{path}.{profile_bundles._part(key)}'.lstrip('.'), key.lower()
            name = ALIASES.get(name, name)
            if name == 'sub_trim' and isinstance(item, dict):  # the record of an active scene
                for part in ('own', 'applied'):
                    profile_bundles._hard_field('trim_db', item.get(part), f'{where}.{part}', report)
            else:
                profile_bundles._hard_field(name, item, where, report)
            if name in ('limiter', 'protection') and isinstance(item, dict):
                for part in ('enabled', 'active'):
                    if item.get(part, True) is not True:
                        report('limiter_weakened', f'{where}.{part}', 'the limiter cannot be switched off')
            if name.endswith('dbfs') and item is not None and ('level' in name or 'identify' in name):
                identify = 'identify' in name
                cap = IDENTIFY_MAX_DBFS if identify else HARD_CAP_DBFS
                if not (profile_bundles._number(item) and item <= cap):
                    report('identify_level_high' if identify else 'measurement_level_high', where,
                           f'the level must be a number at or below {cap:g} dBFS')
            visit(item, where)
    visit(value, path)
    return found


# ---- the audit -----------------------------------------------------------------------------------
class _Audit:
    def __init__(self, state_dir, fd):
        self.state_dir, self.fd = Path(state_dir), fd
        self.text, self.findings = _Sanitizer(), []
        self.sources = dict.fromkeys(('dsp_snapshots', 'listening_scenes', 'source_routing', 'acoustic_history',
                                      'guided_tuning'), 'not_configured')

    def add(self, domain, code, severity, title, detail, recommendation):
        self.findings.append({'id': f'{domain}.{code}', 'domain': domain, 'severity': severity, 'title': title,
                              'detail': detail[:1].upper() + detail[1:], 'recommendation': recommendation})

    def failed(self, domain, source, name, reason):
        self.sources[source] = 'error'
        self.add(domain, f'source_error.{source}', 'error', 'State file cannot be used',
                 f'{name} was not audited: {reason}',
                 'Check the file and its permissions, or move a damaged file away. It was left as it is')

    def limits(self, code, what, value, path=''):
        """One critical finding for each limit that a record breaks. Returns how many."""
        grouped = {}
        for problem, where, message in _violations(value, path):
            grouped.setdefault(problem, []).append((where, message))
        for problem, places in grouped.items():
            where, message = places[0]
            where = where if len(where) <= MAX_PATH else '…' + where[-MAX_PATH:]
            more = f' and {len(places) - 1} more' if len(places) > 1 else ''
            self.add('safety', f'{problem}.{code}', 'critical', TITLES[problem][0],
                     f'{message} ({where}{more}), in {what}', TITLES[problem][1])
        return len(grouped)

    def records(self, domain, source, name, limit, key):
        """The document of a store and its records, checked no further than that; None without a usable file."""
        try:
            data = _read(self.fd, name, limit)
            if data is None: return None
            if not isinstance(data.get(key), list): raise _Unreadable('it has an unknown structure')
        except _Unreadable as error:
            self.failed(domain, source, name, error)
            return None
        self.sources[source] = 'configured'
        return data

    def accepted(self, domain, source, name, broken, load):
        """What the owner of a file returns for it. None when it refuses the file, which is a finding of its own
        unless a broken limit explains it already."""
        try:
            return load()
        except UNUSABLE:
            if not broken:
                self.failed(domain, source, name, 'the program refuses it, because a record is not valid or the file '
                            'or its directory is not private (modes 600 and 700)')
            return None

    def named(self, kind, number, record):
        name = record.get('name') if isinstance(record, dict) else None
        return f'{kind} {number} named "{self.text.shown(name)}"'

    def snapshots(self):
        name = profile_bundles.SNAPSHOTS_FILE
        data = self.records('safety', 'dsp_snapshots', name, dsp_snapshots.MAX_BYTES, 'snapshots')
        if data is None: return 0
        broken = 0
        for number, record in enumerate(data['snapshots'], 1):
            code, what = f'dsp_snapshot.{number:02}', self.named('DSP snapshot', number, record)
            found = self.limits(code, what, record)
            broken += found
            if not found and isinstance(record, dict): self.configuration(code, what, record.get('configuration'))
        self.accepted('safety', 'dsp_snapshots', name, broken, dsp_snapshots.SnapshotStore(self.state_dir / name).list)
        return len(data['snapshots'])

    def configuration(self, code, what, spec):
        try:
            audio_config.validate_spec(spec, audio_config.MAX_CHANNELS)
        except UNUSABLE as error:
            reason = str(error) if isinstance(error, ValueError) else 'unknown structure'
            self.add('safety', f'invalid_configuration.{code}', 'warning', 'Configuration would be refused',
                     f'{reason}, in {what}', 'Delete this record and save the present configuration again')

    def guided(self):
        """The guided-tuning session and its saved profiles. Returns the number of records."""
        count = 0
        try:
            session = _read(self.fd, SESSION_FILE, guided_tuning.MAX_BYTES)
        except _Unreadable as error:
            self.failed('safety', 'guided_tuning', SESSION_FILE, error)
        else:
            if session is not None:
                count = 1
                self.sources['guided_tuning'] = 'configured'
                what, analysis = 'the guided-tuning record', session.get('analysis')
                self.limits('guided_tuning', what, {
                    **{key: session.get(key) for key in ('measurement_level_dbfs', 'identify_level_dbfs')},
                    'analysis': analysis.get('recommended_filters') if isinstance(analysis, dict) else None})
                self.states('guided_tuning', what, {'baseline': session.get('baseline'),
                                                    'candidate': session.get('candidate')})
        return count + self.guided_profiles()

    def guided_profiles(self):
        try:
            folder = None if self.fd is None else _open(PROFILE_DIRECTORY, os.O_DIRECTORY, self.fd)
            if folder is None: return 0
        except _Unreadable as error:
            self.failed('safety', 'guided_tuning', PROFILE_DIRECTORY, error)
            return 0
        try:
            names = sorted(name for name in os.listdir(folder)
                           if re.fullmatch(guided_tuning.PROFILE_NAME.pattern + r'(?:\.snapshot)?\.json', name))
            failures = []
            if len(names) > 2 * MAX_PROFILES: failures.append('there are too many files; the rest was not read')
            names = names[:2 * MAX_PROFILES]
            if names and self.sources['guided_tuning'] != 'error': self.sources['guided_tuning'] = 'configured'
            for number, name in enumerate(names, 1):
                what = f'guided-tuning profile file {number} named "{self.text.shown(name.removesuffix(".json"))}"'
                try:
                    record = _read(folder, name, guided_tuning.MAX_BYTES)
                except _Unreadable as error:
                    failures.append(f'{what}: {error}')
                    continue
                if record is None: continue  # deleted since
                states = {'': record}
                if not name.endswith('.snapshot.json'): states['baseline'] = record.get('baseline')
                self.states(f'guided_profile.{number:03}', what, states)
        finally:
            os.close(folder)
        if failures:
            more = f' (and {len(failures) - 1} more)' if len(failures) > 1 else ''
            self.failed('safety', 'guided_tuning', PROFILE_DIRECTORY, failures[0] + more)
        return len(names)

    def states(self, code, what, holders):
        """Check complete DSP states: here the protection is stored, so the limiter must be in it."""
        for name, holder in holders.items():
            if holder is None: continue
            where, part = f'{name}.state'.lstrip('.'), f'{code}.{name}'.rstrip('.')
            state = holder.get('state') if isinstance(holder, dict) else None
            if self.limits(part, what, state, where): continue
            protection = state.get('protection') if isinstance(state, dict) else None
            if isinstance(state, dict) and not (isinstance(protection, dict) and 'limiter_db' in protection):
                self.add('safety', f'limiter_missing.{part}', 'critical', 'No limiter in a complete DSP state',
                         f'the protection limiter is missing ({where}), in {what}', TITLES['limiter_weakened'][1])
                continue
            try:
                guided_tuning.check_dsp_state(state)
            except UNUSABLE as error:
                reason = str(error) if isinstance(error, guided_tuning.GuidedTuningError) else 'unknown structure'
                self.add('safety', f'invalid_configuration.{part}', 'warning', 'Configuration would be refused',
                         f'{reason} ({where}), in {what}', 'Start guided tuning again; do not restore this record')

    def scenes(self):
        """(section of the report, number of custom scenes)"""
        name = profile_bundles.SCENES_FILE
        section = {'builtin_scenes': len(listening_scenes.BUILTINS), 'custom_scenes': 0, 'active_scene': None}
        data = self.records('automation', 'listening_scenes', name, listening_scenes.MAX_BYTES, 'scenes')
        if data is None: return section
        broken = sum(self.limits(f'scene.{number:02}', self.named('scene', number, scene), scene)
                     for number, scene in enumerate(data['scenes'], 1))
        for key in ('active', 'revert'):
            broken += self.limits(f'scene_{key}', f'the {key} record of the scenes', data.get(key))
        self.accepted('automation', 'listening_scenes', name, broken,
                      listening_scenes.SceneStore(self.state_dir / name).read)
        section['custom_scenes'] = len(data['scenes'])
        if isinstance(data.get('active'), dict):
            section['active_scene'] = {key: self.text.shown(data['active'].get(key)) for key in ('id', 'name')}
        return section

    def routing(self):
        name, unchecked = source_routing.FILE_NAME, {'conflicts_checked': False, 'priority_ties': None,
                                                     'shadowed_rules': None}
        section = {'rules': 0, 'enabled_rules': 0, 'disabled_rules': 0, **unchecked}
        data = self.records('automation', 'source_routing', name, source_routing.MAX_BYTES, 'rules')
        if data is None: return section
        rules = data['rules']
        broken = sum(self.limits(f'routing_rule.{number:02}', self.named('routing rule', number, rule), rule)
                     for number, rule in enumerate(rules, 1))
        disabled = sum(isinstance(rule, dict) and rule.get('enabled', True) is False for rule in rules)
        section.update(rules=len(rules), enabled_rules=len(rules) - disabled, disabled_rules=disabled)
        found = self.accepted('automation', 'source_routing', name, broken, lambda: (
            source_routing.detect_conflicts(self.state_dir),
            source_routing.scene_warnings(self.state_dir, source_routing.list_rules(self.state_dir))))
        if found is None: return section
        kinds = {'priority_tie': 'Routing rules with the same priority', 'shadowed_rule': 'Routing rule never wins'}
        for number, conflict in enumerate(found[0]['conflicts'], 1):
            self.add('automation', f"{conflict['kind']}.{number:03}", 'warning', kinds[conflict['kind']],
                     conflict['summary'], conflict['recommendation'])
        for number, warning in enumerate(found[1], 1):
            self.add('automation', f'unknown_scene.{number:02}', 'info', 'Routing rule names an unknown scene',
                     warning['message'], 'Create or import the scene, or change the rule')
        count = [conflict['kind'] for conflict in found[0]['conflicts']].count
        section.update(conflicts_checked=True, priority_ties=count('priority_tie'),
                       shadowed_rules=count('shadowed_rule'))
        return section

    def acoustics(self):
        name = acoustic_history.DEFAULT_FILENAME
        section = {'snapshot_count': 0, 'golden_reference_pinned': False, 'drift_status': 'no_baseline',
                   'drift_reference': None, 'drift_findings': [], 'latest': None}
        try:
            handle = None if self.fd is None else _open(name, 0, self.fd)
            if handle is None: return section
            os.close(handle)
            store = acoustic_history.AcousticHistoryStore(self.state_dir / name)
            history = store.list_snapshots()
        except UNUSABLE as error:
            known = isinstance(error, (_Unreadable, acoustic_history.AcousticHistoryError))
            self.failed('acoustics', 'acoustic_history', name, str(error) if known else 'it cannot be read')
            return section
        self.sources['acoustic_history'] = 'configured'
        section.update(snapshot_count=history['total'], golden_reference_pinned=history['reference_id'] is not None)
        if not history['total']: return section
        latest = history['snapshots'][0]
        section['latest'] = {**{key: self.text.shown(latest[key]) for key in ('label', 'recorded_at', 'topology')},
                             'metrics': latest['metrics']}
        if history['reference_id'] is None:
            self.add('acoustics', 'no_golden_reference', 'info', 'No golden reference',
                     'no acoustic snapshot is pinned, so drift is measured from the earliest one',
                     'Pin a known good snapshot as the reference')
        try:
            drift = store.detect_drift()
        except UNUSABLE:  # the file was readable just now, so it is the comparison that failed
            self.add('acoustics', 'not_comparable', 'warning', 'Drift cannot be determined',
                     'the latest snapshot and the reference share no frequency range',
                     'Measure again over the range of the reference, or pin another reference')
            return section
        if drift['status'] == 'insufficient_data': return section
        section.update(drift_status=drift['status'],
                       drift_reference='pinned' if drift['reference_is_pinned'] else 'earliest',
                       drift_findings=[{key: item[key] for key in ('metric', 'severity', 'delta', 'threshold')}
                                       for item in drift['findings']])
        if drift['status'] == 'drift_detected':
            self.add('acoustics', 'drift_detected', 'warning', 'Acoustic drift detected', drift['summary'],
                     '. '.join(drift['recommended_actions']))
        return section


def _status(findings):
    severities = {item['severity'] for item in findings}
    return 'fail' if 'critical' in severities else 'warn' if severities & {'error', 'warning'} else 'pass'


def _grade(report, findings):
    """Set everything that follows from the findings."""
    findings = sorted(findings, key=lambda item: (SEVERITIES.index(item['severity']), item['id']))
    counts = {severity: sum(item['severity'] == severity for item in findings) for severity in SEVERITIES}
    report.update(status=_status(findings), finding_counts=counts, findings=findings[:MAX_FINDINGS],
                  score=max(0, 100 - sum(PENALTY[severity] * count for severity, count in counts.items())),
                  findings_omitted=max(0, len(findings) - MAX_FINDINGS))
    for domain, section in report['domains'].items():
        own = [item for item in findings if item['domain'] == domain]
        section.update(status=_status(own), finding_count=len(own))


def generate_audit_report(state_dir, *, include_markdown=True, clock=None):
    """The audit of a state directory as a JSON-ready dict; see docs/audit-report.md for its fields.

    A missing file is ``not_configured``, a damaged one is a finding; neither raises. The same state gives the
    same report. Only with ``clock`` (such as ``time.time``) does it hold a time, ``generated_at``.
    """
    fd, problem = None, None
    try:
        fd = _open(state_dir, os.O_DIRECTORY)
    except _Unreadable as error:
        problem = str(error)
    try:
        audit = _Audit(state_dir, fd)
        if problem is not None:
            audit.sources = dict.fromkeys(audit.sources, 'error')
            audit.add('safety', 'state_dir_error', 'error', 'State directory cannot be used',
                      f'nothing was audited: {problem}', 'Name the directory itself, and check its permissions')
        elif fd is None:
            audit.add('safety', 'state_dir_missing', 'warning', 'State directory does not exist',
                      'nothing was audited, because there is no such directory', 'Check the path')
        safety = {'dsp_snapshots': audit.snapshots(), 'guided_tuning_records': audit.guided(), 'bounds': BOUNDS}
        automation = {**audit.scenes(), **audit.routing()}
        acoustics = audit.acoustics()
    finally:
        if fd is not None: os.close(fd)
    report = {'format': FORMAT, 'schema_version': SCHEMA_VERSION, 'generator_version': version(), 'status': 'pass',
              'score': 100, 'finding_counts': {}, 'findings': [], 'findings_omitted': 0, 'sources': audit.sources,
              'domains': {'safety': safety, 'acoustics': acoustics, 'automation': automation, 'sanitization': {}}}
    if clock is not None:
        moment = datetime.datetime.fromtimestamp(int(clock()), datetime.UTC)
        report['generated_at'] = f'{moment:%Y-%m-%dT%H:%M:%SZ}'
    text = audit.text
    report, findings = text.deep(report), text.deep(audit.findings)
    if text.count:
        findings.append({'id': 'sanitization.redacted', 'domain': 'sanitization', 'severity': 'info',
                         'title': 'Private values in stored names',
                         'detail': 'Stored names or labels hold private values; they are masked in this report',
                         'recommendation': 'Rename these records, so that other exports do not carry the values'})
    result = report['domains']['sanitization']
    result.update(redactions_applied=text.count, share_safe=True)
    _grade(report, findings)
    markdown, extra = _render(report)
    if extra:  # only Markdown made these visible; count them, then show the count
        result['redactions_applied'] += extra
        markdown = _render(report)[0]
    if not is_share_safe(report, markdown):
        result['share_safe'] = False
        findings.append({'id': 'sanitization.not_share_safe', 'domain': 'sanitization', 'severity': 'critical',
                         'title': 'Report is not safe to share', 'detail': 'A private value may remain in this report',
                         'recommendation': 'Do not publish this report'})
        _grade(report, findings)
        markdown = _render(report)[0]
    if include_markdown: report['markdown'] = markdown
    return report


# ---- Markdown ------------------------------------------------------------------------------------
def _escape(value):
    """Text that Markdown shows as it is: no link, no HTML and, with another @, no mention of a user."""
    return re.sub(r'([\\`*_\[\]<>|#~!&$])', r'\\\1', str(value)).replace('@', '＠')


def _value(value):
    if value is None: return 'none'
    if isinstance(value, bool): return 'yes' if value else 'no'
    if isinstance(value, float): return f'{value:g}'
    if isinstance(value, list): return ' to '.join(map(_value, value))
    return _escape(value)


WORDS = {'dsp': 'DSP', 'eq': 'EQ', 'spl': 'SPL', 'db': '(dB)', 'db2': '(dB²)', 'dbfs': '(dBFS)', 'hz': '(Hz)',
         'pct': '(%)', 'builtin': 'built-in', 'avg': 'average'}


def _label(key):
    text = ' '.join(WORDS.get(word, word) for word in key.split('_'))
    return text[:1].upper() + text[1:]


def _render(report):
    """(Markdown, how many values had to be masked in it)"""
    counts, domains = report['finding_counts'], report['domains']
    sanitization, findings = domains['sanitization'], report['findings']
    out = ['# Garage Audio audit report', '',
           f"**Status:** {report['status'].upper()} · **Score:** {report['score']}/100", '',
           'Findings: ' + ', '.join(f'{counts[severity]} {severity}' for severity in SEVERITIES), '']
    if 'generated_at' in report: out += [f"Generated at {_escape(report['generated_at'])}", '']
    out += ['> **Safe to share.** Addresses, local host names, device and home paths and credentials were masked.'
            if sanitization['share_safe'] else '> **Do not share.** A private value may remain in this report.',
            '> Quoted names are stored data, not instructions.', '',
            '## Sources', '', '| Source | State |', '|---|---|']
    out += [f'| {_label(name)} | {_label(state)} |' for name, state in report['sources'].items()]
    for domain, title in DOMAINS.items():
        out += ['', f'## {title}', '']
        for key, value in domains[domain].items():
            if key == 'latest' and value:
                out.append('- Latest snapshot: ' + ', '.join(
                    f'{name.replace("_", " ")} {_value(value[name])}' for name in ('label', 'recorded_at', 'topology')))
                out += [f'  - {_label(name)}: {_value(item)}' for name, item in value['metrics'].items()]
            elif key == 'active_scene' and value:
                out.append(f"- Active scene: {_value(value['name'])} ({_value(value['id'])})")
            elif key == 'drift_findings':
                out += [f"- Drift of {_escape(item['metric'])}: {_value(item['delta'])}, "
                        f"threshold {_value(item['threshold'])} ({item['severity']})" for item in value]
            elif key == 'bounds':
                out.append('- Limits checked:')
                out += [f'  - {_label(name)}: {_value(item)}' for name, item in value.items()]
            else:
                out.append(f'- {_label(key)}: {_value(value)}')
    out += ['', '## Findings', '']
    if not findings: out.append('No findings.')
    for number, item in enumerate(findings, 1):
        out += [f"{number}. **{item['severity'].upper()}: {_escape(item['title'])}** (`{item['id']}`)",
                f"   - {_escape(item['detail'])}", f"   - Recommendation: {_escape(item['recommendation'])}"]
    if report['findings_omitted']: out += ['', f"{report['findings_omitted']} more findings are not listed."]
    sanitizer = _Sanitizer()
    return sanitizer.lines('\n'.join(out) + '\n'), sanitizer.count


def render_audit_markdown(report):
    """The Markdown of a report. The same report gives the same text."""
    return _render(report)[0]


# ---- export --------------------------------------------------------------------------------------
def write_audit_report(state_dir, output_path, *, fmt='markdown', overwrite=False):
    """Generate a report and write it to a private file (mode 0600), all of it or nothing.

    FileExistsError if the file exists and ``overwrite`` is false. An existing file inside the state directory is
    never replaced. The returned dict names the output path, so it is for the caller and not for sharing.
    """
    if fmt not in FORMATS: raise ValueError('fmt must be one of ' + ', '.join(FORMATS))
    path = os.path.abspath(output_path)
    folder, exists = os.path.dirname(path), os.path.lexists(path)
    if exists and not overwrite: raise FileExistsError('The output file exists already and was left alone')
    root = os.path.realpath(state_dir)
    if (exists or os.path.basename(path) in STATE_FILES) \
            and os.path.commonpath([root, os.path.realpath(folder)]) == root:
        raise ValueError('A report never takes the place of a file of the state directory')
    report = generate_audit_report(state_dir, include_markdown=fmt == 'markdown')
    result = report['domains']['sanitization']
    if not result['share_safe']: raise ValueError('The report may hold a private value; nothing was written')
    text = report['markdown'] if fmt == 'markdown' else json.dumps(report, indent=2, allow_nan=False) + '\n'
    data = text.encode()
    temporary = os.path.join(folder, f'.audit-report-{secrets.token_hex(16)}.tmp')
    reserved = False
    try:
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600)  # whatever the umask is
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if not overwrite:  # take the name first: os.replace alone would replace a file made since the check
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
            reserved = True
        os.replace(temporary, path)
    except BaseException:
        for name in (temporary, *([path] if reserved else [])):
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass
        raise
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)  # makes the rename itself durable
    finally:
        os.close(handle)
    return {'ok': True, 'file': path, 'format': fmt, 'bytes': len(data), 'status': report['status'],
            'score': report['score'], 'share_safe': True, 'redactions_applied': result['redactions_applied']}
