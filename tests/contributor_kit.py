"""Contributor kit: the preflight script, its two pages and the numbers they state. Synthetic, standard library only.

Broken repositories are small copies in a temporary directory; the real one is only read.
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SCRIPT = ROOT / 'examples/contributor-kit/verify_engine_pr.py'
GUIDE = ROOT / 'docs/ARCHITECTURE_AND_SAFETY_MODEL.md'
README = ROOT / 'examples/contributor-kit/README.md'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = load('verify_engine_pr', SCRIPT)
docs_links = load('contributor_kit_docs_links', ROOT / 'tests/docs_links.py')
inventory = load('contributor_kit_inventory', ROOT / 'tests/test_inventory.py')

TRIO = list(kit.ADJACENT)
RUNNER_TEXT = """TESTS = (
{tests}
)
LIVE_VARIABLES = ('GARAGE_TEST_HOST',)
"""
INVENTORY_TEXT = """import re
WORKFLOW = '.github/workflows/ci.yml'
JOB = 'python-dependency-tests'
LIVE = ('live.py',)
HELPERS = ('helper.py',)
HELPER_PATTERN = re.compile(r'_fixtures?\\.py$')
UNREVIEWED = ('old.py',)
UNREVIEWED_MAX = 1
"""
WORKFLOW_TEXT = """jobs:
  python-dependency-tests:
    steps:
      # python tests/commented.py
      - run: python tests/numeric.py
  other:
    steps:
      - run: python tests/elsewhere.py
"""
ENGINE_TEXT = """import argparse
if __name__ == '__main__':
    argparse.ArgumentParser().parse_args()
"""


def call(*args):
    """(status, stdout, stderr) of the command, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = kit.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def by_id(report):
    return {item['id']: item for item in report['checks']}


class LiveRepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = kit.preflight(ROOT, fast=True)

    def test_static_checks_pass(self):
        self.assertTrue(self.report['ok'], kit.text(self.report))
        self.assertEqual(self.report['summary'], {'pass': 3, 'fail': 0, 'warn': 0, 'skip': 3})

    def test_lists_are_those_of_the_inventory_test(self):
        lists = kit.runner_lists(ROOT)
        self.assertEqual(lists['TESTS'], inventory.runner_tuple('TESTS'))
        self.assertEqual(lists['LIVE_VARIABLES'], inventory.runner_tuple('LIVE_VARIABLES'))
        self.assertEqual(kit.dependency_tests(ROOT, inventory.WORKFLOW, inventory.JOB), inventory.dependency_tests())

    def test_this_file_is_registered_once_after_the_advisors(self):
        tests = kit.runner_lists(ROOT)['TESTS']
        self.assertEqual(tests.count('contributor_kit.py'), 1)
        self.assertGreater(tests.index('contributor_kit.py'), tests.index(TRIO[-1]))

    def test_the_three_scripts_exist(self):
        for _, _, command in kit.SCRIPTS:
            self.assertTrue((ROOT / command[0]).is_file(), command[0])

    def test_boot_inputs_script_passes(self):
        # The quickest of the three; the others have their own places in CI.
        _, title, command = kit.SCRIPTS[2]
        status, output, _ = kit.run(ROOT, [sys.executable, '-B', *command], 60)
        self.assertEqual(status, 0, f'{title}: {output}')

    def test_command_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, '-B', str(SCRIPT), '--repo-root', str(ROOT), '--fast', '--json'],
                                  cwd=folder, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout), self.report)

    def test_real_engine(self):
        checks = by_id(kit.preflight(ROOT, fast=True, engine='garage_audio.group_delay_advisor'))
        self.assertEqual((checks['engine_import']['status'], checks['engine_help']['status']), ('pass', 'pass'))

    def test_real_module_without_a_command_line(self):
        checks = by_id(kit.preflight(ROOT, fast=True, engine='garage_audio.rack_thermal_advisor'))
        self.assertEqual((checks['engine_import']['status'], checks['engine_help']['status']), ('pass', 'fail'))
        self.assertIn('cli.py', checks['engine_help']['problems'][0])


class SyntheticCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / 'repo'
        self.tests = ['first.py', *TRIO, 'last.py']
        for name in (*self.tests, 'live.py', 'helper.py', 'old.py', 'numeric.py', 'some_fixture.py', 'some_fixtures.py'):
            self.write('tests/' + name, '')
        self.write(kit.INVENTORY, INVENTORY_TEXT)
        self.tests.append('test_inventory.py')
        self.write('.github/workflows/ci.yml', WORKFLOW_TEXT)
        self.register(self.tests)
        for _, _, command in kit.SCRIPTS:
            self.write(command[0], '')
        self.write('garage_audio/__init__.py', '')
        self.write('garage_audio/good_engine.py', ENGINE_TEXT)

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def register(self, tests):
        self.write(kit.RUNNER, RUNNER_TEXT.format(tests='\n'.join(f'    {name!r},' for name in tests)))

    def fast(self, **options):
        return kit.preflight(self.root, fast=True, **options)

    def fails(self, check, text, report=None):
        report = report or self.fast()
        self.assertEqual((report['ok'], report['exit_code']), (False, 1))
        item = by_id(report)[check]
        self.assertEqual(item['status'], 'fail')
        self.assertIn(text, '\n'.join([item['detail'], *item['problems']]))
        return item


class AdjacencyTests(SyntheticCase):
    def test_good_copy_passes(self):
        self.assertTrue(self.fast()['ok'], kit.text(self.fast()))

    def test_a_test_between_the_advisors(self):
        for place in (2, 3):
            with self.subTest(place=place):
                tests = [name for name in self.tests if name != 'last.py']
                tests.insert(place, 'last.py')
                self.register(tests)
                self.fails('advisor_adjacency', 'at the END of TESTS')

    def test_wrong_order(self):
        self.register(['first.py', *reversed(TRIO), 'last.py', 'test_inventory.py'])
        self.fails('advisor_adjacency', 'not adjacent and in order')

    def test_missing_advisor(self):
        for name in TRIO:
            with self.subTest(name):
                self.register([item for item in self.tests if item != name])
                self.fails('advisor_adjacency', f'{name} is listed 0 times')

    def test_advisor_listed_twice(self):
        self.register([*self.tests, TRIO[1]])
        self.fails('advisor_adjacency', 'listed 2 times')

    def test_comment_between_is_allowed(self):
        text = (self.root / kit.RUNNER).read_text(encoding='utf-8')
        self.write(kit.RUNNER, text.replace(f"    '{TRIO[1]}',", f"    # a note (with a parenthesis)\n    '{TRIO[1]}',"))
        self.assertTrue(self.fast()['ok'])

    def test_command_exits_1(self):
        self.register([*TRIO[:1], 'first.py', *TRIO[1:], 'last.py', 'test_inventory.py'])
        status, out, err = call('--repo-root', str(self.root), '--fast')
        self.assertEqual((status, err), (1, ''))
        self.assertIn('FAIL  Advisor tests stay adjacent', out)
        self.assertNotIn('Next:', out)

    def test_unreadable_lists(self):
        for content, reason in (('TESTS = (', 'not valid Python'), ('TESTS = ()\n', 'no top-level LIVE_VARIABLES'),
                                ('TESTS = tuple(names)\nLIVE_VARIABLES = ()\n', 'not a plain literal'),
                                ("TESTS = ['a.py']\nLIVE_VARIABLES = ()\n", 'unexpected type'),
                                ('TESTS = (1,)\nLIVE_VARIABLES = ()\n', 'only texts')):
            with self.subTest(reason):
                self.write(kit.RUNNER, content)
                self.fails('runner_lists', reason)

    def test_runner_is_parsed_and_not_run(self):
        text = (self.root / kit.RUNNER).read_text(encoding='utf-8')
        self.write(kit.RUNNER, text + "\nraise SystemExit('was run')\n")
        self.assertTrue(self.fast()['ok'])


