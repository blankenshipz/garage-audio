"""Target curves for the PEQ fit. All curves are SYNTHETIC; standard library only."""
import copy
import math
from pathlib import Path
import statistics
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from acoustic_fixtures import GRID, room
from garage_audio import target_curve

TARGET = {'low_hz': 40.0, 'high_hz': 640.0, 'tilt_db': -6.0}  # Four octaves.


def in_band(points, target=TARGET):
    return [p['db'] for p in points if target['low_hz'] <= p['frequency_hz'] <= target['high_hz']]


class Validate(unittest.TestCase):
    def test_accepts_the_bounds_and_returns_new_floats(self):
        for target in ({'low_hz': 20, 'high_hz': 20000, 'tilt_db': -12},
                       {'low_hz': 40, 'high_hz': 41.5, 'tilt_db': 12}):
            result = target_curve.validate(target)
            self.assertEqual(result, target)
            self.assertIsNot(result, target)
            self.assertTrue(all(type(value) is float for value in result.values()))

    def test_refuses_the_wrong_shape(self):
        missing = {key: value for key, value in TARGET.items() if key != 'tilt_db'}
        for target in (None, [], 'flat', list(TARGET.items()), {}, missing, {**TARGET, 'extra': 1},
                       {**missing, 'tilt': -6}):
            with self.subTest(target=target), self.assertRaises(ValueError):
                target_curve.validate(target)

    def test_refuses_values_that_are_not_finite_numbers(self):
        for key in TARGET:
            for value in (True, False, None, '100', [100], math.nan, math.inf, -math.inf, 10**400):
                with self.subTest(key=key, value=str(value)[:8]), self.assertRaises(ValueError):
                    target_curve.validate({**TARGET, key: value})

    def test_refuses_values_out_of_bounds(self):
        for change in ({'low_hz': 19.99}, {'high_hz': 20000.1}, {'low_hz': 640}, {'low_hz': 700},
                       {'tilt_db': -12.01}, {'tilt_db': 12.01}):
            with self.subTest(change), self.assertRaises(ValueError):
                target_curve.validate({**TARGET, **change})


class Level(unittest.TestCase):
    def test_tilt_is_the_total_change_across_the_band(self):
        self.assertEqual(target_curve.level_db(TARGET, 40), 0)
        self.assertEqual(target_curve.level_db(TARGET, 640), -6)
        self.assertAlmostEqual(target_curve.level_db(TARGET, 160), -3, places=12)  # The log midpoint.
        self.assertAlmostEqual(target_curve.level_db(TARGET, 80), -1.5, places=12)

    def test_clamped_outside_the_band(self):
        self.assertEqual(target_curve.level_db(TARGET, 20), 0)
        self.assertEqual(target_curve.level_db(TARGET, 20000), -6)

    def test_flat_is_zero_everywhere(self):
        for hz in (20, 160, 20000):
            self.assertEqual(target_curve.level_db(target_curve.FLAT, hz), 0)


class Band(unittest.TestCase):
    def test_intersection_with_the_analysed_range(self):
        self.assertEqual(target_curve.band(TARGET, 20, 1000), (40, 640))
        self.assertEqual(target_curve.band(TARGET, 50, 300), (50, 300))
        self.assertEqual(target_curve.band(target_curve.FLAT, 20, 300), (20, 300))
        self.assertEqual(target_curve.band(TARGET, 20, 80), (40, 80))  # Exactly one octave.

    def test_under_one_octave_raises(self):
        for lo, hi in ((20, 79), (400, 1000), (700, 2000), (20, 30)):
            with self.subTest(lo=lo, hi=hi), self.assertRaises(ValueError):
                target_curve.band(TARGET, lo, hi)
        with self.assertRaises(ValueError):
            target_curve.band({**TARGET, 'high_hz': 79.0}, 20, 1000)


