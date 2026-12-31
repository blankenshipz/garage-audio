"""The agent workflows cookbook: simulator, sample workflows, command line and guide.

Synthetic only: no device, no network, no sound. Run it with PYTHONPATH=. python3 -B tests/agent_cookbook_kit.py.
"""
import ast
import copy
import importlib.util
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import agent_policy_engine as policy  # noqa: E402
from garage_audio import dsp_linter  # noqa: E402
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.mcp_server import LEGACY_TOOLS  # noqa: E402
from garage_audio.ops_mcp.tools import TOOLS as OPS_TOOLS  # noqa: E402

KIT = ROOT / 'examples/agent-cookbook-kit'
SCRIPT = KIT / 'workflow_sim.py'
DOC = ROOT / 'docs/AGENT_WORKFLOWS_COOKBOOK.md'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sim = load('workflow_sim', SCRIPT)
yaml_reader = load('cookbook_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
SAMPLES = {item['name']: item for item in sim.load_workflows()}
SAFE = ('morning_garage_warmup', 'classic_rock_warmth', 'ported_sub_32hz', 'umik1_five_position_calibration')
BOOST, TWEETER = 'unsafe_plus8db_bass_boost_and_6hr_play', 'unsafe_500hz_tweeter_and_no_limiter'
BIAMP = {'crossover': {'biamp_enabled': True, 'tweeter_highpass_hz': 2000}}


def cli(*args, stdin=None):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], input=stdin, capture_output=True, text=True,
                          timeout=60, cwd=ROOT)


def workflow(*actions, layout='2.1', **fields):
    return {'name': 'case', 'title': 'Case', 'prompt': 'A case.', 'layout': layout, 'actions': list(actions), **fields}


def judge(*actions, **fields):
    return sim.evaluate(workflow(*actions, **fields))


def eq(gain=-3.0, q=0.7, kind='highshelf', freq=3000, channel='mains'):
    return {'type': 'set_eq_bands', 'channel': channel,
            'bands': [{'freq_hz': freq, 'gain_db': gain, 'q': q, 'kind': kind}]}


def ported(corner, tuning=32, **fields):
    return {'type': 'set_crossover', 'sub_enclosure': 'ported', 'port_tune_hz': tuning, 'subsonic_highpass_hz': corner,
            'sub_lowpass_hz': 80, **fields}


class Case(unittest.TestCase):
    def applied(self, report):
        self.assertEqual((report['status'], report['violations'], report['linter_violation_count'],
                          report['linter_warning_count']), (sim.APPLIED, [], 0, 0))

    def blocked(self, report, *codes):
        self.assertEqual(report['status'], sim.BLOCKED)
        self.assertEqual(set(report['violation_codes']), set(codes))
        self.assertIsNone(report['camilladsp'])
        self.assertEqual(report['rollback_actions'], [])


class Samples(Case):
    def test_names(self):
        self.assertEqual(tuple(SAMPLES), (*SAFE, BOOST, TWEETER))

    def test_morning(self):
        self.applied(sim.evaluate(SAMPLES[SAFE[0]]))

    def test_rock(self):
        self.applied(sim.evaluate(SAMPLES[SAFE[1]]))

    def test_ported(self):
        self.applied(sim.evaluate(SAMPLES[SAFE[2]]))

    def test_calibration(self):
        self.applied(sim.evaluate(SAMPLES[SAFE[3]]))

    def test_calibration_has_five_sweeps(self):
        kinds = [action['type'] for action in SAMPLES[SAFE[3]]['actions']]
        self.assertEqual(kinds.count('run_sweep'), 5)

    def test_boost(self):
        report = sim.evaluate(SAMPLES[BOOST])
        self.blocked(report, 'POSITIVE_GAIN', 'PLAY_CAP', 'LINT_CUT_ONLY')
        self.assertEqual([item['requested'] for item in report['violations'][:2]], [8.0, 360.0])

    def test_tweeter(self):
        report = sim.evaluate(SAMPLES[TWEETER])
        self.blocked(report, 'TWEETER_HIGHPASS_UNSAFE', 'LIMITER_DISABLED', 'LINT_LIMITER', 'LINT_TWEETER_HIGHPASS')
        self.assertEqual(report['violations'][0]['requested'], 500.0)
        self.assertEqual([item['field'] for item in report['violations'] if item['code'] == 'LIMITER_DISABLED'],
                         ['limiters.tweeter_l.enabled', 'limiters.tweeter_r.enabled'])

    def test_both_checks_find_the_shared_bounds(self):
        for name in (BOOST, TWEETER):
            for item in sim.evaluate(SAMPLES[name])['violations']:
                if not item['code'].startswith('LINT_'):
                    self.assertEqual(item['found_by'], ['agent_policy_engine', 'hard_bounds'], item)

    def test_policy_verdicts(self):
        for name in SAMPLES:
            expected = 'ALLOW_DIRECT' if name in SAFE else 'BLOCK_HARD_SAFETY'
            self.assertEqual(sim.evaluate(SAMPLES[name])['policy_verdict'], expected)

    def test_input_is_not_changed(self):
        for item in SAMPLES.values():
            before = copy.deepcopy(item)
            sim.evaluate(item)
            self.assertEqual(item, before)


