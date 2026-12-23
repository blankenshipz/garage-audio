"""Collect redacted diagnostics into one JSON document that can be attached to an issue.

Standard library only. Reads what `garage-audio doctor` and `garage-audio status` read, except that
nothing contacts Docker or the network. The only program it can start is journalctl, and only
when logs are asked for.

Text goes through doctor's redaction, then through the extra rules below, and host and user names are
replaced. `check` then looks for the same patterns again, and `write` refuses a document that still
contains any of them.
"""
import datetime
import json
import os
import platform
import pwd
import re
import socket
import subprocess
import time

from . import doctor
from ._version import version

SCHEMA = 1
UNIT = 'garage-audio-network.service'
JOURNAL = ('journalctl', '-u', UNIT, '-n', '300', '--no-pager', '-o', 'cat')
JOURNAL_SECONDS = 20
REVIEW = 'Review the file before attaching it to an issue.'

# What doctor.REDACTIONS does not need for its own messages, but log lines do.
SEPARATOR = r'(?:\\*["\'])?\s*[=:]\s*'
QUOTED = r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\''
VALUE = rf'(?:{QUOTED}|(?:bearer|basic)\s+[^\s,;]+|[^\s,;]+)'
# Joined because scripts/check-no-host-values.py forbids the literal in tracked files.
MAC_HOME = '/' + 'Users' + '/'
# Applied in this order, before doctor's own: a rule that knows the whole value must see it unbroken.
EXTRA = (
    # The second form allows a slash in the password, but not what looks like a port and a path.
    ('URL credentials', re.compile(r'(://)(?:[^\s/"]*|[^\s/":]*:(?!\d+/)[^\s"]*)@'), r'\1<redacted>@'),
    ('JSON web token', re.compile(r'(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)*'), '<token>'),
    ('GitHub token', re.compile(r'(?<![A-Za-z0-9])(?:gh[a-z]|github_pat)_[A-Za-z0-9_]{8,}'), '<token>'),
    ('AWS access key', re.compile(r'(?<![A-Za-z0-9])A[KS]IA[A-Z0-9]{12,}'), '<token>'),
    # The end of the name must be one that no systemd unit has: user@1000.service is not an address.
    ('e-mail address', re.compile(
        r'(?i)(?<![\w.%+-])[\w.%+-]+(?:@|%40)(?:[\w-]+\.)+'
        r'(?!(?:service|socket|target|timer|mount|automount|slice|scope|path|device|swap)(?![\w-]))[^\W\d_]{2,}'),
     '<email>'),
    ('Tailscale key', re.compile(r'(?:(?<![A-Za-z0-9])|(?<=%[0-9A-Fa-f]{2}))tskey-[A-Za-z0-9-]{8,}'), '<token>'),
    # Every label goes, because the machine and the tailnet each identify somebody. A port or a path stays,
    # and so does an encoded character before the name (%2F).
    ('tailnet name', re.compile(
        r'(?i)(?:(?<![\w-])(?<![\w-]\.)(?!(?<=%)[0-9a-f]{2}[\w-])|(?<=%[0-9a-f]{2}))(?:[\w-]+\.)+ts\.net(?![\w-])'),
     '<tailnet-host>'),
    ('Spotify account', re.compile(r'(?i)(spotify:user:)[^\s:,;"\'\\]+'), r'\1<redacted>'),
    ('credential', re.compile(
        r'(?i)((?:serial(?:[ _-]?(?:number|num|no|nr|short))?|token|passw(?:or)?d|secret|credential|api[_-]?key'
        r'|authorization|cookie|(?<![^\W_])(?:s/n|sp_(?:dc|key|t)))'
        rf's?{SEPARATOR}|serial[ _-]?#(?:{SEPARATOR}|\s*(?![\s=:]))){VALUE}'), r'\1<redacted>'),
    # `key` and `session` only as a word of their own (client_key, sshKey), not as the end of one (monkey).
    ('key or session', re.compile(
        r'(?i)((?:(?:(?<![^\W_])|(?-i:(?<=[a-z0-9])(?=K))|private|access|shared|encryption|signing)key'
        rf'|psk|(?<![^\W_])session(?:[ _-]?id)?|sessid){SEPARATOR}){VALUE}'), r'\1<redacted>'),
    # May contain spaces and commas, so without quotes it lasts to the end of the line.
    ('passphrase', re.compile(rf'(?i)(passphrase{SEPARATOR})(?!\s*<redacted>)(?:{QUOTED}|[^\n]+)'), r'\1<redacted>'),
    ('bearer token', re.compile(r'(?i)\b(bearer\s+)[a-z0-9._~+/=-]{8,}'), r'\1<redacted>'),
    # Also at the end of a sentence, or followed by a colon.
    ('IPv4 address', re.compile(r'(?<!\d)(?<!\d\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d)(?!\.\d)'), '<ip>'),
    ('IPv6 address', re.compile(r'(?i)(?<![0-9a-z:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![0-9a-z])'), '<ip>'),
    # Only where a path can start: https://example.com has pages of that name too.
    ('macOS home path', re.compile(rf'(?<![\w.-]){MAC_HOME}[^/\s\'"\\:,;&]+'), f'{MAC_HOME}<user>'),
)
# After doctor's own, which need to see words such as `password` that could stand in the place of a name.
# A word of its own, as for `key`: not `users: 2`, nor the `user:` of a Spotify URI. An & ends a query value.
ACCOUNT = ('account name', re.compile(
    r'(?i)((?:(?<![^\W_])|(?-i:(?<=[a-z0-9])(?=[UAL])))(?<!spotify:)(?:user|login|account)(?:[ _-]?name)?'
    rf'{SEPARATOR})(?:{QUOTED}|[^\s,;&]+)'), r'\1<redacted>')
