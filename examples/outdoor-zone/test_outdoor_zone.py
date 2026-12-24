"""Tests of plan_outdoor_zone.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/outdoor-zone/test_outdoor_zone.py
"""
import ast
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'plan_outdoor_zone.py'

spec = importlib.util.spec_from_file_location('plan_outdoor_zone', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)    # also puts the root of the repository on sys.path

from garage_audio import outdoor_zone_advisor as advisor  # noqa: E402

PAIR, BACKYARD, DEEP, SUN, THIN, IP44 = (
    'covered-driveway-pair-pass', 'backyard-70v-six-pass', 'deep-yard-spill-dropoff-warn',
    'exposed-driveway-sun-warn', 'long-thin-70v-line-fail', 'exposed-ip44-no-drip-loop-fail')
STATUS = {PAIR: 'PASS', BACKYARD: 'PASS', DEEP: 'WARN', SUN: 'WARN', THIN: 'FAIL', IP44: 'FAIL'}
LOW_Z = (PAIR, DEEP)
DIRECT = {'coverage': advisor.plan_outdoor_coverage, 'distributed_line': advisor.plan_70v_distributed_line,
          'weatherproofing': advisor.evaluate_weatherproofing}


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


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status=None):
        """The JSON report, after comparing it with direct calls of the advisor."""
        code, out, err = call('--preset', preset, '--json', *arguments)
        self.assertEqual(err, '')
        report = strict_json(out)
        audit = advisor.audit_outdoor_zone_plan(report['inputs'])
        self.assertEqual(report['audit'], audit)
        self.assertEqual(report['status'], audit['status'].upper())
        self.assertEqual((code, report['exit_code']), (0 if audit['ok'] else 1,) * 2)
        for name, function in DIRECT.items():
            wanted = function(report['inputs'][name]) if name in report['inputs'] else None
            self.assertEqual(report['sections'][name], wanted)
            self.assertEqual(audit['sections'][name], wanted)
        if status:
            self.assertEqual(report['status'], status)
        return report

    def check(self, report, section, name):
        return next(check['status'] for check in report['sections'][section]['checks'] if check['name'] == name)

    def assert_refused(self, result, *texts):
        status, out, err = result
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: '), err)
        self.assertTrue(err.endswith('\n'), err)
        self.assertEqual(err.count('\n'), 1, err)
        self.assertNotIn('usage', err)
        self.assertNotIn('spec.', err)
        for text in texts:
            self.assertIn(text, err)

    def override(self, option, value, section, field, preset=BACKYARD):
        """The option changes its own field, and nothing else."""
        before, after = self.report(preset)['inputs'], self.report(preset, option, value)['inputs']
        self.assertNotEqual(before[section][field], value)
        before[section][field] = value
        self.assertEqual(after, before)

    def limits(self, option, field, preset=BACKYARD):
        """Both limits are accepted, and what is just outside is refused."""
        low, high = planner.LIMITS[field]
        step = 1 if field in planner.WHOLE_NUMBERS else 0.001
        for value in (low, high):
            with self.subTest(option=option, value=value):
                self.report(preset, option, value)
        for value in (low - step, high + step, 'nan', 'inf', '-inf', 'abc', ''):
            with self.subTest(option=option, value=value):
                self.assert_refused(call('--preset', preset, f'{option}={value}'), option)


