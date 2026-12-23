"""One unified MCP server: the canonical server, its HTTP transport, the remote connector and the ops server
all offer the tools of ``capability_registry`` and act on them directly, inside the fixed safety limits.

The standard library is enough: calls run through the real ``Tools`` and ``Adapter``, the real dashboard
web server and the real ``Application``; only the device worker, Music Assistant and the AI provider are
synthetic. The classes at the end also test the MCP SDK wiring and are skipped when it is not installed.
"""
import asyncio
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parent / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# agent_runtime.py also installs the stand-in for jsonschema when that package is missing.
agent = load('unified_agent_fixtures', 'agent_runtime.py')
fakes = load('unified_ops_fakes', 'fixtures/ops_mcp/fakes.py')

from garage_audio import audio_container, audio_tuning, control_bridge, mcp_server  # noqa: E402
from garage_audio.application import OPERATION_SCHEMAS, SCHEMAS  # noqa: E402
from garage_audio.capability_registry import BOUNDS, READ, REGISTRY  # noqa: E402
from garage_audio.ops_mcp import safety, tools as ops_tools  # noqa: E402
from garage_audio.ops_mcp.errors import ConfigError, OpsError, SafetyError  # noqa: E402
from garage_audio.webserver import Server  # noqa: E402

HAVE_SDK = all(importlib.util.find_spec(m) for m in ('mcp', 'starlette', 'httpx'))
TOKEN = 'synthetic-mcp-token-0123456789-abcdefghij'
RESOURCE = 'https://connector.example/mcp'
CUT = [{'freq': 60, 'q': 4, 'gain': -5}]


class Worker(agent.Worker):
    """Adds the direct measurement start to the synthetic worker."""
    program = None

    def __call__(self, operation, arguments=None):
        if operation == 'audio.measure.start_direct':
            self.calls.append(operation)
            self.program = arguments['program']
            return {'run_id': 'c' * 32}
        return super().__call__(operation, arguments)


class Recorder:
    """A dashboard that accepts everything and remembers what it was asked."""

    def __init__(self, **answers):
        self.calls, self.answers = [], answers

    def __call__(self, operation, args):
        self.calls.append((operation, args))
        return self.answers.get(operation, {'ok': True, 'result': {'operation': operation}, 'error': None})

    call = __call__      # the remote connector takes an object with .call


class Stack(agent.Case):
    """MCP tools -> loopback HTTP with login -> dashboard web server -> application."""

    def setUp(self):
        super().setUp()
        self.worker = Worker()
        patcher = patch.object(agent.audio_public, 'request', self.worker)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = Server(('127.0.0.1', 0), self.app, agent.WEB_TOKEN, ROOT / 'web')
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        token = Path(self.temp.name) / 'dashboard-token'
        token.write_text(agent.WEB_TOKEN)
        token.chmod(0o600)
        os.environ.update(GARAGE_APP_URL=f'http://127.0.0.1:{self.server.server_address[1]}',
                          GARAGE_APP_TOKEN_FILE=str(token))
        self.tools = mcp_server.Tools()

    def result(self, name, args=None):
        envelope = self.tools.call(name, args)
        self.assertTrue(envelope['ok'], envelope)
        return envelope['result']

    def refusal(self, name, args=None):
        envelope = self.tools.call(name, args)
        self.assertFalse(envelope['ok'], envelope)
        return envelope['error']


# ---- the tool list -------------------------------------------------------------------------
class Listing(unittest.TestCase):
    def test_the_registry_is_the_tool_list(self):
        listed = mcp_server.Tools(Recorder(), legacy=False).list()
        self.assertEqual(listed, REGISTRY.mcp_tools())
        self.assertEqual([t['name'] for t in listed], [s.name for s in REGISTRY])
        for tool in listed:
            self.assertEqual(tool['inputSchema'], REGISTRY.get(tool['name']).input_schema)
        self.assertIn('agent_ask', [t['name'] for t in listed])

    def test_legacy_names_follow_and_are_marked(self):
        listed = mcp_server.Tools(Recorder()).list()
        primary, legacy = listed[:len(REGISTRY.names())], listed[len(REGISTRY.names()):]
        self.assertEqual(primary, REGISTRY.mcp_tools())
        self.assertEqual({t['name'] for t in legacy}, set(mcp_server.LEGACY_TOOLS))
        self.assertEqual(len({t['name'] for t in listed}), len(listed))
        for tool in legacy:
            self.assertTrue(tool['description'].startswith('Legacy'), tool['name'])
            self.assertIs(tool['_meta']['legacy'], True)
            if tool['_meta']['use_instead']:
                self.assertIn(tool['_meta']['use_instead'], REGISTRY.names())
        for tool in primary:
            self.assertNotIn('legacy', tool['_meta'])

    def test_text_states_direct_control_and_the_limits(self):
        for text in ('Changes apply directly', 'no approval', 'cut-only', 'limiter is always on', '-12 dBFS',
                     'after 4 hours', 'agent_ask'):
            self.assertIn(text, mcp_server.INSTRUCTIONS)
        everything = json.dumps([mcp_server.INSTRUCTIONS, mcp_server.Tools(Recorder()).list()]).lower()
        for stale in ('no embedded inference', 'never start sound', 'cannot start sound', 'sudo'):
            self.assertNotIn(stale, everything)


