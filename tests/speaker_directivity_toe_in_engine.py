"""Speaker directivity and toe-in engine. Offline, stdlib only."""
import ast
import copy
import importlib.machinery
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import speaker_directivity_toe_in_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.speaker_directivity_toe_in_engine'
SOURCE = ROOT / 'garage_audio' / 'speaker_directivity_toe_in_engine.py'
IDEAL, GLARE, WIDE, CEILING = engine.SAFE_PRESETS
C20 = 331.3 + 0.606 * 20


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def parse_yaml(text):
    """The small part of YAML that the engine writes: nested maps, lists of maps, flow lists and JSON scalars."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]

    def scalar(value):
        if value.startswith('['):
            return [scalar(item.strip()) for item in value[1:-1].split(',')]
        try:
            return json.loads(value)
        except ValueError:
            return value

    def block(indent):
        if lines[0][1].startswith('- '):
            items = []
            while lines and lines[0][0] == indent and lines[0][1].startswith('- '):
                lines[0] = (indent + 2, lines[0][1][2:])
                items.append(block(indent + 2))
            return items
        table = {}
        while lines and lines[0][0] == indent and not lines[0][1].startswith('- '):
            key, value = lines.pop(0)[1].split(':', 1)
            table[key] = scalar(value.strip()) if value.strip() else block(lines[0][0])
        return table

    result = block(0)
    assert not lines, lines
    return result


class BesselTests(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(engine.bessel_j1(0), 0)

    def test_known_values(self):
        for x, expected in ((0.5, 0.2422684577), (1.0, 0.4400505857), (2.0, 0.5767248078), (5.0, -0.3275791376),
                            (10.0, 0.0434727462)):
            with self.subTest(x):
                self.assertAlmostEqual(engine.bessel_j1(x), expected, 9)

    def test_known_values_above_the_switch(self):
        for x, expected in ((20.0, 0.0668331242), (50.0, -0.0975118281), (100.0, -0.0771453520)):
            with self.subTest(x):
                self.assertAlmostEqual(engine.bessel_j1(x), expected, 9)

    def test_zeros(self):
        for x in (3.8317059702, 7.0155866698, 10.1734681351, 13.3236919363, 16.4706300509):
            with self.subTest(x):
                self.assertAlmostEqual(engine.bessel_j1(x), 0, 9)

    def test_first_maximum(self):
        peak = engine.bessel_j1(1.8411837813)
        self.assertAlmostEqual(peak, 0.5818652243, 9)
        self.assertGreater(peak, engine.bessel_j1(1.83))
        self.assertGreater(peak, engine.bessel_j1(1.85))

    def test_odd(self):
        for x in (0.3, 4.0, 25.0):
            self.assertEqual(engine.bessel_j1(-x), -engine.bessel_j1(x))

    def test_continuous_at_the_switch(self):
        self.assertAlmostEqual(engine.bessel_j1(12.0), engine.bessel_j1(12.0 + 1e-10), 8)

    def test_matches_the_integral(self):
        steps = 2000
        for x in (0.7, 6.0, 11.9, 12.1, 40.0, 84.0):
            total = sum(math.cos(t - x * math.sin(t)) for t in (math.pi * (k + 0.5) / steps for k in range(steps)))
            with self.subTest(x):
                self.assertAlmostEqual(engine.bessel_j1(x), total / steps, 8)

    def test_small_argument(self):
        self.assertAlmostEqual(engine.bessel_j1(1e-6) / 1e-6, 0.5, 9)

    def test_not_finite(self):
        for value in (math.nan, math.inf):
            with self.assertRaises(engine.DirectivityError):
                engine.bessel_j1(value)


class SoundAndBeamingTests(unittest.TestCase):
    def test_speed_at_20(self):
        self.assertAlmostEqual(engine.speed_of_sound_mps(), 343.42, 9)

    def test_speed_at_0(self):
        self.assertAlmostEqual(engine.speed_of_sound_mps(0), 331.3, 9)

    def test_speed_below_0(self):
        self.assertAlmostEqual(engine.speed_of_sound_mps(-10), 325.24, 9)

    def test_beaming_formula(self):
        for diameter in (19, 25, 165, 300):
            with self.subTest(diameter):
                self.assertAlmostEqual(engine.beaming_frequency_hz(diameter), C20 / (math.pi * diameter / 1000), 6)

    def test_beaming_is_where_ka_is_one(self):
        self.assertAlmostEqual(engine.ka(engine.beaming_frequency_hz(25), 25), 1, 12)

    def test_beaming_follows_temperature(self):
        for temperature in (-10.0, 0.0, 35.0):
            result = engine.evaluate(temperature_c=temperature)
            speed = 331.3 + 0.606 * temperature
            with self.subTest(temperature):
                self.assertAlmostEqual(result['speed_of_sound_mps'], speed, 5)
                self.assertAlmostEqual(result['beaming']['woofer_hz'], speed / (math.pi * 0.165), 5)
                self.assertAlmostEqual(result['beaming']['tweeter_hz'], speed / (math.pi * 0.025), 5)

    def test_ka_formula(self):
        self.assertAlmostEqual(engine.ka(1000, 200), 2 * math.pi * 1000 * 0.1 / C20, 12)

    def test_larger_driver_beams_lower(self):
        self.assertLess(engine.beaming_frequency_hz(300), engine.beaming_frequency_hz(165))


class DirectivityTests(unittest.TestCase):
    def test_one_on_axis(self):
        for freq in (100, 20000):
            self.assertEqual(engine.piston_directivity(freq, 165, 0), 1)

    def test_tends_to_one(self):
        self.assertAlmostEqual(engine.piston_directivity(1, 25, 60), 1, 6)
        self.assertAlmostEqual(engine.piston_directivity(10000, 25, 1e-4), 1, 9)

    def test_formula(self):
        x = 2 * math.pi * 8000 * 0.0125 / C20 * math.sin(math.radians(30))
        self.assertAlmostEqual(engine.piston_directivity(8000, 25, 30), 2 * engine.bessel_j1(x) / x, 12)

    def test_symmetric(self):
        self.assertEqual(engine.piston_directivity(8000, 25, 30), engine.piston_directivity(8000, 25, -30))

    def test_behind_counts_as_90(self):
        self.assertEqual(engine.piston_directivity(8000, 25, 150), engine.piston_directivity(8000, 25, 90))

    def test_monotonic_with_angle(self):
        levels = [engine.off_axis_level_db(10000, 25, angle) for angle in range(0, 91, 5)]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertEqual(len(set(levels)), len(levels))

    def test_monotonic_with_frequency_above_beaming(self):
        levels = [engine.off_axis_level_db(freq, 25, 45) for freq in range(4500, 18000, 500)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_wide_below_beaming(self):
        self.assertGreater(engine.off_axis_level_db(engine.beaming_frequency_hz(165) / 2, 165, 60), -0.5)

    def test_level_is_20_log(self):
        self.assertAlmostEqual(engine.off_axis_level_db(8000, 25, 45),
                               20 * math.log10(engine.piston_directivity(8000, 25, 45)), 12)

    def test_floor_at_a_null(self):
        sine = 3.8317059702 / engine.ka(8000, 165)
        self.assertEqual(engine.off_axis_level_db(8000, 165, math.degrees(math.asin(sine))), -60)

    def test_never_above_axis(self):
        for freq in range(500, 20001, 500):
            for angle in range(0, 91, 10):
                self.assertLessEqual(engine.off_axis_level_db(freq, 300, angle), 0)

    def test_beamwidth_is_6_db_down(self):
        width = engine.beamwidth_deg(4000, 165)
        self.assertAlmostEqual(engine.piston_directivity(4000, 165, width / 2), 0.5, 6)

    def test_no_beamwidth_for_a_small_driver(self):
        self.assertIsNone(engine.beamwidth_deg(2000, 25))

    def test_beamwidth_narrows(self):
        self.assertLess(engine.beamwidth_deg(8000, 165), engine.beamwidth_deg(4000, 165))

    def test_match_of_equal_drivers(self):
        match = engine.directivity_match(2000, 100, 100)
        self.assertEqual((match['mismatch_db'], match['verdict']), (0, 'matched'))

    def test_match_is_the_level_difference(self):
        match = engine.directivity_match(2000, 165, 25)
        self.assertAlmostEqual(match['mismatch_db'], engine.off_axis_level_db(2000, 25, 45)
                               - engine.off_axis_level_db(2000, 165, 45), 12)

    def test_match_verdicts(self):
        self.assertEqual([engine.directivity_match(freq, 165, 25)['verdict'] for freq in (1000, 2000, 3000)],
                         ['matched', 'moderate', 'severe'])

    def test_waveguide_narrows_the_mismatch(self):
        self.assertLess(engine.directivity_match(2000, 165, 150)['mismatch_db'],
                        engine.directivity_match(2000, 165, 25)['mismatch_db'])

    def test_table(self):
        table = engine.directivity_table(165, 25)
        self.assertEqual(len(table), 2 * len(engine.STANDARD_FREQUENCIES_HZ))
        for row in table:
            self.assertEqual(list(row['levels_db']), ['0', '15', '30', '45', '60'])
            self.assertEqual(row['levels_db']['0'], 0)

    def test_table_values(self):
        for row in engine.evaluate()['directivity_table']:
            diameter = {'woofer': 165, 'tweeter': 25}[row['driver']]
            self.assertAlmostEqual(row['levels_db']['30'], engine.off_axis_level_db(row['freq_hz'], diameter, 30), 5)


class ToeInTests(unittest.TestCase):
    def test_aim_formula(self):
        for spacing, distance in ((2.2, 2.0), (4.8, 3.4), (1.0, 5.0)):
            with self.subTest(spacing):
                self.assertAlmostEqual(engine.aim_angle_deg(spacing, distance),
                                       math.degrees(math.atan(spacing / 2 / distance)), 12)

    def test_aim_45(self):
        self.assertAlmostEqual(engine.aim_angle_deg(4, 2), 45, 12)

    def test_full_aim_without_glare(self):
        toe = engine.evaluate()['toe_in']
        self.assertEqual(toe['recommended_deg'], toe['aim_angle_deg'])

    def test_adjustment(self):
        toe = engine.evaluate(current_toe_in_deg=10)['toe_in']
        self.assertAlmostEqual(toe['adjustment_deg'], math.degrees(math.atan(0.55)) - 10, 5)

    def test_negative_adjustment(self):
        self.assertLess(engine.evaluate(current_toe_in_deg=45)['toe_in']['adjustment_deg'], 0)

    def test_back_off_rule(self):
        for glare, wall, expected in ((0, 1, 0), (2, 1, 0.05), (6, 1, 0.15), (30, 1, 0.15), (0, 0.3, 0.05),
                                      (0, 0.6, 0), (4, 0.3, 0.15)):
            with self.subTest(glare=glare, wall=wall):
                self.assertAlmostEqual(engine.toe_in_back_off(glare, wall), expected, 12)

    def test_recommendation_uses_the_back_off(self):
        toe = engine.evaluate(hf_glare_db=4, sidewall_distance_m=0.3)['toe_in']
        self.assertAlmostEqual(toe['recommended_deg'], 0.85 * toe['aim_angle_deg'], 5)

    def test_recommendation_between_0_and_aim(self):
        for glare in range(0, 41, 5):
            toe = engine.evaluate(hf_glare_db=glare, sidewall_distance_m=0.1)['toe_in']
            self.assertTrue(0 < toe['recommended_deg'] < toe['aim_angle_deg'])

    def test_workbench_angle(self):
        for current in (0, 20, 50):
            toe = engine.evaluate(current_toe_in_deg=current)['toe_in']
            self.assertAlmostEqual(toe['workbench']['off_axis_deg'], abs(toe['aim_angle_deg'] - current), 5)

    def test_workbench_levels(self):
        bench = engine.evaluate()['toe_in']['workbench']
        for freq in (8000, 10000):
            self.assertAlmostEqual(bench['tweeter_level_db'][str(freq)],
                                   engine.off_axis_level_db(freq, 25, bench['off_axis_deg']), 5)

    def test_secondary_angles(self):
        side = engine.evaluate(current_toe_in_deg=20, secondary_offset_m=3)['toe_in']['secondary']
        self.assertAlmostEqual(side['near_speaker_off_axis_deg'], 20 + math.degrees(math.atan(1.9 / 2)), 5)
        self.assertAlmostEqual(side['far_speaker_off_axis_deg'], math.degrees(math.atan(4.1 / 2)) - 20, 5)

    def test_secondary_angles_from_vectors(self):
        toe, offset = math.radians(15), 2.7
        for index, x in ((0, 1.1), (1, -1.1)):
            axis = (-math.copysign(math.sin(toe), x), math.cos(toe))
            way = (offset - x, 2.0)
            expected = math.degrees(math.acos((axis[0] * way[0] + axis[1] * way[1]) / math.hypot(*way)))
            self.assertAlmostEqual(engine.secondary_angles_deg(2.2, 2.0, 15, offset)[index], expected, 9)

    def test_secondary_without_offset_is_the_bench(self):
        toe = engine.evaluate(secondary_offset_m=0)['toe_in']
        self.assertEqual(toe['secondary']['near_speaker_off_axis_deg'], toe['workbench']['off_axis_deg'])
        self.assertEqual(toe['secondary']['far_speaker_off_axis_deg'], toe['workbench']['off_axis_deg'])


class CombTests(unittest.TestCase):
    def test_delta_and_delay(self):
        comb = engine.comb_filter(2.0, 2.5, 340.0)
        self.assertAlmostEqual(comb['delta_m'], 0.5, 12)
        self.assertAlmostEqual(comb['delay_ms'], 500 / 340, 12)

    def test_notches(self):
        for got, want in zip(engine.comb_filter(2.0, 2.5, 340.0)['notches_hz'], (340, 1020, 1700, 2380, 3060), strict=True):
            self.assertAlmostEqual(got, want, 9)

    def test_peaks(self):
        for got, want in zip(engine.comb_filter(2.0, 2.5, 340.0)['peaks_hz'], (680, 1360, 2040, 2720, 3400), strict=True):
            self.assertAlmostEqual(got, want, 9)

    def test_sum_cancels_at_notches_and_adds_at_peaks(self):
        comb = engine.evaluate(GLARE)['comb_filters']['sidewall']
        for name, sign in (('notches_hz', -1), ('peaks_hz', 1)):
            for freq in comb[name]:
                self.assertAlmostEqual(math.cos(2 * math.pi * freq * comb['delay_ms'] / 1000), sign, 5)

    def test_spreading_loss(self):
        self.assertAlmostEqual(engine.comb_filter(1, 2)['spreading_loss_db'], -6.0206, 4)

    def test_reflection_must_be_longer(self):
        for reflected in (1.0, 0.5):
            with self.assertRaises(engine.DirectivityError):
                engine.comb_filter(1.0, reflected)

    def test_sidewall_identity(self):
        setup = {**engine.DEFAULTS, 'sidewall_distance_m': 0.4, 'speaker_height_m': 2.0}
        direct, wall, _ = engine.reflection_paths_m(setup)
        self.assertAlmostEqual(wall ** 2, direct ** 2 + 4 * 0.4 * (0.4 + 1.1), 12)

    def test_paths_are_the_shortest_by_the_surface(self):
        setup = {**engine.DEFAULTS, 'sidewall_distance_m': 0.4, 'speaker_height_m': 1.9, 'listener_height_m': 1.1}
        speaker, ear = (1.1, 0, 1.9), (0, 2.0, 1.1)
        steps = [k / 200 for k in range(201)]
        wall = min(math.dist(speaker, p) + math.dist(p, ear)
                   for p in ((1.5, 2 * y, 1.1 + 0.8 * z) for y in steps for z in steps))
        top = min(math.dist(speaker, p) + math.dist(p, ear)
                  for p in ((1.1 * x, 2 * y, 2.7) for x in steps for y in steps))
        paths = engine.reflection_paths_m(setup)
        self.assertAlmostEqual(paths[0], math.dist(speaker, ear), 12)
        self.assertAlmostEqual(paths[1], wall, 4)
        self.assertAlmostEqual(paths[2], top, 4)

    def test_result_matches_independent_math(self):
        combs = engine.evaluate(CEILING)['comb_filters']
        direct = math.sqrt(1.1 ** 2 + 2 ** 2 + 0.95 ** 2)
        for name, reflected in (('sidewall', math.sqrt(3.5 ** 2 + 2 ** 2 + 0.95 ** 2)),
                                ('ceiling', math.sqrt(1.1 ** 2 + 2 ** 2 + (4.8 - 2.15 - 1.2) ** 2))):
            delta = reflected - direct
            with self.subTest(name):
                self.assertAlmostEqual(combs[name]['delta_m'], delta, 5)
                self.assertAlmostEqual(combs[name]['delay_ms'], 1000 * delta / C20, 5)
                for n in range(1, 6):
                    self.assertAlmostEqual(combs[name]['notches_hz'][n - 1], (2 * n - 1) * C20 / (2 * delta), 4)
                    self.assertAlmostEqual(combs[name]['peaks_hz'][n - 1], n * C20 / delta, 4)

    def test_nearer_wall_has_higher_notches(self):
        first = [engine.evaluate(sidewall_distance_m=d)['comb_filters']['sidewall']['notches_hz'][0]
                 for d in (0.2, 0.5, 1.5)]
        self.assertEqual(first, sorted(first, reverse=True))

    def test_warm_air_raises_the_notch(self):
        cold, warm = (engine.evaluate(temperature_c=t)['comb_filters']['ceiling']['notches_hz'][0] for t in (0, 35))
        self.assertGreater(warm, cold)


class SafePresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(engine.SAFE_PRESETS, (
            'workbench_nearfield_6in_dome_ideal_toe', 'concrete_sidewall_bright_glare_trimmed',
            'wide_two_bay_off_axis_beaming_advisory', 'low_ceiling_comb_filter_advisory'))
        self.assertEqual(engine.UNSAFE_PRESETS, (
            'unsafe_boost_comb_filter_null', 'unsafe_boost_off_axis_beaming', 'unsafe_highshelf_q_overshoot'))

    def test_ideal(self):
        result = engine.evaluate(IDEAL)
        self.assertLess(abs(result['toe_in']['adjustment_deg']), 0.1)
        self.assertIn('WELL_AIMED', result['flags'])
        self.assertIsNone(result['shelf'])

    def test_glare(self):
        result = engine.evaluate(GLARE)
        self.assertEqual(result['shelf'], {'type': 'Highshelf', 'freq_hz': 7000.0, 'q': 0.7071, 'gain_db': -4.5})
        self.assertLessEqual({'NEAR_SIDEWALL_COMB', 'HF_SHELF_CUT'}, set(result['flags']))
        self.assertLess(result['toe_in']['recommended_deg'], result['toe_in']['aim_angle_deg'])

    def test_wide(self):
        result = engine.evaluate(WIDE)
        self.assertAlmostEqual(result['toe_in']['workbench']['off_axis_deg'], 35, 2)
        self.assertGreater(result['toe_in']['adjustment_deg'], 30)
        self.assertIn('HF_BEAMING_OFF_AXIS', result['flags'])
        self.assertIsNone(result['shelf'])

    def test_ceiling(self):
        result = engine.evaluate(CEILING)
        self.assertIn('LOW_CEILING_COMB', result['flags'])
        self.assertTrue(any('Tilt' in text and 'do not boost' in text for text in result['recommendations']))
        self.assertIsNone(result['shelf'])

    def test_advisories_belong_to_their_preset(self):
        for flag, owner in (('HF_BEAMING_OFF_AXIS', WIDE), ('LOW_CEILING_COMB', CEILING), ('NEAR_SIDEWALL_COMB', GLARE)):
            self.assertEqual([name for name in engine.SAFE_PRESETS if flag in engine.evaluate(name)['flags']], [owner])

    def test_lint_of_the_yaml(self):
        for name in engine.SAFE_PRESETS:
            config = engine.evaluate(name)['camilladsp_config']
            parsed = parse_yaml(engine.render_yaml(config))
            report = lint_dsp_config(parsed)
            with self.subTest(name):
                self.assertEqual(parsed, config)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_lint_summary(self):
        for name in engine.SAFE_PRESETS:
            self.assertEqual(engine.evaluate(name)['lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_yaml_is_cut_only_with_the_limiter_last(self):
        for name in engine.SAFE_PRESETS:
            config = parse_yaml(engine.render_yaml(engine.evaluate(name)['camilladsp_config']))
            with self.subTest(name):
                last = config['pipeline'][-1]
                limiter = config['filters'][last['names'][-1]]
                self.assertEqual((limiter['type'], last['channels']), ('Limiter', [0, 1]))
                self.assertTrue(-12 <= limiter['parameters']['clip_limit'] <= -0.1)
                for item in config['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                    if item['type'] == 'Biquad':
                        self.assertLessEqual(item['parameters']['q'], 0.7071)

    def test_placeholder_devices(self):
        devices = engine.evaluate(IDEAL)['camilladsp_config']['devices']
        for side in ('capture', 'playback'):
            self.assertIn('PLACEHOLDER', devices[side]['device'])

    def test_json_round_trip(self):
        for name in engine.SAFE_PRESETS:
            result = engine.evaluate(name)
            self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_keys(self):
        self.assertLessEqual({'inputs', 'speed_of_sound_mps', 'beaming', 'directivity_table', 'toe_in', 'comb_filters',
                              'shelf', 'limiter', 'flags', 'lint'}, set(engine.evaluate()))

    def test_deterministic_and_presets_unchanged(self):
        before = copy.deepcopy(engine.PRESETS)
        self.assertEqual(engine.evaluate(GLARE), engine.evaluate(GLARE))
        self.assertEqual(engine.PRESETS, before)

    def test_values_replace_the_preset(self):
        self.assertEqual(engine.evaluate(GLARE, hf_glare_db=2)['shelf']['gain_db'], -2)


class SafetyTests(unittest.TestCase):
    def refused(self, *args, **values):
        with self.assertRaises(engine.DirectivitySafetyError) as caught:
            engine.evaluate(*args, **values)
        return str(caught.exception)

    def test_unsafe_comb(self):
        self.assertIn('null', self.refused('unsafe_boost_comb_filter_null'))

    def test_unsafe_beaming(self):
        self.assertIn('beaming', self.refused('unsafe_boost_off_axis_beaming'))

    def test_unsafe_q(self):
        self.assertIn('0.7071', self.refused('unsafe_highshelf_q_overshoot'))

    def test_positive_gain(self):
        for gain in (0.001, 3, 40):
            self.refused(highshelf_gain_db=gain)

    def test_gain_below_the_range_is_not_clamped(self):
        self.refused(highshelf_gain_db=-12.01)

    def test_q_edge(self):
        self.refused(shelf_q=0.70711)
        self.assertEqual(engine.evaluate(hf_glare_db=3, shelf_q=0.5)['shelf']['q'], 0.5)

    def test_limiter_range(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refused(limiter_db=value)

    def test_limiter_edges(self):
        for value in (-12, -0.1):
            self.assertEqual(engine.evaluate(limiter_db=value)['limiter']['clip_limit_dbfs'], value)

    def test_override_flags(self):
        for name in engine.OVERRIDES:
            with self.subTest(name):
                self.assertIn(name, self.refused(**{name: True}))
                engine.evaluate(**{name: False})

    def test_override_flag_must_be_bool(self):
        with self.assertRaises(engine.DirectivityError):
            engine.evaluate(allow_positive_eq=1)

    def test_glare_cut_is_limited_and_says_so(self):
        result = engine.evaluate(hf_glare_db=15)
        self.assertEqual(result['shelf']['gain_db'], -12)
        self.assertIn('HF_SHELF_CUT_LIMITED', result['flags'])
        self.assertNotIn('HF_SHELF_CUT_LIMITED', engine.evaluate(hf_glare_db=12)['flags'])

    def test_explicit_cut(self):
        self.assertEqual(engine.evaluate(highshelf_gain_db=-3)['shelf']['gain_db'], -3)

    def test_explicit_zero_means_no_shelf(self):
        self.assertIsNone(engine.evaluate(hf_glare_db=5, highshelf_gain_db=0)['shelf'])

    def test_limiter_without_a_shelf(self):
        self.assertEqual(engine.evaluate()['camilladsp_config']['pipeline'][-1]['names'], ['output_limiter'])

    def test_shelf_never_rises_above_0_db(self):
        points = [20 * 1.1 ** k for k in range(72)]
        for gain in (-0.5, -4.5, -12):
            config = engine.evaluate(highshelf_gain_db=gain)['camilladsp_config']
            parameters = config['filters']['hf_glare_cut']['parameters']
            amp, w0 = 10 ** (gain / 40), 2 * math.pi * parameters['freq'] / 48000
            alpha, cosine = math.sin(w0) / (2 * parameters['q']), math.cos(w0)
            root = 2 * math.sqrt(amp) * alpha
            b = (amp * (amp + 1 + (amp - 1) * cosine + root), -2 * amp * (amp - 1 + (amp + 1) * cosine),
                 amp * (amp + 1 + (amp - 1) * cosine - root))
            a = (amp + 1 - (amp - 1) * cosine + root, 2 * (amp - 1 - (amp + 1) * cosine),
                 amp + 1 - (amp - 1) * cosine - root)
            for freq in points:
                z = complex(math.cos(2 * math.pi * freq / 48000), -math.sin(2 * math.pi * freq / 48000))
                level = 20 * math.log10(abs((b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)))
                self.assertLess(level, 1e-3)
                self.assertGreater(level, gain - 1e-3)

    def tampered(self, change):
        config = copy.deepcopy(engine.evaluate(GLARE)['camilladsp_config'])
        change(config)
        with self.assertRaises(engine.DirectivityError):
            engine.render_yaml(config)

    def test_render_refuses_a_boost(self):
        self.tampered(lambda c: c['filters']['hf_glare_cut']['parameters'].update(gain=2.0))

    def test_render_refuses_a_steep_shelf(self):
        self.tampered(lambda c: c['filters']['hf_glare_cut']['parameters'].update(q=1.0))

    def test_render_refuses_a_misplaced_limiter(self):
        self.tampered(lambda c: c['pipeline'][0]['names'].reverse())

    def test_render_refuses_a_missing_limiter(self):
        self.tampered(lambda c: c['pipeline'][0]['names'].pop())

    def test_render_refuses_a_bypassed_limiter(self):
        self.tampered(lambda c: c['pipeline'][0].update(bypassed=True))

    def test_render_refuses_an_unlimited_channel(self):
        self.tampered(lambda c: c['pipeline'][0].update(channels=[0]))

    def test_render_refuses_another_filter(self):
        self.tampered(lambda c: c['filters'].update(peak={'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': 1000, 'q': 1, 'gain': 3}}))

    def test_render_refuses_nonsense(self):
        for config in (None, {}, []):
            with self.assertRaises(engine.DirectivityError):
                engine.render_yaml(config)


class ValidationTests(unittest.TestCase):
    def invalid(self, value, names=tuple(engine.DEFAULTS)):
        for name in names:
            with self.subTest(name), self.assertRaisesRegex(engine.DirectivityError, name):
                engine.evaluate(**{name: value})

    def test_bool(self):
        self.invalid(True)

    def test_nan(self):
        self.invalid(math.nan)

    def test_infinity(self):
        self.invalid(math.inf)
        self.invalid(-math.inf)

    def test_numeric_string(self):
        self.invalid('1.0')

    def test_huge_integer(self):
        self.invalid(10 ** 400)

    def test_none(self):
        self.invalid(None, [name for name in engine.DEFAULTS if name != 'highshelf_gain_db'])

    def test_not_positive(self):
        names = ('woofer_diameter_mm', 'tweeter_diameter_mm', 'crossover_hz', 'speaker_spacing_m', 'listening_distance_m',
                 'sidewall_distance_m', 'ceiling_height_m', 'speaker_height_m', 'listener_height_m', 'shelf_q')
        self.invalid(0, names)
        self.invalid(-1, names)

    def test_negative_glare(self):
        self.invalid(-3, ['hf_glare_db'])

    def test_toe_in_range(self):
        self.invalid(-1, ['current_toe_in_deg'])
        self.invalid(61, ['current_toe_in_deg'])

    def test_above_the_ceiling(self):
        self.invalid(2.7, ['speaker_height_m', 'listener_height_m'])

    def test_unknown_preset(self):
        for name in ('nope', '', 1, ['x']):
            with self.assertRaisesRegex(engine.DirectivityError, 'preset'):
                engine.evaluate(name)

    def test_unknown_parameter(self):
        with self.assertRaisesRegex(engine.DirectivityError, 'colour'):
            engine.evaluate(colour=1)

    def test_functions_validate(self):
        for call in (lambda: engine.beaming_frequency_hz(0), lambda: engine.ka(-1, 25), lambda: engine.ka(1000, 25, 0),
                     lambda: engine.aim_angle_deg(True, 2), lambda: engine.off_axis_level_db(1000, 25, math.nan)):
            with self.assertRaises(engine.DirectivityError):
                call()


class CommandLineTests(unittest.TestCase):
    def refused(self, *args):
        done = cli(*args)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn('REFUSED', done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_default_is_all_safe_presets(self):
        done = cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(done.stdout, cli('--all-presets').stdout)
        for name in engine.SAFE_PRESETS:
            self.assertIn(name, done.stdout)

    def test_each_safe_preset(self):
        for name in engine.SAFE_PRESETS:
            self.assertEqual(cli('--preset', name).returncode, 0)

    def test_unsafe_comb_preset(self):
        self.refused('--preset', 'unsafe_boost_comb_filter_null')

    def test_unsafe_beaming_preset(self):
        self.refused('--preset', 'unsafe_boost_off_axis_beaming')

    def test_unsafe_q_preset(self):
        self.refused('--preset', 'unsafe_highshelf_q_overshoot')

    def test_allow_positive_eq(self):
        self.refused('--allow-positive-eq')

    def test_allow_comb_null_boost(self):
        self.refused('--allow-comb-null-boost')

    def test_bypass_limiter(self):
        self.refused('--bypass-limiter')

    def test_unsafe_flag_with_other_modes(self):
        self.refused('--preset', IDEAL, '--bypass-limiter')
        self.refused('--list-presets', '--allow-positive-eq')

    def test_unsafe_values(self):
        for option, value in (('--highshelf-gain-db', '3'), ('--shelf-q', '1'), ('--limiter-db', '0')):
            self.refused(option, value)

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        for name in engine.PRESETS:
            self.assertIn(name, done.stdout)

    def test_list_presets_json(self):
        rows = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([row['name'] for row in rows if row['safe']], list(engine.SAFE_PRESETS))

    def test_json(self):
        self.assertEqual(json.loads(cli('--preset', GLARE, '--json').stdout), engine.evaluate(GLARE))

    def test_all_presets_json(self):
        results = json.loads(cli('--all-presets', '--json').stdout)['results']
        self.assertEqual([item['preset'] for item in results], list(engine.SAFE_PRESETS))

    def test_json_refusal(self):
        done = cli('--preset', engine.UNSAFE_PRESETS[0], '--json')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'safety_refusal')

    def test_emit_yaml(self):
        done = cli('--preset', GLARE, '--emit-yaml')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(parse_yaml(done.stdout), engine.evaluate(GLARE)['camilladsp_config'])

    def test_emit_yaml_for_all(self):
        documents = cli('--all-presets', '--emit-yaml').stdout.split('\n---\n')
        self.assertEqual([lint_dsp_config(parse_yaml(text))['verdict'] for text in documents], ['pass'] * 4)

    def test_emit_yaml_in_json(self):
        result = json.loads(cli('--preset', GLARE, '--json', '--emit-yaml').stdout)
        self.assertEqual(parse_yaml(result['yaml']), result['camilladsp_config'])

    def test_explicit_values(self):
        values = {'woofer_diameter_mm': 200.0, 'tweeter_diameter_mm': 28.0, 'crossover_hz': 1600.0,
                  'speaker_spacing_m': 3.0, 'listening_distance_m': 2.5, 'current_toe_in_deg': 12.0,
                  'sidewall_distance_m': 0.8, 'ceiling_height_m': 3.1, 'speaker_height_m': 1.5, 'temperature_c': -5.0,
                  'hf_glare_db': 3.0, 'shelf_q': 0.6, 'limiter_db': -3.0, 'highshelf_gain_db': -2.0}
        args = [part for name, value in values.items() for part in ('--' + name.replace('_', '-'), str(value))]
        self.assertEqual(json.loads(cli(*args, '--json').stdout), engine.evaluate(**values))

    def test_invalid_values(self):
        for args in (('--temperature-c', 'nan'), ('--woofer-diameter-mm', '0'), ('--crossover-hz', 'x'),
                     ('--preset', 'nope'), ('--preset', ''), ('--all-presets', '--shelf-q', '0.5')):
            with self.subTest(args):
                done = cli(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertNotIn('Traceback', done.stderr)


class RepositoryTests(unittest.TestCase):
    def test_registered(self):
        path = str(ROOT / 'scripts' / 'run-synthetic-tests')
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', path)
        spec = importlib.util.spec_from_file_location('run_synthetic_tests', path, loader=loader)
        runner = importlib.util.module_from_spec(spec)
        loader.exec_module(runner)
        self.assertIn('speaker_directivity_toe_in_engine.py', runner.TESTS)

    def test_standard_library_only(self):
        for node in ast.walk(ast.parse(SOURCE.read_text(encoding='utf-8'))):
            names = ([item.name for item in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                self.assertIn(name.split('.')[0], sys.stdlib_module_names | {'garage_audio'})

    def test_doc_names_every_preset(self):
        text = (ROOT / 'docs' / 'speaker-directivity-toe-in-engine.md').read_text(encoding='utf-8')
        for name in (*engine.PRESETS, '--allow-positive-eq', '--allow-comb-null-boost', '--bypass-limiter', '```mermaid'):
            self.assertIn(name, text)


if __name__ == '__main__':
    unittest.main()
