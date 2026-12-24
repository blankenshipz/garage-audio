"""Tests of workbench_hearing_budget.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/headphone-workbench/test_workbench_budget.py -v
"""
import contextlib
import copy
import importlib.util
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'workbench_hearing_budget.py'

sys.dont_write_bytecode = True      # the script must not leave a cache behind either
spec = importlib.util.spec_from_file_location('workbench_hearing_budget', SCRIPT)
budget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(budget)     # also puts the root of the repository on sys.path
from garage_audio import headphone_monitor_advisor as hm  # noqa: E402

HD650, SUNDARA, BENCH = 'hd650-scarlett', 'sundara-umc1820', 'nearfield-bench-shopvac'
SECTIONS = {HD650: ['headphone_drive', 'hearing_dose'], SUNDARA: ['headphone_drive', 'hearing_dose'],
            BENCH: ['hearing_dose', 'nearfield_workbench']}
VERDICTS = {HD650: 'WARN', SUNDARA: 'PASS', BENCH: 'WARN'}
DIRECT = {'headphone_drive': hm.evaluate_headphone_drive, 'hearing_dose': hm.evaluate_hearing_dose,
          'nearfield_workbench': hm.plan_nearfield_workbench}
TITLES = {'headphone_drive': 'Headphone drive', 'hearing_dose': 'Hearing dose',
          'nearfield_workbench': 'Nearfield workbench'}


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


class Case(unittest.TestCase):
    def result(self, *arguments, code=0):
        """The JSON result, after the checks that hold for every one of them."""
        done = run(*arguments, '--format', 'json')
        self.assertEqual((done.returncode, done.stderr), (code, ''), done.stdout[:1000])
        result = strict_json(done.stdout)
        self.assertEqual(code, 1 if result['status'] == 'FAIL' else 0)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(list(result['reports']), SECTIONS[result['preset']])
        for name, report in result['reports'].items():
            self.assertEqual(report, DIRECT[name](result['inputs'][name]))
            self.assertIs(result['cross_check'][name], True)
        return result

    def refused(self, *arguments, naming='error:'):
        for output in ((), ('--json',)):
            done = run(*arguments, *output)
            self.assertEqual((done.returncode, done.stdout), (2, ''), arguments)
            self.assertIn('error:', done.stderr)
            self.assertIn(naming, done.stderr)
            self.assertNotIn('Traceback', done.stderr)
            self.assertLessEqual(len(done.stderr.splitlines()), 4)


