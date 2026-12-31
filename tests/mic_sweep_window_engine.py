"""Microphone sweep and gate window engine. Offline, stdlib only."""
import ast
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import mic_sweep_window_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml  # noqa: E402

MODULE = 'garage_audio.mic_sweep_window_engine'
SOURCE = ROOT / 'garage_audio' / 'mic_sweep_window_engine.py'
DOC = ROOT / 'docs' / 'mic-sweep-window-engine.md'
CENTER, WORKBENCH, IDENTIFY, NOISY = engine.SAFE_PRESETS
C20 = 331.3 + 0.606 * 20
ROOM = {'speaker_height_m': 1.4, 'mic_height_m': 1.4, 'mic_distance_m': 1.0, 'ceiling_height_m': 3.0,
        'sidewall_distance_m': 2.2}


def geometry(**values):
    return engine.reflection_geometry(**{**ROOM, **values})


def run(*args):
    """(exit status, stdout, stderr) of main(), without a new process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = engine.main(list(args))
    return status, out.getvalue(), err.getvalue()


class SpeedOfSoundTests(unittest.TestCase):
    def test_zero_degrees(self):
        self.assertAlmostEqual(engine.speed_of_sound(0), 331.3)

    def test_default_is_20_degrees(self):
        self.assertAlmostEqual(engine.speed_of_sound(), 343.42)

    def test_cold(self):
        self.assertAlmostEqual(engine.speed_of_sound(-10), 325.24)

    def test_invalid(self):
        for value in (math.nan, math.inf, True, '20', None, 61, -41):
            with self.subTest(value), self.assertRaises(engine.SweepWindowError):
                engine.speed_of_sound(value)


class GeometryTests(unittest.TestCase):
    def test_direct_path(self):
        self.assertEqual(geometry()['d_direct_m'], 1.0)

    def test_direct_arrival(self):
        self.assertAlmostEqual(geometry()['direct_arrival_ms'], 1000 / C20)

    def test_floor_path(self):
        self.assertAlmostEqual(geometry()['reflections']['floor']['path_m'], math.sqrt(1 + 2.8 ** 2))

    def test_floor_path_with_unequal_heights(self):
        path = geometry(speaker_height_m=1.0, mic_height_m=2.0, mic_distance_m=4.0)['reflections']['floor']['path_m']
        self.assertAlmostEqual(path, 5.0)

    def test_ceiling_path(self):
        self.assertAlmostEqual(geometry()['reflections']['ceiling']['path_m'], math.sqrt(1 + 3.2 ** 2))

    def test_ceiling_path_with_unequal_heights(self):
        path = geometry(speaker_height_m=1.0, mic_height_m=2.0, mic_distance_m=4.0)['reflections']['ceiling']['path_m']
        self.assertAlmostEqual(path, 5.0)

    def test_sidewall_path(self):
        self.assertAlmostEqual(geometry()['reflections']['sidewall']['path_m'], math.sqrt(1 + 4.4 ** 2))

    def test_extra_path_and_delays(self):
        result = geometry()
        for name, item in result['reflections'].items():
            with self.subTest(name):
                self.assertAlmostEqual(item['extra_path_m'], item['path_m'] - 1)
                self.assertAlmostEqual(item['delay_after_direct_ms'], 1000 * (item['path_m'] - 1) / C20)
                self.assertAlmostEqual(item['arrival_ms'], result['direct_arrival_ms'] + item['delay_after_direct_ms'])

    def test_floor_limits(self):
        self.assertEqual(geometry()['limiting_boundary'], 'floor')

    def test_ceiling_limits(self):
        self.assertEqual(geometry(speaker_height_m=2.0, mic_height_m=2.0)['limiting_boundary'], 'ceiling')

    def test_sidewall_limits(self):
        self.assertEqual(geometry(sidewall_distance_m=0.5)['limiting_boundary'], 'sidewall')

    def test_limiting_boundary_is_the_earliest(self):
        for side in (0.3, 1.0, 1.39, 1.41, 5.0):
            result = geometry(sidewall_distance_m=side)
            delays = {name: item['delay_after_direct_ms'] for name, item in result['reflections'].items()}
            with self.subTest(side):
                self.assertEqual(delays[result['limiting_boundary']], min(delays.values()))
                self.assertAlmostEqual(result['t_first_reflection_ms'], min(delays.values()))

    def test_warm_air_shortens_the_delay(self):
        self.assertLess(geometry(temp_c=35)['t_first_reflection_ms'], geometry(temp_c=0)['t_first_reflection_ms'])

    def test_height_at_the_ceiling(self):
        for name in ('speaker_height_m', 'mic_height_m'):
            for value in (3.0, 3.5):
                with self.subTest((name, value)), self.assertRaises(engine.SweepWindowError):
                    geometry(**{name: value})

    def test_not_positive(self):
        for name in (*ROOM, 'woofer_diameter_m'):
            for value in (0, -1):
                with self.subTest((name, value)), self.assertRaises(engine.SweepWindowError):
                    geometry(**{name: value})

    def test_not_a_number(self):
        for name in ROOM:
            for value in (math.nan, math.inf, -math.inf, True, '1', None, 10 ** 400):
                with self.subTest((name, str(value)[:9])), self.assertRaises(engine.SweepWindowError):
                    geometry(**{name: value})


class WindowTests(unittest.TestCase):
    def test_guard(self):
        result = geometry()
        self.assertAlmostEqual(result['t_window_ms'], result['t_first_reflection_ms'] - 0.3)

    def test_known_values(self):
        result = geometry()
        self.assertAlmostEqual(result['t_first_reflection_ms'], 5.7459, 3)
        self.assertAlmostEqual(result['t_window_ms'], 5.4459, 3)
        self.assertAlmostEqual(result['f_min_window_hz'], 183.62, 1)

    def test_f_min(self):
        result = geometry(sidewall_distance_m=0.7)
        self.assertAlmostEqual(result['f_min_window_hz'] * result['t_window_ms'], 1000)

    def test_half_millisecond_minimum(self):
        result = geometry(sidewall_distance_m=0.1)
        self.assertEqual((result['t_window_ms'], result['f_min_window_hz']), (0.5, 2000))

    def test_minimum_window_may_contain_the_reflection(self):
        self.assertTrue(geometry(sidewall_distance_m=0.1)['window_contains_reflection'])
        self.assertFalse(geometry()['window_contains_reflection'])

    def test_contained_reflection_is_flagged(self):
        self.assertIn('WINDOW_CONTAINS_REFLECTION', engine.evaluate(CENTER, sidewall_distance_m=0.1)['flags'])

    def test_splice_frequency(self):
        result = geometry()
        self.assertEqual(result['splice_below_hz'], result['f_min_window_hz'])

    def test_splice_is_recommended(self):
        text = ' '.join(engine.evaluate(CENTER)['recommendations'])
        self.assertIn('nearfield', text)
        self.assertIn('ground-plane', text)

    def test_nearfield_distance(self):
        self.assertAlmostEqual(geometry()['d_nearfield_max_m'], 0.01815)
        self.assertAlmostEqual(geometry(woofer_diameter_m=0.3)['d_nearfield_max_m'], 0.033)

    def test_nearfield_range(self):
        self.assertAlmostEqual(geometry()['nearfield_valid_below_hz'], C20 / (math.pi * 0.165))

    def test_splice_above_the_nearfield_range(self):
        self.assertIn('SPLICE_ABOVE_NEARFIELD_RANGE', engine.evaluate(CENTER, woofer_diameter_m=0.6)['flags'])

    def test_unequal_heights(self):
        result = engine.evaluate(CENTER, mic_height_m=1.0)
        self.assertIn('UNEQUAL_HEIGHTS', result['flags'])
        self.assertLess(result['geometry']['slant_window_ms'], result['geometry']['t_window_ms'])

    def test_equal_heights(self):
        result = geometry()
        self.assertAlmostEqual(result['slant_window_ms'], result['t_window_ms'])

    def test_room_average_is_not_gated(self):
        self.assertIn('Do not gate', ' '.join(engine.evaluate(WORKBENCH)['recommendations']))


class SnrTests(unittest.TestCase):
    def test_classes_and_boundaries(self):
        for snr, label in ((60, 'EXCELLENT_THD_AND_EQ'), (35, 'EXCELLENT_THD_AND_EQ'), (34.99, 'GOOD_FOR_EQ'),
                           (25, 'GOOD_FOR_EQ'), (24.99, 'MARGINAL_USE_LONGER_SWEEP_OR_AVERAGES'),
                           (15, 'MARGINAL_USE_LONGER_SWEEP_OR_AVERAGES'), (14.99, 'UNUSABLE_TOO_NOISY'),
                           (-5, 'UNUSABLE_TOO_NOISY')):
            with self.subTest(snr):
                self.assertEqual(engine.classify_snr(snr), label)

    def test_difference(self):
        self.assertEqual(engine.snr_analysis(42, 80)['snr_db'], 38)

    def test_rounding_does_not_move_a_boundary(self):
        for noise in (35.1, 40.3, 47.7, 58.2):
            with self.subTest(noise):
                self.assertEqual(engine.snr_analysis(noise, noise + 25)['snr_class'], 'GOOD_FOR_EQ')

    def test_three_db_per_doubling_of_averages(self):
        self.assertEqual([engine.improvement_db(262144, count) for count in (1, 2, 4, 8, 16)], [0, 3, 6, 9, 12])

    def test_three_db_per_doubling_of_length(self):
        self.assertEqual([engine.improvement_db(length, 1) for length in engine.SWEEP_LENGTHS], [0, 3, 6])

    def test_improvement_adds_up(self):
        self.assertEqual(engine.improvement_db(1048576, 4), 12)

    def test_improvement_invalid(self):
        for length, count in ((1000, 1), (262144, 0), (262144, 1.0), (262144, True)):
            with self.subTest((length, count)), self.assertRaises(engine.SweepWindowError):
                engine.improvement_db(length, count)

    def test_plans(self):
        for snr, length, count in ((40, 262144, 1), (25, 262144, 1), (24, 524288, 1), (22, 524288, 1), (21, 1048576, 1),
                                   (19, 1048576, 1), (18, 1048576, 2), (16, 1048576, 2), (15, 1048576, 4),
                                   (10, 1048576, 8), (7, 1048576, 16)):
            with self.subTest(snr):
                plan = engine.snr_analysis(50, 50 + snr)
                self.assertEqual((plan['recommended_sweep_length_samples'], plan['recommended_averages']), (length, count))
                self.assertTrue(plan['target_reached'])
                self.assertGreaterEqual(plan['effective_snr_db'], 25)

    def test_effective_snr(self):
        plan = engine.snr_analysis(50, 60)
        self.assertEqual(plan['effective_snr_db'], 25)
        self.assertEqual(plan['effective_snr_class'], 'GOOD_FOR_EQ')

    def test_target_not_reached(self):
        plan = engine.snr_analysis(70, 76)
        self.assertFalse(plan['target_reached'])
        self.assertEqual(plan['effective_snr_db'], 24)
        self.assertEqual([item['averages'] for item in plan['options']], [None] * 3)

    def test_target_not_reached_is_flagged(self):
        result = engine.evaluate(NOISY, ambient_noise_floor_dba=72)
        self.assertIn('SNR_TARGET_NOT_REACHED', result['flags'])

    def test_options(self):
        options = engine.snr_analysis(58, 73.5)['options']
        self.assertEqual([item['averages'] for item in options], [16, 8, 4])
        self.assertEqual([item['effective_snr_db'] for item in options], [27.5] * 3)

    def test_seconds(self):
        self.assertAlmostEqual(engine.snr_analysis(40, 80)['recommended_sweep_seconds'], 262144 / 48000)

    def test_level_is_never_raised(self):
        for snr in range(-20, 60, 5):
            for level, mode in ((-12, 'sweep'), (-30, 'sweep'), (-20, 'identify')):
                with self.subTest((snr, level)):
                    plan = engine.snr_analysis(60, 60 + snr, level, mode)
                    self.assertEqual(plan['recommended_level_dbfs'], level)
                    self.assertLessEqual(plan['recommended_level_dbfs'], plan['level_ceiling_dbfs'])

    def test_unsafe_level(self):
        with self.assertRaises(engine.SweepSafetyError):
            engine.snr_analysis(50, 80, -11.9)

    def test_invalid(self):
        for values in ((math.nan, 80), (50, math.inf), (True, 80), (-1, 80), (50, 141)):
            with self.subTest(values), self.assertRaises(engine.SweepWindowError):
                engine.snr_analysis(*values)

    def test_hearing_advisory(self):
        self.assertIn('HEARING_PROTECTION', engine.evaluate(CENTER, estimated_sweep_spl_dba=85)['flags'])
        self.assertNotIn('HEARING_PROTECTION', engine.evaluate(CENTER)['flags'])


class LevelTests(unittest.TestCase):
    def test_ceilings_are_allowed(self):
        self.assertEqual(engine.check_level(-12.0, 'sweep'), -12)
        self.assertEqual(engine.check_level(-20.0, 'identify'), -20)

    def test_just_above_the_ceilings(self):
        for level, mode in ((-11.999, 'sweep'), (0, 'sweep'), (3, 'sweep'), (-19.999, 'identify'), (-12, 'identify')):
            with self.subTest((level, mode)), self.assertRaises(engine.SweepSafetyError):
                engine.check_level(level, mode)

    def test_invalid_level(self):
        for level in (math.nan, -math.inf, True, '-12', None, -101):
            with self.subTest(level), self.assertRaises(engine.SweepWindowError):
                engine.check_level(level)

    def test_invalid_mode(self):
        for mode in ('', 'SWEEP', 'noise', None, 1, []):
            with self.subTest(mode), self.assertRaises(engine.SweepWindowError):
                engine.check_level(-30, mode)

    def test_default_level_is_the_ceiling(self):
        self.assertEqual(engine.evaluate()['inputs']['sweep_level_dbfs'], -12)
        self.assertEqual(engine.evaluate(mode='identify')['inputs']['sweep_level_dbfs'], -20)

    def test_limiter_range(self):
        for value in (-12, -6, -0.1):
            self.assertEqual(engine.check_limiter(value), value)
        for value in (-12.01, -0.09, 0, 3):
            with self.subTest(value), self.assertRaises(engine.SweepSafetyError):
                engine.check_limiter(value)

    def test_subsonic_floor(self):
        self.assertEqual(engine.required_subsonic_hz(28), 21)
        self.assertEqual(engine.required_subsonic_hz(20), 18)
        self.assertEqual(engine.required_subsonic_hz(), 18)

    def test_subsonic(self):
        self.assertIsNone(engine.check_subsonic())
        self.assertEqual(engine.check_subsonic(28), 21)
        self.assertEqual(engine.check_subsonic(28, 21), 21)
        self.assertEqual(engine.check_subsonic(None, 25), 25)

    def test_subsonic_too_low(self):
        for tuning, corner in ((28, 20.99), (20, 17.9), (None, 17.9)):
            with self.subTest((tuning, corner)), self.assertRaises(engine.SweepSafetyError):
                engine.check_subsonic(tuning, corner)

    def test_subsonic_unusable(self):
        for tuning, corner in ((0, None), (-28, None), (math.nan, None), (True, 30), (28, math.nan), (28, 100)):
            with self.subTest((tuning, corner)), self.assertRaises(engine.SweepWindowError):
                engine.check_subsonic(tuning, corner)


class OrientationTests(unittest.TestCase):
    def codes(self, *args):
        return [item['code'] for item in engine.orientation_check(*args)['issues']]

    def test_0deg_single_speaker(self):
        self.assertEqual(self.codes('0deg', 'single_speaker_quasi_anechoic', '0deg'), [])

    def test_90deg_measurements(self):
        for kind in ('room_average', 'multi_speaker', 'subwoofer_mmm'):
            with self.subTest(kind):
                self.assertEqual(self.codes('90deg', kind, '90deg'), [])
                self.assertEqual(self.codes('0deg', kind, '0deg'), ['ORIENTATION_MEASUREMENT_MISMATCH'])

    def test_90deg_for_a_single_speaker(self):
        self.assertEqual(self.codes('90deg', 'single_speaker_quasi_anechoic'), ['ORIENTATION_MEASUREMENT_MISMATCH'])

    def test_0deg_file_with_the_microphone_at_the_ceiling(self):
        self.assertEqual(self.codes('90deg', 'room_average', '0deg'), ['CAL_FILE_ORIENTATION_MISMATCH'])

    def test_both_mismatches(self):
        self.assertEqual(len(self.codes('0deg', 'room_average', '90deg')), 2)

    def test_file_is_optional(self):
        self.assertEqual(engine.orientation_check('0deg', 'single_speaker_quasi_anechoic')['status'], 'OK')

    def test_identify_works_in_both(self):
        for orientation in engine.ORIENTATIONS:
            self.assertEqual(self.codes(orientation, 'channel_identify'), [])

    def test_mismatch_reaches_the_report(self):
        result = engine.evaluate(WORKBENCH, cal_file_orientation='0deg')
        self.assertEqual(result['orientation']['status'], 'MISMATCH')
        self.assertIn('CAL_FILE_ORIENTATION_MISMATCH', result['flags'])

    def test_invalid(self):
        for args in (('45deg', 'room_average'), (90, 'room_average'), ('0deg', 'party'), ('0deg', 'room_average', '0'),
                     (None, 'room_average')):
            with self.subTest(args), self.assertRaises(engine.SweepWindowError):
                engine.orientation_check(*args)

    def test_default_orientation_fits_the_measurement(self):
        for kind, needed in engine.MEASUREMENTS.items():
            with self.subTest(kind):
                result = engine.evaluate(measurement_type=kind)
                self.assertEqual(result['orientation']['mic_orientation'], needed or '0deg')


class ConfigTests(unittest.TestCase):
    def test_gain(self):
        self.assertEqual(engine.build_config(-14)['filters']['measurement_gain']['parameters']['gain'], -14)

    def test_limiter_is_last_on_every_channel(self):
        for channels in (1, 2, 3, 8):
            config = engine.build_config(fb_hz=28, output_channels=channels)
            self.assertEqual([step['channels'] for step in config['pipeline']], [[index] for index in range(channels)])
            for step in config['pipeline']:
                self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')

    def test_subsonic_filter(self):
        item = engine.build_config(fb_hz=28)['filters']['subsonic_highpass']
        self.assertEqual(item, {'type': 'BiquadCombo',
                                'parameters': {'type': 'ButterworthHighpass', 'freq': 21.0, 'order': 4}})

    def test_no_subsonic_filter_without_a_port(self):
        self.assertNotIn('subsonic_highpass', engine.build_config()['filters'])

    def test_placeholder_devices(self):
        devices = engine.build_config()['devices']
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_refuses(self):
        for values in ({'sweep_level_dbfs': -11}, {'sweep_level_dbfs': -12, 'mode': 'identify'}, {'limiter_dbfs': 0},
                       {'fb_hz': 28, 'subsonic_hpf_hz': 18}):
            with self.subTest(values), self.assertRaises(engine.SweepSafetyError):
                engine.build_config(**values)

    def test_yaml_round_trip(self):
        config = engine.build_config(fb_hz=28, output_channels=3)
        self.assertEqual(parse_emitted_yaml(engine.render_yaml(config)), config)

    def audit(self, change, mode='sweep', fb_hz=28):
        config = copy.deepcopy(engine.build_config(-20, fb_hz=28))
        change(config)
        return engine.audit_yaml(engine.render_yaml(config), mode, fb_hz)

    def test_audit_passes(self):
        self.assertEqual(self.audit(lambda config: None), {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_audit_limiter_not_last(self):
        with self.assertRaisesRegex(engine.SweepSafetyError, 'not last'):
            self.audit(lambda config: config['pipeline'][1]['names'].reverse())

    def test_audit_missing_limiter(self):
        with self.assertRaisesRegex(engine.SweepSafetyError, 'not last'):
            self.audit(lambda config: config['pipeline'][0]['names'].pop())

    def test_audit_bypassed_step(self):
        with self.assertRaises(engine.SweepSafetyError):
            self.audit(lambda config: config['pipeline'][0].update(bypassed=True))

    def test_audit_missing_channel(self):
        with self.assertRaises(engine.SweepSafetyError):
            self.audit(lambda config: config['pipeline'].pop())

    def test_audit_gain(self):
        def louder(config):
            config['filters']['measurement_gain']['parameters']['gain'] = -11.0
        with self.assertRaisesRegex(engine.SweepSafetyError, 'ceiling'):
            self.audit(louder)

    def test_audit_missing_subsonic(self):
        with self.assertRaisesRegex(engine.SweepSafetyError, 'subsonic'):
            self.audit(lambda config: config['pipeline'][0]['names'].remove('subsonic_highpass'))

    def test_audit_foreign_text(self):
        for text in ('', 'nonsense', 'filters:\n  a: {}'):
            with self.subTest(text), self.assertRaises(engine.SweepWindowError):
                engine.audit_yaml(text)


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(engine.SAFE_PRESETS, (
            'center_bay_1m_quasi_anechoic_sweep', 'workbench_room_average_90deg_sweep',
            'direct_channel_identify_minus20_safe', 'noisy_hvac_garage_averaging_advisory'))
        self.assertEqual(engine.UNSAFE_PRESETS, (
            'unsafe_sweep_above_minus_12_dbfs', 'unsafe_identify_above_minus_20_dbfs', 'unsafe_limiter_bypass'))

    def test_center_bay(self):
        result = engine.evaluate(CENTER)
        self.assertEqual(result['geometry']['limiting_boundary'], 'floor')
        self.assertAlmostEqual(result['geometry']['f_min_window_hz'], 183.6, 1)
        self.assertEqual(result['snr']['snr_class'], 'EXCELLENT_THD_AND_EQ')
        self.assertEqual(result['inputs']['sweep_level_dbfs'], -14)
        self.assertEqual((result['orientation']['mic_orientation'], result['flags']), ('0deg', []))

    def test_workbench(self):
        result = engine.evaluate(WORKBENCH)
        self.assertEqual(result['orientation']['status'], 'OK')
        self.assertEqual(result['orientation']['mic_orientation'], '90deg')
        self.assertEqual(result['camilladsp_config']['filters']['subsonic_highpass']['parameters']['freq'], 21)
        self.assertEqual((result['inputs']['sweep_level_dbfs'], result['flags']), (-12, []))

    def test_identify(self):
        result = engine.evaluate(IDENTIFY)
        self.assertEqual((result['inputs']['mode'], result['inputs']['sweep_level_dbfs']), ('identify', -20))
        self.assertEqual(result['camilladsp_config']['devices']['playback']['channels'], 3)

    def test_noisy(self):
        result = engine.evaluate(NOISY)
        self.assertEqual(result['snr']['snr_class'], 'MARGINAL_USE_LONGER_SWEEP_OR_AVERAGES')
        self.assertIn(result['snr']['recommended_averages'], (4, 8))
        self.assertGreaterEqual(result['snr']['effective_snr_db'], 25)
        self.assertEqual(result['snr']['recommended_level_dbfs'], -12)
        self.assertIn('LOW_SNR', result['flags'])

    def test_lint_is_clean(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name):
                result = engine.evaluate(name)
                report = lint_dsp_config(parse_emitted_yaml(result['yaml']))
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
                self.assertEqual(result['lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_gain_and_limiter(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name):
                result = engine.evaluate(name)
                config = parse_emitted_yaml(result['yaml'])
                ceiling = -20 if result['inputs']['mode'] == 'identify' else -12
                self.assertLessEqual(config['filters']['measurement_gain']['parameters']['gain'], ceiling)
                for step in config['pipeline']:
                    last = config['filters'][step['names'][-1]]
                    self.assertEqual((last['type'], last['parameters']['clip_limit']), ('Limiter', -12))

    def test_unsafe_presets(self):
        for name in engine.UNSAFE_PRESETS:
            with self.subTest(name), self.assertRaises(engine.SweepSafetyError):
                engine.evaluate(name)

    def test_bypass_cannot_be_switched_off(self):
        with self.assertRaises(engine.SweepSafetyError):
            engine.evaluate('unsafe_limiter_bypass', bypass_limiter=False)

    def test_refused_presets(self):
        self.assertEqual([row['preset'] for row in engine.refused_presets()], list(engine.UNSAFE_PRESETS))

    def test_override(self):
        result = engine.evaluate(CENTER, mic_distance_m=2, sweep_level_dbfs=-18)
        self.assertEqual((result['inputs']['mic_distance_m'], result['inputs']['sweep_level_dbfs']), (2, -18))
        self.assertEqual(result['inputs']['ceiling_height_m'], 3)

    def test_changing_the_mode_keeps_the_ceiling(self):
        with self.assertRaises(engine.SweepSafetyError):
            engine.evaluate(CENTER, mode='identify')

    def test_deterministic(self):
        for name in engine.SAFE_PRESETS:
            self.assertEqual(json.dumps(engine.evaluate(name)), json.dumps(engine.evaluate(name)))

    def test_presets_are_not_changed(self):
        before = copy.deepcopy((engine.PRESETS, engine.DEFAULTS))
        engine.evaluate(NOISY, mic_distance_m=3)
        self.assertEqual((engine.PRESETS, engine.DEFAULTS), before)

    def test_unknown_names(self):
        for call in (lambda: engine.evaluate('nope'), lambda: engine.evaluate(''), lambda: engine.evaluate(nope=1),
                     lambda: engine.evaluate([])):
            with self.assertRaises(engine.SweepWindowError):
                call()

    def test_invalid_channels(self):
        for value in (0, 9, 2.0, True, None):
            with self.subTest(value), self.assertRaises(engine.SweepWindowError):
                engine.evaluate(output_channels=value)


class CommandLineTests(unittest.TestCase):
    def refused(self, *args):
        status, out, err = run(*args)
        self.assertEqual((status, out), (2, ''), args)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def test_process(self):
        done = subprocess.run([sys.executable, '-m', MODULE], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(done.stdout, run('--all-presets')[1])

    def test_process_refusal(self):
        done = subprocess.run([sys.executable, '-m', MODULE, '--bypass-limiter'], cwd=ROOT, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: '))

    def test_all_presets(self):
        status, out, _ = run('--all-presets')
        self.assertEqual((status, out.count('REFUSED: ')), (0, 3))
        for name in engine.PRESETS:
            self.assertIn(f'== {name} ==', out)

    def test_unsafe_presets(self):
        for name in engine.UNSAFE_PRESETS:
            with self.subTest(name):
                self.refused('--preset', name)

    def test_allow_sweep_over_minus_12(self):
        self.refused('--allow-sweep-over-minus-12')

    def test_allow_identify_over_minus_20(self):
        self.refused('--allow-identify-over-minus-20')

    def test_bypass_limiter(self):
        self.refused('--bypass-limiter')

    def test_unsafe_flags_with_other_options(self):
        self.refused('--preset', CENTER, '--bypass-limiter')
        self.refused('--list-presets', '--allow-sweep-over-minus-12')
        self.refused('--all-presets', '--allow-identify-over-minus-20')

    def test_unknown_preset(self):
        self.assertIn('unknown', self.refused('--preset', 'nope'))
        self.refused('--preset', '')

    def test_levels(self):
        self.refused('--sweep-level-dbfs', '-11.9')
        self.refused('--mode', 'identify', '--sweep-level-dbfs', '-19.9')

    def test_exact_levels(self):
        self.assertEqual(run('--sweep-level-dbfs', '-12')[0], 0)
        self.assertEqual(run('--mode', 'identify', '--sweep-level-dbfs', '-20')[0], 0)

    def test_limiter_and_subsonic(self):
        self.refused('--limiter-dbfs', '0')
        self.refused('--limiter-dbfs', '-13')
        self.refused('--fb-hz', '28', '--subsonic-hpf-hz', '20')

    def test_invalid_values(self):
        for args in (('--mic-distance-m', '0'), ('--mic-distance-m', 'nan'), ('--speaker-height-m', '2.7'),
                     ('--mic-height-m', '-1'), ('--sidewall-distance-m', '0'), ('--ceiling-height-m', 'inf'),
                     ('--mode', 'loud'), ('--mic-orientation', '45deg'), ('--cal-file-orientation', 'up'),
                     ('--temp-c', 'warm'), ('--nope',), ('--all-presets', '--temp-c', '5')):
            with self.subTest(args):
                self.refused(*args)

    def test_json(self):
        self.assertEqual(json.loads(run('--preset', CENTER, '--json')[1]), engine.evaluate(CENTER))

    def test_all_presets_json(self):
        report = json.loads(run('--all-presets', '--json')[1])
        self.assertEqual([item['preset'] for item in report['results']], list(engine.SAFE_PRESETS))
        self.assertEqual([item['preset'] for item in report['refused']], list(engine.UNSAFE_PRESETS))

    def test_json_refusal(self):
        status, out, err = run('--preset', 'unsafe_limiter_bypass', '--json')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, 'safety_refusal'))
        self.assertTrue(err.startswith('error: '))

    def test_list_presets(self):
        self.assertTrue(all(name in run('--list-presets')[1] for name in engine.PRESETS))
        rows = json.loads(run('--list-presets', '--json')[1])['presets']
        self.assertEqual([row['name'] for row in rows if row['safe']], list(engine.SAFE_PRESETS))

    def test_emit_yaml(self):
        status, out, _ = run('--preset', WORKBENCH, '--emit-yaml')
        self.assertEqual(status, 0)
        self.assertEqual(parse_emitted_yaml(out), engine.evaluate(WORKBENCH)['camilladsp_config'])

    def test_emit_yaml_for_all(self):
        documents = run('--all-presets', '--emit-yaml')[1].split('\n---\n')[1:]
        self.assertEqual(len(documents), 4)
        self.assertTrue(all(lint_dsp_config(parse_emitted_yaml(text))['verdict'] == 'pass' for text in documents))

    def test_explicit_values(self):
        values = {'speaker_height_m': 1.3, 'mic_height_m': 1.1, 'mic_distance_m': 0.8, 'ceiling_height_m': 2.6,
                  'sidewall_distance_m': 1.8, 'temp_c': -5.0, 'woofer_diameter_m': 0.2, 'ambient_noise_floor_dba': 48.0,
                  'estimated_sweep_spl_dba': 70.0, 'sweep_level_dbfs': -15.0, 'mode': 'sweep', 'mic_orientation': '90deg',
                  'cal_file_orientation': '0deg', 'measurement_type': 'multi_speaker', 'fb_hz': 32.0,
                  'subsonic_hpf_hz': 25.0, 'limiter_dbfs': -6.0, 'output_channels': 4}
        self.assertEqual(set(values), set(engine.DEFAULTS))
        args = [part for name, value in values.items() for part in ('--' + name.replace('_', '-'), str(value))]
        self.assertEqual(json.loads(run(*args, '--json')[1]), engine.evaluate(**values))


class RepositoryTests(unittest.TestCase):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and any(isinstance(item, ast.Name) and item.id == 'TESTS' for item in node.targets))
        self.assertIn('mic_sweep_window_engine.py', tests)

    def test_standard_library_only(self):
        for node in ast.walk(ast.parse(SOURCE.read_text(encoding='utf-8'))):
            names = ([item.name for item in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                self.assertIn(name.split('.')[0], sys.stdlib_module_names | {'garage_audio'})

    def test_doc_names(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*engine.PRESETS, *(label for _, label in engine.SNR_CLASSES), *engine.MEASUREMENTS,
                     *('--' + name.replace('_', '-') for name in (*engine.OVERRIDES, *engine.DEFAULTS)), '```mermaid'):
            with self.subTest(name):
                self.assertIn(name, text)

    def test_doc_numbers(self):
        text = DOC.read_text(encoding='utf-8')
        for name in engine.SAFE_PRESETS:
            result = engine.evaluate(name)
            row = next(line for line in text.splitlines() if line.startswith(f'| `{name}`'))
            with self.subTest(name):
                self.assertIn(f"{result['geometry']['t_first_reflection_ms']:.2f} ms", row)
                self.assertIn(f"{result['geometry']['t_window_ms']:.2f} ms", row)
                self.assertIn(f"{result['geometry']['f_min_window_hz']:.1f} Hz", row)
                self.assertIn(f"{result['snr']['snr_db']:.1f} dB", row)
                self.assertIn(f"{result['snr']['recommended_averages']} x "
                              f"{result['snr']['recommended_sweep_length_samples']}", row)

    def test_doc_example_is_real_output(self):
        block = DOC.read_text(encoding='utf-8').split(f'--preset {CENTER}\n==', 1)[1].split('```', 1)[0]
        output = run('--preset', CENTER)[1].splitlines()
        for line in ('==' + block).strip().splitlines():
            if line != '...':
                self.assertIn(line, output)


if __name__ == '__main__':
    unittest.main()
