"""Multi-sub delay, polarity and trim optimizer: model, search, safety limits, YAML and CLI. Synthetic, stdlib only."""
import ast
import cmath
import dataclasses
import functools
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import multi_sub_optimizer_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml  # noqa: E402

DOC = ROOT / 'docs' / 'multi-sub-optimizer-engine.md'
SAFE = ('dual_opposing_midwall_two_seat', 'dual_diagonal_corner_three_seat', 'quad_welti_four_corner_workshop',
        'asymmetric_front_rear_ported_subs')
UNSAFE = ('unsafe_negative_sub_delay', 'unsafe_positive_sub_boost')
SUBS = [('a', 0.4, 0.5, 0.3), ('b', 5.5, 4.4, 0.4), ('c', 0.3, 4.6, 0.3), ('d', 5.6, 0.4, 0.5)]
SEATS = [('bench', 4.6, 1.3, 1.4), ('lift', 3.1, 2.7, 1.5), ('stool', 1.4, 3.9, 1.1), ('chest', 5.1, 4.1, 1.3),
         ('door', 0.9, 1.2, 1.6), ('sofa', 2.3, 1.7, 1.0)]


def request(subs=2, seats=3, **changes):
    """A request; ``seats`` is how many of SEATS, or a list of its own."""
    return {'length_m': 6.0, 'width_m': 5.0, 'height_m': 2.6, 'subwoofers': SUBS[:subs],
            'seats': SEATS[:seats] if isinstance(seats, int) else seats, **changes}


@functools.lru_cache(maxsize=None)
def report(name):
    return engine.optimize(name)


@functools.lru_cache(maxsize=None)
def cli(*arguments):
    return subprocess.run([sys.executable, '-m', 'garage_audio.multi_sub_optimizer_engine', *arguments],
                          cwd=ROOT, capture_output=True, text=True, timeout=60)


def brute_force(value, sub, seat, freq):
    """H written out again from its definition, without any code of the module."""
    size = value['length_m'], value['width_m'], value['height_m']
    speed = 331.3 * math.sqrt(1 + value.get('temperature_c', 20.0) / 273.15)
    zeta, total = value.get('modal_damping_ratio', 0.055), 0j
    for nx in range(5):
        for ny in range(5):
            for nz in range(5):
                if nx == ny == nz == 0:
                    continue
                mode = speed / 2 * math.sqrt((nx / size[0]) ** 2 + (ny / size[1]) ** 2 + (nz / size[2]) ** 2)
                shape = 1.0
                for order, length, at, to in zip((nx, ny, nz), size, sub[1:], seat[1:]):
                    shape *= math.cos(order * math.pi * at / length) * math.cos(order * math.pi * to / length)
                total += shape / complex(mode ** 2 - freq ** 2, 2 * zeta * mode * freq)
    return total * cmath.exp(-2j * math.pi * freq * math.dist(sub[1:], seat[1:]) / speed)


