"""garage-audio backup and backup verify. Synthetic, standard library only.

Everything is read and written below a temporary directory. No Docker, network, root or sound device.
"""
import contextlib
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import random
import re
import socket
import stat
import tarfile
import tempfile
import time
import tracemalloc
import unittest
from unittest.mock import patch

from garage_audio import backup, cli

NOW = 1_800_000_000
FILENAME = 'garage-audio-backup-20270115T080000Z.tar.gz'
MARKER = 'fixture-credential-value'
STATE = {'rooms/' + 'a' * 32 + '.json': b'{"name": "garage"}',
         'measurement-jobs/one/excitation.wav': bytes(range(256)) * 9,
         'listening-profiles/caf\u00e9.json': b'{}', 'dsp-snapshots.json': b'[]', 'empty.json': b''}
CONFIG = {'audio-boot.json': b'{"lan": "192.168.1.10"}', 'docker-device.json': b'{"serial": "<SERIAL>"}',
          'tuning/tuning.json': b'{"version": 1}'}
WORKER = {'accepted-configuration.json': b'{"accepted": true}', 'tuning-audit.jsonl': b'{}\n{}\n'}
# Credential-like names that earlier releases did not recognise, and so saved.
SAVED_EARLIER = ('.env', 'agent-apikey.txt', 'api-key', 'authorization.json', 'bearer.txt', 'cookie.txt', 'id_rsa',
                 'netrc', 'private_keys.json', 'server.pem', 'x.key.bak', 'x.key~', 'x.p12', 'oauth.json')


