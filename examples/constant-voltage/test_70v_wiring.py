#!/usr/bin/env python3
"""Tests of plan_70v_wiring.py. Standard library only: no network, no audio device.

    python3 -m unittest discover -s examples/constant-voltage -p 'test_*.py' -v
"""
import ast
import contextlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'constant-voltage' / 'plan_70v_wiring.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio.cabling_advisor import evaluate_speaker_run  # noqa: E402
from garage_audio.outdoor_zone_advisor import plan_70v_distributed_line  # noqa: E402

spec = importlib.util.spec_from_file_location('plan_70v_wiring', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)

# Preset: (mode, status, the checks that are no PASS). Written by hand.
EXPECTED = {
    'two-bay-shop-4x16ohm-parallel': ('low-z', 'PASS', {}),
    'three-bay-patio-driveway-70v': ('70v', 'PASS', {}),
    'outdoor-eave-patio-70v': ('70v', 'PASS', {}),
    'series-parallel-4x8ohm': ('low-z', 'PASS', {}),
    'carport-70v-tight-headroom': ('70v', 'WARN', {'tap_headroom': 'WARN'}),
    'three-bay-70v-hpf-55hz': ('70v', 'WARN', {'transformer_hpf': 'WARN'}),
    'detached-shop-long-low-z': ('low-z', 'WARN', {'cable_loss': 'WARN', 'damping_factor': 'WARN'}),
    'workshop-70v-overloaded-taps': ('70v', 'FAIL', {'tap_headroom': 'FAIL'}),
    'detached-workshop-70v-no-hpf': ('70v', 'FAIL', {'transformer_hpf': 'FAIL'}),
    'four-4ohm-parallel-overload': ('low-z', 'FAIL', {'amp_load': 'FAIL'})}
LINE, LOW = 'three-bay-patio-driveway-70v', 'series-parallel-4x8ohm'
ERROR = r'\Aerror: [^\n]+\n\Z'


def run(*args, **more):
    more = {'cwd': ROOT, 'stdout': subprocess.PIPE, **more}
    return subprocess.run([sys.executable, str(SCRIPT), *args], stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          text=True, timeout=120, **more)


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
    if code != result['exit_code'] or code != (result['status'] == 'FAIL'):
        raise AssertionError(f"exit {code} with status {result['status']}")
    return result


def line(*args):
    return data('--preset', LINE, *args)


def low(*args):
    return data('--preset', LOW, *args)


def state(result, name):
    return {item['name']: item['status'] for item in result['checks']}[name]


def add_cases(prefix, cases):
    """Class decorator: one test method per case, which is (name, function of the test case)."""
    def decorate(cls):
        for name, function in cases:
            method = f"test_{prefix}_{re.sub(r'[^0-9a-zA-Z]+', '_', name).strip('_')}"
            if hasattr(cls, method):
                raise AssertionError(f'two tests are called {method}')
            setattr(cls, method, function)
        return cls
    return decorate


def preset_case(name):
    def test(self):
        mode, status, trouble = EXPECTED[name]
        done = run('--preset', name)
        self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))
        self.assertEqual(done.stdout.splitlines()[-1], f'Status: {status}')
        self.assertIn(f'Mode: {mode}\n', done.stdout)
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['mode'], result['status']), (name, mode, status))
        self.assertEqual({item['name']: item['status'] for item in result['checks'] if item['status'] != 'PASS'},
                         trouble)
    return test


def preset_compare_case(name):
    def test(self):
        result = data('--compare', '--preset', name)
        self.assertEqual(result['plans'][EXPECTED[name][0]]['status'], EXPECTED[name][1])
        self.assertEqual(set(result['plans']), {'70v', 'low-z'})
        code, out, err = call('--compare', '--preset', name)
        self.assertEqual((code, err), (result['exit_code'], ''))
        self.assertIn(f"\nBetter: {result['better'] or 'none'}. ", out)
    return test


def preset_snippet_case(name):
    def test(self):
        for plan in (data('--preset', name), *data('--compare', '--preset', name)['plans'].values()):
            sample = plan['camilladsp']
            self.assertIn('type: Highpass', sample['snippet'])
            self.assertIs(sample['cut_only'], True)
            self.assertLessEqual(sample['max_gain_db'], 0)
            code = [text for text in sample['snippet'].splitlines() if not text.startswith('#')]
            self.assertNotIn('gain', '\n'.join(code))
            self.assertIn(f"      freq: {sample['highpass_hz']}", code)
            if plan['mode'] == '70v':
                self.assertGreaterEqual(sample['highpass_hz'], 60)
    return test