class Presets(Case):
    def verify(self, preset):
        for arguments in ((), ('--json',)):
            result = run('--preset', preset, *arguments)
            self.assertEqual((result.returncode, result.stderr), (1 if STATUS[preset] == 'FAIL' else 0, ''))
            if arguments:
                self.assertEqual(strict_json(result.stdout)['status'], STATUS[preset])
            else:
                self.assertTrue(result.stdout.endswith(f'\nResult: {STATUS[preset]}\n'))
        return self.report(preset, status=STATUS[preset])

    def test_covered_driveway_pair(self):
        report = self.verify(PAIR)
        self.assertEqual(report['audit']['issues'], [])
        self.assertEqual(report['inputs']['weatherproofing']['exposure_tier'], 'covered_eave')

    def test_backyard(self):
        report = self.verify(BACKYARD)
        self.assertEqual(report['audit']['issues'], [])
        self.assertEqual(report['sections']['distributed_line']['speaker_count'], 6)

    def test_deep_yard_warns_only_about_the_drop(self):
        report = self.verify(DEEP)
        self.assertEqual([issue['message'].split(':')[0] for issue in report['audit']['issues']],
                         ['coverage.front_to_back'])
        self.assertGreater(report['neighbor_reach']['at_target_m'], 100)

    def test_exposed_driveway_warns_only_about_the_sun(self):
        report = self.verify(SUN)
        self.assertEqual([issue['message'].split(':')[0] for issue in report['audit']['issues']],
                         ['weatherproofing.uv_exposure'])
        self.assertEqual(report['inputs']['distributed_line']['line_voltage'], 100.0)

    def test_long_thin_line_fails_only_for_the_cable(self):
        report = self.verify(THIN)
        self.assertEqual([issue['message'].split(':')[0] for issue in report['audit']['issues']],
                         ['distributed_line.cable_loss'])

    def test_ip44_fails_only_for_the_weather(self):
        report = self.verify(IP44)
        self.assertEqual([issue['message'].split(':')[0] for issue in report['audit']['issues']],
                         ['weatherproofing.dust_rating', 'weatherproofing.water_rating', 'weatherproofing.drip_loop'])

    def test_all_presets_are_known_here(self):
        self.assertEqual({name: item['expected'] for name, item in planner.PRESETS.items()}, STATUS)

    def test_the_names_end_with_the_status(self):
        for name, status in STATUS.items():
            self.assertTrue(name.endswith('-' + status.lower()), name)

    def test_pass_warn_and_fail_are_covered(self):
        self.assertEqual(set(STATUS.values()), {'PASS', 'WARN', 'FAIL'})

    def test_the_docstring_describes_every_preset(self):
        for name in STATUS:
            self.assertIn(f'* {name}', planner.__doc__)
        self.assertIn('MADE-UP', planner.__doc__)

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', PAIR))
        self.assertEqual(call('--json'), call('--preset', PAIR, '--json'))

    def test_presets_with_a_line_have_equal_taps_and_no_own_speaker_values(self):
        for name, item in planner.PRESETS.items():
            if name not in LOW_Z:
                self.assertEqual(len(set(item['plan']['distributed_line']['tap_watts_list'])), 1)
                self.assertFalse({'speaker_count', 'speaker_max_watts'} & set(item['plan']['coverage']))

    def test_documented_fix_of_the_long_line(self):
        self.report(THIN, '--wire-awg', 12, status='PASS')

    def test_the_advice_of_the_advisor_fixes_the_long_line(self):
        self.report(THIN, '--wire-awg', 14, status='PASS')

    def test_fix_of_the_ip44_preset(self):
        self.report(IP44, '--ip-rating', 'IP65', '--drip-loop', status='PASS')

    def test_fix_of_the_deep_yard(self):
        self.report(DEEP, '--area-depth-m', 4, status='PASS')

    def test_fix_of_the_sunny_driveway(self):
        self.report(SUN, '--no-uv-direct-sun', status='PASS')


class Listing(Case):
    def test_text(self):
        status, out, err = call('--list-presets')
        self.assertEqual((status, err), (0, ''))
        lines = out.splitlines()
        self.assertEqual([line.split()[:2] for line in lines], [[name, state] for name, state in STATUS.items()])
        self.assertEqual([line.endswith('(default)') for line in lines], [name == PAIR for name in STATUS])

    def test_json(self):
        status, out, err = call('--list-presets', '--json')
        self.assertEqual((status, err), (0, ''))
        listed = strict_json(out)
        self.assertEqual(listed['schema_version'], 1)
        self.assertEqual({item['preset']: item['expected_status'] for item in listed['presets']}, STATUS)
        self.assertEqual([item['preset'] for item in listed['presets'] if item['default']], [PAIR])

    def test_json_before_the_listing(self):
        self.assertEqual(call('--json', '--list-presets'), call('--list-presets', '--json'))

    def test_refuses_a_preset(self):
        self.assert_refused(call('--list-presets', '--preset', PAIR), '--list-presets')

    def test_refuses_an_override(self):
        self.assert_refused(call('--list-presets', '--area-depth-m', 4), '--list-presets')

    def test_refuses_no_hpf(self):
        self.assert_refused(call('--list-presets', '--no-hpf'), '--list-presets')

    def test_refuses_low_z(self):
        self.assert_refused(call('--list-presets', '--low-z'), '--list-presets')


