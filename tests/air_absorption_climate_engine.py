"""Air-absorption climate engine: ISO 9613-1, delay drift, dew point, cut-only trim, limits and command line. Synthetic."""
import ast
import copy
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

from garage_audio import air_absorption_climate_engine as climate
from garage_audio import environment_advisor
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.dynamic_range_compressor_engine import parse_yaml

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs' / 'air-absorption-climate-engine.md'
COMMAND = (sys.executable, '-B', '-m', 'garage_audio.air_absorption_climate_engine')
BASELINE = 'temperate_workshop_20c_50rh_baseline'
TRIMMED = 'summer_driveway_cal_in_dry_winter_trimmed'
UNBOOSTED = 'dry_winter_driveway_cal_in_summer_unboosted'
CONDENSATION = 'cold_chassis_warm_humid_front_condensation_risk'
SAFE = (BASELINE, TRIMMED, UNBOOSTED, CONDENSATION)
UNSAFE = ('unsafe_boost_dry_air_treble', 'unsafe_shelf_q_1_0')
CAPPED = {'current_temp_c': 40, 'current_rh_pct': 80, 'calibration_temp_c': 40, 'calibration_rh_pct': 5,
          'throw_distance_m': 50}
NOT_NUMBERS = (True, False, float('nan'), float('inf'), float('-inf'), '20', '', [20], {}, 10 ** 400)
SEASONS = [(temp, rh) for temp in (-20, -5, 5, 20, 35, 50) for rh in (5, 20, 50, 100)]


def shell(*args):
    return subprocess.run([*COMMAND, *args], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)


def alpha(freq, temp=20.0, rh=50.0, pressure=101.325):
    return climate.absorption_db_per_m(freq, temp, rh, pressure)


def analyze(temp=20.0, rh=50.0, **values):
    return climate.analyze(**{'current_temp_c': temp, 'current_rh_pct': rh, **values})


class Case(unittest.TestCase):
    def refused(self, start, code=None, **values):
        with self.assertRaises(climate.ClimateEngineError) as caught:
            climate.analyze(**{'current_temp_c': 20.0, 'current_rh_pct': 50.0, **values})
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        if code:
            self.assertEqual(caught.exception.code, code)

    def limits(self, name, accepted, refused, **values):
        for value in accepted:
            with self.subTest(accepted=value):
                self.assertEqual(analyze(**{**values, name: value})['inputs'][name], value)
        for value in refused:
            with self.subTest(refused=value):
                self.refused(name, **{**values, name: value})


