"""The mounting advisor: wall fasteners, ceiling points, stand stability, audit and its page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/mounting_advisor.py.
"""
import ast
import contextlib
import copy
import inspect
import io
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import mounting_advisor as ma

PAGE = ROOT / 'docs/mounting-advisor.md'
MODULE = ROOT / 'garage_audio/mounting_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_FLAGS = (0, 1, 0.0, 1.0, 'yes', 'true', '', [], [True], {})
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {}, {1: 2})

# Typed in here on their own.
G = 9.80665
CAPACITIES = {('wood_stud', 'lag_1/4'): (2500, 1800), ('wood_stud', 'lag_5/16'): (3300, 2400),
              ('wood_stud', 'lag_3/8'): (4000, 3000), ('concrete_cmu', 'anchor_1/4_sleeve'): (1800, 2500),
              ('concrete_cmu', 'anchor_3/8_sleeve'): (3000, 4500), ('hollow_drywall', 'toggle_3/16'): (300, 400),
              ('hollow_drywall', 'toggle_1/4'): (400, 500), ('metal_stud', 'metal_toggle_1/4'): (800, 1000)}
WALL_LIMITS = {'speaker_mass_kg': (0.001, 500), 'bracket_mass_kg': (0, 500), 'cantilever_arm_m': (0.001, 20),
               'bolt_vertical_spacing_m': (0.001, 20), 'fastener_ultimate_pullout_n': (0.001, 1000000),
               'fastener_ultimate_shear_n': (0.001, 1000000)}
WALL_COUNTS = {'top_fastener_count': (1, 64), 'total_fastener_count': (2, 64)}
CEILING_LIMITS = {'speaker_mass_kg': (0.001, 500), 'hardware_mass_kg': (0, 500),
                  'point_ultimate_load_n': (0.001, 1000000), 'ceiling_height_m': (0.001, 20),
                  'speaker_bottom_height_m': (0.001, 20), 'garage_door_open_clearance_m': (-20, 20)}
STAND_LIMITS = {'speaker_mass_kg': (0.001, 500), 'stand_mass_kg': (0.001, 500), 'speaker_cg_height_m': (0.001, 20),
                'stand_cg_height_m': (0, 20), 'base_radius_m': (0.001, 20), 'lateral_bump_force_n': (0.001, 1000000)}
AUDIT_CHECKS = ['structure', 'read_only', 'figures', 'verdict']

WALL = {'speaker_mass_kg': 12, 'bracket_mass_kg': 2, 'cantilever_arm_m': 0.25, 'bolt_vertical_spacing_m': 0.2,
        'top_fastener_count': 2, 'total_fastener_count': 4, 'substrate': 'wood_stud', 'fastener_size': 'lag_5/16',
        'has_safety_tether': True, 'overhead_walkway': True}
CEILING = {'speaker_mass_kg': 20, 'hardware_mass_kg': 3, 'hang_point_count': 2, 'bridle_angle_deg': 30,
           'point_ultimate_load_n': 2000, 'has_secondary_safety_cable': True, 'ceiling_height_m': 3,
           'speaker_bottom_height_m': 2.3, 'garage_door_open_clearance_m': 0.3}
STAND = {'speaker_mass_kg': 15, 'stand_mass_kg': 20, 'speaker_cg_height_m': 1.2, 'stand_cg_height_m': 0.2,
         'base_radius_m': 0.4, 'base_type': 'round_plate', 'lateral_bump_force_n': 45}
OPTIONAL = {'bracket_mass_kg', 'overhead_walkway', 'fastener_size', 'garage_door_open_clearance_m',
            'lateral_bump_force_n'}


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def wall(**changes):
    return ma.evaluate_wall_mount({**WALL, **changes})


def stated(pullout, shear, **changes):
    """A wall mount with stated capacities and no size."""
    return ma.evaluate_wall_mount({**without(WALL, 'fastener_size'), 'fastener_ultimate_pullout_n': pullout,
                                   'fastener_ultimate_shear_n': shear, **changes})


def wall_at(factor, **changes):
    """A wall mount whose combined SF is ``factor``: tension and shear use up half of it each."""
    weight = (changes.get('speaker_mass_kg', 12) + 2) * G
    return stated(2 * factor * weight * 0.25 / (0.2 * 2), 2 * factor * weight / 4, **changes)


def ceiling(**changes):
    return ma.evaluate_ceiling_mount({**CEILING, **changes})


def ceiling_at(factor, **changes):
    """Two vertical slings that carry 23 kg with this SF."""
    return ceiling(bridle_angle_deg=0, point_ultimate_load_n=factor * 23 * G / 2, **changes)


def stand(**changes):
    return ma.evaluate_stand_stability({**STAND, **changes})


def stand_at(factor, **changes):
    """35 kg on a lever arm of 0.4 m, pushed at 1.2 m just as hard as gives this SF."""
    return stand(lateral_bump_force_n=35 * G * 0.4 / (1.2 * factor), **changes)


