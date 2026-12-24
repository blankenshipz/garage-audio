"""The vibration advisor: isolation mounts, rattle paths, validation, audit and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/vibration_advisor.py.
"""
import ast
import contextlib
import copy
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
from garage_audio import vibration_advisor as va

PAGE = ROOT / 'docs/vibration-advisor.md'
MODULE = ROOT / 'garage_audio/vibration_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {1: 2})

# Typed in here on their own.
BANDS = [20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0]
TYPES = {'elastomer_pad': (0.08, 20), 'neoprene_puck': (0.10, 25), 'sorbothane': (0.20, 20), 'coil_spring': (0.02, 50)}
LIMITS = {'enclosure_mass_kg': (0.1, 2000), 'stiffness_n_per_m': (1, 1e10), 'static_deflection_mm': (0.001, 1000),
          'damping_ratio': (0.0001, 1), 'unloaded_height_mm': (1, 1000), 'enclosure_height_mm': (10, 5000),
          'base_width_mm': (10, 5000), 'min_operating_hz': (1, 500), 'max_compression_pct': (0.1, 99.9)}
RATTLE_LIMITS = {'sub_peak_spl_db': (60, 140), 'natural_frequency_hz': (0.1, 500), 'high_pass_hz': (5, 200)}
MOUNT_REQUIRED = ('enclosure_mass_kg', 'mount_type', 'unloaded_height_mm', 'enclosure_height_mm', 'base_width_mm',
                  'min_operating_hz')
MOUNT_FLAGS = {'resonance_amplification_in_passband', 'pad_bottoming_out_risk', 'tip_over_stability_risk',
               'underloaded_mount_stiff', 'damping_outside_typical_range'}
RATTLE_FLAGS = {'high_spl', 'very_high_spl', 'many_rattle_sources', 'airborne_path_present', 'isolation_recommended',
                'garage_door_proximity_risk', 'mount_amplifies_rattle_band'}
SLAB, SUSPENDED, JOIST, SHOP = FLOORS = ('concrete_slab_on_grade', 'suspended_concrete', 'wood_joist_above_garage',
                                         'wood_frame_shop_floor')
BENEFITS = {SLAB: 'low', SUSPENDED: 'moderate', JOIST: 'high', SHOP: 'high'}
AIR, SOLID, BOTH = 'airborne', 'structure_borne', 'both'
PATHS = {'garage_door_track': (AIR, AIR, BOTH, AIR), 'tool_chest': (AIR, BOTH, SOLID, SOLID),
         'metal_shelving': (AIR, BOTH, BOTH, BOTH), 'fluorescent_fixtures': (AIR, AIR, BOTH, AIR),
         'drywall_studs': (AIR, BOTH, BOTH, BOTH)}
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}
AUDIT_CHECKS = ['structure', 'read_only', 'figures', 'verdict']

MOUNT = {'enclosure_mass_kg': 40, 'mount_type': 'sorbothane', 'static_deflection_mm': 5, 'unloaded_height_mm': 40,
         'enclosure_height_mm': 500, 'base_width_mm': 450, 'min_operating_hz': 25}
RATTLE = {'floor_structure': SLAB, 'sub_peak_spl_db': 90, 'rattle_sources': ['tool_chest']}


def mount(**changes):
    return va.design_isolation_mount({**MOUNT, **changes})


def rattle(**changes):
    return va.evaluate_structure_rattle({**RATTLE, **changes})


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def raised(report):
    """The names of the flags that are set."""
    return {name for name, found in report['flags'].items() if found}


def at(report, frequency):
    return next(band for band in report['bands'] if band['frequency_hz'] == frequency)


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


PLANS = (
    (va.design_isolation_mount, MOUNT),                                                             # 0: suitable
    (va.design_isolation_mount, {**MOUNT, 'static_deflection_mm': 0.5}),                            # 1: resonance
    (va.design_isolation_mount, {**MOUNT, 'static_deflection_mm': 12, 'enclosure_height_mm': 1500,
                                 'damping_ratio': 0.5}),                                            # 2: crushed
    (va.design_isolation_mount, {**without(MOUNT, 'static_deflection_mm'), 'stiffness_n_per_m': 3e4,
                                 'num_mounts': 6, 'min_operating_hz': 28}),                         # 3: extra band
    (va.evaluate_structure_rattle, RATTLE),                                                         # 4: suitable
    (va.evaluate_structure_rattle, {**RATTLE, 'floor_structure': JOIST, 'rattle_sources': list(PATHS),
                                    'sub_peak_spl_db': 112, 'near_garage_door': True}),             # 5: refused
    (va.evaluate_structure_rattle, {**RATTLE, 'floor_structure': SHOP, 'isolation_used': True,
                                    'natural_frequency_hz': 30, 'high_pass_hz': 40}),               # 6: warning
    (va.evaluate_structure_rattle, {**RATTLE, 'rattle_sources': []}),                               # 7: nothing
)


def plan(index):
    function, payload = PLANS[index]
    return copy.deepcopy(payload), function(payload)


class Case(unittest.TestCase):
    maxDiff = None

    def refuses(self, function, payload, code='invalid_argument', text=''):
        with self.assertRaises(va.VibrationAdvisorError) as caught:
            function(payload)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(text, caught.exception.message)

    def near(self, value, expected, relative=1e-5):
        self.assertTrue(math.isclose(value, expected, rel_tol=relative), f'{value} is not about {expected}')


