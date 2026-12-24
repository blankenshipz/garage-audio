"""Tests of status_to_mqtt_payload.py, garage_audio_packages.yaml and their guide.

  python3 -m unittest examples/home-assistant/test_ha_payload.py -v

Standard library only; no network and no Home Assistant. PyYAML may be missing, so the YAML is checked as text.
"""
import contextlib
import copy
import importlib.util
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / 'examples/home-assistant'
SCRIPT = HERE / 'status_to_mqtt_payload.py'
PACKAGE = HERE / 'garage_audio_packages.yaml'
GUIDE = ROOT / 'docs/guides/home-assistant-and-webhooks.md'

_spec = importlib.util.spec_from_file_location('status_to_mqtt_payload', SCRIPT)
bridge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bridge)

ENDPOINTS = {'/api/status', '/api/operations', '/api/login', '/api/session', '/healthz'}
ORIGIN = 'http://garage-audio.example.local:8098'

# The shape of Application._execute('status') with audio_public.STATUS_FIELDS, Docker mode, music playing.
DOCKER = {
    'version': '1.2.3',
    'dsp': {'available': False, 'worker_private': True, 'mute': 'unknown'},
    'audio': {'available': True, 'error': None, 'readback': {
        'state': 'playing', 'reason': 'fresh_trusted_receiver_delta', 'generation': '0' * 32,
        'device_mode': 'hardware', 'device_open': True, 'owned_children': [41, 42], 'segment': 1,
        'receiver_volume': 35, 'headroom_db': -12, 'outputs': [1, 2, 3], 'unused_outputs_zero': True,
        'watchdog_seconds': 5, 'deadline_remaining': 13325.417, 'authority_persisted': False,
        'physical_verified': False, 'observer_available': True, 'receiver_available': True, 'standby': False,
        'qualification_terminal': False, 'readiness': 'playing', 'guardian_alive': True, 'signal': None}},
    'deployment_mode': 'docker',
    'calibration': {'state': 'unverified', 'sessions': 0, 'analysis_revision': 1},
    'playback': {'configured': False, 'verified': False}, 'attended_authority': False,
    'agent': {'state': 'agent_not_configured', 'inference_enabled': False, 'credential_source': None},
    'camilla_file_available': True, 'camilla_file_unavailable_reason': None, 'human_approval_available': False}
NATIVE = {**DOCKER, 'deployment_mode': 'legacy-native', 'audio': None,
          'dsp': {'available': True, 'readback': {'mute': True}}}
SCENES = {'ok': True, 'error': None, 'result': {
    'scenes': [], 'revert_available': True, 'custom_scenes_error': None,
    'revert': {'id': 'x', 'captured_at': 1.0, 'previous_scene': None},
    'active': {'id': 'late_night', 'name': 'Late night', 'applied_at': 1.0, 'expires_at': None, 'expired': False,
               'max_volume_pct': 40, 'matches_configuration': True}}}
REFUSED = {'ok': False, 'result': None, 'error': {
    'code': 'authentication_required', 'message': 'Enter the private bootstrap token', 'requirements': []}}


def envelope(result):
    return {'ok': True, 'result': result, 'error': None}


def docker(**readback):
    value = copy.deepcopy(DOCKER)
    value['audio']['readback'].update(readback)
    return value


def strict(text):
    def refuse(name):
        raise AssertionError(f'{name} in the output')
    return json.loads(text, parse_constant=refuse)


def run(*args, stdin=''):
    """The finished command, as a user runs it."""
    data = stdin if isinstance(stdin, bytes) else stdin.encode()
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], input=data, capture_output=True, timeout=30)


