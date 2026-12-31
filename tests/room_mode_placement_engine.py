"""Room mode and placement engine. Synthetic: no audio device, network or host is used."""
import copy
import json
import math
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import room_mode_placement_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.room_mode_placement_engine'
GUIDE = ROOT / 'docs/room-mode-placement-engine.md'
SQUARE = 'square_2car_6x6x3_degenerate_modes'
DUAL = 'dual_sub_opposing_midpoints_smooth'
CENTER = 'center_room_null_trap_warning'
SAFE = (SQUARE, 'rectangular_3car_workbench_and_lounge', DUAL, CENTER)
UNSAFE = {'unsafe_null_boost_eq': 'NULL_BOOST_REFUSED', 'unsafe_sub_outside_room': 'SUB_OUTSIDE_ROOM'}
PLACEMENTS = {'front_corner', 'front_wall_quarter', 'front_wall_midpoint', 'side_wall_midpoint',
              'opposing_midpoints_dual', 'diagonal_corners_dual'}
ROOM = (6.0, 5.0, 2.5)
C20 = 343.42


def at(x, y, z):
    return {'x': x, 'y': y, 'z': z}


def garage(**values):
    return {'room': {'length_m': 6.0, 'width_m': 5.0, 'height_m': 2.5}, 'subs': [at(0.3, 0.3, 0.3)],
            'seats': [at(4.0, 2.0, 1.2)], **values}


def shelf(**values):
    return {'type': 'Lowshelf', 'freq_hz': 60.0, 'q': 0.7, 'gain_db': -3.0, **values}


def run(*args, stdin=None):
    done = subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, input=stdin, capture_output=True,
                          text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def by_index(room, temp_c=20.0):
    return {mode['index']: mode for mode in engine.room_modes(room, temp_c)}


class Modes(unittest.TestCase):
    def test_speed_of_sound(self):
        self.assertAlmostEqual(engine.speed_of_sound(20), C20)
        self.assertAlmostEqual(engine.speed_of_sound(0), 331.3)

    def test_speed_of_sound_limits(self):
        for value in (-40, 70):
            engine.speed_of_sound(value)
        for value in (-40.1, 70.1):
            with self.assertRaises(engine.RoomModeError):
                engine.speed_of_sound(value)

    def test_axial_length(self):
        mode = by_index(ROOM)[1, 0, 0]
        self.assertAlmostEqual(mode['freq_hz'], C20 / 12)
        self.assertAlmostEqual(mode['freq_hz'], 28.618, 3)
        self.assertEqual(mode['type'], 'axial')

    def test_axial_width_and_height(self):
        modes = by_index(ROOM)
        self.assertAlmostEqual(modes[0, 1, 0]['freq_hz'], 34.342, 3)
        self.assertAlmostEqual(modes[0, 0, 1]['freq_hz'], 68.684, 3)

    def test_axial_harmonics(self):
        modes = by_index(ROOM)
        for order in range(2, 11):
            self.assertAlmostEqual(modes[order, 0, 0]['freq_hz'], order * C20 / 12)

    def test_tangential(self):
        mode = by_index(ROOM)[1, 1, 0]
        self.assertAlmostEqual(mode['freq_hz'], math.hypot(C20 / 12, C20 / 10))
        self.assertAlmostEqual(mode['freq_hz'], 44.703, 3)
        self.assertEqual(mode['type'], 'tangential')

    def test_oblique(self):
        mode = by_index(ROOM)[1, 1, 1]
        self.assertAlmostEqual(mode['freq_hz'], 81.95, 2)
        self.assertEqual(mode['type'], 'oblique')

    def test_classify(self):
        self.assertEqual([engine.classify(index) for index in ((0, 0, 3), (0, 2, 1), (4, 1, 1), (0, 0, 0))],
                         ['axial', 'tangential', 'oblique', 'pressure_zone'])

    def test_no_zero_mode_and_upper_limit(self):
        modes = engine.room_modes(ROOM)
        self.assertNotIn((0, 0, 0), [mode['index'] for mode in modes])
        self.assertLessEqual(modes[-1]['freq_hz'], 300.0)

    def test_complete_against_a_wide_search(self):
        found = set(by_index(ROOM))
        expected = {(x, y, z) for x in range(20) for y in range(20) for z in range(20) if (x, y, z) != (0, 0, 0)
                    and C20 / 2 * math.sqrt((x / 6) ** 2 + (y / 5) ** 2 + (z / 2.5) ** 2) <= 300}
        self.assertEqual(found, expected)

    def test_axial_count_by_hand(self):
        # 300 Hz / 28.618 = 10.48, twice, and 300 / 57.237 = 5.24.
        axial = [mode for mode in engine.room_modes((6.0, 6.0, 3.0)) if mode['type'] == 'axial']
        self.assertEqual(len(axial), 10 + 10 + 5)

    def test_sorted(self):
        values = [mode['freq_hz'] for mode in engine.room_modes((6.0, 6.0, 3.0))]
        self.assertTrue(all(b - a > -1e-9 for a, b in zip(values, values[1:])))

    def test_warmer_air_raises_the_modes(self):
        self.assertAlmostEqual(by_index(ROOM, 35)[1, 0, 0]['freq_hz'], (331.3 + 0.606 * 35) / 12)


