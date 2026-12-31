"""Seasonal drift engine. Synthetic, standard library only."""
import ast
import contextlib
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import seasonal_drift_engine as sd
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.seasonal_drift_engine'
SPRING, SUMMER, WINTER, HUMID = SAFE = [name for name in sd.PRESETS if not name.startswith('unsafe_')]
UNSAFE = [name for name in sd.PRESETS if name.startswith('unsafe_')]
DOC = ROOT / 'docs/seasonal-drift-engine.md'


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = sd.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def report(name=SPRING, **changes):
    return sd.analyze({**sd.preset_values(name), **changes})


def config(name=SPRING, **changes):
    return sd.dsp_config({**sd.preset_values(name), **changes})


class Case(unittest.TestCase):
    def refused(self, code=None, **changes):
        with self.assertRaises(sd.SeasonalDriftError) as caught:
            sd.dsp_config(changes)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception.message


class Air(Case):
    def test_vapor_pressure_at_freezing(self):
        self.assertAlmostEqual(sd.saturation_vapor_pressure_hpa(0), 6.112, 6)

    def test_vapor_pressure_at_20c(self):
        self.assertAlmostEqual(sd.saturation_vapor_pressure_hpa(20), 23.39, delta=0.1)

    def test_vapor_pressure_rises_with_temperature(self):
        values = [sd.saturation_vapor_pressure_hpa(temp) for temp in range(-20, 61, 5)]
        self.assertEqual(values, sorted(set(values)))

    def test_vapor_fraction(self):
        self.assertAlmostEqual(sd.water_vapor_fraction(20, 50), 0.01153, 4)

    def test_dry_air_has_no_vapor(self):
        self.assertEqual(sd.water_vapor_fraction(30, 0), 0)

    def test_speed_dry_0c(self):
        self.assertAlmostEqual(sd.speed_of_sound(0), 331.3, 6)

    def test_speed_dry_20c(self):
        self.assertAlmostEqual(sd.speed_of_sound(20), 343.2, delta=0.1)

    def test_speed_20c_50_percent(self):
        self.assertAlmostEqual(sd.speed_of_sound(20, 50), 343.85, 2)

    def test_humidity_raises_speed_slightly(self):
        for temp in (-10, 0, 20, 40):
            dry, humid = sd.speed_of_sound(temp), sd.speed_of_sound(temp, 95)
            self.assertGreater(humid, dry)
            self.assertLess(humid / dry, 1.02)

    def test_speed_monotonic_in_temperature(self):
        for rh in (0, 50, 95):
            values = [sd.speed_of_sound(temp, rh) for temp in range(-20, 61)]
            self.assertEqual(values, sorted(set(values)))

    def test_speed_monotonic_in_humidity(self):
        values = [sd.speed_of_sound(30, rh) for rh in range(0, 101, 5)]
        self.assertEqual(values, sorted(set(values)))

    def test_density_dry_20c(self):
        self.assertAlmostEqual(sd.air_density(20), 1.204, 3)

    def test_density_falls_with_temperature(self):
        values = [sd.air_density(temp, 50) for temp in range(-20, 61)]
        self.assertEqual(values, sorted(set(values), reverse=True))

    def test_humid_air_is_lighter(self):
        self.assertLess(sd.air_density(30, 90), sd.air_density(30, 10))

    def test_dew_point_20c_50_percent(self):
        self.assertAlmostEqual(sd.dew_point_c(20, 50), 9.26, 1)

    def test_dew_point_of_saturated_air_is_its_temperature(self):
        for temp in (-10, 0, 16, 35):
            self.assertAlmostEqual(sd.dew_point_c(temp, 100), temp, 9)

    def test_dew_point_never_above_air(self):
        for rh in range(5, 100, 5):
            self.assertLess(sd.dew_point_c(25, rh), 25)

    def test_dew_point_inverts_the_vapor_pressure(self):
        self.assertAlmostEqual(sd.saturation_vapor_pressure_hpa(sd.dew_point_c(28, 60)),
                               0.6 * sd.saturation_vapor_pressure_hpa(28), 9)

    def test_dry_air_has_no_dew_point(self):
        self.assertIsNone(sd.dew_point_c(20, 0))

    def test_physics_refuses_bad_input(self):
        for function in (sd.speed_of_sound, sd.air_density, sd.dew_point_c, sd.water_vapor_fraction):
            for bad in ((61, 50), (-21, 50), (20, 101), (20, -1), (math.nan, 50), (True, 50), ('20', 50)):
                with self.subTest(function=function.__name__, bad=bad), self.assertRaises(sd.SeasonalDriftError):
                    function(*bad)


