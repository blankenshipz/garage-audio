"""Ops MCP registry, schemas, resources, prompts, SDK isolation and CLI startup refusals. Synthetic only."""
import asyncio
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import content, schema, tools, transport
from garage_audio.ops_mcp.errors import OpsError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

ROOT = Path(__file__).parents[1]


class Registry(unittest.TestCase):
    def test_every_tool_has_strict_schema_and_description(self):
        self.assertEqual(tools.TOOL_COUNT, len(set(tools.TOOL_NAMES)))
        for tool in tools.TOOLS:
            with self.subTest(tool=tool.name):
                self.assertRegex(tool.name, r'^[a-z][a-z0-9_]{2,63}$')
                self.assertIn(tool.access, tools.ACCESS_LEVELS)
                self.assertEqual(tool.schema['type'], 'object')
                self.assertIs(tool.schema['additionalProperties'], False)
                self.assertGreater(len(tool.description), 20)
                json.dumps(tool.schema)

    def test_groups_present(self):
        names = set(tools.BY_NAME)
        for expected in ('get_status', 'diagnose', 'get_recent_logs', 'recover_audio_stack', 'ma_list_players',
                         'ma_search', 'ma_play_media', 'dsp_get_levels', 'dsp_update_peq', 'dsp_restore_backup',
                         'room_import_measurement', 'room_propose_peq', 'room_apply_correction',
                         'room_confirm_correction', 'room_revert_correction', 'tuning_status',
                         'dsp_confirm_change', 'agent_ask'):
            self.assertIn(expected, names)

    def test_registry_list_is_live_and_aligned_with_the_canonical_server(self):
        listed = tools.registry(fakes.Harness(self).config)
        self.assertEqual([t['name'] for t in listed], list(tools.TOOL_NAMES))
        self.assertTrue(all(t['enabled'] for t in listed))            # the default configuration switches nothing off
        canonical = {t['name']: t['canonical'] for t in listed}
        self.assertEqual(canonical['agent_ask'], 'agent_ask')
        self.assertEqual(canonical['diagnose'], 'health_check')       # found through the registry alias
        self.assertIsNone(canonical['room_modes'])
        for name, target in tools.CANONICAL.items():
            self.assertEqual(canonical[name], target)
        self.assertEqual(tools.BY_NAME['agent_ask'].schema, REGISTRY.get('agent_ask').input_schema)
        self.assertNotIn('enabled', tools.registry()[0])

    def test_describe_flags_access(self):
        h = fakes.Harness(self, {'allow_write': True, 'allow_playback': False})
        described = {d['name']: d for d in tools.describe(h.config)}
        self.assertTrue(described['dsp_update_peq']['enabled'])
        self.assertTrue(described['dsp_update_peq']['description'].startswith('[WRITE]'))
        self.assertFalse(described['ma_play_media']['enabled'])            # playback still needs its own flag
        self.assertIn('allow_playback', described['ma_play_media']['description'])
        self.assertTrue(described['get_status']['annotations']['readOnlyHint'])
        # Only READ tools are read-only: LOCAL tools write the state directory, STOP/WRITE act.
        for tool in tools.TOOLS:
            self.assertEqual(described[tool.name]['annotations']['readOnlyHint'], tool.access == tools.READ,
                             tool.name)
        self.assertFalse(described['room_import_measurement']['annotations']['readOnlyHint'])
        self.assertFalse(described['measure_abort']['annotations']['readOnlyHint'])
        self.assertTrue(described['tuning_status']['annotations']['readOnlyHint'])
        self.assertTrue(described['recover_audio_stack']['annotations']['destructiveHint'])

    def test_unknown_tool_and_bad_arguments(self):
        h = fakes.Harness(self)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'docker_stop', {})
        self.assertEqual(caught.exception.code, 'unknown_tool')
        for args in ({'unexpected': 1}, {'lines': 0}, {'lines': 'ten'}, {'errors_only': 'yes'}, [1]):
            with self.subTest(args=args), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, 'get_recent_logs', args)
            self.assertEqual(caught.exception.code, 'invalid_argument')

    def test_internal_errors_are_masked(self):
        h = fakes.Harness(self)

        def explode():
            raise RuntimeError('secret detail /home/someone/token=abc')
        h.ma.info = explode
        with self.assertLogs('garage_audio.ops_mcp', 'ERROR'), self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'check_music_assistant', {})
        self.assertEqual(caught.exception.code, 'internal')
        self.assertNotIn('secret detail', caught.exception.message)
        self.assertIn('RuntimeError', caught.exception.message)