COLOUR = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
# Names that identify nobody, or that are part of a placeholder.
GENERIC = {'root', 'localhost', 'user', 'host', 'ip', 'mac', 'hex', 'token', 'redacted', 'email', 'tailnet',
           'tailnet-host'}


class BundleError(ValueError):
    """The bundle cannot be written there."""


class Unsafe(Exception):
    """The finished document still matches a redaction pattern. Holds pattern names, never values."""


class Offline:
    """A doctor.Host reduced to what is known to be local.

    Anything not in ALLOWED is refused, so a probe that doctor.Host gains later stays out of a bundle until
    someone adds it here. The one program that can run is journalctl, and only with `journal`."""
    ALLOWED = frozenset({'path', 'read', 'text', 'free_bytes', 'euid', 'group_ids', 'group_id', 'has_module', 'which',
                         'redact', 'root', 'environ', 'owner_uid', 'python', 'sensitive'})

    def __init__(self, host, journal=False):
        self._host = host
        self._journal = journal
        self.blocked = False  # was anything refused?

    def _refuse(self):
        self.blocked = True
        raise OSError('not probed for a support bundle')  # an error that every probe may raise

    def __getattr__(self, name):  # only for what this class does not define
        return getattr(self._host, name) if name in self.ALLOWED else self._refuse()

    def run(self, argv, **options):
        if not self._journal or tuple(argv) != JOURNAL:
            self._refuse()
        return self._host.run(argv, **options)


def run_doctor(host):
    """What doctor.run_checks reports, with `skip` for each check that asked for something Offline refuses.

    Every check gets its own Offline: one that finished without the refused probe keeps its result."""
    checks = []
    for identifier, check in doctor.CHECKS:
        offline = Offline(host)
        item = doctor.run_check(identifier, check, offline, {'config': None, 'phase': None})
        if offline.blocked:
            item = doctor.result(
                identifier, doctor.SKIP, 'not checked for a support bundle',
                'Collecting a bundle contacts neither Docker nor the network.', 'Run: garage-audio doctor',
                item['docs'])
        checks.append(item)
    summary = {status: sum(item['status'] == status for item in checks) for status in doctor.STATUSES}
    return {'ok': not summary[doctor.FAIL], 'mode': doctor.setup_mode({item['id']: item for item in checks}),
            'checks': checks, 'summary': summary}


def names(host):
    """(name, placeholder) pairs of this machine and of the person at it, longest first."""
    hostname = socket.gethostname()
    users = {host.environ.get(key) for key in ('USER', 'LOGNAME', 'SUDO_USER')}
    try:
        users.add(pwd.getpwuid(os.getuid()).pw_name)
    except KeyError:
        pass  # an account without a passwd entry has no name to hide
    found = [(name, '<host>') for name in {hostname, hostname.partition('.')[0]}]
    found += [(name, '<user>') for name in users]
    return sorted(((name, label) for name, label in found if name and name.lower() not in GENERIC),
                  key=lambda item: (-len(item[0]), item))


