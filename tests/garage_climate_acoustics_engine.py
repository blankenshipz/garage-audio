"""The garage climate engine: physics, PEQ drift, protection, refusals, YAML, command and guide.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
python3 -m unittest tests/garage_climate_acoustics_engine.py from the top folder of the repository.
"""
import ast
import contextlib
import copy
import io
import json
import math
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import garage_climate_acoustics_engine as gc
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.subwoofer_excursion_protection_engine import parse_yaml

MODULE = 'garage_audio.garage_climate_acoustics_engine'
PAGE = ROOT / 'docs/garage-climate-acoustics-engine.md'
SAFE_FLAGS = {
    'winter_to_summer_35c_peq_detuned': [gc.DETUNED],
    'freezing_garage_cold_surround_warmup': [gc.COLD],
    'humid_summer_cold_slab_condensation_risk': [gc.CONDENSATION],
    'mild_spring_nominal_baseline': [],
    'hot_42c_garage_amp_derating': [gc.HOT],
    'long_patio_throw_delay_drift': [gc.TOF]}
UNSAFE = ('unsafe_rh_120pct', 'unsafe_positive_peq_filter')
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, '20', [20], {}, 10 ** 400)


def peq(freq=40.0, gain=-6.0, q=10.0, name='mode'):
    return {'name': name, 'freq_hz': freq, 'gain_db': gain, 'q': q}


def setup(**changes):
    return {'cal_temp_c': 20.0, 'cal_rh_pct': 50.0, 'cur_temp_c': 20.0, 'cur_rh_pct': 50.0, 'peq_filters': [peq()],
            **changes}


def analyze(**changes):
    return gc.analyze_climate(setup(**changes))


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def refused(self, code=None, **changes):
        with self.assertRaises(gc.GarageClimateAcousticsError) as caught:
            analyze(**changes)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception.message


class SpeedOfSoundTest(Case):
    def test_dry_air_at_zero(self):
        self.assertAlmostEqual(gc.speed_of_sound(0, 0), 331.3, places=9)

    def test_dry_air_at_20(self):
        self.assertAlmostEqual(gc.speed_of_sound(20, 0), 343.2146, places=3)

    def test_humid_air_at_20(self):
        # p_sat 23.326 hPa, h 0.0115105, factor 1.0018417.
        self.assertAlmostEqual(gc.speed_of_sound(20, 50), 343.8467, places=2)

    def test_vapour_fraction(self):
        self.assertAlmostEqual(gc.vapour_fraction(20, 50), 0.01151, places=4)
        self.assertEqual(gc.vapour_fraction(20, 0), 0)

    def test_rises_with_temperature(self):
        for humidity in (0, 50, 100):
            speeds = [gc.speed_of_sound(temp, humidity) for temp in range(-40, 71)]
            self.assertEqual(speeds, sorted(set(speeds)))

    def test_rises_with_humidity(self):
        for temp in (-40, 0, 20, 70):
            speeds = [gc.speed_of_sound(temp, humidity) for humidity in range(0, 101, 5)]
            self.assertEqual(speeds, sorted(set(speeds)))

    def test_humidity_matters_little(self):
        self.assertLess(gc.speed_of_sound(20, 100) / gc.speed_of_sound(20, 0), 1.004)

    def test_refuses_bad_climate(self):
        for temp, humidity in ((-41, 50), (71, 50), (20, -1), (20, 101), (math.nan, 50), (20, None)):
            with self.subTest(temp=temp, humidity=humidity), self.assertRaises(gc.GarageClimateAcousticsError):
                gc.speed_of_sound(temp, humidity)


