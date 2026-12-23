"""Ops MCP health tools over synthetic owner receipts and fake clients (no systemd/Docker/network)."""
import importlib.util
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from garage_audio.ops_mcp import clients, health, tools
from garage_audio.ops_mcp.errors import OpsError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)


class Status(unittest.TestCase):
    def test_overall_status_ready(self):
        h = fakes.Harness(self)
        h.recovery_state('ready', generation='g1', retries=0)
        status = tools.call(h.ctx, 'get_status', {})
        self.assertEqual(status['recovery']['state'], 'ready')
        self.assertEqual(status['owner_unit']['ActiveState'], 'active')
        self.assertEqual(len(status['containers']['containers']), 2)
        self.assertTrue(status['music_assistant']['reachable'])
        self.assertEqual(status['camilladsp']['processing_state'], 'Running')
        self.assertTrue(status['write_enabled'])
        diagnosis = tools.call(h.ctx, 'diagnose', {})
        self.assertTrue(diagnosis['healthy'])
        self.assertIn('No fault detected', ' '.join(diagnosis['next_steps']))

    def test_missing_status_root_is_reported_not_raised(self):
        h = fakes.Harness(self, {'supervisor': {'status_root': str(Path('/nonexistent/ops-mcp-test'))}})
        self.assertEqual(tools.call(h.ctx, 'get_supervisor_state', {})['recovery']['state'], 'unavailable')

    def test_unit_name_substituted_in_guidance(self):
        h = fakes.Harness(self, {'supervisor': {'unit': 'site-owner.service'}})
        h.recovery_state('exhausted', retries=3)
        report = health.recovery_status(h.ctx)
        self.assertIn('site-owner.service', report['restart_guidance'])
        self.assertNotIn('garage-audio-network.service', report['restart_guidance'])

    def test_diagnose_degraded(self):
        system = fakes.FakeSystem(active='failed', sub='failed')
        system.container_list = [{'name': 'ma', 'running': False, 'status': 'exited', 'oom_killed': True},
                                 {'name': 'connect', 'running': True, 'health': 'unhealthy'}]
        h = fakes.Harness(self, system=system, ma=fakes.FakeMA(reachable=False),
                          camilla=fakes.FakeCamilla(reachable=False))
        h.recovery_state('backoff', retries=1, delay=30)
        result = tools.call(h.ctx, 'diagnose', {})
        self.assertFalse(result['healthy'])
        text = result['summary']
        for needle in ("'backoff'", 'not running', 'ma', 'Unhealthy containers: connect', 'killed for memory',
                       'Music Assistant is not reachable', 'private by design', 'owner exited during a retry wait'):
            self.assertIn(needle, text)
        self.assertIn('Investigate host memory pressure before restarting anything.', result['next_steps'])

    def test_diagnose_waiting_for_dhcp(self):
        h = fakes.Harness(self)
        h.recovery_state('waiting_for_dhcp', outage_attempts=3, delay=120)
        result = tools.call(h.ctx, 'diagnose', {})
        self.assertFalse(result['healthy'])
        self.assertIn("'waiting_for_dhcp'", result['summary'])
        self.assertIn('waiting for a DHCP lease (router/DHCP outage)', result['summary'])
        step = 'Check the router/DHCP server and the carrier link; do not restart the owner.'
        self.assertIn(step, result['next_steps'])
        for active in ('inactive', 'failed'):
            with self.subTest(active=active):
                h = fakes.Harness(self, system=fakes.FakeSystem(active=active))
                h.recovery_state('waiting_for_dhcp', outage_attempts=3, delay=120)
                result = tools.call(h.ctx, 'diagnose', {})
                self.assertIn('owner exited while waiting for DHCP. Treat as stopped', result['summary'])
                self.assertNotIn('keeps retrying by itself', result['summary'])
                self.assertNotIn(step, result['next_steps'])

    def test_worker_mode_is_healthy_without_camilladsp_and_says_why(self):
        """Step 6: the DSP websocket is private to the worker; an unreachable DSP is not a fault there."""
        worker = fakes.FakeWorker()
        h = fakes.Harness(self, camilla=fakes.FakeCamilla(reachable=False), worker=worker)
        h.recovery_state('ready', generation='g1', retries=0)
        status = tools.call(h.ctx, 'get_status', {})
        self.assertEqual(status['mode'], 'worker')
        self.assertEqual(status['camilladsp']['dsp_evidence'], 'private_by_design')
        self.assertTrue(status['worker']['reachable'])
        self.assertEqual(h.camilla.events, [])                     # never probed
        diagnosis = tools.call(h.ctx, 'diagnose', {})
        self.assertTrue(diagnosis['healthy'], diagnosis['summary'])
        self.assertEqual(diagnosis['dsp_evidence'], 'private_by_design')
        self.assertIn('device worker answers', diagnosis['summary'])
        worker.reachable = False
        diagnosis = tools.call(h.ctx, 'diagnose', {})
        self.assertFalse(diagnosis['healthy'])
        self.assertIn('did not answer', diagnosis['summary'])
        self.assertTrue(any('worker.url' in step for step in diagnosis['next_steps']))
        self.assertNotIn('dsp_evidence', tools.call(fakes.Harness(self).ctx, 'diagnose', {}))

    def test_heartbeat_reads_newest_receipt(self):
        h = fakes.Harness(self)
        h.recovery_state('ready', generation='g1')
        beat = health.heartbeat(h.ctx)
        self.assertEqual(beat['state'], 'ready')
        self.assertIn('tolerance', beat)

    def test_probe_errors_are_structured(self):
        class Broken(fakes.FakeSystem):
            def unit_state(self, unit=None):
                raise OpsError('unit_state_unavailable', 'the service manager did not report the unit state')

            def containers(self):
                raise OpsError('docker_unavailable', 'docker ps failed')
        h = fakes.Harness(self, system=Broken())
        status = tools.call(h.ctx, 'get_status', {})
        self.assertEqual(status['owner_unit']['error']['code'], 'unit_state_unavailable')
        self.assertIsNone(status['containers']['containers'])
        self.assertIn('could not be read', tools.call(h.ctx, 'diagnose', {})['summary'])


