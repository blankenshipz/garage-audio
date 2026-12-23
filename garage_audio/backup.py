"""Back up a Garage Audio host's own records into one private archive, check it, and unpack it.

Standard library only. No subprocess, service, Docker, network or sound device. `create` writes
exactly one new file and only reads everything else; `verify` writes nothing; `restore` writes only
inside a directory it has just created, and leaves putting the files into place to the operator.

An archive is a gzip-compressed tar. Its first member, manifest.json, lists every other member with its
size and SHA-256. Members live under state/ (dashboard records), config/ (root-owned policies) and
worker/ (accepted DSP configuration and audit log).

Credentials stay out by name: see SECRET and PRIVATE_DIRECTORIES. Links and special files are never
followed. Everything left out is listed as skipped, in the report and in the manifest.
"""
import contextlib
import datetime
import errno
import gzip
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import tarfile
import tempfile
import time
from typing import NamedTuple
import zlib

from ._version import version

SCHEMA = 1
MANIFEST = 'manifest.json'
SECTIONS = ('state', 'config', 'worker')
DEFAULT_CONFIG = '/etc/garage-audio'
CONFIG_FILES = ('audio-boot.json', 'docker-device.json', 'tuning/tuning.json')
WORKER_FILES = ('accepted-configuration.json', 'tuning-audit.jsonl')
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024
MAX_FILES = 20_000
MAX_NAME = 4096
MAX_HEADER = 4 * MAX_NAME  # bytes in one extended or long-name header; `create` needs little more than the name
HEADER_TYPES = (tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.SOLARIS_XHDTYPE, tarfile.GNUTYPE_LONGNAME,
                tarfile.GNUTYPE_LONGLINK)
MAX_COMPONENT = 255  # bytes, on every Linux filesystem
MAX_UNKNOWN = 10  # unknown files that `restore` names one by one
CHUNK = 1024 * 1024
NOTE = 'Contains your host configuration (device serial, interface name). Keep it private.'

# Matched against every component of a path below the state directory, not only the file name.
SECRET = re.compile(r'(?i)token|secret|passw(?:or)?d|passphrase|credential|human|api[_.-]?key|private[_.-]?key|\.(?:key|pem|p12|pfx)(?:\.[^.]*|~)?$|^id_(?:rsa|dsa|ecdsa|ed25519)|^[._]?netrc$|^\.env(?:\.|$)|^(?:auth\.[^.]*|(?:oauth|authorization|bearer|cookies?)(?:\.[^.]*)?)$')
PRIVATE_DIRECTORIES = ('auth', 'approvals')
TRANSIENT = re.compile(r'(?i)(?:.*\.(?:lock|tmp|next)|\.write-[0-9a-f]{32})\Z')
# What `verify` and `restore` refuse: deliberately frozen copies of the three rules above. Those may grow, and an
# archive that an earlier release wrote must stay restorable. So never widen these copies, and keep the rules above
# at least as wide, or `create` writes what `restore` refuses.
ARCHIVED_SECRET = re.compile(r'(?i)token|secret|password|credential|\.key$|human')
ARCHIVED_PRIVATE = ('auth', 'approvals')
ARCHIVED_TRANSIENT = re.compile(r'(?i)(?:.*\.(?:lock|tmp|next)|\.write-[0-9a-f]{32})\Z')
# Files the dashboard keeps at the top of its state directory, whatever that directory is called.
STATE_MARKERS = ('application.lock', 'control-audit.jsonl')


class BackupError(ValueError):
    """Invalid input, or a source that cannot be backed up completely."""


class Skip(Exception):
    """One file is left out, for the reason given."""


class Entry(NamedTuple):
    section: str
    source_path: str
    archive_name: str


class Plan(list):
    """The entries to back up, plus what was left out and the directories they come from."""

    def __init__(self):
        super().__init__()
        self.skipped = []
        self.roots = {}

    def skip(self, name, reason):
        self.skipped.append({'name': name, 'reason': reason})


