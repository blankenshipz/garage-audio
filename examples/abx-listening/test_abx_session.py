#!/usr/bin/env python3
"""Tests of plan_abx_session.py. Standard library only.

  python3 -m unittest examples/abx-listening/test_abx_session.py -v

What the script prints is compared with what the advisors return for the same inputs.
"""
import contextlib
import functools
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'abx-listening' / 'plan_abx_session.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import listening_test_advisor as advisor  # noqa: E402
from garage_audio import loudness_planner  # noqa: E402

PEQ, SUB, UNMATCHED, FATIGUE = PRESETS = (
    'peq-target-abx-pass', 'sub-crossover-inconclusive', 'unmatched-level-fail', 'fatigue-high-spl-warn')
EXPECTED = {PEQ: 'PASS', SUB: 'WARN', UNMATCHED: 'FAIL', FATIGUE: 'WARN'}
SHORT = ('--clip-seconds', '1', '--rest-seconds', '0')      # keeps the dose small at a high level

spec = importlib.util.spec_from_file_location('plan_abx_session', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=60)


@functools.cache
def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = json.loads(out, parse_constant=refuse_constant)
    if code != (result['status'] == 'FAIL'):
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def statuses(result):
    return {item['name']: item['status'] for item in result['checks']}


def plain(value):
    return json.loads(json.dumps(value))


def words(text):
    return ' '.join(text.split())