class ModeShiftTest(Case):
    def test_same_climate(self):
        self.assertEqual(gc.shift_ratio(20, 50, 20, 50), 1)

    def test_dry_ratio_is_the_root_of_the_temperatures(self):
        self.assertAlmostEqual(gc.shift_ratio(0, 0, 35, 0), math.sqrt(308.15 / 273.15), places=12)
        self.assertAlmostEqual(gc.shift_ratio(0, 0, 35, 0), 1.06214, places=5)

    def test_ratio_back_is_the_inverse(self):
        self.assertAlmostEqual(gc.shift_ratio(0, 70, 35, 50) * gc.shift_ratio(35, 50, 0, 70), 1, places=12)

    def test_shifted_frequency_of_every_filter(self):
        report = analyze(cur_temp_c=30.0, peq_filters=[peq(30), peq(60, q=1), peq(90, q=20)])
        ratio = gc.shift_ratio(20, 50, 30, 50)
        for item in report['peq']['filters']:
            self.assertAlmostEqual(item['shifted_freq_hz'], item['original_freq_hz'] * ratio, places=4)
        self.assertAlmostEqual(report['speed_of_sound']['shift_ratio'], ratio, places=6)

    def test_colder_moves_down(self):
        self.assertLess(analyze(cur_temp_c=6.0)['peq']['filters'][0]['shift_hz'], 0)


class DetuningTest(Case):
    def test_threshold(self):
        # Half the bandwidth of Q 10 is 5 %.
        self.assertFalse(gc.adjust_filter(peq(100, q=10), 1.05)['detuned'])
        self.assertTrue(gc.adjust_filter(peq(100, q=10), 1.0501)['detuned'])
        self.assertTrue(gc.adjust_filter(peq(100, q=10), 0.9499)['detuned'])

    def test_wide_filters_are_never_flagged(self):
        for q in (0.1, 1, 4.99):
            report = analyze(cal_temp_c=-40.0, cur_temp_c=70.0, surface_temp_c=70.0, peq_filters=[peq(q=q)])
            self.assertNotIn(gc.DETUNED, report['flags'])
            self.assertFalse(report['peq']['filters'][0]['narrow'])

    def test_q_of_five_is_narrow(self):
        self.assertTrue(gc.adjust_filter(peq(q=5.0), 1.11)['detuned'])
        self.assertFalse(gc.adjust_filter(peq(q=4.999), 1.11)['detuned'])

    def test_adjusted_values_by_hand(self):
        item = gc.adjust_filter(peq(100, q=20), 1.05)
        self.assertEqual(item['adjusted_freq_hz'], 105.0)
        # 1 / (1.05 - 1 / 1.05) = 10.2439, below 105 / 10 = 10.5; times 0.9.
        self.assertAlmostEqual(item['adjusted_q'], 9.2195, places=3)

    def test_adjusted_q_when_colder(self):
        # 95 / 10 = 9.5 is now below 1 / (1 / 0.95 - 0.95) = 9.7436.
        self.assertAlmostEqual(gc.adjust_filter(peq(100, q=20), 0.95)['adjusted_q'], 8.55, places=3)

    def test_old_mode_stays_in_the_band(self):
        for q in (5, 8, 20, 50):
            for ratio in (0.82, 0.9, 0.95, 0.985, 1.015, 1.05, 1.1, 1.22):
                item = gc.adjust_filter(peq(50, -6, q), ratio)
                if item['detuned']:
                    with self.subTest(q=q, ratio=ratio):
                        center, new_q = item['adjusted_freq_hz'], item['adjusted_q']
                        self.assertLess(abs(center - 50), center / new_q / 2)
                        self.assertLessEqual(gc.peaking_gain_db(50, center, -6, new_q), -3)

    def test_q_never_rises(self):
        for q in (0.5, 5, 8, 12, 50):
            for step in range(82, 123):
                item = gc.adjust_filter(peq(q=q), step / 100)
                self.assertTrue(item['adjusted_q'] < q if item['detuned'] else item['adjusted_q'] == q)

    def test_gain_is_kept(self):
        for item in gc.analyze_preset('winter_to_summer_35c_peq_detuned')['peq']['filters']:
            self.assertLessEqual(item['gain_db'], 0)
        self.assertEqual(gc.adjust_filter(peq(gain=-7.5), 1.2)['gain_db'], -7.5)

    def test_other_filters_keep_their_values(self):
        item = gc.analyze_preset('winter_to_summer_35c_peq_detuned')['peq']['filters'][2]
        self.assertEqual((item['adjusted_freq_hz'], item['adjusted_q'], item['detuned']), (80.0, 2.0, False))

    def test_detuned_count(self):
        self.assertEqual(gc.analyze_preset('winter_to_summer_35c_peq_detuned')['peq']['detuned_count'], 2)

    def test_empty_bank(self):
        report = analyze(peq_filters=[])
        self.assertEqual((report['peq']['filters'], report['lint']['verdict']), ([], 'pass'))

    def test_peaking_gain(self):
        self.assertAlmostEqual(gc.peaking_gain_db(50, 50, -6, 7), -6, places=9)
        edge = 50 * (math.sqrt(1 + 1 / (4 * 49)) + 1 / 14)
        self.assertAlmostEqual(gc.peaking_gain_db(edge, 50, -6, 7), -3, places=9)