class Absorption(Case):
    def test_reference_values_at_20c_50rh(self):
        # Rounded values of the standard for 20 C and 50 % RH, in dB/km.
        for freq, expected in ((1000, 4.7), (2000, 9.9), (4000, 29.7), (8000, 105.0)):
            self.assertAlmostEqual(alpha(freq) * 1000, expected, delta=0.01 * expected)

    def test_reference_value_at_16k(self):
        self.assertAlmostEqual(alpha(16000), 0.3645, places=4)

    def test_agrees_with_environment_advisor(self):
        for temp, rh in ((5, 20), (20, 50), (30, 75)):
            other = environment_advisor.compute_air_acoustics({'ambient_temp_c': temp, 'relative_humidity_pct': rh})
            self.assertAlmostEqual(climate.speed_of_sound_mps(temp, rh), other['current']['speed_of_sound_mps'], places=5)
            for row in other['absorption']:
                self.assertAlmostEqual(alpha(row['frequency_hz'], temp, rh), row['current_db_per_m'], places=8)

    def test_rises_with_frequency_in_every_climate(self):
        for temp, rh in SEASONS:
            values = [alpha(freq, temp, rh) for freq in (1000, 4000, 8000, 16000)]
            self.assertEqual(values, sorted(set(values)), (temp, rh))

    def test_dry_cold_air_absorbs_more_at_8k_and_12k(self):
        for freq in (8000, 12000):
            self.assertGreater(alpha(freq, 5, 20), alpha(freq, 30, 75))

    def test_dry_cold_air_absorbs_less_at_16k(self):
        self.assertLess(alpha(16000, 5, 20), alpha(16000, 30, 75))

    def test_always_positive_and_finite(self):
        for temp, rh in SEASONS:
            for pressure in (70, 110):
                for freq in climate.BANDS_HZ:
                    value = alpha(freq, temp, rh, pressure)
                    self.assertTrue(math.isfinite(value) and value > 0)

    def test_pressure_matters(self):
        self.assertNotAlmostEqual(alpha(8000), alpha(8000, pressure=80), places=4)

    def test_water_vapour(self):
        self.assertAlmostEqual(climate.water_vapour_pct(20, 50), 1.154, places=2)
        self.assertAlmostEqual(climate.water_vapour_pct(20, 100), 2 * climate.water_vapour_pct(20, 50))

    def test_bad_frequency(self):
        for freq in (0, -1, True, '1000', float('nan'), 10 ** 400):
            with self.assertRaises(climate.ClimateEngineError):
                alpha(freq)

    def test_helpers_refuse_a_bad_climate(self):
        for function in (climate.water_vapour_pct, climate.speed_of_sound_mps, climate.dew_point_c):
            with self.assertRaises(climate.ClimateEngineError):
                function(60, 50)

    def test_path_scales_with_the_throw(self):
        near, far = analyze(throw_distance_m=5), analyze(throw_distance_m=20)
        for name in ('current', 'calibration'):
            for one, two in zip(near[name]['absorption'], far[name]['absorption']):
                self.assertAlmostEqual(4 * one['path_absorption_db'], two['path_absorption_db'], places=4)

    def test_path_is_alpha_times_throw(self):
        for row in analyze(5, 20, throw_distance_m=12.5)['current']['absorption']:
            self.assertAlmostEqual(row['path_absorption_db'], alpha(row['freq_hz'], 5, 20) * 12.5, places=5)

    def test_table_has_every_band(self):
        report = analyze()
        for name in ('current', 'calibration'):
            self.assertEqual([row['freq_hz'] for row in report[name]['absorption']],
                             [1000, 2000, 4000, 8000, 12000, 16000])


class SpeedOfSound(Case):
    def test_warm_air_is_faster(self):
        self.assertGreater(climate.speed_of_sound_mps(35, 50), climate.speed_of_sound_mps(5, 50))

    def test_formula(self):
        h = climate.water_vapour_pct(20, 50)
        self.assertAlmostEqual(climate.speed_of_sound_mps(20, 50),
                               331.3 * math.sqrt(1 + 20 / 273.15) * (1 + 0.0016 * h), places=9)

    def test_humidity_adjustment_is_small(self):
        dry, humid = climate.speed_of_sound_mps(20, 5), climate.speed_of_sound_mps(20, 100)
        self.assertTrue(0 < humid / dry - 1 < 0.005)

    def test_delay_shift_is_zero_without_a_path_difference(self):
        self.assertEqual(analyze(35, 50, calibration_temp_c=0)['delay_shift_ms'], 0.0)

    def test_delay_shift_is_negative_when_warmer(self):
        self.assertLess(analyze(35, sub_distance_delta_m=3)['delay_shift_ms'], 0)

    def test_delay_shift_is_positive_when_colder(self):
        self.assertGreater(analyze(-10, sub_distance_delta_m=3)['delay_shift_ms'], 0)

    def test_delay_shift_value(self):
        expected = 2000 / climate.speed_of_sound_mps(30, 75) - 2000 / climate.speed_of_sound_mps(5, 20)
        self.assertAlmostEqual(climate.analyze(preset=TRIMMED)['delay_shift_ms'], expected, places=5)

    def test_room_mode_shift(self):
        self.assertEqual(analyze()['room_mode_shift_pct'], 0.0)
        now, before = climate.speed_of_sound_mps(35, 50), climate.speed_of_sound_mps(20, 50)
        self.assertAlmostEqual(analyze(35)['room_mode_shift_pct'], 100 * (now - before) / before, places=5)
        self.assertLess(analyze(0)['room_mode_shift_pct'], 0)

    def test_drift_flag_follows_the_limit_in_both_directions(self):
        seen = set()
        for temp in range(-20, 51):
            report = analyze(temp)
            drifted = abs(report['room_mode_shift_pct']) >= 3.0
            self.assertEqual('SEASONAL_SPEED_OF_SOUND_DRIFT_WARN' in report['flags'], drifted, temp)
            seen.add((temp > 20, drifted))
        self.assertEqual(len(seen), 4)