class Presets(Case):
    def table(self, preset):
        done = run('--preset', preset)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for name in SECTIONS[preset]:
            self.assertRegex(done.stdout, rf'(?m)^\[(PASS|WARN)\] {TITLES[name]}$')
        for name in set(TITLES) - set(SECTIONS[preset]):
            self.assertNotIn(f'] {TITLES[name]}', done.stdout)
        self.assertEqual(done.stdout.splitlines()[-1], f'Overall verdict: {VERDICTS[preset]}')
        self.assertIn('stated examples', done.stdout)
        self.assertIn(hm.SAFETY_NOTE, done.stdout)
        return done.stdout

    def test_hd650_table(self):
        text = self.table(HD650)
        for label in ('Headroom', 'Damping factor', '1/8 rule', 'NIOSH dose', 'OSHA dose', 'Recommendations:'):
            self.assertIn(label, text)

    def test_sundara_table(self):
        self.assertIn('planar', self.table(SUNDARA))

    def test_nearfield_table(self):
        text = self.table(BENCH)
        for label in ('Desk bounce', 'Tweeter tilt', 'Stereo triangle', 'NIOSH dose', 'Nobody wears headphones'):
            self.assertIn(label, text)

    def test_hd650_json(self):
        result = self.result('--preset', HD650)
        self.assertEqual(result['status'], 'WARN')
        direct = hm.evaluate_headphone_drive({
            'headphone_impedance_ohm': 300, 'sensitivity_db': 97.8, 'amp_output_impedance_ohm': 10,
            'amp_max_vrms': 1.7})
        report = result['reports']['headphone_drive']
        for field in ('headroom_db', 'damping_factor', 'max_spl_db', 'limited_by'):
            self.assertEqual(report[field], direct[field])
        self.assertEqual(report['damping_factor'], 30)
        self.assertAlmostEqual(report['headroom_db'], 97.8 + 10 * math.log10(1000 / 300)
                               + 20 * math.log10(1.7 * 300 / 310) - 105, places=5)

    def test_sundara_json(self):
        result = self.result('--preset', SUNDARA)
        self.assertEqual(result['status'], 'PASS')
        report = result['reports']['headphone_drive']
        self.assertAlmostEqual(report['damping_factor'], 37 / 22, places=5)
        self.assertLess(report['damping_factor'], hm.MIN_DAMPING_FACTOR)    # only noted for a planar driver

    def test_nearfield_json(self):
        result = self.result('--preset', BENCH)
        self.assertEqual(result['status'], 'WARN')
        direct = hm.plan_nearfield_workbench({
            'listening_distance_m': 0.9, 'desk_to_tweeter_m': 0.25, 'desk_to_ear_m': 0.45})
        report = result['reports']['nearfield_workbench']
        for field in ('first_notch_hz', 'first_peak_hz', 'path_difference_m', 'tweeter_tilt_deg', 'stereo_ratio',
                      'min_integration_distance_m'):
            self.assertEqual(report[field], direct[field])
        self.assertAlmostEqual(report['first_notch_hz'], 343 / 2 / (math.hypot(0.9, 0.7) - math.hypot(0.9, 0.2)),
                               places=4)
        self.assertEqual(result['reports']['hearing_dose']['bleed_dba'], 85)    # an uncovered ear

    def test_the_dose_is_that_of_the_formula(self):
        report = self.result('--preset', HD650)['reports']['hearing_dose']
        self.assertAlmostEqual(report['niosh_dose_pct'], 100 * 120 / (480 * 2 ** ((85 - 78) / 3)), places=5)
        self.assertAlmostEqual(report['osha_dose_pct'], 100 * 120 / (480 * 2 ** ((90 - 78) / 5)), places=5)

    def test_the_default_preset(self):
        self.assertEqual(run().stdout, run('--preset', HD650).stdout)

    def test_the_json_alias(self):
        self.assertEqual(run('--json').stdout, run('--format', 'json').stdout)

    def test_the_audit_is_that_of_the_advisor(self):
        for preset in SECTIONS:
            with self.subTest(preset=preset):
                result = self.result('--preset', preset)
                audit = hm.audit_headphone_monitor_plan(result['inputs'])
                self.assertEqual(result['audit'], {key: item for key, item in audit.items() if key != 'sections'})
                self.assertEqual(result['status'], audit['status'].upper())

    def test_help_lists_presets_and_options(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for text in (*SECTIONS, '--hours', '--ambient-dba', '--level-dba', '--format', 'stated examples',
                     'Exit status'):
            self.assertIn(text, done.stdout)


class Fails(Case):
    def test_excessive_dose(self):
        for preset in SECTIONS:
            with self.subTest(preset=preset):
                result = self.result('--preset', preset, '--level-dba', 95, '--hours', 4, code=1)
                self.assertEqual(result['section_status']['hearing_dose'], 'FAIL')
                self.assertGreater(result['reports']['hearing_dose']['niosh_dose_pct'], 100)

    def test_excessive_dose_in_the_table(self):
        done = run('--level-dba', 95, '--hours', 4)
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertRegex(done.stdout, r'(?m)^\[FAIL\] Hearing dose$')
        self.assertEqual(done.stdout.splitlines()[-1], 'Overall verdict: FAIL')

    def test_the_niosh_limit_itself(self):
        at_limit = self.result('--level-dba', 85, '--hours', 8)
        self.assertEqual((at_limit['reports']['hearing_dose']['niosh_dose_pct'], at_limit['status']), (100, 'WARN'))
        self.result('--level-dba', 85, '--minutes', 480.01, code=1)

    def test_a_level_of_100_dba_fails_even_if_short(self):
        result = self.result('--level-dba', 100, '--minutes', 1, code=1)
        self.assertLess(result['reports']['hearing_dose']['niosh_dose_pct'], 100)

    def test_a_weak_amplifier(self):
        result = self.result('--amp-max-vrms', 0.5, code=1)
        self.assertEqual(result['section_status'], {'headphone_drive': 'FAIL', 'hearing_dose': 'PASS'})
        self.assertLess(result['reports']['headphone_drive']['headroom_db'], 0)

    def test_a_weak_amplifier_in_the_table(self):
        done = run('--preset', SUNDARA, '--amp-max-vrms', 0.5)
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stdout, r'(?m)^\[FAIL\] Headphone drive$')

    def test_a_target_that_is_too_loud(self):
        self.result('--target-peak-spl', 115, code=1)

    def test_the_power_limit(self):
        result = self.result('--preset', SUNDARA, '--amp-max-power-mw', 1, code=1)
        self.assertEqual(result['reports']['headphone_drive']['limited_by'], 'power')