class Clusters(unittest.TestCase):
    def test_square_first_modes_coincide(self):
        first = engine.find_clusters(engine.room_modes((6.0, 6.0, 3.0)))[0]
        self.assertEqual(first['modes'], ['0,1,0', '1,0,0'])
        self.assertEqual((first['low_hz'], first['axial_modes']), (28.618, 2))
        self.assertEqual(first['low_hz'], first['high_hz'])

    def test_height_joins_the_second_order(self):
        clusters = engine.find_clusters(engine.room_modes((6.0, 6.0, 3.0)))
        self.assertIn(['0,0,1', '0,2,0', '2,0,0'], [item['modes'] for item in clusters])

    def test_limit_is_inclusive(self):
        def modes(gap):
            return [{'index': (n, 0, 0), 'freq_hz': freq, 'type': 'axial'} for n, freq in ((1, 40.0), (2, 40.0 + gap))]
        self.assertEqual(len(engine.find_clusters(modes(2.0))), 1)
        self.assertEqual(engine.find_clusters(modes(2.01)), [])

    def test_any_close_pair_is_found(self):
        for room in (ROOM, (6.0, 6.0, 3.0), (2.0, 1.6, 1.1), (1.1, 0.9, 0.7)):
            values = [mode['freq_hz'] for mode in engine.room_modes(room)]
            close = any(b - a <= 2.0 for a, b in zip(values, values[1:]))
            self.assertEqual(bool(engine.find_clusters(engine.room_modes(room))), close, room)

    def test_groups_are_narrow_and_separate(self):
        clusters = engine.find_clusters(engine.room_modes(ROOM))
        names = [name for item in clusters for name in item['modes']]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(item['high_hz'] - item['low_hz'] <= 2.001 for item in clusters))

    def test_well_proportioned_room_has_no_axial_pair_in_the_bass(self):
        clusters = engine.find_clusters(engine.room_modes((6.5, 4.9, 2.6)))
        self.assertFalse([item for item in clusters if item['axial_modes'] > 1 and item['low_hz'] < 100])

    def test_small_booth_has_no_warning(self):
        report = engine.analyze({'room': {'length_m': 1.1, 'width_m': 0.9, 'height_m': 0.8},
                                 'subs': [at(0, 0, 0)], 'seats': [at(1, 0.2, 0.5)]})
        self.assertEqual(report['degenerate_clusters'], [])
        self.assertNotIn(engine.DEGENERATE, [item['code'] for item in report['warnings']])

    def test_square_preset_warns(self):
        warnings = engine.analyze(engine.get_preset(SQUARE))['warnings']
        self.assertEqual(warnings[0]['code'], 'DEGENERATE_MODAL_CLUSTER_WARN')
        self.assertIn('28.6', warnings[0]['message'])