class Case(unittest.TestCase):
    def assert_refused(self, *args, text=''):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''), args)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertNotIn('Traceback', err)
        self.assertIn(text, err)

    def assert_check(self, name, status, *args):
        result = data(*args)
        self.assertEqual(statuses(result)[name], status, result['checks'])
        return result


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), PRESETS)

    def test_statuses(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                self.assertEqual(data('--preset', name)['status'], status)

    def test_exit_codes_and_status_line(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                code, out, err = call('--preset', name)
                self.assertEqual((code, err), (int(status == 'FAIL'), ''))
                self.assertIn(f'OVERALL STATUS: {status}\n', out)

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', PEQ))

    def test_peq_is_clean(self):
        result = data('--preset', PEQ)
        self.assertEqual((result['warnings'], result['violations']), ([], []))
        self.assertLessEqual(result['level_mismatch_db'], 0.2)
        self.assertEqual(result['evaluation']['verdict'], 'statistically_significant')

    def test_sub_warns_only_about_the_result(self):
        result = data('--preset', SUB)
        self.assertEqual([k for k, v in statuses(result).items() if v != 'PASS'], ['result'])
        self.assertEqual(result['evaluation']['verdict'], 'inconclusive')

    def test_unmatched_fails_only_for_the_levels(self):
        result = data('--preset', UNMATCHED)
        self.assertEqual([k for k, v in statuses(result).items() if v != 'PASS'], ['level_matching'])
        self.assertFalse(result['blind_test_valid'])
        self.assertIn('Invalid', result['conclusion'])

    def test_unmatched_result_does_not_count(self):
        result = data('--preset', UNMATCHED)
        self.assertEqual(result['evaluation']['verdict'], 'statistically_significant')
        self.assertNotIn(result['evaluation']['recommendation'], result['recommendations'])
        out = call('--preset', UNMATCHED)[1]
        self.assertIn('INVALID', out)
        self.assertIn('NOT APPLIED', out)

    def test_unmatched_passes_once_matched(self):
        self.assertEqual(data('--preset', UNMATCHED, '--level-match')['status'], 'PASS')

    def test_fatigue_warns_about_level_and_length(self):
        result = data('--preset', FATIGUE)
        text = ' '.join(result['warnings'])
        self.assertIn('88 dBA', text)
        self.assertIn('48 minutes', text)

    def test_labelled_as_assumptions(self):
        self.assertTrue(data()['illustrative_assumptions'])
        self.assertIn('ILLUSTRATIVE ASSUMPTIONS', call()[1])

    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('Illustrative assumptions', out)
        for name in PRESETS:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        self.assertEqual(tuple(json.loads(call('--list-presets', '--json')[1])['presets']), PRESETS)


class Advisors(Case):
    """The script shows what the advisors say."""

    def setUp(self):
        self.result = data('--preset', FATIGUE, '--seed', '42')
        self.configs = [{'id': 'A', 'label': 'Limiter -1 dBFS', 'measured_spl_db': 88.4},
                        {'id': 'B', 'label': 'Limiter -3 dBFS', 'measured_spl_db': 88.0}]

    def test_level_match(self):
        self.assertEqual(self.result['level_match'], plain(advisor.compute_level_match(self.configs)))

    def test_plan(self):
        self.assertEqual(self.result['plan'], plain(advisor.plan_listening_test(
            trials=24, seed=42, listening_spl_dba=88.0, clip_seconds=35.0, rest_seconds=15.0, configs=self.configs)))

    def test_evaluation(self):
        self.assertEqual(self.result['evaluation'], plain(advisor.evaluate_listening_results(trials=24, correct=19)))

    def test_audits(self):
        for name in ('level_match', 'plan', 'evaluation'):
            self.assertEqual(self.result['audits'][name], advisor.audit_listening_test(self.result[name]))

    def test_alpha_reaches_plan_and_evaluation(self):
        result = data('--alpha', '0.001')
        self.assertEqual(result['plan']['statistics']['alpha'], 0.001)
        self.assertEqual(result['evaluation'], plain(advisor.evaluate_listening_results(
            trials=16, correct=14, alpha=0.001)))
        self.assertEqual(result['status'], 'WARN')

    def test_default_tolerance(self):
        self.assertEqual(data()['level_match']['tolerance_db'], advisor.MATCH_TOLERANCE_DB)

    def test_headroom(self):
        result = data('--sensitivity-db', '90', '--amp-watts', '50', '--distance-m', '2', '--listening-preset',
                      'focused_listening')
        budget = loudness_planner.compute_spl_budget(90.0, 50.0, 2.0, crest_factor_db=15.0, target_avg_spl_db=75.0)
        self.assertEqual(result['headroom']['budget'], plain(budget))
        self.assertEqual(statuses(result)['headroom'], 'PASS')

    def test_headroom_is_optional(self):
        self.assertIsNone(data()['headroom'])
        self.assertNotIn('headroom', statuses(data()))

    def test_every_listening_preset(self):
        for name in loudness_planner.LISTENING_PRESETS:
            with self.subTest(name):
                result = self.assert_check('headroom', 'PASS', '--listening-preset', name)
                self.assertEqual(result['headroom']['budget']['inputs']['target_avg_spl_db'], 75.0)

    def test_no_headroom_fails(self):
        result = self.assert_check('headroom', 'FAIL', '--amp-watts', '1', '--sensitivity-db', '80')
        self.assertTrue(result['blind_test_valid'])

    def test_tight_headroom_warns(self):
        margin = loudness_planner.compute_spl_budget(amp_power_watts=5.0, target_avg_spl_db=75.0)['headroom_margin_db']
        self.assertTrue(0 <= margin < 3)
        self.assert_check('headroom', 'WARN', '--amp-watts', '5')

    def test_headroom_contour_level_is_not_reported(self):
        result = data('--sensitivity-db', '100', '--target-spl-dba', '95', *SHORT)
        self.assertNotIn('loudness curve', ' '.join(result['warnings']))


class Levels(Case):
    def test_mismatch_boundary_without_match(self):
        for mismatch, status in (('0', 'PASS'), ('0.2', 'PASS'), ('0.201', 'FAIL'), ('3', 'FAIL')):
            with self.subTest(mismatch):
                self.assert_check('level_matching', status, '--no-level-match', '--level-mismatch-db', mismatch)

    def test_exact_levels_at_the_boundary(self):
        for a, b in (('75.2', '75'), ('75', '75.2'), ('78.3', '78.1')):
            with self.subTest(a=a):
                self.assert_check('level_matching', 'PASS', '--no-level-match', '--level-a-db', a, '--level-b-db', b)

    def test_louder_b_fails_too(self):
        self.assert_check('level_matching', 'FAIL', '--no-level-match', '--level-a-db', '75', '--level-b-db', '75.3')

    def test_matching_repairs_a_mismatch(self):
        result = self.assert_check('level_matching', 'PASS', '--level-mismatch-db', '3')
        self.assertEqual(result['level_mismatch_db'], 3.0)

    def test_trims_are_cuts(self):
        rows = data('--level-a-db', '75', '--level-b-db', '77.5')['level_match']['configs']
        self.assertEqual([row['trim_db'] for row in rows], [0.0, -2.5])
        self.assertEqual([row['residual_db'] for row in rows], [0.0, 0.0])

    def test_mismatch_keeps_the_given_level(self):
        for args, levels in ((('--level-a-db', '76'), [76.0, 75.0]), (('--level-b-db', '76'), [77.0, 76.0]),
                             ((), [75.1, 74.1])):
            with self.subTest(args):
                inputs = data('--level-mismatch-db', '1', *args)['inputs']
                self.assertEqual([inputs['level_a_db'], inputs['level_b_db']], levels)

    def test_loose_tolerance_warns(self):
        self.assert_check('tolerance', 'WARN', '--tolerance-db', '0.5')
        self.assertNotIn('tolerance', statuses(data('--tolerance-db', '0.2')))

    def test_loose_tolerance_does_not_excuse_unmatched_levels(self):
        self.assert_check('level_matching', 'FAIL', '--no-level-match', '--level-mismatch-db', '0.4',
                          '--tolerance-db', '0.5')

    def test_strict_tolerance_counts(self):
        self.assert_check('level_matching', 'FAIL', '--no-level-match', '--level-mismatch-db', '0.15',
                          '--tolerance-db', '0.1')

    def test_residual_above_tolerance_fails(self):
        self.assert_check('level_matching', 'FAIL', '--level-a-db', '75.1234', '--tolerance-db', '0')

    def test_wide_differences(self):
        self.assert_check('level_matching', 'WARN', '--level-mismatch-db', '13')
        self.assert_check('level_matching', 'FAIL', '--level-mismatch-db', '25')

    def test_levels_far_above_the_planned_one(self):
        self.assert_check('hearing_safety', 'WARN', '--target-spl-dba', '65')
        self.assert_check('hearing_safety', 'FAIL', '--level-a-db', '101', '--level-b-db', '101')


class Trials(Case):
    def test_trials_alone_only_plan(self):
        result = data('--trials', '20')
        self.assertIsNone(result['evaluation'])
        self.assertNotIn('result', statuses(result))
        self.assertEqual(result['status'], 'PASS')
        self.assertIn('Plan only', result['conclusion'])
        self.assertNotIn('p-value', call('--trials', '20')[1])

    def test_perfect_and_zero_score(self):
        self.assertEqual(data('--trials', '16', '--correct', '16')['evaluation']['p_value'], 0.5 ** 16)
        self.assertEqual(data('--correct', '0')['evaluation']['p_value'], 1.0)

    def test_critical_score(self):
        self.assertEqual(data()['plan']['statistics']['k_critical'], 12)
        self.assert_check('result', 'PASS', '--correct', '12')
        self.assert_check('result', 'WARN', '--correct', '11')

    def test_underpowered(self):
        result = self.assert_check('result', 'WARN', '--trials', '4', '--correct', '4')
        self.assertEqual(result['evaluation']['verdict'], 'underpowered')
        self.assertEqual(statuses(result)['trials'], 'WARN')
        self.assertIn('none is enough', call('--trials', '4', '--correct', '4')[1])

    def test_few_trials_warn(self):
        self.assert_check('trials', 'WARN', '--trials', '10')

    def test_limits_of_trials(self):
        self.assertEqual(len(data('--trials', '1')['plan']['schedule']), 1)
        self.assertEqual(len(data('--trials', '500', *SHORT)['plan']['schedule']), 500)

    def test_seed(self):
        first, again, other = (data('--seed', seed)['plan']['schedule'] for seed in ('7', '7', '8'))
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)

    def test_text_does_not_reveal_the_seed(self):
        out = call('--seed', '987654')[1]
        self.assertNotIn('987654', out)
        self.assertIn('seed = (given, not shown)', out)


class Sessions(Case):
    def test_computed_fatigue_boundary(self):
        # 20 trials x (3 x 40 s + 15 s) = 45 min
        base = ('--trials', '20', '--clip-seconds', '40', '--rest-seconds')
        result = self.assert_check('hearing_safety', 'PASS', *base, '15')
        self.assertEqual(result['plan']['session']['total_minutes'], 45)
        self.assert_check('hearing_safety', 'WARN', *base, '15.1')

    def test_computed_maximum_boundary(self):
        # 60 trials x (3 x 70 s + 30 s) = 240 min
        base = ('--trials', '60', '--clip-seconds', '70', '--rest-seconds')
        result = self.assert_check('hearing_safety', 'WARN', *base, '30')
        self.assertEqual(result['plan']['session']['total_minutes'], 240)
        self.assert_check('hearing_safety', 'FAIL', *base, '30.1')

    def test_given_minutes(self):
        for minutes, status in (('18', 'WARN'), ('19', 'PASS'), ('45', 'PASS'), ('45.1', 'WARN'), ('240', 'WARN'),
                                ('240.1', 'FAIL')):
            with self.subTest(minutes):
                self.assert_check('session_minutes', status, '--session-minutes', minutes)

    def test_given_minutes_do_not_fit(self):
        result = data('--session-minutes', '10')
        self.assertFalse(result['given_session']['fits'])
        self.assertIn('do not fit', ' '.join(result['warnings']))

    def test_given_minutes_dose(self):
        # 94 dBA is permitted for 1 h
        base = ('--target-spl-dba', '94', '--session-minutes')
        self.assertEqual(self.assert_check('session_minutes', 'WARN', *base, '60')['given_session']['niosh_dose'], 1.0)
        self.assert_check('session_minutes', 'FAIL', *base, '61')

    def test_spl_boundaries(self):
        for level, status in (('85', 'PASS'), ('85.1', 'WARN'), ('100', 'WARN'), ('100.1', 'FAIL'), ('130', 'FAIL')):
            with self.subTest(level):
                self.assert_check('hearing_safety', status, '--target-spl-dba', level, *SHORT)

    def test_computed_dose_fails(self):
        result = self.assert_check('hearing_safety', 'FAIL', '--target-spl-dba', '100')
        self.assertGreater(result['plan']['session']['niosh_dose'], 1)

    def test_unsafe_session_exits_1(self):
        self.assertEqual(call('--target-spl-dba', '101')[0], 1)


class Output(Case):
    def test_json_fields(self):
        for name in PRESETS:
            result = data('--preset', name)
            self.assertLessEqual({'schema_version', 'status', 'preset', 'inputs', 'overrides', 'level_match', 'plan',
                                  'evaluation', 'checks', 'warnings', 'violations', 'recommendations', 'conclusion',
                                  'safety_rule'}, set(result))
            self.assertIs(result['applied'], False)
            self.assertIs(result['live_sound_changed'], False)

    def test_overrides_are_listed(self):
        self.assertEqual(data('--trials', '20', '--correct', '15', '--no-level-match')['overrides'],
                         {'trials': 20, 'correct': 15, 'level_match': False})
        self.assertIn('trials = 20\n', call('--trials', '20')[1])

    def test_text_has_every_part(self):
        out = call()[1]
        for text in ('Trim', '-0.100 dB', 'k_critical', 'Power', 'Recommended trials', '18.7 min', 'NIOSH dose',
                     '14/16', 'p-value', 'statistically significant', 'Wilson', advisor.SAFETY_RULE):
            self.assertIn(text, out)

    def test_text_matches_json(self):
        for name in PRESETS:
            out, result = words(call('--preset', name)[1]), data('--preset', name)
            for text in result['warnings'] + result['violations'] + result['recommendations']:
                self.assertIn(words(text), out)

    def test_text_width(self):
        for name in PRESETS:
            self.assertLessEqual(max(map(len, call('--preset', name)[1].splitlines())), 100)

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for text in (*PRESETS, '--no-level-match', '--session-minutes', '--tolerance-db', 'exit status'):
            self.assertIn(text, out)


class Refusals(Case):
    NUMBERS = ('--level-a-db', '--level-b-db', '--level-mismatch-db', '--tolerance-db', '--alpha', '--target-spl-dba',
               '--clip-seconds', '--rest-seconds', '--session-minutes', '--sensitivity-db', '--amp-watts',
               '--distance-m')
    WHOLE = ('--trials', '--correct', '--seed')

    def test_not_finite(self):
        for option in self.NUMBERS + self.WHOLE:
            for value in ('nan', 'NaN', 'inf', '-inf', 'Infinity', '1e999'):
                with self.subTest(option=option, value=value):
                    self.assert_refused(f'{option}={value}')

    def test_separate_minus_inf(self):
        self.assert_refused('--level-a-db', '-inf')

    def test_not_a_number(self):
        for option in self.NUMBERS + self.WHOLE:
            for value in ('', 'abc', '1_0', '0x10', '1,5', ' 5', '5\n', '\u0665'):
                with self.subTest(option=option, value=value):
                    self.assert_refused(f'{option}={value}')

    def test_negative(self):
        for option in (*self.NUMBERS[2:], *self.WHOLE):
            with self.subTest(option):
                self.assert_refused(option, '-1')

    def test_floats_for_whole_numbers(self):
        for option in self.WHOLE:
            for value in ('16.0', '12.5', '1e1'):
                with self.subTest(option=option, value=value):
                    self.assert_refused(option, value, text='not a whole number')

    def test_out_of_range(self):
        for option, value in (('--trials', '0'), ('--trials', '501'), ('--correct', '501'), ('--level-a-db', '140.1'),
                              ('--level-b-db', '-120.1'), ('--tolerance-db', '3.1'), ('--target-spl-dba', '29.9'),
                              ('--target-spl-dba', '130.1'), ('--clip-seconds', '0.9'), ('--clip-seconds', '601'),
                              ('--rest-seconds', '601'), ('--session-minutes', '0'), ('--session-minutes', '1441'),
                              ('--seed', str(2 ** 63)), ('--sensitivity-db', '69'), ('--trials', '9' * 5000)):
            with self.subTest(option=option, value=value[:9]):
                self.assert_refused(option, value)

    def test_advisor_refusals(self):
        for args, text in ((('--alpha', '0'), 'alpha'), (('--alpha', '0.5'), 'alpha'),
                           (('--level-a-db', '-120', '--level-mismatch-db', '1'), 'measured_spl_db'),
                           (('--amp-watts', '0'), 'amp_power_watts'), (('--distance-m', '0'), 'distance_m'),
                           (('--sensitivity-db', '90', '--target-spl-dba', '35'), 'target_avg_spl_db')):
            with self.subTest(args):
                self.assert_refused(*args, text=text)

    def test_correct_above_trials(self):
        self.assert_refused('--trials', '16', '--correct', '17', text='more than the 16 trials')
        self.assert_refused('--correct', '17', text='more than the 16 trials')

    def test_mismatch_with_both_levels(self):
        self.assert_refused('--level-a-db', '75', '--level-b-db', '75', '--level-mismatch-db', '1', text='combined')

    def test_unknown_names(self):
        self.assert_refused('--bogus', text='--bogus')
        self.assert_refused('--preset', 'nope', text='nope')
        self.assert_refused('--listening-preset', 'nope', text='nope')
        self.assert_refused('extra', text='extra')

    def test_no_abbreviations(self):
        self.assert_refused('--trial', '16')

    def test_missing_values(self):
        for option in ('--preset', *self.NUMBERS, *self.WHOLE):
            with self.subTest(option):
                self.assert_refused(option, text='expected one argument')

    def test_json_does_not_change_refusals(self):
        self.assert_refused('--json', '--correct', '17')


class CommandLine(Case):
    def test_from_the_repo_root(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                result = run('--preset', name)
                self.assertEqual((result.returncode, result.stderr), (int(status == 'FAIL'), ''))
                self.assertEqual(result.stdout, call('--preset', name)[1])

    def test_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run('--json', '--preset', SUB, cwd=folder)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertEqual(json.loads(result.stdout), data('--preset', SUB))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_refusal(self):
        result = run('--target-spl-dba', 'nan')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertRegex(result.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_help_and_list(self):
        for option in ('--help', '--list-presets'):
            result = run(option)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertIn(PEQ, result.stdout)

    def test_leaves_no_bytecode(self):
        run()
        # Only of the script: unittest itself may cache this test module.
        self.assertEqual(list(SCRIPT.parent.glob('__pycache__/plan_abx_session*')), [])


if __name__ == '__main__':
    unittest.main()