def shown(value):
    """A name that is safe to print: no control characters or undecodable bytes."""
    text = str(value)
    return text if text.isprintable() else ascii(text)


def problem(path, error):
    return BackupError(f'{shown(path)}: {error.strerror or error}')


# ---- reading sources without following links ---------------------------------------------------
def open_directory(root):
    return os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


@contextlib.contextmanager
def parent(root, parts):
    """A descriptor of the directory holding `parts`, reached one component at a time."""
    fd = open_directory(root)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def admit(info):
    """Only a regular file with a single name can be backed up."""
    mode = info.st_mode
    for test, reason in ((stat.S_ISLNK, 'symbolic link'), (stat.S_ISFIFO, 'named pipe'), (stat.S_ISSOCK, 'socket'),
                         (stat.S_ISBLK, 'device'), (stat.S_ISCHR, 'device')):
        if test(mode):
            raise Skip(reason)
    if not stat.S_ISREG(mode):
        raise Skip('not a regular file')
    if info.st_nlink > 1:
        raise Skip('hard link')


def skip_reason(error):
    """Why a missing or replaced path is skipped; None when the error must stop the backup."""
    if error.errno == errno.ENOENT:
        return 'not found'
    if error.errno in (errno.ELOOP, errno.ENOTDIR):
        return 'symbolic link or not a directory on the way'
    return None


def name_reason(name, directory):
    # A directory called `auth` is left to PRIVATE_DIRECTORIES.
    if SECRET.search(name) or (not directory and name.lower() == 'auth'):
        return 'may hold a credential'
    if directory and name.lower() in PRIVATE_DIRECTORIES:
        return 'credential or approval directory'
    if not directory and TRANSIENT.match(name):
        return 'lock or temporary file'
    return None


# ---- plan --------------------------------------------------------------------------------------
def add(plan, section, root, relative, info, total):
    name = f'{section}/{relative}'
    if info.st_size > MAX_FILE:
        raise BackupError(f'{shown(name)}: larger than the limit of {MAX_FILE} bytes per file')
    if total + info.st_size > MAX_TOTAL:
        raise BackupError(f'{shown(name)}: exceeds the limit of {MAX_TOTAL} bytes in total')
    if len(plan) >= MAX_FILES:
        raise BackupError(f'{shown(name)}: exceeds the limit of {MAX_FILES} files')
    plan.append(Entry(section, os.path.join(root, relative), name))
    return total + info.st_size


def source_root(plan, section, value, option):
    root = os.path.abspath(value)
    try:
        os.close(open_directory(root))
    except OSError as error:
        if os.path.islink(root):
            raise BackupError(f'{option} {shown(root)}: is a symbolic link; pass the directory itself') from None
        raise BackupError(f'{option} {shown(root)}: {error.strerror}') from None
    plan.roots[section] = root
    return root


def plan_state(plan, root, total):
    def failed(error):
        if error.errno != errno.ENOENT:  # a directory that vanished meanwhile has nothing left to back up
            raise error

    for directory, directories, files, fd in os.fwalk(root, onerror=failed, follow_symlinks=False):
        prefix = os.path.relpath(directory, root)
        prefix = '' if prefix == '.' else prefix + '/'
        descend = []
        for name in sorted(directories + files):
            relative = prefix + name
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            is_directory = stat.S_ISDIR(info.st_mode)
            label = f'state/{relative}' + ('/' if is_directory else '')
            # A link is always left out, by `admit`, whatever it is called.
            reason = None if stat.S_ISLNK(info.st_mode) else name_reason(name, is_directory)
            if reason is None and (not name.isprintable() or len(os.fsencode(relative)) > MAX_NAME):
                reason = 'unsupported name'
            if reason:
                plan.skip(label, reason)
            elif is_directory:
                descend.append(name)
            else:
                try:
                    admit(info)
                except Skip as skip:
                    plan.skip(label, str(skip))
                else:
                    total = add(plan, 'state', root, relative, info, total)
        directories[:] = descend
    return total