class ProbeFailures(unittest.TestCase):
    """One failing probe is reported in its own place; get_status and diagnose still answer."""
    SECRET = 'secret-exc-detail'

    def raising(self, kind):
        def probe(*_args, **_kwargs):
            raise kind(self.SECRET)
        return probe

    def harness(self, **kwargs):
        h = fakes.Harness(self, **kwargs)
        h.recovery_state('ready', generation='g1', retries=0)
        return h

    def results(self, h, logged=True):
        """(status, diagnosis); checks that neither leaks the exception text and that the log has it."""
        if logged:
            with self.assertLogs('garage_audio.ops_mcp', 'ERROR') as log:
                status, diagnosis = tools.call(h.ctx, 'get_status', {}), tools.call(h.ctx, 'diagnose', {})
            self.assertEqual(len(log.records), 2)
            self.assertTrue(all(self.SECRET in entry for entry in log.output))
        else:
            with self.assertNoLogs('garage_audio.ops_mcp', 'ERROR'):
                status, diagnosis = tools.call(h.ctx, 'get_status', {}), tools.call(h.ctx, 'diagnose', {})
        for result in (status, diagnosis):
            self.assertNotIn(self.SECRET, json.dumps(result))
        self.assertIs(diagnosis['healthy'], False)
        return status, diagnosis

    def assert_probe_failed(self, error, kind):
        self.assertEqual(error, {'code': 'probe_failed', 'message':
                                 f'the probe failed unexpectedly ({kind.__name__}); see the server log'})

    def test_containers_raise(self):
        for kind in (ValueError, AttributeError):
            with self.subTest(kind=kind.__name__):
                h = self.harness()
                h.system.containers = self.raising(kind)
                status, diagnosis = self.results(h)
                for report in (status, diagnosis['evidence']):
                    self.assertIsNone(report['containers']['containers'])
                    self.assert_probe_failed(report['containers']['error'], kind)
                self.assertEqual(status['owner_unit']['ActiveState'], 'active')      # the others still answer
                self.assertTrue(status['music_assistant']['reachable'])
                self.assertIn(f'Container states could not be read (the probe failed unexpectedly ({kind.__name__})',
                              diagnosis['summary'])

    def test_unit_state_raises(self):
        h = self.harness()
        h.system.unit_state = self.raising(RuntimeError)
        status, diagnosis = self.results(h)
        for report in (status, diagnosis['evidence']):
            self.assert_probe_failed(report['owner_unit']['error'], RuntimeError)
        self.assertIn('could not be read (the probe failed unexpectedly (RuntimeError)', diagnosis['summary'])

    def test_recovery_still_stops_on_an_unexpected_unit_error(self):
        h = self.harness()
        h.system.unit_state = self.raising(RuntimeError)
        with self.assertLogs('garage_audio.ops_mcp', 'ERROR'), self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'recover_audio_stack', {})
        self.assertEqual(caught.exception.code, 'internal')
        self.assertEqual(h.system.actions, [])

    def test_reachability_probes_raise(self):
        for key, client, method in (('music_assistant', 'ma', 'info'), ('camilladsp', 'camilla', 'get_state'),
                                    ('worker', 'worker', 'call')):
            with self.subTest(key=key):
                h = self.harness(**({'worker': fakes.FakeWorker()} if key == 'worker' else {}))
                setattr(getattr(h.ctx.clients, client), method, self.raising(KeyError))
                status, diagnosis = self.results(h)
                for report in (status, diagnosis['evidence']):
                    self.assertIs(report[key]['reachable'], False)
                    self.assert_probe_failed(report[key]['error'], KeyError)

    def test_worker_returns_none(self):
        worker = fakes.FakeWorker()
        worker.call = lambda *_args, **_kwargs: None
        status, diagnosis = self.results(self.harness(worker=worker), logged=False)
        self.assertEqual(status['worker'], {'reachable': False, 'status': None, 'error': None})
        self.assertIn('did not answer through the dashboard (no details)', diagnosis['summary'])

    def test_other_probes_return_none(self):
        h = self.harness()
        h.camilla.get_state = h.system.containers = h.system.unit_state = h.ctx.clients.ma.info = lambda: None
        status, diagnosis = self.results(h, logged=False)
        self.assertEqual((status['camilladsp']['reachable'], status['camilladsp']['error']), (False, None))
        for needle in ('CamillaDSP websocket is not reachable (no details)', 'Container states could not be read (no '
                       'details)', 'Music Assistant is not reachable (no details)', 'service could not be read (no details)'):
            self.assertIn(needle, diagnosis['summary'])

    def test_camilla_state_none_alone(self):
        h = self.harness()
        h.camilla.get_state = lambda: None
        _status, diagnosis = self.results(h, logged=False)
        self.assertIn('CamillaDSP websocket is not reachable (no details)', diagnosis['summary'])

    def test_nameless_and_malformed_containers(self):
        h = self.harness()
        h.system.container_list = ['not-a-dict', None, {'running': False, 'oom_killed': True},
                                   {'name': '', 'running': True, 'health': 'unhealthy'}, {'name': 'ma', 'running': True}]
        _status, diagnosis = self.results(h, logged=False)
        for needle in ('Containers not running: (unnamed).', 'Unhealthy containers: (unnamed).',
                       'Containers killed for memory: (unnamed).'):
            self.assertIn(needle, diagnosis['findings'])

    def test_recovery_status_raises(self):
        h = self.harness()
        with mock.patch.object(health.audio_recovery, 'collect_status', self.raising(ValueError)):
            status, diagnosis = self.results(h)
        for report in (status['recovery'], diagnosis['evidence']['recovery']):
            self.assertEqual(report['state'], 'unavailable')
            self.assertIn('(ValueError)', report['explanation'])
            self.assertIn(report['restart_guidance'], diagnosis['next_steps'])
        self.assertIn("Owner recovery state is 'unavailable'", diagnosis['summary'])