class Overrides(Case):
    def dose(self, *arguments, **options):
        return self.result(*arguments, **options)['reports']['hearing_dose']

    def test_hours_are_minutes(self):
        self.assertEqual(run('--hours', 1.5).stdout, run('--minutes', 90).stdout)
        self.assertEqual(self.dose('--hours', 1.5)['inputs']['session_minutes'], 90)

    def test_twice_the_time_is_twice_the_dose(self):
        self.assertAlmostEqual(self.dose('--hours', 4)['niosh_dose_pct'], 2 * self.dose()['niosh_dose_pct'], places=5)

    def test_three_db_more_is_twice_the_niosh_dose(self):
        loud = self.dose('--level-dba', 81)
        self.assertAlmostEqual(loud['niosh_dose_pct'], 2 * self.dose()['niosh_dose_pct'], places=5)

    def test_ambient_changes_the_bleed_but_not_the_dose(self):
        noisy, quiet = self.dose('--ambient-dba', 80), self.dose()
        self.assertEqual((noisy['bleed_dba'], noisy['snr_db'], noisy['status']), (78, 0, 'warn'))
        self.assertEqual(noisy['niosh_dose_pct'], quiet['niosh_dose_pct'])

    def test_a_long_session_only_warns(self):
        result = self.result('--preset', SUNDARA, '--hours', 5)
        self.assertEqual((result['status'], result['section_status']['hearing_dose']), ('WARN', 'WARN'))

    def test_a_style_brings_its_isolation(self):
        for style, isolation in hm.STYLE_ISOLATION_DB.items():
            with self.subTest(style=style):
                self.assertEqual(self.dose('--style', style)['bleed_dba'], 55 - isolation)

    def test_a_stated_isolation_wins(self):
        self.assertEqual(self.dose('--style', 'iem_foam', '--isolation-db', 10)['bleed_dba'], 45)

    def test_drive_options(self):
        result = self.result('--impedance-ohm', 32, '--sensitivity-db', 100, '--amp-output-impedance-ohm', 10,
                             '--amp-max-vrms', 1, '--driver-type', 'dynamic')
        direct = hm.evaluate_headphone_drive({'headphone_impedance_ohm': 32, 'sensitivity_db': 100,
                                              'amp_output_impedance_ohm': 10, 'amp_max_vrms': 1})
        self.assertEqual(result['reports']['headphone_drive'], direct)
        self.assertEqual((direct['damping_factor'], result['status']), (3.2, 'WARN'))

    def test_no_output_impedance_has_no_damping_limit(self):
        done = run('--amp-output-impedance-ohm', 0)
        self.assertEqual(done.returncode, 0)
        self.assertRegex(done.stdout, r'Damping factor +no limit')

    def test_the_unit_of_the_sensitivity(self):
        report = self.result('--sensitivity-db', 103, '--sensitivity-unit', 'db_per_vrms')['reports']['headphone_drive']
        self.assertEqual(report['sensitivity_db_per_vrms'], 103)

    def test_bench_options(self):
        report = self.result('--preset', BENCH, '--distance-m', 1.2, '--monitor-spacing-m', 0.6, '--tweeter-height-m',
                             0.4, '--ear-height-m', 0.3, '--driver-spacing-mm', 500)['reports']['nearfield_workbench']
        self.assertEqual((report['stereo_ratio'], report['min_integration_distance_m']), (0.5, 1.5))
        self.assertLess(report['tweeter_tilt_deg'], 0)
        self.assertEqual([check['status'] for check in report['checks']], ['warn'] * 3)

    def test_no_desk_bounce_in_the_table(self):
        done = run('--preset', BENCH, '--tweeter-height-m', 0)
        self.assertEqual(done.returncode, 0)
        self.assertIn('first notch none', done.stdout)

    def test_the_limits_of_the_advisor_are_accepted(self):
        for name, (section, field, _, _) in budget.NUMBERS.items():
            preset = next(preset for preset in (SUNDARA, BENCH) if section in SECTIONS[preset])
            for value in budget.LIMITS[section][field]:
                with self.subTest(name=name, value=value):
                    args = budget.build_parser().parse_args([budget.flag(name), str(value)])
                    self.assertEqual(getattr(args, name), value)
                    result = budget.evaluate(preset, **{name: value})
                    self.assertEqual(result['inputs'][section][field], value)


