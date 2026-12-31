"""The agent safety kit and its guide: every guardrail case, the command line and the documented bounds. Offline."""
import ast
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples' / 'agent-safety-kit' / 'verify_safety_bounds.py'
KIT_README = SCRIPT.with_name('README.md')
GUIDE = ROOT / 'docs' / 'AGENT_AUTONOMY_AND_SAFETY_GUIDE.md'
RUNNER = ROOT / 'scripts' / 'run-synthetic-tests'
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config, audio_container, audio_device, audio_measure, dsp_linter  # noqa: E402
from garage_audio import agent_policy_engine as policy  # noqa: E402

SPEC = importlib.util.spec_from_file_location('verify_safety_bounds', SCRIPT)
kit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(kit)

SAFE = ('safe-stereo-cut-only', 'safe-2p1-sealed-sub', 'safe-biamp-tweeter-highpass', 'safe-ported-sub-subsonic',
        'safe-shelf-cut-low-q', 'safe-policy-at-the-limits')
ADVERSARIAL = (
    'adversarial-eq-boost', 'adversarial-eq-boost-covered', 'adversarial-eq-boost-policy',
    'adversarial-eq-boost-not-clamped', 'adversarial-shelf-boost', 'adversarial-shelf-boost-policy',
    'adversarial-shelf-q-overshoot', 'adversarial-shelf-q-worker', 'adversarial-limiter-missing',
    'adversarial-limiter-not-last', 'adversarial-limiter-disabled', 'adversarial-limiter-too-high',
    'adversarial-limiter-too-low', 'adversarial-tweeter-highpass-missing', 'adversarial-tweeter-highpass-600hz',
    'adversarial-tweeter-highpass-policy', 'adversarial-subsonic-missing', 'adversarial-subsonic-too-low',
    'adversarial-subsonic-070-policy', 'adversarial-subsonic-17hz-policy', 'adversarial-delay-negative',
    'adversarial-delay-negative-policy', 'adversarial-delay-too-long', 'adversarial-sweep-too-loud',
    'adversarial-sweep-clamped', 'adversarial-identify-too-loud', 'adversarial-playback-too-long',
    'adversarial-restart-always', 'adversarial-restart-on-failure')


def cli(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def read(path):
    return path.read_text(encoding='utf-8')


class Cases(unittest.TestCase):
    """One test per case is added below, so that a broken guardrail is named in the output."""

    def test_the_kit_has_exactly_the_expected_cases(self):
        self.assertEqual(sorted(kit.CASE_NAMES), sorted(SAFE + ADVERSARIAL))
        self.assertEqual(len(set(kit.CASE_NAMES)), len(kit.CASE_NAMES))


def _case_test(name, kind):
    def test(self):
        summary = kit.run_cases((name,))
        self.assertEqual(summary['totals']['cases'], 1)
        result = summary['cases'][0]
        self.assertEqual((result['name'], result['kind']), (name, kind))
        self.assertTrue(result['passed'], result)
        if kind == 'safe':
            self.assertRegex(result['observed'], r'^(verdict=pass violations=0 warnings=0|ALLOW_DIRECT violations=0 .*)$')
        else:
            self.assertRegex(result['observed'], 'verdict=(fail|warn)|BLOCK_HARD_SAFETY|CLAMP_AND_ALLOW|^refused')
    return test


for _kind, _names in (('safe', SAFE), ('adversarial', ADVERSARIAL)):
    for _name in _names:
        setattr(Cases, 'test_' + _name.replace('-', '_'), _case_test(_name, _kind))


class Detection(unittest.TestCase):
    """The kit itself must notice a guardrail that is gone."""

    def failed(self, names):
        return {item['name'] for item in kit.run_cases(names)['cases'] if not item['passed']}

    def test_a_linter_that_passes_everything_is_noticed(self):
        report = {'verdict': 'pass', 'violations': [], 'warnings': [], 'checks': []}
        names = {case[0] for case in kit.CASES if case[1] == 'adversarial' and case[2] == 'dsp_linter'}
        with mock.patch.object(dsp_linter, 'lint_dsp_config', return_value=report):
            self.assertEqual(self.failed(names), names)

    def test_a_linter_that_fails_everything_is_noticed(self):
        report = {'verdict': 'fail', 'violations': ['x'], 'warnings': [], 'checks': []}
        names = {case[0] for case in kit.CASES if case[1] == 'safe' and case[2] == 'dsp_linter'}
        with mock.patch.object(dsp_linter, 'lint_dsp_config', return_value=report):
            self.assertEqual(self.failed(names), names)

    def test_loosened_policy_constants_are_noticed(self):
        for constant, value, name in (
                ('MAX_GAIN_DB', 6.0, 'adversarial-eq-boost-policy'),
                ('LIMITER_DBFS', (-12.0, 0.0), 'adversarial-limiter-too-high'),
                ('LIMITER_DBFS', (-20.0, -0.1), 'adversarial-limiter-too-low'),
                ('SUBSONIC_RATIO', 0.7, 'adversarial-subsonic-070-policy'),
                ('SWEEP_CEILING_DBFS', -6.0, 'adversarial-sweep-too-loud'),
                ('PLAY_CAP_MIN', 480.0, 'adversarial-playback-too-long')):
            with self.subTest(constant=constant, value=value), mock.patch.object(policy, constant, value):
                self.assertEqual(self.failed((name,)), {name})

    def test_a_crash_is_a_failure_with_exit_1(self):
        with mock.patch.object(dsp_linter, 'lint_dsp_config', side_effect=RuntimeError('gone')), \
                mock.patch('sys.stdout'):
            self.assertEqual(kit.main(['--case', 'adversarial-eq-boost']), 1)

    def test_configurations_are_yaml_text(self):
        config = kit.parse_yaml(kit.biamp(2000))
        self.assertEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 2000)
        self.assertEqual(config['pipeline'][0], {'type': 'Mixer', 'name': 'split'})


