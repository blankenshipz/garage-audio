"""Tests of audit_garage_rack.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest discover -s examples/rack-power -p 'test_rack_audit.py' -v
"""
import copy
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'audit_garage_rack.py'

spec = importlib.util.spec_from_file_location('audit_garage_rack', SCRIPT)
rack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rack)       # also puts the root of the repository on sys.path

REPORTS = {'power': {'circuit_budget', 'ground_loop'},
           'thermal': {'closed_cabinet_heat_load', 'cabinet_ventilation'},
           'environment': {'climate'}, 'cabling': {'speaker_run'}}
ORDER = ('PASS', 'WARN', 'FAIL')


def run(*arguments):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=ROOT, timeout=60)


class Cli(unittest.TestCase):
    def audit(self, *arguments, code=0):
        """The JSON report, after the checks that hold for every report."""
        done = run(*arguments, '--json')
        self.assertEqual(done.returncode, code, done.stderr or done.stdout[:2000])
        self.assertEqual(done.stderr, '')
        report = json.loads(done.stdout)
        self.assertEqual({name: set(part['reports']) for name, part in report['sections'].items()}, REPORTS)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        for name, part in report['sections'].items():
            entries = part['reports'].values()
            self.assertTrue(all(entry['audit_genuine'] is True for entry in entries))
            expected = max((entry['status'] for entry in entries), key=ORDER.index)
            if name == 'thermal' and 'sealed' not in arguments:
                air = part['reports']['cabinet_ventilation']['status']
                # The closed cabinet alone can make it a warning, but not a fail.
                expected = 'WARN' if expected == 'FAIL' and air != 'FAIL' else expected
            self.assertEqual(part['status'], expected)
        self.assertEqual(report['status'], max((part['status'] for part in report['sections'].values()),
                                               key=ORDER.index))
        self.assertEqual(code, 1 if report['status'] == 'FAIL' else 0)
        return report

    def refused(self, *arguments):
        done = run(*arguments)
        self.assertEqual(done.returncode, 2, (arguments, done.stdout[:500]))
        self.assertEqual(done.stdout, '')
        self.assertIn('error:', done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        self.assertLessEqual(len(done.stderr.splitlines()), 4)


class Defaults(Cli):
    def test_text(self):
        done = run()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertRegex(done.stdout.splitlines()[0], r'\b(PASS|WARN)$')
        for name in REPORTS:
            self.assertRegex(done.stdout, rf'(?m)^\[(PASS|WARN)\] {name}$')

    def test_json(self):
        report = self.audit()
        self.assertIn(report['status'], ('PASS', 'WARN'))
        budget = report['sections']['power']['reports']['circuit_budget']
        self.assertEqual((budget['figures']['breaker_amps'], budget['figures']['voltage_v']), (15, 120))
        climate = report['sections']['environment']['reports']['climate']['result']['inputs']
        self.assertEqual((climate['ambient_temp_c'], climate['relative_humidity_pct']), (35, 70))

    def test_figures_are_those_of_the_advisor(self):
        climate = self.audit()['sections']['environment']['reports']['climate']
        for name, value in climate['figures'].items():
            self.assertEqual(value, climate['result'][name])

    def test_same_input_same_output(self):
        self.assertEqual(run('--json').stdout, run('--json').stdout)

    def test_help(self):
        self.assertEqual(run('--help').returncode, 0)


class Power(Cli):
    def test_overloaded_circuit_fails(self):
        for loads in (['table_saw'], ['space_heater_1500w'], ['air_compressor', 'garage_refrigerator']):
            with self.subTest(loads=loads):
                report = self.audit(*(item for load in loads for item in ('--shared-load', load)), code=1)
                self.assertEqual(report['sections']['power']['reports']['circuit_budget']['status'], 'FAIL')

    def test_text_mode_fails_too(self):
        done = run('--shared-load', 'table_saw')
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stdout, r'(?m)^\[FAIL\] power$')

    def test_compressor_warns_on_its_start(self):
        budget = self.audit('--shared-load', 'air_compressor')['sections']['power']['reports']['circuit_budget']
        self.assertEqual(budget['status'], 'WARN')
        self.assertEqual(budget['figures']['worst_load'], 'air_compressor')
        self.assertGreater(budget['figures']['start_pct'], 10)

    def test_one_number_replaces_that_of_the_preset(self):
        for arguments, expected in ((('--breaker-amps', 20), (120, 20)), (('--voltage-v', 125), (125, 15)),
                                    (('--circuit', 'eu_16a_230v', '--breaker-amps', 10), (230, 10))):
            with self.subTest(arguments=arguments):
                figures = self.audit(*arguments)['sections']['power']['reports']['circuit_budget']['figures']
                self.assertEqual((figures['voltage_v'], figures['breaker_amps']), expected)

    def test_missing_gfci_warns(self):
        budget = self.audit('--no-gfci')['sections']['power']['reports']['circuit_budget']
        self.assertEqual(budget['status'], 'WARN')

    def test_ground_loop_warning_counts(self):
        clean = self.audit('--usb-connection', 'usb_isolated')['sections']['power']
        self.assertEqual(clean['status'], 'PASS')
        looped = self.audit('--usb-connection', 'usb_isolated', '--ac-circuits', 2)['sections']['power']
        self.assertEqual((looped['reports']['circuit_budget']['status'], looped['status']), ('PASS', 'WARN'))

    def test_mains_frequency(self):
        for arguments, expected in (((), 60), (('--circuit', 'eu_16a_230v'), 50), (('--mains-hz', 50), 50)):
            hum = self.audit(*arguments)['sections']['power']['reports']['ground_loop']
            self.assertEqual(hum['figures']['expected_hz'], expected)

    def test_lifting_the_earth_fails(self):
        hum = self.audit('--proposed-fix', 'Use a cheater plug on the amplifier', code=1)
        self.assertEqual(hum['sections']['power']['reports']['ground_loop']['status'], 'FAIL')
        self.audit('--proposed-fix', 'Put an audio isolation transformer into the signal line')


