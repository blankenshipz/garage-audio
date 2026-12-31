#!/usr/bin/env python3
"""Tests of verify_headphone_amp.py. Standard library only.

  python3 -m unittest examples/headphone-monitoring/test_headphone_amp.py -v

What the script prints is compared with what the advisor returns for the same inputs.
"""
import ast
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'headphone-monitoring' / 'verify_headphone_amp.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import headphone_monitor_advisor as advisor  # noqa: E402

spec = importlib.util.spec_from_file_location('verify_headphone_amp', SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

STUDIO, PLANAR, HIGH_250 = 'studio-80-ohm-dedicated-amp', 'planar-37-ohm-desktop-amp', 'studio-250-ohm-usb-interface'
RECEIVER, MULTI_BA, HISS = 'iem-16-ohm-av-receiver', 'multi-ba-iem-moderate-output', 'sensitive-iem-hiss'
LONG, HIGH_300 = 'all-night-mixing-session', 'high-z-300-ohm-bus-powered'
DONGLE, DRUMS = 'insensitive-planar-dongle', 'loud-drum-practice'
# Preset: (status, exit status, the checks that are not a pass)
EXPECTED = {
    STUDIO: ('PASS', 0, []),
    PLANAR: ('PASS', 0, []),
    HIGH_250: ('WARN', 0, ['headphone_drive.headroom']),
    RECEIVER: ('WARN', 0, ['headphone_drive.damping_factor']),
    MULTI_BA: ('WARN', 0, ['headphone_drive.damping_factor']),
    HISS: ('WARN', 0, ['headphone_drive.noise_floor']),
    LONG: ('WARN', 0, ['hearing_dose.niosh_dose', 'hearing_dose.session_length']),
    HIGH_300: ('FAIL', 1, ['headphone_drive.headroom']),
    DONGLE: ('FAIL', 1, ['headphone_drive.headroom']),
    DRUMS: ('FAIL', 1, ['hearing_dose.niosh_dose'])}
DIRECT = {'headphone_drive': advisor.evaluate_headphone_drive, 'hearing_dose': advisor.evaluate_hearing_dose}
SESSION = ('--listening-level-dba', '75', '--session-minutes', '60', '--headphone-style', 'iem_foam')
# At 1000 ohm, without an output impedance and at 1 Vrms, the maximum SPL is just the sensitivity.
UNITY = ('--headphone-impedance-ohm', '1000', '--amp-output-impedance-ohm', '0', '--amp-max-vrms', '1',
         '--amp-max-power-mw', 'none', '--target-peak-spl-db', '100')


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = script.main([str(arg) for arg in args])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*args, **options):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          **{'cwd': ROOT, **options})


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def data(*args):
    code, out, err = call(*args, '--json')
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    result = strict_json(out)
    if result['exit_code'] != code:
        raise AssertionError(f"exit {code}, but the JSON says {result['exit_code']}")
    return result


def text(*args):
    """The text output with every run of white space as one space, so that the wrapping does not matter."""
    code, out, err = call(*args)
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    return ' '.join(out.split())


def check_status(result, section, name):
    return {check['name']: check['status'] for check in result['reports'][section]['checks']}[name]


class Case(unittest.TestCase):
    maxDiff = None

    def check_preset(self, preset):
        status, code, troubles = EXPECTED[preset]
        result = data('--preset', preset)
        self.assertEqual((result['preset'], result['status'], result['exit_code']), (preset, status, code))
        self.assertEqual([f"{issue['section']}.{issue['check']}" for issue in result['issues']], troubles)
        self.assertEqual(call('--preset', preset)[0], code)
        self.assertIn(f'OVERALL STATUS: {status} ', text('--preset', preset))
        return result

    def check_override(self, name, value, *more, preset=STUDIO):
        """The option reaches the advisor, and the result is that of a direct call."""
        section, option = script.FIELDS[name], '--' + name.replace('_', '-')
        args = ('--preset', preset, option, value, *more)
        result = data(*args)
        self.assertEqual(result['overrides'][name], value)
        self.assertEqual(result['inputs'][section][name], value)
        self.assertEqual(result['reports'][section]['inputs'][name], value)
        self.assertNotEqual((script.PRESETS[preset][section] or {}).get(name), value)
        for key, function in DIRECT.items():
            if result['inputs'][key] is not None:
                self.assertEqual(result['reports'][key], function(result['inputs'][key]))
        self.assertIn(f"{option} = {'none' if value is None else value}", text(*args))
        return result

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
            self.assertIn(says, err)