def plan_fixed(plan, section, root, names, total, lenient=False):
    """Exactly the named files. `lenient` skips what this user may not read (the default config directory)."""
    for relative in names:
        parts = relative.split('/')
        try:
            with parent(root, parts) as fd:
                info = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
                admit(info)
                if lenient and not os.access(parts[-1], os.R_OK, dir_fd=fd):
                    raise Skip('not readable by this user')
        except Skip as skip:
            plan.skip(f'{section}/{relative}', str(skip))
        except OSError as error:
            reason = skip_reason(error)
            if reason is None and lenient and error.errno == errno.EACCES:
                reason = 'not readable by this user'
            if reason is None:
                raise problem(os.path.join(root, relative), error) from None
            plan.skip(f'{section}/{relative}', reason)
        else:
            total = add(plan, section, root, relative, info, total)
    return total


def plan(state, config_dir=None, worker_evidence=None):
    """List what to back up, as (section, source_path, archive_name) entries; what is left out is in `.skipped`.

    Without `config_dir`, DEFAULT_CONFIG is used when this user can read it."""
    if not state:
        raise BackupError('the dashboard state directory is not known; pass --state DIR or set '
                          'GARAGE_DASHBOARD_DATA_DIR')
    result = Plan()
    root = source_root(result, 'state', state, '--state')
    try:
        total = plan_state(result, root, 0)
    except OSError as error:
        raise problem(error.filename or root, error) from None
    if config_dir:
        root = source_root(result, 'config', config_dir, '--config-dir')
        total = plan_fixed(result, 'config', root, CONFIG_FILES, total)
    else:
        try:
            root = source_root(result, 'config', DEFAULT_CONFIG, 'default configuration directory')
        except BackupError:
            result.skip('config/', f'{DEFAULT_CONFIG} is missing or not readable by this user')
        else:
            total = plan_fixed(result, 'config', root, CONFIG_FILES, total, lenient=True)
    if worker_evidence:
        root = source_root(result, 'worker', worker_evidence, '--worker-evidence')
        plan_fixed(result, 'worker', root, WORKER_FILES, total)
    return result


# ---- create ------------------------------------------------------------------------------------
def copy_once(root, relative, spool):
    """Read a source once, into both the hash and the spool. Returns its size, SHA-256 and mtime."""
    parts = relative.split('/')
    with parent(root, parts) as directory:
        admit(os.stat(parts[-1], dir_fd=directory, follow_symlinks=False))  # never open a device or a pipe
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        admit(info)
        size, digest = 0, hashlib.sha256()
        while chunk := stream.read(CHUNK):
            size += len(chunk)
            if size > MAX_FILE:
                raise BackupError(f'larger than the limit of {MAX_FILE} bytes per file')
            digest.update(chunk)
            spool.write(chunk)
    return size, digest.hexdigest(), max(0, int(info.st_mtime))


def member(name, size, mtime):
    info = tarfile.TarInfo(name)  # uid and gid 0 and empty user names are its defaults
    info.size, info.mtime, info.mode = size, mtime, 0o600
    return info


def output_directory(plan, output):
    directory = os.path.abspath(output)
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise BackupError(f'--output {shown(directory)}: {error.strerror}') from None
    real = Path(os.path.realpath(directory))
    if any(real.is_relative_to(os.path.realpath(root)) for root in plan.roots.values()):
        os.close(fd)
        raise BackupError(f'--output {shown(directory)}: is inside a directory being backed up; choose another one')
    if reason := protected(real):
        os.close(fd)
        raise BackupError(f'--output {shown(directory)}: is inside {reason}; choose another directory')
    return directory, fd