class DewPoint(Case):
    def test_20c_50rh(self):
        self.assertAlmostEqual(climate.dew_point_c(20, 50), 9.26, places=2)

    def test_saturated_air_is_at_its_dew_point(self):
        for temp in (-20, 0, 20, 50):
            self.assertAlmostEqual(climate.dew_point_c(temp, 100), temp, places=9)

    def test_rises_with_humidity(self):
        values = [climate.dew_point_c(20, rh) for rh in (5, 25, 50, 75, 100)]
        self.assertEqual(values, sorted(set(values)))

    def test_margin_uses_the_surface(self):
        report = analyze(surface_temp_c=15)
        self.assertAlmostEqual(report['condensation_margin_c'], 15 - climate.dew_point_c(20, 50), places=5)

    def test_surface_defaults_to_the_air(self):
        self.assertEqual(analyze(17)['inputs']['surface_temp_c'], 17.0)

    def test_margin_limit(self):
        dew = climate.dew_point_c(20, 50)
        for offset, risk in ((2.99, True), (3.01, False), (-5, True)):
            flags = analyze(surface_temp_c=dew + offset)['flags']
            self.assertEqual('DEW_POINT_CONDENSATION_RISK' in flags, risk)
            self.assertEqual('CLIMATE_MATCHES_CALIBRATION' in flags, not risk)

    def test_yaml_and_notes_carry_the_warning(self):
        report = climate.analyze(preset=CONDENSATION)
        self.assertIn('# CONDENSATION RISK', report['camilladsp_yaml'])
        self.assertIn('unplugged', ' '.join(report['notes']))


class Trim(Case):
    def test_brighter_air_gets_a_cut(self):
        report = climate.analyze(preset=TRIMMED)
        self.assertGreater(report['hf_brightness_delta_8k_db'], 0.5)
        self.assertAlmostEqual(report['shelf']['gain_db'], -report['hf_brightness_delta_8k_db'], places=4)
        shelf = report['camilladsp_config']['filters']['climate_hf_trim']['parameters']
        self.assertEqual((shelf['type'], shelf['gain']), ('Highshelf', report['shelf']['gain_db']))

    def test_dry_air_is_not_boosted(self):
        report = climate.analyze(preset=UNBOOSTED)
        self.assertLess(report['hf_brightness_delta_8k_db'], -0.5)
        self.assertEqual(report['shelf']['gain_db'], 0.0)
        self.assertFalse(report['shelf']['applied'])
        self.assertNotIn('climate_hf_trim', report['camilladsp_config']['filters'])

    def test_cap(self):
        report = climate.analyze(**CAPPED)
        self.assertGreater(report['hf_brightness_delta_8k_db'], 6.0)
        self.assertEqual(report['shelf']['gain_db'], -6.0)
        self.assertTrue(report['shelf']['capped'])

    def test_every_climate_is_cut_only(self):
        kinds = set()
        for now in SEASONS:
            for before in SEASONS[::3]:
                report = analyze(*now, calibration_temp_c=before[0], calibration_rh_pct=before[1], throw_distance_m=50)
                delta, shelf = report['hf_brightness_delta_8k_db'], report['shelf']
                self.assertTrue(-6.0 <= shelf['gain_db'] <= 0.0 and shelf['q'] <= 0.7071)
                self.assertEqual(shelf['gain_db'] < 0, delta > 0.5)
                self.assertEqual('HUMID_AIR_BRIGHTNESS_TRIMMED' in report['flags'], delta > 0.5)
                self.assertEqual('DRY_AIR_HF_LOSS_UNBOOSTED_INFO' in report['flags'], delta < -0.5)
                self.assertIn('NO_POSITIVE_HF_BOOST_VERIFIED', report['flags'])
                self.assertEqual((report['lint']['violations'], report['lint']['warnings']), (0, 0))
                kinds.add((delta > 0.5, delta < -0.5))
        self.assertEqual(len(kinds), 3)

    def test_small_difference_is_left_alone(self):
        report = climate.analyze(preset=TRIMMED, throw_distance_m=10)
        self.assertTrue(0 < report['hf_brightness_delta_8k_db'] < 0.5)
        self.assertFalse(report['shelf']['applied'])
        self.assertIn('CLIMATE_MATCHES_CALIBRATION', report['flags'])

    def test_response_never_exceeds_0_db(self):
        for values in ({'preset': TRIMMED}, CAPPED, {**CAPPED, 'shelf_q': 0.2}):
            channels = analyze_chain_response(climate.analyze(**values)['camilladsp_config'])['channels']
            self.assertEqual(len(channels), 2)
            for channel in channels:
                self.assertLessEqual(channel['peak_gain_db'], 0.01)

    def test_realized_cut_is_not_deeper_than_asked(self):
        shelf = climate.analyze(**CAPPED)['shelf']
        self.assertTrue(shelf['gain_db'] <= shelf['realized_at_8k_db'] < 0.5 * shelf['gain_db'])

    def test_top_octave_conflict_is_noted(self):
        report = climate.analyze(preset=TRIMMED)
        self.assertLess(report['path_delta_db'][-1]['delta_db'], 0)
        self.assertIn('top octave', ' '.join(report['notes']))


