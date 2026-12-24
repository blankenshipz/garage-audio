#!/usr/bin/env python3
"""Tests of plan_speaker_wiring.py. Offline and standard library only; nothing is played or written.

  python3 -m unittest examples/cabling-crossover/test_speaker_wiring.py -v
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
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT, SCRIPT = HERE.parents[1], HERE / 'plan_speaker_wiring.py'
SPEC = importlib.util.spec_from_file_location('plan_speaker_wiring', SCRIPT)
planner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(planner)
from garage_audio import cabling_advisor, passive_crossover_advisor  # noqa: E402  (the script made it importable)

SHORT, LONG, THIN, DIY = ('short-14awg-8ohm', 'long-12awg-4ohm-sub', 'thin-18awg-loss-fail',
                          'diy-2way-garage-monitor')
EXPECTED = {SHORT: ('PASS', 0), LONG: ('WARN', 0), THIN: ('FAIL', 1), DIY: ('PASS', 0)}
KEYS = {'schema_version', 'preset', 'description', 'applied', 'status', 'exit_code', 'overrides', 'notes', 'cabling',
        'crossover', 'audits'}

# The values of the presets are written out here, so that a change of a preset is noticed.
RUNS = {
    SHORT: {'awg': 14, 'conductor': 'copper', 'length_m': 6, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6,
            'amp_damping_factor': 200, 'continuous_power_w': 100, 'routing': 'exposed', 'jacket_rating': 'none'},
    LONG: {'awg': 12, 'conductor': 'copper', 'length_m': 20, 'nominal_impedance_ohm': 4, 'min_impedance_ohm': 3.2,
           'amp_damping_factor': 200, 'continuous_power_w': 300, 'routing': 'conduit', 'jacket_rating': 'cl2'},
    THIN: {'awg': 18, 'conductor': 'copper', 'length_m': 25, 'nominal_impedance_ohm': 4, 'min_impedance_ohm': 3.2,
           'amp_damping_factor': 200, 'continuous_power_w': 150, 'routing': 'exposed', 'jacket_rating': 'none'},
    DIY: {'awg': 14, 'conductor': 'copper', 'length_m': 8, 'nominal_impedance_ohm': 8, 'min_impedance_ohm': 5.6,
          'amp_damping_factor': 200, 'continuous_power_w': 80, 'routing': 'exposed', 'jacket_rating': 'none'}}
NETWORK = {'crossover_hz': 2800, 'topology': 'lr2_12db', 'woofer_impedance_ohm': 8, 'tweeter_impedance_ohm': 8,
           'tweeter_attenuation_db': -3, 'woofer_re_ohm': 6.2, 'woofer_le_mh': 0.5, 'inductor_dcr_ohm': 0.3,
           'amp_rated_w': 80}


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def strict(text):
    """JSON without NaN and Infinity."""
    def refuse(name):
        raise ValueError(name)
    return json.loads(text, parse_constant=refuse)


def cli(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *arguments], cwd=cwd, capture_output=True, text=True,
                          timeout=60)


class Base(unittest.TestCase):
    maxDiff = None

    def report(self, *arguments, code=0):
        got, out, err = call(*arguments, '--json')
        self.assertEqual((got, err), (code, ''))
        return strict(out)

    def refused(self, *arguments, says=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertNotIn('Traceback', err)
        self.assertNotIn('usage', err)
        self.assertNotIn('payload', err)
        self.assertIn(says, err)


class PresetTests(Base):
    def check(self, preset):
        status, code = EXPECTED[preset]
        got, out, err = call('--preset', preset)
        self.assertEqual((got, err), (code, ''))
        self.assertEqual(out.splitlines()[-1], f'Result: {status}')
        report = self.report('--preset', preset, code=code)
        self.assertEqual((report['preset'], report['status'], report['exit_code']), (preset, status, code))
        return report

    def test_short_passes(self):
        report = self.check(SHORT)
        self.assertEqual(report['cabling']['flags'], [])
        self.assertIsNone(report['crossover'])

    def test_long_sub_warns(self):
        report = self.check(LONG)
        self.assertEqual(report['cabling']['flags'], ['undersized_gauge'])
        self.assertEqual(report['cabling']['recommended_copper_awg'], 10)

    def test_thin_fails(self):
        report = self.check(THIN)
        self.assertEqual(report['cabling']['flags'], ['undersized_gauge', 'excessive_loss'])
        self.assertLess(report['cabling']['damping_factor_speaker'], 10)

    def test_diy_passes(self):
        report = self.check(DIY)
        self.assertEqual(report['crossover']['status'], 'pass')
        self.assertIsNotNone(report['crossover']['l_pad'])
        self.assertIsNotNone(report['crossover']['zobel'])

    def test_presets_cover_every_status(self):
        self.assertEqual(set(planner.PRESETS), set(EXPECTED))
        self.assertEqual({status for status, _ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_default_is_the_short_run(self):
        self.assertEqual(call(), call('--preset', SHORT))

    def test_list(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(planner.PRESETS))
        self.assertEqual(out.count('(default)'), 1)

    def test_list_as_json(self):
        listing = strict(call('--list-presets', '--json')[1])
        self.assertEqual((listing['default'], set(listing['presets'])), (SHORT, set(EXPECTED)))

    def test_docstring_names_the_status_of_each_preset(self):
        for preset, (status, _) in EXPECTED.items():
            self.assertRegex(planner.__doc__, rf'\* {preset}(?: \(default\))?: {status}\.')


class AdvisorTests(Base):
    """The report has exactly what the advisors say."""

    def test_cabling_of_every_preset(self):
        for preset, inputs in RUNS.items():
            with self.subTest(preset):
                report = self.report('--preset', preset, code=EXPECTED[preset][1])
                self.assertEqual(report['cabling'], cabling_advisor.evaluate_speaker_run(inputs))

    def test_crossover_of_the_diy_preset(self):
        self.assertEqual(self.report('--preset', DIY)['crossover'],
                         passive_crossover_advisor.design_passive_network(NETWORK))

    def test_audits_are_those_of_the_advisors(self):
        report = self.report('--preset', DIY)
        self.assertEqual(report['audits'], {
            'cabling': cabling_advisor.audit_cabling_plan({'inputs': RUNS[DIY], 'result': report['cabling']}),
            'crossover': passive_crossover_advisor.audit_passive_network(
                {'inputs': NETWORK, 'result': report['crossover']})})

    def test_every_cable_option_reaches_the_advisor(self):
        report = self.report('--awg', 16, '--conductor', 'cca', '--length-m', 3, '--impedance', 6, '--min-impedance',
                             5, '--amp-damping-factor', 50, '--power-w', 40, '--routing', 'in_wall', '--jacket', 'cl3')
        self.assertEqual(report['cabling'], cabling_advisor.evaluate_speaker_run({
            'awg': 16, 'conductor': 'cca', 'length_m': 3, 'nominal_impedance_ohm': 6, 'min_impedance_ohm': 5,
            'amp_damping_factor': 50, 'continuous_power_w': 40, 'routing': 'in_wall', 'jacket_rating': 'cl3'}))

    def test_every_crossover_option_reaches_the_advisor(self):
        report = self.report('--crossover-hz', 3100, '--topology', 'bw2_12db', '--woofer-impedance', 4,
                             '--tweeter-impedance', 6, '--lpad-db', 2.5, '--woofer-re', 3.3, '--woofer-le-mh', 0.4,
                             '--inductor-dcr', 0.1)
        self.assertEqual(report['crossover'], passive_crossover_advisor.design_passive_network({
            'crossover_hz': 3100, 'topology': 'bw2_12db', 'woofer_impedance_ohm': 4, 'tweeter_impedance_ohm': 6,
            'attenuation_db': 2.5, 'woofer_re_ohm': 3.3, 'woofer_le_mh': 0.4, 'inductor_dcr_ohm': 0.1,
            'amp_rated_w': 100}))

    def test_known_resistance(self):
        # 2 * 1.724e-8 ohm m * 6 m / 2.0809 mm^2
        self.assertAlmostEqual(self.report()['cabling']['round_trip_resistance_ohm'], 0.09942, places=4)

    def test_known_filter_values(self):
        # Linkwitz-Riley at 8 ohm and 2800 Hz: L = R / (pi f), C = 1 / (4 pi f R)
        low_pass = self.report('--preset', DIY)['crossover']['woofer_low_pass']
        self.assertAlmostEqual(low_pass['inductor_mh'], 0.90946, places=4)
        self.assertAlmostEqual(low_pass['capacitor_uf'], 3.55257, places=4)


class OverrideTests(Base):
    def test_thicker_wire_rescues_the_long_run(self):
        self.assertEqual(self.report('--preset', LONG, '--awg', 10)['status'], 'PASS')

    def test_cca_warns(self):
        report = self.report('--conductor', 'cca')
        self.assertEqual((report['status'], report['cabling']['flags']), ('WARN', ['cca_conductor']))

    def test_unrated_cable_in_a_wall_warns(self):
        self.assertEqual(self.report('--routing', 'in_wall')['cabling']['flags'], ['unrated_concealed_cable'])

    def test_rated_cable_in_a_wall_passes(self):
        self.assertEqual(self.report('--routing', 'in_wall', '--jacket', 'cl2')['status'], 'PASS')

    def test_feet_replace_the_metres_of_the_preset(self):
        run = self.report('--length-ft', 40)['cabling']
        self.assertIsNone(run['inputs']['length_m'])
        self.assertAlmostEqual(run['length_m'], 12.192)

    def test_impedance_scales_the_minimum_with_a_note(self):
        report = self.report('--impedance', 4)
        self.assertEqual(report['cabling']['inputs']['min_impedance_ohm'], 3)
        self.assertEqual(len(report['notes']), 1)
        self.assertIn('Note: The minimum impedance', call('--impedance', 4)[1])

    def test_stated_minimum_is_kept(self):
        report = self.report('--impedance', 4, '--min-impedance', 3.5)
        self.assertEqual((report['cabling']['inputs']['min_impedance_ohm'], report['notes']), (3.5, []))

    def test_overrides_are_reported(self):
        self.assertEqual(self.report('--awg', 12)['overrides'], {'awg': 12})


class CrossoverTests(Base):
    def test_flag_alone_uses_the_defaults(self):
        given = self.report('--crossover')['crossover']['inputs']
        self.assertEqual((given['crossover_hz'], given['topology'], given['woofer_impedance_ohm'],
                          given['tweeter_impedance_ohm'], given['amp_rated_w']), (2800, 'lr2_12db', 8, 8, 100))

    def test_any_crossover_option_enables_it(self):
        for name, value in (('--crossover-hz', 3000), ('--topology', 'bw1_6db'), ('--woofer-impedance', 8),
                            ('--tweeter-impedance', 8), ('--lpad-db', 0), ('--inductor-dcr', 0)):
            with self.subTest(name):
                self.assertIsNotNone(self.report(name, value)['crossover'])

    def test_cable_options_do_not_enable_it(self):
        self.assertIsNone(self.report('--power-w', 50, '--impedance', 6)['crossover'])

    def test_lpad_sign_does_not_matter(self):
        plus, minus = (self.report('--lpad-db', value)['crossover'] for value in (4, -4))
        self.assertEqual(plus, minus)
        self.assertEqual(plus['l_pad']['cut_db'], 4)

    def test_no_pad_without_a_cut(self):
        self.assertIsNone(self.report('--lpad-db', 0)['crossover']['l_pad'])

    def test_first_order_has_one_part_per_leg(self):
        out = call('--topology', 'bw1_6db')[1]
        self.assertIn('Woofer inductor', out)
        self.assertIn('Tweeter capacitor', out)
        self.assertNotIn('Woofer capacitor', out)
        self.assertNotIn('Tweeter inductor', out)

    def test_low_crossover_fails(self):
        report = self.report('--crossover-hz', 500, code=1)
        self.assertEqual((report['cabling']['status'], report['status']), ('pass', 'FAIL'))
        self.assertIn('No parts were worked out', call('--crossover-hz', 500)[1])

    def test_tweeter_floor_itself_passes(self):
        self.assertEqual(self.report('--crossover-hz', 800)['status'], 'PASS')

    def test_lossy_inductor_warns(self):
        report = self.report('--preset', DIY, '--inductor-dcr', 1)
        self.assertEqual((report['status'], report['crossover']['flags']), ('WARN', ['inductor_loss_high']))

    def test_failed_cable_outweighs_a_good_crossover(self):
        report = self.report('--preset', THIN, '--crossover', code=1)
        self.assertEqual((report['crossover']['status'], report['status']), ('pass', 'FAIL'))

    def test_another_woofer_drops_the_zobel_of_the_preset(self):
        report = self.report('--preset', DIY, '--woofer-impedance', 4)
        self.assertIsNone(report['crossover']['zobel'])
        self.assertIn('--woofer-re and --woofer-le-mh', report['notes'][0])

    def test_another_woofer_with_its_own_zobel(self):
        report = self.report('--preset', DIY, '--woofer-impedance', 4, '--woofer-re', 3.2, '--woofer-le-mh', 0.3)
        self.assertEqual((report['crossover']['zobel']['r_z_ohm'], report['notes']), (4, []))


class OutputTests(Base):
    def test_json_keys(self):
        report = self.report()
        self.assertEqual(set(report), KEYS)
        self.assertEqual((report['schema_version'], report['applied']), (1, False))

    def test_json_agrees_with_the_text(self):
        for arguments in ((), ('--preset', LONG), ('--preset', THIN), ('--preset', DIY), ('--crossover-hz', 500)):
            with self.subTest(arguments):
                code, out, _ = call(*arguments)
                report = self.report(*arguments, code=code)
                self.assertEqual(out.splitlines()[-1], f"Result: {report['status']}")
                for result in filter(None, (report['cabling'], report['crossover'])):
                    for text in (*(check['message'] for check in result['checks']), *result['recommendations']):
                        self.assertIn(text, out)

    def test_text_has_the_figures(self):
        out = call('--preset', LONG)[1]
        for text in ('0.2084 ohm', '0.441 dB at nominal', '0.548 dB at minimum', '200 at the amplifier',
                     '17.5 at the speaker', '4.95 %', '10 AWG or thicker', '[WARN] wire_gauge', 'audit: ok'):
            self.assertIn(text, out)

    def test_text_has_the_parts(self):
        out = call('--preset', DIY)[1]
        for text in ('0.9095 mH', '0.91 mH', '3.553 uF', '3.6 uF', 'L-pad series R', 'L-pad parallel R', 'Zobel R',
                     'Zobel C', '100 V'):
            self.assertIn(text, out)

    def test_unreachable_recommendation(self):
        self.assertIn('even 10 AWG is too thin', call('--preset', THIN)[1])

    def test_audits_are_ok_even_for_a_fail(self):
        for preset, (_, code) in EXPECTED.items():
            with self.subTest(preset):
                audits = self.report('--preset', preset, code=code)['audits']
                self.assertTrue(all(audit['ok'] for audit in audits.values() if audit is not None))
                self.assertEqual(audits['crossover'] is None, preset != DIY)

    def test_failed_audit_is_a_fail(self):
        for module, name in ((planner.cabling, 'audit_cabling_plan'), (planner.passive, 'audit_passive_network')):
            with self.subTest(name), mock.patch.object(module, name,
                                                       return_value={'ok': False, 'violations': ['Tampered.']}):
                code, out, _ = call('--preset', DIY)
                self.assertEqual((code, out.splitlines()[-1]), (1, 'Result: FAIL'))
                self.assertIn('[FAIL] audit: not ok. Tampered.', out)


class BoundaryTests(Base):
    def test_awg_10_and_22(self):
        self.assertEqual(self.report('--awg', 10)['cabling']['inputs']['awg'], 10)
        self.assertEqual(self.report('--awg', 22, '--length-m', 1)['cabling']['inputs']['awg'], 22)

    def test_impedance_2_and_16(self):
        for value in (2, 16):
            self.assertEqual(self.report('--impedance', value)['cabling']['inputs']['nominal_impedance_ohm'], value)

    def test_shortest_and_longest_run(self):
        self.report('--length-m', 0.01)
        self.report('--length-m', 1000, code=1)

    def test_awg_just_outside(self):
        for value in (8, 9, 23, 24):
            self.refused('--awg', value, says='--awg: must be a whole number from 10 to 22')

    def test_impedance_outside(self):
        for value in (1, 1.99, 16.01, 32):
            self.refused('--impedance', value, '--min-impedance', 1, says='--impedance: must be a number from 2 to 16')

    def test_length_outside(self):
        self.refused('--length-m', 1000.1, says='--length-m')
        self.refused('--length-ft', 3281, says='--length-ft')


class InvalidTests(Base):
    NUMBERS = ('--length-m', '--length-ft', '--impedance', '--min-impedance', '--amp-damping-factor', '--power-w',
               '--crossover-hz', '--woofer-impedance', '--tweeter-impedance', '--lpad-db', '--woofer-re',
               '--woofer-le-mh', '--inductor-dcr')

    def each(self, names, *values):
        for name in names:
            for value in values:
                with self.subTest(f'{name}={value}'):
                    self.refused(f'{name}={value}', says=name)

    def test_nan(self):
        self.each((*self.NUMBERS, '--awg'), 'nan', 'NaN')

    def test_infinity(self):
        self.each((*self.NUMBERS, '--awg'), 'inf', '-inf', '1e999')

    def test_infinity_as_a_separate_argument(self):
        self.refused('--length-m', '-inf', says='--length-m')

    def test_text(self):
        self.each((*self.NUMBERS, '--awg'), 'abc', '', '1_0')

    def test_zero(self):
        self.each([name for name in self.NUMBERS if name not in ('--lpad-db', '--inductor-dcr')], '0')

    def test_negative(self):
        self.each([name for name in self.NUMBERS if name != '--lpad-db'], '-1')

    def test_fractional_awg(self):
        self.each(['--awg'], '12.5', '12.0', '1e1')

    def test_too_large(self):
        self.refused('--crossover-hz', 20001, says='--crossover-hz')
        self.refused('--lpad-db', 41, says='--lpad-db')
        self.refused('--power-w', 1e6, says='--power-w')

    def test_both_lengths(self):
        self.refused('--length-m', 5, '--length-ft', 16, says='not allowed with')

    def test_minimum_above_nominal(self):
        self.refused('--min-impedance', 9, says='--min-impedance: must not be above --impedance')

    def test_half_a_zobel(self):
        self.refused('--woofer-re', 6, says='--woofer-re and --woofer-le-mh belong together')

    def test_unknown_preset(self):
        self.refused('--preset', 'nope', says='--preset')

    def test_unknown_option(self):
        self.refused('--gauge', 12, says='--gauge')

    def test_abbreviated_option(self):
        self.refused('--cross', says='--cross')

    def test_unknown_choice(self):
        self.each(('--conductor', '--routing', '--jacket', '--topology'), 'silver')

    def test_missing_value(self):
        self.refused('--awg', says='--awg')


class CommandLineTests(Base):
    def test_every_preset_from_the_repository(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                done = cli('--preset', preset)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertTrue(done.stdout.endswith(f'Result: {status}\n'))

    def test_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            done = cli('--preset', DIY, '--json', cwd=folder)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(strict(done.stdout), self.report('--preset', DIY))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_help(self):
        for option in ('-h', '--help'):
            done = cli(option)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertIn('--woofer-le-mh', done.stdout)

    def test_invalid_input_is_one_line(self):
        for arguments in (('--awg', '8'), ('--length-m', 'nan'), ('--what',), ('--preset', 'nope')):
            with self.subTest(arguments):
                done = cli(*arguments)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')


if __name__ == '__main__':
    unittest.main()