class CoverageOptions(Case):
    def test_area_depth(self):
        self.override('--area-depth-m', 4.5, 'coverage', 'area_depth_m')
        self.limits('--area-depth-m', 'area_depth_m')

    def test_area_width(self):
        self.override('--area-width-m', 12.0, 'coverage', 'area_width_m')
        self.limits('--area-width-m', 'area_width_m')

    def test_speaker_count_without_a_line(self):
        self.override('--speaker-count', 3, 'coverage', 'speaker_count', PAIR)
        self.limits('--speaker-count', 'speaker_count', PAIR)

    def test_mount_height(self):
        self.override('--mount-height-m', 4.0, 'coverage', 'mount_height_m')
        self.limits('--mount-height-m', 'mount_height_m')

    def test_ear_height(self):
        self.override('--ear-height-m', 1.7, 'coverage', 'ear_height_m')
        self.limits('--ear-height-m', 'ear_height_m')

    def test_sensitivity(self):
        self.override('--speaker-sensitivity-db-1w-1m', 87.0, 'coverage', 'speaker_sensitivity_db_1w_1m')
        self.limits('--speaker-sensitivity-db-1w-1m', 'speaker_sensitivity_db_1w_1m')

    def test_max_watts(self):
        self.override('--speaker-max-watts', 50.0, 'coverage', 'speaker_max_watts', PAIR)
        self.limits('--speaker-max-watts', 'speaker_max_watts', PAIR)

    def test_target(self):
        self.override('--target-spl-db', 70.0, 'coverage', 'target_spl_db')
        self.limits('--target-spl-db', 'target_spl_db')

    def test_crest_factor(self):
        self.override('--crest-factor-db', 14.0, 'coverage', 'crest_factor_db')
        self.limits('--crest-factor-db', 'crest_factor_db')

    def test_ambient_noise(self):
        self.override('--ambient-noise-dba', 45.0, 'coverage', 'ambient_noise_dba')
        self.limits('--ambient-noise-dba', 'ambient_noise_dba')

    def test_neighbor_limit(self):
        self.override('--neighbor-limit-dba', 45.0, 'coverage', 'neighbor_limit_dba')
        self.limits('--neighbor-limit-dba', 'neighbor_limit_dba')

    def test_speaker_count_must_be_whole(self):
        self.assert_refused(call('--speaker-count', '2.5'), '--speaker-count', 'whole')

    def test_too_high_a_target_fails(self):
        report = self.report(PAIR, '--target-spl-db', 100, status='FAIL')
        self.assertEqual(self.check(report, 'coverage', 'target_level'), 'fail')

    def test_target_exactly_at_the_reachable_level_passes(self):
        # At 1 m depth and equal heights, 100 dB at 1 W is an average of exactly 88 dB.
        same = ('--area-depth-m', 1, '--mount-height-m', 1.3, '--speaker-sensitivity-db-1w-1m', 100,
                '--speaker-max-watts', 1, '--target-spl-db')
        report = self.report(PAIR, *same, 88, status='PASS')
        self.assertEqual(report['sections']['coverage']['headroom_db'], 0)
        self.report(PAIR, *same, 88.001, status='FAIL')

    def test_ambient_boundary(self):
        report = self.report(PAIR, '--ambient-noise-dba', 74 - advisor.MIN_ABOVE_AMBIENT_DB, status='PASS')
        self.assertEqual(report['sections']['coverage']['above_ambient_db'], 10)
        report = self.report(PAIR, '--ambient-noise-dba', 64.001, status='WARN')
        self.assertEqual(self.check(report, 'coverage', 'ambient_noise'), 'warn')

    def test_dropoff_boundary(self):
        # At equal heights and up to 5 m, the drop is 20 log10(depth).
        edge = 10 ** (advisor.MAX_DROPOFF_DB / 20)
        self.report(PAIR, '--mount-height-m', 1.3, '--area-depth-m', edge, status='PASS')
        self.report(PAIR, '--mount-height-m', 1.3, '--area-depth-m', edge + 0.001, status='WARN')