def create(plan, output='.', clock=time.time):
    """Write one new archive into the existing directory `output` and report what went in."""
    now = datetime.datetime.fromtimestamp(int(clock()), datetime.UTC)
    skipped, entries, times, total = list(plan.skipped), [], [], 0
    directory, directory_fd = output_directory(plan, output)
    filename = f'garage-audio-backup-{now:%Y%m%dT%H%M%SZ}.tar.gz'
    path = os.path.join(directory, filename)
    try:
        # The manifest comes first but needs every hash, and a source may be read only once. So the bytes
        # wait in a nameless temporary file, on the disk that has to hold the archive anyway.
        with tempfile.SpooledTemporaryFile(max_size=32 * CHUNK, dir=directory) as spool:
            for section, source, name in plan:
                start = spool.tell()
                try:
                    size, digest, mtime = copy_once(plan.roots[section], name.partition('/')[2], spool)
                except (Skip, OSError, BackupError) as error:
                    if isinstance(error, BackupError):
                        raise BackupError(f'{shown(name)}: {error}') from None
                    reason = str(error) if isinstance(error, Skip) else skip_reason(error)
                    if reason is None:
                        raise problem(source, error) from None
                    spool.seek(start)
                    spool.truncate()
                    skipped.append({'name': name, 'reason': f'changed during the backup: {reason}'})
                    continue
                total += size
                if total > MAX_TOTAL:
                    raise BackupError(f'{shown(name)}: exceeds the limit of {MAX_TOTAL} bytes in total')
                entries.append({'name': name, 'section': section, 'bytes': size, 'sha256': digest})
                times.append(mtime)
            if not entries:
                raise BackupError('found no file to back up')
            manifest = json.dumps({
                'schema': SCHEMA, 'created': f'{now:%Y-%m-%dT%H:%M:%SZ}', 'garage_audio_version': version(),
                'entries': entries, 'skipped': skipped, 'note': NOTE}, indent=1).encode()
            if len(manifest) > MAX_FILE:
                raise BackupError(f'{MANIFEST}: larger than the limit of {MAX_FILE} bytes per file')
            spool.seek(0)
            write_archive(filename, directory_fd, path, manifest, entries, times, spool, int(now.timestamp()))
    except OSError as error:
        raise problem(path, error) from None
    finally:
        os.close(directory_fd)
    return {'ok': True, 'archive': path, 'created': f'{now:%Y-%m-%dT%H:%M:%SZ}', 'files': len(entries),
            'bytes': total, 'sections': {name: sum(entry['section'] == name for entry in entries)
                                         for name in SECTIONS},
            'skipped': skipped, 'note': NOTE}


def write_archive(filename, directory_fd, path, manifest, entries, times, spool, now):
    try:
        fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory_fd)
    except FileExistsError:
        raise BackupError(f'{shown(path)}: already exists and was left alone') from None
    try:
        with os.fdopen(fd, 'wb') as raw:
            with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=now) as packed, \
                    tarfile.open(fileobj=packed, mode='w', format=tarfile.PAX_FORMAT) as tar:
                tar.addfile(member(MANIFEST, len(manifest), now), io.BytesIO(manifest))
                for entry, mtime in zip(entries, times, strict=True):
                    tar.addfile(member(entry['name'], entry['bytes'], mtime), spool)
            raw.flush()
            os.fsync(raw.fileno())
        os.fsync(directory_fd)  # without this, a power cut can lose the name
    except BaseException:  # also on Ctrl-C: half an archive must not look like a backup
        os.unlink(filename, dir_fd=directory_fd)
        raise


# ---- verify ------------------------------------------------------------------------------------
class Damaged(Exception):
    """Reading cannot go on safely."""


class BoundedGzip(gzip.GzipFile):
    """Refuses to unpack more than a valid archive can hold, however small the file is."""

    def read(self, size=-1):
        if not 0 <= size <= MAX_FILE + tarfile.RECORDSIZE:
            raise Damaged('a header asks for more data than any valid archive holds')
        if self.tell() + size > MAX_TOTAL + 2 * MAX_FILE + MAX_FILES * 4 * MAX_NAME:
            raise Damaged('unpacks to more than the size limit')
        return super().read(size)


