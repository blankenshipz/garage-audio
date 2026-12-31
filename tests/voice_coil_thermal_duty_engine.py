"""Tests of the voice-coil thermal duty engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import io
import json
import math
import re
import runpy
import shlex
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import voice_coil_thermal_duty_engine as coil
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.voice_coil_thermal_duty_engine'
DOC = ROOT / 'docs' / 'voice-coil-thermal-duty-engine.md'
MILD, JULY, TWEETER, WINTER = SAFE = (
    'mild_shop_rock_12in_woofer_safe', 'hot_july_garage_edm_ported_sub_derated',
    'compression_tweeter_high_duty_protected', 'winter_garage_jazz_low_compression')
UNSAFE = ('unsafe_thermal_overtemp_override', 'unsafe_positive_compression_makeup', 'unsafe_tweeter_below_800hz')
# 100 W average, and exactly 1 C/W: (160 - 20) / 140.
BASE = {'driver_type': 'woofer', 'rated_rms_w': 140.0, 'amp_peak_power_w': 1000.0, 'program_crest_factor_db': 10.0,
        'ambient_temp_c': 20.0, 'play_duration_min': 240}
PORTED = {'driver_type': 'subwoofer', 'enclosure_type': 'ported', 'fb_hz': 40.0}
BAD_NUMBERS = (True, False, math.nan, math.inf, -math.inf, '100', [1], {}, 10 ** 400)


def run(**changes):
    return coil.analyze(**{**BASE, **changes})


def run_main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = coil.main(list(argv))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def cli_args(**changes):
    words = []
    for name, value in {**BASE, **changes}.items():
        option = '--' + name.replace('_', '-')
        words += [option] if value is True else [f'{option}={value}']
    return words


def filters_of(report):
    return parse_emitted_yaml(report['yaml'])['filters']


class Case(unittest.TestCase):
    def assert_refused(self, unsafe=True, **changes):
        with self.assertRaises(coil.VoiceCoilThermalError) as caught:
            run(**changes)
        if unsafe:
            self.assertIsInstance(caught.exception, coil.UnsafeRequestError)
        return caught.exception

    def assert_cli_refused(self, **changes):
        status, out, err = run_main('--json', *cli_args(**changes))
        self.assertEqual(status, 2)
        value = json.loads(out)
        self.assertIs(value['refused'], True)
        self.assertIs(value['ok'], False)
        self.assertNotIn('yaml', value)
        self.assertTrue(err.startswith('error: '))


class ThermalRise(Case):
    """The expected numbers are worked out by hand from the exponentials, not taken from the engine."""

    def test_average_power_from_crest_factor(self):
        self.assertAlmostEqual(run()['p_avg_w'], 100.0, places=6)

    def test_average_power_at_7_db(self):
        self.assertAlmostEqual(run(program_crest_factor_db=7.0)['p_avg_w'], 199.526231, places=5)

    def test_thermal_resistance_is_anchored_to_the_rating(self):
        report = run()
        self.assertEqual((report['r_th_total'], report['r_th_fast'], report['r_th_slow']), (1.0, 0.45, 0.55))

    def test_thermal_resistance_follows_the_coil_limit(self):
        self.assertAlmostEqual(run(max_coil_temp_c=200.0, rated_rms_w=300.0)['r_th_total'], 0.6)

    def test_woofer_time_constants(self):
        report = run()
        self.assertEqual((report['tau1_s'], report['tau2_s']), (15, 600))

    def test_subwoofer_time_constants(self):
        report = run(driver_type='subwoofer')
        self.assertEqual((report['tau1_s'], report['tau2_s']), (15, 600))

    def test_tweeter_time_constants(self):
        for driver in ('compression_tweeter', 'dome_tweeter'):
            report = run(driver_type=driver)
            self.assertEqual((report['tau1_s'], report['tau2_s']), (5, 180))

    def test_woofer_after_1_minute(self):       # 45 (1 - e^-4) + 55 (1 - e^-0.1)
        self.assertAlmostEqual(run(play_duration_min=1)['delta_t_c'], 49.409738, places=4)

    def test_woofer_after_10_minutes(self):     # 45 + 55 (1 - e^-1)
        self.assertAlmostEqual(run(play_duration_min=10)['delta_t_c'], 79.766631, places=4)

    def test_tweeter_after_1_minute(self):      # 45 (1 - e^-12) + 55 (1 - e^-1/3)
        report = run(driver_type='dome_tweeter', play_duration_min=1)
        self.assertAlmostEqual(report['delta_t_c'], 60.590501, places=4)

    def test_tweeter_after_3_minutes(self):     # 45 + 55 (1 - e^-1)
        report = run(driver_type='compression_tweeter', play_duration_min=3)
        self.assertAlmostEqual(report['delta_t_c'], 79.766631, places=4)

    def test_four_hours_reach_the_steady_state(self):
        self.assertAlmostEqual(run()['delta_t_c'], 100.0, places=4)

    def test_coil_temperature_adds_the_ambient(self):
        self.assertAlmostEqual(run(ambient_temp_c=35.0)['uncontrolled_coil_temp_c'], 135.0, places=4)

    def test_rise_grows_with_time(self):
        rises = [run(play_duration_min=minutes)['delta_t_c'] for minutes in (1, 5, 20, 60, 240)]
        self.assertEqual(rises, sorted(set(rises)))

    def test_rated_power_at_20_c_just_reaches_the_limit(self):
        report = run(amp_peak_power_w=1400.0)
        self.assertAlmostEqual(report['uncontrolled_coil_temp_c'], 160.0, places=4)
        self.assertAlmostEqual(report['thermal_ceiling_cut_db'], 0.0, places=6)


class Derating(Case):
    def test_40_c_leaves_120_of_140(self):
        self.assertAlmostEqual(run(ambient_temp_c=40.0)['derated_max_rms_w'], 120.0, places=6)

    def test_40_c_derating_in_db(self):
        self.assertAlmostEqual(run(ambient_temp_c=40.0)['ambient_derating_db'], -0.669468, places=6)

    def test_20_c_has_no_derating(self):
        report = run()
        self.assertAlmostEqual(report['derated_max_rms_w'], 140.0, places=6)
        self.assertAlmostEqual(report['ambient_derating_db'], 0.0, places=6)

    def test_cold_ambient_gives_more_power_but_no_positive_db(self):
        report = run(ambient_temp_c=0.0)
        self.assertAlmostEqual(report['derated_max_rms_w'], 160.0, places=6)
        self.assertEqual(report['ambient_derating_db'], 0.0)

    def test_summer_flag_starts_at_32_c(self):
        self.assertIn(coil.SUMMER_AMBIENT_DERATING_ACTIVE, run(ambient_temp_c=32.0)['flags'])
        self.assertNotIn(coil.SUMMER_AMBIENT_DERATING_ACTIVE, run(ambient_temp_c=31.9)['flags'])


class CeilingCut(Case):
    def test_exact_cut(self):                   # 10 log10(120 / 199.526231)
        report = run(ambient_temp_c=40.0, program_crest_factor_db=7.0)
        self.assertAlmostEqual(report['thermal_ceiling_cut_db'], -2.208188, places=5)
        self.assertAlmostEqual(report['controlled_avg_power_w'], 120.0, places=4)

    def test_no_cut_within_the_margin(self):
        report = run()
        self.assertEqual(report['thermal_ceiling_cut_db'], 0.0)
        self.assertEqual(report['controlled_coil_temp_c'], report['uncontrolled_coil_temp_c'])

    def test_controlled_coil_at_the_limit_in_the_steady_state(self):
        report = run(ambient_temp_c=40.0, program_crest_factor_db=7.0)
        self.assertAlmostEqual(report['controlled_coil_temp_c'], 160.0, places=4)

    def test_cut_during_the_transient_leaves_margin(self):
        report = run(amp_peak_power_w=5000.0, play_duration_min=1)
        self.assertLess(report['thermal_ceiling_cut_db'], 0)
        self.assertLess(report['controlled_coil_temp_c'], 100.0)

    def test_controlled_coil_never_exceeds_the_limit(self):
        for driver in coil.CHOICES['driver_type']:
            for ambient in (-20.0, 20.0, 60.0):
                for crest in (3.0, 9.0, 30.0):
                    for minutes in (1, 15, 240):
                        for limit in (100.0, 160.0, 220.0):
                            thermal = coil.thermal_model(coil.validate({
                                **BASE, 'driver_type': driver, 'ambient_temp_c': ambient,
                                'program_crest_factor_db': crest, 'play_duration_min': minutes,
                                'max_coil_temp_c': limit, 'amp_peak_power_w': 5000.0}))
                            self.assertLessEqual(thermal['controlled_coil_temp_c'], limit)
                            self.assertLessEqual(thermal['thermal_ceiling_cut_db'], 0.0)
                            self.assertLessEqual(thermal['thermal_compression_db'], 0.0)

    def test_emitted_gain_is_never_weaker_than_the_cut(self):
        for power in (1500.0, 2345.6, 3333.3, 4999.0):
            setup = coil.validate({**BASE, 'amp_peak_power_w': power})
            cut = coil.thermal_model(setup)['thermal_ceiling_cut_db']
            gain = coil.build_camilladsp_config(setup, cut)['filters']['thermal_ceiling_cut']['parameters']['gain']
            self.assertLessEqual(gain, cut)
            self.assertAlmostEqual(gain, cut, delta=1.1e-4)

    def test_floor_of_1_w_that_overheats_is_refused(self):
        error = self.assert_refused(rated_rms_w=0.5)
        self.assertEqual(error.code, 'no_safe_ceiling')

    def test_floor_refusal_exits_2(self):
        self.assert_cli_refused(rated_rms_w=0.5)

    def test_powers_beyond_the_model_are_refused(self):
        self.assert_refused(unsafe=False, rated_rms_w=5e-324)
        self.assert_refused(unsafe=False, amp_peak_power_w=1.7e308)


class Resistance(Case):
    def test_copper(self):                      # 100 C rise: 6 * 1.393
        report = run()
        self.assertAlmostEqual(report['re_hot_ohm'], 8.358, places=4)
        self.assertAlmostEqual(report['thermal_compression_db'], -2.879022, places=4)

    def test_aluminum(self):                    # 100 C rise: 6 * 1.403
        report = run(coil_material='aluminum')
        self.assertAlmostEqual(report['re_hot_ohm'], 8.418, places=4)
        self.assertAlmostEqual(report['thermal_compression_db'], -2.941153, places=4)

    def test_compression_does_not_depend_on_the_cold_resistance(self):
        self.assertAlmostEqual(run(re_cold_ohm=3.0)['thermal_compression_db'], run()['thermal_compression_db'])

    def test_coil_below_20_c_has_no_compression(self):
        report = run(ambient_temp_c=-20.0, program_crest_factor_db=24.0)
        self.assertLess(report['controlled_coil_temp_c'], 20.0)
        self.assertLess(report['re_hot_ohm'], 6.0)
        self.assertEqual(report['thermal_compression_db'], 0.0)

    def test_cut_lowers_the_compression(self):
        report = coil.analyze(JULY)
        self.assertLess(report['uncontrolled_thermal_compression_db'], report['thermal_compression_db'])
        self.assertGreater(report['uncontrolled_re_hot_ohm'], report['re_hot_ohm'])


class Flags(Case):
    def test_margin_and_cut_exclude_each_other(self):
        cool, hot = run()['flags'], run(amp_peak_power_w=3000.0)['flags']
        self.assertIn(coil.THERMAL_MARGIN_SAFE, cool)
        self.assertNotIn(coil.THERMAL_CEILING_CUT_APPLIED, cool)
        self.assertNotIn(coil.THERMAL_MARGIN_SAFE, hot)
        self.assertIn(coil.THERMAL_CEILING_CUT_APPLIED, hot)

    def test_low_crest_flag_up_to_8_5_db(self):
        self.assertIn(coil.LOW_CREST_FACTOR_HEAVY_DUTY_WARN, run(program_crest_factor_db=8.5)['flags'])
        self.assertNotIn(coil.LOW_CREST_FACTOR_HEAVY_DUTY_WARN, run(program_crest_factor_db=8.6)['flags'])

    def test_verified_flags_are_on_every_safe_result(self):
        for name in SAFE:
            self.assertLessEqual({coil.FOUR_HOUR_PLAY_CAP_VERIFIED, coil.NO_THERMAL_COMPRESSION_MAKEUP_BOOST_VERIFIED},
                                 set(coil.analyze(name)['flags']))

    def test_unusual_value_gives_a_warning(self):
        report = run(program_crest_factor_db=28.0)
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('program_crest_factor_db', report['warnings'][0])


class PlayCap(Case):
    def test_limits_are_accepted(self):
        for minutes in (1, 240):
            self.assertIn(coil.FOUR_HOUR_PLAY_CAP_VERIFIED, run(play_duration_min=minutes)['flags'])

    def test_241_minutes_refused(self):
        self.assert_refused(play_duration_min=241)
        self.assert_cli_refused(play_duration_min=241)

    def test_zero_and_negative_refused(self):
        for minutes in (0, -1):
            self.assert_refused(play_duration_min=minutes)
            self.assert_cli_refused(play_duration_min=minutes)

    def test_other_types_refused(self):
        for value in (True, 60.0, 60.5, '60', math.nan):
            self.assert_refused(unsafe=False, play_duration_min=value)


class Refusals(Case):
    def test_allow_thermal_overtemp(self):
        self.assert_refused(allow_thermal_overtemp=True)
        self.assert_cli_refused(allow_thermal_overtemp=True)

    def test_allow_positive_compression_makeup(self):
        self.assert_refused(allow_positive_compression_makeup=True)
        self.assert_cli_refused(allow_positive_compression_makeup=True)

    def test_allow_exceed_play_cap(self):
        self.assert_refused(allow_exceed_play_cap=True)
        self.assert_cli_refused(allow_exceed_play_cap=True)

    def test_flags_must_be_booleans(self):
        for name in coil.UNSAFE_FLAGS:
            for value in (0, 1, 'false', None):
                self.assert_refused(unsafe=False, **{name: value})
            self.assertTrue(run(**{name: False})['ok'])

    def refuse_outside(self, name, low, high, step):
        for value in (low, high):
            self.assertTrue(run(**{name: value})['ok'])
        for value in (low - step, high + step):
            self.assert_refused(**{name: value})
            self.assert_cli_refused(**{name: value})

    def test_ambient_limits(self):
        self.refuse_outside('ambient_temp_c', -20.0, 60.0, 0.1)

    def test_crest_factor_limits(self):
        self.refuse_outside('program_crest_factor_db', 3.0, 30.0, 0.1)

    def test_limiter_limits(self):
        self.refuse_outside('limiter_db', -12.0, -0.1, 0.05)

    def test_coil_limit_limits(self):
        self.refuse_outside('max_coil_temp_c', 100.0, 220.0, 0.1)

    def test_cold_resistance_limits(self):
        self.refuse_outside('re_cold_ohm', 2.0, 16.0, 0.1)

    def test_ambient_at_the_coil_limit(self):
        self.assert_refused(ambient_temp_c=100.0, max_coil_temp_c=100.0)
        self.assert_cli_refused(ambient_temp_c=100.0, max_coil_temp_c=100.0)

    def test_rated_power_not_above_zero(self):
        for value in (0, -1.0):
            self.assert_refused(rated_rms_w=value)
            self.assert_cli_refused(rated_rms_w=value)

    def test_amp_power_not_above_zero(self):
        for value in (0, -1.0):
            self.assert_refused(amp_peak_power_w=value)
            self.assert_cli_refused(amp_peak_power_w=value)

    def test_values_that_are_no_finite_number(self):
        for name in ('rated_rms_w', 'amp_peak_power_w', 'program_crest_factor_db', 'ambient_temp_c',
                     'max_coil_temp_c', 're_cold_ohm', 'limiter_db', 'subsonic_hpf_hz'):
            for value in BAD_NUMBERS:
                with self.subTest(name=name, value=str(value)[:9]):
                    self.assert_refused(unsafe=False, **{name: value})

    def test_nan_on_the_command_line(self):
        self.assert_cli_refused(ambient_temp_c='nan')
        self.assert_cli_refused(rated_rms_w='inf')

    def test_unknown_names(self):
        for name in coil.CHOICES:
            for value in ('nonsense', '', 1, True, ['woofer']):
                self.assert_refused(unsafe=False, **{name: value})
            self.assert_cli_refused(**{name: 'nonsense'})

    def test_unknown_field(self):
        self.assertIn('gain_db', str(self.assert_refused(unsafe=False, gain_db=3)))

    def test_missing_fields(self):
        for name in coil.REQUIRED:
            values = {key: value for key, value in BASE.items() if key != name}
            with self.assertRaisesRegex(coil.VoiceCoilThermalError, name):
                coil.analyze(**values)


class Protection(Case):
    def test_floor_is_18_hz_or_three_quarters_of_the_tuning(self):
        self.assertEqual([coil.subsonic_floor_hz(fb) for fb in (20.0, 24.0, 32.0, 40.0)], [18.0, 18.0, 24.0, 30.0])

    def test_ported_at_the_floor_accepted_and_below_refused(self):
        self.assertTrue(run(**PORTED, subsonic_hpf_hz=30.0)['ok'])
        self.assert_refused(**PORTED, subsonic_hpf_hz=29.9)
        self.assert_cli_refused(**PORTED, subsonic_hpf_hz=29.9)

    def test_low_tuning_keeps_18_hz(self):
        self.assert_refused(**{**PORTED, 'fb_hz': 20.0}, subsonic_hpf_hz=17.9)

    def test_ported_default_is_the_floor(self):
        parameters = filters_of(run(**PORTED))['subsonic_highpass']['parameters']
        self.assertEqual(parameters, {'type': 'ButterworthHighpass', 'freq': 30.0, 'order': 4})

    def test_ported_without_tuning_refused(self):
        self.assert_refused(enclosure_type='ported')
        self.assert_cli_refused(enclosure_type='ported')

    def test_sealed_gets_an_18_hz_guard(self):
        self.assertEqual(filters_of(run())['subsonic_highpass']['parameters']['freq'], 18.0)

    def test_tweeter_default_is_800_hz(self):
        for driver in coil.TWEETERS:
            parameters = filters_of(run(driver_type=driver))['tweeter_highpass']['parameters']
            self.assertEqual(parameters, {'type': 'ButterworthHighpass', 'freq': 800.0, 'order': 4})

    def test_tweeter_below_800_hz_refused(self):
        for driver in coil.TWEETERS:
            self.assert_refused(driver_type=driver, tweeter_hpf_hz=799.9)
            self.assert_cli_refused(driver_type=driver, tweeter_hpf_hz=799.9)

    def test_values_of_the_other_driver_are_refused_and_not_ignored(self):
        self.assert_refused(unsafe=False, tweeter_hpf_hz=1200.0)
        self.assert_refused(unsafe=False, fb_hz=30.0)
        self.assert_refused(unsafe=False, driver_type='dome_tweeter', subsonic_hpf_hz=30.0)


class Yaml(Case):
    def test_linter_passes_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = coil.analyze(name)
                lint = lint_dsp_config(parse_emitted_yaml(report['yaml']), **coil.lint_options(report['inputs']))
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_linter_passes_the_range_of_protection_filters(self):
        for fb in (10.0, 24.0, 55.5, 120.0):
            self.assertEqual(run(**{**PORTED, 'fb_hz': fb})['lint']['verdict'], 'pass')
        for freq in (800.0, 3000.0, 20000.0):
            self.assertEqual(run(driver_type='dome_tweeter', tweeter_hpf_hz=freq)['lint']['verdict'], 'pass')

    def test_limiter_is_last_on_both_outputs(self):
        for name in SAFE:
            config = parse_emitted_yaml(coil.analyze(name)['yaml'])
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual(step['names'], list(config['filters']))
                self.assertEqual(step['names'][-1], 'limiter')

    def test_no_positive_gain(self):
        for name in SAFE:
            for item in filters_of(coil.analyze(name)).values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_limiter_value(self):
        self.assertEqual(filters_of(run(limiter_db=-3.5))['limiter']['parameters']['clip_limit'], -3.5)

    def test_builder_refuses_a_boost(self):
        with self.assertRaises(coil.UnsafeRequestError):
            coil.build_camilladsp_config(coil.validate(BASE), 0.1)

    def test_audit_finds_a_boost_and_a_misplaced_limiter(self):
        report = run()
        boosted = report['yaml'].replace('"gain": 0.0', '"gain": 1.0')
        self.assertIn('thermal_ceiling_cut: boosts.', coil.audit_yaml(boosted, report['inputs'])[1])
        moved = report['yaml'].replace('"thermal_ceiling_cut", "limiter"]', '"limiter", "thermal_ceiling_cut"]')
        self.assertNotEqual(moved, report['yaml'])
        self.assertTrue(coil.audit_yaml(moved, report['inputs'])[1])


class Presets(Case):
    def test_mild_shop_needs_no_cut(self):
        report = coil.analyze(MILD)
        self.assertEqual((report['verdict'], report['thermal_ceiling_cut_db']), ('pass', 0.0))
        self.assertIn(coil.THERMAL_MARGIN_SAFE, report['flags'])

    def test_hot_july_is_derated_and_cut(self):
        report = coil.analyze(JULY)
        self.assertLessEqual({coil.THERMAL_CEILING_CUT_APPLIED, coil.SUMMER_AMBIENT_DERATING_ACTIVE,
                              coil.LOW_CREST_FACTOR_HEAVY_DUTY_WARN}, set(report['flags']))
        self.assertAlmostEqual(report['derated_max_rms_w'], 432.142857, places=5)      # 500 * 121 / 140

    def test_tweeter_has_its_high_pass(self):
        self.assertGreaterEqual(filters_of(coil.analyze(TWEETER))['tweeter_highpass']['parameters']['freq'], 800)

    def test_winter_jazz_has_little_compression(self):
        report = coil.analyze(WINTER)
        self.assertLess(report['thermal_compression_db'], 0)
        self.assertGreater(report['thermal_compression_db'], -0.5)

    def test_values_override_a_preset(self):
        self.assertEqual(coil.analyze(MILD, ambient_temp_c=40.0)['inputs']['ambient_temp_c'], 40.0)

    def test_unsafe_presets_exit_2_with_a_json_refusal(self):
        for name in UNSAFE:
            with self.subTest(name):
                status, out, err = run_main('--preset', name, '--json')
                value = json.loads(out)
                self.assertEqual((status, value['refused'], value['ok'], value['preset']), (2, True, False, name))
                self.assertEqual(value['error']['code'], 'unsafe_request')
                self.assertIn(value['error']['message'], err)

    def test_unsafe_presets_emit_no_yaml(self):
        for name in UNSAFE:
            self.assertEqual(run_main('--preset', name, '--emit-yaml')[:2], (2, ''))

    def test_unknown_preset(self):
        for name in ('nonsense', 1, ['x']):
            with self.assertRaises(coil.VoiceCoilThermalError):
                coil.analyze(name)
        self.assertEqual(run_main('--preset', 'nonsense')[0], 2)


class CommandLine(Case):
    def test_safe_presets_exit_0_with_json(self):
        for name in SAFE:
            status, out, err = run_main('--preset', name, '--json')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(json.loads(out), coil.analyze(name))

    def test_emit_yaml(self):
        self.assertEqual(run_main('--preset', JULY, '--emit-yaml'), (0, coil.emit_camilladsp_yaml(JULY), ''))

    def test_list_presets(self):
        status, out, _ = run_main('--list-presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_as_json(self):
        found = json.loads(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual({item['name'] for item in found if item['refused']}, set(UNSAFE))

    def test_direct_values(self):
        status, out, _ = run_main('--json', *cli_args())
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out), run())

    def test_nothing_asked_exits_2(self):
        status, out, err = run_main()
        self.assertEqual((status, out), (2, ''))
        self.assertIn('driver_type', err)

    def test_json_and_yaml_together_exit_2(self):
        self.assertEqual(run_main('--preset', MILD, '--json', '--emit-yaml')[0], 2)


class Repository(Case):
    def test_registered_in_the_runner(self):
        tests = runpy.run_path(str(ROOT / 'scripts' / 'run-synthetic-tests'), run_name='runner')['TESTS']
        self.assertIn('voice_coil_thermal_duty_engine.py', tests)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(coil.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        text = DOC.read_text(encoding='utf-8')
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```', text, re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