class StandingWaves(unittest.TestCase):
    def test_odd_length_modes_are_zero_in_the_middle(self):
        for order in (1, 3, 5, 7):
            self.assertEqual(engine.mode_shape((order, 0, 0), at(3.0, 1.0, 1.0), ROOM), 0.0)

    def test_even_length_modes_are_full_in_the_middle(self):
        for order, sign in ((2, -1), (4, 1), (6, -1)):
            self.assertAlmostEqual(engine.mode_shape((order, 0, 0), at(3.0, 1.0, 1.0), ROOM), sign)

    def test_corner_has_full_pressure(self):
        for index in ((1, 0, 0), (2, 3, 1), (5, 0, 2)):
            self.assertEqual(engine.mode_shape(index, at(0, 0, 0), ROOM), 1.0)

    def test_opposite_walls_have_opposite_signs(self):
        self.assertAlmostEqual(engine.mode_shape((1, 0, 0), at(6.0, 0, 0), ROOM), -1.0)

    def test_shape_is_a_product(self):
        self.assertAlmostEqual(engine.mode_shape((1, 1, 1), at(1.5, 1.25, 0.625), ROOM), math.cos(math.pi / 4) ** 3)

    def drives(self, subs):
        acoustics = engine._Room(ROOM, 20.0, 12.0)
        return dict(zip(acoustics.indexes, acoustics.drive(subs)))

    def test_wall_midpoint_does_not_drive_odd_width_modes(self):
        drive = self.drives([at(0.3, 2.5, 0.3)])
        self.assertTrue(all(value == 0 for index, value in drive.items() if index[1] % 2))
        self.assertGreater(abs(drive[1, 0, 0]), 1)

    def test_opposing_midpoints_cancel_odd_length_modes(self):
        drive = self.drives([at(0.3, 2.5, 0.3), at(5.7, 2.5, 0.3)])
        odd = [value for index, value in drive.items() if index[0] % 2 or index[1] % 2]
        self.assertGreater(len(odd), 50)
        self.assertLess(max(map(abs, odd)), 1e-9)

    def test_opposing_midpoints_double_even_length_modes(self):
        one, two = self.drives([at(0.3, 2.5, 0.3)]), self.drives([at(0.3, 2.5, 0.3), at(5.7, 2.5, 0.3)])
        self.assertAlmostEqual(two[2, 0, 0], 2 * one[2, 0, 0])

    def test_diagonal_corners_cancel_odd_sums_only(self):
        drive = self.drives([at(0.3, 0.3, 0.3), at(5.7, 4.7, 0.3)])
        self.assertAlmostEqual(drive[1, 0, 0], 0)
        self.assertGreater(abs(drive[1, 1, 0]), 1)

    def test_normalization_and_pressure_zone(self):
        drive = self.drives([at(0, 0, 0)])
        self.assertEqual([drive[index] for index in ((0, 0, 0), (1, 0, 0), (1, 1, 0), (1, 1, 1))], [1, 2, 4, 8])

    def test_response_against_the_written_formula(self):
        sub, seat, q = at(0.4, 1.1, 0.3), at(4.2, 3.3, 1.2), 12.0
        levels = engine._Room(ROOM, 20.0, q).levels([sub], [seat])[0]
        for freq in (20.0, 28.5, 77.0, 150.0):
            total = 0j
            for nx in range(12):
                for ny in range(12):
                    for nz in range(8):
                        fn = C20 / 2 * math.sqrt((nx / 6) ** 2 + (ny / 5) ** 2 + (nz / 2.5) ** 2)
                        if fn <= 300:
                            shape = math.prod(math.cos(n * math.pi * place[axis] / size) for place in (sub, seat)
                                              for n, axis, size in zip((nx, ny, nz), 'xyz', ROOM))
                            total += 2 ** ((nx > 0) + (ny > 0) + (nz > 0)) * shape / complex(
                                fn ** 2 - freq ** 2, freq * fn / q)
            self.assertAlmostEqual(levels[engine.FREQUENCIES_HZ.index(freq)], 20 * math.log10(abs(total)), 6)

    def test_reciprocity(self):
        acoustics, one, two = engine._Room(ROOM, 20.0, 12.0), at(0.3, 0.7, 0.3), at(4.0, 3.1, 1.2)
        for a, b in zip(acoustics.levels([one], [two])[0], acoustics.levels([two], [one])[0]):
            self.assertAlmostEqual(a, b, 9)

    def test_resonance_is_heard_at_the_wall_and_not_in_the_middle(self):
        levels = engine._Room(ROOM, 20.0, 12.0).levels([at(0, 2.5, 0)], [at(6, 2.5, 0), at(3, 2.5, 0)])
        index = engine.FREQUENCIES_HZ.index(28.5)
        self.assertGreater(levels[0][index] - levels[1][index], 15)

    def test_higher_q_is_less_even(self):
        def std(q):
            return engine.analyze(garage(modal_q=q))['std_db']
        self.assertGreater(std(20), std(10))