class LineOptions(Case):
    def test_line_voltage(self):
        self.override('--line-voltage', 100.0, 'distributed_line', 'line_voltage')
        self.override('--line-voltage', 70.7, 'distributed_line', 'line_voltage', SUN)

    def test_other_line_voltages_are_refused(self):
        for value in (0, 25, 70, 80, 'nan', 'inf', 'abc'):
            with self.subTest(value=value):
                self.assert_refused(call('--preset', BACKYARD, '--line-voltage', value), '--line-voltage')

    def test_line_voltage_explains_the_taps(self):
        self.assertIn(planner.TAP_VOLTAGE_NOTE, self.report(BACKYARD, '--line-voltage', 100)['notes'])
        self.assertNotIn(planner.TAP_VOLTAGE_NOTE, self.report(BACKYARD)['notes'])

    def test_amp_watts(self):
        self.override('--amp-rated-watts', 300.0, 'distributed_line', 'amp_rated_watts')
        self.limits('--amp-rated-watts', 'amp_rated_watts')

    def test_cable_length(self):
        self.override('--cable-length-m', 100.0, 'distributed_line', 'cable_length_m')
        self.limits('--cable-length-m', 'cable_length_m')

    def test_wire_awg(self):
        self.override('--wire-awg', 16, 'distributed_line', 'wire_awg')
        self.limits('--wire-awg', 'wire_awg')

    def test_hpf(self):
        self.override('--hpf-hz', 70.0, 'distributed_line', 'hpf_hz')
        self.limits('--hpf-hz', 'hpf_hz')

    def test_no_hpf_fails(self):
        report = self.report(BACKYARD, '--no-hpf', status='FAIL')
        self.assertIsNone(report['inputs']['distributed_line']['hpf_hz'])
        self.assertEqual(report['overrides'], {'hpf_hz': None})
        self.assertEqual(self.check(report, 'distributed_line', 'high_pass'), 'fail')

    def test_hpf_boundaries(self):
        for value, status in ((39.999, 'FAIL'), (40, 'WARN'), (49.999, 'WARN'), (50, 'PASS')):
            with self.subTest(value=value):
                self.report(BACKYARD, '--hpf-hz', value, status=status)

    def test_hpf_and_no_hpf_conflict(self):
        self.assert_refused(call('--preset', BACKYARD, '--hpf-hz', 60, '--no-hpf'), '--hpf-hz', '--no-hpf')
        self.assert_refused(call('--preset', BACKYARD, '--no-hpf', '--hpf-hz', 60), '--hpf-hz', '--no-hpf')

    def test_amp_load_boundaries(self):
        for value, status in ((225, 'PASS'), (224.99, 'WARN'), (180, 'WARN'), (179.99, 'FAIL')):
            with self.subTest(value=value):
                self.report(BACKYARD, '--amp-rated-watts', value, status=status)

    def test_cable_loss_boundaries(self):
        # The loss grows with the length: search the last length of each status with the advisor alone.
        line = planner.PRESETS[THIN]['plan']['distributed_line']
        for limit, below, above in ((advisor.TARGET_LOSS_DB, 'PASS', 'WARN'), (advisor.MAX_LOSS_DB, 'WARN', 'FAIL')):
            low, high = 0.1, 2000.0
            while high - low > 0.001:
                middle = (low + high) / 2
                loss = advisor.plan_70v_distributed_line({**line, 'cable_length_m': middle})['loss_db']
                low, high = (middle, high) if loss <= limit else (low, middle)
            self.report(THIN, '--cable-length-m', low, status=below)
            self.report(THIN, '--cable-length-m', high, status=above)

    def test_one_tap_is_for_every_speaker(self):
        report = self.report(BACKYARD, '--tap-watts', 15)
        self.assertEqual(report['inputs']['distributed_line']['tap_watts_list'], [15.0] * 6)
        self.assertEqual(report['inputs']['coverage']['speaker_max_watts'], 15.0)

    def test_one_tap_with_a_speaker_count(self):
        report = self.report(BACKYARD, '--tap-watts', 15, '--speaker-count', 3)
        self.assertEqual(report['inputs']['distributed_line']['tap_watts_list'], [15.0] * 3)
        self.assertEqual(report['inputs']['coverage']['speaker_count'], 3)

    def test_tap_list_sets_the_coverage(self):
        report = self.report(BACKYARD, '--tap-watts', '30,30,15,20')
        self.assertEqual(report['inputs']['distributed_line']['tap_watts_list'], [30.0, 30.0, 15.0, 20.0])
        self.assertEqual(report['inputs']['coverage']['speaker_count'], 4)
        self.assertEqual(report['inputs']['coverage']['speaker_max_watts'], 15.0)

    def test_tap_list_with_the_same_speaker_count(self):
        both = self.report(BACKYARD, '--tap-watts', '30,15', '--speaker-count', 2)
        self.assertEqual(both['inputs'], self.report(BACKYARD, '--tap-watts', '30,15')['inputs'])

    def test_tap_list_with_another_speaker_count(self):
        self.assert_refused(call('--preset', BACKYARD, '--tap-watts', '30,15', '--speaker-count', 3),
                            '--speaker-count', '--tap-watts')

    def test_speaker_count_repeats_the_tap(self):
        for count in (1, 8, 100):
            report = self.report(BACKYARD, '--speaker-count', count)
            self.assertEqual(report['inputs']['distributed_line']['tap_watts_list'], [30.0] * count)
            self.assertEqual(report['inputs']['coverage']['speaker_count'], count)

    def test_speaker_count_limits_on_a_line(self):
        self.limits('--speaker-count', 'speaker_count')

    def test_tap_limits(self):
        self.report(BACKYARD, '--tap-watts', '0.1,1000')
        for value in ('0.09', '1000.1', '30,0', '30,nan', 'inf', '30,,30', '30,', '', 'a', '30;30'):
            with self.subTest(value=value):
                self.assert_refused(call('--preset', BACKYARD, f'--tap-watts={value}'), '--tap-watts')

    def test_number_of_taps(self):
        self.report(BACKYARD, '--tap-watts', ','.join(['1'] * 100))
        self.assert_refused(call('--preset', BACKYARD, '--tap-watts', ','.join(['1'] * 101)), '--tap-watts', '100')

    def test_speaker_max_watts_is_refused_on_a_line(self):
        self.assert_refused(call('--preset', BACKYARD, '--speaker-max-watts', 30), '--speaker-max-watts',
                            '--tap-watts')

    def test_the_cable_drop_is_shown_next_to_the_headroom(self):
        report = self.report(THIN)
        note = next(note for note in report['notes'] if 'cable lowers' in note)
        self.assertIn(f"{report['sections']['distributed_line']['level_drop_db']:.2f} dB", note)
        self.assertIn(f"{report['sections']['coverage']['headroom_db']:.2f} dB", note)