class BoundedTarInfo(tarfile.TarInfo):
    """Refuses an oversized extended or long-name header before tarfile reads it into memory.

    BoundedGzip alone is not enough: newer versions of tarfile collect such a header in small reads."""

    def _proc_member(self, tar):  # tarfile documents this as the method to override
        if self.type in HEADER_TYPES and not 0 <= self.size <= MAX_HEADER:
            raise Damaged('a header asks for more data than any valid archive holds')
        return super()._proc_member(tar)


def name_problem(name):
    parts = name.split('/')
    if name.startswith('/'):
        return 'absolute name'
    if '..' in parts:
        return "name contains '..'"
    if name == MANIFEST:
        return None
    if len(parts) < 2 or parts[0] not in SECTIONS:
        return 'name is outside ' + ', '.join(f'{section}/' for section in SECTIONS)
    if '' in parts or '.' in parts:
        return 'malformed name'
    # `create` never writes the names below, so they were made by something else.
    if not name.isprintable():
        return 'name contains control or unprintable characters'
    if any(len(os.fsencode(part)) > MAX_COMPONENT for part in parts):
        return f'name has a component longer than {MAX_COMPONENT} bytes'
    if len(os.fsencode(name.partition('/')[2])) > MAX_NAME:
        return f'name is longer than {MAX_NAME} bytes'
    # Earlier releases saved a file called `auth`, and a directory may be called `x.tmp`.
    *directories, filename = parts[1:]
    if any(ARCHIVED_SECRET.search(part) for part in parts[1:]):
        return 'name may hold a credential'
    if any(part.lower() in ARCHIVED_PRIVATE for part in directories):
        return 'name is in a credential or approval directory'
    if ARCHIVED_TRANSIENT.match(filename):
        return 'name of a lock or temporary file'
    return None


def read_manifest(data):
    try:
        manifest = json.loads(data)
    except (ValueError, RecursionError):
        raise Damaged(f'{MANIFEST} is not valid JSON') from None
    if not isinstance(manifest, dict) or type(manifest.get('schema')) is not int:
        raise Damaged(f'{MANIFEST} is not a backup manifest')
    if manifest['schema'] != SCHEMA:
        raise Damaged(f'{MANIFEST} has schema {manifest["schema"]}; this version reads schema {SCHEMA}')
    entries = manifest.get('entries')
    if (not isinstance(entries, list) or not isinstance(manifest.get('skipped'), list)
            or not all(isinstance(manifest.get(key), str) for key in ('created', 'garage_audio_version'))):
        raise Damaged(f'{MANIFEST} is not a backup manifest')
    expected = {}
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {'name', 'section', 'bytes', 'sha256'}
                or not isinstance(entry['name'], str) or type(entry['bytes']) is not int or entry['bytes'] < 0
                or not isinstance(entry['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', entry['sha256'])
                or name_problem(entry['name']) or entry['section'] != entry['name'].partition('/')[0]
                or entry['name'] in expected):
            raise Damaged(f'{MANIFEST} has an invalid or repeated entry')
        expected[entry['name']] = entry
    # Sorted by component, a file directly precedes whatever claims to be below it.
    for above, below in itertools.pairwise(sorted(name.split('/') for name in expected)):
        if below[:len(above)] == above:
            raise Damaged(f'{MANIFEST} lists {shown("/".join(above))} both as a file and as a directory')
    return manifest, expected


