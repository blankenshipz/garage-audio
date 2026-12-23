"""Ops MCP on the worker path: direct changes, and the optional real human approval.

Synthetic only: a fake device worker (tests/fixtures/ops_mcp/fakes.py:FakeWorker) stands behind the
worker client, a fake HTTP opener behind ``WorkerClient``, and a simulated room replaces the
microphone. ``WorkerReplies`` serves scripted replies on a Unix socket in a temporary directory. Nothing
here opens a network socket, a sound device or a real approvals directory.
"""
import copy
import importlib.util
import io
import json
import os
import random
import re
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from garage_audio import audio_config, audio_measure, audio_public, measurement_stimulus
from garage_audio.capability_registry import REGISTRY
from garage_audio.control_bridge import WORKER_HINTS
from garage_audio.ops_mcp import approval, clients, dsp, measure, measure_io, room, tools, worker_dsp
from garage_audio.ops_mcp.config import DEFAULT, Config, _merge
from garage_audio.ops_mcp.context import Context
from garage_audio.ops_mcp.errors import ConfigError, OpsError

FIXTURES = Path(__file__).parent / 'fixtures/ops_mcp'
ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fakes = _load('ops_mcp_fakes', FIXTURES / 'fakes.py')
try:
    import numpy  # noqa: F401
    sim = _load('ops_mcp_room_sim', FIXTURES / 'room_sim.py')
except ImportError:
    sim = None

HEX = 'ab' * 32


def call(h, tool, **args):
    return tools.call(h.ctx, tool, args)


def refused(testcase, h, tool, code, **args):
    with testcase.assertRaises(OpsError) as caught:
        call(h, tool, **args)
    testcase.assertEqual(caught.exception.code, code, caught.exception.message)
    return caught.exception


def worker_harness(testcase, worker=None, direct=False, **overrides):
    """Worker mode with ``require_approval``, or the default direct mode."""
    return fakes.Harness(testcase, {'allow_write': True, **overrides}, worker=worker or fakes.FakeWorker(),
                         approvals=None if direct else ())


def stored_measurement(h, channel='left', points=None, worker='current', **extra):
    """A history record as measure_sweep stores it in worker mode (``worker`` info included)."""
    if worker == 'current':
        worker = {'run_id': '0' * 32, 'config_revision': h.worker.revision, 'correction': 'none',
                  'program_sha256': '0' * 64, 'basis_sha256': measure.worker_basis(h.worker.configuration)}
    points = points or fakes.synthetic_response(peaks=[(63.0, 9.0, 0.15), (120.0, 6.0, 0.12)])
    record = h.ctx.history.save({'kind': 'measurement', 'channel': channel, 'label': 'synthetic', 'worker': worker,
                                 'points': [{'frequency_hz': f, 'db': d} for f, d in points], **extra})
    return record['id']


# ---- the HTTP client ---------------------------------------------------------------------
class Reply:
    def __init__(self, status, body):
        self.status, self.body = status, json.dumps(body).encode()

    def read(self, _limit=None):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class FakeDashboard:
    """``opener.open`` of the dashboard: /api/login and /api/operations with scripted replies."""

    def __init__(self, token):
        self.token, self.requests, self.replies, self.logins = token, [], [], 0
        self.csrf = None

    def open(self, request, timeout=None):
        body = json.loads(request.data)
        path = request.full_url.split('8098', 1)[1]
        self.requests.append((path, body, dict(request.header_items())))
        if path == '/api/login':
            if body.get('token') != self.token:
                raise urllib.error.HTTPError(request.full_url, 401, 'no', {}, io.BytesIO(json.dumps(
                    {'ok': False, 'result': None, 'error': {'code': 'authentication_required'}}).encode()))
            self.logins += 1
            self.csrf = f'csrf-{self.logins}'
            return Reply(200, {'ok': True, 'result': {'csrf': self.csrf, 'role': 'automation'}, 'error': None})
        status, reply = self.replies.pop(0)
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, 'no', {}, io.BytesIO(json.dumps(reply).encode()))
        return Reply(200, reply)


class Client(unittest.TestCase):
    TOKEN = 'synthetic-dashboard-token-' + 'y' * 24

    def client(self):
        h = fakes.Harness(self, worker=fakes.FakeWorker())
        fakes.write_private(h.config.worker_token_file, self.TOKEN + '\n')
        dashboard = FakeDashboard(self.TOKEN)
        return clients.WorkerClient(h.config, opener=dashboard), dashboard

    def test_login_csrf_and_operation(self):
        client, dashboard = self.client()
        dashboard.replies = [(200, {'ok': True, 'result': {'state': 'off'}, 'error': None}),
                             (200, {'ok': True, 'result': {'revision': 3}, 'error': None})]
        self.assertEqual(client.call('audio.status'), {'state': 'off'})
        self.assertEqual(client.call('audio.config.get', {}), {'revision': 3})
        paths = [r[0] for r in dashboard.requests]
        self.assertEqual(paths, ['/api/login', '/api/operations', '/api/operations'])   # one login, reused
        path, body, headers = dashboard.requests[1]
        self.assertEqual(body, {'operation': 'audio.status', 'args': {}})
        self.assertEqual(headers['X-csrf-token'], 'csrf-1')
        self.assertEqual(headers['Origin'], 'http://127.0.0.1:8098')
        self.assertNotIn(self.TOKEN, json.dumps(dashboard.requests[1:]))   # the token is only sent to /api/login

    def test_error_envelopes_map_to_rejected_or_unavailable(self):
        client, dashboard = self.client()
        envelope = lambda code, **extra: {'ok': False, 'result': None,  # noqa: E731
                                          'error': {'code': code, 'message': 'x', 'requirements': [], **extra}}
        dashboard.replies = [
            (200, envelope('audio_operation_rejected', reason='approval_required')),
            (200, envelope('audio_operation_rejected')),
            (200, envelope('audio_operation_rejected', reason='Robert"); DROP TABLE')),
            (200, envelope('invalid_arguments')),
            (200, envelope('audio_unavailable')),
            (200, envelope('docker_audio_required')),
        ]
        expected = [('worker_rejected', 'approval_required'), ('worker_rejected', None), ('worker_rejected', None),
                    ('worker_rejected', 'invalid_arguments'), ('worker_unavailable', None),
                    ('worker_unavailable', None)]
        for code, reason in expected:
            with self.assertRaises(OpsError) as caught:
                client.call('audio.config.apply', {'proposal_id': HEX})
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(caught.exception.details.get('reason'), reason)
            self.assertNotIn(self.TOKEN, json.dumps(caught.exception.payload()))
        self.assertEqual(caught.exception.details['cause'], 'docker_audio_required')

    def test_expired_session_logs_in_once_more(self):
        client, dashboard = self.client()
        expired = {'ok': False, 'result': None, 'error': {'code': 'authentication_required'}}
        dashboard.replies = [(200, {'ok': True, 'result': {}, 'error': None}), (401, expired),
                             (200, {'ok': True, 'result': {'state': 'off'}, 'error': None})]
        client.call('audio.status')
        self.assertEqual(client.call('audio.status'), {'state': 'off'})
        self.assertEqual(dashboard.logins, 2)
        dashboard.replies = [(401, expired), (401, expired)]   # still refused after a fresh login: give up
        with self.assertRaises(OpsError) as caught:
            client.call('audio.status')
        self.assertEqual(caught.exception.code, 'worker_unavailable')

    def test_unreachable_bad_token_and_garbage(self):
        client, dashboard = self.client()
        dashboard.token = 'another-token'
        with self.assertRaises(OpsError) as caught:
            client.call('audio.status')
        self.assertEqual(caught.exception.code, 'worker_unavailable')
        self.assertEqual(caught.exception.details['cause'], 'login_refused')

        class Down:
            def open(self, request, timeout=None):
                raise urllib.error.URLError('refused')

        client.opener = Down()
        with self.assertRaises(OpsError) as caught:
            client.call('audio.status')
        self.assertEqual(caught.exception.code, 'worker_unavailable')

        class Garbage:
            def open(self, request, timeout=None):
                reply = Reply(200, {})
                reply.body = b'<html>not json</html>'
                return reply

        client.opener = Garbage()
        with self.assertRaises(OpsError) as caught:
            client.call('audio.status')
        self.assertEqual(caught.exception.code, 'worker_unavailable')

    def test_legacy_configuration_has_no_worker(self):
        h = fakes.Harness(self)
        with self.assertRaises(OpsError) as caught:
            clients.WorkerClient(h.config).call('audio.status')
        self.assertEqual(caught.exception.code, 'worker_not_configured')


class RejectionReasons(unittest.TestCase):
    """The codes the dashboard forwards must name refusals the worker really makes."""

    def test_every_whitelisted_text_exists_in_the_worker_sources(self):
        sources = ''.join((ROOT / 'garage_audio' / name).read_text()
                          for name in ('audio_config.py', 'audio_device.py', 'audio_measure.py',
                                       'measurement_stimulus.py'))
        for text, code in audio_public.REJECTION_REASONS.items():
            with self.subTest(text=text):
                self.assertIn(repr(text), sources)
                self.assertRegex(code, r'^[a-z_]{1,64}$')
                self.assertEqual(audio_public.rejection_reason(text), code)

    def test_interruptions_and_device_faults_have_a_reason(self):
        for text, code in (
                ('validation cancelled by Stop', 'interrupted'),
                ('configuration commit cancelled by Stop', 'interrupted'),
                ('measurement launch revoked', 'interrupted'),
                ('device launch revoked', 'interrupted'),
                ('child launch revoked', 'interrupted'),
                ('measurement_child_exited', 'measurement_start_failed'),
                ('measurement needs file or hardware mode', 'measurement_unavailable'),
                ('configured audio device not present', 'device_unavailable'),
                ('configured USB device has a different ALSA card id than the policy; no remap or fallback',
                 'device_changed'),
                ('configured USB device is attached to a different USB port; no remap or fallback',
                 'device_changed'),
                ('USB identity/capabilities changed; no remap or fallback', 'device_changed')):
            with self.subTest(text=text):
                self.assertEqual(audio_public.rejection_reason(text), code)
                for altered in (text + ' ', 'x ' + text, text.swapcase()):
                    self.assertIsNone(audio_public.rejection_reason(altered))

    def test_patterns_match_the_real_messages_and_nothing_else_passes(self):
        self.assertEqual(audio_public.rejection_reason(
            f'wait {audio_measure.MIN_INTERVAL:g} s between measurement runs'), 'measurement_interval')
        with self.assertRaises(ValueError) as caught:
            measurement_stimulus.validate_program([{'kind': 'tone', 'start_s': 0, 'f1': 1000, 'f2': None,
                                                    'seconds': 1, 'level_dbfs': -6.5, 'channels': [0]}], -12.0)
        self.assertEqual(audio_public.rejection_reason(str(caught.exception)), 'level_above_cap')
        for text in ('peer_not_admitted', 'Traceback (most recent call last)', '', None, 5,
                     'human approval required '):
            self.assertIsNone(audio_public.rejection_reason(text))
        failure = audio_public.AudioFailure('audio_operation_rejected', 'm', 'approval_required')
        self.assertEqual((failure.code, failure.reason), ('audio_operation_rejected', 'approval_required'))
        self.assertIsNone(audio_public.AudioFailure('audio_unavailable', 'm').reason)


