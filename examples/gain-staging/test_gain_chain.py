#!/usr/bin/env python3
"""Tests of audit_gain_chain.py. Offline and standard library only; nothing is played or written.

  python3 -m unittest examples/gain-staging/test_gain_chain.py -v
"""
from concurrent.futures import ThreadPoolExecutor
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
ROOT, SCRIPT = HERE.parents[1], HERE / 'audit_gain_chain.py'
SPEC = importlib.util.spec_from_file_location('audit_gain_chain', SCRIPT)
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)
from garage_audio import gain_staging, limiter_advisor  # noqa: E402  (the script made it importable)

PRO, RCA = 'balanced-pro-2.1', 'consumer-rca-bookshelf'
MONITORS, CLIP = 'active-studio-monitors', 'overdriven-clip-risk'
EXPECTED = {PRO: ('PASS', 0), RCA: ('PASS', 0), MONITORS: ('WARN', 0), CLIP: ('FAIL', 1)}
KEYS = {'schema_version', 'preset', 'description', 'applied', 'verdict', 'exit_code', 'overrides', 'inputs',
        'gain_staging', 'limiter', 'audits', 'findings', 'recommendations'}

# The values of the presets are written out here, so that a change of a preset is noticed.
GAIN = {
    PRO: {'dac_preset': 'balanced_pro_4dbu', 'analog_pad_db': -10, 'limiter_ceiling_db': -4,
          'amp_input_sensitivity_vrms': 1.4, 'amp_gain_db': 29, 'speaker_sensitivity_db_1w1m': 95,
          'speaker_impedance_ohm': 8, 'distance_m': 4},
    RCA: {'dac_preset': 'consumer_2vrms', 'limiter_ceiling_db': -3, 'amp_input_sensitivity_vrms': 2,
          'amp_gain_db': 20, 'speaker_sensitivity_db_1w1m': 86, 'speaker_impedance_ohm': 8, 'distance_m': 2.5},
    MONITORS: {'dac_preset': 'studio_interface_16dbu', 'analog_pad_db': -10, 'limiter_ceiling_db': -4,
               'amp_input_sensitivity_vrms': 1.4, 'amp_gain_db': 26, 'speaker_sensitivity_db_1w1m': 89,
               'speaker_impedance_ohm': 8, 'distance_m': 1.2},
    CLIP: {'dac_preset': 'studio_interface_16dbu', 'limiter_ceiling_db': -0.1, 'amp_input_sensitivity_vrms': 0.775,
           'amp_gain_db': 32, 'speaker_sensitivity_db_1w1m': 86, 'speaker_impedance_ohm': 8, 'distance_m': 2.5}}
DRIVERS = {
    PRO: {'speaker': {'driver_preset': 'garage_pa_10', 'subsonic_hpf_hz': 45},
          'subwoofer': {'driver_preset': 'sealed_sub_12'}},
    RCA: {'speaker': {'driver_preset': 'bookshelf_6in', 'subsonic_hpf_hz': 40}},
    MONITORS: {'speaker': {'driver_preset': 'studio_monitor_8in', 'subsonic_hpf_hz': 35}},
    CLIP: {'speaker': {'driver_preset': 'bookshelf_6in', 'subsonic_hpf_hz': 40}}}