@add_cases('snippet', [(name, preset_snippet_case(name)) for name in EXPECTED])
@add_cases('compare', [(name, preset_compare_case(name)) for name in EXPECTED])
@add_cases('status', [(name, preset_case(name)) for name in EXPECTED])
class Presets(unittest.TestCase):
    def test_the_list_is_complete(self):
        self.assertEqual(tuple(planner.PRESETS), tuple(EXPECTED))

    def test_names_are_kebab_case(self):
        for name in planner.PRESETS:
            self.assertRegex(name, r'\A[a-z0-9]+(-[a-z0-9]+)+\Z')

    def test_all_statuses_occur(self):
        self.assertEqual({status for _, status, _ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_default(self):
        self.assertEqual(call(), call('--preset', LINE))

    def test_list_text(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual([text.split()[0] for text in out.splitlines()], list(EXPECTED))
        self.assertEqual(out.count('(default)'), 1)

    def test_list_json(self):
        result = json.loads(call('--list-presets', '--json')[1])
        self.assertEqual(result['default'], LINE)
        self.assertEqual({name: item['mode'] for name, item in result['presets'].items()},
                         {name: item[0] for name, item in EXPECTED.items()})

    def test_they_are_called_illustrative(self):
        self.assertIn('illustrative', call()[1])
        self.assertIn('illustrative', ' '.join(data()['notes']))


class Physics(unittest.TestCase):
    def test_12_awg_per_km(self):
        self.assertAlmostEqual(planner.cable_ohm(500, 12), 5.21, delta=0.01)    # 500 m there and back

    def test_ohm_per_km_of_every_gauge(self):
        for awg, ohm in {10: 3.277, 12: 5.211, 14: 8.286, 16: 13.17, 18: 20.95, 20: 33.31}.items():
            with self.subTest(awg=awg):
                self.assertAlmostEqual(planner.cable_ohm(500, awg), ohm, delta=0.005)

    def test_gauges(self):
        self.assertEqual(planner.AWGS, (10, 12, 14, 16, 18, 20))

    def test_formula_of_the_cabling_advisor(self):
        for awg in planner.AWGS:
            with self.subTest(awg=awg):
                area = math.pi * (0.127e-3 * 92 ** ((36 - awg) / 39)) ** 2 / 4
                self.assertTrue(math.isclose(planner.cable_ohm(20, awg), 2 * 1.724e-8 * 20 / area, rel_tol=2e-3))

    def test_round_trip(self):
        self.assertAlmostEqual(planner.cable_ohm(50, 14), 2 * 50 * 8.286 / 1000)

    def test_resistance_is_proportional_to_length(self):
        self.assertAlmostEqual(planner.cable_ohm(80, 16), 4 * planner.cable_ohm(20, 16))

    def test_thicker_is_better(self):
        ohms = [planner.cable_ohm(10, awg) for awg in planner.AWGS]
        self.assertEqual(ohms, sorted(ohms))

    def test_loss_of_equal_resistances(self):
        self.assertAlmostEqual(planner.insertion_loss_db(8, 8), 6.0206, places=4)

    def test_loss_without_cable(self):
        self.assertEqual(planner.insertion_loss_db(8, 0), 0)

    def test_loss_known_value(self):
        self.assertAlmostEqual(planner.insertion_loss_db(4, 0.4), 0.8279, places=4)

    def test_line_impedance(self):
        for watts, ohm in {100: 49.9849, 50: 99.9698, 240: 20.8270}.items():
            with self.subTest(watts=watts):
                self.assertAlmostEqual(planner.line_impedance(watts), ohm, places=4)

    def test_agrees_with_the_outdoor_advisor(self):
        for awg in planner.AWGS:
            with self.subTest(awg=awg):
                ours = line('--awg', str(awg))['computed']
                theirs = plan_70v_distributed_line({'tap_watts_list': [15.0] * 6, 'amp_rated_watts': 120.0,
                                                    'cable_length_m': 50.0, 'wire_awg': awg, 'hpf_hz': 60.0})
                for our, their in (('total_tap_w', 'total_tap_watts'), ('load_impedance_ohm', 'line_impedance_ohm'),
                                   ('cable_resistance_ohm', 'loop_resistance_ohm'), ('cable_loss_db', 'level_drop_db'),
                                   ('amp_utilization_pct', 'amp_utilization_pct'),
                                   ('recommended_amp_w', 'recommended_amp_watts')):
                    self.assertAlmostEqual(ours[our], theirs[their], places=5)

    def test_agrees_with_the_cabling_advisor(self):
        for awg in planner.AWGS:
            with self.subTest(awg=awg):
                ours = low('--awg', str(awg))['computed']
                theirs = evaluate_speaker_run({'awg': awg, 'conductor': 'copper', 'length_m': 15.0,
                                               'nominal_impedance_ohm': 8.0, 'amp_damping_factor': 200.0,
                                               'continuous_power_w': 150.0, 'routing': 'exposed',
                                               'jacket_rating': 'none'})
                self.assertAlmostEqual(ours['cable_resistance_ohm'], theirs['round_trip_resistance_ohm'], places=2)
                self.assertAlmostEqual(ours['cable_loss_db'], theirs['loss_db_nominal'], places=2)


class ConstantVoltage(unittest.TestCase):
    def test_total_of_the_taps(self):
        self.assertEqual(line('--speakers', '7', '--tap-w', '7.5')['computed']['total_tap_w'], 52.5)

    def test_line_impedance_of_a_plan(self):
        self.assertAlmostEqual(line()['computed']['load_impedance_ohm'], 70.7 ** 2 / 90, places=6)

    def test_loss_of_a_plan(self):
        self.assertAlmostEqual(line()['computed']['cable_loss_db'],
                               20 * math.log10((70.7 ** 2 / 90 + 0.8286) / (70.7 ** 2 / 90)), places=6)

    def headroom(self, speakers, tap, amp):
        return state(line('--speakers', str(speakers), '--tap-w', str(tap), '--amp-watts', str(amp)), 'tap_headroom')

    def test_exactly_80_percent_passes(self):
        self.assertEqual(self.headroom(8, 10, 100), 'PASS')

    def test_just_above_80_percent_warns(self):
        self.assertEqual(self.headroom(8, 10.001, 100), 'WARN')

    def test_exactly_100_percent_warns(self):
        self.assertEqual(self.headroom(10, 10, 100), 'WARN')

    def test_just_above_100_percent_fails(self):
        self.assertEqual(self.headroom(10, 10.001, 100), 'FAIL')

    def test_rounding_errors_do_not_decide(self):
        for speakers, tap, amp, status in ((3, 0.8, 3, 'PASS'), (3, 1.1, 3.3, 'WARN'), (6, 11.2, 84, 'PASS')):
            with self.subTest(speakers=speakers, tap=tap):
                self.assertEqual(self.headroom(speakers, tap, amp), status)
        self.assertGreater(3 * 1.1, 3.3)        # otherwise this tests nothing

    def test_recommended_amplifier_has_the_reserve(self):
        self.assertEqual(line('--speakers', '8', '--tap-w', '10')['computed']['recommended_amp_w'], 100)

    def test_overload_fails_the_plan(self):
        self.assertEqual(line('--amp-watts', '60')['status'], 'FAIL')

    def test_power_per_speaker(self):
        result = line()['computed']
        share = result['load_impedance_ohm'] / (result['load_impedance_ohm'] + result['cable_resistance_ohm'])
        self.assertAlmostEqual(result['power_per_speaker_w'], 15 * share ** 2, places=4)

    def test_low_z_checks_are_absent(self):
        self.assertEqual([item['name'] for item in line()['checks']],
                         ['tap_headroom', 'transformer_hpf', 'cable_loss', 'limiter', 'play_cap'])


def hpf_case(args, status):
    return lambda self: self.assertEqual(state(line(*args), 'transformer_hpf'), status)


@add_cases('hpf', [(' '.join(args) + ' ' + status, hpf_case(args, status)) for args, status in (
    (('--hpf-hz', '80'), 'PASS'), (('--hpf-hz', '60'), 'PASS'), (('--hpf-hz', '59.9'), 'WARN'),
    (('--hpf-hz', '55'), 'WARN'), (('--hpf-hz', '50'), 'WARN'), (('--hpf-hz', '49.9'), 'FAIL'),
    (('--hpf-hz', '40'), 'FAIL'), (('--hpf-hz', '0'), 'FAIL'), (('--no-hpf',), 'FAIL'))])
class HighPass(unittest.TestCase):
    def test_disabled_fails_the_plan(self):
        for args in (('--no-hpf',), ('--hpf-hz', '0')):
            with self.subTest(args=args):
                result = line(*args)
                self.assertEqual((result['status'], result['inputs']['hpf_hz']), ('FAIL', None))

    def test_reason(self):
        self.assertIn('saturates', call('--no-hpf')[1])

    def test_low_z_does_not_need_one(self):
        result = low('--no-hpf')
        self.assertEqual(result['status'], 'PASS')
        self.assertNotIn('transformer_hpf', [item['name'] for item in result['checks']])

    def test_snippet_of_the_line_is_never_below_60(self):
        for args, freq in ((('--no-hpf',), 60), (('--hpf-hz', '40'), 60), (('--hpf-hz', '55'), 60),
                           (('--hpf-hz', '60'), 60), (('--hpf-hz', '75'), 75)):
            with self.subTest(args=args):
                self.assertEqual(line(*args)['camilladsp']['highpass_hz'], freq)

    def test_snippet_of_low_z_uses_the_given_one(self):
        self.assertEqual(low('--hpf-hz', '45')['camilladsp']['highpass_hz'], 45)

    def test_snippet_of_low_z_without_one_is_optional(self):
        sample = low('--no-hpf')['camilladsp']
        self.assertEqual(sample['highpass_hz'], 40)
        self.assertIn('optional', sample['snippet'])

    def test_snippet_structure(self):
        self.assertEqual([text for text in line()['camilladsp']['snippet'].splitlines() if text[0] != '#'], [
            'filters:', '  zone_highpass:', '    type: Biquad', '    parameters:', '      type: Highpass',
            '      freq: 60.0', '      q: 0.7071', 'pipeline:', '  - type: Filter', '    channels: [0, 1]',
            '    names: [zone_highpass]'])

    def test_no_positive_gain_anywhere(self):
        for text in (call('--all')[1], call('--all', '--compare')[1], call('--all', '--json')[1]):
            self.assertNotRegex(text, r'gain(_db)?"?\s*[:=]\s*\+?(0*[1-9]|0+\.0*[1-9])')

    def test_text_shows_snippet_and_cut_only_note(self):
        out = call()[1]
        for part in ('zone_highpass:', 'Cut-only EQ', 'gain_db <= 0.0'):
            self.assertIn(part, out)


def net_case(ohm, count, wiring, expected):
    def test(self):
        self.assertAlmostEqual(planner.net_impedance(ohm, count, wiring), expected)
        result = low('--speaker-ohm', str(ohm), '--speakers', str(count), '--wiring', wiring)
        self.assertAlmostEqual(result['computed']['load_impedance_ohm'], expected, places=5)
    return test


@add_cases('net', [(f'{count}x{ohm} {wiring}', net_case(ohm, count, wiring, expected))
                   for ohm, count, wiring, expected in (
    (8, 1, 'direct', 8), (4, 1, 'single', 4), (16, 1, 'parallel', 16), (4, 1, 'series', 4), (8, 2, 'parallel', 4),
    (4, 4, 'parallel', 1), (16, 4, 'parallel', 4), (8, 3, 'parallel', 8 / 3), (8, 2, 'series', 16),
    (4, 3, 'series', 12), (8, 2, 'series-parallel', 4), (8, 4, 'series-parallel', 8), (4, 4, 'series-parallel', 4),
    (8, 6, 'series-parallel', 12), (4, 8, 'series-parallel', 8))])
class LowImpedance(unittest.TestCase):
    def load(self, ohm, count, wiring, minimum):
        return state(low('--speaker-ohm', str(ohm), '--speakers', str(count), '--wiring', wiring, '--amp-min-ohm',
                         str(minimum)), 'amp_load')

    def test_equal_to_the_minimum_passes(self):
        self.assertEqual(self.load(8, 2, 'parallel', 4), 'PASS')

    def test_just_below_the_minimum_fails(self):
        self.assertEqual(self.load(8, 2, 'parallel', 4.001), 'FAIL')

    def test_above_the_minimum_passes(self):
        self.assertEqual(self.load(8, 2, 'series', 4), 'PASS')

    def test_rounding_error_at_the_minimum(self):
        self.assertEqual(planner.check_amp_load(4 * (1 - 1e-12), 4)['status'], 'PASS')

    def test_below_the_minimum_fails_the_plan(self):
        self.assertEqual(low('--wiring', 'parallel')['status'], 'FAIL')     # 2 ohm on a 4 ohm amplifier

    def test_series_parallel_repairs_the_overload(self):
        args = ('--preset', 'four-4ohm-parallel-overload')
        self.assertEqual(data(*args)['status'], 'FAIL')
        self.assertEqual(data(*args, '--wiring', 'series-parallel')['status'], 'PASS')

    def test_single_is_direct(self):
        result = low('--speakers', '1', '--wiring', 'single')
        self.assertEqual(result['inputs']['wiring'], 'direct')

    def test_damping_factor(self):
        result = low()['computed']
        self.assertAlmostEqual(result['damping_factor'], 8 / (2 * 15 * 8.286 / 1000), places=4)

    def test_damping_boundary(self):
        self.assertEqual([planner.check_damping(value)['status'] for value in (20.1, 20, 19.9)],
                         ['PASS', 'PASS', 'WARN'])

    def test_damping_alone_only_warns(self):
        result = low('--run-length-m', '25')        # 0.4143 ohm on 8 ohm
        self.assertEqual((result['status'], state(result, 'damping_factor'), state(result, 'cable_loss')),
                         ('WARN', 'WARN', 'PASS'))

    def test_loss_boundaries(self):
        self.assertEqual([planner.check_loss(value)['status'] for value in (0, 0.5, 0.501, 1.0, 1.001)],
                         ['PASS', 'PASS', 'WARN', 'WARN', 'FAIL'])

    def test_thin_cable_fails(self):
        result = data('--preset', 'detached-shop-long-low-z', '--awg', '18')
        self.assertEqual((result['status'], state(result, 'cable_loss')), ('FAIL', 'FAIL'))

    def test_power_per_speaker(self):
        result = low()['computed']
        fraction = 8 / (8 + 0.24858)
        self.assertAlmostEqual(result['delivered_power_pct'], 100 * fraction, places=5)
        self.assertAlmostEqual(result['power_per_speaker_w'], 150 * fraction / 4, places=5)

    def test_power_is_split_equally(self):
        for count in (1, 2, 5):
            with self.subTest(count=count):
                result = low('--wiring', 'series', '--speakers', str(count))['computed']
                self.assertAlmostEqual(result['power_per_speaker_w'] * count,
                                       150 * result['delivered_power_pct'] / 100, places=4)

    def test_line_checks_are_absent(self):
        self.assertEqual([item['name'] for item in low()['checks']],
                         ['amp_load', 'damping_factor', 'cable_loss', 'limiter', 'play_cap'])


class ThinnestGoodCable(unittest.TestCase):
    def test_it_is_good_and_the_next_one_is_not(self):
        for base in (LINE, LOW, 'detached-shop-long-low-z'):
            with self.subTest(preset=base):
                best = data('--preset', base)['computed']['thinnest_good_awg']
                names = [name for name in ('cable_loss', 'damping_factor')
                         if name in [item['name'] for item in data('--preset', base)['checks']]]
                good = data('--preset', base, '--awg', str(best))
                bad = data('--preset', base, '--awg', str(best + 2))
                self.assertEqual({state(good, name) for name in names}, {'PASS'})
                self.assertNotEqual({state(bad, name) for name in names}, {'PASS'})

    def test_none(self):
        self.assertIsNone(low('--run-length-m', '1000')['computed']['thinnest_good_awg'])
        self.assertIn('none of 10 to 20 AWG', call('--preset', LOW, '--run-length-m', '1000')[1])


def bound_case(name, flag, value, status):
    def test(self):
        for result in (line(flag, value), low(flag, value)):
            self.assertEqual((state(result, name), result['status']), (status, status))
    return test


@add_cases('bound', [(f'{name} {value}'.replace('-', 'minus '), bound_case(name, flag, value, status))
                     for name, flag, value, status in (
    ('limiter', '--limiter-dbfs', '-12.0', 'PASS'), ('limiter', '--limiter-dbfs', '-0.1', 'PASS'),
    ('limiter', '--limiter-dbfs', '-6', 'PASS'), ('limiter', '--limiter-dbfs', '-12.01', 'FAIL'),
    ('limiter', '--limiter-dbfs', '-0.09', 'FAIL'), ('limiter', '--limiter-dbfs', '0', 'FAIL'),
    ('limiter', '--limiter-dbfs', '3', 'FAIL'), ('play_cap', '--play-cap-min', '240', 'PASS'),
    ('play_cap', '--play-cap-min', '1', 'PASS'), ('play_cap', '--play-cap-min', '240.1', 'FAIL'),
    ('play_cap', '--play-cap-min', '600', 'FAIL'))])
class Safety(unittest.TestCase):
    def test_json(self):
        safety = line()['safety']
        self.assertEqual((safety['limiter_range_dbfs'], safety['max_play_cap_min']), ([-12.0, -0.1], 240))
        self.assertIn('gain_db <= 0.0', safety['eq'])

    def test_message_does_not_round_onto_the_limit(self):
        self.assertIn('-0.0999999 dBFS is outside', call('--limiter-dbfs', '-0.0999999')[1])
        self.assertIn('49.9999999 Hz is below', call('--hpf-hz', '49.9999999')[1])

    def test_unsafe_limiter_fails_both_sides(self):
        result = data('--compare', '--preset', LOW, '--limiter-dbfs', '0')
        self.assertEqual((result['status'], result['better']), ('FAIL', None))


class Compare(unittest.TestCase):
    def test_text(self):
        code, out, err = call('--compare')
        self.assertEqual((code, err), (0, ''))
        for part in ('Mode: compare', 'Cable insertion loss', 'Amplifier load check', 'Checks of 70v:',
                     'Checks of low-z:', 'Better: 70v.'):
            self.assertIn(part, out)
        self.assertEqual(out.splitlines()[-1], 'Status: PASS')

    def test_table_figures(self):
        out = call('--compare')[1]
        self.assertRegex(out, r'Cable insertion loss +0\.129 dB +4\.198 dB\n')
        self.assertRegex(out, r'Amplifier load check +PASS +FAIL\n')

    def test_same_inputs_on_both_sides(self):
        plans = data('--compare', '--speakers', '4', '--awg', '12', '--run-length-m', '20')['plans']
        for name, value in {'speakers': 4, 'awg': 12, 'run_length_m': 20, 'amp_watts': 120}.items():
            self.assertEqual({plan['inputs'][name] for plan in plans.values()}, {value})
        self.assertEqual(*(plan['computed']['cable_resistance_ohm'] for plan in plans.values()))

    def test_sides_are_those_of_the_single_modes(self):
        plans = data('--compare', '--preset', LOW)['plans']
        for mode, plan in plans.items():
            single = low('--mode', mode)
            self.assertEqual({key: single[key] for key in plan}, plan)

    def test_low_z_can_win(self):
        result = data('--compare', '--preset', 'workshop-70v-overloaded-taps')
        self.assertEqual((result['better'], result['status']), ('low-z', 'PASS'))

    def test_lower_loss_wins_with_equal_status(self):
        result = data('--compare', '--preset', LOW)
        self.assertEqual({plan['status'] for plan in result['plans'].values()}, {'PASS'})
        self.assertEqual(result['better'], '70v')
        self.assertIn('loses less', result['reason'])

    def test_neither(self):
        result = data('--compare', '--preset', LOW, '--no-hpf', '--wiring', 'parallel')
        self.assertEqual((result['better'], result['status']), (None, 'FAIL'))
        self.assertIn('Better: none.', call('--compare', '--preset', LOW, '--no-hpf', '--wiring', 'parallel')[1])

    def test_mode_changes_nothing(self):
        result = data('--compare', '--mode', 'low-z')
        self.assertEqual(result['plans'], data('--compare')['plans'])
        self.assertIn('--mode changes nothing', ' '.join(result['notes']))

    def test_odd_series_parallel_is_refused(self):
        code, out, err = call('--compare', '--preset', LOW, '--speakers', '5')
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ERROR)


class All(unittest.TestCase):
    def test_text(self):
        done = run('--all')
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(re.findall(r'^Preset: (\S+)', done.stdout, re.M), list(EXPECTED))
        self.assertEqual(re.findall(r'^Status: (\w+)', done.stdout, re.M),
                         [item[1] for item in EXPECTED.values()] + ['FAIL'])

    def test_json(self):
        result = data('--all')
        self.assertEqual({item['preset']: item['status'] for item in result['presets']},
                         {name: item[1] for name, item in EXPECTED.items()})

    def test_entries_are_those_of_the_presets(self):
        for item in data('--all')['presets']:
            self.assertEqual(item, data('--preset', item['preset']))

    def test_compare(self):
        self.assertEqual({item['mode'] for item in data('--all', '--compare')['presets']}, {'compare'})

    def test_overrides_apply_to_each(self):
        self.assertEqual({item['inputs']['awg'] for item in data('--all', '--awg', '10')['presets']}, {10})

    def test_refusal_names_the_preset(self):
        code, out, err = call('--all', '--speakers', '3')
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ERROR)
        self.assertIn('(preset series-parallel-4x8ohm)', err)


class Options(unittest.TestCase):
    def test_every_override_reaches_the_inputs(self):
        for mode, name, text, value in (
                ('70v', 'speakers', '5', 5), ('70v', 'tap_w', '7.5', 7.5), ('70v', 'amp_watts', '250', 250),
                ('70v', 'run_length_m', '12.5', 12.5), ('70v', 'awg', '18', 18), ('70v', 'hpf_hz', '70', 70),
                ('low-z', 'speaker_ohm', '16', 16), ('low-z', 'wiring', 'series', 'series'),
                ('low-z', 'amp_min_ohm', '2', 2), ('low-z', 'limiter_dbfs', '-3', -3),
                ('low-z', 'play_cap_min', '30', 30)):
            with self.subTest(name=name):
                result = data('--mode', mode, planner.option(name), text)
                self.assertEqual(result['inputs'][name], value)
                self.assertEqual(result['overrides'][name], value)

    def test_mode_switches_a_preset(self):
        self.assertEqual(line('--mode', 'low-z')['mode'], 'low-z')
        self.assertEqual(low('--mode', '70v')['mode'], '70v')

    def test_unused_options_are_noted(self):
        self.assertIn('Not used in the mode low-z: --tap-w.', low('--tap-w', '5')['notes'])
        self.assertIn('Not used in the mode 70v: --wiring.', line('--wiring', 'series')['notes'])

    def test_changed_options_are_shown(self):
        self.assertIn('Changed by options: --awg\n', call('--awg', '12')[1])

    def test_json_and_format_json_are_the_same(self):
        self.assertEqual(call('--json'), call('--format', 'json'))
        self.assertEqual(call('--json'), call('--format', 'json', '--json'))

    def test_format_text_is_the_default(self):
        self.assertEqual(call(), call('--format', 'text'))

    def test_json_keys(self):
        self.assertEqual(set(line()), {
            'schema_version', 'applied', 'preset', 'description', 'overrides', 'mode', 'status', 'exit_code', 'inputs',
            'computed', 'checks', 'safety', 'camilladsp', 'notes'})
        self.assertIs(line()['applied'], False)

    def test_status_is_the_worst_check(self):
        for args in ((), ('--hpf-hz', '55'), ('--hpf-hz', '55', '--amp-watts', '50')):
            result = line(*args)
            self.assertEqual(result['status'], planner.worst(item['status'] for item in result['checks']))

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for part in ('PASS up to 0.5 dB, WARN up to 1.0 dB', 'WARN below 20', 'N has to be even', '--compare',
                     'Exit status'):
            self.assertIn(part, out)

    def test_extreme_values_stay_finite(self):
        smallest = ('--speakers', '1', '--tap-w', '0.1', '--amp-watts', '1', '--run-length-m', '0.1', '--awg', '10')
        largest = ('--speakers', '100', '--tap-w', '1000', '--amp-watts', '20000', '--run-length-m', '2000', '--awg',
                   '20')
        for args in (smallest, largest):
            data('--compare', *args)


INVALID = {
    'unknown preset': ('--preset', 'nope'), 'unknown flag': ('--nope',), 'abbreviated flag': ('--speak', '4'),
    'positional': ('extra',), 'mode': ('--mode', '100v'), 'wiring': ('--wiring', 'star'),
    'format': ('--format', 'xml'), 'missing value': ('--awg',), 'awg 13': ('--awg', '13'), 'awg 22': ('--awg', '22'),
    'awg text': ('--awg', 'thick'), 'awg fraction': ('--awg', '12.5'), 'speakers 0': ('--speakers', '0'),
    'speakers negative': ('--speakers', '-2'), 'speakers fraction': ('--speakers', '2.5'),
    'speakers too many': ('--speakers', '101'), 'speakers nan': ('--speakers', 'nan'), 'tap 0': ('--tap-w', '0'),
    'tap negative': ('--tap-w', '-5'), 'tap nan': ('--tap-w', 'nan'), 'tap inf': ('--tap-w', 'inf'),
    'amp 0': ('--amp-watts', '0'), 'amp negative': ('--amp-watts', '-1'), 'amp overflow': ('--amp-watts', '1e999'),
    'length 0': ('--run-length-m', '0'), 'length negative': ('--run-length-m', '-10'),
    'length inf': ('--run-length-m', 'inf'), 'length underscore': ('--run-length-m', '1_0'),
    'hpf negative': ('--hpf-hz', '-60'), 'hpf nan': ('--hpf-hz', 'nan'), 'hpf too high': ('--hpf-hz', '5000'),
    'hpf twice': ('--hpf-hz', '60', '--no-hpf'), 'ohm 6': ('--speaker-ohm', '6'), 'ohm 0': ('--speaker-ohm', '0'),
    'min ohm 0': ('--amp-min-ohm', '0'), 'min ohm nan': ('--amp-min-ohm', 'nan'),
    'limiter nan': ('--limiter-dbfs', 'nan'), 'limiter minus inf': ('--limiter-dbfs=-inf',),
    'limiter text': ('--limiter-dbfs', 'off'), 'cap 0': ('--play-cap-min', '0'),
    'cap negative': ('--play-cap-min', '-1'), 'cap inf': ('--play-cap-min', 'inf'), 'empty value': ('--tap-w', ''),
    'line break in value': ('--tap-w', 'a\nb'), 'line break in flag': ('--a\nb',),
    'odd series-parallel': ('--mode', 'low-z', '--wiring', 'series-parallel', '--speakers', '3'),
    'one speaker series-parallel': ('--mode', 'low-z', '--wiring', 'series-parallel', '--speakers', '1'),
    'direct with two': ('--mode', 'low-z', '--wiring', 'direct', '--speakers', '2'),
    'json and text': ('--json', '--format', 'text'), 'all and preset': ('--all', '--preset', LINE),
    'list and all': ('--list-presets', '--all'), 'list and override': ('--list-presets', '--awg', '12')}


def invalid_case(args):
    def test(self):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ERROR)
    return test


