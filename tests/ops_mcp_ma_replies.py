"""Ops MCP Music Assistant client against malformed or hostile server replies (no network)."""
import http.client
import importlib.util
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from garage_audio.ops_mcp import clients, music, tools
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

    def test_info_bounds_schema_versions(self):
        for key in ('schema_version', 'min_supported_schema_version'):
            for value in (0, 2 ** 31 - 1):
                with self.subTest(key=key, value=value):
                    self.assertEqual(self.info({key: value}), {key: value})
            for value in (-1, 2 ** 31, 10 ** 300):
                with self.subTest(key=key, value=value):
                    self.assertEqual(self.info({key: value}), {})

    def test_info_must_be_an_object(self):
        for value in ([], 'text', 1, None):
            with self.subTest(value=value), self.assertRaises(OpsError) as caught:
                self.info(value)
            self.assertEqual(caught.exception.code, 'ma_error')


LONG = 'A\x1b[31m\x9b\n' + 'x' * 5000
MEDIA_KEYS = {'uri', 'title', 'name', 'artist', 'album', 'duration', 'media_type', 'artists'}
PLAYER_KEYS = {'player_id', 'display_name', 'name', 'provider', 'type', 'available', 'powered', 'state',
               'volume_level', 'volume_muted', 'group_childs', 'synced_to', 'active_source', 'active_group',
               'current_media', 'controllable'}
QUEUE_KEYS = {'queue_id', 'display_name', 'state', 'shuffle_enabled', 'repeat_mode', 'current_index', 'items',
              'current_item'}
HOSTILE_MEDIA = {'uri': ['x'], 'title': LONG, 'name': {'n': 1}, 'artist': 7, 'album': True, 'duration': -1,
                 'media_type': LONG, 'invented': MARKER,
                 'artists': [{'name': 5}, 'text', None] + [{'name': LONG}] * 9}


class HostileMA(fakes.FakeMA):
    """The fake server with chosen replies for some commands."""

    def __init__(self, replies):
        super().__init__()
        self.replies = replies

    def call(self, command, args=None):
        value = super().call(command, args)
        return self.replies.get(command, value)