class Model(unittest.TestCase):
    def close(self, found, expected):
        self.assertLessEqual(abs(found - expected), 1e-9 * max(abs(expected), 1e-6))

    def check_sum(self, count, **changes):
        value, freqs = request(count, 2, **changes), [20.0, 33.0, 57.0, 80.0]
        found = engine.transfer_functions(engine.parse_request(value), freqs)
        self.assertEqual((len(found), len(found[0]), len(found[0][0])), (count, 2, 4))
        for s, sub in enumerate(value['subwoofers']):
            for r, seat in enumerate(value['seats']):
                for i, freq in enumerate(freqs):
                    self.close(found[s][r][i], brute_force(value, sub, seat, freq))

    def test_two_subs_match_brute_force(self):
        self.check_sum(2)

    def test_three_subs_match_brute_force(self):
        self.check_sum(3)

    def test_four_subs_match_brute_force(self):
        self.check_sum(4)

    def test_other_temperature_and_damping_match_brute_force(self):
        self.check_sum(2, temperature_c=-5.0, modal_damping_ratio=0.1)

    def test_speed_of_sound(self):
        self.assertAlmostEqual(engine.speed_of_sound(0.0), 331.3)
        self.assertAlmostEqual(engine.speed_of_sound(20.0), 343.21, places=1)

    def test_there_are_124_modes_without_the_constant_one(self):
        modes = dict(engine.room_modes((6.0, 5.0, 2.6), 343.0))
        self.assertEqual(len(modes), 124)
        self.assertNotIn((0, 0, 0), modes)
        self.assertEqual(max(map(max, modes)), 4)

    def test_axial_and_tangential_mode_frequencies(self):
        modes = dict(engine.room_modes((6.0, 5.0, 2.6), 343.0))
        self.assertAlmostEqual(modes[1, 0, 0], 343 / 12)
        self.assertAlmostEqual(modes[0, 2, 0], 343 / 5)
        self.assertAlmostEqual(modes[1, 1, 0], math.hypot(343 / 12, 343 / 10))

    def test_mode_shape_by_hand(self):
        size = (6.0, 5.0, 2.6)
        self.assertAlmostEqual(engine.mode_shape((1, 0, 0), size, (3.0, 1.0, 1.0)), 0.0)
        self.assertAlmostEqual(engine.mode_shape((2, 0, 0), size, (3.0, 1.0, 1.0)), -1.0)
        self.assertAlmostEqual(engine.mode_shape((1, 1, 0), size, (2.0, 1.25, 1.0)), 0.5 * math.sqrt(0.5))

    def test_reciprocity(self):
        forward = engine.transfer_functions(engine.parse_request(request(2, 2)), [41.0])
        back = engine.transfer_functions(engine.parse_request(request(
            subwoofers=SEATS[:2], seats=SUBS[:2])), [41.0])
        for s in range(2):
            for r in range(2):
                self.close(forward[s][r][0], back[r][s][0])

    def test_mirrored_subs_are_equal_on_the_centre_line(self):
        found = engine.transfer_functions(engine.parse_request(request(
            subwoofers=[('l', 1.0, 0.5, 0.3), ('r', 1.0, 4.5, 0.3)], seats=[('mid', 4.0, 2.5, 1.2)])), [30.0, 34.3, 70.0])
        for left, right in zip(found[0][0], found[1][0]):
            self.close(left, right)

    def test_opposing_midwall_subs_do_not_drive_the_first_modes(self):
        size, subs = (6.0, 5.0, 2.6), ((3.0, 0.3, 0.3), (3.0, 4.7, 0.3))
        for mode in ((1, 0, 0), (0, 1, 0), (1, 1, 0), (3, 0, 0)):
            self.assertAlmostEqual(sum(engine.mode_shape(mode, size, sub) for sub in subs), 0.0)

    def test_four_corners_do_not_drive_odd_modes(self):
        size = (6.0, 5.0, 2.6)
        subs = [(x, y, 0.3) for x in (0.3, 5.7) for y in (0.3, 4.7)]
        for mode in ((1, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)):
            self.assertAlmostEqual(sum(engine.mode_shape(mode, size, sub) for sub in subs), 0.0)
        self.assertGreater(abs(sum(engine.mode_shape((2, 0, 0), size, sub) for sub in subs)), 3.0)

    def test_pressure_is_the_sum_of_the_contributions(self):
        freqs = [25.0, 48.0, 79.0]
        transfer = engine.transfer_functions(engine.parse_request(request(4, 3)), freqs)
        settings = [engine.Settings(), engine.Settings(3.7, -1, -2.5), engine.Settings(20.0, 1, -12.0),
                    engine.Settings(0.1, -1, 0.0)]
        found = engine.seat_pressures(transfer, settings, freqs)
        for r in range(3):
            for i, freq in enumerate(freqs):
                self.close(found[r][i], sum(
                    transfer[s][r][i] * item.polarity * 10 ** (item.trim_db / 20)
                    * cmath.exp(-2j * math.pi * freq * item.delay_ms / 1000) for s, item in enumerate(settings)))

    def test_opposite_polarity_of_equal_subs_cancels(self):
        transfer = [[[1 + 2j]], [[1 + 2j]]]
        found = engine.seat_pressures(transfer, [engine.Settings(), engine.Settings(0.0, -1)], [50.0])
        self.assertEqual(found[0][0], 0)
        self.assertEqual(engine.level_db(found[0][0]), -300.0)

    def test_half_a_period_of_delay_inverts(self):
        self.close(engine.drive(engine.Settings(10.0), 50.0), -1)

    def test_common_delay_changes_no_level(self):
        freqs = [30.0, 60.0]
        transfer = engine.transfer_functions(engine.parse_request(request()), freqs)
        one = engine.seat_pressures(transfer, [engine.Settings(0.0), engine.Settings(4.0)], freqs)
        two = engine.seat_pressures(transfer, [engine.Settings(5.0), engine.Settings(9.0)], freqs)
        for a, b in zip(one[0], two[0]):
            self.close(abs(a), abs(b))

    def test_grid(self):
        self.assertEqual(engine.frequency_grid(engine.parse_request(request())), [float(f) for f in range(20, 81)])
        self.assertEqual(engine.frequency_grid(engine.parse_request(request(grid_step_hz=2)))[:3], [20.0, 22.0, 24.0])

    def test_metrics_by_hand(self):
        found = engine.compute_metrics([[0.0, 4.0], [2.0, 10.0]])
        self.assertAlmostEqual(found['mean_seat_std_db'], 2.0)      # 1 and 3
        self.assertAlmostEqual(found['avg_band_std_db'], 3.0)       # 2 and 4
        self.assertAlmostEqual(found['objective_db'], 5.0)
        self.assertAlmostEqual(found['mean_level_db'], 4.0)

    def test_search_cost_is_the_reported_objective(self):
        checked = engine.parse_request(request(3, 4))
        freqs = [float(freq) for freq in range(25, 81)]
        transfer = engine.transfer_functions(checked, freqs)
        state = ((0, 1, -4), (37, -1, 0), (-15, 1, -11))
        levels = [[engine.level_db(value) for value in row]
                  for row in engine.seat_pressures(transfer, engine._to_settings(state), freqs)]
        self.assertAlmostEqual(engine._Search(transfer, freqs).state_cost(state),
                               engine.compute_metrics(levels)['objective_db'], places=8)