class Refusals(Case):
    def test_not_finite(self):
        for option in ('--hours', '--ambient-dba', '--amp-max-vrms'):
            for value in ('nan', 'inf', '-inf', '1e999'):
                with self.subTest(option=option, value=value):
                    self.refused(f'{option}={value}', naming=option)

    def test_minus_inf_as_a_separate_word(self):
        self.refused('--hours', '-inf', naming='--hours')

    def test_negative(self):
        for option in ('--hours', '--minutes', '--level-dba', '--ambient-dba', '--impedance-ohm'):
            with self.subTest(option=option):
                self.refused(option, '-1', naming=option)

    def test_zero(self):
        for option in ('--hours', '--minutes', '--impedance-ohm', '--amp-max-vrms'):
            with self.subTest(option=option):
                self.refused(option, '0', naming=option)

    def test_out_of_range(self):
        for option, value in (('--hours', 24.1), ('--minutes', 1441), ('--level-dba', 141), ('--ambient-dba', 121),
                              ('--isolation-db', 61), ('--target-peak-spl', 131), ('--impedance-ohm', 2001)):
            with self.subTest(option=option):
                self.refused(option, value, naming=option)

    def test_every_number_has_the_limits_of_the_advisor(self):
        for name, (section, field, _, _) in budget.NUMBERS.items():
            low, high = budget.LIMITS[section][field]
            for value in (low - 0.001, high + 0.001):
                with self.subTest(name=name, value=value), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as caught:
                        budget.main([f'{budget.flag(name)}={value}'])
                    self.assertEqual(caught.exception.code, 2)

    def test_not_a_number(self):
        for value in ('two', '', '1,5', '2h'):
            with self.subTest(value=value):
                self.refused('--hours', value, naming='--hours')

    def test_unknown_names(self):
        for option in ('--preset', '--format', '--style', '--driver-type'):
            with self.subTest(option=option):
                self.refused(option, 'other', naming=option)

    def test_unknown_option_and_stray_word(self):
        self.refused('--volume', '3')
        self.refused('stray')

    def test_missing_value(self):
        for option in ('--hours', '--preset'):
            with self.subTest(option=option):
                done = run(option)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn(option, done.stderr)
                self.assertNotIn('Traceback', done.stderr)

    def test_hours_and_minutes_together(self):
        self.refused('--hours', 1, '--minutes', 60, naming='--hours')
        self.refused('--minutes', 60, '--hours', 1, naming='--hours')

    def test_an_option_for_a_section_that_is_not_there(self):
        self.refused('--preset', HD650, '--distance-m', 1, naming='--distance-m')
        self.refused('--preset', BENCH, '--amp-max-vrms', 1, naming='--amp-max-vrms')

    def test_monitors_have_no_headphone_style(self):
        self.refused('--preset', BENCH, '--style', 'closed_back', naming='--style')
        self.refused('--preset', BENCH, '--isolation-db', 20, naming='--isolation-db')

    def test_a_unit_without_a_sensitivity(self):
        self.refused('--sensitivity-unit', 'db_per_vrms', naming='--sensitivity-unit')

    def test_values_that_only_the_advisor_refuses(self):
        self.refused('--preset', BENCH, '--tweeter-height-m', 0, '--ear-height-m', 0)


