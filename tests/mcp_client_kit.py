"""examples/mcp-client-kit and docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md against the live tool registry.

Synthetic, standard library only: no network, no audio hardware, no MCP SDK. The fake secrets and
addresses are put together at run time, so that no scanner finds one in this file.
"""
import contextlib
import copy
import io
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
KIT = ROOT / 'examples/mcp-client-kit'
SCRIPT = KIT / 'validate_mcp_configs.py'
GUIDE = ROOT / 'docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md'
CLAUDE, CURSOR, OPENCODE = 'claude_desktop_config.json', 'cursor_mcp.json', 'opencode_mcp.json'
URL, BEARER = 'http://<GARAGE_HOST>:8766/mcp', 'Bearer <YOUR_MCP_TOKEN>'
KITTED = runpy.run_path(str(SCRIPT))
WORKFLOWS = ('Tune my garage for a Friday workshop session',
             'Diagnose muddy bass when the garage door is open vs closed',
             'Protect my ported sub & bi-amped tweeters before a party',
             'Run a daily playback & hardware health audit')


def load(name):
    return json.loads((KIT / name).read_text(encoding='utf-8'))


def ip(*parts):
    return '.'.join(map(str, parts))


class Case(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = KITTED['main']([str(arg) for arg in args])
        return status, out.getvalue()

    def write(self, name, content):
        path = self.tmp / name
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
        return path

    def check(self, content, name=CURSOR):
        return self.run_main(self.write(name, content))

    def cursor(self, **changes):
        data = load(CURSOR)
        data['mcpServers']['garage-audio-ops'].update(changes)
        return data


class TemplateTests(Case):
    def test_exactly_the_expected_templates(self):
        self.assertEqual({path.name for path in KIT.glob('*.json')}, {CLAUDE, CURSOR, OPENCODE})

    def test_claude_desktop_uses_mcp_remote(self):
        entry = load(CLAUDE)['mcpServers']['garage-audio-ops']
        self.assertEqual(entry['command'], 'npx')
        self.assertEqual(entry['args'], ['-y', 'mcp-remote', URL, '--header', 'Authorization:${AUTH_HEADER}'])
        self.assertEqual(entry['env'], {'AUTH_HEADER': BEARER})

    def test_cursor_uses_http(self):
        self.assertEqual(load(CURSOR), {'mcpServers': {'garage-audio-ops': {
            'url': URL, 'headers': {'Authorization': BEARER}}}})

    def test_opencode_uses_a_remote_server(self):
        entry = load(OPENCODE)['mcp']['servers']['garage-audio-ops']
        self.assertEqual((entry['type'], entry['url'], entry['oauth']), ('remote', URL, False))
        self.assertEqual(entry['headers'], {'Authorization': BEARER})

    def test_only_documented_placeholders(self):
        for name in (CLAUDE, CURSOR, OPENCODE):
            with self.subTest(name):
                self.assertEqual(set(re.findall(r'<[^<>]*>', (KIT / name).read_text(encoding='utf-8'))),
                                 {'<GARAGE_HOST>', '<YOUR_MCP_TOKEN>'})

    def test_endpoint_matches_the_server(self):
        from garage_audio.ops_mcp.config import load_config
        from garage_audio.ops_mcp.transport import MCP_PATH
        config = load_config(None, environ={})
        self.assertTrue(URL.endswith(f':{config.port}{MCP_PATH}'))
        self.assertEqual(config.host, '127.0.0.1')


class ValidatorPassTests(Case):
    def test_kit_passes_as_a_command(self):
        done = subprocess.run([sys.executable, str(SCRIPT)], cwd=self.tmp, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_kit_and_guide_pass(self):
        status, out = self.run_main('--guide', GUIDE)
        self.assertEqual(status, 0, out)

    def test_explicit_files_pass(self):
        status, out = self.run_main(KIT / CLAUDE, KIT / OPENCODE)
        self.assertEqual(status, 0, out)
        self.assertNotIn(CURSOR, out)

    def test_documentation_and_loopback_addresses_pass(self):
        for host in ('127.0.0.1', '192.0.2.10', '198.51.100.7', '203.0.113.9', 'garage-audio.example.local'):
            with self.subTest(host):
                self.assertEqual(self.check(self.cursor(url=f'http://{host}:8766/mcp'))[0], 0)

    def test_stdio_entry_passes(self):
        status, out = self.check({'mcpServers': {'garage-audio-ops': {
            'command': '/absolute/path/to/garage-audio/.venv/bin/python',
            'args': ['-m', 'garage_audio.ops_mcp', '--config', '/absolute/path/to/ops-config.json']}}})
        self.assertEqual(status, 0, out)

    def test_json_report(self):
        status, out = self.run_main('--json', '--guide', GUIDE)
        report = json.loads(out)
        self.assertEqual((status, report['ok'], report['exit_status']), (0, True, 0))
        self.assertEqual(len(report['files']), 5)  # three templates, the README and the guide


class LeakTests(Case):
    def refused(self, content, secret, name=CURSOR):
        status, out = self.check(content, name)
        self.assertEqual(status, 2, out)
        self.assertNotIn(secret, out, 'the report must not repeat the value')

    def test_known_token_prefixes(self):
        for secret in ('sk-' + 'a1B2' * 8, 'ghp_' + 'Z9y8' * 9, 'github_pat_' + 'q7' * 12, 'xoxb-' + '12ab' * 5):
            with self.subTest(secret[:4]):
                self.refused(self.cursor(headers={'Authorization': 'Bearer ' + secret}), secret)

    def test_long_random_strings(self):
        for secret in ('Ab3dEf6h' * 6, '0123456789abcdef' * 4):
            with self.subTest(length=len(secret)):
                self.refused(self.cursor(note=secret), secret)

    def test_short_literal_password(self):
        self.refused(self.cursor(headers={'Authorization': 'Bearer hunter'}), 'hunter')

    def test_token_in_the_claude_environment(self):
        data = load(CLAUDE)
        data['mcpServers']['garage-audio-ops']['env']['AUTH_HEADER'] = 'Bearer opensesame'
        self.refused(data, 'opensesame', CLAUDE)

    def test_private_and_tailnet_addresses(self):
        for host in (ip(10, 1, 2, 3), ip(172, 16, 0, 5), ip(172, 31, 9, 9), ip(192, 168, 1, 10), ip(100, 64, 0, 1),
                     ip(100, 127, 3, 4)):
            with self.subTest(host):
                self.refused(self.cursor(url=f'http://{host}:8766/mcp'), host)

    def test_public_address(self):
        self.refused(self.cursor(url=f'http://{ip(8, 8, 4, 4)}:8766/mcp'), ip(8, 8, 4, 4))

    def test_home_directory_and_tailnet_name(self):
        for value in ('/' + 'home/someone/ops.json', 'box.tail' + 'net1.ts' + '.net'):
            with self.subTest(value):
                self.refused(self.cursor(note=value), value)

    def test_value_hidden_by_a_json_escape(self):
        host = ip(10, 1, 2, 3)
        text = json.dumps(self.cursor(note='X')).replace('"X"', '"' + host.replace('.', '\\u002e') + '"')
        self.refused(text, host)

    def test_leak_in_malformed_json_is_still_a_leak(self):
        secret = 'ghp_' + 'Z9y8' * 9
        self.refused('{"token": "' + secret + '"', secret)

    def test_leak_in_a_guide(self):
        path = self.write('guide.md', f'Open http://{ip(192, 168, 1, 10)}:8766/mcp\n')
        self.assertEqual(self.run_main('--guide', path)[0], 2)

    def test_json_report_of_a_leak_is_redacted(self):
        secret = 'sk-' + 'a1B2' * 8
        status, out = self.run_main('--json', self.write(CURSOR, self.cursor(note=secret)))
        self.assertEqual((status, json.loads(out)['exit_status']), (2, 2))
        self.assertNotIn(secret, out)


class ProblemTests(Case):
    def test_malformed_json(self):
        for text in ('{"mcpServers": ', '', '{"mcpServers": {}, "mcpServers": {}}', '{"mcpServers": NaN}'):
            with self.subTest(text):
                status, out = self.check(text)
                self.assertEqual(status, 1, out)
                self.assertIn('not valid JSON', out)

    def test_wrong_top_level(self):
        for data in ([], {}, {'servers': {}}, {'mcpServers': {}}, {'mcpServers': []}, {'mcp': []}, {'mcpServers': {'x': 1}}):
            with self.subTest(data=data):
                self.assertEqual(self.check(data)[0], 1)

    def test_wrong_url(self):
        for url in ('http://<GARAGE_HOST>:8766/', 'http://<GARAGE_HOST>:9999/mcp', 'http://my-host:8766/mcp', 7):
            with self.subTest(url):
                self.assertEqual(self.check(self.cursor(url=url))[0], 1)

    def test_missing_header_and_other_placeholder(self):
        for headers in ({}, {'Authorization': 'Bearer <TOKEN>'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.check(self.cursor(headers=headers))[0], 1)

    def test_unknown_key(self):
        status, out = self.check(self.cursor(verify=False))
        self.assertEqual(status, 1)
        self.assertIn('unknown key verify', out)

    def test_claude_without_the_header_argument(self):
        data = copy.deepcopy(load(CLAUDE))
        del data['mcpServers']['garage-audio-ops']['args'][-2:]
        self.assertEqual(self.check(data, CLAUDE)[0], 1)

    def test_opencode_must_be_remote_without_oauth(self):
        for change in ({'type': 'local'}, {'oauth': True}):
            with self.subTest(change=change):
                data = load(OPENCODE)
                data['mcp']['servers']['garage-audio-ops'].update(change)
                self.assertEqual(self.check(data, OPENCODE)[0], 1)

    def test_command_of_another_server(self):
        self.assertEqual(self.check({'mcpServers': {'x': {'command': 'python', 'args': ['-m', 'http.server']}}})[0], 1)

    def test_missing_file_and_missing_template(self):
        self.assertEqual(self.run_main(self.tmp / 'none.json')[0], 1)
        self.assertEqual(KITTED['validate'](directory=self.tmp)['exit_status'], 1)


class ToolNameTests(Case):
    def test_live_tools_are_the_union_of_the_servers(self):
        from garage_audio.capability_registry import REGISTRY
        from garage_audio.mcp_server import LEGACY_TOOLS
        from garage_audio.ops_mcp.tools import TOOL_NAMES
        self.assertEqual(KITTED['live_tools'](), set(TOOL_NAMES) | set(REGISTRY.names()) | set(LEGACY_TOOLS)
                         | {'garage_status', 'garage_capabilities', 'garage_diagnostics'})

    def test_tool_list_of_a_template(self):
        self.assertEqual(self.check(self.cursor(alwaysAllow=['get_status', 'diagnose']))[0], 0)
        status, out = self.check(self.cursor(alwaysAllow=['get_status', 'get_statuses']))
        self.assertEqual(status, 1)
        self.assertIn('unknown tool get_statuses', out)

    def test_unknown_tools_in_a_guide(self):
        for text in ('Call `dsp_boost_everything` now.\n', 'Call `measure_sweeps(channel="sub")`.\n',
                     '| Tool | Access |\n|---|---|\n| `wrongname` | read |\n',
                     "```python\nsession.call_tool('no_such_tool', {})\n```\n"):
            with self.subTest(text):
                status, out = self.run_main('--guide', self.write('guide.md', text))
                self.assertEqual(status, 1, out)
                self.assertIn('unknown tool', out)

    def test_other_code_spans_are_not_tools(self):
        path = self.write('guide.md', 'Set `allow_write`, then `get_status`. See `tweeter_highpass_hz`.\n')
        self.assertEqual(self.run_main('--guide', path)[0], 0)


class GuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')
        cls.readme = (KIT / 'README.md').read_text(encoding='utf-8')
        cls.flat = ' '.join(cls.text.split())

    def section(self, title, level='###'):
        self.assertIn(f'\n{level} {title}\n', self.text)
        body = self.text.split(f'\n{level} {title}\n', 1)[1]
        return re.split(r'\n#{2,%d} ' % len(level), body, maxsplit=1)[0]

    def test_every_tool_name_exists(self):
        tools = KITTED['live_tools']()
        prefixes = tuple({name.split('_')[0] + '_' for name in tools})
        named = {name for name in re.findall(r'`([a-z][a-z0-9_]*)`', self.text)
                 if name in tools or name.startswith(prefixes)}
        self.assertGreater(len(named), 40)
        self.assertEqual(named - tools, set())
        self.assertEqual(KITTED['markdown_tools'](self.text, tools) - tools, set())

    def test_workflows_have_a_prompt_and_ordered_ops_tools(self):
        from garage_audio.ops_mcp.tools import BY_NAME
        for title in WORKFLOWS:
            with self.subTest(title):
                body = self.section(title)
                self.assertIn('\n> ', body)
                rows = re.findall(r'^\| (\d+) \| (.*?) \| (\w+) \|', body, re.M)
                self.assertGreaterEqual(len(rows), 8)
                self.assertEqual([int(row[0]) for row in rows], list(range(1, len(rows) + 1)))
                for _, tools, access in rows:
                    for name in re.findall(r'`(\w+)`', tools):
                        self.assertEqual(BY_NAME[name].access, access, name)

    def test_daily_audit_is_read_only(self):
        rows = re.findall(r'^\| \d+ \| .*? \| (\w+) \|', self.section(WORKFLOWS[3]), re.M)
        self.assertEqual(set(rows), {'read'})

    def test_recipes_equal_the_kit(self):
        for title, name in (('Claude Desktop', CLAUDE), ('Cursor', CURSOR), ('OpenCode', OPENCODE)):
            with self.subTest(title):
                block = re.search(r'```json\n(.*?)```', self.section(title), re.S)[1]
                self.assertEqual(json.loads(block), load(name))

    def test_python_recipes_compile(self):
        blocks = re.findall(r'```python\n(.*?)```', self.section('Python'), re.S)
        self.assertEqual(len(blocks), 2)
        for block in blocks:
            compile(block, 'guide', 'exec')
        self.assertIn('stdio_client', blocks[0])
        self.assertIn('streamablehttp_client', blocks[1])

    def test_read_only_configuration_is_valid(self):
        from garage_audio.ops_mcp.config import load_config
        block = re.search(r'```json\n(.*?)```', self.section('Start read-only', '##'), re.S)[1]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ops-config.json'
            path.write_text(block, encoding='utf-8')
            path.chmod(0o600)
            config = load_config(str(path), environ={})
        self.assertEqual((config.allow_write, config.allow_playback, config.allow_measure), (False,) * 3)

    def test_safety_bounds_match_the_code(self):
        from garage_audio import audio_config, audio_container, audio_device, audio_measure, audio_tuning
        from garage_audio import multisub_optimizer_engine as multisub
        from garage_audio.ops_mcp import safety
        self.assertEqual(audio_config.EQ_LIMITS['gain'], (-12, 0))
        self.assertEqual(audio_config.SHELF_LIMITS['q'], (0.4, 0.7071))
        self.assertEqual(audio_device.LIMITER_DB, (-12.0, -0.1))
        self.assertEqual(audio_tuning.MEASUREMENT_HARD_CAP_DBFS, -12.0)
        self.assertEqual(audio_measure.IDENTIFY_MAX_DBFS, -20.0)
        self.assertEqual(audio_config.TWEETER_HIGHPASS_MIN_HZ, 800)
        self.assertEqual(audio_config.ALIGNMENT_LIMITS['delay_ms'], (0, 20))
        self.assertEqual((multisub.SUBSONIC_MIN_HZ, multisub.SUBSONIC_FACTOR), (18.0, 0.7))
        self.assertEqual(audio_container.MAX_PLAY, 240 * 60)
        self.assertEqual((safety.DEFAULTS['max_boost_db'], safety.HARD['max_boost_db']), (3.0, 6.0))
        self.assertEqual((safety.DEFAULTS['delay_max_ms'], safety.HARD['delay_max_ms']), (20.0, 50.0))
        body = self.section('Hard speaker-safety bounds', '##')
        for needle in ('Cut-only EQ, at most 0 dB', 'Shelf Q at most 0.7071', 'Limiter from -12 to -0.1 dBFS',
                       'MEASUREMENT_HARD_CAP_DBFS', 'at most -12 dBFS', 'IDENTIFY_MAX_DBFS', 'at most -20 dBFS',
                       'at least 800 Hz', 'from 0 to 20 ms', 'max(18.0, 0.7 * Fb)', 'at most 240 minutes',
                       '3 dB by default, 6 dB at most'):
            with self.subTest(needle):
                self.assertIn(needle, body)

    def test_bounds_name_existing_code(self):
        for constant, path in re.findall(r'`([A-Z_]+)` in `(garage_audio/[\w/]+\.py)`', self.text):
            with self.subTest(constant):
                self.assertRegex((ROOT / path).read_text(encoding='utf-8'), rf'(?m)^{constant}\s*=')

    def test_legacy_mode_is_not_oversold(self):
        self.assertIn('No tweeter high-pass is required, no missing limiter is added, and nothing stops the music after '
                      '4 hours.', self.flat)
        self.assertIn('The ported-sub rule is a planning rule.', self.flat)

    def test_transport_and_switches_are_described(self):
        for needle in ('Authorization: Bearer', '127.0.0.1:8766', '127.0.0.1:8770/mcp', 'server.token_file',
                       'GARAGE_OPS_MCP_TOKEN', 'allow_write', 'allow_playback', 'allow_measure', 'require_approval', 'agent_ask'):
            with self.subTest(needle):
                self.assertIn(needle, self.text)

    def test_calls_to_action(self):
        for text in (self.text, self.readme):
            self.assertNotIn('/discussions', text)
        for needle in ('https://github.com/blankenshipz/garage-audio/issues',
                       'https://github.com/blankenshipz/garage-audio/pulls', '(../CONTRIBUTING.md)'):
            self.assertIn(needle, self.text)

    def test_links_resolve(self):
        links = runpy.run_path(str(ROOT / 'tests/docs_links.py'))
        for path in (GUIDE, KIT / 'README.md'):
            found = list(links['links'](path.read_text(encoding='utf-8')))
            self.assertTrue(found)
            for line, target in found:
                with self.subTest(file=path.name, line=line, target=target):
                    self.assertIsNone(links['problem'](path, target))


class RunnerTests(unittest.TestCase):
    def test_registered(self):
        self.assertIn("    'mcp_client_kit.py',\n", (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
