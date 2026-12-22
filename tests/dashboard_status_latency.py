"""Live status must not wait behind slow Music Assistant or audio worker calls."""
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import application as application_module
from garage_audio.application import Application
from garage_audio.webserver import Server

SLOW = 10       # seconds the fake call would take; released early once the assertion is made
LIMIT = .25
STATUS = {'state': 'off', 'device_mode': 'file', 'device_open': False, 'physical_verified': False}


class LatencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        environment = patch.dict(os.environ, {'GARAGE_DEPLOYMENT_MODE': 'docker'})
        environment.start()
        self.addCleanup(environment.stop)
        self.entered, self.release = threading.Event(), threading.Event()
        self.slow_operation = None
        worker = patch.object(application_module.audio_public, 'request', self.worker)
        worker.start()
        self.addCleanup(worker.stop)
        # Readiness hashes and runs a pinned binary; it is not what these tests time.
        readiness = patch.object(application_module.measurement_route, 'readiness', return_value={})
        readiness.start()
        self.addCleanup(readiness.stop)
        self.app = Application(self.tmp.name)
        self.addCleanup(self.app.agent_harness.close)

    def wait_slowly(self):
        self.entered.set()
        self.release.wait(SLOW)

    def worker(self, operation, arguments=None):
        if operation == self.slow_operation:
            self.wait_slowly()
        return dict(STATUS)

    def start(self, operation, args):
        result = []
        thread = threading.Thread(target=lambda: result.append(self.app.execute(operation, args)), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.release.set)
        self.assertTrue(self.entered.wait(5))
        return thread, result

    def timed(self, operation, args=None, app=None):
        """Run in a thread so that a regression fails here instead of waiting out SLOW."""
        result = []
        thread = threading.Thread(target=lambda: result.append((app or self.app).execute(operation, args or {})), daemon=True)
        began = time.monotonic()
        thread.start()
        thread.join(2)
        elapsed = time.monotonic() - began
        self.assertLess(elapsed, LIMIT, operation)
        self.assertTrue(result[0]['ok'], result)
        return result[0]['result']

    def test_status_and_silence_during_slow_worker_call(self):
        self.slow_operation = 'audio.config.apply'
        slow, result = self.start('audio.config.apply', {'proposal_id': 'a' * 64})
        for operation in ('audio.status', 'status', 'audio.config.get', 'audio.measure.status', 'audio.stop', 'audio.pause'):
            with self.subTest(operation=operation):
                self.timed(operation)
        self.assertEqual(self.timed('audio.status'), STATUS)
        self.assertTrue(slow.is_alive(), 'the slow call must still have been in progress')
        self.release.set()
        slow.join(5)
        self.assertTrue(result[0]['ok'], result)

    def test_status_during_slow_music_assistant_call(self):
        def slow_setup(operation, args, app):
            self.wait_slowly()
            return {}
        with patch.object(application_module.spotify_setup, 'execute', slow_setup):
            slow, _ = self.start('setup.spotify.begin', {})
            self.timed('audio.status')
            self.assertTrue(slow.is_alive())

    def test_status_over_http_and_from_a_second_process_lock(self):
        server = Server(('127.0.0.1', 0), self.app, 'ISOLATED-LATENCY-FIXTURE-TOKEN', self.tmp.name)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host = f'127.0.0.1:{server.server_address[1]}'

        def post(path, body, headers):
            connection = http.client.HTTPConnection(host, timeout=2)
            connection.request('POST', path, json.dumps(body), {
                'Origin': 'http://' + host, 'Content-Type': 'application/json', **headers})
            response = connection.getresponse()
            value = json.loads(response.read()), response.getheader('Set-Cookie')
            connection.close()
            return value

        reply, cookie = post('/api/login', {'token': 'ISOLATED-LATENCY-FIXTURE-TOKEN'}, {})
        headers = {'Cookie': cookie.split(';')[0], 'X-CSRF-Token': reply['result']['csrf']}
        self.slow_operation = 'audio.config.apply'
        slow, _ = self.start('audio.config.apply', {'proposal_id': 'a' * 64})
        began = time.monotonic()
        reply, _ = post('/api/operations', {'operation': 'audio.status', 'args': {}}, headers)
        self.assertLess(time.monotonic() - began, LIMIT)
        self.assertEqual(reply['result'], STATUS)
        # A separate Application has its own thread lock, so only the flock is shared.
        other = Application(self.tmp.name)
        self.addCleanup(other.agent_harness.close)
        self.timed('audio.status', app=other)
        self.assertTrue(slow.is_alive())

    def test_slow_status_does_not_delay_a_write(self):
        self.slow_operation = 'audio.status'
        slow, _ = self.start('audio.status', {})
        self.timed('rooms.create', {'name': 'Synthetic room'})
        self.assertTrue(slow.is_alive())

    def test_writes_still_serialize_and_report_version_conflict(self):
        room = self.timed('rooms.create', {'name': 'Synthetic room'})
        self.slow_operation = 'audio.config.apply'
        slow, _ = self.start('audio.config.apply', {'proposal_id': 'a' * 64})
        results = []
        edits = [threading.Thread(target=lambda n=n: results.append(self.app.execute(
            'rooms.update', {'id': room['id'], 'expected_version': 1, 'name': f'Edit {n}'}))) for n in range(6)]
        for thread in edits:
            thread.start()
        time.sleep(.2)
        self.assertEqual(results, [], 'writes must still wait for the application lock')
        self.release.set()
        for thread in edits:
            thread.join(10)
        slow.join(5)
        self.assertEqual(sorted(r['error']['code'] if r['error'] else 'ok' for r in results),
                         ['ok'] + ['version_conflict'] * 5)
        self.assertEqual(self.timed('rooms.get', {'id': room['id']})['version'], 2)


if __name__ == '__main__':
    unittest.main()
