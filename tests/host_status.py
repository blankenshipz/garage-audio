"""Read-only host status page. Synthetic, standard library only.

State directories are temporary fixtures written by hand; the server listens on loopback only.
"""
import contextlib
import html
import http.client
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from garage_audio import cli, host_status
from garage_audio.audio_recovery import STATE_HELP

GENERATION = 'synthetic-generation-0123456789'
INVOCATION = 'synthetic-invocation-0123456789'
RECEIPT = 'generation-1700000000000000001'
DASHBOARD = 'http://192.168.1.10:8080/'
UNIT = Path(__file__).resolve().parents[1] / 'config/system/garage-audio-status.service.example'
HOSTILE = '<script>alert(1)</script>'
KEYS = {'state', 'explanation', 'restart_guidance', 'retries', 'retries_remaining',
        'dhcp_outage_attempts', 'device_outage_attempts', 'state_age_seconds',
        'heartbeat_age_seconds', 'notes'}
HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
           'Referrer-Policy': 'no-referrer',
           'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'"}


class Fixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, state, **fields):
        now = time.monotonic()
        (self.root / 'recovery-state.json').write_text(json.dumps(
            {'state': state, 'generation': GENERATION, 'invocation': INVOCATION, 'observed': now,
             'retries': 1, 'last_failure': {'driver_class': 'SyntheticFailure'}, **fields}))
        receipt = self.root / RECEIPT
        receipt.mkdir(exist_ok=True)
        for name, value in (('guard-heartbeat.json', {'time': now}),
                            ('guard-failure.json', {'kind': 'synthetic_kind', 'time': now}),
                            ('guard-revoked.json', {'reason': 'synthetic_reason', 'time': now}),
                            ('driver-failure.json', {'class': 'SyntheticFailure'})):
            (receipt / name).write_text(json.dumps(value))

    def page(self, dashboard_url=None):
        return host_status.render(host_status.collect(self.root), dashboard_url)


class PageTests(Fixture):
    def test_every_state_renders_its_help(self):
        for state, (explanation, guidance) in STATE_HELP.items():
            with self.subTest(state=state):
                self.write(state)
                page = self.page()
                self.assertIn(f'<h1>Garage Audio: {state}</h1>', page)
                self.assertIn(html.escape(explanation), page)
                self.assertIn(html.escape(guidance), page)
                self.assertIn('<meta http-equiv="refresh" content="10">', page)

    def test_hostile_state_is_unrecognized_and_never_echoed(self):
        self.write(HOSTILE)
        view = host_status.collect(self.root)
        self.assertEqual(view['state'], 'unknown')
        self.assertIn('Unrecognized recovery state.', self.page())
        for text in (self.page(), json.dumps(view)):
            self.assertNotIn('alert(1)', text)
            self.assertNotIn('<script', text)

    def test_every_value_is_escaped(self):
        hostile = HOSTILE + '"\''
        page = host_status.render({key: [hostile] if key == 'notes' else 1 if key.endswith('_seconds')
                                   else hostile for key in KEYS})
        self.assertNotIn('<script', page)
        self.assertEqual(page.count(html.escape(hostile)), 9)  # the state is in the title and heading

    def test_private_details_never_leave_the_host(self):
        for state in STATE_HELP:
            self.write(state)
            for text in (self.page(), json.dumps(host_status.collect(self.root))):
                for private in (GENERATION, INVOCATION, RECEIPT, str(self.root), 'SyntheticFailure',
                                'synthetic_kind', 'synthetic_reason', 'TOLERANCE'):
                    self.assertNotIn(private, text)

    def test_view_always_has_exactly_the_view_keys(self):
        self.assertEqual(set(host_status.collect(self.root)), KEYS)  # no record yet
        self.write('waiting_for_dhcp', outage_attempts=4)
        view = host_status.collect(self.root)
        self.assertEqual(set(view), KEYS)
        self.assertEqual((view['dhcp_outage_attempts'], view['device_outage_attempts']), (4, None))
        self.assertEqual((view['retries'], view['retries_remaining']), (1, 2))
        self.assertEqual(host_status.view({'state': ['ready']})['state'], 'unknown')

    def test_dashboard_link_only_when_ready(self):
        for state in STATE_HELP:
            self.write(state)
            self.assertEqual(f'href="{DASHBOARD}"' in self.page(DASHBOARD), state == 'ready', state)
        self.write('ready')
        self.assertNotIn('<a ', self.page())
        self.assertIn('href="http://192.168.1.10/?a=&quot;&gt;"', self.page('http://192.168.1.10/?a=">'))

    def test_unreadable_root_gives_a_plain_sentence(self):
        views = [host_status.collect(self.root / 'absent')]
        # Tests may run as (namespace) root, which ignores file modes, so access is patched.
        with patch.object(host_status.os, 'access', return_value=False):
            views.append(host_status.collect(self.root))
        with patch.object(host_status, 'collect_status', side_effect=RuntimeError(GENERATION)):
            views.append(host_status.collect(self.root))
        for view in views:
            self.assertEqual((set(view), view['state']), (KEYS, 'unknown'))
            self.assertIn('could not be read', view['explanation'])
            page = host_status.render(view)
            self.assertNotIn('Traceback', page)
            self.assertNotIn(GENERATION, page)

    def test_malformed_records_still_render(self):
        for fields in ({'observed': -1e300}, {'observed': 10 ** 400}, {'observed': 'x', 'retries': None}):
            self.write('ready', **fields)
            self.assertIn('<h1>Garage Audio: ', self.page())
        (self.root / 'recovery-state.json').write_text('{')
        self.assertIn('<h1>Garage Audio: unknown</h1>', self.page())


