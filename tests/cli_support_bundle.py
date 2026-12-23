"""garage-audio restore and support-bundle. Synthetic, standard library only.

Files live in a temporary directory; the machine, its programs and its journal come from a fake host.
No Docker, network, root or sound device.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

# Modules, not names: unittest would run imported test cases again.
import cli_backup
import cli_doctor
import cli_mcp_config
from garage_audio import backup, cli, doctor, support_bundle

NOW = cli_backup.NOW
HOSTNAME = 'synthetic-box.example'
SERIAL, MAC, ADDRESS = cli_doctor.SERIAL, '02:00:00:00:00:01', '192.168.1.10'
SECRETS = {'serial': SERIAL, 'mac': MAC, 'address': ADDRESS, 'bearer': 'synthetic-bearer-abcdef',
           'numbered bearer': 'synthetic0123456789', 'key': 'sk-synthetic-0123456789', 'host': 'synthetic-box',
           'home': '/home/someone', 'user': 'fixtureperson', 'json': 'jsonsecretvalue', 'env': 'envsecretvalue',
           'hex': 'abcdef0123456789abcdef0123456789', 'ipv6': '2001:db8:1:2:3:4:5:6'}
JWT = 'eyJhbGciOiJub25lIn0.eyJzdWIiOiJzeW50aGV0aWMifQ.c3ludGhldGlj'
# Joined because scripts/check-no-host-values.py forbids the literal in tracked files.
MAC_HOME = '/' + 'Users' + '/'
# name: (log line, what must not survive, what must)
LEAKS = {
    'URL password': ('GET https://urluser:urlpass@music.example/info', ('urluser', 'urlpass'), '@music.example/info'),
    'URL user': ('clone ssh://urluser@music.example/x', ('urluser',), '@music.example/x'),
    'URL with an odd password': ('GET http://urluser:ur/l@pa#ss@music.example/x', ('urluser', 'ur/l', 'pa#ss'),
                                 '@music.example/x'),
    'URL to an address': (f'GET http://urluser:urlpass@{ADDRESS}:8095/', ('urluser', 'urlpass', ADDRESS), ':8095/'),
    'bare JWT': (f'sent {JWT} twice', (JWT, *JWT.split('.')), ' twice'),
    'half a JWT': ('sent eyJhbGciOiJub25lIn0 cut', ('eyJhbGciOiJub25lIn0',), ' cut'),
    'Serial Number': ('Serial Number: QX-one-77', ('QX-one-77',), 'Serial Number: '),
    'SerialNumber': ('usb 1-2: SerialNumber=QXtwo', ('QXtwo',), 'usb 1-2: SerialNumber='),
    'udev serial': ('ID_SERIAL_SHORT=QXthree', ('QXthree',), 'ID_SERIAL_SHORT='),
    'key': ('opened with key=keyvalue, ok', ('keyvalue',), 'opened with key=<redacted>, ok'),
    'named key': ('client_key: keyvalue sshKey=othervalue', ('keyvalue', 'othervalue'),
                  'client_key: <redacted> sshKey='),
    'quoted key': ('{"key": "two words", "volume": 3}', ('two', 'words'), '"volume": 3'),
    'escaped JSON': (r'{\\"key\\":\\"keyvalue\\"}', ('keyvalue',), 'key'),
    'quoted password': ('password="two words" next', ('two', 'words'), ' next'),
    'psk': ('wpa_psk=pskvalue', ('pskvalue',), 'wpa_psk='),
    'passphrase': ('passphrase: correct horse, battery', ('correct', 'horse', 'battery'), 'passphrase: '),
    'quoted passphrase': ('"passphrase": "correct horse", "ok": 1', ('correct', 'horse'), '"ok": 1'),
    'session': ('session=sessionvalue; path=/', ('sessionvalue',), 'session=<redacted>; path=/'),
    'session id': ('session_id: sessionvalue', ('sessionvalue',), 'session_id: '),
    'e-mail': ('login of some.one+tag@mail.example.', ('some.one', 'tag', 'mail.example'), 'login of <email>.'),
    'encoded e-mail': ('GET /x?login=someone%40mail.example&y=1', ('someone', 'mail.example'), '&y=1'),
    'GitHub token': ('used ghp_synthetic0000000000 once', ('ghp_', 'synthetic0'), ' once'),
    'fine-grained GitHub token': ('used github_pat_synthetic_00000000 once', ('github_pat', 'synthetic_0'), ' once'),
    'AWS key': ('used AKIAIOSFODNN7EXAMPLE once', ('AKIA',), ' once'),
    'Tailscale key': ('joined with ' + 'tskey-' + 'auth-kSYNTHETIC0000-abcdefghijklmnop' + ' once',
                      ('tskey', 'kSYNTHETIC0000', 'abcdefghijklmnop'), 'joined with <token> once'),
    'Tailscale key in a variable': ('TS_AUTHKEY=' + 'tskey-' + 'client-kSYNTHETIC1111-abcdefghijklmnop',
                                    ('tskey', 'kSYNTHETIC1111'), 'TS_AUTHKEY='),
    'encoded Tailscale key': ('GET /x?next=a%3D' + 'tskey-' + 'auth-kSYNTHETIC2222-abcdefghijklmnop' + '&y=1',
                              ('tskey', 'kSYNTHETIC2222'), 'next=a%3D<token>&y=1'),
    'tailnet name': ('lookup of other-box.tail0000.ts.net failed', ('other-box', 'tail0000', 'ts.net'),
                     'lookup of <tailnet-host> failed'),
    'tailnet URL': ('GET https://other-box.tail0000.ts.net:8443/info', ('other-box', 'tail0000'),
                    'GET https://<tailnet-host>:8443/info'),
    'tailnet URL with a password': ('GET https://urluser:urlpass@other-box.tail0000.ts.net/x',
                                    ('urluser', 'urlpass', 'other-box', 'tail0000'), '@<tailnet-host>/x'),
    'encoded tailnet URL': ('GET /x?next=https%3A%2F%2Fother-box.tail0000.ts.net%2Finfo', ('other-box', 'tail0000'),
                            'https%3A%2F%2F<tailnet-host>%2Finfo'),
    'tailnet name of this machine': ('serving synthetic-box.tail0000.ts.net now', ('synthetic-box', 'tail0000'),
                                     'serving <tailnet-host> now'),
    'tailnet name with a final dot': ('PTR Other-Box.Tail0000.TS.NET. found', ('Other-Box', 'Tail0000', 'TS.NET'),
                                      'PTR <tailnet-host>. found'),
    'tailnet without a machine': ('search tail0000.ts.net, local', ('tail0000',), 'search <tailnet-host>, local'),
    'short tailnet name': ('peer nas.tail1a2b3.ts.net is up', ('nas', 'tail1a2b3'), 'peer <tailnet-host> is up'),
    'Spotify user': ('playing for spotify:user:syntheticlistener now', ('syntheticlistener',),
                     'for spotify:user:<redacted> now'),
    'Spotify playlist': ('open "spotify:user:syntheticlistener:playlist:abc", ok', ('syntheticlistener',),
                         '"spotify:user:<redacted>:playlist:abc", ok'),
    'Spotify cookies': ('sp_dc=AQsyntheticdc; sp_key=synthetickey; sp_t=synthetict; path=/',
                        ('AQsyntheticdc', 'synthetickey', 'synthetict'),
                        'sp_dc=<redacted>; sp_key=<redacted>; sp_t=<redacted>; path=/'),
    'Spotify cookie header': ('Cookie: sp_t=synthetict; sp_dc=AQsyntheticdc', ('synthetict', 'AQsyntheticdc'),
                              'Cookie: <redacted>; sp_dc=<redacted>'),
    'S/N': ('S/N: QWERTY99', ('QWERTY99',), 'S/N: <redacted>'),
    'serial#': ('serial# ABC123XYZ found', ('ABC123XYZ',), 'serial# <redacted> found'),
    'serial# with a colon': ('Serial #: ABCxyz found', ('ABCxyz',), 'Serial #: <redacted> found'),
    'serial# without a space': ('serial#ABCxyz found', ('ABCxyz',), 'serial#<redacted> found'),
    'username': ('username=synthetic.person, ok', ('synthetic.person',), 'username=<redacted>, ok'),
    'user': ('user: syntheticperson logged in', ('syntheticperson',), 'user: <redacted> logged in'),
    'user name': ('User Name: syntheticperson', ('syntheticperson',), 'User Name: <redacted>'),
    'user_name': ('ma_user_name=syntheticperson', ('syntheticperson',), 'ma_user_name=<redacted>'),
    'login': ('GET /x?login=syntheticperson&y=1', ('syntheticperson',), 'login=<redacted>&y=1'),
    'account': ('account = syntheticperson', ('syntheticperson',), 'account = <redacted>'),
    'camel case account': ('remoteUser=syntheticperson', ('syntheticperson',), 'remoteUser=<redacted>'),
    'JSON username': ('{"username": "synthetic person", "volume": 3}', ('synthetic', 'person'),
                      '{"username": <redacted>, "volume": 3}'),
    'escaped JSON username': (r'{\\"username\\":\\"syntheticperson\\",\\"volume\\":3}', ('syntheticperson',), 'volume'),
    'user of this machine': ('user=fixtureperson on synthetic-box', ('fixtureperson', 'synthetic-box'),
                             'user=<redacted> on <host>'),
    'password in the place of a user': ('login: password synthetic1', ('synthetic1',), 'login: '),
    'passphrase inside an account': ('{"user": {"passphrase": "correct horse"}}', ('correct', 'horse'), '"user": '),
}
ORDINARY = (
    'Correct the named key, then run this again.', 'monkey=1 hotkey: play', 'keys: volume, balance', 'keyboard: none',
    'sessions=2', 'Session opened for the audio service', 'user@1000.service: Deactivated successfully.',
    'Started getty@tty1.service - Getty on tty1.', 'image name@sha256 pinned by registry digest',
    'GET http://music.example:8095/a@b answered', 'media.session.quantum = 1024', 'usb 1-2: new high-speed USB device',
    'the ops MCP configuration cannot be used', 'the boot configuration is private to root',
    'assets.net', 'tests.network', 'parts.netloc', 'results.ts',
    f'GET https://example.com{MAC_HOME}guide answered', f'GET http://music.example:8095{MAC_HOME}guide answered',
    f'see docs{MAC_HOME}guide.md', f'{MAC_HOME.lower()}guide', f'nothing in {MAC_HOME} yet', 'users: 2',
    'sudo usermod -aG audio "$USER", then log out and in again.', 'this account is in group audio',
    'Run this as the account that owns the file.', 'superuser: no', 'spotify:track:abc',
    'the serial number is not shown', 'a.b.ts.net-old')
JOURNAL = f'''started on {HOSTNAME} (SYNTHETIC-BOX) by fixtureperson
identity serial={SERIAL} carrier {MAC}
no answer from {ADDRESS}. Retrying {ADDRESS}: refused; [{SECRETS['ipv6']}] and {SECRETS['ipv6']}: refused
Authorization: Bearer {SECRETS['bearer']}
sent Bearer {SECRETS['bearer']} and bearer {SECRETS['numbered bearer']}
key {SECRETS['key']} in /home/someone/keys
{{"access_token": "{SECRETS['json']}", "interface": {{"Serial": "{SERIAL}"}}}}
GARAGE_AGENT_TOKEN={SECRETS['env']} image {SECRETS['hex']}
{chr(10).join(line for line, _, _ in LEAKS.values())}
\x1b[32m{ADDRESS}\x1b[0m playing normally'''


def run_cli(argv, host=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main([str(item) for item in argv], host)
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class RestoreTests(cli_backup.Case):
    def setUp(self):
        super().setUp()
        self.archive, _ = self.create()
        self.target = self.root / 'restored'

    def rebuild(self, change=None, *extra):
        """The good archive with its manifest changed, or with members added."""
        path = self.root / 'changed.tar.gz'
        with tarfile.open(path, 'w:gz') as tar:
            for info, data in self.members(self.archive):
                if info.name == backup.MANIFEST and change:
                    manifest = json.loads(data)
                    change(manifest)
                    data = json.dumps(manifest).encode()
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            for info in extra:
                tar.addfile(info)
        return path

    def outside(self):
        """Everything but the restored directory: it must never change."""
        return {str(path): (path.lstat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                for path in self.root.rglob('*') if not path.is_relative_to(self.target)}

    def test_restored_bytes_and_modes(self):
        previous = os.umask(0)  # the modes must not depend on it
        self.addCleanup(os.umask, previous)
        before = self.outside()
        report = backup.restore(self.archive, self.target)
        self.assertEqual((report['ok'], report['output'], report['warnings']), (True, str(self.target), []))
        expected = {f'{section}/{name}': data for section, files in
                    (('state', cli_backup.STATE), ('config', cli_backup.CONFIG), ('worker', cli_backup.WORKER))
                    for name, data in files.items()}
        found = {str(path.relative_to(self.target)): path for path in self.target.rglob('*') if path.is_file()}
        self.assertEqual({name: path.read_bytes() for name, path in found.items() if name != backup.MANIFEST}, expected)
        self.assertEqual(json.loads(found[backup.MANIFEST].read_text())['schema'], 1)
        for path in (self.target, *self.target.rglob('*')):
            self.assertEqual(stat.S_IMODE(path.lstat().st_mode), 0o700 if path.is_dir() else 0o600, path)
        self.assertEqual(self.outside(), before)

    def test_existing_output_is_refused(self):
        self.target.mkdir()
        (self.target / 'mine').write_text('mine')
        (self.root / 'link').symlink_to(self.target)
        (self.root / 'dangling').symlink_to(self.root / 'nowhere')
        for output in (self.target, self.root / 'link', self.root / 'dangling', self.archive):
            with self.subTest(output), self.assertRaisesRegex(backup.BackupError, 'already exists'):
                backup.restore(self.archive, output)
        self.assertEqual([path.name for path in self.target.iterdir()], ['mine'])
        self.assertFalse((self.root / 'nowhere').exists())
        code, _, err = run_cli(['restore', self.archive, '--output', self.target])
        self.assertEqual(code, 2)
        self.assertIn('already exists', err)
        self.assertEqual(run_cli(['restore', self.archive, '--output', self.target, '--force'])[0], 2)

    def test_live_locations_are_refused(self):
        os.environ['GARAGE_DASHBOARD_DATA_DIR'] = str(self.state)
        (self.root / 'alias').symlink_to(self.state)
        with patch.object(backup, 'DEFAULT_CONFIG', str(self.config)), \
                patch.object(backup.os, 'mkdir', side_effect=AssertionError('must not be reached')):
            for output in (self.state / 'new', self.root / 'alias/new', self.config / 'new', '/etc/garage-new',
                           '/var/lib/docker/volumes/new'):
                with self.subTest(output), self.assertRaisesRegex(backup.BackupError, 'is inside'):
                    backup.restore(self.archive, output)

    def test_a_live_state_directory_is_recognised_without_the_variable(self):
        self.assertNotIn('GARAGE_DASHBOARD_DATA_DIR', os.environ)  # as under sudo
        for marker in backup.STATE_MARKERS:
            live = self.root / ('live-' + marker)
            cli_backup.write(live, {marker: b'', 'rooms/a.json': b'{}'})
            alias = self.root / ('alias-' + marker)
            alias.symlink_to(live / 'rooms')
            for output in (live / 'new', live / 'rooms/new', alias / 'new'):
                with self.subTest(output):
                    code, out, err = run_cli(['restore', self.archive, '--output', output])
                    self.assertEqual((code, out), (2, ''))
                    self.assertIn('is inside a dashboard state directory', err)
                    self.assertFalse(output.exists())

    def test_the_first_error_survives_a_failed_cleanup(self):
        full = OSError(28, 'No space left on device')
        for first, error, text in ((full, backup.BackupError, 'No space left'),
                                   (KeyboardInterrupt(), KeyboardInterrupt, '')):
            with patch.object(backup, 'scan', side_effect=[backup.verify(self.archive), first]), \
                    patch.object(backup.shutil, 'rmtree', side_effect=OSError(16, 'Device or resource busy')), \
                    self.assertRaisesRegex(error, text) as caught:
                backup.restore(self.archive, self.target)
            self.assertIn('could not be removed', ''.join(caught.exception.__notes__))
            self.target.rmdir()
        with patch.object(backup, 'scan', side_effect=[backup.verify(self.archive), full]), \
                patch.object(backup.shutil, 'rmtree', side_effect=OSError(16, 'Device or resource busy')):
            code, _, err = run_cli(['restore', self.archive, '--output', self.target])
        self.assertEqual(code, 2)
        self.assertRegex(err, r'(?s)No space left.*could not be removed')

    def test_a_tampered_archive_leaves_nothing(self):
        link = tarfile.TarInfo('state/link')
        link.type, link.linkname = tarfile.SYMTYPE, '/etc/passwd'

        def wrong_hash(manifest):
            manifest['entries'][0]['sha256'] = '0' * 64
        for path in (self.rebuild(wrong_hash), self.rebuild(None, link), self.rebuild(None, tarfile.TarInfo('../x')),
                     self.rebuild(None, tarfile.TarInfo('state/extra'))):
            code, out, err = run_cli(['restore', path, '--output', self.target])
            self.assertEqual((code, out), (1, ''))
            self.assertIn('Nothing was restored', err)
            self.assertFalse(self.target.exists())
        self.assertFalse((self.root / 'x').exists())
        code, out, _ = run_cli(['restore', path, '--output', self.target, '--json'])
        self.assertEqual((code, json.loads(out)['output']), (1, None))

    def test_an_archive_that_changes_after_verification(self):
        def wrong_hash(manifest):
            manifest['entries'][-1]['sha256'] = '0' * 64
        bad, good = self.rebuild(wrong_hash), backup.verify(self.archive)
        with patch.object(backup, 'verify', return_value=good):
            report = backup.restore(bad, self.target)
        self.assertFalse(report['ok'])
        self.assertIn('SHA-256', report['findings'][0]['problem'])
        self.assertFalse(self.target.exists())

    def test_a_failed_write_leaves_nothing(self):
        real = os.write

        def full(fd, data):
            if bytes(data) == cli_backup.STATE['dsp-snapshots.json']:
                raise OSError(28, 'No space left on device')
            return real(fd, data)
        for replacement, error, text in ((full, backup.BackupError, 'dsp-snapshots.json: No space left'),
                                         (KeyboardInterrupt, KeyboardInterrupt, '')):
            with patch.object(backup.os, 'write', side_effect=replacement), self.assertRaisesRegex(error, text):
                backup.restore(self.archive, self.target)
            self.assertFalse(self.target.exists())

    def test_versions(self):
        self.assertEqual(run_cli(['restore', self.rebuild(lambda manifest: manifest.update(schema=2)),
                                  '--output', self.target])[0], 1)
        self.assertFalse(self.target.exists())
        for number, (made_by, text) in enumerate((('999.0', 'newer version 999.0'), ('0.0.1', None),
                                                  (backup.version(), None), ('unknown', 'Cannot compare'))):
            path = self.rebuild(lambda manifest: manifest.update(garage_audio_version=made_by))
            report = backup.restore(path, self.root / f'restored-{number}')
            with self.subTest(made_by):
                self.assertTrue(report['ok'])
                self.assertEqual(len(report['warnings']), 1 if text else 0)
                self.assertIn(text or '', ''.join(report['warnings']))
        self.assertEqual(backup.release('0.2'), backup.release('0.2.0'))
        self.assertLess(backup.release('0.9'), backup.release('0.10'))

    def test_next_steps_are_printed_and_never_run(self):
        with patch.object(subprocess, 'Popen', side_effect=AssertionError('no program may start')), \
                patch.object(os, 'system', side_effect=AssertionError('no program may start')):
            code, out, err = run_cli(['restore', self.archive, '--output', self.target])
        self.assertEqual((code, err), (0, ''))
        for text in ('docker stop', 'aside', '1000:1000', 'check-host-config', 'dsp_snapshot_restore',
                     'accepted-configuration.json', str(self.target / 'state'), 'Keep it private'):
            self.assertIn(text, out)
        only_state = backup.create(backup.plan(self.state), self.output, lambda: NOW + 1)['archive']
        steps = ' '.join(backup.restore(only_state, self.root / 'second')['next_steps'])
        self.assertNotIn('check-host-config', steps)
        self.assertNotIn('worker', steps)

    def test_invalid_input_exits_2(self):
        for argv in ([self.archive], [self.root / 'absent', '--output', self.target],
                     [self.archive, '--output', self.root / 'absent/new']):
            code, out, err = run_cli(['restore', *argv])
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err)
        self.assertFalse(self.target.exists())


class BundleHost(cli_doctor.FakeHost):
    def __init__(self, root):
        super().__init__(root, {'USER': 'fixtureperson', 'MA_URL': f'http://{ADDRESS}:8095',
                                'GARAGE_APP_URL': f'http://{ADDRESS}:8098'})
        self.calls = []
        self.journal = (0, JOURNAL, '')

    def run(self, argv, timeout=doctor.PROBE_SECONDS):
        self.calls.append(argv)
        return self.answer(self.journal)


class BundleTests(cli_doctor.Case):
    def setUp(self):
        super().setUp()
        self.host = BundleHost(self.root / 'host')
        self.root, self.top = self.root / 'host', self.root
        self.install()
        self.output = self.top / 'bundle.json'
        # Never the names of the machine and the account that run the tests.
        for patcher in (patch.object(support_bundle.socket, 'gethostname', return_value=HOSTNAME),
                        patch.object(support_bundle.pwd, 'getpwuid',
                                     return_value=SimpleNamespace(pw_name='fixtureaccount'))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def bundle(self, *argv):
        code, out, err = run_cli(['support-bundle', '--output', self.output, *argv], self.host)
        self.assertEqual((code, err), (0, ''))
        self.assertIn(support_bundle.REVIEW, out)
        return json.loads(self.output.read_text()), self.output.read_text()

    def test_nothing_private_in_the_file(self):
        document, text = self.bundle('--logs')
        for name, value in SECRETS.items():
            with self.subTest(name):
                self.assertIn(value, JOURNAL)
                self.assertNotIn(value.lower(), text.lower())
        logs = '\n'.join(document['logs'])
        for name, (_, values, kept) in LEAKS.items():
            with self.subTest(name):
                self.assertIn(kept, logs)
                for value in values:
                    self.assertNotIn(value, logs)
        self.assertIsNone(cli_mcp_config.host_value_pattern().search(text))
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        self.assertEqual(document['logs'][0], 'started on <host> (<host>) by <user>')
        self.assertEqual(document['logs'][-1], '<ip> playing normally')
        self.assertEqual(self.host.calls, [list(support_bundle.JOURNAL)])

    def test_contents(self):
        document, _ = self.bundle()
        self.assertEqual(set(document), {'schema', 'created', 'version', 'python', 'platform', 'doctor', 'status',
                                         'recovery', 'logs'})
        self.assertEqual((document['schema'], document['python'], document['logs']), (1, '3.13.1', None))
        self.assertEqual(set(document['platform']), {'system', 'release', 'machine'})
        self.assertEqual(document['status']['mode'], 'ready')
        self.assertFalse(document['recovery']['available'])

    def test_no_program_or_network_without_logs(self):
        document, _ = self.bundle()
        self.assertEqual((self.host.calls, self.host.network_calls), ([], []))
        checks = {item['id']: item for item in document['doctor']['checks']}
        self.assertEqual([item[0] for item in doctor.CHECKS], list(checks))
        for name in ('docker', 'docker-compose', 'music-assistant', 'mcp-endpoint'):
            self.assertEqual(checks[name]['status'], 'skip')
            self.assertIn('support bundle', checks[name]['summary'])
        self.assertEqual(checks['boot-config']['status'], 'pass')
        self.assertTrue(document['doctor']['ok'])
        self.assertEqual(sum(document['doctor']['summary'].values()), len(checks))
        self.assertEqual(document['doctor']['summary']['fail'], 0)

    def test_only_known_local_probes_are_passed_on(self):
        self.host.new_probe = lambda: self.fail('must not be called')
        self.host.new_value = 'unreviewed'
        for journal in (False, True):
            for name in ('new_probe', 'new_value', 'absent', 'http_status', 'tcp_open'):
                offline = support_bundle.Offline(self.host, journal=journal)
                with self.subTest(name), self.assertRaises(OSError):
                    getattr(offline, name)
                self.assertTrue(offline.blocked)
            for name in support_bundle.Offline.ALLOWED:
                offline = support_bundle.Offline(self.host, journal=journal)
                self.assertEqual(getattr(offline, name), getattr(self.host, name))
                self.assertFalse(offline.blocked)
        journal = list(support_bundle.JOURNAL)
        for allowed, argv in ((False, journal), (True, ['docker', 'version']), (True, [*journal, '--follow'])):
            with self.assertRaises(OSError):
                support_bundle.Offline(self.host, journal=allowed).run(argv)
        self.assertEqual((self.host.calls, self.host.network_calls), ([], []))
        self.assertEqual(support_bundle.Offline(self.host, journal=True).run(journal), self.host.journal)

    def test_a_check_that_gains_an_unknown_probe_is_skipped(self):
        self.host.new_probe = lambda: self.fail('must not be called')

        def check(host, options):
            host.new_probe()
        with patch.object(doctor, 'CHECKS', tuple((name, check if name == 'numpy' else function)
                                                  for name, function in doctor.CHECKS)):
            document, _ = self.bundle()
        checks = {item['id']: item for item in document['doctor']['checks']}
        self.assertIn('support bundle', checks['numpy']['summary'])
        self.assertEqual((checks['numpy']['status'], checks['python']['status']), ('skip', 'pass'))

    def test_a_check_that_needed_no_blocked_probe_keeps_its_result(self):
        self.host.environ['DOCKER_HOST'] = 'tcp://docker.example:2376'
        del self.host.environ['MA_URL']
        checks = {item['id']: item for item in self.bundle()[0]['doctor']['checks']}
        self.assertEqual((checks['docker']['status'], checks['docker']['summary']),
                         ('warn', 'DOCKER_HOST points at another machine'))
        self.assertIn('support bundle', checks['docker-compose']['summary'])
        self.assertEqual(checks['music-assistant']['summary'], 'not configured here')

    def test_logs_that_cannot_be_read(self):
        for answer, text in ((FileNotFoundError(2, 'No such file or directory'), 'cannot be run'),
                             (subprocess.TimeoutExpired('journalctl', 1), 'in time'),
                             ((1, '', f'refused for {ADDRESS}'), 'status 1: refused for <ip>')):
            self.host.journal = answer
            document = support_bundle.collect(self.host, logs=True)
            self.assertIsNone(document['logs'])
            self.assertIn(text, document['logs_error'])

    def test_the_self_check_refuses_without_redaction(self):
        with patch.object(support_bundle, 'redact', lambda host, document: document):
            code, out, err = run_cli(['support-bundle', '--logs', '--output', self.output], self.host)
        self.assertEqual((code, out), (1, ''))
        self.assertFalse(self.output.exists())
        for name in ('<mac>', '<ip>', '<token>', '<hex>', '/home/<user>', 'credential', 'host name', 'user name',
                     'device serial'):
            self.assertIn(name, err)
        for name, value in SECRETS.items():
            self.assertNotIn(value.lower(), err.lower(), name)

    def test_every_pattern_is_checked_on_its_own(self):
        self.host.sensitive.add(SERIAL)
        for name, value in SECRETS.items():
            text = json.dumps({'a': ['fine', {'b': f'token={value}' if name in ('json', 'env') else
                                              f'bearer {value}' if 'bearer' in name else value}]})
            with self.subTest(name):
                self.assertTrue(support_bundle.check(self.host, text))
        self.assertEqual(support_bundle.check(self.host, json.dumps({'a': ['fine', None, 1]})), [])

    def test_every_leak_is_masked_checked_and_stable(self):
        for name, (line, values, kept) in LEAKS.items():
            with self.subTest(name):
                self.assertTrue(support_bundle.check(self.host, json.dumps([line])))
                once = support_bundle.redact(self.host, [line])
                self.assertIn(kept, once[0])
                for value in values:
                    self.assertNotIn(value, once[0])
                self.assertEqual(support_bundle.redact(self.host, once), once)
                self.assertEqual(support_bundle.check(self.host, json.dumps(once)), [])
        # Also as one long string, where a rule could reach into its neighbour.
        once = support_bundle.redact(self.host, [' '.join(JOURNAL.splitlines()), JOURNAL])
        self.assertEqual(support_bundle.redact(self.host, once), once)

    def test_macos_home_paths(self):
        # Not in LEAKS: the host-value guard also matches the masked form, which has to stay readable.
        masked = f'{MAC_HOME}<user>'
        lines = {f'{MAC_HOME}macperson': masked,
                 f'cannot read {MAC_HOME}macperson/Music/a.flac': f'cannot read {masked}/Music/a.flac',
                 f'{{"path": "{MAC_HOME}macperson"}}': f'{{"path": "{masked}"}}',
                 rf'{{\"path\":\"{MAC_HOME}macperson\"}}': rf'{{\"path\":\"{masked}\"}}',
                 f"open '{MAC_HOME}mac.person-2/x'": f"open '{masked}/x'",
                 f'PATH={MAC_HOME}macperson/bin:{MAC_HOME}macperson': f'PATH={masked}/bin:{masked}',
                 f'{MAC_HOME}macperson: Permission denied': f'{masked}: Permission denied',
                 f'file://{MAC_HOME}macperson/x and /home/someone/x': f'file://{masked}/x and /home/<user>/x'}
        for line, expected in lines.items():
            with self.subTest(line):
                self.assertIn('macOS home path', support_bundle.check(self.host, json.dumps([line])))
                once = support_bundle.redact(self.host, [line])
                self.assertEqual(once, [expected])
                self.assertEqual(support_bundle.redact(self.host, once), once)
                self.assertEqual(support_bundle.check(self.host, json.dumps(once)), [])
        self.host.journal = (0, '\n'.join([*lines, JOURNAL]), '')
        document, text = self.bundle('--logs')
        self.assertEqual(document['logs'][:len(lines)], list(lines.values()))
        self.assertNotIn('macperson', text)
        self.assertIsNone(cli_mcp_config.host_value_pattern().search(text.replace(masked, '')))

    def test_ordinary_text_is_left_alone(self):
        self.assertEqual(support_bundle.redact(self.host, list(ORDINARY)), list(ORDINARY))
        self.assertEqual(support_bundle.check(self.host, json.dumps(ORDINARY)), [])
        for phase in doctor.PHASES:  # doctor has already masked its own report
            for host in (cli_doctor.FakeHost(self.root), cli_doctor.FakeHost(self.top / 'empty')):
                report = doctor.run_checks(host, phase=phase)
                self.assertEqual(support_bundle.redact(self.host, report), report)

    def test_generic_and_partial_names(self):
        for hostname in ('localhost', 'user', 'host', 'redacted'):  # would break the placeholders themselves
            with self.subTest(hostname), patch.object(support_bundle.socket, 'gethostname', return_value=hostname):
                document = support_bundle.redact(self.host, {'a': f'{hostname} {ADDRESS} /home/someone'})
                self.assertEqual(document, {'a': f'{hostname} <ip> /home/<user>'})
                self.assertEqual(support_bundle.check(self.host, json.dumps(document)), [])
        with patch.object(support_bundle.socket, 'gethostname', return_value='pi'):
            document = support_bundle.redact(self.host, {'a': 'pipewire on pi, PI_1 and pi.local'})
        self.assertEqual(document, {'a': 'pipewire on <host>, <host>_1 and <host>.local'})

    def test_the_person_behind_sudo(self):
        self.host.environ.update(USER='root', LOGNAME='root', SUDO_USER='sudoperson')
        document = support_bundle.redact(self.host, {'a': 'root and sudoperson'})
        self.assertEqual(document, {'a': 'root and <user>'})

    def test_output_file(self):
        self.output.write_text('mine')
        (self.top / 'link').symlink_to(self.top / 'nowhere')
        for path in (self.output, self.top / 'link', self.top / 'absent/file', self.top):
            code, out, err = run_cli(['support-bundle', '--output', path], self.host)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err)
        self.assertEqual(self.output.read_text(), 'mine')
        self.assertFalse((self.top / 'nowhere').exists())

    def test_default_name_and_json(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
            code, out, _ = run_cli(['support-bundle', '--json'], self.host)
            report = json.loads(out)
            self.assertEqual(code, 0)
            self.assertRegex(Path(report['file']).name, r'^garage-audio-support-\d{8}T\d{6}Z\.json$')
            self.assertEqual([path.name for path in Path().iterdir()], [Path(report['file']).name])
            self.assertEqual((report['logs'], report['note']), (False, support_bundle.REVIEW))

    def test_a_failed_write_leaves_nothing(self):
        document = support_bundle.collect(self.host)
        with patch.object(support_bundle.os, 'fdopen', side_effect=OSError(28, 'No space left on device')), \
                self.assertRaisesRegex(support_bundle.BundleError, 'No space'):
            support_bundle.write(self.host, document, self.output)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
