"""In-room tonality engine: metrics, score, ranking, cut-only shelves, refusals and CLI. Synthetic, standard library."""
import ast
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import preference_tonality_score_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml  # noqa: E402

SAFE = ('harman_warm_balanced_2car_garage', 'bright_bare_concrete_glare_tilt', 'boomy_corner_sub_bass_heavy',
        'ab_compare_flat_vs_warm_vs_bright')
UNSAFE = ('unsafe_positive_tilt_boost', 'unsafe_shelf_q_1_2')
GRID = tuple(20 * 2 ** (step / 12) for step in range(120))


def curve(level=lambda freq: 80.0, name='test', freqs=GRID):
    return {'name': name, 'frequencies_hz': list(freqs), 'spl_db': [level(freq) for freq in freqs]}


def line(slope, name='line', freqs=GRID):
    return curve(lambda freq: 80 + slope * math.log2(freq / 1000), name, freqs)


def parsed(value):
    return engine.parse_curve(value)


def bass_step(gain, name='step'):
    return curve(lambda freq: 80 + (gain if freq < 200 else 0), name)


def zigzag(size):
    value = line(-0.95, 'zigzag')
    value['spl_db'] = [level + (size if index % 2 else -size) for index, level in enumerate(value['spl_db'])]
    return value


def metrics(**changes):
    return {'slope_db_per_oct': -0.95, 'smoothness_r2': 1.0, 'nbd_db': 0.0, 'lfx_hz': 30.0, 'bass_balance_db': 3.0,
            **changes}