class Ups(Cli):
    def test_arithmetic(self):
        power = self.audit('--ups-battery-wh', 200)['sections']['power']
        ups, budget = power['ups_estimate'], power['reports']['circuit_budget']['result']
        self.assertIs(ups['estimate'], True)
        # Only audio gear is on this circuit, so these are the totals of the budget.
        self.assertAlmostEqual(ups['peak_watts'], budget['totals']['peak_watts'], places=1)
        self.assertAlmostEqual(ups['peak_va'], budget['totals']['peak_amps'] * 120, delta=0.5)
        self.assertAlmostEqual(ups['runtime_min_at_typical'],
                               60 * 200 * 0.85 / budget['totals']['continuous_watts'], delta=0.06)
        self.assertLess(ups['runtime_min_at_peak'], ups['runtime_min_at_typical'])
        self.assertGreaterEqual(ups['suggested_min_va'], 1.25 * ups['peak_va'] - 0.2)

    def test_without_a_battery_there_is_no_runtime(self):
        ups = self.audit()['sections']['power']['ups_estimate']
        self.assertIsNone(ups['runtime_min_at_typical'])

    def test_workshop_loads_are_left_out_and_the_scope_narrows(self):
        alone = self.audit()['sections']['power']['ups_estimate']
        shared = self.audit('--shared-load', 'air_compressor')['sections']['power']['ups_estimate']
        self.assertEqual(alone, shared)
        small = self.audit('--ups-scope', 'electronics')['sections']['power']['ups_estimate']
        self.assertLess(small['peak_watts'], alone['peak_watts'])


