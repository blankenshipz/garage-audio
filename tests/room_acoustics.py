"""Room modes, SBIR, the classification of peaks and dips, placement and the command.

Standard library only, on temporary directories. No device, sound or network.
"""
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import random
import re
import tempfile
import unittest

from garage_audio import cli
from garage_audio import room_acoustics as ra

ROOT = Path(__file__).resolve().parents[1]
GRID = [20 * 2 ** (i / 24) for i in range(240)]  # 20 Hz to about 19.9 kHz, 24 points per octave
BAD_NUMBERS = (math.nan, math.inf, -math.inf, True, '4', None, [4], 10 ** 400)
# Written in pieces, so that this file does not match its own patterns.
HOST_SPECIFIC = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/d' r'ev/|/ho' r'me/|/Use' r'rs/|\.ts\.n' r'et|\.loc' r'al\b')


def response(*bumps, level=80.0, freqs=GRID):
    """A flat response with Gaussian bumps in log frequency: (centre Hz, height dB, width in octaves)."""
    return [level + sum(height * math.exp(-.5 * (math.log2(freq / centre) / width) ** 2)
                        for centre, height, width in bumps) for freq in freqs]


ROOM = ra.analyze_room_modes(6, 4, 3)
SBIR = ra.analyze_sbir(0.6, 1.0)   # nulls at 142.92 and 85.75 Hz


def classify(*bumps, room=ROOM, sbir=SBIR, **options):
    return ra.classify_measurement_features(GRID, response(*bumps), room_analysis=room, sbir_analysis=sbir, **options)


