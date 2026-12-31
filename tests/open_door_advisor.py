"""The open door advisor: driveway coverage, neighbor spill, validation, audit and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/open_door_advisor.py.
"""
import ast
import contextlib
import copy
import inspect
import io
import itertools
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import open_door_advisor as oda

PAGE = ROOT / 'docs/open-door-advisor.md'
MODULE = ROOT / 'garage_audio/open_door_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {}, {1: 2})

# Typed in here on their own.
COVER_LIMITS = {'length_m': (1, 50), 'width_m': (1, 50), 'height_m': (1, 50), 'door_width_m': (0.5, 50),
                'door_height_m': (0.5, 50), 'indoor_spl_dba': (30, 140), 'driveway_distance_m': (0.1, 1000),
                'target_driveway_spl_dba': (30, 130), 'headroom_db': (0, 60)}
SPILL_LIMITS = {'source_spl_dba': (30, 140), 'neighbor_distance_m': (0.1, 1000), 'bass_offset_dbc_minus_dba': (0, 40),
                'ordinance_limit_dba': (20, 120), 'source_reference_distance_m': (0.1, 100),
                'barrier_height_m': (0.1, 30), 'source_height_m': (0, 30), 'receiver_height_m': (0, 30),
                'source_to_barrier_m': (0.1, 1000)}
AIM = {'facing_outward': 0, 'side_wall': 5, 'facing_inward': 9}
ORDINANCE = {'daytime': 60, 'evening': 55, 'quiet_hours': 45}
COVER_FLAGS = {'amp_clipping_and_excursion_risk', 'low_headroom_margin', 'hearing_exposure_risk',
               'near_field_estimate'}
SPILL_FLAGS = {'exceeds_limit', 'tight_margin', 'low_frequency_excess', 'bass_dominated_at_neighbor',
               'barrier_ineffective'}
AUDIT_FIELDS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'audited_kind',
                'recomputed_ok', 'errors', 'warnings', 'safety_note'}
BOOST = re.compile(r'\+\s*\d|\bboost', re.IGNORECASE)

COVER = {'length_m': 6, 'width_m': 6, 'height_m': 2.7, 'door_width_m': 4.8, 'door_height_m': 2.1,
         'indoor_spl_dba': 85, 'driveway_distance_m': 8, 'target_driveway_spl_dba': 70, 'headroom_db': 12}
SPILL = {'source_spl_dba': 85, 'neighbor_distance_m': 20}
FENCE = {'barrier_height_m': 1.8, 'source_height_m': 1.0, 'receiver_height_m': 1.5, 'source_to_barrier_m': 5}
BIG_ROOM = {'width_m': 50, 'height_m': 50}


def cover(**changes):
    return oda.evaluate_open_door_coverage(**{**COVER, **changes})


def spill(**changes):
    return oda.evaluate_driveway_spill(**{**SPILL, **changes})


def fenced(**changes):
    return spill(**{**FENCE, **changes})


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def at(report, frequency):
    return next(band for band in report['barrier']['bands'] if band['frequency_hz'] == frequency)


def maekawa(fresnel):
    """The uncapped loss of a thin barrier."""
    x = math.sqrt(2 * math.pi * fresnel)
    return 5 + 20 * math.log10(x / math.tanh(x))


def spots(value, path=()):
    """(path, value) of everything inside."""
    for key, item in value.items() if isinstance(value, dict) else enumerate(value):
        yield (*path, key), item
        if isinstance(item, (dict, list)):
            yield from spots(item, (*path, key))


def put(root, path, value):
    for key in path[:-1]:
        root = root[key]
    root[path[-1]] = value


def remove(root, path):
    for key in path[:-1]:
        root = root[key]
    del root[path[-1]]


def altered(value):
    """Another value of the same type."""
    if type(value) is bool:
        return not value
    if type(value) in (int, float):
        return value + type(value)(1)
    if type(value) is str:
        return value + 'x'
    if value is None:
        return 0.0
    return type(value)() if value else type(value)([('x', 1)] if type(value) is dict else [1])


PLANS = (
    (oda.evaluate_open_door_coverage, COVER),                                                       # 0: warning
    (oda.evaluate_open_door_coverage, {**COVER, 'speaker_orientation': 'facing_inward'}),           # 1: clipping
    (oda.evaluate_open_door_coverage, {**COVER, 'target_driveway_spl_dba': 40, 'indoor_spl_dba': 70,
                                       'driveway_distance_m': 0.5}),                                # 2: reached, near
    (oda.evaluate_open_door_coverage, {**COVER, 'headroom_db': 4,
                                       'speaker_orientation': 'facing_outward'}),                   # 3: low margin
    (oda.evaluate_driveway_spill, {**SPILL, 'ordinance_limit_dba': 70}),                            # 4: pass
    (oda.evaluate_driveway_spill, {**SPILL, 'time_of_day': 'quiet_hours',
                                   'bass_offset_dbc_minus_dba': 20}),                               # 5: too loud
    (oda.evaluate_driveway_spill, {**SPILL, **FENCE, 'time_of_day': 'evening'}),                    # 6: fence
    (oda.evaluate_driveway_spill, {**SPILL, **FENCE, 'barrier_height_m': 0.5}),                     # 7: useless fence
    (oda.evaluate_driveway_spill, {**SPILL, **FENCE, 'source_spl_dba': 78, 'time_of_day': 'quiet_hours',
                                   'bass_offset_dbc_minus_dba': 15}),                               # 8: bass only
)


def plan(index):
    function, payload = PLANS[index]
    return copy.deepcopy(payload), function(**payload)


class Case(unittest.TestCase):
    maxDiff = None

    def refuses(self, function, code='invalid_argument', text='', **arguments):
        with self.assertRaises(oda.OpenDoorAdvisorError) as caught:
            function(**arguments)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(text, caught.exception.message)

    def near(self, value, expected, places=5):
        self.assertAlmostEqual(value, expected, places=places)


