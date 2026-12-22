"""garage-audio mcp-config. Synthetic, standard library only; starts no client and opens no connection."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from garage_audio import cli, mcp_client_config

ROOT = Path(__file__).resolve().parents[1]
CLIENTS = ('claude-desktop', 'claude-code', 'cursor')
SCRIPT = '/absolute/path/to/garage-audio/scripts/dashboard-mcp'
SSH = '<user>@<audio-host>'
URL = 'https://<garage-audio-host>:<port>/mcp'
BEARER = 'Bearer <YOUR_BEARER_TOKEN>'
TOKEN_REFERENCE = 'Bearer ${GARAGE_AUDIO_MCP_TOKEN}'
STDIO = {'command': 'sh', 'args': [SCRIPT],
         'env': {'GARAGE_HOST': SSH, 'GARAGE_MCP_CONTAINER': 'garage-audio-dashboard'}}
REMOTE = {'url': URL, 'headers': {'Authorization': BEARER}}
EXPECTED = {
    ('claude-code', 'stdio'): {'type': 'stdio', **STDIO},
    ('cursor', 'stdio'): STDIO,
    ('claude-desktop', 'stdio'): STDIO,
    ('claude-code', 'http'): {'type': 'http', 'url': URL, 'headers': {'Authorization': TOKEN_REFERENCE}},
    ('cursor', 'http'): REMOTE,
    ('claude-desktop', 'http'): {
        'command': 'npx', 'args': ['-y', 'mcp-remote', URL, '--header', 'Authorization:${AUTH_HEADER}'],
        'env': {'AUTH_HEADER': BEARER}},
}


def host_value_pattern():
    spec = importlib.util.spec_from_file_location('host_values', ROOT / 'scripts/check-no-host-values.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PATTERN


class Case(unittest.TestCase):
    def setUp(self):
        # As from an installed wheel, so that no test depends on where this checkout is.
        patcher = patch.object(mcp_client_config, 'WRAPPER', Path('/nonexistent/dashboard-mcp'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def server(self, *argv, name='garage-audio'):
        code, out, err = self.cli('mcp-config', *argv)
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual((list(data), list(data['mcpServers'])), (['mcpServers'], [name]))
        return data['mcpServers'][name]

    def refused(self, *argv):
        code, out, err = self.cli('mcp-config', *argv)
        self.assertEqual((code, out), (2, ''), argv)
        self.assertTrue(err)
        return err


class OutputTests(Case):
    def test_every_client_and_transport(self):
        self.assertEqual(set(EXPECTED), {(c, t) for c in CLIENTS for t in ('stdio', 'http')})
        for (client, transport), expected in EXPECTED.items():
            with self.subTest(client=client, transport=transport):
                self.assertEqual(self.server('--client', client, '--transport', transport), expected)

    def test_defaults_and_alias(self):
        self.assertEqual(self.server(), EXPECTED['claude-code', 'stdio'])
        for client, transport in EXPECTED:
            argv = ('--client', client, '--transport', transport)
            self.assertEqual(self.cli('mcp', 'config', *argv), self.cli('mcp-config', *argv))

    def test_no_host_values(self):
        pattern = host_value_pattern()
        for client, transport in EXPECTED:
            _, out, err = self.cli('mcp-config', '--client', client, '--transport', transport)
            self.assertIsNone(pattern.search(out + err))
            self.assertNotRegex(out + err, r'\d+\.\d+\.\d+\.\d+')
            self.assertTrue(out.endswith('}\n'))

    def test_hint_goes_to_stderr(self):
        files = {'claude-desktop': 'claude_desktop_config.json', 'claude-code': '.mcp.json',
                 'cursor': '~/.cursor/mcp.json'}
        for client, transport in EXPECTED:
            err = self.cli('mcp-config', '--client', client, '--transport', transport)[2]
            self.assertIn(files[client], err)
            self.assertEqual(err.count('\n'), 1)
            self.assertEqual('bearer token' in err, transport == 'http')

    def test_claude_code_token_comes_from_the_environment(self):
        # A project's .mcp.json is normally committed, so nothing may suggest writing the token there.
        code, out, err = self.cli('mcp-config', '--client', 'claude-code', '--transport', 'http')
        self.assertEqual(code, 0)
        self.assertNotIn('YOUR_BEARER_TOKEN', out)
        self.assertIn('export GARAGE_AUDIO_MCP_TOKEN', err)
        self.assertNotIn('Put the real bearer token', err)
        for client in ('claude-desktop', 'cursor'):
            _, out, err = self.cli('mcp-config', '--client', client, '--transport', 'http')
            self.assertIn(BEARER, out)
            self.assertNotIn('GARAGE_AUDIO_MCP_TOKEN', out + err)

    def test_same_path_and_container_rule_as_the_server(self):
        source = (ROOT / 'garage_audio/mcp_server.py').read_text()
        path = re.search(r"^MCP_PATH = '(.+)'$", source, re.MULTILINE).group(1)
        self.assertTrue(URL.endswith('>' + path))
        wrapper = (ROOT / 'scripts/dashboard-mcp').read_text()
        self.assertIn('*[!a-zA-Z0-9_.-]*', wrapper)
        self.assertIn('GARAGE_MCP_CONTAINER:-' + mcp_client_config.DEFAULT_CONTAINER, wrapper)
        self.assertIn('GARAGE_HOST', wrapper)


class OverrideTests(Case):
    def test_stdio(self):
        for client in CLIENTS:
            server = self.server('--client', client, '--name', 'living_room-2', '--ssh-host', 'op@audio.example',
                                 '--container', 'garage-audio-next-dashboard', '--script', '/opt/x/dashboard-mcp',
                                 name='living_room-2')
            self.assertEqual(server['env'], {'GARAGE_HOST': 'op@audio.example',
                                             'GARAGE_MCP_CONTAINER': 'garage-audio-next-dashboard'})
            self.assertEqual(server['args'], ['/opt/x/dashboard-mcp'])

    def test_ssh_hosts(self):
        for host in ('audio', 'op@192.0.2.10', 'op@[2001:db8::1]', 'op_1@audio-1.example', SSH, 'op@<audio-host>'):
            self.assertEqual(self.server('--ssh-host', host)['env']['GARAGE_HOST'], host)

    def test_script_path(self):
        self.assertEqual(self.server('--script', 'scripts/dashboard-mcp')['args'],
                         [os.path.abspath('scripts/dashboard-mcp')])
        wrapper = ROOT / 'scripts/dashboard-mcp'
        with patch.object(mcp_client_config, 'WRAPPER', wrapper):
            self.assertEqual(self.server()['args'], [str(wrapper)])

    def test_url(self):
        url = 'https://audio.example:8443/mcp'
        self.assertEqual(self.server('--transport', 'http', '--url', url)['url'], url)
        self.assertEqual(self.server('--transport', 'http', '--client', 'cursor', '--url', url)['url'], url)
        self.assertEqual(self.server('--transport', 'http', '--client', 'claude-desktop', '--url', url)['args'][2], url)

    def test_bridge_allows_plain_http_only_off_loopback(self):
        for url, flag in (('http://127.0.0.1:8770/mcp', False), ('http://localhost:8770/mcp', False),
                          ('http://[::1]:8770/mcp', False), ('https://audio.example/mcp', False),
                          ('http://127.0.0.2:8770/mcp', True), ('http://audio.example:8770/mcp', True)):
            args = self.server('--client', 'claude-desktop', '--transport', 'http', '--url', url)['args']
            self.assertEqual('--allow-http' in args, flag, url)


class UsageTests(Case):
    def test_choices_and_unknown_options(self):
        self.refused('--client', 'other')
        self.refused('--transport', 'sse')
        self.assertEqual(self.cli('mcp')[0], 2)
        self.refused('--trans', 'http')

    def test_token_option_is_refused_without_repeating_it(self):
        secret = 'synthetic-secret'
        for argv in (['--token', secret], ['--token=' + secret], ['--token', '-' + secret], ['--token'],
                     ['--token', 'Bearer', secret], ['--transport', 'http', '--token', secret]):
            err = self.refused(*argv)
            self.assertNotIn(secret, err)
            self.assertIn('no option for the bearer token', err)
            self.assertEqual(self.cli('mcp', 'config', *argv)[:2], (2, ''))
            self.assertNotIn(secret, self.cli('mcp', 'config', *argv)[2])
        self.assertNotIn('--token', self.cli('mcp-config', '--help')[1])

    def test_options_of_the_other_transport(self):
        self.assertIn('--url', self.refused('--url', 'https://audio.example/mcp'))
        for option in ('--ssh-host', '--container', '--script'):
            self.assertIn(option, self.refused('--transport', 'http', option, 'value'))

    def test_bad_values(self):
        for name in ('', 'a b', 'a.b', 'x' * 65, 'a\n'):
            self.refused('--name', name)
        for container in ('', 'a b', 'a;b', '$(x)', 'a\n'):
            self.refused('--container', container)
        for host in ('', '-oProxyCommand=x', '-host', 'op@-host', 'a b', 'a\n', 'a;b', '$(x)', 'a/b',
                     'op@aud\u00edo', '\u0661', '<', '<>', 'op@<audio host>', 'op@<audio-host'):
            self.refused('--ssh-host=' + host)
        self.refused('--script', '')

    def test_bad_urls_are_not_repeated(self):
        for url in ('', 'audio.example/mcp', 'ftp://audio.example/mcp', 'https:///mcp', 'https://audio.example:x/mcp',
                    'https://user:synthetic-secret@audio.example/mcp', 'https://audio.example/mcp?t=synthetic-secret',
                    'https://audio.example/mcp#synthetic-secret', 'https://audio.example/m cp', 'https://[::1/mcp',
                    'https://audio.example/mcp\n'):
            self.assertNotIn('synthetic-secret', self.refused('--transport', 'http', '--url', url))


if __name__ == '__main__':
    unittest.main()