class Notches(Case):
    def test_drifted_frequency(self):
        item = sd.modal_drift(56.0, -6.5, 10.0, 1.037)
        self.assertAlmostEqual(item['drifted_freq_hz'], 58.072, 9)
        self.assertAlmostEqual(item['df_hz'], 2.072, 9)

    def test_half_bandwidth(self):
        self.assertAlmostEqual(sd.modal_drift(56.0, -6.5, 10.0, 1.0)['half_bandwidth_hz'], 2.8)

    def test_miss_ratio(self):
        self.assertAlmostEqual(sd.modal_drift(56.0, -6.5, 10.0, 1.037)['miss_ratio'], 0.74, 9)

    def test_miss_ratio_is_the_same_down(self):
        self.assertAlmostEqual(sd.modal_drift(56.0, -6.5, 10.0, 0.963)['miss_ratio'], 0.74, 9)

    def test_miss_ratio_does_not_depend_on_frequency(self):
        ratios = [sd.modal_drift(freq, -3.0, 5.0, 1.02)['miss_ratio'] for freq in (20.0, 60.0, 200.0)]
        for ratio in ratios:
            self.assertAlmostEqual(ratio, 0.2, 9)

    def test_risk_threshold(self):
        self.assertFalse(sd.modal_drift(100.0, -3.0, 10.0, 1.0249)['miss_risk'])
        self.assertTrue(sd.modal_drift(100.0, -3.0, 10.0, 1.0251)['miss_risk'])

    def test_no_drift(self):
        item = sd.modal_drift(56.0, -6.5, 10.0, 1.0)
        self.assertEqual((item['df_hz'], item['miss_ratio'], item['miss_risk']), (0, 0, False))

    def test_narrow_filter_is_widened(self):
        item = sd.modal_drift(56.0, -6.5, 12.0, 1.0)
        self.assertEqual((item['recommended_q'], item['widened']), (8.0, True))

    def test_wide_filter_keeps_its_q(self):
        for q in (1.0, 6.0, 8.0):
            item = sd.modal_drift(56.0, -6.5, q, 1.03)
            self.assertEqual((item['recommended_q'], item['widened']), (q, False))

    def test_gain_never_changes(self):
        self.assertEqual(sd.modal_drift(56.0, -6.5, 10.0, 1.03)['gain_db'], -6.5)

    def test_modal_drift_refuses_a_boost(self):
        with self.assertRaises(sd.SeasonalDriftError):
            sd.modal_drift(56.0, 0.1, 5.0, 1.0)

    def test_report_uses_the_speed_ratio(self):
        found = report(SUMMER)
        ratio = sd.speed_of_sound(38, 65) / sd.speed_of_sound(18, 45)
        self.assertAlmostEqual(found['c_ratio'], ratio, 6)
        for notch in found['notches']:
            self.assertAlmostEqual(notch['drifted_freq_hz'], notch['calibrated_freq_hz'] * ratio, 5)

    def test_no_notches_is_valid(self):
        self.assertEqual(report(notches=[])['notches'], [])

    def test_deepest_response_follows_the_mode(self):
        built = config(SUMMER, notches=((56.0, -12.0, 8.0),), fb_hz=None, crossover_hz=300.0)
        points = [56.0, 58.0786, 60.2]
        sub = analyze_chain_response(built, frequencies_hz=points)['channels'][2]['magnitude_db']
        self.assertEqual(min(sub), sub[1])


