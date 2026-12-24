"""The outdoor zone advisor: coverage, 70 V / 100 V line, weatherproofing and audit.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/outdoor_zone_advisor.py.
"""
import ast
import copy
import inspect
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import outdoor_zone_advisor as oz

MODULE = ROOT / 'garage_audio/outdoor_zone_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_FLAGS = (0, 1, 1.0, 'true', '', [], {}, [True], NAN)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, -INF, True, False, (), set(), object(), b'bytes', {},
        {1: 2}, {None: None}, 10 ** 400, 1j, len, ValueError('x'))

# Typed in here on their own.
COVERAGE_LIMITS = {
    'area_depth_m': (1, 100), 'area_width_m': (1, 200), 'speaker_count': (1, 100), 'mount_height_m': (0.1, 15),
    'ear_height_m': (0.1, 10), 'speaker_sensitivity_db_1w_1m': (60, 120), 'speaker_max_watts': (0.1, 5000),
    'target_spl_db': (40, 120), 'crest_factor_db': (0, 30), 'ambient_noise_dba': (20, 110),
    'neighbor_limit_dba': (20, 100)}
LINE_LIMITS = {'tap_watts_list': (0.1, 1000), 'amp_rated_watts': (1, 20000), 'cable_length_m': (0.1, 2000),
               'wire_awg': (10, 22), 'hpf_hz': (1, 1000)}
WEATHER_LIMITS = {'min_ambient_c': (-60, 60), 'max_ambient_c': (-60, 80)}
OHM_PER_KM = {10: 3.277, 12: 5.211, 14: 8.286, 16: 13.17, 18: 20.95, 20: 33.31, 22: 52.96}
MIN_IP = {'covered_eave': 'IP44', 'open_patio': 'IP55', 'full_rain_sun': 'IP65', 'coastal_salt': 'IP66'}
SECTIONS = ('coverage', 'distributed_line', 'weatherproofing')
AUDIT_CHECKS = ['structure', *SECTIONS]
PUBLIC = {'plan_outdoor_coverage', 'plan_70v_distributed_line', 'evaluate_weatherproofing', 'audit_outdoor_zone_plan',
          'error_payload', 'OutdoorZoneAdvisorError'}

# Each of these passes without a warning.
COVER = {'area_depth_m': 3.0, 'area_width_m': 4.0, 'speaker_count': 1}
LINE = {'tap_watts_list': [15.0, 15.0, 7.5, 7.5], 'amp_rated_watts': 60.0, 'cable_length_m': 30.0, 'hpf_hz': 60.0}
WEATHER = {'ip_rating': 'IP65', 'exposure_tier': 'open_patio', 'uv_direct_sun': False}
PLAN = {'coverage': COVER, 'distributed_line': LINE, 'weatherproofing': WEATHER}
RUNS = (
    (oz.plan_outdoor_coverage, COVER),
    (oz.plan_outdoor_coverage, {**COVER, 'area_depth_m': 20, 'area_width_m': 100, 'target_spl_db': 95,
                                'ambient_noise_dba': 90}),
    (oz.plan_outdoor_coverage, {**COVER, 'mount_height_m': 1.5, 'speaker_count': 8, 'neighbor_limit_dba': 100}),
    (oz.plan_70v_distributed_line, LINE),
    (oz.plan_70v_distributed_line, {**LINE, 'line_voltage': 100, 'amp_rated_watts': 50, 'hpf_hz': 45}),
    (oz.plan_70v_distributed_line, {'tap_watts_list': (300, 300), 'amp_rated_watts': 100, 'cable_length_m': 500,
                                    'wire_awg': 22}),
    (oz.evaluate_weatherproofing, WEATHER),
    (oz.evaluate_weatherproofing, {'ip_rating': 'ip44', 'exposure_tier': 'coastal_salt', 'min_ambient_c': -30,
                                   'max_ambient_c': 60, 'has_drip_loop': False}),
    (oz.evaluate_weatherproofing, {'ip_rating': 'IP67', 'exposure_tier': 'full_rain_sun', 'direct_burial_wire': True}),
    (oz.audit_outdoor_zone_plan, PLAN),
    (oz.audit_outdoor_zone_plan, {'coverage': {**COVER, 'target_spl_db': 110},
                                  'distributed_line': {'cable_length_m': NAN}, 'weatherproofing': WEATHER}),
    (oz.audit_outdoor_zone_plan, None),
)
SECTION_RUNS = 9


def without(spec, *names):
    return {key: item for key, item in spec.items() if key not in names}


def cover(**changes):
    return oz.plan_outdoor_coverage({**COVER, **changes})


def line(**changes):
    return oz.plan_70v_distributed_line({**LINE, **changes})


def weather(**changes):
    return oz.evaluate_weatherproofing({**WEATHER, **changes})


def audit(**changes):
    return oz.audit_outdoor_zone_plan({**PLAN, **changes})


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def status(report, name):
    return check(report, name)['status']


def advised(report, text):
    return any(text in item for item in report['recommendations'])


def dicts(value):
    if isinstance(value, dict):
        yield value
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from dicts(item)


