"""garage-audio init and scripts/install.sh. Synthetic, standard library only.

Everything is written below a temporary directory. No Docker, network, root or sound device.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import random
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from garage_audio import audio_boot, audio_tuning, cli, host_config, host_setup

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / 'scripts/install.sh'
ANSWERS = {'install_root': '/srv/fixture-audio', 'parent_interface': 'synth0', 'lan_ip': '192.168.1.10',
           'carrier_mac': '02:00:00:00:00:01'}
FULL = {'answers.json', 'audio-boot.json', 'deployment.env', 'docker-device.json', 'tuning.json', 'NEXT-STEPS.md',
        host_setup.MANIFEST}
DASHBOARD = {'dashboard.env', 'DASHBOARD-NEXT-STEPS.md', host_setup.MANIFEST}


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.output = self.root / 'setup'
        self.answers = self.root / 'answers.json'
        self.answers.write_text(json.dumps(ANSWERS))

    def init(self, *argv, output=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch('sys.stdin', io.StringIO()):  # not a terminal: never prompts
            try:
                code = cli.main(['init', '--output', str(output or self.output), *argv])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def answered(self, *argv, **options):
        return self.init('--answers', str(self.answers), *argv, **options)

    def snapshot(self, path=None):
        path = path or self.output
        return {item.name: item.read_bytes() for item in path.iterdir()} if path.exists() else None


class FullTests(Case):
    def test_dry_run_writes_nothing(self):
        for extra in ([], ['--dashboard-only'], ['--json']):
            code, out, _ = self.init('--dry-run', *extra)
            self.assertEqual(code, 0)
            self.assertIn('audio-boot.json' if '--dashboard-only' not in extra else 'dashboard.env', out)
        self.assertEqual([path.name for path in self.root.iterdir()], ['answers.json'])

    def test_candidates_follow_the_examples(self):
        self.assertEqual(self.answered()[0], 0)
        files = self.snapshot()
        self.assertEqual(set(files), FULL)
        config = json.loads(files['audio-boot.json'])
        example = json.loads((ROOT / host_setup.BOOT_EXAMPLE).read_text())
        filled = {'install_root': ANSWERS['install_root'], 'parent_interface': ANSWERS['parent_interface'],
                  'carrier_mac': ANSWERS['carrier_mac'],
                  'ma_settings': ANSWERS['install_root'] + '/state/ma/settings.json'}
        self.assertEqual(config, {**example, **filled})
        self.assertEqual(files['docker-device.json'], (ROOT / host_setup.POLICY_EXAMPLE).read_bytes())
        self.assertIn(b'<SERIAL>', files['docker-device.json'])
        tuning = audio_tuning.validate_tuning(json.loads(files['tuning.json']))
        self.assertFalse(tuning['hardware_apply'] or tuning['measurement'])
        env = host_setup.env_values(files['deployment.env'].decode())
        self.assertEqual(set(env), set(host_setup.env_values((ROOT / '.env.example').read_text())))
        self.assertEqual(env['GARAGE_MA_STATE_DIR'], '/srv/fixture-audio/state/ma')
        self.assertEqual(env['GARAGE_TRUSTED_LAN_AUTHORITY'], '192.168.1.10:8098')
        self.assertEqual(json.loads(files['answers.json']), ANSWERS)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o700)
        self.assertTrue(all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in self.output.iterdir()))

    def test_validators_refuse_only_the_placeholders(self):
        self.answered()
        config = json.loads((self.output / 'audio-boot.json').read_text())
        with self.assertRaises(ValueError) as refusal:
            audio_boot.validate_config(config)
        steps = (self.output / 'NEXT-STEPS.md').read_text()
        self.assertIn(str(refusal.exception), steps)
        self.assertIn('No DAC is needed yet', steps)
        config.update(carrier_image='sha256:' + 'c' * 64, receiver_binary_sha256='a' * 64,
                      images={role: 'sha256:' + 'b' * 64 for role in audio_boot.ROLES})
        boot = self.root / 'filled.json'
        boot.write_text(json.dumps(config))
        done = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/check-host-config'), '--boot-config', str(boot),
                               '--env', str(self.output / 'deployment.env'), '--tuning',
                               str(self.output / 'tuning.json')], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_same_answers_same_bytes(self):
        for extra, names in (([], FULL), (['--dashboard-only'], DASHBOARD)):
            first, second = self.root / f'a{len(extra)}', self.root / f'b{len(extra)}'
            self.answered(*extra, output=first)
            self.answered(*extra, output=second)
            self.assertEqual(self.snapshot(first), self.snapshot(second))
            self.assertEqual(set(self.snapshot(first)), names)

    def test_generated_mac_is_valid_recorded_and_reused(self):
        for _ in range(200):
            host_config.validate_mac(host_setup.generate_mac())
        self.assertEqual(self.init()[0], 0)
        before = self.snapshot()
        self.assertEqual(self.init()[0], 0)
        self.assertEqual(self.snapshot(), before)
        recorded, again = self.output / 'answers.json', self.root / 'again'
        self.assertEqual(self.init('--answers', str(recorded), output=again)[0], 0)
        self.assertEqual(self.snapshot(again), before)

    def test_defaults_are_reported(self):
        report = json.loads(self.init('--json')[1])
        self.assertEqual({key: report['assumed'][key] for key in ('install_root', 'lan_ip', 'parent_interface')},
                         {'install_root': '/srv/garage-audio', 'lan_ip': '192.0.2.10',
                          'parent_interface': '<PARENT_INTERFACE>'})
        keys = ' '.join(item['key'] for item in report['review'])
        for key in ('parent_interface', 'carrier_image', 'identity.serial', 'GARAGE_LAN_IP'):
            self.assertIn(key, keys)

    def test_options_win_over_answers_file(self):
        self.answered('--parent-interface', 'other1')
        self.assertEqual(json.loads((self.output / 'audio-boot.json').read_text())['parent_interface'], 'other1')

    def test_tailscale_address_needs_the_token(self):
        self.answered('--lan-ip', '100.64.0.9')
        env = host_setup.env_values((self.output / 'deployment.env').read_text())
        self.assertEqual((env['GARAGE_LAN_IP'], env['GARAGE_TRUSTED_LAN_AUTHORITY']), ('100.64.0.9', ''))

    def test_invalid_input(self):
        for argv in (['--install-root', '/etc'], ['--install-root', 'relative'], ['--parent-interface', 'lo'],
                     ['--carrier-mac', '01:00:00:00:00:01'], ['--lan-ip', '127.0.0.1'], ['--lan-ip', '8.8.8.8'],
                     ['--lan-ip', '192.168.001.1'], ['--lan-ip', 'host'], ['--source', str(self.root)],
                     ['--answers', str(self.root / 'absent.json')], ['--dry'], ['--nonsense']):
            code, out, err = self.init(*argv)
            self.assertEqual((code, out), (2, ''), argv)
            self.assertTrue(err)
        for text in ('[]', '{', '{"lan_ip": 1}', '{"surprise": "x"}', '{"lan_ip":"192.168.1.1","lan_ip":"192.168.1.2"}'):
            self.answers.write_text(text)
            self.assertEqual(self.answered()[0], 2, text)
        self.assertIsNone(self.snapshot())

    def test_deeply_nested_json_is_bad_input(self):
        nested = '[' * 100000
        self.answers.write_text(nested)
        self.assertEqual(self.answered(), (
            2, '', f'garage-audio init: answers file {self.answers}: nested too deeply\n'))
        self.assertIsNone(self.snapshot())
        self.output.mkdir()
        manifest = self.output / host_setup.MANIFEST
        manifest.write_text(nested)
        self.assertEqual(self.init('--force'), (
            2, '', f'garage-audio init: {manifest}: not written by this command; choose another --output\n'))
        self.assertEqual(self.snapshot(), {host_setup.MANIFEST: nested.encode()})

    def test_a_deeply_nested_record_gets_a_new_mac(self):
        self.answered()
        recorded = self.output / host_setup.ANSWERS
        recorded.write_text('[' * 100000)
        code, _, err = self.init('--force')
        self.assertEqual((code, err), (0, ''))
        mac = host_config.validate_mac(json.loads(recorded.read_text())['carrier_mac'])
        self.assertNotEqual(mac, ANSWERS['carrier_mac'])
        self.assertEqual(json.loads((self.output / 'audio-boot.json').read_text())['carrier_mac'], mac)

    def test_unknown_home_and_foreign_examples_are_reported(self):
        code, _, err = self.init(output='~no-such-user-here/setup')
        self.assertEqual(code, 2)
        self.assertIn('--output', err)
        source = self.root / 'other'
        for name in host_setup.SOURCES:
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes((ROOT / name).read_bytes())
        self.assertEqual(self.init('--source', str(source), '--dry-run')[0], 0)
        for name in (host_setup.BOOT_EXAMPLE, host_setup.ENV_EXAMPLE):
            kept = (source / name).read_bytes()
            (source / name).write_text('{}')
            code, _, err = self.init('--source', str(source))
            self.assertEqual(code, 2, name)
            self.assertIn('do not match this version', err)
            (source / name).write_bytes(kept)
        self.assertIsNone(self.snapshot())

    def test_refuses_system_directories(self):
        link = self.root / 'link'
        link.symlink_to('/etc')
        for output in ('/', '/etc/garage-audio', link / 'garage-audio', self.answers):
            self.assertEqual(self.init(output=output)[0], 2, output)

    def test_prompts_only_for_missing_values(self):
        replies, asked = iter(['lo', 'synth1', '']), []

        def read(prompt):
            asked.append(prompt)
            return next(replies)
        prompt = lambda defaults, answers: host_setup.ask(defaults, answers, read, lambda text: None)  # noqa: E731
        report = host_setup.prepare(self.output, {'install_root': '/srv/fixture-audio'}, prompt=prompt)
        self.assertEqual(len(asked), 3)  # interface twice: the first reply was refused
        self.assertNotIn('parent_interface', report['assumed'])
        self.assertEqual(report['assumed']['lan_ip'], '192.0.2.10')


class OverwriteTests(Case):
    def test_differing_files_need_force(self):
        self.answered()
        before = self.snapshot()
        code, _, err = self.answered('--lan-ip', '192.168.1.11')
        self.assertEqual(code, 1)
        self.assertIn('-GARAGE_LAN_IP=192.168.1.10', err)
        self.assertIn('+GARAGE_LAN_IP=192.168.1.11', err)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.answered('--lan-ip', '192.168.1.11', '--force', '--dry-run')[0], 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.answered('--lan-ip', '192.168.1.11', '--force')[0], 0)
        self.assertIn(b'GARAGE_LAN_IP=192.168.1.11\n', self.snapshot()['deployment.env'])

    def test_edits_are_pointed_out(self):
        self.answered()
        with (self.output / 'audio-boot.json').open('a') as handle:
            handle.write('\n')
        self.assertIn('edited since it was generated', self.answered()[2])

    def test_foreign_files_are_never_replaced(self):
        self.output.mkdir()
        (self.output / 'audio-boot.json').write_text('mine')
        code, _, err = self.answered('--force')
        self.assertEqual(code, 1)
        self.assertIn('not written by this command', err)
        self.assertEqual(self.snapshot(), {'audio-boot.json': b'mine'})
        (self.output / 'audio-boot.json').unlink()
        (self.output / 'audio-boot.json').symlink_to(self.answers)
        self.assertEqual(self.answered('--force')[0], 2)
        self.assertEqual(json.loads(self.answers.read_text()), ANSWERS)

    def test_refusal_does_not_print_credentials(self):
        self.output.mkdir()
        (self.output / 'deployment.env').write_text('MY_TOKEN=synthetic-one\nexport DB_PASSWORD = synthetic-two\n'
                                                    'GARAGE_MA_TOKEN_FILE=/kept/path\n')
        (self.output / 'tuning.json').write_text('{\n  "api_key": "synthetic-three"\n}\n')
        for extra in ([], ['--json']):
            code, out, err = self.answered(*extra)
            self.assertEqual(code, 1)
            self.assertNotIn('synthetic-', out + err)
            self.assertIn('MY_TOKEN=<redacted>', out + err)
            self.assertIn('/kept/path', out + err)

    def test_no_credential_spelling_is_printed(self):
        lines = ('MA_PASSWORD={}', 'export FOO_TOKEN={}', 'GARAGE_AUTH={}', 'CREDENTIAL={}', 'AUTHORIZATION: Bearer {}',
                 'TOKENS={}', 'MA_TOKEN_VALUE={}', 'OPENAI_KEY={}', 'PRIVATE_KEY={}', 'URL=https://user:{}@192.0.2.1/x',
                 'URL=https://user:a@{}@192.0.2.1/x', 'URL=https://user:{}-token=b@192.0.2.1/x',
                 'curl -H "X: Bearer {}"', 'X=Basic {}', 'A=1 DB_PASS="a {}"',
                 'PEM="' + '-' * 5 + 'BEGIN PRIVATE' + ' KEY' + '-' * 5 + '\\n{}"')
        objects = ('{{"a":1,"token":"{}"}}', "{{'password': '{}'}}", '  "passphrase": "{}",', '{{"a":{{"client.secret" : "{}"}}}}',
                   '{{"a":"http://192.0.2.1","token":"b@{}"}}')
        self.output.mkdir()
        for name, spellings in (('deployment.env', lines), ('tuning.json', objects)):
            for spelling in spellings:
                (self.output / name).write_text(spelling.format('synthetic-marker') + '\n')
                for extra in ([], ['--json']):
                    with self.subTest(spelling=spelling, extra=extra):
                        code, out, err = self.answered(*extra)
                        self.assertEqual(code, 1)
                        self.assertNotIn('synthetic-marker', out + err)
                        self.assertIn('<redacted>', out + err)
            (self.output / name).unlink()

    def test_a_key_block_outside_the_context_is_redacted(self):
        body = [f'synthetic+body/{number}' for number in range(9)]
        block = '\n'.join(['-' * 5 + 'BEGIN PRIVATE' + ' KEY' + '-' * 5, *body, '-' * 5 + 'END PRIVATE' + ' KEY' + '-' * 5])
        self.output.mkdir()
        path = self.output / 'deployment.env'
        for text in (f'A=1\n{block}\nB=1\n', block.rsplit('\n', 1)[0]):  # the second one has no END
            path.write_text(text)
            for extra in ([], ['--json']):
                code, out, err = self.answered(*extra)
                self.assertEqual(code, 1)
                self.assertNotIn('synthetic+body', out + err)
        # Only the line after the block differs: the diff starts in the middle of the block.
        path.write_text(f'{block}\nB=1\n')
        diff = host_setup.compare(self.output, {path.name: f'{block}\nB=2\n'}, {})[0]['diff']
        self.assertNotIn('BEGIN', diff)
        self.assertNotIn('synthetic+body', diff)
        self.assertIn('\n <redacted>\n', diff)
        self.assertIn('\n-B=1\n+B=2', diff)

    def test_ordinary_settings_stay_readable(self):
        lines = ('GARAGE_MA_TOKEN_FILE=/kept/path', 'GARAGE_APP_AUTHORITIES=192.0.2.1:8765', 'GARAGE_DASHBOARD_AUTH_DIR=/x',
                 'GARAGE_AGENT_TOKENS_PER_DAY=5', '"receiver_binary_sha256": "ab"', 'GARAGE_LAN_IP=192.0.2.3', 'monkey=1',
                 'author: x')
        self.output.mkdir()
        (self.output / 'deployment.env').write_text('\n'.join(lines) + '\n')
        code, _, err = self.answered()
        self.assertEqual(code, 1)
        for line in lines:
            self.assertIn(f'-{line}\n', err)

    def test_random_credential_lines_are_redacted(self):
        source = random.Random(13)
        words = ('token', 'secret', 'password', 'passwd', 'passphrase', 'credential', 'api_key', 'apikey', 'api-key',
                 'private_key', 'auth', 'authorization', 'bearer', 'cookie', 'key', 'pass', 'pwd')
        for _ in range(5000):
            word = ''.join(source.choice((letter, letter.upper())) for letter in source.choice(words))
            quote, value = source.choice(('', '"', "'")), source.choice(('', '"', "'"))
            line = ''.join((source.choice('-+ '), source.choice(('', ' ', '    ', '\t')),
                            source.choice(('', 'export ', '# ', '{"a":1,', "{'b': ", 'a=b ', 'x: y, ', 'TOKEN_FILE=/x ')), quote,
                            source.choice(('', 'MA_', 'client.', 'x-')), word, source.choice(('', '_VALUE', '.0', '-old')), quote,
                            source.choice(('', ' ', '\t')), source.choice('=:'), source.choice(('', ' ', '  ')), value,
                            source.choice(('', 'a ', 'a,b=')), 'synthetic-marker', value, source.choice(('', ',', '}', ' # c=d'))))
            self.assertNotIn('synthetic-marker', host_setup.redact(line), line)

    def test_redaction_takes_linear_time(self):
        for part in ('a', 'token', '="', '://', 'a=b '):
            text = (part * host_setup.MAX_FILE)[:host_setup.MAX_FILE]
            started = time.monotonic()
            host_setup.redact(text)
            self.assertLess(time.monotonic() - started, 5, part)

    def test_both_modes_share_a_directory(self):
        self.answered()
        self.assertEqual(self.answered('--dashboard-only')[0], 0)
        self.assertEqual(set(self.snapshot()), FULL | DASHBOARD)
        self.assertEqual(self.answered('--lan-ip', '192.168.1.11', '--force')[0], 0)


class DashboardTests(Case):
    def test_plan(self):
        with patch.object(subprocess, 'Popen', side_effect=AssertionError('ran a program')):
            code, out, _ = self.answered('--dashboard-only')
        self.assertEqual(code, 0)
        self.assertIn(f'docker compose --env-file {self.output}/dashboard.env -f {ROOT}/compose.dashboard.yaml '
                      'up --detach --no-deps --pull never dashboard\n', out)
        self.assertIn('no DAC is needed', out)
        env = (self.output / 'dashboard.env').read_text()
        names = set(host_setup.compose_variables(ROOT))
        self.assertIn('DASHBOARD_IMAGE', names)
        self.assertEqual(set(host_setup.env_values(env)), names - {'DASHBOARD_IMAGE'})
        self.assertIn('\n# DASHBOARD_IMAGE=\n', env)
        # Variables with a default are offered, never set and never listed as something to do.
        optional = host_setup.compose_variables(ROOT, optional=True)
        self.assertIn('GARAGE_AGENT_PROVIDER', optional)
        self.assertFalse(names & set(optional))
        steps = (self.output / 'DASHBOARD-NEXT-STEPS.md').read_text()
        for name in optional:
            self.assertIn(f'\n# {name}=\n', env)
            self.assertNotIn(name, steps)

    def test_compose_file_has_only_the_dashboard_and_no_device(self):
        text = '\n'.join(line.split('#')[0] for line in (ROOT / 'compose.dashboard.yaml').read_text().splitlines())
        services = text.split('\nservices:\n')[1].split('\nnetworks:\n')[0]
        self.assertEqual(re.findall(r'^  (\S+):', services, re.M), ['dashboard'])
        for word in ('devices:', '/dev/', 'privileged', 'device_cgroup_rules', 'depends_on'):
            self.assertNotIn(word, text)


class HostValueTests(Case):
    def test_no_host_values_are_generated(self):
        spec = importlib.util.spec_from_file_location('host_values', ROOT / 'scripts/check-no-host-values.py')
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        self.answered()
        self.answered('--dashboard-only')
        for name, data in self.snapshot().items():
            self.assertIsNone(checker.PATTERN.search(data.decode()), name)
            for private in (str(ROOT), str(self.root), str(Path.home()) + '/'):
                self.assertNotIn(private, data.decode(), name)


class InstallerTests(Case):
    def install(self, *argv, **environ):
        environ = {**os.environ, 'PYTHON': sys.executable, **environ}
        return subprocess.run([str(INSTALLER), *argv], cwd=self.root, env=environ, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120)

    def test_syntax_and_content(self):
        self.assertTrue(os.access(INSTALLER, os.X_OK))
        self.assertEqual(subprocess.run(['bash', '-n', str(INSTALLER)]).returncode, 0)
        text = INSTALLER.read_text()
        self.assertIn('set -euo pipefail', text)
        code = '\n'.join(line for line in text.split('\nUSAGE\n')[1].splitlines() if not line.lstrip().startswith('#'))
        for word in ('sudo', 'systemctl', 'docker'):
            self.assertNotIn(word, code)

    def test_dry_run_writes_nothing(self):
        before = {path.name for path in ROOT.iterdir()}
        done = self.install('--dry-run', '--venv', 'venv', '--output', 'setup')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('would write audio-boot.json', done.stdout)
        self.assertEqual([path.name for path in self.root.iterdir()], ['answers.json'])
        self.assertEqual({path.name for path in ROOT.iterdir()}, before)

    def test_steps_arguments_and_exit_status(self):
        stub, log = self.root / 'python', self.root / 'log'
        stub.write_text(f'#!/bin/sh\necho "$*" >> {log}\ncase "$*" in *doctor*) exit 1;; esac\n')
        stub.chmod(0o755)
        done = self.install('--output', 'a b', PYTHON=str(stub))
        self.assertEqual(done.returncode, 1)  # doctor's verdict
        self.assertEqual(log.read_text().splitlines()[1:],
                         [f'-B -P -m garage_audio.cli init --source {ROOT} --output a b',
                          '-B -P -m garage_audio.cli doctor --phase preinstall'])

    def test_old_python_and_bad_usage(self):
        old = self.root / 'old'
        old.write_text('#!/bin/sh\nexit 1\n')
        old.chmod(0o755)
        self.assertIn('3.13', self.install(PYTHON=str(old)).stderr)
        self.assertEqual(self.install('--venv').returncode, 2)
        self.assertEqual(self.install('--lan-ip', 'nonsense').returncode, 2)
        self.assertEqual(self.install('--help').returncode, 0)


if __name__ == '__main__':
    unittest.main()