class MountPhysicsTests(Case):
    def test_load_and_stiffness_per_mount(self):
        report = mount()
        self.assertEqual(report['mass_per_mount_kg'], 10)
        self.assertEqual(report['force_per_mount_n'], 98.0665)
        report = mount()
        self.near(report['stiffness_n_per_m'], 98.0665 / 0.005)
        self.near(report['total_stiffness_n_per_m'], 4 * 98.0665 / 0.005)

    def test_natural_frequency_from_deflection(self):
        for delta in (0.5, 1, 2, 5, 10, 25):
            with self.subTest(delta=delta):
                self.near(mount(static_deflection_mm=delta)['natural_frequency_hz'], 15.76 / math.sqrt(delta), 1e-3)

    def test_natural_frequency_from_stiffness_and_load(self):
        for stiffness in (5e3, 2e4, 1e6):
            with self.subTest(stiffness=stiffness):
                report = mount(static_deflection_mm=None, stiffness_n_per_m=stiffness)
                self.near(report['natural_frequency_hz'], math.sqrt(stiffness / 10) / (2 * math.pi))
        self.assertEqual(mount()['natural_frequency_hz'], mount(enclosure_mass_kg=80)['natural_frequency_hz'])

    def test_isolation_starts_at_sqrt_two(self):
        for delta in (0.5, 5, 30):
            report = mount(static_deflection_mm=delta)
            self.near(report['isolation_start_hz'], math.sqrt(2) * report['natural_frequency_hz'])

    def test_transmissibility_is_one_where_isolation_starts(self):
        for damping in (0.01, 0.1, 0.5, 1):
            with self.subTest(damping=damping):
                start = mount(damping_ratio=damping)['isolation_start_hz']
                band = mount(damping_ratio=damping, min_operating_hz=start)['at_min_operating']
                self.assertAlmostEqual(band['transmissibility'], 1, places=5)
                self.assertAlmostEqual(band['frequency_ratio'], math.sqrt(2), places=5)

    def test_transmissibility_at_resonance(self):
        for damping in (0.02, 0.08, 0.2, 1):
            with self.subTest(damping=damping):
                expected = math.sqrt(1 + (2 * damping) ** 2) / (2 * damping)
                report = mount(damping_ratio=damping)
                self.near(report['peak_transmissibility'], expected)
                self.near(report['peak_transmissibility_db'], 20 * math.log10(expected))
                band = mount(damping_ratio=damping, min_operating_hz=report['natural_frequency_hz'])['at_min_operating']
                self.near(band['transmissibility'], expected, 1e-4)

    def test_transmissibility_by_hand(self):
        band = at(mount(), 40.0)
        ratio = 40 / (math.sqrt(9.80665 / 0.005) / (2 * math.pi))
        term = (2 * 0.2 * ratio) ** 2
        self.near(band['frequency_ratio'], ratio)
        self.near(band['transmissibility'], math.sqrt((1 + term) / ((1 - ratio ** 2) ** 2 + term)), 1e-4)

    def test_transmissibility_far_above_and_far_below_resonance(self):
        report = mount(static_deflection_mm=300, damping_ratio=0.001)
        values = [band['transmissibility'] for band in report['bands']]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertLess(values[-1], 1e-3)
        band = mount(static_deflection_mm=0.01, min_operating_hz=1)['at_min_operating']
        self.assertAlmostEqual(band['transmissibility'], 1, places=3)
        self.assertTrue(band['amplifies'])

    def test_damping_lowers_the_peak_and_costs_isolation_high_up(self):
        peaks = [mount(damping_ratio=damping)['peak_transmissibility'] for damping in (0.02, 0.05, 0.1, 0.2, 0.5)]
        self.assertEqual(peaks, sorted(peaks, reverse=True))
        values = [at(mount(damping_ratio=damping), 125.0)['transmissibility'] for damping in (0.02, 0.05, 0.1, 0.2, 0.5)]
        self.assertEqual(values, sorted(values))

    def test_damping_does_not_move_the_frequencies(self):
        low, high = mount(damping_ratio=0.02), mount(damping_ratio=0.25)
        for field in ('natural_frequency_hz', 'isolation_start_hz', 'static_deflection_mm'):
            self.assertEqual(low[field], high[field])

    def test_stiffness_and_deflection_are_equivalent(self):
        first = mount()
        second = mount(static_deflection_mm=None, stiffness_n_per_m=98.0665 / 0.005)
        for field in without(first, 'inputs'):
            with self.subTest(field=field):
                self.assertEqual(first[field], second[field])

    def test_twice_the_mounts_halve_the_load(self):
        fixed = {'static_deflection_mm': None, 'stiffness_n_per_m': 2e4}
        few, many = mount(**fixed), mount(**fixed, num_mounts=8)
        self.near(many['mass_per_mount_kg'], few['mass_per_mount_kg'] / 2)
        self.near(many['static_deflection_mm'], few['static_deflection_mm'] / 2)
        self.near(many['natural_frequency_hz'], few['natural_frequency_hz'] * math.sqrt(2))
        self.near(many['total_stiffness_n_per_m'], few['total_stiffness_n_per_m'] * 2)

    def test_four_times_the_stiffness_doubles_the_frequency(self):
        soft, hard = (mount(static_deflection_mm=None, stiffness_n_per_m=value) for value in (1e4, 4e4))
        self.near(hard['natural_frequency_hz'], 2 * soft['natural_frequency_hz'])

    def test_decibels_signs_and_amplification(self):
        for band in mount(static_deflection_mm=0.5)['bands']:
            with self.subTest(frequency=band['frequency_hz']):
                self.assertAlmostEqual(band['transmissibility_db'], 20 * math.log10(band['transmissibility']), places=3)
                self.assertEqual(band['isolation_db'], -band['transmissibility_db'])
                self.assertIs(band['amplifies'], band['transmissibility'] > 1)
        report = mount(static_deflection_mm=0.3)
        for band in report['bands']:
            self.assertIs(band['amplifies'], band['frequency_hz'] < report['isolation_start_hz'])
        self.assertEqual({band['amplifies'] for band in report['bands']}, {True, False})