def check_members(tar, report, find, save=None):
    """Check every member. `save(name)` gives a context with a function that stores the bytes being checked."""
    expected, seen, total = {}, set(), 0
    for index, info in enumerate(tar):
        name = info.name
        if index > MAX_FILES:
            raise Damaged(f'more than {MAX_FILES} files')
        # Before anything else: skipping over a member unpacks it too.
        if not 0 <= info.size <= MAX_FILE:
            raise Damaged(f'{shown(name)}: larger than the limit of {MAX_FILE} bytes per file')
        if name != MANIFEST:
            total += info.size
        if total > MAX_TOTAL:
            raise Damaged(f'{shown(name)}: exceeds the limit of {MAX_TOTAL} bytes in total')
        if index == 0 and name != MANIFEST:
            raise Damaged(f'the first member is not {MANIFEST}')
        if info.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or info.issparse():
            find(name, 'not a regular file')
            seen.add(name)
            continue
        if bad := name_problem(name):
            find(name, bad)
            continue
        if name in seen:
            find(name, 'appears more than once')
            continue
        seen.add(name)
        if index and name not in expected:
            find(name, 'not listed in the manifest')
            continue
        if index and info.size != expected[name]['bytes']:
            find(name, f'size is {info.size} bytes, the manifest says {expected[name]["bytes"]}')
            continue
        digest, data = hashlib.sha256(), bytearray()
        with tar.extractfile(info) as stream, (save(name) if save else contextlib.nullcontext()) as write:
            while chunk := stream.read(CHUNK):
                digest.update(chunk)
                if write:
                    write(chunk)
                if index == 0:
                    data += chunk
        if index == 0:
            manifest, expected = read_manifest(bytes(data))
            report.update(schema=manifest['schema'], created=manifest['created'],
                          garage_audio_version=manifest['garage_audio_version'])
            if not expected:  # `create` refuses to write such an archive
                raise Damaged(f'{MANIFEST} lists no files')
        elif digest.hexdigest() != expected[name]['sha256']:
            find(name, 'SHA-256 does not match the manifest')
        else:
            report['files'] += 1
            report['bytes'] += info.size
    if not seen:
        raise Damaged('the archive is empty')
    for name in expected:
        if name not in seen:
            find(name, 'listed in the manifest but missing')


def verify(archive):
    """Check an archive against its own manifest without unpacking it anywhere.

    Raises BackupError when there is no file to check; everything wrong with the file is a finding."""
    return scan(archive)


def scan(archive, save=None):
    path = os.path.abspath(archive)
    report = {'ok': False, 'archive': path, 'schema': None, 'created': None, 'garage_audio_version': None,
              'files': 0, 'bytes': 0, 'findings': []}

    def find(name, text):
        report['findings'].append({'name': name, 'problem': text})

    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except (OSError, ValueError) as error:
        raise BackupError(f'{shown(path)}: {getattr(error, "strerror", None) or error}') from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise BackupError(f'{shown(path)}: not a regular file')
    with os.fdopen(fd, 'rb') as raw:
        try:
            # What tarfile's 'r:gz' does, with a bound on the unpacked size and access to what follows the tar.
            with BoundedGzip(fileobj=raw, mode='rb') as packed:
                with tarfile.open(fileobj=packed, mode='r:', tarinfo=BoundedTarInfo) as tar:
                    check_members(tar, report, find, save)
                # Reading to the end also makes gzip check its own checksum.
                while chunk := packed.read(CHUNK):
                    if chunk.strip(b'\0'):
                        raise Damaged('data follows the last member')
        except BackupError:  # from `save`: the problem is where the files go, not the archive
            raise
        except Damaged as error:
            find(None, str(error))
        # RecursionError: tarfile calls itself once for each long-name or extended header that follows another.
        except (tarfile.TarError, zlib.error, OSError, EOFError, ValueError, ArithmeticError, LookupError,
                RecursionError) as error:
            find(None, f'damaged or not a backup archive ({type(error).__name__})')
    report['ok'] = not report['findings']
    return report