class DelayTest(Case):
    def test_by_hand(self):
        # 34 / 340 is 100 ms and 34 / 350 is 97.1429 ms.
        self.assertAlmostEqual(gc.delay_drift_ms(34, 340, 350), -2.857143, places=6)

    def test_sign(self):
        self.assertGreater(gc.delay_drift_ms(10, 350, 340), 0)

    def test_zero_throw(self):
        self.assertEqual(analyze(cur_temp_c=30.0, throw_distance_m=0)['time_of_flight']['delta_delay_ms'], 0)

    def test_no_throw_gives_null(self):
        report = analyze(cal_temp_c=-20.0)
        self.assertEqual(report['time_of_flight'], {'throw_distance_m': None, 'delta_delay_ms': None})
        self.assertNotIn(gc.TOF, report['flags'])

    def test_threshold(self):
        per_metre = abs(gc.delay_drift_ms(1, gc.speed_of_sound(10, 50), gc.speed_of_sound(30, 50)))
        for factor, flagged in ((0.999, False), (1.0, True), (1.001, True)):
            report = analyze(cal_temp_c=10.0, cur_temp_c=30.0, throw_distance_m=0.5 / per_metre * factor)
            self.assertEqual(gc.TOF in report['flags'], flagged, factor)

    def test_colder_is_flagged_too(self):
        report = analyze(cal_temp_c=30.0, cur_temp_c=8.0, throw_distance_m=20)
        self.assertGreater(report['time_of_flight']['delta_delay_ms'], 0.5)
        self.assertIn(gc.TOF, report['flags'])


class DewPointTest(Case):
    def test_by_hand(self):
        # gamma = -0.693147 + 352.4 / 263.12 = 0.646166; 243.12 * 0.646166 / 16.973834.
        self.assertAlmostEqual(gc.dew_point_c(20, 50), 9.2552, places=3)

    def test_saturated_air(self):
        for temp in (-40, 0, 25, 70):
            self.assertAlmostEqual(gc.dew_point_c(temp, 100), temp, places=9)

    def test_dry_air_is_finite(self):
        self.assertEqual(gc.dew_point_c(20, 0), gc.dew_point_c(20, 0.01))
        self.assertLess(gc.dew_point_c(20, 0), -60)

    def test_rises_with_humidity(self):
        points = [gc.dew_point_c(25, humidity) for humidity in range(1, 101)]
        self.assertEqual(points, sorted(set(points)))

    def test_margin(self):
        wet = analyze(surface_temp_c=15.0)['condensation']
        self.assertAlmostEqual(wet['condensation_margin_c'], 15 - 9.2552, places=3)
        self.assertTrue(wet['safe_to_power_on'])

    def test_surface_defaults_to_the_air(self):
        self.assertEqual(analyze()['condensation']['surface_temp_c'], 20.0)

    def test_threshold(self):
        dew = gc.dew_point_c(20, 50)
        for margin, flagged in ((1.99, True), (2.0, True), (2.01, False)):
            report = analyze(surface_temp_c=dew + margin)
            self.assertEqual(gc.CONDENSATION in report['flags'], flagged, margin)
            self.assertEqual(report['condensation']['safe_to_power_on'], not flagged)

    def test_warning_is_in_the_report_and_the_yaml(self):
        report = gc.analyze_preset('humid_summer_cold_slab_condensation_risk')
        self.assertLess(report['condensation']['condensation_margin_c'], 0)
        self.assertIn('Do not power on', report['recommendations'][0])
        self.assertIn('# CONDENSATION RISK', report['camilladsp_yaml'])