@add_cases('invalid', [(name, invalid_case(args)) for name, args in INVALID.items()])
class Invalid(unittest.TestCase):
    def test_in_a_process(self):
        for args in (('--awg', '13'), ('--nope',), INVALID['odd series-parallel'], ('--json', '--tap-w', 'nan')):
            with self.subTest(args=args):
                done = run(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ERROR)

    def test_series_parallel_is_explained(self):
        self.assertIn('even number', call(*INVALID['odd series-parallel'])[2])


class Process(unittest.TestCase):
    def closed_pipe(self, *args):
        """The exit status and stderr with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = run(*args, stdout=writer)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_closed_pipe_keeps_the_status(self):
        for args, code in (((), 0), (('--no-hpf',), 1), (('--all',), 1), (('--compare', '--json'), 0),
                           (('--list-presets',), 0), (('--help',), 0)):
            with self.subTest(args=args):
                self.assertEqual(self.closed_pipe(*args), (code, ''))

    def test_reader_that_stops_after_a_line(self):
        with subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            self.assertEqual(process.stdout.readline(), b'{\n')
            process.stdout.close()
            self.assertEqual(process.stderr.read(), b'')
            self.assertEqual(process.wait(60), 1)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_output_that_cannot_be_written(self):
        with open('/dev/full', 'w', encoding='ascii') as full:
            done = run(stdout=full)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, ERROR)

    def test_other_directory_and_nothing_written(self):
        with tempfile.TemporaryDirectory() as folder:
            for args in ((), ('--compare',), ('--json',), ('--list-presets',)):
                with self.subTest(args=args):
                    done = run(*args, cwd=folder)
                    self.assertEqual((done.returncode, done.stderr), (0, ''))
                    self.assertEqual(done.stdout, call(*args)[1])
            self.assertEqual(os.listdir(folder), [])

    def test_the_folder_of_the_script_is_unchanged(self):
        def listing():
            return sorted((str(path), path.stat().st_mtime_ns) for path in SCRIPT.parent.rglob('*'))
        before = listing()
        run('--all')
        self.assertEqual(listing(), before)


class Source(unittest.TestCase):
    def test_imports(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names.update(item.name for item in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'argparse', 'json', 'math', 'os', 'pathlib', 're', 'sys',
                                 'garage_audio.cabling_advisor', 'garage_audio.outdoor_zone_advisor'})

    def test_opens_only_the_null_device(self):
        calls = [ast.unparse(node) for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8')))
                 if isinstance(node, ast.Call) and re.search(r'open|write|unlink|mkdir|remove', ast.unparse(node.func))]
        self.assertEqual(calls, ['os.open(os.devnull, os.O_WRONLY)'])

    def test_no_values_of_a_host(self):
        for path in (SCRIPT, Path(__file__)):
            with self.subTest(path=path.name):
                text = path.read_text(encoding='utf-8')
                self.assertNotRegex(text, r'/(home|Users|root)/' r'\w')
                self.assertNotRegex(text, r'\b\d{1,3}(\.\d{1,3}){3}\b')
                self.assertNotRegex(text, r'\w\.(local|lan)\b')
                self.assertNotIn(str(ROOT), text)
                self.assertTrue(text.isascii())


if __name__ == '__main__':
    unittest.main()