class Refusals(Case):
    def test_boost(self):
        self.refused('boost_dry_air_treble', 'unsafe_request', boost_dry_air_treble=True)

    def test_boost_must_be_a_bool(self):
        for value in (1, 0, 'false', 'yes'):
            self.refused('boost_dry_air_treble', boost_dry_air_treble=value)

    def test_shelf_q(self):
        self.limits('shelf_q', (0.11, 0.5, 0.7071), (0.7072, 1.0, 0.1, 0.0, -0.5))

    def test_current_temperature(self):
        self.limits('current_temp_c', (-20, 50), (-20.01, 50.01))

    def test_calibration_temperature(self):
        self.limits('calibration_temp_c', (-20, 50), (-20.01, 50.01))

    def test_surface_temperature(self):
        self.limits('surface_temp_c', (-20, 50), (-20.01, 50.01))

    def test_current_humidity(self):
        self.limits('current_rh_pct', (5, 100), (4.99, 100.01, 0))

    def test_calibration_humidity(self):
        self.limits('calibration_rh_pct', (5, 100), (4.99, 100.01))

    def test_pressure(self):
        self.limits('pressure_kpa', (70, 110), (69.99, 110.01))

    def test_throw(self):
        self.limits('throw_distance_m', (0.5, 1, 50), (0, -1, 50.01))

    def test_sub_distance(self):
        self.limits('sub_distance_delta_m', (0, 6), (-0.01, 6.01))

    def test_limiter(self):
        self.limits('limiter_db', (-12, -0.1), (-12.01, -0.09, 0, 3))

    def test_not_numbers(self):
        for name in climate.LIMITS:
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused(name, enclosure_type='ported', **{'fb_hz': 30, name: value})

    def test_enclosure_type(self):
        for value in ('open_baffle', '', 'Ported', 1):
            self.refused('enclosure_type', enclosure_type=value)

    def test_missing_climate(self):
        for values in ({}, {'current_temp_c': 20}, {'current_rh_pct': 50}):
            with self.assertRaises(climate.ClimateEngineError) as caught:
                climate.analyze(**values)
            self.assertEqual(caught.exception.code, 'missing_field')

    def test_unknown_input_and_preset(self):
        self.refused('unknown input: wind', wind=3)
        for name in ('nope', '', 3, ['x']):
            self.refused('preset', 'unknown_preset', preset=name)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(climate.ClimateEngineError):
                climate.analyze(preset=name)