# ---- names of earlier servers --------------------------------------------------------------
class Compatibility(unittest.TestCase):
    def setUp(self):
        self.dashboard = Recorder()
        self.tools = mcp_server.Tools(self.dashboard)

    def test_registry_aliases_run_the_registry_tool(self):
        for alias, name in (('diagnose', 'health_check'), ('dsp_get_config', 'dsp_status'),
                            ('measure_abort', 'measurement_abort')):
            self.assertTrue(self.tools.call(alias, {})['ok'])
            self.assertEqual(self.dashboard.calls[-1], (name, {}))
        self.tools.call('ma_search', {'query': 'x'})
        self.assertEqual(self.dashboard.calls[-1][0], 'playback_search')

    def test_every_legacy_name_dispatches(self):
        for name, tool in mcp_server.LEGACY_TOOLS.items():
            with self.subTest(tool=name):
                if name == 'garage_operation':
                    self.tools.call(name, {'operation': 'rooms.list', 'args': {}})
                    self.assertEqual(self.dashboard.calls[-1], ('rooms.list', {}))
                    continue
                self.assertIn(tool.operation, OPERATION_SCHEMAS)
                before = len(self.dashboard.calls)
                envelope = self.tools.call(name, {})
                # An alias of a registry tool is checked here; the others by the application.
                if len(self.dashboard.calls) == before:
                    self.assertEqual(envelope['error']['code'], 'invalid_arguments')
                    self.assertIn(name, {a for s in REGISTRY for a in s.aliases})

    def test_garage_operation_needs_its_two_arguments(self):
        for args in ({}, {'operation': 'status'}, {'operation': 'status', 'args': [], },
                     {'operation': 'status', 'args': {}, 'x': 1}, {'operation': 3, 'args': {}}):
            self.assertEqual(self.tools.call('garage_operation', args)['error']['code'], 'invalid_arguments')
        self.assertEqual(self.dashboard.calls, [])

    def test_names_with_two_meanings(self):
        self.tools.call('playback_play', {})
        self.tools.call('playback_play', {'player_id': 'garage'})
        self.assertEqual(self.dashboard.calls, [('playback_play', {}), ('playback.play', {'player_id': 'garage'})])
        missing = mcp_server.failure('not_found', 'No such session')
        for job_ok in (True, False):
            job = {'ok': True, 'result': {'id': 'j'}, 'error': None} if job_ok else mcp_server.failure('no_job', 'x')
            tools = mcp_server.Tools(Recorder(measurement_read=missing, **{'jobs.get': job}))
            self.assertEqual(tools.call('measurement_read', {'id': 'a' * 32}), job if job_ok else missing)

    def test_unknown_tools_and_bad_arguments_never_leave(self):
        for name, args, code in (('shell', {}, 'unknown_tool'), ('__class__', {}, 'unknown_tool'),
                                 ('audio_volume_set', {'level': 101}, 'out_of_range'),
                                 ('audio_volume_set', {'level': '20'}, 'invalid_arguments'),
                                 ('playback_stop', {'force': True}, 'invalid_arguments'),
                                 ('playback_stop', [], 'invalid_arguments')):
            with self.subTest(tool=name, args=args):
                self.assertEqual(self.tools.call(name, args)['error']['code'], code)
        self.assertEqual(self.dashboard.calls, [])