def manifest_of(files):
    """A manifest that matches `files` exactly."""
    return {'schema': 1, 'created': 'now', 'garage_audio_version': backup.version(), 'skipped': [], 'entries': [
        {'name': name, 'section': name.split('/')[0], 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        for name, data in files.items()]}


def write(root, files):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.state, self.config, self.worker, self.output = (
            self.root / name for name in ('state', 'etc', 'evidence', 'out'))
        for path in (self.state, self.config, self.worker, self.output):
            path.mkdir()
        write(self.state, STATE)
        write(self.config, CONFIG)
        write(self.worker, WORKER)
        # Never look at the machine that runs the tests.
        for patcher in (patch.object(backup, 'DEFAULT_CONFIG', str(self.root / 'no-etc')),
                        patch.dict(os.environ)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('GARAGE_DASHBOARD_DATA_DIR', None)

    def cli(self, *argv, command=('backup',)):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([*command, *map(str, argv)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def create(self, **options):
        report = backup.create(backup.plan(self.state, self.config, self.worker, **options), self.output, lambda: NOW)
        return Path(report['archive']), report

    def members(self, archive):
        with tarfile.open(archive, 'r:gz') as tar:
            return [(info, tar.extractfile(info).read()) for info in tar]

    def skipped(self, report):
        return {item['name']: item['reason'] for item in report['skipped']}

    def leftovers(self):
        return [path.name for path in self.output.iterdir()]


class CreateTests(Case):
    def test_round_trip(self):
        archive, report = self.create()
        self.assertEqual(archive, self.output / FILENAME)
        self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o600)
        self.assertEqual(self.leftovers(), [FILENAME])
        expected = {f'{section}/{name}': data for section, files in
                    (('state', STATE), ('config', CONFIG), ('worker', WORKER)) for name, data in files.items()}
        members = self.members(archive)
        self.assertEqual(members[0][0].name, 'manifest.json')
        self.assertEqual({info.name: data for info, data in members[1:]}, expected)
        for info, _ in members:
            self.assertEqual((info.type, info.uid, info.gid, info.uname, info.gname, info.mode),
                             (tarfile.REGTYPE, 0, 0, '', '', 0o600))
        manifest = json.loads(members[0][1])
        self.assertEqual(set(manifest), {'schema', 'created', 'garage_audio_version', 'entries', 'skipped', 'note'})
        self.assertEqual((manifest['schema'], manifest['created']), (1, '2027-01-15T08:00:00Z'))
        self.assertIn('Keep it private', manifest['note'])
        self.assertEqual({entry['name']: entry for entry in manifest['entries']}, {
            name: {'name': name, 'section': name.split('/')[0], 'bytes': len(data),
                   'sha256': hashlib.sha256(data).hexdigest()} for name, data in expected.items()})
        checked = backup.verify(archive)
        self.assertTrue(checked['ok'], checked)
        self.assertEqual((checked['files'], checked['bytes']), (len(expected), sum(map(len, expected.values()))))
        self.assertEqual((report['files'], report['bytes']), (checked['files'], checked['bytes']))

    def test_plan_lists_section_source_and_name(self):
        plan = backup.plan(self.state, self.config, self.worker)
        self.assertIn(('config', str(self.config / 'tuning/tuning.json'), 'config/tuning/tuning.json'), plan)

    def test_only_the_named_host_files(self):
        write(self.config, {'approvals/one.json': b'1', 'auth/x': b'1', 'identity.json': b'1',
                            'tuning/other.json': b'1'})
        write(self.worker, {'ready.json': b'1'})
        names = {entry.archive_name for entry in backup.plan(self.state, self.config, self.worker)}
        self.assertEqual({name for name in names if not name.startswith('state/')},
                         {'config/' + name for name in CONFIG} | {'worker/' + name for name in WORKER})

    def test_special_files_are_skipped_and_reported(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'file').write_text(MARKER)
        (self.state / 'agent-token').write_text(MARKER)
        (self.state / 'passwd').symlink_to('/etc/passwd')
        (self.state / 'linked-directory').symlink_to(outside)
        os.mkfifo(self.state / 'pipe')
        os.link(outside / 'file', self.state / 'hard')
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(self.state / 'sock'))
        temporary = {name: 'lock or temporary file' for name in (
            'application.lock', 'jobs.lock', 'execution.lock', 'half.tmp', 'half.next', 'rooms/.write-' + 'b' * 32)}
        write(self.state, {**dict.fromkeys(temporary, b'x'), 'line\nbreak': b'x'})
        kept = {'.write-notes', 'rooms/.write-' + 'b' * 31}  # only the exact form is temporary
        write(self.state, dict.fromkeys(kept, b'x'))
        archive, report = self.create()
        reasons = {'state/agent-token': 'may hold a credential', 'state/passwd': 'symbolic link',
                   'state/linked-directory': 'symbolic link', 'state/pipe': 'named pipe', 'state/hard': 'hard link',
                   'state/sock': 'socket', 'state/line\nbreak': 'unsupported name',
                   **{'state/' + name: reason for name, reason in temporary.items()}}
        self.assertEqual(self.skipped(report), reasons)
        members = self.members(archive)
        self.assertEqual(self.skipped(json.loads(members[0][1])), reasons)
        self.assertEqual({info.name for info, _ in members[1:] if info.name.startswith('state/')},
                         {'state/' + name for name in {*STATE, *kept}})
        self.assertNotIn(MARKER.encode(), b''.join(data for _, data in members))
        self.assertTrue(backup.verify(archive)['ok'])
        self.assertIn(r"'state/line\nbreak'", backup.format_created(report))

    def test_no_credential_enters_from_a_parent_directory(self):
        secret = MARKER.encode()
        write(self.root / 'parent', {'data/room.json': b'{}', 'auth/dashboard-token': secret, 'auth/other': secret,
                                     'approvals/a.json': secret, 'x/Client-SECRET.json': secret, 'x/PASSWORDS': secret,
                                     'x/tls.key': secret, 'x/credentials/a': secret, 'human-authority.json': secret})
        report = backup.create(backup.plan(self.root / 'parent'), self.output, lambda: NOW)
        members = self.members(report['archive'])
        self.assertEqual([info.name for info, _ in members], ['manifest.json', 'state/data/room.json'])
        self.assertNotIn(secret, b''.join(data for _, data in members))
        self.assertIn('state/auth/', self.skipped(report))
        # The name rule holds by itself, without the directory rule.
        with patch.object(backup, 'PRIVATE_DIRECTORIES', ()):
            plan = backup.plan(self.root / 'parent')
        self.assertNotIn('state/auth/dashboard-token', [entry.archive_name for entry in plan])
        self.assertIn('state/auth/dashboard-token', self.skipped({'skipped': plan.skipped}))

    def test_limits(self):
        for limit, value, name in (('MAX_FILE', 1000, 'state/measurement-jobs/one/excitation.wav'),
                                   ('MAX_TOTAL', 2350, 'config/'), ('MAX_FILES', 6, 'config/docker-device.json')):
            with self.subTest(limit), patch.object(backup, limit, value), \
                    self.assertRaisesRegex(backup.BackupError, name):
                backup.plan(self.state, self.config, self.worker)
        plan = backup.plan(self.state)
        for limit, value in (('MAX_FILE', 1000), ('MAX_TOTAL', 100)):  # grown since the plan
            with self.subTest('create ' + limit), patch.object(backup, limit, value), \
                    self.assertRaisesRegex(backup.BackupError, 'state/.*limit'):
                backup.create(plan, self.output, lambda: NOW)
        self.assertEqual(self.leftovers(), [])

    def test_refuses_an_existing_output(self):
        for prepare in (lambda path: path.write_text('mine'), lambda path: path.symlink_to(self.root / 'target')):
            path = self.output / FILENAME
            prepare(path)
            with self.assertRaisesRegex(backup.BackupError, 'already exists'):
                self.create()
            self.assertFalse((self.root / 'target').exists())
            if not path.is_symlink():
                self.assertEqual(path.read_text(), 'mine')
            path.unlink()

    def test_never_writes_into_a_source(self):
        (self.root / 'alias').symlink_to(self.state)
        for output in (self.state, self.state / 'rooms', self.config, self.root / 'alias'):
            with self.subTest(output), self.assertRaisesRegex(backup.BackupError, 'inside a directory being backed up'):
                backup.create(backup.plan(self.state, self.config), output, lambda: NOW)

    def test_never_writes_into_another_live_state_directory(self):
        self.assertNotIn('GARAGE_DASHBOARD_DATA_DIR', os.environ)  # as under sudo
        for marker in backup.STATE_MARKERS:
            live = self.root / ('live-' + marker)
            write(live, {marker: b'', 'rooms/a.json': b'{}'})
            for output in (live, live / 'rooms'):
                with self.subTest(output), self.assertRaisesRegex(backup.BackupError, 'is inside a dashboard state'):
                    backup.create(backup.plan(self.state), output, lambda: NOW)
            self.assertEqual({path.name for path in live.rglob('*')}, {marker, 'rooms', 'a.json'})

    def test_a_failed_write_leaves_nothing(self):
        for error in (OSError(28, 'No space left on device'), KeyboardInterrupt()):
            with patch.object(tarfile.TarFile, 'addfile', side_effect=error), \
                    self.assertRaises((backup.BackupError, KeyboardInterrupt)):
                self.create()
            self.assertEqual(self.leftovers(), [])

    def test_files_that_change_after_the_plan(self):
        plan = backup.plan(self.state)
        (self.state / 'empty.json').unlink()
        (self.state / 'dsp-snapshots.json').unlink()
        (self.state / 'dsp-snapshots.json').symlink_to('/etc/passwd')
        (self.state / 'rooms').rename(self.root / 'moved')
        (self.state / 'rooms').symlink_to(self.root / 'moved')
        report = backup.create(plan, self.output, lambda: NOW)
        self.assertEqual({name for name, reason in self.skipped(report).items() if 'changed during' in reason},
                         {'state/empty.json', 'state/dsp-snapshots.json', 'state/rooms/' + 'a' * 32 + '.json'})
        self.assertEqual(report['files'], 2)
        self.assertTrue(backup.verify(report['archive'])['ok'])

    def test_each_file_is_opened_once(self):
        plan, opened, real = backup.plan(self.state), [], os.open

        def spy(path, flags, *args, **options):
            if not flags & (os.O_DIRECTORY | os.O_CREAT):
                self.assertTrue(flags & os.O_NOFOLLOW)
                opened.append(path)
            return real(path, flags, *args, **options)

        with patch('garage_audio.backup.os.open', spy):
            backup.create(plan, self.output, lambda: NOW)
        self.assertEqual(sorted(opened), sorted(Path(name).name for name in STATE))

    def test_credential_file_names_are_left_out(self):
        kept = ('monkey.json', 'keyboard.json', 'author.json', 'authorities.json', 'environment.json', '.write-notes')
        left_out = (*SAVED_EARLIER, 'auth', 'auth.json', 'passwd')
        write(self.state, {**dict.fromkeys(left_out, MARKER.encode()), **dict.fromkeys(kept, b'x')})
        archive, report = self.create()
        self.assertEqual(self.skipped(report), {'state/' + name: 'may hold a credential' for name in left_out})
        members = self.members(archive)
        self.assertEqual({info.name for info, _ in members[1:] if info.name.startswith('state/')},
                         {'state/' + name for name in (*STATE, *kept)})
        self.assertNotIn(MARKER.encode(), b''.join(data for _, data in members))

    def test_the_archive_and_then_its_directory_are_synced(self):
        synced, real = [], os.fsync

        def spy(fd):
            info = os.fstat(fd)
            synced.append((stat.S_IFMT(info.st_mode), info.st_ino))
            real(fd)

        with patch('garage_audio.backup.os.fsync', spy):
            archive, _ = self.create()
        self.assertEqual(synced, [(stat.S_IFREG, archive.stat().st_ino), (stat.S_IFDIR, self.output.stat().st_ino)])
        archive.unlink()

        def fail(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(5, 'Input/output error')
            real(fd)

        with patch('garage_audio.backup.os.fsync', fail), \
                self.assertRaisesRegex(backup.BackupError, 'Input/output error'):
            self.create()
        self.assertEqual(self.leftovers(), [])


class VerifyTests(Case):
    def build(self, *extra, manifest=None, files=None, first=True):
        """A bad archive made by hand. `extra` holds (TarInfo or name, bytes) pairs."""
        files = {'state/a.json': b'good'} if files is None else files
        manifest = manifest or {'schema': 1, 'created': 'now', 'garage_audio_version': '0', 'skipped': [], 'entries': [
            {'name': 'state/a.json', 'section': 'state', 'bytes': 4, 'sha256': hashlib.sha256(b'good').hexdigest()}]}
        members = [('manifest.json', json.dumps(manifest).encode()), *files.items()]
        path = self.root / 'bad.tar.gz'
        with tarfile.open(path, 'w:gz') as tar:
            for info, data in [*(members if first else members[::-1]), *extra]:
                if isinstance(info, str):
                    info = tarfile.TarInfo(info)
                if info.isreg():
                    info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return path

    def problems(self, path):
        report = backup.verify(path)
        self.assertEqual(report['ok'], not report['findings'])
        return ' | '.join(f'{item["name"]}: {item["problem"]}' for item in report['findings'])

    def entry(self, **changes):
        return {'schema': 1, 'created': 'now', 'garage_audio_version': '0', 'skipped': [], 'entries': [
            {'name': 'state/a.json', 'section': 'state', 'bytes': 4, 'sha256': hashlib.sha256(b'good').hexdigest(),
             **changes}]}

    def test_the_builder_makes_a_good_archive(self):
        self.assertEqual(self.problems(self.build()), '')

    def test_flipped_byte(self):
        archive, _ = self.create()
        data = bytearray(gzip.decompress(archive.read_bytes()))
        data[data.index(STATE['dsp-snapshots.json'] + b'\0' * 100)] ^= 1
        bad = self.root / 'flipped.tar.gz'
        bad.write_bytes(gzip.compress(bytes(data)))
        self.assertEqual(self.problems(bad), 'state/dsp-snapshots.json: SHA-256 does not match the manifest')
        packed = bytearray(archive.read_bytes())
        for position in (len(packed) // 2, len(packed) - 6):  # in the data, and in gzip's own checksum
            changed = bytearray(packed)
            changed[position] ^= 1
            bad.write_bytes(changed)
            self.assertTrue(self.problems(bad))
        bad.write_bytes(packed[:len(packed) // 2])
        self.assertTrue(self.problems(bad))

    def test_unexpected_members(self):
        for name, text in (('state/extra', 'not listed'), ('../x', "'..'"), ('state/../../x', "'..'"),
                           ('/state/x', 'absolute'), ('etc/x', 'outside'), ('state', 'outside'),
                           ('state//x', 'malformed'), ('state/a.json', 'more than once'),
                           ('manifest.json', 'more than once')):
            with self.subTest(name):
                self.assertIn(text, self.problems(self.build((name, b'good'))))

    def test_names_that_create_never_writes(self):
        long = '/'.join(['d' * 200] * 21)
        for name, text in (('state/line\nbreak', 'control'), ('state/\x1b[2J', 'control'),
                           ('state/\u202ex', 'control'),
                           ('state/\udcff', 'control'), ('state/' + 'n' * 256, 'longer than 255'),
                           ('state/' + '\u00e9' * 128 + '/x', 'longer than 255'), ('state/' + long, 'longer than 4096')):
            with self.subTest(name[:20]):
                self.assertIn(text, backup.name_problem(name))
                self.assertIn(text, self.problems(self.build((name, b''))))
                listed = self.build(manifest=self.entry(name=name), files={name: b'good'})
                self.assertIn('invalid', self.problems(listed))
        for name in ('state/' + 'n' * 255, 'state/' + '\u00e9' * 127, 'state/a b'):
            self.assertIsNone(backup.name_problem(name))

    def test_names_that_backup_leaves_out_are_refused(self):
        for name, text in (('state/auth/dashboard-token', 'credential'), ('state/approvals/apply-x.json', 'approval'),
                           ('state/human.json', 'credential'), ('state/tokens/a', 'credential'),
                           ('state/application.lock', 'lock or temporary'), ('state/x.tmp', 'lock or temporary'),
                           ('state/AUTH/x', 'approval'), ('config/tuning/secret.json', 'credential'),
                           ('worker/a.key', 'credential')):
            with self.subTest(name):
                self.assertIn(text, backup.name_problem(name) or '')
                self.assertIn(f'{name}: {backup.name_problem(name)}', self.problems(self.build((name, b'good'))))
                files = {name: b'good'}
                self.assertIn('invalid', self.problems(self.build(manifest=manifest_of(files), files=files)))

    def test_names_that_earlier_releases_saved_stay_valid(self):
        names = ['state/auth', 'state/approvals', 'state/rooms/auth', 'state/x.tmp/a.json', 'state/.write-notes',
                 *('state/' + name for name in SAVED_EARLIER)]
        files = dict.fromkeys(names, b'good')
        path = self.build(manifest=manifest_of(files), files=files)
        self.assertEqual(self.problems(path), '')
        # What `create` leaves out may grow; what an archive may hold must not shrink with it.
        with patch.multiple(backup, SECRET=re.compile(''), PRIVATE_DIRECTORIES=('x.tmp',), TRANSIENT=re.compile('')):
            self.assertEqual(self.problems(path), '')

    def test_an_archive_without_files_is_refused(self):
        path = self.build(manifest=manifest_of({}), files={})
        self.assertEqual(self.problems(path), 'None: manifest.json lists no files')

    def test_a_name_cannot_be_both_file_and_directory(self):
        for names, clash in ((('state/a', 'state/a/b'), True), (('state/a/b/c', 'state/a-b', 'state/a'), True),
                             (('state/a/b', 'state/a.json', 'state/a-b'), False)):
            manifest = self.entry()
            manifest['entries'] = [{**manifest['entries'][0], 'name': name} for name in names]
            problems = self.problems(self.build(manifest=manifest, files=dict.fromkeys(names, b'good')))
            with self.subTest(names):
                self.assertEqual('both as a file and as a directory' in problems, clash)
                self.assertEqual(bool(problems), clash)

    def test_members_that_are_not_regular_files(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE,
                     tarfile.DIRTYPE):
            info = tarfile.TarInfo('state/a.json')
            info.type, info.linkname = kind, '/etc/passwd'
            with self.subTest(kind):
                self.assertIn('not a regular file', self.problems(self.build((info, b''), files={})))

    def test_manifest_mismatches(self):
        self.assertIn('size is 4 bytes, the manifest says 5', self.problems(self.build(manifest=self.entry(bytes=5))))
        self.assertIn('SHA-256', self.problems(self.build(manifest=self.entry(sha256='0' * 64))))
        self.assertIn('missing', self.problems(self.build(files={})))
        self.assertIn('first member', self.problems(self.build(first=False)))
        for manifest in (self.entry(name='../x'), self.entry(section='config'), self.entry(bytes=True),
                         self.entry(sha256=None), {**self.entry(), 'schema': 2},
                         {**self.entry(), 'entries': None}, [1]):
            with self.subTest(manifest):
                self.assertIn('manifest.json', self.problems(self.build(manifest=manifest)))

    def test_limits(self):
        many = [(f'state/{number}', b'') for number in range(4)]
        for limit, value, extra, text in (('MAX_FILE', 1000, [('state/big', b'0' * 1001)], 'per file'),
                                          ('MAX_TOTAL', 900, [('state/big', b'0' * 901)], 'in total'),
                                          ('MAX_FILES', 3, many, 'more than 3 files')):
            path = self.build(*extra)
            with self.subTest(limit), patch.object(backup, limit, value):
                self.assertIn(text, self.problems(path))

    def test_a_small_file_cannot_unpack_without_end(self):
        # Extended and long-name headers, which tarfile reads whole. How it reads them, and so which finding
        # comes first, depends on the Python version; that little memory is needed must not.
        path = self.root / 'bomb.tar.gz'
        for kind in (tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK):
            for held in (10240, 48 * 1024 * 1024):  # the data is mostly absent, or really there
                info = tarfile.TarInfo('state/x')
                info.type, info.size = kind, 2 ** 40
                path.write_bytes(gzip.compress(info.tobuf(tarfile.GNU_FORMAT) + b'0' * held, 1))
                with self.subTest(kind=kind, held=held):
                    tracemalloc.start()
                    try:
                        started = time.monotonic()
                        problems = self.problems(path)
                        elapsed, peak = time.monotonic() - started, tracemalloc.get_traced_memory()[1]
                    finally:
                        tracemalloc.stop()
                    self.assertRegex(problems, 'asks for more data|damaged or not a backup archive')
                    self.assertLess(peak, 8 * 1024 * 1024)
                    self.assertLess(elapsed, 5)
                    code, out, err = self.cli('verify', path)
                    self.assertEqual((code, out), (1, ''))
                    self.assertIn('FAILED', err)

    def test_a_long_chain_of_headers_is_a_finding(self):
        # tarfile calls itself for each of these headers, until Python stops it.
        good = gzip.decompress(self.build().read_bytes()).rstrip(b'\0')
        good += b'\0' * (-len(good) % tarfile.BLOCKSIZE)  # both members, without the end of the archive
        path, target = self.root / 'chain.tar.gz', self.root / 'restored'
        finding = 'damaged or not a backup archive (RecursionError)'
        for kind in (tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK, tarfile.XHDTYPE):
            info = tarfile.TarInfo('././@LongLink')
            info.type = kind
            chain = info.tobuf(tarfile.GNU_FORMAT) * 5000
            for start in (b'', good):  # as the first member, and after valid ones
                path.write_bytes(gzip.compress(start + chain))
                with self.subTest(kind=kind, start=len(start)):
                    self.assertEqual(self.problems(path), f'None: {finding}')
                    code, out, err = self.cli('verify', path)
                    self.assertEqual((code, out), (1, ''))
                    self.assertIn(finding, err)
                    self.assertNotIn('Traceback', err)
                    before = sorted(self.root.rglob('*'))
                    # The second time the archive only turns bad after `verify`, when files are being written.
                    for checked in (backup.verify(path), {**backup.verify(path), 'ok': True, 'findings': []}):
                        with patch.object(backup, 'verify', return_value=checked):
                            code, out, err = self.cli('restore', path, '--output', target, command=())
                        self.assertEqual((code, out), (1, ''))
                        self.assertIn(finding, err)
                        self.assertIn('Nothing was restored', err)
                        self.assertNotIn('Traceback', err)
                        self.assertEqual(sorted(self.root.rglob('*')), before)

    def test_an_endless_tail_of_zeros_is_refused(self):
        path = self.build()
        path.write_bytes(gzip.compress(gzip.decompress(path.read_bytes()) + b'\0' * 200_000))
        self.assertEqual(self.problems(path), '')  # padding by itself is harmless
        with patch.multiple(backup, MAX_TOTAL=100, MAX_FILE=4096, MAX_FILES=3, CHUNK=1024):
            self.assertIn('unpacks to more than the size limit', self.problems(path))

    def test_hidden_or_missing_content(self):
        path = self.build()
        path.write_bytes(path.read_bytes() + gzip.compress(b'hidden'))
        self.assertIn('data follows', self.problems(path))
        for data in (b'', b'plain text', gzip.compress(b''), gzip.compress(b'\0' * 10240)):
            path.write_bytes(data)
            with self.subTest(data[:10]):
                self.assertTrue(self.problems(path))


class RestoreTests(Case):
    def setUp(self):
        super().setUp()
        self.target = self.root / 'restored'

    def build(self, files):
        return VerifyTests.build(self, manifest=manifest_of(files), files=files)

    def test_round_trip(self):
        archive, created = self.create()
        report = backup.restore(archive, self.target)
        self.assertEqual((report['ok'], report['findings'], report['warnings']), (True, [], []))
        self.assertEqual((report['output'], report['files']), (str(self.target), created['files']))
        expected = {f'{section}/{name}': data for section, files in
                    (('state', STATE), ('config', CONFIG), ('worker', WORKER)) for name, data in files.items()}
        paths = list(self.target.rglob('*'))
        restored = {str(path.relative_to(self.target)): path.read_bytes() for path in paths if path.is_file()}
        self.assertEqual(json.loads(restored.pop('manifest.json'))['schema'], 1)
        self.assertEqual(restored, expected)
        for path in (self.target, *paths):
            self.assertEqual(stat.S_IMODE(path.lstat().st_mode), 0o700 if path.is_dir() else 0o600, path)

    def test_a_refused_archive_leaves_nothing(self):
        for files in ({'state/a.json': b'good', 'state/auth/dashboard-token': b'x'}, {}):
            path = self.build(files)
            before = sorted(self.root.rglob('*'))
            with self.subTest(files):
                code, out, err = self.cli('restore', path, '--output', self.target, command=())
                self.assertEqual((code, out), (1, ''))
                self.assertIn('Nothing was restored', err)
                self.assertEqual(sorted(self.root.rglob('*')), before)

    def test_unknown_host_files_are_restored_with_a_warning(self):
        known = {**{'config/' + name: data for name, data in CONFIG.items()},
                 **{'worker/' + name: data for name, data in WORKER.items()}, 'state/anything': b'x'}
        unknown = ['config/evil.sh', 'config/tuning/evil', 'worker/extra']
        report = backup.restore(self.build({**known, **dict.fromkeys(unknown, b'x')}), self.target)
        self.assertTrue(report['ok'], report)
        self.assertEqual([warning.partition(':')[0] for warning in report['warnings']], unknown)
        for name in unknown:
            self.assertEqual((self.target / name).read_bytes(), b'x')

        for count, more in ((10, None), (13, 'and 3 more')):
            names = [f'config/new-{number:02}' for number in range(count)]
            target = self.root / f'restored-{count}'
            with self.subTest(count):
                code, out, err = self.cli('restore', self.build(dict.fromkeys(names, b'x')), '--output', target,
                                          '--json', command=())
                self.assertEqual((code, err), (0, ''))
                report = json.loads(out)
                self.assertTrue(report['ok'])
                self.assertEqual(report['files'], count)
                self.assertEqual([warning.partition(':')[0] for warning in report['warnings'][:10]], names[:10])
                self.assertEqual(len(report['warnings']), 11 if more else 10)
                if more:
                    self.assertIn(more, report['warnings'][10])

    def test_everything_backup_writes_can_be_restored(self):
        words = ('room', 'garage', 'take 2', 'notes', 'sweep.wav', 'rooms', 'a-b_c', 'caf\u00e9.json',
                 '\u97f3\u697d', '\u00dcbung', *SAVED_EARLIER,
                 # By the kind of the entry, or always, these are left out.
                 'auth', 'Approvals', 'x.tmp', 'jobs.LOCK', 'agent-token')
        rng = random.Random(13)
        for number in range(300):
            tree = self.root / 'trees' / str(number)
            write(tree, {'ordinary.json': b'{}'})
            for _ in range(rng.randrange(5)):
                name = '/'.join(rng.choice(words) for _ in range(rng.randint(1, 3)))
                with contextlib.suppress(FileExistsError, NotADirectoryError, IsADirectoryError):
                    write(tree, {name: rng.randbytes(rng.randrange(20))})
            created = backup.create(backup.plan(tree), self.output, lambda now=NOW + number: now)
            checked = backup.verify(created['archive'])
            self.assertEqual((checked['findings'], checked['files']), ([], created['files']), number)


class CommandTests(Case):
    def test_create_and_verify(self):
        code, out, err = self.cli('--state', self.state, '--config-dir', self.config, '--worker-evidence', self.worker,
                                  '--output', self.output, '--json')
        self.assertEqual((code, err), (0, ''))
        report = json.loads(out)
        self.assertEqual(report['sections'], {'state': 5, 'config': 3, 'worker': 2})
        code, out, err = self.cli('verify', report['archive'])
        self.assertEqual((code, err), (0, ''))
        self.assertIn('OK', out)
        for argv in (['verify', report['archive'], '--json'], ['--json', 'verify', report['archive']]):
            code, out, _ = self.cli(*argv)
            self.assertEqual((code, json.loads(out)['ok']), (0, True))

    def test_state_from_the_environment_and_no_host_configuration(self):
        os.environ['GARAGE_DASHBOARD_DATA_DIR'] = str(self.state)
        code, out, _ = self.cli('--output', self.output)
        self.assertEqual(code, 0)
        self.assertIn('state 5, config 0, worker 0', out)
        self.assertIn('config/: ', out)
        self.assertIn('Keep it private', out)

    def test_the_default_configuration_directory(self):
        (self.config / 'docker-device.json').unlink()
        with patch.object(backup, 'DEFAULT_CONFIG', str(self.config)):
            plan = backup.plan(self.state)
        self.assertEqual([entry.archive_name for entry in plan if entry.section == 'config'],
                         ['config/audio-boot.json', 'config/tuning/tuning.json'])
        self.assertEqual(plan.skipped, [{'name': 'config/docker-device.json', 'reason': 'not found'}])

    def test_invalid_input_exits_2(self):
        (self.root / 'link').symlink_to(self.state)
        (self.root / 'hollow').mkdir()
        state = ['--state', self.state, '--output', self.output]
        for argv, text in (([], 'GARAGE_DASHBOARD_DATA_DIR'),
                           (['--state', self.root / 'absent'], 'No such file'),
                           (['--state', self.root / 'link'], 'symbolic link'),
                           (['--state', self.root / 'hollow', '--output', self.output], 'no file to back up'),
                           ([*state, '--config-dir', self.root / 'absent'], '--config-dir'),
                           ([*state, '--worker-evidence', self.root / 'absent'], '--worker-evidence'),
                           (['--state', self.state, '--output', self.root / 'absent'], '--output'),
                           ([*state, '--unknown'], 'unrecognized'),
                           (['verify'], 'ARCHIVE'),
                           (['verify', self.root / 'absent'], 'No such file'),
                           (['verify', self.state], 'not a regular file'),
                           ([*state, 'verify', self.root / 'absent'], 'takes only ARCHIVE')):
            with self.subTest(argv):
                code, out, err = self.cli(*argv)
                self.assertEqual((code, out), (2, ''))
                self.assertIn(text, err)
        self.assertEqual(self.leftovers(), [])

    def test_a_mismatch_exits_1(self):
        bad = self.root / 'bad.tar.gz'
        bad.write_bytes(b'not an archive')
        code, out, err = self.cli('verify', bad)
        self.assertEqual((code, out), (1, ''))
        self.assertIn('FAILED', err)
        code, out, _ = self.cli('verify', bad, '--json')
        self.assertEqual((code, json.loads(out)['ok']), (1, False))


if __name__ == '__main__':
    unittest.main()
