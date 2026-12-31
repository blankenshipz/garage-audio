"""The SBIR front wall engine: null and peak math, flags, cut-only trim, refusals, presets, YAML and command line.

Synthetic only: nothing here opens a device or a network socket. The expected numbers are worked out here by hand.
Run it with PYTHONPATH=. python3 -B tests/sbir_front_wall_engine.py.
"""
import ast
import cmath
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
from garage_audio import sbir_front_wall_engine as sb
from garage_audio.dsp_linter import lint_dsp_config

MODULE = ROOT / 'garage_audio/sbir_front_wall_engine.py'
PAGE = ROOT / 'docs/sbir-front-wall-engine.md'
FLUSH = 'flush_wall_mounted_optimal'
CLASSIC = 'classic_80cm_front_wall_107hz_null'
CUBIC = 'cubic_stacked_coincident_nulls_1m'
ROCKWOOL = 'rockwool_treated_front_wall_damped'
SAFE = (FLUSH, CLASSIC, CUBIC, ROCKWOOL)
UNSAFE = ('unsafe_boost_sbir_null', 'unsafe_limiter_0db')
# Only one boundary that reflects: the others are silent, and their nulls are kept away from the front one.
ALONE = {'r_side': 0.0, 'r_floor': 0.0, 'd_side_m': 5.0, 'd_floor_m': 3.0}