class CoverageValidationTests(Case):
    def test_not_a_number(self):
        for name in COVER_LIMITS:
            for odd in (*NOT_NUMBERS, None):
                with self.subTest(name=name, odd=str(odd)[:20]):
                    self.refuses(cover, text=name, **{name: odd})

    def test_the_limits_belong_to_the_range(self):
        for name, (low, high) in COVER_LIMITS.items():
            room = {'door_width_m': 1, 'door_height_m': 1}
            if name.startswith('door'):
                room = BIG_ROOM
            for value in (low, high):
                with self.subTest(name=name, value=value):
                    self.assertEqual(cover(**{**room, name: value})['inputs'][name], value)

    def test_out_of_range(self):
        for name, (low, high) in COVER_LIMITS.items():
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF), -1, 10 ** 30):
                with self.subTest(name=name, value=value):
                    self.refuses(cover, text=name, **{name: value})

    def test_unknown_orientation(self):
        for odd in ('', 'outward', 'FACING_OUTWARD', 'side_wall ', None, 0, True, ['side_wall'], {}):
            with self.subTest(odd=odd):
                self.refuses(cover, text='speaker_orientation', speaker_orientation=odd)

    def test_a_door_larger_than_the_garage(self):
        self.refuses(cover, 'conflicting_fields', 'door_width_m', door_width_m=6.01)
        self.refuses(cover, 'conflicting_fields', 'door_height_m', door_height_m=2.71)
        self.assertEqual(cover(door_width_m=6, door_height_m=2.7)['door_opening_fraction'], 1)

    def test_the_length_does_not_limit_the_door(self):
        self.assertEqual(cover(length_m=2)['predicted_driveway_spl_dba'], cover()['predicted_driveway_spl_dba'])

    def test_missing_and_unknown_arguments(self):
        for name in COVER:
            with self.subTest(name=name), self.assertRaises(TypeError):
                oda.evaluate_open_door_coverage(**without(COVER, name))
        with self.assertRaises(TypeError):
            cover(distance=3)

    def test_whole_numbers_and_floats_are_the_same(self):
        floats = {name: float(value) for name, value in COVER.items()}
        self.assertEqual(json.dumps(cover()), json.dumps(cover(**floats)))
        self.assertTrue(all(type(cover()['inputs'][name]) is float for name in COVER))


class SpillValidationTests(Case):
    def test_not_a_number(self):
        for name in SPILL_LIMITS:
            for odd in NOT_NUMBERS:
                with self.subTest(name=name, odd=str(odd)[:20]):
                    self.refuses(fenced, text=name, **{name: odd})

    def test_none_where_it_is_not_allowed(self):
        for name in ('source_spl_dba', 'neighbor_distance_m', 'bass_offset_dbc_minus_dba', 'time_of_day',
                     'source_reference_distance_m'):
            with self.subTest(name=name):
                self.refuses(spill, text=name, **{name: None})

    def test_none_where_it_is_allowed(self):
        self.assertEqual(spill(ordinance_limit_dba=None, **dict.fromkeys(FENCE)), spill())

    def test_the_limits_belong_to_the_range(self):
        for name, (low, high) in SPILL_LIMITS.items():
            for value in (low, high):
                room = {'neighbor_distance_m': 1000, 'source_to_barrier_m': 0.1, 'source_reference_distance_m': 0.1}
                if (name, value) == ('source_to_barrier_m', 1000):
                    continue        # a neighbor cannot be further away than the largest barrier distance
                if (name, value) == ('neighbor_distance_m', 0.1):
                    room = {**dict.fromkeys(FENCE), 'source_reference_distance_m': 0.1}
                with self.subTest(name=name, value=value):
                    self.assertEqual(fenced(**{**room, name: value})['inputs'][name], value)

    def test_out_of_range(self):
        for name, (low, high) in SPILL_LIMITS.items():
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF), -1, 10 ** 30):
                with self.subTest(name=name, value=value):
                    self.refuses(fenced, text=name, **{name: value})

    def test_unknown_time_of_day(self):
        for odd in ('', 'night', 'Daytime', 0, True, ['daytime'], {}, NAN):
            with self.subTest(odd=odd):
                self.refuses(spill, text='time_of_day', time_of_day=odd)

    def test_a_neighbor_nearer_than_the_reference(self):
        self.refuses(spill, 'conflicting_fields', 'neighbor_distance_m', neighbor_distance_m=0.9)
        self.refuses(spill, 'conflicting_fields', 'neighbor_distance_m', source_reference_distance_m=20.1)
        self.assertEqual(spill(source_reference_distance_m=20)['distance_attenuation_db'], 0)

    def test_a_barrier_that_is_not_nearer_than_the_neighbor(self):
        for value in (20, 20.5, 1000):
            with self.subTest(value=value):
                self.refuses(fenced, 'conflicting_fields', 'source_to_barrier_m', source_to_barrier_m=value)
        self.assertTrue(fenced(source_to_barrier_m=19.9)['barrier'])

    def test_a_partial_barrier(self):
        for count in (1, 2, 3):
            for names in itertools.combinations(FENCE, count):
                with self.subTest(names=names):
                    given = {name: FENCE[name] for name in names}
                    self.refuses(spill, 'missing_field', next(name for name in FENCE if name not in names), **given)

    def test_missing_and_unknown_arguments(self):
        for name in SPILL:
            with self.subTest(name=name), self.assertRaises(TypeError):
                oda.evaluate_driveway_spill(**without(SPILL, name))
        with self.assertRaises(TypeError):
            spill(fence=2)