class Case(unittest.TestCase):
    def refused(self, call, *args, code='invalid_argument', **kwargs):
        with self.assertRaises(oz.OutdoorZoneAdvisorError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def near(self, value, expected, delta=1.01e-6):
        self.assertAlmostEqual(value, expected, delta=delta)

    def refuses_each(self, call, name, values):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                code = 'too_large' if type(value) is int and value.bit_length() > 64 else 'invalid_argument'
                self.assertIn(name, self.refused(call, code=code, **{name: value}))

    def keeps_limits(self, call, name, limits, **others):
        low, high = limits[name]
        for value in (low, high):
            with self.subTest(name=name, value=value):
                self.assertEqual(call(**{**others, name: value})['inputs'][name], value)
        self.refuses_each(call, name, (low - 0.001, high + 0.001, *NOT_NUMBERS))

    def missing(self, function, spec, names):
        for name in names:
            for bad in (without(spec, name), {**spec, name: None}):
                with self.subTest(name=name, given=name in bad):
                    self.assertIn(name, self.refused(function, bad, code='missing_field'))


class CoverageGeometryTests(Case):
    def test_known_distances(self):
        report = cover(area_depth_m=10)
        self.near(report['d_near_m'], 2.282542)     # hypot(2, 1.1)
        self.near(report['d_far_m'], 10.060318)     # hypot(10, 1.1)

    def test_the_near_distance_is_at_least_1_m_along_the_ground(self):
        for depth in (1, 3, 5):
            self.near(cover(area_depth_m=depth, mount_height_m=1.5)['d_near_m'], 1)
        self.near(cover(area_depth_m=6, mount_height_m=1.5)['d_near_m'], 1.2)

    def test_only_the_difference_in_height_counts(self):
        up, down = cover(mount_height_m=3, ear_height_m=1), cover(mount_height_m=1, ear_height_m=3)
        self.assertEqual((up['d_near_m'], up['d_far_m']), (down['d_near_m'], down['d_far_m']))

    def test_a_known_dropoff(self):
        self.near(cover(area_depth_m=10)['dropoff_db'], 12.884, delta=0.001)

    def test_equal_heights_and_a_deep_area_drop_14_db(self):
        self.near(cover(area_depth_m=20, mount_height_m=1.5)['dropoff_db'], 20 * math.log10(5))

    def test_a_depth_of_1_m_does_not_drop(self):
        self.assertEqual(cover(area_depth_m=1)['dropoff_db'], 0)

    def at(self, dropoff):
        """A depth of 5 m and the height at which far / near is this ratio."""
        ratio = 10 ** (dropoff / 10)
        return cover(area_depth_m=5, mount_height_m=1.5 + math.sqrt((25 - ratio) / (ratio - 1)))

    def test_a_dropoff_of_exactly_8_db_passes(self):
        report = self.at(8)
        self.assertEqual((report['dropoff_db'], status(report, 'front_to_back')), (8, 'pass'))

    def test_a_dropoff_just_above_8_db_warns(self):
        report = self.at(8.00001)
        self.assertEqual((status(report, 'front_to_back'), report['verdict'], report['ok']), ('warn', 'warn', True))
        self.assertIn('8.01 dB', check(report, 'front_to_back')['message'])

    def test_the_dropoff_advice(self):
        self.assertTrue(advised(cover(area_depth_m=10), 'two zones or rows'))
        self.assertTrue(advised(cover(area_depth_m=10), 'higher'))

    def test_the_advised_height_is_enough(self):
        for depth in (4, 5, 8, 15, 25):
            for ear in (0.5, 1.5):
                report = cover(area_depth_m=depth, ear_height_m=ear, mount_height_m=ear)
                height = float(re.search(r'too: ([\d.]+) m', report['recommendations'][0]).group(1))
                again = cover(area_depth_m=depth, ear_height_m=ear, mount_height_m=height)
                with self.subTest(depth=depth, ear=ear):
                    self.assertEqual(status(again, 'front_to_back'), 'pass')
                    lower = cover(area_depth_m=depth, ear_height_m=ear, mount_height_m=height - 0.01)
                    self.assertEqual(status(lower, 'front_to_back'), 'warn')

    def test_an_absurd_height_is_not_advised(self):
        report = cover(area_depth_m=100)
        self.assertTrue(advised(report, 'two zones or rows'))
        self.assertFalse(advised(report, 'higher'))

    def test_the_width_per_speaker(self):
        self.assertEqual(cover(area_width_m=12, speaker_count=4)['width_per_speaker_m'], 3)

    def test_a_wide_area_is_only_advised_about(self):
        for width, expected in ((6, False), (6.0001, True)):
            report = cover(area_width_m=width)
            self.assertEqual(advised(report, 'twice the depth'), expected)
            self.assertEqual(report['verdict'], 'pass')


class CoverageLevelTests(Case):
    FAR = math.hypot(3, 1.1)

    def test_known_levels(self):
        # 88 + 10 log10(80) = 107.0309 dB at 1 m; 10 m away with equal heights 87.0309 dB.
        report = cover(area_depth_m=10, mount_height_m=1.5)
        self.near(report['max_peak_spl_db'], 87.0309)
        self.near(report['max_avg_spl_db'], 75.0309)
        self.near(report['headroom_db'], -2.9691)
        self.near(report['near_max_avg_spl_db'], 107.0309 - 6.0206 - 12)

    def test_the_known_required_power(self):
        # 78 + 12 - 88 + 20 = 22 dB above 1 W.
        report = cover(area_depth_m=10, mount_height_m=1.5)
        self.near(report['required_watts_per_speaker'], 158.489319)

    def test_no_gain_of_a_room(self):
        near, far = cover(area_depth_m=20, mount_height_m=1.5), cover(area_depth_m=40, mount_height_m=1.5)
        self.near(near['max_peak_spl_db'] - far['max_peak_spl_db'], 6.0206)

    def test_ten_times_the_power_adds_10_db(self):
        self.near(cover(speaker_max_watts=800)['headroom_db'] - cover()['headroom_db'], 10)

    def test_near_minus_far_is_the_dropoff(self):
        report = cover(area_depth_m=12)
        self.near(report['near_max_avg_spl_db'] - report['max_avg_spl_db'], report['dropoff_db'], delta=3e-6)

    def test_the_headroom_equals_the_average_above_the_target(self):
        for crest in (0, 6, 12, 20):
            report = cover(crest_factor_db=crest)
            self.near(report['headroom_db'], report['max_avg_spl_db'] - 78, delta=2e-6)

    def test_the_count_does_not_help_the_target(self):
        self.assertEqual(cover(speaker_count=10)['headroom_db'], cover()['headroom_db'])

    def at(self, headroom):
        return cover(speaker_max_watts=10 ** ((78 + 12 + headroom - 88 + 20 * math.log10(self.FAR)) / 10))

    def test_a_headroom_of_exactly_0_db_passes(self):
        report = self.at(0)
        self.assertEqual((report['headroom_db'], report['max_avg_spl_db'], status(report, 'target_level')),
                         (0, 78, 'pass'))

    def test_a_headroom_just_below_0_db_fails(self):
        report = self.at(-0.00001)
        self.assertEqual((status(report, 'target_level'), report['verdict'], report['ok']), ('fail', 'fail', False))
        self.assertIn('77.99 dB', check(report, 'target_level')['message'])

    def test_the_power_advice_is_enough(self):
        for depth in (7, 10, 20):
            report = cover(area_depth_m=depth, target_spl_db=95, speaker_sensitivity_db_1w_1m=98)
            watts = float(re.search(r'needs ([\d.]+) W', ' '.join(report['recommendations'])).group(1))
            again = cover(area_depth_m=depth, target_spl_db=95, speaker_sensitivity_db_1w_1m=98,
                          speaker_max_watts=watts)
            self.assertEqual(status(again, 'target_level'), 'pass')

    def test_the_ambient_noise(self):
        for ambient, expected in ((68, 'pass'), (68.00001, 'warn'), (20, 'pass'), (90, 'warn')):
            with self.subTest(ambient=ambient):
                report = cover(ambient_noise_dba=ambient)
                self.assertEqual((status(report, 'ambient_noise'), report['verdict']), (expected, expected))
        self.assertEqual(cover()['above_ambient_db'], 28)


class CoverageQuietTests(Case):
    def test_a_known_distance(self):
        # 88 + 0 - 0 = 88 dB at 1 m, 40 dB above the limit, so 100 m.
        report = cover(speaker_max_watts=1, crest_factor_db=0, neighbor_limit_dba=48)
        self.assertEqual((report['source_avg_spl_1m_db'], report['d_quiet_m']), (88, 100))

    def test_the_default_source(self):
        report = cover()
        self.near(report['source_avg_spl_1m_db'], 95.0309)
        self.near(report['d_quiet_m'], 10 ** (40.030899870 / 20), delta=1e-5)

    def test_it_is_the_far_level_brought_back_to_1_m(self):
        report = cover(area_depth_m=17)
        self.near(report['source_avg_spl_1m_db'], report['max_avg_spl_db'] + 20 * math.log10(report['d_far_m']),
                  delta=3e-6)

    def test_the_speakers_add_as_power(self):
        self.near(cover(speaker_count=10)['source_avg_spl_1m_db'] - cover()['source_avg_spl_1m_db'], 10)
        self.near(cover(speaker_count=4)['d_quiet_m'], 2 * cover()['d_quiet_m'], delta=3e-6)

    def test_20_db_less_is_ten_times_as_far(self):
        self.near(cover(neighbor_limit_dba=35)['d_quiet_m'], 10 * cover()['d_quiet_m'], delta=1e-5)

    def test_a_source_below_the_limit_still_has_a_distance(self):
        report = cover(speaker_max_watts=1, crest_factor_db=8, neighbor_limit_dba=100)
        self.assertEqual(report['d_quiet_m'], 0.1)

    def test_it_is_advised_about_and_not_judged(self):
        report = cover(neighbor_limit_dba=20)
        self.assertEqual(report['verdict'], 'pass')
        self.assertTrue(advised(report, '20 dBA only about'))
        self.assertTrue(advised(report, 'property line'))


class CoverageInputTests(Case):
    def test_defaults(self):
        self.assertEqual(cover()['inputs'], {
            'area_depth_m': 3, 'area_width_m': 4, 'speaker_count': 1, 'mount_height_m': 2.6, 'ear_height_m': 1.5,
            'speaker_sensitivity_db_1w_1m': 88, 'speaker_max_watts': 80, 'target_spl_db': 78, 'crest_factor_db': 12,
            'ambient_noise_dba': 50, 'neighbor_limit_dba': 55})

    def test_a_good_plan_passes(self):
        self.assertEqual((cover()['verdict'], cover()['issues']), ('pass', []))

    def test_none_is_the_default(self):
        self.assertEqual(cover(**dict.fromkeys(set(COVERAGE_LIMITS) - set(COVER))), cover())

    def test_missing_fields(self):
        self.missing(oz.plan_outdoor_coverage, COVER, tuple(COVER))

    def test_whole_numbers_are_fine_for_floats(self):
        self.assertEqual(json.dumps(cover(area_depth_m=3, area_width_m=4)), json.dumps(cover()))

    def test_speaker_count(self):
        self.keeps_limits(cover, 'speaker_count', COVERAGE_LIMITS)
        self.refuses_each(cover, 'speaker_count', (0, -1, 101, 1.0, 2.0, 2.5))
        self.assertIs(type(cover(speaker_count=2)['inputs']['speaker_count']), int)

    def test_depth(self):
        self.keeps_limits(cover, 'area_depth_m', COVERAGE_LIMITS)
        self.refuses_each(cover, 'area_depth_m', (0, -0.0, -4))

    def test_width(self):
        self.keeps_limits(cover, 'area_width_m', COVERAGE_LIMITS)
        self.refuses_each(cover, 'area_width_m', (0, -4))

    def test_mount_height(self):
        self.keeps_limits(cover, 'mount_height_m', COVERAGE_LIMITS)
        self.refuses_each(cover, 'mount_height_m', (0, -2.6))

    def test_ear_height(self):
        self.keeps_limits(cover, 'ear_height_m', COVERAGE_LIMITS)
        self.refuses_each(cover, 'ear_height_m', (0, -1.5))

    def test_sensitivity(self):
        self.keeps_limits(cover, 'speaker_sensitivity_db_1w_1m', COVERAGE_LIMITS)

    def test_max_watts(self):
        self.keeps_limits(cover, 'speaker_max_watts', COVERAGE_LIMITS)
        self.refuses_each(cover, 'speaker_max_watts', (0, -80))

    def test_target(self):
        self.keeps_limits(cover, 'target_spl_db', COVERAGE_LIMITS)

    def test_crest(self):
        self.keeps_limits(cover, 'crest_factor_db', COVERAGE_LIMITS)

    def test_ambient(self):
        self.keeps_limits(cover, 'ambient_noise_dba', COVERAGE_LIMITS)

    def test_neighbor_limit(self):
        self.keeps_limits(cover, 'neighbor_limit_dba', COVERAGE_LIMITS)


class LineLoadTests(Case):
    def test_a_good_line_passes(self):
        self.assertEqual((line()['verdict'], line()['issues'], line()['recommendations']), ('pass', [], []))

    def test_known_values(self):
        report = line()
        self.assertEqual((report['total_tap_watts'], report['amp_utilization_pct'], report['speaker_count']),
                         (45, 75, 4))
        self.near(report['line_impedance_ohm'], 111.077556)     # 70.7^2 / 45
        self.assertEqual(report['recommended_amp_watts'], 56.25)

    def test_100_v(self):
        report = line(line_voltage=100, tap_watts_list=[50, 50], amp_rated_watts=200)
        self.assertEqual((report['line_impedance_ohm'], report['inputs']['line_voltage']), (100, 100))

    def test_the_utilization_thresholds(self):
        for total, expected in ((80, 'pass'), (80.00001, 'warn'), (100, 'warn'), (100.00001, 'fail'), (5, 'pass'),
                                (900, 'fail')):
            with self.subTest(total=total):
                report = line(tap_watts_list=[total], amp_rated_watts=100, cable_length_m=1)
                self.near(report['amp_utilization_pct'], total)
                self.assertEqual((status(report, 'amp_load'), report['verdict']), (expected, expected))

    def test_a_rounding_error_does_not_decide(self):
        for count in range(1, 60):
            report = line(tap_watts_list=[0.1] * count, amp_rated_watts=max(1, count / 8))
            self.assertEqual(status(report, 'amp_load'), 'pass')

    def test_a_load_just_above_does_not_read_as_the_limit(self):
        report = line(tap_watts_list=[80.00001], amp_rated_watts=100)
        self.assertIn('80.01 %', check(report, 'amp_load')['message'])

    def test_the_amplifier_advice_is_enough(self):
        for taps in ([33.3, 12.7], [100], [7.77] * 9):
            report = line(tap_watts_list=taps, amp_rated_watts=10)
            watts = float(re.search(r'at least ([\d.]+) W', report['recommendations'][0]).group(1))
            self.assertEqual(status(line(tap_watts_list=taps, amp_rated_watts=watts), 'amp_load'), 'pass')


class LineLossTests(Case):
    def test_known_values(self):
        report = line()
        self.near(report['loop_resistance_ohm'], 0.49716)       # 2 * 30 m * 8.286 ohm/km
        self.near(report['loss_db'], 0.019395, delta=2e-6)
        self.near(report['loss_pct'], 0.445585, delta=2e-6)

    def test_a_loop_as_large_as_the_line_halves_the_power(self):
        length = 100 / (2 * 0.05296)
        report = line(line_voltage=100, tap_watts_list=[100], amp_rated_watts=200, wire_awg=22, cable_length_m=length)
        self.near(report['loss_db'], 3.0103)
        self.near(report['loss_pct'], 50)
        self.near(report['level_drop_db'], 6.0206)

    def test_the_level_drops_by_twice_the_loss(self):
        for length in (1, 50, 900):
            report = line(cable_length_m=length)
            self.near(report['level_drop_db'], 2 * report['loss_db'], delta=2e-6)

    def test_the_share_and_the_db_agree(self):
        report = line(cable_length_m=700, wire_awg=20)
        self.near(-10 * math.log10(1 - report['loss_pct'] / 100), report['loss_db'], delta=2e-6)

    def test_the_wire_table(self):
        for awg, ohm in OHM_PER_KM.items():
            with self.subTest(awg=awg):
                self.near(line(wire_awg=awg, cable_length_m=500)['loop_resistance_ohm'], ohm)

    def test_the_odd_sizes_lie_between_their_neighbours(self):
        for awg in range(11, 22, 2):
            ohm = line(wire_awg=awg, cable_length_m=500)['loop_resistance_ohm']
            self.near(ohm / math.sqrt(OHM_PER_KM[awg - 1] * OHM_PER_KM[awg + 1]), 1, delta=0.001)

    def at(self, loss):
        impedance = 70.7 ** 2 / 45
        return line(wire_awg=22, cable_length_m=impedance * (10 ** (loss / 10) - 1) / (2 * 0.05296))

    def test_the_loss_thresholds(self):
        for loss, expected in ((0.5, 'pass'), (1, 'pass'), (1.00001, 'warn'), (2.5, 'warn'), (2.50001, 'fail'),
                               (3, 'fail')):
            with self.subTest(loss=loss):
                report = self.at(loss)
                self.near(report['loss_db'], loss)
                self.assertEqual((status(report, 'cable_loss'), report['verdict']), (expected, expected))

    def test_a_loss_just_above_does_not_read_as_the_limit(self):
        self.assertIn('1.01 dB', check(self.at(1.00001), 'cable_loss')['message'])
        self.assertIn('2.51 dB', check(self.at(2.50001), 'cable_loss')['message'])

    def test_the_advised_wire_is_the_thinnest_that_does(self):
        for length in (400, 600, 900, 1500):
            report = line(cable_length_m=length, wire_awg=22)
            awg = int(re.search(r'AWG (\d+) or thicker', report['recommendations'][0]).group(1))
            with self.subTest(length=length):
                self.assertEqual(status(line(cable_length_m=length, wire_awg=awg), 'cable_loss'), 'pass')
                self.assertNotEqual(status(line(cable_length_m=length, wire_awg=awg + 1), 'cable_loss'), 'pass')

    def test_no_wire_is_thick_enough(self):
        report = line(tap_watts_list=[500], amp_rated_watts=1000, cable_length_m=2000)
        self.assertTrue(advised(report, 'Even AWG 10 is too thin'))

    def test_100_v_loses_less(self):
        self.assertLess(line(line_voltage=100)['loss_db'], line()['loss_db'])


class LineHighPassTests(Case):
    def test_the_thresholds(self):
        for hpf, expected in ((None, 'fail'), (1, 'fail'), (39.99999, 'fail'), (40, 'warn'), (49.99999, 'warn'),
                              (50, 'pass'), (70, 'pass'), (120, 'pass')):
            with self.subTest(hpf=hpf):
                report = line(hpf_hz=hpf)
                self.assertEqual((status(report, 'high_pass'), report['verdict']), (expected, expected))

    def test_a_missing_one_fails(self):
        report = oz.plan_70v_distributed_line(without(LINE, 'hpf_hz'))
        self.assertEqual((report['verdict'], report['inputs']['hpf_hz']), ('fail', None))
        self.assertEqual(report, line(hpf_hz=None))

    def test_the_advice(self):
        for hpf in (None, 20, 45):
            self.assertTrue(advised(line(hpf_hz=hpf), '50 to 70 Hz'))
            self.assertIn('transformers', line(hpf_hz=hpf)['issues'][0]['message'])

    def test_just_below_does_not_read_as_the_limit(self):
        self.assertIn('39.99 Hz', check(line(hpf_hz=39.99999), 'high_pass')['message'])
        self.assertIn('49.99 Hz', check(line(hpf_hz=49.99999), 'high_pass')['message'])


class LineInputTests(Case):
    def test_defaults(self):
        self.assertEqual(oz.plan_70v_distributed_line(without(LINE, 'hpf_hz'))['inputs'], {
            'line_voltage': 70.7, 'tap_watts_list': [15, 15, 7.5, 7.5], 'amp_rated_watts': 60, 'cable_length_m': 30,
            'wire_awg': 14, 'hpf_hz': None})

    def test_none_is_the_default(self):
        self.assertEqual(line(line_voltage=None, wire_awg=None), line())

    def test_missing_fields(self):
        self.missing(oz.plan_70v_distributed_line, LINE, ('tap_watts_list', 'amp_rated_watts', 'cable_length_m'))

    def test_line_voltage(self):
        self.refuses_each(line, 'line_voltage', (0, 70, 71, 25, -70.7, 100.1, *NOT_NUMBERS))

    def test_an_empty_or_long_list(self):
        self.refuses_each(line, 'tap_watts_list', ([], (), [1] * 101))
        self.assertEqual(line(tap_watts_list=[1] * 100, amp_rated_watts=200)['total_tap_watts'], 100)

    def test_not_a_list(self):
        self.refuses_each(line, 'tap_watts_list', (15, 15.0, '15', True, {}, {'0': 15}, NAN))

    def test_each_tap(self):
        for bad in (0, -1, 0.0999, 1000.1, None, *NOT_NUMBERS):
            with self.subTest(bad=repr(bad)[:40]):
                code = 'too_large' if type(bad) is int and bad.bit_length() > 64 else 'invalid_argument'
                self.assertIn('tap_watts_list[1]', self.refused(line, tap_watts_list=[15, bad], code=code))

    def test_the_limits_of_a_tap(self):
        for value in LINE_LIMITS['tap_watts_list']:
            self.assertEqual(line(tap_watts_list=[value])['total_tap_watts'], value)

    def test_the_list_is_copied(self):
        taps = [15.0]
        line(tap_watts_list=taps)['inputs']['tap_watts_list'].append(1)
        self.assertEqual(taps, [15.0])

    def test_amp_rating(self):
        self.keeps_limits(line, 'amp_rated_watts', LINE_LIMITS)
        self.refuses_each(line, 'amp_rated_watts', (0, -60))

    def test_cable_length(self):
        self.keeps_limits(line, 'cable_length_m', LINE_LIMITS)
        self.refuses_each(line, 'cable_length_m', (0, -30))

    def test_wire(self):
        for awg in range(10, 23):
            self.assertEqual(line(wire_awg=awg)['inputs']['wire_awg'], awg)
        self.refuses_each(line, 'wire_awg', (9, 23, 0, -14, 14.0, 14.5, '14', *NOT_NUMBERS))

    def test_high_pass(self):
        self.keeps_limits(line, 'hpf_hz', LINE_LIMITS)
        self.refuses_each(line, 'hpf_hz', (0, -60))


class WeatherRatingTests(Case):
    def test_a_good_speaker_passes(self):
        self.assertEqual((weather()['verdict'], weather()['issues']), ('pass', []))

    def test_every_digit_of_every_tier(self):
        for tier, rating in MIN_IP.items():
            for dust in range(7):
                for water in range(10):
                    with self.subTest(tier=tier, dust=dust, water=water):
                        report = weather(exposure_tier=tier, ip_rating=f'IP{dust}{water}')
                        wanted = ['pass' if have >= int(need) else 'fail'
                                  for have, need in ((dust, rating[2]), (water, rating[3]))]
                        self.assertEqual([status(report, 'dust_rating'), status(report, 'water_rating')], wanted)
                        self.assertEqual(report['ok'], 'fail' not in wanted)
                        self.assertEqual((report['dust_digit'], report['water_digit'], report['required_ip']),
                                         (dust, water, rating))

    def test_a_high_digit_does_not_make_up_for_a_low_one(self):
        self.assertEqual(weather(ip_rating='IP64')['verdict'], 'fail')
        self.assertEqual(weather(ip_rating='IP49')['verdict'], 'fail')

    def test_the_rating_advice(self):
        for tier, rating in MIN_IP.items():
            self.assertTrue(advised(weather(exposure_tier=tier, ip_rating='IP00'), rating))

    def test_immersion_does_not_include_jets(self):
        for rating, tier, expected in (('IP67', 'full_rain_sun', True), ('IP68', 'coastal_salt', True),
                                       ('IP66', 'full_rain_sun', False), ('IP67', 'covered_eave', False)):
            with self.subTest(rating=rating, tier=tier):
                self.assertEqual(advised(weather(ip_rating=rating, exposure_tier=tier), 'IP66/IP67'), expected)

    def test_upper_and_lower_case(self):
        for text in ('ip65', 'Ip65', 'iP65', 'IP65'):
            self.assertEqual(weather(ip_rating=text), weather())

    def test_malformed_ratings(self):
        self.refuses_each(weather, 'ip_rating', (
            '', 'IP', 'IP6', 'IP655', 'IP75', 'IPX5', 'IP5X', 'IP69K', 'IP-5', 'IP 65', ' IP65', 'IP65 ', 'IP65\n',
            '65', 'XX65', 'PI65', '\u0131p65', 'IP\u0666\u0665', 'IP6\u00b2', 65, 6.5, True, [], {}, NAN, ['IP65']))


class WeatherCheckTests(Case):
    def test_coastal_salt_always_warns_about_hardware(self):
        report = weather(exposure_tier='coastal_salt', ip_rating='IP66')
        self.assertEqual((status(report, 'corrosion'), report['verdict']), ('warn', 'warn'))
        self.assertTrue(advised(report, 'stainless'))
        for tier in set(MIN_IP) - {'coastal_salt'}:
            self.assertEqual(status(weather(exposure_tier=tier), 'corrosion'), 'pass')

    def test_a_missing_drip_loop(self):
        for tier, expected in (('covered_eave', 'warn'), ('open_patio', 'warn'), ('full_rain_sun', 'fail'),
                               ('coastal_salt', 'fail')):
            with self.subTest(tier=tier):
                report = weather(exposure_tier=tier, ip_rating='IP66', has_drip_loop=False)
                self.assertEqual((status(report, 'drip_loop'), report['verdict']), (expected, expected))
                self.assertTrue(advised(report, 'loop below'))

    def test_direct_sun_warns(self):
        report = weather(uv_direct_sun=True)
        self.assertEqual((status(report, 'uv_exposure'), report['verdict']), ('warn', 'warn'))
        self.assertTrue(advised(report, 'UV-rated'))

    def test_wire_that_is_not_for_burial_is_only_advised_about(self):
        self.assertTrue(advised(weather(), 'direct burial'))
        self.assertEqual(weather()['verdict'], 'pass')
        self.assertEqual(weather(direct_burial_wire=True)['recommendations'], [])

    def test_the_cold(self):
        for low, expected in ((-20, 'pass'), (-20.00001, 'warn'), (-60, 'warn')):
            with self.subTest(low=low):
                report = weather(min_ambient_c=low)
                self.assertEqual((status(report, 'temperature'), report['verdict']), (expected, expected))
        self.assertIn('-20.01 C', weather(min_ambient_c=-20.00001)['warnings'][0])

    def test_the_heat(self):
        for high, expected in ((50, 'pass'), (50.00001, 'warn'), (80, 'warn')):
            with self.subTest(high=high):
                report = weather(max_ambient_c=high)
                self.assertEqual((status(report, 'temperature'), report['verdict']), (expected, expected))
        self.assertIn('50.01 C', weather(max_ambient_c=50.00001)['warnings'][0])

    def test_cold_and_heat_are_two_issues(self):
        report = weather(min_ambient_c=-40, max_ambient_c=60)
        self.assertEqual([item['check'] for item in report['issues']], ['temperature'] * 2)
        self.assertEqual(len(report['checks']), len({item['name'] for item in report['checks']}))


class WeatherInputTests(Case):
    def test_defaults(self):
        self.assertEqual(oz.evaluate_weatherproofing({'ip_rating': 'ip55', 'exposure_tier': 'open_patio'})['inputs'], {
            'ip_rating': 'IP55', 'exposure_tier': 'open_patio', 'min_ambient_c': -5, 'max_ambient_c': 40,
            'uv_direct_sun': True, 'has_drip_loop': True, 'direct_burial_wire': False})

    def test_none_is_the_default(self):
        self.assertEqual(weather(min_ambient_c=None, max_ambient_c=None, has_drip_loop=None, direct_burial_wire=None),
                         weather())
        self.assertEqual(weather(uv_direct_sun=None), weather(uv_direct_sun=True))

    def test_missing_fields(self):
        self.missing(oz.evaluate_weatherproofing, WEATHER, ('ip_rating', 'exposure_tier'))

    def test_exposure_tier(self):
        self.refuses_each(weather, 'exposure_tier', ('', 'other', 'OPEN_PATIO', 1, True, 1.5, ['open_patio'], {}, NAN))

    def test_minimum_temperature(self):
        self.keeps_limits(weather, 'min_ambient_c', WEATHER_LIMITS, max_ambient_c=80)

    def test_maximum_temperature(self):
        self.keeps_limits(weather, 'max_ambient_c', WEATHER_LIMITS, min_ambient_c=-60)

    def test_the_minimum_must_not_be_above_the_maximum(self):
        self.assertIn('max_ambient_c', self.refused(weather, min_ambient_c=10, max_ambient_c=9.999))
        self.assertIn('max_ambient_c', self.refused(weather, max_ambient_c=-6))
        self.assertEqual(weather(min_ambient_c=10, max_ambient_c=10)['verdict'], 'pass')

    def test_uv_flag(self):
        self.refuses_each(weather, 'uv_direct_sun', NOT_FLAGS)

    def test_drip_loop_flag(self):
        self.refuses_each(weather, 'has_drip_loop', NOT_FLAGS)

    def test_burial_flag(self):
        self.refuses_each(weather, 'direct_burial_wire', NOT_FLAGS)


class SpecTests(Case):
    CALLS = ((oz.plan_outdoor_coverage, COVER), (oz.plan_70v_distributed_line, LINE),
             (oz.evaluate_weatherproofing, WEATHER))

    def test_not_a_dict(self):
        for function, _ in self.CALLS:
            for bad in (None, [], [1], 'text', 1, 1.5, True, ()):
                with self.subTest(function=function.__name__, bad=bad):
                    self.assertIn('must be an object', self.refused(function, bad))

    def test_an_empty_spec(self):
        for function, _ in self.CALLS:
            self.refused(function, {}, code='missing_field')

    def test_unknown_fields(self):
        for function, spec in self.CALLS:
            for value in (1, None):
                self.assertIn('surprise', self.refused(function, {**spec, 'surprise': value}, code='unknown_field'))

    def test_field_names_that_are_no_short_text(self):
        for function, spec in self.CALLS:
            for key in (1, None, 'x' * 65, 'a\nb', (1,)):
                self.assertIn('field name', self.refused(function, {**spec, key: 1}))

    def test_too_large(self):
        cycle, deep = {}, []
        cycle['again'] = cycle
        for _ in range(5000):
            deep = [deep]
        for function, spec in self.CALLS:
            for bad in (cycle, deep, [0] * 5000, 'x' * 20000, ['x' * 9999] * 200, 1 << 64):
                self.refused(function, {**spec, 'surprise': bad}, code='too_large')

    def test_not_plain_json(self):
        class Fake(dict):
            pass
        for function, spec in self.CALLS:
            for bad in (object(), {1}, b'x', Fake(), 1j):
                self.refused(function, {**spec, 'surprise': bad})
            self.refused(function, Fake(spec))

    def test_the_error(self):
        error = oz.OutdoorZoneAdvisorError('text', 'some_code')
        self.assertIsInstance(error, ValueError)
        self.assertEqual((str(error), error.message, error.code), ('text', 'text', 'some_code'))
        self.assertEqual(oz.error_payload(error), {'code': 'some_code', 'message': 'text'})
        self.assertEqual(oz.OutdoorZoneAdvisorError('text').code, 'invalid_argument')

    def corners(self, function, spec, limits):
        names = list(limits)
        for bits in range(2 ** len(names)):
            values = {name: limits[name][bits >> index & 1] for index, name in enumerate(names)}
            if 'tap_watts_list' in values:
                values['tap_watts_list'] = [values['tap_watts_list']] * 100
            if values.get('min_ambient_c', 0) > values.get('max_ambient_c', 0):
                continue
            json.dumps(function({**spec, **values}), allow_nan=False)

    def test_the_corners_of_the_coverage_limits(self):
        """Every combination of extreme values gives finite numbers."""
        self.corners(oz.plan_outdoor_coverage, COVER, COVERAGE_LIMITS)

    def test_the_corners_of_the_other_limits(self):
        self.corners(oz.plan_70v_distributed_line, LINE, LINE_LIMITS)
        self.corners(oz.evaluate_weatherproofing, WEATHER, WEATHER_LIMITS)


class ReportTests(Case):
    def test_nothing_is_ever_applied(self):
        for function, spec in RUNS:
            for item in dicts(function(spec)):
                if 'kind' in item:
                    self.assertIs(item['applied'], False)
                    self.assertIs(item['live_sound_changed'], False)

    def test_ready_for_json(self):
        for function, spec in RUNS:
            report = function(spec)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_same_input_gives_the_same_result(self):
        for function, spec in RUNS:
            self.assertEqual(json.dumps(function(spec)), json.dumps(function(copy.deepcopy(spec))))

    def test_the_reported_inputs_give_the_same_result(self):
        for function, spec in RUNS[:SECTION_RUNS]:
            report = function(spec)
            self.assertEqual(function(report['inputs']), report)

    def test_the_input_is_not_changed(self):
        for function, spec in RUNS:
            before = repr(spec)
            function(spec)
            self.assertEqual(repr(spec), before)

    def test_a_changed_result_does_not_leak_into_the_next(self):
        for function, spec in RUNS:
            first = function(spec)
            before = json.dumps(first)
            for item in dicts(first):
                for value in item.values():
                    if isinstance(value, list):
                        value.append('changed')
            self.assertEqual(json.dumps(function(spec)), before)

    def test_ok_status_and_messages_agree(self):
        for function, spec in RUNS:
            report = function(spec)
            expected = 'fail' if report['violations'] else 'warn' if report['warnings'] else 'pass'
            self.assertEqual((report['status'], report['verdict'], report['ok']),
                             (expected, expected, expected != 'fail'))
            for level, name in (('fail', 'violations'), ('warn', 'warnings')):
                self.assertEqual([item['message'] for item in report['issues'] if item['severity'] == level],
                                 report[name])

    def test_every_trouble_has_advice(self):
        for function, spec in RUNS:
            report = function(spec)
            for issue in report['issues']:
                self.assertIn(issue['recommendation'], report['recommendations'])
            self.assertEqual(len(set(report['recommendations'])), len(report['recommendations']))

    def test_the_common_fields(self):
        for function, spec in RUNS:
            report = function(spec)
            self.assertEqual(report['schema_version'], 1)
            self.assertEqual(report['safety_note'], oz.SAFETY_NOTE)
            self.assertTrue(all(item['message'] for item in report['checks']))

    def test_the_kinds(self):
        self.assertEqual({function(spec)['kind'] for function, spec in RUNS},
                         {'outdoor_coverage', 'distributed_line', 'weatherproofing', 'outdoor_zone_audit'})

    def test_the_safety_note_warns_of_the_line_voltage(self):
        self.assertIn('can give a shock', oz.SAFETY_NOTE)


class AuditTests(Case):
    def test_a_good_plan_passes(self):
        report = audit()
        self.assertEqual((report['verdict'], report['status'], report['ok'], report['issues']),
                         ('pass', 'pass', True, []))
        self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)

    def test_the_sections_are_the_reports(self):
        self.assertEqual(audit()['sections'],
                         {'coverage': cover(), 'distributed_line': line(), 'weatherproofing': weather()})

    def test_one_section_is_enough(self):
        for name in SECTIONS:
            report = oz.audit_outdoor_zone_plan({name: PLAN[name]})
            self.assertEqual(report['verdict'], 'pass')
            for other in set(SECTIONS) - {name}:
                self.assertEqual((status(report, other), report['sections'][other]), ('skipped', None))

    def test_no_section(self):
        for spec in ({}, dict.fromkeys(SECTIONS)):
            report = oz.audit_outdoor_zone_plan(spec)
            self.assertEqual((report['verdict'], status(report, 'structure')), ('fail', 'fail'))
            self.assertIn('at least one', report['violations'][0])

    def test_unknown_fields(self):
        for value in (1, None):
            report = audit(surprise=value)
            self.assertEqual((report['verdict'], status(report, 'structure')), ('fail', 'fail'))
            self.assertIn('surprise', report['violations'][0])
            self.assertIsNotNone(report['sections']['coverage'])

    def test_many_unknown_fields_are_cut(self):
        report = oz.audit_outdoor_zone_plan({**PLAN, **{f'extra{index}': 1 for index in range(1000)}})
        self.assertEqual(len(report['violations']), 6)
        self.assertIn('995 more', report['violations'][-1])

    def test_a_refused_section_is_named(self):
        for name in SECTIONS:
            for bad in ({}, [], 'text', 0, False, {**PLAN[name], 'surprise': 1},
                        {**PLAN[name], next(iter(PLAN[name])): NAN}):
                with self.subTest(name=name, bad=bad):
                    report = audit(**{name: bad})
                    self.assertEqual((report['verdict'], status(report, name), report['sections'][name]),
                                     ('fail', 'fail', None))
                    self.assertTrue(report['violations'][0].startswith(f'{name}: the section is refused'))
                    others = [item for key, item in report['sections'].items() if key != name]
                    self.assertNotIn(None, others)

    def test_a_failing_section_fails(self):
        for name, bad, issue in (('coverage', {**COVER, 'target_spl_db': 110}, 'target_level'),
                                 ('distributed_line', {**LINE, 'hpf_hz': None}, 'high_pass'),
                                 ('weatherproofing', {**WEATHER, 'ip_rating': 'IP54'}, 'water_rating')):
            with self.subTest(name=name):
                report = audit(**{name: bad})
                self.assertEqual((report['verdict'], status(report, name)), ('fail', 'fail'))
                self.assertTrue(report['violations'][0].startswith(f'{name}.{issue}: '))

    def test_a_warning_section_warns(self):
        for name, bad in (('coverage', {**COVER, 'area_depth_m': 5}), ('distributed_line', {**LINE, 'hpf_hz': 45}),
                          ('weatherproofing', {**WEATHER, 'uv_direct_sun': True})):
            with self.subTest(name=name):
                report = audit(**{name: bad})
                self.assertEqual((report['verdict'], status(report, name), report['ok']), ('warn', 'warn', True))

    def test_advice_for_failures_comes_first(self):
        report = audit(coverage={**COVER, 'area_depth_m': 5}, weatherproofing={**WEATHER, 'ip_rating': 'IP00'})
        self.assertIn('IP55 or better', report['recommendations'][0])

    def test_advice_without_an_issue_is_kept(self):
        self.assertTrue(advised(audit(), 'property line'))

    def assert_fails_closed(self, spec):
        try:
            report = oz.audit_outdoor_zone_plan(spec)
        except Exception as error:
            self.fail(f'raised {error!r}')
        self.assertEqual((report['verdict'], report['status'], report['ok']), ('fail', 'fail', False))
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertTrue(report['issues'])
        self.assertTrue(report['recommendations'])
        self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)
        json.dumps(report, allow_nan=False)

    def test_junk_never_raises(self):
        for junk in JUNK:
            with self.subTest(junk=repr(junk)[:40]):
                self.assert_fails_closed(junk)
                self.assert_fails_closed({'unknown': junk})
                for name in SECTIONS:
                    if junk is not None:
                        self.assert_fails_closed({**PLAN, name: junk})
                    self.assert_fails_closed({**PLAN, name: {**PLAN[name], 'unknown': junk}})

    def test_junk_in_every_field(self):
        fields = {'coverage': COVERAGE_LIMITS, 'distributed_line': {**LINE_LIMITS, 'line_voltage': None},
                  'weatherproofing': weather()['inputs']}
        for name in SECTIONS:
            for field in fields[name]:
                for junk in (NAN, INF, -INF, {}, [], [NAN], object(), 10 ** 400, 'text', -1000):
                    with self.subTest(field=field, junk=repr(junk)[:40]):
                        self.assert_fails_closed({**PLAN, name: {**PLAN[name], field: junk}})

    def test_a_bool_for_every_number(self):
        for name, limits in zip(SECTIONS, (COVERAGE_LIMITS, LINE_LIMITS, WEATHER_LIMITS)):
            for field in limits:
                for value in (True, False):
                    self.assert_fails_closed({**PLAN, name: {**PLAN[name], field: value}})

    def test_cyclic_deep_and_oversized(self):
        cycle, ring, deep = {}, [], []
        cycle['coverage'] = cycle
        ring.append(ring)
        for _ in range(5000):
            deep = [deep]
        for bad in (cycle, ring, deep, [0] * 50000, 'x' * 600000, ['x' * 10000] * 200, 1 << 5000):
            with self.subTest(bad=type(bad)):
                self.assert_fails_closed(bad)
                for name in SECTIONS:
                    self.assert_fails_closed({**PLAN, name: bad})

    def test_odd_field_names(self):
        for key in (1, None, (1,), 'a\nb', '\ud800', 'x' * 10000):
            self.assert_fails_closed({**PLAN, key: 1})

    def test_an_object_that_raises(self):
        class Hostile(dict):
            def __getattribute__(self, name):
                raise RuntimeError('secret')
        self.assert_fails_closed(Hostile(PLAN))
        self.assert_fails_closed({**PLAN, 'coverage': Hostile(COVER)})

    def test_an_unexpected_error_fails_closed(self):
        with mock.patch.dict(oz._SECTIONS, {'coverage': mock.Mock(side_effect=RuntimeError('secret'))}):
            report = audit()
        self.assertEqual((report['verdict'], status(report, 'coverage')), ('fail', 'fail'))
        self.assertIn('RuntimeError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))

    def test_an_unexpected_error_outside_of_a_section(self):
        with mock.patch.object(oz, '_audit_top', side_effect=RecursionError('secret')):
            report = audit()
        self.assertEqual((report['verdict'], report['sections']), ('fail', dict.fromkeys(SECTIONS)))
        self.assertIn('RecursionError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))


class PurityTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_json_and_math_are_imported(self):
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
            for function, spec in RUNS:
                function(spec)
        for used in (opened, connected, started):
            used.assert_not_called()

    def test_the_public_names(self):
        public = {node.name for node in self.TREE.body
                  if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_')}
        self.assertEqual(public, PUBLIC)

    def test_every_function_takes_one_spec(self):
        for function in {function for function, _ in RUNS}:
            self.assertEqual(list(inspect.signature(function).parameters), ['spec'])

    def test_the_limits_are_constants(self):
        self.assertEqual((oz.COVERAGE_LIMITS, oz.LINE_LIMITS, oz.WEATHER_LIMITS),
                         (COVERAGE_LIMITS, LINE_LIMITS, WEATHER_LIMITS))

    def test_the_docstring_has_the_limits(self):
        text = ' '.join(oz.__doc__.split())
        for limits in (COVERAGE_LIMITS, LINE_LIMITS, WEATHER_LIMITS):
            for name, (low, high) in limits.items():
                with self.subTest(name=name):
                    wanted = f'1 to 100 taps of {low:g} to {high:g}' if name == 'tap_watts_list' else (
                        f'{low:g} to {high:g}')
                    self.assertIn(f'``{name}`` {wanted}', text)

    def test_the_docstring_says_what_it_cannot_know(self):
        for word in ('weather', 'dispersion', 'reflections', 'ordinance', 'Read-only'):
            self.assertIn(word, oz.__doc__)


if __name__ == '__main__':
    unittest.main()