class LowImpedance(Case):
    def test_presets_without_a_line(self):
        for preset in LOW_Z:
            report = self.report(preset)
            self.assertEqual(report['system'], 'low_impedance')
            self.assertNotIn('distributed_line', report['inputs'])
            self.assertIsNone(report['sections']['distributed_line'])
            self.assertIn(planner.LOW_Z_NOTE, report['notes'])

    def test_low_z_drops_the_line(self):
        report = self.report(THIN, '--low-z', status='PASS')
        self.assertTrue(report['low_z'])
        self.assertEqual(report['system'], 'low_impedance')
        self.assertIsNone(report['sections']['distributed_line'])

    def test_low_z_keeps_the_count_and_the_tap_power_and_says_so(self):
        report = self.report(BACKYARD, '--low-z')
        self.assertEqual(report['inputs']['coverage']['speaker_count'], 6)
        self.assertEqual(report['inputs']['coverage']['speaker_max_watts'], 30.0)
        self.assertTrue(any('dropped tap' in note for note in report['notes']))

    def test_low_z_with_own_power_and_count(self):
        report = self.report(BACKYARD, '--low-z', '--speaker-max-watts', 100, '--speaker-count', 2)
        self.assertEqual(report['inputs']['coverage']['speaker_count'], 2)
        self.assertEqual(report['inputs']['coverage']['speaker_max_watts'], 100.0)
        self.assertFalse(any('dropped tap' in note for note in report['notes']))

    def test_low_z_changes_nothing_for_a_low_z_preset(self):
        self.assertEqual(self.report(PAIR, '--low-z')['inputs'], self.report(PAIR)['inputs'])

    def test_line_options_are_refused(self):
        options = (('--line-voltage', 100), ('--tap-watts', 15), ('--amp-rated-watts', 100), ('--cable-length-m', 10),
                   ('--wire-awg', 14), ('--hpf-hz', 60), ('--no-hpf',))
        for option in options:
            for start in ((), ('--preset', DEEP), ('--preset', BACKYARD, '--low-z')):
                with self.subTest(option=option, start=start):
                    self.assert_refused(call(*start, *option), option[0], 'no distributed line')

    def test_text_says_what_is_not_checked(self):
        out = call('--preset', PAIR)[1]
        self.assertIn('Distributed line: SKIPPED', out)
        self.assertIn('NOT checked here', out)