class Base(unittest.TestCase):
    def refused(self, function, *args, code='invalid_argument', **kwargs):
        with self.assertRaises(ra.RoomAcousticsError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return str(caught.exception)

    def assert_safe(self, result):
        for item in result['features']:
            if item['kind'] == 'dip':
                self.assertIs(item['do_not_boost'], True, item)
                self.assertIn(item['action'], ('reposition_only', 'investigate_or_reposition'))
                self.assertIn('not boost', item['guidance'])
            else:
                self.assertIn(item['action'], ('cut_only_peq_candidate', 'inspect'))
            if item['classification'] in ('sbir_null', 'modal_null'):
                self.assertEqual(item['action'], 'reposition_only')


class Units(Base):
    def test_feet_to_meters(self):
        self.assertAlmostEqual(ra.feet_to_meters(10), 3.048)

    def test_meters_to_feet(self):
        self.assertAlmostEqual(ra.meters_to_feet(3.048), 10)

    def test_round_trip(self):
        self.assertAlmostEqual(ra.meters_to_feet(ra.feet_to_meters(17.3)), 17.3)

    def test_bad_values(self):
        for value in BAD_NUMBERS:
            with self.subTest(str(value)[:9]):
                self.refused(ra.feet_to_meters, value)
                self.refused(ra.meters_to_feet, value)


class Modes(Base):
    def mode(self, *indices, room=ROOM):
        return next(mode for mode in room['modes'] if mode['indices'] == list(indices))

    def test_axial_modes(self):
        for indices, length in (((1, 0, 0), 6), ((0, 1, 0), 4), ((0, 0, 1), 3)):
            self.assertAlmostEqual(self.mode(*indices)['frequency_hz'], 343 / (2 * length), delta=.0051)

    def test_harmonics(self):
        self.assertAlmostEqual(self.mode(3, 0, 0)['frequency_hz'], 85.75, delta=.0051)

    def test_tangential_and_oblique_frequencies(self):
        self.assertAlmostEqual(self.mode(1, 1, 0)['frequency_hz'], 171.5 * math.hypot(1 / 6, 1 / 4), delta=.0051)
        self.assertAlmostEqual(self.mode(2, 1, 1)['frequency_hz'], 171.5 * math.hypot(2 / 6, 1 / 4, 1 / 3), delta=.0051)

    def test_kinds_and_axes(self):
        for indices, kind, axis in (((2, 0, 0), 'axial', 'length'), ((0, 1, 0), 'axial', 'width'),
                                    ((0, 0, 2), 'axial', 'height'), ((1, 0, 1), 'tangential', None),
                                    ((1, 1, 1), 'oblique', None)):
            mode = self.mode(*indices)
            self.assertEqual((mode['kind'], mode['axis']), (kind, axis))

    def test_label(self):
        self.assertEqual(ROOM['modes'][0]['label'], '(1,0,0)')

    def test_sorted_by_frequency_then_indices(self):
        for room in (ROOM, ra.analyze_room_modes(4, 4, 4)):
            keys = [(mode['frequency_hz'], mode['indices']) for mode in room['modes']]
            self.assertEqual(keys, sorted(keys))

    def test_complete_against_brute_force(self):
        expected = {(x, y, z) for x in range(12) for y in range(9) for z in range(7)
                    if 0 < 171.5 * math.sqrt((x / 6) ** 2 + (y / 4) ** 2 + (z / 3) ** 2) <= 300}
        self.assertEqual({tuple(mode['indices']) for mode in ROOM['modes']}, expected)
        self.assertEqual((ROOM['mode_count'], sum(ROOM['mode_counts'].values())), (len(expected),) * 2)

    def test_cutoff_is_inclusive(self):
        room = ra.analyze_room_modes(5, 4, 3, speed_of_sound_mps=350, max_freq_hz=35)
        self.assertEqual([mode['label'] for mode in room['modes']], ['(1,0,0)'])

    def test_no_mode_below_the_limit(self):
        room = ra.analyze_room_modes(3, 2.5, 2, max_freq_hz=20)
        self.assertEqual((room['mode_count'], room['modes'], room['bonello']['passes']), (0, [], None))
        self.assertAlmostEqual(room['lowest_mode_hz'], 57.17)

    def test_speed_of_sound(self):
        self.assertEqual(ra.analyze_room_modes(5, 4, 3, speed_of_sound_mps=350)['modes'][0]['frequency_hz'], 35)

    def test_bad_dimensions(self):
        for value in (*BAD_NUMBERS, 0, -3, .99, 50.1):
            for position in range(3):
                with self.subTest(str(value)[:9], position=position):
                    room = [6, 4, 3]
                    room[position] = value
                    self.refused(ra.analyze_room_modes, *room)

    def test_bad_options(self):
        for name, values in (('max_freq_hz', (0, 19, 1001)), ('speed_of_sound_mps', (0, 299, 401)),
                             ('rt60_s', (0, -1, 11))):
            for value in values + tuple(bad for bad in BAD_NUMBERS if bad is not None):
                with self.subTest(name, value=str(value)[:9]):
                    self.assertIn(name, self.refused(ra.analyze_room_modes, 6, 4, 3, **{name: value}))

    def test_large_room_is_truncated_but_counted(self):
        room = ra.analyze_room_modes(30, 20, 10, max_freq_hz=200)
        self.assertTrue(room['modes_truncated'])
        self.assertEqual(len(room['modes']), ra.MAX_LISTED_MODES)
        self.assertGreater(room['mode_count'], ra.MAX_LISTED_MODES)

    def test_too_many_modes(self):
        self.assertIn('lower limit', self.refused(ra.analyze_room_modes, 50, 50, 50, max_freq_hz=1000))


class RoomHealth(Base):
    def test_cube(self):
        room = ra.analyze_room_modes(4, 4, 4)
        self.assertEqual(len(room['ratio_warnings']), 3)
        self.assertEqual(room['degenerate_modes'][0]['modes'], ['(0,0,1)', '(0,1,0)', '(1,0,0)'])
        self.assertTrue(room['axial_clusters'][0]['coincident'])
        self.assertFalse(room['ratios']['in_bolt_area'])
        self.assertFalse(room['ratios']['meets_walker_criterion'])

    def test_length_twice_the_height(self):
        self.assertEqual([(item['dimensions'], item['whole_number'], item['exact']) for item in ROOM['ratio_warnings']],
                         [(['length', 'height'], 2, True)])
        self.assertIn(['(0,0,1)', '(2,0,0)'], [pair['modes'] for pair in ROOM['axial_clusters'] if pair['coincident']])

    def test_width_like_height(self):
        warning, = ra.analyze_room_modes(7.3, 3, 2.95)['ratio_warnings']
        self.assertEqual((warning['dimensions'], warning['exact']), (['width', 'height'], False))
        self.assertIn('about the same as height', warning['message'])

    def test_clusters_are_close_and_on_different_axes(self):
        for pair in ROOM['axial_clusters']:
            low, high = pair['frequencies_hz']
            self.assertLessEqual(high / low, 1.0502)
            self.assertNotEqual(*pair['axes'])

    def test_good_ratio_has_no_ratio_warning(self):
        room = ra.analyze_room_modes(2.33 * 2.6, 1.6 * 2.6, 2.6)
        self.assertEqual(room['ratio_warnings'], [])
        self.assertTrue(room['ratios']['in_bolt_area'])

    def test_known_good_ratios_are_in_the_bolt_area(self):
        for x, y in ((1.14, 1.39), (1.28, 1.54), (1.6, 2.33), (1.4, 1.9), (1.5, 2.5)):
            with self.subTest((x, y)):
                self.assertTrue(ra.analyze_room_modes(2.5 * y, 2.5 * x, 2.5)['ratios']['in_bolt_area'])

    def test_known_bad_ratios_are_outside(self):
        for x, y in ((1, 1), (1, 2), (2, 2), (1, 1.5), (3, 4)):
            with self.subTest((x, y)):
                self.assertFalse(ra.analyze_room_modes(2.5 * y, 2.5 * x, 2.5)['ratios']['in_bolt_area'])

    def test_ratio_does_not_depend_on_the_order(self):
        self.assertEqual(ra.analyze_room_modes(3, 6, 4)['ratios'], ROOM['ratios'])
        self.assertEqual(ROOM['ratios']['normalized'], [1, 1.333, 2])

    def test_bonello_counts(self):
        for band in ROOM['bonello']['bands']:
            count = sum(band['low_hz'] <= mode['frequency_hz'] < band['high_hz'] for mode in ROOM['modes'])
            self.assertEqual(band['mode_count'], count, band)
            self.assertLessEqual(band['high_hz'], 300)
        self.assertEqual(ROOM['bonello']['bands'][0]['mode_count'], 1)

    def test_bonello_failures(self):
        bonello = ra.analyze_room_modes(4, 4, 4)['bonello']
        counts = [band['mode_count'] for band in bonello['bands']]
        falls = [high for low, high in zip(bonello['bands'], bonello['bands'][1:])
                 if high['mode_count'] < low['mode_count']]
        self.assertTrue(falls, counts)
        self.assertFalse(bonello['passes'])
        self.assertEqual([band['center_hz'] for band in bonello['failing_bands']], [b['center_hz'] for b in falls])

    def test_bonello_passes(self):
        bonello = ra.analyze_room_modes(6.1, 3.96, 2.74)['bonello']
        self.assertEqual((bonello['passes'], bonello['failing_bands']), (True, []))

    def test_schroeder_default(self):
        self.assertEqual(ROOM['schroeder'], {'frequency_hz': round(2000 * math.sqrt(.5 / 72), 2), 'rt60_s': .5,
                                             'rt60_source': 'default_estimate'})

    def test_schroeder_given(self):
        self.assertEqual(ra.analyze_room_modes(6, 4, 3, rt60_s=.72)['schroeder'],
                         {'frequency_hz': 200, 'rt60_s': .72, 'rt60_source': 'given'})

    def test_json_and_determinism(self):
        self.assertEqual(json.loads(json.dumps(ROOM, allow_nan=False)), ROOM)
        self.assertEqual(json.dumps(ra.analyze_room_modes(6, 4, 3)), json.dumps(ROOM))


class Sbir(Base):
    def test_formulas(self):
        for distance in (.3, .857, 2):
            item, = ra.analyze_sbir(distance)['boundaries']
            self.assertAlmostEqual(item['null_hz'], 343 / (4 * distance), delta=.0051)
            self.assertAlmostEqual(item['reinforcement_hz'], 343 / (2 * distance), delta=.0051)

    def test_all_boundaries_in_order(self):
        report = ra.analyze_sbir(.5, .8, 1.1, 1.6)
        self.assertEqual([item['boundary'] for item in report['boundaries']],
                         ['front_wall', 'side_wall', 'floor', 'ceiling'])
        self.assertEqual(report['coincidences'], [])

    def test_speed(self):
        self.assertEqual(ra.analyze_sbir(1, speed_of_sound_mps=340)['boundaries'][0]['null_hz'], 85)

    def test_equal_distances(self):
        report = ra.analyze_sbir(.8, .8)
        self.assertEqual(report['coincidences'][0]['boundaries'], ['front_wall', 'side_wall'])
        self.assertIn('asymmetric', report['warnings'][0])

    def test_five_percent(self):
        self.assertEqual(len(ra.analyze_sbir(1, 1.05)['coincidences']), 1)
        self.assertEqual(ra.analyze_sbir(1, 1.06)['coincidences'], [])

    def test_coincidence_of_other_boundaries(self):
        self.assertEqual([item['boundaries'] for item in ra.analyze_sbir(.5, None, 1, 1.02)['coincidences']],
                         [['floor', 'ceiling']])

    def test_bad_values(self):
        self.assertRaises(TypeError, ra.analyze_sbir)
        for value in (*BAD_NUMBERS, 0, -1, .04, 51):
            with self.subTest(str(value)[:9]):
                self.refused(ra.analyze_sbir, value)
                if value is not None:
                    self.refused(ra.analyze_sbir, 1, value)
                    self.refused(ra.analyze_sbir, 1, None, value)
                    self.refused(ra.analyze_sbir, 1, speed_of_sound_mps=value)


class Classification(Base):
    def one(self, *bumps, **options):
        result = classify(*bumps, **options)
        self.assert_safe(result)
        self.assertEqual(len(result['features']), 1, result['features'])
        return result['features'][0]

    def test_flat_and_sloped_responses_have_no_features(self):
        self.assertEqual(classify()['features'], [])
        slope = [80 - 6 * math.log2(freq / 20) for freq in GRID]
        roll_off = [80 - 24 * max(0, math.log2(45 / freq)) for freq in GRID]
        for levels in (slope, roll_off):
            self.assertEqual(ra.classify_measurement_features(GRID, levels)['features'], [])

    def test_room_mode_peak(self):
        item = self.one((42.9, 8, .1))
        self.assertEqual((item['classification'], item['action'], item['do_not_boost']),
                         ('room_mode_peak', 'cut_only_peq_candidate', False))
        self.assertEqual((item['match']['label'], item['match']['kind'], item['confidence']),
                         ('(0,1,0)', 'axial', 'high'))
        self.assertAlmostEqual(item['frequency_hz'], 42.9, delta=1)
        self.assertAlmostEqual(item['relative_db'], 8, delta=.5)
        self.assertGreater(item['prominence_db'], 7)

    def test_peak_on_a_bass_roll_off(self):
        levels = [level - 24 * max(0, math.log2(40 / freq)) for level, freq in zip(response((28.6, 8, .08)), GRID)]
        item, = ra.classify_measurement_features(GRID, levels, room_analysis=ROOM)['features']
        self.assertEqual(item['match']['label'], '(1,0,0)')

    def test_sbir_null(self):
        item = self.one((142.92, -10, .08))
        self.assertEqual((item['classification'], item['action'], item['do_not_boost']),
                         ('sbir_null', 'reposition_only', True))
        self.assertEqual((item['match']['boundary'], item['match']['distance_m']), ('front_wall', .6))

    def test_modal_null(self):
        item = self.one((42.9, -10, .08))
        self.assertEqual((item['classification'], item['action'], item['do_not_boost']),
                         ('modal_null', 'reposition_only', True))
        self.assertEqual(item['match']['label'], '(0,1,0)')

    def test_boundary_wins_a_draw(self):
        # The third length mode and the null of the side wall are both at 85.75 Hz.
        freqs = sorted({*GRID, 85.75})
        levels = response((85.75, -10, .08), freqs=freqs)
        item, = ra.classify_measurement_features(freqs, levels, room_analysis=ROOM, sbir_analysis=SBIR)['features']
        self.assertEqual(item['classification'], 'sbir_null')
        self.assertIn('(3,0,0)', [match.get('label') for match in item['other_matches']])

    def test_axial_beats_oblique(self):
        modes = [{'label': '(1,1,1)', 'kind': 'oblique', 'axis': None, 'frequency_hz': 100.0},
                 {'label': '(9,0,0)', 'kind': 'axial', 'axis': 'length', 'frequency_hz': 102.0}]
        item = self.one((100, 9, .08), room={'modes': modes, 'schroeder': {'frequency_hz': 200}})
        self.assertEqual(item['match']['kind'], 'axial')

    def test_unexplained_peak(self):
        item = self.one((900, 8, .1))
        self.assertEqual((item['classification'], item['action'], item['match'], item['confidence']),
                         ('unexplained_peak', 'inspect', None, 'none'))

    def test_unexplained_dip(self):
        item = self.one((900, -8, .1))
        self.assertEqual((item['classification'], item['action'], item['do_not_boost']),
                         ('unexplained_dip', 'investigate_or_reposition', True))

    def test_reinforcement_is_named(self):
        item = self.one((285.8, 8, .08))
        self.assertEqual((item['classification'], item['match']['type']), ('unexplained_peak', 'sbir_reinforcement'))
        self.assertIn('reinforcement of the front wall', item['guidance'])

    def test_no_modes_above_the_schroeder_frequency(self):
        self.assertEqual(self.one((230, 8, .08))['classification'], 'unexplained_peak')

    def test_without_analyses(self):
        result = classify((42.9, 8, .1), (142.9, -10, .08), room=None, sbir=None)
        self.assertEqual([item['classification'] for item in result['features']], ['unexplained_peak', 'unexplained_dip'])
        self.assertEqual(len(result['notes']), 2)

    def test_mixture_and_counts(self):
        result = classify((42.9, 8, .08), (85.75, -9, .08), (142.9, -10, .08), (900, 7, .1))
        self.assert_safe(result)
        self.assertEqual(result['counts'], {'room_mode_peak': 1, 'sbir_null': 2, 'modal_null': 0,
                                            'unexplained_peak': 1, 'unexplained_dip': 0})

    def test_every_dip_is_protected_on_rough_input(self):
        numbers = random.Random(7)
        dips = 0
        for _ in range(20):
            result = ra.classify_measurement_features(GRID, [numbers.uniform(-20, 20) for _ in GRID],
                                                      room_analysis=ROOM, sbir_analysis=SBIR)
            self.assert_safe(result)
            dips += sum(item['kind'] == 'dip' for item in result['features'])
        self.assertGreater(dips, 100)

    def test_thresholds(self):
        self.assertEqual(classify((42.9, 2.5, .1), (142.9, -3.5, .1))['features'], [])
        self.assertEqual(len(classify((42.9, 2.5, .1), (142.9, -3.5, .1), peak_threshold_db=2,
                                      dip_threshold_db=-3)['features']), 2)

    def test_level_does_not_matter(self):
        low = ra.classify_measurement_features(GRID, response((42.9, 8, .1), level=-30), room_analysis=ROOM)
        self.assertEqual(low['features'][0]['classification'], 'room_mode_peak')

    def test_input_formats_agree(self):
        levels = response((42.9, 8, .1), (142.9, -10, .08))
        expected = ra.classify_measurement_features(GRID, levels, room_analysis=ROOM)
        bands = [{'freq_hz': freq, 'db': db} for freq, db in zip(GRID, levels)]
        for value in ({'freqs_hz': GRID, 'db': levels}, {'bands': bands, 'label': 'Garage'}):
            self.assertEqual(ra.classify_measurement_features(value, room_analysis=ROOM), expected)
        self.assertEqual(ra.classify_measurement_features(tuple(GRID), tuple(levels), room_analysis=ROOM), expected)

    def test_bad_measurements(self):
        for value in (None, [], {}, {'bands': [1]}, {'freqs_hz': [20, 30], 'db': [1, 2]}, GRID,
                      {'freqs_hz': [30, 20, 40], 'db': [1, 2, 3]}, {'freqs_hz': [20, 30, 40], 'db': [1, math.nan, 3]},
                      {'freqs_hz': [20, 30, 40], 'db': [1, 2]}, {'freqs_hz': [5000, 6000, 7000], 'db': [1, 2, 3]}):
            with self.subTest(str(value)[:40]):
                self.refused(ra.classify_measurement_features, value, code='invalid_measurement')
        self.refused(ra.classify_measurement_features, {'freqs_hz': GRID}, GRID, code='invalid_measurement')

    def test_bad_options(self):
        levels = response()
        for value in (*BAD_NUMBERS, 0, -3):
            self.refused(ra.classify_measurement_features, GRID, levels, peak_threshold_db=value)
        for value in (*BAD_NUMBERS, 0, 4):
            self.refused(ra.classify_measurement_features, GRID, levels, dip_threshold_db=value)
        for value in ([], {}, {'modes': 1}, 'room'):
            self.refused(ra.classify_measurement_features, GRID, levels, room_analysis=value)
            self.refused(ra.classify_measurement_features, GRID, levels, sbir_analysis=value)

    def test_coarse_measurement_is_noted(self):
        freqs = GRID[::8]
        notes = ra.classify_measurement_features(freqs, response(freqs=freqs), room_analysis=ROOM)['notes']
        self.assertTrue(any('1/6 octave' in note for note in notes))

    def test_deterministic_json_and_inputs_untouched(self):
        levels, room, sbir = response((42.9, 8, .1)), copy.deepcopy(ROOM), copy.deepcopy(SBIR)
        before = list(levels)
        results = [ra.classify_measurement_features(GRID, levels, room_analysis=room, sbir_analysis=sbir)
                   for _ in range(2)]
        self.assertEqual(json.dumps(results[0], allow_nan=False), json.dumps(results[1]))
        self.assertEqual((levels, room, sbir), (before, ROOM, SBIR))


class Placement(Base):
    def topic(self, name, *args, **options):
        report = ra.recommend_placement(*(args or (6, 4, 3)), **options)
        return next(item for item in report['suggestions'] if item['topic'] == name)

    def test_38_percent(self):
        item = self.topic('listening_position')
        self.assertEqual(item['values_m'], {'from_front_wall': 2.28, 'alternative_from_front_wall': 3.72})
        self.assertIn('38%', item['detail'])

    def test_bad_listening_positions(self):
        for position, words in ((3, 'middle'), (1.5, 'quarter point'), (4.5, 'three-quarter'), (5.8, 'close to a wall')):
            self.assertIn(words, self.topic('listening_position', listener_from_front_m=position)['problem'])
        self.assertIsNone(self.topic('listening_position', listener_from_front_m=2.28)['problem'])

    def test_asymmetry(self):
        item = self.topic('boundary_offsets', front_wall_m=.6, side_wall_m=.6)
        self.assertIn('coincide', item['problem'])
        values = item['values_m']
        self.assertGreaterEqual(max(values.values()) / min(values.values()), 1.25)

    def test_asymmetric_distances_are_kept(self):
        item = self.topic('boundary_offsets', front_wall_m=.6, side_wall_m=1)
        self.assertIsNone(item['problem'])
        self.assertIn('Keep', item['title'])

    def test_suggested_distances_always_differ(self):
        for width in (1, 2, 4, 10):
            for front in (None, .2, .5, 1, 3):
                for side in (None, .15, .9):
                    values = self.topic('boundary_offsets', 6, width, 3, front_wall_m=front, side_wall_m=side)['values_m']
                    if 'side_wall' in values:
                        self.assertGreaterEqual(max(values.values()) / min(values.values()), 1.24, (width, front, side))

    def test_problems_come_first(self):
        report = ra.recommend_placement(6, 4, 3, front_wall_m=.6, side_wall_m=.6)
        self.assertEqual(report['suggestions'][0]['topic'], 'boundary_offsets')
        self.assertEqual([item['priority'] for item in report['suggestions']], [1, 2, 3, 4])

    def test_one_sub(self):
        item = self.topic('subwoofer')
        self.assertIn('corner', item['title'])
        self.assertIn('near-field', item['detail'])

    def test_two_subs(self):
        item = self.topic('subwoofer', sub_count=2)
        self.assertIn('opposite walls', item['title'])
        self.assertEqual(item['options'][0]['positions'], [{'from_left_wall_m': 0, 'from_front_wall_m': 3},
                                                           {'from_left_wall_m': 4, 'from_front_wall_m': 3}])
        self.assertIn('diagonal', item['detail'])

    def test_more_subs(self):
        for count in (3, 4):
            self.assertEqual(len(self.topic('subwoofer', sub_count=count)['options'][0]['positions']), count)

    def test_speaker_spacing(self):
        item = self.topic('speaker_spacing', front_wall_m=.6, side_wall_m=1, listener_from_front_m=2.3)
        self.assertEqual(item['values_m'], {'speaker_spacing': 2, 'listener_to_speaker_line': 1.7})
        self.assertIsNone(item['problem'])
        self.assertIn('oe', item['title'])

    def test_predicted_nulls(self):
        self.assertIsNone(ra.recommend_placement(6, 4, 3)['predicted_sbir'])
        report = ra.recommend_placement(6, 4, 3, front_wall_m=.6, side_wall_m=1)
        self.assertEqual(report['predicted_sbir'], SBIR)
        self.assertIn('143 Hz (front wall', report['summary_markdown'])
        only_side = ra.recommend_placement(6, 4, 3, side_wall_m=1)['predicted_sbir']
        self.assertEqual([item['boundary'] for item in only_side['boundaries']], ['side_wall'])

    def test_summary_states_the_rule(self):
        self.assertIn('Nulls must not be boosted', ra.recommend_placement(6, 4, 3)['summary_markdown'])

    def test_bad_values(self):
        for options in ({'front_wall_m': 6}, {'side_wall_m': 4}, {'listener_from_front_m': 7}, {'front_wall_m': math.nan},
                        {'front_wall_m': 2, 'listener_from_front_m': 1.5}, {'sub_count': 0}, {'sub_count': 5},
                        {'sub_count': True}, {'sub_count': 1.0}):
            with self.subTest(options):
                self.refused(ra.recommend_placement, 6, 4, 3, **options)
        self.refused(ra.recommend_placement, 6, 4, 0)


class CommandLine(Base):
    ROOM = ('--length', 6, '--width', 4, '--height', 3)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()

    def run_cli(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['room-modes', *map(str, argv)])
            except SystemExit as stopped:
                code = stopped.code
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())
        return out.getvalue(), err.getvalue()

    def json_cli(self, *argv, status=0):
        return json.loads(self.run_cli(*argv, '--json', status=status)[0])

    def file(self, name, value):
        path = self.base / name
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def measurement(self):
        return self.file('measurement.json', {'freqs_hz': GRID, 'db': response((42.9, 8, .1), (142.9, -10, .08))})

    def test_analyze(self):
        report = self.json_cli('analyze', *self.ROOM)
        self.assertEqual(report, {'ok': True, 'room': ROOM, 'placement': ra.recommend_placement(6, 4, 3)})

    def test_analyze_options(self):
        report = self.json_cli('analyze', *self.ROOM, '--max-freq', 150, '--rt60', .4, '--speed-of-sound', 340,
                               '--front-wall', .6, '--side-wall', 1, '--listener', 2.3, '--subs', 2)
        self.assertEqual(report['room'], ra.analyze_room_modes(6, 4, 3, max_freq_hz=150, rt60_s=.4, speed_of_sound_mps=340))
        self.assertEqual(report['placement'], ra.recommend_placement(
            6, 4, 3, front_wall_m=.6, side_wall_m=1, listener_from_front_m=2.3, sub_count=2, speed_of_sound_mps=340))

    def test_analyze_text(self):
        text = self.run_cli('analyze', *self.ROOM)[0]
        for words in ('28.58 Hz  (1,0,0)', 'Schroeder frequency: 167 Hz', 'assumed', '38%', 'Never boost a null',
                      'cuts only'):
            self.assertIn(words, text)

    def test_feet(self):
        feet = self.json_cli('analyze', '--units', 'ft', '--length', 20, '--width', 13, '--height', 9, '--front-wall', 2)
        self.assertEqual(feet['room']['dimensions_m'], {'length': 6.096, 'width': 3.9624, 'height': 2.7432})
        self.assertEqual(feet['placement']['predicted_sbir']['boundaries'][0]['distance_m'], .6096)
        sbir = self.json_cli('sbir', '--units', 'ft', '--front-wall', 2, '--floor', 3)['sbir']
        self.assertEqual([item['distance_m'] for item in sbir['boundaries']], [.6096, .9144])

    def test_sbir(self):
        self.assertEqual(self.json_cli('sbir', '--front-wall', .6, '--side-wall', 1), {'ok': True, 'sbir': SBIR})
        text = self.run_cli('sbir', '--front-wall', .8, '--side-wall', .8)[0]
        self.assertIn('Warning', text)
        self.assertIn('Never boost a null', text)

    def test_classify(self):
        walls = ('--front-wall', .6, '--side-wall', 1)
        result = self.json_cli('classify', '--measurement', self.measurement(), *self.ROOM, *walls)['classification']
        self.assertEqual([item['classification'] for item in result['features']], ['room_mode_peak', 'sbir_null'])
        text = self.run_cli('classify', '--measurement', self.measurement(), *self.ROOM, *walls)[0]
        self.assertIn('reposition_only (do not boost)', text)
        self.assertIn('Nothing was applied', text)

    def test_classify_bands_and_thresholds(self):
        bands = [{'freq_hz': freq, 'db': db} for freq, db in zip(GRID, response((42.9, 8, .1), (142.9, -10, .08)))]
        path = self.file('bands.json', {'bands': bands})
        self.assertEqual(self.json_cli('classify', '--measurement', path)['classification']['feature_count'], 2)
        result = self.json_cli('classify', '--measurement', path, '--peak-threshold', 12, '--dip-threshold', '-12')
        self.assertEqual(result['classification']['features'], [])

    def test_unreadable_files_are_status_1(self):
        for path, code in ((self.base / 'missing', 'file_unreadable'), (self.base, 'file_unreadable'),
                           (self.file('bad', '{'), 'invalid_file'),
                           (self.file('big', ' ' * (ra.MAX_MEASUREMENT_BYTES + 1)), 'invalid_file')):
            with self.subTest(path.name):
                report = self.json_cli('classify', '--measurement', path, status=1)
                self.assertEqual((report['ok'], report['error']['code']), (False, code))
        out, err = self.run_cli('classify', '--measurement', self.base / 'missing', status=1)
        self.assertEqual(out, '')
        self.assertIn('[file_unreadable]', err)

    def test_refused_values_are_status_2(self):
        path = self.measurement()
        for argv in (('analyze', '--length', 0, '--width', 4, '--height', 3),
                     ('analyze', '--length', 'nan', '--width', 4, '--height', 3, '--units', 'ft'),
                     ('analyze', *self.ROOM, '--subs', 9), ('sbir', '--front-wall', 'inf'),
                     ('classify', '--measurement', path, '--length', 6), ('classify', '--measurement', path, '--rt60', .5),
                     ('classify', '--measurement', path, '--side-wall', 1),
                     ('classify', '--measurement', path, '--dip-threshold', 4)):
            with self.subTest(argv):
                self.assertEqual(self.json_cli(*argv, status=2)['error']['code'], 'invalid_argument')
        path = self.file('shape', '{}')
        self.assertEqual(self.json_cli('classify', '--measurement', path, status=2)['error']['code'],
                         'invalid_measurement')
        self.assertIn('[invalid_argument]', self.run_cli('sbir', '--front-wall', 0, status=2)[1])

    def test_usage_errors_are_status_2(self):
        for argv in ((), ('nothing',), ('analyze',), ('sbir',), ('classify',), ('sbir', '--front', 1),
                     ('sbir', '--front-wall', 'x'), ('sbir', '--front-wall', 1, '--units', 'cm')):
            self.run_cli(*argv, status=2)

    def test_help(self):
        self.assertIn('never boosted', ' '.join(self.run_cli('--help')[0].split()))

    def test_nothing_host_specific(self):
        texts = [self.run_cli('analyze', *self.ROOM, '--front-wall', .6, *extra)[0] for extra in ((), ('--json',))]
        texts += [self.run_cli('classify', '--measurement', self.measurement(), *self.ROOM, *extra)[0]
                  for extra in ((), ('--json',))]
        texts.append(self.run_cli('classify', '--measurement', self.base / 'missing', status=1)[1])
        for name in ('garage_audio/room_acoustics.py', 'tests/room_acoustics.py', 'docs/room-acoustics.md'):
            texts.append((ROOT / name).read_text())
        for text in texts:
            self.assertIsNone(HOST_SPECIFIC.search(text))
            self.assertNotIn(str(self.base), text)


if __name__ == '__main__':
    unittest.main()
