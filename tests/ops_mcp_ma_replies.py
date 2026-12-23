"""Ops MCP Music Assistant client against malformed or hostile server replies (no network)."""
import http.client
import importlib.util
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from garage_audio.ops_mcp import clients
from garage_audio.ops_mcp.errors import OpsError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

TOKEN = 'ma-token-value-0123456789'
MARKER = 'upstream-body-text'
INVALID_JSON = 'Music Assistant returned invalid JSON'
UNEXPECTED = 'Music Assistant returned an unexpected response'


class FakeResponse(io.BytesIO):
    status = 200

    def __init__(self, body, read_error=None):
        super().__init__(body)
        self.read_error = read_error

    def read(self, *args):
        if self.read_error:
            raise self.read_error
        return super().read(*args)


class MAReplies(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        token_file = fakes.write_private(Path(temp.name) / 'ma-token', TOKEN + '\n')
        self.h = fakes.Harness(self, {'music_assistant': {'url': 'http://192.0.2.20:8095',
                                                          'token_file': token_file}})

    def client(self, body=b'', open_error=None, read_error=None):
        """A client whose server sends exactly these bytes, or fails while opening or reading."""
        class Opener:
            def open(self, request, timeout):
                if open_error:
                    raise open_error
                return FakeResponse(body, read_error)
        return clients.MAClient(self.h.config, opener=Opener())

    def assert_fails(self, code, message, **reply):
        """Both entry points fail with this error, without echoing the token or the reply."""
        for name, invoke in (('call', lambda c: c.call('players/all')), ('info', lambda c: c.info())):
            with self.subTest(entry=name):
                with self.assertRaises(OpsError) as caught:
                    invoke(self.client(**reply))
                self.assertEqual(caught.exception.code, code)
                payload = json.dumps(caught.exception.payload())
                self.assertIn(message, payload)
                self.assertNotIn(TOKEN, payload)
                self.assertNotIn(MARKER, payload)

    def test_non_finite_numbers_are_invalid_json(self):
        for number in (b'NaN', b'Infinity', b'-Infinity', b'1e999', b'-1e999'):
            body = b'{"message_id": "x", "note": "%s %s", "result": [%s]}' % (MARKER.encode(), TOKEN.encode(), number)
            with self.subTest(number=number):
                self.assert_fails('ma_error', INVALID_JSON, body=body)

    def test_undecodable_bodies_are_invalid_json(self):
        for name, body in (('nested', b'[' * 100000 + b']' * 100000),
                           ('nested objects', b'{"a":' * 100000 + b'1' + b'}' * 100000),
                           ('text', f'<html>{MARKER} {TOKEN}'.encode()),
                           ('not utf-8', b'"\xff\xfe\xfa"'),
                           ('empty', b'')):
            with self.subTest(body=name):
                self.assert_fails('ma_error', INVALID_JSON, body=body)

    def test_http_protocol_failures_are_unexpected_responses(self):
        secret = f'{MARKER} {TOKEN}'
        self.assert_fails('ma_error', UNEXPECTED, read_error=http.client.IncompleteRead(secret.encode(), 100))
        self.assert_fails('ma_error', UNEXPECTED, open_error=http.client.BadStatusLine(secret))

    def test_transport_failures_stay_unreachable(self):
        for error in (OSError(MARKER), TimeoutError(MARKER), urllib.error.URLError(MARKER),
                      http.client.RemoteDisconnected(MARKER)):
            with self.subTest(error=type(error).__name__):
                self.assert_fails('ma_unreachable', 'not reachable', open_error=error)
                self.assert_fails('ma_unreachable', 'not reachable', read_error=error)

    def test_http_status_errors_keep_their_codes(self):
        for status, code in ((401, 'ma_authentication_failed'), (403, 'ma_forbidden'), (500, 'ma_error')):
            with self.subTest(status=status):
                error = urllib.error.HTTPError('http://192.0.2.20:8095/api', status, MARKER, {},
                                               io.BytesIO(TOKEN.encode()))
                self.assert_fails(code, f'HTTP {status}', open_error=error)

    def test_finite_numbers_still_decode(self):
        result = self.client(b'{"message_id": "x", "result": [1, -2.5, 1e3]}').call('players/all')
        self.assertEqual(result, [1, -2.5, 1000.0])

    def error_code(self, value):
        body = json.dumps({'error_code': value, 'details': MARKER}).encode()
        with self.assertRaises(OpsError) as caught:
            self.client(body).call('players/all')
        self.assertEqual(caught.exception.code, 'ma_command_failed')
        self.assertNotIn(MARKER, json.dumps(caught.exception.payload()))
        return caught.exception.details['error_code']

    def test_error_code_kept_when_small_and_plain(self):
        for value in (7, 0, -1, 2 ** 31 - 1, 'not_found', 'a.b:c-D_9', 'x' * 64):
            with self.subTest(value=value):
                self.assertEqual(self.error_code(value), value)

    def test_error_code_dropped_otherwise(self):
        for value in (True, False, 1.5, 2 ** 31, -2 ** 31, 'x' * 65, 'x' * 500, '', 'has space', 'line\n',
                      'caf\u00e9', [7], {'code': 7}, None):
            with self.subTest(value=value):
                self.assertIsNone(self.error_code(value))

    def info(self, value):
        return self.client(json.dumps(value).encode()).info()

    def test_info_keeps_well_typed_fields(self):
        good = {'server_version': '2.5.0', 'schema_version': 27, 'min_supported_schema_version': 24,
                'onboard_done': False}
        self.assertEqual(self.info({**good, 'extra': MARKER}), good)
        self.assertEqual(self.info({'server_version': 'v' * 64}), {'server_version': 'v' * 64})

    def test_info_drops_wrong_types(self):
        bad = {'server_version': (None, 2, True, ['2.5.0'], {'v': 1}, 'v' * 65, '2.5\n', '2.5\x1b[0m', '2.5\u00e9'),
               'schema_version': (None, True, 27.0, '27', [27], {'v': 27}),
               'min_supported_schema_version': (None, False, 24.5, '24', [24], {'v': 24}),
               'onboard_done': (None, 0, 1, 'true', [True], {'v': True})}
        good = {'server_version': '2.5.0', 'schema_version': 27, 'min_supported_schema_version': 24,
                'onboard_done': True}
        for key, values in bad.items():
            rest = {k: v for k, v in good.items() if k != key}
            for value in values:
                with self.subTest(key=key, value=value):
                    self.assertEqual(self.info({**good, key: value}), rest)

    def test_info_must_be_an_object(self):
        for value in ([], 'text', 1, None):
            with self.subTest(value=value), self.assertRaises(OpsError) as caught:
                self.info(value)
            self.assertEqual(caught.exception.code, 'ma_error')


if __name__ == '__main__':
    unittest.main()