class WeatherOptions(Case):
    def test_ip_rating(self):
        self.override('--ip-rating', 'IP55', 'weatherproofing', 'ip_rating')

    def test_ip_rating_in_small_letters(self):
        self.report(BACKYARD, '--ip-rating', 'ip55', status='PASS')

    def test_wrong_ip_ratings(self):
        for value in ('', 'IP', 'IP6', 'IP75', 'IPX4', 'IP655', '65', 'nan'):
            with self.subTest(value=value):
                self.assert_refused(call(f'--ip-rating={value}'), '--ip-rating')

    def test_exposure_tiers(self):
        for tier in advisor.EXPOSURE_TIERS:
            report = self.report(BACKYARD, '--exposure-tier', tier, status='WARN' if tier == 'coastal_salt' else 'PASS')
            self.assertEqual(report['inputs']['weatherproofing']['exposure_tier'], tier)

    def test_wrong_exposure_tier(self):
        self.assert_refused(call('--exposure-tier', 'indoor'), '--exposure-tier')

    def test_smallest_rating_of_each_tier(self):
        for tier, (dust, water) in advisor.MIN_IP.items():
            with self.subTest(tier=tier):
                start = (BACKYARD, '--exposure-tier', tier, '--ip-rating')
                self.assertNotEqual(self.report(*start, f'IP{dust}{water}')['status'], 'FAIL')
                self.report(*start, f'IP{dust - 1}{water}', status='FAIL')
                self.report(*start, f'IP{dust}{water - 1}', status='FAIL')

    def test_min_ambient(self):
        self.override('--min-ambient-c', -20.0, 'weatherproofing', 'min_ambient_c')

    def test_max_ambient(self):
        self.override('--max-ambient-c', 50.0, 'weatherproofing', 'max_ambient_c')

    def test_temperature_limits(self):
        self.report(BACKYARD, '--min-ambient-c', -60, '--max-ambient-c', 80, status='WARN')
        self.report(BACKYARD, '--min-ambient-c', 60, '--max-ambient-c', 60, status='WARN')
        for option, value in (('--min-ambient-c', -60.1), ('--min-ambient-c', 60.1), ('--max-ambient-c', -60.1),
                              ('--max-ambient-c', 80.1), ('--min-ambient-c', 'nan'), ('--max-ambient-c', 'inf')):
            with self.subTest(option=option, value=value):
                self.assert_refused(call(option, value), option)

    def test_temperature_boundaries(self):
        self.report(BACKYARD, '--min-ambient-c', -20, '--max-ambient-c', 50, status='PASS')
        self.report(BACKYARD, '--min-ambient-c', -20.01, status='WARN')
        self.report(BACKYARD, '--max-ambient-c', 50.01, status='WARN')

    def test_swapped_temperatures(self):
        self.assert_refused(call('--min-ambient-c', 30, '--max-ambient-c', 20), '--min-ambient-c', '--max-ambient-c')

    def test_drip_loop(self):
        self.report(BACKYARD, '--no-drip-loop', status='WARN')
        self.report(BACKYARD, '--no-drip-loop', '--exposure-tier', 'full_rain_sun', status='FAIL')
        self.assertTrue(self.report(IP44, '--drip-loop')['inputs']['weatherproofing']['has_drip_loop'])

    def test_direct_sun(self):
        self.report(BACKYARD, '--uv-direct-sun', status='WARN')
        self.assertFalse(self.report(SUN, '--no-uv-direct-sun')['inputs']['weatherproofing']['uv_direct_sun'])

    def test_direct_burial_wire_is_only_advice(self):
        with_it, without = self.report(PAIR, '--direct-burial-wire'), self.report(BACKYARD, '--no-direct-burial-wire')
        self.assertEqual((with_it['status'], without['status']), ('PASS', 'PASS'))
        self.assertFalse(any('underground' in text for text in with_it['audit']['recommendations']))
        self.assertTrue(any('underground' in text for text in without['audit']['recommendations']))

    def test_opposite_flags_conflict(self):
        for name in ('drip-loop', 'uv-direct-sun', 'direct-burial-wire'):
            with self.subTest(name=name):
                self.assert_refused(call(f'--{name}', f'--no-{name}'), f'--no-{name}')