class ProtectionTest(Case):
    def test_cold_threshold(self):
        for temp, trim in ((-40.0, -6), (4.99, -6), (5.0, 0), (20.0, 0)):
            report = analyze(cur_temp_c=temp)
            self.assertEqual(report['protection']['protection_trim_db'], trim, temp)
            self.assertEqual(gc.COLD in report['flags'], trim < 0)

    def test_hot_threshold(self):
        for temp, trim, limiter in ((37.99, 0, -1), (38.0, -3, -4), (70.0, -3, -4)):
            guard = analyze(cur_temp_c=temp, cur_rh_pct=10.0)['protection']
            self.assertEqual((guard['protection_trim_db'], guard['limiter_dbfs']), (trim, limiter), temp)

    def test_hot_limiter_stops_at_the_floor(self):
        for given, expected in ((-0.1, -3.1), (-9.0, -12.0), (-10.0, -12.0), (-12.0, -12.0)):
            guard = analyze(cur_temp_c=42.0, cur_rh_pct=10.0, limiter_dbfs=given)['protection']
            self.assertAlmostEqual(guard['limiter_dbfs'], expected, places=9)

    def test_cold_keeps_the_limiter(self):
        self.assertEqual(analyze(cur_temp_c=0.0, limiter_dbfs=-2.0)['protection']['limiter_dbfs'], -2.0)

    def test_trim_is_the_sum_and_never_a_boost(self):
        for temp in range(-40, 71, 5):
            guard = analyze(cur_temp_c=float(temp))['protection']
            self.assertEqual(guard['protection_trim_db'], guard['cold_surround_trim_db'] + guard['high_temp_trim_db'])
            self.assertLessEqual(guard['protection_trim_db'], 0)

    def test_trim_is_in_the_yaml(self):
        for name, gain in (('freezing_garage_cold_surround_warmup', -6.0), ('hot_42c_garage_amp_derating', -3.0)):
            filters = parse_yaml(gc.analyze_preset(name)['camilladsp_yaml'])['filters']
            self.assertEqual(filters['climate_protection_trim'],
                             {'type': 'Gain', 'parameters': {'gain': gain, 'scale': 'dB'}})

    def test_no_trim_without_a_reason(self):
        self.assertNotIn('climate_protection_trim', analyze()['camilladsp_yaml'])