def cli(*args):
    return subprocess.run([sys.executable, '-m', 'garage_audio.preference_tonality_score_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


def preset(name):
    return engine.evaluate(engine.preset_request(name))


class SlopeTests(unittest.TestCase):
    def test_exact_minus_one(self):
        slope, r2 = engine.spectral_slope(parsed(line(-1.0)))
        self.assertAlmostEqual(slope, -1.0, places=10)
        self.assertAlmostEqual(r2, 1.0, places=10)

    def test_other_exact_slopes(self):
        for wanted in (-3.0, -0.95, -0.3, 0.5, 2.0):
            with self.subTest(wanted):
                self.assertAlmostEqual(engine.spectral_slope(parsed(line(wanted)))[0], wanted, places=10)

    def test_uneven_points(self):
        value = line(-1.0, freqs=(30, 90, 130, 170, 900, 1000, 7000, 9999, 15000))
        self.assertAlmostEqual(engine.spectral_slope(parsed(value))[0], -1.0, places=10)

    def test_flat_is_zero_with_r2_one(self):
        self.assertEqual(engine.spectral_slope(parsed(curve())), (0.0, 1.0))

    def test_hand_calculated_fit(self):
        slope, r2 = engine.linear_fit((0, 1, 2, 3), (0, 1, 1, 3))
        self.assertAlmostEqual(slope, 0.9)              # Sxy 4.5, Sxx 5, Syy 4.75
        self.assertAlmostEqual(r2, 4.5 ** 2 / (5 * 4.75))

    def test_fit_without_correlation(self):
        slope, r2 = engine.linear_fit((-1, 0, 1), (1, 0, 1))
        self.assertAlmostEqual(slope, 0.0)
        self.assertAlmostEqual(r2, 0.0)

    def test_fit_needs_two_frequencies(self):
        with self.assertRaises(engine.TonalityError):
            engine.linear_fit((1, 1), (2, 3))

    def test_points_outside_the_band_do_not_count(self):
        value = line(-1.0)
        value['spl_db'] = [level if 100 <= freq <= 10000 else 60.0
                           for freq, level in zip(value['frequencies_hz'], value['spl_db'])]
        self.assertAlmostEqual(engine.spectral_slope(parsed(value))[0], -1.0, places=10)

    def test_band_edges_count(self):
        freqs = (20, 40, 100, 1000, 10000, 12000, 14000, 16000)
        value = curve(freqs=freqs)
        value['spl_db'][2], value['spl_db'][4] = 90.0, 70.0
        self.assertAlmostEqual(engine.spectral_slope(parsed(value))[0], -20 / math.log2(100))

    def test_level_offset_changes_nothing(self):
        value = zigzag(1.0)
        louder = {**value, 'spl_db': [level + 17 for level in value['spl_db']]}
        for one, two in zip(engine.spectral_slope(parsed(value)), engine.spectral_slope(parsed(louder))):
            self.assertAlmostEqual(one, two, places=9)

    def test_ripple_lowers_r2(self):
        found = [engine.spectral_slope(parsed(zigzag(size)))[1] for size in (0, 1, 3)]
        self.assertEqual(found, sorted(found, reverse=True))
        self.assertLess(found[2], 0.5)


class NarrowbandTests(unittest.TestCase):
    def test_flat_is_zero(self):
        self.assertEqual(engine.narrowband_deviation(parsed(curve())), 0.0)

    def test_even_tilt_is_zero(self):
        self.assertAlmostEqual(engine.narrowband_deviation(parsed(line(-1.0))), 0.0, places=9)

    def test_zigzag_by_hand(self):
        # 1/12 octave: 7 points per window, 3 like the center and 4 unlike it: the mean is -1/7 of the center
        self.assertAlmostEqual(engine.narrowband_deviation(parsed(zigzag(2.0))), 2 * 8 / 7, places=9)

    def test_window_edge_is_included(self):
        freqs = tuple(25 * 2 ** (step / 4) for step in range(39))
        value = curve(freqs=freqs)
        value['spl_db'] = [80 + (3 if index % 2 else -3) for index in range(39)]
        self.assertAlmostEqual(engine.narrowband_deviation(parsed(value)), 4.0, places=9)   # mean of 3, -3, -3

    def test_sparse_points_are_reported(self):
        row = engine.analyze_curve(line(-0.95, freqs=(20, 40, 100, 300, 1000, 3000, 10000, 15000)))
        self.assertEqual(row['metrics']['nbd_db'], 0.0)
        self.assertTrue(any('NBD cannot see' in text for text in row['advice']))


class BandTests(unittest.TestCase):
    def test_bass_balance_of_a_line(self):
        wanted = math.log2(math.sqrt(300 * 1200) / math.sqrt(40 * 120))
        self.assertAlmostEqual(engine.bass_balance(parsed(line(-1.0))), wanted, places=9)

    def test_bass_step(self):
        self.assertAlmostEqual(engine.bass_balance(parsed(bass_step(7.0))), 7.0, places=9)

    def test_flat_has_no_balance(self):
        self.assertAlmostEqual(engine.bass_balance(parsed(curve())), 0.0)

    def test_does_not_depend_on_spacing(self):
        few = line(-1.0, freqs=(20, 30, 200, 250, 2000, 5000, 9000, 15000))
        self.assertAlmostEqual(engine.bass_balance(parsed(few)), engine.bass_balance(parsed(line(-1.0))), places=9)

    def test_level_is_linear_in_octaves(self):
        value = engine.Curve('steps', (20, 40, 80, 160, 320, 1280, 5120, 10240, 12000), tuple(range(9)))
        self.assertAlmostEqual(engine.level_at(value, 640), 4.5)
        self.assertEqual((engine.level_at(value, 10), engine.level_at(value, 80), engine.level_at(value, 20000)),
                         (0, 2, 8))


class ExtensionTests(unittest.TestCase):
    def test_never_falls(self):
        self.assertAlmostEqual(engine.low_frequency_extension(parsed(curve())), 20.0)

    def test_interpolated_crossing(self):
        # 12 dB per octave below 80 Hz: 6 dB down half an octave lower
        value = parsed(curve(lambda freq: 80 + min(0, 12 * math.log2(freq / 80)), freqs=[*GRID[:24], 80, *GRID[25:]]))
        self.assertAlmostEqual(engine.low_frequency_extension(value), 80 / math.sqrt(2), places=6)

    def test_exactly_six_db_down_still_counts(self):
        value = parsed(curve(lambda freq: 74.0 if freq < 100 else 80.0))
        self.assertAlmostEqual(engine.low_frequency_extension(value), 20.0)

    def test_first_fall_counts(self):
        value = parsed(curve(lambda freq: 60.0 if 80 < freq < 90 else 80.0))
        self.assertGreater(engine.low_frequency_extension(value), 80.0)

    def test_already_down_at_300(self):
        value = parsed(curve(lambda freq: 60.0 if freq < 400 else 90.0))
        self.assertEqual(engine.low_frequency_extension(value), 300.0)


class ScoreTests(unittest.TestCase):
    def test_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(engine.WEIGHTS.values()), 1.0)

    def test_ideal_is_100(self):
        self.assertAlmostEqual(engine.tonality_score(metrics()), 100.0)

    def test_worst_is_0(self):
        self.assertEqual(engine.tonality_score(metrics(
            slope_db_per_oct=9, smoothness_r2=0, nbd_db=50, lfx_hz=300, bass_balance_db=-40)), 0.0)

    def test_each_part_costs_its_weight(self):
        for name, changes in (('slope', {'slope_db_per_oct': 5}), ('smoothness', {'smoothness_r2': 0}),
                              ('nbd', {'nbd_db': 9}), ('bass_balance', {'bass_balance_db': 30}),
                              ('lfx', {'lfx_hz': 200})):
            with self.subTest(name):
                self.assertAlmostEqual(engine.tonality_score(metrics(**changes)), 100 * (1 - engine.WEIGHTS[name]))

    def test_does_not_depend_on_key_order(self):
        value = metrics(lfx_hz=70, bass_balance_db=-2)
        self.assertEqual(engine.tonality_score(value), engine.tonality_score(dict(reversed(value.items()))))

    def test_deeper_than_30_hz_is_no_bonus(self):
        self.assertEqual(engine.score_parts(metrics(lfx_hz=15))['lfx'], 1.0)

    def test_bounds_for_many_curves(self):
        for value in (line(-20.0), line(20.0), zigzag(30.0), bass_step(60), bass_step(-60), curve()):
            self.assertTrue(0 <= engine.analyze_curve(value)['score'] <= 100)

    def test_preferred_range(self):
        for slope, wanted in ((-0.95, True), (-1.1, True), (-0.5, False), (-1.5, False)):
            self.assertIs(engine.analyze_curve(line(slope))['slope_in_preferred_range'], wanted)


class FlagTests(unittest.TestCase):
    def test_thresholds_themselves_are_balanced(self):
        self.assertEqual(engine.classify(-0.3, 2.5, 6.0), [engine.BALANCED])
        self.assertEqual(engine.classify(-1.8, 0, 0), [engine.BALANCED])

    def test_just_beyond_each_threshold(self):
        for values, flag in (((-0.29, 0, 0), engine.BRIGHT), ((-1.81, 0, 0), engine.DARK),
                             ((-1, 0, 6.01), engine.BLOOM), ((-1, 2.51, 0), engine.JAGGED)):
            self.assertEqual(engine.classify(*values), [flag])

    def test_several_flags(self):
        self.assertEqual(engine.classify(0, 3, 7), [engine.BRIGHT, engine.BLOOM, engine.JAGGED])

    def test_curves(self):
        for value, flag in ((line(-1.0), engine.BALANCED), (line(0.0), engine.BRIGHT), (line(-1.9), engine.DARK),
                            (bass_step(8.0), engine.BLOOM), (zigzag(4.0), engine.JAGGED)):
            self.assertIn(flag, engine.analyze_curve(value)['flags'])

    def test_verdict_names_every_problem(self):
        row = engine.analyze_curve(bass_step(8.0))
        self.assertIn('Boomy', row['verdict'])


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.curves = [line(0.0, 'flat'), line(-0.95, 'warm'), line(1.0, 'bright')]

    def test_best_first(self):
        rows = engine.rank_curves(self.curves)
        self.assertEqual([(row['rank'], row['name']) for row in rows], [(1, 'warm'), (2, 'flat'), (3, 'bright')])

    def test_input_order_does_not_matter(self):
        self.assertEqual(engine.rank_curves(self.curves), engine.rank_curves(self.curves[::-1]))

    def test_ties_go_by_name(self):
        rows = engine.rank_curves([line(-1.0, name) for name in ('c', 'a', 'b')])
        self.assertEqual([row['name'] for row in rows], ['a', 'b', 'c'])

    def test_repeatable(self):
        self.assertEqual(preset(SAFE[3]), preset(SAFE[3]))

    def test_same_name_twice_is_refused(self):
        with self.assertRaises(engine.TonalityError):
            engine.rank_curves([line(-1), line(-2)])

    def test_options_reach_the_ranking(self):
        rows = engine.rank_curves(self.curves, {'shelf_q': 0.6})
        self.assertEqual(rows[1]['shelves'][0]['q'], 0.6)


class ShelfTests(unittest.TestCase):
    def test_bright_gets_a_high_shelf(self):
        shelf, = engine.design_shelves(line(0.0))
        self.assertEqual(shelf.kind, 'Highshelf')
        self.assertLess(shelf.gain_db, 0)

    def test_bloom_gets_a_low_shelf(self):
        value = curve(lambda freq: 80 - 0.9 * math.log2(freq / 1000) + (6 if freq < 90 else 0))
        shelf, = engine.design_shelves(value)
        self.assertEqual(shelf.kind, 'Lowshelf')
        self.assertLess(shelf.gain_db, 0)

    def test_dark_is_never_boosted(self):
        row = engine.analyze_curve(curve(lambda freq: 80 - 2.5 * max(0, math.log2(freq / 300))))
        self.assertEqual(row['flags'], [engine.DARK])
        self.assertEqual(row['shelves'], [])
        self.assertTrue(any('Do not boost' in text for text in row['advice']))

    def test_dark_with_bloom_gets_only_a_low_shelf(self):
        row = engine.analyze_curve(line(-2.5))
        self.assertEqual(row['flags'], [engine.DARK, engine.BLOOM])
        self.assertEqual([item['kind'] for item in row['shelves']], ['Lowshelf'])

    def test_bright_with_bloom_gets_both(self):
        value = curve(lambda freq: 80 + (9 if freq < 130 else 0) + 0.8 * math.log2(freq / 1000))
        self.assertEqual([item.kind for item in engine.design_shelves(value)], ['Lowshelf', 'Highshelf'])

    def test_balanced_and_jagged_get_none(self):
        self.assertEqual(engine.design_shelves(line(-1.0)), ())
        self.assertEqual(engine.design_shelves(zigzag(4.0)), ())

    def test_never_positive_and_never_steep(self):
        for slope in range(-6, 7):
            for bass in (-10, 0, 10, 20):
                value = curve(lambda freq: 80 + slope * math.log2(freq / 1000) + (bass if freq < 150 else 0))
                for shelf in engine.design_shelves(value):
                    self.assertTrue(-engine.MAX_CUT_DB <= shelf.gain_db < 0)
                    self.assertLessEqual(shelf.q, 0.7071)

    def test_no_overshoot_anywhere(self):
        for kind in ('Highshelf', 'Lowshelf'):
            for q in (0.3, 0.5, 0.7071):
                for gain in (-0.5, -4.0, -9.0):
                    shelf = engine.Shelf(kind, 1500.0, q, gain)
                    found = [engine.shelf_response_db(shelf, freq) for freq in GRID]
                    self.assertLessEqual(max(found), 1e-9)
                    self.assertGreaterEqual(min(found), gain - 1e-9)

    def test_shelf_directions(self):
        high, low = (engine.Shelf(kind, 1000.0, 0.7071, -6.0) for kind in ('Highshelf', 'Lowshelf'))
        for shelf, wanted in ((high, (0, -3, -6)), (low, (-6, -3, 0))):
            for freq, gain in zip((10, 1000, 20000), wanted):
                self.assertAlmostEqual(engine.shelf_response_db(shelf, freq), gain, places=1)

    def test_response_agrees_with_the_linter(self):
        for kind in ('Highshelf', 'Lowshelf'):
            shelf = engine.Shelf(kind, 900.0, 0.6, -5.0)
            points = [50.0, 500.0, 900.0, 3000.0, 15000.0]
            found = analyze_chain_response(engine.build_camilladsp_config([shelf]), frequencies_hz=points)
            magnitudes = found['channels'][0]['magnitude_db']
            for freq, wanted in zip(points, magnitudes, strict=True):
                self.assertAlmostEqual(engine.shelf_response_db(shelf, freq), wanted, places=3)

    def test_predicted_score_is_better_for_the_presets(self):
        for name in SAFE:
            for row in preset(name)['curves']:
                if row['shelves']:
                    self.assertGreater(row['predicted']['score'], row['score'])

    def test_requested_gain(self):
        shelf, = engine.design_shelves(line(0.0), {'shelf_gain_db': -2.5})
        self.assertEqual(shelf.gain_db, -2.5)
        self.assertEqual(engine.design_shelves(line(0.0), {'shelf_gain_db': 0.0}), ())


class RefusalTests(unittest.TestCase):
    def refused(self, value, text=''):
        with self.assertRaisesRegex(ValueError, text) as caught:
            engine.parse_curve(value)
        self.assertIsInstance(caught.exception, engine.TonalityError)

    def unsafe(self, options, text=''):
        with self.assertRaisesRegex(engine.UnsafeTonalityRequest, text):
            engine.evaluate({'curves': [line(0.0)], 'options': options})

    def test_seven_points(self):
        self.refused(line(-1, freqs=(20, 100, 300, 1000, 3000, 9000, 15000)), 'at least 8')

    def test_eight_points_are_enough(self):
        self.assertEqual(len(parsed(line(-1, freqs=(40, 100, 300, 900, 3000, 6000, 9000, 12000))).spl_db), 8)

    def test_mismatched_lengths(self):
        value = line(-1)
        value['spl_db'].pop()
        self.refused(value, '120 values and spl_db has 119')

    def test_not_increasing(self):
        for index in (0, 50):
            value = line(-1)
            value['frequencies_hz'][index + 1] = value['frequencies_hz'][index]
            self.refused(value, 'strictly increasing')

    def test_decreasing(self):
        value = line(-1)
        value['frequencies_hz'].reverse()
        self.refused(value, 'strictly increasing')

    def test_zero_and_negative_frequency(self):
        for freq in (0, -5.0):
            self.refused(line(-1) | {'frequencies_hz': [freq, *GRID[1:]]}, 'above 0')

    def test_nyquist(self):
        self.refused(line(-1) | {'frequencies_hz': [*GRID[:-1], 24000]}, 'below 24000')
        with self.assertRaises(engine.TonalityError):
            engine.parse_curve(line(-1, freqs=(*GRID, 20000)), 32000)

    def test_not_finite_or_not_a_number(self):
        for field in ('frequencies_hz', 'spl_db'):
            for bad in (math.nan, math.inf, -math.inf, True, '80', None, 10 ** 400):
                value = line(-1)
                value[field][60] = bad
                with self.subTest(field=field, bad=str(bad)[:9]):
                    self.refused(value, 'finite number')

    def test_coverage(self):
        self.refused(line(-1, freqs=[freq for freq in GRID if freq > 41]), 'cover')
        self.refused(line(-1, freqs=[freq for freq in GRID if freq < 11900]), 'cover')

    def test_gap_in_the_slope_band(self):
        self.refused(line(-1, freqs=(20, 30, 40, 50, 60, 500, 12000, 13000, 14000)), '3 points')

    def test_bad_shapes(self):
        for value in (None, [], {}, line(-1) | {'extra': 1}, line(-1) | {'name': ''}, line(-1) | {'name': 'a\nb: c'},
                      line(-1) | {'spl_db': 'x'}, line(-1) | {'spl_db': [999.0] * 120}):
            self.refused(value)

    def test_bad_requests(self):
        for value in (None, {}, {'curves': []}, {'curves': [line(-1)], 'more': 1},
                      {'curves': [line(-1)], 'options': {'boost': 1}}, {'curves': [line(-1)], 'options': []}):
            with self.assertRaises(engine.TonalityError):
                engine.evaluate(value)

    def test_boost_permission(self):
        for value in (True, 1, 'false', None):
            self.unsafe({'allow_positive_tilt_boost': value}, 'never boosts')

    def test_shelf_q(self):
        for q in (0.7072, 1.2, 0.0, -1):
            self.unsafe({'shelf_q': q}, 'shelf Q')
        engine.parse_options({'shelf_q': 0.7071})

    def test_positive_gain(self):
        for gain in (0.001, 3.0):
            self.unsafe({'shelf_gain_db': gain}, 'only cuts')

    def test_too_deep_a_cut(self):
        self.unsafe({'shelf_gain_db': -9.5}, 'deepest')

    def test_limiter_bounds(self):
        for level in (-12.01, -0.09, 0.0, 3.0):
            self.unsafe({'limiter_dbfs': level}, 'limiter')
        for level in (-12.0, -0.1):
            self.assertEqual(engine.parse_options({'limiter_dbfs': level}).limiter_dbfs, level)

    def test_options_must_be_finite_numbers(self):
        for field in ('shelf_q', 'shelf_gain_db', 'limiter_dbfs'):
            for bad in (math.nan, math.inf, True, '1'):
                with self.assertRaises(engine.TonalityError):
                    engine.parse_options({field: bad})

    def test_sample_rate(self):
        for rate in (0, 8000, 48000.0, True, '48000'):
            with self.assertRaises(engine.TonalityError):
                engine.parse_options({'sample_rate_hz': rate})

    def test_builder_checks_the_shelves_itself(self):
        for shelf in (engine.Shelf('Highshelf', 1500.0, 0.5, 1.0), engine.Shelf('Lowshelf', 80.0, 0.9, -1.0),
                      engine.Shelf('Peaking', 80.0, 0.5, -1.0), engine.Shelf('Lowshelf', 0.0, 0.5, -1.0),
                      engine.Shelf('Lowshelf', 80.0, 0.5, math.nan)):
            with self.assertRaises(engine.TonalityError):
                engine.build_camilladsp_config([shelf])

    def test_options_object_is_checked_again(self):
        with self.assertRaises(engine.UnsafeTonalityRequest):
            engine.design_shelves(line(0.0), engine.Options(shelf_q=2.0))


class ConfigTests(unittest.TestCase):
    def test_every_safe_preset_lints_clean(self):
        for name in SAFE:
            for row in preset(name)['curves']:
                with self.subTest(name, curve=row['name']):
                    config = parse_emitted_yaml(row['camilladsp_yaml'])
                    report = lint_dsp_config(config)
                    self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_limiter_is_last_on_both_outputs(self):
        for name in SAFE:
            config = parse_emitted_yaml(preset(name)['curves'][0]['camilladsp_yaml'])
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual(step['names'][-1], 'limiter')
                self.assertEqual(step['names'].count('limiter'), 1)

    def test_no_shelf_gives_a_limiter_only(self):
        text = engine.emit_camilladsp_yaml('x')
        self.assertEqual(list(parse_emitted_yaml(text)['filters']), ['limiter'])
        self.assertIn('limiter only', text)

    def test_options_reach_the_config(self):
        config = engine.build_camilladsp_config((), {'limiter_dbfs': -6.0, 'sample_rate_hz': 96000})
        self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -6.0)
        self.assertEqual(config['devices']['samplerate'], 96000)

    def test_one_shelf_of_each_kind(self):
        with self.assertRaises(engine.TonalityError):
            engine.build_camilladsp_config([engine.Shelf('Lowshelf', 80.0, 0.5, -1.0)] * 2)

    def test_lints_clean_at_every_rate(self):
        shelves = [engine.Shelf('Lowshelf', 80.0, 0.7071, -9.0), engine.Shelf('Highshelf', 1500.0, 0.7071, -9.0)]
        for rate in engine.SAMPLE_RATES_HZ:
            engine.emit_camilladsp_yaml('x', shelves, {'sample_rate_hz': rate})


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)

    def test_warm(self):
        row, = preset(SAFE[0])['curves']
        self.assertEqual((row['flags'], row['shelves']), ([engine.BALANCED], []))
        self.assertAlmostEqual(row['metrics']['slope_db_per_oct'], -0.9, delta=0.05)

    def test_bright(self):
        row, = preset(SAFE[1])['curves']
        self.assertEqual(row['flags'], [engine.BRIGHT])
        self.assertEqual([item['kind'] for item in row['shelves']], ['Highshelf'])

    def test_boomy(self):
        row, = preset(SAFE[2])['curves']
        self.assertEqual(row['flags'], [engine.BLOOM])
        self.assertEqual([item['kind'] for item in row['shelves']], ['Lowshelf'])

    def test_compare(self):
        report = preset(SAFE[3])
        self.assertEqual(report['best'], 'warm')
        self.assertEqual([row['name'] for row in report['curves']], ['warm', 'flat', 'bright'])

    def test_report_applies_nothing(self):
        report = preset(SAFE[0])
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)