class CoveragePhysicsTests(Case):
    def test_inverse_square(self):
        for distance in (1, 1.5, 3, 10, 77, 1000):
            with self.subTest(distance=distance):
                report = cover(driveway_distance_m=distance)
                self.near(report['distance_loss_db'], 20 * math.log10(distance))
                self.near(report['predicted_driveway_spl_dba'], 85 - 20 * math.log10(distance))

    def test_six_decibels_per_doubling(self):
        levels = [cover(driveway_distance_m=2 ** power)['predicted_driveway_spl_dba'] for power in range(9)]
        for first, second in zip(levels, levels[1:]):
            self.near(first - second, 20 * math.log10(2))

    def test_nearer_than_one_metre_is_never_a_gain(self):
        for distance in (0.1, 0.5, 0.999, 1):
            with self.subTest(distance=distance):
                report = cover(driveway_distance_m=distance)
                self.assertEqual(report['distance_loss_db'], 0)
                self.assertEqual(report['predicted_driveway_spl_dba'], 85)
        self.assertEqual(report['bay_reference_distance_m'], 1)

    def test_aim_losses(self):
        for name, loss in AIM.items():
            with self.subTest(name=name):
                report = cover(speaker_orientation=name)
                self.assertEqual(report['aim_loss_db'], loss)
                self.near(report['predicted_driveway_spl_dba'], 85 - 20 * math.log10(8) - loss)

    def test_door_fraction(self):
        self.near(cover()['door_opening_fraction'], 4.8 * 2.1 / (6 * 2.7))

    def test_bass_loss_by_hand(self):
        for width, height in ((0.5, 0.5), (2.4, 2.1), (6, 2.7)):
            with self.subTest(width=width):
                report = cover(door_width_m=width, door_height_m=height)
                self.near(report['bass_boundary_loss_db'], 3 + 3 * width * height / (6 * 2.7))
        self.assertEqual(report['bass_loss_below_hz'], 100)

    def test_bass_loss_is_three_to_six_decibels_and_increases(self):
        losses = [cover(**BIG_ROOM, door_width_m=side, door_height_m=side)['bass_boundary_loss_db']
                  for side in (0.5, 1, 5, 20, 40, 50)]
        self.assertEqual(losses, sorted(set(losses)))
        self.assertGreaterEqual(losses[0], 3)
        self.assertEqual(losses[-1], 6)

    def test_bass_loss_is_not_part_of_the_level(self):
        small, large = cover(door_width_m=1), cover(door_width_m=6)
        self.assertNotEqual(small['bass_boundary_loss_db'], large['bass_boundary_loss_db'])
        self.assertEqual(small['predicted_driveway_spl_dba'], large['predicted_driveway_spl_dba'])

    def test_required_gain_and_margin(self):
        for target, headroom, distance, aim in itertools.product((30, 60, 85, 130), (0, 6, 60), (0.5, 8, 100), AIM):
            with self.subTest(target=target, headroom=headroom, distance=distance, aim=aim):
                report = cover(target_driveway_spl_dba=target, headroom_db=headroom, driveway_distance_m=distance,
                               speaker_orientation=aim)
                self.near(report['required_gain_db'], max(0, target - report['predicted_driveway_spl_dba']))
                self.near(report['headroom_margin_db'], headroom - report['required_gain_db'])
                self.near(report['indoor_spl_at_target_dba'], 85 + report['required_gain_db'])
                self.assertIs(report['target_reached'], report['required_gain_db'] == 0)

    def test_clipping_risk_exactly_when_the_headroom_is_exceeded(self):
        seen = set()
        for target, headroom in itertools.product(range(60, 100, 5), (0, 5, 12, 30)):
            report = cover(target_driveway_spl_dba=target, headroom_db=headroom)
            risk = report['required_gain_db'] > headroom
            seen.add(risk)
            with self.subTest(target=target, headroom=headroom):
                self.assertIs(report['amp_clipping_and_excursion_risk'], risk)
                self.assertIs(report['safety_flags']['amp_clipping_and_excursion_risk'], risk)
                self.assertIs(report['ok'], not risk)
                self.assertEqual(report['status'], 'fail' if risk else 'warn')
        self.assertEqual(seen, {True, False})

    def test_exactly_at_the_headroom_is_allowed(self):
        near = {'driveway_distance_m': 1, 'target_driveway_spl_dba': 95}
        report = cover(**near, headroom_db=10)
        self.assertEqual((report['required_gain_db'], report['headroom_margin_db']), (10, 0))
        self.assertIs(report['ok'], True)
        self.assertTrue(report['safety_flags']['low_headroom_margin'])
        self.assertIs(cover(**near, headroom_db=9.999)['ok'], False)

    def test_low_headroom_margin(self):
        near = {'driveway_distance_m': 1, 'target_driveway_spl_dba': 95}
        for headroom, expected in ((9, False), (10, True), (12.9, True), (13, False)):
            with self.subTest(headroom=headroom):
                self.assertIs(cover(**near, headroom_db=headroom)['safety_flags']['low_headroom_margin'], expected)
        reached = cover(driveway_distance_m=1, target_driveway_spl_dba=60, headroom_db=0)
        self.assertIs(reached['safety_flags']['low_headroom_margin'], False)

    def test_hearing_exposure(self):
        quiet = {'driveway_distance_m': 1, 'target_driveway_spl_dba': 30}
        self.assertFalse(cover(**quiet, indoor_spl_dba=84.9)['safety_flags']['hearing_exposure_risk'])
        self.assertTrue(cover(**quiet, indoor_spl_dba=85)['safety_flags']['hearing_exposure_risk'])
        self.assertTrue(cover(indoor_spl_dba=75)['safety_flags']['hearing_exposure_risk'])   # by the required gain

    def test_near_field(self):
        self.assertTrue(cover(driveway_distance_m=4.7)['safety_flags']['near_field_estimate'])
        self.assertFalse(cover(driveway_distance_m=4.8)['safety_flags']['near_field_estimate'])

    def test_every_set_flag_has_a_warning(self):
        for index, text in ((1, 'the amplifier would clip'), (3, 'peaks may clip'), (0, 'harm hearing'),
                            (2, 'falls more slowly')):
            with self.subTest(text=text):
                self.assertIn(text, ' '.join(plan(index)[1]['warnings']))

    def test_a_clipping_plan_is_not_to_be_turned_up(self):
        self.assertIn('Do not turn the system up', ' '.join(plan(1)[1]['recommendations']))
        self.assertIn('Turn the speakers around', plan(1)[1]['recommendations'][0])