class MountBoundTests(Case):
    def test_the_isolation_bounds_are_sufficient(self):
        report = mount()
        stiffness, deflection = (report[name] for name in ('max_stiffness_for_isolation_n_per_m',
                                                           'min_deflection_for_isolation_mm'))
        self.near(stiffness, 10 * (2 * math.pi * 25) ** 2 / 2)
        for good, bad in (({'static_deflection_mm': None, 'stiffness_n_per_m': stiffness},
                           {'static_deflection_mm': None, 'stiffness_n_per_m': stiffness * 1.001}),
                          ({'static_deflection_mm': deflection}, {'static_deflection_mm': deflection * 0.999})):
            self.assertFalse(mount(**good)['flags']['resonance_amplification_in_passband'])
            self.assertTrue(mount(**bad)['flags']['resonance_amplification_in_passband'])

    def test_the_compression_bounds_are_sufficient(self):
        report = mount()
        self.assertEqual(report['max_deflection_for_compression_mm'], 8)
        for change in ({'static_deflection_mm': 8},
                       {'static_deflection_mm': None,
                        'stiffness_n_per_m': report['min_stiffness_for_compression_n_per_m']}):
            self.assertFalse(mount(**change)['flags']['pad_bottoming_out_risk'])

    def test_the_least_height_satisfies_both(self):
        height = mount()['min_unloaded_height_for_isolation_mm']
        report = mount(unloaded_height_mm=height)
        self.near(report['max_deflection_for_compression_mm'], report['min_deflection_for_isolation_mm'])

    def test_contradicting_bounds_ask_for_a_taller_mount(self):
        report = mount(static_deflection_mm=0.5, unloaded_height_mm=2)
        self.assertIn('mount at least 4.0 mm tall', ' '.join(report['recommendations']))
        self.assertNotIn('mm tall', ' '.join(mount(static_deflection_mm=0.5)['recommendations']))


class MountFlagTests(Case):
    def test_a_good_mount_has_no_flag(self):
        report = mount()
        self.assertEqual(set(report['flags']), MOUNT_FLAGS)
        self.assertEqual(raised(report), set())
        self.assertEqual((report['ok'], report['severity'], report['verdict']), (True, 'ok', 'suitable'))
        self.assertEqual(report['warnings'] + report['violations'] + report['recommendations'], [])

    def test_resonance_in_the_passband(self):
        report = mount(static_deflection_mm=1.1, min_operating_hz=20)
        self.assertEqual(raised(report), {'resonance_amplification_in_passband'})
        self.assertEqual((report['ok'], report['severity']), (False, 'action_required'))
        self.assertEqual(check(report, 'isolation')['status'], 'fail')
        self.assertIn('softer mounts', report['recommendations'][0])

    def test_isolation_that_starts_exactly_at_the_lowest_frequency(self):
        start = mount()['isolation_start_hz']
        self.assertNotIn('resonance_amplification_in_passband', raised(mount(min_operating_hz=start)))
        self.assertIn('resonance_amplification_in_passband', raised(mount(min_operating_hz=start - 1e-5)))

    def test_bottoming_out(self):
        report = mount(static_deflection_mm=10)
        self.assertEqual(raised(report), {'pad_bottoming_out_risk'})
        self.assertEqual(report['static_compression_pct'], 25)
        self.assertEqual(report['verdict'], 'do_not_use_as_is')

    def test_exactly_the_largest_compression(self):
        for name, (_, limit) in TYPES.items():
            with self.subTest(name=name):
                exact = 40 * limit / 100
                self.assertNotIn('pad_bottoming_out_risk', raised(mount(mount_type=name, static_deflection_mm=exact)))
                self.assertIn('pad_bottoming_out_risk', raised(mount(mount_type=name, static_deflection_mm=exact + .01)))

    def test_a_tall_enclosure_on_soft_mounts(self):
        report = mount(enclosure_height_mm=1500)
        self.assertEqual(raised(report), {'tip_over_stability_risk'})
        self.assertEqual((report['ok'], report['severity']), (True, 'warn'))
        advice = ' '.join(report['recommendations'])
        for text in ('outrigger plinth', 'anti-tip straps', 'wall tether'):
            self.assertIn(text, advice)

    def test_exactly_the_aspect_limit(self):
        report = mount(enclosure_height_mm=1000, base_width_mm=400)
        self.assertEqual(report['aspect_ratio'], 2.5)
        self.assertNotIn('tip_over_stability_risk', raised(report))
        self.assertIn('tip_over_stability_risk', raised(mount(enclosure_height_mm=1001, base_width_mm=400)))

    def test_soft_by_deflection_or_by_compression(self):
        tall = {'enclosure_height_mm': 1500}
        for deflection, height, soft in ((3, 100, True), (2.99, 100, False), (2, 20, True), (1.99, 20, False)):
            with self.subTest(deflection=deflection, height=height):
                report = mount(**tall, static_deflection_mm=deflection, unloaded_height_mm=height)
                self.assertIs(report['flags']['tip_over_stability_risk'], soft)

    def test_an_underloaded_mount(self):
        report = mount(static_deflection_mm=0.9)
        self.assertEqual(raised(report), {'underloaded_mount_stiff'})
        self.assertIn('practically rigid', report['warnings'][0])

    def test_exactly_one_millimetre(self):
        self.assertNotIn('underloaded_mount_stiff', raised(mount(static_deflection_mm=1.0)))
        self.assertIn('underloaded_mount_stiff', raised(mount(static_deflection_mm=0.9999)))
        exact = mount(static_deflection_mm=None, stiffness_n_per_m=98066.5)
        self.assertEqual(exact['static_deflection_mm'], 1)
        self.assertNotIn('underloaded_mount_stiff', raised(exact))

    def test_damping_outside_the_typical_range(self):
        for damping, odd in ((0.0199, True), (0.02, False), (0.25, False), (0.2501, True)):
            with self.subTest(damping=damping):
                self.assertIs(mount(damping_ratio=damping)['flags']['damping_outside_typical_range'], odd)

    def test_the_worst_check_decides(self):
        report = mount(static_deflection_mm=12, enclosure_height_mm=1500, damping_ratio=0.5)
        self.assertEqual(raised(report), {'pad_bottoming_out_risk', 'tip_over_stability_risk',
                                          'damping_outside_typical_range'})
        self.assertEqual(report['severity'], 'action_required')
        self.assertEqual((len(report['violations']), len(report['warnings'])), (1, 2))