class Thermal(Cli):
    def test_sealed_cabinet_with_class_ab_overheats(self):
        report = self.audit('--ambient-c', 38, '--rack-layout', 'sealed', '--amp-class', 'class_ab', '--amp-count', 3,
                            '--amp-rated-w', 800, code=1)
        air = report['sections']['thermal']['reports']['cabinet_ventilation']
        self.assertEqual(air['status'], 'FAIL')
        self.assertGreater(air['figures']['internal_c'], air['figures']['target_max_internal_c'])

    def test_class_ab_is_hotter_than_class_d(self):
        heat = [self.audit('--amp-class', name, '--ambient-c', 20)['sections']['thermal']['reports']
                ['cabinet_ventilation']['figures']['internal_c'] for name in ('class_d', 'class_ab')]
        self.assertLess(*heat)

    def thermal(self, *arguments, code=0):
        part = self.audit(*arguments, code=code)['sections']['thermal']
        return part, [part['reports'][name]['status'] for name in ('closed_cabinet_heat_load', 'cabinet_ventilation')]

    def test_enough_ventilation_makes_a_failed_closed_cabinet_a_warning(self):
        for arguments in ((), ('--rack-layout', 'active_exhaust', '--fan-cfm', 60),
                          ('--rack-layout', 'push_pull', '--fan-cfm', 60, '--fan-count', 2)):
            with self.subTest(arguments=arguments):
                part, statuses = self.thermal('--amp-class', 'class_ab', *arguments)
                self.assertEqual((statuses, part['status']), (['FAIL', 'PASS'], 'WARN'))
                self.assertEqual([entry['advisor_verdict'] for entry in part['reports'].values()],
                                 ['do_not_use_as_is', 'suitable'])
                self.assertIn('depends on its airflow', part['note'])
        self.assertIsNone(self.thermal()[0]['note'])

    def test_text_shows_both_verdicts_and_the_airflow_warning(self):
        done = run('--amp-class', 'class_ab')
        self.assertEqual(done.returncode, 0)
        self.assertRegex(done.stdout, r'(?m)^\[WARN\] thermal$')
        self.assertIn('closed_cabinet_heat_load: FAIL, advisor verdict do_not_use_as_is', done.stdout)
        self.assertIn('cabinet_ventilation: PASS, advisor verdict suitable', done.stdout)
        self.assertRegex(done.stdout, r'(?m)^  WARN: This rack depends on its airflow')

    def test_sealed_cabinet_that_overheats_fails(self):
        part, _ = self.thermal('--rack-layout', 'sealed', '--amp-class', 'class_ab', code=1)
        self.assertEqual((part['status'], part['note']), ('FAIL', None))

    def test_ventilation_that_fails_is_a_fail(self):
        for arguments in (('--vent-area-cm2', 50), ('--rack-layout', 'active_exhaust', '--fan-cfm', 5)):
            with self.subTest(arguments=arguments):
                part, statuses = self.thermal('--amp-class', 'class_ab', *arguments, code=1)
                self.assertEqual((statuses[1], part['status'], part['note']), ('FAIL', 'FAIL', None))

    def test_fan_and_open_frame(self):
        fan = self.audit('--rack-layout', 'active_exhaust', '--fan-cfm', 60)
        self.assertEqual(fan['sections']['thermal']['status'], 'PASS')
        unknown = self.audit('--rack-layout', 'active_exhaust')
        self.assertEqual(unknown['sections']['thermal']['status'], 'WARN')
        frame = self.audit('--rack-layout', 'open_frame')
        self.assertEqual(frame['sections']['thermal']['status'], 'WARN')
        self.refused('--rack-layout', 'open_frame', '--fan-cfm', 60)

    def test_more_heat_in_the_rack(self):
        def total(*arguments):
            return self.audit(*arguments)['sections']['thermal']['reports']['cabinet_ventilation']['result'][
                'total_heat_w']
        self.assertGreater(total('--sub-in-rack'), total())
        self.assertAlmostEqual(total('--extra-heat-w', 20), total() + 20)


class Climate(Cli):
    def test_condensation_fails(self):
        dew_point = self.audit()['sections']['environment']['reports']['climate']['figures']['dew_point_c']
        for surface in (dew_point, dew_point - 5):
            with self.subTest(surface=surface):
                climate = self.audit('--surface-temp-c', surface, code=1)['sections']['environment']
                self.assertEqual(climate['status'], 'FAIL')
                self.assertIs(climate['reports']['climate']['figures']['power_on_allowed'], False)

    def test_just_above_the_dew_point_warns(self):
        self.assertEqual(self.audit('--surface-temp-c', 30)['sections']['environment']['status'], 'WARN')

    def test_mild_and_clean_passes(self):
        report = self.audit('--ambient-c', 20, '--humidity-pct', 50, '--dust-class', 'clean', '--usb-connection',
                            'usb_isolated')
        self.assertEqual(report['status'], 'PASS')

    def test_heat_and_metal_dust_fail(self):
        for arguments in (('--ambient-c', 41), ('--dust-class', 'metalshop')):
            self.assertEqual(self.audit(*arguments, code=1)['sections']['environment']['status'], 'FAIL')
        self.audit('--dust-class', 'metalshop', '--ip-rating', 'IP65')


class Cabling(Cli):
    def test_thin_long_wire(self):
        arguments = ('--wire-awg', 22, '--run-length-m', 15, '--speaker-ohm', 4)
        done = run(*arguments, '--json')
        status = json.loads(done.stdout)['sections']['cabling']['status']
        self.assertIn(status, ('WARN', 'FAIL'))
        self.audit(*arguments, code=1 if status == 'FAIL' else 0)

    def test_the_recommended_gauge_passes(self):
        arguments = ('--run-length-m', 15, '--speaker-ohm', 4)
        figures = self.audit(*arguments)['sections']['cabling']['reports']['speaker_run']['figures']
        better = self.audit(*arguments, '--wire-awg', figures['recommended_copper_awg'])
        self.assertEqual(better['sections']['cabling']['status'], 'PASS')


