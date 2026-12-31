"""Tests of verify_analog_chain.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/analog-input/test_analog_chain.py -v
"""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'verify_analog_chain.py'

spec = importlib.util.spec_from_file_location('verify_analog_chain', SCRIPT)
chain = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chain)      # also puts the root of the repository on sys.path

from garage_audio import analog_input_advisor as advisor
from garage_audio.gain_staging import dbu_to_vrms, vrms_to_dbu

MM, MC, TAPE, MIXER = 'mm-turntable-ported-sub', 'mc-turntable-sealed-sub', 'tape-deck-line', 'mixer-aux-send'
VERDICTS = {MM: 'pass', MC: 'pass', TAPE: 'pass', MIXER: 'warn'}
NUMBERS = ('--rumble-hpf-hz', '--adc-max-vrms', '--adc-max-dbu', '--preamp-gain-db', '--adc-input-pad-db',
           '--interface-preamp-gain-db')


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


def run_all(commands):
    """[(arguments, result)] in the same order; a few at a time, because there are many."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(zip(commands, pool.map(lambda arguments: run(*arguments), commands)))


def evaluate(*arguments):
    return chain.evaluate(chain.make_parser().parse_args(list(map(str, arguments))))


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def check(report, name):
    return next(item for item in report['audit']['checks'] if item['name'] == name)


def adc_of(report):
    return report['audit']['sections']['adc']


class Case(unittest.TestCase):
    def assert_clean(self, result, status):
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stdout + result.stderr)

    def assert_refused(self, commands):
        for arguments, result in run_all(commands):
            with self.subTest(arguments=arguments):
                self.assert_clean(result, 2)
                self.assertEqual(result.stdout, '')
                self.assertIn('error:', result.stderr)


class Presets(Case):
    def assert_preset(self, name):
        table, as_json = run('--preset', name), run('--preset', name, '--format', 'json')
        self.assert_clean(table, 0)
        self.assert_clean(as_json, 0)
        self.assertEqual(table.stderr + as_json.stderr, '')
        self.assertEqual(table.stdout.splitlines()[-1], f'Verdict: {VERDICTS[name].upper()}')
        self.assertEqual(strict_json(as_json.stdout)['status'], VERDICTS[name])

    def test_mm_turntable_with_a_ported_sub(self):
        self.assert_preset(MM)

    def test_mc_turntable_with_a_sealed_sub(self):
        self.assert_preset(MC)

    def test_tape_deck(self):
        self.assert_preset(TAPE)

    def test_mixer_aux_send(self):
        self.assert_preset(MIXER)

    def test_these_are_all_presets(self):
        self.assertEqual(set(chain.PRESETS), set(VERDICTS))

    def test_the_default_preset(self):
        self.assertEqual(run().stdout, run('--preset', MM).stdout)

    def test_the_mixer_warns_about_hum_only(self):
        report = evaluate('--preset', MIXER)
        self.assertEqual([issue['check'] for issue in report['issues']], ['hum'])

    def test_presets_are_not_changed_by_a_run(self):
        before = json.dumps(chain.PRESETS)
        evaluate('--preamp-gain-db', 50, '--adc-max-vrms', 2, '--no-ground-wire')
        self.assertEqual(json.dumps(chain.PRESETS), before)


class RumbleFilter(Case):
    def test_a_ported_sub_without_a_filter_fails(self):
        table, as_json = run('--no-rumble-hpf'), run('--no-rumble-hpf', '--format', 'json')
        self.assert_clean(table, 1)
        self.assert_clean(as_json, 1)
        self.assertEqual(table.stdout.splitlines()[-1], 'Verdict: FAIL')
        self.assertIn('FAIL: A turntable feeds a ported subwoofer', table.stdout)
        report = strict_json(as_json.stdout)
        self.assertEqual((report['status'], report['ok']), ('fail', False))
        self.assertEqual(check(report, 'subsonic_filter')['status'], 'fail')
        self.assertEqual([issue['check'] for issue in report['issues'] if issue['severity'] == 'fail'],
                         ['subsonic_filter'])

    def test_an_unstated_filter_fails_too(self):
        original = chain.PRESETS[MM]
        self.addCleanup(chain.PRESETS.__setitem__, MM, original)
        chain.PRESETS[MM] = {**original, 'rumble_hpf_hz': None}
        self.assertEqual(evaluate()['status'], 'fail')
        self.assertEqual(evaluate('--rumble-hpf-hz', 20)['status'], 'pass')

    def test_the_advisor_fails_the_plan_without_the_filter_fields(self):
        plan = evaluate()['inputs']
        del plan['has_subsonic_filter'], plan['phono']['has_subsonic_filter']
        self.assertEqual(advisor.audit_analog_input_plan(plan)['status'], 'fail')

    def test_the_accepted_range(self):
        self.assertEqual(chain.RUMBLE_HPF_HZ, (advisor.SUBSONIC_FILTER_HZ[0], 30))
        for corner, counts in ((0.001, False), (5, False), (17.99, False), (18, True), (20, True), (25, True),
                               (30, True), (30.01, False), (100, False), (20000, False)):
            with self.subTest(corner=corner):
                report = evaluate('--rumble-hpf-hz', corner)
                self.assertEqual(report['rumble_hpf']['counts_as_filter'], counts)
                self.assertEqual(report['status'], 'pass' if counts else 'fail')

    def test_a_corner_that_does_not_count_exits_with_1_and_says_why(self):
        for corner in (5, 100):
            with self.subTest(corner=corner):
                result = run('--rumble-hpf-hz', corner)
                self.assert_clean(result, 1)
                self.assertIn(f'The high-pass at {corner} Hz is outside of 18 to 30 Hz', result.stdout)

    def test_a_sealed_sub_without_a_filter_does_not_fail(self):
        for arguments in ((), ('--no-rumble-hpf',)):
            with self.subTest(arguments=arguments):
                report = evaluate('--preset', MC, *arguments)
                self.assertEqual(report['status'], 'pass')
                self.assertEqual(check(report, 'subsonic_filter')['status'], 'pass')
                self.assertIn('18 to 20 Hz', ' '.join(report['recommendations']))

    def test_a_wrong_corner_warns_with_a_sealed_sub(self):
        result = run('--preset', MC, '--rumble-hpf-hz', 100)
        self.assert_clean(result, 0)
        self.assertEqual(result.stdout.splitlines()[-1], 'Verdict: WARN')
        self.assertIn('WARN: The high-pass at 100 Hz', result.stdout)

    def test_other_sources_skip_the_filter(self):
        for name in (TAPE, MIXER):
            for arguments in ((), ('--no-rumble-hpf',), ('--rumble-hpf-hz', 5)):
                with self.subTest(name=name, arguments=arguments):
                    report = evaluate('--preset', name, *arguments)
                    self.assertEqual(report['status'], VERDICTS[name])
                    self.assertEqual(check(report, 'subsonic_filter')['status'], 'skipped')
                    self.assertEqual(report['rumble_hpf']['status'], 'skipped')
                    self.assertIsNone(report['audit']['sections']['phono'])


class Numbers(Case):
    """The report against direct calls of the advisor."""

    def test_the_phono_stage(self):
        for name, cartridge in (
                (MM, {'cartridge_type': 'mm', 'output_mv_at_5cms': 5, 'recommended_load_pf': [100, 300],
                      'tonearm_cable_pf': 100, 'preamp_input_pf': 100, 'preamp_gain_db': 40,
                      'preamp_overload_mv_1khz': 100, 'has_ported_sub': True, 'has_subsonic_filter': True}),
                (MC, {'cartridge_type': 'mc_low', 'output_mv_at_5cms': 0.4, 'coil_impedance_ohm': 10,
                      'preamp_gain_db': 60, 'preamp_overload_mv_1khz': 10, 'has_ported_sub': False,
                      'has_subsonic_filter': False})):
            with self.subTest(name=name):
                self.assertEqual(evaluate('--preset', name)['audit']['sections']['phono'],
                                 advisor.plan_phono_stage(cartridge))

    def test_the_adc_of_a_turntable_follows_the_phono_preamp(self):
        for gain in (30, 40, 46):
            with self.subTest(gain=gain):
                report = evaluate('--preamp-gain-db', gain)
                phono = advisor.plan_phono_stage({'cartridge_type': 'mm', 'output_mv_at_5cms': 5,
                                                  'preamp_gain_db': gain})
                self.assertEqual(adc_of(report), advisor.evaluate_adc_headroom(
                    {'source_nominal_vrms': phono['nominal_output_vrms'], 'source_peak_crest_db': 18,
                     'adc_max_input_dbu': 18}))

    def test_the_adc_of_the_line_sources(self):
        for name, direct in ((TAPE, {'source_standard': 'consumer_minus10dbv', 'source_peak_crest_db': 12,
                                     'adc_max_input_dbu': 8.2, 'adc_dynamic_range_db': 100}),
                             (MIXER, {'source_standard': 'pro_plus4dbu', 'adc_max_input_dbu': 20,
                                      'input_pad_db': 6})):
            with self.subTest(name=name):
                self.assertEqual(adc_of(evaluate('--preset', name)), advisor.evaluate_adc_headroom(direct))

    def test_the_hum_risk(self):
        for arguments, direct in (
                (('--preset', MM), {'connection_type': 'unbalanced_rca', 'cable_length_m': 1.2,
                                    'separate_ac_outlets': False, 'is_phono_run': True,
                                    'has_phono_ground_wire': True}),
                (('--preset', MIXER), {'connection_type': 'balanced_trs', 'cable_length_m': 10,
                                       'separate_ac_outlets': True})):
            with self.subTest(arguments=arguments):
                self.assertEqual(evaluate(*arguments)['audit']['sections']['hum'],
                                 advisor.evaluate_ground_loop_and_hum(direct))

    def test_the_audit_is_that_of_the_advisor(self):
        for name in VERDICTS:
            with self.subTest(name=name):
                report = strict_json(run('--preset', name, '--format', 'json').stdout)
                self.assertEqual(report['audit'], advisor.audit_analog_input_plan(report['inputs']))

    def test_adc_max_vrms_is_converted_and_moves_the_levels(self):
        for vrms in (0.5, 2, 4.887, 12.3):
            with self.subTest(vrms=vrms):
                report = strict_json(run('--adc-max-vrms', vrms, '--format', 'json').stdout)
                adc, before = adc_of(report), adc_of(evaluate())
                self.assertEqual(report['inputs']['adc']['adc_max_input_dbu'], vrms_to_dbu(vrms))
                self.assertEqual(adc, advisor.evaluate_adc_headroom(report['inputs']['adc']))
                for field in ('nominal_dbfs', 'peak_dbfs'):
                    self.assertAlmostEqual(adc[field] - before[field], 18 - vrms_to_dbu(vrms), places=5)

    def test_volts_and_dbu_agree(self):
        volts, dbu = evaluate('--adc-max-vrms', dbu_to_vrms(16)), evaluate('--adc-max-dbu', 16)
        self.assertAlmostEqual(adc_of(volts)['peak_dbfs'], adc_of(dbu)['peak_dbfs'], places=5)

    def test_pad_and_interface_gain(self):
        before = adc_of(evaluate('--preset', MIXER))['nominal_dbfs']
        for arguments, change in ((('--adc-input-pad-db', 0), 6), (('--adc-input-pad-db', 10), -4),
                                  (('--interface-preamp-gain-db', 2), 2), (('--interface-preamp-gain-db', -3), -3)):
            with self.subTest(arguments=arguments):
                report = evaluate('--preset', MIXER, *arguments)
                self.assertAlmostEqual(adc_of(report)['nominal_dbfs'] - before, change, places=5)
                self.assertEqual(list(report['overrides'].values()), [arguments[1]])     # 0 is shown too

    def test_a_missing_ground_wire(self):
        report = evaluate('--no-ground-wire')
        self.assertEqual(report['audit']['sections']['hum']['risk_score'], 4)
        self.assertEqual(report['status'], 'warn')


class ExitStatus(Case):
    def test_a_clipping_adc_exits_with_1(self):
        result = run('--adc-max-vrms', 2)
        self.assert_clean(result, 1)
        self.assertIn('the ADC can clip', result.stdout)

    def test_a_warning_exits_with_0(self):
        result = run('--no-ground-wire')
        self.assert_clean(result, 0)
        self.assertEqual(result.stdout.splitlines()[-1], 'Verdict: WARN')

    def test_values_that_are_no_usable_number(self):
        # With =, so that argparse does not take -inf for an option.
        self.assert_refused([[f'{name}={value}'] for name in NUMBERS
                             for value in ('nan', 'inf', '-inf', '1e999', '1e300', '-1000', 'x', '')])

    def test_zero_where_a_positive_value_is_needed(self):
        self.assert_refused([['--rumble-hpf-hz', 0], ['--adc-max-vrms', 0]])

    def test_negative_values(self):
        self.assert_refused([[name, -1] for name in ('--rumble-hpf-hz', '--adc-max-vrms', '--preamp-gain-db',
                                                     '--adc-input-pad-db')])

    def test_wrong_options(self):
        self.assert_refused([['--preset', 'cd-player'], ['--preset'], ['--format', 'xml'], ['--format', ''],
                             ['--adc-max', 2], ['--adc-max-vrms', '-inf'], ['--unknown'], ['extra']])

    def test_options_that_contradict(self):
        self.assert_refused([['--adc-max-vrms', 2, '--adc-max-dbu', 8.24],
                             ['--rumble-hpf-hz', 20, '--no-rumble-hpf']])

    def test_phono_options_without_a_phono_stage(self):
        self.assert_refused([['--preset', name, *arguments] for name in (TAPE, MIXER)
                             for arguments in (['--preamp-gain-db', 40], ['--preamp-gain-db', 0],
                                               ['--no-ground-wire'])])

    def test_a_refusal_of_the_advisor(self):
        arguments = ('--preamp-gain-db', 100)       # allowed by itself, but it makes 500 V for the ADC
        with self.assertRaises(advisor.AnalogInputAdvisorError):
            evaluate(*arguments)
        self.assert_refused([arguments, [*arguments, '--format', 'json']])
        self.assertIn('must be a number from 0.0001 to 100 Vrms', run(*arguments).stderr)

    def test_help(self):
        result = run('--help')
        self.assert_clean(result, 0)
        for text in ('SUBSONIC_FILTER_HZ', '20 to 30 Hz', '18 to 30 Hz', '--no-rumble-hpf', 'no measurement', *NUMBERS):
            self.assertIn(text, ' '.join(result.stdout.split()))


class Output(Case):
    def test_the_table(self):
        report, text = evaluate(), run().stdout
        for title in ('Phono stage', 'Subsonic rumble filter', 'ADC headroom', 'Hum', 'Issues', 'Recommendations',
                      'Safety'):
            self.assertIn(f'== {title} ==', text)
        for label in ('Phono gain        PASS', 'Overload margin   PASS', 'Capacitive load   PASS',
                      'Resistive load    PASS', 'Rumble filter     PASS', 'Hum risk          PASS', 'Read-only',
                      'no measurement', 'EXAMPLE VALUES', 'Nominal level     -21.81 dBFS',
                      'Peak level        -3.80 dBFS', 'Headroom          3.80 dB'):
            self.assertIn(label, text)
        for advice in report['recommendations']:
            self.assertIn(f'- {advice}', text)
        self.assertAlmostEqual(adc_of(report)['nominal_dbfs'], -21.81, delta=0.01)
        self.assertAlmostEqual(adc_of(report)['peak_dbfs'], -3.80, delta=0.01)

    def test_the_table_shows_the_numbers_of_the_advisor_messages(self):
        for name in VERDICTS:
            with self.subTest(name=name):
                adc = adc_of(evaluate('--preset', name))
                messages = ' '.join(item['message'] for item in adc['checks'])
                self.assertIn(f"The peaks reach {chain.hundredths(adc['peak_dbfs'], up=True)} dBFS", messages)
                self.assertIn(f"The nominal level is {chain.hundredths(adc['nominal_dbfs'])} dBFS", messages)

    def test_the_table_names_your_values(self):
        text = run('--preset', MIXER, '--adc-input-pad-db', 0, '--adc-max-vrms', 9.76).stdout
        self.assertIn('Your value: --adc-input-pad-db 0\n', text)
        self.assertIn('Your value: --adc-max-vrms 9.76\n', text)
        self.assertNotIn('Your value', run().stdout)

    def test_the_json(self):
        report = strict_json(run('--rumble-hpf-hz', 25, '--format', 'json').stdout)
        self.assertEqual((report['preset'], report['status'], report['ok']), (MM, 'pass', True))
        self.assertEqual((report['applied'], report['measured']), (False, False))
        self.assertEqual(report['overrides'], {'rumble_hpf_hz': 25})
        self.assertEqual(report['rumble_hpf']['corner_hz'], 25)
        self.assertEqual(set(report['audit']['sections']), {'phono', 'adc', 'hum'})
        self.assertEqual([item['name'] for item in report['audit']['checks']], list(advisor.AUDIT_CHECKS))
        self.assertIn('no measurement', report['note'])

    def test_it_runs_from_another_directory_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run(cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assert_clean(result, 0)
        self.assertEqual(result.stdout, run().stdout)


if __name__ == '__main__':
    unittest.main()