def rules(host):
    """Every (label, pattern, replacement) that the finished document must not match."""
    found = [('device serial', re.compile(re.escape(serial)), '<redacted>')
             for serial in sorted(host.sensitive, key=len, reverse=True)]
    found += EXTRA
    found += [(re.sub(r'\\\d', '', replacement), pattern, replacement) for pattern, replacement in doctor.REDACTIONS]
    found.append(ACCOUNT)
    return found + [('host name' if label == '<host>' else 'user name',
                      re.compile(rf'(?i)(?<![^\W_]){re.escape(name)}(?![^\W_])'), label) for name, label in names(host)]


def each_string(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from each_string(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from each_string(item)
    elif isinstance(value, str):
        yield value


def rewrite(value, change):
    if isinstance(value, dict):  # keys are fixed names from the code
        return {key: rewrite(item, change) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [rewrite(item, change) for item in value]
    return change(value) if isinstance(value, str) else value


def redact(host, document):
    found = rules(host)

    def clean(text):
        text = COLOUR.sub('', text)
        for _ in range(8):  # one replacement can uncover another match
            before = text
            for _, pattern, replacement in found:
                text = pattern.sub(replacement, text)
            if text == before:
                break
        return text
    return rewrite(document, clean)


def check(host, text):
    """Names of the patterns that the serialised document still matches."""
    found, strings = rules(host), list(each_string(json.loads(text)))
    # A placeholder may match its own pattern; only a match that would still change counts.
    return sorted({name for name, pattern, replacement in found
                   if any(pattern.sub(replacement, value) != value for value in strings)})


def read_logs(host):
    """(lines or None, error or None)"""
    try:
        code, out, problem = host.run(list(JOURNAL), timeout=JOURNAL_SECONDS)
    except subprocess.TimeoutExpired:
        return None, 'journalctl did not answer in time'
    except OSError as error:
        return None, f'journalctl cannot be run: {doctor.describe(error)}'
    if code != 0:
        return None, f'journalctl exited with status {code}: {problem}'
    return out.splitlines(), None


def collect(host=None, logs=False, clock=time.time):
    """The redacted document. `logs` adds the last lines of the audio service's journal."""
    host = host or doctor.Host()
    now = datetime.datetime.fromtimestamp(int(clock()), datetime.UTC)
    document = {'schema': SCHEMA, 'created': f'{now:%Y-%m-%dT%H:%M:%SZ}', 'version': version(),
                'python': '.'.join(map(str, host.python)),
                'platform': {'system': platform.system(), 'release': platform.release(),
                             'machine': platform.machine()},
                'doctor': run_doctor(host), 'status': doctor.collect_status(Offline(host)),
                'recovery': doctor.recovery_status(Offline(host)), 'logs': None}
    if logs:
        document['logs'], problem = read_logs(Offline(host, journal=True))
        if problem:
            document['logs_error'] = problem
    # Last, because every step above may have taught the host a serial number to hide.
    return redact(host, document)


def write(host, document, output=None, clock=time.time):
    """Check the document and write it to a new private file. Raises Unsafe before creating anything."""
    text = json.dumps(document, indent=2) + '\n'
    if found := check(host, text):
        raise Unsafe(', '.join(found))
    now = datetime.datetime.fromtimestamp(int(clock()), datetime.UTC)
    path = os.path.abspath(output or f'garage-audio-support-{now:%Y%m%dT%H%M%SZ}.json')
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise BundleError(f'{path}: already exists and was left alone') from None
    except OSError as error:
        raise BundleError(f'{path}: {error.strerror}') from None
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
    except BaseException as error:
        os.unlink(path)
        if isinstance(error, OSError):
            raise BundleError(f'{path}: {error.strerror}') from None
        raise
    return {'ok': True, 'file': path, 'logs': document['logs'] is not None, 'logs_error': document.get('logs_error'),
            'note': REVIEW}


def format_written(report):
    lines = [f'Wrote {report["file"]}']
    if report['logs_error']:
        lines.append(f'Without logs: {report["logs_error"]}')
    return '\n'.join([*lines, report['note']])