class MAProjections(unittest.TestCase):
    def call(self, tool, args, replies):
        self.ma = HostileMA(replies)
        result = tools.call(fakes.Harness(self, ma=self.ma).ctx, tool, args)
        self.assertNotIn(MARKER, json.dumps(result, allow_nan=False))
        self.assert_clean(result)
        return result

    def assert_clean(self, value, limit=200):
        """Every string, keys included, is short (a uri may be longer) and has no control characters."""
        if isinstance(value, dict):
            for key, item in value.items():
                self.assert_clean(key)
                self.assert_clean(item, 1024 if key == 'uri' else 200)
        elif isinstance(value, list):
            for item in value:
                self.assert_clean(item)
        elif isinstance(value, str):
            self.assertLessEqual(len(value), limit)
            self.assertNotRegex(value, r'[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]')

    def player(self, **fields):
        return self.call('ma_list_players', {}, {'players/all': [fields]})['players'][0]

    def test_helpers(self):
        self.assertEqual(music.text('a\x00\x1f\x7f\x9fb\u00e9'), 'ab\u00e9')
        self.assertEqual(music.text('\x1b' * 300 + 'y' * 201), 'y' * 200)
        for value in (None, 1, True, b'x', ['x'], {'x': 1}):
            self.assertIsNone(music.text(value))
        for value in (0, -3, 2.5):
            self.assertEqual(music.number(value), value)
        for value in (None, True, '1', [1], float('nan'), float('inf'), 10 ** 400, -10 ** 400):
            self.assertIsNone(music.number(value))
        self.assertIs(music.flag(False), False)
        for value in (None, 0, 1, 'yes'):
            self.assertIsNone(music.flag(value))

    def test_text_strips_bidi_separators_and_surrogates(self):
        for char in '\u2028\u2029\u202a\u202e\u2066\u2069\ud800\udfff':
            with self.subTest(char=ascii(char)):
                self.assertEqual(music.text(f'a{char}b'), 'ab')
                self.assertIsNone(music.ident(f'a{char}b'))
        kept = 'a\u2027\u202f\u2065\u206a\U0001f3b5\u05d0'
        self.assertEqual(music.text(kept), kept)

    def test_number_bounds(self):
        for value in (2 ** 53 - 1, 1 - 2 ** 53):
            self.assertEqual(music.number(value), value)
        for value in (2 ** 53, -2 ** 53, 10 ** 300, 1e300):
            self.assertIsNone(music.number(value))

    def test_identifiers_are_kept_whole_or_dropped(self):
        self.assertEqual(music.ident('i' * 200), 'i' * 200)
        for value in ('i' * 201, 'i\n', 5, None, ['i']):
            self.assertIsNone(music.ident(value))
        keys = ('player_id', 'provider', 'synced_to', 'active_source', 'active_group')
        for value, expected in (('i' * 200, 'i' * 200), ('i' * 201, None), ('i\x1b', None)):
            player = self.player(**{key: value for key in keys}, group_childs=['ok', value])
            self.assertEqual([player[key] for key in keys], [expected] * len(keys))
            self.assertEqual(player['group_childs'], ['ok', expected] if expected else ['ok'])
            hit = self.call('ma_search', {'query': 'song'},
                            {'music/search': {'tracks': [{'item_id': value, 'provider': value}]}})
            hit = hit['results']['tracks'][0]
            self.assertEqual((hit['item_id'], hit['provider']), (expected, expected))
            result = self.call('ma_get_queue', {'player_id': 'player-a'},
                               {'player_queues/items': [{'queue_item_id': value}]})
            self.assertEqual(result['items'][0]['queue_item_id'], expected)

    def test_uri_is_kept_whole_or_dropped(self):
        longest = 'library://track/' + 'u' * 1008
        for uri, expected in ((longest, longest), (longest + 'u', None), ('library://track/1\n', None)):
            media = self.player(player_id='player-a', current_media={'uri': uri})['current_media']
            self.assertEqual(media, {'uri': expected})

    def test_album_as_object_or_string(self):
        for album, expected in (({'name': 'Blue', 'invented': MARKER}, 'Blue'), ('Blue', 'Blue'),
                                ({'name': LONG}, music.text(LONG)), ({'name': 5}, None), ({}, None), (7, None)):
            with self.subTest(album=album):
                media = {'name': 'Song', 'album': album}
                player = self.player(player_id='player-a', current_media=media)
                self.assertEqual(player['current_media']['album'], expected)
                hits = self.call('ma_search', {'query': 'song'}, {'music/search': {'tracks': [media]}})
                self.assertEqual(hits['results']['tracks'][0]['album'], expected)
                result = self.call('ma_get_queue', {'player_id': 'player-a'},
                                   {'player_queues/items': [{'media_item': media}]})
                self.assertEqual(result['items'][0]['media']['album'], expected)

    def test_hostile_player(self):
        player = self.player(player_id='player-a', display_name=LONG, volume_level='loud', volume_muted='yes',
                             available=1, powered=None, state=['playing'], group_childs={'a': 1}, synced_to=5,
                             current_media=HOSTILE_MEDIA, invented=MARKER)
        self.assertEqual(set(player), {'player_id', 'display_name', 'volume_level', 'volume_muted', 'available',
                                       'powered', 'state', 'group_childs', 'synced_to', 'current_media',
                                       'controllable'})
        self.assertLessEqual(set(player), PLAYER_KEYS)
        self.assertEqual(player['display_name'], ('A[31m' + 'x' * 200)[:200])
        for key in ('volume_level', 'volume_muted', 'available', 'powered', 'state', 'group_childs', 'synced_to'):
            self.assertIsNone(player[key], key)
        media = player['current_media']
        self.assertEqual(set(media), MEDIA_KEYS)
        for key in ('uri', 'name', 'artist', 'album', 'duration'):
            self.assertIsNone(media[key], key)
        self.assertEqual(len(media['artists']), 5)

    def test_player_bounds(self):
        for value in (0, 42.5, 100):
            self.assertEqual(self.player(volume_level=value)['volume_level'], value)
        for value in (-1, 101, True, 10 ** 400):
            self.assertIsNone(self.player(volume_level=value)['volume_level'])
        members = self.player(group_childs=[1, None, ['x']] + [f'p{i}' for i in range(100)])['group_childs']
        self.assertEqual(members, [f'p{i}' for i in range(64)])

    def test_players_are_capped(self):
        players = [{'player_id': f'p{i}'} for i in range(300)]
        result = self.call('ma_list_players', {}, {'players/all': ['text', None] + players})
        self.assertEqual([p['player_id'] for p in result['players']], [f'p{i}' for i in range(256)])

    def test_hostile_queue(self):
        head = {'queue_id': {'a': 1}, 'player_id': 'player-a', 'display_name': LONG, 'state': 3,
                'shuffle_enabled': 'yes', 'repeat_mode': ['all'], 'current_index': '0', 'items': 10 ** 400,
                'current_item': {'media_item': HOSTILE_MEDIA}, 'invented': MARKER}
        item = {'queue_item_id': 9, 'name': LONG, 'duration': -5, 'media_item': HOSTILE_MEDIA, 'invented': MARKER}
        result = self.call('ma_get_queue', {'player_id': 'player-a', 'limit': 5},
                           {'player_queues/all': [None, head], 'player_queues/items': ['text'] + [item] * 1000})
        self.assertEqual(self.ma.calls[-1][1]['queue_id'], 'player-a')
        self.assertEqual(set(result), {'queue', 'items'})
        self.assertEqual(set(result['queue']), QUEUE_KEYS)
        self.assertEqual(result['queue']['queue_id'], 'player-a')
        for key in ('state', 'shuffle_enabled', 'repeat_mode', 'current_index', 'items'):
            self.assertIsNone(result['queue'][key], key)
        self.assertEqual(len(result['items']), 5)
        for entry in result['items']:
            self.assertEqual(set(entry), {'queue_item_id', 'name', 'duration', 'media'})
            self.assertIsNone(entry['queue_item_id'])
            self.assertIsNone(entry['duration'])
            self.assertEqual(set(entry['media']), MEDIA_KEYS)

    def test_queue_default_limit_and_own_queue_id(self):
        result = self.call('ma_get_queue', {'player_id': 'player-a'},
                           {'player_queues/all': [{'queue_id': 'queue-7', 'player_id': 'player-a'}],
                            'player_queues/items': [{'name': 'Song', 'media_item': 'text'}] * 50})
        self.assertEqual(self.ma.calls[-1][1]['queue_id'], 'queue-7')
        self.assertEqual(result['queue']['queue_id'], 'queue-7')
        self.assertEqual(len(result['items']), 20)
        self.assertIsNone(result['items'][0]['media'])

    def test_queue_cleans_the_callers_player_id_in_the_result(self):
        player_id = 'p\x1b[31m' + 'x' * 245
        for queues in ([], [{'player_id': player_id, 'queue_id': 7}]):
            with self.subTest(queues=queues):
                result = self.call('ma_get_queue', {'player_id': player_id},
                                   {'player_queues/all': queues, 'player_queues/items': []})
                self.assertEqual(self.ma.calls[-1][1]['queue_id'], player_id)
                self.assertEqual(result['queue']['queue_id'], ('p[31m' + 'x' * 245)[:200])

    def test_queue_ignores_an_unusable_reply_queue_id(self):
        for queue_id in ('q' * 300, 'queue\x1b7', ''):
            with self.subTest(queue_id=queue_id):
                result = self.call('ma_get_queue', {'player_id': 'player-a'},
                                   {'player_queues/all': [{'queue_id': queue_id, 'player_id': 'player-a'}],
                                    'player_queues/items': []})
                self.assertEqual(self.ma.calls[-1][1]['queue_id'], 'player-a')
                self.assertEqual(result['queue']['queue_id'], 'player-a')

    def test_hostile_search(self):
        hit = {**HOSTILE_MEDIA, 'item_id': 12, 'provider': LONG}
        lists = ('artists', 'albums', 'tracks', 'playlists', 'radio', 'audiobooks', 'podcasts')
        reply = {**{key: [hit] * 10000 for key in lists}, 'invented': [hit], LONG: [hit], 'albums': {'a': 1}}
        for args, limit in (({'limit': 3}, 3), ({}, 10)):
            with self.subTest(limit=limit):
                results = self.call('ma_search', {'query': 'song', **args}, {'music/search': reply})['results']
                self.assertEqual(set(results), set(lists) - {'albums'})
                for items in results.values():
                    self.assertEqual(len(items), limit)
                    self.assertEqual(set(items[0]), MEDIA_KEYS | {'item_id', 'provider'})
                    self.assertIsNone(items[0]['item_id'])


if __name__ == '__main__':
    unittest.main()