class InventoryTests(SyntheticCase):
    def test_unregistered_test(self):
        self.write('tests/new_engine.py', '')
        self.fails('test_inventory', 'tests/new_engine.py is in no group')

    def test_ci_comment_or_other_job_does_not_count(self):
        for name in ('commented.py', 'elsewhere.py'):
            with self.subTest(name):
                self.write('tests/' + name, '')
                self.fails('test_inventory', f'tests/{name} is in no group')

    def test_listed_file_is_missing(self):
        for name in ('last.py', 'live.py', 'numeric.py'):
            with self.subTest(name):
                (self.root / 'tests' / name).unlink()
                self.fails('test_inventory', f'tests/{name} is listed, but does not exist')

    def test_registered_twice(self):
        self.register([*self.tests, 'last.py'])
        self.fails('test_inventory', 'last.py is listed twice in TESTS')

    def test_live_or_unreviewed_test_in_the_runner(self):
        for name, group in (('live.py', 'LIVE'), ('old.py', 'UNREVIEWED')):
            with self.subTest(name):
                self.register([*self.tests, name])
                self.fails('test_inventory', f'{name} is in {group}, but is also run automatically')

    def test_in_two_groups(self):
        self.write(kit.INVENTORY, INVENTORY_TEXT.replace("('helper.py',)", "('helper.py', 'live.py')"))
        self.fails('test_inventory', 'live.py is listed twice')

    def test_unreviewed_grew(self):
        self.write('tests/new.py', '')
        self.write(kit.INVENTORY, INVENTORY_TEXT.replace("('old.py',)", "('old.py', 'new.py')"))
        self.fails('test_inventory', 'grew above UNREVIEWED_MAX')

    def test_missing_list_or_job(self):
        self.write(kit.INVENTORY, INVENTORY_TEXT.replace('HELPERS =', 'OTHER ='))
        self.fails('test_inventory', 'no top-level HELPERS')
        self.write(kit.INVENTORY, INVENTORY_TEXT)
        self.write('.github/workflows/ci.yml', 'jobs:\n')
        self.fails('test_inventory', 'no python-dependency-tests job')


class ScriptTests(SyntheticCase):
    def test_fast_does_not_run_the_scripts(self):
        self.write(kit.SCRIPTS[0][2][0], 'raise SystemExit(1)')
        report = self.fast()
        self.assertTrue(report['ok'])
        self.assertEqual([by_id(report)[check]['status'] for check, _, _ in kit.SCRIPTS], ['skip'] * 3)
        self.assertNotIn('untracked_files', by_id(report))

    def test_full_mode_runs_them_with_their_arguments(self):
        self.write(kit.SCRIPTS[2][2][0], "import sys\nsys.exit(sys.argv[1:] != ['--check'])\n")
        report = kit.preflight(self.root)
        self.assertEqual([by_id(report)[check]['status'] for check, _, _ in kit.SCRIPTS], ['pass'] * 3)
        self.assertEqual(report['mode'], 'full')

    def test_each_failing_script_fails_the_preflight(self):
        for check, _, command in kit.SCRIPTS:
            with self.subTest(check):
                self.write(command[0], "import sys\nprint('the reason')\nsys.exit(3)\n")
                item = self.fails(check, 'the reason', kit.preflight(self.root))
                self.assertIn('exit 3', item['detail'])

    def test_missing_script_fails_also_with_fast(self):
        (self.root / kit.SCRIPTS[1][2][0]).unlink()
        self.fails('mcp_docs', 'does not exist')

    def test_local_path_is_not_in_the_report(self):
        self.write(kit.SCRIPTS[0][2][0], "raise RuntimeError(__file__ + ' at ' + __import__('os').getcwd())")
        report = kit.preflight(self.root)
        self.fails('host_values', '<repo>', report)
        self.assertNotIn(str(self.root), json.dumps(report))

    def test_live_variables_are_not_passed_on(self):
        with unittest.mock.patch.dict(kit.os.environ, {'KIT_LIVE': 'x', 'KIT_OTHER': 'y'}):
            _, _, out = kit.run(self.root, [sys.executable, '-c',
                                            "import os; print('KIT_LIVE' in os.environ, 'KIT_OTHER' in os.environ)"],
                                30, ('KIT_LIVE',))
        self.assertEqual(out.split(), ['False', 'True'])

    def test_timeout_and_missing_program(self):
        status, output, _ = kit.run(self.root, [sys.executable, '-c', 'import time; time.sleep(30)'], 0.2)
        self.assertEqual((status, output), (None, 'no result after 0.2 s'))
        self.assertIsNone(kit.run(self.root, [str(self.root / 'no-such-program')], 5)[0])

    @unittest.skipUnless(shutil.which('git'), 'needs git')
    def test_untracked_files_warn(self):
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.root), 'add', '.'], check=True, capture_output=True)
        self.assertEqual(by_id(kit.preflight(self.root))['untracked_files']['status'], 'pass')
        self.write('docs/new.md', '')
        report = kit.preflight(self.root)
        item = by_id(report)['untracked_files']
        self.assertEqual((item['status'], item['problems'], report['ok']), ('warn', ['docs/new.md'], True))