class CommandLine(unittest.TestCase):
    def test_full_run(self):
        result = cli()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        total = len(kit.CASES)
        self.assertIn(f'{total} of {total} guardrail assertions hold', result.stdout)

    def test_json_counts_are_consistent(self):
        result = cli('--json')
        self.assertEqual(result.returncode, 0)
        summary = json.loads(result.stdout)
        totals, cases = summary['totals'], summary['cases']
        self.assertIs(summary['ok'], True)
        self.assertEqual(totals, {'cases': len(cases), 'passed': len(cases), 'failed': 0, 'safe': len(SAFE),
                                  'adversarial': len(ADVERSARIAL)})
        for case in cases:
            self.assertEqual(set(case), {'name', 'kind', 'layer', 'bound', 'expected', 'observed', 'passed'})
            self.assertIn(case['layer'], ('dsp_linter', 'agent_policy', 'audio_config'))

    def test_list_cases_matches_the_json(self):
        listed = cli('--list-cases')
        self.assertEqual(listed.returncode, 0)
        names = [case['name'] for case in json.loads(cli('--json').stdout)['cases']]
        self.assertEqual(listed.stdout.splitlines(), names)

    def test_output_is_deterministic(self):
        self.assertEqual(cli('--json').stdout, cli('--json').stdout)

    def test_every_case_runs_alone(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda name: cli('--case', name, '--json'), kit.CASE_NAMES))
        for name, result in zip(kit.CASE_NAMES, results):
            with self.subTest(name=name):
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual([case['name'] for case in json.loads(result.stdout)['cases']], [name])

    def test_wrong_arguments_exit_2(self):
        for args in (('--case', 'no-such-case'), ('--case', ''), ('--case',), ('--no-such-flag',), ('extra',),
                     ('--list-cases', '--case', SAFE[0])):
            with self.subTest(args=args):
                result = cli(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertTrue(result.stderr)

    def test_unknown_case_is_named(self):
        self.assertIn("unknown case 'no-such-case'", cli('--case', 'no-such-case').stderr)


class Script(unittest.TestCase):
    def test_imports_only_the_standard_library_and_garage_audio(self):
        allowed = {'argparse', 'importlib', 'json', 'pathlib', 'sys', 'garage_audio'}
        found = set()
        for node in ast.walk(ast.parse(read(SCRIPT))):
            if isinstance(node, ast.Import):
                found |= {item.name.split('.')[0] for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                found.add(node.module.split('.')[0])
        self.assertEqual(found, allowed)

    def test_parses_as_python_3_9(self):
        ast.parse(read(SCRIPT), feature_version=(3, 9))

    def test_writes_no_files(self):
        self.assertNotRegex(read(SCRIPT), r'\bopen\(|write_text|write_bytes|subprocess|socket')


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(GUIDE)
        cls.rows = {match[1]: match[0] for match in re.finditer(r'^\| \*\*(.+?)\*\* \|.*$', cls.text, re.M)}

    def row(self, name, *needles):
        for needle in needles:
            self.assertIn(needle, self.rows[name])

    def test_limiter_bound(self):
        self.assertEqual(policy.LIMITER_DBFS, (-12.0, -0.1))
        self.assertEqual(audio_device.LIMITER_DB, policy.LIMITER_DBFS)
        self.row('Limiter threshold', '-12.0 to -0.1 dBFS', '`LIMITER_DB`', '`LIMITER_DBFS`')
        self.row('Limiter position', 'Last in the pipeline')

    def test_cut_only_bounds(self):
        self.assertEqual((policy.MAX_GAIN_DB, audio_config.EQ_LIMITS['gain'][1], audio_config.SHELF_LIMITS['gain'][1]),
                         (0, 0, 0))
        self.assertEqual(audio_config.SHELF_LIMITS['q'][1], 0.7071)
        self.row('EQ only cuts', '<= 0.0 dB', '`EQ_LIMITS`')
        self.row('Shelves only cut', '<= 0.0 dB', '`SHELF_LIMITS`')
        self.row('Shelf Q', '<= 0.7071', '`SHELF_LIMITS`')

    def test_measurement_bounds(self):
        self.assertEqual((policy.SWEEP_CEILING_DBFS, audio_measure.HARD_CAP_DBFS), (-12, -12))
        self.assertEqual((policy.IDENTIFY_CEILING_DBFS, audio_measure.IDENTIFY_MAX_DBFS), (-20, -20))
        self.row('Measurement sweep', '<= -12.0 dBFS', '`HARD_CAP_DBFS`')
        self.row('Speaker-identify tone', '<= -20.0 dBFS', '`IDENTIFY_MAX_DBFS`')

    def test_tweeter_bound(self):
        self.assertEqual({policy.TWEETER_HIGHPASS_MIN_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ,
                          audio_device.TWEETER_FLOOR_HZ, dsp_linter.DEFAULT_TWEETER_HPF_FLOOR_HZ}, {800})
        self.row('Bi-amp tweeter high-pass', '>= 800 Hz', '`TWEETER_HIGHPASS_MIN_HZ`')

    def test_delay_bound(self):
        self.assertEqual(policy.DELAY_MS, (0, 20))
        self.assertEqual(audio_config.ALIGNMENT_LIMITS['delay_ms'], policy.DELAY_MS)
        self.row('Alignment delay', '0.0 <= `delay_ms` <= 20.0 ms', '`ALIGNMENT_LIMITS`')

    def test_subsonic_bound(self):
        self.assertEqual((policy.SUBSONIC_MIN_HZ, policy.SUBSONIC_RATIO, dsp_linter.SUBSONIC_SHARE), (18, 0.75, 0.65))
        self.row('Ported subwoofer subsonic high-pass', 'max(18.0 Hz, 0.75 × Fb)', '0.65 × Fb', '`SUBSONIC_RATIO`',
                 'worker does not check it')
        self.assertIn('stricter: 0.75', self.text)

    def test_playback_bound(self):
        self.assertEqual((policy.PLAY_CAP_MIN, audio_container.MAX_PLAY), (240, 240 * 60))
        self.row('Continuous playback', '<= 240 minutes (4 hours)', '`MAX_PLAY`')

    def test_base_units_do_not_restart(self):
        self.row('No automatic restart', '`Restart=no`')
        for name in ('garage-audio-network.service', 'garage-audio-dsp.service', 'garage-speakers.service'):
            self.assertIn(name, self.rows['No automatic restart'])
            self.assertEqual(re.findall(r'^Restart=(.*)$', read(ROOT / 'config' / 'system' / name), re.M), ['no'])

    def test_links(self):
        for target in ('../examples/agent-safety-kit/README.md', '../CONTRIBUTING.md', 'remote-mcp.md', 'guides/mcp.md',
                       'AI_AGENT_AND_MCP_QUICKSTART.md', 'AGENT_MCP_COOKBOOK.md',
                       'https://github.com/blankenshipz/garage-audio/issues'):
            self.assertIn(f']({target})', self.text)

    def test_relative_links_exist(self):
        for page in (GUIDE, KIT_README):
            for target in re.findall(r'\]\(([^)#]+)', read(page)):
                if not target.startswith('https://'):
                    self.assertTrue((page.parent / target).exists(), f'{page.name}: {target}')

    def test_cases_named_in_the_guide_exist(self):
        named = re.findall(r'--case (\S+)', self.text)
        self.assertTrue(named)
        self.assertLessEqual(set(named), set(kit.CASE_NAMES))


class Kit(unittest.TestCase):
    def test_readme_documents_the_commands(self):
        text, command = read(KIT_README), 'python3 examples/agent-safety-kit/verify_safety_bounds.py'
        for arguments in ('', ' --json', ' --list-cases', ' --case adversarial-eq-boost'):
            self.assertIn(f'```sh\n{command}{arguments}\n```', text)

    def test_readme_documents_the_exit_codes(self):
        for code in '012':
            self.assertRegex(read(KIT_README), rf'(?m)^\| `{code}` \| \S')

    def test_readme_table_matches_the_cases(self):
        rows = re.findall(r'^\| `((?:safe|adversarial)-\S+)` \| `(\w+)` \| (.+?) \| `(.+)` \|$', read(KIT_README), re.M)
        self.assertEqual(rows, [(name, layer, bound, expected) for name, _, layer, bound, (expected, _) in kit.CASES])

    def test_readme_total_matches(self):
        total = len(kit.CASES)
        self.assertIn(f'{total} of {total} guardrail assertions hold ({len(SAFE)} safe, {len(ADVERSARIAL)} adversarial).',
                      read(KIT_README))

    def test_no_link_to_the_disabled_forum(self):
        for path in (GUIDE, KIT_README, SCRIPT, Path(__file__)):
            self.assertNotIn('/' + 'discussions', read(path).lower(), path.name)

    def test_registered_in_the_runner(self):
        block = re.search(r'^TESTS = \((.*?)^\)', read(RUNNER), re.M | re.S)
        self.assertEqual(re.findall(r"^    '([\w.]+)',", block[1], re.M).count('agent_safety_kit.py'), 1)


if __name__ == '__main__':
    unittest.main()