class Evidence(unittest.TestCase):
    """The evidence table of diagnose: healthy only when nothing is a fault and nothing is unverified."""
    NO_FAULT, NO_ACTION = 'No fault detected', 'No action needed.'
    UNCHECKED = 'No fault was found, but these could not be checked:'
    NO_CONTAINER_SOURCE = {'containers': {'label': None, 'names': []}}
    GUARD_TOLERANCE = 'owner unit may use a larger tolerance'

    def diagnose(self, state='ready', overrides=None, unit=None, containers=None, heartbeat_age=None, **kwargs):
        """diagnose over a healthy harness with one piece of evidence replaced; an OpsError is raised by its probe."""
        h = fakes.Harness(self, overrides, **kwargs)
        if state is not None:
            h.recovery_state(state, generation='g1', retries=0)
        for method, value in (('unit_state', unit), ('containers', containers)):
            if value is not None:
                setattr(h.system, method, mock.Mock(**{'side_effect' if isinstance(value, OpsError)
                                                       else 'return_value': value}))
        if heartbeat_age is not None:
            receipt = h.status_root / 'generation-123'
            receipt.mkdir()
            (receipt / 'guard-heartbeat.json').write_text(json.dumps({'time': time.monotonic() - heartbeat_age}))
        return tools.call(h.ctx, 'diagnose', {})

    def assert_not_called_healthy(self, result):
        self.assertIs(result['healthy'], False)
        for text in result['next_steps'] + result['findings']:
            self.assertNotIn(self.NO_FAULT, text)
            self.assertNotIn(self.NO_ACTION, text)

    def test_faults(self):
        def one(**fields):
            return {'containers': [{'name': 'ma', 'status': 'running', 'running': True, 'health': 'healthy'},
                                   {'name': 'connect', 'status': 'running', 'running': True, **fields}]}
        supervisor, logs = 'owned by the supervisor', 'Read the container logs'
        rows = [(f'recovery {state}', {'state': state}, f"owner recovery state is '{state}'", step) for state, step in (
            ('starting', 'Wait.'), ('backoff', 'retries by itself'), ('waiting_for_dhcp', 'DHCP'),
            ('waiting_for_device', 'USB cable'), ('stopped', 'service manager'), ('terminal', 'Do not loop restarts'),
            ('exhausted', 'underlying cause'), ('degraded', 'Inspect the owner log.'),
            ('failed', 'Inspect the owner log.'))]
        rows += [(f'unit {active}', {'system': fakes.FakeSystem(active=active)},
                  f'garage-audio-network.service is {active}', step) for active, step in (
            ('failed', 'why garage-audio-network.service is failed'),
            ('inactive', 'why garage-audio-network.service is inactive'),
            ('activating', 'is changing state'), ('deactivating', 'is changing state'))]
        rows += [
            ('heartbeat, ready', {'heartbeat_age': 500}, 'guard heartbeat is stale', self.GUARD_TOLERANCE),
            ('heartbeat, starting', {'state': 'starting', 'heartbeat_age': 500}, 'guard heartbeat is stale',
             self.GUARD_TOLERANCE),
            ('container exited', one(status='exited', running=False), 'containers not running: connect', supervisor),
            ('container dead', one(status='dead', running=False), 'containers not running: connect', supervisor),
            ('container created', one(status='created', running=False), 'containers not running: connect', supervisor),
            ('container paused', one(status='paused'), 'containers not running: connect', supervisor),
            ('container down, backoff', {'state': 'backoff', **one(running=False)}, 'containers not running: connect',
             supervisor),
            ('container restarting flag', one(restarting=True), 'containers restarting: connect', logs),
            ('container restarting status', one(status='restarting'), 'containers restarting: connect', logs),
            ('container unhealthy', one(health='unhealthy'), 'unhealthy containers: connect', logs),
            ('container out of memory', one(oom_killed=True), 'containers killed for memory: connect',
             'host memory pressure'),
            ('no containers, label', {'containers': [], 'overrides': {'containers': {'label': 'example', 'names': []}}},
             'no stack containers were found', 'containers.label'),
            ('no containers, names', {'containers': [], 'overrides': {'containers': {'label': None, 'names': ['ma']}}},
             'no stack containers were found', 'containers.names'),
            ('music assistant', {'ma': fakes.FakeMA(reachable=False)}, 'Music Assistant is not reachable',
             'music_assistant.url'),
        ]
        for label, kwargs, fault, step in rows:
            with self.subTest(label):
                result = self.diagnose(**kwargs)
                self.assert_not_called_healthy(result)
                self.assertTrue([f for f in result['faults'] if fault in f], result['faults'])
                self.assertTrue([s for s in result['next_steps'] if step in s], result['next_steps'])
                self.assertEqual(result['unverified'], [])
                self.assertNotIn(self.UNCHECKED, ' '.join(result['next_steps']))
                if 'heartbeat_age' in kwargs:
                    self.assertIn(self.GUARD_TOLERANCE, result['summary'])
                if 'containers restarting' in fault:
                    self.assertIn('Containers restarting: connect.', result['findings'])
                    self.assertNotIn('stack containers are running', result['summary'])

    def test_unverified_only(self):
        unit = 'service manager state of garage-audio-network.service'
        refused = OpsError('unavailable', 'synthetic refusal')
        for label, kwargs, item in (
                ('recovery unknown', {'state': None}, 'owner recovery state'),
                ('recovery unavailable', {'overrides': {'supervisor': {'status_root': '/nonexistent/ops-mcp-test'}}},
                 'owner recovery state'),
                ('unit refused', {'unit': refused}, unit),
                ('unit without ActiveState', {'unit': {'unit': 'garage-audio-network.service'}}, unit),
                ('unit with empty ActiveState', {'unit': {'ActiveState': ''}}, unit),
                ('containers refused', {'containers': refused}, 'container states'),
                ('camilladsp', {'camilla': fakes.FakeCamilla(reachable=False)}, 'CamillaDSP state')):
            with self.subTest(label):
                result = self.diagnose(**kwargs)
                self.assert_not_called_healthy(result)
                self.assertEqual((result['faults'], result['unverified']), ([], [item]))
                self.assertIn(f'{self.UNCHECKED} {item}.', result['next_steps'])

    def test_heartbeat_with_an_invalid_tolerance_is_unverified(self):
        tolerance = {**health.audio_recovery.tolerance_report({}), 'effective_seconds': None,
                     'effective_source': 'invalid'}
        with mock.patch.object(health.audio_recovery, 'tolerance_report', return_value=tolerance):
            result = self.diagnose(heartbeat_age=1)
        self.assert_not_called_healthy(result)
        self.assertEqual((result['faults'], result['unverified']), ([], ['guard heartbeat freshness']))
        self.assertNotIn('heartbeat is fresh', result['summary'])

    def test_fault_and_unverified_together(self):
        result = self.diagnose(ma=fakes.FakeMA(reachable=False), containers=OpsError('unavailable', 'synthetic refusal'))
        self.assert_not_called_healthy(result)
        self.assertEqual((result['faults'], result['unverified']),
                         (['Music Assistant is not reachable'], ['container states']))
        self.assertNotIn(self.UNCHECKED, ' '.join(result['next_steps']))

    def test_healthy(self):
        for label, kwargs in (('active', {}), ('reloading', {'system': fakes.FakeSystem(active='reloading')}),
                              ('fresh heartbeat', {'heartbeat_age': 0}),
                              ('no containers and none configured',
                               {'containers': [], 'overrides': self.NO_CONTAINER_SOURCE})):
            with self.subTest(label):
                result = self.diagnose(**kwargs)
                self.assertIs(result['healthy'], True, result['summary'])
                self.assertEqual((result['faults'], result['unverified']), ([], []))
                self.assertEqual(result['next_steps'][0], self.NO_ACTION)
                self.assertIn(self.NO_FAULT, result['next_steps'][-1])
                self.assertEqual('No stack containers were found' in result['summary'], 'containers' in kwargs)

    def assert_healthy(self, result):
        self.assertIs(result['healthy'], True, result['summary'])
        self.assertEqual((result['faults'], result['unverified']), ([], []))
        self.assertIn(self.NO_ACTION, result['next_steps'])
        self.assertIn(self.NO_FAULT, result['next_steps'][-1])

    def assert_unverified(self, result, item):
        self.assert_not_called_healthy(result)
        self.assertEqual((result['faults'], result['unverified']), ([], [item]))
        self.assertIn(f'{self.UNCHECKED} {item}.', result['next_steps'])

    def assert_fault(self, result, fault, step):
        self.assert_not_called_healthy(result)
        self.assertEqual((result['faults'], result['unverified']), ([fault], []))
        self.assertTrue([s for s in result['next_steps'] if step in s], result['next_steps'])
        for text in result['next_steps']:
            self.assertNotRegex(text, r'(?i)\b(re)?start (the|a) \w*\s?container|docker (start|stop|restart)')

    def worker(self, **status):
        """diagnose in worker mode; each keyword replaces an audio.status field, None removes it."""
        worker = fakes.FakeWorker()
        reply = {**worker.call('audio.status', {}), **status}
        worker.call = lambda *_args, **_kwargs: {k: v for k, v in reply.items() if v is not None}
        return self.diagnose(worker=worker)

    def camilla(self, state):
        camilla = fakes.FakeCamilla()
        camilla.get_state = lambda: state
        return self.diagnose(camilla=camilla)

    def test_worker_readiness_good(self):
        for readiness in ('waiting_for_play', 'awaiting_source', 'playing', 'paused', 'measuring'):
            with self.subTest(readiness):
                result = self.worker(readiness=readiness)
                self.assert_healthy(result)
                self.assertNotIn('file mode', result['summary'])

    def test_worker_readiness_bad(self):
        for readiness, needles in (
                ('network_unavailable', ('get_supervisor_state', 'owner restores the network by itself')),
                ('receiver_unavailable', ('check_music_assistant', 'log of the receiver container')),
                ('observation_unavailable', ('again in a few seconds', 'logs')),
                ('standby', ('closed on purpose', 'owner configuration decides that'))):
            for needle in needles:
                with self.subTest(readiness, needle=needle):
                    self.assert_fault(self.worker(readiness=readiness),
                                      f'device worker readiness is {readiness}', needle)

    def test_worker_readiness_missing_or_unknown(self):
        for readiness in (None, '', 'example_new_value', ['playing']):
            with self.subTest(readiness=readiness):
                self.assert_unverified(self.worker(readiness=readiness), 'device worker readiness')

    def test_worker_reply_that_is_not_an_object(self):
        worker = fakes.FakeWorker()
        worker.call = lambda *_args, **_kwargs: ['synthetic']
        self.assert_unverified(self.diagnose(worker=worker), 'device worker readiness')

    def test_worker_unreachable(self):
        worker = fakes.FakeWorker()
        worker.reachable = False
        self.assert_fault(self.diagnose(worker=worker), 'the device worker did not answer', 'worker.url')

    def test_worker_file_mode_is_not_a_fault(self):
        result = self.worker(device_mode='file')
        self.assert_healthy(result)
        self.assertIn('file mode: it makes no sound', result['summary'])
        self.assertTrue([s for s in result['next_steps'] if 'File mode makes no sound' in s], result['next_steps'])

    def test_camilladsp_processing(self):
        for state in ('Running', 'Starting', 'Paused'):
            with self.subTest(state):
                result = self.camilla(state)
                self.assert_healthy(result)
                self.assertNotIn('not processing', ' '.join(result['next_steps']))
                self.assertEqual('input is silent; that is normal when nothing plays' in result['summary'],
                                 state == 'Paused')

    def test_camilladsp_inactive(self):
        self.assert_fault(self.camilla('Inactive'), 'CamillaDSP is not processing (Inactive)',
                          'CamillaDSP is not processing')

    def test_camilladsp_stalled(self):
        result = self.camilla('Stalled')
        self.assert_unverified(result, 'CamillaDSP processing (Stalled)')
        self.assertIn('normal if no source is open, and a fault if music should be playing', result['summary'])

    def test_camilladsp_state_missing_unknown_or_unreachable(self):
        for label, state in (('missing', None), ('empty', ''), ('unknown', 'ExampleNewState')):
            with self.subTest(label):
                self.assert_unverified(self.camilla(state), 'CamillaDSP state')
        with self.subTest('unreachable'):
            result = self.diagnose(camilla=fakes.FakeCamilla(reachable=False))
            self.assert_unverified(result, 'CamillaDSP state')
            self.assertIn('private by design; that alone is not a fault', result['summary'])