class MountDefaultTests(Case):
    def test_four_mounts(self):
        self.assertEqual(mount()['inputs']['num_mounts'], 4)
        self.assertEqual(mount(), mount(num_mounts=4))

    def test_damping_and_compression_per_type_unless_given(self):
        self.assertEqual(set(va.MOUNT_TYPES), set(TYPES))
        for name, (damping, compression) in TYPES.items():
            with self.subTest(name=name):
                report = mount(mount_type=name)
                self.assertEqual(report['damping_ratio'], damping)
                self.assertEqual(report['inputs']['max_compression_pct'], compression)
        report = mount(damping_ratio=0.15, max_compression_pct=12)
        self.assertEqual(report['damping_ratio'], 0.15)
        self.assertIn('pad_bottoming_out_risk', raised(report))

    def test_the_standard_bands_are_not_repeated(self):
        self.assertEqual([band['frequency_hz'] for band in mount()['bands']], BANDS)
        for frequency in BANDS:
            for value in (frequency, int(frequency)) if frequency.is_integer() else (frequency,):
                report = mount(min_operating_hz=value)
                self.assertEqual([band['frequency_hz'] for band in report['bands']], BANDS)
                self.assertEqual(report['at_min_operating'], at(report, frequency))

    def test_another_lowest_frequency_is_added_in_order(self):
        for frequency in (16, 28, 200):
            report = mount(min_operating_hz=frequency)
            self.assertEqual([band['frequency_hz'] for band in report['bands']], sorted([*BANDS, frequency]))
            self.assertEqual(report['at_min_operating'], at(report, frequency))


class MountValidationTests(Case):
    def test_not_an_object(self):
        for junk in JUNK:
            with self.subTest(junk=str(junk)[:20]), self.assertRaises(va.VibrationAdvisorError):
                va.design_isolation_mount(junk)

    def test_missing_fields(self):
        for name in MOUNT_REQUIRED:
            with self.subTest(name=name):
                self.refuses(va.design_isolation_mount, without(MOUNT, name), 'missing_field', name)
                self.refuses(va.design_isolation_mount, {**MOUNT, name: None}, 'missing_field', name)

    def test_an_unknown_field(self):
        self.refuses(va.design_isolation_mount, {**MOUNT, 'mass': 3}, 'unknown_field', 'mass')
        self.refuses(va.design_isolation_mount, {**MOUNT, 'mass': None}, 'unknown_field', 'mass')

    def test_not_a_number(self):
        for name in (*LIMITS, 'num_mounts'):
            for odd in NOT_NUMBERS:
                with self.subTest(name=name, odd=str(odd)[:20]), self.assertRaises(va.VibrationAdvisorError):
                    mount(**{'static_deflection_mm': None, name: odd})

    def test_a_boolean_is_never_a_number(self):
        for name in (*LIMITS, 'num_mounts'):
            for odd in (True, False):
                with self.subTest(name=name, odd=odd):
                    self.refuses(va.design_isolation_mount, {**MOUNT, name: odd}, text=name)

    def test_the_limits_belong_to_the_range_and_zero_does_not(self):
        base = without(MOUNT, 'static_deflection_mm')
        for name, ends in LIMITS.items():
            payload = base if name == 'stiffness_n_per_m' else MOUNT
            for value, beyond in zip(ends, (ends[0] * 0.99, ends[1] * 1.01)):
                with self.subTest(name=name, value=value):
                    report = va.design_isolation_mount({**payload, name: value})
                    self.assertEqual(report['inputs'][name], value)
                    json.dumps(report, allow_nan=False)
                    self.refuses(va.design_isolation_mount, {**payload, name: beyond}, text=name)
        for name in LIMITS:
            for value in (0, -1, -0.0):
                with self.subTest(name=name, value=value):
                    self.refuses(va.design_isolation_mount, {**MOUNT, name: value}, text=name)

    def test_the_number_of_mounts(self):
        for value in (1, 64):
            self.assertEqual(mount(num_mounts=value)['inputs']['num_mounts'], value)
        for value in (0, -4, 65, 4.0, 4.5, '4'):
            with self.subTest(value=value):
                self.refuses(va.design_isolation_mount, {**MOUNT, 'num_mounts': value}, text='num_mounts')

    def test_the_mount_type(self):
        for value in ('rubber', 'Sorbothane', '', 1, True, ['sorbothane'], {}):
            with self.subTest(value=value):
                self.refuses(va.design_isolation_mount, {**MOUNT, 'mount_type': value}, text='mount_type')

    def test_neither_stiffness_nor_deflection(self):
        self.refuses(va.design_isolation_mount, without(MOUNT, 'static_deflection_mm'), 'missing_field',
                     'stiffness_n_per_m')

    def test_stiffness_and_deflection_that_agree(self):
        for deflection in (4.96, 5, 5.04):
            report = mount(static_deflection_mm=deflection, stiffness_n_per_m=19613.3)
            self.assertEqual(report['static_deflection_mm'], 5)

    def test_stiffness_and_deflection_that_contradict(self):
        for deflection in (4.94, 5.06, 50):
            with self.subTest(deflection=deflection):
                self.refuses(va.design_isolation_mount,
                             {**MOUNT, 'static_deflection_mm': deflection, 'stiffness_n_per_m': 19613.3},
                             'conflicting_fields', 'contradicts')

    def test_too_large_or_endless(self):
        endless = {}
        endless['loop'] = endless
        for value in (endless, list(range(2000)), 'x' * 9000, 2 ** 65):
            with self.subTest(value=type(value).__name__):
                self.refuses(va.design_isolation_mount, {**MOUNT, 'mount_type': value}, 'too_large')