# ---- direct control through the whole stack ------------------------------------------------
class DirectControl(Stack):
    def test_status_and_stop(self):
        self.assertEqual(self.result('system_status')['deployment_mode'], 'docker')
        self.assertEqual(self.result('dsp_status')['limits']['eq_gain_db'][1], 0)
        self.assertTrue(self.result('playback_stop')['stopped'])
        self.assertIn('audio.stop', self.worker.calls)

    def test_changes_apply_without_any_approval(self):
        self.result('dsp_eq_set', {'channel': 'mains', 'filters': CUT})
        self.assertIn('audio.config.apply_direct', self.worker.calls)
        self.assertNotIn('audio.config.apply', self.worker.calls)      # the operation with an approval
        for channel in ('left', 'right'):
            self.assertEqual(self.worker.configuration['correction'][channel], CUT)

    def test_measurement_starts_directly_at_or_below_the_ceiling(self):
        self.result('measurement_start', {'channel': 'left', 'level_dbfs': -12})
        self.assertEqual(self.worker.program[0]['level_dbfs'], -12)
        self.worker.calls.clear()
        self.assertEqual(self.refusal('measurement_start', {'channel': 'left', 'level_dbfs': -11.9})['code'],
                         'out_of_range')
        self.assertEqual(self.worker.calls, [])

    def test_volume_reaches_music_assistant(self):
        level = {'value': 10}

        def command(_ctx, args):
            level['value'] = args['level']
            return {}
        player = {'player_id': 'garage', 'volume_level': 33, 'volume_muted': False}
        with patch.object(control_bridge.ControlBridge, '_ma', return_value=type('C', (), {'player': 'garage'})()), \
                patch.object(control_bridge.ControlBridge, '_player', return_value=player), \
                patch.object(control_bridge.music, 'set_volume', command):
            result = self.result('audio_volume_set', {'level': 33})
        self.assertEqual((level['value'], result['requested'], result['readback']['level']), (33, 33, 33))
        self.assertEqual(self.refusal('audio_volume_set', {'level': 33})['code'], 'ma_not_configured')

    def test_boost_is_refused_and_nothing_changes(self):
        before = json.dumps(self.worker.configuration)
        for filters in ([{'freq': 60, 'q': 4, 'gain': .5}], CUT * 7, [{'freq': 60, 'q': 99, 'gain': -1}]):
            self.refusal('dsp_eq_set', {'channel': 'left', 'filters': filters})
        self.refusal('dsp_filters_apply', {'sub': [{'freq': 60, 'q': 4, 'gain': 3}]})
        self.refusal('audio_sub_trim_set', {'trim_db': 1})
        self.assertEqual((json.dumps(self.worker.configuration), self.worker.calls), (before, []))

    def test_shelves_reach_the_worker_and_bad_ones_do_not(self):
        shelf = {'type': 'Highshelf', 'freq': 8000, 'q': .7, 'gain': -3}
        self.result('dsp_eq_set', {'channel': 'mains', 'filters': [shelf]})
        correction = self.result('dsp_status')['configuration']['correction']
        self.assertEqual((correction['left'], correction['right']), ([shelf], [shelf]))
        before = json.dumps(self.worker.configuration)
        self.worker.calls.clear()
        peak = {'freq': 8000, 'q': 1.0, 'gain': -2}
        for code, filters in (('out_of_range', [dict(shelf, gain=1)]), ('invalid_arguments', [dict(shelf, type='Notch')]),
                              ('outside_safe_limits', [dict(peak, type='Peaking')]), ('outside_safe_limits', [peak]),
                              ('outside_safe_limits', [shelf, shelf]), ('outside_safe_limits', [dict(shelf, q=.9)])):
            with self.subTest(filters=filters):
                self.assertEqual(self.refusal('dsp_eq_set', {'channel': 'left', 'filters': filters})['code'], code)
                self.assertEqual(self.refusal('dsp_filters_apply', {'left': filters})['code'], code)
        self.assertEqual(json.dumps(self.worker.configuration), before)
        self.assertEqual(set(self.worker.calls), {'audio.config.get'})

    def test_agent_ask_runs_the_on_platform_agent(self):
        self.provider(agent.claude('', [('t1', 'dsp_eq_set', {'channel': 'left', 'filters': CUT})]),
                      agent.claude('Done.'))
        answer = self.result('agent_ask', {'message': 'Cut 60 Hz on the left'})
        self.assertEqual((answer['reply'], [c['name'] for c in answer['tool_calls']]), ('Done.', ['dsp_eq_set']))
        self.assertEqual(self.worker.configuration['correction']['left'], CUT)

    def test_unconfigured_agent_says_what_to_set(self):
        error = self.refusal('agent_ask', {'message': 'Hi'})
        self.assertEqual(error['code'], 'agent_not_configured')
        self.assertTrue(error['requirements'])

    def test_stop_does_not_wait_for_a_running_agent(self):
        reached, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow(handler):
            reached.set()
            release.wait(20)
            handler.answer(*agent.claude('Late.'))
        self.provider(slow)
        answers = []
        asking = threading.Thread(target=lambda: answers.append(self.tools.call('agent_ask', {'message': 'Hi'})))
        asking.start()
        self.assertTrue(reached.wait(10))
        self.assertTrue(self.result('playback_stop')['stopped'])
        self.assertTrue(asking.is_alive())
        release.set()
        asking.join(10)
        self.assertEqual(answers[0]['result']['reply'], 'Late.')

    def test_an_ended_dashboard_session_is_renewed(self):
        self.result('room_list')
        self.server.sessions.clear()
        self.assertEqual(self.result('room_list'), [])

    def test_an_unreachable_dashboard_is_an_error_without_details(self):
        os.environ['GARAGE_APP_TOKEN_FILE'] = '/nonexistent/private-path'
        error = mcp_server.Tools().call('system_status', {})['error']
        self.assertEqual(error['code'], 'application_unavailable')
        self.assertNotIn('private-path', json.dumps(error))
        for url in ('http://192.0.2.1:8098', 'https://127.0.0.1:8098', 'http://127.0.0.1:8098/x'):
            os.environ['GARAGE_APP_URL'] = url
            error = mcp_server.Tools().call('system_status', {})['error']
            self.assertEqual(error['code'], 'invalid_service_configuration')