class StateTest(unittest.TestCase):
    def test_docker_playing(self):
        self.assertEqual(bridge.build_state(envelope(DOCKER)), {
            'ok': True, 'error': None, 'version': '1.2.3', 'deployment_mode': 'docker', 'audio_available': True,
            'ready': True, 'readiness': 'playing', 'audio_state': 'playing', 'reason': 'fresh_trusted_receiver_delta',
            'device_open': True, 'play_cap_remaining_seconds': 13325, 'redacted': ['result.agent.credential_source']})

    def test_bare_result_equals_envelope(self):
        bare, full = bridge.build_state(DOCKER), bridge.build_state(envelope(DOCKER))
        self.assertEqual(bare.pop('redacted'), ['agent.credential_source'])
        full.pop('redacted')
        self.assertEqual(bare, full)

    def test_native_mode_has_no_audio_readback(self):
        state = bridge.build_state(envelope(NATIVE))
        self.assertEqual(state['deployment_mode'], 'legacy-native')
        self.assertIs(state['ok'], True)
        self.assertIs(state['ready'], False)
        for field in ('audio_available', 'audio_state', 'device_open', 'play_cap_remaining_seconds'):
            self.assertIsNone(state[field])

    def test_worker_unavailable(self):
        audio = {'available': False, 'readback': None, 'error': {'code': 'audio_unavailable', 'message': 'm'}}
        state = bridge.build_state(envelope({**DOCKER, 'audio': audio}))
        self.assertEqual((state['ok'], state['audio_available'], state['ready'], state['error']),
                         (True, False, False, 'audio_unavailable'))

    def test_readiness_decides_ready(self):
        for value in ('awaiting_source', 'waiting_for_play', 'playing', 'paused', 'measuring'):
            self.assertIs(bridge.build_state(docker(readiness=value))['ready'], True, value)
        for value in ('standby', 'network_unavailable', 'observation_unavailable', 'receiver_unavailable', None, 'new'):
            self.assertIs(bridge.build_state(docker(readiness=value))['ready'], False, value)
        self.assertIs(bridge.build_state(docker(standby=True))['ready'], False)

    def test_readiness_values_are_known_to_the_server(self):
        source = (ROOT / 'garage_audio/audio_public.py').read_text(encoding='utf-8')
        for value in bridge.READY:
            self.assertIn(f"'{value}'", source)

    def test_error_envelope(self):
        state = bridge.build_state(REFUSED)
        self.assertEqual((state['ok'], state['ready'], state['error']), (False, False, 'authentication_required'))
        self.assertIsNone(state['audio_state'])

    def test_error_envelope_without_details(self):
        self.assertEqual(bridge.build_state({'ok': False})['error'], 'unknown_error')

    def test_missing_fields(self):
        for value in ({}, {'audio': {}}, {'audio': {'readback': {}}}, envelope({})):
            state = bridge.build_state(value)
            self.assertIs(state['ok'], True)
            self.assertIs(state['ready'], False)
            self.assertIsNone(state['audio_state'])

    def test_null_fields(self):
        state = bridge.build_state(docker(state=None, device_open=None, deadline_remaining=None, reason=None))
        for field in ('audio_state', 'device_open', 'play_cap_remaining_seconds', 'reason'):
            self.assertIsNone(state[field])

    def test_wrong_types_become_null(self):
        state = bridge.build_state(docker(state=7, device_open='yes', deadline_remaining='12', reason=['x']))
        for field in ('audio_state', 'device_open', 'play_cap_remaining_seconds', 'reason'):
            self.assertIsNone(state[field])
        self.assertIsNone(bridge.build_state({'audio': 'text', 'version': 1})['version'])
        self.assertIsNone(bridge.build_state({'audio': {'readback': [1]}})['audio_state'])

    def test_play_cap_range(self):
        for value, wanted in ((0, 0), (0.4, 0), (14400, 14400), (-1, None), (86401, None), (True, None),
                              (10 ** 400, None)):
            self.assertEqual(bridge.build_state(docker(deadline_remaining=value))['play_cap_remaining_seconds'], wanted)

    def test_input_is_not_changed(self):
        value = envelope(DOCKER)
        before = copy.deepcopy(value)
        bridge.build_state(value, SCENES)
        self.assertEqual(value, before)