class Residual(unittest.TestCase):
    def test_curve_equal_to_the_target_is_flat(self):
        for offset in (0, 71.3):
            points = [{'frequency_hz': hz, 'db': target_curve.level_db(TARGET, hz)+offset} for hz in GRID]
            for point in target_curve.residual(points, TARGET):
                self.assertAlmostEqual(point['db'], 0, delta=1e-9)
                self.assertEqual(set(point), {'frequency_hz', 'db'})

    def test_recentred_on_the_band_only(self):
        # A large error outside the band must not move the level inside it.
        points = [{'frequency_hz': hz, 'db': target_curve.level_db(TARGET, hz)+(30 if hz < 40 or hz > 640 else 5)}
                  for hz in GRID]
        result = target_curve.residual(points, TARGET)
        self.assertEqual(len(result), len(points))
        for point in result:
            outside = point['frequency_hz'] < 40 or point['frequency_hz'] > 640
            self.assertAlmostEqual(point['db'], 25 if outside else 0, delta=1e-9)

    def test_range_moves_with_the_level_and_input_is_not_changed(self):
        points = room([(60, 6, .2)], nulls=[(200, -9, .1)])['channels']['left']['points']
        before = copy.deepcopy(points)
        result = target_curve.residual(points, TARGET)
        self.assertEqual(points, before)
        self.assertAlmostEqual(statistics.median(in_band(result)), 0, delta=1e-9)
        self.assertGreater(max(p['spread_db'] for p in points), .1)
        for old, new in zip(points, result):
            self.assertEqual(new['frequency_hz'], old['frequency_hz'])
            self.assertEqual(new['spread_db'], old['spread_db'])
            self.assertAlmostEqual(new['maximum_db']-new['minimum_db'], new['spread_db'], delta=1e-9)
            for key in ('minimum_db', 'maximum_db'):
                self.assertAlmostEqual(new[key]-new['db'], old[key]-old['db'], delta=1e-9)

    def test_no_point_in_the_band_raises(self):
        with self.assertRaises(ValueError):
            target_curve.residual([{'frequency_hz': 30, 'db': 0}], TARGET)

    def test_flat_returns_unchanged_copies(self):
        curve = room([(60, 6, .2)])['channels']['left']
        result = target_curve.residual(curve['points'], target_curve.FLAT)
        self.assertEqual(result, curve['points'])
        self.assertIsNot(result[0], curve['points'][0])
        self.assertEqual(target_curve.residual_curve(curve, target_curve.FLAT), curve)

    def test_whole_curve_shares_one_offset(self):
        curve = room([(60, 6, .2), (150, 5, .3)], tilt_db_per_octave=-1)['channels']['left']
        before = copy.deepcopy(curve)
        result = target_curve.residual_curve(curve, TARGET)
        self.assertEqual(curve, before)
        self.assertEqual(result['points'], target_curve.residual(curve['points'], TARGET))
        self.assertEqual(set(result), set(curve))
        offset = target_curve.centre_db(curve['points'], TARGET)
        self.assertEqual(len(result['position_curves']), 3)
        for old, new in zip(curve['position_curves'], result['position_curves']):
            self.assertEqual((new['file_id'], new['position']), (old['file_id'], old['position']))
            for key in ('points', 'import_points'):
                self.assertEqual(len(new[key]), len(old[key]))
                for was, now in zip(old[key], new[key]):
                    self.assertAlmostEqual(
                        was['db']-now['db'], target_curve.level_db(TARGET, was['frequency_hz'])+offset, delta=1e-9)


class Fixture(unittest.TestCase):
    def test_deterministic_with_small_variation(self):
        shape = {'modes': [(60, 6, .2)], 'nulls': [(200, -9, .1)], 'rolloff_hz': 35}
        first = room(**shape)
        self.assertEqual(first, room(**shape))
        self.assertNotEqual(first, room(**shape, seed=2))
        spread = max(p['spread_db'] for p in first['channels']['left']['points'])
        self.assertTrue(0 < spread < 3, spread)

    def test_one_position_and_the_sub_channel(self):
        curve = room([(60, 6, .2)], positions=1, channel='sub')['channels']['sub']
        self.assertEqual(len(curve['position_curves']), 1)
        self.assertTrue(all(p['spread_db'] == 0 for p in curve['points']))
        self.assertAlmostEqual(curve['points'][-1]['frequency_hz'], 300)
        peak = max(curve['points'], key=lambda p: p['db'])
        self.assertLess(abs(math.log2(peak['frequency_hz']/60)), 1/12)

    def test_tilted_room_matches_the_tilted_target(self):
        target = target_curve.validate({'low_hz': 20, 'high_hz': 1000, 'tilt_db': -6})
        points = room(tilt_db_per_octave=-6/math.log2(50))['channels']['left']['points']
        for point in target_curve.residual(points, target):
            self.assertAlmostEqual(point['db'], 0, delta=1e-9)


if __name__ == '__main__':
    unittest.main()