class Limits(unittest.TestCase):
    def test_fixed_limits(self):
        self.assertEqual(audio_container.MAX_PLAY, 4 * 3600)
        self.assertEqual(audio_tuning.MEASUREMENT_HARD_CAP_DBFS, -12.0)
        self.assertEqual((BOUNDS['measurement_dbfs'][1], BOUNDS['eq_gain_db'][1]), (-12.0, 0))
        self.assertEqual(safety.MEASURE_HARD['sweep_level_max_dbfs'], -12.0)

    def test_no_tool_offers_to_lift_a_limit(self):
        for spec in REGISTRY:
            words = ' '.join(spec.input_schema['properties']).lower()
            for word in ('limiter', 'play_cap', 'max_play', 'deadline', 'override', 'approv', 'confirm', 'sudo'):
                self.assertNotIn(word, words, spec.name)
        self.assertFalse({o for o in SCHEMAS if 'limiter' in o or 'play_cap' in o})


# ---- the ops server ------------------------------------------------------------------------
class Ops(unittest.TestCase):
    def test_a_change_applies_without_a_human_record(self):
        h = fakes.Harness(self)
        self.assertEqual(list(h.approvals_dir.iterdir()), [])
        self.assertFalse(h.config.require_approval)
        ops_tools.call(h.ctx, 'dsp_update_peq', {'filter': 'peq_left_1', 'gain': -4})
        self.assertEqual(h.camilla.config['filters']['peq_left_1']['parameters']['gain'], -4)

    def test_unsafe_values_stay_refused(self):
        h = fakes.Harness(self)
        before = json.dumps(h.camilla.config)
        for name, args in (('dsp_update_peq', {'filter': 'peq_left_1', 'gain': .5}),
                           ('dsp_set_main_volume', {'volume_db': 0}),
                           ('dsp_set_channel_gain', {'channel': 'sub', 'gain_db': 1}),
                           ('dsp_set_channel_delay', {'channel': 'sub', 'delay_ms': 500})):
            with self.subTest(tool=name), self.assertRaises(SafetyError):
                ops_tools.call(h.ctx, name, args)
        self.assertEqual(json.dumps(h.camilla.config), before)
        for limits in ({'max_boost_db': 12}, {'volume_ceiling_db': 1}):
            with self.assertRaises(ConfigError):
                fakes.Harness(self, {'limits': limits})
        with self.assertRaises(ConfigError):
            fakes.Harness(self, {'measurement': {'limits': {'sweep_level_max_dbfs': -11}}})

    def test_the_operator_can_tighten(self):
        with self.assertRaises(OpsError) as caught:
            ops_tools.call(fakes.Harness(self, approvals=()).ctx, 'dsp_update_peq',
                           {'filter': 'peq_left_1', 'gain': -4})
        self.assertEqual(caught.exception.code, 'approval_required')
        with self.assertRaises(OpsError) as caught:
            ops_tools.call(fakes.Harness(self, fakes.READ_ONLY).ctx, 'recover_audio_stack', {'action': 'restart'})
        self.assertEqual(caught.exception.code, 'write_disabled')

    def test_agent_ask_goes_to_the_dashboard(self):
        worker = fakes.FakeWorker()
        h = fakes.Harness(self, worker=worker)
        self.assertEqual(ops_tools.call(h.ctx, 'agent_ask', {'message': 'Hi'})['reply'], 'Done.')
        self.assertEqual(worker.asked, [{'message': 'Hi'}])