class Metrics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = {name: engine.analyze(engine.get_preset(name)) for name in SAFE}

    def test_band(self):
        self.assertEqual((engine.FREQUENCIES_HZ[0], engine.FREQUENCIES_HZ[-1], len(engine.FREQUENCIES_HZ)),
                         (20.0, 150.0, 261))

    def test_seat_metrics_by_hand(self):
        levels = [0.0] * 260 + [-12.0]
        result = engine.seat_metrics(levels)
        self.assertEqual((result['peak_to_dip_db'], result['worst_null_db'], result['worst_null_hz']), (12, -12, 150))
        self.assertAlmostEqual(result['std_db'], statistics.pstdev(levels))

    def test_aggregate_and_score(self):
        for report in self.reports.values():
            seats = report['seats']
            self.assertAlmostEqual(report['std_db'], statistics.fmean(seat['std_db'] for seat in seats), 2)
            self.assertEqual(report['peak_to_dip_db'], max(seat['peak_to_dip_db'] for seat in seats))
            self.assertEqual(report['worst_null_db'], min(seat['worst_null_db'] for seat in seats))
            self.assertAlmostEqual(report['score'], report['std_db'] + 0.5 * report['seat_spread_db']
                                   - 0.25 * report['worst_null_db'], 2)

    def test_signs(self):
        for report in self.reports.values():
            self.assertLessEqual(report['worst_null_db'], 0)
            self.assertGreaterEqual(report['peak_to_dip_db'], -report['worst_null_db'])

    def test_one_seat_has_no_spread(self):
        self.assertEqual(self.reports[CENTER]['seat_spread_db'], 0)

    def test_different_seats_have_a_spread(self):
        self.assertGreater(self.reports[SQUARE]['seat_spread_db'], 1)

    def test_mirrored_seats_hear_the_same_from_the_centre_line(self):
        self.assertAlmostEqual(self.reports[DUAL]['seat_spread_db'], 0, 3)

    def test_middle_seat_warns(self):
        codes = [item['code'] for item in self.reports[CENTER]['warnings']]
        self.assertIn('SEAT_AT_ROOM_MIDPOINT_WARN', codes)
        self.assertIn('DEEP_MODAL_NULL_WARN', codes)

    def test_dual_preset_has_no_deep_null(self):
        self.assertGreater(self.reports[DUAL]['worst_null_db'], -10)
        self.assertNotIn(engine.DEEP_NULL, [item['code'] for item in self.reports[DUAL]['warnings']])