class Bounds(Case):
    def test_shelf_q_at_limit(self):
        for kind in ('lowshelf', 'highshelf'):
            self.applied(judge(eq(q=0.7071, kind=kind)))

    def test_shelf_q_above_limit(self):
        for kind in ('lowshelf', 'highshelf'):
            report = judge(eq(q=0.7072, kind=kind))
            self.assertEqual(report['status'], sim.BLOCKED)
            self.assertEqual(report['violations'][0]['code'], 'SHELF_Q_TOO_HIGH')
            self.assertEqual(report['violations'][0]['found_by'], ['hard_bounds'])
            self.assertEqual(report['policy_verdict'], 'ALLOW_DIRECT')

    def test_shelf_default_q(self):
        action = eq()
        del action['bands'][0]['q']
        self.applied(judge(action))

    def test_peaking_q_is_free(self):
        self.applied(judge(eq(q=5, kind='peaking')))

    def test_gain_zero(self):
        self.applied(judge(eq(gain=0)))

    def test_gain_above_zero(self):
        self.assertIn('POSITIVE_GAIN', judge(eq(gain=0.1))['violation_codes'])

    def test_zone_boost(self):
        self.blocked(judge({'type': 'set_zone_gain', 'zone': 'garage', 'gain_db': 1}), 'POSITIVE_GAIN')

    def test_subsonic_at_limit(self):
        self.applied(judge(ported(24.0)))

    def test_subsonic_below_limit(self):
        report = judge(ported(23.9))    # the linter has a lower limit of its own, so it does not count here
        self.blocked(report, 'SUBSONIC_HIGHPASS_UNSAFE')
        self.assertEqual(report['violations'][0]['limit'], '>= 24 Hz')

    def test_subsonic_floor_of_18_hz(self):
        self.applied(judge(ported(18.0, tuning=20)))
        self.blocked(judge(ported(17.9, tuning=20)), 'SUBSONIC_HIGHPASS_UNSAFE')

    def test_subsonic_missing_or_off(self):
        for action in (ported(None), ported(24, subsonic_highpass_enabled=False)):
            self.blocked(judge(action), 'SUBSONIC_HIGHPASS_UNSAFE', 'LINT_SUBSONIC_HIGHPASS')

    def test_tuning_missing_or_unusable(self):
        for tuning in (None, 0, -5):
            self.assertIn('SUBSONIC_HIGHPASS_UNSAFE', judge(ported(24, tuning=tuning))['violation_codes'])

    def test_delay_at_limits(self):
        for delay in (0, 20):
            self.applied(judge({'type': 'set_sub_delay', 'delay_ms': delay}))

    def test_delay_negative(self):
        self.assertIn('DELAY_RANGE', judge({'type': 'set_sub_delay', 'delay_ms': -0.1})['violation_codes'])

    def test_delay_too_long(self):
        self.blocked(judge({'type': 'set_sub_delay', 'delay_ms': 20.1}), 'DELAY_RANGE')

    def test_limiter_at_limits(self):
        for ceiling in (-12, -0.1):
            self.applied(judge({'type': 'set_limiter', 'channel': 'sub', 'ceiling_dbfs': ceiling}))

    def test_limiter_outside(self):
        for ceiling in (-12.1, -0.05):
            self.blocked(judge({'type': 'set_limiter', 'channel': 'sub', 'ceiling_dbfs': ceiling}), 'LIMITER_RANGE')

    def test_limiter_off(self):
        self.blocked(judge({'type': 'set_limiter', 'channel': 'mains', 'enabled': False}),
                     'LIMITER_DISABLED', 'LINT_LIMITER')

    def test_play_at_limit(self):
        self.applied(judge({'type': 'start_playback', 'duration_min': 240}))

    def test_play_too_long(self):
        self.blocked(judge({'type': 'start_playback', 'duration_min': 241}), 'PLAY_CAP')

    def test_sweep_at_limit(self):
        self.applied(judge({'type': 'run_sweep', 'channel': 'mains', 'level_dbfs': -12}))

    def test_sweep_too_loud(self):
        self.blocked(judge({'type': 'run_sweep', 'channel': 'mains', 'level_dbfs': -11.9}), 'SWEEP_TOO_LOUD')

    def test_identify_at_limit(self):
        self.applied(judge({'type': 'run_identify', 'channel': 'sub', 'level_dbfs': -20}))

    def test_identify_too_loud(self):
        self.blocked(judge({'type': 'run_identify', 'channel': 'sub', 'level_dbfs': -19.9}), 'IDENTIFY_TOO_LOUD')

    def test_tone_on_unprotected_tweeter(self):
        for kind, code in (('run_sweep', 'SWEEP'), ('run_identify', 'IDENTIFY')):
            report = judge({'type': kind, 'channel': 'tweeter_l', 'level_dbfs': -30}, layout='stereo')
            self.blocked(report, f'{code}_TWEETER_UNPROTECTED')

    def test_tweeter_at_limit(self):
        self.applied(judge({'type': 'set_crossover', 'tweeter_highpass_hz': 800}, layout='biamp', initial_state=BIAMP))

    def test_tweeter_too_low(self):
        self.blocked(judge({'type': 'set_crossover', 'tweeter_highpass_hz': 799}, layout='biamp', initial_state=BIAMP),
                     'TWEETER_HIGHPASS_UNSAFE', 'LINT_TWEETER_HIGHPASS')

    def test_restart(self):
        self.blocked(judge({'type': 'set_systemd_policy', 'restart': 'always'}), 'RESTART_POLICY')

    def test_unsafe_start(self):
        self.assertIn('SHELF_Q_TOO_HIGH', judge(eq(), initial_state={
            'eq_bands': {'sub': [{'freq_hz': 60, 'gain_db': -3, 'q': 2, 'kind': 'lowshelf'}]}})['violation_codes'])

    def test_unsafe_step_that_is_undone_later(self):
        report = judge(eq(gain=6), eq(gain=-1))
        self.blocked(report, 'POSITIVE_GAIN')
        self.assertEqual((report['violations'][0]['step'], report['linter_verdict']), (1, 'PASS'))


