"""Ops MCP configuration: file + env overrides, strict keys, credential files. Synthetic, no network."""
import copy
import importlib.util
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from garage_audio.ops_mcp import config as cfg
from garage_audio.ops_mcp.errors import ConfigError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

EXAMPLE = Path(__file__).parents[1] / 'config/ops-mcp.example.json'


def key_paths(tree, prefix=()):
    for key, value in tree.items():
        yield prefix + (key,)
        if isinstance(value, dict):
            yield from key_paths(value, prefix + (key,))


def nested(path, value):
    for key in reversed(path):
        value = {key: value}
    return value


def refusal_without_hanging(case, call):
    """Run call() in a daemon thread, so a blocking open fails the test instead of hanging it."""
    caught = []

    def run():
        try:
            call()
        except BaseException as error:  # noqa: BLE001 - reported by the assertion below
            caught.append(error)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(5)
    case.assertFalse(thread.is_alive(), 'opening a FIFO blocked')
    case.assertEqual([type(e) for e in caught], [ConfigError])


class ConfigLoading(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def write(self, value, name='ops.json'):
        path = self.dir / name
        path.write_text(json.dumps(value))
        return str(path)

    def test_defaults_are_direct_apply_on_loopback(self):
        config = cfg.load_config(None, environ={})
        self.assertTrue(config.allow_write and config.allow_playback and config.allow_measure)
        self.assertFalse(config.require_approval)
        self.assertEqual(config.host, '127.0.0.1')
        self.assertTrue(config.loopback_only())
        self.assertEqual(config.unit, 'garage-audio-network.service')
        self.assertEqual(config.policy.volume_ceiling_db, -10.0)
        self.assertEqual(config.room['max_boost_db'], 0.0)

    def test_file_then_env_overrides(self):
        path = self.write({'_comment': 'ignored', 'allow_write': False,
                           'server': {'port': 9000}, 'music_assistant': {'url': 'http://192.0.2.10:8095/'}})
        env = {'GARAGE_OPS_MCP_ALLOW_WRITE': 'true', 'GARAGE_OPS_MCP_PORT': '9100',
               'GARAGE_OPS_MCP_CAMILLA_HOST': 'dsp.example.invalid', 'GARAGE_OPS_MCP_STATE_DIR': str(self.dir / 's'),
               'GARAGE_OPS_MCP_SUPERVISOR_UNIT': 'other-owner.service'}
        config = cfg.load_config(path, environ=env)
        self.assertTrue(config.allow_write)
        self.assertEqual(config.port, 9100)
        self.assertEqual(config.ma_url, 'http://192.0.2.10:8095')
        self.assertEqual(config.camilla_host, 'dsp.example.invalid')
        self.assertEqual(config.unit, 'other-owner.service')
        self.assertEqual(config.state_dir, self.dir / 's')

    def test_operator_can_tighten_the_policy(self):
        path = self.write({'allow_write': False, 'allow_playback': False, 'allow_measure': False,
                           'require_approval': True})
        config = cfg.load_config(path, environ={})
        self.assertFalse(config.allow_write or config.allow_playback or config.allow_measure)
        self.assertTrue(config.require_approval and config.public()['require_approval'])
        self.assertTrue(cfg.load_config(None, environ={'GARAGE_OPS_MCP_REQUIRE_APPROVAL': 'true'}).require_approval)
        for bad in ('yes', 1, None):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                cfg.load_config(self.write({'require_approval': bad}), environ={})

    def test_config_path_from_env(self):
        path = self.write({'allow_playback': True})
        config = cfg.load_config(None, environ={'GARAGE_OPS_MCP_CONFIG': path})
        self.assertTrue(config.allow_playback)
        self.assertEqual(config.source, path)

    def test_rejects_unknown_and_malformed(self):
        cases = [
            {'allow_writes': True},                                  # typo must not silently drop a setting
            {'server': {'hots': '0.0.0.0'}},
            {'allow_write': 'yes'},                                  # strings are not booleans in the file
            {'limits': {'max_boost': 1}},
            {'supervisor': {'unit': 'bad unit; rm'}},
            {'supervisor': {'systemctl': 'systemctl restart x'}},   # must be argv, never a shell string
            {'music_assistant': {'url': 'http://user:pw@192.0.2.1:8095'}},
            {'music_assistant': {'url': 'ftp://192.0.2.1'}},
            {'music_assistant': {'url': 'http://192.0.2.1/api?x=1'}},
            {'camilladsp': {'channels': {'left': 0, 'right': 0}}},
            {'camilladsp': {'channels': {'centre': 3}}},
            {'camilladsp': {'channels': 3}},
            {'room_correction': {'max_boost_db': 4}},                # above default limits.max_boost_db=3
            {'room_correction': {'max_filters': 9}},                 # above default max_filters_per_channel=8
            {'room_correction': {'freq_min_hz': 300, 'freq_max_hz': 100}},
            {'containers': {'names': ['ok', '../bad']}},
            ['not', 'an', 'object'],
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ConfigError):
                cfg.load_config(self.write(value), environ={})

    def test_measurement_mic_section(self):
        default = cfg.load_config(None, environ={}).measurement['mic']
        self.assertEqual(default, {'kind': 'interface_input', 'require_calibration': False,
                                   'dbfs_at_94db_spl': None, 'max_spl_db': 85.0})
        usb = cfg.load_config(self.write({'measurement': {'mic': {'kind': 'usb_calibrated'}}}), environ={})
        self.assertTrue(usb.measurement['mic']['require_calibration'])   # the default for a calibrated mic
        self.assertTrue(usb.public()['measurement']['mic']['require_calibration'])
        relaxed = cfg.load_config(self.write({'measurement': {'mic': {
            'kind': 'usb_calibrated', 'require_calibration': False, 'dbfs_at_94db_spl': -18.0,
            'max_spl_db': 80}}}), environ={})
        self.assertEqual(relaxed.measurement['mic'], {'kind': 'usb_calibrated', 'require_calibration': False,
                                                      'dbfs_at_94db_spl': -18.0, 'max_spl_db': 80})
        strict = cfg.load_config(self.write({'measurement': {'mic': {'require_calibration': True}}}), environ={})
        self.assertTrue(strict.measurement['mic']['require_calibration'])
        for mic in ({'kind': 'umik'}, {'kind': None}, {'require_calibration': 'yes'}, {'require_calibration': 1},
                    {'max_spl_db': 59.9}, {'max_spl_db': 100.1}, {'max_spl_db': None}, {'max_spl_db': True},
                    {'dbfs_at_94db_spl': 1.0}, {'dbfs_at_94db_spl': -81}, {'dbfs_at_94db_spl': '-18'},
                    {'sensitivity': 1}, 'usb_calibrated'):
            with self.subTest(mic=mic), self.assertRaises(ConfigError):
                cfg.load_config(self.write({'measurement': {'mic': mic}}), environ={})

    def test_wide_interface_capture_is_configurable(self):
        wide = cfg.load_config(self.write({'measurement': {'capture_channels': 10, 'mic_channel': 9}}), environ={})
        self.assertEqual((wide.measurement['capture_channels'], wide.measurement['mic_channel']), (10, 9))
        most = cfg.load_config(self.write({'measurement': {'capture_channels': 32, 'mic_channel': 31}}), environ={})
        self.assertEqual(most.measurement['mic_channel'], 31)
        for m in ({'capture_channels': 33}, {'capture_channels': 33, 'mic_channel': 32},
                  {'capture_channels': 10, 'mic_channel': 10}, {'capture_channels': 0},
                  {'capture_channels': 10, 'mic_channel': -1}):
            with self.subTest(m=m), self.assertRaises(ConfigError):
                cfg.load_config(self.write({'measurement': m}), environ={})

    def test_env_errors(self):
        for env in ({'GARAGE_OPS_MCP_ALLOW_WRITE': 'maybe'}, {'GARAGE_OPS_MCP_PORT': 'eighty'},
                    {'GARAGE_OPS_MCP_PORT': '70000'}, {'GARAGE_OPS_MCP_PORT': '1_0_0_0'},
                    {'GARAGE_OPS_MCP_PORT': '\uff19\uff10\uff10\uff10'}, {'GARAGE_OPS_MCP_PORT': '+9000'},
                    {'GARAGE_OPS_MCP_PORT': '009000'}, {'GARAGE_OPS_MCP_PORT': ''},
                    {'GARAGE_OPS_MCP_CAMILLA_PORT': '1_2_3_4'},
                    {'GARAGE_OPS_MCP_MA_URL': 'http://['},
                    {'GARAGE_OPS_MCP_WORKER_URL': 'http://[::1',
                     'GARAGE_OPS_MCP_WORKER_TOKEN_FILE': str(self.dir / 'worker-token')}):
            with self.subTest(env=env), self.assertRaises(ConfigError):
                cfg.load_config(None, environ=env)
        self.assertEqual(cfg.load_config(None, environ={'GARAGE_OPS_MCP_PORT': ' 9000\n'}).port, 9000)

    def test_any_wrong_value_loads_or_is_a_config_error(self):
        values = [None, True, 0, -1, 1.5, '', 'x', 'http://[', [], [[]], [1], ['x'], {}, {'x': 1}, 10 ** 400,
                  'http://h:99999']
        paths = list(key_paths(cfg.DEFAULT))
        self.assertIn(('measurement', 'calibration', 'providers', 'url', 'enabled'), paths)
        for path in paths:
            for value in values:
                file = self.write(nested(path, value))
                try:
                    json.dumps(cfg.load_config(file, environ={}).public())
                except ConfigError:
                    pass
                except Exception as error:  # noqa: BLE001 - any other type is the defect under test
                    self.fail(f'{".".join(path)} = {str(value)[:20]!r} raised {type(error).__name__}: {error}')

    def test_urls_with_impossible_ports_are_refused(self):
        for section in (('music_assistant',), ('measurement', 'rew')):
            for url in ('http://h:99999', 'http://h:0', 'http://h:x', 'http://['):
                with self.subTest(section=section, url=url), self.assertRaises(ConfigError) as caught:
                    cfg.load_config(self.write(nested(section + ('url',), url)), environ={})
                self.assertIn('.'.join(section) + '.url', caught.exception.message)
            for url in ('http://h', 'http://h:65535', 'https://[::1]:8095'):
                with self.subTest(section=section, url=url):
                    cfg.load_config(self.write(nested(section + ('url',), url)), environ={})

    def test_numbers_beyond_the_float_range_are_refused(self):
        for literal in (b'1e999', b'-1e999', b'1' + b'0' * 400):
            for raw in (b'{"limits": {"max_boost_db": %s}}', b'{"measurement": {"limits": {"max_level_dbfs": %s}}}'):
                with self.subTest(literal=literal[:8], raw=raw):
                    self.assertIn('too large', self.refused(raw % literal).message)

    def test_configuration_file_must_be_a_regular_file(self):
        fifo = self.dir / 'fifo.json'
        os.mkfifo(fifo)
        refusal_without_hanging(self, lambda: cfg.load_config(str(fifo), environ={}))
        with self.assertRaises(ConfigError):
            cfg.load_config(str(self.dir), environ={})
        real = self.write({'allow_write': False})
        link = self.dir / 'link.json'
        os.symlink(real, link)
        self.assertFalse(cfg.load_config(str(link), environ={}).allow_write)   # a symlink still loads

    def test_unreadable_and_invalid_json(self):
        with self.assertRaises(ConfigError):
            cfg.load_config(str(self.dir / 'missing.json'), environ={})
        bad = self.dir / 'bad.json'
        bad.write_text('{not json')
        with self.assertRaises(ConfigError):
            cfg.load_config(str(bad), environ={})

    def refused(self, raw):
        """Load a file with these exact bytes; it must be refused. Returns the ConfigError."""
        path = self.dir / 'raw.json'
        path.write_bytes(raw)
        with self.assertRaises(ConfigError) as caught:
            cfg.load_config(str(path), environ={})
        self.assertEqual(caught.exception.details, {'path': str(path)})
        self.assertEqual(len(caught.exception.message.splitlines()), 1)
        return caught.exception

    def test_repeated_keys_are_refused_by_name(self):
        cases = [
            (b'{"allow_write": false, "allow_write": true}', 'allow_write'),
            (b'{"allow_write": false, "allow_write": false}', 'allow_write'),      # even with equal values
            (b'{"allow_write": false, "allow_\\u0077rite": true}', 'allow_write'),  # compared after unescaping
            (b'{"server": {"port": 9000, "port": 9001}}', 'port'),
            (b'{"measurement": {"mic": {"kind": "secret-a", "kind": "secret-b"}}}', 'kind'),
            (b'{"containers": {"names": [{"x": 1, "x": 2}]}}', 'x'),
        ]
        for raw, key in cases:
            with self.subTest(raw=raw):
                error = self.refused(raw)
                self.assertEqual(error.message, f'configuration file repeats the key "{key}"')
        # A hostile key name cannot break the one-line message.
        message = self.refused(b'{"a\\n\\ud800' + b'k' * 5000 + b'": 1, "a\\n\\ud800' + b'k' * 5000 + b'": 2}').message
        self.assertTrue(message.isascii() and len(message) < 200)

    def test_unknown_key_message_is_one_line(self):
        for value, shown in (({'a\nb': 1}, '"a\\nb"'), ({'server': {'x\u2028y': 1}}, '"server.x\\u2028y"'),
                             ({'server': {'hots': 1}}, 'server.hots')):
            with self.subTest(value=value), self.assertRaises(ConfigError) as caught:
                cfg.load_config(self.write(value), environ={})
            self.assertEqual(caught.exception.message, f'unknown configuration key {shown}')

    def test_repeated_comments_are_accepted(self):
        path = self.dir / 'comments.json'
        path.write_text('{"_comment": "a", "_comment": "b", "_comment_x": 1, "_comment_x": 2, "allow_write": false}')
        self.assertFalse(cfg.load_config(str(path), environ={}).allow_write)

    def test_malformed_file_bytes_are_config_errors(self):
        deep = 3000   # parses, but is too deep to copy
        cases = [
            (b'{"state_dir": "/tmp/\xff"}', 'UTF-8'),
            ('{"allow_write": false}'.encode('utf-16'), 'UTF-8'),
            (b'[' * 100000, 'nested too deeply'),
            (b'{"limits": ' + b'[' * deep + b']' * deep + b'}', 'nested too deeply'),
            (b'{"limits": {"max_boost_db": NaN}}', 'NaN or Infinity'),
            (b'{"limits": {"max_boost_db": Infinity}}', 'NaN or Infinity'),
            (b'{"limits": {"max_boost_db": -Infinity}}', 'NaN or Infinity'),
            (b'{"server": {"port": ' + b'9' * 5000 + b'}}', 'not valid JSON'),   # int() digit limit
            (b'', 'not valid JSON'),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw[:40]):
                self.assertIn(expected, self.refused(raw).message)
        with self.assertRaises(ConfigError):
            cfg.load_config('bad\0path', environ={})

    def test_file_size_cap(self):
        body = b'{"allow_write": false}'
        path = self.dir / 'full.json'
        path.write_bytes(body.ljust(1048576))
        self.assertFalse(cfg.load_config(str(path), environ={}).allow_write)
        self.assertIn('larger than 1048576 bytes', self.refused(body.ljust(1048577)).message)

    def test_strict_parsing_does_not_change_valid_configurations(self):
        plain = {k: v for k, v in json.loads(EXAMPLE.read_text(encoding='utf-8')).items()
                 if not k.startswith('_comment')}
        expected = cfg.Config(cfg._merge(cfg.DEFAULT, plain), source=str(EXAMPLE)).public()
        self.assertEqual(cfg.load_config(str(EXAMPLE), environ={}).public(), expected)
        defaults = cfg.Config(copy.deepcopy(cfg.DEFAULT)).public()
        self.assertEqual(cfg.load_config(None, environ={}).public(), defaults)
        empty = self.write({})
        self.assertEqual(cfg.load_config(empty, environ={}).public(), {**defaults, 'source': empty})

    def test_public_projection_has_no_credentials(self):
        token_file = fakes.write_private(self.dir / 'token', fakes.TOKEN)
        ma_file = fakes.write_private(self.dir / 'ma', 'ma-secret-value-1234567890')
        path = self.write({'server': {'token_file': token_file}, 'music_assistant': {'token_file': ma_file}})
        text = json.dumps(cfg.load_config(path, environ={}).public())
        self.assertNotIn(fakes.TOKEN, text)
        self.assertNotIn('ma-secret-value', text)
        self.assertNotIn(token_file, text)
        self.assertIn('"token_file_configured": true', text)

    def test_example_config_is_valid_and_placeholder_only(self):
        self.assertTrue(EXAMPLE.is_file(), 'config/ops-mcp.example.json must ship')
        config = cfg.load_config(str(EXAMPLE), environ={})
        self.assertTrue(config.allow_write and config.allow_playback and config.allow_measure)
        self.assertFalse(config.require_approval)
        self.assertEqual(config.policy.max_boost_db, 0.0)
        self.assertTrue(config.loopback_only())
        # 0-based indexes of interface outputs 3/4/5, where the worker-compiled graph routes.
        self.assertEqual(config.channels, {'left': 2, 'right': 3, 'sub': 4})
        self.assertEqual(set(config.channels.values()), {2, 3, 4})
        self.assertEqual(config.measurement['mic']['kind'], 'interface_input')
        self.assertIsNone(config.measurement['mic']['dbfs_at_94db_spl'])
        raw = json.loads(EXAMPLE.read_text())
        # Both recorder templates are documented, with placeholders only.
        for needle in ('<usb-mic-node-name>', '<interface-capture-node-name>', 'capture_channels 10', '{channels}'):
            self.assertIn(needle, raw['_comment_record_argv'])
        self.assertIn('nominal_unverified', raw['_comment_mic'])


class Credentials(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def config(self, token_file=None):
        data = {'server': {'token_file': token_file}} if token_file else {}
        path = self.dir / 'c.json'
        path.write_text(json.dumps(data))
        return cfg.load_config(str(path), environ={})

    def test_token_file_preferred_over_env(self):
        path = fakes.write_private(self.dir / 'token', fakes.TOKEN + '\n')
        token = cfg.load_bearer_token(self.config(path), environ={'GARAGE_OPS_MCP_TOKEN': 'e' * 40})
        self.assertEqual(token, fakes.TOKEN)

    def test_env_token_and_absent(self):
        self.assertEqual(cfg.load_bearer_token(self.config(), environ={'GARAGE_OPS_MCP_TOKEN': 'e' * 40}), 'e' * 40)
        self.assertIsNone(cfg.load_bearer_token(self.config(), environ={}))

    def test_loose_permissions_rejected_without_echo(self):
        for mode in (0o644, 0o640, 0o604):
            path = fakes.write_private(self.dir / f'token{mode:o}', fakes.TOKEN, mode)
            with self.subTest(mode=oct(mode)), self.assertRaises(ConfigError) as caught:
                cfg.load_bearer_token(self.config(path), environ={})
            self.assertIn('chmod 600', caught.exception.message)
            self.assertNotIn(fakes.TOKEN, json.dumps(caught.exception.payload()))

    def test_symlink_and_missing_rejected(self):
        real = fakes.write_private(self.dir / 'real', fakes.TOKEN)
        link = self.dir / 'link'
        os.symlink(real, link)
        for path in (str(link), str(self.dir / 'absent')):
            with self.subTest(path=path), self.assertRaises(ConfigError):
                cfg.load_bearer_token(self.config(path), environ={})

    def test_fifo_directory_and_unencodable_path_rejected(self):
        fifo = self.dir / 'fifo'
        os.mkfifo(fifo, 0o600)
        refusal_without_hanging(self, lambda: cfg.read_private_secret(str(fifo), 'server token'))
        for path in (str(self.dir), str(self.dir / '\ud800')):
            with self.subTest(path=ascii(path)), self.assertRaises(ConfigError):
                cfg.read_private_secret(path, 'server token')

    def test_weak_tokens_rejected(self):
        for value in ('short', 'has space ' + 'x' * 40, 'ünicode' + 'x' * 40):
            path = fakes.write_private(self.dir / 'weak', value)
            with self.subTest(value=value[:8]), self.assertRaises(ConfigError) as caught:
                cfg.load_bearer_token(self.config(path), environ={})
            self.assertNotIn(value, caught.exception.message)
        with self.assertRaises(ConfigError):
            cfg.load_bearer_token(self.config(), environ={'GARAGE_OPS_MCP_TOKEN': 'too-short'})


if __name__ == '__main__':
    unittest.main()
