"""Tests of verify_driver_limits.py. No network, no audio, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/driver-excursion/test_driver_limits.py -v
"""
import ast
import contextlib
import copy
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
SCRIPT = HERE / 'verify_driver_limits.py'

sys.dont_write_bytecode = True      # before the script is loaded
module_spec = importlib.util.spec_from_file_location('verify_driver_limits', SCRIPT)
verifier = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(verifier)    # also puts the root of the repository on sys.path

from garage_audio import driver_excursion_advisor as advisor  # noqa: E402

SEALED, PROTECTED, UNLOADED, CHUFFING, THERMAL = (
    'sealed-12in-garage-sub', 'ported-15in-protected', 'ported-unloaded-no-hpf-fail', 'undersized-port-chuff-fail',
    'long-session-thermal-warn')
EXPECTED = {SEALED: ('PASS', 0), PROTECTED: ('PASS', 0), UNLOADED: ('FAIL', 1), CHUFFING: ('FAIL', 1),
            THERMAL: ('WARN', 0)}
ADVISOR_EXPECTED = {'bookshelf_6_5_45hz_no_hpf': 'FAIL', 'bookshelf_6_5_80hz_hpf': 'PASS',
                    'sub_12_ported_3in_port': 'WARN', 'sub_12_ported_4in_port': 'PASS'}
KEYS = {'schema_version', 'applied', 'live_sound_changed', 'preset', 'about', 'status', 'exit_code', 'overrides',
        'inputs', 'advisor', 'cross_checks', 'cross_checks_agree', 'thresholds', 'notes', 'limits', 'safety_note'}


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = verifier.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=ROOT):
    """The script in a process of its own."""
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


def strict_json(text):
    return json.loads(text, parse_constant=no_constants)


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status=None, start='--preset'):
        """The JSON result, after the checks that hold for every result."""
        code, out, err = call(start, preset, '--json', *arguments)
        self.assertEqual(err, '')
        result = strict_json(out)
        self.assertEqual(set(result), KEYS)
        self.assertEqual(code, 1 if result['status'] == 'FAIL' else 0)
        self.assertEqual(result['exit_code'], code)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(result['status'], result['advisor']['status'].upper())
        self.assertEqual(result['advisor'], advisor.audit_driver_stress(**result['inputs']))
        self.assertEqual([check for check in result['cross_checks'] if check['agrees'] is not True], [])
        self.assertIs(result['cross_checks_agree'], True)
        if status:
            self.assertEqual(result['status'], status)
        return result

    def levels(self, *arguments, **options):
        """{name of the check: its status}"""
        checks = self.report(*arguments, **options)['advisor']['checks']
        return {check['name']: check['status'] for check in checks}

    def refused(self, *arguments, naming=''):
        """Both output modes refuse with one line on stderr and nothing on stdout."""
        for output in ((), ('--json',)):
            code, out, err = call(*arguments, *output)
            self.assertEqual((code, out), (2, ''), arguments)
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
            self.assertIn(naming, err)