class Ranking(unittest.TestCase):
    def test_every_placement_once(self):
        for name in SAFE:
            rows = engine.analyze(engine.get_preset(name))['placement_ranking']
            self.assertEqual({row['name'] for row in rows}, PLACEMENTS)
            self.assertEqual([row['rank'] for row in rows], [1, 2, 3, 4, 5, 6])

    def test_order_and_ties(self):
        for name in SAFE:
            report = engine.analyze(engine.get_preset(name))
            keys = [(row['score'], row['name']) for row in report['placement_ranking']]
            self.assertEqual(keys, sorted(keys))
            self.assertEqual(report['recommended_placement'], keys[0][1])

    def test_a_tie_is_ordered_by_name(self):
        # On the diagonal of a square room the front and the side wall are the same.
        profile = garage(room={'length_m': 6, 'width_m': 6, 'height_m': 3}, seats=[at(2.0, 2.0, 1.2)])
        rows = {row['name']: row for row in engine.analyze(profile)['placement_ranking']}
        front, side = rows['front_wall_midpoint'], rows['side_wall_midpoint']
        self.assertEqual(front['score'], side['score'])
        self.assertEqual(side['rank'], front['rank'] + 1)

    def test_deterministic(self):
        self.assertEqual(engine.analyze(engine.get_preset(SQUARE)), engine.analyze(engine.get_preset(SQUARE)))

    def test_candidates(self):
        places = engine.candidate_placements(ROOM)
        self.assertEqual(places['front_wall_midpoint'], [at(0.3, 2.5, 0.3)])
        self.assertEqual(places['side_wall_midpoint'], [at(3.0, 0.3, 0.3)])
        self.assertEqual(places['opposing_midpoints_dual'], [at(0.3, 2.5, 0.3), at(5.7, 2.5, 0.3)])
        self.assertEqual(places['diagonal_corners_dual'], [at(0.3, 0.3, 0.3), at(5.7, 4.7, 0.3)])

    def test_candidates_stay_inside_a_small_room(self):
        for places in engine.candidate_placements((0.5, 0.5, 0.5)).values():
            for place in places:
                self.assertTrue(all(0 <= place[axis] <= 0.5 for axis in 'xyz'))

    def test_moving_the_sub_helps_the_square_garage(self):
        report = engine.analyze(engine.get_preset(SQUARE))
        self.assertFalse(report['keep_current'])
        self.assertGreater(report['placement_ranking'][0]['worst_null_db'], report['worst_null_db'] + 6)

    def test_dual_midpoints_win_and_are_kept(self):
        report = engine.analyze(engine.get_preset(DUAL))
        self.assertEqual(report['recommended_placement'], 'opposing_midpoints_dual')
        self.assertEqual(report['score'], report['placement_ranking'][0]['score'])
        self.assertTrue(report['keep_current'])

    def test_input_is_not_changed(self):
        profile = engine.get_preset(SQUARE)
        before = copy.deepcopy(profile)
        engine.dsp_config(profile)
        self.assertEqual(profile, before)


