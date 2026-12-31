"""Tests of the 3D modal subwoofer placement engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
import functools
import io
import json
import math
import re
import shlex
import statistics
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import sub_placement_modal_engine as sub
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.sub_placement_modal_engine'
DOC = ROOT / 'docs' / 'sub-placement-modal-engine.md'
CORNER = 'two_car_front_corner_high_output_trimmed'
QUARTER = 'two_car_quarter_wall_smooth_balanced'
CENTER = 'two_car_dead_center_null_disaster_warn'
PORTED = 'one_car_ported_30hz_mid_front_wall_guarded'
SAFE = (CORNER, QUARTER, CENTER, PORTED)
UNSAFE = ('unsafe_boost_modal_null', 'unsafe_sub_outside_room_bounds')
ROOM = (6.5, 6.0, 2.7)
BAD_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '5', None, 10 ** 400)


@functools.lru_cache(maxsize=None)
def _report(name):
    return sub.analyze(name)


def report_of(name):
    return copy.deepcopy(_report(name))


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = sub.main(list(args))
    return code, out.getvalue()


def gains(config):
    return [item['parameters']['gain'] for item in config['filters'].values() if 'gain' in item['parameters']]


class ModeTest(unittest.TestCase):
    def test_axial_length_mode(self):
        self.assertAlmostEqual(sub.mode_frequency_hz((1, 0, 0), ROOM), 343 / (2 * 6.5), places=12)

    def test_axial_width_mode(self):
        self.assertAlmostEqual(sub.mode_frequency_hz((0, 1, 0), ROOM), 343 / (2 * 6.0), places=12)

    def test_axial_height_mode(self):
        self.assertAlmostEqual(sub.mode_frequency_hz((0, 0, 1), ROOM), 343 / (2 * 2.7), places=12)

    def test_axial_modes_are_harmonic(self):
        for n in range(1, 7):
            self.assertAlmostEqual(sub.mode_frequency_hz((n, 0, 0), ROOM), n * 343 / 13, places=10)

    def test_oblique_mode_is_root_of_squares(self):
        parts = [sub.mode_frequency_hz(i, ROOM) for i in ((1, 0, 0), (0, 2, 0), (0, 0, 1))]
        self.assertAlmostEqual(sub.mode_frequency_hz((1, 2, 1), ROOM), math.hypot(*parts), places=10)

    def test_speed_of_sound_scales_the_modes(self):
        self.assertAlmostEqual(sub.mode_frequency_hz((1, 1, 0), ROOM, 686.0),
                               2 * sub.mode_frequency_hz((1, 1, 0), ROOM), places=10)

    def test_enumeration_excludes_the_pressure_mode(self):
        self.assertNotIn((0, 0, 0), [indexes for _, indexes in sub.enumerate_modes(ROOM, 200.0)])

    def test_enumeration_respects_the_highest_frequency(self):
        for limit in (60.0, 120.0, 200.0):
            self.assertLessEqual(max(sub.enumerate_modes(ROOM, limit))[0], limit)

    def test_enumeration_includes_a_mode_exactly_at_the_limit(self):
        limit = sub.mode_frequency_hz((3, 0, 0), ROOM)
        self.assertIn((3, 0, 0), [indexes for _, indexes in sub.enumerate_modes(ROOM, limit)])

    def test_indexes_stop_at_six(self):
        modes = sub.enumerate_modes((20.0, 20.0, 8.0), 200.0)
        self.assertEqual(max(max(indexes) for _, indexes in modes), 6)

    def test_enumeration_is_complete(self):
        count = sum(1 for x in range(7) for y in range(7) for z in range(7) if x + y + z
                    and 171.5 * math.sqrt((x / 6.5) ** 2 + (y / 6.0) ** 2 + (z / 2.7) ** 2) <= 120)
        self.assertEqual(len(sub.enumerate_modes(ROOM, 120.0)), count)

    def test_enumeration_is_sorted_and_unique(self):
        modes = sub.enumerate_modes(ROOM, 150.0)
        self.assertEqual(modes, sorted(set(modes)))

    def test_kinds(self):
        self.assertEqual([sub.mode_kind(i) for i in ((0, 2, 0), (1, 0, 3), (1, 1, 1))],
                         ['axial', 'tangential', 'oblique'])


class EigenfunctionTest(unittest.TestCase):
    MODES = [indexes for _, indexes in sub.enumerate_modes(ROOM, 200.0)]

    def test_every_corner_excites_every_mode(self):
        for corner in ((x, y, z) for x in (0, 6.5) for y in (0, 6.0) for z in (0, 2.7)):
            for indexes in self.MODES:
                self.assertAlmostEqual(abs(sub.eigenfunction(indexes, corner, ROOM)), 1.0, places=12)

    def test_opposite_corner_has_the_sign_of_the_index(self):
        self.assertAlmostEqual(sub.eigenfunction((1, 0, 0), (6.5, 0, 0), ROOM), -1.0)
        self.assertAlmostEqual(sub.eigenfunction((2, 0, 0), (6.5, 0, 0), ROOM), 1.0)

    def test_dead_center_is_in_the_null_of_every_odd_mode(self):
        for indexes in self.MODES:
            value = sub.eigenfunction(indexes, (3.25, 3.0, 1.35), ROOM)
            if any(index % 2 for index in indexes):
                self.assertEqual(value, 0.0, indexes)
            else:
                self.assertAlmostEqual(abs(value), 1.0, places=12)

    def test_quarter_width_is_the_null_of_the_second_width_mode(self):
        self.assertEqual(sub.eigenfunction((0, 2, 0), (0, 1.5, 0), ROOM), 0.0)

    def test_product_of_three_cosines(self):
        wanted = math.cos(math.pi / 6.5) * math.cos(2 * math.pi * 2 / 6) * math.cos(math.pi * .5 / 2.7)
        self.assertAlmostEqual(sub.eigenfunction((1, 2, 1), (1, 2, .5), ROOM), wanted, places=12)

    def test_weight_is_root_two_per_index(self):
        for indexes, power in (((3, 0, 0), 1), ((1, 0, 2), 2), ((1, 1, 4), 3)):
            self.assertAlmostEqual(sub.mode_weight(indexes), math.sqrt(2) ** power, places=12)


class TransferTest(unittest.TestCase):
    def test_single_mode_by_hand(self):
        value = sub.transfer_function(30.0, [(40.0, (1, 0, 0))], (0, 0, 0), (0, 0, 0), ROOM, 0.05)
        self.assertAlmostEqual(value, math.sqrt(2) / complex(700, 120), places=15)

    def test_single_mode_at_resonance_is_imaginary(self):
        value = sub.transfer_function(40.0, [(40.0, (1, 0, 0))], (0, 0, 0), (6.5, 0, 0), ROOM, 0.04)
        self.assertAlmostEqual(value.real, 0.0, places=15)
        self.assertAlmostEqual(value.imag, math.sqrt(2) / 128, places=15)

    def test_modes_add_as_complex_numbers(self):
        a, b = (30.0, (1, 0, 0)), (50.0, (0, 1, 1))
        args = ((.3, .4, .5), (4, 2, 1), ROOM, 0.04)
        self.assertAlmostEqual(sub.transfer_function(41, [a, b], *args),
                               sub.transfer_function(41, [a], *args) + sub.transfer_function(41, [b], *args), places=15)

    def test_reciprocity(self):
        modes, a, b = sub.enumerate_modes(ROOM, 120.0), (.3, .4, .5), (4, 2, 1)
        self.assertAlmostEqual(sub.transfer_function(63, modes, a, b, ROOM, .04),
                               sub.transfer_function(63, modes, b, a, ROOM, .04), places=15)

    def test_grid(self):
        self.assertEqual(sub.frequency_grid(120.0), list(range(20, 121)))
        self.assertEqual(sub.frequency_grid(99.5)[-1], 99)

    def test_curve_has_a_median_of_zero_from_30_hz(self):
        modes = sub.enumerate_modes(ROOM, 120.0)
        grid, levels = sub.response_curve(modes, (.3, .3, .3), (4.2, 2.4, 1.2), ROOM, .04, 120.0)
        self.assertAlmostEqual(statistics.median(v for f, v in zip(grid, levels) if f >= 30), 0.0, places=12)

    def test_curve_differences_match_the_transfer_function(self):
        modes, args = sub.enumerate_modes(ROOM, 120.0), ((.3, .3, .3), (4.2, 2.4, 1.2), ROOM, .04)
        _, levels = sub.response_curve(modes, *args, 120.0)
        wanted = 20 * math.log10(abs(sub.transfer_function(60, modes, *args) / sub.transfer_function(50, modes, *args)))
        self.assertAlmostEqual(levels[40] - levels[30], wanted, places=10)

    def test_no_shared_mode_gives_no_curve(self):
        self.assertIsNone(sub.response_curve([(40.0, (1, 0, 0))], (3.25, 0, 0), (0, 0, 0), ROOM, .04, 120.0))


class MetricsTest(unittest.TestCase):
    def test_local_peaks_and_dips(self):
        levels = [9, 1, 4, 4, 0, 2, 1, -5]
        self.assertEqual(sub.local_peaks(levels), [2, 5])
        self.assertEqual(sub.local_dips(levels), [1, 4])

    def test_metrics_use_interior_extremes(self):
        found = sub.curve_metrics([20, 21, 22, 23, 24], [9.0, -2.0, 5.0, 1.0, 3.0])
        self.assertEqual((found['worst_peak_db'], found['worst_peak_hz']), (5.0, 22))
        self.assertEqual((found['worst_null_db'], found['worst_null_hz']), (-2.0, 21))

    def test_monotonic_curve_uses_its_ends(self):
        found = sub.curve_metrics([20, 21, 22], [-1.0, 0.0, 2.0])
        self.assertEqual((found['worst_peak_hz'], found['worst_null_hz']), (22, 20))

    def test_signs_are_limited(self):
        found = sub.curve_metrics([20, 21, 22, 23], [-5.0, -1.0, -3.0, -2.0])
        self.assertEqual(found['worst_peak_db'], 0.0)
        found = sub.curve_metrics([20, 21, 22, 23], [5.0, 1.0, 3.0, 2.0])
        self.assertEqual(found['worst_null_db'], 0.0)

    def test_standard_deviation(self):
        self.assertEqual(sub.curve_metrics([20, 21, 22], [1.0, 3.0, 8.0])['modal_std_db'],
                         round(statistics.pstdev([1, 3, 8]), 3))

    def test_report_metrics_match_the_reported_curve(self):
        report = report_of(CORNER)
        self.assertAlmostEqual(report['metrics']['modal_std_db'], statistics.pstdev(report['response']['level_db']),
                               places=2)


class CandidateTest(unittest.TestCase):
    def test_positions(self):
        self.assertEqual(sub.candidate_spots(ROOM, .3), {
            'front_corner': (0, 0, .3), 'quarter_width_front_wall': (0, 1.5, .3), 'mid_front_wall': (0, 3, .3),
            'mid_side_wall': (3.25, 0, .3), 'room_center_bad': (3.25, 3, .3)})

    def test_height_is_clamped(self):
        self.assertEqual({spot[2] for spot in sub.candidate_spots(ROOM, 9).values()}, {2.7})

    def test_ranking_is_sorted_and_the_first_is_recommended(self):
        for name in SAFE:
            with self.subTest(name):
                report = report_of(name)
                values = [row['modal_std_db'] for row in report['candidates']]
                self.assertEqual(values, sorted(values))
                self.assertEqual([row['rank'] for row in report['candidates']], [1, 2, 3, 4, 5])
                best = min(report['candidates'], key=lambda row: row['modal_std_db'])
                self.assertEqual(report['recommended_spot'], best['name'])
                self.assertNotEqual(report['recommended_wall_spot'], 'room_center_bad')

    def test_candidate_metrics_equal_those_of_the_spot_itself(self):
        row = report_of(CORNER)['candidates'][0]
        self.assertEqual(sub.analyze(CORNER, sub_xyz_m=row['sub_xyz_m'])['metrics'],
                         {key: row[key] for key in report_of(CORNER)['metrics']})

    def test_a_silent_spot_is_last_and_without_metrics(self):
        # With only the first length mode, both spots at half the length are on its nodal plane.
        setup = sub.validate(sub_xyz_m=(0, 0, 0), listener_xyz_m=(0, 0, 0))
        rows = sub.rank_candidates(setup, [(26.0, (1, 0, 0))], ROOM)
        self.assertEqual({row['name'] for row in rows[-2:]}, {'mid_side_wall', 'room_center_bad'})
        self.assertIsNone(rows[-1]['modal_std_db'])

    def test_center_winner_gets_a_caution(self):
        found = next((report for x in range(1, 13) for y in range(1, 12)
                      if (report := sub.analyze(listener_xyz_m=(x / 2, y / 2, 1.2)))['recommended_spot']
                      == 'room_center_bad'), None)
        self.assertIsNotNone(found)
        self.assertTrue(any('room center' in note for note in found['notes']))
        self.assertNotEqual(found['recommended_wall_spot'], 'room_center_bad')


class TrimTest(unittest.TestCase):
    def test_trims_of_the_presets(self):
        for name in SAFE:
            with self.subTest(name):
                trims = report_of(name)['trims']
                self.assertTrue(1 <= len(trims) <= 3)
                self.assertEqual(len({trim['freq_hz'] for trim in trims}), len(trims))
                for trim in trims:
                    self.assertGreater(trim['peak_db'], 3.0)
                    self.assertEqual(trim['gain_db'], -min(9.0, trim['peak_db']))
                    self.assertLessEqual(trim['gain_db'], 0.0)
                    self.assertTrue(3.0 <= trim['q'] <= 10.0)
                    self.assertGreaterEqual(trim['freq_hz'], 25)

    def test_largest_first(self):
        peaks = [trim['peak_db'] for trim in report_of(CORNER)['trims']]
        self.assertEqual(peaks, sorted(peaks, reverse=True))

    def test_at_most_three_and_the_highest(self):
        levels = [0, 5, 0, 7, 0, 4, 0, 6, 0, 12, 0]
        self.assertEqual([(t['freq_hz'], t['gain_db']) for t in sub.modal_trims(list(range(30, 41)), levels)],
                         [(39, -9.0), (33, -7), (37, -6)])

    def test_threshold_is_exclusive(self):
        self.assertEqual(sub.modal_trims([30, 31, 32], [0, 3.0, 0]), [])
        self.assertEqual(len(sub.modal_trims([30, 31, 32], [0, 3.1, 0])), 1)

    def test_nothing_below_25_hz(self):
        self.assertEqual(sub.modal_trims([23, 24, 25], [0, 9.0, 0]), [])

    def test_dips_never_get_a_filter(self):
        self.assertEqual(sub.modal_trims([30, 31, 32, 33], [0, -20.0, 0, 0]), [])

    def test_q_from_the_bandwidth(self):
        levels = [10 - abs(i - 10) * 0.5 for i in range(21)]        # -3 dB after 6 Hz on both sides
        self.assertAlmostEqual(sub.peak_q(list(range(40, 61)), levels, 10), 50 / 12, places=2)

    def test_q_is_clamped(self):
        self.assertEqual(sub.peak_q([99, 100, 101], [0, 30, 0], 1), 10.0)
        self.assertEqual(sub.peak_q(list(range(20, 41)), [10 - abs(i - 10) * 0.5 for i in range(21)], 10), 3.0)

    def test_q_without_a_3_db_point_is_the_widest(self):
        self.assertEqual(sub.peak_q([30, 31, 32], [0, 1, 0], 1), 3.0)

    def test_trims_lower_the_deviation(self):
        for name in SAFE:
            report = report_of(name)
            self.assertLess(report['predicted_after_trims']['modal_std_db'], report['metrics']['modal_std_db'])


class FlagTest(unittest.TestCase):
    def test_corner(self):
        flags = report_of(CORNER)['flags']
        self.assertIn(sub.CORNER_MAX_MODE_EXCITATION_INFO, flags)
        self.assertIn(sub.MODAL_PEAKS_TRIMMED_CUT_ONLY, flags)
        self.assertIn(sub.BETTER_PHYSICAL_SPOT_FOUND, flags)

    def test_quarter_wall(self):
        report = report_of(QUARTER)
        self.assertIn(sub.SUB_PLACEMENT_SMOOTH, report['flags'])
        self.assertNotIn(sub.DEAD_CENTER_MODAL_NULL_WARN, report['flags'])
        self.assertEqual(report['recommended_spot'], 'quarter_width_front_wall')

    def test_dead_center(self):
        flags = report_of(CENTER)['flags']
        self.assertIn(sub.DEAD_CENTER_MODAL_NULL_WARN, flags)
        self.assertNotIn(sub.SUB_PLACEMENT_SMOOTH, flags)

    def test_verified_flag_is_always_there(self):
        for name in SAFE:
            self.assertIn(sub.NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED, report_of(name)['flags'])

    def test_thresholds(self):
        setup = sub.validate(sub_xyz_m=(0, 1.5, .3), listener_xyz_m=(5, 1, 1))

        def flags(std=4.5, null=-11.99, trims=(), better=0.0):
            return sub._flags(setup, ROOM, {'modal_std_db': std, 'worst_null_db': null}, trims, better)
        self.assertEqual(flags(), [sub.SUB_PLACEMENT_SMOOTH, sub.NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED])
        self.assertNotIn(sub.SUB_PLACEMENT_SMOOTH, flags(std=4.51))
        self.assertNotIn(sub.SUB_PLACEMENT_SMOOTH, flags(null=-12.0))
        self.assertIn(sub.DEAD_CENTER_MODAL_NULL_WARN, flags(null=-15.0))
        self.assertNotIn(sub.DEAD_CENTER_MODAL_NULL_WARN, flags(null=-14.99))
        self.assertIn(sub.BETTER_PHYSICAL_SPOT_FOUND, flags(better=1.0))
        self.assertNotIn(sub.BETTER_PHYSICAL_SPOT_FOUND, flags(better=0.99))

    def test_listener_in_the_center_warns_too(self):
        self.assertIn(sub.DEAD_CENTER_MODAL_NULL_WARN, sub.analyze(QUARTER, listener_xyz_m=(3.4, 2.9, 1.2))['flags'])

    def test_center_needs_both_axes(self):
        self.assertTrue(sub.near_room_center((3.25, 3.0, 0), ROOM))
        self.assertFalse(sub.near_room_center((3.25, 1.0, 0), ROOM))

    def test_corner_needs_three_surfaces(self):
        self.assertTrue(sub.near_corner((6.0, 5.5, 2.2), ROOM))
        self.assertFalse(sub.near_corner((.3, .3, 1.2), ROOM))
        self.assertFalse(sub.near_corner((.3, .6, .3), ROOM))


class RefusalTest(unittest.TestCase):
    def refused(self, field, **values):
        with self.subTest(values), self.assertRaises(sub.SubPlacementError) as caught:
            sub.analyze(**values)
        if field:
            self.assertTrue(str(caught.exception).startswith(field), caught.exception)

    def test_boost(self):
        self.refused('boost_modal_null', boost_modal_null=True)

    def test_boost_must_be_a_bool(self):
        for value in (0, 1, None, 'no'):
            self.refused('boost_modal_null', boost_modal_null=value)

    def test_sub_outside(self):
        for point in ((-.01, 1, 1), (6.51, 1, 1), (1, -1, 1), (1, 6.1, 1), (1, 1, -1), (1, 1, 2.8)):
            self.refused('sub_xyz_m', sub_xyz_m=point)

    def test_listener_outside(self):
        for point in ((-.01, 1, 1), (6.51, 1, 1), (1, -1, 1), (1, 6.1, 1), (1, 1, -1), (1, 1, 2.8)):
            self.refused('listener_xyz_m', listener_xyz_m=point)

    def test_malformed_points(self):
        for point in (None, 3, 'abc', (1, 2), (1, 2, 1, 1), (True, 1, 1), (math.nan, 1, 1), (1, math.inf, 1)):
            self.refused('sub_xyz_m', sub_xyz_m=point)
            self.refused('listener_xyz_m', listener_xyz_m=point)

    def test_room_size(self):
        for field, values in (('length_m', (1.99, 20.01)), ('width_m', (1.99, 20.01)), ('height_m', (1.79, 8.01))):
            for value in values:
                self.refused(field, **{field: value})

    def test_damping(self):
        for value in (0, .0099, .2501):
            self.refused('modal_damping_ratio', modal_damping_ratio=value)

    def test_max_frequency(self):
        for value in (59.9, 200.1):
            self.refused('max_freq_hz', max_freq_hz=value)

    def test_limiter(self):
        for value in (-12.1, -.09, 0.0, 3.0):
            self.refused('limiter_db', limiter_db=value)

    def test_enclosure(self):
        for value in ('bandpass', '', None, ['sealed'], 'Ported'):
            self.refused('enclosure_type', enclosure_type=value)

    def test_ported_needs_a_tuning(self):
        self.refused('fb_hz', enclosure_type='ported')

    def test_sealed_with_a_tuning_is_contradictory(self):
        self.refused('fb_hz', enclosure_type='sealed', fb_hz=30.0)

    def test_ported_high_pass_too_low(self):
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=30.0, sub_hpf_hz=22.4)
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=20.0, sub_hpf_hz=17.9)

    def test_sealed_high_pass_too_low(self):
        self.refused('sub_hpf_hz', sub_hpf_hz=17.9)

    def test_high_pass_above_the_band(self):
        self.refused('sub_hpf_hz', sub_hpf_hz=120.0)

    def test_speed_of_sound(self):
        for value in (0, -343.0):
            self.refused('speed_of_sound_mps', speed_of_sound_mps=value)

    def test_unusable_numbers(self):
        for field in ('length_m', 'width_m', 'height_m', 'modal_damping_ratio', 'max_freq_hz', 'limiter_db',
                      'speed_of_sound_mps'):
            for value in BAD_NUMBERS:
                self.refused(field, **{field: value})
        for value in BAD_NUMBERS:
            if value is not None:           # None means the default here
                self.refused('sub_hpf_hz', sub_hpf_hz=value)
                self.refused('fb_hz', enclosure_type='ported', fb_hz=value)

    def test_unknown_names(self):
        self.refused('gain_db', gain_db=3)
        for name in ('nope', 3, ['x']):
            with self.assertRaises(sub.SubPlacementError):
                sub.analyze(name)

    def test_room_without_modes(self):
        self.refused('max_freq_hz', length_m=2, width_m=2, height_m=1.8, max_freq_hz=60, sub_xyz_m=(0, 0, 0),
                     listener_xyz_m=(1, .5, 1))

    def test_points_that_share_no_mode(self):
        self.refused('sub_xyz_m', length_m=4, width_m=2, height_m=1.8, max_freq_hz=60, sub_xyz_m=(2, 0, 0),
                     listener_xyz_m=(0, 0, 0))

    def test_limits_themselves_are_allowed(self):
        for values in ({'limiter_db': -12.0}, {'limiter_db': -.1}, {'modal_damping_ratio': .01},
                       {'modal_damping_ratio': .25}, {'max_freq_hz': 60.0}, {'max_freq_hz': 200.0},
                       {'sub_hpf_hz': 18.0}, {'length_m': 20.0, 'width_m': 20.0, 'height_m': 8.0},
                       {'sub_xyz_m': (0, 0, 0)}, {'sub_xyz_m': (6.5, 6.0, 2.7)}):
            with self.subTest(values):
                self.assertTrue(sub.analyze(**values)['ok'])

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(sub.SubPlacementError):
                sub.analyze(name)
            with self.assertRaises(sub.SubPlacementError):
                sub.emit_yaml(name)


class ConfigTest(unittest.TestCase):
    def test_linter_is_clean_for_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                config = sub.build_camilladsp_config(name)
                more = {'ported_sub_channels': [0], 'port_tuning_hz': 30.0} if name == PORTED else {}
                result = lint_dsp_config(config, **more)
                self.assertEqual((result['verdict'], result['violations'], result['warnings']), ('pass', [], []))

    def test_linter_is_clean_for_a_low_port(self):
        report = sub.analyze(PORTED, fb_hz=16.0)
        self.assertEqual(report['inputs']['sub_hpf_hz'], 18.0)
        self.assertEqual(report['dsp_linter']['verdict'], 'pass')

    def test_no_gain_is_positive(self):
        for name in SAFE:
            values = gains(sub.build_camilladsp_config(name))
            self.assertTrue(values)
            self.assertLessEqual(max(values), 0.0)

    def test_chain_never_amplifies(self):
        for name in SAFE:
            channel, = analyze_chain_response(sub.build_camilladsp_config(name))['channels']
            self.assertLessEqual(channel['peak_gain_db'], 0.01)

    def test_order_of_the_chain(self):
        for name in SAFE:
            config = sub.build_camilladsp_config(name)
            names = config['pipeline'][-1]['names']
            self.assertEqual(config['filters'][names[0]]['parameters']['type'], 'ButterworthHighpass')
            self.assertEqual(config['filters'][names[-1]]['type'], 'Limiter')
            self.assertEqual([config['filters'][n]['type'] for n in names].count('Limiter'), 1)

    def test_subsonic_floor(self):
        for tuning in (10.0, 24.0, 30.0, 45.0):
            self.assertEqual(sub.subsonic_floor_hz('ported', tuning), max(18.0, .75 * tuning))
            config = sub.build_camilladsp_config(PORTED, fb_hz=tuning)
            self.assertGreaterEqual(config['filters']['sub_subsonic_highpass']['parameters']['freq'],
                                    max(18.0, .75 * tuning))

    def test_ported_preset(self):
        self.assertEqual(report_of(PORTED)['inputs']['fb_hz'], 30.0)
        self.assertEqual(report_of(PORTED)['inputs']['sub_hpf_hz'], 22.5)

    def test_sealed_default(self):
        self.assertEqual(report_of(CORNER)['inputs']['sub_hpf_hz'], 20.0)

    def test_devices_are_placeholders(self):
        devices = sub.build_camilladsp_config(CORNER)['devices']
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')

    def test_assertion_catches_tampering(self):
        def change(name, key, value):
            return lambda config: config['filters'][name]['parameters'].__setitem__(key, value)
        for edit in (change('sub_modal_trim_1', 'gain', .1), change('sub_modal_trim_1', 'gain', -9.1),
                     change('sub_modal_trim_1', 'q', 2.9), change('sub_modal_trim_1', 'type', 'Lowshelf'),
                     change('sub_subsonic_highpass', 'freq', 22.0), change('sub_limiter', 'clip_limit', 0.0),
                     lambda config: config['pipeline'][0]['names'].pop(),
                     lambda config: config['pipeline'][0]['names'].reverse()):
            config = report_of(PORTED)['camilladsp_config']
            setup = sub.validate(**sub.preset_values(PORTED))
            sub.assert_config_safe(config, setup)
            edit(config)
            with self.assertRaises(sub.SubPlacementError):
                sub.assert_config_safe(config, setup)

    def test_yaml_is_the_config(self):
        for name in SAFE:
            self.assertEqual(parse_emitted_yaml(sub.emit_yaml(name)), report_of(name)['camilladsp_config'])


class ReportTest(unittest.TestCase):
    def test_same_input_same_report(self):
        self.assertEqual(sub.analyze(CORNER), sub.analyze(CORNER))

    def test_overrides_replace_preset_fields(self):
        self.assertEqual(sub.analyze(PORTED, limiter_db=-3)['inputs']['limiter_db'], -3.0)

    def test_index_limit_is_disclosed(self):
        large = sub.analyze(length_m=20.0, width_m=20.0)
        self.assertTrue(any('index above 6' in note for note in large['notes']))
        self.assertEqual(report_of(CORNER)['notes'], [])

    def test_improvement(self):
        report = report_of(CORNER)
        self.assertAlmostEqual(report['improvement_db'],
                               report['metrics']['modal_std_db'] - report['candidates'][0]['modal_std_db'], places=3)


class CliTest(unittest.TestCase):
    def refused(self, *args):
        with self.subTest(args):
            code, out, err = cli(*args)
            self.assertEqual((code, out), (2, ''))
            self.assertIn('REFUSED', err)
            self.assertNotIn('Traceback', err)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for output in ((), ('--json',), ('--emit-yaml',)):
                self.refused('--preset', name, *output)

    def test_unknown_preset(self):
        self.refused('--preset', 'nope')
        self.refused('--preset', '')

    def test_refused_fields(self):
        for args in (('--boost-modal-null',), ('--length-m', '1.9'), ('--width-m', '21'), ('--height-m', '1.7'),
                     ('--sub-xyz-m', '-0.1', '1', '1'), ('--listener-xyz-m', '1', '1', '3'),
                     ('--modal-damping-ratio', '0.3'), ('--max-freq-hz', '50'), ('--limiter-db', '0'),
                     ('--enclosure-type', 'horn'), ('--enclosure-type', 'ported'), ('--sub-hpf-hz', '17'),
                     ('--enclosure-type', 'ported', '--fb-hz', '30', '--sub-hpf-hz', '22'),
                     ('--speed-of-sound-mps', '0'), ('--length-m', 'nan'), ('--max-freq-hz', 'inf')):
            self.refused(*args)

    def test_usage_errors_exit_2(self):
        self.assertEqual(cli('--length-m', 'wide')[0], 2)
        self.assertEqual(cli('--sub-xyz-m', '1', '2')[0], 2)

    def test_default_preset(self):
        self.assertEqual(run_main('--json'), run_main('--json', '--preset', CORNER))

    def test_list_presets(self):
        code, out = run_main('--list-presets')
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[:2] for line in out.splitlines()],
                         [[name, 'safe'] for name in SAFE] + [[name, 'unsafe'] for name in UNSAFE])

    def test_json(self):
        def constant(name):
            raise AssertionError(name)
        for name in SAFE:
            code, out, err = cli('--preset', name, '--json')
            self.assertEqual((code, err), (0, ''))
            report = json.loads(out, parse_constant=constant)
            for key in ('inputs', 'modes', 'metrics', 'trims', 'candidates', 'recommended_spot', 'flags',
                        'camilladsp_config', 'dsp_linter'):
                self.assertIn(key, report)
            self.assertEqual(report['dsp_linter'], {'verdict': 'pass', 'safe': True, 'violations': [], 'warnings': []})

    def test_emit_yaml(self):
        code, out, _ = cli('--preset', PORTED, '--emit-yaml')
        self.assertEqual((code, out), (0, sub.emit_yaml(PORTED)))

    def test_every_field_has_an_option(self):
        code, out = run_main('--json', '--length-m', '7', '--width-m', '5', '--height-m', '3', '--sub-xyz-m', '0', '1',
                             '0.2', '--listener-xyz-m', '4', '2', '1', '--modal-damping-ratio', '0.05', '--max-freq-hz',
                             '100', '--enclosure-type', 'ported', '--fb-hz', '28', '--sub-hpf-hz', '25',
                             '--limiter-db', '-2', '--speed-of-sound-mps', '340')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['inputs'], {
            'length_m': 7, 'width_m': 5, 'height_m': 3, 'sub_xyz_m': [0, 1, .2], 'listener_xyz_m': [4, 2, 1],
            'modal_damping_ratio': .05, 'max_freq_hz': 100, 'enclosure_type': 'ported', 'fb_hz': 28, 'sub_hpf_hz': 25,
            'limiter_db': -2, 'speed_of_sound_mps': 340, 'boost_modal_null': False})


class RepositoryTest(unittest.TestCase):
    def test_registered(self):
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        TESTS = next(ast.literal_eval(node.value) for node in ast.parse(text).body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertIn('sub_placement_modal_engine.py', TESTS)

    def test_guide_shows_the_real_output(self):
        blocks = re.findall(r'```sh\npython3 -m garage_audio\.sub_placement_modal_engine ?([^\n]*)\n```\n\n'
                            r'```(?:text|yaml)\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for args, shown in blocks:
            with self.subTest(args):
                self.assertEqual(run_main(*shlex.split(args)), (0, shown))

    def test_guide_names_every_preset_and_flag(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*sub.PRESETS, sub.SUB_PLACEMENT_SMOOTH, sub.DEAD_CENTER_MODAL_NULL_WARN,
                     sub.CORNER_MAX_MODE_EXCITATION_INFO, sub.MODAL_PEAKS_TRIMMED_CUT_ONLY,
                     sub.BETTER_PHYSICAL_SPOT_FOUND, sub.NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED):
            self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