class RattlePathTests(Case):
    def test_the_benefit_per_floor(self):
        self.assertEqual(tuple(va.FLOORS), FLOORS)
        for floor, benefit in BENEFITS.items():
            with self.subTest(floor=floor):
                report = rattle(floor_structure=floor)
                self.assertEqual((report['floor_structure'], report['isolation_benefit']), (floor, benefit))
                self.assertIn('ounts', report['floor_note'])

    def test_the_path_of_every_source_on_every_floor(self):
        self.assertEqual(set(va.RATTLE_SOURCES), set(PATHS))
        for name, paths in PATHS.items():
            for floor, path in zip(FLOORS, paths):
                with self.subTest(name=name, floor=floor):
                    report = rattle(floor_structure=floor, rattle_sources=[name])
                    source, = report['sources']
                    self.assertEqual((source['source'], source['dominant_path']), (name, path))
                    self.assertIs(source['isolation_helps'], path != AIR)
                    self.assertEqual(report['airborne_sources'], [name] if path != SOLID else [])
                    self.assertEqual(report['structure_borne_sources'], [name] if path != AIR else [])

    def test_everything_is_airborne_on_a_slab(self):
        report = rattle(rattle_sources=list(PATHS))
        self.assertEqual(report['airborne_sources'], list(PATHS))
        self.assertEqual(report['structure_borne_sources'], [])
        self.assertFalse(report['flags']['isolation_recommended'])
        self.assertNotIn('Put the subwoofer on isolation mounts', ' '.join(report['recommendations']))

    def test_airborne_rattle_is_not_promised_to_mounts(self):
        text = 'Do not expect isolation mounts to stop the airborne part of: garage_door_track.'
        self.assertIn(text, ' '.join(rattle(rattle_sources=['garage_door_track'])['recommendations']))
        self.assertNotIn('Do not expect', ' '.join(rattle(floor_structure=SHOP)['recommendations']))

    def test_mounts_are_recommended_on_a_wooden_floor(self):
        report = rattle(floor_structure=SHOP)
        self.assertEqual(raised(report), {'isolation_recommended'})
        self.assertIn(va._MOUNT_MITIGATION, report['sources'][0]['mitigations'])
        self.assertIn(va._MOUNT_MITIGATION, report['recommendations'])

    def test_mounts_in_use_are_not_recommended_again(self):
        report = rattle(floor_structure=SHOP, isolation_used=True)
        self.assertFalse(report['flags']['isolation_recommended'])
        self.assertNotIn(va._MOUNT_MITIGATION, report['recommendations'])

    def test_the_mitigations_of_every_source(self):
        for name, words in {'garage_door_track': ('nylon rollers', 'weatherstrip', 'away from the door', 'professional'),
                            'tool_chest': ('felt or neoprene', 'latch'),
                            'metal_shelving': ('felt or neoprene', 'anchor'),
                            'fluorescent_fixtures': ('Switch the power off', 'LED'),
                            'drywall_studs': ('screw the drywall to the studs',)}.items():
            report = rattle(rattle_sources=[name])
            for word in words:
                with self.subTest(name=name, word=word):
                    self.assertIn(word, ' '.join(report['sources'][0]['mitigations']))
                    self.assertIn(word, ' '.join(report['recommendations']))

    def test_high_pass_advice(self):
        text = 'A high-pass filter helps'
        for value, advised in ((None, True), (20, True), (35, True), (35.1, False), (80, False)):
            with self.subTest(value=value):
                self.assertIs(text in ' '.join(rattle(high_pass_hz=value)['recommendations']), advised)
        self.assertNotIn(text, ' '.join(rattle(floor_structure=SHOP)['recommendations']))


class RattleSeverityTests(Case):
    def test_the_level_decides(self):
        for level, severity, flags in ((60, 'ok', set()), (99.9, 'ok', set()), (100, 'warn', {'high_spl'}),
                                       (109.9, 'warn', {'high_spl'}),
                                       (110, 'action_required', {'high_spl', 'very_high_spl'}),
                                       (140, 'action_required', {'high_spl', 'very_high_spl'})):
            with self.subTest(level=level):
                report = rattle(sub_peak_spl_db=level)
                self.assertEqual((report['severity'], report['sources'][0]['severity']), (severity, severity))
                self.assertEqual(raised(report), {*flags, 'airborne_path_present'})

    def test_the_door_track_is_worse_near_the_door(self):
        for level, far, near in ((90, 'ok', 'warn'), (105, 'warn', 'action_required'), (120, *['action_required'] * 2)):
            with self.subTest(level=level):
                door = {'rattle_sources': ['garage_door_track'], 'sub_peak_spl_db': level}
                self.assertEqual(rattle(**door)['severity'], far)
                report = rattle(**door, near_garage_door=True)
                self.assertEqual(report['severity'], near)
                self.assertTrue(report['flags']['garage_door_proximity_risk'])

    def test_near_the_door_without_a_known_rattle(self):
        report = rattle(near_garage_door=True)
        self.assertEqual(report['severity'], 'ok')
        self.assertFalse(report['flags']['garage_door_proximity_risk'])
        self.assertIn('Check the garage door for rattle too', ' '.join(report['recommendations']))

    def test_three_sources_are_one_step_worse(self):
        names = list(PATHS)[1:]
        for count, severity in ((2, 'ok'), (3, 'warn'), (4, 'warn')):
            report = rattle(rattle_sources=names[:count])
            self.assertEqual((report['source_count'], report['severity']), (count, severity))
            self.assertIs(report['flags']['many_rattle_sources'], count >= 3)
        self.assertEqual(rattle(rattle_sources=names[:3], sub_peak_spl_db=100)['severity'], 'action_required')

    def test_no_source(self):
        for level, severity in ((90, 'ok'), (109, 'ok'), (110, 'warn')):
            report = rattle(rattle_sources=[], sub_peak_spl_db=level)
            self.assertEqual(report['severity'], severity)
            self.assertEqual((report['source_count'], report['sources']), (0, []))
            self.assertFalse(report['flags']['airborne_path_present'])

    def test_all_flags_are_booleans(self):
        for index in (4, 5, 6, 7):
            flags = plan(index)[1]['flags']
            self.assertEqual(set(flags), RATTLE_FLAGS)
            self.assertEqual({type(value) for value in flags.values()}, {bool})