class RefusalTest(Case):
    def test_humidity(self):
        for name in ('cal_rh_pct', 'cur_rh_pct'):
            for value in (-0.1, 100.1, 120):
                self.assertIn(name, self.refused(**{name: value}))

    def test_temperature(self):
        for name in ('cal_temp_c', 'cur_temp_c', 'surface_temp_c'):
            for value in (-40.1, 70.1):
                self.assertIn(name, self.refused(**{name: value}))

    def test_limits_themselves_are_allowed(self):
        for temp, humidity in ((-40, 0), (-40, 100), (70, 0), (70, 100)):
            self.assertTrue(analyze(cal_temp_c=temp, cur_temp_c=temp, cal_rh_pct=humidity, cur_rh_pct=humidity)['ok'])

    def test_operation_in_condensation(self):
        self.refused('unsafe_request', allow_condensation_operation=True)
        for value in (1, 'yes', None, 0):
            self.refused(allow_condensation_operation=value)
        self.assertTrue(analyze(allow_condensation_operation=False)['ok'])

    def test_negative_throw(self):
        self.assertIn('throw_distance_m', self.refused(throw_distance_m=-0.1))

    def test_boost(self):
        for gain in (0.01, 4, 12):
            self.assertIn('cut-only', self.refused(peq_filters=[peq(gain=gain)]))

    def test_filter_q(self):
        for q in (0, -1, 51):
            self.assertIn('.q', self.refused(peq_filters=[peq(q=q)]))

    def test_filter_frequency(self):
        for freq in (0, -40, 9.9, 24000):
            self.assertIn('freq_hz', self.refused(peq_filters=[peq(freq=freq)]))

    def test_limiter(self):
        for value in (0, -0.05, 3, -12.1):
            self.assertIn('limiter_dbfs', self.refused(limiter_dbfs=value))

    def test_not_numbers(self):
        for name in ('cal_temp_c', 'cal_rh_pct', 'cur_temp_c', 'cur_rh_pct', 'surface_temp_c', 'throw_distance_m',
                     'limiter_dbfs'):
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused(**{name: value})

    def test_not_numbers_in_a_filter(self):
        for name in ('freq_hz', 'gain_db', 'q'):
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused(peq_filters=[{**peq(), name: value}])

    def test_missing_fields(self):
        for name in gc.REQUIRED:
            payload = setup()
            del payload[name]
            with self.assertRaises(gc.GarageClimateAcousticsError) as caught:
                gc.analyze_climate(payload)
            self.assertEqual(caught.exception.code, 'missing_field')
            self.assertIn(name, caught.exception.message)

    def test_missing_filter_fields(self):
        for name in ('name', 'freq_hz', 'gain_db', 'q'):
            item = peq()
            del item[name]
            self.refused('missing_field', peq_filters=[item])

    def test_unknown_fields(self):
        self.refused('unknown_field', gain_db=3)
        self.refused('unknown_field', peq_filters=[{**peq(), 'boost': 3}])

    def test_wrong_shapes(self):
        for payload in (None, [], 'text', 1):
            with self.assertRaises(gc.GarageClimateAcousticsError):
                gc.analyze_climate(payload)
        for filters in ({}, 'text', [1], [peq()] * 33):
            self.refused(peq_filters=filters)

    def test_filter_names(self):
        for name in ('', '  ', 5, 'a\nb', 'x' * 65):
            self.refused(peq_filters=[peq(name=name)])

    def test_unknown_preset(self):
        for name in ('nope', None, ['x']):
            with self.assertRaises(gc.GarageClimateAcousticsError) as caught:
                gc.analyze_preset(name)
            self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(gc.GarageClimateAcousticsError, ValueError))
        self.assertEqual(gc.error_payload(gc.GarageClimateAcousticsError('text', 'code')),
                         {'code': 'code', 'message': 'text'})


class ShelfTest(Case):
    SHELF = {'name': 'low', 'type': 'lowshelf', 'freq_hz': 90, 'gain_db': -3, 'q': 0.7071}

    def test_shelves_are_emitted(self):
        for kind, name in (('lowshelf', 'Lowshelf'), ('highshelf', 'Highshelf')):
            report = analyze(shelf_filters=[{**self.SHELF, 'type': kind}])
            values = parse_yaml(report['camilladsp_yaml'])['filters']['shelf_01_low']['parameters']
            self.assertEqual(values, {'type': name, 'freq': 90.0, 'gain': -3.0, 'q': 0.7071})
            self.assertEqual(report['lint']['verdict'], 'pass')

    def test_refusals(self):
        for change in ({'q': 0.7072}, {'q': 1}, {'q': 0}, {'gain_db': 1}, {'type': 'peaking'}, {'type': []},
                       {'freq_hz': 0}):
            self.refused(shelf_filters=[{**self.SHELF, **change}])