# ---- command line --------------------------------------------------------------------------
class CommandLine(unittest.TestCase):
    def test_stdio_is_the_default_and_the_wrapper_uses_it(self):
        args = mcp_server.parse_args([], {})
        self.assertEqual((args.transport, args.host, args.port), ('stdio', '127.0.0.1', 8770))
        self.assertIn('python -m garage_audio.mcp_server', (ROOT / 'scripts/dashboard-mcp').read_text())
        args = mcp_server.parse_args(['--transport', 'http', '--port', '9000'], {'GARAGE_MCP_TOKEN_FILE': '/t'})
        self.assertEqual((args.transport, args.port, args.token_file), ('http', 9000, '/t'))

    def test_http_refuses_to_start_without_a_good_token(self):
        for token in (None, ''):
            with self.assertRaises(ConfigError):
                mcp_server.build_http_app(token)
        environment = {k: v for k, v in os.environ.items() if not k.startswith('GARAGE_')}
        for extra in ({}, {'GARAGE_MCP_TOKEN': 'short'}):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.mcp_server', '--transport', 'http'],
                                  cwd=ROOT, env={**environment, **extra, 'PYTHONPATH': str(ROOT)},
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertNotIn('Traceback', done.stderr)
            self.assertNotIn('short\n', done.stderr)


# ---- MCP SDK wiring ------------------------------------------------------------------------
def rpc(method, params=None):
    return {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}