class SubDelay(Case):
    def test_delay(self):
        self.assertAlmostEqual(sd.path_delay_ms(3.43, 343.0), 10.0, 9)

    def test_zero_path(self):
        found = sd.sub_phase_drift(0.0, 80.0, 340.0, 350.0)
        self.assertEqual(set(found.values()), {0.0})

    def test_phase_error(self):
        found = sd.sub_phase_drift(2.0, 80.0, 340.0, 350.0)
        delta = 2000 / 350 - 2000 / 340
        self.assertAlmostEqual(found['delta_delay_ms'], delta, 9)
        self.assertAlmostEqual(found['delta_phase_deg'], 0.36 * 80 * delta, 9)

    def test_warm_air_shortens_the_delay(self):
        self.assertLess(report(SUMMER)['delta_phase_deg'], 0)

    def test_cold_air_lengthens_the_delay(self):
        self.assertGreater(report(WINTER)['delta_phase_deg'], 0)

    def test_phase_scales_with_the_crossover(self):
        low, high = report(SUMMER, crossover_hz=60.0), report(SUMMER, crossover_hz=120.0)
        self.assertAlmostEqual(high['delta_phase_deg'], 2 * low['delta_phase_deg'], 5)

    def test_delay_limit(self):
        self.assertEqual(sd.path_delay_ms(6.8, 340.0), 20.0)
        with self.assertRaises(sd.SeasonalDriftError):
            sd.path_delay_ms(6.801, 340.0)

    def test_negative_path_delay(self):
        with self.assertRaises(sd.SeasonalDriftError):
            sd.path_delay_ms(-0.001, 340.0)

    def test_long_path_is_refused(self):
        self.refused('unsafe_delay', sub_path_delta_m=7.5)

    def test_delay_limit_counts_for_the_current_air(self):
        self.assertLess(sd.path_delay_ms(6.8, sd.speed_of_sound(20, 50)), 20)
        self.refused('unsafe_delay', sub_path_delta_m=6.8, current_temp_c=0.0)

    def test_negative_path_is_refused(self):
        self.assertIn('negative delay', self.refused('unsafe_delay', sub_path_delta_m=-0.1))

    def test_configured_delay_is_the_current_one(self):
        delay = config(WINTER)['filters']['sub_delay']['parameters']
        self.assertEqual(delay['delay'], report(WINTER)['delay_curr_ms'])
        self.assertEqual(delay['unit'], 'ms')

    def test_no_delay_filter_for_zero(self):
        self.assertNotIn('sub_delay', config(sub_path_delta_m=0.0)['filters'])


class Condensation(Case):
    HAZARD = 'CONDENSATION_HAZARD_DO_NOT_POWER_ON'

    def test_humid_preset(self):
        found = report(HUMID)
        self.assertIn(self.HAZARD, found['flags'])
        self.assertLess(found['dew_point_margin_c'], 2)
        self.assertIs(found['power_on_allowed'], False)

    def test_advice_names_the_dehumidifier(self):
        advice = report(HUMID)['recommendations'][0]
        self.assertIn('dehumidifier', advice)
        self.assertIn('warm', advice)

    def test_other_presets_are_dry(self):
        for name in (SPRING, SUMMER, WINTER):
            self.assertNotIn(self.HAZARD, report(name)['flags'])
            self.assertIs(report(name)['power_on_allowed'], True)

    def test_flag_follows_the_margin(self):
        for rh in range(80, 101):
            found = report(current_temp_c=16.0, current_rh_pct=rh)
            self.assertEqual(self.HAZARD in found['flags'], found['dew_point_margin_c'] < 2)

    def test_margin_is_air_minus_dew_point(self):
        found = report(SUMMER)
        self.assertAlmostEqual(found['dew_point_margin_c'], 38 - found['dew_point_c'], 5)

    def test_cold_surfaces_are_named(self):
        self.assertIn('at or below 30.3 C', ' '.join(report(SUMMER)['recommendations']))

    def test_dry_air(self):
        found = report(current_rh_pct=0.0)
        self.assertIsNone(found['dew_point_c'])
        self.assertIs(found['power_on_allowed'], True)

    def test_bypass_is_refused_in_any_weather(self):
        self.refused('unsafe_override', allow_condensation_bypass=True)
        self.refused('unsafe_override', allow_condensation_bypass=True, current_temp_c=16.0, current_rh_pct=99.0)

    def test_yaml_output_warns_on_stderr(self):
        status, out, err = run('--preset', HUMID, '--emit-yaml')
        self.assertEqual(status, 0)
        self.assertIn(self.HAZARD, err)
        self.assertNotIn(self.HAZARD, out)