class Logs(unittest.TestCase):
    def test_owner_default_and_bounds(self):
        h = fakes.Harness(self, {'logs': {'max_lines': 2}})
        result = tools.call(h.ctx, 'get_recent_logs', {'lines': 50})
        self.assertEqual(result['source'], 'garage-audio-network.service')
        self.assertEqual(result['count'], 2)
        self.assertEqual(h.system.log_calls[-1][2], 2)

    def test_errors_only_and_configured_sources(self):
        h = fakes.Harness(self, {'logs': {'units': ['pipewire.service'], 'containers': ['camilladsp']}})
        self.assertEqual(tools.call(h.ctx, 'get_recent_logs', {'errors_only': True})['lines'],
                         ['2026-11-22T10:00:01 ERROR guard failed'])
        tools.call(h.ctx, 'get_recent_logs', {'source': 'camilladsp', 'since': '10 min ago'})
        self.assertEqual(h.system.log_calls[-1][:2], ('container', 'camilladsp'))
        tools.call(h.ctx, 'get_recent_logs', {'source': 'pipewire.service'})
        self.assertEqual(h.system.log_calls[-1][:2], ('unit', 'pipewire.service'))

    def test_rejects_unconfigured_source_and_bad_since(self):
        h = fakes.Harness(self)
        for args in ({'source': 'sshd.service'}, {'since': '--output=json'}, {'since': 'now; rm'}):
            with self.subTest(args=args), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, 'get_recent_logs', args)
            self.assertEqual(caught.exception.code, 'invalid_argument')
        self.assertEqual(h.system.log_calls, [])