class ParseTest(unittest.TestCase):
    def test_non_finite_numbers_become_null(self):
        for literal in ('NaN', 'Infinity', '-Infinity', '1e999', '-1e999'):
            text = json.dumps(docker(deadline_remaining='HERE')).replace('"HERE"', literal)
            state = bridge.build_state(bridge.parse(text))
            self.assertIsNone(state['play_cap_remaining_seconds'], literal)
            strict(json.dumps(state, allow_nan=False))

    def test_unusable_json(self):
        for text in ('', ' \n', '{', '{"ok": true,}', 'not json', '[' * 100000):
            with self.assertRaises(bridge.InputError):
                bridge.parse(text)

    def test_non_objects(self):
        for text in ('[]', '[{"ok": true}]', '"text"', '1', 'null', 'true', 'NaN'):
            with self.assertRaises(bridge.InputError):
                bridge.parse(text)

    def test_ok_without_result_object(self):
        for result in (None, [], 'x'):
            with self.assertRaises(bridge.InputError):
                bridge.build_state(envelope(result))


class RedactionTest(unittest.TestCase):
    def test_secret_like_keys(self):
        for key in ('token', 'access_token', 'clientSecret', 'Password', 'passwd', 'cookie', 'Set-Cookie', 'csrf',
                    'X-CSRF-Token', 'Authorization', 'api_key', 'apiKey', 'apikey', 'key', 'keys', 'private-key',
                    'credential', 'credentials'):
            self.assertTrue(bridge.secret_like(key), key)
        for key in ('monkey', 'keyboard', 'state', 'device_open', 'readiness', 'version'):
            self.assertFalse(bridge.secret_like(key), key)

    def test_nested_and_in_lists(self):
        value, paths = bridge.redact({'a': {'token': 'S1', 'b': [{'api_key': 'S2', 'c': 1}]}, 'password': {'x': 'S3'}})
        self.assertEqual(value, {'a': {'b': [{'c': 1}]}})
        self.assertEqual(paths, ['a.b.0.api_key', 'a.token', 'password'])

    def test_no_secret_value_reaches_the_output(self):
        value = docker(token='SENTINEL-1', nested={'cookie': 'SENTINEL-2'})
        value['csrf'] = 'SENTINEL-3'
        value['unexpected'] = 'SENTINEL-4'
        value['note token=SENTINEL-5'] = 1      # the key itself carries the value
        scenes = copy.deepcopy(SCENES)
        scenes['result']['active']['secret'] = 'SENTINEL-6'
        state = bridge.build_state(envelope(value), scenes)
        self.assertNotIn('SENTINEL', json.dumps([state, bridge.build_discovery(state)]))
        self.assertIn('result.audio.readback.nested.cookie', state['redacted'])
        self.assertIn('scenes.result.active.secret', state['redacted'])

    def test_redacted_list_is_bounded(self):
        value = {f'token{number}': 1 for number in range(500)}
        self.assertEqual(len(bridge.build_state(value)['redacted']), bridge.MAX_REDACTED)