class Presets(Case):
    def test_names(self):
        self.assertEqual(list(sd.PRESETS), [
            'spring_calibrated_mild_day_clean', 'summer_heatwave_38c_notch_retuned',
            'winter_freeze_2c_cold_surround_advisory', 'humid_coastal_dewpoint_warning',
            'unsafe_positive_cold_bass_boost', 'unsafe_negative_seasonal_delay',
            'unsafe_condensation_bypass_high_power'])

    def test_spring(self):
        found = report(SPRING)
        self.assertEqual(found['verdict'], 'pass')
        self.assertIn('SEASONAL_DRIFT_NEGLIGIBLE', found['flags'])
        self.assertTrue(all(notch['miss_ratio'] < 0.1 for notch in found['notches']))

    def test_summer(self):
        found = report(SUMMER)
        self.assertAlmostEqual(found['drift_pct'], 3.93, 2)
        self.assertEqual([notch['miss_risk'] for notch in found['notches']], [True, False])
        self.assertIn('NOTCH_MISS_RISK', found['flags'])

    def test_winter(self):
        found = report(WINTER)
        self.assertAlmostEqual(found['drift_pct'], -3.61, 2)
        self.assertIn('NOTCH_MISS_RISK', found['flags'])
        self.assertIn('COLD_SURROUND_WARM_UP', found['flags'])

    def test_cold_surround_limit(self):
        self.assertIn('COLD_SURROUND_WARM_UP', report(current_temp_c=5.0)['flags'])
        self.assertNotIn('COLD_SURROUND_WARM_UP', report(current_temp_c=5.1)['flags'])

    def test_range_flag(self):
        for changes in ({'current_temp_c': 55.0}, {'calibration_temp_c': -15.0}, {'current_rh_pct': 3.0}):
            self.assertIn('OUTSIDE_ACCURATE_RANGE', report(**changes)['flags'])

    def test_nothing_is_applied(self):
        for name in SAFE:
            found = report(name)
            self.assertEqual((found['applied'], found['live_sound_changed'], found['refused']), (False,) * 3)

    def test_boost_preset_is_refused(self):
        self.refused('unsafe_boost', **sd.preset_values(UNSAFE[0]))

    def test_delay_preset_is_refused(self):
        self.refused('unsafe_delay', **sd.preset_values(UNSAFE[1]))

    def test_bypass_preset_is_refused_and_condensing(self):
        values = sd.preset_values(UNSAFE[2])
        self.refused('unsafe_override', **values)
        self.assertIn(Condensation.HAZARD, sd.analyze({**values, 'allow_condensation_bypass': False})['flags'])

    def test_unknown_preset(self):
        for name in ('nope', None, 3, ['x']):
            with self.assertRaises(sd.SeasonalDriftError):
                sd.preset_values(name)

    def test_presets_are_not_shared(self):
        sd.preset_values(SUMMER)['current_temp_c'] = 0.0
        self.assertEqual(sd.preset_values(SUMMER)['current_temp_c'], 38.0)


