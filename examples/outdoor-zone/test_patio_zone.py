"""Tests of plan_patio_zone.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/outdoor-zone/test_patio_zone.py -v
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'plan_patio_zone.py'

spec = importlib.util.spec_from_file_location('plan_patio_zone', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)    # also puts the root of the repository on sys.path

from garage_audio.outdoor_zone_advisor import (audit_outdoor_zone_plan, evaluate_weatherproofing,
                                               plan_70v_distributed_line, plan_outdoor_coverage)

PATIO, DRIVEWAY, DECK = 'covered-eave-patio', 'driveway-70v-4speaker', 'coastal-exposed-deck'
STATUS = {PATIO: 'pass', DRIVEWAY: 'warn', DECK: 'warn'}
SECTIONS = ('coverage', 'distributed_line', 'weatherproofing')


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


def call(*arguments):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = planner.main([str(item) for item in arguments])
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def preset_plan(preset):
    """The inputs that the preset hands to the advisor."""
    return strict_json(call('--preset', preset, '--format', 'json')[1])['inputs']


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status):
        """The JSON report, after checking the exit code and that the audit is exactly the one of the advisor."""
        code, out, err = call('--preset', preset, '--format', 'json', *arguments)
        self.assertEqual(err, '')
        report = strict_json(out)
        self.assertEqual(report['status'], status)
        self.assertEqual((code, report['exit_code']), (1 if status == 'fail' else 0,) * 2)
        self.assertEqual(report['audit'], audit_outdoor_zone_plan(report['inputs']))
        return report

    def check(self, report, section, name):
        checks = report['audit']['sections'][section]['checks']
        return next(check['status'] for check in checks if check['name'] == name)

    def assert_refused(self, result, text=''):
        status, out, err = result
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: '), err)
        self.assertEqual(err.count('\n'), 1, err)
        self.assertNotIn('Traceback', err)
        self.assertIn(text, err)

    def refuse(self, option, *values, preset=DRIVEWAY):
        for value in values:
            with self.subTest(option=option, value=value):
                self.assert_refused(call('--preset', preset, option, value), option)
                self.assert_refused(call('--preset', preset, f'{option}={value}'), option)


class Presets(Case):
    def test_status_and_exit_code_as_a_process(self):
        for preset, status in STATUS.items():
            for output in ('table', 'json'):
                with self.subTest(preset=preset, output=output):
                    result = run('--preset', preset, '--format', output)
                    self.assertEqual((result.returncode, result.stderr), (0, ''))
                    self.assertIn(f'Overall: {status.upper()}' if output == 'table' else f'"status": "{status}"',
                                  result.stdout)

    def test_covered_eave_patio_has_no_line(self):
        report = self.report(PATIO, status='pass')
        self.assertEqual(set(report['inputs']), {'coverage', 'weatherproofing'})
        self.assertIsNone(report['audit']['sections']['distributed_line'])
        self.assertTrue(any('8 ohm' in note for note in report['notes']))

    def test_driveway_line(self):
        report = self.report(DRIVEWAY, status='warn')
        line = report['audit']['sections']['distributed_line']
        self.assertEqual(line['status'], 'pass')
        self.assertEqual((line['total_tap_watts'], line['amp_utilization_pct']), (60.0, 75.0))
        self.assertEqual(report['inputs']['distributed_line']['line_voltage'], 70.7)

    def test_coastal_deck_warns_about_corrosion(self):
        report = self.report(DECK, status='warn')
        self.assertEqual(report['audit']['violations'], [])
        self.assertEqual(self.check(report, 'weatherproofing', 'corrosion'), 'warn')
        self.assertEqual(report['audit']['sections']['weatherproofing']['required_ip'], 'IP66')

    def test_line_presets_give_the_tap_as_speaker_power(self):
        for preset in (DRIVEWAY, DECK):
            plan = preset_plan(preset)
            taps = plan['distributed_line']['tap_watts_list']
            self.assertEqual(plan['coverage']['speaker_count'], len(taps))
            self.assertEqual({plan['coverage']['speaker_max_watts']}, set(taps))

    def test_list_presets(self):
        status, out, _ = call('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(STATUS)))
        status, out, _ = call('--list-presets', '--format', 'json')
        self.assertEqual((status, list(strict_json(out)['presets'])), (0, list(STATUS)))


class Json(Case):
    def test_parts(self):
        report = self.report(DRIVEWAY, status='warn')
        self.assertEqual(set(report), {'preset', 'description', 'applied', 'overrides', 'inputs', 'notes', 'audit',
                                       'status', 'exit_code'})
        self.assertEqual((report['preset'], report['applied'], report['overrides']), (DRIVEWAY, False, {}))
        self.assertEqual(tuple(report['audit']['sections']), SECTIONS)

    def test_audit_is_the_one_of_the_advisor(self):
        for preset, status in STATUS.items():
            with self.subTest(preset):
                self.report(preset, status=status)      # compares it

    def test_sections_match_the_single_functions(self):
        report = self.report(DRIVEWAY, '--cable-length-m', 150, '--wire-awg', 16, status='warn')
        for name, function in zip(SECTIONS, (plan_outdoor_coverage, plan_70v_distributed_line,
                                             evaluate_weatherproofing)):
            self.assertEqual(report['audit']['sections'][name], function(report['inputs'][name]))

    def test_no_nan_or_infinity(self):
        for preset in STATUS:
            out = run('--preset', preset, '--format', 'json').stdout
            strict_json(out)
            for token in ('NaN', 'Infinity'):
                self.assertNotIn(token, out)

    def test_overrides_are_reported_and_used(self):
        report = self.report(DRIVEWAY, '--cable-length-m', 30, '--no-drip-loop', '--ip-rating', 'ip66', status='fail')
        self.assertEqual(report['overrides'], {'cable_length_m': 30.0, 'has_drip_loop': False, 'ip_rating': 'ip66'})
        self.assertEqual(report['inputs']['distributed_line']['cable_length_m'], 30.0)
        self.assertIs(report['inputs']['weatherproofing']['has_drip_loop'], False)


class Table(Case):
    def test_sections_checks_and_overall(self):
        out = call('--preset', DRIVEWAY)[1]
        for title in ('Coverage (free field): PASS', 'Distributed line (70.7 V / 100 V): PASS', 'Weatherproofing: WARN',
                      '== Issues ==', '== Recommendations ==', '== Safety ==', 'Overall: WARN'):
            self.assertIn(title, out)
        audit = audit_outdoor_zone_plan(preset_plan(DRIVEWAY))
        for section in audit['sections'].values():
            for check in section['checks']:
                self.assertIn(f"[{check['status'].upper()}] {check['name']}: {check['message']}", out)
        for text in (*audit['recommendations'], *audit['warnings'], audit['safety_note']):
            self.assertIn(text, out)

    def test_key_values(self):
        out = call('--preset', DRIVEWAY)[1]
        sections = audit_outdoor_zone_plan(preset_plan(DRIVEWAY))['sections']
        for name, fields in (('coverage', ('dropoff_db', 'headroom_db', 'required_watts_per_speaker', 'd_quiet_m')),
                             ('distributed_line', ('amp_utilization_pct', 'loss_db', 'level_drop_db'))):
            for field in fields:
                self.assertRegex(out, rf'{sections[name][field]:.3f} \S+ +\({field}\)')

    def test_low_impedance_is_shown_as_skipped(self):
        out = call('--preset', PATIO)[1]
        self.assertIn('[SKIPPED] distributed_line: Low-impedance 8 ohm run', out)
        self.assertIn('Overall: PASS', out)

    def test_plain_ascii_and_default_format(self):
        for preset in STATUS:
            out = call('--preset', preset)[1]
            self.assertTrue(out.isascii())
            self.assertEqual(out, call('--preset', preset, '--format', 'table')[1])

    def test_failure_is_shown(self):
        result = run('--preset', DRIVEWAY, '--no-hpf')
        self.assertEqual((result.returncode, result.stderr), (1, ''))
        for text in ('[FAIL] high_pass: No high-pass', 'Distributed line (70.7 V / 100 V): FAIL', 'Overall: FAIL'):
            self.assertIn(text, result.stdout)


class DistributedLine(Case):
    def test_missing_high_pass_fails(self):
        for preset in (DRIVEWAY, DECK):
            report = self.report(preset, '--no-hpf', status='fail')
            self.assertIsNone(report['inputs']['distributed_line']['hpf_hz'])
            self.assertEqual(self.check(report, 'distributed_line', 'high_pass'), 'fail')

    def test_high_pass_thresholds(self):
        for hertz, expected in ((30, 'fail'), (39.9, 'fail'), (40, 'warn'), (45, 'warn'), (50, 'pass'), (70, 'pass')):
            with self.subTest(hertz):
                report = self.report(DRIVEWAY, '--hpf-hz', hertz, status='fail' if expected == 'fail' else 'warn')
                self.assertEqual(self.check(report, 'distributed_line', 'high_pass'), expected)

    def test_overloaded_amplifier_fails(self):
        report = self.report(DRIVEWAY, '--tap-watts', '30,30,30,30', '--amp-rated-watts', 100, status='fail')
        line = report['audit']['sections']['distributed_line']
        self.assertEqual((line['total_tap_watts'], line['amp_utilization_pct']), (120.0, 120.0))
        self.assertEqual(line['recommended_amp_watts'], 150.0)
        self.assertEqual(self.check(report, 'distributed_line', 'amp_load'), 'fail')

    def test_utilization_thresholds(self):
        for watts, expected in ((75, 'pass'), (74, 'warn'), (65, 'warn'), (60, 'warn'), (59.9, 'fail')):
            with self.subTest(watts):
                report = self.report(DRIVEWAY, '--amp-rated-watts', watts,
                                     status='fail' if expected == 'fail' else 'warn')
                self.assertEqual(self.check(report, 'distributed_line', 'amp_load'), expected)

    def test_cable_loss(self):
        for length, awg, expected in ((80, 14, 'pass'), (600, 18, 'warn'), (2000, 22, 'fail')):
            with self.subTest(length=length, awg=awg):
                report = self.report(DRIVEWAY, '--cable-length-m', length, '--wire-awg', awg,
                                     status='fail' if expected == 'fail' else 'warn')
                self.assertEqual(self.check(report, 'distributed_line', 'cable_loss'), expected)
                direct = plan_70v_distributed_line({'tap_watts_list': [15] * 4, 'amp_rated_watts': 80, 'hpf_hz': 60,
                                                    'cable_length_m': length, 'wire_awg': awg})
                for field in ('loss_db', 'level_drop_db', 'loop_resistance_ohm'):
                    self.assertEqual(report['audit']['sections']['distributed_line'][field], direct[field])

    def test_line_voltage(self):
        low = self.report(DRIVEWAY, status='warn')['audit']['sections']['distributed_line']
        report = self.report(DRIVEWAY, '--line-voltage', 100, status='warn')
        self.assertLess(report['audit']['sections']['distributed_line']['loss_db'], low['loss_db'])
        self.assertTrue(any('twice the power' in note for note in report['notes']))

    def test_taps_as_a_list_or_repeated(self):
        listed = self.report(DRIVEWAY, '--tap-watts', '10,10,10', status='warn')
        repeated = self.report(DRIVEWAY, *('--tap-watts', 10) * 3, status='warn')
        self.assertEqual(listed['inputs'], repeated['inputs'])
        self.assertEqual(listed['inputs']['coverage']['speaker_count'], 3)
        self.assertEqual(listed['inputs']['coverage']['speaker_max_watts'], 10.0)

    def test_unequal_taps(self):
        report = self.report(DRIVEWAY, '--tap-watts', '10,20', status='warn')
        coverage = report['inputs']['coverage']
        self.assertEqual((coverage['speaker_count'], coverage['speaker_max_watts']), (2, 10.0))
        distance = plan_outdoor_coverage({**coverage, 'speaker_max_watts': 15.0})['d_quiet_m']
        self.assertGreater(distance, report['audit']['sections']['coverage']['d_quiet_m'])
        self.assertTrue(any(f'{distance:.2f} m' in note for note in report['notes']))

    def test_speaker_count_repeats_the_tap(self):
        report = self.report(DRIVEWAY, '--speaker-count', 6, status='fail')
        self.assertEqual(report['inputs']['distributed_line']['tap_watts_list'], [15.0] * 6)
        self.assertEqual(report['audit']['sections']['distributed_line']['amp_utilization_pct'], 112.5)

    def test_speaker_count_has_to_agree_with_the_taps(self):
        self.report(DRIVEWAY, '--speaker-count', 2, '--tap-watts', '15,15', status='warn')
        self.assert_refused(call('--preset', DRIVEWAY, '--speaker-count', 3, '--tap-watts', '15,15'), '--speaker-count')

    def test_skipped_line(self):
        report = self.report(DRIVEWAY, '--skip-distributed-line', '--speaker-max-watts', 50, status='warn')
        self.assertNotIn('distributed_line', report['inputs'])
        self.assertEqual(report['inputs']['coverage']['speaker_max_watts'], 50.0)
        self.assertEqual(report['inputs']['coverage']['speaker_count'], 4)
        checks = {check['name']: check['status'] for check in report['audit']['checks']}
        self.assertEqual(checks['distributed_line'], 'skipped')

    def test_skipped_line_says_which_power_it_uses(self):
        report = self.report(DRIVEWAY, '--skip-distributed-line', status='warn')
        self.assertEqual(report['inputs']['coverage']['speaker_max_watts'], 15.0)
        self.assertTrue(any('--speaker-max-watts' in note for note in report['notes']))
        self.assertIn('Low-impedance 8 ohm run', call('--preset', DRIVEWAY, '--skip-distributed-line')[1])


class Coverage(Case):
    def test_computed_values(self):
        report = self.report(PATIO, '--area-depth-m', 6, '--neighbor-limit-dba', 45, status='warn')
        direct = plan_outdoor_coverage({**preset_plan(PATIO)['coverage'], 'area_depth_m': 6, 'neighbor_limit_dba': 45})
        for field in ('dropoff_db', 'headroom_db', 'required_watts_per_speaker', 'd_quiet_m'):
            self.assertEqual(report['audit']['sections']['coverage'][field], direct[field])
        self.assertEqual(self.check(report, 'coverage', 'front_to_back'), 'warn')

    def test_ten_db_lower_limit_reaches_further(self):
        distances = [self.report(DRIVEWAY, '--neighbor-limit-dba', limit, status='warn')['audit']['sections'][
            'coverage']['d_quiet_m'] for limit in (55, 45)]
        self.assertAlmostEqual(distances[1] / distances[0], 10 ** 0.5, places=5)

    def test_missed_target_fails(self):
        report = self.report(PATIO, '--target-spl-db', 95, status='fail')
        self.assertLess(report['audit']['sections']['coverage']['headroom_db'], 0)

    def test_every_number_reaches_its_section(self):
        for name, (section, limits, _, _) in planner.NUMBERS.items():
            preset = PATIO if name == 'speaker_max_watts' else DRIVEWAY
            value = limits[name][0 if name == 'min_ambient_c' else 1]    # it must not be above the highest
            with self.subTest(name):
                code, out, err = call('--preset', preset, '--format', 'json', planner.option(name), value)
                self.assertIn(code, (0, 1), err)
                self.assertEqual(strict_json(out)['inputs'][section][name], value)


class Weatherproofing(Case):
    def test_rating_too_low_for_the_place_fails(self):
        for preset, rating, required in ((PATIO, 'IP43', 'IP44'), (DRIVEWAY, 'IP54', 'IP65'), (DECK, 'IP65', 'IP66')):
            with self.subTest(preset):
                report = self.report(preset, '--ip-rating', rating, status='fail')
                self.assertEqual(report['audit']['sections']['weatherproofing']['required_ip'], required)

    def test_missing_drip_loop(self):
        for preset, expected in ((PATIO, 'warn'), (DRIVEWAY, 'fail'), (DECK, 'fail')):
            with self.subTest(preset):
                report = self.report(preset, '--no-drip-loop', status=expected)
                self.assertEqual(self.check(report, 'weatherproofing', 'drip_loop'), expected)

    def test_exposure_tier(self):
        self.report(DRIVEWAY, '--exposure-tier', 'open_patio', status='warn')
        report = self.report(DRIVEWAY, '--exposure-tier', 'coastal_salt', status='fail')
        self.assertEqual(self.check(report, 'weatherproofing', 'water_rating'), 'fail')

    def test_direct_sun(self):
        self.report(DRIVEWAY, '--no-uv-direct-sun', status='pass')
        self.report(PATIO, '--uv-direct-sun', status='warn')

    def test_cold(self):
        report = self.report(PATIO, '--min-ambient-c', -25, status='warn')
        self.assertEqual(self.check(report, 'weatherproofing', 'temperature'), 'warn')


class InvalidInput(Case):
    def test_refused_as_a_process(self):
        for arguments in ([], ['--preset', 'pool'], ['--preset', DRIVEWAY, '--hpf-hz', 'nan'],
                          ['--preset', DRIVEWAY, '--cable-length-m', '-5'], ['--preset', DRIVEWAY, '--ip-rating', 'x'],
                          ['--preset', PATIO, '--hpf-hz', '60']):
            with self.subTest(arguments):
                result = run(*arguments)
                self.assert_refused((result.returncode, result.stdout, result.stderr))

    def test_not_finite(self):
        for option in ('--cable-length-m', '--hpf-hz', '--amp-rated-watts', '--area-depth-m', '--tap-watts',
                       '--line-voltage', '--neighbor-limit-dba', '--min-ambient-c'):
            self.refuse(option, 'nan', 'NaN', 'inf', '-inf', 'Infinity', '1e999')

    def test_negative_or_zero(self):
        for option in ('--cable-length-m', '--hpf-hz', '--amp-rated-watts', '--area-width-m', '--tap-watts',
                       '--speaker-count', '--wire-awg'):
            self.refuse(option, '-5', '0')

    def test_out_of_range(self):
        for option, *values in (('--cable-length-m', '0.09', '2000.1'), ('--hpf-hz', '0.5', '1001'),
                                ('--wire-awg', '9', '23'), ('--speaker-count', '101', '9' * 30, '9' * 5000),
                                ('--area-depth-m', '0.9', '100.1'), ('--tap-watts', '1001', '15,0.05'),
                                ('--neighbor-limit-dba', '19', '101'), ('--max-ambient-c', '81')):
            self.refuse(option, *values)

    def test_not_a_number(self):
        for option in ('--cable-length-m', '--hpf-hz', '--speaker-count', '--wire-awg'):
            self.refuse(option, 'long', '', '5m', '1,5', 'a\nb')
        self.refuse('--tap-watts', '15,', ',', '15;15', '')
        self.refuse('--speaker-count', '2.0')

    def test_too_many_taps(self):
        self.refuse('--tap-watts', ','.join(['1'] * 101))

    def test_ip_rating(self):
        self.refuse('--ip-rating', 'IPX5', 'IP', 'IP655', 'IP75', '65', 'splashproof', '')

    def test_choices(self):
        self.refuse('--preset', 'garden', '')
        self.refuse('--format', 'xml', 'JSON')
        self.refuse('--exposure-tier', 'indoors')
        self.refuse('--line-voltage', '70', '25')

    def test_unknown_or_shortened_option(self):
        for arguments in (['--volume', '11'], ['--cable-length', '5'], ['extra']):
            self.assert_refused(call('--preset', DRIVEWAY, *arguments))

    def test_line_options_without_a_line(self):
        for arguments in (['--hpf-hz', 60], ['--no-hpf'], ['--cable-length-m', 10], ['--wire-awg', 12],
                          ['--amp-rated-watts', 100], ['--line-voltage', 100], ['--tap-watts', 15]):
            with self.subTest(arguments):
                self.assert_refused(call('--preset', PATIO, *arguments), arguments[0])
                self.assert_refused(call('--preset', DRIVEWAY, '--skip-distributed-line', *arguments), arguments[0])

    def test_options_that_contradict_each_other(self):
        for arguments in (['--no-hpf', '--hpf-hz', 60], ['--uv-direct-sun', '--no-uv-direct-sun'],
                          ['--speaker-max-watts', 50], ['--min-ambient-c', 50, '--max-ambient-c', 10],
                          ['--list-presets']):
            with self.subTest(arguments):
                self.assert_refused(call('--preset', DRIVEWAY, *arguments))
        self.assert_refused(call('--list-presets', '--hpf-hz', 60), '--list-presets')


class CommandLine(Case):
    def test_help(self):
        result = run('--help')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        for text in ('garage_audio.outdoor_zone_advisor', '--no-hpf', '--skip-distributed-line', *STATUS):
            self.assertIn(text, result.stdout)

    def test_runs_from_another_directory_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run('--preset', DRIVEWAY, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(result.stdout, run('--preset', DRIVEWAY).stdout)

    def test_output_is_deterministic(self):
        for output in ('table', 'json'):
            arguments = ('--preset', DECK, '--format', output)
            self.assertEqual(run(*arguments).stdout, run(*arguments).stdout)

    def test_overrides_do_not_change_the_presets(self):
        before = call('--preset', DRIVEWAY)
        call('--preset', DRIVEWAY, '--tap-watts', 5, '--no-drip-loop', '--area-depth-m', 9)
        self.assertEqual(call('--preset', DRIVEWAY), before)


if __name__ == '__main__':
    unittest.main()