def audit(function, payload, result):
    return ma.audit_mounting_plan({'function': function, 'payload': payload}, result)


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def status(report, name):
    return check(report, name)['status']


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
    """Another value, of the same type if that is possible."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    return value + 'x' if isinstance(value, str) else 'other'


PLANS = (
    ('evaluate_wall_mount', WALL),                                                                  # 0: pass
    ('evaluate_wall_mount', {**WALL, 'speaker_mass_kg': 10, 'has_safety_tether': False}),           # 1: tether
    ('evaluate_wall_mount', {**WALL, 'substrate': 'hollow_drywall', 'fastener_size': 'toggle_1/4',
                             'has_safety_tether': False}),                                          # 2: drywall
    ('evaluate_ceiling_mount', CEILING),                                                            # 3: pass
    ('evaluate_ceiling_mount', {**without(CEILING, 'garage_door_open_clearance_m'),
                                'speaker_bottom_height_m': 2}),                                     # 4: low
    ('evaluate_ceiling_mount', {**CEILING, 'has_secondary_safety_cable': False}),                   # 5: no cable
    ('evaluate_stand_stability', {**STAND, 'stand_mass_kg': 50}),                                   # 6: pass
    ('evaluate_stand_stability', STAND),                                                            # 7: SF 2.54
    ('evaluate_stand_stability', {**STAND, 'base_type': 'tripod'}),                                 # 8: SF 1.27
)
STATUSES = ('pass', 'warn', 'fail', 'pass', 'warn', 'fail', 'pass', 'pass', 'fail')


def plan(index):
    function, payload = PLANS[index]
    return function, copy.deepcopy(payload), getattr(ma, function)(payload)


class Case(unittest.TestCase):
    maxDiff = None

    def refuses(self, function, payload, code='invalid_argument', text=''):
        with self.assertRaises(ma.MountingAdvisorError) as caught:
            function(payload)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(text, caught.exception.message)

    def refuses_numbers(self, function, payload, limits):
        """Everything that is not a number, and everything just beyond the limits, for each field."""
        for name, (low, high) in limits.items():
            for bad in (*NOT_NUMBERS, math.nextafter(low, -INF), math.nextafter(high, INF), -1e6):
                with self.subTest(name=name, bad=str(bad)[:20]):
                    with self.assertRaises(ma.MountingAdvisorError):
                        function({**payload, name: bad})

    def refuses_counts(self, function, payload, limits):
        for name, (low, high) in limits.items():
            for bad in (*NOT_NUMBERS, 2.0, 2.5, low - 1, high + 1, 0, -1):
                with self.subTest(name=name, bad=str(bad)[:20]):
                    with self.assertRaises(ma.MountingAdvisorError):
                        function({**payload, name: bad})

    def refuses_missing(self, function, payload):
        for name in payload:
            if name not in OPTIONAL:
                for bad in (without(payload, name), {**payload, name: None}):
                    with self.subTest(name=name, bad=len(bad)):
                        self.refuses(function, bad, 'missing_field', name)

    def near(self, value, expected, places=5):
        self.assertAlmostEqual(value, expected, places=places)


class WallFigureTests(Case):
    def test_a_case_worked_out_by_hand(self):
        report = wall()
        self.near(report['total_mass_kg'], 14)
        self.near(report['total_weight_n'], 137.2931)
        self.near(report['overturning_moment_nm'], 34.323275)
        self.near(report['tension_per_top_fastener_n'], 85.808188)
        self.near(report['shear_per_fastener_n'], 34.323275)

    def test_tension_formula(self):
        for mass, arm, spacing, top in ((5, 0.1, 0.1, 1), (30, 0.6, 0.3, 2), (80, 1.2, 0.5, 3)):
            with self.subTest(mass=mass):
                report = wall(speaker_mass_kg=mass, cantilever_arm_m=arm, bolt_vertical_spacing_m=spacing,
                              top_fastener_count=top)
                self.near(report['tension_per_top_fastener_n'], (mass + 2) * 9.80665 * arm / (spacing * top))

    def test_shear_formula(self):
        for total in (2, 3, 6, 64):
            with self.subTest(total=total):
                self.near(wall(total_fastener_count=total)['shear_per_fastener_n'], 14 * 9.80665 / total)

    def test_the_safety_factors(self):
        report = stated(1000, 700)
        tension, shear = 14 * G * 0.25 / 0.4 / 1000, 14 * G / 4 / 700
        self.near(report['tension_safety_factor'], 1 / tension)
        self.near(report['shear_safety_factor'], 1 / shear)
        self.near(report['combined_safety_factor'], 1 / (tension + shear))
        self.assertEqual(report['governing_safety_factor'], report['combined_safety_factor'])

    def test_equal_shares_halve_the_safety_factor(self):
        report = wall_at(6)
        self.near(report['tension_safety_factor'], 12)
        self.near(report['shear_safety_factor'], 12)
        self.near(report['governing_safety_factor'], 6)

    def test_governing_is_never_above_the_others(self):
        for pullout in (0.001, 1, 500, 1e6):
            for shear in (0.001, 1, 500, 1e6):
                for arm in (0.001, 0.3, 20):
                    with self.subTest(pullout=pullout, shear=shear, arm=arm):
                        report = stated(pullout, shear, cantilever_arm_m=arm)
                        self.assertLessEqual(report['governing_safety_factor'],
                                             min(report['tension_safety_factor'], report['shear_safety_factor']))

    def test_default_bracket_mass(self):
        report = ma.evaluate_wall_mount(without(WALL, 'bracket_mass_kg'))
        self.assertEqual(report['inputs']['bracket_mass_kg'], 1.5)
        self.near(report['total_weight_n'], 13.5 * G)

    def test_a_bracket_of_zero(self):
        self.near(wall(bracket_mass_kg=0)['total_mass_kg'], 12)

    def test_default_overhead_walkway(self):
        report = ma.evaluate_wall_mount({**without(WALL, 'overhead_walkway'), 'has_safety_tether': False})
        self.assertIs(report['inputs']['overhead_walkway'], True)
        self.assertEqual(status(report, 'safety_tether'), 'warn')

    def test_none_stands_for_the_default(self):
        report = wall(bracket_mass_kg=None, overhead_walkway=None)
        self.assertEqual((report['inputs']['bracket_mass_kg'], report['inputs']['overhead_walkway']), (1.5, True))

    def test_the_limits_are_reported(self):
        self.assertEqual((wall()['minimum_safety_factor'], wall()['target_safety_factor']), (5, 10))

    def test_the_inputs_are_accepted_again(self):
        report = wall()
        self.assertEqual(ma.evaluate_wall_mount(report['inputs']), report)


class WallCapacityTests(Case):
    def test_every_lookup(self):
        for (substrate, size), (pullout, shear) in CAPACITIES.items():
            with self.subTest(size=size):
                report = wall(substrate=substrate, fastener_size=size)
                self.assertEqual((report['pullout_capacity_n'], report['shear_capacity_n']), (pullout, shear))
                self.assertEqual((report['pullout_capacity_source'], report['shear_capacity_source']),
                                 ('lookup', 'lookup'))
                self.assertIn('cautious table', ' '.join(report['recommendations']))

    def test_the_table_has_nothing_else(self):
        table = {(substrate, size): pair for substrate, sizes in ma.FASTENER_CAPACITY_N.items()
                 for size, pair in sizes.items()}
        self.assertEqual(table, CAPACITIES)

    def test_both_stated(self):
        report = stated(1234, 987)
        self.assertEqual((report['pullout_capacity_n'], report['shear_capacity_n']), (1234, 987))
        self.assertEqual((report['pullout_capacity_source'], report['shear_capacity_source']), ('stated', 'stated'))
        self.assertNotIn('cautious table', ' '.join(report['recommendations']))

    def test_both_stated_win_over_the_size(self):
        report = wall(fastener_ultimate_pullout_n=1234, fastener_ultimate_shear_n=987)
        self.assertEqual((report['pullout_capacity_n'], report['shear_capacity_n']), (1234, 987))

    def test_one_stated_and_one_from_the_table(self):
        report = wall(fastener_ultimate_pullout_n=1234)
        self.assertEqual((report['pullout_capacity_n'], report['pullout_capacity_source']), (1234, 'stated'))
        self.assertEqual((report['shear_capacity_n'], report['shear_capacity_source']), (2400, 'lookup'))
        report = wall(fastener_ultimate_shear_n=987)
        self.assertEqual((report['pullout_capacity_n'], report['pullout_capacity_source']), (3300, 'lookup'))
        self.assertEqual((report['shear_capacity_n'], report['shear_capacity_source']), (987, 'stated'))

    def test_no_size_and_no_capacity_is_refused(self):
        bare = without(WALL, 'fastener_size')
        for payload in (bare, {**WALL, 'fastener_size': None}, {**bare, 'fastener_ultimate_pullout_n': 3000},
                        {**bare, 'fastener_ultimate_shear_n': 3000}):
            self.refuses(ma.evaluate_wall_mount, payload, 'missing_field', 'never assumed')

    def test_a_size_of_another_substrate_is_refused(self):
        for substrate in ('wood_stud', 'concrete_cmu', 'hollow_drywall', 'metal_stud'):
            for home, size in CAPACITIES:
                if home != substrate:
                    with self.subTest(substrate=substrate, size=size):
                        self.refuses(ma.evaluate_wall_mount,
                                     {**WALL, 'substrate': substrate, 'fastener_size': size}, 'unknown_fastener')

    def test_an_unknown_size_is_refused(self):
        for size in ('lag_1/2', 'LAG_1/4', ' lag_1/4', '', 5, True, 0.25, ['lag_1/4']):
            with self.subTest(size=size):
                self.refuses(ma.evaluate_wall_mount, {**WALL, 'fastener_size': size}, 'unknown_fastener')

    def test_an_unknown_size_is_refused_with_stated_capacities_too(self):
        self.refuses(ma.evaluate_wall_mount, {**WALL, 'fastener_size': 'lag_1/2', 'fastener_ultimate_pullout_n': 9000,
                                              'fastener_ultimate_shear_n': 9000}, 'unknown_fastener')


class WallJudgementTests(Case):
    def test_exactly_5_does_not_fail(self):
        report = wall_at(5)
        self.assertEqual(report['governing_safety_factor'], 5)
        self.assertEqual((report['ok'], report['status'], status(report, 'safety_factor')), (True, 'warn', 'warn'))

    def test_just_below_5_fails(self):
        for factor in (4.99999, 4.9, 1, 0.01):
            for overhead in (True, False):
                with self.subTest(factor=factor, overhead=overhead):
                    report = wall_at(factor, overhead_walkway=overhead)
                    self.assertEqual((report['ok'], report['status']), (False, 'fail'))
                    self.assertEqual(status(report, 'safety_factor'), 'fail')

    def test_the_message_does_not_round_up_to_the_limit(self):
        self.assertIn('is 4.99 ', check(wall_at(4.99999), 'safety_factor')['message'])

    def test_a_rounding_error_does_not_decide(self):
        self.assertTrue(wall_at(5 - 1e-9)['ok'])

    def test_the_combined_factor_decides_and_not_the_single_ones(self):
        report = wall_at(4.5)
        self.assertGreater(report['tension_safety_factor'], 8)
        self.assertGreater(report['shear_safety_factor'], 8)
        self.assertFalse(report['ok'])

    def test_from_5_to_10_above_people_warns(self):
        for factor in (5.1, 7, 9.99999):
            with self.subTest(factor=factor):
                report = wall_at(factor)
                self.assertEqual((report['ok'], report['status'], len(report['warnings'])), (True, 'warn', 1))

    def test_from_5_to_10_without_people_is_noted_only(self):
        for factor in (5, 7, 9.99999):
            with self.subTest(factor=factor):
                report = wall_at(factor, overhead_walkway=False)
                self.assertEqual((report['status'], report['warnings']), ('pass', []))
                self.assertIn('Aim for a safety factor of 10', ' '.join(report['recommendations']))

    def test_from_10_is_fine(self):
        for factor in (10, 10.1, 100):
            with self.subTest(factor=factor):
                report = wall_at(factor)
                self.assertEqual((report['status'], report['recommendations']), ('pass', []))

    def test_drywall_above_3_kg_fails_whatever_the_factor_is(self):
        for mass in (math.nextafter(3, 4), 3.01, 40):
            for overhead in (True, False):
                with self.subTest(mass=mass, overhead=overhead):
                    report = stated(1e6, 1e6, substrate='hollow_drywall', speaker_mass_kg=mass,
                                    overhead_walkway=overhead)
                    self.assertGreater(report['governing_safety_factor'], 1000)
                    self.assertEqual(status(report, 'safety_factor'), 'pass')
                    self.assertEqual((report['ok'], status(report, 'substrate')), (False, 'fail'))

    def test_drywall_with_exactly_3_kg_is_not_refused_outright(self):
        report = stated(1e6, 1e6, substrate='hollow_drywall', speaker_mass_kg=3)
        self.assertEqual((report['status'], status(report, 'substrate')), ('pass', 'pass'))

    def test_a_light_speaker_on_drywall_still_needs_the_safety_factor(self):
        report = stated(1, 1, substrate='hollow_drywall', speaker_mass_kg=2)
        self.assertEqual((report['ok'], status(report, 'substrate')), (False, 'pass'))

    def test_the_drywall_limit_counts_the_speaker_alone(self):
        report = stated(1e6, 1e6, substrate='hollow_drywall', speaker_mass_kg=3, bracket_mass_kg=5)
        self.assertTrue(report['ok'])

    def test_the_other_substrates_have_no_mass_limit(self):
        for substrate in ('wood_stud', 'concrete_cmu', 'metal_stud'):
            self.assertEqual(stated(1e6, 1e6, substrate=substrate, speaker_mass_kg=40)['status'], 'pass')


class TetherTests(Case):
    def tether(self, mass, **changes):
        report = stated(1e6, 1e6, speaker_mass_kg=mass, **{'has_safety_tether': False, **changes})
        self.assertEqual(status(report, 'safety_factor'), 'pass')
        self.assertEqual(report['status'], status(report, 'safety_tether'))
        return report['status']

    def test_up_to_5_kg_is_not_demanded(self):
        for mass in (0.5, 5):
            self.assertEqual(self.tether(mass), 'pass')

    def test_above_5_kg_warns(self):
        for mass in (math.nextafter(5, 6), 10, 15):
            self.assertEqual(self.tether(mass), 'warn')

    def test_above_15_kg_fails(self):
        for mass in (math.nextafter(15, 16), 40):
            self.assertEqual(self.tether(mass), 'fail')

    def test_not_demanded_without_people_below(self):
        for mass in (6, 16, 100):
            self.assertEqual(self.tether(mass, overhead_walkway=False), 'pass')

    def test_not_missing_if_fitted(self):
        for mass in (6, 16, 100):
            self.assertEqual(self.tether(mass, has_safety_tether=True), 'pass')

    def test_the_limit_counts_the_speaker_alone(self):
        self.assertEqual(self.tether(5, bracket_mass_kg=20), 'pass')

    def test_it_is_recommended_even_where_it_is_not_demanded(self):
        report = stated(1e6, 1e6, speaker_mass_kg=4, has_safety_tether=False)
        self.assertIn('Fit a safety tether anyway', ' '.join(report['recommendations']))


class WallInputTests(Case):
    def test_numbers(self):
        self.refuses_numbers(ma.evaluate_wall_mount, WALL, WALL_LIMITS)

    def test_counts(self):
        self.refuses_counts(ma.evaluate_wall_mount, WALL, WALL_COUNTS)

    def test_zero_is_refused_where_it_must_be_above(self):
        for name in without(WALL_LIMITS, 'bracket_mass_kg'):
            with self.subTest(name=name):
                self.refuses(ma.evaluate_wall_mount, {**WALL, name: 0}, text=name)

    def test_the_limits_themselves_are_accepted(self):
        for name, limits in WALL_LIMITS.items():
            for value in limits:
                with self.subTest(name=name, value=value):
                    self.assertEqual(wall(**{name: value})['inputs'][name], value)

    def test_more_top_fasteners_than_all_are_refused(self):
        self.refuses(ma.evaluate_wall_mount, {**WALL, 'top_fastener_count': 5}, text='at least top_fastener_count')

    def test_all_fasteners_in_the_top_row_are_accepted(self):
        self.assertTrue(wall(top_fastener_count=2, total_fastener_count=2)['ok'])

    def test_one_fastener_in_all_is_refused(self):
        self.refuses(ma.evaluate_wall_mount, {**WALL, 'top_fastener_count': 1, 'total_fastener_count': 1},
                     text='total_fastener_count')

    def test_substrate(self):
        for bad in ('plaster', 'WOOD_STUD', '', 1, True, ['wood_stud'], {}):
            with self.subTest(bad=bad):
                self.refuses(ma.evaluate_wall_mount, {**WALL, 'substrate': bad}, text='substrate')

    def test_flags(self):
        for name in ('has_safety_tether', 'overhead_walkway'):
            for bad in NOT_FLAGS:
                with self.subTest(name=name, bad=bad):
                    self.refuses(ma.evaluate_wall_mount, {**WALL, name: bad}, text=name)

    def test_missing_fields(self):
        self.refuses_missing(ma.evaluate_wall_mount, WALL)


class CeilingFigureTests(Case):
    def test_vertical_slings(self):
        report = ceiling(bridle_angle_deg=0)
        self.near(report['total_mass_kg'], 23)
        self.near(report['total_weight_n'], 225.55295)
        self.near(report['tension_per_point_n'], 112.776475)

    def test_a_case_worked_out_by_hand(self):
        report = ceiling()
        self.near(report['tension_per_point_n'], 225.55295 / math.sqrt(3))       # cos(30 deg) = sqrt(3) / 2
        self.near(report['governing_safety_factor'], 2000 * math.sqrt(3) / 225.55295)

    def test_tension_formula(self):
        for angle in (0, 10, 45, 59, 59.999):
            for points in (1, 2, 4):
                with self.subTest(angle=angle, points=points):
                    self.near(ceiling(bridle_angle_deg=angle, hang_point_count=points)['tension_per_point_n'],
                              23 * 9.80665 / (points * math.cos(angle * math.pi / 180)))

    def test_near_60_degrees_the_tension_doubles(self):
        ratio = (ceiling(bridle_angle_deg=59.9999)['tension_per_point_n']
                 / ceiling(bridle_angle_deg=0)['tension_per_point_n'])
        self.near(ratio, 2, 4)

    def test_no_hardware_mass(self):
        self.near(ceiling(hardware_mass_kg=0)['total_weight_n'], 20 * G)

    def test_the_capacity_and_the_limits_are_reported(self):
        report = ceiling()
        self.assertEqual((report['point_capacity_n'], report['minimum_safety_factor'],
                          report['target_safety_factor']), (2000, 5, 10))

    def test_the_inputs_are_accepted_again(self):
        report = ceiling()
        self.assertEqual(ma.evaluate_ceiling_mount(report['inputs']), report)


class CeilingJudgementTests(Case):
    def test_below_5_fails(self):
        for factor in (4.99999, 2, 0.1):
            with self.subTest(factor=factor):
                report = ceiling_at(factor)
                self.assertEqual((report['ok'], status(report, 'safety_factor')), (False, 'fail'))

    def test_from_5_to_10_warns(self):
        for factor in (5, 7, 9.99999):
            with self.subTest(factor=factor):
                report = ceiling_at(factor)
                self.near(report['governing_safety_factor'], factor)
                self.assertEqual((report['ok'], report['status']), (True, 'warn'))

    def test_from_10_passes(self):
        for factor in (10, 30):
            self.assertEqual(ceiling_at(factor)['status'], 'pass')

    def test_a_flatter_sling_can_fail_the_same_point(self):
        self.assertEqual(status(ceiling(point_ultimate_load_n=700, bridle_angle_deg=0), 'safety_factor'), 'warn')
        self.assertEqual(status(ceiling(point_ultimate_load_n=700, bridle_angle_deg=50), 'safety_factor'), 'fail')

    def test_a_missing_safety_cable_fails_closed(self):
        for mass in (0.1, 20):
            report = ceiling(speaker_mass_kg=mass, point_ultimate_load_n=1e6, has_secondary_safety_cable=False)
            self.assertEqual((report['ok'], status(report, 'secondary_safety_cable')), (False, 'fail'))

    def test_the_door_can_hit_the_speaker(self):
        for clearance in (0.05, 0.01, 0, -0.1, -20):
            with self.subTest(clearance=clearance):
                report = ceiling(garage_door_open_clearance_m=clearance)
                self.assertEqual((report['ok'], status(report, 'garage_door_clearance')), (False, 'fail'))

    def test_the_door_is_close(self):
        for clearance in (math.nextafter(0.05, 1), 0.1, 0.15):
            with self.subTest(clearance=clearance):
                report = ceiling(garage_door_open_clearance_m=clearance)
                self.assertEqual((report['status'], status(report, 'garage_door_clearance')), ('warn', 'warn'))

    def test_the_door_is_far_enough(self):
        for clearance in (math.nextafter(0.15, 1), 1, 20):
            self.assertEqual(ceiling(garage_door_open_clearance_m=clearance)['status'], 'pass')

    def test_without_a_door_clearance_the_check_is_skipped(self):
        for payload in (without(CEILING, 'garage_door_open_clearance_m'),
                        {**CEILING, 'garage_door_open_clearance_m': None}):
            report = ma.evaluate_ceiling_mount(payload)
            self.assertEqual((report['status'], status(report, 'garage_door_clearance')), ('pass', 'skipped'))
            self.assertIn('measure the clearance', ' '.join(report['recommendations']))

    def test_head_clearance(self):
        for bottom, expected in ((2.1, 'pass'), (2.5, 'pass'), (math.nextafter(2.1, 0), 'warn'), (1, 'warn')):
            with self.subTest(bottom=bottom):
                report = ceiling(speaker_bottom_height_m=bottom)
                self.assertEqual((report['status'], status(report, 'head_clearance')), (expected, expected))

    def test_several_troubles_are_all_listed(self):
        report = ceiling(point_ultimate_load_n=10, has_secondary_safety_cable=False, speaker_bottom_height_m=1,
                         garage_door_open_clearance_m=0)
        self.assertEqual((len(report['violations']), len(report['warnings'])), (3, 1))


class CeilingInputTests(Case):
    def test_numbers(self):
        self.refuses_numbers(ma.evaluate_ceiling_mount, CEILING, {**CEILING_LIMITS, 'bridle_angle_deg': (0, 60)})

    def test_counts(self):
        self.refuses_counts(ma.evaluate_ceiling_mount, CEILING, {'hang_point_count': (1, 64)})

    def test_the_limits_themselves_are_accepted(self):
        for name, limits in without(CEILING_LIMITS, 'ceiling_height_m', 'speaker_bottom_height_m').items():
            for value in limits:
                with self.subTest(name=name, value=value):
                    self.assertEqual(ceiling(**{name: value})['inputs'][name], value)
        report = ceiling(ceiling_height_m=20, speaker_bottom_height_m=0.001)
        self.assertEqual(report['inputs']['ceiling_height_m'], 20)

    def test_60_degrees_or_more_is_refused(self):
        for angle in (60, 60.0, 75, 90, 180):
            with self.subTest(angle=angle):
                self.refuses(ma.evaluate_ceiling_mount, {**CEILING, 'bridle_angle_deg': angle}, text='bridle_angle_deg')

    def test_just_below_60_degrees_is_accepted(self):
        self.assertTrue(ceiling(bridle_angle_deg=math.nextafter(60, 0))['ok'])

    def test_a_negative_angle_is_refused(self):
        self.refuses(ma.evaluate_ceiling_mount, {**CEILING, 'bridle_angle_deg': -1}, text='bridle_angle_deg')

    def test_the_bottom_must_be_below_the_ceiling(self):
        for bottom in (3, 3.5):
            self.refuses(ma.evaluate_ceiling_mount, {**CEILING, 'speaker_bottom_height_m': bottom},
                         text='below ceiling_height_m')
        self.assertTrue(ceiling(speaker_bottom_height_m=2.999)['ok'])

    def test_flags(self):
        for bad in NOT_FLAGS:
            with self.subTest(bad=bad):
                self.refuses(ma.evaluate_ceiling_mount, {**CEILING, 'has_secondary_safety_cable': bad},
                             text='has_secondary_safety_cable')

    def test_missing_fields(self):
        self.refuses_missing(ma.evaluate_ceiling_mount, CEILING)


class StandFigureTests(Case):
    def test_the_lever_arm_of_each_base(self):
        for base, lever in (('tripod', 0.2), ('round_plate', 0.4), ('square_plate', 0.4)):
            with self.subTest(base=base):
                self.near(stand(base_type=base)['effective_lever_arm_m'], lever)

    def test_a_square_plate_is_measured_by_half_its_side(self):
        side = 0.7
        self.near(stand(base_type='square_plate', base_radius_m=side / 2)['effective_lever_arm_m'], 0.35)

    def test_the_combined_centre_of_gravity(self):
        self.near(stand()['combined_cg_height_m'], (15 * 1.2 + 20 * 0.2) / 35)
        self.near(stand(stand_mass_kg=15, stand_cg_height_m=0)['combined_cg_height_m'], 0.6)

    def test_the_tilt_angle(self):
        for base, lever in (('tripod', 0.2), ('round_plate', 0.4)):
            self.near(stand(base_type=base)['static_tilt_angle_deg'], math.atan(lever / (22 / 35)) * 180 / math.pi)

    def test_45_degrees_if_the_lever_arm_equals_the_height(self):
        self.near(stand(speaker_cg_height_m=0.4, stand_cg_height_m=0.4)['static_tilt_angle_deg'], 45)

    def test_the_moments(self):
        report = stand()
        self.near(report['total_mass_kg'], 35)
        self.near(report['total_weight_n'], 343.23275)
        self.near(report['resisting_moment_nm'], 137.2931)
        self.near(report['overturning_moment_nm'], 54)
        self.near(report['tip_over_safety_factor'], 137.2931 / 54)

    def test_a_tripod_resists_half_as_much(self):
        self.near(stand()['tip_over_safety_factor'], 2 * stand(base_type='tripod')['tip_over_safety_factor'])

    def test_the_default_bump_is_45_n(self):
        for payload in (without(STAND, 'lateral_bump_force_n'), {**STAND, 'lateral_bump_force_n': None}):
            report = ma.evaluate_stand_stability(payload)
            self.assertEqual(report['inputs']['lateral_bump_force_n'], 45)
            self.near(report['overturning_moment_nm'], 45 * 1.2)

    def test_a_stated_bump(self):
        self.near(stand(lateral_bump_force_n=100)['overturning_moment_nm'], 120)

    def test_the_limits_are_reported(self):
        self.assertEqual((stand()['minimum_safety_factor'], stand()['target_safety_factor']), (1.5, 2.5))

    def test_the_inputs_are_accepted_again(self):
        report = stand()
        self.assertEqual(ma.evaluate_stand_stability(report['inputs']), report)


class StandJudgementTests(Case):
    def test_below_1_5_fails(self):
        for factor in (1.49999, 1, 0.1):
            with self.subTest(factor=factor):
                report = stand_at(factor)
                self.assertEqual((report['ok'], status(report, 'tip_over')), (False, 'fail'))

    def test_from_1_5_to_2_5_warns(self):
        for factor in (1.5, 2, 2.49999):
            with self.subTest(factor=factor):
                report = stand_at(factor)
                self.near(report['tip_over_safety_factor'], factor)
                self.assertEqual((report['ok'], report['status'], status(report, 'tip_over')), (True, 'warn', 'warn'))

    def test_from_2_5_passes(self):
        for factor in (2.5, 10):
            self.assertEqual(stand_at(factor)['status'], 'pass')

    def tilted(self, degrees):
        return stand(speaker_cg_height_m=1, stand_cg_height_m=1, base_radius_m=math.tan(degrees * math.pi / 180),
                     lateral_bump_force_n=1)

    def test_a_tilt_below_10_degrees_warns(self):
        for degrees in (9.9999, 5, 1):
            with self.subTest(degrees=degrees):
                report = self.tilted(degrees)
                self.assertEqual((report['ok'], report['status'], status(report, 'static_tilt')),
                                 (True, 'warn', 'warn'))

    def test_a_tilt_from_10_degrees_passes(self):
        for degrees in (10, 10.001, 40):
            self.assertEqual(self.tilted(degrees)['status'], 'pass')


class StandInputTests(Case):
    def test_numbers(self):
        self.refuses_numbers(ma.evaluate_stand_stability, STAND, STAND_LIMITS)

    def test_zero_is_refused_where_it_must_be_above(self):
        for name in without(STAND_LIMITS, 'stand_cg_height_m'):
            with self.subTest(name=name):
                self.refuses(ma.evaluate_stand_stability, {**STAND, name: 0}, text=name)

    def test_the_limits_themselves_are_accepted(self):
        for name, limits in STAND_LIMITS.items():
            for value in limits:
                with self.subTest(name=name, value=value):
                    self.assertEqual(stand(**{name: value})['inputs'][name], value)

    def test_base_type(self):
        for bad in ('square', 'TRIPOD', '', 3, True, ['tripod'], {}):
            with self.subTest(bad=bad):
                self.refuses(ma.evaluate_stand_stability, {**STAND, 'base_type': bad}, text='base_type')

    def test_missing_fields(self):
        self.refuses_missing(ma.evaluate_stand_stability, STAND)


class PayloadTests(Case):
    GOOD = (('evaluate_wall_mount', WALL), ('evaluate_ceiling_mount', CEILING), ('evaluate_stand_stability', STAND))

    def test_not_a_dict(self):
        for name, _ in self.GOOD:
            for bad in JUNK:
                if bad != {}:
                    with self.subTest(name=name, bad=repr(bad)[:20]):
                        self.refuses(getattr(ma, name), bad)

    def test_an_empty_payload(self):
        for name, _ in self.GOOD:
            self.refuses(getattr(ma, name), {}, 'missing_field')

    def test_unknown_fields(self):
        for name, payload in self.GOOD:
            for more in ('speaker_mass', 'applied', 'Speaker_mass_kg', ''):
                for value in (1, None):
                    with self.subTest(name=name, more=more, value=value):
                        self.refuses(getattr(ma, name), {**payload, more: value}, 'unknown_field')

    def test_field_names_that_are_no_short_text(self):
        for name, payload in self.GOOD:
            for more in (1, None, ('a',), 'x' * 65, 'a\nb'):
                with self.subTest(name=name, more=str(more)[:20]):
                    self.refuses(getattr(ma, name), {**payload, more: 1})

    def test_too_large(self):
        deep = []
        for _ in range(5000):
            deep = [deep]
        ring = []
        ring.append(ring)
        for name, payload in self.GOOD:
            for bad in (deep, ring, [0] * 1001, 'x' * 10001, 1 << 65):
                with self.subTest(name=name, bad=type(bad)):
                    self.refuses(getattr(ma, name), {**payload, 'speaker_mass_kg': bad}, 'too_large')

    def test_the_error(self):
        self.assertTrue(issubclass(ma.MountingAdvisorError, ValueError))
        with self.assertRaises(ma.MountingAdvisorError) as caught:
            wall(speaker_mass_kg=True)
        self.assertEqual(ma.error_payload(caught.exception), {
            'code': 'invalid_argument', 'message': 'payload.speaker_mass_kg: must be a number from 0.001 to 500 kg'})


class ReportTests(Case):
    def reports(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            yield index, result
            yield index, audit(function, payload, result)

    def test_the_status_of_every_plan(self):
        self.assertEqual(tuple(plan(index)[2]['status'] for index in range(len(PLANS))), STATUSES)

    def test_nothing_is_ever_applied(self):
        for index, report in self.reports():
            with self.subTest(index=index, kind=report['kind']):
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)

    def test_ready_for_json(self):
        for index, report in self.reports():
            with self.subTest(index=index, kind=report['kind']):
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_same_input_gives_the_same_result(self):
        for index in range(len(PLANS)):
            self.assertEqual(json.dumps(plan(index)[2]), json.dumps(plan(index)[2]))

    def test_the_input_is_not_changed(self):
        for index, (function, payload) in enumerate(PLANS):
            with self.subTest(index=index):
                before = copy.deepcopy(payload)
                result = getattr(ma, function)(payload)
                kept = copy.deepcopy(result)
                audit(function, payload, result)
                self.assertEqual(payload, before)
                self.assertEqual(result, kept)

    def test_a_changed_result_does_not_leak_into_the_next(self):
        first = wall()
        first['checks'].clear()
        first['inputs'].clear()
        self.assertEqual(wall(), plan(0)[2])

    def test_ok_status_and_messages_agree(self):
        for index, report in self.reports():
            with self.subTest(index=index, kind=report['kind']):
                levels = {item['status'] for item in report['checks']}
                worst = 'fail' if 'fail' in levels else 'warn' if 'warn' in levels else 'pass'
                self.assertEqual((report['status'], report['ok']), (worst, worst != 'fail'))
                self.assertEqual((bool(report['violations']), bool(report['warnings'])),
                                 ('fail' in levels, 'warn' in levels))

    def test_kinds_and_check_names(self):
        for index, kind, names in (
                (0, 'wall_mount', ['substrate', 'safety_factor', 'safety_tether']),
                (3, 'ceiling_mount', ['safety_factor', 'secondary_safety_cable', 'garage_door_clearance',
                                      'head_clearance']),
                (6, 'stand_stability', ['tip_over', 'static_tilt'])):
            report = plan(index)[2]
            self.assertEqual((report['schema_version'], report['kind']), (1, kind))
            self.assertEqual([item['name'] for item in report['checks']], names)

    def test_every_trouble_has_advice(self):
        for index, report in self.reports():
            if report['violations'] or (report['warnings'] and report['kind'] != 'audit'):
                with self.subTest(index=index, kind=report['kind']):
                    self.assertTrue(report['recommendations'])

    def test_the_safety_note(self):
        self.assertIn('no structural approval', wall()['safety_note'])


class AuditTests(Case):
    def test_genuine_results_are_accepted(self):
        for index, expected in enumerate(STATUSES):
            with self.subTest(index=index):
                function, payload, result = plan(index)
                report = audit(function, payload, result)
                self.assertEqual((report['ok'], report['kind'], report['errors']), (True, 'audit', []))
                self.assertEqual(report['status'], 'pass' if expected == 'pass' else 'warn')
                self.assertEqual((report['audited_function'], report['recomputed_ok'], report['recomputed_status']),
                                 (function, expected != 'fail', expected))
                self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)

    def test_a_result_that_went_through_json(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            self.assertTrue(audit(function, payload, json.loads(json.dumps(result)))['ok'])

    def test_whole_numbers_may_lose_their_point(self):
        function, payload, result = plan(0)
        result['minimum_safety_factor'], result['inputs']['speaker_mass_kg'] = 5, 12
        self.assertTrue(audit(function, payload, result)['ok'])

    def test_a_failing_mount_is_a_stated_risk(self):
        for index in (2, 5, 8):
            function, payload, result = plan(index)
            warnings = audit(function, payload, result)['warnings']
            for text in result['violations']:
                self.assertIn(f'Stated risk: {text}', warnings)

    def test_every_changed_value_is_found(self):
        for index in range(len(PLANS)):
            function, payload, genuine = plan(index)
            for path, value in spots(genuine):
                with self.subTest(index=index, path=path):
                    forged = copy.deepcopy(genuine)
                    put(forged, path, altered(value))
                    self.assertFalse(audit(function, payload, forged)['ok'])

    def test_every_missing_value_is_found(self):
        for index in range(len(PLANS)):
            function, payload, genuine = plan(index)
            for path, _ in spots(genuine):
                with self.subTest(index=index, path=path):
                    forged = copy.deepcopy(genuine)
                    remove(forged, path)
                    self.assertFalse(audit(function, payload, forged)['ok'])

    def test_every_wrong_type_is_found(self):
        function, payload, genuine = plan(2)
        for path, value in spots(genuine):
            for bad in (None, [], {}, 'x', NAN, INF, True, 0):
                if type(bad) is type(value) and bad == value:
                    continue
                with self.subTest(path=path, bad=bad):
                    forged = copy.deepcopy(genuine)
                    put(forged, path, bad)
                    self.assertFalse(audit(function, payload, forged)['ok'])

    def test_extra_fields(self):
        for path in ((), ('inputs',), ('checks', 0)):
            function, payload, result = plan(0)
            put(result, (*path, 'approved_by'), 'someone')
            report = audit(function, payload, result)
            self.assertFalse(report['ok'])
            self.assertIn('has an unknown field', report['errors'][0])

    def test_the_check_that_finds_it(self):
        for name, field, value in (('figures', 'governing_safety_factor', 99.0), ('verdict', 'status', 'pass'),
                                   ('verdict', 'ok', True), ('verdict', 'violations', []),
                                   ('structure', 'kind', 'ceiling_mount'), ('structure', 'safety_note', 'Safe.'),
                                   ('read_only', 'applied', True), ('read_only', 'live_sound_changed', True)):
            with self.subTest(field=field):
                function, payload, result = plan(2)
                report = audit(function, payload, {**result, field: value})
                self.assertEqual([item['name'] for item in report['checks'] if item['status'] == 'fail'], [name])

    def test_a_small_difference_in_a_figure(self):
        function, payload, result = plan(0)
        result['governing_safety_factor'] += 1e-6
        report = audit(function, payload, result)
        self.assertEqual(status(report, 'figures'), 'fail')
        self.assertIn('governing_safety_factor: does not match the recomputed', report['errors'][0])

    def test_the_flags_must_be_false(self):
        for flag in ('applied', 'live_sound_changed'):
            for bad in (True, 0, 0.0, None, '', 'false', [], {}):
                with self.subTest(flag=flag, bad=bad):
                    function, payload, result = plan(0)
                    report = audit(function, payload, {**result, flag: bad})
                    self.assertEqual((report['ok'], status(report, 'read_only')), (False, 'fail'))

    def test_a_missing_flag(self):
        for flag in ('applied', 'live_sound_changed'):
            function, payload, result = plan(0)
            self.assertEqual(status(audit(function, payload, without(result, flag)), 'read_only'), 'fail')

    def test_a_hidden_flag(self):
        for flag in ('applied', 'live_sound_changed'):
            for path in (('inputs',), ('checks', 0), ('checks', 1)):
                with self.subTest(flag=flag, path=path):
                    function, payload, result = plan(0)
                    put(result, (*path, flag), True)
                    self.assertEqual(status(audit(function, payload, result), 'read_only'), 'fail')

    def test_the_flags_are_checked_even_if_the_inputs_are_refused(self):
        report = ma.audit_mounting_plan(None, {**wall(), 'applied': True})
        self.assertEqual((status(report, 'structure'), status(report, 'read_only')), ('fail', 'fail'))
        self.assertEqual((status(report, 'figures'), status(report, 'verdict')), ('skipped', 'skipped'))

    def test_mismatched_function_or_payload(self):
        for one in range(len(PLANS)):
            for two in range(len(PLANS)):
                if one != two:
                    with self.subTest(one=one, two=two):
                        self.assertFalse(audit(*PLANS[one], plan(two)[2])['ok'])

    def test_unknown_function(self):
        for bad in ('audit_mounting_plan', 'open', '', None, 1, True, ['evaluate_wall_mount'], {}):
            with self.subTest(bad=bad):
                report = audit(bad, WALL, wall())
                self.assertEqual((report['ok'], report['audited_function'], report['recomputed_ok'],
                                  report['recomputed_status']), (False, None, None, None))

    def test_bad_inputs_object(self):
        good = {'function': 'evaluate_wall_mount', 'payload': WALL}
        for bad in (without(good, 'function'), without(good, 'payload'), {**good, 'more': 1}, {**good, 'payload': []},
                    {**good, 'payload': {}}, {**good, 'payload': {**WALL, 'speaker_mass_kg': 0}}, WALL):
            with self.subTest(bad=bad):
                report = ma.audit_mounting_plan(bad, wall())
                self.assertEqual((report['ok'], report['recomputed_ok']), (False, None))

    def test_bad_numbers_in_the_payload(self):
        for bad in (*NOT_NUMBERS, None):
            with self.subTest(bad=str(bad)[:20]):
                self.assertFalse(audit('evaluate_wall_mount', {**WALL, 'speaker_mass_kg': bad}, wall())['ok'])

    def test_junk_never_raises(self):
        for one in JUNK:
            for two in (*JUNK, wall()):
                with self.subTest(one=repr(one)[:20], two=repr(two)[:20]):
                    report = ma.audit_mounting_plan(one, two)
                    self.assertEqual((report['ok'], report['status']), (False, 'fail'))
                    self.assertTrue(report['errors'])
                    self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)
                    json.dumps(report, allow_nan=False)

    def test_cyclic_deep_and_oversized(self):
        cycle, ring, deep = {}, [], []
        cycle['checks'] = cycle
        ring.append(ring)
        for _ in range(5000):
            deep = [deep]
        for bad in (cycle, ring, deep, [0] * 50000, 'x' * 600000, ['x' * 10000] * 200, 1 << 5000):
            with self.subTest(bad=type(bad)):
                self.assertFalse(audit('evaluate_wall_mount', WALL, {**wall(), 'checks': bad})['ok'])
                self.assertFalse(audit('evaluate_wall_mount', bad, wall())['ok'])
                self.assertFalse(ma.audit_mounting_plan(bad, bad)['ok'])

    def test_an_unexpected_error_fails_closed(self):
        with mock.patch.dict(ma._FUNCTIONS, {'evaluate_wall_mount': mock.Mock(side_effect=RuntimeError('secret'))}):
            report = audit('evaluate_wall_mount', WALL, wall())
        self.assertFalse(report['ok'])
        self.assertIn('RuntimeError', report['errors'][0])
        self.assertNotIn('secret', json.dumps(report))

    def test_a_long_list_of_differences_is_cut(self):
        function, payload, result = plan(0)
        for name in ('total_mass_kg', 'total_weight_n', 'overturning_moment_nm', 'tension_per_top_fastener_n',
                     'shear_per_fastener_n', 'tension_safety_factor', 'shear_safety_factor'):
            result[name] += 1
        report = audit(function, payload, result)
        self.assertEqual((len(report['errors']), report['errors'][-1]), (6, '2 more of this kind.'))

    def test_errors_equal_violations(self):
        function, payload, result = plan(0)
        report = audit(function, payload, {**result, 'status': 'warn'})
        self.assertTrue(report['errors'])
        self.assertEqual(report['errors'], report['violations'])


class PurityTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library_is_imported(self):
        names = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.fail(f'unexpected import from {node.module}')
        self.assertEqual(names, {'json', 'math'})

    def test_no_name_that_reaches_outside(self):
        names = {node.id for node in ast.walk(self.TREE) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)}
        self.assertFalse(names & {'open', 'socket', 'subprocess', 'os', 'sys', 'exec', 'eval', '__import__', 'print',
                                  'input', 'environ', 'urlopen', 'Path', 'write', 'write_text', 'system'})

    def test_nothing_is_opened_while_it_runs(self):
        with mock.patch('builtins.open') as opened, mock.patch('socket.socket') as connected, \
                mock.patch('subprocess.Popen') as started:
            for index in range(len(PLANS)):
                self.assertTrue(audit(*plan(index))['ok'])
        for used in (opened, connected, started):
            used.assert_not_called()


class DocumentationTests(Case):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''

    def test_the_page_exists(self):
        self.assertTrue(self.TEXT.startswith('# Mounting advisor\n'))

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), 5)
        self.assertEqual(self.TEXT.count('```python'), 5)
        for code, expected in examples:
            with self.subTest(code=code[:200]):
                printed = io.StringIO()
                with contextlib.redirect_stdout(printed):
                    exec(compile(code, str(PAGE), 'exec'), {})
                self.assertEqual(printed.getvalue(), expected)

    def test_every_public_function_with_its_signature(self):
        public = {node.name for node in PurityTests.TREE.body
                  if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_')}
        functions = {*ma._FUNCTIONS, 'audit_mounting_plan', 'error_payload'}
        self.assertEqual(public, {*functions, 'MountingAdvisorError'})
        for name in functions:
            with self.subTest(name=name):
                self.assertIn(f'`{name}{inspect.signature(getattr(ma, name))}`', self.TEXT)

    def test_the_read_only_statement_and_the_formulas(self):
        for text in ('It is read-only', '"applied": false', '"live_sound_changed": false', 'There is no command',
                     'no structural approval', '9.80665', 'W * a / (s * n_top)', 'W / (n * cos(theta))',
                     '1 / (Ft / pull-out capacity + Fv / shear capacity)', '0.5 * R', '**Half the side**'):
            with self.subTest(text=text):
                self.assertIn(text, self.TEXT)

    def section(self, title):
        return self.TEXT.split(f'\n## {title}\n')[1].split('\n## ')[0].splitlines()

    def test_the_limits(self):
        for title, limits in (('Wall input', {**WALL_LIMITS, **WALL_COUNTS}),
                              ('Ceiling input', {**CEILING_LIMITS, 'hang_point_count': (1, 64)}),
                              ('Stand input', STAND_LIMITS)):
            for name, (low, high) in limits.items():
                with self.subTest(title=title, name=name):
                    rows = [row for row in self.section(title)
                            if row.startswith('| ') and f'`{name}`' in row.split('|')[1]]
                    self.assertEqual(len(rows), 1)
                    self.assertIn(f'{low} to {high}', rows[0])

    def test_the_capacity_table(self):
        rows = re.findall(r'^\| `(\w+)` \| `([\w/]+)` \| (\d+) \| (\d+) \|$', self.TEXT, re.MULTILINE)
        self.assertEqual(len(rows), 8)
        self.assertEqual({(one, two): (int(pullout), int(shear)) for one, two, pullout, shear in rows}, CAPACITIES)

    def test_the_bridle_table(self):
        for angle in (0, 15, 30, 45, 55):
            self.assertIn(f'| {angle} | {1 / math.cos(math.radians(angle)):.3f} |', self.TEXT)

    def test_every_name_is_described(self):
        names = {'pass', 'warn', 'fail', 'skipped', 'invalid_argument', 'unknown_field', 'missing_field',
                 'unknown_fastener', 'too_large', 'MountingAdvisorError', 'stated', 'lookup', 'tripod',
                 'round_plate', 'square_plate', 'fastener_ultimate_pullout_n', 'fastener_ultimate_shear_n'}
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for report in (result, audit(function, payload, result)):
                names |= {report['kind'], *payload, *(item['name'] for item in report['checks'])}
                names |= {key for path, _ in spots(report) for key in path if isinstance(key, str)}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_links_point_to_existing_targets(self):
        def anchors(text):
            return {re.sub(r'[^\w -]', '', line.lstrip('# ').lower()).replace(' ', '-')
                    for line in text.splitlines() if line.startswith('#')}
        targets = re.findall(r'\]\(([^)]+)\)', self.TEXT)
        self.assertTrue(targets)
        for target in targets:
            with self.subTest(target=target):
                name, _, anchor = target.partition('#')
                path = PAGE.parent / name if name else PAGE
                self.assertTrue(path.is_file())
                if anchor:
                    self.assertIn(anchor, anchors(path.read_text(encoding='utf-8')))

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'mounting_advisor.py'"), 1)
        self.assertIn("    'sweep_advisor.py',\n    'mounting_advisor.py',\n", text)


if __name__ == '__main__':
    unittest.main()