class ValidationTests(unittest.TestCase):
    def refused(self, function, *values):
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                function(value)

    def test_bind(self):
        for address in ('127.0.0.1', '192.168.1.10', '10.0.0.1', '172.16.0.1'):
            self.assertEqual(host_status.validate_bind(address), address)
        self.refused(host_status.validate_bind, '0.0.0.0', '203.0.113.5', 'localhost', '', '::1',
                     '172.32.0.1', '169.254.0.1', '127.1', None)

    def test_port(self):
        self.assertEqual([host_status.validate_port(value) for value in (1024, '8099', 65535)],
                         [1024, 8099, 65535])
        self.refused(host_status.validate_port, 0, 80, 1023, 65536, -8099, 'http', '', True, 8099.0, None)

    def test_url(self):
        for url in (DASHBOARD, 'https://dashboard.example/path?x=1'):
            self.assertEqual(host_status.validate_url(url), url)
        self.refused(host_status.validate_url, 'javascript:alert(1)', 'ftp://192.168.1.10/', 'http://',
                     'http:///path', '192.168.1.10', '', None, 'http://192.168.1.10:bad/',
                     'http://user:synthetic@192.168.1.10/', 'http://192.168.1.10/\n', 'http://a b/')

    def test_server_arguments_are_validated(self):
        for arguments in (('0.0.0.0', 0, '/absent'), ('127.0.0.1', 80, '/absent'),
                          ('127.0.0.1', 0, '/absent', 'javascript:alert(1)')):
            with self.assertRaises(ValueError):
                host_status.make_server(*arguments)
        with self.assertRaises(ValueError):
            host_status.serve('127.0.0.1', 0, '/absent')  # port 0 is for make_server only


class ServerTests(Fixture):
    def setUp(self):
        super().setUp()
        self.write('ready')
        self.server = host_status.make_server('127.0.0.1', 0, self.root, DASHBOARD)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=10)
        with contextlib.closing(connection):
            connection.request(method, path)
            response = connection.getresponse()
            body = response.read().decode()
        for name, value in HEADERS.items():
            self.assertEqual(response.headers.get_all(name), [value], (method, path, name))
        return response, body

    def raw(self, data):
        with socket.create_connection(self.server.server_address, timeout=5) as connection:
            connection.sendall(data)
            return b''.join(iter(lambda: connection.recv(65536), b'')).decode()

    def test_routes(self):
        response, body = self.request('GET', '/')
        self.assertEqual((response.status, response.headers['Content-Type']), (200, 'text/html; charset=utf-8'))
        self.assertIn(html.escape(STATE_HELP['ready'][0]), body)
        self.assertIn(f'href="{DASHBOARD}"', body)
        self.assertNotIn(GENERATION, body)
        response, body = self.request('GET', '/status.json')
        self.assertEqual((response.status, response.headers['Content-Type']),
                         (200, 'application/json; charset=utf-8'))
        self.assertEqual((set(json.loads(body)), json.loads(body)['state']), (KEYS, 'ready'))
        self.assertNotIn(GENERATION, body)
        response, body = self.request('GET', '/healthz')
        self.assertEqual((response.status, response.headers['Content-Type'], body),
                         (200, 'text/plain; charset=utf-8', 'ok'))

    def test_head_sends_headers_only(self):
        for path, status in (('/', 200), ('/status.json', 200), ('/healthz', 200), ('/x', 404)):
            reply = self.raw(f'HEAD {path} HTTP/1.1\r\nHost: fixture\r\n\r\n'.encode())
            head, _, body = reply.partition('\r\n\r\n')
            self.assertIn(f' {status} ', head.splitlines()[0])
            self.assertEqual(body, '')
            for name, value in HEADERS.items():
                self.assertIn(f'{name}: {value}', head.splitlines())

    def test_unknown_path_is_404(self):
        for path in ('/x', '/status.json/', '/../recovery-state.json', '/' + RECEIPT):
            self.assertEqual(self.request('GET', path)[0].status, 404, path)

    def test_other_methods_are_405(self):
        for method in ('POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS', 'TRACE', 'NONSENSE'):
            response, _ = self.request(method, '/')
            self.assertEqual((response.status, response.headers['Allow']), (405, 'GET, HEAD'), method)

    def test_request_body_is_never_awaited(self):
        # The announced body is never sent; a server that read it would hit the client timeout.
        for method, status in (('POST', 405), ('GET', 200)):
            reply = self.raw(f'{method} / HTTP/1.1\r\nHost: fixture\r\nContent-Length: 1000\r\n\r\n'.encode())
            self.assertIn(f' {status} ', reply.splitlines()[0])

    def test_odd_requests_get_the_headers_and_no_echo(self):
        # The second request is HTTP/0.9 style, which the base class would answer without headers.
        for request in (f'GET / {HOSTILE}\r\n\r\n', 'GET /healthz\r\n\r\n'):
            reply = self.raw(request.encode())
            self.assertNotIn('script', reply)
            for name, value in HEADERS.items():
                self.assertIn(f'{name}: {value}', reply)

    def test_requests_log_nothing_and_change_nothing(self):
        def snapshot():
            return {str(path): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                    for path in (self.root, *self.root.rglob('*'))}
        before, output = snapshot(), io.StringIO()
        with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            for method, path in (('GET', '/'), ('HEAD', '/'), ('GET', '/status.json'), ('POST', '/'), ('GET', '/x')):
                self.request(method, path)
        self.assertEqual((snapshot(), output.getvalue()), (before, ''))