class Refusals(unittest.TestCase):
    def refused(self, code, profile):
        with self.assertRaises(engine.RoomModeError) as caught:
            engine.analyze(profile)
        self.assertEqual(caught.exception.code, code, caught.exception.message)

    def test_room_dimensions(self):
        for name in ('length_m', 'width_m', 'height_m'):
            for value in (0, -0.0, -6.0):
                self.refused('ROOM_DIMENSION_INVALID', garage(room={**garage()['room'], name: value}))

    def test_room_size_limits(self):
        for values in ({'length_m': 0.4}, {'length_m': 31}, {'length_m': 30, 'width_m': 30}):
            self.refused('ROOM_SIZE_UNSUPPORTED', garage(room={**garage()['room'], **values}))

    def test_sub_outside(self):
        for place in (at(-0.01, 1, 1), at(6.01, 1, 1), at(1, 5.01, 1), at(1, 1, 2.51), at(1, 1, -1)):
            self.refused('SUB_OUTSIDE_ROOM', garage(subs=[place]))

    def test_seat_outside(self):
        for place in (at(-0.01, 1, 1), at(6.01, 1, 1), at(1, 5.01, 1), at(1, 1, 2.51)):
            self.refused('SEAT_OUTSIDE_ROOM', garage(seats=[at(1, 1, 1), place]))

    def test_the_walls_are_inside(self):
        engine.analyze(garage(subs=[at(0, 0, 0)], seats=[at(6.0, 5.0, 2.5)]))

    def test_sub_count(self):
        for count in (0, 5):
            self.refused('SUB_COUNT_INVALID', garage(subs=[at(1, 1, 1)] * count))
        engine.analyze(garage(subs=[at(1, 1, 1)] * 4))

    def test_seat_count(self):
        for count in (0, 7):
            self.refused('SEAT_COUNT_INVALID', garage(seats=[at(1, 1, 1)] * count))
        engine.analyze(garage(seats=[at(1, 1, 1)] * 6))

    def test_temperature(self):
        for value in (-40.1, 70.1):
            self.refused('TEMPERATURE_OUT_OF_RANGE', garage(temp_c=value))
        for value in (-40, 70):
            engine.analyze(garage(temp_c=value))

    def test_null_boost(self):
        self.refused('NULL_BOOST_REFUSED', garage(allow_null_boost_eq=True))
        self.refused('INVALID_INPUT', garage(allow_null_boost_eq=1))
        engine.analyze(garage(allow_null_boost_eq=False))

    def test_positive_gain(self):
        self.refused('POSITIVE_GAIN_REFUSED', garage(gain_db=0.01))
        self.refused('POSITIVE_GAIN_REFUSED', garage(eq=[shelf(gain_db=0.1)]))
        self.refused('POSITIVE_GAIN_REFUSED', garage(eq=[shelf(type='Peaking', gain_db=30)]))

    def test_shelf_q(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.refused('SHELF_Q_TOO_HIGH', garage(eq=[shelf(type=kind, q=0.7072)]))
        engine.analyze(garage(eq=[shelf(q=0.7071), shelf(type='Peaking', q=5)]))

    def test_limiter(self):
        for value in (-12.1, -0.09, 0, 1):
            self.refused('LIMITER_OUT_OF_RANGE', garage(limiter_dbfs=value))
        for value in (-12, -0.1):
            self.assertEqual(engine.dsp_config(garage(limiter_dbfs=value))['lint']['verdict'], 'pass')

    def test_non_finite(self):
        for value in (math.nan, math.inf, -math.inf, 10 ** 400):
            for profile in (garage(temp_c=value), garage(gain_db=value), garage(limiter_dbfs=value),
                            garage(subs=[at(value, 1, 1)]), garage(eq=[shelf(q=value)]),
                            garage(room={**garage()['room'], 'length_m': value})):
                self.refused('NON_FINITE_NUMBER', profile)

    def test_not_a_number(self):
        for value in (True, '6', None, [], {}):
            self.refused('INVALID_NUMBER', garage(temp_c=value))

    def test_unknown_and_missing_fields(self):
        self.refused('UNKNOWN_FIELD', garage(boost=1))
        self.refused('UNKNOWN_FIELD', garage(subs=[{**at(1, 1, 1), 'w': 1}]))
        self.refused('UNKNOWN_FIELD', garage(eq=[shelf(gain=1)]))
        self.refused('MISSING_FIELD', garage(seats=[{'x': 1, 'y': 1}]))
        self.refused('MISSING_FIELD', {'room': garage()['room']})

    def test_wrong_shapes(self):
        for profile in (None, [], garage(subs={}), garage(room=[]), garage(eq=[shelf(type='Notch')]),
                        garage(label='a\nb'), garage(eq=[shelf()] * 9)):
            self.refused('INVALID_INPUT', profile)

    def test_unknown_preset(self):
        for name in ('nope', '', None):
            with self.assertRaises(engine.RoomModeError) as caught:
                engine.get_preset(name)
            self.assertEqual(caught.exception.code, 'UNKNOWN_PRESET')


class Dsp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = {name: engine.dsp_config(engine.get_preset(name)) for name in SAFE}

    def test_linter_is_silent_on_every_safe_preset(self):
        for name, report in self.reports.items():
            lint = lint_dsp_config(report['config'])
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []), name)

    def test_yaml_is_the_linted_configuration(self):
        for report in self.reports.values():
            body = report['yaml'].split('---\n', 1)[1]
            self.assertEqual(body.rstrip('\n'), engine.to_yaml(report['config']))

    def test_yaml_parses_back(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML is not installed')
        for report in self.reports.values():
            self.assertEqual(yaml.safe_load(report['yaml']), report['config'])

    def test_cuts_only(self):
        for report in self.reports.values():
            self.assertTrue(1 <= len(report['eq_cuts']) <= 3)
            for cut in report['eq_cuts']:
                self.assertTrue(-engine.MAX_CUT_DB <= cut['gain_db'] < 0)
                self.assertTrue(20 < cut['freq_hz'] < 150)

    def test_no_cut_is_centred_in_a_null(self):
        for name, report in self.reports.items():
            day = engine.validate_profile(engine.get_preset(name))
            curves = engine._Room(day['room'], day['temp_c'], day['modal_q']).levels(day['subs'], day['seats'])
            for cut in report['eq_cuts']:
                index = engine.FREQUENCIES_HZ.index(cut['freq_hz'])
                for levels in curves:
                    self.assertGreaterEqual(levels[index] - statistics.median(levels), 3.0)

    def test_response_never_rises_above_zero(self):
        for report in self.reports.values():
            for value in analyze_chain_response(report['config'])['channels'][0]['magnitude_db']:
                self.assertLessEqual(value, 1e-6)

    def test_cuts_make_the_level_more_even(self):
        for report in self.reports.values():
            self.assertLess(report['std_db_after_eq'], report['std_db'])

    def test_limiter_is_last(self):
        for report in self.reports.values():
            names = report['config']['pipeline'][-1]['names']
            self.assertEqual(names[-1], 'output_limiter')
            limit = report['config']['filters']['output_limiter']['parameters']['clip_limit']
            self.assertTrue(-12.0 <= limit <= -0.1)

    def test_own_eq_and_trim(self):
        report = engine.dsp_config(garage(eq=[shelf()], gain_db=-3))
        self.assertEqual(report['config']['pipeline'][0]['names'][:2], ['output_trim', 'mode_cut_1'])
        self.assertEqual(report['config']['filters']['mode_cut_1']['parameters']['type'], 'Lowshelf')
        self.assertEqual(lint_dsp_config(report['config'])['warnings'], [])

    def test_flat_response_gets_no_cut(self):
        self.assertEqual(engine.find_cuts([[0.0] * 261], []), [])

    def test_a_peak_of_one_seat_only_gets_no_cut(self):
        peak = [0.0] * 261
        peak[100] = 9.0
        self.assertEqual(engine.find_cuts([peak, [0.0] * 261], []), [])
        self.assertEqual(engine.find_cuts([peak, peak], [])[0]['freq_hz'], 70.0)

    def test_placeholders(self):
        self.assertIn('hw:PLAYBACK_PLACEHOLDER', self.reports[SQUARE]['yaml'])

    def test_scalars(self):
        self.assertEqual(engine.to_yaml({'a': 1e-05, 'b': True, 'c': ['x: y', 2]}),
                         'a: 0.00001\nb: true\nc: ["x: y", 2]')


class Cli(unittest.TestCase):
    def test_list_presets(self):
        code, out, err = run('--list-presets')
        self.assertEqual((code, out.split(), err), (0, [*SAFE, *UNSAFE], ''))

    def test_safe_presets_as_json(self):
        keys = {'preset', 'room', 'speed_of_sound', 'mode_counts', 'modes', 'degenerate_clusters', 'warnings', 'seats',
                'std_db', 'peak_to_dip_db', 'worst_null_db', 'seat_spread_db', 'placement_ranking',
                'recommended_placement', 'recommendation', 'eq_cuts', 'null_note'}
        for name in SAFE:
            code, out, err = run('--preset', name, '--json')
            report = json.loads(out)
            self.assertEqual((code, err, report['preset'], report['ok']), (0, '', name, True))
            self.assertLessEqual(keys, set(report))
            self.assertEqual(sum(report['mode_counts'][kind] for kind in ('axial', 'tangential', 'oblique')),
                             report['mode_counts']['total'])

    def test_safe_presets_as_yaml(self):
        for name in SAFE:
            code, out, err = run('--preset', name, '--emit-yaml')
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(out, engine.dsp_config(engine.get_preset(name))['yaml'])

    def test_default_preset(self):
        self.assertEqual(run(), run('--preset', SQUARE))

    def test_unsafe_presets(self):
        for name, error in UNSAFE.items():
            for mode in ((), ('--json',), ('--emit-yaml',)):
                code, out, err = run('--preset', name, *mode)
                self.assertEqual(code, 2)
                self.assertIn(error, err)
                if mode == ('--json',):
                    self.assertEqual(json.loads(out)['error']['code'], error)
                else:
                    self.assertEqual(out, '')

    def test_invalid_arguments(self):
        for args in (('--nope',), ('--preset',), ('--preset', 'nope'), ('--preset', ''), ('--json', '--emit-yaml'),
                     ('extra',), ('--list-presets', '--preset', SQUARE)):
            code, out, err = run(*args)
            self.assertEqual((code, out), (2, ''), args)
            self.assertTrue(err.startswith('error: '))

    def test_input_from_stdin(self):
        code, out, _ = run('--input', '-', '--json', stdin=json.dumps(garage()))
        self.assertEqual((code, json.loads(out)['preset']), (0, None))

    def test_every_hard_limit_exits_2(self):
        room = garage()['room']
        for error, values in (
                ('ROOM_DIMENSION_INVALID', {'room': {**room, 'length_m': 0}}),
                ('SUB_OUTSIDE_ROOM', {'subs': [at(7, 1, 1)]}), ('SEAT_OUTSIDE_ROOM', {'seats': [at(1, 6, 1)]}),
                ('SUB_COUNT_INVALID', {'subs': []}), ('SEAT_COUNT_INVALID', {'seats': []}),
                ('TEMPERATURE_OUT_OF_RANGE', {'temp_c': 71}), ('NULL_BOOST_REFUSED', {'allow_null_boost_eq': True}),
                ('POSITIVE_GAIN_REFUSED', {'gain_db': 1}), ('SHELF_Q_TOO_HIGH', {'eq': [shelf(q=1)]}),
                ('LIMITER_OUT_OF_RANGE', {'limiter_dbfs': 0}), ('NON_FINITE_NUMBER', {'temp_c': math.nan}),
                ('UNKNOWN_FIELD', {'volume': 1})):
            code, out, err = run('--input', '-', '--json', stdin=json.dumps(garage(**values)))
            self.assertEqual((code, json.loads(out)['error']['code']), (2, error))
            self.assertIn(error, err)

    def test_bad_input_files(self):
        for text in ('', '{', '{"room":1,"room":2}', '[' * 60000, ' ' * 70000):
            self.assertEqual(run('--input', '-', stdin=text)[0], 2)
        self.assertEqual(run('--input', 'does/not/exist.json')[0], 2)


class Repository(unittest.TestCase):
    def test_runner_lists_the_file_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'room_mode_placement_engine.py'"), 1)

    def test_only_the_standard_library(self):
        text = Path(engine.__file__).read_text(encoding='utf-8')
        names = set(re.findall(r'^(?:import|from) ([\w.]+)', text, re.M))
        self.assertEqual(names, {'argparse', 'copy', 'decimal', 'json', 'math', 'operator', 'os', 'statistics', 'sys',
                                 '.dsp_linter'})

    def test_guide_links_resolve(self):
        links = re.findall(r'\]\(([^)#]+)(?:#[^)]*)?\)', GUIDE.read_text(encoding='utf-8'))
        self.assertTrue(links)
        for link in links:
            self.assertNotIn('://', link)
            self.assertTrue((GUIDE.parent / link).exists(), link)

    def test_guide_outputs_are_real(self):
        blocks = re.findall(r'```sh\n(python3 -m [^\n]*)\n```\n\n```(?:text|yaml|json)\n(.*?)```',
                            GUIDE.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, shown in blocks:
            command, echo, _ = command.partition('; echo "exit $?"')
            code, out, err = run(*shlex.split(command)[3:])
            self.assertEqual(out + err + (f'exit {code}\n' if echo else ''), shown, command)

    def test_guide_input_example_works(self):
        text = re.search(r'```json\n(\{.*?)```', GUIDE.read_text(encoding='utf-8'), re.S).group(1)
        self.assertTrue(engine.analyze(json.loads(text))['ok'])

    def test_guide_names_every_preset_and_code(self):
        text = GUIDE.read_text(encoding='utf-8')
        codes = set(re.findall(r"'([A-Z]+(?:_[A-Z]+)+)'", Path(engine.__file__).read_text(encoding='utf-8')))
        places = [f'{kind}_{what}' for kind in ('SUB', 'SEAT') for what in ('OUTSIDE_ROOM', 'COUNT_INVALID')]
        for name in (*SAFE, *UNSAFE, *PLACEMENTS, *codes, *places):
            self.assertIn(name, text)


if __name__ == '__main__':
    unittest.main()