# ---- restore -----------------------------------------------------------------------------------
def protected(path):
    """Why nothing may be written at this resolved path, or None."""
    live = [('/etc', 'the host configuration'), (DEFAULT_CONFIG, 'the host configuration'),
            ('/var/lib/docker', "Docker's own storage")]
    if os.environ.get('GARAGE_DASHBOARD_DATA_DIR'):
        live.append((os.environ['GARAGE_DASHBOARD_DATA_DIR'], 'the live dashboard state'))
    path = Path(path)
    if reason := next((text for root, text in live if path.is_relative_to(os.path.realpath(root))), None):
        return reason
    # sudo normally drops the variable, so also recognise a state directory by what is in it.
    for directory in (path, *path.parents):
        for marker in STATE_MARKERS:
            if os.path.lexists(directory / marker):
                return f'a dashboard state directory ({shown(directory)} contains {marker})'
    return None


@contextlib.contextmanager
def new_file(root_fd, name):
    """Create `name` below the directory `root_fd`: parents 0700, file 0600, no link followed, nothing replaced."""
    try:
        fd = create_below(root_fd, name)
    except OSError as error:
        raise BackupError(f'{shown(name)}: {error.strerror or error}') from None

    def write(data):
        view = memoryview(data)
        try:
            while view:
                view = view[os.write(fd, view):]
        except OSError as error:
            raise BackupError(f'{shown(name)}: {error.strerror or error}') from None

    try:
        yield write
    finally:
        os.close(fd)


def create_below(root_fd, name):
    *directories, filename = name.split('/')
    fd = os.dup(root_fd)
    try:
        for part in directories:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, 0o700, dir_fd=fd)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    finally:
        os.close(fd)


def release(text):
    match = re.match(r'\d{1,9}(?:\.\d{1,9})*', text, re.ASCII)
    if not match:
        return None
    numbers = [int(part) for part in match[0].split('.')]
    while numbers and not numbers[-1]:
        numbers.pop()  # 0.2 and 0.2.0 are the same release
    return numbers


def version_warnings(made_by):
    running = version()
    theirs, ours = release(made_by), release(running)
    if theirs is None or ours is None:
        return [f'Cannot compare the version that wrote this backup ({shown(made_by)}) with this one ({running}).']
    if theirs > ours:
        return [f'This backup was written by the newer version {shown(made_by)}; this is {running}. Records it does '
                'not know may be refused. Consider updating first.']
    return []


def unknown_warnings(names):
    """Host files that this version never backs up: from a newer version, or added by someone."""
    known = {MANIFEST, *(f'config/{name}' for name in CONFIG_FILES), *(f'worker/{name}' for name in WORKER_FILES)}
    unknown = [name for name in names if name not in known and not name.startswith('state/')]
    warnings = [f'{shown(name)}: this version does not know this file. Check it before you use it.'
                for name in unknown[:MAX_UNKNOWN]]
    if len(unknown) > MAX_UNKNOWN:
        warnings.append(f'and {len(unknown) - MAX_UNKNOWN} more that this version does not know.')
    return warnings


def next_steps(directory, sections):
    """What the operator does by hand. Nothing here is ever executed."""
    def source(name):
        return shlex.quote(os.path.join(directory, name))

    steps = []
    if 'state' in sections:
        steps += [
            'Stop the dashboard. Dashboard alone: docker stop garage-audio-dashboard. Full stack: sudo systemctl stop '
            'garage-audio-network.service, which also stops the music.',
            'Move the current state directory (GARAGE_DASHBOARD_DATA_DIR) aside. Do not delete it: sudo mv '
            '<state-dir> <state-dir>.before-restore',
            'Copy the records into place with the uid of the dashboard, which is 1000: sudo install -d -o 1000 -g 1000 '
            f'-m 0750 <state-dir> && sudo cp -R {source("state")}/. <state-dir>/ && sudo chown -R 1000:1000 <state-dir>']
    if 'config' in sections:
        steps += [
            f'Compare each file in {source("config")} with the one in {DEFAULT_CONFIG}, and install as root only what '
            'you want back. The device serial, network interface and image IDs must match this host.',
            'Check the installed files, from a checkout: sudo scripts/check-host-config --installed (see --help for the '
            'file options).']
    if 'worker' in sections:
        steps.append(
            'Do not copy the DSP configuration into the worker. Restore it with dsp_snapshot_restore where that tool '
            'exists, or apply it again through the agent, so that the worker checks every limit. For reference, see '
            f'accepted-configuration.json in {source("worker")}.')
    if 'state' in sections:
        steps.append('Start again what you stopped. Turn the amplifiers down first: starting the full stack can make '
                     'sound.')
    return steps