class SystemClientArgv(unittest.TestCase):
    """The real SystemClient only ever runs bounded argv lists; checked with a recording runner."""

    def setUp(self):
        self.calls = []
        self.h = fakes.Harness(self, {'containers': {'names': ['extra']}})

    def runner(self, outputs):
        def run(argv, timeout):
            self.calls.append(argv)
            return outputs.pop(0)
        return run

    def test_unit_state_and_logs(self):
        out = 'ActiveState=active\nSubState=running\nNRestarts=2\nIgnored=x\n'
        client = clients.SystemClient(self.h.config, self.runner([(0, out, ''), (0, 'line token=abc123 ok\n', '')]))
        state = client.unit_state()
        self.assertEqual((state['ActiveState'], state['NRestarts']), ('active', '2'))
        self.assertNotIn('Ignored', state)
        self.assertEqual(self.calls[0][:3], ['systemctl', 'show', 'garage-audio-network.service'])
        self.assertEqual(client.unit_logs('garage-audio-network.service', 5), ['line token=[REDACTED] ok'])
        self.assertEqual(self.calls[1][:3], ['journalctl', '-u', 'garage-audio-network.service'])

    def test_containers_read_only_projection(self):
        inspect = [{'Name': '/ma', 'State': {'Status': 'running', 'Running': True, 'Health': {'Status': 'healthy'}},
                    'Config': {'Labels': {'garage.audio.generation': 'g1', 'com.docker.compose.service': 'ma'},
                               'Env': ['SECRET=1']}, 'RestartCount': 0}]
        client = clients.SystemClient(self.h.config, self.runner([(0, 'abc\n', ''), (1, json.dumps(inspect), 'gone')]))
        found = client.containers()
        self.assertEqual(self.calls[0][:2], ['docker', 'ps'])
        self.assertEqual(self.calls[1][:4], ['docker', 'inspect', '--type', 'container'])
        self.assertNotIn('SECRET', json.dumps(found))
        self.assertEqual(found[0]['generation_label'], 'g1')
        self.assertEqual(found[1], {'name': 'extra', 'status': 'missing', 'running': False})
        for argv in self.calls:
            self.assertFalse({'stop', 'kill', 'rm', 'start', 'restart'} & set(argv))

    def test_unit_action_only_start_restart(self):
        client = clients.SystemClient(self.h.config, self.runner([(0, '', '')]))
        self.assertEqual(client.unit_action('restart')['command'],
                         ['systemctl', 'restart', '--no-block', 'garage-audio-network.service'])
        for action in ('stop', 'kill', 'disable'):
            with self.assertRaises(OpsError):
                client.unit_action(action)
        self.assertEqual(len(self.calls), 1)

    def test_run_argv_never_uses_a_shell(self):
        code, out, _err = clients.run_argv(['printf', '%s', '$HOME;echo'], 5)
        self.assertEqual((code, out), (0, '$HOME;echo'))
        with self.assertRaises(OpsError) as caught:
            clients.run_argv(['/nonexistent/ops-mcp-binary'], 5)
        self.assertEqual(caught.exception.code, 'command_missing')


class Redaction(unittest.TestCase):
    def test_redacts_credentials(self):
        lines = clients.redact('Authorization: Bearer abcdefghijklmnop\napi_key=hunter2hunter2 next\n'
                               'jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVl\n'
                               'hex 0123456789abcdef0123456789abcdef\x1b[31m\n' + 'x' * 600)
        text = '\n'.join(lines)
        for secret in ('abcdefghijklmnop', 'hunter2', 'eyJhbGci', '0123456789abcdef0123456789abcdef', '\x1b'):
            self.assertNotIn(secret, text)
        self.assertLessEqual(len(lines[-1]), 401)


if __name__ == '__main__':
    unittest.main()