class PresetTest(Case):
    def test_the_presets_are_the_expected_ones(self):
        self.assertEqual(list(script.PRESETS), list(EXPECTED))

    def test_studio_passes(self):
        self.check_preset(STUDIO)

    def test_strong_planar_amp_passes(self):
        self.check_preset(PLANAR)

    def test_250_ohm_on_interface_warns(self):
        report = self.check_preset(HIGH_250)['reports']['headphone_drive']
        self.assertTrue(0 <= report['headroom_db'] < 3)

    def test_iem_on_receiver_warns(self):
        report = self.check_preset(RECEIVER)['reports']['headphone_drive']
        self.assertLess(report['damping_factor'], 1)

    def test_multi_ba_warns(self):
        result = self.check_preset(MULTI_BA)
        self.assertEqual(result['reports']['headphone_drive']['inputs']['driver_type'], 'balanced_armature')

    def test_hiss_warns(self):
        report = self.check_preset(HISS)['reports']['headphone_drive']
        self.assertGreaterEqual(report['sensitivity_db_per_mw'], 110)

    def test_long_session_warns(self):
        self.assertEqual(self.check_preset(LONG)['section_status'],
                         {'headphone_drive': 'PASS', 'hearing_dose': 'WARN'})

    def test_300_ohm_bus_powered_fails_by_voltage(self):
        report = self.check_preset(HIGH_300)['reports']['headphone_drive']
        self.assertEqual(report['limited_by'], 'voltage')
        self.assertLess(report['headroom_db'], 0)

    def test_planar_on_dongle_fails_by_power(self):
        report = self.check_preset(DONGLE)['reports']['headphone_drive']
        self.assertEqual(report['limited_by'], 'power')
        self.assertLess(report['voltage_limited_spl_db'], report['inputs']['target_peak_spl_db'])

    def test_drum_practice_fails_by_the_dose_alone(self):
        self.assertEqual(self.check_preset(DRUMS)['section_status'],
                         {'headphone_drive': 'PASS', 'hearing_dose': 'FAIL'})

    def test_every_status_has_two_presets(self):
        statuses = [data('--preset', name)['status'] for name in EXPECTED]
        for status in ('PASS', 'WARN', 'FAIL'):
            self.assertGreaterEqual(statuses.count(status), 2)

    def test_every_preset_states_what_is_not_checked(self):
        for name, preset in script.PRESETS.items():
            self.assertTrue(preset['stated'], name)
            for condition in preset['stated']:
                self.assertIn(condition, text('--preset', name))

    def test_default_preset(self):
        self.assertEqual(script.DEFAULT_PRESET, STUDIO)
        for extra in ((), ('--json',)):
            self.assertEqual(call(*extra), call('--preset', STUDIO, *extra))

    def test_override_without_preset_uses_the_default(self):
        args = ('--amp-max-vrms', '2.5')
        self.assertEqual(data(*args), data('--preset', STUDIO, *args))

    def test_a_run_does_not_change_the_presets(self):
        before = copy.deepcopy(script.PRESETS)
        data('--preset', MULTI_BA, '--headphone-style', 'open_back', '--amp-max-vrms', '3')
        data('--preset', RECEIVER, *SESSION)
        self.assertEqual(script.PRESETS, before)