def restore(archive, output):
    """Unpack a verified archive into the new directory `output`. Never touches anything that exists.

    An archive that fails verification gives a report with findings, and leaves nothing behind."""
    checked = verify(archive)
    report = {**checked, 'output': None, 'warnings': [], 'next_steps': []}
    if not checked['ok']:
        return report
    directory = os.path.abspath(output)
    if reason := protected(os.path.realpath(directory)):
        raise BackupError(f'--output {shown(directory)}: is inside {reason}; choose another directory')
    try:
        os.mkdir(directory, 0o700)
    except FileExistsError:
        raise BackupError(f'--output {shown(directory)}: already exists and was left alone; name a new '
                          'directory') from None
    except OSError as error:
        raise BackupError(f'--output {shown(directory)}: {error.strerror}') from None
    names = []
    try:
        root_fd = open_directory(directory)
        try:
            def save(name):
                names.append(name)
                return new_file(root_fd, name)

            # The file may have changed since `verify`, so the bytes written go through every check again.
            checked = scan(archive, save)
        finally:
            os.close(root_fd)
    except BaseException as error:  # also on Ctrl-C: half a restore must not look like one
        original = problem(directory, error) if isinstance(error, OSError) else error
        try:
            discard(directory)
        except BackupError as left_behind:  # must not hide why the restore failed
            original.add_note(str(left_behind))
        if original is error:
            raise
        raise original from None
    report.update(checked)
    if not checked['ok']:
        discard(directory)
        return report
    report.update(output=directory,
                  warnings=version_warnings(checked['garage_audio_version']) + unknown_warnings(names),
                  next_steps=next_steps(directory, {name.partition('/')[0] for name in names}))
    return report


def discard(directory):
    """Remove the directory `restore` made. rmtree does not follow links."""
    try:
        shutil.rmtree(directory)
    except OSError as error:
        raise BackupError(f'{shown(directory)}: could not be removed after a failed restore: '
                          f'{error.strerror}') from None


# ---- text output -------------------------------------------------------------------------------
def format_created(report):
    counts = ', '.join(f'{name} {count}' for name, count in report['sections'].items())
    lines = [f'Wrote {shown(report["archive"])}', f'{report["files"]} files ({counts}), {report["bytes"]} bytes.']
    if report['skipped']:
        lines += ['', f'Skipped {len(report["skipped"])}:']
        lines += [f'  {shown(item["name"])}: {item["reason"]}' for item in report['skipped']]
    return '\n'.join([*lines, '', report['note']])


def format_verified(report):
    if report['ok']:
        return (f'{shown(report["archive"])}: OK\n{report["files"]} files, {report["bytes"]} bytes, created '
                f'{shown(report["created"])} by version {shown(report["garage_audio_version"])}.')
    lines = [f'{shown(report["archive"])}: FAILED']
    lines += ['  ' + (f'{shown(item["name"])}: ' if item['name'] is not None else '') + item['problem']
              for item in report['findings']]
    return '\n'.join(lines)


def format_restored(report):
    if not report['ok']:
        return format_verified(report) + '\nNothing was restored.'
    lines = [f'Restored {report["files"]} files, {report["bytes"]} bytes, into {shown(report["output"])}',
             'Nothing else was changed, and no service was stopped or started.']
    lines += [f'Warning: {warning}' for warning in report['warnings']]
    lines += ['', 'Next steps, by hand:']
    lines += [f'  {number}. {shown(step)}' for number, step in enumerate(report['next_steps'], 1)]
    return '\n'.join([*lines, '', NOTE])