class NeighborReach(Case):
    def test_full_power_is_the_figure_of_the_advisor(self):
        for preset in STATUS:
            report = self.report(preset)
            self.assertEqual(report['neighbor_reach']['full_power_m'], report['sections']['coverage']['d_quiet_m'])

    def test_at_target_is_a_call_of_the_advisor(self):
        for preset in STATUS:
            report = self.report(preset)
            coverage = report['sections']['coverage']
            wanted = advisor.plan_outdoor_coverage({**report['inputs']['coverage'], 'speaker_max_watts':
                                                    coverage['required_watts_per_speaker']})['d_quiet_m']
            self.assertEqual(report['neighbor_reach']['at_target_m'], wanted)
            self.assertLessEqual(wanted, coverage['d_quiet_m'])

    def test_unequal_taps_use_the_sum(self):
        report = self.report(BACKYARD, '--tap-watts', '30,30,15,15')
        mean = advisor.plan_outdoor_coverage({**report['inputs']['coverage'], 'speaker_max_watts': 22.5})['d_quiet_m']
        self.assertAlmostEqual(report['neighbor_reach']['full_power_m'], mean, places=4)
        self.assertGreater(mean, report['sections']['coverage']['d_quiet_m'])
        self.assertIsNone(report['neighbor_reach']['at_target_m'])
        self.assertTrue(any('The taps differ' in note for note in report['notes']))

    def test_sum_of_the_taps_outside_the_limits(self):
        report = self.report(BACKYARD, '--tap-watts', '1000,1000,1000,1000,1000,999')
        self.assertIsNone(report['neighbor_reach']['full_power_m'])
        self.assertIn('not available', call('--preset', BACKYARD, '--tap-watts',
                                            '1000,1000,1000,1000,1000,999')[1])

    def test_no_distance_for_a_target_out_of_reach(self):
        self.assertIsNone(self.report(PAIR, '--target-spl-db', 100)['neighbor_reach']['at_target_m'])

    def test_no_distance_for_a_power_below_the_limits(self):
        report = self.report(PAIR, '--target-spl-db', 40)
        self.assertLess(report['sections']['coverage']['required_watts_per_speaker'], 0.1)
        self.assertIsNone(report['neighbor_reach']['at_target_m'])

    def test_it_is_never_judged(self):
        for limit in (20, 100):
            report = self.report(PAIR, '--neighbor-limit-dba', limit, status='PASS')
            self.assertIs(report['neighbor_reach']['judged'], False)
            self.assertIn(planner.NEIGHBOR_NOTE, report['notes'])
        self.assertIn('NOT judged', call('--preset', DEEP)[1])


class Output(Case):
    def test_json_structure(self):
        for preset in STATUS:
            report = self.report(preset)
            self.assertEqual(set(report), {
                'schema_version', 'applied', 'live_sound_changed', 'preset', 'about', 'system', 'status', 'exit_code',
                'low_z', 'overrides', 'inputs', 'neighbor_reach', 'sections', 'audit', 'notes', 'safety_note'})
            self.assertEqual((report['schema_version'], report['preset'], report['applied']), (1, preset, False))
            self.assertEqual(report['safety_note'], advisor.SAFETY_NOTE)

    def test_json_refuses_nan(self):
        with self.assertRaises(ValueError):
            planner.as_json_text({'value': float('nan')})

    def test_json_has_the_overrides(self):
        report = self.report(BACKYARD, '--hpf-hz', 55, '--no-drip-loop')
        self.assertEqual(report['overrides'], {'hpf_hz': 55.0, 'has_drip_loop': False})
        self.assertEqual(self.report(BACKYARD)['overrides'], {})

    def test_text_sections_in_order(self):
        for preset in STATUS:
            out = call('--preset', preset)[1]
            titles = ['Status: ', '\nCoverage (free field): ', '\nDistributed line: ', '\nWeatherproofing: ',
                      '\nIssues:', '\nRecommendations:', '\nNotes:', '\nSafety note: ', '\nChecks: ', '\nResult: ']
            places = [out.find(title) for title in titles]
            self.assertNotIn(-1, places)
            self.assertEqual(places, sorted(places))

    def test_text_has_every_message(self):
        for preset in STATUS:
            text = ' '.join(call('--preset', preset)[1].split())
            audit = self.report(preset)['audit']
            for wanted in [issue['message'] for issue in audit['issues']] + audit['recommendations']:
                self.assertIn(' '.join(wanted.split()), text)
            for check in audit['checks']:
                self.assertIn(f"{check['name']} {check['status'].upper()}", text)

    def test_text_names_the_changes(self):
        out = call('--preset', BACKYARD, '--no-hpf', '--tap-watts', 15)[1]
        self.assertIn('Changed by options: --no-hpf, --tap-watts', out)
        self.assertNotIn('Changed by options', call()[1])

    def test_text_without_issues(self):
        self.assertIn('\nIssues:\n  none\n', call()[1])

    def test_text_is_not_too_wide(self):
        for preset in STATUS:
            self.assertLessEqual(max(map(len, call('--preset', preset)[1].splitlines())), planner.WIDTH)

    def test_help(self):
        result = run('--help')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        for name in STATUS:
            self.assertIn(name, result.stdout)
        for field in planner.NUMBERS:
            self.assertIn(planner.option_of(field), result.stdout)