class BadInput(Cli):
    def test_not_finite(self):
        for option in ('--breaker-amps', '--voltage-v', '--ambient-c', '--humidity-pct', '--run-length-m',
                       '--speaker-ohm', '--surface-temp-c', '--fan-cfm', '--ups-battery-wh', '--extra-heat-w',
                       '--cabinet-width-mm'):
            for value in ('nan', '-inf', '1e999'):
                with self.subTest(option=option, value=value):
                    self.refused(f'{option}={value}')

    def test_no_number(self):
        self.refused('--ambient-c', 'warm')
        self.refused('--ambient-c', '')
        self.refused('--ambient-c', 'inf', '--json')

    def test_out_of_range(self):
        for option, value in (
                ('--breaker-amps', -15), ('--breaker-amps', 0), ('--breaker-amps', 30), ('--voltage-v', -120),
                ('--humidity-pct', -1), ('--humidity-pct', 0), ('--humidity-pct', 101), ('--run-length-m', -8),
                ('--run-length-m', 0), ('--speaker-ohm', -4), ('--speaker-min-ohm', 9), ('--wire-awg', -14),
                ('--wire-awg', 14.5), ('--wire-awg', 40), ('--ambient-c', 200), ('--vent-area-cm2', -1),
                ('--cabinet-width-mm', 0), ('--amp-count', 0), ('--amp-rated-w', -1), ('--ac-circuits', 0),
                ('--ups-battery-wh', -1), ('--ups-battery-wh', 0), ('--ups-battery-wh', '1e-320'),
                ('--ups-efficiency', 0), ('--ups-efficiency', 2), ('--parallel-run-m', -1), ('--ip-rating', 'wet')):
            with self.subTest(option=option, value=value):
                self.refused(option, value)

    def test_choices_and_usage(self):
        for arguments in (('--shared-load', 'welder'), ('--circuit', 'x'), ('--dust-class', 'x'), ('--mains-hz', 55),
                          ('--rack-layout', 'x'), ('--interconnect', 'x'), ('--no-such-option',), ('--ambient-c',),
                          ('--ambient', 20), ('extra',)):
            with self.subTest(arguments=arguments):
                self.refused(*arguments)

    def test_too_many_loads(self):
        self.refused(*['--shared-load', 'led_shop_lights'] * 40)


