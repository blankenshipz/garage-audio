"""Tests of design_biamp_system.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/biamp/test_biamp_example.py -v
"""
from concurrent.futures import ThreadPoolExecutor
import copy
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'design_biamp_system.py'

spec = importlib.util.spec_from_file_location('design_biamp_system', SCRIPT)
biamp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(biamp)      # also puts the root of the repository on sys.path

DEFAULTS = {**{name: item[0] for name, item in biamp.NUMBERS.items()}, 'slope': 'LR4',
            'cap_type': 'polypropylene_film'}


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


def run_all(commands):
    """[(arguments, result)] in the same order; a few at a time, because there are many."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(zip(commands, pool.map(lambda arguments: run(*arguments), commands)))


def evaluate(**changes):
    return biamp.evaluate({**DEFAULTS, **changes})


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


class CommandLine(unittest.TestCase):
    def assert_clean(self, result, status):
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stdout + result.stderr)

    def test_the_default_design_passes(self):
        result = run()
        self.assert_clean(result, 0)
        self.assertEqual(result.stderr, '')
        self.assertEqual(result.stdout.splitlines()[-1], 'Verdict: PASS')
        for text in ('Crossover         2000 Hz, LR4, 24 dB per octave', 'Tweeter floor     1800 Hz', 'Trims  ',
                     ' uF, ', 'Voltage rating', 'dBFS, set by the', 'EXAMPLE VALUES', 'Read-only', 'never replaces'):
            self.assertIn(text, result.stdout)
        self.assertNotIn('FAILED', result.stdout)
        self.assertNotIn('RAISED', result.stdout)

    def test_the_default_design_as_json(self):
        result = run('--json')
        self.assert_clean(result, 0)
        report = strict_json(result.stdout)
        self.assertIs(report['safe'], True)
        self.assertIs(report['applied'], False)
        self.assertEqual(report['violations'], [])
        self.assertEqual(set(report['plans']), {'crossover', 'capacitor', 'limiters'})
        self.assertTrue(report['audits']['crossover']['safe'])
        self.assertTrue(report['audits']['capacitor']['ok'])
        self.assertIn(report['audits']['capacitor']['recomputed_verdict'], ('suitable', 'improve'))
        for name in ('tweeter', 'woofer'):
            self.assertTrue(report['audits']['limiters'][name]['ok'] and report['audits']['limiters'][name]['safe'])

    def test_it_runs_from_another_directory_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run(cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assert_clean(result, 0)
        self.assertEqual(result.stdout, run().stdout)

    def test_below_800_hz_is_rejected_and_not_raised(self):
        for value in (500, 799.9, 1e-300):
            with self.subTest(value=value):
                result = run('--crossover-hz', value)
                self.assert_clean(result, 1)
                self.assertEqual(result.stdout.splitlines()[-1], 'Verdict: FAIL')
                self.assertIn('800 Hz floor', result.stderr)
                self.assertNotIn('RAISED', result.stdout)

    def test_a_rejection_is_json_too(self):
        result = run('--crossover-hz', 500, '--json')
        self.assert_clean(result, 1)
        report = strict_json(result.stdout)
        self.assertIs(report['safe'], False)
        self.assertIsNone(report['plans'])
        self.assertIn('800 Hz', report['violations'][0])

    def test_unusable_numbers(self):
        # With =, so that argparse does not take -inf for an option.
        commands = [[f'{biamp.option(name)}={value}'] for name in biamp.NUMBERS
                    for value in ('nan', 'inf', '-inf', '1e999', '-5', 'x', '')]
        for arguments, result in run_all(commands):
            with self.subTest(arguments=arguments):
                self.assert_clean(result, 2)
                self.assertEqual(result.stdout, '')
                self.assertIn(arguments[0].split('=')[0], result.stderr)

    def test_zero_where_a_positive_value_is_needed(self):
        commands = [[biamp.option(name), 0] for name in biamp.NUMBERS if name != 'amp_gain_db']    # 0 dB is allowed
        for arguments, result in run_all(commands):
            with self.subTest(arguments=arguments):
                self.assert_clean(result, 2)

    def test_wrong_options(self):
        commands = [['--slope', 'LR3'], ['--slope', 'BW1'], ['--cap-type', 'paper'], ['--crossover', 2000],
                    ['--crossover-hz'], ['--crossover-hz', '-inf'], ['--crossover-hz', 8001], ['extra']]
        for arguments, result in run_all(commands):
            with self.subTest(arguments=arguments):
                self.assert_clean(result, 2)

    def test_unsafe_designs_exit_with_1(self):
        for arguments, reason in ((['--cap-type', 'polarized_electrolytic'], 'polarized'),
                                  (['--amp-gain-db', 40], 'too much gain'),
                                  (['--amp-gain-db', 0], 'cannot reach its limit'),
                                  (['--tweeter-fs-hz', 5000], 'no design is possible')):
            with self.subTest(arguments=arguments):
                result = run(*arguments)
                self.assert_clean(result, 1)
                self.assertIn(reason, result.stderr)
                self.assertEqual(result.stdout.splitlines()[-1], 'Verdict: FAIL')

    def test_a_raised_corner_is_shown(self):
        result = run('--crossover-hz', 1500)
        self.assert_clean(result, 0)
        self.assertIn('RAISED            Tweeter high-pass raised from the requested 1500 Hz to the protection floor '
                      'of 1800 Hz.', result.stdout)
        self.assertIn('Requested         1500 Hz', result.stdout)
        self.assertIn('Crossover         1800 Hz', result.stdout)

    def test_only_missing_values_are_called_examples(self):
        report = strict_json(run('--tweeter-fs-hz', 700, '--json').stdout)
        self.assertNotIn('tweeter_fs_hz', report['example_values_used'])
        self.assertIn('amp_gain_db', report['example_values_used'])
        everything = [text for name, item in biamp.NUMBERS.items() for text in (biamp.option(name), item[0])]
        self.assertNotIn('EXAMPLE VALUES', run(*everything).stdout)

    def test_help(self):
        result = run('--help')
        self.assert_clean(result, 0)
        for name in ('crossover-hz', 'tweeter-impedance-ohm', 'tweeter-fs-hz', 'woofer-sensitivity-db',
                     'tweeter-sensitivity-db', 'amp-watts', 'json'):
            self.assertIn('--' + name, result.stdout)


class Design(unittest.TestCase):
    def test_the_floor_follows_the_resonance(self):
        for fs, requested, expected in ((300, 800, 800), (400, 800, 800), (500, 900, 1000), (900, 2000, 2000),
                                        (1200, 2000, 2400)):
            with self.subTest(fs=fs):
                report = evaluate(tweeter_fs_hz=fs, crossover_hz=requested)
                plan = report['plans']['crossover']
                self.assertTrue(report['safe'], report['violations'])
                self.assertEqual(plan['crossovers']['tweeter_hz'], expected)
                self.assertEqual(plan['safety_checks']['tweeter_hpf_floor_hz'], max(800, 2 * fs))
                self.assertEqual(bool(plan['safety_enforced']), requested < expected)

    def test_all_plans_use_the_chosen_corner(self):
        plans = evaluate(crossover_hz=1500)['plans']        # raised to 1800 Hz
        self.assertEqual(plans['crossover']['crossovers']['tweeter_hz'], 1800)
        self.assertEqual(plans['capacitor']['dsp_crossover_hz'], 1800)
        self.assertEqual(plans['limiters']['tweeter']['parameters']['tweeter_hpf_hz'], 1800)

    def test_trims_only_cut(self):
        for woofer in (80, 86, 95, 110):
            for tweeter in (80, 90, 95, 107):
                with self.subTest(woofer=woofer, tweeter=tweeter):
                    report = evaluate(woofer_sensitivity_db=woofer, tweeter_sensitivity_db=tweeter)
                    trims = report['plans']['crossover']['trims_db']
                    self.assertTrue(report['safe'], report['violations'])
                    self.assertEqual(trims, {'main': min(0, tweeter - woofer), 'tweeter': min(0, woofer - tweeter)})
                    self.assertLessEqual(max(trims.values()), 0)

    def test_the_capacitor(self):
        capacitor = evaluate()['plans']['capacitor']
        self.assertEqual((capacitor['standard_cap_uf'], capacitor['recommended_cap_voltage_v']), (20, 63))
        self.assertAlmostEqual(capacitor['c_exact_uf'], 1e6 / (2 * math.pi * 8 * 1000), places=4)
        for impedance in (2, 4, 6, 8, 16, 32):
            for corner in (1800, 2500, 8000):
                for watts in (1, 50, 1000):
                    with self.subTest(impedance=impedance, corner=corner, watts=watts):
                        capacitor = evaluate(tweeter_impedance_ohm=impedance, crossover_hz=corner,
                                             amp_watts=watts)['plans']['capacitor']
                        self.assertGreater(capacitor['standard_cap_uf'], 0)
                        self.assertLess(capacitor['actual_corner_hz'], corner)
                        self.assertGreaterEqual(capacitor['recommended_cap_voltage_v'], capacitor['min_cap_voltage_v'])

    def test_the_limiters_are_within_the_range_of_the_worker(self):
        seen = set()
        for gain in (0, 10, 20, 26, 29, 32, 60):
            for watts in (5, 50, 500):
                with self.subTest(gain=gain, watts=watts):
                    report = evaluate(amp_gain_db=gain, amp_watts=watts)
                    limits = [plan['limiter']['clip_limit'] for plan in report['plans']['limiters'].values()]
                    self.assertEqual(report['safe'], all(-12 <= limit <= -0.1 for limit in limits))
                    seen.add(report['safe'])
        self.assertEqual(seen, {True, False})

    def test_every_slope_of_the_advisor(self):
        for slope in ('LR2', 'LR4', 'LR8', 'BW2', 'BW4'):
            with self.subTest(slope=slope):
                report = evaluate(slope=slope)
                self.assertTrue(report['safe'], report['violations'])
                self.assertEqual(report['plans']['crossover']['slope'], slope)

    def test_an_impossible_design_has_no_plans(self):
        report = evaluate(tweeter_fs_hz=1600)       # needs 3200 Hz, but the woofer ends at 3000 Hz
        self.assertFalse(report['safe'])
        self.assertIsNone(report['plans'])
        self.assertTrue(evaluate(tweeter_fs_hz=1600, woofer_f_high_hz=4000)['safe'])


class Tampering(unittest.TestCase):
    """A plan that somebody changed must fail, also where the audit of the module alone would pass it."""

    @classmethod
    def setUpClass(cls):
        cls.plans = evaluate()['plans']

    def violations(self, change=None):
        plans = copy.deepcopy(self.plans)
        if change:
            change(plans)
        return biamp.safety_violations(plans, biamp.audit_plans(plans), DEFAULTS['tweeter_fs_hz'])

    def assert_caught(self, text, change):
        self.assertIn(text, ' '.join(self.violations(change)))

    def test_the_untouched_plans_pass(self):
        self.assertEqual(self.violations(), [])

    def test_a_lower_high_pass(self):
        def change(plans):
            plans['crossover']['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = 500
        self.assert_caught('crossover audit', change)

    def test_a_missing_high_pass(self):
        self.assert_caught('no high-pass filter',
                           lambda plans: plans['crossover']['bands']['tweeter'].remove('tweeter_highpass'))

    def test_a_boost(self):
        self.assert_caught('tweeter trim is above 0 dB',
                           lambda plans: plans['crossover']['trims_db'].update(tweeter=3))

    def test_another_topology_does_not_hide_the_tweeter(self):
        self.assert_caught('topology', lambda plans: plans['crossover'].update(topology='2.0'))

    def test_a_forged_resonance_does_not_lower_the_floor(self):
        def change(plans):
            plans['crossover']['drivers']['tweeter']['fs_hz'] = 400
            plans['crossover']['crossovers']['tweeter_hz'] = 1000
        self.assert_caught('not from 1800 to 8000 Hz', change)

    def test_a_changed_capacitor(self):
        self.assert_caught('capacitor audit', lambda plans: plans['capacitor'].update(standard_cap_uf=200.0))

    def test_an_honest_but_refused_capacitor(self):
        refused = biamp.size_tweeter_protection_cap({'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 500})
        audit = biamp.audit_passive_network({'inputs': refused['inputs'], 'result': refused})
        self.assertTrue(audit['ok'])        # genuine, but not safe
        self.assert_caught('capacitor: The tweeter crossover is at 500 Hz',
                           lambda plans: plans.update(capacitor=refused))

    def test_a_capacitor_for_another_crossover(self):
        other = evaluate(crossover_hz=3000)['plans']['capacitor']
        self.assertEqual(self.violations(lambda plans: plans.update(capacitor=other)),
                         ['capacitor: made for another crossover'])

    def test_a_higher_or_disabled_limiter(self):
        for name in ('tweeter', 'woofer'):
            for change in ({'clip_limit': -0.5}, {'enabled': False}, {'clip_limit': math.nan}, {'clip_limit': None}):
                with self.subTest(name=name, change=change):
                    self.assert_caught(f'{name} limiter audit',
                                       lambda plans: plans['limiters'][name]['limiter'].update(change))

    def test_swapped_limiters(self):
        def change(plans):
            limiters = plans['limiters']
            limiters['tweeter'], limiters['woofer'] = limiters['woofer'], limiters['tweeter']
        self.assert_caught('tweeter limiter: made for another type of driver', change)

    def test_a_limiter_for_another_crossover(self):
        other = evaluate(crossover_hz=3000)['plans']['limiters']['tweeter']
        self.assertEqual(self.violations(lambda plans: plans['limiters'].update(tweeter=other)),
                         ['tweeter limiter: made for another crossover'])

    def test_unreadable_plans_fail_and_do_not_raise(self):
        for plans in (None, {}, [], {'crossover': None, 'capacitor': 3, 'limiters': []},
                      {'crossover': [], 'capacitor': {'violations': 'x'}, 'limiters': {'tweeter': 'x'}}):
            with self.subTest(plans=plans):
                self.assertTrue(biamp.safety_violations(plans, biamp.audit_plans(plans), 900))


if __name__ == '__main__':
    unittest.main()