class ScenesTest(unittest.TestCase):
    def test_active_scene(self):
        for scenes in (SCENES, SCENES['result']):
            state = bridge.build_state(DOCKER, scenes)
            self.assertEqual((state['active_scene'], state['active_scene_name'], state['active_scene_expired']),
                             ('late_night', 'Late night', False))

    def test_no_scene_is_active(self):
        state = bridge.build_state(DOCKER, envelope({**SCENES['result'], 'active': None}))
        self.assertIsNone(state['active_scene'])
        self.assertIn('active_scene', {m['topic'].split('/')[-2] for m in bridge.build_discovery(state)})

    def test_without_scene_list_there_is_no_scene_entity(self):
        state = bridge.build_state(DOCKER)
        self.assertNotIn('active_scene', state)
        self.assertNotIn('active_scene', json.dumps(bridge.build_discovery(state)))

    def test_refused_or_foreign_scene_list(self):
        refused = {'ok': False, 'result': None, 'error': {'code': 'operator_session_required'}}
        with self.assertRaisesRegex(bridge.InputError, 'operator_session_required'):
            bridge.build_state(DOCKER, refused)
        with self.assertRaises(bridge.InputError):
            bridge.build_state(DOCKER, envelope(DOCKER))


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.state = bridge.build_state(envelope(DOCKER), SCENES)
        self.messages = bridge.build_discovery(self.state)

    def test_topics(self):
        self.assertEqual([m['topic'] for m in self.messages], [
            'homeassistant/binary_sensor/garage_audio/connectivity/config',
            'homeassistant/binary_sensor/garage_audio/ready/config',
            'homeassistant/binary_sensor/garage_audio/device_open/config',
            'homeassistant/sensor/garage_audio/audio_state/config',
            'homeassistant/sensor/garage_audio/play_cap_remaining/config',
            'homeassistant/sensor/garage_audio/active_scene/config'])

    def test_payloads(self):
        for message in self.messages:
            self.assertEqual(set(message), {'topic', 'payload', 'retain'})
            self.assertIs(message['retain'], True)
            payload = message['payload']
            self.assertEqual(payload['state_topic'], 'garage_audio/garage_audio/state')
            self.assertEqual(payload['device']['identifiers'], ['garage_audio'])
            self.assertEqual(payload['device']['sw_version'], '1.2.3')
            self.assertTrue(payload['origin']['name'])
            self.assertEqual(payload['expire_after'], bridge.EXPIRE_AFTER)
            self.assertNotIn('command_topic', payload)      # read-only on purpose
            strict(json.dumps(payload, allow_nan=False))

    def test_unique_ids(self):
        ids = [m['payload']['unique_id'] for m in self.messages]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(value.startswith('garage_audio_') for value in ids))

    def test_templates_use_existing_state_fields(self):
        for message in self.messages:
            fields = re.findall(r'value_json\.(\w+)', message['payload']['value_template'])
            self.assertTrue(fields)
            self.assertLessEqual(set(fields), set(self.state))

    def test_custom_ids_and_prefixes(self):
        messages = bridge.build_discovery(self.state, 'shed-2', 'home/audio', 'ha')
        self.assertEqual(messages[0]['topic'], 'ha/binary_sensor/shed-2/connectivity/config')
        self.assertEqual(messages[0]['payload']['state_topic'], 'home/audio/shed-2/state')
        self.assertEqual(messages[0]['payload']['unique_id'], 'shed-2_connectivity')

    def test_unknown_version_is_left_out(self):
        self.assertNotIn('sw_version', bridge.build_discovery(bridge.build_state({}))[0]['payload']['device'])


class CommandTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def write(self, name, value):
        path = self.dir / name
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def assert_refused(self, result, status=1):
        self.assertEqual(result.returncode, status)
        self.assertEqual(result.stdout, b'')
        self.assertTrue(result.stderr.strip())
        self.assertNotIn(b'Traceback', result.stderr)

    def test_state_from_stdin_and_file(self):
        text = json.dumps(envelope(DOCKER))
        path = self.write('status.json', text)
        outputs = [run(stdin=text), run('-', stdin=text), run('--state', '-', stdin=text), run('--state', path)]
        for result in outputs:
            self.assertEqual((result.returncode, result.stderr), (0, b''))
            self.assertEqual(strict(result.stdout), bridge.build_state(envelope(DOCKER)))

    def test_discovery_with_scenes(self):
        result = run('--discovery', '--scenes', self.write('scenes.json', SCENES), '--node-id', 'shed',
                     stdin=json.dumps(DOCKER))
        self.assertEqual(result.returncode, 0)
        messages = strict(result.stdout)
        self.assertEqual(len(messages), 6)
        self.assertEqual(messages[-1]['topic'], 'homeassistant/sensor/shed/active_scene/config')

    def test_nan_input_gives_strict_output(self):
        result = run(stdin='{"audio": {"available": true, "readback": {"deadline_remaining": NaN}}}')
        self.assertEqual(result.returncode, 0)
        self.assertIsNone(strict(result.stdout)['play_cap_remaining_seconds'])

    def test_error_reply_is_valid_input(self):
        result = run(stdin=json.dumps(REFUSED))
        self.assertEqual(result.returncode, 0)
        self.assertIs(strict(result.stdout)['ok'], False)

    def test_unusable_stdin(self):
        for data in ('', '{', '[]', 'null', '{"ok": true, "result": null}', b'\xff\xfe{}'):
            for mode in ('--state', '--discovery'):
                self.assert_refused(run(mode, stdin=data))

    def test_unreadable_files(self):
        self.assert_refused(run(self.dir / 'missing.json'))
        self.assert_refused(run(self.dir))
        self.assert_refused(run('--scenes', self.dir / 'missing.json', stdin='{}'))

    @unittest.skipIf(os.name != 'posix' or os.geteuid() == 0, 'root can read every file')
    def test_file_without_permission(self):
        path = self.write('status.json', DOCKER)
        path.chmod(0)
        self.assert_refused(run(path))

    def test_too_large(self):
        with unittest.mock.patch.object(bridge, 'MAX_BYTES', 10), self.assertRaises(bridge.InputError):
            bridge.read(str(self.write('status.json', DOCKER)))

    def test_error_text_does_not_quote_the_input(self):
        result = run(stdin='{"token": "SENTINEL" oops')
        self.assert_refused(result)
        self.assertNotIn(b'SENTINEL', result.stderr)

    def test_usage_errors(self):
        for args in (('--state', '--discovery'), ('--node-id', 'a/b'), ('--node-id', ''), ('--topic-prefix', 'a/#'),
                     ('--discovery-prefix', '+'), ('--topic-prefix', '/a'), ('--scenes', '-'), ('--unknown',)):
            self.assert_refused(run(*args, stdin='{}'), 2)

    def test_help(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            bridge.main(['--help'])
        self.assertEqual(caught.exception.code, 0)
        for option in ('--state', '--discovery', '--scenes', '--node-id', '--topic-prefix', '--discovery-prefix'):
            self.assertIn(option, out.getvalue())

    def test_no_network_modules(self):
        source = SCRIPT.read_text(encoding='utf-8')
        self.assertNotRegex(source, r'(?m)^\s*(?:import|from)\s+(?:socket|http|urllib|ssl|subprocess|paho|requests)')


class DocumentsTest(unittest.TestCase):
    """The YAML package and the guide: real endpoints and operations, placeholders only."""

    def setUp(self):
        self.package = PACKAGE.read_text(encoding='utf-8')
        self.guide = GUIDE.read_text(encoding='utf-8')
        self.settings = '\n'.join(line for line in self.package.splitlines() if not line.lstrip().startswith('#'))

    def test_only_real_endpoints(self):
        server = (ROOT / 'garage_audio/webserver.py').read_text(encoding='utf-8')
        for path in ENDPOINTS:
            self.assertIn(f"'{path}'", server)
        for text in (self.package, self.guide):
            found = set(re.findall(r'(?<![\w.])(?:/api/[\w/-]*|/healthz)', text))
            found |= {path for path in re.findall(r':8098(/[\w/.-]*)', text) if path != '/'}
            self.assertLessEqual(found, ENDPOINTS)
        self.assertLessEqual({'/api/status', '/api/operations'}, set(re.findall(r':8098(/[\w/-]+)', self.settings)))

    def test_only_real_operations_and_no_sound(self):
        application = (ROOT / 'garage_audio/application.py').read_text(encoding='utf-8')
        control = (ROOT / 'garage_audio/control_schema.py').read_text(encoding='utf-8')
        payloads = re.findall(r"payload: '(.*)'", self.settings)
        operations = [re.search(r'"operation": "([\w.]+)"', payload)[1] for payload in payloads]
        self.assertEqual(sorted(operations), ['audio.pause', 'audio.stop', 'scene_apply', 'scene_list', 'scene_revert'])
        for operation in operations:
            self.assertIn(f"'{operation}'", application + control)
        for payload in payloads:
            body = strict(payload.replace('{{ scene_id | to_json }}', '"late_night"'))
            self.assertEqual(set(body), {'operation', 'args'})
        self.assertNotRegex(self.settings, r'playback[._]|unmute|volume_set')

    def test_every_command_has_the_required_headers(self):
        section = self.settings.split('\nrest_command:\n')[1].split('\ninput_datetime:')[0]
        commands = re.split(r'(?m)^  (?=\w+:$)', section)[1:]
        self.assertEqual(len(commands), 5)
        for command in commands:
            for line in (f'url: {ORIGIN}/api/operations', 'method: POST', 'Cookie: !secret garage_audio_session_cookie',
                         f'Origin: {ORIGIN}\n', 'Content-Type: application/json',
                         'X-CSRF-Token: !secret garage_audio_csrf_token'):
                self.assertIn(line, command)

    def test_status_sensor(self):
        self.assertIn('platform: rest', self.settings)
        self.assertIn(f'resource: {ORIGIN}/api/status', self.settings)
        attributes = re.findall(r'(?m)^      - (\w+)$', self.settings.split('json_attributes:')[1].split('\ntemplate:')[0])
        self.assertEqual(attributes, ['version', 'deployment_mode', 'audio'])
        self.assertLessEqual(set(attributes), set(DOCKER))
        source = (ROOT / 'garage_audio/audio_public.py').read_text(encoding='utf-8')
        fields = source.split('STATUS_FIELDS = ')[1].split('))')[0]
        for field in ('state', 'readiness', 'standby', 'device_open', 'deadline_remaining'):
            self.assertIn(f"'{field}'", fields)
            self.assertIn(f"get('{field}'", self.settings)

    def test_two_automations(self):
        section = self.settings.split('\nautomation:\n')[1]
        self.assertEqual(re.findall(r'(?m)^  - id: (\w+)$', section),
                         ['garage_audio_door_open_scene', 'garage_audio_quiet_hours'])
        self.assertIn('binary_sensor.garage_door', section)
        self.assertIn('scene_id: late_night', section)
        self.assertIn('at: input_datetime.garage_audio_quiet_start', section)
        self.assertIn('REPLACE', self.package.split('open_door_driveway  ')[1].splitlines()[0])

    def test_built_in_scene_names(self):
        source = (ROOT / 'garage_audio/listening_scenes.py').read_text(encoding='utf-8')
        self.assertIn("'late_night'", source)
        self.assertNotIn('open_door_driveway', source)

    def test_yaml_text_hygiene(self):
        self.assertNotIn('\t', self.package)
        for line in self.settings.splitlines():
            self.assertEqual(line, line.rstrip())
        self.assertEqual(set(re.findall(r'!secret (\S+)', self.package)),
                         {'garage_audio_session_cookie', 'garage_audio_csrf_token'})

    def test_no_bearer_header(self):
        self.assertNotRegex(self.settings, r'(?i)bearer|authorization')
        self.assertNotRegex(self.guide, r'(?i)authorization:\s*bearer')

    def test_placeholders_only(self):
        documentation = [ipaddress.ip_network(net) for net in
                         ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24', '127.0.0.1/32', '100.64.0.0/32')]
        for name, text in (('package', self.package), ('guide', self.guide), ('script', SCRIPT.read_text(encoding='utf-8'))):
            for address in re.findall(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])', text):
                self.assertTrue(any(ipaddress.ip_address(address) in net for net in documentation), (name, address))
            for host in re.findall(r'https?://([^/\s:"\'`)<>]+)', text):
                self.assertRegex(host, r'^(?:garage-audio\.example\.local|192\.0\.2\.10|127\.0\.0\.1)$', name)
            for port in re.findall(r'https?://[^/\s:"\'`)]+:(\d+)', text):
                self.assertEqual(port, '8098', name)
            for word in re.findall(r'[A-Za-z0-9_-]{24,}', text):        # hex digests, secrets.token_urlsafe
                self.assertNotRegex(word, r'^[0-9a-fA-F]+$', name)
                self.assertFalse(all(re.search(kind, word) for kind in ('[a-z]', '[A-Z]', '[0-9]')), (name, word))

    def test_guide_names_real_files_and_tools(self):
        for name in ('garage_audio_packages.yaml', 'status_to_mqtt_payload.py', 'test_ha_payload.py'):
            self.assertIn(f'examples/home-assistant/{name}', self.guide)
        tools = (ROOT / 'docs/guides/mcp.md').read_text(encoding='utf-8')
        for tool in ('scene_list', 'scene_preview', 'scene_apply', 'scene_revert', 'playback_stop', 'playback_pause'):
            self.assertIn(f'`{tool}`', tools)
            self.assertIn(f'`{tool}`', self.guide)


if __name__ == '__main__':
    unittest.main()
