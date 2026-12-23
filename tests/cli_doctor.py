"""garage-audio CLI, doctor and status against a fake host. Synthetic, standard library only.

No test looks at the real machine: files live in a temporary root, and programs, groups,
modules and network answers come from FakeHost.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from garage_audio import audio_boot, cli, doctor

ROOT = Path(__file__).resolve().parents[1]
SERIAL = 'SYNTHETIC0001'
MAC = '02:00:00:00:00:01'
NIC = 'synth0'
ADDRESS = '192.0.2.10'
SECRET = 'synthetic-credential-value-0123456789'
BOOT = 'etc/garage-audio/audio-boot.json'
POLICY = 'etc/garage-audio/docker-device.json'


def boot_config(**changes):
    return {'project': 'garage-audio-next',
            'compose': [{'path': '/opt/fixture/compose.yaml', 'sha256': '0' * 64}],
            'environment': {'path': '/opt/fixture/deployment.env', 'sha256': '0' * 64},
            'hook': {'path': '/opt/fixture/dhcp-hook', 'sha256': '0' * 64},
            'install_root': '/srv/garage-audio-fixture',
            'ma_settings': '/srv/garage-audio-fixture/state/ma/settings.json',
            'parent_interface': NIC, 'carrier_mac': MAC, 'carrier_image': 'sha256:' + 'c' * 64,
            'receiver_binary_sha256': 'a' * 64,
            'images': {role: 'sha256:' + 'b' * 64 for role in audio_boot.ROLES}, **changes}


def device_policy(**changes):
    return {'version': 1, 'identity': {'vendor': '1397', 'product': '0514', 'serial': SERIAL,
                                       'alsa_card': 'UMC1820', 'pcm': 0},
            'capabilities': {'channels': 12, 'format': 'S24_3LE', 'samplerate': 48000},
            'device_uid': 1002, 'device_gid': 1003, 'outputs': [3, 4], **changes}


class FakeHost(doctor.Host):
    def __init__(self, root, environ=None):
        super().__init__(root, environ or {}, owner_uid=os.getuid())
        self.python = (3, 13, 1)
        self.programs = {'docker'}
        self.modules = {*doctor.RUNTIME_MODULES.values(), 'numpy'}
        self.groups = {'audio': 29, 'garage-control': 1003}
        self.member_of = {29, 1003}
        self.uid = 1000
        self.free = 100 * doctor.GIB
        self.docker = (0, '28.0.0', '')
        self.compose = (0, '2.32.1', '')
        self.http = 200
        self.tcp = True
        self.denied = set()
        self.network_calls = []

    def read(self, path, limit=doctor.MAX_CONFIG_BYTES):
        if str(path) in self.denied:
            raise PermissionError(13, 'Permission denied')
        return super().read(path, limit)

    def answer(self, value):
        if isinstance(value, Exception):
            raise value
        return value

    def euid(self): return self.uid
    def group_ids(self): return self.member_of
    def group_id(self, name): return self.groups.get(name)
    def has_module(self, name): return name in self.modules
    def which(self, name): return '/usr/bin/' + name if name in self.programs else None
    def free_bytes(self, path): return self.answer(self.free)

    def run(self, argv, timeout=doctor.PROBE_SECONDS):
        return self.answer(self.compose if argv[1] == 'compose' else self.docker)

    def http_status(self, url, path):
        self.network_calls.append(url)
        return self.answer(self.http)

    def tcp_open(self, address, port):
        self.network_calls.append((address, port))
        return self.answer(self.tcp)


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.host = FakeHost(self.root)

    def write(self, name, value, mode=0o644):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        path.chmod(mode)
        return path

    def add_card(self, number=1, name='UMC1820', usb_id='1397:0514', playback=True, serial=SERIAL, card_text=None):
        listing = self.root / 'proc/asound/cards'
        before = listing.read_text() if listing.exists() else ''
        driver = 'USB-Audio' if usb_id else 'HDA-Intel'
        self.write('proc/asound/cards', before + (card_text or
                   f'{number:2} [{name:15}]: {driver} - {name}\n                      {name} at usb-0000:00:14.0-2\n'))
        (self.root / f'proc/asound/card{number}/pcm0{"p" if playback else "c"}').mkdir(parents=True)
        if usb_id:
            self.write(f'proc/asound/card{number}/usbid', usb_id + '\n')
            usb = self.root / f'sys/devices/usb1/1-{number}'
            (usb / 'interface').mkdir(parents=True)
            for key, value in zip(('idVendor', 'idProduct', 'serial'), (*usb_id.split(':'), serial)):
                (usb / key).write_text(value + '\n')
            card = self.root / f'sys/class/sound/card{number}'
            card.mkdir(parents=True)
            (card / 'id').write_text(name + '\n')
            (card / 'device').symlink_to(usb / 'interface')

    def install(self):
        self.write(BOOT, boot_config(), 0o600)
        self.write(POLICY, device_policy())
        self.add_card()

    def report(self, **options):
        return doctor.run_checks(self.host, **options)

    def check(self, identifier, **options):
        item, = (item for item in self.report(**options)['checks'] if item['id'] == identifier)
        return item

    def assertStatus(self, identifier, status, **options):
        item = self.check(identifier, **options)
        self.assertEqual(item['status'], status, item)
        return item

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv), self.host)
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()


class CommandTests(Case):
    def test_version_and_fallback_match_pyproject(self):
        declared = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
        self.assertIn('version', declared['dynamic'])  # read from garage_audio/_version.py
        self.assertEqual(declared['scripts']['garage-audio'], 'garage_audio.cli:main')
        with patch('importlib.metadata.version', side_effect=cli.importlib.metadata.PackageNotFoundError):
            self.assertEqual(self.cli('version')[:2], (0, cli.VERSION + '\n'))
        with patch('importlib.metadata.version', return_value='9.8.7'):
            self.assertEqual(self.cli('version')[:2], (0, '9.8.7\n'))

    def test_help(self):
        for argv in (['--help'], ['-h'], ['doctor', '--help'], ['status', '--help']):
            code, out, _ = self.cli(*argv)
            self.assertEqual(code, 0)
            self.assertIn('usage: garage-audio', out)

    def test_usage_errors_exit_2(self):
        for argv in ([], ['nonsense'], ['doctor', '--phase', 'later'], ['status', '--nonsense']):
            self.assertEqual(self.cli(*argv)[0], 2, argv)

    def test_doctor_exit_codes(self):
        self.assertEqual(self.cli('doctor')[0], 0)  # fresh host: warnings only
        self.host.programs.clear()
        self.assertEqual(self.cli('doctor')[0], 1)

    def test_doctor_json_shape(self):
        code, out, _ = self.cli('doctor', '--json')
        report = json.loads(out)
        self.assertEqual((code, set(report)), (0, {'ok', 'mode', 'checks', 'summary'}))
        self.assertEqual([item['id'] for item in report['checks']], [name for name, _ in doctor.CHECKS])
        self.assertEqual(set(report['summary']), {'pass', 'warn', 'fail', 'skip'})
        self.assertEqual(sum(report['summary'].values()), len(report['checks']))

    def test_doctor_human_output(self):
        _, out, _ = self.cli('doctor')
        self.assertIn('[PASS] python: Python 3.13.1\n', out)
        self.assertIn('[WARN] boot-config: setup required', out)
        self.assertIn('\n    fix: Run: garage-audio init\n', out)


class ReportTests(Case):
    def scenarios(self):
        yield self.report()
        self.host.programs.clear()
        self.host.modules.clear()
        self.host.groups.clear()
        yield self.report(phase='preinstall')
        self.write(BOOT, '{')
        self.write(POLICY, '{')
        self.host.environ.update(MA_URL='nonsense', GARAGE_APP_URL='nonsense', GARAGE_AGENT_TOKEN_FILE='/nonexistent')
        yield self.report(phase='running')

    def test_every_problem_has_a_fix_and_an_existing_doc(self):
        for report in self.scenarios():
            for item in report['checks']:
                self.assertIn(item['status'], doctor.STATUSES)
                self.assertTrue((ROOT / item['docs']).is_file(), item['docs'])
                if item['status'] != 'pass':
                    self.assertTrue(item['reason'] and item['fix'], item)

    def test_crashing_check_warns_and_does_not_hide_others(self):
        with patch.object(self.host, 'has_module', side_effect=RuntimeError(SECRET)):
            report = self.report()
        broken = [item for item in report['checks'] if item['id'] == 'numpy']
        self.assertEqual(broken[0]['status'], 'warn')
        self.assertEqual(len(report['checks']), len(doctor.CHECKS))
        self.assertNotIn(SECRET, json.dumps(report))

    def test_configured_host_passes_and_nothing_is_written(self):
        self.install()
        before = {path: path.lstat().st_mtime_ns for path in self.root.rglob('*')}
        report = self.report(phase='installed')
        self.assertTrue(report['ok'], report)
        self.assertEqual(before, {path: path.lstat().st_mtime_ns for path in self.root.rglob('*')})


class RedactionTests(Case):
    def test_patterns(self):
        for text in (MAC, MAC.replace(':', '-'), ADDRESS, 'fe80::1', '2001:db8::5', 'b' * 64, '/home/someone/x',
                     'serial=' + SERIAL, 'Bearer ' + SECRET, 'sk-' + 'x' * 20):
            cleaned = self.host.redact({'key': [f'before {text} after']})['key'][0]
            self.assertNotIn(text, cleaned)
            self.assertTrue(cleaned.startswith('before ') and cleaned.endswith(' after'), cleaned)
        for text in ('USB 1397:0514', 'Compose 2.24.5', 'garage-audio doctor --phase running'):
            self.assertEqual(self.host.redact(text), text)

    def test_no_host_identifier_reaches_any_output(self):
        self.install()
        self.add_card(2, name=SERIAL, usb_id='1234:5678')  # a device that uses its serial as a name
        token = self.write('token', SECRET, 0o600)
        client = self.write('client.json', {'mcpServers': {SECRET: {'url': f'http://{ADDRESS}:8766/mcp'}}})
        self.host.uid = os.getuid()
        self.host.environ.update(MA_URL=f'http://{ADDRESS}:8095', GARAGE_AGENT_TOKEN_FILE=str(token),
                                 GARAGE_MCP_CLIENT_CONFIG=str(client), GARAGE_OPS_MCP_TOKEN=SECRET)
        for down in (False, True):
            if down:
                self.host.http = OSError(111, f'refused {ADDRESS}')
                self.host.tcp = OSError(111, f'refused {ADDRESS}')
            for argv in (['doctor', '--json'], ['doctor'], ['status', '--json'], ['status']):
                _, out, _ = self.cli(*argv)
                for private in (SERIAL, MAC, NIC, ADDRESS, SECRET, 'c' * 64, 'b' * 64):
                    self.assertNotIn(private, out, argv)

    def test_service_name_does_not_damage_identifiers(self):
        self.host.environ['MA_URL'] = 'http://music-assistant:8095'
        self.assertStatus('music-assistant', 'pass')


class SoftwareTests(Case):
    def test_python(self):
        self.assertStatus('python', 'pass')
        self.host.python = (3, 12, 9)
        self.assertStatus('python', 'fail')

    def test_dependencies(self):
        self.assertStatus('python-deps', 'pass')
        self.assertStatus('numpy', 'pass')
        self.host.modules -= {'jsonschema', 'numpy'}
        self.assertEqual(self.assertStatus('python-deps', 'warn')['evidence']['missing'], ['jsonschema'])
        self.assertStatus('numpy', 'skip')

    def test_dependency_map_matches_requirements(self):
        names = {line.split('==')[0].split(' @ ')[0].strip() for line in
                 (ROOT / 'requirements.txt').read_text().splitlines() if line.strip() and not line.startswith('#')}
        self.assertEqual(names, set(doctor.RUNTIME_MODULES))

    def test_docker(self):
        self.assertStatus('docker', 'pass')
        for answer, status in (((1, '', 'Cannot connect to the Docker daemon'), 'fail'),
                               ((0, '', ''), 'fail'),
                               ((1, '', 'permission denied while trying to connect'), 'skip'),
                               (subprocess.TimeoutExpired('docker', 3), 'fail'),
                               (OSError(8, 'Exec format error'), 'fail')):
            self.host.docker = answer
            self.assertStatus('docker', status)
        self.host.programs.clear()
        self.assertStatus('docker', 'fail')
        self.assertStatus('docker-compose', 'skip')

    def test_remote_docker_is_not_contacted(self):
        self.host.environ['DOCKER_HOST'] = f'ssh://{ADDRESS}'
        self.host.docker = AssertionError('contacted')
        self.assertIn('DOCKER_HOST', self.assertStatus('docker', 'warn')['summary'])

    def test_compose(self):
        for answer, status in (((0, 'v2.24.0', ''), 'pass'), ((0, '2.40.3-desktop.1', ''), 'pass'),
                               ((0, '5.0.0', ''), 'pass'), ((0, '2.23.3', ''), 'fail'), ((0, 'dev', ''), 'warn'),
                               ((1, '', 'not a docker command'), 'fail'),
                               (subprocess.TimeoutExpired('docker', 3), 'warn')):
            self.host.compose = answer
            self.assertStatus('docker-compose', status)

    def test_pipewire(self):
        self.assertStatus('pipewire', 'skip')
        self.host.programs.add('pw-cli')
        self.assertStatus('pipewire', 'pass')


class DeviceTests(Case):
    def test_no_sound_support_and_no_usb_card(self):
        self.assertStatus('audio-devices', 'warn')
        self.add_card(0, name='PCH', usb_id=None)
        self.assertIn('no USB DAC', self.assertStatus('audio-devices', 'warn')['summary'])

    def test_supported_dac(self):
        self.add_card()
        card, = self.assertStatus('audio-devices', 'pass')['evidence']['cards']
        self.assertEqual((card['id'], card['usb_id'], card['playback']), ('UMC1820', '1397:0514', True))

    def test_microphone_is_not_a_dac(self):
        self.add_card(name='Mic', usb_id='1234:0001', playback=False)
        self.assertIn('no USB DAC', self.assertStatus('audio-devices', 'warn')['summary'])

    def test_other_dac_without_a_shipped_profile(self):
        self.add_card(name='Other', usb_id='1234:0002')
        item = self.assertStatus('audio-devices', 'warn')
        self.assertIn('no shipped profile matches', item['summary'])
        self.assertIn('generic profile', item['reason'])
        self.assertEqual(item['docs'], 'docs/hardware-profiles.md')
        self.assertEqual((item['evidence']['policy_match'], item['evidence']['profile']), (None, None))

    def test_shipped_profile_without_a_policy(self):
        self.add_card(name='Scarlett', usb_id='1235:8210')
        item = self.assertStatus('audio-devices', 'pass')
        self.assertTrue(item['summary'].startswith('USB DAC attached (Scarlett)'), item)
        self.assertIn('focusrite-scarlett-2i2 (community)', item['summary'])
        self.assertEqual((item['evidence']['policy_match'], item['evidence']['profile']),
                         (None, 'focusrite-scarlett-2i2'))

    def test_any_attached_dac_may_match(self):
        self.add_card(1, name='Other', usb_id='1234:0002')
        self.add_card(2)
        self.assertEqual(self.assertStatus('audio-devices', 'pass')['evidence']['profile'], 'behringer-umc1820')
        self.write(POLICY, device_policy())
        self.assertTrue(self.assertStatus('audio-devices', 'pass')['evidence']['policy_match'])

    def test_unusable_profiles_or_policy_do_not_stop_the_check(self):
        self.add_card()
        for policy in ('{', '[]', device_policy(outputs=[1, 2])):
            self.write(POLICY, policy)
            self.assertIsNone(self.assertStatus('audio-devices', 'pass')['evidence']['policy_match'])
        self.write(POLICY, device_policy())
        self.host.denied = {str(self.root / POLICY)}
        self.assertIsNone(self.assertStatus('audio-devices', 'pass')['evidence']['policy_match'])
        with patch.object(doctor.hardware_profile, 'match_profile', side_effect=ValueError('broken profile')):
            self.assertIn('no shipped profile', self.assertStatus('audio-devices', 'warn')['summary'])

    def test_sysfs_only(self):
        self.add_card()
        (self.root / 'proc/asound/cards').unlink()
        self.assertStatus('audio-devices', 'pass')

    def test_groups(self):
        self.assertStatus('group-audio', 'pass')
        self.host.member_of = set()
        for name in ('group-audio', 'group-garage-control'):
            self.assertIn('usermod', self.assertStatus(name, 'warn')['fix'])
        self.host.groups.clear()
        for name in ('group-audio', 'group-garage-control'):
            self.assertStatus(name, 'skip')

    def test_sound_nodes(self):
        self.assertStatus('sound-nodes', 'skip')
        node = self.write('dev/snd/pcmC1D0p', '', 0o660)
        self.host.member_of = {node.stat().st_gid}
        self.assertStatus('sound-nodes', 'pass')
        self.host.member_of = set()
        self.assertStatus('sound-nodes', 'warn')


class ConfigurationTests(Case):
    def test_missing(self):
        self.assertIn('garage-audio init', self.assertStatus('boot-config', 'warn')['fix'])
        self.assertStatus('boot-config', 'warn', phase='preinstall')
        self.assertStatus('boot-config', 'fail', phase='installed')
        self.assertStatus('device-policy', 'warn')
        self.assertStatus('disk-space', 'skip')

    def test_valid(self):
        self.install()
        self.assertIn('carrier_image', self.assertStatus('boot-config', 'pass')['summary'])
        self.assertStatus('device-policy', 'pass')

    def test_invalid(self):
        without_image = boot_config()
        del without_image['carrier_image']
        for value, word in ((without_image, 'carrier_image'), (boot_config(carrier_image='audio:latest'), 'carrier_image'),
                            (boot_config(images={}), 'images'), ([], 'object'), ('{', ''), ('\x00', '')):
            self.write(BOOT, value, 0o600)
            self.assertIn(word, self.assertStatus('boot-config', 'fail')['reason'])

    def test_unreadable_is_skipped_not_failed(self):
        self.install()
        self.host.denied = {str(self.root / BOOT), str(self.root / POLICY)}
        for name in ('boot-config', 'device-policy'):
            self.assertIn('root', self.assertStatus(name, 'skip', phase='installed')['fix'])

    def test_installed_ownership_and_file_type(self):
        self.write(BOOT, boot_config(), 0o644)
        self.write(POLICY, device_policy(), 0o666)
        self.assertIn('chmod 600', self.assertStatus('boot-config', 'fail')['fix'])
        self.assertStatus('device-policy', 'fail')
        (self.root / BOOT).unlink()
        (self.root / BOOT).symlink_to(self.write('elsewhere.json', boot_config(), 0o600))
        self.assertIn('symlink', self.assertStatus('boot-config', 'fail')['reason'])
        (self.root / BOOT).unlink()
        os.mkfifo(self.root / BOOT)
        self.assertStatus('boot-config', 'fail')  # and does not block

    def test_explicit_path_and_precedence(self):
        good, bad = str(self.write('good.json', boot_config())), str(self.write('bad.json', {}))
        self.host.environ[doctor.CONFIG_ENV] = bad
        self.assertStatus('boot-config', 'fail')
        self.assertStatus('boot-config', 'pass', config=good)
        self.assertStatus('boot-config', 'fail', config=str(self.root / 'absent.json'))

    def test_invalid_policy(self):
        self.write(POLICY, device_policy(outputs=[1, 2]))
        self.assertStatus('device-policy', 'fail')

    def bound_policy(self, binding):
        identity = {key: value for key, value in device_policy()['identity'].items() if key != 'serial'}
        return device_policy(version=2, identity={**identity, 'binding': binding})

    def test_version_2_binding_identities(self):
        for binding in ({'kind': 'serial', 'value': 'SYNTHETIC0002'}, {'kind': 'usb-port', 'path': '1-2'}):
            with self.subTest(kind=binding['kind']):
                self.write(POLICY, self.bound_policy(binding))
                self.assertStatus('device-policy', 'pass')

    def test_bound_serial_is_never_printed(self):
        # The card name is the only place this serial can leak from: its own USB serial differs.
        self.add_card(name='SYNTHETIC0002', usb_id='1234:5678')
        self.assertIn('SYNTHETIC0002', self.cli('doctor', '--json')[1])
        self.write(POLICY, self.bound_policy({'kind': 'serial', 'value': 'SYNTHETIC0002'}))
        self.assertNotIn('SYNTHETIC0002', self.cli('doctor', '--json')[1])

    def test_port_paths_and_short_serials_are_not_masked(self):
        for binding, value in (({'kind': 'usb-port', 'path': '1-2'}, '1-2'), ({'kind': 'serial', 'value': 'A12'}, 'A12')):
            with self.subTest(kind=binding['kind']):
                self.write(POLICY, self.bound_policy(binding))
                self.assertStatus('device-policy', 'pass')
                self.assertEqual(self.host.redact(f'outputs {value} of 4'), f'outputs {value} of 4')

    def test_disk_space(self):
        self.install()
        self.assertStatus('disk-space', 'pass')
        self.host.free = doctor.GIB
        self.assertStatus('disk-space', 'warn')
        self.host.free = FileNotFoundError(2, 'No such file or directory')
        self.assertStatus('disk-space', 'warn')


class ServiceTests(Case):
    def test_unconfigured_services_are_skipped_without_network(self):
        for name in ('music-assistant', 'mcp-endpoint', 'agent-provider'):
            self.assertStatus(name, 'skip')
        self.assertEqual(self.host.network_calls, [])

    def test_music_assistant(self):
        self.host.environ['MA_URL'] = f'http://{ADDRESS}:8095'
        self.assertStatus('music-assistant', 'pass')
        self.host.http = 404
        self.assertStatus('music-assistant', 'warn')
        self.host.http = TimeoutError()
        self.assertStatus('music-assistant', 'warn')
        self.assertStatus('music-assistant', 'fail', phase='running')
        self.assertStatus('music-assistant', 'skip', phase='preinstall')
        for url in (f'http://user:{SECRET}@{ADDRESS}', 'nonsense', 'http://[', 'http://host:99999'):
            self.host.environ['MA_URL'] = url
            self.assertStatus('music-assistant', 'fail')

    def test_music_assistant_from_the_ops_configuration(self):
        self.host.environ['GARAGE_OPS_MCP_PORT'] = '8766'
        self.assertIn('the ops MCP configuration', self.assertStatus('music-assistant', 'pass')['summary'])
        self.host.http = TimeoutError()
        for phase, status in (('installed', 'warn'), ('running', 'fail')):
            item = self.assertStatus('music-assistant', status, phase=phase)
            self.assertIn('not reachable', item['summary'])  # and not "this check could not finish"

    def test_mcp_endpoint(self):
        self.host.environ['GARAGE_OPS_MCP_CONFIG'] = str(ROOT / 'config/ops-mcp.example.json')
        self.assertStatus('mcp-endpoint', 'pass')
        self.host.tcp = ConnectionRefusedError()
        self.assertStatus('mcp-endpoint', 'warn')
        self.assertStatus('mcp-endpoint', 'fail', phase='running')
        self.host.environ['GARAGE_OPS_MCP_CONFIG'] = str(self.root / 'absent.json')
        self.assertStatus('mcp-endpoint', 'fail')

    def test_stdio_only_client_file_has_nothing_to_probe(self):
        self.host.environ['GARAGE_MCP_CLIENT_CONFIG'] = str(ROOT / 'config/mcp-client.example.json')
        self.assertStatus('mcp-endpoint', 'skip')
        self.assertEqual(self.host.network_calls, [])

    def test_agent_credential_is_never_read(self):
        path = self.write('token', SECRET, 0o600)
        self.host.uid = os.getuid()
        self.host.environ['GARAGE_AGENT_TOKEN_FILE'] = str(path)
        self.host.denied = {str(path)}
        item = self.assertStatus('agent-provider', 'pass')
        self.assertEqual(item['evidence']['provider'], 'chosen by the key')
        path.chmod(0o644)
        self.assertStatus('agent-provider', 'warn')
        path.unlink()  # Compose always names the file; an absent one counts as unset
        self.assertStatus('agent-provider', 'skip')

    def test_agent_provider_configuration(self):
        for environ, status, provider in (
                ({'ANTHROPIC_API_KEY': SECRET}, 'pass', 'anthropic'), ({'OPENAI_API_KEY': SECRET}, 'pass', 'openai'),
                ({'GARAGE_AGENT_BASE_URL': 'http://ollama:11434/v1', 'GARAGE_AGENT_MODEL': 'm'}, 'pass', 'openai_compatible'),
                ({'GARAGE_AGENT_BASE_URL': 'http://ollama:11434/v1'}, 'warn', None),
                ({'GARAGE_AGENT_PROVIDER': 'other'}, 'warn', None), ({'GARAGE_AGENT_PROVIDER': 'openai'}, 'warn', None)):
            with self.subTest(environ=sorted(environ)):
                self.host.environ = dict(environ)
                item = self.assertStatus('agent-provider', status)
                self.assertEqual(item['evidence'].get('provider'), provider)
                self.assertNotIn(SECRET, json.dumps(item))
        self.assertEqual(self.host.network_calls, [])


class StatusTests(Case):
    def status(self):
        code, out, _ = self.cli('status', '--json')
        self.assertEqual(code, 0)
        return json.loads(out)

    def test_setup_required(self):
        report = self.status()
        self.assertEqual(report['mode'], 'setup_required')
        steps = ' '.join(report['next_steps'])
        for word in ('garage-audio doctor', 'garage-audio init', 'DAC'):
            self.assertIn(word, steps)
        self.assertIn('mode: setup_required', self.cli('status')[1])

    def test_modes(self):
        self.write(BOOT, boot_config(), 0o600)
        report = self.status()
        self.assertEqual((report['mode'], report['setup']['missing']), ('dac_missing', ['usb_dac', 'device_policy']))
        self.assertIn('--dashboard-only', ' '.join(report['next_steps']))
        self.assertIn('setup: dac_missing.', self.cli('doctor')[1])
        self.add_card()
        report = self.status()  # still no device policy
        self.assertEqual((report['mode'], report['setup']['missing']), ('configured', ['device_policy']))
        self.assertIn('step 5', ' '.join(report['next_steps']))
        self.write(POLICY, device_policy())
        report = self.status()
        self.assertEqual((report['mode'], report['next_steps'], report['setup']['complete']), ('ready', [], True))
        self.assertEqual(self.report()['mode'], 'ready')
        self.host.denied = {str(self.root / BOOT)}
        self.assertEqual(self.status()['boot_config'], {'exists': True, 'state': 'unreadable'})
        self.assertEqual(self.status()['mode'], 'configured')
        self.host.denied = set()
        self.write(BOOT, '{}', 0o600)
        self.assertEqual(self.status()['mode'], 'config_invalid')

    def test_unsupported_dac_is_not_ready(self):
        self.write(BOOT, boot_config(), 0o600)
        self.write(POLICY, device_policy())
        self.add_card(name='Other', usb_id='1234:0002')
        self.assertEqual(self.status()['mode'], 'configured')

    def other_policy(self):
        return device_policy(version=2, identity={'vendor': '1235', 'product': '8210', 'alsa_card': 'Scarlett', 'pcm': 0,
                                                  'binding': {'kind': 'serial', 'value': 'SYNTHETIC0002'}},
                             capabilities={'channels': 2, 'format': 'S32_LE', 'samplerate': 48000}, outputs=[1, 2])

    def test_version_2_policy_with_its_interface_is_ready(self):
        self.write(BOOT, boot_config(), 0o600)
        self.write(POLICY, self.other_policy())
        self.add_card(name='Scarlett', usb_id='1235:8210', serial='SYNTHETIC0002')
        for name in ('boot-config', 'audio-devices', 'device-policy'):
            self.assertStatus(name, 'pass')
        self.assertTrue(self.check('audio-devices')['evidence']['policy_match'])
        self.assertEqual((self.report()['mode'], self.status()['mode']), ('ready', 'ready'))

    def test_interface_the_policy_does_not_name_is_not_ready(self):
        self.write(BOOT, boot_config(), 0o600)
        self.write(POLICY, self.other_policy())
        self.add_card()
        item = self.assertStatus('audio-devices', 'warn')
        self.assertIn('not the one the device policy names', item['summary'])
        self.assertIs(item['evidence']['policy_match'], False)
        report = self.status()
        self.assertEqual(report['mode'], 'configured')
        self.assertIn(item['fix'], report['next_steps'])

    def test_failed_probe_is_unknown(self):
        with patch.object(doctor, 'sound_cards', side_effect=RuntimeError):
            self.write(BOOT, boot_config(), 0o600)
            self.assertEqual(self.report()['mode'], 'unknown')

    def test_failed_probe_does_not_crash_status(self):
        self.write(BOOT, boot_config(), 0o600)
        for name in ('sound_cards', 'load_boot'):
            with patch.object(doctor, name, side_effect=RuntimeError):
                self.assertEqual(self.status()['mode'], 'unknown')
                self.assertIn('mode: unknown', self.cli('status')[1])

    def test_undecodable_usb_serial(self):
        self.add_card()
        (self.root / 'sys/devices/usb1/1-1/serial').write_bytes(b'\xff\xfeABC\n')
        self.assertTrue(self.status()['usb_dac']['present'])
        self.assertStatus('audio-devices', 'pass')

    def test_recovery_state(self):
        self.assertFalse(self.status()['recovery']['available'])
        path = self.write('var/lib/garage-audio-network/recovery-state.json',
                          {'state': 'exhausted', 'retries': 3, 'generation': 'f' * 32})
        recovery = self.status()['recovery']
        self.assertEqual((recovery['available'], recovery['state']), (True, 'exhausted'))
        self.assertNotIn('f' * 32, json.dumps(recovery))
        self.assertIn('exhausted', self.cli('status')[1])
        self.host.denied = {str(path)}
        self.assertIn('root', self.status()['recovery']['reason'])


class RealProbeTests(unittest.TestCase):
    """The default Host's helpers, on this process only."""

    def test_closed_pipe_and_interrupt_leave_no_traceback(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.cli', 'version'], cwd=ROOT,
                                  stdin=subprocess.DEVNULL, stdout=writer, stderr=subprocess.PIPE, timeout=30)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (141, b''))
        err = io.StringIO()
        with patch.object(cli, 'version', side_effect=KeyboardInterrupt), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(['version']), 130)
        self.assertIn('interrupted', err.getvalue())

    def test_probe_deadline(self):
        import threading
        never = threading.Event()
        self.addCleanup(never.set)
        with self.assertRaises(TimeoutError):
            doctor.bounded(never.wait, 0.05)
        with self.assertRaises(ZeroDivisionError):
            doctor.bounded(lambda: 1 / 0)


if __name__ == '__main__':
    unittest.main()