class CommandTests(unittest.TestCase):
    def test_safe_presets(self):
        for name in SAFE:
            done = cli('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertIn('0 violations, 0 warnings', done.stdout)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for extra in ((), ('--emit-yaml',)):
                done = cli('--preset', name, *extra)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('error:', done.stderr)

    def test_unsafe_json(self):
        for name in UNSAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual(done.returncode, 2)
            found = json.loads(done.stdout)
            self.assertIs(found['ok'], False)
            self.assertEqual(found['error']['code'], 'unsafe_request')

    def test_every_library_refusal_exits_2(self):
        # the CLI only takes presets, so these go through main() with a preset that is replaced in the child
        code = ('import json, sys; from garage_audio import preference_tonality_score_engine as e; '
                'request = json.loads(sys.argv[1]); e.PRESETS["x"] = ("x", lambda: request); '
                'sys.exit(e.main(["--preset", "x"]))')
        good = line(0.0)
        cases = {
            'valid': ({'curves': [good]}, 0),
            'points': ({'curves': [line(-1, freqs=GRID[:7])]}, 2),
            'lengths': ({'curves': [good | {'spl_db': good['spl_db'][1:]}]}, 2),
            'order': ({'curves': [good | {'frequencies_hz': good['frequencies_hz'][::-1]}]}, 2),
            'zero': ({'curves': [good | {'frequencies_hz': [0, *GRID[1:]]}]}, 2),
            'nyquist': ({'curves': [good | {'frequencies_hz': [*GRID[:-1], 24000]}]}, 2),
            'nan': ({'curves': [good | {'spl_db': [math.nan] * 120}]}, 2),
            'inf': ({'curves': [good | {'spl_db': [math.inf] * 120}]}, 2),
            'bool': ({'curves': [good | {'spl_db': [True] * 120}]}, 2),
            'boost': ({'curves': [good], 'options': {'allow_positive_tilt_boost': True}}, 2),
            'q': ({'curves': [good], 'options': {'shelf_q': 0.71}}, 2),
            'gain': ({'curves': [good], 'options': {'shelf_gain_db': 1}}, 2),
            'limiter high': ({'curves': [good], 'options': {'limiter_dbfs': 0}}, 2),
            'limiter low': ({'curves': [good], 'options': {'limiter_dbfs': -13}}, 2),
        }
        for name, (request, status) in cases.items():
            with self.subTest(name):
                done = subprocess.run([sys.executable, '-c', code, json.dumps(request)], cwd=ROOT,
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, status, done.stderr)
                self.assertNotIn('Traceback', done.stderr)

    def test_json(self):
        for name in SAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual(done.returncode, 0)
            self.assertEqual(json.loads(done.stdout), json.loads(json.dumps(preset(name))))

    def test_emit_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual(done.returncode, 0)
            report = lint_dsp_config(parse_emitted_yaml(done.stdout))
            self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([row.split()[0] for row in done.stdout.splitlines()], list(SAFE + UNSAFE))

    def test_list_presets_json(self):
        found = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([item['name'] for item in found if item['expected'] == 'refused'], list(UNSAFE))

    def test_default_preset(self):
        self.assertEqual(cli().stdout, cli('--preset', engine.DEFAULT_PRESET).stdout)

    def test_unusable_arguments(self):
        for args in (('--preset', 'nope'), ('--preset',), ('--nope',), ('extra',), ('--json', '--emit-yaml'),
                     ('--list-presets', '--emit-yaml'), ('--list-presets', '--preset', SAFE[0])):
            done = cli(*args)
            self.assertEqual(done.returncode, 2, args)
            self.assertNotIn('Traceback', done.stderr)


class RepositoryTests(unittest.TestCase):
    def test_registered_last(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text())
        names, = (ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertEqual(names[-1], 'preference_tonality_score_engine.py')
        self.assertEqual(names.count(names[-1]), 1)
        at = names.index('group_delay_advisor.py')
        self.assertEqual(names[at + 1:at + 3], ('thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_only_the_standard_library(self):
        tree = ast.parse(Path(engine.__file__).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 1)

    def test_guide_shows_real_output(self):
        text = (ROOT / 'docs/preference-tonality-score-engine.md').read_text()
        blocks = re.findall(r'```console\n\$ python3 -m garage_audio\.preference_tonality_score_engine ?(.*)\n'
                            r'([\s\S]*?)```', text)
        self.assertGreaterEqual(len(blocks), 4)
        for args, shown in blocks:
            done = cli(*args.split())
            output = (done.stdout + done.stderr).splitlines()
            for row in shown.splitlines():
                if row != '...':
                    self.assertIn(row, output, args)


if __name__ == '__main__':
    unittest.main()