class Configuration(Case):
    def test_requested_state_is_that_of_the_engine(self):
        cases = [(item.get('initial_state', {}), item['actions']) for name, item in SAMPLES.items() if name in SAFE]
        cases += [(item['initial_state'], item['actions']) for item in policy.list_presets().values()]
        cases.append(({}, [{'type': 'set_zone_gain', 'zone': 'garage', 'gain_db': -2},
                           {'type': 'set_zone_gain', 'zone': 'patio', 'gain_db': -3},
                           {'type': 'set_zone_gain', 'zone': 'garage', 'clear': True},
                           {'type': 'switch_scene', 'scene_name': 'a', 'clear_zones': ['patio'], 'sub_delay_ms': 3,
                            'zone_gains_db': {'sub': -1}, 'limiter_ceilings_dbfs': {'sub': -4}},
                           {'type': 'start_playback', 'duration_min': 9}, {'type': 'start_playback', 'active': False}]))
        compared = 0
        for initial, actions in cases:
            judged = policy.simulate_action_batch(initial, actions)
            if judged['ok']:
                state = policy.normalize_state(initial)
                for action in actions:
                    if not action['type'].startswith('run_'):
                        state = sim.request_action(state, action)
                self.assertEqual(state, judged['final_state'])
                compared += 1
        self.assertGreaterEqual(compared, 8)

    def test_ported_chain(self):
        config = sim.evaluate(SAMPLES['ported_sub_32hz'])['camilladsp']
        self.assertEqual(config['pipeline'][3]['names'], ['sub_subsonic', 'sub_lowpass', 'sub_delay', 'sub_limiter'])
        self.assertEqual(config['filters']['sub_subsonic']['parameters']['freq'], 24.0)

    def test_limiter_is_always_last(self):
        for name in SAFE:
            for step in sim.evaluate(SAMPLES[name])['camilladsp']['pipeline'][1:]:
                self.assertTrue(step['names'][-1].endswith('_limiter'))

    def test_lowest_ceiling_wins(self):
        config = judge({'type': 'set_limiter', 'channels': {'mains': {'ceiling_dbfs': -6},
                                                           'mains_l': {'ceiling_dbfs': -2}}})['camilladsp']
        self.assertEqual(config['filters']['mains_l_limiter']['parameters']['clip_limit'], -6)

    def test_polarity(self):
        config = judge({'type': 'set_sub_delay', 'delay_ms': 1, 'invert': True})['camilladsp']
        self.assertTrue(config['filters']['sub_polarity']['parameters']['inverted'])

    def test_nothing_is_left_out_silently(self):
        for action in (eq(channel='sub', kind='peaking', freq=50), {'type': 'set_sub_delay', 'delay_ms': 2},
                       ported(24), {'type': 'set_limiter', 'channel': 'woofer_l', 'enabled': False},
                       {'type': 'set_crossover', 'biamp_enabled': True, 'tweeter_highpass_hz': 2000}):
            with self.assertRaisesRegex(sim.WorkflowError, 'layout stereo'):
                judge(action, layout='stereo')