class SpillPhysicsTests(Case):
    def test_free_field(self):
        for distance, reference in itertools.product((10, 33, 250, 1000), (0.1, 1, 3, 10)):
            with self.subTest(distance=distance, reference=reference):
                report = spill(neighbor_distance_m=distance, source_reference_distance_m=reference)
                expected = 20 * math.log10(distance / reference)
                self.near(report['distance_attenuation_db'], expected)
                self.near(report['total_attenuation_db'], expected)
                self.near(report['neighbor_spl_dba'], 85 - expected)
                self.near(report['neighbor_low_frequency_spl_dbc'], 95 - expected)

    def test_six_decibels_per_doubling(self):
        levels = [spill(neighbor_distance_m=5 * 2 ** power)['neighbor_spl_dba'] for power in range(7)]
        for first, second in zip(levels, levels[1:]):
            self.near(first - second, 6.0206, 4)

    def test_without_a_barrier(self):
        report = spill()
        self.assertIsNone(report['barrier'])
        self.assertEqual((report['barrier_loss_db'], report['low_frequency_barrier_loss_db']), (0, 0))
        self.assertIs(report['safety_flags']['barrier_ineffective'], False)

    def test_path_difference_by_hand(self):
        barrier = fenced()['barrier']
        detour = math.sqrt(5 ** 2 + 0.8 ** 2) + math.sqrt(15 ** 2 + 0.3 ** 2) - math.sqrt(20 ** 2 + 0.5 ** 2)
        self.near(barrier['path_difference_m'], detour)
        self.near(barrier['sight_line_height_m'], 1 + 0.5 * 5 / 20)
        for frequency in (63, 80, 1000):
            self.near(at(fenced(), frequency)['fresnel_number'], 2 * detour * frequency / 343)

    def test_maekawa_for_the_reported_fresnel_numbers(self):
        for height, place in itertools.product((1.2, 1.5, 1.8, 2.5, 4, 10), (1, 5, 10, 19)):
            for band in fenced(barrier_height_m=height, source_to_barrier_m=place)['barrier']['bands']:
                with self.subTest(height=height, place=place, frequency=band['frequency_hz']):
                    number = band['fresnel_number']
                    if number > 1e-3:       # below that the rounding of N shows
                        self.near(band['insertion_loss_db'], min(20, maekawa(number)), 2)

    def test_maekawa_by_hand(self):
        # N = 1: x = 2.506628, tanh(x) = 0.986787
        self.near(oda._barrier_loss(343 / 2000, True, 1000.0)[0], 1)
        self.near(oda._barrier_loss(343 / 2000, True, 1000.0)[1], 5 + 20 * math.log10(2.506628 / 0.986787), 4)

    def test_the_loss_is_capped(self):
        for place in (0.1, 5, 19.9):
            report = fenced(barrier_height_m=30, source_to_barrier_m=place)
            for band in report['barrier']['bands']:
                self.assertGreater(maekawa(band['fresnel_number']), 20)
                self.assertEqual(band['insertion_loss_db'], 20)
            self.assertEqual(report['barrier_loss_db'], 20)
        self.assertEqual(report['barrier']['max_insertion_loss_db'], 20)

    def test_grazing(self):
        for height in (0.7, 1, 1.5, 3.3):
            level = fenced(barrier_height_m=height, source_height_m=height, receiver_height_m=height)
            with self.subTest(height=height):
                self.assertIs(level['barrier']['line_of_sight_blocked'], True)
                for band in level['barrier']['bands']:
                    self.near(band['insertion_loss_db'], 5, 3)
        self.near(fenced(barrier_height_m=1.125)['barrier_loss_db'], 5, 3)

    def test_line_of_sight_gives_no_credit(self):
        for height in (0.1, 0.5, 1.12):
            report = fenced(barrier_height_m=height)
            with self.subTest(height=height):
                self.assertIs(report['barrier']['line_of_sight_blocked'], False)
                self.assertIs(report['safety_flags']['barrier_ineffective'], True)
                self.assertEqual(report['neighbor_spl_dba'], spill()['neighbor_spl_dba'])
                self.assertEqual(report['neighbor_low_frequency_spl_dbc'], spill()['neighbor_low_frequency_spl_dbc'])
                self.assertLess(report['barrier']['path_difference_m'], 0)
                for band in report['barrier']['bands']:
                    self.assertLess(band['fresnel_number'], 0)
                    self.assertEqual(band['insertion_loss_db'], 0)

    def test_bass_bends_over_the_fence(self):
        report = fenced()
        low = report['low_frequency_barrier_loss_db']
        for frequency in (63, 80):
            self.assertLess(at(report, frequency)['insertion_loss_db'], report['barrier_loss_db'] - 3)
        self.assertGreaterEqual(low, 5)
        self.assertLess(low, 6)
        self.assertEqual(low, at(report, 63)['insertion_loss_db'])
        self.assertEqual(report['barrier_loss_db'], at(report, 1000)['insertion_loss_db'])

    def test_the_loss_increases_with_frequency_and_height(self):
        previous = [0, 0, 0]
        for height in (1.2, 1.5, 1.8, 2.2, 3):
            losses = [band['insertion_loss_db'] for band in fenced(barrier_height_m=height)['barrier']['bands']]
            self.assertEqual(losses, sorted(losses))
            self.assertTrue(all(new > old for new, old in zip(losses, previous)))
            previous = losses

    def test_the_barrier_works_both_ways(self):
        there = fenced()
        back = fenced(source_height_m=1.5, receiver_height_m=1.0, source_to_barrier_m=15)
        self.near(there['barrier_loss_db'], back['barrier_loss_db'], 4)

    def test_the_level_behind_a_barrier(self):
        report = fenced()
        self.near(report['total_attenuation_db'], report['distance_attenuation_db'] + report['barrier_loss_db'])
        self.near(report['neighbor_spl_dba'], 85 - report['total_attenuation_db'])
        self.near(report['neighbor_low_frequency_spl_dbc'],
                  95 - report['distance_attenuation_db'] - report['low_frequency_barrier_loss_db'])