def exchange(app, requests):
    """Send (headers, body) requests to an ASGI app in memory; returns (status, JSON or None) pairs."""
    import httpx

    async def run():
        out = []
        async with app_lifespan(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8770') as client:
                for headers, body in requests:
                    answer = await client.post('/mcp', json=body, headers={
                        'Accept': 'application/json, text/event-stream', **headers})
                    kind = answer.headers.get('content-type', '')
                    out.append((answer.status_code, answer.json() if kind.startswith('application/json') else None))
        return out
    return asyncio.run(run())


class app_lifespan:
    """The ASGI lifespan protocol, which starts the SDK's session manager."""

    def __init__(self, app):
        self.app = app

    async def __aenter__(self):
        self.inbox, self.outbox = asyncio.Queue(), asyncio.Queue()
        self.task = asyncio.create_task(self.app({'type': 'lifespan', 'asgi': {'version': '3.0'}},
                                                 self.inbox.get, self.outbox.put))
        await self.inbox.put({'type': 'lifespan.startup'})
        started = await asyncio.wait_for(self.outbox.get(), 10)
        assert started['type'] == 'lifespan.startup.complete', started

    async def __aexit__(self, *_):
        await self.inbox.put({'type': 'lifespan.shutdown'})
        await asyncio.wait_for(self.task, 10)


@unittest.skipUnless(HAVE_SDK, 'the pinned MCP SDK is not installed')
class FastMCPWiring(unittest.TestCase):
    def setUp(self):
        self.dashboard = Recorder()
        self.auth = {'Authorization': f'Bearer {TOKEN}'}

    def app(self, **options):
        return mcp_server.build_http_app(TOKEN, mcp_server.Tools(self.dashboard, **options))

    def test_the_sdk_lists_the_registry_unchanged(self):
        server = mcp_server.build_server(mcp_server.Tools(self.dashboard, legacy=False))
        listed = asyncio.run(server.list_tools())
        self.assertEqual([t.model_dump(mode='json', by_alias=True, exclude_none=True) for t in listed],
                         REGISTRY.mcp_tools())
        self.assertEqual({str(r.uri) for r in asyncio.run(server.list_resources())}, {
            'garage://status', 'garage://capabilities', 'garage://measurement-jobs', 'garage://rooms',
            'garage://listening-profiles'})

    def test_http_needs_the_bearer_token(self):
        bodies = [(headers, rpc('tools/list')) for headers in (
            {}, {'Authorization': 'Bearer ' + 'x' * 40}, {'Authorization': f'Basic {TOKEN}'},
            {'Authorization': f'Bearer {TOKEN}x'})]
        self.assertEqual({status for status, _ in exchange(self.app(), bodies)}, {401})
        self.assertEqual(self.dashboard.calls, [])

    def test_http_round_trip(self):
        call = ('audio_volume_set', {'level': 20})
        (listed, tools), (called, answer), (_, refused), (foreign, _) = exchange(self.app(legacy=False), [
            (self.auth, rpc('tools/list')),
            (self.auth, rpc('tools/call', {'name': call[0], 'arguments': call[1]})),
            (self.auth, rpc('tools/call', {'name': 'dsp_eq_set', 'arguments': {
                'channel': 'left', 'filters': [{'freq': 60, 'q': 4, 'gain': 6}]}})),
            ({**self.auth, 'Host': 'evil.example'}, rpc('tools/list'))])
        self.assertEqual((listed, called), (200, 200))
        self.assertEqual(tools['result']['tools'], REGISTRY.mcp_tools())
        self.assertFalse(answer['result']['isError'])
        self.assertEqual(self.dashboard.calls, [call])
        self.assertTrue(refused['result']['isError'])
        self.assertEqual(refused['result']['structuredContent']['error']['code'], 'out_of_range')
        self.assertEqual(foreign, 421)


@unittest.skipUnless(HAVE_SDK, 'the pinned MCP SDK is not installed')
class Remote(unittest.TestCase):
    CONTROL = ['garage:read', 'garage:control']

    def ask(self, scopes, *bodies, **options):
        from garage_audio import remote_mcp
        self.dashboard = Recorder()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        token, now, grants = secrets.token_urlsafe(32), int(time.time()), Path(temp.name) / 'grants.json'
        grants.write_text(json.dumps({'version': 1, 'grants': [{
            'sha256': hashlib.sha256(token.encode()).hexdigest(), 'client_id': 'synthetic', 'audience': RESOURCE,
            'scopes': scopes, 'not_before': now - 1, 'expires_at': now + 300, 'revoked': False}]}))
        grants.chmod(0o600)
        app = remote_mcp.create_app(audience=RESOURCE, grant_file=str(grants), source_revision='a' * 40,
                                    upstream=self.dashboard, **options)
        headers = {'Host': 'connector.example', 'Authorization': f'Bearer {token}'}
        return [answer['result'] for status, answer in exchange(app, [(headers, b) for b in bodies])
                if self.assertEqual(status, 200) is None]

    STOP = rpc('tools/call', {'name': 'playback_stop', 'arguments': {}})

    def test_control_scope_has_every_registry_tool(self):
        listed, stopped = self.ask(self.CONTROL, rpc('tools/list'), self.STOP)
        by_name = {t['name']: t for t in listed['tools']}
        self.assertEqual([by_name[s.name] for s in REGISTRY], REGISTRY.mcp_tools())
        self.assertFalse(stopped['isError'])
        self.assertEqual(self.dashboard.calls, [('playback_stop', {})])

    def test_read_only_mode_and_read_scope_offer_reads_only(self):
        reads = {s.name for s in REGISTRY if s.access_level == READ}
        for scopes, options in ((self.CONTROL, {'read_only': True}), (['garage:read'], {})):
            with self.subTest(scopes=scopes, **options):
                listed, stopped, asked, read = self.ask(
                    scopes, rpc('tools/list'), self.STOP,
                    rpc('tools/call', {'name': 'agent_ask', 'arguments': {'message': 'Stop'}}),
                    rpc('tools/call', {'name': 'dsp_status', 'arguments': {}}), **options)
                names = {t['name'] for t in listed['tools']}
                self.assertEqual(names & set(REGISTRY.names()), reads)
                for refused in (stopped, asked):
                    self.assertEqual(refused['structuredContent']['error']['code'], 'read_only_operation_denied')
                self.assertFalse(read['isError'])
                self.assertEqual(self.dashboard.calls, [('dsp_status', {})])


if __name__ == '__main__':
    logging.disable(logging.WARNING)       # one line per request from the SDK and the audit log
    unittest.main()