class EngineTests(SyntheticCase):
    def engine(self, content, name='new_engine'):
        self.write(f'garage_audio/{name}.py', content)
        return self.fast(engine=f'garage_audio.{name}')

    def test_good_engine(self):
        report = self.engine(ENGINE_TEXT)
        self.assertTrue(report['ok'], kit.text(report))
        self.assertEqual(report['engine'], 'garage_audio.new_engine')

    def test_missing_module(self):
        report = self.fast(engine='garage_audio.no_such_engine')
        self.fails('engine_import', 'garage_audio/no_such_engine.py does not exist', report)
        self.assertEqual(by_id(report)['engine_help']['status'], 'skip')

    def test_import_fails(self):
        self.fails('engine_import', 'no_such_package', self.engine('import no_such_package\n' + ENGINE_TEXT))
        self.fails('engine_import', 'SyntaxError', self.engine('def broken(:\n'))

    def test_module_that_ignores_help_is_not_started(self):
        marker = self.root / 'started'
        for content in (f"if __name__ == '__main__':\n    open({str(marker)!r}, 'w').close()\n",
                        'import argparse\n'):
            with self.subTest(content[:15]):
                self.fails('engine_help', 'it was not started', self.engine(content))
        self.assertFalse(marker.exists())

    def test_help_fails_or_says_nothing(self):
        self.fails('engine_help', 'exit 5', self.engine("import argparse\nif __name__ == '__main__':\n    raise SystemExit(5)\n"))
        self.fails('engine_help', 'no usage text', self.engine("import argparse\nif __name__ == '__main__':\n    pass\n"))

    def test_refused_names(self):
        for name in ('os', 'garage_audio', 'garage_audio.', 'garage_audio.a-b', 'garage_audio/x.py', '../x', '', '-c',
                     'garage_audio.x\n', 'garage_audio.audio_container'):
            with self.subTest(name):
                status, out, err = call('--repo-root', str(self.root), '--fast', '--engine=' + name)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('--engine', err)