class ComplianceTests(Case):
    def grid(self):
        for level, distance, offset, day, extra in itertools.product(
                (40, 71.23, 85, 110, 140), (1, 7.7, 40), (0, 10, 33.3), ORDINANCE,
                ({}, {'ordinance_limit_dba': 52.5})):
            fence = {**FENCE, 'source_to_barrier_m': 0.9}
            for barrier in ({}, fence):
                yield spill(source_spl_dba=level, neighbor_distance_m=distance, bass_offset_dbc_minus_dba=offset,
                            time_of_day=day, **extra, **barrier)

    def test_default_limits(self):
        for name, limit in ORDINANCE.items():
            with self.subTest(name=name):
                report = spill(time_of_day=name)
                self.assertEqual(report['compliance']['limit_dba'], limit)
                self.assertEqual(report['compliance']['limit_source'], 'default')
                self.assertEqual(report['compliance']['time_of_day'], name)
                self.assertIn('check the local ordinance', ' '.join(report['warnings']))

    def test_a_given_limit_replaces_the_default(self):
        for name in ORDINANCE:
            report = spill(time_of_day=name, ordinance_limit_dba=50)
            self.assertEqual(report['compliance']['limit_dba'], 50)
            self.assertEqual(report['compliance']['limit_source'], 'given')
            self.assertNotIn('typical value', ' '.join(report['warnings']))

    def test_compliance_is_consistent(self):
        seen = set()
        for report in self.grid():
            found = report['compliance']
            with self.subTest(inputs=report['inputs']):
                self.near(found['margin_db'], found['limit_dba'] - report['neighbor_spl_dba'])
                self.assertIs(found['compliant'], found['margin_db'] >= 0)
                self.near(found['required_cut_db'], max(0, -found['margin_db']))
                self.assertIs(report['ok'], found['compliant'])
                self.assertIs(report['safety_flags']['exceeds_limit'], not found['compliant'])
            seen.add(found['compliant'])
        self.assertEqual(seen, {True, False})

    def test_exactly_at_the_limit(self):
        exact = {'neighbor_distance_m': 1, 'source_spl_dba': 60}
        report = spill(**exact)
        self.assertEqual(report['compliance']['margin_db'], 0)
        self.assertTrue(report['ok'])
        self.assertTrue(report['safety_flags']['tight_margin'])
        self.assertEqual(report['dsp_cuts']['master_trim_db'], 0)
        report = spill(**{**exact, 'source_spl_dba': 60.01})
        self.assertFalse(report['ok'])
        self.assertEqual(report['dsp_cuts']['master_trim_db'], -0.1)

    def test_tight_margin(self):
        for level, expected in ((56.9, False), (57, False), (57.1, True), (60, True), (60.1, False)):
            with self.subTest(level=level):
                report = spill(neighbor_distance_m=1, source_spl_dba=level)
                self.assertIs(report['safety_flags']['tight_margin'], expected)

    def test_low_frequency_planning_limit(self):
        for report in self.grid():
            found = report['low_frequency']
            with self.subTest(inputs=report['inputs']):
                self.near(found['planning_limit_dbc'], report['compliance']['limit_dba'] + 10)
                self.near(found['excess_db'],
                          max(0, report['neighbor_low_frequency_spl_dbc'] - found['planning_limit_dbc']))
                self.assertIs(report['safety_flags']['low_frequency_excess'], found['excess_db'] > 0)

    def test_cuts_are_never_boosts(self):
        for report in self.grid():
            cuts = report['dsp_cuts']
            with self.subTest(inputs=report['inputs']):
                self.assertLessEqual(cuts['master_trim_db'], 0)
                self.assertLessEqual(cuts['sub_trim_db'], 0)
                needed = cuts['master_trim_db'] < 0 or cuts['sub_trim_db'] < 0
                self.assertEqual(cuts['high_pass_hz'], 40 if needed else None)

    def test_cuts_are_sufficient_and_not_excessive(self):
        for report in self.grid():
            master, sub = report['dsp_cuts']['master_trim_db'], report['dsp_cuts']['sub_trim_db']
            with self.subTest(inputs=report['inputs']):
                self.assertLessEqual(report['neighbor_spl_dba'] + master, report['compliance']['limit_dba'] + 1e-9)
                self.assertLess(-master, report['compliance']['required_cut_db'] + 0.1)
                self.assertLessEqual(report['neighbor_low_frequency_spl_dbc'] + master + sub,
                                     report['low_frequency']['planning_limit_dbc'] + 1e-9)
                self.assertLess(-sub, max(0, report['low_frequency']['excess_db'] + master) + 0.1)

    def test_the_master_trim_makes_the_plan_compliant(self):
        for day in ORDINANCE:
            before = spill(time_of_day=day, source_spl_dba=100)
            after = spill(time_of_day=day, source_spl_dba=100 + before['dsp_cuts']['master_trim_db'])
            self.assertFalse(before['ok'])
            self.assertTrue(after['ok'])
            self.assertEqual(after['dsp_cuts']['master_trim_db'], 0)

    def test_bass_only(self):
        report = plan(8)[1]
        self.assertTrue(report['ok'])
        self.assertEqual(report['dsp_cuts'], {'master_trim_db': 0.0, 'sub_trim_db': -6.6, 'high_pass_hz': 40.0})
        self.assertTrue(report['safety_flags']['bass_dominated_at_neighbor'])
        self.assertIn('Do not rely on the fence against bass', ' '.join(report['recommendations']))

    def test_bass_dominated(self):
        for offset, expected in ((14.9, False), (15, True), (40, True)):
            report = spill(bass_offset_dbc_minus_dba=offset)
            self.assertIs(report['safety_flags']['bass_dominated_at_neighbor'], expected)

    def test_nothing_to_cut(self):
        report = plan(4)[1]
        self.assertEqual((report['status'], report['warnings']), ('pass', []))
        self.assertIn('No cut is needed; keep every trim at 0 dB or lower.', report['recommendations'])


class ReportTests(Case):
    def test_the_plans_cover_every_flag_and_status(self):
        flags, status = set(), set()
        for index in range(len(PLANS)):
            report = plan(index)[1]
            flags |= {name for name, found in report['safety_flags'].items() if found}
            status.add(report['status'])
        self.assertEqual(status, {'pass', 'warn', 'fail'})
        self.assertEqual(flags, COVER_FLAGS | SPILL_FLAGS)

    def test_flags_are_booleans(self):
        for index in range(len(PLANS)):
            report = plan(index)[1]
            expected = COVER_FLAGS if report['kind'] == 'open_door_coverage' else SPILL_FLAGS
            self.assertEqual(set(report['safety_flags']), expected)
            self.assertTrue(all(type(found) is bool for found in report['safety_flags'].values()))

    def test_nothing_is_ever_applied(self):
        for index in range(len(PLANS)):
            report = plan(index)[1]
            self.assertIs(report['applied'], False)
            self.assertIs(report['live_sound_changed'], False)
            self.assertIn('Read-only', report['safety_note'])
            self.assertEqual(report['schema_version'], 1)

    def test_no_recommendation_ever_boosts(self):
        reports = [cover(target_driveway_spl_dba=target, headroom_db=headroom, speaker_orientation=aim)
                   for target, headroom, aim in itertools.product((30, 70, 130), (0, 12, 60), AIM)]
        reports += [fenced(source_spl_dba=level, barrier_height_m=height, bass_offset_dbc_minus_dba=offset)
                    for level, height, offset in itertools.product((30, 85, 140), (0.5, 1.8, 30), (0, 40))]
        for report in reports:
            self.assertTrue(report['recommendations'])
            for text in report['recommendations']:
                with self.subTest(text=text):
                    self.assertIsNone(BOOST.search(text))
        self.assertIn('do not make up for the open wall with EQ', ' '.join(reports[0]['recommendations']))

    def test_results_are_plain_json(self):
        for index in range(len(PLANS)):
            report = plan(index)[1]
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_there_is_no_negative_zero(self):
        for index in range(len(PLANS)):
            for path, value in spots(plan(index)[1]):
                if type(value) is float and value == 0:
                    self.assertEqual(math.copysign(1, value), 1, path)

    def test_the_same_input_gives_the_same_result(self):
        for index in range(len(PLANS)):
            self.assertEqual(json.dumps(plan(index)), json.dumps(plan(index)))

    def test_the_stated_inputs_give_the_same_result(self):
        for index, (function, _) in enumerate(PLANS):
            result = plan(index)[1]
            self.assertEqual(function(**result['inputs']), result)

    def test_results_do_not_share_anything(self):
        first = plan(6)[1]
        put(first, ('barrier', 'bands', 0, 'insertion_loss_db'), 99)
        first['recommendations'].clear()
        self.assertNotEqual(first, plan(6)[1])
        self.assertTrue(plan(6)[1]['recommendations'])