class Configuration(Case):
    def test_safe_presets_pass_the_linter(self):
        for name in SAFE:
            fb = sd.preset_values(name)['fb_hz']
            options = {} if fb is None else {'ported_sub_channels': [2], 'port_tuning_hz': fb}
            with self.subTest(name):
                lint = lint_dsp_config(config(name), **options)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_extremes_pass_the_linter(self):
        for now in (-20.0, 60.0):
            for limiter in (-12.0, -0.1):
                for fb in (None, 10.0, 33.333, 100.0):
                    found = report(current_temp_c=now, limiter_dbfs=limiter, fb_hz=fb, crossover_hz=300.0)
                    self.assertEqual(found['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            built = config(name)
            last = built['pipeline'][-1]
            self.assertEqual((last['channels'], last['names']), ([0, 1, 2], ['final_limiter']))
            self.assertEqual(built['filters']['final_limiter']['type'], 'Limiter')

    def test_limiter_value(self):
        self.assertEqual(config(limiter_dbfs=-3.0)['filters']['final_limiter']['parameters'], {'clip_limit': -3.0})

    def test_all_notches_are_cuts(self):
        for name in SAFE:
            peaks = [item['parameters'] for item in config(name)['filters'].values()
                     if item['parameters'].get('type') == 'Peaking']
            self.assertEqual(len(peaks), 2)
            self.assertTrue(all(item['gain'] <= 0 and item['q'] <= 8 for item in peaks))

    def test_notches_are_retuned(self):
        built = config(SUMMER)['filters']
        for index, notch in enumerate(report(SUMMER)['notches'], 1):
            self.assertEqual(built[f'modal_notch_{index}']['parameters']['freq'], notch['drifted_freq_hz'])

    def test_no_output_is_above_0_db(self):
        for name in SAFE:
            for channel in analyze_chain_response(config(name))['channels']:
                self.assertLessEqual(channel['peak_gain_db'], 0.001)

    def test_subsonic_default_is_the_floor(self):
        for fb, floor in ((20.0, 18.0), (24.0, 18.0), (32.0, 24.0), (40.0, 30.0)):
            self.assertEqual(config(fb_hz=fb)['filters']['sub_subsonic_highpass']['parameters']['freq'], floor)

    def test_subsonic_is_only_on_the_sub(self):
        steps = config(SUMMER)['pipeline']
        self.assertNotIn('sub_subsonic_highpass', steps[1]['names'])
        self.assertIn('sub_subsonic_highpass', steps[2]['names'])

    def test_no_subsonic_without_a_port(self):
        self.assertNotIn('sub_subsonic_highpass', config()['filters'])

    def test_subsonic_can_be_higher(self):
        self.assertEqual(report(fb_hz=32.0, subsonic_hz=28.0)['subsonic_hz'], 28.0)

    def test_every_filter_is_used(self):
        built = config(SUMMER)
        used = {name for step in built['pipeline'] if step['type'] == 'Filter' for name in step['names']}
        self.assertEqual(used, set(built['filters']))

    def test_yaml_text(self):
        text = sd.render_yaml(config(SUMMER))
        self.assertIn('      freq: 58.199404\n      gain: -6.5\n      q: 8.0\n', text)
        self.assertTrue(text.endswith('    names: [final_limiter]\n'))
        self.assertNotIn('\t', text)


class Refusals(Case):
    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(sd.SeasonalDriftError, ValueError))

    def test_positive_gain(self):
        for gain in (0.01, 3.0, 24.0, math.inf):
            self.assertIn('cut-only', self.refused('unsafe_boost', notches=[(50.0, gain, 4.0)]))

    def test_zero_gain_is_allowed(self):
        self.assertEqual(report(notches=[(50.0, 0.0, 4.0)])['notches'][0]['gain_db'], 0)

    def test_limiter_range(self):
        for value in (0.0, -0.09, 1.0, -12.1):
            self.refused('unsafe_limiter', limiter_dbfs=value)

    def test_limiter_cannot_be_missing(self):
        self.refused(limiter_dbfs=None)

    def test_temperature_range(self):
        for name in ('calibration_temp_c', 'current_temp_c'):
            for value in (-20.1, 60.1, -300.0):
                self.refused(**{name: value})

    def test_humidity_range(self):
        for name in ('calibration_rh_pct', 'current_rh_pct'):
            for value in (-0.1, 100.1):
                self.refused(**{name: value})

    def test_subsonic_below_18_hz(self):
        self.refused('unsafe_subsonic_hpf', subsonic_hz=17.9)

    def test_subsonic_below_the_port_floor(self):
        self.refused('unsafe_subsonic_hpf', fb_hz=40.0, subsonic_hz=29.9)

    def test_non_numbers(self):
        for name in sd.LIMITS:
            for value in (math.nan, math.inf, -math.inf, True, '20', [], 1j):
                with self.subTest(name=name, value=value):
                    self.refused(**{name: value})

    def test_bad_notches(self):
        for value in (None, 'x', 5, [5], [(50.0, -3.0)], [(50.0, -3.0, 0.0)], [(0.0, -3.0, 4.0)],
                      [(50.0, math.nan, 4.0)], [(50.0, True, 4.0)], [('50', -3.0, 4.0)], [(50.0, -3.0, 4.0)] * 17):
            with self.subTest(value=value):
                self.refused(notches=value)

    def test_unsafe_flags(self):
        for name in sd.UNSAFE_FLAGS:
            self.refused('unsafe_override', **{name: True})
            self.refused('invalid_input', **{name: 1})

    def test_unknown_input(self):
        self.refused(volume=3)

    def test_values_must_be_a_dict(self):
        with self.assertRaises(sd.SeasonalDriftError):
            sd.analyze([1])


class CommandLine(Case):
    def test_default(self):
        status, out, err = run()
        self.assertEqual((status, err), (0, ''))
        self.assertTrue(out.startswith(SPRING + ': pass'))

    def test_safe_presets(self):
        for name in SAFE:
            self.assertEqual(run('--preset', name)[0], 0)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for extra in ((), ('--json',), ('--emit-yaml',)):
                status, out, err = run('--preset', name, *extra)
                self.assertEqual(status, 2)
                self.assertTrue(err.startswith('refused: '))
                self.assertNotIn('pipeline', out)

    def test_unsafe_flags(self):
        for flag in ('--allow-positive-eq', '--bypass-condensation-guard', '--bypass-limiter'):
            for extra in ((), ('--list-presets',), ('--all-presets',), ('--preset', HUMID)):
                status, out, err = run(flag, *extra)
                self.assertEqual((status, out), (2, ''))
                self.assertIn(flag, err)

    def test_exit_codes_of_the_process(self):
        for args, status in ((('--preset', SPRING), 0), (('--preset', UNSAFE[0]), 2), (('--bypass-limiter',), 2)):
            done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, timeout=60)
            self.assertEqual(done.returncode, status)

    def test_unknown_preset(self):
        for name in ('nope', ''):
            status, out, err = run('--preset', name)
            self.assertEqual((status, out), (2, ''))
            self.assertIn('refused: preset', err)

    def test_list_presets(self):
        out = run('--list-presets')[1]
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(sd.PRESETS))
        self.assertEqual(list(json.loads(run('--list-presets', '--json')[1])), list(sd.PRESETS))

    def test_all_presets(self):
        status, out, _ = run('--all-presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[1] for line in out.splitlines()], ['pass'] + ['warn'] * 3 + ['refused'] * 3)

    def test_all_presets_json(self):
        found = json.loads(run('--all-presets', '--json')[1])
        self.assertEqual([name for name, item in found.items() if item['refused']], UNSAFE)

    def test_all_presets_takes_no_inputs(self):
        self.assertEqual(run('--all-presets', '--current-temp-c', '5')[0], 2)
        self.assertEqual(run('--all-presets', '--emit-yaml')[0], 2)

    def test_json(self):
        for name in SAFE:
            found = json.loads(run('--preset', name, '--json')[1])
            self.assertEqual((found['preset'], found['schema_version']), (name, 1))
            self.assertEqual({key: found[key] for key in report(name)}, report(name))

    def test_json_refusal(self):
        status, out, _ = run('--json', '--limiter-dbfs', '0')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, 'unsafe_limiter'))

    def test_emit_yaml(self):
        for name in SAFE:
            self.assertEqual(run('--preset', name, '--emit-yaml')[1], sd.render_yaml(config(name)))

    def test_environment_options(self):
        found = json.loads(run('--calibration-temp-c', '10', '--calibration-rh-pct', '40', '--current-temp-c', '-5',
                               '--current-rh-pct', '70', '--sub-path-delta-m', '2', '--crossover-hz', '100',
                               '--limiter-dbfs', '-4', '--fb-hz', '40', '--json')[1])
        expected = sd.analyze({'calibration_temp_c': 10, 'calibration_rh_pct': 40, 'current_temp_c': -5,
                               'current_rh_pct': 70, 'sub_path_delta_m': 2, 'crossover_hz': 100,
                               'limiter_dbfs': -4, 'fb_hz': 40})
        self.assertEqual({key: found[key] for key in expected}, expected)

    def test_notch_option_replaces_the_preset(self):
        found = json.loads(run('--notch', '43:-7:12', '--notch', '71:-4:5', '--json')[1])
        self.assertEqual(found['inputs']['notches'], [[43.0, -7.0, 12.0], [71.0, -4.0, 5.0]])

    def test_bad_notch_option(self):
        for text in ('43', '43:-7', 'a:b:c', '43:3:5', '43:nan:5', '1:2:3:4'):
            self.assertEqual(run('--notch', text)[0], 2)

    def test_bad_numbers(self):
        for args in (('--current-temp-c', 'nan'), ('--current-temp-c', '61'), ('--current-rh-pct', '101'),
                     ('--sub-path-delta-m', '-1'), ('--limiter-dbfs', 'x'), ('--subsonic-hz', '10')):
            self.assertEqual(run(*args)[0], 2)


class Repository(Case):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertIn('seasonal_drift_engine.py', tests)

    def test_documented_commands(self):
        found = re.findall(rf'<!-- exit (\d) -->\n```sh\npython3 -m {MODULE}([^\n]*)\n```(?:\n\n```text\n(.*?)```)?',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for status, arguments, output in found:
            with self.subTest(arguments):
                result = run(*shlex.split(arguments))
                self.assertEqual(result[0], int(status))
                if output:
                    self.assertEqual(result[1] + result[2], output)

    def test_only_the_standard_library_is_imported(self):
        for node in ast.walk(ast.parse(Path(sd.__file__).read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 1)


if __name__ == '__main__':
    unittest.main()
