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
EXTRA = (
    ('credential', re.compile(
        r'(?i)((?:serial|token|passw(?:or)?d|secret|credential|api[_-]?key|authorization|cookie)s?["\']?\s*[=:]\s*)'
        r'(?:"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|(?:bearer|basic)\s+[^\s,;]+|[^\s,;]+)'), r'\1<redacted>'),
    ('bearer token', re.compile(r'(?i)\b(bearer\s+)[a-z0-9._~+/=-]{8,}'), r'\1<redacted>'),
    # Also at the end of a sentence, or followed by a colon.
    ('IPv4 address', re.compile(r'(?<!\d)(?<!\d\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d)(?!\.\d)'), '<ip>'),
    ('IPv6 address', re.compile(r'(?i)(?<![0-9a-z:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![0-9a-z])'), '<ip>'),
)
COLOUR = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
# Names that identify nobody, or that are part of a placeholder.
GENERIC = {'root', 'localhost', 'user', 'host', 'ip', 'mac', 'hex', 'token', 'redacted'}


class BundleError(ValueError):
    """The bundle cannot be written there."""


class Unsafe(Exception):
    """The finished document still matches a redaction pattern. Holds pattern names, never values."""


class Offline:
    """A doctor.Host whose Docker and network probes never happen; everything else is passed on."""
    BLOCKED = {'run': ('docker', 'docker-compose'), 'http_status': ('music-assistant',),
               'tcp_open': ('mcp-endpoint',)}

    def __init__(self, host):
        self._host = host
        self.blocked = set()

    def __getattr__(self, name):
        if name not in self.BLOCKED:
            return getattr(self._host, name)

        def refuse(*args, **options):
            self.blocked.update(self.BLOCKED[name])
            raise OSError('not probed for a support bundle')
        return refuse


def run_doctor(host):
    """doctor.run_checks, with `skip` for each check that would have needed Docker or the network."""
    offline = Offline(host)
    report = doctor.run_checks(offline)
    report['checks'] = [doctor.result(
        item['id'], doctor.SKIP, 'not checked for a support bundle',
        'Collecting a bundle contacts neither Docker nor the network.', 'Run: garage-audio doctor', item['docs'])
        if item['id'] in offline.blocked else item for item in report['checks']]
    report['summary'] = {status: sum(item['status'] == status for item in report['checks'])
                         for status in doctor.STATUSES}
    report['ok'] = not report['summary'][doctor.FAIL]
    return report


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
    found = [(re.sub(r'\\\d', '', replacement), pattern, replacement) for pattern, replacement in doctor.REDACTIONS]
    found += EXTRA
    found += [('host name' if label == '<host>' else 'user name',
               re.compile(rf'(?i)(?<![^\W_]){re.escape(name)}(?![^\W_])'), label) for name, label in names(host)]
    return found + [('device serial', re.compile(re.escape(serial)), '<redacted>') for serial in host.sensitive]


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
        for _ in range(4):  # one replacement can uncover another match
            before, text = text, host.redact(text)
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
                'recovery': doctor.recovery_status(host), 'logs': None}
    if logs:
        document['logs'], problem = read_logs(host)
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