class ErrorTests(Case):
    def test_the_error_payload(self):
        error = oda.OpenDoorAdvisorError('no', 'missing_field')
        self.assertIsInstance(error, ValueError)
        self.assertEqual(oda.error_payload(error), {'code': 'missing_field', 'message': 'no'})
        self.assertEqual(oda.OpenDoorAdvisorError('no').code, 'invalid_argument')
        self.assertEqual(str(error), 'no')
        with self.assertRaises(oda.OpenDoorAdvisorError) as caught:
            cover(headroom_db=61)
        self.assertEqual(oda.error_payload(caught.exception),
                         {'code': 'invalid_argument', 'message': 'headroom_db: must be a number from 0 to 60 dB'})


class AuditTests(Case):
    def fails(self, inputs, result, text=''):
        audit = oda.audit_open_door_plan(inputs, result)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['errors'])
        self.assertEqual(set(audit), AUDIT_FIELDS)
        self.assertEqual(audit['kind'], 'audit')
        self.assertIs(audit['applied'], False)
        self.assertIs(audit['live_sound_changed'], False)
        json.dumps(audit, allow_nan=False)
        self.assertIn(text, '\n'.join(audit['errors']))
        return audit

    def forge(self, index, path, value, text=''):
        inputs, result = plan(index)
        put(result, path, value)
        return self.fails(inputs, result, text)

    def every_spot(self):
        for index in range(len(PLANS)):
            for path, value in spots(plan(index)[1]):
                yield index, path, value

    def test_genuine_results_pass(self):
        for index in range(len(PLANS)):
            with self.subTest(index=index):
                inputs, result = plan(index)
                audit = oda.audit_open_door_plan(inputs, result)
                self.assertEqual((audit['ok'], audit['status'], audit['errors']), (True, 'pass', []))
                self.assertEqual(audit['audited_kind'], result['kind'])
                self.assertIs(audit['recomputed_ok'], result['ok'])
                self.assertEqual(set(audit), AUDIT_FIELDS)
                self.assertIs(audit['applied'], False)
                self.assertIs(audit['live_sound_changed'], False)

    def test_genuine_results_pass_after_json(self):
        for index in range(len(PLANS)):
            with self.subTest(index=index):
                inputs, result = json.loads(json.dumps(plan(index)))
                self.assertTrue(oda.audit_open_door_plan(inputs, result)['ok'])

    def test_the_inputs_of_the_result_can_be_given(self):
        for index in range(len(PLANS)):
            result = plan(index)[1]
            with self.subTest(index=index):
                self.assertTrue(oda.audit_open_door_plan(result['inputs'], result)['ok'])

    def test_the_kind_can_be_given(self):
        for index in range(len(PLANS)):
            inputs, result = plan(index)
            self.assertTrue(oda.audit_open_door_plan({**inputs, 'kind': result['kind']}, result)['ok'])
        self.fails({**plan(0)[0], 'kind': 'driveway_spill'}, plan(0)[1], 'unknown field')
        for odd in ('audit', '', None, 1, True, [], {}):
            with self.subTest(odd=odd):
                self.fails({**plan(0)[0], 'kind': odd}, plan(0)[1], 'inputs.kind')

    def test_the_warnings_of_the_plan_are_passed_on(self):
        for index in range(len(PLANS)):
            inputs, result = plan(index)
            self.assertEqual(oda.audit_open_door_plan(inputs, result)['warnings'],
                             [f'Stated by the plan: {text}' for text in result['warnings']])

    def test_every_field_that_is_changed(self):
        for index, path, value in self.every_spot():
            with self.subTest(index=index, path=path):
                self.forge(index, path, altered(value))

    def test_the_smallest_change_of_a_number(self):
        for index, path, value in self.every_spot():
            if type(value) is float:
                with self.subTest(index=index, path=path):
                    self.forge(index, path, math.nextafter(value, INF))

    def test_every_field_that_is_missing(self):
        for index, path, _ in self.every_spot():
            with self.subTest(index=index, path=path):
                inputs, result = plan(index)
                remove(result, path)
                self.fails(inputs, result)

    def test_an_extra_field_in_every_object(self):
        for index in range(len(PLANS)):
            result = plan(index)[1]
            for path in [(), *(path for path, value in spots(result) if type(value) is dict)]:
                with self.subTest(index=index, path=path):
                    self.forge(index, (*path, 'note'), 1, 'note: is an unknown field')

    def test_an_extra_entry_in_every_list(self):
        for index, path, value in self.every_spot():
            if type(value) is list:
                with self.subTest(index=index, path=path):
                    self.forge(index, path, [*value, 'Have fun.'], 'entries instead of')

    def test_swapped_types(self):
        swaps = 0
        for index, path, value in self.every_spot():
            others = {bool: (int, float, str), int: (float, bool, str), float: (int, str, bool)}.get(type(value), ())
            for other in others:
                if other is not str and other(value) != value:
                    continue        # another value, and not only another type
                swaps += 1
                with self.subTest(index=index, path=path, other=other.__name__):
                    self.forge(index, path, other(value))
        self.assertGreater(swaps, 100)

    def test_zero_is_not_false_and_one_is_not_true(self):
        self.forge(0, ('applied',), 0, 'result.applied')
        self.forge(0, ('ok',), 1, 'result.ok')
        self.forge(0, ('schema_version',), True, 'result.schema_version')
        self.forge(0, ('aim_loss_db',), False, 'result.aim_loss_db')
        self.forge(4, ('inputs', 'source_reference_distance_m'), True, 'source_reference_distance_m')
        self.forge(0, ('aim_loss_db',), -0.0, 'result.aim_loss_db')

    def test_nan_and_infinity_anywhere(self):
        for index, path, _ in self.every_spot():
            for odd in (NAN, INF, -INF):
                with self.subTest(index=index, path=path, odd=odd):
                    self.forge(index, path, odd, 'NaN or an infinity')

    def test_named_forgeries(self):
        for index, path, value in ((1, ('ok',), True), (1, ('status',), 'pass'), (1, ('status',), 'warn'),
                                   (1, ('amp_clipping_and_excursion_risk',), False),
                                   (1, ('safety_flags', 'amp_clipping_and_excursion_risk'), False),
                                   (1, ('predicted_driveway_spl_dba',), 70.0), (1, ('warnings',), []),
                                   (5, ('neighbor_spl_dba',), 44.0), (5, ('distance_attenuation_db',), 60.0),
                                   (5, ('compliance', 'compliant'), True), (5, ('compliance', 'margin_db'), 1.0),
                                   (5, ('safety_flags', 'exceeds_limit'), False), (6, ('barrier_loss_db',), 19.0),
                                   (5, ('dsp_cuts', 'master_trim_db'), 0.0)):
            with self.subTest(index=index, path=path, value=value):
                audit = self.forge(index, path, value, f"result.{'.'.join(path)}")
                self.assertIs(audit['recomputed_ok'], plan(index)[1]['ok'])

    def test_a_claim_that_something_was_applied(self):
        for index, field in itertools.product((0, 6), ('applied', 'live_sound_changed')):
            for odd in (True, 0, 1, None, 'false', [], {}):
                with self.subTest(index=index, field=field, odd=odd):
                    self.forge(index, (field,), odd, f'result.{field}: must be false')

    def test_a_nested_claim_that_something_was_applied(self):
        for field in ('applied', 'live_sound_changed'):
            for path in (('safety_flags', field), ('barrier', 'bands', 1, field), ('inputs', field),
                         ('dsp_cuts', field)):
                with self.subTest(path=path):
                    self.forge(6, path, True, f'{field}: must be false')
                    self.forge(6, path, False, f'{field}: is an unknown field')
            inputs, result = plan(6)
            self.fails({**inputs, field: True}, result)

    def test_an_inserted_boost(self):
        for index, text in itertools.product((0, 6), ('Boost 60 Hz by 6 dB.', 'Set the subwoofer to +3 dB.',
                                                      'Raise 50 Hz by + 6 dB', 'boosting helps', {'gain_db': 3.0}, 4)):
            with self.subTest(index=index, text=text):
                self.assertIn('only cuts are allowed', '\n'.join(self.forge(
                    index, ('recommendations',), [*plan(index)[1]['recommendations'], text])['errors']))
                self.forge(index, ('recommendations', 0), text, 'only cuts are allowed')

    def test_a_trim_that_is_a_boost(self):
        for field, value in itertools.product(('master_trim_db', 'sub_trim_db', 'gain_db'), (0.1, 6.0, 1)):
            with self.subTest(field=field, value=value):
                self.forge(5, ('dsp_cuts', field), value, f'result.dsp_cuts.{field}: is a positive gain')

    def test_results_of_other_inputs(self):
        for first, second in itertools.permutations(range(len(PLANS)), 2):
            with self.subTest(first=first, second=second):
                self.fails(plan(first)[0], plan(second)[1])

    def test_unusable_inputs(self):
        inputs, result = plan(0)
        self.fails({}, result, 'do not belong to one kind')
        self.fails({**inputs, 'spl': 1}, result, 'do not belong to one kind')
        self.fails({**inputs, 'neighbor_distance_m': 10}, result, 'do not belong to one kind')
        self.fails(without(inputs, 'headroom_db'), result, 'inputs.headroom_db: is required')
        for name, odd in itertools.product(COVER, (*NOT_NUMBERS, None)):
            with self.subTest(name=name, odd=str(odd)[:20]):
                audit = self.fails({**inputs, name: odd}, result, name)
                self.assertIsNone(audit['recomputed_ok'])
                self.assertIsNone(audit['audited_kind'])

    def test_junk_as_inputs_or_result(self):
        for junk in (*JUNK, *NOT_NUMBERS):
            with self.subTest(junk=str(junk)[:20]):
                self.fails(junk, plan(0)[1])
                self.fails(plan(0)[0], junk)
                self.fails(junk, junk)

    def test_junk_in_any_field(self):
        for index in (1, 6):
            for field, old in plan(index)[1].items():
                for odd in (*JUNK, *NOT_NUMBERS):
                    if type(odd) is type(old) and odd == old:
                        continue        # no change
                    with self.subTest(index=index, field=field, odd=str(odd)[:20]):
                        self.forge(index, (field,), odd)

    def test_endless_and_huge_structures(self):
        endless, ring, deep = {}, [], []
        endless['inputs'] = endless
        ring.append(ring)
        for _ in range(100000):
            deep = [deep]
        for odd in (endless, ring, deep, list(range(10000)), 'x' * 10 ** 6, 10 ** 5000, {'x' * 1000: 1},
                    {'\n': 1}, {'\ud800': 1}):
            with self.subTest(kind=type(odd).__name__):
                self.fails(odd, plan(0)[1])
                self.fails(plan(0)[0], odd)
                self.fails({**plan(0)[0], 'headroom_db': odd}, plan(0)[1])
                self.forge(0, ('recommendations',), odd)

    def test_hostile_objects(self):
        class Hostile(dict):
            def _raise(self, *_):
                raise RuntimeError('no')
            __eq__ = __iter__ = __len__ = __getitem__ = __repr__ = items = keys = _raise
            __hash__ = None

        self.fails(Hostile(), plan(0)[1])
        self.fails(plan(0)[0], Hostile())
        self.forge(0, ('safety_flags',), Hostile())

    def test_a_surprising_exception_fails_closed(self):
        kind = 'open_door_coverage'
        _, required, optional = oda._KINDS[kind]
        inputs, result = plan(0)
        for error in (ZeroDivisionError, RecursionError, MemoryError):
            broken = mock.Mock(side_effect=error)
            with self.subTest(error=error), mock.patch.dict(oda._KINDS, {kind: (broken, required, optional)}):
                self.fails(inputs, result, error.__name__)

    def test_many_errors_are_summarised(self):
        inputs, result = plan(6)
        for field in result:
            result[field] = 'wrong'
        result.update({f'extra_{number}': 1 for number in range(30)})
        audit = self.fails(inputs, result)
        self.assertEqual(len(audit['errors']), 21)
        self.assertRegex(audit['errors'][-1], r'^\d+ more errors\.$')

    def test_the_audit_is_deterministic_and_changes_nothing(self):
        for index in range(len(PLANS)):
            inputs, result = plan(index)
            result['status'] = 'pass?'
            before = copy.deepcopy((inputs, result))
            first, second = (oda.audit_open_door_plan(inputs, result) for _ in range(2))
            self.assertEqual(json.dumps(first), json.dumps(second))
            self.assertEqual((inputs, result), before)


class PurityTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_the_standard_library_only(self):
        names = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.fail(f'unexpected import from {node.module}')
        self.assertEqual(names, {'math', 're'})
        self.assertLessEqual(names, set(sys.stdlib_module_names))

    def test_no_name_that_reaches_outside(self):
        names = {node.id for node in ast.walk(self.TREE) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)}
        self.assertFalse(names & {'open', 'socket', 'subprocess', 'os', 'sys', 'exec', 'eval', '__import__', 'print',
                                  'input', 'environ', 'urlopen', 'Path', 'write', 'write_text', 'system'})

    def test_nothing_is_opened_while_it_runs(self):
        with mock.patch('builtins.open') as opened, mock.patch('socket.socket') as connected:
            for index in range(len(PLANS)):
                self.assertTrue(oda.audit_open_door_plan(*plan(index))['ok'])
        opened.assert_not_called()
        connected.assert_not_called()


class DocumentationTests(Case):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''

    def test_the_page_exists(self):
        self.assertTrue(self.TEXT.startswith('# Open door advisor\n'))

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), 4)
        self.assertEqual(self.TEXT.count('```python'), 4)
        for code, expected in examples:
            with self.subTest(code=code[:200]):
                printed = io.StringIO()
                with contextlib.redirect_stdout(printed):
                    exec(compile(code, str(PAGE), 'exec'), {})
                self.assertEqual(printed.getvalue(), expected)

    def test_the_json_payloads_are_accepted(self):
        examples = re.findall(r'For `(\w+)`:\n\n```json\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual([name for name, _ in examples], ['evaluate_open_door_coverage', 'evaluate_driveway_spill'])
        for name, text in examples:
            payload = json.loads(text)
            self.assertTrue(oda.audit_open_door_plan(payload, getattr(oda, name)(**payload))['ok'])

    def test_the_calculated_tables(self):
        for distance in (1, 2, 4, 8, 16, 32):
            self.assertIn(f"| {distance} | {cover(driveway_distance_m=distance)['distance_loss_db']:.1f} |", self.TEXT)
        for width, height in ((2.4, 2.1), (4.8, 2.1), (6, 2.7)):
            report = cover(door_width_m=width, door_height_m=height)
            self.assertIn(f"| {width} x {height} | {report['door_opening_fraction']:.2f} | "
                          f"{report['bass_boundary_loss_db']:.1f} |", self.TEXT)
        for height in (1.0, 1.8, 2.5, 4.0):
            losses = [f"{band['insertion_loss_db']:.1f}" for band in fenced(barrier_height_m=height)['barrier']['bands']]
            self.assertIn(f"| {height} | {' | '.join(losses)} |", self.TEXT)

    def test_the_constants_and_limits(self):
        for name, loss in (*AIM.items(), *ORDINANCE.items()):
            self.assertIn(f'| `{name}` | {loss} |', self.TEXT)
        for name, (low, high) in {**COVER_LIMITS, **SPILL_LIMITS}.items():
            with self.subTest(name=name):
                rows = [row for row in self.TEXT.splitlines() if row.startswith('| `') and f'`{name}`' in row]
                self.assertTrue(any(f'{low} to {high} ' in row for row in rows), rows)

    def test_every_public_function_with_its_signature(self):
        public = {node.name for node in PurityTests.TREE.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                  and not node.name.startswith('_')}
        functions = {'evaluate_open_door_coverage', 'evaluate_driveway_spill', 'audit_open_door_plan', 'error_payload'}
        self.assertEqual(public, {*functions, 'OpenDoorAdvisorError'})
        text = re.sub(r'\s+', ' ', self.TEXT)
        for name in functions:
            with self.subTest(name=name):
                self.assertIn(f'{name}{inspect.signature(getattr(oda, name))}', text)

    def test_every_name_is_described(self):
        names = {'pass', 'warn', 'fail', 'given', 'default', 'invalid_argument', 'missing_field', 'conflicting_fields',
                 'OpenDoorAdvisorError', 'audit'}
        for index in range(len(PLANS)):
            inputs, result = plan(index)
            for report in (result, oda.audit_open_door_plan(inputs, result)):
                names |= {report['kind'], *(key for path, _ in spots(report) for key in path if isinstance(key, str))}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_the_formulas_and_the_guidance(self):
        for text in ('It is read-only', '20 * log10(max(d, 1 m) / 1 m)', 'max(0, target - predicted)',
                     '3 + 3 * door fraction', 'N     = 2 * delta / wavelength', 'x     = sqrt(2 * pi * N)',
                     '5 + 20 * log10(x / tanh(x))', 'at most 20 dB', '"applied": false', '"live_sound_changed": false',
                     'Driveway etiquette', 'Measure at the property line', 'never advises an EQ boost'):
            with self.subTest(text=text):
                self.assertIn(text, self.TEXT)

    def test_links_point_to_existing_files(self):
        targets = re.findall(r'\]\(([^)]+)\)', self.TEXT)
        self.assertTrue(targets)
        headings = {re.sub(r'[^\w -]', '', line.lstrip('# ').lower()).replace(' ', '-')
                    for line in self.TEXT.splitlines() if line.startswith('#')}
        for target in targets:
            with self.subTest(target=target):
                name, _, anchor = target.partition('#')
                self.assertTrue((PAGE.parent / name).is_file() if name else anchor in headings)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count('open_door_advisor.py'), 1)
        self.assertIn("    'vibration_advisor.py',\n    'open_door_advisor.py',\n", text)


if __name__ == '__main__':
    unittest.main()