class YamlTest(Case):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE_FLAGS:
            with self.subTest(name):
                report = gc.analyze_preset(name)
                lint = lint_dsp_config(parse_yaml(report['camilladsp_yaml']), max_gain_db=0.0)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_every_safe_preset_is_cut_only_with_a_limiter(self):
        for name in SAFE_FLAGS:
            config = parse_yaml(gc.analyze_preset(name)['camilladsp_yaml'])
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
            last = config['filters'][config['pipeline'][0]['names'][-1]]
            self.assertEqual(last['type'], 'Limiter')
            self.assertTrue(-12 <= last['parameters']['clip_limit'] <= -0.1)

    def test_adjusted_values_are_emitted(self):
        report = gc.analyze_preset('winter_to_summer_35c_peq_detuned')
        filters = list(parse_yaml(report['camilladsp_yaml'])['filters'].values())
        for item, emitted in zip(report['peq']['filters'], filters):
            self.assertEqual((emitted['parameters']['freq'], emitted['parameters']['q'], emitted['parameters']['gain']),
                             (item['adjusted_freq_hz'], item['adjusted_q'], item['gain_db']))

    def test_extreme_filters_pass_the_linter(self):
        for freq in (10, 19000):
            for q in (0.1, 50):
                for temp in (-40.0, 70.0):
                    report = analyze(cur_temp_c=temp, peq_filters=[peq(freq, -40, q)])
                    self.assertEqual(report['lint']['verdict'], 'pass')

    def test_odd_and_equal_names(self):
        names = ['x: # "y"', 'x: # "y"', '\u00e9', '- a']
        filters = parse_yaml(analyze(peq_filters=[peq(name=name) for name in names])['camilladsp_yaml'])['filters']
        self.assertEqual(len(filters), 5)
        self.assertTrue(all(re.fullmatch(r'\w+', name, re.ASCII) for name in filters))

    def test_devices_are_placeholders(self):
        devices = parse_yaml(gc.emit_camilladsp_yaml(setup()))['devices']
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_unsafe_configurations_are_caught(self):
        good = parse_yaml(gc.emit_camilladsp_yaml(setup(cur_temp_c=0.0)))
        self.assertTrue(gc.assert_safe_config(good))
        first = next(iter(good['filters']))
        for name, key, value in ((first, 'gain', 1.0), (first, 'q', 0.0), (first, 'type', 'Highpass'),
                                 ('climate_protection_trim', 'gain', 0.5),
                                 ('climate_protection_trim', 'scale', 'linear'),
                                 ('climate_limiter', 'clip_limit', 0.0)):
            bad = copy.deepcopy(good)
            bad['filters'][name]['parameters'][key] = value
            with self.subTest(name=name, key=key), self.assertRaises(gc.GarageClimateAcousticsError):
                gc.assert_safe_config(bad)
        bad = copy.deepcopy(good)
        bad['pipeline'][0]['names'].reverse()
        for config in (bad, {}, None):
            with self.assertRaises(gc.GarageClimateAcousticsError):
                gc.assert_safe_config(config)


class PresetTest(Case):
    def test_flags(self):
        for name, flags in SAFE_FLAGS.items():
            with self.subTest(name):
                report = gc.analyze_preset(name)
                self.assertEqual(report['flags'], flags)
                self.assertEqual(report['status'], 'WARN' if flags else 'PASS')
                self.assertEqual(len(report['recommendations']), len(flags))

    def test_unsafe_presets_are_refused(self):
        for name, word in zip(UNSAFE, ('cur_rh_pct', 'cut-only')):
            with self.assertRaisesRegex(gc.GarageClimateAcousticsError, word):
                gc.analyze_preset(name)

    def test_list(self):
        presets = gc.list_presets()
        self.assertEqual({item['name'] for item in presets}, {*SAFE_FLAGS, *UNSAFE})
        self.assertEqual({item['name'] for item in presets if item['refused']}, set(UNSAFE))

    def test_payload_is_a_copy(self):
        gc.preset_payload(gc.DEFAULT_PRESET)['peq_filters'][0]['gain_db'] = 9
        self.assertTrue(gc.analyze_preset(gc.DEFAULT_PRESET)['ok'])

    def test_deterministic_and_input_unchanged(self):
        for name in SAFE_FLAGS:
            payload = gc.preset_payload(name)
            before = copy.deepcopy(payload)
            self.assertEqual(gc.analyze_climate(payload), gc.analyze_climate(payload))
            self.assertEqual(payload, before)

    def test_inputs_of_the_report_give_the_same_report(self):
        report = gc.analyze_preset('mild_spring_nominal_baseline')
        self.assertEqual(gc.analyze_climate(report['inputs'], report['preset']), report)