class CommandTests(Fixture):
    def run_cli(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                code = cli.main(['status-page', *arguments])
            except SystemExit as stop:
                code = stop.code
        return code, output.getvalue(), errors.getvalue()

    def test_once_prints_the_page(self):
        with patch.object(host_status, 'serve') as serve:
            for state, (explanation, _) in STATE_HELP.items():
                self.write(state)
                code, output, errors = self.run_cli('--once', '--root', str(self.root), '--dashboard-url', DASHBOARD)
                self.assertEqual((code, errors), (0, ''))
                self.assertTrue(output.startswith('<!doctype html>') and output.endswith('</html>\n'))
                self.assertIn(html.escape(explanation), output)
                self.assertEqual(DASHBOARD in output, state == 'ready')
                self.assertNotIn(GENERATION, output)
        serve.assert_not_called()

    def test_invalid_values_are_usage_errors(self):
        with patch.object(host_status, 'serve') as serve:
            for option, value in (('--bind', '0.0.0.0'), ('--bind', 'localhost'), ('--bind', ''), ('--port', '80'),
                                  ('--port', '0'), ('--port', 'http'), ('--dashboard-url', 'javascript:alert(1)'),
                                  ('--dashboard-url', '')):
                for once in ((), ('--once',)):
                    with self.subTest(option=option, value=value, once=once):
                        code, output, errors = self.run_cli(option, value, '--root', str(self.root), *once)
                        self.assertEqual((code, output), (2, ''))
                        self.assertIn('garage-audio status-page: error: ', errors)
        serve.assert_not_called()

    def test_help(self):
        code, output, _ = self.run_cli('--help')
        self.assertEqual(code, 0)
        # The help names the defaults without importing them; keep both in step.
        for text in ('--once', host_status.DEFAULT_BIND, str(host_status.DEFAULT_PORT), str(host_status.DEFAULT_ROOT)):
            self.assertIn(text, output)

    def test_serves_with_the_given_or_default_values(self):
        with patch.object(host_status, 'serve') as serve:
            self.assertEqual(self.run_cli()[0], 0)
            serve.assert_called_once_with('127.0.0.1', 8099, host_status.DEFAULT_ROOT, None)
            self.run_cli('--bind', '192.168.1.10', '--port', '8100', '--root', '/absent', '--dashboard-url', DASHBOARD)
            serve.assert_called_with('192.168.1.10', 8100, '/absent', DASHBOARD)

    def test_an_address_in_use_exits_1(self):
        with socket.create_server(('127.0.0.1', 0)) as taken:
            code, output, errors = self.run_cli('--port', str(taken.getsockname()[1]), '--root', str(self.root))
        self.assertEqual((code, output), (1, ''))
        self.assertIn('cannot listen on 127.0.0.1:', errors)
        self.assertNotIn('Traceback', errors)


class ExampleUnitTests(unittest.TestCase):
    def test_unit_is_confined_and_independent_of_the_audio_service(self):
        lines = [line for line in UNIT.read_text().splitlines() if line and not line.startswith('#')]
        for line in ('User=root', 'CapabilityBoundingSet=', 'NoNewPrivileges=yes', 'ProtectSystem=strict',
                     'ProtectHome=yes', 'PrivateTmp=yes', 'PrivateDevices=yes', 'RestrictAddressFamilies=AF_INET',
                     'MemoryMax=64M', 'Restart=on-failure'):
            self.assertIn(line, lines)
        self.assertNotIn('garage-audio-network', '\n'.join(lines))
        command = next(line for line in lines if line.startswith('ExecStart='))
        arguments = command.partition(' -m garage_audio.cli ')[2].split()
        args = cli.build_parser().parse_args(arguments)
        self.assertEqual((args.command, args.bind, args.port), ('status-page', '127.0.0.1', '8099'))


if __name__ == '__main__':
    unittest.main()