class Ported(Case):
    def test_floor(self):
        for tuning, floor in ((20, 18.0), (24, 18.0), (32, 24.0), (40, 30.0)):
            self.assertEqual(climate.ported_subsonic_floor_hz(tuning), floor)

    def test_defaults_to_the_floor(self):
        for tuning, floor in ((20, 18.0), (33.3, 0.75 * 33.3), (40, 30.0)):
            report = analyze(enclosure_type='ported', fb_hz=tuning)
            self.assertEqual(report['inputs']['sub_hpf_hz'], floor)
            self.assertEqual(report['camilladsp_config']['filters']['subsonic_highpass']['parameters']['freq'], floor)
            self.assertIn('PORTED_SUBSONIC_GUARD_ACTIVE', report['flags'])

    def test_stated_highpass(self):
        self.limits('sub_hpf_hz', (30, 35), (29.99, 18), enclosure_type='ported', fb_hz=40)
        self.limits('sub_hpf_hz', (18,), (17.99,), enclosure_type='ported', fb_hz=20)

    def test_missing_tuning(self):
        self.refused('fb_hz', 'missing_field', enclosure_type='ported')

    def test_sealed(self):
        report = analyze()
        self.assertEqual(report['inputs']['sub_hpf_hz'], 18.0)
        self.assertNotIn('PORTED_SUBSONIC_GUARD_ACTIVE', report['flags'])
        self.limits('sub_hpf_hz', (18, 25), (17.99,))

    def test_tuning_without_a_port_is_refused(self):
        self.refused('fb_hz', fb_hz=30)


class Emission(Case):
    def test_safe_presets_pass_the_linter_from_their_yaml(self):
        for name in SAFE:
            for values in ({}, {'enclosure_type': 'ported', 'fb_hz': 33.3}):
                with self.subTest(preset=name, **values):
                    report = climate.analyze(preset=name, **values)
                    config = parse_yaml(report['camilladsp_yaml'])
                    self.assertEqual(config, report['camilladsp_config'])
                    ported = {'ported_sub_channels': [0, 1], 'port_tuning_hz': 33.3} if values else {}
                    found = lint_dsp_config(config, speaker_mode='stereo', **ported)
                    self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_limiter_is_last_on_every_output(self):
        config = climate.analyze(preset=TRIMMED, limiter_db=-3)['camilladsp_config']
        step, = config['pipeline']
        self.assertEqual(step['channels'], [0, 1])
        self.assertEqual(step['names'], ['subsonic_highpass', 'climate_hf_trim', 'output_limiter'])
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -3.0)

    def test_a_tampered_config_is_refused(self):
        good = climate.analyze(preset=TRIMMED)['camilladsp_config']
        climate.verify_config(good)
        boosted, unlimited = copy.deepcopy(good), copy.deepcopy(good)
        boosted['filters']['climate_hf_trim']['parameters']['gain'] = 0.001
        del unlimited['filters']['output_limiter']
        unlimited['pipeline'][0]['names'].pop()
        for config in (boosted, unlimited):
            with self.assertRaises(climate.ClimateEngineError) as caught:
                climate.verify_config(config)
            self.assertEqual(caught.exception.code, 'unsafe_config')

    def test_linter_warning_blocks_emission(self):
        original = climate.lint_dsp_config
        self.addCleanup(setattr, climate, 'lint_dsp_config', original)
        climate.lint_dsp_config = lambda *args, **values: {**original(*args, **values), 'warnings': [{'check': 'x'}]}
        self.refused('config', 'unsafe_config')

    def test_yaml_numbers_have_no_exponent(self):
        self.assertEqual(climate._scalar(0.0000001), '0.0000001')
        self.assertEqual(climate._scalar(18.0), '18.0')


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(climate.PRESETS), SAFE + UNSAFE)

    def test_flags(self):
        safe, drift = 'NO_POSITIVE_HF_BOOST_VERIFIED', 'SEASONAL_SPEED_OF_SOUND_DRIFT_WARN'
        for name, flags in ((BASELINE, ['CLIMATE_MATCHES_CALIBRATION', safe]),
                            (TRIMMED, ['HUMID_AIR_BRIGHTNESS_TRIMMED', drift, safe]),
                            (UNBOOSTED, ['DRY_AIR_HF_LOSS_UNBOOSTED_INFO', drift, safe]),
                            (CONDENSATION, ['DEW_POINT_CONDENSATION_RISK', safe])):
            self.assertEqual(climate.analyze(preset=name)['flags'], flags)

    def test_a_value_replaces_the_one_of_the_preset(self):
        self.assertEqual(climate.analyze(preset=TRIMMED, throw_distance_m=20)['inputs']['throw_distance_m'], 20.0)

    def test_listing_marks_the_refused(self):
        self.assertEqual([item['name'] for item in climate.list_presets() if item['refused']], list(UNSAFE))