class InvalidInput(Case):
    def test_as_a_process(self):
        result = run('--area-depth-m', 0)
        self.assert_refused((result.returncode, result.stdout, result.stderr), '--area-depth-m')

    def test_unknown_preset(self):
        self.assert_refused(call('--preset', 'nope'), '--preset')

    def test_unknown_option(self):
        self.assert_refused(call('--volume', 3), '--volume')

    def test_abbreviations(self):
        for arguments in (('--pre', PAIR), ('--area-depth', 4), ('--js',), ('--list',)):
            with self.subTest(arguments=arguments):
                self.assert_refused(call(*arguments), arguments[0])

    def test_positional_argument(self):
        self.assert_refused(call(PAIR), PAIR)

    def test_missing_value(self):
        for option in ('--preset', '--area-depth-m', '--ip-rating'):
            self.assert_refused(call(option), option)

    def test_newline_in_a_value(self):
        self.assert_refused(call('--area-depth-m', '4\n5'), '--area-depth-m')

    def test_huge_numbers(self):
        self.assert_refused(call('--speaker-count', '9' * 5000), '--speaker-count')
        self.assert_refused(call('--area-depth-m', '1e999'), '--area-depth-m')

    def test_json_does_not_change_the_error(self):
        self.assertEqual(call('--json', '--area-depth-m', 0), call('--area-depth-m', 0))


class Behaviour(Case):
    def test_from_another_directory_without_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            for arguments in (('--preset', BACKYARD), ('--preset', BACKYARD, '--json'), ('--list-presets',)):
                there, here = run(*arguments, cwd=folder), run(*arguments)
                self.assertEqual((there.returncode, there.stdout, there.stderr), (0, here.stdout, ''))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_deterministic(self):
        for preset in STATUS:
            for arguments in (('--preset', preset), ('--preset', preset, '--json')):
                self.assertEqual(call(*arguments), call(*arguments))

    def test_overrides_do_not_change_the_presets(self):
        before = json.dumps(planner.PRESETS)
        call('--preset', BACKYARD, '--tap-watts', '10,20', '--no-hpf', '--no-drip-loop', '--area-depth-m', 3)
        call('--preset', BACKYARD, '--low-z', '--speaker-max-watts', 99)
        self.assertEqual(json.dumps(planner.PRESETS), before)

    def test_opens_no_file_and_no_socket(self):
        refuse = mock.Mock(side_effect=AssertionError('must not be used'))
        with mock.patch('builtins.open', refuse), mock.patch('io.open', refuse), mock.patch('socket.socket', refuse):
            for preset in STATUS:
                self.assertIn(call('--preset', preset)[0], (0, 1))
        refuse.assert_not_called()

    def test_imports_only_the_standard_library_and_the_advisor(self):
        modules = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                modules |= {item.name for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                modules.add(node.module)
        self.assertEqual(modules, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'textwrap', 'garage_audio'})

    def test_the_verdict_follows_the_advisor(self):
        real = advisor.audit_outdoor_zone_plan
        with mock.patch.object(advisor, 'audit_outdoor_zone_plan',
                               lambda plan: {**real(plan), 'status': 'fail', 'ok': False}):
            status, out, _ = call('--json')
        self.assertEqual((status, strict_json(out)['status']), (1, 'FAIL'))


if __name__ == '__main__':
    unittest.main()