class Presets(Case):
    def bad_checks(self, preset):
        return {name: level for name, level in self.levels(preset).items() if level != 'pass'}

    def test_the_presets_are_the_expected_ones(self):
        self.assertEqual({name: preset['expected'] for name, preset in verifier.PRESETS.items()},
                         {name: status for name, (status, _) in EXPECTED.items()})

    def test_every_status_and_exit_code(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                self.assertEqual(self.report(preset, status=status)['exit_code'], code)
                self.assertEqual(call('--preset', preset)[0], code)

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', SEALED))
        self.assertEqual(strict_json(call('--json')[1])['preset'], SEALED)

    def test_sealed_passes_everything_and_has_no_port(self):
        self.assertEqual(self.bad_checks(SEALED), {})
        self.assertIsNone(self.report(SEALED)['advisor']['port_velocity'])

    def test_protected_passes_and_plays_above_the_subsonic_limit(self):
        self.assertEqual(self.bad_checks(PROTECTED), {})
        inputs = self.report(PROTECTED)['inputs']
        self.assertGreaterEqual(inputs['frequency_hz'], advisor.SUBSONIC_FACTOR * inputs['fb_hz'])

    def test_protected_plays_above_its_recommended_highpass(self):
        result = self.report(PROTECTED)
        self.assertLess(result['advisor']['protection']['highpass_hz'], result['inputs']['frequency_hz'])

    def test_unloaded_fails_beyond_both_excursion_limits(self):
        self.assertEqual(self.bad_checks(UNLOADED), {'excursion': 'fail', 'mechanical_limit': 'fail',
                                                     'port_velocity': 'fail', 'tuning': 'warn'})

    def test_unloaded_differs_from_protected_only_in_the_frequency(self):
        protected, unloaded = (verifier.PRESETS[name]['values'] for name in (PROTECTED, UNLOADED))
        self.assertEqual({**protected, 'frequency_hz': 15.0}, unloaded)
        self.assertLess(15.0, advisor.SUBSONIC_FACTOR * unloaded['fb_hz'])

    def test_unloaded_passes_with_the_highpass_back(self):
        self.report(UNLOADED, '--frequency', 25, status='PASS')

    def test_unloaded_has_its_own_note(self):
        self.assertIn(verifier.UNLOADED_NOTE, self.report(UNLOADED)['notes'])
        for preset in (SEALED, PROTECTED, CHUFFING):
            self.assertNotIn(verifier.UNLOADED_NOTE, self.report(preset)['notes'])

    def test_chuffing_fails_for_the_port_only(self):
        self.assertEqual(self.bad_checks(CHUFFING), {'port_velocity': 'fail'})
        self.assertGreaterEqual(self.report(CHUFFING)['advisor']['port_velocity']['peak_velocity_mps'],
                                advisor.PORT_FAIL_MPS)

    def test_chuffing_passes_with_the_recommended_count(self):
        count = self.report(CHUFFING)['advisor']['port_velocity']['recommended_port']['min_count']
        self.report(CHUFFING, '--port-count', count, status='PASS')
        self.assertEqual(self.levels(CHUFFING, '--port-count', count - 1)['port_velocity'], 'warn')

    def test_thermal_warns_for_the_heat_only(self):
        self.assertEqual(self.bad_checks(THERMAL), {'thermal_power': 'warn', 'power_compression': 'warn'})
        thermal = self.report(THERMAL)['advisor']['thermal']
        self.assertLessEqual(thermal['continuous_power_w'], thermal['rated_power_w'])
        self.assertLess(thermal['coil_c'], advisor.COIL_FAIL_C)
        self.assertGreaterEqual(thermal['compression_db'], advisor.COMPRESSION_WARN_DB)

    def test_advisor_presets(self):
        self.assertEqual(set(ADVISOR_EXPECTED), set(advisor.PRESETS))
        for preset, status in ADVISOR_EXPECTED.items():
            with self.subTest(preset):
                self.report(preset, start='--advisor-preset', status=status)

    def test_advisor_preset_equals_the_preset_of_the_audit(self):
        for preset in advisor.PRESETS:
            direct = advisor.audit_driver_stress(preset=preset)
            direct['inputs']['preset'] = None       # the script passes the values, not the name
            self.assertEqual(self.report(preset, start='--advisor-preset')['advisor'], direct)

    def test_advisor_preset_takes_overrides(self):
        self.report('sub_12_ported_3in_port', '--port-diameter', 101.6, start='--advisor-preset', status='PASS')

    def test_the_docstring_names_every_preset_with_its_status(self):
        for preset, (status, _) in EXPECTED.items():
            self.assertRegex(verifier.__doc__, rf'\* {preset}(?: \(default\))?: {status}\.')


class Listing(Case):
    def test_text(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for line, (preset, (status, _)) in zip(out.splitlines(), EXPECTED.items()):
            self.assertEqual(line.split()[:2], [preset, status])

    def test_text_marks_the_default(self):
        self.assertEqual([line.split()[0] for line in call('--list-presets')[1].splitlines() if '(default)' in line],
                         [SEALED])

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        self.assertEqual((code, err), (0, ''))
        listed = strict_json(out)
        self.assertEqual({item['preset']: item['expected_status'] for item in listed['presets']},
                         {name: status for name, (status, _) in EXPECTED.items()})
        self.assertEqual([item['preset'] for item in listed['presets'] if item['default']], [SEALED])
        self.assertEqual(listed['advisor_presets'], list(advisor.PRESETS))

    def test_json_values_can_be_audited(self):
        for item in strict_json(call('--list-presets', '--json')[1])['presets']:
            self.assertEqual(advisor.audit_driver_stress(**item['values'])['status'].upper(), item['expected_status'])

    def test_does_not_take_a_value_or_a_preset(self):
        self.refused('--list-presets', '--xmax', 5, naming='--xmax')
        self.refused('--list-presets', '--preset', SEALED, naming='not allowed')


class Overrides(Case):
    def same(self, option, value, field, preset=PROTECTED):
        """The option changes exactly this input. Returns the audits before and after."""
        before, after = self.report(preset), self.report(preset, option, value)
        self.assertNotEqual(before['inputs'].get(field), value)
        self.assertEqual(after['inputs'], {**before['inputs'], field: value})
        self.assertEqual((before['overrides'], after['overrides']), ({}, {field: value}))
        return before['advisor'], after['advisor']

    def test_sd(self):
        before, after = self.same('--sd-cm2', 415.0, 'sd_cm2')
        self.assertAlmostEqual(after['excursion']['x_peak_mm'], 2 * before['excursion']['x_peak_mm'], places=5)

    def test_nominal_diameter_replaces_sd(self):
        result = self.report(SEALED, '--nominal-diameter', 15)
        self.assertNotIn('sd_cm2', result['inputs'])
        self.assertAlmostEqual(result['advisor']['excursion']['sd_cm2'], advisor.piston_area(15), places=5)
        self.assertIn('cone_area_cm2', [check['name'] for check in result['cross_checks']])

    def test_xmax(self):
        before, after = self.same('--xmax', 7.0, 'xmax_mm')
        self.assertAlmostEqual(after['excursion']['xmax_utilization_pct'],
                               2 * before['excursion']['xmax_utilization_pct'], places=5)

    def test_xmech(self):
        before, after = self.same('--xmech', 44.0, 'xmech_mm')
        self.assertAlmostEqual(after['excursion']['xmech_utilization_pct'],
                               before['excursion']['xmech_utilization_pct'] / 2, places=5)

    def test_spl(self):
        before, after = self.same('--spl', 82.0, 'target_spl_db')
        self.assertAlmostEqual(after['excursion']['x_peak_mm'], before['excursion']['x_peak_mm'] / 10, places=5)

    def test_frequency(self):
        before, after = self.same('--frequency', 50.0, 'frequency_hz')
        self.assertAlmostEqual(after['excursion']['x_peak_mm'], before['excursion']['x_peak_mm'] / 4, places=5)

    def test_loading(self):
        before, after = self.same('--loading', 'free_field', 'loading')
        self.assertAlmostEqual(after['excursion']['x_peak_mm'], 2 * before['excursion']['x_peak_mm'], places=5)

    def test_fb(self):
        before, after = self.same('--fb', 20.0, 'fb_hz')
        self.assertLess(after['port_velocity']['peak_velocity_mps'], before['port_velocity']['peak_velocity_mps'])

    def test_port_diameter(self):
        before, after = self.same('--port-diameter', 250.0, 'port_diameter_mm')
        self.assertAlmostEqual(after['port_velocity']['peak_velocity_mps'],
                               before['port_velocity']['peak_velocity_mps'] / 4, places=5)

    def test_port_count(self):
        before, after = self.same('--port-count', 2, 'port_count')
        self.assertAlmostEqual(after['port_velocity']['port_area_cm2'],
                               2 * before['port_velocity']['port_area_cm2'], places=5)

    def test_port_area_replaces_diameter_and_count(self):
        result = self.report(PROTECTED, '--port-area', 300)
        self.assertFalse({'port_diameter_mm', 'port_count'} & set(result['inputs']))
        self.assertEqual(result['advisor']['port_velocity']['port_area_cm2'], 300)

    def test_power(self):
        before, after = self.same('--power', 240.0, 'continuous_power_w')
        self.assertEqual(after['thermal']['coil_rise_c'], 2 * before['thermal']['coil_rise_c'])

    def test_rated_power(self):
        before, after = self.same('--rated-power', 800.0, 'rated_power_w')
        self.assertEqual(after['thermal']['coil_rise_c'], before['thermal']['coil_rise_c'] / 2)

    def test_ambient(self):
        before, after = self.same('--ambient', -10.0, 'ambient_c')
        self.assertEqual(after['thermal']['coil_c'], before['thermal']['coil_c'] - 30)
        self.assertLess(after['port_velocity']['speed_of_sound_mps'], before['port_velocity']['speed_of_sound_mps'])

    def test_coil_rise(self):
        _, after = self.same('--coil-rise', 200.0, 'rated_coil_rise_c')
        self.assertEqual(after['thermal']['coil_rise_c'], 60)

    def test_coil(self):
        before, after = self.same('--coil', 'aluminum', 'coil_material')
        self.assertGreater(after['thermal']['compression_db'], before['thermal']['compression_db'])

    def test_enclosure_sealed_drops_the_port(self):
        result = self.report(CHUFFING, '--enclosure', 'sealed', status='PASS')
        self.assertFalse({'fb_hz', 'port_diameter_mm', 'port_count', 'port_area_cm2'} & set(result['inputs']))
        self.assertIsNone(result['advisor']['port_velocity'])

    def test_enclosure_ported_with_its_port(self):
        result = self.report(SEALED, '--enclosure', 'ported', '--fb', 28, '--port-diameter', 100)
        self.assertEqual(result['advisor']['port_velocity']['port_count'], 1)

    def test_every_option_is_a_parameter_of_the_audit(self):
        parameters = set(advisor.audit_driver_stress.__kwdefaults__) - {'preset'}
        self.assertEqual(set(verifier.OPTIONS), parameters)

    def test_several_at_once(self):
        result = self.report(SEALED, '--spl', 95, '--xmax', 10, '--coil', 'aluminum')
        self.assertEqual(result['overrides'], {'target_spl_db': 95.0, 'xmax_mm': 10.0, 'coil_material': 'aluminum'})

    def test_an_override_does_not_change_the_preset(self):
        before = copy.deepcopy(verifier.PRESETS)
        self.report(PROTECTED, '--port-area', 300, '--nominal-diameter', 15)
        self.assertEqual(verifier.PRESETS, before)

    def test_stale_power_note_when_level_or_driver_overridden_without_power(self):
        self.assertNotIn(verifier.STALE_POWER_NOTE, self.report(SEALED)['notes'])
        for args in (('--spl', 104, '--frequency', 40), ('--nominal-diameter', 6.5), ('--loading', 'free_field')):
            with self.subTest(args):
                self.assertIn(verifier.STALE_POWER_NOTE, self.report(SEALED, *args)['notes'])
        self.assertNotIn(verifier.STALE_POWER_NOTE,
                         self.report(SEALED, '--spl', 104, '--frequency', 40, '--power', 240)['notes'])

    def test_equals_sign_form(self):
        self.assertEqual(call('--ambient=-10'), call('--ambient', '-10'))


class Boundaries(Case):
    def setUp(self):
        values = verifier.PRESETS[SEALED]['values']
        self.x_peak = advisor.excursion_for_spl(values['target_spl_db'], values['frequency_hz'], values['sd_cm2'])

    def test_exactly_80_percent_of_xmax_warns(self):
        self.assertEqual(self.levels(SEALED, '--xmax', self.x_peak / 0.8)['excursion'], 'warn')

    def test_just_below_80_percent_of_xmax_passes(self):
        self.assertEqual(self.levels(SEALED, '--xmax', self.x_peak / 0.799)['excursion'], 'pass')

    def test_exactly_xmax_warns_and_above_fails(self):
        self.assertEqual(self.levels(SEALED, '--xmax', self.x_peak)['excursion'], 'warn')
        self.assertEqual(self.levels(SEALED, '--xmax', self.x_peak / 1.001)['excursion'], 'fail')

    def test_exactly_xmech_passes_that_check_and_above_fails(self):
        for share, expected in ((1, 'pass'), (1.001, 'fail')):
            limit = self.x_peak / share
            self.assertEqual(self.levels(SEALED, '--xmax', limit, '--xmech', limit)['mechanical_limit'], expected)

    def test_exactly_the_subsonic_limit_passes(self):
        self.assertEqual(self.levels(PROTECTED, '--frequency', 22.4)['tuning'], 'pass')
        self.assertEqual(self.levels(PROTECTED, '--frequency', 22.3)['tuning'], 'warn')

    def test_port_velocity_limits(self):
        velocity = self.report(PROTECTED, '--port-area', 100)['advisor']['port_velocity']['peak_velocity_mps']
        for limit, below, above in ((advisor.PORT_WARN_MPS, 'pass', 'warn'), (advisor.PORT_FAIL_MPS, 'warn', 'fail')):
            for share, expected in ((0.999, below), (1.001, above)):
                area = 100 * velocity / (limit * share)
                self.assertEqual(self.levels(PROTECTED, '--port-area', area)['port_velocity'], expected)

    def test_the_mach_limit_comes_first_in_the_cold(self):
        velocity = self.report(PROTECTED, '--port-area', 100)['advisor']['port_velocity']['peak_velocity_mps']
        area = 100 * velocity / 16.8
        self.assertEqual(self.levels(PROTECTED, '--port-area', area, '--ambient', 20)['port_velocity'], 'pass')
        self.assertEqual(self.levels(PROTECTED, '--port-area', area, '--ambient', 0)['port_velocity'], 'warn')

    def test_power_limits(self):
        for power, expected in ((239, 'pass'), (240, 'warn'), (300, 'warn'), (301, 'fail')):
            self.assertEqual(self.levels(SEALED, '--power', power)['thermal_power'], expected, power)

    def test_coil_at_200_degrees_fails(self):
        for ambient, expected in ((49, 'pass'), (50, 'fail')):
            self.assertEqual(self.levels(SEALED, '--power', 300, '--ambient', ambient)['coil_temperature'], expected)

    def test_compression_warns_without_a_high_duty(self):
        levels = self.levels(SEALED, '--power', 200, '--coil-rise', 240, status='WARN')
        self.assertEqual((levels['thermal_power'], levels['power_compression']), ('pass', 'warn'))

    def test_the_limits_themselves_are_valid(self):
        for field, (option, _, _) in verifier.OPTIONS.items():
            if field not in advisor.LIMITS:
                continue
            for limit in advisor.LIMITS[field][:2]:
                more = {'xmax_mm': ('--xmech', 200), 'xmech_mm': ('--xmax', 0.1)}.get(field, ())
                with self.subTest(option=option, value=limit):
                    self.report(PROTECTED, option, limit, *more)

    def test_port_count_limits(self):
        for count in (1, advisor.MAX_PORTS):
            self.report(PROTECTED, '--port-count', count)

    def test_ports_with_a_total_area_above_the_range(self):
        result = self.report(PROTECTED, '--port-diameter', 1000, '--port-count', 16)
        self.assertGreater(result['advisor']['port_velocity']['port_area_cm2'], advisor.LIMITS['port_area_cm2'][1])

    def test_extreme_excursion_still_gives_valid_json(self):
        self.report(PROTECTED, '--spl', 160, '--frequency', 5, '--sd-cm2', 0.5, '--fb', 200, status='FAIL')
        self.report(PROTECTED, '--spl', 40, '--frequency', 500, '--sd-cm2', 10000)


class Refusals(Case):
    def test_unknown_preset(self):
        self.refused('--preset', 'no-such-preset', naming='--preset')

    def test_unknown_advisor_preset(self):
        self.refused('--advisor-preset', SEALED, naming='--advisor-preset')

    def test_two_presets(self):
        self.refused('--preset', SEALED, '--advisor-preset', 'sub_12_ported_3in_port', naming='not allowed')

    def test_unknown_flag(self):
        self.refused('--no-such-flag', naming='--no-such-flag')

    def test_abbreviated_flag(self):
        self.refused('--freq', 30, naming='--freq')

    def test_positional_argument(self):
        self.refused('30', naming='30')

    def test_missing_argument(self):
        for option in ('--preset', '--spl', '--port-count', '--coil'):
            code, out, err = call(option)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, rf'\Aerror: [^\n]*{option}[^\n]*\n\Z')

    def test_line_breaks_stay_on_one_line(self):
        self.refused('--no\nsuch\r\nflag\u2028x', naming='--no such flag x')

    def numbers(self):
        return [option for option, arguments, _ in verifier.OPTIONS.values() if 'type' in arguments]

    def test_not_a_number(self):
        for option in self.numbers():
            self.refused('--preset', PROTECTED, option, 'loud', naming=option)

    def test_nan(self):
        for option in self.numbers():
            self.refused('--preset', PROTECTED, option, 'nan', naming=option)

    def test_infinity(self):
        for option in self.numbers():
            self.refused('--preset', PROTECTED, option, 'inf', naming=option)
            self.refused('--preset', PROTECTED, f'{option}=-inf', naming=option)

    def test_overflow_and_empty(self):
        self.refused('--spl', '1e999', naming='--spl')
        self.refused('--spl', '', naming='--spl')

    def out_of_range(self, field, preset=PROTECTED):
        option = verifier.OPTIONS[field][0]
        low, high, unit = advisor.LIMITS[field]
        for value in (low - 0.001, high + 0.001):
            self.refused('--preset', preset, option, repr(value), naming=f'error: {option}: must be a finite number')

    def test_cone_out_of_range(self):
        for field in ('sd_cm2', 'nominal_diameter_in', 'xmax_mm', 'xmech_mm'):
            self.out_of_range(field)

    def test_level_and_frequency_out_of_range(self):
        for field in ('target_spl_db', 'frequency_hz'):
            self.out_of_range(field)

    def test_port_out_of_range(self):
        for field in ('fb_hz', 'port_area_cm2', 'port_diameter_mm'):
            self.out_of_range(field)

    def test_heat_out_of_range(self):
        for field in ('continuous_power_w', 'rated_power_w', 'ambient_c', 'rated_coil_rise_c'):
            self.out_of_range(field, THERMAL)

    def test_zero_and_negative(self):
        for option in ('--sd-cm2', '--xmax', '--frequency', '--power', '--rated-power', '--fb', '--port-area'):
            for value in (0, -5):
                self.refused('--preset', PROTECTED, option, value, naming=option)

    def test_port_count(self):
        for count in (-1, 0, advisor.MAX_PORTS + 1, 1.5, 'two'):
            self.refused('--preset', PROTECTED, '--port-count', count, naming='--port-count')

    def test_unknown_choices(self):
        for option, value in (('--enclosure', 'horn'), ('--loading', 'corner'), ('--coil', 'silver'),
                              ('--enclosure', 'Sealed'), ('--coil', '')):
            self.refused(option, value, naming=option)

    def test_sd_with_nominal_diameter(self):
        self.refused('--sd-cm2', 480, '--nominal-diameter', 12, naming='cannot be given together with --sd-cm2')

    def test_port_area_with_diameter_or_count(self):
        for option, value in (('--port-diameter', 100), ('--port-count', 2)):
            self.refused('--preset', PROTECTED, '--port-area', 80, option, value, naming=f'{option}: cannot be given')

    def test_port_options_on_a_sealed_preset(self):
        for option in ('--fb', '--port-area', '--port-diameter', '--port-count'):
            self.refused(option, 10, naming=f'{option}: cannot be given together with a sealed enclosure')

    def test_port_options_with_enclosure_sealed(self):
        for option in ('--fb', '--port-area', '--port-diameter', '--port-count'):
            self.refused('--preset', PROTECTED, '--enclosure', 'sealed', option, 10, naming=option)

    def test_enclosure_ported_without_its_port(self):
        self.refused('--enclosure', 'ported', naming='--fb: is required')
        self.refused('--enclosure', 'ported', '--fb', 28, naming='--port-area: is required')

    def test_xmech_below_xmax(self):
        self.refused('--xmech', 13.9, naming='--xmech: must be at least --xmax')
        self.refused('--xmax', 22.1, naming='--xmech: must be at least --xmax')

    def test_in_a_process(self):
        done = run('--spl', 'nan')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')


class CrossChecks(Case):
    def fails(self, check, change, preset=PROTECTED):
        """A changed audit is noticed by this check only, and is a FAIL."""
        genuine = advisor.audit_driver_stress

        def altered(**inputs):
            audit = genuine(**inputs)
            change(audit)
            return audit

        with mock.patch.object(advisor, 'audit_driver_stress', altered):
            code, out, err = call('--preset', preset)
            result = strict_json(call('--preset', preset, '--json')[1])
        self.assertEqual((code, err), (1, ''))
        self.assertIn(f'[DIFFERS] {check}', out)
        self.assertTrue(out.endswith('\nResult: FAIL\n'))
        self.assertEqual((result['status'], result['exit_code'], result['cross_checks_agree']), ('FAIL', 1, False))
        self.assertEqual([item['name'] for item in result['cross_checks'] if not item['agrees']], [check])

    def test_names_for_sealed_and_ported(self):
        port = {'port_area_cm2', 'port_velocity_mps', 'speed_of_sound_mps', 'port_mach', 'recommended_port'}
        sealed, ported = ({check['name'] for check in self.report(preset)['cross_checks']}
                          for preset in (SEALED, PROTECTED))
        self.assertEqual(ported - sealed, port)
        self.assertEqual(sealed - ported, set())

    def test_all_presets_agree_in_the_text(self):
        for preset in EXPECTED:
            out = call('--preset', preset)[1]
            self.assertRegex(out, r'Cross-checks with direct calls: (\d+) of \1 agree\n')
            self.assertNotIn('DIFFERS', out)

    def test_direct_values_are_those_of_the_functions(self):
        direct = {check['name']: check['direct'] for check in self.report(PROTECTED)['cross_checks']}
        self.assertEqual(direct['excursion_mm'], advisor.excursion_for_spl(102, 25, 830))
        self.assertEqual(direct['xmax_limited_spl_db'], advisor.spl_for_excursion(14, 25, 830))
        self.assertEqual(direct['port_area_cm2'], advisor.port_area(125))
        self.assertEqual(direct['speed_of_sound_mps'], advisor.speed_of_sound())
        self.assertEqual(direct['coil_temperature_c'], advisor.coil_temperature(120, 400))

    def test_agree_over_a_grid(self):
        for preset in (SEALED, PROTECTED):
            for frequency in (10, 22.4, 28, 63.7):
                for level in (71.3, 100.05, 123.456):
                    for loading in advisor.LOADINGS:
                        self.report(preset, '--frequency', frequency, '--spl', level, '--loading', loading,
                                    '--ambient', 7.7)

    def test_excursion_differs(self):
        self.fails('excursion_mm', lambda audit: audit['excursion'].update(x_peak_mm=9.0))

    def test_port_velocity_differs(self):
        self.fails('port_velocity_mps', lambda audit: audit['port_velocity'].update(peak_velocity_mps=1.0))

    def test_recommended_port_differs(self):
        self.fails('recommended_port', lambda audit: audit['port_velocity']['recommended_port'].update(min_count=9))

    def test_a_missing_port_differs(self):
        self.fails('port_judged', lambda audit: audit.update(port_velocity=None))

    def test_coil_differs(self):
        self.fails('coil_temperature_c', lambda audit: audit['thermal'].update(coil_c=20.0))

    def test_highpass_differs(self):
        self.fails('highpass_hz', lambda audit: audit['protection'].update(highpass_hz=10.0))

    def test_limiter_differs(self):
        self.fails('limiter_dbfs', lambda audit: audit['protection'].update(limiter_dbfs=0.0))

    def test_verdict_differs(self):
        self.fails('verdict', lambda audit: audit.update(status='pass', ok=True), preset=CHUFFING)

    def test_an_unknown_verdict_is_a_fail(self):
        self.fails('verdict', lambda audit: audit.update(status='fine'))

    def test_an_audit_without_checks_is_a_fail(self):
        self.fails('verdict', lambda audit: audit.update(checks=[]))


class Output(Case):
    def test_json_round_trip_is_the_function(self):
        for preset, values in verifier.PRESETS.items():
            result = verifier.verify(preset, values['values'], values['about'])
            self.assertEqual(self.report(preset), json.loads(json.dumps(result, allow_nan=False)))

    def test_json_is_indented_by_two(self):
        out = call('--json')[1]
        self.assertEqual(out, json.dumps(strict_json(out), indent=2) + '\n')

    def test_thresholds_are_those_of_the_advisor(self):
        thresholds = self.report(SEALED)['thresholds']
        self.assertEqual((thresholds['xmax_warn_pct'], thresholds['port_warn_mps'], thresholds['coil_fail_c']),
                         (advisor.XMAX_WARN_PCT, advisor.PORT_WARN_MPS, advisor.COIL_FAIL_C))
        self.assertEqual(thresholds['limiter_range_dbfs'], list(advisor.LIMITER_DBFS))

    def test_text_has_the_figures_of_the_audit(self):
        audit, out = self.report(CHUFFING)['advisor'], call('--preset', CHUFFING)[1]
        for text in (f"{audit['excursion']['x_peak_mm']:.2f} mm", '% of Xmax', '% of Xmech',
                     f"{audit['port_velocity']['peak_velocity_mps']:.1f} m/s",
                     f"Mach {audit['port_velocity']['mach']:.3f}", f"{audit['thermal']['coil_c']:.0f} C",
                     f"{audit['safe_max_spl_db']:.1f} dB", f"{audit['protection']['highpass_hz']:g} Hz",
                     f"{audit['protection']['limiter_dbfs']:g} dBFS"):
            self.assertIn(text, out)

    def test_text_has_checks_recommendations_and_assumptions(self):
        audit, out = self.report(UNLOADED)['advisor'], call('--preset', UNLOADED)[1]
        for check in audit['checks']:
            self.assertIn(f"  [{check['status']}] {check['name']}: {check['message']}\n", out)
        for text in (*audit['recommendations'], *audit['assumptions'], audit['safety_note']):
            self.assertIn(text, out)

    def test_text_status_lines(self):
        for preset, (status, _) in EXPECTED.items():
            out = call('--preset', preset)[1]
            self.assertIn(preset, out.splitlines()[0])
            self.assertIn(f'\nStatus: {status}\n', out)
            self.assertTrue(out.endswith(f'\nResult: {status}\n'))

    def test_text_names_the_overrides(self):
        self.assertIn('Given by options: target_spl_db\n', call('--spl', 90)[1])
        self.assertNotIn('Given by options', call()[1])

    def test_text_says_when_the_limiter_is_not_enough(self):
        self.assertIn('NOT enough alone', call('--spl', 125)[1])
        self.assertNotIn('NOT enough alone', call()[1])

    def test_text_without_xmech(self):
        values = {name: value for name, value in verifier.SEALED_12IN.items() if name != 'xmech_mm'}
        self.assertNotIn('of Xmech', verifier.as_text(verifier.verify('own', values, 'without Xmech')))

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for name in (*EXPECTED, *(option for option, _, _ in verifier.OPTIONS.values()), '--json', '--list-presets'):
            self.assertIn(name, out)

    def test_deterministic(self):
        for preset in EXPECTED:
            self.assertEqual(call('--preset', preset, '--json'), call('--preset', preset, '--json'))


class Process(Case):
    def test_exit_status_of_every_preset(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                done = run('--preset', preset)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertTrue(done.stdout.endswith(f'\nResult: {status}\n'))

    def test_works_from_another_directory_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--json', cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((done.returncode, done.stdout), (0, call('--json')[1]))

    def test_help_and_listing(self):
        for option in ('--help', '--list-presets'):
            done = run(option)
            self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_leaves_no_bytecode(self):
        run()       # unittest itself may cache this test file, but nothing may cache the script
        self.assertEqual(list(HERE.glob('__pycache__/verify_driver_limits*')), [])

    def test_opens_no_connection_and_no_file_for_writing(self):
        # An audit hook sees every open and every socket from the start of the script on.
        code = ('import runpy, sys\n'
                'def hook(event, args):\n'
                '    if event.startswith(("socket.", "subprocess.", "os.")) and event not in ("os.listdir", '
                '"os.scandir"):\n'
                '        raise RuntimeError(event)\n'
                '    if event == "open" and isinstance(args[1], str) and set(args[1]) & set("wax+"):\n'
                '        raise RuntimeError("write")\n'
                'path = sys.argv[1]\n'
                'sys.argv = [path, "--json"]\n'
                'sys.addaudithook(hook)\n'
                'runpy.run_path(path, run_name="__main__")\n')
        done = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT)], capture_output=True, text=True,
                              cwd=ROOT, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(strict_json(done.stdout)['status'], 'PASS')

    def test_imports_only_the_standard_library_and_the_advisor(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})


if __name__ == '__main__':
    unittest.main()