class SchemaValidator(unittest.TestCase):
    def test_subset(self):
        s = {'type': 'object', 'properties': {
            'n': {'type': 'number', 'minimum': 0, 'maximum': 10}, 'i': {'type': 'integer'},
            'e': {'type': 'string', 'enum': ['a', 'b']}, 'p': {'type': 'string', 'pattern': '^[a-z]+$', 'maxLength': 4},
            'l': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1, 'maxItems': 2, 'uniqueItems': True},
            'o': {'type': 'object', 'properties': {}, 'additionalProperties': False, 'minProperties': 0}},
             'required': ['n'], 'additionalProperties': False}
        schema.validate(s, {'n': 5, 'i': 3, 'e': 'a', 'p': 'abc', 'l': ['x'], 'o': {}})
        bad = [{}, {'n': 11}, {'n': True}, {'n': float('nan')}, {'n': float('inf')}, {'n': 1, 'i': 1.5},
               {'n': 1, 'e': 'c'}, {'n': 1, 'p': 'ABC'}, {'n': 1, 'p': 'abcde'}, {'n': 1, 'p': 'a\x00'},
               {'n': 1, 'l': []}, {'n': 1, 'l': ['x', 'x']}, {'n': 1, 'l': ['a', 'b', 'c']},
               {'n': 1, 'o': {'z': 1}}, {'n': 1, 'zz': 1}, 'string']
        for value in bad:
            with self.subTest(value=value), self.assertRaises(OpsError):
                schema.validate(s, value)


class Content(unittest.TestCase):
    def test_resources(self):
        h = fakes.Harness(self)
        h.recovery_state('ready')
        uris = [r['uri'] for r in content.list_resources()]
        self.assertEqual(uris, ['garage-audio://status', 'garage-audio://dsp/config',
                                'garage-audio://tuning/status', 'garage-audio://measurements',
                                'garage-audio://room/profile', 'garage-audio://measure/plan',
                                'garage-audio://measure/session'])
        self.assertEqual(content.read_resource(h.ctx, 'garage-audio://status')['recovery']['state'], 'ready')
        self.assertIn('config', content.read_resource(h.ctx, 'garage-audio://dsp/config'))
        self.assertEqual(content.read_resource(h.ctx, 'garage-audio://measurements')['measurements'], [])
        h.camilla.reachable = False
        self.assertEqual(content.read_resource(h.ctx, 'garage-audio://dsp/config')['error']['code'],
                         'camilladsp_unreachable')
        with self.assertRaises(OpsError):
            content.read_resource(h.ctx, 'file:///etc/passwd')

    def test_unexpected_resource_errors_are_masked(self):
        h = fakes.Harness(self)

        def explode(_ctx):
            raise RuntimeError('secret detail /home/someone/token=abc')
        for uri, (name, text, _fn) in list(content.RESOURCES.items()):
            with self.subTest(uri=uri), mock.patch.dict(content.RESOURCES, {uri: (name, text, explode)}), \
                    self.assertLogs('garage_audio.ops_mcp', 'ERROR') as logs:
                result = content.read_resource(h.ctx, uri)
                self.assertEqual(result['error']['code'], 'internal')
                self.assertIn('RuntimeError', result['error']['message'])
                self.assertIn(uri, result['error']['message'])
                self.assertNotIn('secret detail', json.dumps(result))
                self.assertNotIn('/home/someone', json.dumps(result))
                self.assertEqual([r.levelname for r in logs.records], ['ERROR'])

    def test_prompts(self):
        names = [p['name'] for p in content.list_prompts()]
        self.assertEqual(names, ['diagnose-garage-audio', 'room-correction-walkthrough', 'listening-session',
                                 'guided-room-measurement'])
        text = content.get_prompt('diagnose-garage-audio', {'symptom': 'no sound'})['text']
        self.assertIn('no sound', text)
        self.assertIn('backoff', text)
        self.assertIn('not specified', content.get_prompt('listening-session')['text'])
        with self.assertRaises(OpsError):
            content.get_prompt('listening-session', {'evil': 'x'})
        with self.assertRaises(OpsError):
            content.get_prompt('nope')
        # Every tool a prompt names exists.
        known = set(tools.BY_NAME)
        for prompt in content.PROMPTS.values():
            for word in re.findall(r'\b(?:ma|dsp|room|get|recover|plan|measure)_[a-z_]+\b', prompt['text']):
                self.assertIn(word, known)