class ListPresetsTest(Case):
    def test_text_has_every_preset_with_its_status(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(re.findall(r'(?m)^  ([a-z0-9-]+) \[([A-Z]+)\]', out),
                         [(name, status) for name, (status, _, _) in EXPECTED.items()])

    def test_text_marks_the_default_and_is_illustrative(self):
        out = call('--list-presets')[1]
        self.assertIn(f'{STUDIO} [PASS] (default):', out)
        self.assertEqual(out.count('(default)'), 1)
        self.assertIn('ILLUSTRATIVE', out)

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        self.assertEqual((code, err), (0, ''))
        listed = strict_json(out)
        self.assertEqual((listed['kind'], listed['default']), ('headphone_amp_presets', STUDIO))
        self.assertEqual([(row['preset'], row['status'], row['exit_code']) for row in listed['presets']],
                         [(name, status, code) for name, (status, code, _) in EXPECTED.items()])

    def test_refuses_a_preset(self):
        self.refused('--list-presets', '--preset', STUDIO, says='--list-presets: cannot be combined with --preset')

    def test_refuses_an_override(self):
        self.refused('--list-presets', '--amp-max-vrms', '2', says='--amp-max-vrms')


class JsonTest(Case):
    def test_top_level_shape(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(list(result), [
                'schema_version', 'kind', 'read_only', 'preset', 'description', 'status', 'exit_code',
                'section_status', 'overrides', 'inputs', 'reports', 'issues', 'recommendations', 'notes'])
            self.assertEqual((result['schema_version'], result['kind'], result['read_only']),
                             (1, 'headphone_amp_verification', True))
            for part in ('section_status', 'inputs', 'reports'):
                self.assertEqual(list(result[part]), ['headphone_drive', 'hearing_dose'])

    def test_notes_shape(self):
        notes = data()['notes']
        self.assertEqual(list(notes), ['illustrative', 'changes', 'not_checked', 'advisor_limits', 'safety'])
        self.assertIn('ILLUSTRATIVE', notes['illustrative'])
        self.assertEqual(notes['safety'], advisor.SAFETY_NOTE)

    def test_output_is_stable(self):
        self.assertEqual(call('--json'), call('--json'))

    def test_the_process_prints_the_same_as_main(self):
        done = run('--preset', DRUMS, '--json')
        self.assertEqual((done.returncode, done.stdout, done.stderr), call('--preset', DRUMS, '--json'))

    def test_recommendations_are_all_of_the_advisor_once(self):
        for name in EXPECTED:
            result = data('--preset', name)
            expected = {advice for report in result['reports'].values() if report
                        for advice in report['recommendations']}
            self.assertEqual(set(result['recommendations']), expected)
            self.assertEqual(len(result['recommendations']), len(expected))

    def test_failures_come_first(self):
        result = data('--preset', RECEIVER, *SESSION[2:], '--listening-level-dba', '101')
        severities = [issue['severity'] for issue in result['issues']]
        self.assertEqual(severities, ['fail'] * severities.count('fail') + ['warn'])
        self.assertEqual(result['recommendations'][0], result['issues'][0]['recommendation'])

    def test_advice_without_an_issue_is_kept(self):
        result = data('--listening-level-dba', '95', '--session-minutes', '1', '--ambient-shop-dba', '100')
        self.assertTrue(any('hearing protection' in advice for advice in result['recommendations']))


class TextTest(Case):
    def test_every_check_and_recommendation_is_printed(self):
        for name in EXPECTED:
            result, printed = data('--preset', name), text('--preset', name)
            for report in filter(None, result['reports'].values()):
                for check in report['checks']:
                    self.assertIn(f"{check['status'].upper()} {check['name']}: {check['message']}", printed)
            for advice in result['recommendations']:
                self.assertIn(advice, printed)

    def test_issues_are_listed(self):
        self.assertIn('Issues: - WARN hearing_dose.niosh_dose - WARN hearing_dose.session_length',
                      text('--preset', LONG))

    def test_no_issues_is_none(self):
        self.assertIn('Issues: - none Recommendations: - none', text())

    def test_section_statuses(self):
        printed = text('--preset', DRUMS)
        self.assertIn('Amplifier match: PASS', printed)
        self.assertIn('Hearing dose: FAIL', printed)

    def test_numbers_of_the_advisor(self):
        report, printed = data('--preset', DONGLE)['reports']['headphone_drive'], text('--preset', DONGLE)
        self.assertIn(f"Limit by voltage {report['voltage_limited_spl_db']:.2f} dB SPL", printed)
        self.assertIn(f"Limit by power {report['power_limited_spl_db']:.2f} dB SPL", printed)
        self.assertIn(f"Maximum SPL {report['max_spl_db']:.2f} dB SPL, limited by power", printed)
        self.assertIn('Damping factor 3.70 ', printed)

    def test_limits_and_illustrative_note(self):
        printed = text()
        self.assertIn(script.ILLUSTRATIVE_NOTE, printed)
        self.assertIn('NOT CHECKED by the advisor', printed)
        self.assertIn(advisor.SAFETY_NOTE, printed)
        for limit in script.ADVISOR_LIMITS:
            self.assertIn(limit, printed)

    def test_lines_are_not_too_long(self):
        for name in EXPECTED:
            self.assertLessEqual(max(map(len, call('--preset', name)[1].splitlines())), script.WIDTH)

    def test_headroom_is_cut_and_not_rounded_up(self):
        printed = text(*UNITY, '--sensitivity-db', '102.9999')
        self.assertIn('Headroom 2.99 dB', printed)
        self.assertIn('OVERALL STATUS: WARN', printed)

    def test_dose_is_rounded_up(self):
        self.assertIn('NIOSH dose 100.01 %',
                      text('--listening-level-dba', '88', '--session-minutes', '240.001'))

    def test_long_times_are_more_than_a_day(self):
        self.assertIn('more than a day to the full dose', text())

    def test_no_output_impedance_is_no_limit(self):
        args = ('--amp-output-impedance-ohm', '0')
        self.assertIsNone(data(*args)['reports']['headphone_drive']['damping_factor'])
        self.assertIn('Damping factor no limit', text(*args))


class OverrideTest(Case):
    def test_headphone_impedance(self):
        self.check_override('headphone_impedance_ohm', 250)

    def test_sensitivity(self):
        self.check_override('sensitivity_db', 101)

    def test_sensitivity_unit(self):
        result = self.check_override('sensitivity_unit', 'db_per_vrms', '--sensitivity-db', '107')
        self.assertEqual(result['reports']['headphone_drive']['sensitivity_db_per_vrms'], 107)

    def test_amp_output_impedance(self):
        result = self.check_override('amp_output_impedance_ohm', 100)
        self.assertEqual(result['status'], 'WARN')

    def test_amp_max_vrms(self):
        self.assertEqual(self.check_override('amp_max_vrms', 0.5)['status'], 'FAIL')

    def test_amp_max_power(self):
        result = self.check_override('amp_max_power_mw', 5)
        self.assertEqual(result['reports']['headphone_drive']['limited_by'], 'power')

    def test_target_peak(self):
        self.assertEqual(self.check_override('target_peak_spl_db', 125)['status'], 'FAIL')

    def test_driver_type(self):
        self.assertEqual(self.check_override('driver_type', 'planar', preset=RECEIVER)['status'], 'PASS')

    def test_listening_level(self):
        self.assertEqual(self.check_override('listening_level_dba', 95)['status'], 'FAIL')

    def test_session_minutes(self):
        self.assertEqual(self.check_override('session_minutes', 300)['status'], 'WARN')

    def test_headphone_style(self):
        result = self.check_override('headphone_style', 'iem_silicone')
        self.assertEqual(result['reports']['hearing_dose']['inputs']['passive_isolation_db'],
                         advisor.STYLE_ISOLATION_DB['iem_silicone'])

    def test_ambient(self):
        result = self.check_override('ambient_shop_dba', 90)
        self.assertEqual(check_status(result, 'hearing_dose', 'shop_noise'), 'warn')

    def test_passive_isolation(self):
        result = self.check_override('passive_isolation_db', 30)
        self.assertEqual(result['reports']['hearing_dose']['bleed_dba'], 20)

    def test_every_field_of_the_advisor_has_an_option(self):
        self.assertEqual(set(script.OPTIONS['headphone_drive']), set(advisor._DRIVE_FIELDS))
        self.assertEqual(set(script.OPTIONS['hearing_dose']), set(advisor._DOSE_FIELDS))

    def test_only_the_given_value_changes(self):
        result = data('--amp-max-vrms', '3')
        self.assertEqual(result['inputs'], {
            'headphone_drive': {**script.PRESETS[STUDIO]['headphone_drive'], 'amp_max_vrms': 3},
            'hearing_dose': script.PRESETS[STUDIO]['hearing_dose']})

    def test_all_overrides_together(self):
        drive = {'headphone_impedance_ohm': 50.0, 'sensitivity_db': 115.0, 'sensitivity_unit': 'db_per_vrms',
                 'amp_output_impedance_ohm': 3.0, 'amp_max_vrms': 1.2, 'amp_max_power_mw': 25.0,
                 'target_peak_spl_db': 108.0, 'driver_type': 'balanced_armature'}
        dose = {'listening_level_dba': 82.0, 'session_minutes': 100.0, 'headphone_style': 'iem_foam',
                'ambient_shop_dba': 70.0, 'passive_isolation_db': 22.0}
        args = [item for name, value in {**drive, **dose}.items()
                for item in ('--' + name.replace('_', '-'), value)]
        result = data('--preset', DONGLE, *args)
        self.assertEqual(result['inputs'], {'headphone_drive': drive, 'hearing_dose': dose})
        self.assertEqual(result['notes']['changes'], [])

    def test_equals_sign_and_exponent(self):
        self.assertEqual(data('--amp-max-vrms=25e-1')['overrides'], {'amp_max_vrms': 2.5})

    def test_power_none_removes_the_limit(self):
        result = data('--amp-max-power-mw', 'none')
        report = result['reports']['headphone_drive']
        self.assertEqual(result['overrides'], {'amp_max_power_mw': None})
        self.assertIsNone(report['power_limited_spl_db'])
        printed = text('--amp-max-power-mw', 'none')
        self.assertIn('--amp-max-power-mw = none', printed)
        self.assertIn('Limit by power not stated', printed)

    def test_kept_power_limit_is_noted(self):
        for args in (('--headphone-impedance-ohm', '32'), ('--amp-max-vrms', '2'),
                     ('--amp-output-impedance-ohm', '2')):
            self.assertIn('Note: The power limit of 200 mW is still that of the preset', text(*args))

    def test_no_power_note_without_a_reason(self):
        for args in (('--headphone-impedance-ohm', '32', '--amp-max-power-mw', '100'), ('--driver-type', 'planar'),
                     ('--preset', HIGH_250, '--headphone-impedance-ohm', '32')):
            self.assertEqual(data(*args)['notes']['changes'], [])

    def test_sensitivity_alone_keeps_the_unit_of_the_preset_and_says_so(self):
        result = data('--preset', HISS, '--sensitivity-db', '120')
        self.assertEqual(result['reports']['headphone_drive']['sensitivity_db_per_vrms'], 120)
        self.assertEqual(result['notes']['changes'],
                         ['--sensitivity-db is read as db_per_vrms, the unit of the preset.'])

    def test_another_style_drops_the_isolation_of_the_preset(self):
        result = data('--preset', MULTI_BA, '--headphone-style', 'open_back')
        self.assertNotIn('passive_isolation_db', result['inputs']['hearing_dose'])
        self.assertEqual(result['reports']['hearing_dose']['inputs']['passive_isolation_db'], 2)
        self.assertIn('isolation of the preset was dropped', result['notes']['changes'][0])

    def test_the_same_style_keeps_the_isolation(self):
        result = data('--preset', MULTI_BA, '--headphone-style', 'iem_foam')
        self.assertEqual(result['inputs']['hearing_dose']['passive_isolation_db'], 25)
        self.assertEqual(result['notes']['changes'], [])

    def test_another_style_with_a_given_isolation(self):
        result = data('--preset', MULTI_BA, '--headphone-style', 'closed_back', '--passive-isolation-db', '10')
        self.assertEqual(result['inputs']['hearing_dose']['passive_isolation_db'], 10)
        self.assertEqual(result['notes']['changes'], [])


class DoseSectionTest(Case):
    def test_not_evaluated_without_a_session(self):
        for name in (RECEIVER, DONGLE):
            result = data('--preset', name)
            for part in ('inputs', 'reports', 'section_status'):
                self.assertIsNone(result[part]['hearing_dose'])
            self.assertIn('Hearing dose: not evaluated', text('--preset', name))

    def test_drive_options_do_not_start_it(self):
        self.assertIsNone(data('--preset', RECEIVER, '--amp-max-vrms', '2')['reports']['hearing_dose'])

    def test_dose_options_start_it(self):
        result = data('--preset', RECEIVER, *SESSION)
        given = {'listening_level_dba': 75, 'session_minutes': 60, 'headphone_style': 'iem_foam'}
        self.assertEqual(result['inputs']['hearing_dose'], given)
        self.assertEqual(result['reports']['hearing_dose'], advisor.evaluate_hearing_dose(given))
        self.assertIn('Hearing dose: PASS', text('--preset', RECEIVER, *SESSION))

    def test_incomplete_session_is_refused_with_what_is_missing(self):
        self.refused('--preset', RECEIVER, '--session-minutes', '60',
                     says='has no session; add --listening-level-dba and --headphone-style')

    def test_optional_dose_option_alone_is_refused(self):
        self.refused('--preset', DONGLE, '--ambient-shop-dba', '60', says='--ambient-shop-dba: preset')

    def test_a_failing_session_decides(self):
        result = data('--preset', RECEIVER, *SESSION[2:], '--listening-level-dba', '100')
        self.assertEqual((result['section_status'], result['status'], result['exit_code']),
                         ({'headphone_drive': 'WARN', 'hearing_dose': 'FAIL'}, 'FAIL', 1))


class InvalidInputTest(Case):
    def test_unknown_preset(self):
        self.refused('--preset', 'no-such-preset', says='--preset')

    def test_unknown_flag(self):
        self.refused('--no-such-flag', says='unrecognized arguments')

    def test_positional_argument(self):
        self.refused('headphones', says='unrecognized arguments')

    def test_abbreviated_flag(self):
        self.refused('--pres', STUDIO)

    def test_missing_value(self):
        self.refused('--preset', STUDIO, '--amp-max-vrms', says='expected one argument')

    def test_line_break_in_an_argument_stays_on_one_line(self):
        self.refused('--no\nsuch\x1bflag')

    def numbers(self):
        for section, options in script.OPTIONS.items():
            limits = {'headphone_drive': advisor.DRIVE_LIMITS, 'hearing_dose': advisor.DOSE_LIMITS}[section]
            for name in options:
                if name in limits:
                    yield '--' + name.replace('_', '-'), name, section, limits[name]

    def test_there_are_ten_numbers(self):
        self.assertEqual(len(list(self.numbers())), 10)

    def test_not_a_number(self):
        for option, *_ in self.numbers():
            for value in ('abc', '', '1,5', '1_000', '0x10', '٣'):
                with self.subTest(option=option, value=value):
                    self.refused(option, value, says=option)

    def test_nan(self):
        for option, *_ in self.numbers():
            for value in ('nan', 'NaN', '-nan'):
                with self.subTest(option=option, value=value):
                    self.refused(f'{option}={value}', says='is not a finite number')

    def test_infinity(self):
        for option, *_ in self.numbers():
            for value in ('inf', '-inf', 'Infinity', '1e999'):
                with self.subTest(option=option, value=value):
                    self.refused(f'{option}={value}', says=option)

    def test_negative_infinity_as_a_separate_argument(self):
        self.refused('--sensitivity-db', '-inf')

    def test_above_the_range(self):
        for option, _, _, (_, high) in self.numbers():
            with self.subTest(option=option):
                self.refused(option, high + 0.01, says='is not from')

    def test_below_the_range(self):
        for option, _, _, (low, _) in self.numbers():
            with self.subTest(option=option):
                self.refused(option, low - 0.001, says='is not from')

    def test_the_ends_of_the_range_are_allowed(self):
        for option, name, section, limits in self.numbers():
            for value in limits:
                with self.subTest(option=option, value=value):
                    result = data(f'{option}={value}')
                    self.assertEqual(result['reports'][section]['inputs'][name], value)

    def test_none_is_only_for_the_power(self):
        for option, name, *_ in self.numbers():
            if name != 'amp_max_power_mw':
                self.refused(option, 'none', says='is not a finite number')

    def test_bad_sensitivity_unit(self):
        self.refused('--sensitivity-db', '100', '--sensitivity-unit', 'db_per_w', says='--sensitivity-unit')

    def test_sensitivity_unit_needs_the_sensitivity(self):
        self.refused('--sensitivity-unit', 'db_per_vrms', says='needs --sensitivity-db')

    def test_bad_driver_type(self):
        self.refused('--driver-type', 'electrostatic', says='--driver-type')

    def test_bad_headphone_style(self):
        self.refused('--headphone-style', 'on_ear', says='--headphone-style')

    def test_a_refusal_of_the_advisor_is_an_error(self):
        # The options have the limits of the advisor, so only a stub can still refuse here.
        error = advisor.HeadphoneMonitorAdvisorError('spec: refused')
        with mock.patch.object(advisor, 'evaluate_headphone_drive', side_effect=error):
            self.refused(says='error: spec: refused')

    def test_the_process_exits_with_2(self):
        done = run('--amp-max-vrms', 'nan')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')


class DriveBoundaryTest(Case):
    def damping(self, source, driver='dynamic'):
        result = data('--amp-output-impedance-ohm', source, '--driver-type', driver)
        return (result['reports']['headphone_drive']['damping_factor'],
                check_status(result, 'headphone_drive', 'damping_factor'))

    def test_damping_factor_of_exactly_8_passes(self):
        self.assertEqual(self.damping(10), (8, 'pass'))

    def test_damping_factor_just_below_8_warns(self):
        factor, status = self.damping(10.001)
        self.assertLess(factor, 8)
        self.assertEqual(status, 'warn')

    def test_low_damping_warns_for_balanced_armature(self):
        self.assertEqual(self.damping(20, 'balanced_armature'), (4, 'warn'))

    def test_low_damping_passes_for_planar(self):
        self.assertEqual(self.damping(20, 'planar'), (4, 'pass'))

    def headroom(self, sensitivity):
        result = data(*UNITY, '--sensitivity-db', sensitivity)
        self.assertEqual(result['status'].lower(), check_status(result, 'headphone_drive', 'headroom'))
        return result['reports']['headphone_drive']['headroom_db'], result['status'], result['exit_code']

    def test_headroom_of_exactly_0_warns(self):
        self.assertEqual(self.headroom(100), (0, 'WARN', 0))

    def test_headroom_just_below_0_fails(self):
        self.assertEqual(self.headroom(99.999), (-0.001, 'FAIL', 1))

    def test_headroom_of_exactly_3_passes(self):
        self.assertEqual(self.headroom(103), (3, 'PASS', 0))

    def test_headroom_just_below_3_warns(self):
        self.assertEqual(self.headroom(102.999), (2.999, 'WARN', 0))

    def test_sensitivity_of_exactly_110_warns(self):
        self.assertEqual(check_status(data('--sensitivity-db', 110), 'headphone_drive', 'noise_floor'), 'warn')

    def test_sensitivity_just_below_110_passes(self):
        self.assertEqual(check_status(data('--sensitivity-db', 109.999), 'headphone_drive', 'noise_floor'), 'pass')

    def test_110_db_per_vrms_at_32_ohm_is_no_hiss(self):
        result = data('--preset', HISS, '--sensitivity-db', 110)
        self.assertEqual(check_status(result, 'headphone_drive', 'noise_floor'), 'pass')


class DoseBoundaryTest(Case):
    def dose(self, level, minutes):
        result = data('--listening-level-dba', level, '--session-minutes', minutes)
        return result['reports']['hearing_dose']['niosh_dose_pct'], result['status'], result['exit_code']

    def test_exactly_50_percent_passes(self):
        self.assertEqual(self.dose(88, 120), (50, 'PASS', 0))

    def test_just_above_50_percent_warns(self):
        self.assertEqual(self.dose(88, 120.01)[1:], ('WARN', 0))

    def test_exactly_100_percent_warns(self):
        self.assertEqual(self.dose(88, 240), (100, 'WARN', 0))

    def test_just_above_100_percent_fails(self):
        self.assertEqual(self.dose(91, 120.01)[1:], ('FAIL', 1))

    def test_100_dba_fails_even_when_short(self):
        dose, status, code = self.dose(100, 1)
        self.assertLess(dose, 50)
        self.assertEqual((status, code), ('FAIL', 1))

    def test_just_below_100_dba_for_a_short_time_passes(self):
        self.assertEqual(self.dose(99.9, 1)[1:], ('PASS', 0))

    def test_play_cap_of_exactly_240_min_passes(self):
        self.assertEqual(self.dose(75, 240)[1:], ('PASS', 0))

    def test_more_than_240_min_warns(self):
        self.assertEqual(self.dose(75, 240.1)[1:], ('WARN', 0))

    def test_shop_noise_margin(self):
        for ambient, status in ((82, 'pass'), (82.1, 'warn')):      # 78 dBA of music, 14 dB of isolation
            result = data('--ambient-shop-dba', ambient)
            self.assertEqual(check_status(result, 'hearing_dose', 'shop_noise'), status)


class SensitivityUnitTest(Case):
    def test_both_units_describe_the_same_headphones(self):
        first = data('--preset', HIGH_300, '--sensitivity-db', '97', '--sensitivity-unit', 'db_per_mw')
        per_vrms = first['reports']['headphone_drive']['sensitivity_db_per_vrms']
        second = data('--preset', HIGH_300, '--sensitivity-db', per_vrms, '--sensitivity-unit', 'db_per_vrms')
        for field in ('sensitivity_db_per_mw', 'sensitivity_db_per_vrms', 'max_spl_db', 'headroom_db'):
            self.assertAlmostEqual(first['reports']['headphone_drive'][field],
                                   second['reports']['headphone_drive'][field], places=5)
        self.assertEqual(first['status'], second['status'])

    def test_units_are_equal_at_1000_ohm(self):
        report = data(*UNITY, '--sensitivity-db', '104')['reports']['headphone_drive']
        self.assertEqual((report['sensitivity_db_per_mw'], report['sensitivity_db_per_vrms']), (104, 104))

    def test_the_wrong_unit_changes_the_verdict(self):
        args = ('--preset', HIGH_250, '--headphone-impedance-ohm', '32', '--sensitivity-db', '102')
        self.assertEqual(check_status(data(*args), 'headphone_drive', 'headroom'), 'pass')
        self.assertEqual(data(*args, '--sensitivity-unit', 'db_per_vrms')['status'], 'FAIL')
        difference = [data(*args, '--sensitivity-unit', unit)['reports']['headphone_drive']['max_spl_db']
                      for unit in advisor.SENSITIVITY_UNITS]
        self.assertAlmostEqual(difference[0] - difference[1], 14.9485, places=4)

    def test_text_shows_both_units(self):
        self.assertIn('Stated sensitivity 128 db_per_vrms Sensitivity 113.05 dB/mW = 128.00 dB/Vrms',
                      text('--preset', HISS))


class AdvisorTest(Case):
    def test_reports_equal_direct_calls_with_the_preset(self):
        for name in EXPECTED:
            for section, function in DIRECT.items():
                payload = script.PRESETS[name][section]
                with self.subTest(preset=name, section=section):
                    self.assertEqual(data('--preset', name)['reports'][section], payload and function(payload))

    def test_the_audit_of_the_advisor_agrees(self):
        for name in EXPECTED:
            result = data('--preset', name)
            audit = advisor.audit_headphone_monitor_plan(result['inputs'])
            self.assertEqual(audit['status'].upper(), result['status'])
            for section, report in result['reports'].items():
                self.assertEqual(audit['sections'][section], report)

    def test_overall_is_the_worst_section(self):
        order = ['PASS', 'WARN', 'FAIL']
        for name in EXPECTED:
            result = data('--preset', name)
            given = [status for status in result['section_status'].values() if status]
            self.assertEqual(result['status'], max(given, key=order.index))

    def test_each_function_is_called_once_with_the_inputs(self):
        with mock.patch.object(advisor, 'evaluate_headphone_drive', wraps=advisor.evaluate_headphone_drive) as drive, \
                mock.patch.object(advisor, 'evaluate_hearing_dose', wraps=advisor.evaluate_hearing_dose) as dose:
            result = script.verify(STUDIO, {'amp_max_vrms': 3.0})
        drive.assert_called_once_with({**script.PRESETS[STUDIO]['headphone_drive'], 'amp_max_vrms': 3.0})
        dose.assert_called_once_with(script.PRESETS[STUDIO]['hearing_dose'])
        self.assertEqual(result['inputs']['headphone_drive']['amp_max_vrms'], 3.0)

    def test_the_dose_is_not_called_without_a_session(self):
        with mock.patch.object(advisor, 'evaluate_hearing_dose') as dose:
            script.verify(RECEIVER)
        dose.assert_not_called()

    def test_the_verdict_and_numbers_are_taken_from_the_advisor(self):
        fake = {**advisor.evaluate_headphone_drive(script.PRESETS[STUDIO]['headphone_drive']),
                'status': 'fail', 'headroom_db': -42.0}
        with mock.patch.object(advisor, 'evaluate_headphone_drive', return_value=fake):
            code, out, _ = call()
        self.assertEqual(code, 1)
        self.assertIn('OVERALL STATUS: FAIL', out)
        self.assertIn('-42.00 dB', out)


class SourceTest(Case):
    def test_imports_only_the_standard_library_and_the_advisor(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
                if node.module == 'garage_audio':
                    self.assertEqual([alias.name for alias in node.names], ['headphone_monitor_advisor'])
        self.assertIn('garage_audio', found)
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))

    def test_no_formula_of_its_own(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'math'}
        self.assertLessEqual(used, {'ceil', 'floor'})       # only to cut a number for the text
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.Pow)])

    def test_writes_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            before = sorted(SCRIPT.parent.rglob('*'))
            for args in ((), ('--json',), ('--list-presets',), ('--preset', DRUMS)):
                run(*args, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual(sorted(SCRIPT.parent.rglob('*')), before)

    def test_opens_no_file_and_no_socket(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            self.assertEqual(call('--preset', HISS)[0], 0)

    def test_runs_from_another_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(run('--preset', HIGH_300, cwd=folder).stdout, call('--preset', HIGH_300)[1])


class HelpTest(Case):
    def test_help_lists_the_exit_statuses(self):
        for flag in ('-h', '--help'):
            code, out, err = call(flag)
            self.assertEqual((code, err), (0, ''))
            self.assertRegex(out, r'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')

    def test_help_lists_every_option_and_preset(self):
        out = call('--help')[1]
        for name in script.FIELDS:
            self.assertIn('--' + name.replace('_', '-'), out)
        for name in EXPECTED:
            self.assertIn(f'  {name}: ', out)
        for flag in ('--preset', '--list-presets', '--json'):
            self.assertIn(flag, out)

    def test_help_says_when_the_dose_is_evaluated(self):
        self.assertIn('Evaluated only if the preset has a session', call('--help')[1])


if __name__ == '__main__':
    unittest.main()
