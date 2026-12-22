"""One version source: garage_audio/_version.py. Synthetic, standard library only.

The MCP SDK case is skipped when the SDK is not installed; CI also runs this file with it.
"""
import ast
import contextlib
import importlib.metadata
import importlib.util
import io
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

# agent_runtime.py installs the stand-in for jsonschema when that package is missing.
_spec = importlib.util.spec_from_file_location('version_agent_fixtures', ROOT / 'tests/agent_runtime.py')
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))

import garage_audio  # noqa: E402
from garage_audio import _version, cli, mcp_server, ops_mcp  # noqa: E402
from garage_audio.application import Application  # noqa: E402
from garage_audio.ops_mcp import measure_cal  # noqa: E402

VERSION = _version.__version__


def literal(tree):
    """Names of version-like string constants assigned at module level."""
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str) and re.match(r'\d+\.\d+', node.value.value):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name) and target.id.upper().strip('_') == 'VERSION':
                    yield target.id


class SourceTests(unittest.TestCase):
    def test_pyproject_reads_the_literal(self):
        data = tomllib.loads((ROOT / 'pyproject.toml').read_text())
        self.assertNotIn('version', data['project'])
        self.assertIn('version', data['project']['dynamic'])
        self.assertEqual(data['tool']['setuptools']['dynamic']['version'],
                         {'attr': 'garage_audio._version.__version__'})

    def test_every_consumer_agrees(self):
        self.assertRegex(VERSION, r'\A\d+\.\d+\.\d+((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?\Z')
        for value in (garage_audio.__version__, cli.VERSION, ops_mcp.VERSION, measure_cal.VERSION):
            self.assertEqual(value, VERSION)
        self.assertIn(f'/{VERSION} ', measure_cal.USER_AGENT)

    def test_no_second_literal(self):
        found = {(str(path.relative_to(ROOT)), name) for path in (ROOT / 'garage_audio').rglob('*.py')
                 for name in literal(ast.parse(path.read_text()))}
        self.assertEqual(found, {('garage_audio/_version.py', '__version__')})

    def test_documents(self):
        self.assertIn(f'\n## [{VERSION}]', (ROOT / 'CHANGELOG.md').read_text())
        self.assertIn(f'Version {VERSION}.', (ROOT / 'README.md').read_text())

    def test_package_init_works_without_the_version_file(self):
        """The root bootstrap bundles contain __init__.py but not _version.py."""
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory, 'garage_audio')
            package.mkdir()
            for name in ('__init__.py', 'host_config.py'):
                shutil.copy(ROOT / 'garage_audio' / name, package)
            done = subprocess.run([sys.executable, '-B', '-I', '-c',
                                   'import sys; sys.path.insert(0, sys.argv[1]); from garage_audio import host_config',
                                   directory], capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ''))


class RuntimeTests(unittest.TestCase):
    def command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(['version']), 0)
        return out.getvalue().strip()

    def test_metadata_then_literal(self):
        with patch('importlib.metadata.version', side_effect=importlib.metadata.PackageNotFoundError):
            self.assertEqual((garage_audio.version(), cli.version(), self.command()), (VERSION,) * 3)
        with patch('importlib.metadata.version', return_value='9.8.7') as lookup:
            self.assertEqual((garage_audio.version(), cli.version(), self.command()), ('9.8.7',) * 3)
        lookup.assert_called_with('garage-audio')

    def test_unknown_package_attribute(self):
        with self.assertRaises(AttributeError):
            garage_audio.no_such_name

    def test_dashboard_status(self):
        def broker(_):
            return {'muted': True, 'generation': 'synthetic'}
        with tempfile.TemporaryDirectory() as state:
            answer = Application(state, broker).execute('status', {})
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(answer['result']['version'], VERSION)


@unittest.skipUnless(importlib.util.find_spec('mcp'), 'MCP SDK not installed')
class ServerInfoTests(unittest.TestCase):
    def test_canonical_server(self):
        options = mcp_server.build_server()._mcp_server.create_initialization_options()
        self.assertEqual((options.server_name, options.server_version), (mcp_server.SERVER_NAME, VERSION))

    def test_shared_helper_used_by_the_remote_server(self):
        from garage_audio import remote_mcp
        self.assertIs(remote_mcp.fast_mcp, mcp_server.fast_mcp)
        server = mcp_server.fast_mcp('synthetic', 'none', list, dict)
        self.assertEqual(server._mcp_server.create_initialization_options().server_version, VERSION)


if __name__ == '__main__':
    unittest.main()