class WorkerReplies(unittest.TestCase):
    """``audio_public.request`` against a real Unix socket: any bad reply is an AudioFailure."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='ga-')      # a socket path has at most 103 bytes
        self.addCleanup(directory.cleanup)
        path = os.path.join(directory.name, 's')
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.listener.close)
        self.listener.bind(path)
        self.listener.listen(1)
        self.listener.settimeout(5)
        for patcher in (patch.dict(os.environ, {'GARAGE_AUDIO_CONTROL_SOCKET': path}),
                        patch.object(audio_public.struct, 'unpack', return_value=(1, 1002, 1002))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def exchange(self, reply, operation='audio.config.get', arguments=None):
        """Send one request to a server that answers ``reply``; returns the frame the server got."""
        self.frame = None

        def serve():
            connection, _ = self.listener.accept()
            with connection:
                connection.settimeout(5)
                data = b''
                while not data.endswith(b'\n'):
                    part = connection.recv(4096)
                    if not part:                                   # the client closed without a whole frame
                        break
                    data += part
                self.frame = data
                if data.endswith(b'\n'):
                    connection.sendall(reply)

        server = threading.Thread(target=serve, daemon=True)
        server.start()
        try:
            return audio_public.request(operation, arguments)
        finally:
            server.join(10)
            self.assertFalse(server.is_alive())

    def fails(self, reply, code='audio_unavailable', **request):
        with self.assertRaises(audio_public.AudioFailure) as caught:
            self.exchange(reply, **request)
        self.assertEqual((caught.exception.code, caught.exception.reason), (code, None))
        return caught.exception

    def test_deeply_nested_reply_is_unavailable(self):
        failure = self.fails(b'[' * 16000 + b'\n')
        self.assertNotIn('[', failure.message)

    def test_non_finite_numbers_are_unavailable(self):
        for number in ('1e999', '-1e999', 'NaN', 'Infinity', '-Infinity'):
            with self.subTest(number=number):
                failure = self.fails(b'{"ok":true,"result":{"x":%s}}\n' % number.encode())
                self.assertNotIn(number, failure.message)

    def test_finite_numbers_are_returned_unchanged(self):
        self.assertEqual(self.exchange(b'{"ok":true,"result":{"x":1.5}}\n'), {'x': 1.5})
        self.assertEqual(json.loads(self.frame), {'operation': 'audio.config.get', 'arguments': {}})

    def test_non_finite_arguments_are_never_sent(self):
        for number in (float('nan'), float('inf'), float('-inf')):
            with self.subTest(number=number):
                self.fails(b'{"ok":true,"result":{}}\n', arguments={'x': number})
                self.assertEqual(self.frame, b'')

    def test_unknown_refusal_text_stays_private(self):
        failure = self.fails(b'{"ok":false,"error":"synthetic private detail"}\n', 'audio_operation_rejected')
        self.assertNotIn('synthetic', failure.message)

    def test_refusal_by_stop_is_interrupted_without_the_worker_text(self):
        with self.assertRaises(audio_public.AudioFailure) as caught:
            self.exchange(b'{"ok":false,"error":"validation cancelled by Stop"}\n', 'audio.config.validate')
        failure = caught.exception
        self.assertEqual((failure.code, failure.reason), ('audio_operation_rejected', 'interrupted'))
        for public in (failure.message, *failure.requirements):
            self.assertNotIn('cancelled by Stop', public)

    def test_mutated_replies_give_a_result_or_an_audio_failure(self):
        valid = [
            ('audio.status', {'ok': True, 'result': {
                'state': 'playing', 'device_mode': 'file', 'device_open': True, 'physical_verified': False,
                'headroom_db': -12.5, 'outputs': [1, 2], 'owned_children': [7],
                'signal': {'age_seconds': 0.5, 'clipped_samples': 0, 'peak_dbfs': [-9.5], 'rms_dbfs': [-20.5]}}}),
            ('audio.config.get', {'ok': True, 'result': {'revision': 3, 'gain': -1.5, 'names': ['a', None]}}),
            ('audio.measure.status', {'ok': True, 'result': {
                'state': 'complete', 'run_id': 'ab' * 16, 'reason': None, 'clipped': False}}),
            ('audio.config.get', {'ok': False, 'error': 'human approval required'}),
        ]
        valid = [(operation, json.dumps(reply).encode() + b'\n') for operation, reply in valid]
        for operation, reply in valid[:3]:
            self.assertIsInstance(self.exchange(reply, operation), dict)
        tokens = (b'1e999', b'-1e999', b'NaN', b'null', b'true', b'{}', b'[]', b'""', b'"', b',', b'\n', b'\xff',
                  b'\\ud800', b'9' * 5000, b'[' * 12000, b'{"a":' * 3000)
        rng = random.Random(13)
        for number in range(300):
            operation, reply = rng.choice(valid)
            for _ in range(rng.randint(1, 3)):
                start = rng.randrange(len(reply) + 1)
                end = min(len(reply), start + rng.choice((0, 1, 1, 4)))
                reply = reply[:start] + rng.choice((b'', bytes([rng.randrange(256)]), rng.choice(tokens))) + reply[end:]
            with self.subTest(number=number, operation=operation, reply=reply[:200]):
                try:
                    result = self.exchange(reply, operation)
                except audio_public.AudioFailure:
                    continue
                self.assertIsInstance(result, dict)


class WorkerConfig(unittest.TestCase):
    def config(self, **data):
        return Config(_merge(DEFAULT, data))

    def test_url_must_be_loopback_http_with_a_port(self):
        for url in ('http://127.0.0.1:8098', 'http://localhost:8098'):
            self.assertTrue(self.config(worker={'url': url, 'token_file': '/x/token'}).worker_mode)
        for url in ('https://127.0.0.1:8098', 'http://127.0.0.1', 'http://192.0.2.10:8098', 'http://example.org:80',
                    'http://127.0.0.1:8098/api', 'http://user@127.0.0.1:8098', 'http://127.0.0.1:8098?x=1',
                    'http://127.0.0.1:notaport', 8098):
            with self.subTest(url=url), self.assertRaises(ConfigError):
                self.config(worker={'url': url, 'token_file': '/x/token'})
        with self.assertRaises(ConfigError):
            self.config(worker={'url': 'http://127.0.0.1:8098'})     # no token file
        with self.assertRaises(ConfigError):
            self.config(worker={'url': None, 'port': 1})             # unknown key
        with self.assertRaises(ConfigError):
            self.config(approvals_dir='relative/dir')

    def test_default_is_legacy(self):
        config = self.config()
        self.assertFalse(config.worker_mode)
        self.assertEqual(str(config.approvals_dir), '/var/lib/garage-audio/approvals')
        self.assertEqual(config.policy.confirm_seconds, 300.0)
        self.assertEqual(config.public()['mode'], 'legacy')

    def test_worker_mode_fixes_the_measurement_outputs(self):
        config = self.config(worker={'url': 'http://127.0.0.1:8098', 'token_file': '/x/token'},
                             measurement={'output_channels': 8, 'channel_map': {'left': [6], 'right': [7]}})
        self.assertEqual(config.measurement['output_channels'], 3)
        self.assertEqual(config.measurement['channel_map'],
                         {'left': [0], 'right': [1], 'sub': [2], 'sum': [0, 1, 2]})
        public = config.public()
        self.assertEqual(public['mode'], 'worker')
        self.assertEqual(public['worker'], {'url': 'http://127.0.0.1:8098', 'token_file_configured': True,
                                            'timeout_seconds': 20})
        for measurement in ({'output_channels': 4, 'capture_channels': 2,
                             'loopback': {'output_channel': 3, 'capture_channel': 1}},
                            {'backend': 'rew', 'rew': {'url': 'http://127.0.0.1:4735'}}):
            with self.subTest(measurement=measurement), self.assertRaises(ConfigError):
                self.config(worker={'url': 'http://127.0.0.1:8098', 'token_file': '/x/token'},
                            measurement=measurement)

    def test_confirm_seconds_can_only_be_tightened(self):
        self.assertEqual(self.config(limits={'confirm_seconds': 60}).policy.confirm_seconds, 60.0)
        for value in (3601, 0):
            with self.assertRaises(ConfigError):
                self.config(limits={'confirm_seconds': value})


# ---- DSP writes in worker mode -----------------------------------------------------------
class ApplyFlow(unittest.TestCase):
    def proposal(self, h, channel='left', **kwargs):
        return call(h, 'room_propose_peq', measurement_id=stored_measurement(h, channel, **kwargs))

    def test_awaiting_approval_then_applied_then_confirmed(self):
        worker = fakes.FakeWorker()
        worker.configuration['correction'] = {'left': [], 'right': [{'freq': 90, 'q': 2, 'gain': -3}], 'sub': []}
        h = worker_harness(self, worker)
        proposed = self.proposal(h)
        self.assertTrue(proposed['fitting_basis']['ok'])
        self.assertTrue(proposed['filters'])
        first = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertEqual(first['status'], 'awaiting_human_approval')
        self.assertFalse(first['ok'])
        identity = first['worker_proposal_id']
        self.assertRegex(identity, r'^[0-9a-f]{64}$')
        self.assertEqual(first['command'], f'sudo scripts/approve-audio-change apply {identity}')
        self.assertEqual(set(first['diff']), {'correction'})
        self.assertEqual(worker.revision, 1)                       # nothing changed without the human
        self.assertEqual(worker.configuration['correction']['left'], [])
        again = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])   # asking twice changes nothing
        self.assertEqual((again['status'], again['worker_proposal_id']), ('awaiting_human_approval', identity))
        status = call(h, 'tuning_status')
        self.assertEqual(status['pending_approvals'][0]['worker_proposal_id'], identity)
        self.assertEqual(status['pending_approvals'][0]['command'], first['command'])
        self.assertIsNone(status['trial'])
        self.assertIs(status['measurement_available'], True)
        self.assertEqual(status['protection']['limiter_db'], -1.0)   # the worker's active protection, read-only

        worker.approve(identity)                                   # the human ran the command
        done = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertEqual((done['status'], done['worker_proposal_id']), ('applied', identity))
        self.assertEqual(done['trial_expires_in_seconds'], 600.0)
        correction = worker.configuration['correction']
        self.assertEqual(correction['left'], [{k: f[k] for k in ('freq', 'q', 'gain')} for f in proposed['filters']])
        self.assertEqual(correction['right'], [{'freq': 90, 'q': 2, 'gain': -3}])   # other channels kept
        self.assertEqual(correction['sub'], [])
        self.assertEqual(call(h, 'tuning_status')['trial']['proposal_id'], identity)

        other = self.proposal(h, 'right', points=fakes.synthetic_response(peaks=[(70.0, 8.0, 0.2)]))
        blocked = refused(self, h, 'room_apply_correction', 'trial_pending', proposal_id=other['proposal_id'])
        self.assertEqual(blocked.details['worker_proposal_id'], identity)

        kept = call(h, 'room_confirm_correction', proposal_id=identity)
        self.assertEqual(kept['status'], 'confirmed')
        self.assertIsNone(worker.trial)
        self.assertIsNone(call(h, 'tuning_status')['trial'])
        refused(self, h, 'room_confirm_correction', 'no_trial_pending', proposal_id=identity)

    def test_revert_during_the_trial_and_after_the_worker_dead_man(self):
        worker = fakes.FakeWorker()
        h = worker_harness(self, worker)
        before = json.loads(json.dumps(worker.configuration))
        proposed = self.proposal(h)
        identity = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])['worker_proposal_id']
        worker.approve(identity)
        call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertNotEqual(worker.configuration, before)
        reverted = call(h, 'room_revert_correction', proposal_id=identity)
        self.assertEqual(reverted['status'], 'reverted')
        self.assertEqual(worker.configuration, before)
        refused(self, h, 'room_revert_correction', 'nothing_to_revert', proposal_id=identity)
        # A reverted correction needs a NEW approval; the old one was used up.
        proposed = self.proposal(h)
        second = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertEqual(second['status'], 'awaiting_human_approval')
        worker.approve(second['worker_proposal_id'])
        call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        worker.expire_trial()                                      # nobody confirmed in time
        self.assertEqual(worker.configuration, before)
        refused(self, h, 'room_confirm_correction', 'no_trial_pending', proposal_id=second['worker_proposal_id'])

    def test_boost_proposals_are_refused(self):
        h = worker_harness(self, room_correction={'max_boost_db': 3.0})
        measurement = stored_measurement(h, points=fakes.synthetic_response(dips=[(70.0, 8.0, 0.3)]))
        refused(self, h, 'room_propose_peq', 'safety_limit', measurement_id=measurement, max_boost_db=3.0)
        fitted = call(h, 'room_propose_peq', measurement_id=measurement)     # worker mode fits cut-only
        self.assertTrue(all(f['gain'] <= 0 for f in fitted['filters']))
        self.assertEqual(fitted['settings']['max_boost'], 0.0)
        for filters in ([{'freq': 70.0, 'q': 2.0, 'gain': 2.0}],            # a boost
                        [{'freq': 70.0, 'q': 2.0, 'gain': -13.0}],          # deeper than the worker allows
                        [{'freq': 70.0, 'q': 12.0, 'gain': -3.0}],          # Q out of range
                        [{'freq': 1500.0, 'q': 2.0, 'gain': -3.0}],         # above the correction range
                        [{'freq': 50.0 + i, 'q': 2.0, 'gain': -1.0} for i in range(7)]):
            saved = room.proposals(h.ctx).save({'kind': 'peq', 'channel': 'left', 'measurement_id': measurement,
                                                'settings': {'max_boost': 3.0}, 'filters': filters})
            with self.subTest(filters=filters[:1]):
                refused(self, h, 'room_apply_correction', 'safety_limit', proposal_id=saved['id'])
        sub = room.proposals(h.ctx).save({'kind': 'peq', 'channel': 'sub', 'measurement_id': measurement,
                                          'settings': {}, 'filters': [{'freq': 400.0, 'q': 2.0, 'gain': -3.0}]})
        refused(self, h, 'room_apply_correction', 'safety_limit', proposal_id=sub['id'])
        self.assertEqual([c for c in h.worker.calls if c.startswith('audio.config.') and c != 'audio.config.get'],
                         [])                                       # nothing reached the worker

    def test_propose_fits_inside_the_worker_limits(self):
        h = worker_harness(self)
        peaks = [(40.0 + 12.0 * i, 14.0, 0.05) for i in range(9)]
        proposed = self.proposal(h, points=fakes.synthetic_response(peaks=peaks))
        limits = audio_config.EQ_LIMITS
        self.assertLessEqual(len(proposed['filters']), limits['max_filters'])
        self.assertEqual(proposed['settings']['max_filters'], limits['max_filters'])
        for item in proposed['filters']:
            self.assertGreaterEqual(item['gain'], limits['gain'][0])
            self.assertLessEqual(item['gain'], 0)
            self.assertTrue(limits['q'][0] <= item['q'] <= limits['q'][1])
        refused(self, h, 'room_propose_peq', 'safety_limit', measurement_id=stored_measurement(h), max_filters=7)
        spec = dict(h.worker.configuration, correction={'left': room.worker_filters('left', proposed['filters']),
                                                        'right': [], 'sub': []})
        audio_config.validate_spec(spec)                           # exactly what the real worker checks

    def test_verification_only_measurements_are_refused(self):
        worker = fakes.FakeWorker()
        h = worker_harness(self, worker)
        info = {'run_id': '0' * 32, 'config_revision': worker.revision, 'program_sha256': '0' * 64,
                'basis_sha256': measure.worker_basis(worker.configuration)}
        cases = {
            'correction active': {**info, 'correction': 'active'},
            'not played by the worker (import)': None,
            'other revision and other crossover': {**info, 'correction': 'bypassed', 'config_revision': 7,
                                                   'basis_sha256': 'f' * 64},
        }
        for label, worker_info in cases.items():
            proposed = call(h, 'room_propose_peq', measurement_id=stored_measurement(h, worker=worker_info))
            with self.subTest(case=label):
                self.assertFalse(proposed['fitting_basis']['ok'])
                refused(self, h, 'room_apply_correction', 'verification_only_measurement',
                        proposal_id=proposed['proposal_id'])
        # An average inherits the rule from its inputs.
        good, bad = stored_measurement(h), stored_measurement(h, worker={**info, 'correction': 'active'})
        average = stored_measurement(h, worker=None, inputs=[good, bad])
        proposed = call(h, 'room_propose_peq', measurement_id=average, channel='left')
        refused(self, h, 'room_apply_correction', 'verification_only_measurement', proposal_id=proposed['proposal_id'])
        average = stored_measurement(h, worker=None, inputs=[good, stored_measurement(h)])
        proposed = call(h, 'room_propose_peq', measurement_id=average, channel='left')
        self.assertEqual(call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])['status'],
                         'awaiting_human_approval')
        self.assertNotIn('audio.config.apply', worker.calls[:-1])

    def test_bypassed_measurement_stays_valid_after_another_channel_was_applied(self):
        worker = fakes.FakeWorker()
        h = worker_harness(self, worker)
        left, right = self.proposal(h, 'left'), self.proposal(h, 'right')   # both measured at revision 1
        identity = call(h, 'room_apply_correction', proposal_id=left['proposal_id'])['worker_proposal_id']
        worker.approve(identity)
        call(h, 'room_apply_correction', proposal_id=left['proposal_id'])
        call(h, 'room_confirm_correction', proposal_id=identity)
        self.assertEqual(worker.revision, 2)
        second = call(h, 'room_apply_correction', proposal_id=right['proposal_id'])
        self.assertEqual(second['status'], 'awaiting_human_approval')        # still a valid fitting basis
        worker.approve(second['worker_proposal_id'])
        call(h, 'room_apply_correction', proposal_id=right['proposal_id'])
        self.assertTrue(worker.configuration['correction']['left'])          # the left correction survived
        self.assertTrue(worker.configuration['correction']['right'])
        # A changed crossover invalidates the old measurements.
        call(h, 'room_confirm_correction', proposal_id=second['worker_proposal_id'])
        stale = self.proposal(h, 'sub', points=fakes.synthetic_response(peaks=[(45.0, 8.0, 0.2)], f_hi=250.0))
        worker.configuration['crossover_hz'] = 100
        worker.revision += 1
        refused(self, h, 'room_apply_correction', 'verification_only_measurement', proposal_id=stale['proposal_id'])

    def test_policy_switch_off_and_worker_down(self):
        worker = fakes.FakeWorker()
        worker.hardware_apply = False
        h = worker_harness(self, worker)
        proposed = self.proposal(h)
        error = refused(self, h, 'room_apply_correction', 'hardware_apply_disabled',
                        proposal_id=proposed['proposal_id'])
        self.assertIn('"hardware_apply": false', error.message)
        self.assertFalse(call(h, 'tuning_status')['hardware_apply_available'])
        worker.reachable = False
        refused(self, h, 'room_apply_correction', 'worker_unavailable', proposal_id=proposed['proposal_id'])
        refused(self, h, 'tuning_status', 'worker_unavailable')

    def test_direct_apply_needs_no_approval_and_can_be_reverted(self):
        worker = fakes.FakeWorker()
        worker.hardware_apply, worker.policy_status = False, 'absent'   # the shipped state: no owner policy file
        h = worker_harness(self, worker, direct=True)
        before = copy.deepcopy(worker.configuration)
        applied = call(h, 'room_apply_correction', proposal_id=self.proposal(h)['proposal_id'])
        self.assertEqual((applied['status'], applied['trial_expires_in_seconds']), ('applied', None))
        self.assertIn('audio.config.apply_direct', worker.calls)
        self.assertNotIn('audio.config.apply', worker.calls)
        self.assertTrue(all(f['gain'] <= 0 for f in worker.configuration['correction']['left']))
        status = call(h, 'tuning_status')
        self.assertEqual((status['approval_requirement'], status['dsp_write_allowed'], status['measurement_allowed'],
                          status['trial']), ('none', True, True, None))
        refused(self, h, 'room_confirm_correction', 'no_trial_pending', proposal_id=applied['worker_proposal_id'])
        reverted = call(h, 'room_revert_correction', proposal_id=applied['worker_proposal_id'])
        self.assertNotIn('approval', reverted['note'])
        self.assertEqual(worker.configuration, before)

    def test_owner_policy_file_still_blocks_direct_changes(self):
        for state, hardware_apply in (('present', False), ('invalid', True)):
            worker = fakes.FakeWorker()
            worker.policy_status, worker.hardware_apply = state, hardware_apply
            h = worker_harness(self, worker, direct=True)
            with self.subTest(state):
                refused(self, h, 'room_apply_correction', 'hardware_apply_disabled',
                        proposal_id=self.proposal(h)['proposal_id'])
                self.assertFalse(call(h, 'tuning_status')['dsp_write_allowed'])
                self.assertEqual(worker.revision, 1)

    def test_file_mode_worker_applies_without_trial(self):
        worker = fakes.FakeWorker(mode='file')
        h = worker_harness(self, worker)
        done = call(h, 'room_apply_correction', proposal_id=self.proposal(h)['proposal_id'])
        self.assertEqual(done['status'], 'applied')
        self.assertIsNone(done['trial_expires_in_seconds'])

    def test_alignment_becomes_trim_and_delay_per_speaker(self):
        worker = fakes.FakeWorker()
        h = worker_harness(self, worker)
        proposed = call(h, 'room_propose_alignment', impulse_peaks_ms={'left': 3.0, 'right': 3.4, 'sub': 6.0},
                        levels_db={'left': 70.0, 'right': 70.0, 'sub': 74.0})
        first = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertEqual(first['status'], 'awaiting_human_approval')
        self.assertEqual(first['notes'], [])
        worker.approve(first['worker_proposal_id'])
        call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertEqual(worker.configuration['sub_alignment'], {'trim_db': -4.0, 'delay_ms': 0.0, 'invert': False})
        self.assertEqual(worker.configuration['mains_alignment'], {'left': {'trim_db': 0.0, 'delay_ms': 3.0},
                                                                   'right': {'trim_db': 0.0, 'delay_ms': 2.6}})
        audio_config.validate_spec(worker.configuration)
        call(h, 'room_confirm_correction', proposal_id=first['worker_proposal_id'])
        louder = call(h, 'room_propose_alignment', levels_db={'left': 74.0, 'right': 74.0, 'sub': 70.0})
        self.assertEqual(call(h, 'room_apply_correction', proposal_id=louder['proposal_id'])['diff'], {
            'mains_alignment': {'before': worker.configuration['mains_alignment'],
                                'after': {'left': {'trim_db': -4.0, 'delay_ms': 3.0},    # the sub cannot be raised
                                          'right': {'trim_db': -4.0, 'delay_ms': 2.6}}},
            'sub_alignment': {'before': {'trim_db': -4.0, 'delay_ms': 0.0, 'invert': False},
                              'after': {'trim_db': 0.0, 'delay_ms': 0.0, 'invert': False}}})
        quiet_sub = call(h, 'room_propose_alignment', levels_db={'left': 90.0, 'right': 90.0, 'sub': 60.0})
        error = refused(self, h, 'room_apply_correction', 'safety_limit', proposal_id=quiet_sub['proposal_id'])
        problem = error.details['incompatibilities'][0]
        self.assertEqual((problem['channel'], problem['field'], problem['value'], problem['limit']),
                         ('left', 'trim_db', -30.0, [-24, 0]))
        stereo = worker_harness(self, fakes.FakeWorker(configuration={
            'layout': 'stereo', 'left': 3, 'right': 4, 'sub': None, 'crossover_hz': 80, 'headroom_db': -6}))
        proposed = call(stereo, 'room_propose_alignment', distances_m={'left': 3.0, 'right': 3.2})
        applied = call(stereo, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertEqual(set(applied['diff']), {'mains_alignment'})
        with_sub = call(stereo, 'room_propose_alignment', distances_m={'left': 3.0, 'sub': 3.2})
        refused(self, stereo, 'room_apply_correction', 'invalid_argument', proposal_id=with_sub['proposal_id'])

    def test_roles_reach_the_worker_and_need_worker_mode(self):
        worker = fakes.FakeWorker(mode='file', configuration=audio_config.validate_spec({
            'layout': '2.2', 'outputs': {'left': 3, 'right': 4, 'sub_1': 5, 'sub_2': 6}, 'headroom_db': -6}))
        h = worker_harness(self, worker)
        proposed = call(h, 'room_propose_alignment', levels_db={'left': 70, 'right': 70, 'sub_1': 73, 'sub_2': 71})
        call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        self.assertEqual({role: item['trim_db'] for role, item in worker.configuration['alignment'].items()},
                         {'sub_1': -3.0, 'sub_2': -1.0})
        peq = call(h, 'room_propose_peq', channel='sub_2', measurement_id=stored_measurement(
            h, 'sub', points=fakes.synthetic_response(peaks=[(45.0, 8.0, 0.2)], f_hi=250.0)))
        self.assertEqual(call(h, 'room_apply_correction', proposal_id=peq['proposal_id'])['status'], 'applied')
        self.assertEqual(set(worker.configuration['correction']), {'sub_2'})
        legacy = fakes.Harness(self)
        refused(self, legacy, 'room_propose_alignment', 'invalid_argument', levels_db={'left': 70, 'sub_1': 73})
        refused(self, legacy, 'room_propose_peq', 'invalid_argument', channel='sub_1',
                measurement_id=stored_measurement(legacy, 'sub', worker=None))

    def test_peq_apply_and_revert_without_a_sub(self):
        outputs = {'2.0': {'left': 3, 'right': 4}, 'bi-amp': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
        driven = {'2.0': {'main_left'}, 'bi-amp': {'high_left', 'low_left'}}
        for layout, extra in (('2.0', {}), ('bi-amp', {'crossover': {'tweeter_highpass_hz': 2500}})):
            with self.subTest(layout):
                worker = fakes.FakeWorker(mode='file', configuration=audio_config.validate_spec(
                    {'layout': layout, 'outputs': outputs[layout], 'headroom_db': -6, **extra}))
                h = worker_harness(self, worker)
                before = copy.deepcopy(worker.configuration)
                proposed = self.proposal(h)
                applied = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
                self.assertEqual((applied['status'], set(applied['diff'])), ('applied', {'correction'}))
                correction = worker.configuration['correction']
                self.assertEqual(set(correction), driven[layout])
                self.assertEqual(len({json.dumps(filters) for filters in correction.values()}), 1)  # both ways get the same
                self.assertTrue(correction[min(driven[layout])])
                self.assertEqual({k: v for k, v in worker.configuration.items() if k != 'correction'}, before)
                call(h, 'room_revert_correction', proposal_id=applied['worker_proposal_id'])
                self.assertEqual(worker.configuration, before)
                sub = call(h, 'room_propose_peq', channel='sub', measurement_id=stored_measurement(
                    h, 'sub', points=fakes.synthetic_response(peaks=[(45.0, 8.0, 0.2)], f_hi=250.0)))
                refused(self, h, 'room_apply_correction', 'invalid_argument', proposal_id=sub['proposal_id'])
                self.assertEqual(worker.configuration, before)

    def test_alignment_keeps_measurements_and_is_removed_from_later_arrival_times(self):
        base = fakes.WORKER_CONFIGURATION
        aligned = dict(base, mains_alignment={'left': {'trim_db': -2, 'delay_ms': 3},
                                              'right': {'trim_db': 0, 'delay_ms': 2.6}})
        self.assertEqual(measure.worker_delays(aligned), {'left': 3.0, 'right': 2.6, 'sub': 0.0})
        self.assertEqual(measure.worker_delays(dict(base, mains_delay_ms=1.5)), {'left': 1.5, 'right': 1.5, 'sub': 0.0})
        self.assertEqual(measure.worker_basis(aligned), measure.worker_basis(base))
        # Removing a trim makes the same sweep louder: a confirmed level does not survive it.
        self.assertNotEqual(measure.worker_level_basis(aligned), measure.worker_level_basis(base))
        # Two subs play one channel: aligning them against each other changes the measured response.
        two = {'schema': 2, 'layout': '2.2', 'headroom_db': -6,
               'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5, 'sub_2': 6}}
        moved = dict(two, alignment={'sub_2': {'trim_db': 0, 'delay_ms': 4}})
        self.assertNotEqual(measure.worker_basis(moved), measure.worker_basis(two))

    def test_websocket_tools_are_refused_and_reads_are_private_by_design(self):
        h = worker_harness(self, allow_playback=True)
        writes = {'dsp_set_main_volume': {'volume_db': -40}, 'dsp_set_mute': {'muted': True}, 'dsp_confirm_change': {},
                  'dsp_restore_backup': {'backup_id': '20261122T100000.000000Z-0123abcd'}}
        for name, args in writes.items():
            with self.subTest(tool=name):
                error = refused(self, h, name, 'not_available_worker_mode', **args)
                self.assertIn('use', error.details)
        self.assertEqual(h.camilla.events, [])                     # the websocket client was never touched
        for name in ('dsp_get_config', 'dsp_get_filters', 'dsp_get_levels'):
            result = call(h, name)
            self.assertEqual(result['dsp_evidence'], 'private_by_design')
            self.assertNotIn('error', result['worker'])
        self.assertEqual(call(h, 'dsp_get_config')['worker']['configuration'], h.worker.configuration)
        self.assertEqual(h.camilla.events, [])
        preview = call(h, 'room_preview_yaml', proposal_id=self.proposal(h)['proposal_id'])
        self.assertIn('correction', preview['yaml'])

    def test_confirm_and_revert_take_only_a_worker_proposal_id(self):
        h = worker_harness(self)
        for tool in ('room_confirm_correction', 'room_revert_correction'):
            refused(self, h, tool, 'invalid_argument', proposal_id='20261122T100000.000000Z-0123abcd')
            refused(self, h, tool, 'invalid_argument')
        legacy = fakes.Harness(self, {'allow_write': True})
        refused(self, legacy, 'room_confirm_correction', 'worker_not_configured', proposal_id=HEX)


# ---- measurement in worker mode ----------------------------------------------------------
class StubCapture(measure_io.WorkerCapture):
    """WorkerCapture with the recorder child replaced by an event log (no process, no numpy)."""

    class Child:
        returncode = None

        def poll(self):
            return self.returncode

    def __init__(self, worker, events, program=None, **kwargs):
        program = program or [{'kind': 'tone', 'start_s': 0.0, 'f1': 1000.0, 'f2': None, 'seconds': 0.2,
                               'level_dbfs': -40.0, 'channels': [0]}]

        def logged(operation, arguments):
            events.append(operation)
            return worker.call(operation, arguments)

        super().__init__(logged, ['recorder', '{file}'], program, True, **kwargs)
        self.events = events

    def _spawn(self, argv, label, values, stderr_path):
        self.events.append('recorder_start')
        Path(values['file']).write_bytes(b'RIFF')
        child = self.Child()
        self._children.append(child)
        return child

    def _terminate(self, proc, graceful):
        if proc.returncode is None:
            proc.returncode = 0
            self.events.append('recorder_stop' if graceful else 'recorder_killed')

    def _signal(self, proc, sig):
        proc.returncode = -15

    def run(self, directory, should_stop=lambda: False, preroll=0.05, tail=0.05, budget=10.0):
        record = str(Path(directory) / 'capture.wav')
        outcome = self.play_and_record(play_file=str(Path(directory) / 'signal.wav'), record_file=record, rate=48000,
                                       out_channels=3, capture_channels=1, play_seconds=0.3, preroll=preroll,
                                       tail=tail, should_stop=should_stop, deadline=time.monotonic() + budget)
        return outcome, record


class Capture(unittest.TestCase):
    def setUp(self):
        self.h = fakes.Harness(self)
        self.worker = fakes.FakeWorker()
        self.events = []

    def test_sequence_recorder_first_then_start_poll_and_stop(self):
        self.worker.polls_running = 2
        capture = StubCapture(self.worker, self.events)
        outcome, record = capture.run(self.h.root)
        self.assertEqual(outcome['status'], 'ok')
        self.assertEqual(self.events, ['recorder_start', 'audio.measure.start_direct', 'audio.measure.status',
                                       'audio.measure.status', 'audio.measure.status', 'recorder_stop'])
        self.assertEqual(outcome['worker'], {'run_id': '0' * 31 + '1', 'config_revision': 1, 'correction': 'none',
                                             'program_sha256': measurement_stimulus.program_sha256(
                                                 measurement_stimulus.validate_program(capture.program, -12.0))})
        self.assertTrue(os.path.exists(record))
        self.assertEqual(self.worker.bypass, [True])

    def test_failed_clipped_and_preempted_runs_discard_the_recording(self):
        cases = [(('failed', 'measurement_deadline', False), 'measurement_failed'),
                 (('failed', 'device_identity_or_dsp_guard_lost', True), 'measurement_failed'),
                 (('complete', 'measurement_complete', True), 'measurement_failed'),
                 (('aborted', 'measurement_preempted_by_play', False), 'measurement_aborted')]
        for outcome, code in cases:
            self.worker.outcome = outcome
            events = []
            capture = StubCapture(self.worker, events)
            with self.subTest(outcome=outcome), self.assertRaises(OpsError) as caught:
                capture.run(self.h.root)
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(caught.exception.details['reason'], outcome[1])
            self.assertFalse(os.path.exists(self.h.root / 'capture.wav'))
            self.assertEqual(events[-1], 'recorder_killed')
            self.assertNotIn('audio.measure.abort', events)        # the run had already ended

    def test_refusals_start_nothing_and_name_the_way_forward(self):
        self.worker.measure_grant = False
        capture = StubCapture(self.worker, self.events, start_operation='audio.measure.start')
        with self.assertRaises(OpsError) as caught:
            capture.run(self.h.root)
        self.assertEqual(caught.exception.code, 'approval_required')
        self.assertEqual(caught.exception.details['command'], 'sudo scripts/approve-audio-change measure')
        self.assertEqual(self.worker.programs, [])
        self.assertFalse(os.path.exists(self.h.root / 'capture.wav'))
        self.worker.measure_grant, self.worker.measurement = True, False
        with self.assertRaises(OpsError) as caught:
            StubCapture(self.worker, []).run(self.h.root)
        self.assertEqual(caught.exception.code, 'measurement_disabled')
        self.worker.measurement, self.worker.state = True, 'playing'
        with self.assertRaises(OpsError) as caught:
            StubCapture(self.worker, []).run(self.h.root)
        self.assertEqual(caught.exception.code, 'stack_busy')
        self.worker.state = 'off'
        loud = [{'kind': 'tone', 'start_s': 0.0, 'f1': 1000.0, 'f2': None, 'seconds': 0.2, 'level_dbfs': -6.0,
                 'channels': [0]}]
        with self.assertRaises(OpsError) as caught:
            StubCapture(self.worker, [], program=loud).run(self.h.root)
        self.assertEqual(caught.exception.code, 'safety_limit')
        self.assertEqual(self.worker.programs, [])

    def test_interval_refusal_is_waited_out(self):
        self.worker.interval_refusals = 2
        original = measure_io.WORKER_INTERVAL_WAIT_S
        measure_io.WORKER_INTERVAL_WAIT_S = 0.01
        self.addCleanup(setattr, measure_io, 'WORKER_INTERVAL_WAIT_S', original)
        outcome, _record = StubCapture(self.worker, self.events).run(self.h.root)
        self.assertEqual(outcome['status'], 'ok')
        self.assertEqual(self.events.count('audio.measure.start_direct'), 3)

    def test_abort_stops_the_worker_run_and_discards(self):
        self.worker.polls_running = 10 ** 6
        capture = StubCapture(self.worker, self.events)
        stop = threading.Event()
        result = {}
        thread = threading.Thread(target=lambda: result.update(out=capture.run(self.h.root, stop.is_set)))
        thread.start()
        deadline = time.monotonic() + 5
        while 'audio.measure.status' not in self.events and time.monotonic() < deadline:
            time.sleep(0.01)
        stop.set()
        self.assertGreaterEqual(capture.stop(), 1)                 # what measure_abort calls
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result['out'][0], {'status': 'aborted'})
        self.assertIn('audio.measure.abort', self.events)
        self.assertEqual(self.worker.last['state'], 'aborted')
        self.assertEqual(self.worker.state, 'off')
        self.assertFalse(os.path.exists(result['out'][1]))

    def test_watchdog_aborts_a_run_that_never_ends(self):
        self.worker.polls_running = 10 ** 6
        capture = StubCapture(self.worker, self.events)
        outcome, record = capture.run(self.h.root, budget=0.5)
        self.assertEqual(outcome, {'status': 'timeout'})
        self.assertIn('audio.measure.abort', self.events)
        self.assertEqual(self.worker.state, 'off')
        self.assertFalse(os.path.exists(record))

    def test_worker_unreachable_mid_run(self):
        capture = StubCapture(self.worker, self.events)
        original = self.worker.call

        def flaky(operation, arguments=None):
            if operation == 'audio.measure.status':
                self.worker.reachable = False
            return original(operation, arguments)

        capture.call = flaky
        with self.assertRaises(OpsError) as caught:
            capture.run(self.h.root)
        self.assertEqual(caught.exception.code, 'worker_unavailable')
        self.assertFalse(os.path.exists(self.h.root / 'capture.wav'))


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class Measurement(unittest.TestCase):
    def setUp(self):
        for name, value in (('WORKER_INTERVAL_S', 0.0), ('TAIL_S', 0.2), ('TONE_TAIL_S', 0.1), ('PREROLL_S', 0.1)):
            self.addCleanup(setattr, measure, name, getattr(measure, name))
            setattr(measure, name, value)
        self.addCleanup(setattr, measure_io, 'WORKER_POLL_S', measure_io.WORKER_POLL_S)
        measure_io.WORKER_POLL_S = 0.01

    def harness(self, **kwargs):
        h = sim.worker_harness(fakes, self, **kwargs)

        class NoWebsocket:
            def __getattr__(self, name):
                raise AssertionError(f'the CamillaDSP websocket client must not be used in worker mode ({name})')

        h.ctx.clients.camilla = NoWebsocket()
        return h

    def test_preflight_needs_no_camilladsp_and_an_idle_worker(self):
        h = self.harness()
        result = call(h, 'measure_sweep', channel='left', sweep_seconds=1.5)       # the stack_not_ready fix
        self.assertEqual(result['quality']['status'], 'ok', result['quality'])
        self.assertEqual(h.worker.calls[:2], ['audio.status', 'audio.config.get'])
        for state in ('playing', 'paused'):
            h.worker.state = state
            error = refused(self, h, 'measure_sweep', 'stack_busy', channel='left')
            self.assertIn('Stop', error.message)
        h.worker.state = 'measuring'
        self.assertEqual(refused(self, h, 'measure_sweep', 'busy', channel='left').details['hint'], 'measure_abort')
        h.worker.state, h.worker.readiness = 'off', 'network_unavailable'
        refused(self, h, 'measure_sweep', 'stack_not_ready', channel='left')
        h.worker.readiness, h.worker.reachable = 'waiting_for_play', False
        error = refused(self, h, 'measure_sweep', 'stack_not_ready', channel='left')
        self.assertEqual(error.details['cause'], 'worker_unavailable')
        h.worker.reachable = True
        h.ma.players[0]['state'] = 'playing'                       # the Music Assistant check is kept
        refused(self, h, 'measure_sweep', 'stack_busy', channel='left')
        self.assertEqual(h.worker.runs, 1)
        self.assertEqual(len(h.room.played), 1)

    def test_sweep_is_played_by_the_worker_and_recovers_the_room(self):
        h = self.harness()
        result = call(h, 'measure_sweep', channel='left', sweep_seconds=2.0)
        self.assertEqual(h.events[0], 'recorder_start')
        self.assertEqual(h.events[-1], 'recorder_stop')
        program = h.worker.programs[-1]
        self.assertEqual([(s['kind'], s['channels']) for s in program], [('sweep', [0])])
        self.assertEqual(h.worker.bypass, [True])                  # fitting measurements bypass the correction
        self.assertEqual(result['worker']['correction'], 'none')
        self.assertEqual(result['worker']['config_revision'], 1)
        self.assertEqual(result['worker']['program_sha256'], measurement_stimulus.program_sha256(program))
        self.assertEqual(result['worker']['basis_sha256'], measure.worker_basis(h.worker.configuration))
        self.assertEqual(result['settings']['played_by'], 'device-worker')
        self.assertEqual(result['timing']['timing_confidence'], 'low')
        stored = call(h, 'measure_get', measurement_id=result['measurement_id'], include_points=True)
        self.assertEqual(stored['worker'], result['worker'])
        self.assertEqual(stored['ops_delays_ms'], {'left': 0.0, 'right': 0.0, 'sub': 0.0})
        freqs = [p['frequency_hz'] for p in stored['points']]
        dbs = [p['db'] for p in stored['points']]
        peak = sim.peak_near(freqs, dbs, 48.0)                     # the 46.4 Hz mode and the 50 Hz speaker peak
        flat = sim.peak_near(freqs, dbs, 1000.0)
        self.assertAlmostEqual(peak[0], 48.0, delta=3.0)
        self.assertGreater(peak[1] - flat[1], 7.0)
        self.assertLessEqual(max(h.room.played[-1]['peak_dbfs'].values()), h.config.measure_policy.start_level_dbfs)

    def test_other_channels_get_the_reference_chirp_and_the_sub_stays_low(self):
        h = self.harness()
        right = call(h, 'measure_sweep', channel='right', sweep_seconds=1.5)
        program = h.worker.programs[-1]
        self.assertEqual([s['channels'] for s in program], [[0], [1]])           # chirp on left, sweep on right
        self.assertEqual(right['timing']['timing_source'], 'acoustic_reference')
        self.assertAlmostEqual(right['timing']['arrival_ms'], 0.6, delta=0.3)    # right is 0.6 ms behind left
        call(h, 'measure_sweep', channel='sub', sweep_seconds=2.0)
        sub = h.worker.programs[-1][-1]
        self.assertEqual(sub['channels'], [2])
        self.assertLessEqual(sub['f2'], h.config.measure_policy.sub_sweep_max_hz)
        stereo = self.harness(worker=fakes.FakeWorker(configuration={
            'layout': 'stereo', 'left': 3, 'right': 4, 'sub': None, 'crossover_hz': 80, 'headroom_db': -6}))
        refused(self, stereo, 'measure_sweep', 'invalid_argument', channel='sub')
        refused(self, stereo, 'measure_sweep', 'invalid_argument', channel='sum')
        self.assertEqual(stereo.worker.programs, [])

    def test_direct_measurement_needs_no_grant_and_keeps_the_level_cap(self):
        h = self.harness(direct=True)
        h.worker.measure_grant, h.worker.measurement, h.worker.policy_status = False, False, 'absent'
        self.assertEqual(call(h, 'measure_sweep', channel='left', sweep_seconds=1.5)['channel'], 'left')
        self.assertIn('audio.measure.start_direct', h.worker.calls)
        self.assertNotIn('audio.measure.start', h.worker.calls)
        refused(self, h, 'measure_sweep', 'safety_limit', channel='left', level_dbfs=-11.0)
        self.assertEqual(len(h.worker.programs), 1)
        h.worker.policy_status = 'present'                         # the owner switched measurement off
        refused(self, h, 'measure_sweep', 'measurement_disabled', channel='left')

    def test_required_consent_is_the_workers_grant_not_an_argument(self):
        h = self.harness()
        for tool in ('measure_sweep', 'measure_level_check'):
            refused(self, h, tool, 'invalid_argument', channel='left', user_confirmed=True)
        h.worker.measure_grant = False
        for tool in ('measure_sweep', 'measure_level_check'):
            error = refused(self, h, tool, 'approval_required', channel='left')
            self.assertEqual(error.details['command'], 'sudo scripts/approve-audio-change measure')
        h.worker.measure_grant, h.worker.measurement = True, False
        error = refused(self, h, 'measure_sweep', 'measurement_disabled', channel='left')
        self.assertIn('"measurement": true', error.message)
        self.assertEqual(h.room.played, [])
        self.assertEqual(call(h, 'room_list_measurements')['measurements'], [])
        # A legacy "measure" record in the host directory is not what decides in worker mode.
        h.approve('measure')
        refused(self, h, 'measure_sweep', 'measurement_disabled', channel='left')
        refused(self, h, 'measure_sweep', 'safety_limit', channel='left', level_dbfs=-6.0)

    def test_failed_or_preempted_run_stores_nothing(self):
        h = self.harness()
        for outcome, code in ((('failed', 'measurement_child_exited', False), 'measurement_failed'),
                              (('aborted', 'measurement_preempted_by_play', False), 'measurement_aborted'),
                              (('complete', 'measurement_complete', True), 'measurement_failed')):
            h.worker.outcome = outcome
            with self.subTest(outcome=outcome):
                refused(self, h, 'measure_sweep', code, channel='left', sweep_seconds=1.5)
        self.assertEqual(call(h, 'room_list_measurements')['measurements'], [])
        self.assertEqual(h.room.recordings, 0)
        self.assertIsNone(measure.runtime(h.ctx).active)

    def test_measure_abort_stops_the_worker_run(self):
        h = self.harness()
        h.worker.polls_running = 10 ** 6
        out = {}

        def run():
            try:
                out['result'] = call(h, 'measure_sweep', channel='left', sweep_seconds=1.5)
            except OpsError as error:
                out['error'] = error

        thread = threading.Thread(target=run)
        thread.start()
        deadline = time.monotonic() + 10
        while h.worker.state != 'measuring' and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(refused(self, h, 'measure_sweep', 'busy', channel='right').details['hint'], 'measure_abort')
        self.assertTrue(call(h, 'measure_abort')['aborted'])
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(out['error'].code, 'measurement_aborted')
        self.assertIn('audio.measure.abort', h.worker.calls)
        self.assertEqual(h.worker.state, 'off')
        self.assertEqual(call(h, 'room_list_measurements')['measurements'], [])
        # A run left behind by a server that died is still abortable.
        h.worker.call('audio.measure.start', {'program': h.worker.programs[-1], 'bypass_correction': True})
        self.assertEqual(call(h, 'measure_abort')['scope'], 'device worker')
        self.assertEqual(h.worker.state, 'off')
        self.assertFalse(call(h, 'measure_abort')['aborted'])

    def test_level_check_steps_up_and_stops_at_the_workers_cap(self):
        h = self.harness(room=sim.default_room(noise_dbfs=-38.0),
                         measurement={'limits': {'sweep_level_max_dbfs': -12.0, 'max_duration_seconds': 60.0}})
        h.worker.measure_cap = -34.0                               # the root policy / approval allows less
        result = call(h, 'measure_level_check', channel='left')
        levels = [s['level_dbfs'] for s in result['steps']]
        self.assertEqual(levels[0], h.config.measure_policy.start_level_dbfs)
        self.assertGreater(len(levels), 1)
        self.assertLessEqual(max(levels), -34.0)
        self.assertEqual(result['stop_reason'], 'level_cap')
        self.assertEqual(result['chosen_level_dbfs'], levels[-1])
        self.assertTrue(all(h.worker.bypass))                      # the loudest case
        for played in h.room.played:
            self.assertLessEqual(max(played['peak_dbfs'].values()), -34.0 + 0.01)
        sweep = call(h, 'measure_sweep', channel='left', sweep_seconds=1.5)
        self.assertEqual(sweep['settings']['level_dbfs'], result['chosen_level_dbfs'])
        self.assertEqual(sweep['settings']['level_basis'], 'level_check')

    def test_verification_sweep_cannot_seed_a_new_correction(self):
        """The iteration bug: fit, apply, measure the corrected system, fit THAT, replace the filters."""
        h = self.harness()
        left = call(h, 'measure_sweep', channel='left', sweep_seconds=2.0)
        right = call(h, 'measure_sweep', channel='right', sweep_seconds=2.0)
        proposed = call(h, 'room_propose_peq', measurement_id=left['measurement_id'])
        self.assertTrue(proposed['filters'])
        first = call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        h.worker.approve(first['worker_proposal_id'])
        call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])
        verify = call(h, 'measure_sweep', channel='left', sweep_seconds=2.0, bypass_correction=False)
        self.assertEqual(verify['worker']['correction'], 'active')
        self.assertTrue(any('verification' in note for note in verify['notes']))
        call(h, 'room_confirm_correction', proposal_id=first['worker_proposal_id'])
        again = call(h, 'room_propose_peq', measurement_id=verify['measurement_id'])
        self.assertFalse(again['fitting_basis']['ok'])
        refused(self, h, 'room_apply_correction', 'verification_only_measurement', proposal_id=again['proposal_id'])
        # A fresh bypassed sweep, and the right channel measured before the left was applied, still are.
        fresh = call(h, 'measure_sweep', channel='left', sweep_seconds=2.0)
        self.assertEqual(fresh['worker']['correction'], 'bypassed')
        for measurement in (fresh, right):
            proposed = call(h, 'room_propose_peq', measurement_id=measurement['measurement_id'])
            self.assertTrue(proposed['fitting_basis']['ok'], proposed['fitting_basis'])
        self.assertEqual(call(h, 'room_apply_correction', proposal_id=proposed['proposal_id'])['status'],
                         'awaiting_human_approval')

    def test_status_and_legacy_option(self):
        h = self.harness()
        status = call(h, 'measure_status')
        self.assertEqual(status['mode'], 'worker')
        self.assertIn('device worker', status['how_it_plays'])
        self.assertEqual(status['channels'], ['left', 'right', 'sub', 'sum'])
        legacy = sim.harness(fakes, self)
        refused(self, legacy, 'measure_sweep', 'invalid_argument', channel='left', bypass_correction=False)


# ---- legacy mode: the ops server is the last gate ------------------------------------------
class Legacy(unittest.TestCase):
    def harness(self, approvals=('dsp',), **overrides):
        return fakes.Harness(self, {'allow_write': True, 'allow_playback': True, **overrides}, approvals=approvals)

    def test_websocket_writes_need_a_dsp_record(self):
        h = self.harness(approvals=())
        h.approve('measure')                                       # the wrong kind of record
        h.approve('dsp', minutes=5, now=time.time() - 3600)        # an expired one
        imported = call(h, 'room_import_measurement', channel='left',
                        text=fakes.rew_export(fakes.synthetic_response(peaks=[(63.0, 9.0, 0.15)])))
        proposal = call(h, 'room_propose_peq', measurement_id=imported['measurement_id'])['proposal_id']
        writes = {'dsp_update_peq': {'filter': 'peq_left_1', 'gain': -4},
                  'dsp_set_channel_delay': {'channel': 'sub', 'delay_ms': 2},
                  'dsp_set_channel_gain': {'channel': 'sub', 'gain_db': -2},
                  'room_apply_correction': {'proposal_id': proposal}}
        for name, args in writes.items():
            with self.subTest(tool=name):
                error = refused(self, h, name, 'approval_required', **args)
                self.assertEqual(error.details['command'], 'sudo scripts/approve-audio-change dsp')
        self.assertNotIn('set_config', h.camilla.events)
        self.assertFalse((h.state_dir / 'dsp-backups').exists())
        status = call(h, 'tuning_status')
        self.assertEqual((status['mode'], status['dsp_write_allowed'], status['measurement_allowed']),
                         ('legacy', False, True))
        h.approve('dsp')
        self.assertTrue(call(h, 'tuning_status')['dsp_write_allowed'])
        for name, args in writes.items():
            self.assertTrue(call(h, name, **args)['ok'], name)

    def test_quieter_is_free_louder_needs_the_human(self):
        h = self.harness(approvals=())
        self.assertTrue(call(h, 'dsp_set_mute', muted=True)['ok'])                 # mute: always
        self.assertTrue(call(h, 'dsp_set_main_volume', volume_db=-30.0)['ok'])     # down from -20: always
        refused(self, h, 'dsp_set_mute', 'approval_required', muted=False)
        refused(self, h, 'dsp_set_main_volume', 'approval_required', volume_db=-25.0)
        self.assertEqual((h.camilla.mute, h.camilla.volume), (True, -30.0))
        h.camilla.reachable = False                                                # unknown level: not "down"
        refused(self, h, 'dsp_set_main_volume', 'approval_required', volume_db=-60.0)
        h.camilla.reachable = True
        h.approve('dsp')
        call(h, 'dsp_set_mute', muted=False)
        call(h, 'dsp_set_main_volume', volume_db=-25.0)
        self.assertEqual((h.camilla.mute, h.camilla.volume), (False, -25.0))
        self.assertIsNone(dsp.pending(h.ctx))                      # volume and mute are not configuration trials

    def test_unconfirmed_change_is_restored_after_the_deadline(self):
        h = self.harness()
        original = json.loads(json.dumps(h.camilla.config))
        first = call(h, 'dsp_update_peq', filter='peq_left_1', gain=-6.0)
        self.assertEqual(first['trial']['confirm_within_seconds'], 300.0)
        second = call(h, 'dsp_set_channel_delay', channel='sub', delay_ms=3.0)
        self.assertEqual(second['trial']['restores_backup_id'], first['backup_id'])   # back to before the FIRST
        self.assertNotEqual(h.camilla.config, original)
        trial = call(h, 'tuning_status')['trial']
        self.assertEqual((trial['backup_id'], trial['changes']), (first['backup_id'], 2))
        self.assertEqual(dsp.revert_expired(h.ctx)['reverted'], False)             # still inside the window
        self.assertNotEqual(h.camilla.config, original)
        h.clock.advance(301)
        outcome = dsp.revert_expired(h.ctx)
        self.assertEqual((outcome['reverted'], outcome['restored_from']), (True, first['backup_id']))
        self.assertEqual(h.camilla.config, original)
        self.assertIsNone(dsp.pending(h.ctx))
        self.assertEqual(dsp.revert_expired(h.ctx), {'reverted': False, 'pending': False})
        self.assertEqual(h.ctx.backups.get(outcome['backup_id'])['tool'], 'dsp_trial_expired')

    def test_restore_at_server_start_and_before_the_next_write(self):
        h = self.harness()
        original = json.loads(json.dumps(h.camilla.config))
        call(h, 'dsp_update_peq', filter='peq_left_1', gain=-6.0)
        h.ctx._dsp_revert_timer.cancel()                           # the old server process is gone
        h.clock.advance(301)
        restarted = Context(h.config, h.ctx.clients, h.clock)      # what __main__ builds, then revert_expired
        restarted.approvals_owner_uid = os.getuid()
        self.assertTrue(dsp.revert_expired(restarted)['reverted'])
        self.assertEqual(h.camilla.config, original)
        # Without a restart the next write restores first, then applies on top of the restored state.
        call(h, 'dsp_update_peq', filter='peq_left_1', gain=-6.0)
        h.clock.advance(301)
        call(h, 'dsp_set_channel_delay', channel='sub', delay_ms=3.0)
        self.assertEqual(h.camilla.config['filters']['peq_left_1'], original['filters']['peq_left_1'])
        self.assertIn('ops_sub_delay', h.camilla.config['filters'])
        # The restore needs no approval record.
        h.revoke()
        h.clock.advance(301)
        self.assertTrue(dsp.revert_expired(h.ctx)['reverted'])
        self.assertEqual(h.camilla.config, original)

    def test_confirm_keeps_the_change_and_late_confirm_does_not(self):
        h = self.harness()
        original = json.loads(json.dumps(h.camilla.config))
        refused(self, h, 'dsp_confirm_change', 'no_trial_pending')
        call(h, 'dsp_update_peq', filter='peq_left_1', gain=-6.0)
        self.assertTrue(call(h, 'dsp_confirm_change')['confirmed'])
        h.clock.advance(3600)
        self.assertFalse(dsp.revert_expired(h.ctx)['reverted'])
        self.assertEqual(h.camilla.config['filters']['peq_left_1']['parameters']['gain'], -6.0)
        kept = json.loads(json.dumps(h.camilla.config))
        call(h, 'dsp_update_peq', filter='peq_left_1', gain=-9.0)
        h.clock.advance(301)
        error = refused(self, h, 'dsp_confirm_change', 'trial_expired')
        self.assertIn('restored_from', error.details)
        self.assertEqual(h.camilla.config, kept)
        self.assertNotEqual(kept, original)

    def test_restore_waits_while_camilladsp_is_down(self):
        h = self.harness()
        original = json.loads(json.dumps(h.camilla.config))
        call(h, 'dsp_update_peq', filter='peq_left_1', gain=-6.0)
        h.clock.advance(301)
        h.camilla.reachable = False
        with self.assertRaises(OpsError):
            dsp.revert_expired(h.ctx)
        self.assertIsNotNone(dsp.pending(h.ctx))                   # still owed
        refused(self, h, 'dsp_update_peq', 'camilladsp_unreachable', filter='peq_left_1', gain=-3.0)
        h.camilla.reachable = True
        self.assertTrue(dsp.revert_expired(h.ctx)['reverted'])
        self.assertEqual(h.camilla.config, original)

    def test_timer_restores_without_any_further_call(self):
        h = self.harness(limits={'confirm_seconds': 1})
        ctx = Context(h.config, h.ctx.clients, time.time)          # the timer compares against the wall clock
        ctx.approvals_owner_uid = os.getuid()
        original = json.loads(json.dumps(h.camilla.config))
        tools.call(ctx, 'dsp_update_peq', {'filter': 'peq_left_1', 'gain': -6.0})
        self.assertNotEqual(h.camilla.config, original)
        deadline = time.monotonic() + 10
        while h.camilla.config != original and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(h.camilla.config, original)
        self.assertIsNone(dsp.pending(ctx))

    def test_worker_tools_are_not_available_in_legacy_mode(self):
        h = self.harness()
        for tool in ('room_confirm_correction', 'room_revert_correction'):
            refused(self, h, tool, 'worker_not_configured', proposal_id=HEX)

    def test_approval_records_must_be_root_held(self):
        h = self.harness()
        os.chmod(h.approvals_dir, 0o777)                           # a directory anyone can write is no approval
        refused(self, h, 'dsp_update_peq', 'approval_required', filter='peq_left_1', gain=-4)
        os.chmod(h.approvals_dir, 0o755)
        h.ctx.approvals_owner_uid = os.getuid() + 1                # not owned by the trusted uid
        refused(self, h, 'dsp_update_peq', 'approval_required', filter='peq_left_1', gain=-4)
        self.assertEqual(approval.grants(h.ctx), [])
        self.assertNotIn('set_config', h.camilla.events)


# ---- direct DSP control in worker mode -----------------------------------------------------
BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6,
         'outputs': {'high_left': 1, 'high_right': 2, 'low_left': 3, 'low_right': 4},
         'crossover': {'tweeter_highpass_hz': 2500, 'type': 'LR4'}}
TWO_SUBS = {'schema': 2, 'layout': '2.2', 'headroom_db': -6, 'crossover_hz': 80,
            'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5, 'sub_2': 6}}
CUT = {'freq': 63, 'q': 4, 'gain': -5}
STEREO = {'layout': 'stereo', 'left': 1, 'right': 2, 'sub': None, 'crossover_hz': 80, 'headroom_db': -6}
WORKER_DSP_CALLS = {
    'dsp_set_crossover': {'frequency_hz': 90}, 'dsp_snapshot_list': {}, 'dsp_snapshot_save': {'name': 'Evening'},
    'dsp_snapshot_restore': {'id': 'a' * 32}, 'dsp_snapshot_delete': {'id': 'a' * 32}, 'dsp_preset_list': {},
    'dsp_preset_apply': {'preset': 'flat'}, 'dsp_ab_compare': {'action': 'start'},
    'dsp_identify_speaker': {'speaker': 'main_left'}}


class DirectDsp(unittest.TestCase):
    def harness(self, configuration=None, direct=True, **overrides):
        worker = fakes.FakeWorker(configuration=configuration)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return worker_harness(self, worker.use_dashboard(directory.name), direct=direct, **overrides)

    def unchanged(self, h, code, tool, **args):
        """The call is refused with ``code``, and nothing was applied or played."""
        before = (h.worker.revision, copy.deepcopy(h.worker.configuration), list(h.worker.identified))
        error = refused(self, h, tool, code, **args)
        self.assertEqual((h.worker.revision, h.worker.configuration, h.worker.identified), before)
        return error

    def applied(self, h, tool, **args):
        result = call(h, tool, **args)
        self.assertEqual((result['ok'], result['status']), (True, 'applied'), result)
        self.assertEqual(result['worker_proposal_id'], h.worker.proposal_id)
        self.assertEqual(result['config_revision'], h.worker.revision)
        self.assertIsNone(result['trial_expires_in_seconds'])
        self.assertEqual(h.camilla.events, [])                     # never the websocket
        audio_config.compile_graph(h.worker.configuration, '/dev/null')   # the worker can play it
        return result

    # -- EQ --
    def test_peq_add_change_replace_and_undo(self):
        h = self.harness()
        before = copy.deepcopy(h.worker.configuration)
        added = self.applied(h, 'dsp_update_peq', channel='left', **CUT)
        self.assertEqual(added['filters'], {'left': [{'filter': 'left_correction_0', **CUT}]})
        changed = self.applied(h, 'dsp_update_peq', filter='left_correction_0', gain=-3)
        self.assertEqual(h.worker.configuration['correction'], {'left': [{**CUT, 'gain': -3}], 'right': [], 'sub': []})
        # The returned name is the one in the compiled graph.
        graph = audio_config.compile_graph(h.worker.configuration, '/dev/null')
        self.assertIn('left_correction_0', graph['filters'])
        self.assertEqual(call(h, 'dsp_update_peq', filter='left_correction_0', gain=-3)['status'], 'unchanged')
        call(h, 'room_revert_correction', proposal_id=changed['worker_proposal_id'])
        self.assertEqual(h.worker.configuration['correction']['left'], [CUT])
        shelf = {'type': 'Highshelf', 'freq': 4000, 'q': .7, 'gain': -2}
        self.applied(h, 'dsp_update_peq', channel='left', filters=[CUT, shelf])
        self.assertEqual(h.worker.configuration['correction']['left'], [CUT, shelf])
        self.applied(h, 'dsp_update_peq', channel='left', filters=[])
        self.assertFalse(any(h.worker.configuration['correction'].values()))
        self.assertEqual({k: v for k, v in h.worker.configuration.items() if k != 'correction'}, before)

    def test_peq_refuses_boost_and_values_outside_the_worker_limits(self):
        h = self.harness()
        self.applied(h, 'dsp_update_peq', channel='left', **CUT)
        shelf = {'type': 'Lowshelf', 'freq': 100, 'q': .7, 'gain': -3}
        for args in ({'channel': 'left', **CUT, 'gain': .1}, {'filter': 'left_correction_0', 'gain': 3},
                     {'channel': 'left', 'filters': [{**shelf, 'gain': 1}]},
                     {'channel': 'left', **shelf, 'type': 'Highshelf', 'freq': 4000, 'gain': 2},
                     {'channel': 'left', **CUT, 'gain': -13}, {'channel': 'left', **CUT, 'freq': 1500},
                     {'channel': 'left', **CUT, 'q': .4}, {'channel': 'sub', **CUT, 'freq': 301},
                     {'channel': 'left', **shelf, 'q': 1},         # a resonant shelf rises above 0 dB
                     {'channel': 'left', 'filters': [CUT] * 7}, {'channel': 'left', 'filters': [shelf, shelf]}):
            with self.subTest(args=args):
                self.unchanged(h, 'safety_limit', 'dsp_update_peq', **args)
        for code, args in (
                ('not_found', {'filter': 'peq_left_1', 'gain': -4}), ('not_found', {'filter': 'left_correction_5', 'gain': -4}),
                ('channel_not_routed', {'channel': 'high_left', **CUT}),
                ('invalid_argument', {'channel': 'left', 'gain': -4}), ('invalid_argument', {'gain': -4}),
                ('invalid_argument', {'filter': 'left_correction_0'}), ('invalid_argument', {'filters': []}),
                ('invalid_argument', {'filter': 'left_correction_0', 'channel': 'right', 'gain': -4}),
                ('invalid_argument', {'channel': 'left', 'filters': [], 'gain': -4}),
                ('invalid_argument', {'channel': 'sub', 'type': 'Highshelf', 'freq': 200, 'q': .7, 'gain': -2}),
                ('invalid_argument', {'channel': 'left', **CUT, 'type': 'Free'}), ('invalid_argument', {})):
            with self.subTest(args=args):
                self.unchanged(h, code, 'dsp_update_peq', **args)

    def test_peq_on_a_channel_with_two_speakers(self):
        h = self.harness(TWO_SUBS)
        self.applied(h, 'dsp_update_peq', channel='sub', **CUT)
        self.assertEqual(h.worker.configuration['correction'], {'sub_1': [CUT], 'sub_2': [CUT]})
        self.applied(h, 'dsp_update_peq', filter='sub_2_correction_0', gain=-2)
        self.assertEqual(h.worker.configuration['correction'], {'sub_1': [CUT], 'sub_2': [{**CUT, 'gain': -2}]})
        # Changing only the frequency would leave two different filters under one name.
        self.unchanged(h, 'invalid_argument', 'dsp_update_peq', filter='sub_correction_0', freq=50)

    # -- level and delay --
    def test_delay_and_gain_are_absolute_and_touch_one_channel(self):
        h = self.harness()
        self.applied(h, 'dsp_set_channel_delay', channel='sub', delay_ms=2.5)
        self.applied(h, 'dsp_set_channel_gain', channel='sub', gain_db=-3)
        self.assertEqual(h.worker.configuration['sub_alignment'], {'trim_db': -3, 'delay_ms': 2.5, 'invert': False})
        self.assertNotIn('mains_alignment', h.worker.configuration)
        result = self.applied(h, 'dsp_set_channel_gain', channel='left', gain_db=-1)
        self.assertEqual({role: v['trim_db'] for role, v in result['alignment'].items()},
                         {'main_left': -1, 'main_right': 0, 'sub_1': -3})
        self.applied(h, 'dsp_set_channel_gain', channel='left', gain_db=0)
        self.assertEqual(call(h, 'dsp_set_channel_delay', channel='sub', delay_ms=2.5)['status'], 'unchanged')
        for tool, args in (('dsp_set_channel_gain', {'gain_db': .5}), ('dsp_set_channel_gain', {'gain_db': -24.5}),
                           ('dsp_set_channel_gain', {'gain_db': -60}), ('dsp_set_channel_delay', {'delay_ms': -.1}),
                           ('dsp_set_channel_delay', {'delay_ms': 20.1})):
            with self.subTest(tool=tool, args=args):
                self.unchanged(h, 'safety_limit', tool, channel='left', **args)
        self.unchanged(h, 'channel_not_routed', 'dsp_set_channel_gain', channel='sub_2', gain_db=-1)

    def test_operator_limits_tighten_the_worker_path(self):
        h = self.harness(limits={'min_gain_db': -4, 'delay_max_ms': 1, 'channel_gain_min_db': -2,
                                 'max_filters_per_channel': 1},
                         room_correction={'max_filters': 1},       # may not exceed max_filters_per_channel
                         measurement={'limits': {'sweep_level_max_dbfs': -35, 'start_level_dbfs': -50}})
        self.unchanged(h, 'safety_limit', 'dsp_update_peq', channel='left', **CUT)
        self.unchanged(h, 'safety_limit', 'dsp_set_channel_delay', channel='sub', delay_ms=2)
        self.unchanged(h, 'safety_limit', 'dsp_set_channel_gain', channel='sub', gain_db=-3)
        self.applied(h, 'dsp_update_peq', channel='left', **{**CUT, 'gain': -4})
        self.unchanged(h, 'safety_limit', 'dsp_update_peq', channel='left', **{**CUT, 'gain': -4})
        self.unchanged(h, 'safety_limit', 'dsp_identify_speaker', speaker='main_left', level_dbfs=-30)
        self.assertEqual(call(h, 'dsp_identify_speaker', speaker='main_left')['level_dbfs'], -35)   # the default follows

    # -- crossover --
    def test_subwoofer_crossover(self):
        h = self.harness()
        self.applied(h, 'dsp_set_crossover', mains_highpass_hz=100)
        self.assertEqual(h.worker.configuration['crossover'], {'mains_highpass_hz': 100, 'sub_lowpass_hz': 80})
        self.applied(h, 'dsp_set_crossover', frequency_hz=90)
        self.assertEqual(h.worker.configuration['crossover_hz'], 90)
        self.assertNotIn('crossover', h.worker.configuration)
        for args in ({'frequency_hz': 39}, {'frequency_hz': 161}, {'sub_lowpass_hz': 201}, {'mains_highpass_hz': 20}):
            with self.subTest(args=args):
                self.unchanged(h, 'safety_limit', 'dsp_set_crossover', **args)
        for args in ({}, {'frequency_hz': 90, 'sub_lowpass_hz': 90}, {'frequency_hz': 90, 'tweeter_highpass_hz': 2000},
                     {'crossover_type': 'LR8'}, {'frequency_hz': 'low'}):
            with self.subTest(args=args):
                self.unchanged(h, 'invalid_argument', 'dsp_set_crossover', **args)
        self.unchanged(h, 'not_biamp', 'dsp_set_crossover', tweeter_highpass_hz=3000)
        self.unchanged(self.harness(STEREO), 'no_sub_routed', 'dsp_set_crossover', frequency_hz=90)

    def test_biamp_crossover_keeps_the_tweeter_floor(self):
        h = self.harness(BIAMP)
        result = self.applied(h, 'dsp_set_crossover', tweeter_highpass_hz=3000, crossover_type='BW4')
        self.assertEqual(h.worker.configuration['crossover'], {'tweeter_highpass_hz': 3000, 'type': 'BW4'})
        self.assertEqual((result['floor_hz'], result['lowered']), (800, False))
        self.unchanged(h, 'safety_limit', 'dsp_set_crossover', tweeter_highpass_hz=799)
        self.unchanged(h, 'safety_limit', 'dsp_set_crossover', woofer_lowpass_hz=399)
        h.worker.tweeter_floor = 2000                              # the owner raised it
        error = self.unchanged(h, 'safety_limit', 'dsp_set_crossover', tweeter_highpass_hz=1999)
        self.assertEqual((error.details['reason'], error.details['minimum']), ('tweeter_below_protection_floor', 2000))
        self.assertTrue(self.applied(h, 'dsp_set_crossover', tweeter_highpass_hz=2000)['lowered'])
        self.unchanged(h, 'no_sub_routed', 'dsp_set_crossover', frequency_hz=80)

    # -- snapshots --
    def test_snapshots(self):
        h = self.harness()
        saved = call(h, 'dsp_snapshot_save', name='Before', note='flat')
        self.assertTrue(saved['ok'])
        self.assertEqual(self.unchanged(h, 'snapshot_name_taken', 'dsp_snapshot_save', name='before').code,
                         'snapshot_name_taken')
        original = copy.deepcopy(h.worker.configuration)
        self.applied(h, 'dsp_update_peq', channel='left', **CUT)
        self.applied(h, 'dsp_set_channel_gain', channel='sub', gain_db=-4)
        listed = call(h, 'dsp_snapshot_list')['snapshots']
        self.assertEqual([(s['id'], s['matches_active'], s['compatible']) for s in listed], [(saved['id'], False, True)])
        result = self.applied(h, 'dsp_snapshot_restore', id=saved['id'])
        self.assertEqual((h.worker.configuration, result['snapshot']['name']), (original, 'Before'))
        self.assertEqual(call(h, 'dsp_snapshot_restore', id=saved['id'])['status'], 'unchanged')
        call(h, 'room_revert_correction', proposal_id=result['worker_proposal_id'])
        self.assertEqual(h.worker.configuration['sub_alignment']['trim_db'], -4)
        self.assertTrue(call(h, 'dsp_snapshot_delete', id=saved['id'])['deleted'])
        self.assertEqual(call(h, 'dsp_snapshot_list')['snapshots'], [])
        for tool in ('dsp_snapshot_restore', 'dsp_snapshot_delete'):
            self.unchanged(h, 'snapshot_not_found', tool, id=saved['id'])
            self.unchanged(h, 'invalid_argument', tool, id='../x')

    def test_a_snapshot_never_changes_the_speaker_setup(self):
        h = self.harness(BIAMP)
        saved = call(h, 'dsp_snapshot_save', name='Low corner')
        self.applied(h, 'dsp_set_crossover', tweeter_highpass_hz=4000)
        error = self.unchanged(h, 'snapshot_not_compatible', 'dsp_snapshot_restore', id=saved['id'])
        self.assertEqual(error.details['differs'], ['tweeter_highpass'])

    # -- presets --
    def test_presets(self):
        h = self.harness()
        saved = {'id': 'c' * 32, 'profile': {'name': 'Mine', 'sub_trim': -2, 'peq_bypass': False, 'crossover_hz': 90,
                 'channels': {c: {'gain': 0, 'mute': False, 'delay_ms': 0, 'invert': False, 'peq': []}
                              for c in ('left', 'right', 'sub')}}}
        h.worker.profiles[saved['id']] = saved
        listed = {p['id']: p['kind'] for p in call(h, 'dsp_preset_list')['presets']}
        self.assertEqual((listed['flat'], listed['builtin:late-night'], listed['c' * 32]), ('builtin', 'builtin', 'saved'))
        result = self.applied(h, 'dsp_preset_apply', preset='builtin:late-night')
        self.assertEqual((result['preset'], result['notes']), ('builtin:late-night', []))
        self.applied(h, 'dsp_preset_apply', preset='flat')
        self.assertFalse(any((h.worker.configuration.get('correction') or {}).values()))
        self.applied(h, 'dsp_preset_apply', preset='c' * 32)
        self.assertEqual((h.worker.configuration['crossover_hz'], h.worker.configuration['sub_alignment']['trim_db']),
                         (90, -2))
        self.unchanged(h, 'unknown_preset', 'dsp_preset_apply', preset='builtin:loud')
        self.unchanged(h, 'not_found', 'dsp_preset_apply', preset='d' * 32)
        saved['profile']['channels']['left']['gain'] = 3           # a saved boost is refused, not clamped
        self.unchanged(h, 'preset_not_supported', 'dsp_preset_apply', preset='c' * 32)

    # -- A/B --
    def test_ab_toggle_keep_and_revert(self):
        h = self.harness()
        a = copy.deepcopy(h.worker.configuration)
        self.unchanged(h, 'nothing_to_compare', 'dsp_ab_compare', action='start')
        for action in ('toggle', 'keep', 'revert'):
            self.unchanged(h, 'no_comparison', 'dsp_ab_compare', action=action)
        for action in ('swap', '', 'A', None):
            self.unchanged(h, 'invalid_argument', 'dsp_ab_compare', action=action)
        self.applied(h, 'dsp_update_peq', channel='left', **CUT)
        b, revision = copy.deepcopy(h.worker.configuration), h.worker.revision
        started = call(h, 'dsp_ab_compare', action='start')
        self.assertEqual((started['active'], list(started['diff']), h.worker.revision), ('b', ['correction'], revision))
        self.assertEqual((self.applied(h, 'dsp_ab_compare', action='toggle')['active'], h.worker.configuration), ('a', a))
        self.assertEqual(call(h, 'dsp_ab_compare', action='start')['active'], 'a')      # A stays A on a second start
        self.assertEqual((self.applied(h, 'dsp_ab_compare', action='toggle')['active'], h.worker.configuration), ('b', b))
        reverted = self.applied(h, 'dsp_ab_compare', action='revert')
        self.assertEqual((reverted['active'], reverted['comparison_open'], h.worker.configuration), ('a', False, a))
        self.unchanged(h, 'no_comparison', 'dsp_ab_compare', action='toggle')
        call(h, 'dsp_ab_compare', action='start')                                       # now b (previous) against a
        self.applied(h, 'dsp_ab_compare', action='toggle')
        revision = h.worker.revision
        kept = call(h, 'dsp_ab_compare', action='keep')
        self.assertEqual((kept['status'], kept['comparison_open'], h.worker.configuration, h.worker.revision),
                         ('unchanged', False, b, revision))

    def test_ab_ends_when_something_else_changed(self):
        h = self.harness()
        self.applied(h, 'dsp_update_peq', channel='left', **CUT)
        call(h, 'dsp_ab_compare', action='start')
        self.applied(h, 'dsp_set_channel_gain', channel='sub', gain_db=-1)
        self.unchanged(h, 'comparison_changed', 'dsp_ab_compare', action='revert')
        self.unchanged(h, 'no_comparison', 'dsp_ab_compare', action='toggle')
        (h.state_dir / 'ab-compare.json').write_text('{broken')
        self.unchanged(h, 'no_comparison', 'dsp_ab_compare', action='toggle')

    # -- identify --
    def test_identify_level_ceiling_and_refusals(self):
        h = self.harness()
        self.assertEqual(call(h, 'dsp_identify_speaker', speaker='sub_1', level_dbfs=-20)['status'], 'playing')
        self.assertEqual(call(h, 'dsp_identify_speaker', speaker='main_left')['level_dbfs'], -30)
        self.assertEqual(h.worker.identified, [('sub_1', -20.0), ('main_left', -30.0)])
        for level in (-19.9, -12, 0, -91):
            self.unchanged(h, 'safety_limit', 'dsp_identify_speaker', speaker='main_left', level_dbfs=level)
        self.unchanged(h, 'invalid_argument', 'dsp_identify_speaker', speaker='left')
        self.unchanged(h, 'invalid_argument', 'dsp_identify_speaker', speaker='main_left', freq=5000)
        self.assertEqual(self.unchanged(h, 'worker_rejected', 'dsp_identify_speaker', speaker='high_left')
                         .details['reason'], 'role_not_routed')
        h.worker.measure_cap = -40                                 # a lower cap in the owner policy
        self.unchanged(h, 'safety_limit', 'dsp_identify_speaker', speaker='main_left')
        h.worker.measure_cap, h.worker.state = -12.0, 'playing'
        self.unchanged(h, 'stack_busy', 'dsp_identify_speaker', speaker='main_left')
        off = self.harness(allow_measure=False)
        self.unchanged(off, 'write_disabled', 'dsp_identify_speaker', speaker='main_left')

    # -- the worker says no, or nothing --
    def test_worker_refusals(self):
        h = self.harness()
        h.worker.hardware_apply = False
        self.unchanged(h, 'hardware_apply_disabled', 'dsp_set_channel_gain', channel='sub', gain_db=-1)
        saved = call(h, 'dsp_snapshot_save', name='Now')           # changes no sound
        h.worker.hardware_apply = True
        self.applied(h, 'dsp_set_channel_gain', channel='sub', gain_db=-1)
        h.worker.hardware_apply = False
        self.unchanged(h, 'hardware_apply_disabled', 'dsp_snapshot_restore', id=saved['id'])
        h.worker.hardware_apply = True
        h.worker.trial = {'proposal_id': HEX, 'seconds_remaining': 60.0}
        for tool, args in (('dsp_update_peq', {'channel': 'left', **CUT}), ('dsp_ab_compare', {'action': 'start'}),
                           ('dsp_snapshot_restore', {'id': saved['id']})):
            error = self.unchanged(h, 'trial_pending', tool, **args)
            self.assertNotIn('dsp_revert', json.dumps(error.payload()))   # no tool this server does not have
        h.worker.trial, h.worker.reachable = None, False
        for tool, args in (('dsp_set_crossover', {'frequency_hz': 90}), ('dsp_snapshot_save', {'name': 'x'}),
                           ('dsp_ab_compare', {'action': 'start'}), ('dsp_identify_speaker', {'speaker': 'main_left'})):
            self.unchanged(h, 'worker_unavailable', tool, **args)

    def test_a_change_in_between_is_never_overwritten(self):
        h = self.harness()
        real = h.worker.call

        def racing(operation, args=None):
            if operation == 'audio.config.propose':                # somebody else applies something first
                h.worker.configuration = {**h.worker.configuration, 'headroom_db': -20}
                h.worker.revision += 1
            return real(operation, args)
        h.worker.call = racing
        refused(self, h, 'dsp_set_channel_gain', 'stale_proposal', channel='sub', gain_db=-1)
        self.assertEqual(h.worker.configuration['headroom_db'], -20)
        self.assertNotIn('audio.config.apply_direct', h.worker.calls)

    def test_a_lost_apply_reply_is_read_back(self):
        for arrived in (True, False):
            with self.subTest(arrived=arrived):
                h = self.harness()
                real = h.worker.call

                def lossy(operation, args=None, real=real, arrived=arrived):
                    if operation == 'audio.config.apply_direct':
                        if arrived:
                            real(operation, args)
                        raise OpsError('worker_unavailable', 'no reply', cause='no_reply', operation=operation)
                    return real(operation, args)
                h.worker.call = lossy
                if arrived:
                    result = self.applied(h, 'dsp_set_channel_gain', channel='sub', gain_db=-1)
                    self.assertIn('read back', result['notes'][-1])
                else:
                    error = refused(self, h, 'dsp_set_channel_gain', 'worker_unavailable', channel='sub', gain_db=-1)
                    self.assertEqual(error.details['outcome'], 'unknown')

    # -- the operator's switches --
    def test_require_approval_covers_every_change(self):
        h = self.harness(direct=False)
        saved = call(h, 'dsp_snapshot_save', name='Now')
        for tool, args in (('dsp_update_peq', {'channel': 'left', **CUT}),
                           ('dsp_set_channel_delay', {'channel': 'sub', 'delay_ms': 1}),
                           ('dsp_set_channel_gain', {'channel': 'sub', 'gain_db': -1}),
                           ('dsp_set_crossover', {'frequency_hz': 90}), ('dsp_preset_apply', {'preset': 'builtin:late-night'})):
            with self.subTest(tool=tool):
                revision = h.worker.revision
                waiting = call(h, tool, **args)
                self.assertEqual((waiting['ok'], waiting['status']), (False, 'awaiting_human_approval'))
                self.assertIn(waiting['worker_proposal_id'], waiting['command'])
                self.assertEqual(h.worker.revision, revision)
                h.worker.approve(waiting['worker_proposal_id'])
                result = call(h, tool, **args)
                self.assertEqual((result['status'], result['trial_expires_in_seconds']), ('applied', 600.0))
                call(h, 'room_confirm_correction', proposal_id=result['worker_proposal_id'])
        started = call(h, 'dsp_ab_compare', action='start')
        waiting = call(h, 'dsp_ab_compare', action='revert')
        self.assertEqual((waiting['status'], waiting['active']), ('awaiting_human_approval', started['active']))
        self.unchanged(h, 'not_available_with_approval', 'dsp_snapshot_restore', id=saved['id'])
        self.unchanged(h, 'not_available_with_approval', 'dsp_identify_speaker', speaker='main_left')
        self.assertNotIn('audio.config.apply_direct', h.worker.calls)

    def test_worker_tools_need_worker_mode(self):
        h = fakes.Harness(self)
        for tool, args in WORKER_DSP_CALLS.items():
            with self.subTest(tool=tool):
                refused(self, h, tool, 'worker_not_configured', **args)
        self.assertEqual(h.camilla.events, [])
        # The websocket path has no lists and no shelves, and still needs a filter name.
        for args in ({'channel': 'left', 'filters': []}, {'channel': 'left', **CUT},
                     {'filter': 'peq_left_1', 'type': 'Lowshelf'}):
            refused(self, h, 'dsp_update_peq', 'invalid_argument', **args)
        self.assertTrue(call(h, 'dsp_update_peq', filter='peq_left_1', gain=-4)['ok'])
        self.assertTrue(call(h, 'dsp_set_channel_delay', channel='sub', delay_ms=2)['ok'])
        self.assertTrue(call(h, 'dsp_set_channel_gain', channel='sub', gain_db=-2)['ok'])

    def test_no_argument_reaches_the_limiter_or_names_a_foreign_tool(self):
        names = set(tools.TOOL_NAMES)
        for tool in (*WORKER_DSP_CALLS, 'dsp_update_peq', 'dsp_set_channel_delay', 'dsp_set_channel_gain'):
            self.assertNotIn('limiter', json.dumps(tools.BY_NAME[tool].schema))
        foreign = set(REGISTRY.names()) - names
        for hint in WORKER_HINTS.values():
            said = set(re.findall(r'[a-z]+(?:_[a-z]+)+', worker_dsp.advice(hint).replace(
                worker_dsp.ADVICE['audio_layout_apply'], '')))
            self.assertFalse(said & foreign, hint)


class Descriptions(unittest.TestCase):
    def test_no_tool_accepts_a_consent_argument(self):
        for tool in tools.TOOLS:
            self.assertNotIn('user_confirmed', json.dumps(tool.schema), tool.name)
        described = {d['name']: d for d in tools.describe(fakes.Harness(self).config)}
        for name in ('room_confirm_correction', 'room_revert_correction', 'dsp_confirm_change'):
            self.assertEqual(described[name]['access'], tools.WRITE)
            self.assertFalse(described[name]['annotations']['readOnlyHint'])
        self.assertEqual(described['tuning_status']['access'], tools.READ)
        self.assertIn('bypass_correction', described['measure_sweep']['inputSchema']['properties'])

    def test_busy_errors_carry_the_abort_hint(self):
        h = fakes.Harness(self, {'allow_write': True})
        original = h.ctx.exclusive
        h.ctx.exclusive = lambda timeout=0.05: original(timeout)
        h.ctx._thread_lock.acquire()                               # another write is in progress
        self.addCleanup(h.ctx._thread_lock.release)
        error = refused(self, h, 'dsp_update_peq', 'busy', filter='peq_left_1', gain=-4)
        self.assertEqual(error.details['hint'], 'measure_abort')

    def test_example_configuration_is_legacy_and_names_the_new_sections(self):
        example = json.loads((ROOT / 'config/ops-mcp.example.json').read_text())
        self.assertIsNone(example['worker']['url'])
        self.assertEqual(example['approvals_dir'], '/var/lib/garage-audio/approvals')
        self.assertEqual(example['limits']['confirm_seconds'], 300)
        config = Config(_merge(DEFAULT, {k: v for k, v in example.items() if not k.startswith('_comment')}))
        self.assertFalse(config.worker_mode)


if __name__ == '__main__':
    unittest.main()