class RattleTuningTests(Case):
    def test_mounts_that_amplify_the_rattle_band(self):
        report = rattle(floor_structure=SHOP, isolation_used=True, natural_frequency_hz=30)
        self.assertEqual(raised(report), {'mount_amplifies_rattle_band'})
        self.near(report['mount_isolation_start_hz'], 30 * math.sqrt(2))
        self.assertEqual((report['severity'], check(report, 'mount_tuning')['status']), ('warn', 'warn'))

    def test_the_limit_of_the_rattle_band(self):
        for natural, found in ((24.7, False), (24.8, True)):
            report = rattle(floor_structure=JOIST, isolation_used=True, natural_frequency_hz=natural)
            self.assertIs(report['flags']['mount_amplifies_rattle_band'], found)

    def test_a_slab_does_not_carry_it(self):
        for floor in FLOORS:
            report = rattle(floor_structure=floor, isolation_used=True, natural_frequency_hz=30)
            self.assertIs(report['flags']['mount_amplifies_rattle_band'], floor != SLAB)

    def test_without_a_natural_frequency_the_check_is_skipped(self):
        for used, text in ((False, 'No isolation mounts'), (True, 'not known')):
            report = rattle(isolation_used=used)
            self.assertIn(text, check(report, 'mount_tuning')['message'])
            self.assertEqual(check(report, 'mount_tuning')['status'], 'skipped')
            self.assertIsNone(report['mount_isolation_start_hz'])
            self.assertIs('Give natural_frequency_hz' in ' '.join(report['recommendations']), used)

    def test_the_two_functions_fit_together(self):
        design = mount()
        report = rattle(floor_structure=SHOP, isolation_used=True,
                        natural_frequency_hz=design['natural_frequency_hz'])
        self.near(report['mount_isolation_start_hz'], design['isolation_start_hz'])
        self.assertEqual(report['severity'], 'ok')


class RattleValidationTests(Case):
    def test_not_an_object(self):
        for junk in JUNK:
            with self.subTest(junk=str(junk)[:20]), self.assertRaises(va.VibrationAdvisorError):
                va.evaluate_structure_rattle(junk)

    def test_missing_and_unknown_fields(self):
        for name in RATTLE:
            self.refuses(va.evaluate_structure_rattle, without(RATTLE, name), 'missing_field', name)
        self.refuses(va.evaluate_structure_rattle, {**RATTLE, 'spl': 100}, 'unknown_field', 'spl')

    def test_not_a_number(self):
        for name in RATTLE_LIMITS:
            for odd in NOT_NUMBERS:
                with self.subTest(name=name, odd=str(odd)[:20]), self.assertRaises(va.VibrationAdvisorError):
                    rattle(**{'isolation_used': True, name: odd})

    def test_the_limits_belong_to_the_range(self):
        for name, (low, high) in RATTLE_LIMITS.items():
            for value in (low, high):
                self.assertEqual(rattle(**{'isolation_used': True, name: value})['inputs'][name], value)
            for value in (low * 0.99, high * 1.01, -1):
                with self.subTest(name=name, value=value):
                    self.refuses(va.evaluate_structure_rattle, {**RATTLE, 'isolation_used': True, name: value}, text=name)

    def test_a_number_is_never_a_boolean(self):
        for name in ('isolation_used', 'near_garage_door'):
            for odd in (0, 1, 0.0, 'true', []):
                with self.subTest(name=name, odd=odd):
                    self.refuses(va.evaluate_structure_rattle, {**RATTLE, name: odd}, text=name)

    def test_the_sources(self):
        for odd in ('tool_chest', {'tool_chest': 1}, 3, True, ['window'], [None], [1], [['tool_chest']],
                    ['tool_chest', 'tool_chest']):
            with self.subTest(odd=odd):
                self.refuses(va.evaluate_structure_rattle, {**RATTLE, 'rattle_sources': odd}, text='rattle_sources')

    def test_the_floor(self):
        for odd in ('carpet', '', 1, True, [SLAB]):
            with self.subTest(odd=odd):
                self.refuses(va.evaluate_structure_rattle, {**RATTLE, 'floor_structure': odd}, text='floor_structure')

    def test_a_natural_frequency_needs_mounts(self):
        self.refuses(va.evaluate_structure_rattle, {**RATTLE, 'natural_frequency_hz': 8}, 'conflicting_fields')