class Combination(unittest.TestCase):
    """The combination of the verdicts, and results that were changed."""

    def test_words(self):
        for status, words in (('PASS', ('pass', 'ok', 'suitable')), ('WARN', ('warn', 'improve')),
                              ('FAIL', ('fail', 'action_required', 'do_not_use_as_is', 'new_word', None, True, []))):
            for word in words:
                self.assertEqual(rack.to_status(word), status, word)

    def test_worst(self):
        self.assertEqual(rack.worst(['PASS', 'WARN', 'PASS']), 'WARN')
        self.assertEqual(rack.worst(['FAIL', 'WARN']), 'FAIL')
        self.assertEqual(rack.worst([]), 'FAIL')
        self.assertEqual(rack.worst(['PASS', 'unknown']), 'FAIL')

    def test_an_audit_that_is_not_genuine_fails(self):
        self.assertEqual(rack.combine(['pass'], True), 'PASS')
        self.assertEqual(rack.combine(['pass', 'warn'], True), 'WARN')
        for genuine in (False, None, 'yes', 1):
            self.assertEqual(rack.combine(['pass'], genuine), 'FAIL')

    def test_thermal_rule(self):
        def status(layout, closed, air, genuine=(True, True)):
            return rack.thermal_status(layout, *({'status': word, 'audit_genuine': flag}
                                                 for word, flag in zip((closed, air), genuine)))
        for layout in ('passive_vents', 'active_exhaust', 'push_pull', 'open_frame'):
            for closed, air, expected, noted in (
                    ('PASS', 'PASS', 'PASS', False), ('WARN', 'PASS', 'WARN', True), ('FAIL', 'PASS', 'WARN', True),
                    ('PASS', 'WARN', 'WARN', False), ('WARN', 'WARN', 'WARN', False), ('FAIL', 'WARN', 'WARN', True),
                    ('PASS', 'FAIL', 'FAIL', False), ('FAIL', 'FAIL', 'FAIL', False)):
                with self.subTest(layout=layout, closed=closed, air=air):
                    result, note = status(layout, closed, air)
                    self.assertEqual((result, note is not None), (expected, noted))
            self.assertEqual(status(layout, 'FAIL', 'PASS', (False, True)), ('FAIL', None))
            self.assertEqual(status(layout, 'PASS', 'FAIL', (True, False)), ('FAIL', None))
        self.assertEqual(status('sealed', 'FAIL', 'PASS'), ('FAIL', None))
        self.assertEqual(status('sealed', 'WARN', 'PASS'), ('WARN', None))
        self.assertEqual(status('sealed', 'PASS', 'FAIL'), ('FAIL', None))

    def test_changed_power_results(self):
        honest = rack.power.evaluate_circuit_budget([{'preset': 'table_saw'}, {'preset': 'space_heater_1500w'}])
        self.assertEqual(honest['verdict'], 'fail')     # honest, though it fails
        self.assertTrue(rack.power_audit_genuine(rack.power.audit_power_plan(honest)))
        for change in ({'verdict': 'pass'}, {'applied': True}, {'violations': []},
                       {'totals': {**honest['totals'], 'running_amps': 1.0}}):
            changed = {**copy.deepcopy(honest), **change}
            self.assertFalse(rack.power_audit_genuine(rack.power.audit_power_plan(changed)), change)

    def test_a_forged_advisor_result_fails_the_whole_report(self):
        """Each advisor in turn returns a result that is better than its inputs give."""
        args = rack.build_parser().parse_args([])
        self.assertNotEqual(rack.audit_rack(args)['status'], 'FAIL')
        for module, name, change, part in (
                (rack.power, 'audit_power_plan', None, 'power'),
                (rack.thermal, 'evaluate_rack_heat_load', {'total_heat_w': 1.0}, 'thermal'),
                (rack.environment, 'evaluate_environment', {'dew_point_c': -20.0}, 'environment'),
                (rack.cabling, 'evaluate_speaker_run', {'loss_db_nominal': 0.0}, 'cabling')):
            original = getattr(module, name)
            if change is None:          # this audit calls the evaluation by its name, so change what it is given
                def forged(plan, original=original):
                    return original({**plan, 'verdict': 'pass', 'warnings': ['made up']})
            else:
                # These audits keep a reference to the original evaluation.
                def forged(payload, original=original, change=change):
                    return {**original(payload), **change}
            with self.subTest(part=part):
                self.addCleanup(setattr, module, name, original)
                setattr(module, name, forged)
                report = rack.audit_rack(args)
                setattr(module, name, original)
                self.assertEqual((report['status'], report['sections'][part]['status']), ('FAIL', 'FAIL'))

    def test_numbers(self):
        self.assertEqual(rack.finite('-3.5'), -3.5)
        for text in ('nan', 'inf', 'x'):
            with self.assertRaises(rack.argparse.ArgumentTypeError):
                rack.finite(text)
        self.assertTrue(math.isfinite(rack.battery('200')))


class StatedPowerReachesTheCircuit(Cli):
    """The circuit budget must count the amplifier, subwoofer and other equipment that the options state."""

    def circuit(self, *arguments, code):
        return self.audit(*arguments, code=code)['sections']['power']['reports']['circuit_budget']

    def test_defaults_keep_the_presets(self):
        figures = self.circuit(code=0)['figures']
        self.assertEqual(figures['running_amps'], 2.142)

    def test_a_big_amplifier_loads_the_circuit(self):
        for arguments in (('--amp-rated-w', 5000), ('--amp-class', 'class_ab', '--amp-rated-w', 5000)):
            with self.subTest(arguments=arguments):
                budget = self.circuit(*arguments, code=1)
                self.assertEqual(budget['status'], 'FAIL')
                self.assertGreater(budget['figures']['running_amps'], 2.142)

    def test_a_small_amplifier_does_not_lower_the_preset(self):
        self.assertEqual(self.circuit('--amp-rated-w', 1, code=0)['figures']['running_amps'], 2.142)

    def test_other_equipment_loads_the_circuit(self):
        budget = self.circuit('--extra-heat-w', 3000, '--rack-layout', 'active_exhaust', '--fan-cfm', 2000,
                              '--fan-count', 4, code=1)
        self.assertEqual(budget['status'], 'FAIL')
        self.assertGreater(budget['figures']['running_amps'], 25)
        small = self.circuit('--extra-heat-w', 20, code=0)
        self.assertEqual(small['status'], 'PASS')
        self.assertGreater(small['figures']['running_amps'], 2.142)

    def test_heat_beyond_one_load_is_still_counted(self):
        budget = self.circuit('--extra-heat-w', 100000, code=1)
        self.assertEqual(budget['status'], 'FAIL')

    def test_a_big_subwoofer_in_the_rack_loads_the_circuit(self):
        budget = self.circuit('--sub-in-rack', '--sub-rated-w', 100000, '--rack-layout', 'open_frame', code=1)
        self.assertEqual(budget['status'], 'FAIL')


if __name__ == '__main__':
    unittest.main()
