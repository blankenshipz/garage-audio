"""The headphone and monitor advisor: drive, hearing dose, nearfield workbench, audit and its page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/headphone_monitor_advisor.py.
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
from garage_audio import headphone_monitor_advisor as hm

PAGE = ROOT / 'docs/headphone-monitor-advisor.md'
MODULE = ROOT / 'garage_audio/headphone_monitor_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_CHOICES = ('', 'other', 'DYNAMIC', 1, 0, True, False, 1.5, ['dynamic'], {}, {'dynamic': 1}, NAN)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, -INF, True, False, (), set(), object(), b'bytes', {},
        {1: 2}, {None: None}, 10 ** 400, 1j, len, ValueError('x'))

# Typed in here on their own.
DRIVE_LIMITS = {'headphone_impedance_ohm': (1, 2000), 'sensitivity_db': (60, 150),
                'amp_output_impedance_ohm': (0, 1000), 'amp_max_vrms': (0.01, 100), 'amp_max_power_mw': (0.01, 100000),
                'target_peak_spl_db': (60, 130)}
DOSE_LIMITS = {'listening_level_dba': (30, 140), 'session_minutes': (0.1, 1440), 'ambient_shop_dba': (20, 120),
               'passive_isolation_db': (0, 60)}
WORKBENCH_LIMITS = {'listening_distance_m': (0.1, 10), 'desk_to_tweeter_m': (0, 3), 'desk_to_ear_m': (0, 3),
                    'driver_spacing_mm': (10, 1000), 'monitor_spacing_m': (0.1, 10), 'speed_of_sound_mps': (300, 370)}
ISOLATION = {'open_back': 2, 'closed_back': 14, 'iem_silicone': 20, 'iem_foam': 28}
SECTIONS = ('headphone_drive', 'hearing_dose', 'nearfield_workbench')
AUDIT_CHECKS = ['structure', *SECTIONS]
PUBLIC = {'evaluate_headphone_drive', 'evaluate_hearing_dose', 'plan_nearfield_workbench',
          'audit_headphone_monitor_plan', 'error_payload', 'HeadphoneMonitorAdvisorError'}

DRIVE = {'headphone_impedance_ohm': 32.0, 'sensitivity_db': 100.0, 'amp_output_impedance_ohm': 1.0,
         'amp_max_vrms': 1.0}
DOSE = {'listening_level_dba': 75.0, 'session_minutes': 60.0, 'headphone_style': 'closed_back'}
# The heights are so low that the first cancellation is above 5000 Hz, for a plan without any warning.
BENCH = {'listening_distance_m': 1.0, 'desk_to_tweeter_m': 0.05, 'desk_to_ear_m': 0.3}
DESK = {'listening_distance_m': 0.8, 'desk_to_tweeter_m': 0.2, 'desk_to_ear_m': 0.45}
PLAN = {'headphone_drive': DRIVE, 'hearing_dose': DOSE, 'nearfield_workbench': BENCH}
RUNS = (
    (hm.evaluate_headphone_drive, DRIVE),
    (hm.evaluate_headphone_drive, {**DRIVE, 'sensitivity_db': 118, 'amp_output_impedance_ohm': 0,
                                   'driver_type': 'balanced_armature', 'amp_max_power_mw': 5}),
    (hm.evaluate_headphone_drive, {**DRIVE, 'sensitivity_unit': 'db_per_vrms', 'amp_output_impedance_ohm': 50,
                                   'sensitivity_db': 90}),
    (hm.evaluate_hearing_dose, DOSE),
    (hm.evaluate_hearing_dose, {'listening_level_dba': 101, 'session_minutes': 300, 'headphone_style': 'open_back',
                                'ambient_shop_dba': 95}),
    (hm.plan_nearfield_workbench, BENCH), (hm.plan_nearfield_workbench, {**DESK, 'desk_to_tweeter_m': 0}),
    (hm.plan_nearfield_workbench, {**DESK, 'listening_distance_m': 0.3, 'monitor_spacing_m': 2}),
    (hm.audit_headphone_monitor_plan, PLAN),
    (hm.audit_headphone_monitor_plan, {'headphone_drive': {**DRIVE, 'amp_max_vrms': 0.05},
                                       'hearing_dose': {'session_minutes': NAN}, 'nearfield_workbench': DESK}),
    (hm.audit_headphone_monitor_plan, None),
)
SECTION_RUNS = 8


def without(spec, *names):
    return {key: item for key, item in spec.items() if key not in names}


def drive(**changes):
    return hm.evaluate_headphone_drive({**DRIVE, **changes})


def dose(**changes):
    return hm.evaluate_hearing_dose({**DOSE, **changes})


def bench(**changes):
    return hm.plan_nearfield_workbench({**BENCH, **changes})


def desk(**changes):
    return hm.plan_nearfield_workbench({**DESK, **changes})


def audit(**changes):
    return hm.audit_headphone_monitor_plan({**PLAN, **changes})


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def status(report, name):
    return check(report, name)['status']


def dicts(value):
    if isinstance(value, dict):
        yield value
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from dicts(item)


class Case(unittest.TestCase):
    def refused(self, call, *args, code='invalid_argument', **kwargs):
        with self.assertRaises(hm.HeadphoneMonitorAdvisorError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def near(self, value, expected):
        self.assertAlmostEqual(value, expected, delta=1.01e-6)

    def refuses_each(self, call, name, values):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                code = 'too_large' if type(value) is int and value.bit_length() > 64 else 'invalid_argument'
                self.assertIn(name, self.refused(call, code=code, **{name: value}))

    def keeps_limits(self, call, name, limits):
        low, high = limits[name]
        for value in (low, high):
            with self.subTest(name=name, value=value):
                self.assertEqual(call(**{name: value})['inputs'][name], value)
        self.refuses_each(call, name, (low - 0.001, high + 0.001, *NOT_NUMBERS))

    def missing(self, function, spec, names):
        for name in names:
            for bad in (without(spec, name), {**spec, name: None}):
                with self.subTest(name=name, given=name in bad):
                    self.assertIn(name, self.refused(function, bad, code='missing_field'))


class DriveSensitivityTests(Case):
    def test_from_mw_to_vrms(self):
        for load in (16, 32, 300, 600):
            with self.subTest(load=load):
                report = drive(headphone_impedance_ohm=load)
                self.assertEqual(report['sensitivity_db_per_mw'], 100)
                self.near(report['sensitivity_db_per_vrms'], 100 + 10 * math.log10(1000 / load))

    def test_from_vrms_to_mw(self):
        for load in (16, 32, 300, 600):
            with self.subTest(load=load):
                report = drive(headphone_impedance_ohm=load, sensitivity_unit='db_per_vrms')
                self.assertEqual(report['sensitivity_db_per_vrms'], 100)
                self.near(report['sensitivity_db_per_mw'], 100 - 10 * math.log10(1000 / load))

    def test_a_known_pair(self):
        self.near(drive()['sensitivity_db_per_vrms'], 114.9485002)

    def test_1000_ohm_makes_both_equal(self):
        report = drive(headphone_impedance_ohm=1000)
        self.assertEqual(report['sensitivity_db_per_mw'], report['sensitivity_db_per_vrms'])

    def test_both_units_describe_the_same_headphones(self):
        by_mw = drive()
        by_vrms = drive(sensitivity_unit='db_per_vrms', sensitivity_db=100 + 10 * math.log10(1000 / 32))
        self.assertEqual(without(by_mw, 'inputs'), without(by_vrms, 'inputs'))


class DriveLevelTests(Case):
    def test_the_voltage_divider(self):
        report = drive(amp_output_impedance_ohm=32, amp_max_vrms=2)
        self.assertEqual(report['max_load_vrms'], 1)
        self.near(report['divider_loss_db'], 20 * math.log10(2))

    def test_no_output_impedance_loses_nothing(self):
        report = drive(amp_output_impedance_ohm=0)
        self.assertEqual((report['max_load_vrms'], report['divider_loss_db']), (1, 0))

    def test_the_required_values(self):
        report = drive()
        vrms = 10 ** ((105 - 100 - 10 * math.log10(1000 / 32)) / 20)
        self.near(report['required_load_vrms'], vrms)
        self.near(report['required_amp_vrms'], vrms * 33 / 32)
        self.near(report['required_power_mw'], 10 ** 0.5)

    def test_required_power_and_voltage_agree(self):
        report = drive(headphone_impedance_ohm=250, sensitivity_db=96)
        self.near(report['required_power_mw'], report['required_load_vrms'] ** 2 / 250 * 1000)

    def test_1_mw_gives_the_sensitivity(self):
        self.assertEqual(drive(target_peak_spl_db=100)['required_power_mw'], 1)

    def test_the_voltage_limit(self):
        report = drive()
        expected = 100 + 10 * math.log10((32 / 33) ** 2 / 32 * 1000)
        self.near(report['voltage_limited_spl_db'], expected)
        self.assertEqual((report['max_spl_db'], report['limited_by'], report['power_limited_spl_db']),
                         (report['voltage_limited_spl_db'], 'voltage', None))
        self.near(report['headroom_db'], expected - 105)

    def test_the_power_limit(self):
        report = drive(amp_max_power_mw=10)
        self.assertEqual((report['power_limited_spl_db'], report['max_spl_db'], report['limited_by']),
                         (110, 110, 'power'))
        self.assertEqual(report['headroom_db'], 5)

    def test_a_power_limit_that_is_never_reached(self):
        report = drive(amp_max_power_mw=1000)
        self.assertEqual((report['power_limited_spl_db'], report['limited_by']), (130, 'voltage'))
        self.assertEqual(report['max_spl_db'], drive()['max_spl_db'])

    def test_the_power_limit_is_for_power_into_the_load(self):
        for source in (0, 5):
            self.assertEqual(drive(amp_output_impedance_ohm=source, amp_max_power_mw=1)['max_spl_db'], 100)

    def test_doubling_the_voltage_adds_6_db(self):
        self.near(drive(amp_max_vrms=2)['headroom_db'] - drive()['headroom_db'], 20 * math.log10(2))


class DriveVerdictTests(Case):
    def test_a_good_match_passes(self):
        self.assertEqual((drive()['verdict'], drive()['issues']), ('pass', []))

    def test_the_damping_factor(self):
        self.assertEqual(drive()['damping_factor'], 32)

    def test_a_damping_factor_of_exactly_8_passes(self):
        for load, source in ((32, 4), (16, 2), (300, 37.5), (0.8 * 8, 0.8)):
            report = drive(headphone_impedance_ohm=load, amp_output_impedance_ohm=source)
            self.assertEqual((report['damping_factor'], status(report, 'damping_factor')), (8, 'pass'))

    def test_a_damping_factor_just_below_8_warns(self):
        for driver in ('dynamic', 'balanced_armature'):
            report = drive(amp_output_impedance_ohm=4.00001, driver_type=driver)
            self.assertEqual((status(report, 'damping_factor'), report['status']), ('warn', 'warn'))
            self.assertIn('7.99', check(report, 'damping_factor')['message'])
            self.assertIn('at most 4.00 ohm', report['recommendations'][0])

    def test_a_planar_driver_is_only_noted(self):
        report = drive(amp_output_impedance_ohm=10, driver_type='planar', amp_max_vrms=5)
        self.assertEqual((status(report, 'damping_factor'), report['status'], report['recommendations']),
                         ('pass', 'pass', []))
        self.assertIn('nearly flat', check(report, 'damping_factor')['message'])

    def test_no_output_impedance_is_no_damping_limit(self):
        for source in (0, -0.0, 5e-324, 0.0009):
            report = drive(amp_output_impedance_ohm=source)
            self.assertIsNone(report['damping_factor'])
            self.assertEqual(status(report, 'damping_factor'), 'pass')
        self.assertEqual(drive(amp_output_impedance_ohm=0.001)['damping_factor'], 32000)

    def at(self, margin):
        """The amplifier is limited to 1 mW, so the maximum is 100 dB."""
        return drive(amp_max_power_mw=1, target_peak_spl_db=100 - margin)

    def test_a_headroom_of_exactly_3_db_passes(self):
        self.assertEqual((self.at(3)['headroom_db'], self.at(3)['status']), (3, 'pass'))

    def test_a_headroom_just_below_3_db_warns(self):
        report = self.at(2.99999)
        self.assertEqual((status(report, 'headroom'), report['ok']), ('warn', True))
        self.assertIn('2.99 dB', check(report, 'headroom')['message'])

    def test_a_headroom_of_exactly_0_db_warns(self):
        self.assertEqual((self.at(0)['headroom_db'], self.at(0)['status']), (0, 'warn'))

    def test_a_headroom_just_below_0_db_fails(self):
        report = self.at(-0.00001)
        self.assertEqual((status(report, 'headroom'), report['status'], report['ok']), ('fail', 'fail', False))
        self.assertIn('-0.01 dB', check(report, 'headroom')['message'])

    def test_the_thresholds_hold_for_the_voltage_limit(self):
        for margin, expected in ((3, 'pass'), (2.99999, 'warn'), (0, 'warn'), (-0.00001, 'fail')):
            needed = 10 ** ((105 + margin - 100 - 10 * math.log10(1000 / 32)) / 20) * 33 / 32
            with self.subTest(margin=margin):
                self.assertEqual(status(drive(amp_max_vrms=needed), 'headroom'), expected)

    def test_the_headroom_advice_is_enough(self):
        report = drive(amp_max_vrms=0.1, amp_max_power_mw=0.1)
        vrms, power = (float(item) for item in re.search(r'needs ([\d.]+) Vrms .* and ([\d.]+) mW',
                                                         report['recommendations'][0]).groups())
        self.assertEqual(drive(amp_max_vrms=vrms, amp_max_power_mw=power)['status'], 'pass')

    def test_the_damping_advice_is_enough(self):
        for load in (16, 33.3, 47, 600):
            report = drive(headphone_impedance_ohm=load, amp_output_impedance_ohm=200)
            limit = float(re.search(r'at most ([\d.]+) ohm', report['recommendations'][0]).group(1))
            again = drive(headphone_impedance_ohm=load, amp_output_impedance_ohm=limit)
            self.assertEqual(status(again, 'damping_factor'), 'pass')

    def test_hiss_from_exactly_110(self):
        for sensitivity, expected in ((110, 'warn'), (109.99999, 'pass'), (125, 'warn')):
            with self.subTest(sensitivity=sensitivity):
                self.assertEqual(status(drive(sensitivity_db=sensitivity), 'noise_floor'), expected)
        self.assertIn('hiss', drive(sensitivity_db=110)['warnings'][0])

    def test_hiss_is_judged_per_mw(self):
        offset = 10 * math.log10(1000 / 32)
        self.assertEqual(status(drive(sensitivity_unit='db_per_vrms', sensitivity_db=112), 'noise_floor'), 'pass')
        self.assertEqual(status(drive(sensitivity_unit='db_per_vrms', sensitivity_db=110 + offset), 'noise_floor'),
                         'warn')

    def test_the_worst_check_decides(self):
        report = drive(sensitivity_db=112, amp_output_impedance_ohm=16, amp_max_vrms=0.02)
        self.assertEqual([item['status'] for item in report['checks']], ['warn', 'fail', 'warn'])
        self.assertEqual(report['verdict'], 'fail')


class DriveInputTests(Case):
    def test_defaults(self):
        self.assertEqual(drive()['inputs'], {
            'headphone_impedance_ohm': 32, 'sensitivity_db': 100, 'sensitivity_unit': 'db_per_mw',
            'amp_output_impedance_ohm': 1, 'amp_max_vrms': 1, 'amp_max_power_mw': None, 'target_peak_spl_db': 105,
            'driver_type': 'dynamic'})

    def test_none_is_the_default(self):
        self.assertEqual(drive(sensitivity_unit=None, amp_max_power_mw=None, target_peak_spl_db=None,
                               driver_type=None), drive())

    def test_missing_fields(self):
        self.missing(hm.evaluate_headphone_drive, DRIVE, tuple(DRIVE))

    def test_impedance(self):
        self.keeps_limits(drive, 'headphone_impedance_ohm', DRIVE_LIMITS)
        self.refuses_each(drive, 'headphone_impedance_ohm', (0, -32))

    def test_sensitivity(self):
        self.keeps_limits(drive, 'sensitivity_db', DRIVE_LIMITS)

    def test_output_impedance(self):
        self.keeps_limits(drive, 'amp_output_impedance_ohm', DRIVE_LIMITS)
        self.refuses_each(drive, 'amp_output_impedance_ohm', (-1,))

    def test_voltage(self):
        self.keeps_limits(drive, 'amp_max_vrms', DRIVE_LIMITS)
        self.refuses_each(drive, 'amp_max_vrms', (0, -1))

    def test_power(self):
        self.keeps_limits(drive, 'amp_max_power_mw', DRIVE_LIMITS)
        self.refuses_each(drive, 'amp_max_power_mw', (0, -1))

    def test_target(self):
        self.keeps_limits(drive, 'target_peak_spl_db', DRIVE_LIMITS)

    def test_bad_unit(self):
        self.refuses_each(drive, 'sensitivity_unit', (*NOT_CHOICES, 'dB/mW'))

    def test_bad_driver(self):
        self.refuses_each(drive, 'driver_type', (*NOT_CHOICES, 'electrostatic'))


class DoseFormulaTests(Case):
    def test_niosh_times(self):
        for level, minutes in ((85, 480), (88, 240), (91, 120), (94, 60), (97, 30), (100, 15), (82, 960)):
            with self.subTest(level=level):
                self.assertEqual(dose(listening_level_dba=level)['niosh_allowed_minutes'], minutes)

    def test_osha_times(self):
        for level, minutes in ((90, 480), (95, 240), (100, 120), (85, 960)):
            with self.subTest(level=level):
                self.assertEqual(dose(listening_level_dba=level)['osha_allowed_minutes'], minutes)

    def test_a_level_between_the_steps(self):
        report = dose(listening_level_dba=86.4, session_minutes=77)
        self.near(report['niosh_allowed_minutes'], 480 * 2 ** (-1.4 / 3))
        self.near(report['osha_allowed_minutes'], 480 * 2 ** (3.6 / 5))
        self.near(report['niosh_dose_pct'], 100 * 77 / (480 * 2 ** (-1.4 / 3)))
        self.near(report['osha_dose_pct'], 100 * 77 / (480 * 2 ** (3.6 / 5)))

    def test_twice_the_time_is_twice_the_dose(self):
        self.near(dose(session_minutes=120)['niosh_dose_pct'], 2 * dose()['niosh_dose_pct'])

    def test_osha_does_not_decide(self):
        report = dose(listening_level_dba=91, session_minutes=121)
        self.assertLess(report['osha_dose_pct'], 50)
        self.assertEqual(report['status'], 'fail')

    def test_the_longest_sessions(self):
        report = dose(listening_level_dba=88)
        self.assertEqual((report['max_minutes_full_dose'], report['max_minutes_half_dose']), (240, 120))

    def test_the_longest_sessions_keep_the_dose(self):
        for tenth in range(820, 1000, 7):
            level = tenth / 10
            report = dose(listening_level_dba=level)
            for name, limit in (('max_minutes_full_dose', 100), ('max_minutes_half_dose', 50)):
                with self.subTest(level=level, limit=limit):
                    again = dose(listening_level_dba=level, session_minutes=report[name])
                    self.assertLessEqual(again['niosh_dose_pct'], limit)
                    self.assertGreater(again['niosh_dose_pct'], limit - 0.001)


class DoseBleedTests(Case):
    def test_the_isolation_of_each_style(self):
        for style, isolation in ISOLATION.items():
            with self.subTest(style=style):
                report = dose(headphone_style=style)
                self.assertEqual(report['inputs']['passive_isolation_db'], isolation)
                self.assertEqual(report['bleed_dba'], 55 - isolation)
                self.assertEqual(report['snr_db'], 75 - 55 + isolation)

    def test_a_stated_isolation(self):
        for isolation in (0, 9.5, 60):
            report = dose(passive_isolation_db=isolation, ambient_shop_dba=70)
            self.assertEqual((report['bleed_dba'], report['snr_db']), (70 - isolation, 5 + isolation))

    def at(self, snr, style='closed_back'):
        return dose(headphone_style=style, ambient_shop_dba=75 + ISOLATION[style] - snr)

    def test_a_margin_of_exactly_10_db_passes(self):
        for style in ISOLATION:
            self.assertEqual((self.at(10, style)['snr_db'], self.at(10, style)['status']), (10, 'pass'))

    def test_a_margin_just_below_10_db_warns(self):
        for style in ISOLATION:
            report = self.at(9.99999, style)
            self.assertEqual((status(report, 'shop_noise'), report['status']), ('warn', 'warn'))
            self.assertIn('9.99 dB', report['warnings'][0])

    def test_open_back_headphones_get_their_own_warning(self):
        report = self.at(5, 'open_back')
        self.assertIn('fighting shop noise of 72 dBA with open-back headphones', report['warnings'][0])
        self.assertIn('closed-back headphones or in-ear monitors', report['recommendations'][0])
        self.assertNotIn('open-back', self.at(5)['warnings'][0])

    def test_never_turn_it_up(self):
        for style in ISOLATION:
            self.assertIn('Do not turn the music up', self.at(5, style)['recommendations'][0])

    def test_loud_bleed_calls_for_protection(self):
        for ambient, expected in ((87, True), (86.9, False)):
            report = dose(headphone_style='open_back', ambient_shop_dba=ambient)
            self.assertEqual(any('hearing protection' in text for text in report['recommendations']), expected)


class DoseVerdictTests(Case):
    def test_a_quiet_session_passes(self):
        self.assertEqual((dose()['verdict'], dose()['issues']), ('pass', []))

    def test_a_dose_of_exactly_50_percent_passes(self):
        report = dose(listening_level_dba=85, session_minutes=240)
        self.assertEqual((report['niosh_dose_pct'], report['status']), (50, 'pass'))

    def test_a_dose_just_above_50_percent_warns(self):
        report = dose(listening_level_dba=88, session_minutes=120.0001)
        self.assertEqual((status(report, 'niosh_dose'), report['status']), ('warn', 'warn'))
        self.assertIn('50.01 %', report['warnings'][0])

    def test_a_dose_of_exactly_100_percent_warns(self):
        report = dose(listening_level_dba=88, session_minutes=240)
        self.assertEqual((report['niosh_dose_pct'], report['status']), (100, 'warn'))

    def test_a_dose_just_above_100_percent_fails(self):
        report = dose(listening_level_dba=91, session_minutes=120.0001)
        self.assertEqual((status(report, 'niosh_dose'), report['status'], report['ok']), ('fail', 'fail', False))
        self.assertIn('100.01 %', report['violations'][0])

    def test_100_dba_fails_however_short(self):
        for level in (100, 110, 140):
            report = dose(listening_level_dba=level, session_minutes=0.1)
            self.assertEqual((status(report, 'listening_level'), report['status']), ('fail', 'fail'))
        self.assertEqual(status(dose(listening_level_dba=100, session_minutes=0.1), 'niosh_dose'), 'pass')

    def test_just_below_100_dba_is_judged_by_the_dose(self):
        self.assertEqual(dose(listening_level_dba=99.9, session_minutes=5)['status'], 'pass')

    def test_the_play_cap(self):
        for minutes, expected in ((240, 'pass'), (240.001, 'warn'), (1440, 'warn')):
            with self.subTest(minutes=minutes):
                report = dose(listening_level_dba=60, session_minutes=minutes)
                self.assertEqual((status(report, 'session_length'), report['status']), (expected, expected))
        self.assertIn('play cap of 240 min', dose(listening_level_dba=60, session_minutes=241)['warnings'][0])

    def test_the_advised_level_is_enough(self):
        for level, minutes in ((99, 20), (92, 200), (100, 1), (120, 3), (87, 1440), (140, 0.1)):
            with self.subTest(level=level, minutes=minutes):
                report = dose(listening_level_dba=level, session_minutes=minutes)
                text = next((item for item in report['recommendations'] if 'listen at no more' in item), None)
                if text is None:
                    self.assertEqual(status(report, 'niosh_dose'), 'pass')
                    continue
                advised = float(re.search(r'no more than ([\d.]+) dBA', text).group(1))
                again = dose(listening_level_dba=advised, session_minutes=minutes)
                self.assertEqual((status(again, 'niosh_dose'), status(again, 'listening_level')), ('pass', 'pass'))

    def test_the_advised_time_is_enough(self):
        report = dose(listening_level_dba=93.3, session_minutes=200)
        advised = float(re.search(r'no more than ([\d.]+) min', report['recommendations'][0]).group(1))
        self.assertEqual(dose(listening_level_dba=93.3, session_minutes=advised)['status'], 'pass')

    def test_the_advised_time_keeps_the_play_cap(self):
        report = dose(listening_level_dba=80, session_minutes=1440)
        self.assertGreater(report['max_minutes_half_dose'], 240)
        self.assertIn('no more than 240.00 min', report['recommendations'][0])

    def test_no_time_is_advised_from_100_dba(self):
        report = dose(listening_level_dba=105, session_minutes=60)
        self.assertNotIn('at this level', report['recommendations'][0])


class DoseInputTests(Case):
    def test_defaults(self):
        self.assertEqual(dose()['inputs'], {
            'listening_level_dba': 75, 'session_minutes': 60, 'headphone_style': 'closed_back',
            'ambient_shop_dba': 55, 'passive_isolation_db': 14})

    def test_none_is_the_default(self):
        self.assertEqual(dose(ambient_shop_dba=None, passive_isolation_db=None), dose())

    def test_missing_fields(self):
        self.missing(hm.evaluate_hearing_dose, DOSE, tuple(DOSE))

    def test_level(self):
        self.keeps_limits(dose, 'listening_level_dba', DOSE_LIMITS)

    def test_minutes(self):
        self.keeps_limits(dose, 'session_minutes', DOSE_LIMITS)
        self.refuses_each(dose, 'session_minutes', (0, -60))

    def test_ambient(self):
        self.keeps_limits(dose, 'ambient_shop_dba', DOSE_LIMITS)

    def test_isolation(self):
        self.keeps_limits(dose, 'passive_isolation_db', DOSE_LIMITS)

    def test_bad_style(self):
        self.refuses_each(dose, 'headphone_style', (*NOT_CHOICES, 'iem'))


class BenchReflectionTests(Case):
    def test_the_paths(self):
        report = desk()
        self.near(report['direct_path_m'], math.sqrt(0.8 ** 2 + 0.25 ** 2))
        self.near(report['reflected_path_m'], math.sqrt(0.8 ** 2 + 0.65 ** 2))
        self.near(report['path_difference_m'], math.sqrt(1.0625) - math.sqrt(0.7025))

    def test_a_3_4_5_triangle(self):
        report = desk(listening_distance_m=0.8, desk_to_tweeter_m=0.3, desk_to_ear_m=0.3)
        self.assertEqual((report['direct_path_m'], report['reflected_path_m'], report['path_difference_m']),
                         (0.8, 1, 0.2))
        self.near(report['first_notch_hz'], 857.5)
        self.near(report['first_peak_hz'], 1715)

    def test_the_peak_is_twice_the_notch(self):
        report = desk()
        self.near(report['first_peak_hz'], 2 * report['first_notch_hz'])

    def test_the_speed_of_sound(self):
        self.near(desk(speed_of_sound_mps=350)['first_notch_hz'], desk()['first_notch_hz'] * 350 / 343)

    def test_the_reflection_point_has_equal_angles(self):
        point = desk()['reflection_point_m']
        self.assertAlmostEqual(0.2 / point, 0.45 / (0.8 - point), places=4)

    def test_a_height_of_0_has_no_notch(self):
        for name in ('desk_to_tweeter_m', 'desk_to_ear_m'):
            report = desk(**{name: 0})
            self.assertEqual(report['path_difference_m'], 0)
            for field in ('first_notch_hz', 'first_peak_hz', 'reflection_point_m'):
                self.assertIsNone(report[field])
            self.assertEqual(status(report, 'desk_bounce'), 'pass')

    def test_a_tiny_height_has_no_notch(self):
        for height in (5e-324, 1e-9):
            self.assertIsNone(desk(desk_to_tweeter_m=height)['first_notch_hz'])

    def at(self, notch):
        """Equal heights at a distance of 1 m that give this notch."""
        reflected = 1 + 343 / (2 * notch)
        height = math.sqrt(reflected ** 2 - 1) / 2
        return desk(listening_distance_m=1, desk_to_tweeter_m=height, desk_to_ear_m=height)

    def test_the_critical_band(self):
        for notch, expected in ((199.99, 'pass'), (200, 'warn'), (1000, 'warn'), (5000, 'warn'), (5000.01, 'pass')):
            with self.subTest(notch=notch):
                report = self.at(notch)
                self.near(report['first_notch_hz'], notch)
                self.assertEqual((status(report, 'desk_bounce'), report['status']), (expected, expected))

    def test_a_notch_outside_of_the_band_is_noted(self):
        for notch in (199.99, 5000.01):
            self.assertIn(f'{notch} Hz, outside', check(self.at(notch), 'desk_bounce')['message'])

    def test_a_usual_desk_warns_with_advice(self):
        report = desk()
        self.assertEqual(status(report, 'desk_bounce'), 'warn')
        for word in ('desk mat', 'absorber', 'stands or pads', 'EQ'):
            self.assertIn(word, report['recommendations'][0])

    def test_raising_the_monitors_moves_the_notch_down(self):
        self.assertLess(desk(desk_to_tweeter_m=0.3)['first_notch_hz'], desk()['first_notch_hz'])


class BenchGeometryTests(Case):
    def test_the_tilt(self):
        self.near(desk()['tweeter_tilt_deg'], math.atan(0.25 / 0.8) * 180 / math.pi)
        self.near(desk(listening_distance_m=0.5, desk_to_tweeter_m=0, desk_to_ear_m=0.5)['tweeter_tilt_deg'], 45)

    def test_the_sign_of_the_tilt(self):
        up = desk(desk_to_tweeter_m=0.2, desk_to_ear_m=0.4)
        down = desk(desk_to_tweeter_m=0.4, desk_to_ear_m=0.2)
        self.assertGreater(up['tweeter_tilt_deg'], 0)
        self.assertEqual(down['tweeter_tilt_deg'], -up['tweeter_tilt_deg'])
        self.assertTrue(any('monitors up' in text for text in up['recommendations']))
        self.assertTrue(any('monitors down' in text for text in down['recommendations']))

    def test_level_tweeters_need_no_tilt(self):
        report = desk(desk_to_tweeter_m=0.4, desk_to_ear_m=0.4)
        self.assertEqual(report['tweeter_tilt_deg'], 0)
        self.assertFalse(any('Tilt' in text for text in report['recommendations']))

    def test_tilt_is_advised_from_5_degrees(self):
        for degrees, expected in ((5, True), (4.99, False)):
            report = desk(listening_distance_m=1, desk_to_ear_m=0.2 + math.tan(math.radians(degrees)))
            self.assertEqual(any('Tilt' in text for text in report['recommendations']), expected)

    def test_the_integration_distance(self):
        self.assertEqual(desk()['min_integration_distance_m'], 0.39)
        for distance, drivers, expected in ((0.39, 130, 'pass'), (0.38999, 130, 'warn'), (0.6, 200, 'pass'),
                                            (0.6, 200.01, 'warn'), (0.3, 100, 'pass'), (0.9, 300, 'pass')):
            with self.subTest(distance=distance, drivers=drivers):
                report = desk(listening_distance_m=distance, driver_spacing_mm=drivers)
                self.assertEqual(status(report, 'driver_integration'), expected)

    def test_the_integration_advice(self):
        self.assertTrue(any('at least 0.39 m' in text
                            for text in desk(listening_distance_m=0.3)['recommendations']))

    def test_the_stereo_ratio(self):
        for spacing, expected in ((0.85, 'pass'), (1, 'pass'), (1.15, 'pass'), (0.84999, 'warn'), (1.15001, 'warn')):
            for distance in (1, 0.7, 1.3):
                with self.subTest(spacing=spacing, distance=distance):
                    report = desk(listening_distance_m=distance, monitor_spacing_m=spacing * distance)
                    self.near(report['stereo_ratio'], spacing)
                    self.assertEqual(status(report, 'stereo_triangle'), expected)

    def test_the_stereo_advice(self):
        for spacing, word in ((0.4, 'collapses'), (1.6, 'hole')):
            report = desk(monitor_spacing_m=spacing)
            self.assertEqual(report['ideal_monitor_spacing_m'], 0.8)
            self.assertIn(word, check(report, 'stereo_triangle')['message'])
            self.assertTrue(any('about 0.8 m apart' in text for text in report['recommendations']))

    def test_a_ratio_just_outside_does_not_read_as_inside(self):
        self.assertIn('0.84 times', check(bench(monitor_spacing_m=0.84999), 'stereo_triangle')['message'])
        self.assertIn('1.16 times', check(bench(monitor_spacing_m=1.15001), 'stereo_triangle')['message'])

    def test_it_never_fails(self):
        report = desk(listening_distance_m=0.1, driver_spacing_mm=1000, monitor_spacing_m=10)
        self.assertEqual([item['status'] for item in report['checks']], ['warn'] * 3)
        self.assertEqual((report['verdict'], report['ok']), ('warn', True))


class BenchInputTests(Case):
    def test_defaults(self):
        self.assertEqual(desk()['inputs'], {
            'listening_distance_m': 0.8, 'desk_to_tweeter_m': 0.2, 'desk_to_ear_m': 0.45, 'driver_spacing_mm': 130,
            'monitor_spacing_m': 0.8, 'speed_of_sound_mps': 343})

    def test_the_spacing_follows_the_distance(self):
        self.assertEqual(desk(listening_distance_m=1.7)['stereo_ratio'], 1)

    def test_none_is_the_default(self):
        self.assertEqual(desk(driver_spacing_mm=None, monitor_spacing_m=None, speed_of_sound_mps=None), desk())

    def test_missing_fields(self):
        self.missing(hm.plan_nearfield_workbench, DESK, tuple(DESK))

    def test_both_heights_of_0(self):
        for zero in (0, 0.0, -0.0):
            self.assertIn('above 0', self.refused(desk, desk_to_tweeter_m=zero, desk_to_ear_m=0))

    def test_distance(self):
        self.keeps_limits(desk, 'listening_distance_m', WORKBENCH_LIMITS)
        self.refuses_each(desk, 'listening_distance_m', (0, -1))

    def test_tweeter(self):
        self.keeps_limits(desk, 'desk_to_tweeter_m', WORKBENCH_LIMITS)

    def test_ear(self):
        self.keeps_limits(desk, 'desk_to_ear_m', WORKBENCH_LIMITS)

    def test_driver_spacing(self):
        self.keeps_limits(desk, 'driver_spacing_mm', WORKBENCH_LIMITS)
        self.refuses_each(desk, 'driver_spacing_mm', (0, -130))

    def test_monitor_spacing(self):
        self.keeps_limits(desk, 'monitor_spacing_m', WORKBENCH_LIMITS)
        self.refuses_each(desk, 'monitor_spacing_m', (0, -1))

    def test_speed_of_sound(self):
        self.keeps_limits(desk, 'speed_of_sound_mps', WORKBENCH_LIMITS)
        self.refuses_each(desk, 'speed_of_sound_mps', (0, -343))


class SpecTests(Case):
    CALLS = ((hm.evaluate_headphone_drive, DRIVE), (hm.evaluate_hearing_dose, DOSE),
             (hm.plan_nearfield_workbench, BENCH))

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
        error = hm.HeadphoneMonitorAdvisorError('text', 'some_code')
        self.assertIsInstance(error, ValueError)
        self.assertEqual((str(error), error.message, error.code), ('text', 'text', 'some_code'))
        self.assertEqual(hm.error_payload(error), {'code': 'some_code', 'message': 'text'})
        self.assertEqual(hm.HeadphoneMonitorAdvisorError('text').code, 'invalid_argument')

    def test_the_corners_of_all_limits(self):
        """Every combination of extreme values gives finite numbers."""
        for (function, spec), limits in zip(self.CALLS, (DRIVE_LIMITS, DOSE_LIMITS, WORKBENCH_LIMITS)):
            names = list(limits)
            for bits in range(2 ** len(names)):
                values = {name: limits[name][bits >> index & 1] for index, name in enumerate(names)}
                if function is hm.plan_nearfield_workbench and not (values['desk_to_tweeter_m']
                                                                    or values['desk_to_ear_m']):
                    continue
                json.dumps(function({**spec, **values}), allow_nan=False)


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
            self.assertEqual(report['safety_note'], hm.SAFETY_NOTE)
            self.assertTrue(all(item['message'] for item in report['checks']))

    def test_the_kinds(self):
        self.assertEqual({function(spec)['kind'] for function, spec in RUNS}, {*SECTIONS, 'headphone_monitor_audit'})

    def test_the_safety_note_says_to_turn_the_volume_down(self):
        self.assertIn('Turn the volume all the way down', hm.SAFETY_NOTE)


class AuditTests(Case):
    def test_a_good_plan_passes(self):
        report = audit()
        self.assertEqual((report['verdict'], report['status'], report['ok'], report['issues']),
                         ('pass', 'pass', True, []))
        self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)

    def test_the_sections_are_the_reports(self):
        self.assertEqual(audit()['sections'],
                         {'headphone_drive': drive(), 'hearing_dose': dose(), 'nearfield_workbench': bench()})

    def test_one_section_is_enough(self):
        for name in SECTIONS:
            report = hm.audit_headphone_monitor_plan({name: PLAN[name]})
            self.assertEqual(report['verdict'], 'pass')
            for other in set(SECTIONS) - {name}:
                self.assertEqual((status(report, other), report['sections'][other]), ('skipped', None))

    def test_no_section(self):
        for spec in ({}, dict.fromkeys(SECTIONS)):
            report = hm.audit_headphone_monitor_plan(spec)
            self.assertEqual((report['verdict'], status(report, 'structure')), ('fail', 'fail'))
            self.assertIn('at least one', report['violations'][0])

    def test_unknown_fields(self):
        for value in (1, None):
            report = audit(surprise=value)
            self.assertEqual((report['verdict'], status(report, 'structure')), ('fail', 'fail'))
            self.assertIn('surprise', report['violations'][0])
            self.assertIsNotNone(report['sections']['hearing_dose'])

    def test_many_unknown_fields_are_cut(self):
        report = hm.audit_headphone_monitor_plan({**PLAN, **{f'extra{index}': 1 for index in range(1000)}})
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
        for name, bad, issue in (('headphone_drive', {**DRIVE, 'amp_max_vrms': 0.05}, 'headroom'),
                                 ('hearing_dose', {**DOSE, 'listening_level_dba': 99}, 'niosh_dose')):
            with self.subTest(name=name):
                report = audit(**{name: bad})
                self.assertEqual((report['verdict'], status(report, name)), ('fail', 'fail'))
                self.assertTrue(report['violations'][0].startswith(f'{name}.{issue}: '))

    def test_a_warning_section_warns(self):
        for name, bad in (('headphone_drive', {**DRIVE, 'amp_output_impedance_ohm': 5}),
                          ('hearing_dose', {**DOSE, 'session_minutes': 241}), ('nearfield_workbench', DESK)):
            with self.subTest(name=name):
                report = audit(**{name: bad})
                self.assertEqual((report['verdict'], status(report, name), report['ok']), ('warn', 'warn', True))

    def test_advice_for_failures_comes_first(self):
        report = audit(headphone_drive={**DRIVE, 'amp_output_impedance_ohm': 5},
                       hearing_dose={**DOSE, 'listening_level_dba': 100, 'session_minutes': 1})
        self.assertIn('Turn the level down', report['recommendations'][0])

    def test_advice_without_an_issue_is_kept(self):
        self.assertTrue(any('Tilt' in text for text in audit()['recommendations']))

    def assert_fails_closed(self, spec):
        try:
            report = hm.audit_headphone_monitor_plan(spec)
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
        for name in SECTIONS:
            for field in PLAN[name]:
                for junk in (NAN, INF, -INF, True, {}, [], object(), 10 ** 400, 'text', -1, None):
                    with self.subTest(field=field, junk=repr(junk)[:40]):
                        self.assert_fails_closed({**PLAN, name: {**PLAN[name], field: junk}})

    def test_cyclic_deep_and_oversized(self):
        cycle, ring, deep = {}, [], []
        cycle['headphone_drive'] = cycle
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
        self.assert_fails_closed({**PLAN, 'hearing_dose': Hostile(DOSE)})

    def test_an_unexpected_error_fails_closed(self):
        with mock.patch.dict(hm._SECTIONS, {'hearing_dose': mock.Mock(side_effect=RuntimeError('secret'))}):
            report = audit()
        self.assertEqual((report['verdict'], status(report, 'hearing_dose')), ('fail', 'fail'))
        self.assertIn('RuntimeError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))

    def test_an_unexpected_error_outside_of_a_section(self):
        with mock.patch.object(hm, '_audit_top', side_effect=RecursionError('secret')):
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

    def test_the_limits_are_constants(self):
        self.assertEqual((hm.DRIVE_LIMITS, hm.DOSE_LIMITS, hm.WORKBENCH_LIMITS),
                         (DRIVE_LIMITS, DOSE_LIMITS, WORKBENCH_LIMITS))

    def test_the_docstring_has_the_limits(self):
        text = ' '.join(hm.__doc__.split())
        for limits in (DRIVE_LIMITS, DOSE_LIMITS, WORKBENCH_LIMITS):
            for name, (low, high) in limits.items():
                with self.subTest(name=name):
                    self.assertRegex(text, rf'``{name}`` {re.escape(str(low))} to {re.escape(str(high))}[,.]')


class DocumentationTests(Case):
    def page(self):
        if not PAGE.exists():
            raise unittest.SkipTest('docs/headphone-monitor-advisor.md is not written yet')
        return PAGE.read_text(encoding='utf-8')

    def test_every_public_function_with_its_signature(self):
        text = self.page()
        for name in sorted(PUBLIC - {'HeadphoneMonitorAdvisorError'}):
            with self.subTest(name=name):
                self.assertIn(f'`{name}{inspect.signature(getattr(hm, name))}`', text)

    def test_the_read_only_statement(self):
        text = self.page()
        for part in ('"applied": false', '"live_sound_changed": false'):
            self.assertIn(part, text)

    def test_every_input_is_described(self):
        text = self.page()
        names = {*SECTIONS, *hm._DRIVE_FIELDS, *hm._DOSE_FIELDS, *hm._WORKBENCH_FIELDS, *hm.SENSITIVITY_UNITS,
                 *hm.DRIVER_TYPES, *ISOLATION}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', text)

    def test_the_limits(self):
        text = self.page()
        for limits in (DRIVE_LIMITS, DOSE_LIMITS, WORKBENCH_LIMITS):
            for name, (low, high) in limits.items():
                with self.subTest(name=name):
                    rows = [row for row in text.splitlines() if row.startswith('| ') and f'`{name}`' in row]
                    self.assertTrue(any(f'{low} to {high}' in row for row in rows))

    def test_links_point_to_existing_targets(self):
        for target in re.findall(r'\]\(([^)#]+)[^)]*\)', self.page()):
            if '://' not in target:
                with self.subTest(target=target):
                    self.assertTrue((PAGE.parent / target).is_file())

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'headphone_monitor_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