class Optimizer(unittest.TestCase):
    def check_settings(self, found):
        delays = [item['delay_ms'] for item in found['subwoofers']]
        self.assertEqual(min(delays), 0.0)
        self.assertTrue(all(0.0 <= delay <= 20.0 for delay in delays))
        self.assertTrue(all(-12.0 <= item['trim_db'] <= 0.0 for item in found['subwoofers']))
        self.assertTrue(all(item['polarity'] in (1, -1) for item in found['subwoofers']))
        self.assertEqual(found['subwoofers'][0]['polarity'], 1)
        self.assertTrue(all(item['gain_db'] <= 0.0 for item in found['peaking_trims']))
        self.assertLessEqual(found['metrics']['optimized_objective_db'], found['metrics']['baseline_objective_db'])

    def test_presets_stay_inside_the_limits(self):
        for name in SAFE:
            with self.subTest(name):
                self.check_settings(report(name))

    def test_every_size_stays_inside_the_limits(self):
        for subs, seats in ((2, 1), (3, 2), (3, 6), (4, 5)):
            with self.subTest(subs=subs, seats=seats):
                self.check_settings(engine.optimize(request(subs, seats)))

    def test_the_longest_band_stays_inside_the_limits(self):
        self.check_settings(engine.optimize(request(4, 6, crossover_hz=200.0)))

    def test_same_request_gives_the_same_report(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertEqual(engine.optimize(name), report(name))

    def test_presets_improve_the_seat_variance(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertGreaterEqual(report(name)['metrics']['variance_improvement_db'], 0.5)
                self.assertTrue(report(name)['flags']['MULTI_SUB_VARIANCE_IMPROVED'])

    def test_presets_improve_the_band_spread(self):
        for name in SAFE:
            with self.subTest(name):
                found = report(name)['metrics']
                self.assertLess(found['optimized_mean_std_db'], found['baseline_mean_std_db'])

    def test_improvement_is_the_difference(self):
        for name in SAFE:
            found = report(name)['metrics']
            self.assertAlmostEqual(found['variance_improvement_db'], found['baseline_seat_variance_db']
                                   - found['optimized_seat_variance_db'], delta=2e-4)
            self.assertAlmostEqual(found['optimized_objective_db'], found['optimized_seat_variance_db']
                                   + found['optimized_mean_std_db'], delta=2e-4)

    def test_metrics_follow_from_the_definition(self):
        value, found = engine.preset_request(SAFE[0]), report(SAFE[0])
        freqs, columns = range(25, 81), []
        for freq in freqs:
            columns.append([20 * math.log10(abs(sum(
                brute_force(value, sub, seat, freq) * item['polarity'] * 10 ** (item['trim_db'] / 20)
                * cmath.exp(-2j * math.pi * freq * item['delay_ms'] / 1000)
                for sub, item in zip(value['subwoofers'], found['subwoofers'])))) for seat in value['seats']])
        self.assertAlmostEqual(statistics.fmean(map(statistics.pstdev, columns)),
                               found['metrics']['optimized_seat_variance_db'], places=3)
        self.assertAlmostEqual(statistics.fmean(map(statistics.pstdev, zip(*columns))),
                               found['metrics']['optimized_mean_std_db'], places=3)

    def test_no_single_fine_step_is_better(self):
        checked = engine.parse_request(SAFE[0])
        freqs = [float(freq) for freq in range(25, 81)]
        transfer = engine.transfer_functions(checked, freqs)
        best = [engine.Settings(item['delay_ms'], item['polarity'], item['trim_db'])
                for item in report(SAFE[0])['subwoofers']]
        lowest = engine._measure(transfer, best, freqs)[1]['objective_db']
        for index, item in enumerate(best):
            for other in (dataclasses.replace(item, polarity=-item.polarity),
                          dataclasses.replace(item, delay_ms=item.delay_ms + 0.1),
                          dataclasses.replace(item, trim_db=item.trim_db - 0.25)):
                changed = [*best[:index], other, *best[index + 1:]]
                self.assertGreaterEqual(engine._measure(transfer, changed, freqs)[1]['objective_db'], lowest - 1e-3)

    def test_one_seat_has_no_variance(self):
        found = engine.optimize(request(2, 1))
        self.assertEqual(found['metrics']['baseline_seat_variance_db'], 0.0)
        self.assertFalse(found['flags']['MULTI_SUB_VARIANCE_IMPROVED'])

    def test_shift_makes_the_smallest_delay_zero(self):
        found = engine._to_settings(((0, 1, -4), (-37, -1, -8), (120, 1, -5)))
        self.assertEqual([item.delay_ms for item in found], [3.7, 0.0, 15.7])
        self.assertEqual([item.trim_db for item in found], [0.0, -1.0, -0.25])

    def test_delay_moves_keep_the_spread_within_20_ms(self):
        for move in (*engine._COARSE[:1], *engine._MIDDLE[:1], *engine._FINE[:1]):
            for delay, _, _ in move((95, 1, 0), (-100, 100), False):
                self.assertTrue(-100 <= delay <= 100)

    def test_first_sub_is_the_reference(self):
        self.assertEqual(engine._COARSE[0]((0, 1, 0), (-200, 200), True), [])

    def test_trim_moves_never_boost(self):
        for item in ((0, 1, 0), (0, 1, -48), (0, 1, -1)):
            for move in (engine._COARSE[1], engine._MIDDLE[1], engine._FINE[1]):
                self.assertTrue(all(-48 <= trim <= 0 for _, _, trim in move(item, None, False)))

    def test_flags_follow_the_settings(self):
        for name in SAFE:
            found = report(name)
            subs, flags = found['subwoofers'], found['flags']
            self.assertEqual(flags['POLARITY_INVERSION_BENEFICIAL'], any(item['polarity'] == -1 for item in subs))
            self.assertEqual(flags['ASYMMETRIC_DELAY_APPLIED'], any(item['delay_ms'] > 0 for item in subs))
            self.assertEqual(flags['PER_SUB_CUT_TRIM_APPLIED'], any(item['trim_db'] < 0 for item in subs))
            self.assertIs(flags['ALL_DELAYS_NON_NEGATIVE_VERIFIED'], True)
            self.assertIs(flags['CUT_ONLY_NO_NULL_BOOST_VERIFIED'], True)
            self.assertEqual(len(flags), 6)

    def test_report_says_that_nothing_was_applied(self):
        self.assertIs(report(SAFE[0])['applied'], False)
        self.assertIs(report(SAFE[0])['live_sound_changed'], False)


class PeakingTrims(unittest.TestCase):
    FREQS = [float(freq) for freq in range(25, 81)]

    def bump(self, height, centre=50.0):
        return [height * math.exp(-((freq - centre) / 4) ** 2) for freq in self.FREQS]

    def test_shared_peak_is_cut(self):
        trims, after = engine.design_peaking_trims([self.bump(6.0), self.bump(5.0)], self.FREQS)
        self.assertEqual(trims[0].freq_hz, 50.0)
        self.assertLess(trims[0].gain_db, 0.0)
        self.assertLess(max(after[0]), 3.0)

    def test_peak_of_one_seat_is_left_alone(self):
        self.assertEqual(engine.design_peaking_trims([self.bump(12.0), self.bump(0.0)], self.FREQS)[0], ())

    def test_null_is_never_boosted(self):
        self.assertEqual(engine.design_peaking_trims([self.bump(-20.0), self.bump(-18.0)], self.FREQS)[0], ())

    def test_cuts_are_limited_in_depth_count_and_spacing(self):
        rows = [[a + b + c for a, b, c in zip(self.bump(20.0, 32.0), self.bump(20.0, 50.0), self.bump(18.0, 70.0))]] * 2
        trims = engine.design_peaking_trims(rows, self.FREQS)[0]
        self.assertTrue(1 <= len(trims) <= 3)
        self.assertTrue(all(-6.0 <= trim.gain_db <= 0.0 for trim in trims))
        freqs = sorted(trim.freq_hz for trim in trims)
        self.assertTrue(all(b / a >= 2 ** (1 / 3) for a, b in zip(freqs, freqs[1:])))

    def test_cuts_do_not_change_the_seat_variance(self):
        rows = [self.bump(8.0), [value + 2 for value in self.bump(6.0)]]
        after = engine.design_peaking_trims(rows, self.FREQS)[1]
        self.assertAlmostEqual(engine.compute_metrics(after)['mean_seat_std_db'],
                               engine.compute_metrics(rows)['mean_seat_std_db'])

    def test_presets_have_a_smoother_band_with_the_cuts(self):
        for name in SAFE:
            found = report(name)['metrics']
            self.assertLessEqual(found['optimized_mean_std_with_peaking_db'], found['optimized_mean_std_db'])


class Refusals(unittest.TestCase):
    def refuse(self, value, text, error=engine.UnsafeRequestError):
        with self.assertRaises(error) as caught:
            engine.optimize(value)
        self.assertIn(text, str(caught.exception))
        return caught.exception

    def malformed(self, value, text):
        self.assertEqual(self.refuse(value, text, engine.MultiSubOptimizerError).code, 'invalid_input')

    def test_one_sub(self):
        self.assertEqual(self.refuse(request(1), 'subwoofers').code, 'unsafe_request')

    def test_five_subs(self):
        self.refuse(request(subwoofers=[*SUBS, ('e', 3.0, 0.4, 0.3)]), 'subwoofers')

    def test_no_seat(self):
        self.refuse(request(seats=0), 'seats')

    def test_seven_seats(self):
        self.refuse(request(seats=[*SEATS, ('extra', 3.0, 3.0, 1.0)]), 'seats')

    def test_negative_delay(self):
        self.refuse(request(allow_negative_delay=True), 'allow_negative_delay')

    def test_positive_boost(self):
        self.refuse(request(allow_positive_sub_boost=True), 'allow_positive_sub_boost')

    def test_null_boost(self):
        self.refuse(request(allow_boost_nulls=True), 'allow_boost_nulls')

    def test_false_flags_are_accepted_and_others_are_malformed(self):
        engine.parse_request(request(allow_negative_delay=False, allow_boost_nulls=False))
        for value in (1, 'yes', None):
            self.malformed(request(allow_negative_delay=value), 'allow_negative_delay')

    def test_places_outside_the_room(self):
        for point in ((0.04, 1.0, 1.0), (5.96, 1.0, 1.0), (1.0, 4.96, 1.0), (1.0, 1.0, 2.56), (-1.0, 1.0, 1.0)):
            with self.subTest(point):
                self.refuse(request(subwoofers=[SUBS[0], ('x', *point)]), 'subwoofers[1]')
                self.refuse(request(seats=[('x', *point)]), 'seats[0]')

    def test_places_on_the_margin_are_accepted(self):
        engine.parse_request(request(subwoofers=[('x', 0.05, 0.05, 0.05), ('y', 5.95, 4.95, 2.55)]))

    def test_numbers_that_are_not_finite(self):
        for number in (math.nan, math.inf, -math.inf, 10 ** 400, True, '1', None):
            with self.subTest(number=str(number)[:9]):
                self.refuse(request(subwoofers=[SUBS[0], ('x', number, 1.0, 1.0)]), 'finite')

    def test_limiter(self):
        for value in (0.0, -0.05, -12.1, math.nan):
            self.refuse(request(limiter_db=value), 'limiter_db')
        for value in (-12.0, -0.1):
            self.assertEqual(engine.parse_request(request(limiter_db=value)).limiter_db, value)

    def test_crossover(self):
        for value in (39.9, 200.1, math.inf):
            self.refuse(request(crossover_hz=value), 'crossover_hz')
        for value in (40.0, 200.0):
            self.assertEqual(engine.parse_request(request(crossover_hz=value)).crossover_hz, value)

    def test_room_temperature_and_damping(self):
        for field, values in {'length_m': (2.4, 25.1), 'width_m': (2.4, 20.1), 'height_m': (1.9, 8.1),
                              'temperature_c': (-10.1, 45.1), 'modal_damping_ratio': (0.019, 0.151)}.items():
            for value in values:
                with self.subTest(field, value=value):
                    self.refuse(request(**{field: value}), field)

    def test_ported_without_tuning(self):
        self.refuse(request(enclosure_type='ported'), 'fb_hz')

    def test_ported_highpass_below_the_floor(self):
        self.refuse(request(enclosure_type='ported', fb_hz=40.0, sub_hpf_hz=29.9), 'sub_hpf_hz')
        self.refuse(request(enclosure_type='ported', fb_hz=20.0, sub_hpf_hz=17.9), 'sub_hpf_hz')

    def test_ported_highpass_on_the_floor(self):
        self.assertEqual(engine.parse_request(
            request(enclosure_type='ported', fb_hz=40.0, sub_hpf_hz=30.0)).sub_hpf_hz, 30.0)

    def test_highpass_defaults(self):
        self.assertEqual(engine.parse_request(request()).sub_hpf_hz, 20.0)
        for tuning, floor in ((20.0, 18.0), (24.0, 18.0), (28.0, 21.0), (40.0, 30.0)):
            self.assertEqual(engine.parse_request(request(enclosure_type='ported', fb_hz=tuning)).sub_hpf_hz, floor)

    def test_band_too_narrow(self):
        self.refuse(request(crossover_hz=45.0, sub_hpf_hz=40.0), 'crossover_hz')

    def test_band_starts_at_the_highpass_or_25_hz(self):
        self.assertEqual(engine.parse_request(request()).band_hz, (25.0, 80.0))
        self.assertEqual(engine.parse_request(request(sub_hpf_hz=30.0)).band_hz, (30.0, 80.0))

    def test_malformed_requests(self):
        for value in (None, 3, [], [1]):
            self.malformed(value, 'request')
        self.malformed({}, 'needs')
        self.malformed(request(gain_db=3), 'unknown')
        self.malformed(request(name='a\nb'), 'name')
        self.malformed(request(enclosure_type='horn'), 'enclosure_type')
        self.malformed(request(fb_hz=30.0), 'fb_hz')
        self.malformed(request(grid_step_hz=1.5), 'grid_step_hz')

    def test_malformed_places(self):
        self.malformed(request(subwoofers='ab'), 'subwoofers')
        self.malformed(request(subwoofers=[SUBS[0], ('x', 1.0, 1.0)]), 'subwoofers[1]')
        self.malformed(request(subwoofers=[SUBS[0], {'name': 'x', 'x_m': 1.0}]), 'subwoofers[1]')
        self.malformed(request(subwoofers=[SUBS[0], ('', 1.0, 1.0, 1.0)]), 'name')
        self.malformed(request(subwoofers=[SUBS[0], SUBS[0]]), 'unique')

    def test_places_as_objects_equal_places_as_lists(self):
        objects = [dict(zip(('name', 'x_m', 'y_m', 'z_m'), sub)) for sub in SUBS[:2]]
        self.assertEqual(engine.parse_request(request(subwoofers=objects)), engine.parse_request(request()))

    def test_unsafe_presets(self):
        for name in UNSAFE:
            self.refuse(name, 'refused')

    def test_unknown_preset(self):
        self.assertEqual(self.refuse('nothing', 'preset', engine.MultiSubOptimizerError).code, 'unknown_preset')


class Yaml(unittest.TestCase):
    def config(self, name):
        return parse_emitted_yaml(report(name)['yaml'])

    def test_presets_pass_the_linter_without_a_finding(self):
        for name in SAFE:
            with self.subTest(name):
                value = engine.preset_request(name)
                options = {}
                if value.get('enclosure_type') == 'ported':
                    options = {'ported_sub_channels': [0, 1], 'port_tuning_hz': value['fb_hz']}
                found = lint_dsp_config(self.config(name), **options)
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
                self.assertEqual(report(name)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config = self.config(name)
            steps = config['pipeline'][1:]
            self.assertEqual([step['channels'] for step in steps], [[i] for i in range(len(report(name)['subwoofers']))])
            for step in steps:
                kinds = [config['filters'][item]['type'] for item in step['names']]
                self.assertEqual(kinds[-1], 'Limiter')
                self.assertEqual(kinds.count('Limiter'), 1)

    def test_limiter_level(self):
        self.assertEqual(self.config(SAFE[3])['filters']['sub_limiter']['parameters']['clip_limit'], -3.0)
        self.assertEqual(self.config(SAFE[0])['filters']['sub_limiter']['parameters']['clip_limit'], -1.0)

    def test_channels_carry_the_optimized_settings(self):
        for name in SAFE:
            filters = self.config(name)['filters']
            for index, item in enumerate(report(name)['subwoofers'], 1):
                gain, delay = (filters[f'sub_{index}_{key}']['parameters'] for key in ('gain', 'delay'))
                self.assertEqual(gain['gain'], item['trim_db'])
                self.assertIs(gain['inverted'], item['polarity'] == -1)
                self.assertEqual((delay['delay'], delay['unit']), (item['delay_ms'], 'ms'))

    def test_no_gain_is_positive(self):
        for name in SAFE:
            config = self.config(name)
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)
            for row in config['mixers']['stereo_to_subs']['mapping']:
                self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), 1.0)

    def test_every_output_has_the_highpass_first(self):
        for name in SAFE:
            config = self.config(name)
            for step in config['pipeline'][1:]:
                first = config['filters'][step['names'][0]]['parameters']
                self.assertEqual(first['type'], 'ButterworthHighpass')
                self.assertEqual(first['freq'], report(name)['request']['sub_hpf_hz'])

    def test_ported_highpass_floor(self):
        freq = self.config(SAFE[3])['filters']['sub_subsonic']['parameters']['freq']
        self.assertGreaterEqual(freq, max(18.0, 0.75 * 28.0))

    def test_devices_are_placeholders(self):
        devices = self.config(SAFE[2])['devices']
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')
        self.assertEqual(devices['playback']['channels'], 4)

    def test_unsafe_settings_are_never_emitted(self):
        neutral = engine.Settings()
        for item in (engine.Settings(-0.1), engine.Settings(20.1), engine.Settings(0.0, 1, 0.1),
                     engine.Settings(0.0, 1, -12.1), engine.Settings(math.nan)):
            with self.subTest(item), self.assertRaises(engine.UnsafeRequestError):
                engine.build_camilladsp_config(request(), [neutral, item])
        with self.assertRaises(engine.UnsafeRequestError):
            engine.build_camilladsp_config(request(), [neutral] * 2, [engine.Peaking(40.0, 2.0, 1.0)])
        with self.assertRaises(engine.MultiSubOptimizerError):
            engine.build_camilladsp_config(request(), [neutral, engine.Settings(0.0, 0)])
        with self.assertRaises(engine.MultiSubOptimizerError):
            engine.build_camilladsp_config(request(), [neutral])

    def test_extreme_settings_pass_the_linter(self):
        for changes in ({'crossover_hz': 40.0, 'sub_hpf_hz': 30.0}, {'crossover_hz': 200.0, 'sub_hpf_hz': 10.0},
                        {'crossover_hz': 70.0, 'enclosure_type': 'ported', 'fb_hz': 80.0}):
            with self.subTest(changes):
                _, lint = engine.emit_camilladsp_yaml(request(**changes), [engine.Settings(20.0, -1, -12.0)] * 2)
                self.assertEqual(lint['violations'] + lint['warnings'], [])