class ReportTests(SyntheticCase):
    def test_json_schema(self):
        for change, expected in ((None, 0), ('tests/new.py', 1)):
            with self.subTest(expected):
                if change:
                    self.write(change, '')
                status, out, err = call('--repo-root', str(self.root), '--fast', '--json', '--engine', 'garage_audio.good_engine')
                report = json.loads(out)
                self.assertEqual((status, err, report['exit_code'], report['ok']), (expected, '', expected, not expected))
                self.assertEqual(list(report), ['schema_version', 'kind', 'mode', 'engine', 'ok', 'exit_code', 'summary', 'checks'])
                self.assertEqual((report['schema_version'], report['kind'], report['mode']), (1, 'contributor_preflight', 'fast'))
                self.assertEqual(sum(report['summary'].values()), len(report['checks']))
                self.assertEqual(len(by_id(report)), len(report['checks']))
                for item in report['checks']:
                    self.assertEqual(list(item), ['id', 'title', 'status', 'detail', 'problems'])
                    self.assertIn(item['status'], report['summary'])
                    self.assertTrue(all(isinstance(problem, str) for problem in item['problems']))
                    self.assertEqual(bool(item['problems']), item['status'] == 'fail')

    def test_json_error(self):
        status, out, err = call('--repo-root', str(self.root / 'docs'), '--json')
        report = json.loads(out)
        self.assertEqual((status, err, report['ok'], report['exit_code']), (2, '', False, 2))
        self.assertEqual(report['error']['code'], 'not_a_repository')

    def test_not_a_repository(self):
        status, out, err = call('--repo-root', str(self.root / 'tests'))
        self.assertEqual((status, out), (2, ''))
        self.assertIn('--repo-root', err)

    def test_wrong_arguments_and_help(self):
        self.assertEqual(call('--no-such-option')[0], 2)
        self.assertEqual(call('--fas')[0], 2)
        status, out, _ = call('--help')
        self.assertEqual(status, 0)
        for option in ('--repo-root', '--fast', '--engine', '--json', 'Exit status'):
            self.assertIn(option, out)

    def test_text_report(self):
        status, out, _ = call('--repo-root', str(self.root), '--fast')
        self.assertEqual(status, 0)
        self.assertIn('PASS: 3 passed, 0 failed, 0 warnings, 3 skipped', out)
        self.assertIn('This ran no tests', out)

    @unittest.skipUnless(shutil.which('sh'), 'needs a shell')
    def test_closed_pipe_keeps_the_status(self):
        self.write('tests/new.py', '')
        command = '{ "$0" -B "$1" --repo-root "$2" --fast; echo $? >&2; } | true'
        done = subprocess.run(['sh', '-c', command, sys.executable, str(SCRIPT), str(self.root)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stderr.strip(), '1')


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {path: path.read_text(encoding='utf-8') for path in (GUIDE, README)}
        cls.guide, cls.readme = cls.pages[GUIDE], cls.pages[README]

    def row(self, start):
        return next(line for line in self.guide.splitlines() if line.startswith(f'| **{start}'))

    def test_links_and_anchors(self):
        for path, content in self.pages.items():
            self.assertIsNone(docs_links.without_fences(content)[1])
            for line, target in docs_links.links(content):
                with self.subTest(page=path.name, line=line, target=target):
                    self.assertIsNone(docs_links.problem(path, target))

    def test_where_to_take_part(self):
        for path, content in self.pages.items():
            with self.subTest(path.name):
                for page in ('issues', 'pulls'):
                    self.assertIn(f'(https://github.com/blankenshipz/garage-audio/{page})', content)
                self.assertIn('CONTRIBUTING.md', content)
                self.assertNotIn('/discussions', content)

    def test_no_host_values(self):
        pattern = load('contributor_kit_host_values', ROOT / 'scripts/check-no-host-values.py').PATTERN
        for path in (GUIDE, README, SCRIPT, Path(__file__)):
            with self.subTest(path.name):
                self.assertIsNone(pattern.search(path.read_text(encoding='utf-8')))

    def test_named_files_exist(self):
        for name in re.findall(r'`((?:garage_audio|scripts|tests|config)/[\w./-]+)`', self.guide):
            with self.subTest(name):
                self.assertTrue((ROOT / name).exists())

    def test_live_limits_match_the_code(self):
        from garage_audio import audio_config, audio_container, audio_device, audio_measure
        self.assertEqual((audio_config.EQ_LIMITS['gain'], audio_config.SHELF_LIMITS['gain']), ((-12, 0), (-12, 0)))
        self.assertIn('-12.0 to 0.0 dB', self.row('EQ and shelves'))
        self.assertEqual(audio_config.SHELF_LIMITS['q'], (0.4, 0.7071))
        self.assertIn('0.4 to 0.7071', self.row('Shelf Q'))
        self.assertEqual(audio_device.LIMITER_DB, (-12.0, -0.1))
        self.assertIn('-12.0 to -0.1 dBFS', self.row('Limiter last'))
        self.assertEqual((audio_measure.HARD_CAP_DBFS, audio_measure.IDENTIFY_MAX_DBFS), (-12.0, -20.0))
        self.assertIn('At most -12.0 dBFS', self.row('Measurement sweeps'))
        self.assertIn('At most -20.0 dBFS', self.row('Direct channel identify'))
        self.assertEqual((audio_config.TWEETER_HIGHPASS_MIN_HZ, audio_device.TWEETER_FLOOR_HZ), (800, 800))
        self.assertIn('at least 800 Hz', self.row('Bi-amp tweeter'))
        self.assertEqual(audio_config.ALIGNMENT_LIMITS['delay_ms'], (0, 20))
        self.assertIn('0.0 to 20.0 ms', self.row('Alignment delays'))
        self.assertEqual(audio_container.MAX_PLAY, 240 * 60)
        self.assertIn('240 minutes', self.row('Playback cap'))

    def test_subsonic_rule_is_a_planning_rule(self):
        from garage_audio import active_speaker_biamp_alignment_engine as biamp, dsp_linter, multisub_optimizer_engine as multisub
        self.assertEqual((biamp.MIN_SUBSONIC_HZ, biamp.SUBSONIC_FACTOR), (18.0, 0.7))
        self.assertEqual((multisub.SUBSONIC_MIN_HZ, multisub.SUBSONIC_FACTOR), (18.0, 0.7))
        self.assertEqual(dsp_linter.SUBSONIC_SHARE, 0.65)
        for part in ('**Not enforced.**', 'max(18.0, 0.7 * Fb)', '0.65 * Fb'):
            self.assertIn(part, self.row('Ported sub'))

    def test_service_never_restarts_a_terminal_stop(self):
        unit = (ROOT / 'config/system/garage-audio-network.service').read_text(encoding='utf-8')
        drop_in = (ROOT / 'config/system/garage-audio-network.service.d-recovery.conf').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'^Restart=(.*)$', unit + drop_in, re.M), ['no'])
        for setting in ('RestartForceExitStatus=75', 'RestartSec=60', 'StartLimitBurst=4', 'StartLimitIntervalSec=1800'):
            self.assertRegex(drop_in, rf'(?m)^{setting}$')

    def test_refusal_example_exits_2(self):
        command = re.search(r'^python3 (-m garage_audio\.\S+ analyze --preset unsafe\S+)$', self.guide, re.M)[1]
        status, output, _ = kit.run(ROOT, [sys.executable, '-B', *command.split()], 60)
        self.assertEqual(status, 2, output)

    def test_guide_quotes_the_runner(self):
        block = ''.join(f"    '{name}',\n" for name in TRIO)
        self.assertIn(block, self.guide)
        self.assertIn(block, (ROOT / kit.RUNNER).read_text(encoding='utf-8'))

    def test_readme_names_every_check(self):
        for check in ('runner_lists', 'advisor_adjacency', 'test_inventory', *(item[0] for item in kit.SCRIPTS),
                      'untracked_files', 'engine_import', 'engine_help'):
            self.assertIn(f'`{check}`', self.readme)


if __name__ == '__main__':
    unittest.main()