class ReportTests(Case):
    def test_nothing_is_ever_applied(self):
        for index in range(len(PLANS)):
            inputs, result = plan(index)
            for report in (result, va.audit_vibration_plan(inputs, result), va.audit_vibration_plan(None, None)):
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)

    def test_the_same_input_gives_the_same_result(self):
        for index in range(len(PLANS)):
            (inputs, first), (_, second) = plan(index), plan(index)
            self.assertEqual(json.dumps(first), json.dumps(second))
            self.assertEqual(json.dumps(va.audit_vibration_plan(inputs, first)),
                             json.dumps(va.audit_vibration_plan(inputs, second)))

    def test_the_input_is_not_changed(self):
        for function, payload in PLANS:
            before = copy.deepcopy(payload)
            result = function(payload)
            kept = copy.deepcopy(result)
            va.audit_vibration_plan(payload, result)
            self.assertEqual((payload, result), (before, kept))

    def test_the_stated_inputs_give_the_same_result(self):
        for function, payload in PLANS:
            result = function(payload)
            self.assertEqual(function(result['inputs']), result)

    def test_severity_verdict_and_status_belong_together(self):
        seen = set()
        for index in range(len(PLANS)):
            report = plan(index)[1]
            seen.add(report['severity'])
            self.assertEqual(report['verdict'], VERDICTS[report['severity']])
            self.assertEqual(report['status'], STATUS[report['severity']])
            self.assertIs(report['ok'], report['severity'] != 'action_required')
        self.assertEqual(seen, set(VERDICTS))

    def test_garage_safety_guidance(self):
        for index in range(len(PLANS)):
            note = plan(index)[1]['safety_note']
            for text in ('Read-only', 'load rating', 'enough people', 'tether', 'tip'):
                self.assertIn(text, note)

    def test_the_module_uses_the_standard_library_only(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        imports = [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]
        self.assertEqual({alias.name for node in imports for alias in node.names}, {'json', 'math'})

    def test_the_error_payload(self):
        error = va.VibrationAdvisorError('no', 'missing_field')
        self.assertIsInstance(error, ValueError)
        self.assertEqual(va.error_payload(error), {'code': 'missing_field', 'message': 'no'})
        self.assertEqual(va.VibrationAdvisorError('no').code, 'invalid_argument')


class AuditTests(Case):
    def fails(self, inputs, result, name=None):
        audit = va.audit_vibration_plan(inputs, result)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['errors'])
        self.assertEqual(audit['errors'], audit['violations'])
        self.assertEqual([item['name'] for item in audit['checks']], AUDIT_CHECKS)
        self.assertIs(audit['applied'], False)
        self.assertIs(audit['live_sound_changed'], False)
        json.dumps(audit, allow_nan=False)
        if name:
            self.assertEqual(check(audit, name)['status'], 'fail')
        return audit

    def forge(self, index, path, value, name=None):
        inputs, result = plan(index)
        put(result, path, value)
        return self.fails(inputs, result, name)

    def test_genuine_results_pass(self):
        for index in range(len(PLANS)):
            with self.subTest(index=index):
                inputs, result = plan(index)
                audit = va.audit_vibration_plan(inputs, result)
                self.assertEqual((audit['ok'], audit['errors']), (True, []))
                self.assertEqual(audit['audited_kind'], result['kind'])
                self.assertEqual(audit['recomputed_severity'], result['severity'])
                self.assertEqual(audit['recomputed_verdict'], result['verdict'])
                self.assertEqual(audit['status'], 'pass' if result['severity'] == 'ok' else 'warn')

    def test_genuine_results_pass_after_json(self):
        for index in range(len(PLANS)):
            with self.subTest(index=index):
                inputs, result = json.loads(json.dumps(plan(index)))
                self.assertTrue(va.audit_vibration_plan(inputs, result)['ok'])

    def test_whole_numbers_may_lose_their_point(self):
        inputs, result = plan(0)
        result.update(mass_per_mount_kg=10, static_deflection_mm=5)
        self.assertTrue(va.audit_vibration_plan(inputs, result)['ok'])

    def test_stated_risks_are_passed_on(self):
        inputs, result = plan(1)
        audit = va.audit_vibration_plan(inputs, result)
        self.assertEqual(audit['warnings'],
                         [f'Stated risk: {text}' for text in result['violations'] + result['warnings']])

    def test_tampered_figures(self):
        for field in ('natural_frequency_hz', 'isolation_start_hz', 'stiffness_n_per_m', 'static_deflection_mm',
                      'peak_transmissibility', 'mass_per_mount_kg', 'aspect_ratio'):
            with self.subTest(field=field):
                audit = self.forge(0, (field,), plan(0)[1][field] * 1.0001, 'figures')
                self.assertIn(field, audit['errors'][0])

    def test_tampered_bands_and_sources(self):
        for path in (('bands', 0, 'transmissibility'), ('bands', 3, 'isolation_db'), ('bands', 8, 'frequency_hz'),
                     ('at_min_operating', 'transmissibility_db')):
            with self.subTest(path=path):
                self.forge(0, path, 0.01, 'figures')
        inputs, result = plan(0)
        del result['bands'][0]
        self.fails(inputs, result, 'figures')
        self.forge(5, ('sources', 0, 'dominant_path'), SOLID, 'figures')
        self.forge(5, ('airborne_sources',), [], 'figures')

    def test_every_flag_that_is_turned_over(self):
        for index in range(len(PLANS)):
            for name, found in plan(index)[1]['flags'].items():
                with self.subTest(index=index, name=name):
                    self.forge(index, ('flags', name), not found, 'verdict')
                    self.forge(index, ('flags', name), int(found), 'verdict')

    def test_a_tampered_verdict(self):
        for field, value in (('ok', True), ('ok', 0), ('status', 'pass'), ('status', 'warn'), ('severity', 'ok'),
                             ('severity', None), ('verdict', 'suitable'), ('violations', []), ('recommendations', []),
                             ('checks', [])):
            with self.subTest(field=field, value=value):
                self.forge(1, (field,), value, 'verdict')

    def test_a_hidden_risk_is_named(self):
        audit = self.forge(1, ('severity',), 'ok', 'verdict')
        self.assertIn('the inputs give the severity action_required', audit['errors'][0])
        self.assertIn('The mounts resonate', audit['errors'][0])

    def test_a_claim_that_something_was_applied(self):
        for field in ('applied', 'live_sound_changed'):
            for odd in (True, 0, None, 'false', []):
                with self.subTest(field=field, odd=odd):
                    self.forge(0, (field,), odd, 'read_only')

    def test_a_nested_claim_that_something_was_applied(self):
        for field in ('applied', 'live_sound_changed'):
            for path in (('flags', field), ('bands', 2, field), ('inputs', field), ('checks', 0, field)):
                with self.subTest(path=path):
                    self.forge(0, path, True, 'read_only')
        inputs, result = plan(4)
        self.fails({**inputs, 'applied': True}, result, 'read_only')

    def test_a_missing_field_anywhere(self):
        for index in (3, 5):
            paths = [path for path, _ in spots(plan(index)[1])]
            for path in paths:
                with self.subTest(index=index, path=path):
                    inputs, result = plan(index)
                    remove(result, path)
                    self.fails(inputs, result)

    def test_an_extra_field(self):
        for index, path in ((0, ('note',)), (0, ('bands', 0, 'note')), (4, ('flags', 'note')), (4, ('inputs', 'note'))):
            with self.subTest(path=path):
                self.forge(index, path, 1)

    def test_an_unknown_kind(self):
        for kind in ('audit', 'other', '', None, 1, True, ['isolation_mount'], {}):
            with self.subTest(kind=kind):
                audit = self.forge(0, ('kind',), kind, 'structure')
                self.assertIsNone(audit['audited_kind'])
                self.assertIsNone(audit['recomputed_severity'])

    def test_a_result_of_another_kind_or_other_inputs(self):
        self.forge(0, ('kind',), 'structure_rattle', 'structure')
        self.fails(plan(4)[0], plan(0)[1], 'structure')
        self.fails(plan(1)[0], plan(0)[1], 'figures')
        self.fails(plan(5)[0], plan(4)[1], 'figures')

    def test_a_boolean_instead_of_a_number(self):
        one = {**MOUNT, 'enclosure_mass_kg': 4, 'static_deflection_mm': 1}
        result = va.design_isolation_mount(one)
        for path in (('schema_version',), ('mass_per_mount_kg',), ('static_deflection_mm',),
                     ('inputs', 'static_deflection_mm')):
            with self.subTest(path=path):
                forged = copy.deepcopy(result)
                put(forged, path, True)
                self.fails(one, forged)
        self.forge(4, ('source_count',), True, 'figures')
        self.forge(7, ('source_count',), False, 'figures')

    def test_junk_as_inputs_or_result(self):
        for junk in (*JUNK, *NOT_NUMBERS):
            with self.subTest(junk=str(junk)[:20]):
                self.fails(junk, plan(0)[1])
                self.fails(plan(0)[0], junk)
                self.fails(junk, junk)

    def test_junk_in_any_field(self):
        for index in (0, 5):
            for field, old in plan(index)[1].items():
                for odd in (*JUNK, *NOT_NUMBERS):
                    if odd == old and type(odd) is type(old) or odd == () and old == []:
                        continue        # no change; a tuple is a list in JSON
                    with self.subTest(index=index, field=field, odd=str(odd)[:20]):
                        self.forge(index, (field,), odd)

    def test_endless_and_huge_structures(self):
        endless, ring, deep = {}, [], []
        endless['inputs'] = endless
        ring.append(ring)
        for _ in range(100000):
            deep = [deep]
        for odd in (endless, ring, deep, list(range(10000)), 'x' * 10 ** 6, 10 ** 5000):
            with self.subTest(kind=type(odd).__name__):
                self.fails(odd, plan(0)[1])
                self.fails(plan(0)[0], odd)
                self.forge(0, ('bands',), odd)

    def test_a_surprising_exception_fails_closed(self):
        with mock.patch.dict(va._KINDS, isolation_mount=lambda inputs: 1 / 0):
            audit = self.fails(*plan(0), 'structure')
        self.assertIn('ZeroDivisionError', audit['errors'][0])
        self.assertEqual(check(audit, 'figures')['status'], 'skipped')

    def test_many_differences_are_summarised(self):
        inputs, result = plan(0)
        for band in result['bands']:
            band['transmissibility'] = 0.5
        audit = self.fails(inputs, result, 'figures')
        self.assertIn('figures: 4 more differences.', audit['errors'])
        self.assertEqual(len(audit['errors']), 6)


