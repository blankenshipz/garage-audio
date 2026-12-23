"""Login throttling, session capacity, authorities, HTTPS origins and /healthz over real HTTP."""
import http.client
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# agent_runtime.py installs the stand-in for jsonschema when that package is missing.
_spec = importlib.util.spec_from_file_location('dashboard_sessions_agent_fixtures', Path(__file__).with_name('agent_runtime.py'))
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))

from garage_audio.webserver import LoginThrottle, Server, validate_authority
from tests.speaker_browser_fixture import AppFixture

TOKEN = 'ISOLATED-SESSION-FIXTURE-TOKEN'
PROXY = 'garage.example.test'            # HTTPS on 443: browsers send no port
PROXY_PORT = 'garage.example.test:8443'
TAILSCALE = '100.64.0.10:8098'
NAME = 'audio-box:8098'


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class HttpCase(unittest.TestCase):
    authorities = ()
    https = ()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        local = '127.0.0.1:8098'
        self.server = Server(('127.0.0.1', 0), AppFixture(), TOKEN, self.tmp.name,
                             [local, *self.authorities], https_authorities=self.https)
        self.host = local
        self.clock = Clock()
        self.server.login_throttle = LoginThrottle(self.clock)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, *, host=None, origin=None, method=None, headers=None):
        host = host or self.host
        sent = {'Host': host, 'Content-Type': 'application/json'}
        if body is not None:
            sent['Origin'] = 'http://' + host
        if origin is not None:
            sent['Origin'] = origin
        sent.update(headers or {})
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        try:
            connection.request(method or ('GET' if body is None else 'POST'), path,
                               None if body is None else json.dumps(body), sent)
            response = connection.getresponse()
            data = response.read()
            return response.status, json.loads(data) if data else None, response.headers
        finally:
            connection.close()

    def login(self, token=TOKEN, **options):
        return self.call('/api/login', {'token': token}, **options)


class SessionTests(HttpCase):
    def test_login_reports_operator_role(self):
        status, reply, headers = self.login()
        self.assertEqual(status, 200)
        self.assertEqual({k: v for k, v in reply['result'].items() if k != 'csrf'},
                         {'role': 'automation', 'access_mode': 'token', 'can_mutate': True})
        self.assertNotIn('Secure', headers['Set-Cookie'])

    def test_capacity_drops_expired_then_oldest_only(self):
        _, first, headers = self.login()
        cookie = headers['Set-Cookie'].split(';')[0]
        now = time.time()

        def synthetic(expires):
            return {'csrf': 'x', 'expires': expires, 'role': 'automation', 'access_mode': 'token'}

        self.server.sessions.update({'expired': synthetic(now - 1), 'oldest': synthetic(now + 60),
                                     **{f's{i}': synthetic(now + 100 + i) for i in range(125)}})
        self.assertEqual(len(self.server.sessions), 128)
        self.assertEqual(self.login()[0], 200)       # the expired entry makes room
        self.assertNotIn('expired', self.server.sessions)
        self.assertIn('oldest', self.server.sessions)
        self.assertEqual(len(self.server.sessions), 128)
        self.assertEqual(self.login()[0], 200)       # now exactly one live session goes
        self.assertNotIn('oldest', self.server.sessions)
        self.assertEqual(len(self.server.sessions), 128)
        self.assertTrue(all(f's{i}' in self.server.sessions for i in range(125)))
        status, reply, _ = self.call('/api/session', headers={'Cookie': cookie})
        self.assertEqual((status, reply['result']['csrf']), (200, first['result']['csrf']))

    def test_login_throttled_with_retry_after_then_recovers(self):
        for _ in range(LoginThrottle.FREE_FAILURES + 1):
            self.assertEqual(self.login('wrong')[0], 401)
        status, reply, headers = self.login()        # even the right token waits
        self.assertEqual((status, reply['error']['code']), (429, 'login_throttled'))
        self.assertEqual(headers['Retry-After'], '2')
        self.assertFalse(self.server.sessions)
        self.clock.now += 2
        self.assertEqual(self.login()[0], 200)
        self.assertFalse(self.server.login_throttle.sources)
        self.assertEqual(self.login('wrong')[0], 401)  # the counter started again
        self.assertEqual(self.login()[0], 200)

    def test_healthz_is_liveness_only(self):
        status, reply, headers = self.call('/healthz')
        self.assertEqual((status, reply), (200, {'ok': True}))
        self.assertIsNone(headers['Set-Cookie'])
        self.assertFalse(self.server.sessions)
        status, reply, headers = self.call('/healthz', method='HEAD')
        self.assertEqual((status, reply, headers['Content-Length']), (200, None, '12'))
        for method in ('GET', 'HEAD'):
            self.assertEqual(self.call('/healthz', host='rebind.example.test:8098', method=method)[0], 403)
        self.assertEqual(self.call('/api/status', method='HEAD')[0], 404)


class ThrottleTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.throttle = LoginThrottle(self.clock)

    def wrong(self, source):
        return self.throttle.attempt(source, lambda: False)

    def test_backoff_grows_to_a_limit_and_sources_are_independent(self):
        delays = []
        for _ in range(LoginThrottle.FREE_FAILURES):
            self.assertEqual(self.wrong('10.0.0.1'), (False, 0))
        for _ in range(8):
            self.assertEqual(self.wrong('10.0.0.1'), (False, 0))
            delays.append(self.throttle.attempt('10.0.0.1', self.unreachable)[1])
            self.assertEqual(self.throttle.attempt('10.0.0.2', lambda: True), (True, 0))
            self.clock.now += delays[-1]
        self.assertEqual(delays, [2, 4, 8, 16, 32, 60, 60, 60])

    def unreachable(self):
        self.fail('a throttled attempt evaluated the credential')

    def test_global_cap_and_bounded_memory(self):
        for i in range(LoginThrottle.GLOBAL_FAILURES):
            self.assertEqual(self.wrong(f'10.0.1.{i}'), (False, 0))
        accepted, wait = self.throttle.attempt('10.0.2.1', lambda: True)
        self.assertEqual((accepted, wait), (False, LoginThrottle.GLOBAL_WINDOW))
        self.clock.now += LoginThrottle.GLOBAL_WINDOW
        self.assertEqual(self.throttle.attempt('10.0.2.1', lambda: True), (True, 0))
        for i in range(LoginThrottle.MAX_SOURCES * 2):
            self.clock.now += 2
            self.wrong(f'10.1.{i // 256}.{i % 256}')
            self.assertLessEqual(len(self.throttle.sources), LoginThrottle.MAX_SOURCES)
            self.assertLessEqual(len(self.throttle.recent), LoginThrottle.GLOBAL_FAILURES)
        self.clock.now += LoginThrottle.SOURCE_TTL
        self.throttle.attempt('10.0.2.1', lambda: True)
        self.assertFalse(self.throttle.sources)