def cli(*args):
    """(exit code, stdout, stderr)"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = sb.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def parse_yaml(text):
    """Reads the small part of YAML that the engine writes, without using the engine."""
    def scalar(word):
        if word in ('true', 'false'):
            return word == 'true'
        if word.startswith('['):
            return [scalar(item.strip()) for item in word[1:-1].split(',')]
        try:
            return float(word) if '.' in word else int(word)
        except ValueError:
            return word
    result, name = {'filters': {}, 'pipeline': []}, None
    for line in text.splitlines():
        indent, body = len(line) - len(line.lstrip()), line.strip()
        if body.startswith('#') or body in ('filters:', 'pipeline:', 'parameters:', 'names:'):
            continue
        key, _, value = body.lstrip('- ').partition(': ')
        if indent == 2 and body.endswith(':'):
            name = body[:-1]
            result['filters'][name] = {'parameters': {}}
        elif indent == 2:
            result['pipeline'].append({key: scalar(value), 'names': []})
        elif indent == 6 and body.startswith('- '):
            result['pipeline'][-1]['names'].append(key)
        elif indent == 6:
            result['filters'][name]['parameters'][key] = scalar(value)
        elif result['pipeline']:
            result['pipeline'][-1][key] = scalar(value)
        else:
            result['filters'][name][key] = scalar(value)
    return result


class Case(unittest.TestCase):
    def refuses(self, name, **values):
        with self.assertRaises(sb.SbirFrontWallError) as caught:
            sb.analyze_sbir(**values)
        self.assertTrue(str(caught.exception).startswith(name + ':'), str(caught.exception))
        self.assertIsInstance(caught.exception, ValueError)


class PhysicsTests(Case):
    def test_quarter_wave_by_hand(self):
        for distance, null in {0.10: 857.5, 0.15: 571.6667, 0.80: 107.1875, 1.0: 85.75, 2.0: 42.875}.items():
            with self.subTest(distance=distance):
                self.assertAlmostEqual(sb.quarter_wave_null_hz(distance), null, places=3)

    def test_half_wave_by_hand(self):
        for distance, peak in {0.5: 343.0, 0.80: 214.375, 1.0: 171.5, 2.0: 85.75}.items():
            with self.subTest(distance=distance):
                self.assertAlmostEqual(sb.half_wave_peak_hz(distance), peak, places=6)

    def test_speed_of_sound_moves_the_null(self):
        self.assertAlmostEqual(sb.quarter_wave_null_hz(1.0, 360.0), 90.0)
        self.assertEqual(sb.analyze_sbir(d_front_m=1.0, speed_of_sound_m_s=360.0)['boundaries']['front']['f_null_1_hz'],
                         90.0)

    def test_reflection_gain_by_hand(self):
        self.assertAlmostEqual(sb.reflection_gain(1.0, 0.9), 0.3)
        self.assertAlmostEqual(sb.reflection_gain(0.5, 0.8), 0.4)
        self.assertAlmostEqual(sb.reflection_gain(1.0, 0.8, 2.0), 0.4)

    def test_reflection_is_weaker_than_direct(self):
        for distance in (0.001, 0.1, 1, 20):
            for reference in (0.01, 1, 100):
                self.assertLess(sb.reflection_gain(distance, 1.0, reference), 1.0)

    def test_transfer_function_at_null_and_peak(self):
        pair = [(1.0, 0.3)]
        self.assertAlmostEqual(abs(sb.transfer_function(85.75, pair)), 0.7)
        self.assertAlmostEqual(abs(sb.transfer_function(171.5, pair)), 1.3)
        self.assertAlmostEqual(abs(sb.transfer_function(3 * 85.75, pair)), 0.7)

    def test_transfer_function_is_the_stated_sum(self):
        pairs = [(0.8, 0.36), (1.2, 0.22), (0.6, 0.43)]
        for freq in (30, 107.5, 333):
            expected = 1 + sum(g * cmath.exp(-1j * 2 * math.pi * freq * (2 * d / 343.0)) for d, g in pairs)
            self.assertAlmostEqual(abs(sb.transfer_function(freq, pairs) - expected), 0.0, places=12)

    def test_no_boundary_is_flat(self):
        self.assertEqual(sb.transfer_function(100, []), 1)
        self.assertEqual({level for _, level in sb.response([])}, {0.0})

    def test_grid(self):
        curve = sb.response([])
        self.assertEqual((curve[0][0], curve[-1][0], len(curve)), (30.0, 500.0, 941))

    def test_response_is_bounded(self):
        report = sb.analyze_sbir(d_ref_m=1e9, r_front=1.0, r_side=1.0, r_floor=1.0)
        self.assertLessEqual(report['strongest_peak_db'], 20 * math.log10(4) + 0.01)
        self.assertGreaterEqual(report['deepest_null_db'], sb.LEVEL_FLOOR_DB)

    def test_level_floor(self):
        self.assertEqual(sb.level_db(0), -120.0)
        self.assertAlmostEqual(sb.level_db(10), 20.0)

    def test_single_boundary_deepest_null(self):
        report = sb.analyze_sbir(d_front_m=1.0, r_front=0.9, d_ref_m=1.0, **ALONE)
        self.assertAlmostEqual(report['deepest_null_db'], round(20 * math.log10(0.7), 2))
        nearest = report['deepest_null_hz'] / 85.75
        self.assertLess(min(abs(nearest - odd) for odd in (1, 3, 5)), 0.01)

    def test_single_boundary_strongest_peak(self):
        report = sb.analyze_sbir(d_front_m=1.0, r_front=0.9, **ALONE)
        self.assertAlmostEqual(report['strongest_peak_db'], round(20 * math.log10(1.3), 2))
        self.assertIn(report['strongest_peak_hz'], (171.5, 343.0))

    def test_boundary_depths(self):
        front = sb.analyze_sbir(d_front_m=1.0, r_front=0.9)['boundaries']['front']
        self.assertEqual((front['null_depth_db'], front['peak_height_db']), (-3.1, 2.28))

    def test_monotonic_curve_reports_the_edges(self):
        report = sb.analyze_sbir(d_front_m=0.05, **ALONE)
        self.assertEqual(report['strongest_peak_hz'], 30.0)
        self.assertTrue(report['strongest_peak_at_band_edge'])
        self.assertTrue(report['deepest_null_at_band_edge'])
        self.assertEqual(report['peak_cuts'], [])

    def test_low_edge_gain_is_not_the_peak(self):
        report = sb.run_preset(FLUSH)
        self.assertGreater(report['low_edge_gain_db'], report['strongest_peak_db'])
        self.assertFalse(report['strongest_peak_at_band_edge'])

    def test_local_peaks_ignores_ends_and_takes_a_plateau_once(self):
        curve = [(index, level) for index, level in enumerate((9, 1, 3, 3, 1, 2, 8))]
        self.assertEqual(sb.local_peaks(curve), [2])


class AbsorptionTests(Case):
    def test_rockwool_is_shallower_than_concrete(self):
        depths = [sb.analyze_sbir(r_front=r, **ALONE)['deepest_null_db'] for r in (0.45, 0.75, 0.95)]
        self.assertEqual(depths, sorted(depths, reverse=True))
        self.assertEqual(len(set(depths)), 3)

    def test_rockwool_preset_against_classic(self):
        wool, bare = sb.run_preset(ROCKWOOL), sb.run_preset(CLASSIC)
        self.assertGreater(wool['deepest_null_db'], bare['deepest_null_db'] + 3)
        self.assertGreater(wool['boundaries']['front']['null_depth_db'], bare['boundaries']['front']['null_depth_db'])

    def test_absorption_does_not_move_the_null(self):
        self.assertEqual(sb.run_preset(ROCKWOOL)['boundaries']['front']['f_null_1_hz'],
                         sb.run_preset(CLASSIC)['boundaries']['front']['f_null_1_hz'])

    def test_no_reflection_at_all_is_flat(self):
        report = sb.analyze_sbir(r_front=0, r_side=0, r_floor=0)
        self.assertEqual((report['deepest_null_db'], report['strongest_peak_db']), (0.0, 0.0))


class CoincidenceTests(Case):
    def test_same_distance(self):
        self.assertEqual(sb.coincident_pairs({'a': 100, 'b': 100}), [('a', 'b')])

    def test_limit_is_included(self):
        self.assertEqual(sb.coincident_pairs({'a': 100.0, 'b': 115.0}), [('a', 'b')])
        self.assertEqual(sb.coincident_pairs({'a': 115.0, 'b': 100.0}), [('a', 'b')])

    def test_just_outside(self):
        self.assertEqual(sb.coincident_pairs({'a': 100.0, 'b': 115.1}), [])

    def test_flag_for_two(self):
        report = sb.analyze_sbir(d_front_m=1.0, d_side_m=1.1, d_floor_m=0.4)
        self.assertEqual(report['coincident_pairs'], [['front', 'side']])
        self.assertIn(sb.COINCIDENT, report['flags'])

    def test_no_flag_when_spread(self):
        self.assertNotIn(sb.COINCIDENT, sb.analyze_sbir(d_front_m=1.0, d_side_m=1.5, d_floor_m=0.4)['flags'])

    def test_all_three(self):
        self.assertEqual(len(sb.run_preset(CUBIC)['coincident_pairs']), 3)


class FlagTests(Case):
    def test_front_null_band_edges(self):
        # 343 / (4 d): the crossover and 300 Hz both belong to the passband.
        for distance, inside in ((343 / 1200, True), (343 / 1204, False), (343 / 320, True), (343 / 316, False)):
            with self.subTest(distance=distance):
                flags = sb.analyze_sbir(d_front_m=distance)['flags']
                self.assertEqual(sb.FRONT_NULL in flags, inside)

    def test_raising_the_crossover_clears_the_front_null(self):
        self.assertNotIn(sb.FRONT_NULL, sb.run_preset(CLASSIC, sub_crossover_hz=120.0)['flags'])

    def test_never_boost_follows_the_depth(self):
        for r_front in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
            report = sb.analyze_sbir(r_front=r_front, d_front_m=0.6, **ALONE)
            self.assertEqual(sb.NEVER_BOOST in report['flags'], report['deepest_null_db'] <= -4.0)

    def test_never_boost_explains(self):
        text = ' '.join(sb.run_preset(CLASSIC)['recommendations'])
        for word in ('Never boost', 'direct sound and reflection alike', 'amplifier power', 'woofer'):
            self.assertIn(word, text)

    def test_front_null_advice(self):
        text = ' '.join(sb.run_preset(CLASSIC)['recommendations'])
        for word in ('at most 0.15 m', '571 Hz', 'sub_crossover_hz above 107.2 Hz', '4-inch porous absorption'):
            self.assertIn(word, text)

    def test_flush_limit(self):
        self.assertIn(sb.FLUSH, sb.analyze_sbir(d_front_m=0.15)['flags'])
        self.assertNotIn(sb.FLUSH, sb.analyze_sbir(d_front_m=0.151)['flags'])

    def test_clean_excludes_problems(self):
        for values in ({}, {'d_front_m': 0.1}, {'r_front': 0, 'r_side': 0, 'r_floor': 0, 'd_front_m': 3}):
            flags = sb.analyze_sbir(**values)['flags']
            self.assertEqual(sb.CLEAN in flags, not set(flags) & set(sb.PROBLEM_FLAGS))

    def test_flush_is_not_always_clean(self):
        flags = sb.run_preset(FLUSH, d_floor_m=1.0)['flags']
        self.assertIn(sb.FLUSH, flags)
        self.assertNotIn(sb.CLEAN, flags)


class PresetTests(Case):
    def test_flags(self):
        everything = {sb.FRONT_NULL, sb.NEVER_BOOST, sb.CUT_APPLIED}
        for name, flags in {FLUSH: {sb.FLUSH, sb.CLEAN}, CLASSIC: everything, ROCKWOOL: everything,
                            CUBIC: everything | {sb.COINCIDENT}}.items():
            with self.subTest(preset=name):
                self.assertEqual(set(sb.run_preset(name)['flags']), flags)

    def test_names(self):
        self.assertEqual(tuple(sb.PRESETS), SAFE + UNSAFE)
        self.assertEqual(sb.SAFE_PRESETS, SAFE)

    def test_classic_null_is_at_107(self):
        report = sb.run_preset(CLASSIC)
        self.assertEqual(report['boundaries']['front']['f_null_1_hz'], 107.19)
        self.assertAlmostEqual(report['deepest_null_hz'], 107.19, delta=2)

    def test_cubic_null_by_hand(self):
        report = sb.run_preset(CUBIC)
        self.assertAlmostEqual(report['deepest_null_hz'], 85.75, delta=0.5)
        self.assertAlmostEqual(report['deepest_null_db'], 20 * math.log10(1 - 2.65 / 3), delta=0.05)
        self.assertAlmostEqual(report['strongest_peak_db'], 20 * math.log10(1 + 2.65 / 3), delta=0.01)

    def test_flush_is_really_clean(self):
        report = sb.run_preset(FLUSH)
        self.assertGreater(report['deepest_null_db'], -4)
        self.assertLessEqual(report['strongest_peak_db'], 2)
        self.assertEqual(report['peak_cuts'], [])
        self.assertIn('no interference peak', ' '.join(report['recommendations']))

    def test_overrides_win(self):
        self.assertEqual(sb.run_preset(CLASSIC, d_front_m=0.5)['inputs']['d_front_m'], 0.5)

    def test_default_is_the_classic(self):
        self.assertEqual(sb.run_preset()['preset'], CLASSIC)
        self.assertEqual(sb.run_preset()['flags'], sb.analyze_sbir()['flags'])

    def test_unknown(self):
        for name in ('nope', None, 3, ['x']):
            with self.assertRaisesRegex(sb.SbirFrontWallError, '^preset:'):
                sb.run_preset(name)

    def test_unsafe_are_refused(self):
        for name in UNSAFE:
            with self.subTest(preset=name), self.assertRaises(sb.SbirFrontWallError):
                sb.run_preset(name)


class EqualizerTests(Case):
    def grid(self):
        for front in (0.1, 0.4, 0.8, 1.5, 4.0, 20.0):
            for floor in (0.3, 1.0):
                for reference in (0.5, 3.0, 50.0):
                    yield sb.analyze_sbir(d_front_m=front, d_floor_m=floor, d_ref_m=reference, max_peak_cut_db=-9.0)

    def test_only_cuts_everywhere(self):
        for report in self.grid():
            for item in report['camilladsp_config']['filters'].values():
                if item['type'] == 'Biquad':
                    self.assertEqual(item['parameters']['type'], 'Peaking')
                    self.assertLess(item['parameters']['gain'], 0)
                    self.assertGreaterEqual(item['parameters']['gain'], -9.0)
                    self.assertTrue(2.0 <= item['parameters']['q'] <= 8.0)

    def test_every_cut_is_on_a_peak_above_2_db(self):
        for report in self.grid():
            pairs = [(item['distance_m'], sb.reflection_gain(item['distance_m'], item['reflection_coefficient'],
                                                             report['inputs']['d_ref_m']))
                     for item in report['boundaries'].values()]
            for cut in report['peak_cuts']:
                here, left, right = (sb.level_db(sb.transfer_function(cut['freq_hz'] + step, pairs))
                                     for step in (0, -0.5, 0.5))
                self.assertGreater(here, 2.0)
                self.assertGreater(here, left)
                self.assertGreaterEqual(here, right)

    def test_every_grid_config_is_lint_clean(self):
        for report in self.grid():
            self.assertEqual((report['lint']['violations'], report['lint']['warnings']), ([], []))

    def test_no_cut_on_the_null(self):
        report = sb.run_preset(CUBIC)
        self.assertEqual([cut['freq_hz'] for cut in report['peak_cuts']], [171.5, 343.0])

    def test_depth_is_the_peak(self):
        for cut in sb.run_preset(CUBIC)['peak_cuts']:
            self.assertEqual(cut['gain_db'], -cut['peak_db'])

    def test_depth_is_limited(self):
        self.assertEqual({cut['gain_db'] for cut in sb.run_preset(CUBIC, max_peak_cut_db=-3.0)['peak_cuts']}, {-3.0})

    def test_zero_depth_means_no_filter(self):
        for depth in (0.0, -0.001):
            report = sb.run_preset(CUBIC, max_peak_cut_db=depth)
            self.assertEqual(report['peak_cuts'], [])
            self.assertNotIn(sb.CUT_APPLIED, report['flags'])

    def test_peak_of_2_db_is_left_alone(self):
        curve = [(100.0, 0.0), (101.0, 2.0), (102.0, 0.0)]
        self.assertEqual(sb.synthesize_cuts(curve), [])

    def test_q_is_limited_on_both_sides(self):
        narrow = [(400.0, 0.0), (400.5, 5.0), (401.0, 0.0)]
        wide = [(30.0, 0.0), (100.0, 5.0), (400.0, 0.0)]
        self.assertEqual((sb.synthesize_cuts(narrow)[0]['q'], sb.synthesize_cuts(wide)[0]['q']), (8.0, 2.0))

    def test_at_most_eight_cuts(self):
        report = sb.analyze_sbir(d_front_m=20.0, d_ref_m=1000.0)
        self.assertEqual(len(report['peak_cuts']), 8)
        freqs = [cut['freq_hz'] for cut in report['peak_cuts']]
        self.assertEqual(freqs, sorted(freqs))

    def test_config_refuses_a_boost(self):
        for gain in (0.1, 6.0, math.nan):
            with self.assertRaisesRegex(sb.SbirFrontWallError, '^gain_db:'):
                sb.camilladsp_config([{'freq_hz': 100.0, 'gain_db': gain, 'q': 3.0}])

    def test_config_refuses_an_odd_q(self):
        for q in (1.99, 8.01, math.nan):
            with self.assertRaisesRegex(sb.SbirFrontWallError, '^q:'):
                sb.camilladsp_config([{'freq_hz': 100.0, 'gain_db': -1.0, 'q': q}])

    def test_config_refuses_an_unsafe_limiter(self):
        with self.assertRaisesRegex(sb.SbirFrontWallError, '^limiter_db:'):
            sb.camilladsp_config([], 0.0)

    def test_limiter_is_last(self):
        for name in SAFE:
            config = sb.run_preset(name)['camilladsp_config']
            self.assertEqual(config['pipeline'][-1]['names'][-1], 'sbir_limiter')
            self.assertEqual(config['filters']['sbir_limiter']['type'], 'Limiter')


class YamlTests(Case):
    def test_yaml_is_the_linted_config(self):
        for name in SAFE:
            with self.subTest(preset=name):
                report = sb.run_preset(name)
                self.assertEqual(parse_yaml(report['camilladsp_yaml']), report['camilladsp_config'])

    def test_emitted_text_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(preset=name):
                lint = lint_dsp_config(parse_yaml(cli('--preset', name, '--emit-yaml')[1]))
                self.assertEqual((lint['violations'], lint['warnings'], lint['safe']), ([], [], True))

    def test_reported_lint(self):
        for name in SAFE:
            lint = sb.run_preset(name)['lint']
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_limiter_value(self):
        for value in (-12.0, -3.5, -0.1):
            text = sb.analyze_sbir(limiter_db=value)['camilladsp_yaml']
            self.assertIn(f'clip_limit: {value}\n', text)

    def test_pyyaml_agrees_if_installed(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML is not installed')
        report = sb.run_preset(CUBIC)
        self.assertEqual(yaml.safe_load(report['camilladsp_yaml']), report['camilladsp_config'])


class RefusalTests(Case):
    def test_null_boost(self):
        self.refuses('allow_null_boost_eq', allow_null_boost_eq=True)

    def test_null_boost_must_be_a_bool(self):
        for value in (1, 0, None, 'yes'):
            self.refuses('allow_null_boost_eq', allow_null_boost_eq=value)

    def test_distances(self):
        for name in ('d_front_m', 'd_side_m', 'd_floor_m'):
            for value in (0.0, -1.0, 20.01):
                with self.subTest(name=name, value=value):
                    self.refuses(name, **{name: value})
            self.assertEqual(sb.analyze_sbir(**{name: 20.0})['inputs'][name], 20.0)

    def test_reference_distance(self):
        for value in (0.0, -1.0):
            self.refuses('d_ref_m', d_ref_m=value)

    def test_coefficients(self):
        for name in ('r_front', 'r_side', 'r_floor'):
            for value in (-0.01, 1.01):
                with self.subTest(name=name, value=value):
                    self.refuses(name, **{name: value})
            for value in (0, 1):
                sb.analyze_sbir(**{name: value})

    def test_speed_of_sound(self):
        for value in (299.9, 380.1):
            self.refuses('speed_of_sound_m_s', speed_of_sound_m_s=value)
        for value in (300, 380):
            sb.analyze_sbir(speed_of_sound_m_s=value)

    def test_crossover(self):
        for value in (0.0, -80.0, 500.1):
            self.refuses('sub_crossover_hz', sub_crossover_hz=value)
        sb.analyze_sbir(sub_crossover_hz=500.0)

    def test_positive_cut(self):
        for value in (0.01, 6.0):
            self.refuses('max_peak_cut_db', max_peak_cut_db=value)

    def test_limiter(self):
        for value in (-12.01, -0.09, 0.0, 3.0):
            self.refuses('limiter_db', limiter_db=value)

    def test_not_numbers(self):
        for name in sb.LIMITS:
            for value in (math.nan, math.inf, -math.inf, True, None, '1', [1], 1j, 10 ** 400):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refuses(name, **{name: value})

    def test_unknown_parameter(self):
        self.refuses('d_ceiling_m', d_ceiling_m=1.0)


class CommandLineTests(Case):
    def refused(self, *args):
        code, out, err = cli(*args)
        self.assertEqual((code, out), (2, ''))
        self.assertTrue(err.strip())
        return err

    def test_default(self):
        code, out, err = cli()
        self.assertEqual((code, err), (0, ''))
        self.assertIn(CLASSIC, out)

    def test_json(self):
        for name in SAFE:
            code, out, _ = cli('--preset', name, '--json')
            self.assertEqual((code, json.loads(out)), (0, sb.run_preset(name)))

    def test_json_is_marked_read_only(self):
        report = json.loads(cli('--json')[1])
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual(code, 0)
        for name in SAFE + UNSAFE:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        items = json.loads(cli('--list-presets', '--json')[1])
        self.assertEqual([item['name'] for item in items if item['safe']], list(SAFE))

    def test_emit_yaml(self):
        code, out, _ = cli('--emit-yaml')
        self.assertEqual((code, out), (0, sb.run_preset()['camilladsp_yaml']))

    def test_every_override(self):
        values = {'d_front_m': 0.7, 'd_side_m': 1.6, 'd_floor_m': 0.5, 'r_front': 0.5, 'r_side': 0.6, 'r_floor': 0.7,
                  'sub_crossover_hz': 90.0, 'speed_of_sound_m_s': 340.0, 'd_ref_m': 2.0, 'max_peak_cut_db': -4.0,
                  'limiter_db': -2.0}
        self.assertEqual(set(values), set(sb.LIMITS))
        args = [f"--{name.replace('_', '-')}={value}" for name, value in values.items()]
        self.assertEqual(json.loads(cli('--json', *args)[1])['inputs'], {**values, 'allow_null_boost_eq': False})

    def test_unsafe_presets(self):
        self.assertIn('allow_null_boost_eq', self.refused('--preset', UNSAFE[0]))
        self.assertIn('limiter_db', self.refused('--preset', UNSAFE[1]))

    def test_unknown_preset(self):
        self.assertIn('preset', self.refused('--preset', 'nope'))

    def test_refusals(self):
        for option in ('--allow-null-boost-eq', '--d-front-m=0', '--d-side-m=20.5', '--d-floor-m=-1', '--d-ref-m=0',
                       '--r-front=1.1', '--r-side=-0.1', '--r-floor=2', '--speed-of-sound-m-s=299',
                       '--sub-crossover-hz=501', '--max-peak-cut-db=1', '--limiter-db=0', '--limiter-db=-13',
                       '--d-front-m=nan', '--d-front-m=inf', '--d-front-m=x', '--nope'):
            for output in ((), ('--json',), ('--emit-yaml',)):
                with self.subTest(option=option, output=output):
                    self.refused(option, *output)

    def test_as_a_process(self):
        for args, code in ((['--json'], 0), (['--preset', UNSAFE[1]], 2)):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.sbir_front_wall_engine', *args], cwd=ROOT,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, code, done.stderr)


class ModuleTests(Case):
    def test_standard_library_only(self):
        names = set()
        for node in ast.walk(ast.parse(MODULE.read_text())):
            if isinstance(node, ast.Import):
                names |= {item.name for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add('.' * node.level + (node.module or ''))
        self.assertEqual(names, {'__future__', 'argparse', 'cmath', 'json', 'math', 'sys', '.dsp_linter'})

    def test_page_shows_the_real_output(self):
        blocks = re.findall(r'```sh\n(python3 -m garage_audio\.sbir_front_wall_engine[^\n]*)\n```\n\n```\w+\n(.*?)```',
                            PAGE.read_text(), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, shown in blocks:
            with self.subTest(command=command):
                _, out, err = cli(*shlex.split(command.split(';')[0])[3:])
                self.assertEqual(shown.split('exit ')[0], out + err)


if __name__ == '__main__':
    unittest.main()