class CommandLine(unittest.TestCase):
    def test_json(self):
        found = cli('--preset', SAFE[1], '--json')
        self.assertEqual((found.returncode, found.stderr), (0, ''))
        self.assertEqual(json.loads(found.stdout), json.loads(json.dumps(report(SAFE[1]))))

    def test_text(self):
        found = cli('--preset', SAFE[0])
        self.assertEqual(found.returncode, 0)
        self.assertIn('MULTI_SUB_VARIANCE_IMPROVED: yes', found.stdout)

    def test_yaml(self):
        for name in SAFE:
            found = cli('--preset', name, '--emit-yaml')
            self.assertEqual((found.returncode, found.stdout), (0, report(name)['yaml']))

    def test_list_presets(self):
        found = cli('--list-presets')
        self.assertEqual(found.returncode, 0)
        self.assertEqual([line.split()[0] for line in found.stdout.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_as_json(self):
        found = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for more in ((), ('--json',), ('--emit-yaml',)):
                found = cli('--preset', name, *more)
                self.assertEqual(found.returncode, 2)
                self.assertIn('error: ', found.stderr)
                self.assertNotIn('pipeline', found.stdout)
        self.assertEqual(json.loads(cli('--preset', UNSAFE[0], '--json').stdout)['error']['code'], 'unsafe_request')

    def test_usage_errors_exit_2(self):
        for arguments in ((), ('--preset', 'nothing'), ('--preset', SAFE[0], '--json', '--emit-yaml'),
                          ('--input', 'no/such/file.json')):
            found = cli(*arguments)
            self.assertEqual(found.returncode, 2)
            self.assertNotIn('Traceback', found.stderr)

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'request.json')
            for text, code in ((json.dumps(request()), 0), (json.dumps(request(1)), 2), ('{', 2), ('"x"', 2),
                               (json.dumps(request(limiter_db=0.0)), 2), (json.dumps(request(crossover_hz=30)), 2),
                               (json.dumps(request(enclosure_type='ported', fb_hz=40, sub_hpf_hz=20)), 2),
                               (json.dumps(request(temperature_c=math.nan)), 2)):
                with self.subTest(text[:40], code=code):
                    path.write_text(text, encoding='utf-8')
                    cli.cache_clear()
                    found = cli('--input', str(path), '--json')
                    self.assertEqual(found.returncode, code, found.stderr)
                    self.assertIs(json.loads(found.stdout)['ok'], code == 0)


class Repository(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        TESTS = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('multi_sub_optimizer_engine.py', TESTS)
        place = TESTS.index('group_delay_advisor.py')
        self.assertEqual(TESTS[place:place + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertTrue(all(name.name.split('.')[0] in sys.stdlib_module_names for name in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 1)

    def test_examples_in_the_guide_are_real(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 3)
        for code, command, output in found:
            with self.subTest(command):
                words = command.split()
                self.assertEqual(words[:3], ['python3', '-m', 'garage_audio.multi_sub_optimizer_engine'])
                result = cli(*words[3:])
                self.assertEqual((result.returncode, (result.stdout + result.stderr).strip()), (int(code), output))

    def test_guide_names_every_flag_and_preset(self):
        text = DOC.read_text(encoding='utf-8')
        for word in (*report(SAFE[0])['flags'], *engine.PRESETS):
            self.assertIn(word, text)


if __name__ == '__main__':
    unittest.main()