class BearerLog(unittest.TestCase):
    """The 401 warning of transport.BearerAuth, without the MCP SDK."""

    def request(self, method, path, presented):
        """Send one hand-made request; returns (messages sent, paths that reached the app)."""
        sent, reached = [], []

        async def app(scope, receive, send):
            reached.append(scope['path'])

        async def send(message):
            sent.append(message)
        scope = {'type': 'http', 'method': method, 'path': path,
                 'headers': [(b'authorization', b'Bearer ' + presented.encode())]}
        asyncio.run(transport.BearerAuth(app, fakes.TOKEN)(scope, None, send))
        return sent, reached

    def test_rejected_request_logs_one_bounded_printable_line(self):
        forged = '\nERROR garage_audio.ops_mcp forged\r\x1b[31m\x7f\u2028\udcff'
        for filler in ('a', '\n', '\U0001f50a'):
            with self.subTest(filler=filler), self.assertLogs('garage_audio.ops_mcp', 'WARNING') as logs:
                sent, reached = self.request('GET\nFORGED', '/mcp' + forged + filler * 9000, 'wrong-token-value')
                self.assertEqual([r.levelname for r in logs.records], ['WARNING'])
                message = logs.records[0].getMessage()
                self.assertTrue(message.isascii() and message.isprintable(), message)
                self.assertLess(len(message), 3000)
                self.assertIn('/mcp\\nERROR', message)
                self.assertNotIn('wrong-token-value', message)
                self.assertEqual(sent[0]['status'], 401)
                self.assertEqual(reached, [])

    def test_normal_path_is_logged_unchanged(self):
        with self.assertLogs('garage_audio.ops_mcp', 'WARNING') as logs:
            self.request('POST', '/mcp', 'wrong-token-value')
        self.assertEqual([r.getMessage() for r in logs.records],
                         ['rejected unauthenticated POST request to /mcp'])

    def test_correct_token_reaches_the_app(self):
        with self.assertNoLogs('garage_audio.ops_mcp', 'WARNING'):
            sent, reached = self.request('POST', '/mcp', fakes.TOKEN)
        self.assertEqual((sent, reached), ([], ['/mcp']))


def run_python(code_or_args, env_extra=None, module=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GARAGE_OPS_MCP_')}
    env.update(env_extra or {})
    argv = [sys.executable, '-B'] + (code_or_args if module else ['-c', code_or_args])
    return subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


class Isolation(unittest.TestCase):
    def test_core_does_not_import_the_sdk(self):
        code = ('import sys\n'
                'from garage_audio.ops_mcp import tools, content, room, dsp, health, recovery, music, config\n'
                'bad = [m for m in sys.modules if m == "mcp" or m.startswith(("mcp.", "starlette", "uvicorn"))]\n'
                'print(bad)\n')
        result = run_python(code)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '[]')

    def test_missing_sdk_is_a_clear_error(self):
        code = ('import sys\nsys.modules["mcp"] = None\n'
                'from garage_audio.ops_mcp import transport\n'
                'from garage_audio.ops_mcp.errors import OpsError\n'
                'try:\n    transport._sdk()\nexcept OpsError as e:\n    print(e.code, "|", e.message)\n')
        result = run_python(code)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('dependency_missing', result.stdout)
        self.assertIn('mcp==1.30.0', result.stdout)


class Cli(unittest.TestCase):
    def setUp(self):
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def test_http_without_token_refuses_to_start(self):
        result = run_python(['-m', 'garage_audio.ops_mcp', '--transport', 'http'],
                            {'GARAGE_OPS_MCP_STATE_DIR': str(self.dir / 's')}, module=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('refuses to start without a bearer token', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_http_with_loose_token_file_refuses(self):
        token = fakes.write_private(self.dir / 'token', fakes.TOKEN, mode=0o644)
        result = run_python(['-m', 'garage_audio.ops_mcp', '--transport', 'http', '--check-config'],
                            {'GARAGE_OPS_MCP_TOKEN_FILE': token}, module=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('chmod 600', result.stderr)
        self.assertNotIn(fakes.TOKEN, result.stderr + result.stdout)

    def test_check_config_prints_public_projection(self):
        token = fakes.write_private(self.dir / 'token', fakes.TOKEN)
        result = run_python(['-m', 'garage_audio.ops_mcp', '--transport', 'http', '--check-config',
                             '--config', str(ROOT / 'config/ops-mcp.example.json')],
                            {'GARAGE_OPS_MCP_TOKEN_FILE': token}, module=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        public = json.loads(result.stdout)
        self.assertEqual((public['allow_write'], public['require_approval'], public['limits']['max_boost_db']),
                         (True, False, 0.0))
        self.assertTrue(public['server']['token_file_configured'])
        self.assertNotIn(fakes.TOKEN, result.stdout + result.stderr)

    def test_bad_config_exits_2(self):
        bad = self.dir / 'bad.json'
        bad.write_text(json.dumps({'limits': {'max_boost_db': 12}}))
        result = run_python(['-m', 'garage_audio.ops_mcp', '--check-config', '--config', str(bad)], module=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('loosen the hard limit', result.stderr)


if __name__ == '__main__':
    unittest.main()