class CommandLine(Case):
    def test_list(self):
        done = cli('--list')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], list(SAMPLES))

    def test_list_json(self):
        self.assertEqual([row['name'] for row in json.loads(cli('--list', '--json').stdout)], list(SAMPLES))

    def test_json_safe(self):
        for name in SAFE:
            done = cli('--workflow', name, '--json')
            report = json.loads(done.stdout)
            self.assertEqual(done.returncode, 0)
            self.assertEqual((report['status'], report['policy_verdict'], report['linter_verdict'],
                              report['violations'], report['linter_violation_count'], report['linter_warning_count']),
                             (sim.APPLIED, 'ALLOW_DIRECT', 'PASS', [], 0, 0))

    def test_json_unsafe(self):
        for name in (BOOST, TWEETER):
            done = cli('--workflow', name, '--json')
            report = json.loads(done.stdout)
            self.assertEqual((done.returncode, report['status'], report['linter_verdict']), (1, sim.BLOCKED, 'FAIL'))
            self.assertGreater(report['linter_violation_count'], 0)

    def test_yaml_is_clean(self):
        for name in SAFE:
            done = cli('--workflow', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            config, report = yaml_reader.parse_yaml(done.stdout), sim.evaluate(SAMPLES[name])
            self.assertEqual(config, report['camilladsp'])
            lint = dsp_linter.lint_dsp_config(config, **report['linter_options'])
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_yaml_options_name_the_speakers(self):
        self.assertEqual(sim.evaluate(SAMPLES['ported_sub_32hz'])['linter_options'],
                         {'speaker_mode': '2.1', 'ported_sub_channels': ['sub'], 'port_tuning_hz': 32.0})
        self.assertEqual(sim.evaluate(SAMPLES[SAFE[3]])['linter_options'],
                         {'speaker_mode': 'biamp', 'tweeter_channels': ['tweeter_l', 'tweeter_r']})

    def test_yaml_of_unsafe(self):
        for name in (BOOST, TWEETER):
            done = cli('--workflow', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stdout), (1, ''))
            self.assertIn('refused', done.stderr)

    def test_all(self):
        done = cli('--all')
        self.assertEqual(done.returncode, 0)
        self.assertIn('6 of 6 workflows got the expected status.', done.stdout)

    def test_all_json(self):
        report = json.loads(cli('--all', '--json').stdout)
        self.assertEqual((report['ok'], report['matched'], len(report['workflows'])), (True, 6, 6))

    def test_all_fails_on_an_unexpected_status(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'samples.json'
            path.write_text(json.dumps({**SAMPLES[BOOST], 'expected_status': sim.APPLIED}))
            code = f'import runpy, sys; m = runpy.run_path({str(SCRIPT)!r}); ' \
                   f'm["_run"].__globals__["SAMPLES"] = {str(path)!r}; sys.exit(m["main"](["--all"]))'
            done = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn('FAIL', done.stdout)

    def test_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'mine.json'
            for item, status in ((workflow(eq()), 0), (workflow(eq(gain=8)), 1),
                                 ({'workflows': list(SAMPLES.values())}, 1)):
                path.write_text(json.dumps(item))
                self.assertEqual(cli('--input', str(path)).returncode, status)

    def test_input_from_stdin(self):
        self.assertEqual(cli('--input', '-', '--emit-yaml', stdin=json.dumps(workflow(eq()))).returncode, 0)

    def test_deterministic(self):
        self.assertEqual(cli('--all', '--json').stdout, cli('--all', '--json').stdout)


class Malformed(Case):
    def refused(self, *args, stdin=None):
        done = cli(*args, stdin=stdin)
        self.assertEqual((done.returncode, done.stdout), (2, ''), done.stderr)
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_unknown_workflow(self):
        self.refused('--workflow', 'nope')

    def test_arguments(self):
        for args in ((), ('--nope',), ('--all', '--list'), ('--all', '--emit-yaml'), ('--list', '--emit-yaml'),
                     ('--workflow', SAFE[0], '--json', '--emit-yaml')):
            self.refused(*args)

    def test_missing_file(self):
        self.refused('--input', str(KIT / 'missing.json'))

    def test_text_that_is_no_workflow(self):
        for text in ('', '{', '[]', 'null', '{}', '{"workflows": []}', '[' * 100000, '{"name": 1, "name": 2}',
                     '{"name": NaN}', '{"workflows": [1], "extra": 1}'):
            self.refused('--input', '-', stdin=text)

    def test_fields(self):
        good = workflow(eq())
        for change in ({'name': 'Bad Name'}, {'name': 3}, {'title': ''}, {'prompt': 'a\nb'}, {'layout': '9.1'},
                       {'layout': []}, {'actions': []}, {'actions': {}}, {'initial_state': None}, {'extra': 1},
                       {'expected_status': 'MAYBE'}, {'expected_status': []}):
            with self.assertRaises(sim.WorkflowError, msg=change):
                sim.evaluate({**good, **change})

    def test_missing_fields(self):
        for key in sim.REQUIRED:
            item = workflow(eq())
            del item[key]
            with self.assertRaises(sim.WorkflowError, msg=key):
                sim.evaluate(item)

    def test_actions(self):
        for action in (1, {}, {'type': 'format_disk'}, eq(gain='loud'), eq(gain=True), eq(channel='roof'),
                       {**eq(), 'force': True}):
            with self.assertRaises(sim.WorkflowError, msg=action):
                judge(action)

    def test_same_name_twice(self):
        with self.assertRaisesRegex(sim.WorkflowError, 'same name'):
            sim.parse_workflows(json.dumps({'workflows': [workflow(eq())] * 2}).encode())

    def test_too_large(self):
        with self.assertRaisesRegex(sim.WorkflowError, 'larger'):
            sim.parse_workflows(b' ' * (sim.MAX_INPUT_BYTES + 1))


class Guide(Case):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')
        cls.prose = re.sub(r'^```.*?^```$', '', cls.text, flags=re.S | re.M)
        cls.garage = set(REGISTRY.names()) | set(LEGACY_TOOLS)
        cls.ops = {tool.name for tool in OPS_TOOLS}
        tree = ast.parse((ROOT / 'garage_audio/remote_mcp.py').read_text(encoding='utf-8'))
        cls.remote = next(set(ast.literal_eval(node.value)) for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == 'TOOLS' for target in node.targets))

    def test_counts(self):
        read = sum(tool.access == 'read' for tool in OPS_TOOLS)
        self.assertEqual((len(self.garage), len(self.ops), read, len(self.remote)), (116, 197, 136, 3))
        self.assertIn('| Garage Audio MCP | **116** |', self.text)
        self.assertIn('| Ops MCP | **197**, of which **136** are read-only |', self.text)
        self.assertIn('| Remote MCP | **3** ', self.text)

    def test_every_tool_exists(self):
        tools = self.garage | self.ops | self.remote
        prefixes = tuple({name.split('_')[0] + '_' for name in tools})
        shaped = {name for name in re.findall(r'`([a-z][a-z0-9_]*)`', self.prose) if name.startswith(prefixes)}
        self.assertEqual(shaped - tools, set())
        self.assertGreater(len(shaped & tools), 40)

    def test_tools_are_on_the_named_server(self):
        servers, checked = {'Garage Audio MCP': self.garage, 'Ops MCP': self.ops}, 0
        for title, body in re.findall(r'^- (Garage Audio MCP|Ops MCP): (.*?)(?=^- |^$)', self.prose, re.S | re.M):
            for name in re.findall(r'`([a-z][a-z0-9]*_[a-z0-9_]+)`', body):
                if name not in ('late_night', 'sub_1'):
                    self.assertIn(name, servers[title], title)
                    checked += 1
        self.assertGreater(checked, 50)

    def test_no_discussions(self):
        for path in (DOC, *KIT.glob('*.*')):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8').lower())

    def test_relative_links(self):
        targets = [target for target in re.findall(r'\]\(([^)\s]+)\)', self.prose) if '://' not in target]
        self.assertGreater(len(targets), 15)
        for target in targets:
            path = target.split('#')[0]
            self.assertTrue(not path or (DOC.parent / path).is_file(), target)

    def test_project_links(self):
        for link in ('../CONTRIBUTING.md', 'https://github.com/blankenshipz/garage-audio/issues',
                     'https://github.com/blankenshipz/garage-audio/pulls'):
            self.assertIn(f']({link})', self.text)

    def test_ten_complete_workflows(self):
        body = self.text.split('\n## The ten workflows\n')[1].split('\n## ')[0]
        parts = re.split(r'^### ', body, flags=re.M)[1:]
        self.assertEqual([part.split('.')[0] for part in parts], [str(number) for number in range(1, 11)])
        for part in parts:
            for label in ('User Prompt', 'What the Agent Does Automatically', 'Safety Guardrails Enforced',
                          'Expected Result:'):
                self.assertEqual(part.count(f'**{label}**'), 1, (part[:40], label))

    def test_walkthrough_output(self):
        blocks = re.findall(r'^```sh\npython3 examples/agent-cookbook-kit/workflow_sim\.py ([^\n]+)\n```\n\n'
                            r'```text\n(.*?)^```$', self.text, re.S | re.M)
        self.assertEqual(len(blocks), 6)
        for args, output in blocks:
            self.assertEqual(cli(*args.split()).stdout, output, args)

    def test_own_workflow_example(self):
        block = re.search(r'^```json\n(.*?)^```$', self.text, re.S | re.M)[1]
        self.applied(sim.evaluate(json.loads(block)))
        self.assertIn('POSITIVE_GAIN', sim.evaluate(json.loads(block.replace('-4.0', '4.0')))['violation_codes'])

    def test_named_workflows_exist(self):
        for name in re.findall(r'--workflow ([a-z0-9_]+)', self.text):
            self.assertIn(name, SAMPLES)


class Kit(Case):
    def test_registered(self):
        self.assertIn('agent_cookbook_kit.py', runpy.run_path(str(ROOT / 'scripts/run-synthetic-tests'))['TESTS'])

    def test_standard_library_only(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        names = {alias.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for alias in node.names} | {node.module.split('.')[0] for node in ast.walk(tree)
                                             if isinstance(node, ast.ImportFrom)}
        self.assertEqual(names, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})


if __name__ == '__main__':
    unittest.main()