class CommandTest(Case):
    def test_json(self):
        done = cli('--preset', 'winter_to_summer_35c_peq_detuned', '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        self.assertEqual(report, gc.analyze_preset('winter_to_summer_35c_peq_detuned'))
        self.assertLessEqual({'schema_version', 'kind', 'applied', 'inputs', 'flags', 'speed_of_sound', 'peq',
                              'time_of_flight', 'condensation', 'protection', 'camilladsp_yaml', 'lint'}, set(report))
        self.assertIs(report['applied'], False)

    def test_text_and_default_preset(self):
        done = cli()
        self.assertEqual(done.returncode, 0)
        self.assertIn(gc.DEFAULT_PRESET, done.stdout)

    def test_emit_yaml(self):
        done = cli('--preset', 'hot_42c_garage_amp_derating', '--emit-yaml')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout, gc.analyze_preset('hot_42c_garage_amp_derating')['camilladsp_yaml'])

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], list(gc.PRESETS))
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), gc.list_presets())

    def test_every_safe_preset_exits_with_0(self):
        for name in SAFE_FLAGS:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(gc.main(['--preset', name]), 0)

    def test_refused_presets_exit_with_2(self):
        for name in (*UNSAFE, 'unknown'):
            for option in ((), ('--emit-yaml',)):
                done = cli('--preset', name, *option)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertTrue(done.stderr.startswith('error: '))

    def test_refusal_as_json(self):
        done = cli('--preset', 'unsafe_rh_120pct', '--json')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(set(json.loads(done.stdout)), {'code', 'message'})

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.json'

            def run(text):
                path.write_text(text, encoding='utf-8')
                return cli('--input', str(path), '--json')
            done = run(json.dumps(setup(cur_temp_c=0.0)))
            self.assertEqual((done.returncode, json.loads(done.stdout)['flags']), (0, [gc.COLD]))
            unsafe = ({'allow_condensation_operation': True}, {'throw_distance_m': -1}, {'cur_temp_c': 71},
                      {'surface_temp_c': -41}, {'cal_rh_pct': -1}, {'limiter_dbfs': 0}, {'cur_temp_c': math.nan},
                      {'peq_filters': [peq(gain=1)]}, {'peq_filters': [peq(q=0)]}, {'peq_filters': [peq(freq=0)]},
                      {'shelf_filters': [{**ShelfTest.SHELF, 'q': 0.8}]})
            for text in (*(json.dumps(setup(**change)) for change in unsafe), '{', '[]', '{}'):
                with self.subTest(text[:300]):
                    self.assertEqual(run(text).returncode, 2)
        self.assertEqual(cli('--input', str(path)).returncode, 2)

    def test_wrong_options(self):
        for args in (('--nope',), ('--json', '--emit-yaml'), ('--preset', 'x', '--input', 'y')):
            self.assertEqual(cli(*args).returncode, 2)


class RepositoryTest(Case):
    def test_registered_as_the_last_test(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', '') == 'TESTS')
        self.assertEqual(tests[-2:], ('bass_trap_advisor.py', Path(__file__).name))
        self.assertEqual(tests.count(Path(__file__).name), 1)

    def test_nothing_that_could_play_or_connect(self):
        tree = ast.parse(Path(gc.__file__).read_text(encoding='utf-8'))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(names, {'argparse', 'copy', 'json', 'math', 're', 'sys'})

    def test_guide_shows_the_real_output(self):
        blocks = re.findall(r'```console\n\$ python3 -m (\S+) ?([^\n]*)\n(.*?)```', PAGE.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 3)
        for module, args, expected in blocks:
            with self.subTest(args):
                self.assertEqual(module, MODULE)
                done = cli(*shlex.split(args))
                self.assertEqual(done.stdout + done.stderr, expected)

    def test_guide_names_every_flag_and_preset(self):
        page = PAGE.read_text(encoding='utf-8')
        for name in (*gc.FLAGS, *gc.PRESETS):
            self.assertIn(f'`{name}`', page)
        self.assertNotIn('/discussions', page)


if __name__ == '__main__':
    unittest.main()