def direct_plan(analysis, **driver):
    """design_limiter_plan for the level behind the pad, and an amplifier that clips at its rated output."""
    given = analysis['inputs']
    return limiter_advisor.design_limiter_plan(
        dac_max_vrms=given['dac_max_vrms'] * 10 ** (given['analog_pad_db'] / 20), amp_gain_db=given['amp_gain_db'],
        amp_max_vrms=given['amp_input_sensitivity_vrms'] * 10 ** (given['amp_gain_db'] / 20), **driver)


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = checker.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def run_all(commands, cwd=ROOT):
    """run() of every list of arguments, a few at a time; the results are in the order of the commands."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda arguments: run(*arguments, cwd=cwd), commands))


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


class Case(unittest.TestCase):
    def report(self, *arguments, verdict):
        """The JSON report, after the checks that hold for every report."""
        code, out, err = call('--json', *arguments)
        self.assertEqual(err, '')
        report = json.loads(out, parse_constant=no_constants)
        self.assertEqual((report['verdict'], code), (verdict, 1 if verdict == 'FAIL' else 0), report['findings'])
        self.assertEqual(report['exit_code'], code)
        self.assertEqual(set(report), KEYS)
        statuses = [item['status'] for item in report['findings']]
        self.assertEqual(verdict, max(statuses, key=['PASS', 'WARN', 'FAIL'].index))
        return report

    def finding(self, report, check):
        found = [item for item in report['findings'] if item['check'] == check]
        self.assertEqual(len(found), 1, check)
        return found[0]['status']

    def failed(self, report):
        return {item['check'] for item in report['findings'] if item['status'] == 'FAIL'}

    def text(self, *arguments, code=0):
        actual, out, err = call(*arguments)
        self.assertEqual((actual, err), (code, ''))
        return out

    def refused(self, *arguments, naming=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(naming, err)


class Presets(Case):
    def test_all_presets_are_covered(self):
        self.assertEqual(set(checker.PRESETS), set(EXPECTED))

    def test_balanced_pro_passes(self):
        self.assertEqual(self.report('--preset', PRO, verdict='PASS')['preset'], PRO)

    def test_consumer_rca_passes(self):
        self.report('--preset', RCA, verdict='PASS')

    def test_active_monitors_warn_only_about_mild_overdrive(self):
        report = self.report('--preset', MONITORS, verdict='WARN')
        self.assertEqual({item['check'] for item in report['findings'] if item['status'] != 'PASS'},
                         {'overdrive', 'gain_staging_audit', 'gain_staging_advisor'})

    def test_overdriven_fails_for_overdrive_and_limiter(self):
        report = self.report('--preset', CLIP, verdict='FAIL')
        self.assertEqual(self.failed(report), {'overdrive', 'speaker_limiter', 'speaker_design'})

    def test_default_preset(self):
        self.assertEqual(self.report(verdict='PASS'), self.report('--preset', RCA, verdict='PASS'))

    def test_only_the_2_1_preset_has_a_subwoofer(self):
        for preset, (verdict, _) in EXPECTED.items():
            with self.subTest(preset):
                drivers = list(self.report('--preset', preset, verdict=verdict)['limiter'])
                self.assertEqual(drivers, ['speaker', 'subwoofer'] if preset == PRO else ['speaker'])


class Integration(Case):
    """The report holds what the real advisors say."""

    def test_gain_staging_is_that_of_the_advisor(self):
        for preset, arguments in GAIN.items():
            with self.subTest(preset):
                report = self.report('--preset', preset, verdict=EXPECTED[preset][0])
                self.assertEqual(report['gain_staging'], gain_staging.analyze_gain_staging(**arguments))

    def test_limiter_is_that_of_the_advisor(self):
        for preset, drivers in DRIVERS.items():
            with self.subTest(preset):
                report = self.report('--preset', preset, verdict=EXPECTED[preset][0])
                plans = {name: direct_plan(report['gain_staging'], **driver) for name, driver in drivers.items()}
                self.assertEqual(report['limiter'], plans)

    def test_audits_are_those_of_the_advisors(self):
        report = self.report('--preset', PRO, verdict='PASS')
        self.assertEqual(report['audits'], {
            'gain_staging': gain_staging.audit_gain_staging_plan(report['gain_staging']),
            **{name: limiter_advisor.audit_limiter_plan(plan) for name, plan in report['limiter'].items()}})

    def test_overrides_reach_both_advisors(self):
        report = self.report('--dac-vrms', 1.8, '--amp-sensitivity-vrms', 1.9, '--amp-gain-db', 21, '--speaker-rms-w',
                             80, '--speaker-impedance-ohm', 6, '--speaker-sensitivity-db', 90, '--distance-m', 3,
                             '--limiter-dbfs', -5, '--safety-margin-db', 2.5, '--crest-factor-db', 8, verdict='PASS')
        analysis = gain_staging.analyze_gain_staging(
            dac_preset='consumer_2vrms', dac_max_vrms=1.8, amp_input_sensitivity_vrms=1.9, amp_gain_db=21,
            speaker_impedance_ohm=6, speaker_sensitivity_db_1w1m=90, distance_m=3, limiter_ceiling_db=-5)
        self.assertEqual(report['gain_staging'], analysis)
        self.assertEqual(report['limiter']['speaker'], direct_plan(
            analysis, driver_preset='bookshelf_6in', subsonic_hpf_hz=40, rms_power_w=80, impedance_ohms=6,
            sensitivity_db=90, safety_margin_db=2.5, crest_factor_db=8))

    def test_advisor_functions_are_called(self):
        with mock.patch.object(gain_staging, 'analyze_gain_staging', wraps=gain_staging.analyze_gain_staging) as gain, \
                mock.patch.object(limiter_advisor, 'design_limiter_plan',
                                  wraps=limiter_advisor.design_limiter_plan) as design:
            self.report('--preset', PRO, verdict='PASS')
        self.assertEqual((gain.call_count, design.call_count), (1, 2))

    def test_advisor_warnings_are_findings(self):
        report = self.report('--port-tuning-hz', 45, verdict='WARN')
        plan = report['limiter']['speaker']
        self.assertTrue(plan['warnings'])
        self.assertEqual([item['message'] for item in report['findings'] if item['check'] == 'speaker_advisor'],
                         plan['warnings'])

    def test_failed_limiter_audit_fails(self):
        bad = {'ok': False, 'violations': ['made up'], 'warnings': [], 'checks': []}
        with mock.patch.object(limiter_advisor, 'audit_limiter_plan', return_value=bad):
            self.assertEqual(self.failed(self.report(verdict='FAIL')), {'speaker_audit'})

    def test_failed_gain_audit_fails(self):
        bad = {'ok': False, 'violations': ['made up'], 'warnings': [], 'checks': [{'name': 'zero_gain', 'ok': False}]}
        with mock.patch.object(gain_staging, 'audit_gain_staging_plan', return_value=bad):
            self.assertEqual(self.failed(self.report(verdict='FAIL')), {'gain_staging_audit'})

    def test_bounds_are_those_of_the_audio_worker(self):
        self.assertEqual((checker.LIMITER_MIN_DBFS, checker.LIMITER_MAX_DBFS), (-12.0, -0.1))


class LimiterBounds(Case):
    def quiet(self, limiter, verdict):
        """With 0.2 Vrms, full scale is far below every limit, so only the bounds can refuse a limiter."""
        return self.report('--dac-vrms', 0.2, '--limiter-dbfs', limiter, verdict=verdict)

    def test_lower_bound_is_accepted(self):
        self.assertEqual(self.finding(self.report('--limiter-dbfs', -12, verdict='PASS'), 'limiter_bounds'), 'PASS')

    def test_below_lower_bound_fails(self):
        report = self.report('--limiter-dbfs', -12.01, verdict='FAIL')
        self.assertEqual(self.failed(report), {'limiter_bounds'})
        self.assertIn('Set the CamillaDSP limiter from -12 to -2.22 dBFS.', report['recommendations'])

    def test_upper_bound_is_accepted(self):
        report = self.quiet(-0.1, 'WARN')   # for the under-drive
        self.assertEqual((self.finding(report, 'limiter_bounds'), self.finding(report, 'speaker_limiter')),
                         ('PASS', 'PASS'))

    def test_above_upper_bound_fails(self):
        for limiter in (-0.09, -0.05, 0):
            with self.subTest(limiter):
                self.assertEqual(self.failed(self.quiet(limiter, 'FAIL')), {'limiter_bounds'})

    def test_positive_limiter_is_invalid(self):
        for limiter in (0.01, 3):
            self.refused('--limiter-dbfs', limiter, naming='--limiter-dbfs')

    def test_exactly_the_designed_ceiling_passes(self):
        self.report('--limiter-dbfs', -2.22, verdict='PASS')

    def test_just_above_the_designed_ceiling_fails(self):
        report = self.report('--limiter-dbfs', -2.21, verdict='FAIL')
        self.assertEqual(self.failed(report), {'speaker_limiter'})
        self.assertIn('Set the CamillaDSP limiter to -2.22 dBFS or less.', report['recommendations'][0])

    def test_the_subwoofer_can_decide_alone(self):
        report = self.report('--preset', PRO, '--limiter-dbfs', -3, verdict='FAIL')
        self.assertEqual(self.failed(report), {'subwoofer_limiter'})

    def test_design_below_the_worker_minimum_fails_whatever_the_limiter(self):
        report = self.report('--speaker-rms-w', 4, '--limiter-dbfs', -12, verdict='FAIL')
        self.assertLess(report['limiter']['speaker']['limiter']['clip_limit'], -12)
        self.assertEqual(self.failed(report), {'speaker_limiter', 'speaker_design'})
        self.assertIn('Lower the level after the limiter by at least', report['recommendations'][0])


class GainVerdicts(Case):
    def test_mild_overdrive_warns(self):
        report = self.report('--amp-sensitivity-vrms', 1.6, '--limiter-dbfs', -6, verdict='WARN')
        self.assertEqual(self.finding(report, 'overdrive'), 'WARN')

    def test_six_db_is_mild_and_more_is_severe(self):
        limits = {6.0: 'WARN', 6.01: 'FAIL'}
        for over, status in limits.items():
            with self.subTest(over):
                report = self.report('--dac-vrms', 2 * 10 ** (over / 20), '--limiter-dbfs', -12, verdict=status)
                self.assertEqual(self.finding(report, 'overdrive'), status)

    def test_matched_levels_do_not_clip(self):
        report = self.report(verdict='PASS')
        self.assertEqual(report['gain_staging']['amp_interface']['overdrive_db'], 0)

    def test_under_drive_beyond_six_db_warns(self):
        report = self.report('--dac-vrms', 0.99, verdict='WARN')
        self.assertTrue(report['gain_staging']['amp_interface']['under_drives_amp'])
        self.assertEqual(self.finding(report, 'overdrive'), 'WARN')

    def test_under_drive_within_six_db_is_no_finding(self):
        report = self.report('--dac-vrms', 1.01, verdict='WARN')   # the limiter never works against heat
        self.assertEqual(self.finding(report, 'overdrive'), 'PASS')

    def test_hiss_levels(self):
        for dynamic_range, risk, status in ((112, 'inaudible', 'PASS'), (80, 'low', 'PASS'), (70, 'moderate', 'WARN'),
                                            (60, 'audible', 'WARN')):
            with self.subTest(risk):
                report = self.report('--dac-dynamic-range-db', dynamic_range, verdict=status)
                self.assertEqual(report['gain_staging']['noise_floor']['hiss_risk'], risk)
                self.assertEqual(self.finding(report, 'hiss'), status)

    def test_digital_trim_lowers_the_overdrive_and_not_the_limiter_design(self):
        plain = self.report('--preset', MONITORS, verdict='WARN')
        trimmed = self.report('--preset', MONITORS, '--digital-trim-db', -1, verdict='PASS')
        self.assertEqual(trimmed['limiter'], plain['limiter'])

    def test_pad_repairs_the_unsafe_preset(self):
        self.report('--preset', CLIP, '--analog-pad-db', -16, '--limiter-dbfs', -6, verdict='PASS')

    def test_too_much_trim_advises_the_pad(self):
        advice = ' '.join(self.report('--preset', CLIP, verdict='FAIL')['recommendations'])
        self.assertIn('Use the analog pad and not the digital trim', advice)


class Overrides(Case):
    def test_dac_preset(self):
        report = self.report('--dac-preset', 'usb_dongle_1vrms', verdict='WARN')
        self.assertEqual(report['inputs']['dac_vrms'], 1)

    def test_dac_vrms_wins_over_the_class(self):
        report = self.report('--dac-preset', 'usb_dongle_1vrms', '--dac-vrms', 2, verdict='PASS')
        self.assertEqual(report['gain_staging']['inputs']['dac_max_vrms'], 2)
        self.assertEqual(report['gain_staging']['inputs']['dac_dynamic_range_db'], 108)

    def test_a_weaker_speaker_lowers_the_ceiling(self):
        report = self.report('--speaker-rms-w', 30, verdict='FAIL')
        self.assertLess(report['limiter']['speaker']['limiter']['clip_limit'], -3)
        self.assertEqual(report['inputs']['speaker_rms_w'], 30)

    def test_the_speaker_options_leave_the_subwoofer_alone(self):
        plain = self.report('--preset', PRO, verdict='PASS')['limiter']
        other = self.report('--preset', PRO, '--speaker-rms-w', 190, verdict='PASS')['limiter']
        self.assertEqual(plain['subwoofer'], other['subwoofer'])
        self.assertNotEqual(plain['speaker'], other['speaker'])

    def test_subwoofer_options(self):
        report = self.report('--preset', PRO, '--sub-rms-w', 150, '--sub-impedance-ohm', 8, '--limiter-dbfs', -6,
                             verdict='PASS')
        given = report['limiter']['subwoofer']['parameters']
        self.assertEqual((given['rms_power_w'], given['impedance_ohms']), (150, 8))

    def test_sealed_box_drops_the_subsonic_filter_of_the_ported_one(self):
        plan = self.report('--enclosure', 'sealed', verdict='PASS')['limiter']['speaker']
        self.assertEqual((plan['enclosure'], plan['filters']), ('sealed', []))

    def test_stated_subsonic_filter_is_used_in_another_box(self):
        report = self.report('--port-tuning-hz', 45, '--subsonic-hpf-hz', 36, verdict='PASS')
        self.assertEqual(report['limiter']['speaker']['parameters']['subsonic_hpf_hz'], 36)

    def test_tweeter_with_its_highpass(self):
        plan = self.report('--driver-type', 'tweeter', '--enclosure', 'horn', '--tweeter-hpf-hz', 1600,
                           verdict='PASS')['limiter']['speaker']
        self.assertEqual([entry['name'] for entry in plan['filters']], ['tweeter_hpf'])

    def test_driver_preset(self):
        report = self.report('--driver-preset', 'compression_tweeter_1in', '--limiter-dbfs', -4, verdict='PASS')
        inputs = report['inputs']
        self.assertEqual((inputs['driver_type'], inputs['speaker_sensitivity_db']), ('tweeter', 107))

    def test_overrides_are_reported_and_presets_stay_as_they_are(self):
        before = json.dumps(checker.PRESETS)
        report = self.report('--limiter-dbfs', -5, '--distance-m', 3, verdict='PASS')
        self.assertEqual(report['overrides'], {'limiter_dbfs': -5, 'distance_m': 3})
        self.assertEqual((report['inputs']['limiter_dbfs'], report['inputs']['distance_m']), (-5, 3))
        self.assertEqual(json.dumps(checker.PRESETS), before)


class InvalidInput(Case):
    NUMBERS = [checker.flag(name) for group in checker.OPTIONS.values() for name, (arguments, _) in group.items()
               if arguments is checker.NUMBER]

    def test_not_a_finite_number(self):
        for option in self.NUMBERS:
            for value in ('nan', 'NaN', 'inf', '-inf', 'Infinity', '1e999', 'loud', ''):
                with self.subTest(f'{option}={value}'):
                    self.refused(f'{option}={value}', naming=option)

    def test_missing_value(self):
        for option in (*self.NUMBERS, '--preset', '--dac-preset', '--driver-type', '--enclosure', '--driver-preset'):
            with self.subTest(option):
                self.refused(option, naming=option)

    def test_zero_where_it_is_not_allowed(self):
        for option in ('--dac-vrms', '--dac-dynamic-range-db', '--amp-sensitivity-vrms', '--speaker-rms-w',
                       '--speaker-impedance-ohm', '--speaker-sensitivity-db', '--distance-m', '--port-tuning-hz',
                       '--subsonic-hpf-hz', '--tweeter-hpf-hz'):
            with self.subTest(option):
                self.refused(option, 0, naming=option)

    def test_negative_where_it_is_not_allowed(self):
        for option in ('--dac-vrms', '--amp-sensitivity-vrms', '--amp-gain-db', '--speaker-rms-w',
                       '--speaker-impedance-ohm', '--distance-m', '--safety-margin-db', '--crest-factor-db'):
            with self.subTest(option):
                self.refused(option, -1, naming=option)

    def test_positive_where_only_a_cut_is_allowed(self):
        for option in ('--digital-trim-db', '--analog-pad-db', '--limiter-dbfs'):
            with self.subTest(option):
                self.refused(option, 1, naming=option)

    def test_out_of_range(self):
        for option, value in (('--dac-vrms', 101), ('--amp-sensitivity-vrms', 101), ('--amp-gain-db', 60.1),
                              ('--speaker-rms-w', 20001), ('--speaker-impedance-ohm', 1.9),
                              ('--speaker-impedance-ohm', 33), ('--speaker-sensitivity-db', 131),
                              ('--distance-m', 1001), ('--limiter-dbfs', -201), ('--analog-pad-db', -150)):
            with self.subTest(option):
                self.refused(option, value, naming=option)

    def test_range_in_the_message_is_the_one_that_holds(self):
        self.refused('--amp-gain-db', -1, naming='from 0 to 60')

    def test_impossible_amplifier(self):
        self.refused('--amp-sensitivity-vrms', 50, '--amp-gain-db', 50, naming='--amp-gain-db')

    def test_unknown_choices(self):
        for option in ('--preset', '--dac-preset', '--driver-type', '--enclosure', '--driver-preset'):
            with self.subTest(option):
                self.refused(option, 'nonsense', naming="'nonsense'")

    def test_unknown_or_shortened_option(self):
        for arguments in (['--volume', '11'], ['--limiter', '-3'], ['stray']):
            with self.subTest(arguments):
                self.refused(*arguments, naming='unrecognized')

    def test_subwoofer_option_without_a_subwoofer(self):
        self.refused('--sub-rms-w', 100, naming='has no subwoofer')

    def test_subwoofer_errors_name_the_subwoofer_option(self):
        self.refused('--preset', PRO, '--sub-rms-w', 0, naming='--sub-rms-w')

    def test_unprotected_tweeter(self):
        self.refused('--driver-type', 'tweeter', '--enclosure', 'horn', naming='--tweeter-hpf-hz')
        self.refused('--driver-type', 'tweeter', '--enclosure', 'horn', '--tweeter-hpf-hz', 700,
                     naming='--tweeter-hpf-hz')

    def test_port_tuning_without_a_port(self):
        self.refused('--enclosure', 'sealed', '--port-tuning-hz', 40, naming='--port-tuning-hz')

    def test_json_does_not_change_how_errors_look(self):
        self.refused('--json', '--dac-vrms', 0, naming='--dac-vrms')

    def test_errors_of_the_advisors_are_clean(self):
        for module, name, error in ((gain_staging, 'analyze_gain_staging', gain_staging.GainStagingError),
                                    (limiter_advisor, 'design_limiter_plan', limiter_advisor.LimiterAdvisorError)):
            with self.subTest(name), mock.patch.object(module, name, side_effect=error('made up')):
                self.refused(naming='made up')


class Text(Case):
    def test_key_figures(self):
        out = self.text('--preset', MONITORS)
        for part in ('4.887 Vrms (+16.00 dBu)', '1.546 Vrms (+6.00 dBu)', '+0.86 dB, clips from -0.86 dBFS up',
                     'inaudible', '-3.77 dBFS (thermal)', 'Configured limiter  -4 dBFS', '\nWarnings:\n',
                     '\nRecommendations:\n', '\nVerdict: WARN\n'):
            self.assertIn(part, out)

    def test_a_pass_has_no_warnings(self):
        out = self.text()
        self.assertNotIn('Warnings:', out)
        self.assertNotIn('[WARN]', out)
        self.assertIn('\nVerdict: PASS\n', out)

    def test_both_drivers_are_shown(self):
        out = self.text('--preset', PRO)
        self.assertIn('200 W RMS into 8 ohm', out)
        self.assertIn('300 W RMS into 4 ohm', out)

    def test_fail(self):
        out = self.text('--preset', CLIP, code=1)
        self.assertIn('[FAIL] overdrive', out)
        self.assertIn('\nVerdict: FAIL\n', out)

    def test_help(self):
        out = self.text('--help')
        for option in ('--preset', '--list-presets', '--json', *self.options()):
            self.assertIn(option, out)

    def options(self):
        return [checker.flag(name) for group in checker.OPTIONS.values() for name in group]

    def test_list_presets(self):
        lines = self.text('--list-presets').splitlines()
        self.assertEqual([line.split()[0] for line in lines], list(checker.PRESETS))
        self.assertEqual([line.split()[0] for line in lines if line.endswith('(default)')], [RCA])

    def test_list_presets_as_json(self):
        listed = json.loads(self.text('--list-presets', '--json'))
        self.assertEqual((listed['default'], set(listed['presets'])), (RCA, set(EXPECTED)))


class Subprocess(Case):
    def test_text_from_the_repository(self):
        results = run_all([['--preset', preset] for preset in EXPECTED])
        for (preset, (verdict, code)), done in zip(EXPECTED.items(), results, strict=True):
            with self.subTest(preset):
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertIn(f'\nVerdict: {verdict}\n', done.stdout)

    def test_json_from_another_directory_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            results = run_all([['--preset', preset, '--json'] for preset in EXPECTED], cwd=folder)
            for (preset, (verdict, code)), done in zip(EXPECTED.items(), results, strict=True):
                with self.subTest(preset):
                    self.assertEqual((done.returncode, done.stderr), (code, ''))
                    self.assertEqual(json.loads(done.stdout, parse_constant=no_constants)['verdict'], verdict)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_errors_have_no_traceback(self):
        commands = [['--dac-vrms', 'nan'], ['--amp-gain-db', '99'], ['--preset', 'x'], ['--bogus'], ['--limiter-dbfs']]
        for arguments, done in zip(commands, run_all(commands), strict=True):
            with self.subTest(arguments):
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')
                self.assertNotIn('Traceback', done.stderr)

    def test_help_and_list(self):
        options = ('--help', '--list-presets')
        for option, done in zip(options, run_all([[option] for option in options]), strict=True):
            with self.subTest(option):
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertTrue(done.stdout)


if __name__ == '__main__':
    unittest.main()