class DocumentationTests(Case):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), self.TEXT.count('```python'))
        self.assertGreaterEqual(len(examples), 4)
        for code, shown in examples:
            with self.subTest(code=code[:200]), contextlib.redirect_stdout(io.StringIO()) as printed:
                exec(compile(code, str(PAGE), 'exec'), {})
            self.assertEqual(printed.getvalue(), shown)

    def test_the_json_payloads_are_accepted(self):
        examples = re.findall(r'For `(\w+)`:\n\n```json\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual([name for name, _ in examples], ['design_isolation_mount', 'evaluate_structure_rattle'])
        for name, text in examples:
            payload = json.loads(text)
            self.assertTrue(va.audit_vibration_plan(payload, getattr(va, name)(payload))['ok'])

    def test_the_tables_agree_with_the_module(self):
        for delta in (0.5, 1, 2, 3, 5, 10, 25):
            report = mount(static_deflection_mm=delta)
            self.assertIn(f"| {delta} | {report['natural_frequency_hz']:.2f} | {report['isolation_start_hz']:.2f} |",
                          self.TEXT)
        for lowest in (16, 20, 25, 30, 40):
            needed = mount(min_operating_hz=lowest)['min_deflection_for_isolation_mm']
            self.assertIn(f'| {lowest} | {math.ceil(needed * 100) / 100:.2f} |', self.TEXT)
        for damping in (0.02, 0.08, 0.1, 0.2):
            row = ' | '.join(f'{va._transmissibility(ratio, damping):.2f}' for ratio in (.5, 1, math.sqrt(2), 2, 3, 5))
            self.assertIn(f'| {damping} | {row} |', self.TEXT)
        for name, (damping, compression) in TYPES.items():
            self.assertIn(f'| `{name}` | {damping:g} | {compression} |', self.TEXT)
        for name, paths in PATHS.items():
            self.assertIn(f"| `{name}` | {' | '.join(f'`{path}`' for path in paths)} |", self.TEXT)
        for floor, benefit in BENEFITS.items():
            self.assertIn(f'| `{floor}` | `{benefit}` |', self.TEXT)

    def test_every_name_is_described(self):
        names = {*VERDICTS, *VERDICTS.values(), *STATUS.values(), 'skipped', 'invalid_argument', 'unknown_field',
                 'missing_field', 'conflicting_fields', 'too_large', 'VibrationAdvisorError', 'error_payload(error)'}
        for index in range(len(PLANS)):
            inputs, result = plan(index)
            for report in (result, va.audit_vibration_plan(inputs, result)):
                names |= {report['kind'], *(item['name'] for item in report['checks'])}
                names |= {key for path, _ in spots(report) for key in path if isinstance(key, str)}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_every_public_function_is_described(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        public = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                  and not node.name.startswith('_')}
        functions = {'design_isolation_mount': 'payload', 'evaluate_structure_rattle': 'payload',
                     'audit_vibration_plan': 'inputs, result'}
        self.assertEqual(public, {*functions, 'error_payload', 'VibrationAdvisorError'})
        for name, arguments in functions.items():
            self.assertIn(f'`{name}({arguments})`', self.TEXT)

    def test_the_guidance_is_stated(self):
        for text in ('It is read-only', '15.76 / sqrt(delta_mm)', 'Nylon rollers', 'weatherstrip', 'Felt or neoprene',
                     'High-pass filter', 'anti-tip straps', 'wall tether', 'outrigger plinth', 'The model is linear',
                     'No mount stops airborne bass'):
            with self.subTest(text=text):
                self.assertIn(text, self.TEXT)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'vibration_advisor.py'"), 1)
        self.assertEqual(text.count('vibration_advisor.py'), 1)


if __name__ == '__main__':
    unittest.main()