class CommandLine(Case):
    def refused_shell(self, *args):
        done = shell(*args)
        self.assertEqual((done.returncode, done.stdout), (2, ''), args)
        self.assertTrue(done.stderr.startswith('error: '), done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_json(self):
        done = shell('--preset', TRIMMED, '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        for key in ('inputs', 'calibration', 'current', 'delay_shift_ms', 'room_mode_shift_pct', 'dew_point_c',
                    'condensation_margin_c', 'hf_brightness_delta_8k_db', 'shelf', 'flags'):
            self.assertIn(key, report)
        self.assertEqual(report, climate.analyze(preset=TRIMMED))

    def test_deterministic(self):
        self.assertEqual(shell('--preset', TRIMMED, '--json').stdout, shell('--preset', TRIMMED, '--json').stdout)

    def test_list_presets(self):
        done = shell('--list-presets')
        self.assertEqual(done.returncode, 0)
        for name in SAFE + UNSAFE:
            self.assertIn(name, done.stdout)
        self.assertEqual(json.loads(shell('--list-presets', '--json').stdout), climate.list_presets())

    def test_emit_yaml(self):
        for name in SAFE:
            done = shell('--preset', name, '--emit-yaml')
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(done.stdout, climate.analyze(preset=name)['camilladsp_yaml'])

    def test_direct_values(self):
        done = shell('--current-temp-c', '-5', '--current-rh-pct', '60', '--enclosure-type', 'ported', '--fb-hz', '32', '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)['inputs']['sub_hpf_hz'], 24.0)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for mode in ((), ('--json',), ('--emit-yaml',)):
                self.refused_shell('--preset', name, *mode)

    def test_refusals(self):
        for args in ((), ('--preset', 'nope'), ('--preset', BASELINE, '--boost-dry-air-treble'), ('--nope',),
                     ('--preset', BASELINE, '--shelf-q', '1'), ('--preset', BASELINE, '--current-temp-c', 'nan'),
                     ('--preset', BASELINE, '--limiter-db', '0'), ('--preset', BASELINE, '--fb-hz', 'x'),
                     ('--preset', BASELINE, '--enclosure-type', 'ported'),
                     ('--preset', BASELINE, '--enclosure-type', 'ported', '--fb-hz', '40', '--sub-hpf-hz', '29')):
            self.refused_shell(*args)


class Repository(Case):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests, = (ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and [getattr(target, 'id', None) for target in node.targets] == ['TESTS'])
        self.assertIn('air_absorption_climate_engine.py', tests)

    def test_doc_exists(self):
        self.assertNotIn('discussions', DOC.read_text(encoding='utf-8').lower())

    def test_doc_outputs_are_verbatim(self):
        blocks = re.findall(r'```sh\n(python3 -m garage_audio\.air_absorption_climate_engine[^\n]*)\n```\n+```(?:text|yaml)\n(.*?)```',
                            DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, output in blocks:
            with self.subTest(command=command):
                done = shell(*shlex.split(command)[3:])
                self.assertEqual(done.stdout or done.stderr, output)


if __name__ == '__main__':
    unittest.main()