class HttpsTests(HttpCase):
    authorities = (TAILSCALE, NAME, PROXY, PROXY_PORT)
    https = (PROXY, PROXY_PORT)

    def test_https_authority_origin_and_secure_cookies(self):
        for host in self.https:
            with self.subTest(host=host):
                self.assertEqual(self.login(host=host, origin='http://' + host)[0], 403)
                self.assertEqual(self.login(host=host, origin='https://other.example.test')[0], 403)
                status, reply, headers = self.login(host=host, origin='https://' + host)
                self.assertEqual(status, 200)
                self.assertTrue(headers['Set-Cookie'].endswith('; Secure'))
                status, _, headers = self.call('/api/logout', {}, host=host, origin='https://' + host, headers={
                    'Cookie': headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': reply['result']['csrf']})
                self.assertEqual(status, 200)
                cleared = headers.get_all('Set-Cookie')
                self.assertEqual(len(cleared), 2)
                self.assertTrue(all('Max-Age=0' in c and c.endswith('; Secure') for c in cleared))

    def test_plain_authorities_stay_http_and_forwarded_headers_are_ignored(self):
        forwarded = {'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': PROXY, 'X-Forwarded-For': '10.0.0.9'}
        for host in (TAILSCALE, NAME, self.host):
            with self.subTest(host=host):
                status, reply, headers = self.login(host=host, headers=forwarded)
                self.assertEqual((status, reply['result']['access_mode']), (200, 'token'))
                self.assertNotIn('Secure', headers['Set-Cookie'])
                self.assertEqual(self.login(host=host, origin='https://' + host, headers=forwarded)[0], 403)

    def test_rebinding_and_near_miss_hosts_rejected(self):
        for host in ('evil.example.test:8098', 'garage.example.test:8098', 'garage.example.test.', 'GARAGE.example.test',
                     'x.garage.example.test', 'audio-box', '100.64.0.10:8099', '100.64.0.11:8098'):
            for scheme in ('http://', 'https://'):
                with self.subTest(host=host, scheme=scheme):
                    status, reply, _ = self.login(host=host, origin=scheme + host, headers={'X-Forwarded-Host': PROXY})
                    self.assertEqual((status, reply['error']['code']), (403, 'host_rejected'))


class AuthorityTests(unittest.TestCase):
    def test_accepted(self):
        for authority in ('localhost:8098', '127.0.0.1:8098', '192.168.1.10:8098', '100.64.0.1:8098',
                          '100.127.255.254:8098', 'audio-host:8098', 'audio.example.test:8098', 'a1.b2.c3d:1',
                          '.'.join(['a' * 63] * 3 + ['b' * 61]) + ':8098'):
            with self.subTest(authority=authority):
                validate_authority(authority)
        validate_authority('audio.example.test', https=True)

    def test_rejected(self):
        for authority in ('100.63.255.255:8098', '100.128.0.1:8098', '8.8.8.8:8098', '0.0.0.0:8098', '127.0.0.2:8098',
                          '169.254.1.1:8098', '1:8098', '10.1:8098', '0x7f.1:8098', '127.0.0.0x1:8098', 'host.0x:8098',
                          'host.1:8098', '192.168.068.74:8098', '*:8098', '*.example.test:8098', 'under_score:8098',
                          'Audio.example.test:8098', 'audio.example.test.:8098', '.example.test:8098', 'a..b:8098',
                          '-audio:8098', 'audio-:8098', 'a.-b.test:8098', 'a' * 64 + ':8098', '[::1]:8098', '::1:8098',
                          '.'.join(['a' * 63] * 3 + ['b' * 62]) + ':8098', 'audio.example.test', 'audio:0', 'audio:65536',
                          'audio:08', 'user@audio:8098', 'http://audio:8098', 'audio:8098/x', 'audio:8098\n', ' audio:8098',
                          'b\u00fccher.test:8098', '', ':8098', None):
            with self.subTest(authority=authority), self.assertRaises(ValueError):
                validate_authority(authority)

    def make(self, authorities, **options):
        with tempfile.TemporaryDirectory() as web:
            Server(('127.0.0.1', 0), AppFixture(), TOKEN, web, authorities, **options).server_close()

    def test_https_must_be_accepted_authorities(self):
        self.make([PROXY, NAME], https_authorities=[PROXY])
        for accepted, https in (([NAME], [PROXY]), ([PROXY], []), ([PROXY, NAME], [NAME]), ([NAME], ['*'])):
            with self.subTest(accepted=accepted, https=https), self.assertRaises(ValueError):
                self.make(accepted, https_authorities=https)

    def test_trusted_lan_is_one_plain_rfc1918_address(self):
        lan = '192.168.1.10:8098'
        self.make([lan], trusted_lan_authority=lan)
        for trusted in (TAILSCALE, NAME, 'localhost:8098', '127.0.0.1:8098', '192.168.1.11:8098'):
            with self.subTest(trusted=trusted), self.assertRaises(ValueError):
                self.make([lan, TAILSCALE, NAME, 'localhost:8098', '127.0.0.1:8098'], trusted_lan_authority=trusted)
        with self.assertRaises(ValueError):
            self.make([lan], trusted_lan_authority=lan, https_authorities=[lan])


if __name__ == '__main__':
    unittest.main()