class FailClosed(unittest.TestCase):
    def main(self, *arguments):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = budget.main(list(arguments))
        return code, out.getvalue()

    def test_status_words(self):
        self.assertEqual([budget.to_status(word) for word in ('pass', 'warn', 'fail')], ['PASS', 'WARN', 'FAIL'])
        for word in ('PASS', 'ok', 'skipped', '', None, True, 1, ['pass'], {}):
            with self.subTest(word=word):
                self.assertEqual(budget.to_status(word), 'FAIL')

    def test_the_worst_decides(self):
        self.assertEqual(budget.worst(['PASS', 'PASS']), 'PASS')
        self.assertEqual(budget.worst(['WARN', 'PASS']), 'WARN')
        self.assertEqual(budget.worst(['PASS', 'FAIL', 'WARN']), 'FAIL')
        self.assertEqual(budget.worst([]), 'FAIL')
        self.assertEqual(budget.worst(['PASS', 'fine']), 'FAIL')

    def test_exit_codes(self):
        self.assertEqual([budget.exit_code(status) for status in ('PASS', 'WARN', 'FAIL', 'other', None)],
                         [0, 0, 1, 1, 1])

    def test_an_unknown_word_of_the_audit_fails(self):
        real = hm.audit_headphone_monitor_plan
        for field in ('status', 'verdict'):
            with self.subTest(field=field), mock.patch.object(
                    hm, 'audit_headphone_monitor_plan', lambda plan: {**real(plan), field: 'splendid'}):
                self.assertEqual(self.main('--preset', SUNDARA)[0], 1)

    def test_an_audit_that_disagrees_fails(self):
        real = hm.audit_headphone_monitor_plan

        def other(plan):
            audit = copy.deepcopy(real(plan))
            audit['sections']['hearing_dose']['niosh_dose_pct'] += 1
            return audit
        with mock.patch.object(hm, 'audit_headphone_monitor_plan', other):
            code, text = self.main('--preset', SUNDARA)
            result = budget.evaluate(SUNDARA)
        self.assertEqual(code, 1)
        self.assertIn('cross_check', text)
        self.assertEqual(result['cross_check'], {'headphone_drive': True, 'hearing_dose': False})

    def test_an_unexpected_error_is_no_traceback(self):
        with mock.patch.object(hm, 'audit_headphone_monitor_plan', side_effect=RuntimeError('boom')), \
                contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as caught:
            budget.main([])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('RuntimeError', errors.getvalue())
        self.assertNotIn('Traceback', errors.getvalue())

    def test_figures_in_the_table_are_not_flattered(self):
        self.assertEqual(budget.cut(2.9999, 'dB'), '2.99 dB')
        self.assertEqual(budget.cut(-0.001, 'dB'), '-0.01 dB')
        self.assertEqual(budget.cut(100.0001, '%', up=True), '100.01 %')
        self.assertEqual(budget.cut(1.15, 'dB'), '1.15 dB')

    def test_the_presets_stay_as_they_are(self):
        before = copy.deepcopy(budget.PRESETS)
        budget.evaluate(HD650, style='iem_foam', level_dba=90.0, minutes=10.0)
        self.assertEqual(budget.PRESETS, before)


class ReadOnly(unittest.TestCase):
    def test_no_file_is_written(self):
        def files():
            return {path: path.stat().st_mtime_ns for folder in (HERE, ROOT / 'garage_audio')
                    for path in folder.rglob('*')}
        with tempfile.TemporaryDirectory() as folder:
            before = files()
            for arguments in (('--preset', HD650), ('--preset', BENCH, '--json'), ('--hours', 'nan')):
                done = run(*arguments, cwd=folder)
                self.assertNotIn('Traceback', done.stderr)
            self.assertEqual(files(), before)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_a_reader_that_stops_early(self):
        process = subprocess.Popen([sys.executable, str(SCRIPT), '--json'], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, cwd=ROOT)
        process.stdout.close()
        errors = process.stderr.read()
        process.stderr.close()
        self.assertEqual((process.wait(timeout=60), errors), (0, b''))


if __name__ == '__main__':
    unittest.main()
