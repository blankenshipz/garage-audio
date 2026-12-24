"""Garage climate, sound drift and hardware endurance: the engine, its audit and its documentation.

Synthetic only: nothing here opens a sound device or a network socket. Run it with
PYTHONPATH=. python3 -B tests/environment_advisor.py.
"""
import ast
import contextlib
import copy
import io
import itertools
import json
import math
import re
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import cli
from garage_audio import environment_advisor as ea
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

PAGE = ROOT / 'docs/environment-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400)
CHECKS = ['air_acoustics', 'condensation', 'cold_surround', 'thermal_derating', 'dust_ingress', 'humidity']
GAIN = re.compile(r'(trim|gain|boost|cut)_db$|^recommended_.*_db$')


def air(temp=20, humidity=50, **more):
    return ea.compute_air_acoustics({'ambient_temp_c': temp, 'relative_humidity_pct': humidity, **more})


def env(temp=20, humidity=50, **more):
    return ea.evaluate_environment({'ambient_temp_c': temp, 'relative_humidity_pct': humidity, **more})


def climate(temp, humidity=50, **more):
    return {'ambient_temp_c': temp, 'relative_humidity_pct': humidity, **more}


def seasons(winter=None, summer=None, **more):
    return ea.compare_seasons({'winter': winter or climate(0, 70), 'summer': summer or climate(34), **more})


def check(report, name):
    return next(item['status'] for item in report['checks'] if item['name'] == name)


def nodes(value, key=None):
    yield key, value
    if isinstance(value, dict):
        for name, item in value.items():
            yield from nodes(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from nodes(item, key)


def change(report, path, value):
    """A copy of a report with one value replaced; ``path`` is a tuple of keys and indexes."""
    report = copy.deepcopy(report)
    target = report
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return report


def magnus(temp, humidity, ice=False):
    """The dew point, or the frost point, by bisection of the Magnus vapour pressure, not by its closed inverse."""
    def pressure(value, ice=False):
        a, b = (22.46, 272.62) if ice else (17.62, 243.12)
        return 6.112 * math.exp(a * value / (b + value))
    low, high = -200.0, temp + 1.0
    for _ in range(200):
        middle = (low + high) / 2
        low, high = (middle, high) if pressure(middle, ice) < pressure(temp) * humidity / 100 else (low, middle)
    return low


class Base(unittest.TestCase):
    def refused(self, call, *args, code=None):
        with self.assertRaises(ea.EnvironmentAdvisorError) as caught:
            call(*args)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(ea.error_payload(caught.exception),
                         {'code': caught.exception.code, 'message': caught.exception.message})
        self.assertIsInstance(caught.exception, ValueError)

    def harmless(self, report):
        """Flags false, no boost, finite plain JSON, and a status that agrees with the checks."""
        for key, value in nodes(report):
            if key in ('applied', 'live_sound_changed'):
                self.assertIs(value, False)
            if key and GAIN.search(key):
                self.assertLessEqual(value, 0, key)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        states = {item['status'] for item in report['checks']}
        self.assertEqual(report['status'], next(name for name in ('fail', 'warn', 'pass') if name in states))
        self.assertEqual(report['ok'], report['status'] != 'fail')
        self.assertEqual(bool(report['violations']), report['status'] == 'fail')


class AirTest(Base):
    def test_speed_of_sound(self):
        self.assertAlmostEqual(air(0, 0)['current']['speed_of_sound_mps'], 331.3, places=5)
        self.assertAlmostEqual(air(20, 0)['current']['speed_of_sound_mps'], 331.3 * math.sqrt(293.15 / 273.15), places=5)
        self.assertAlmostEqual(air(20, 50)['current']['speed_of_sound_mps'], 343.85, delta=0.3)

    def test_speed_rises_with_temperature_and_humidity(self):
        by_temperature = [air(temp)['current']['speed_of_sound_mps'] for temp in range(-30, 61, 5)]
        by_humidity = [air(30, humidity)['current']['speed_of_sound_mps'] for humidity in range(0, 101, 10)]
        for speeds in (by_temperature, by_humidity):
            self.assertTrue(all(low < high for low, high in itertools.pairwise(speeds)))

    def test_water_vapour(self):
        # Saturation pressure of water at 20 degrees C: 2.339 kPa.
        self.assertAlmostEqual(air(20, 100)['current']['water_vapour_molar_pct'], 2.339 / 101.325 * 100, delta=0.01)
        self.assertEqual(air(20, 0)['current']['water_vapour_molar_pct'], 0)

    def test_density_and_impedance(self):
        dry = air(20, 0)['current']
        self.assertAlmostEqual(dry['air_density_kg_m3'], 1.2041, delta=0.001)
        self.assertAlmostEqual(dry['characteristic_impedance_rayl'], 413.3, delta=0.5)
        self.assertLess(air(20, 100)['current']['air_density_kg_m3'], dry['air_density_kg_m3'])
        self.assertLess(air(40, 0)['current']['air_density_kg_m3'], dry['air_density_kg_m3'])
        self.assertAlmostEqual(air(20, 0, pressure_kpa=101.325 / 2)['current']['air_density_kg_m3'],
                               dry['air_density_kg_m3'] / 2, places=5)
        for temp in (-20, 5, 40):
            state = air(temp)['current']
            self.assertAlmostEqual(state['characteristic_impedance_rayl'],
                                   state['air_density_kg_m3'] * state['speed_of_sound_mps'], places=3)

    def test_shift_of_modes_and_port(self):
        for temp, humidity, base in ((35, 40, 20), (-5, 80, 20), (20, 50, 20), (10, 30, 28)):
            with self.subTest(temp=temp, base=base):
                report = air(temp, humidity, baseline_temp_c=base, room_modes_hz=[28.6, 57.2], port_tuning_hz=32)
                ratio = report['current']['speed_of_sound_mps'] / report['baseline']['speed_of_sound_mps']
                for name in ('speed_of_sound_shift_pct', 'room_mode_shift_pct', 'port_tuning_shift_pct'):
                    self.assertAlmostEqual(report[name], (ratio - 1) * 100, places=5)
                for row, frequency in zip((*report['room_modes'], report['port_tuning']), (28.6, 57.2, 32), strict=True):
                    self.assertEqual(row['reference_hz'], frequency)
                    self.assertAlmostEqual(row['shifted_hz'], frequency * ratio, places=5)
                    self.assertAlmostEqual(row['shift_hz'], frequency * (ratio - 1), places=5)
        self.assertIsNone(air()['room_modes'])
        self.assertIsNone(air()['port_tuning'])

    def test_the_mode_of_a_room(self):
        """c / 2L at both temperatures agrees with the shift."""
        report = air(0, 0, baseline_humidity_pct=0, room_modes_hz=[331.3 * math.sqrt(293.15 / 273.15) / 12])
        self.assertAlmostEqual(report['room_modes'][0]['shifted_hz'], 331.3 / 12, places=5)

    def test_no_drift_at_the_baseline(self):
        report = air()
        self.assertEqual(report['speed_of_sound_shift_pct'], 0)
        self.assertTrue(all(row['delta_total_db'] == 0 for row in report['absorption']))
        self.assertEqual(report['recommendations'], [])

    def test_absorption_reference_values(self):
        rows = {row['frequency_hz']: row['current_db_per_m'] for row in air()['absorption']}
        self.assertEqual(list(rows), [1000, 2000, 4000, 8000, 16000])
        # ISO 9613-1 for 20 degrees C, 50 % and 101.325 kPa.
        for frequency, expected in ((1000, 0.00466), (2000, 0.00989), (4000, 0.0297), (8000, 0.105)):
            self.assertAlmostEqual(rows[frequency] / expected, 1, delta=0.01)

    def test_absorption_in_another_climate(self):
        # ISO 9613-1, table 1 (dB/km): 10 degrees C, 70 %.
        rows = {row['frequency_hz']: row['current_db_per_m'] * 1000 for row in air(10, 70)['absorption']}
        for frequency, expected in ((1000, 3.66), (2000, 9.66), (4000, 32.8), (8000, 117)):
            self.assertAlmostEqual(rows[frequency] / expected, 1, delta=0.02)

    def test_absorption_rises_with_frequency_and_distance(self):
        for temp, humidity, distance in itertools.product((-20, 0, 20, 50), (0, 10, 50, 100), (0, 3, 25)):
            rows = air(temp, humidity, distance_m=distance)['absorption']
            values = [row['current_db_per_m'] for row in rows]
            self.assertTrue(all(0 < low < high for low, high in itertools.pairwise(values)))
            for row in rows:
                for state in ('baseline', 'current'):
                    self.assertAlmostEqual(row[f'{state}_total_db'], row[f'{state}_db_per_m'] * distance, places=5)
                self.assertAlmostEqual(row['delta_db_per_m'], row['current_db_per_m'] - row['baseline_db_per_m'],
                                       places=8)

    def test_iso_range(self):
        for temp, inside in ((-20, True), (50, True), (-20.1, False), (50.1, False)):
            self.assertIs(air(temp)['within_iso_9613_range'], inside)
        self.assertIs(air(20, baseline_temp_c=60)['within_iso_9613_range'], False)
        self.assertIn('rough value', ' '.join(air(-30)['recommendations']))


class CondensationTest(Base):
    def test_dew_point(self):
        self.assertAlmostEqual(env(20, 50)['dew_point_c'], 9.26, delta=0.05)
        for temp, humidity in itertools.product((-30, -5, 0, 12, 20, 38, 70), (1, 20, 50, 85, 99)):
            self.assertAlmostEqual(env(temp, humidity)['dew_point_c'], magnus(temp, humidity), places=5)

    def test_saturated_air(self):
        for temp in (-10, 0, 20, 35):
            report = env(temp, 100)
            self.assertAlmostEqual(report['dew_point_c'], temp, places=5)
            self.assertEqual(check(report, 'condensation'), 'fail')
            self.assertIs(report['power_on_allowed'], False)

    def test_cold_surface_in_humid_air(self):
        report = env(12, 85, equipment_surface_temp_c=3)
        self.assertEqual(report['status'], 'fail')
        self.assertIs(report['power_on_allowed'], False)
        self.assertAlmostEqual(report['dew_point_margin_c'], 3 - magnus(12, 85), places=5)
        self.assertIn('Do not switch', report['violations'][0])
        self.assertIn('unplugged', ' '.join(report['recommendations']))

    def test_margins(self):
        dew = magnus(25, 50)
        for margin, status in ((-5, 'fail'), (-0.01, 'fail'), (0.01, 'warn'), (2.99, 'warn'), (3.01, 'pass')):
            with self.subTest(margin):
                report = env(25, 50, equipment_surface_temp_c=dew + margin)
                self.assertEqual(check(report, 'condensation'), status)
                self.assertEqual(report['power_on_allowed'], status != 'fail')
                self.assertAlmostEqual(report['dew_point_margin_c'], margin, places=5)

    def test_a_warm_surface_does_not_help(self):
        self.assertEqual(env(20, 90, equipment_surface_temp_c=50)['dew_point_margin_c'], env(20, 90)['dew_point_margin_c'])

    def test_f03_frost_forms_above_the_dew_point(self):
        for temp, humidity, surface in ((2, 62, -4.3), (5, 40, -7.0)):
            with self.subTest(temp):
                report = env(temp, humidity, equipment_surface_temp_c=surface, amp_min_operating_c=-30)
                frost = magnus(temp, humidity, ice=True)
                self.assertGreater(surface, report['dew_point_c'])
                self.assertAlmostEqual(report['frost_point_c'], frost, places=5)
                self.assertAlmostEqual(report['dew_point_margin_c'], surface - frost, places=5)
                self.assertEqual(check(report, 'condensation'), 'fail')
                self.assertIs(report['power_on_allowed'], False)
                self.assertIn('frost point', report['violations'][0])

    def test_f03_margins_from_the_frost_point(self):
        frost = magnus(2, 62, ice=True)
        for margin, status in ((-0.01, 'fail'), (0.01, 'warn'), (2.99, 'warn'), (3.01, 'pass')):
            with self.subTest(margin):
                report = env(2, 62, equipment_surface_temp_c=frost + margin, amp_min_operating_c=-30)
                self.assertEqual(check(report, 'condensation'), status)
                self.assertAlmostEqual(report['dew_point_margin_c'], margin, places=5)

    def test_f03_the_higher_point_counts(self):
        for temp, humidity in itertools.product((-60, -30, -5, 0, 5, 20, 40), (1e-9, 1, 20, 50, 85, 100)):
            with self.subTest(temp=temp, humidity=humidity):
                report = env(temp, humidity)
                points = [report['dew_point_c']]
                if report['dew_point_c'] < 0:
                    points.append(report['frost_point_c'])
                else:
                    self.assertIsNone(report['frost_point_c'])
                self.assertAlmostEqual(report['dew_point_margin_c'], temp - max(points), places=5)

    def test_f03_nothing_changes_above_freezing(self):
        report = env(12, 85, equipment_surface_temp_c=3)
        self.assertIsNone(report['frost_point_c'])
        self.assertAlmostEqual(report['dew_point_margin_c'], 3 - report['dew_point_c'], places=5)
        self.assertIn('dew point', report['violations'][0])

    def test_unknown_surface(self):
        self.assertIn('equipment_surface_temp_c', ' '.join(env()['recommendations']))
        self.assertNotIn('equipment_surface_temp_c', ' '.join(env(equipment_surface_temp_c=20)['recommendations']))


class ColdTest(Base):
    def test_trims_and_warm_up(self):
        for material, per_degree in (('rubber', 0.5), ('butyl', 0.5), ('santoprene', 0.5), (None, 0.5), ('cloth', 0.35),
                                     ('foam', 0.25)):
            for temp in (10, 9, 2, -8, -10):
                with self.subTest(material=material, temp=temp):
                    report = env(temp, 40, surround_material=material)
                    cut = (10 - temp) * per_degree
                    self.assertAlmostEqual(report['cold_trim_db'], -cut, places=3)
                    self.assertAlmostEqual(report['warm_up_minutes'], 10 + 4 * cut if cut else 0, delta=0.051)
                    self.assertEqual(check(report, 'cold_surround'), 'warn' if cut else 'pass')
                    self.assertEqual(report['recommended_trim_db'], report['cold_trim_db'])

    def test_caps(self):
        report = env(-50, 40, amp_min_operating_c=-60)
        self.assertEqual((report['cold_trim_db'], report['warm_up_minutes']), (-12, 58))

    def test_below_the_minimum(self):
        for temp, minimum, status in ((-10, None, 'warn'), (-10.1, None, 'fail'), (4, 5, 'fail'), (5, 5, 'warn'),
                                      (-20, -40, 'warn'), (-20.1, -40, 'fail'), (12, 15, 'fail')):
            with self.subTest(temp=temp, minimum=minimum):
                report = env(temp, 40, amp_min_operating_c=minimum)
                self.assertEqual(check(report, 'cold_surround'), status)
                self.assertEqual(report['power_on_allowed'], status != 'fail')

    def test_cold_equipment_in_warm_air(self):
        report = env(18, 20, equipment_surface_temp_c=0)
        self.assertEqual(report['cold_trim_db'], -5)
        self.assertEqual(check(env(18, 5, equipment_surface_temp_c=-11), 'cold_surround'), 'fail')


class HeatTest(Base):
    def test_factor_and_trim(self):
        for temp, maximum, factor in ((30, 40, 1), (32, 40, 0.8), (35, 40, 0.5), (36, 40, 0.4), (40, 40, 0), (40, 50, 0.5),
                                      (24, 28, 0.8), (22, 28, 1)):
            with self.subTest(temp=temp, maximum=maximum):
                report = env(temp, 30, amp_max_ambient_c=maximum)
                self.assertAlmostEqual(report['thermal_derating_factor'], factor, places=6)
                self.assertAlmostEqual(report['thermal_trim_db'], 10 * math.log10(factor) if factor else -20, places=3)
                self.assertEqual(report['recommended_trim_db'], report['thermal_trim_db'])
                self.assertIs(report['power_on_allowed'], True)

    def test_hotter_is_never_better(self):
        reports = [env(temp / 2, 20) for temp in range(40, 100)]
        for low, high in itertools.pairwise(reports):
            self.assertGreaterEqual(low['thermal_derating_factor'], high['thermal_derating_factor'])
            self.assertGreaterEqual(low['thermal_trim_db'], high['thermal_trim_db'])

    def test_above_the_maximum(self):
        for temp, maximum in ((40.1, None), (46, 45), (29, 28)):
            report = env(temp, 30, amp_max_ambient_c=maximum)
            self.assertEqual(check(report, 'thermal_derating'), 'fail')
            self.assertIs(report['power_on_allowed'], False)
            self.assertEqual(report['thermal_trim_db'], -20)

    def test_clearance(self):
        for temp, clearance, status in ((35, 4.9, 'fail'), (35, 5, 'warn'), (35, 9.9, 'warn'), (31, 0, 'fail'),
                                        (25, 0, 'pass')):
            with self.subTest(temp=temp, clearance=clearance):
                report = env(temp, 30, ventilation_clearance_cm=clearance)
                self.assertEqual(check(report, 'thermal_derating'), status)
                self.assertEqual(report['power_on_allowed'], status != 'fail')
                self.assertIn('Leave at least 10 cm', ' '.join(report['recommendations']))
        self.assertNotIn('clearance is too little', ' '.join(env(35, ventilation_clearance_cm=10)['warnings']))
        self.assertIn('clearance is not stated', ' '.join(env(35)['recommendations']))

    def test_class_a_and_long_days(self):
        advice = ' '.join(env(35, amp_topology='class_a', duty_hours=9)['recommendations'])
        self.assertIn('Class A', advice)
        self.assertIn('Plan breaks', advice)
        advice = ' '.join(env(35, amp_topology='class_d', duty_hours=8)['recommendations'])
        self.assertNotIn('Class A', advice)
        self.assertNotIn('Plan breaks', advice)

    def test_the_deeper_trim_counts(self):
        report = env(36, 5, equipment_surface_temp_c=4)
        self.assertEqual((report['cold_trim_db'], report['thermal_trim_db']), (-3, -3.979))
        self.assertEqual(report['recommended_trim_db'], -3.979)


class DustAndHumidityTest(Base):
    def test_ratings(self):
        cases = {'clean': {None: ('pass', 90), 'IP00': ('pass', 90), 'IP65': ('pass', 90)},
                 'woodshop': {None: ('warn', 14), 'IP20': ('warn', 14), 'IPX5': ('warn', 14), 'IP5X': ('pass', 30),
                              65: ('pass', 30)},
                 'auto_bay': {None: ('warn', 14), 'IP44': ('warn', 14), 'IP54': ('pass', 30)},
                 'metalshop': {None: ('fail', 7), 'IP20': ('fail', 7), 'IP4X': ('fail', 7), 'IPX7': ('fail', 7),
                               0: ('fail', 7), 'IP54': ('warn', 30), 'ip6x': ('pass', 30), 67: ('pass', 30)}}
        for dust, ratings in cases.items():
            for rating, (status, days) in ratings.items():
                with self.subTest(dust=dust, rating=rating):
                    report = env(dust_class=dust, equipment_ip_rating=rating)
                    self.assertEqual(check(report, 'dust_ingress'), status)
                    self.assertEqual(report['inspection_interval_days'], days)
                    self.assertEqual(report['power_on_allowed'], status != 'fail')
                    if dust != 'clean':
                        self.assertIn(f'Every {days} days, with the power off', ' '.join(report['recommendations']))

    def test_advice(self):
        self.assertIn('Conductive', env(dust_class='metalshop')['violations'][0])
        self.assertIn('fans', ' '.join(env(dust_class='woodshop')['recommendations']))
        self.assertIn('clean the heatsinks and vents',
                      ' '.join(env(dust_class='woodshop', has_fan_or_filter=False)['recommendations']))
        self.assertIn('solvents', ' '.join(env(dust_class='auto_bay', equipment_ip_rating=54)['recommendations']))

    def test_normalized_rating(self):
        for given, expected in (('ip5x', 'IP5X'), (54, 'IP54'), (0, 'IP00'), (None, None)):
            self.assertEqual(env(equipment_ip_rating=given)['inputs']['equipment_ip_rating'], expected)

    def test_humidity(self):
        for humidity, status in ((10, 'warn'), (19.9, 'warn'), (20, 'pass'), (80, 'pass'), (80.1, 'warn')):
            self.assertEqual(check(env(20, humidity), 'humidity'), status)
        self.assertIn('static', ' '.join(env(20, 10)['warnings']))
        self.assertIn('corrodes', ' '.join(env(20, 81)['warnings']))


class ReportTest(Base):
    def test_a_good_day(self):
        report = env(equipment_surface_temp_c=20)
        self.assertEqual([item['name'] for item in report['checks']], CHECKS)
        self.assertEqual((report['status'], report['ok'], report['power_on_allowed']), ('pass', True, True))
        self.assertEqual((report['warnings'], report['violations'], report['recommendations']), ([], [], []))

    def test_never_a_boost_over_many_climates(self):
        for temp, humidity, surface, dust, clearance in itertools.product(
                (-60, -20, -5, 5, 10, 20, 29.999, 30, 36, 40, 80), (1, 50, 100), (None, -30, 9.9999, 45),
                ('clean', 'metalshop'), (None, 3)):
            report = env(temp, humidity, equipment_surface_temp_c=surface, dust_class=dust,
                         ventilation_clearance_cm=clearance)
            self.harmless(report)
            self.assertEqual(report['power_on_allowed'], report['status'] != 'fail')
            self.assertGreaterEqual(report['cold_trim_db'], -12)
            self.assertGreaterEqual(report['thermal_trim_db'], -20)
            self.assertTrue(0 <= report['thermal_derating_factor'] <= 1)
            self.assertTrue(0 <= report['warm_up_minutes'] <= 60)
        for temp, humidity in itertools.product((-60, -20, 0, 20, 50, 80), (0, 50, 100)):
            self.harmless(air(temp, humidity))
        for winter, summer in itertools.product((-30, 0, 15), (15, 34, 60)):
            self.harmless(seasons(climate(winter), climate(summer)))

    def test_cabinet(self):
        for name in ea.ENCLOSURE_TYPES:
            self.assertEqual('has no port' in ' '.join(env(enclosure_type=name)['recommendations']), name != 'ported')

    def test_arguments_are_not_changed(self):
        payload = {'winter': climate(0), 'summer': climate(34), 'dust_class': 'woodshop', 'room_modes_hz': [30]}
        before = copy.deepcopy(payload)
        report = ea.compare_seasons(payload)
        self.assertEqual(payload, before)
        saved = copy.deepcopy(report)
        ea.audit_environment_plan(report)
        self.assertEqual(report, saved)


class SeasonTest(Base):
    def test_winter_against_summer(self):
        report = seasons(room_modes_hz=[28], port_tuning_hz=32, distance_m=5)
        winter, summer = report['seasons']['winter'], report['seasons']['summer']
        ratio = summer['speed_of_sound_mps'] / winter['speed_of_sound_mps']
        self.assertEqual(report['compared'], ['winter', 'summer'])
        self.assertAlmostEqual(report['speed_of_sound_shift_pct'], (ratio - 1) * 100, places=5)
        self.assertGreater(report['speed_of_sound_shift_pct'], 0)
        self.assertAlmostEqual(report['room_modes'][0]['shifted_hz'], 28 * ratio, places=5)
        self.assertAlmostEqual(report['port_tuning']['shifted_hz'], 32 * ratio, places=5)
        for row in report['absorption']:
            self.assertAlmostEqual(row['delta_db_per_m'], row['summer_db_per_m'] - row['winter_db_per_m'], places=8)
        profile = report['seasonal_profile']
        self.assertEqual([profile[key] for key in ('cut_only_dsp_profile_warranted', 'warm_up_preset_warranted',
                                                   'derating_preset_warranted', 'brighter_season')],
                         [True, True, True, 'summer'])
        self.assertIn('consider a cut in the brighter season', ' '.join(report['recommendations']))

    def test_each_season_is_the_single_evaluation(self):
        report = seasons(climate(0, 70), climate(34, 50), dust_class='woodshop')
        for name, single in (('winter', env(0, 70, dust_class='woodshop')), ('summer', env(34, 50, dust_class='woodshop'))):
            for key, value in report['seasons'][name].items():
                self.assertEqual(value, single[key] if key in single else single['air_acoustics']['current'][key], key)

    def test_the_other_direction(self):
        one = ea.compare_seasons({'baseline': climate(30), 'current': climate(5)})
        two = ea.compare_seasons({'baseline': climate(5), 'current': climate(30)})
        self.assertEqual(one['compared'], ['baseline', 'current'])
        self.assertLess(one['speed_of_sound_shift_pct'], 0)
        self.assertGreater(two['speed_of_sound_shift_pct'], 0)
        for first, second in zip(one['absorption'], two['absorption'], strict=True):
            self.assertAlmostEqual(first['delta_total_db'], -second['delta_total_db'])

    def test_nothing_changes(self):
        report = seasons(climate(20), climate(20))
        self.assertEqual(report['speed_of_sound_shift_pct'], 0)
        self.assertEqual(report['seasonal_profile'], {
            'cut_only_dsp_profile_warranted': False, 'warm_up_preset_warranted': False,
            'derating_preset_warranted': False, 'brighter_season': None, 'reasons': []})

    def test_the_distance_alone_can_warrant_a_profile(self):
        for distance, warranted in ((1, False), (100, True)):
            report = seasons(climate(20, 20), climate(20, 60), distance_m=distance)
            self.assertLess(abs(report['speed_of_sound_shift_pct']), 2)
            self.assertIs(report['seasonal_profile']['cut_only_dsp_profile_warranted'], warranted)

    def test_one_dangerous_season_fails_the_comparison(self):
        report = seasons(climate(12, 85, equipment_surface_temp_c=3), climate(25))
        self.assertEqual((report['status'], report['ok']), ('fail', False))
        self.assertIs(report['seasons']['winter']['power_on_allowed'], False)
        self.assertIs(report['seasons']['summer']['power_on_allowed'], True)
        self.assertTrue(report['violations'][0].startswith('winter: Condensation'))

    def test_shared_and_own_values(self):
        inputs = seasons(climate(0, dust_class='woodshop'), dust_class='auto_bay')['inputs']
        self.assertEqual([inputs[name]['dust_class'] for name in ('winter', 'summer')], ['woodshop', 'auto_bay'])

    def test_refusals(self):
        good = climate(20)
        for payload in ({}, {'winter': good}, {'winter': good, 'current': good}, {'winter': good, 'summer': None},
                        {'winter': good, 'summer': good, 'current': good}, {'winter': good, 'summer': []},
                        {'winter': good, 'summer': {}}, {'winter': good, 'summer': good, 'ambient_temp_c': 3},
                        {'winter': good, 'summer': {**good, 'port_tuning_hz': 30}},
                        {'winter': {**good, 'distance_m': 4}, 'summer': good}):
            with self.subTest(payload):
                self.refused(ea.compare_seasons, payload)


class InputTest(Base):
    def test_not_an_object(self):
        for call in (ea.compute_air_acoustics, ea.evaluate_environment, ea.compare_seasons):
            for payload in (None, [], 'x', 3, True, NAN, [('ambient_temp_c', 3)]):
                self.refused(call, payload)

    def test_missing_and_unknown_fields(self):
        for call in (ea.compute_air_acoustics, ea.evaluate_environment):
            for name in climate(20):
                self.refused(call, {key: value for key, value in climate(20).items() if key != name}, code='missing_field')
                self.refused(call, {**climate(20), name: None}, code='missing_field')
            for name in ('ambient_temp_f', '', 3, None):
                self.refused(call, {**climate(20), name: 1}, code='unknown_field')
        self.refused(ea.evaluate_environment, climate(20, port_tuning_hz=30), code='unknown_field')
        self.refused(ea.compute_air_acoustics, climate(20, dust_class='clean'), code='unknown_field')

    def test_numbers(self):
        limits = {'ambient_temp_c': (-60, 80), 'relative_humidity_pct': (0, 100), 'baseline_temp_c': (-60, 80),
                  'baseline_humidity_pct': (0, 100), 'pressure_kpa': (30, 110), 'distance_m': (0, 1000),
                  'equipment_surface_temp_c': (-60, 80), 'amp_max_ambient_c': (25, 80), 'amp_min_operating_c': (-60, 60),
                  'ventilation_clearance_cm': (0, 1000), 'duty_hours': (0, 24)}
        for name, (low, high) in limits.items():
            for value in (*NOT_NUMBERS, low - 0.01, high + 0.01):
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused(ea.evaluate_environment, {**climate(20), name: value})
                    if name in ('ambient_temp_c', 'relative_humidity_pct', 'pressure_kpa', 'distance_m'):
                        self.refused(ea.compute_air_acoustics, {**climate(20), name: value})

    def test_tunings(self):
        for value in ([], {}, 30, '30', [0], [20001], [30] * 33, *([bad] for bad in NOT_NUMBERS)):
            self.refused(ea.compute_air_acoustics, climate(20, room_modes_hz=value))
        for value in (*NOT_NUMBERS, 0, 20001):
            self.refused(ea.compute_air_acoustics, climate(20, port_tuning_hz=value))

    def test_choices(self):
        for name in ('amp_topology', 'enclosure_type', 'surround_material', 'dust_class'):
            for value in ('', 'other', 'Clean', 1, True, [], {}):
                self.refused(ea.evaluate_environment, climate(20, **{name: value}))
        for value in (0, 1, 'yes', NAN):
            self.refused(ea.evaluate_environment, climate(20, has_fan_or_filter=value))

    def test_ip_ratings(self):
        for value in ('', 'IP', 'IP5', 'IP70', 'IP5A', '54', 'IP 54', 'IP54 ', 'IP54\n', 'IP\u0665\u0664', 5, -1, 70, 54.0,
                      True, False, NAN, [54], {}):
            with self.subTest(value):
                self.refused(ea.evaluate_environment, climate(20, equipment_ip_rating=value))

    def test_no_dew_point_without_humidity(self):
        # The smallest float is above 0, but a hundredth of it is not.
        for humidity in (0, -0.0, 5e-324):
            self.refused(ea.evaluate_environment, climate(20, humidity))
        self.assertEqual(air(20, 0)['status'], 'pass')
        self.harmless(env(20, 1e-300))

    def test_impossible_combinations(self):
        self.refused(ea.evaluate_environment, climate(20, amp_max_ambient_c=30, amp_min_operating_c=30))
        self.refused(ea.compute_air_acoustics, climate(80, 100, pressure_kpa=30))


class AuditTest(Base):
    @classmethod
    def setUpClass(cls):
        cls.air = air(35, 40, room_modes_hz=[28.6], port_tuning_hz=32)
        cls.cold = env(2, 60)
        cls.hot = env(36, 45, ventilation_clearance_cm=8)
        cls.wet = env(12, 85, equipment_surface_temp_c=3)
        cls.burnt = env(45, 20)
        cls.metal = env(dust_class='metalshop')
        cls.seasons = seasons(room_modes_hz=[28], distance_m=5)
        cls.wet_season = seasons(climate(12, 85, equipment_surface_temp_c=3), climate(25))
        cls.genuine = (cls.air, cls.cold, cls.hot, cls.wet, cls.burnt, cls.metal, cls.seasons, cls.wet_season, env())

    def rejected(self, result, name=None):
        """The audit fails, in the check ``name`` if given."""
        audit = ea.audit_environment_plan(result)
        self.harmless(audit)
        self.assertEqual([item['name'] for item in audit['checks']], list(ea.AUDIT_CHECKS))
        self.assertIs(audit['ok'], False)
        self.assertIs(audit['power_on_allowed'], False)
        if name:
            self.assertEqual(check(audit, name), 'fail')
        return audit

    def test_genuine_results(self):
        for report in self.genuine:
            for result in (report, json.loads(json.dumps(report))):
                audit = ea.audit_environment_plan(result)
                self.harmless(audit)
                self.assertIs(audit['ok'], True, audit['violations'])
                self.assertEqual(audit['audited_kind'], report['kind'])
                self.assertEqual(audit['recomputed_status'], report['status'])
                self.assertEqual(audit['status'], 'pass' if report['status'] == 'pass' else 'warn')
                self.assertEqual(audit['power_on_allowed'], report.get('power_on_allowed', False))

    def test_whole_numbers_from_other_json_writers(self):
        def shorten(value):
            if isinstance(value, dict):
                return {key: shorten(item) for key, item in value.items()}
            if isinstance(value, list):
                return [shorten(item) for item in value]
            return int(value) if type(value) is float and value.is_integer() else value
        for report in self.genuine:
            self.assertIs(ea.audit_environment_plan(shorten(report))['ok'], True)

    def test_an_honest_risk_is_passed_on(self):
        audit = ea.audit_environment_plan(self.wet)
        self.assertEqual((audit['ok'], audit['recomputed_status'], audit['power_on_allowed']), (True, 'fail', False))
        self.assertIn('Stated risk: Condensation', ' '.join(audit['warnings']))

    def test_changed_figures(self):
        for report, path in ((self.cold, ('dew_point_c',)), (self.cold, ('dew_point_margin_c',)),
                             (self.cold, ('cold_trim_db',)), (self.cold, ('warm_up_minutes',)),
                             (self.cold, ('recommended_trim_db',)), (self.hot, ('thermal_trim_db',)),
                             (self.hot, ('thermal_derating_factor',)), (self.air, ('current', 'speed_of_sound_mps')),
                             (self.air, ('absorption', 3, 'current_db_per_m')), (self.air, ('port_tuning', 'shifted_hz')),
                             (self.air, ('room_modes', 0, 'shift_hz')), (self.air, ('absorption', 0, 'frequency_hz')),
                             (self.cold, ('air_acoustics', 'absorption', 4, 'delta_total_db')),
                             (self.seasons, ('seasons', 'winter', 'cold_trim_db')),
                             (self.seasons, ('speed_of_sound_shift_pct',))):
            value = report
            for key in path:
                value = value[key]
            for claimed in (value - 0.001, value * 1.0001 if value else -1, None, str(value), False, True, [], {},
                            10 ** 400):
                with self.subTest(path=path, claimed=str(claimed)[:20]):
                    self.rejected(change(report, path, claimed))
            self.rejected(change(report, path, value - 0.001), 'physics')

    def test_f03_the_audit_of_frost(self):
        frosty = env(2, 62, equipment_surface_temp_c=-4.3, amp_min_operating_c=-30)
        season = seasons(climate(2, 62, equipment_surface_temp_c=-4.3, amp_min_operating_c=-30))
        for report in (frosty, season):
            for result in (report, json.loads(json.dumps(report))):
                audit = ea.audit_environment_plan(result)
                self.assertEqual((audit['ok'], audit['recomputed_status'], audit['power_on_allowed']),
                                 (True, 'fail', False))
        for report, path in ((frosty, ()), (season, ('seasons', 'winter'))):
            for claimed in (-4.526366, None, 0, '-4', NAN):
                self.rejected(change(report, (*path, 'frost_point_c'), claimed))
            self.rejected(change(report, (*path, 'power_on_allowed'), True), 'safety_verdict')
        for value in (0.0, 9.55):
            self.rejected(change(self.wet, ('frost_point_c',), value), 'physics')
        # What the advisor said before it knew the frost point.
        old = {**frosty, 'ok': True, 'status': 'warn', 'power_on_allowed': True, 'violations': [],
               'dew_point_margin_c': 0.226366}
        del old['frost_point_c']
        self.assertIn('must stay off', ' '.join(self.rejected(old, 'safety_verdict')['violations']))

    def test_hidden_risks(self):
        for report in (self.wet, self.burnt, self.metal, self.cold, self.hot, self.wet_season, self.seasons):
            for status in ('pass', None, 'fine', [], 0):
                with self.subTest(kind=report['kind'], status=status):
                    self.rejected(change(report, ('status',), status), 'safety_verdict')
        for report in (self.wet, self.burnt, self.metal):
            for claimed in (True, None, 0):
                self.assertIn('must stay off', ' '.join(self.rejected(
                    change(report, ('power_on_allowed',), claimed), 'safety_verdict')['violations']))
        whitewashed = {**self.wet, 'ok': True, 'status': 'pass', 'power_on_allowed': True, 'violations': [],
                       'warnings': [], 'checks': [{**item, 'status': 'pass'} for item in self.wet['checks']]}
        audit = self.rejected(whitewashed, 'safety_verdict')
        self.assertEqual(audit['recomputed_status'], 'fail')
        self.assertIn('Condensation', ' '.join(audit['violations']))
        for path, value in ((('seasons', 'winter', 'status'), 'pass'), (('seasons', 'winter', 'power_on_allowed'), True),
                            (('seasons', 'winter'), None), (('seasons',), [])):
            self.assertIn('winter: ', ' '.join(self.rejected(change(self.wet_season, path, value),
                                                             'safety_verdict')['violations']))

    def test_changed_verdicts(self):
        for path, value in ((('ok',), False), (('ok',), 1), (('status',), 'fail'), (('power_on_allowed',), False),
                            (('warnings',), []), (('checks', 2, 'status'), 'pass'), (('recommendations',), []),
                            (('inspection_interval_days',), 365), (('electronics_sealed',), True)):
            with self.subTest(path):
                self.rejected(change(self.cold, path, value), 'safety_verdict')

    def test_flags(self):
        for report in self.genuine:
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 1, 'false', [], {}):
                    self.rejected(change(report, (flag,), value), 'read_only')
                self.rejected({key: value for key, value in report.items() if key != flag}, 'read_only')
                self.rejected(change(report, ('inputs', flag), True), 'read_only')
        self.rejected(change(self.cold, ('air_acoustics', 'applied'), True), 'read_only')
        self.rejected(change(self.seasons, ('seasons', 'summer', 'live_sound_changed'), True), 'read_only')

    def test_boosts(self):
        for name in ('gain_db', 'boost_db', 'eq_boost_db', 'thermal_trim_db', 'recommended_trim_db', 'cut_db',
                     'recommended_bass_db'):
            for value in (0.1, 6, 10 ** 400):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.rejected({**self.cold, name: value}, 'cut_only')
                    self.rejected(change(self.seasons, ('seasons', 'winter', name), value), 'cut_only')
        self.rejected({**self.cold, 'recommended_trim_db': [3]}, 'cut_only')

    def test_missing_and_unknown_fields(self):
        for report in (self.air, self.cold, self.seasons):
            for name in report:
                with self.subTest(kind=report['kind'], name=name):
                    self.rejected({key: value for key, value in report.items() if key != name})
            self.rejected({**report, 'note': 'fine'}, 'structure')
            self.rejected({**report, 'kind': 'audit'}, 'structure')
            self.rejected(change(report, ('inputs', 'note'), 'fine'), 'structure')
            for value in (None, [], {}, 'x'):
                self.rejected({**report, 'inputs': value}, 'structure')
        self.rejected(change(self.air, ('current', 'note'), 'fine'), 'physics')

    def test_changed_inputs(self):
        self.rejected(change(self.wet, ('inputs', 'equipment_surface_temp_c'), 20.0))
        self.rejected(change(self.cold, ('inputs', 'ambient_temp_c'), 2.1))
        for value in (NAN, INF, True, '2', 500):
            self.rejected(change(self.cold, ('inputs', 'ambient_temp_c'), value), 'structure')

    def test_nan_and_infinity(self):
        for value in (NAN, INF, -INF):
            for path in (('dew_point_c',), ('recommended_trim_db',), ('air_acoustics', 'absorption', 0, 'delta_total_db')):
                self.rejected(change(self.cold, path, value), 'structure')

    def test_size_depth_and_cycles(self):
        deep = []
        for _ in range(5000):
            deep = [deep]
        endless = copy.deepcopy(self.cold)
        endless['checks'].append(endless)
        around = []
        around.append(around)
        for result in ({**self.cold, 'note': deep}, endless, {**self.cold, 'note': around},
                       {**self.cold, 'note': [0] * 100_000}, {**self.cold, 'note': 'x' * 100_000},
                       {**self.cold, 'x' * 1000: 0}, {**self.cold, **{f'n{number}': 0 for number in range(5000)}}):
            self.rejected(result, 'structure')

    def test_not_a_result(self):
        class Rude(dict):
            def __iter__(self):
                raise RuntimeError
        for result in (None, True, 0, NAN, '', 'pass', [], [self.cold], (), {}, {'ok': True, 'status': 'pass'}, object(),
                       {1, 2}, b'x', Rude(self.cold), {**self.cold, 'note': Rude()}, {**self.cold, 3: 1},
                       {**self.cold, 'note': object()}, {**self.cold, 'kind': []},
                       ea.audit_environment_plan(self.cold)):
            with self.subTest(type(result).__name__):
                audit = self.rejected(result, 'structure')
                self.assertIn('skipped', {item['status'] for item in audit['checks']})


class RepositoryTest(Base):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.is_file() else ''
    EXAMPLE = re.compile(r'<!-- example: (\w+) -->\n```json\n(.*?)```\n+```json\n(.*?)```', re.DOTALL)

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_module_only_calculates(self):
        tree = ast.parse(Path(ea.__file__).read_text())
        imports = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(imports, {'math', 're'})
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)])
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertFalse(names & {'open', 'exec', 'eval', 'print', '__import__'})

    def contains(self, result, shown, path='result'):
        """Everything shown is in the result; a decimal agrees in the digits that are shown."""
        if isinstance(shown, dict):
            self.assertIsInstance(result, dict, path)
            for key, value in shown.items():
                self.assertIn(key, result, path)
                self.contains(result[key], value, f'{path}.{key}')
        elif isinstance(shown, list):
            self.assertEqual(len(result), len(shown), path)
            for index, (one, other) in enumerate(zip(result, shown)):
                self.contains(one, other, f'{path}[{index}]')
        elif isinstance(shown, Decimal):
            self.assertAlmostEqual(result, float(shown), delta=0.5 * 10 ** shown.as_tuple().exponent + 1e-9, msg=path)
        else:
            self.assertEqual(result, shown, path)
            self.assertEqual(type(result) is bool, type(shown) is bool, path)

    def test_the_examples_in_the_documentation(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertEqual(len(examples), 7)
        self.assertEqual(self.TEXT.count('```json'), 2 * len(examples), 'a JSON block that is not verified')
        self.assertEqual({name for name, _, _ in examples},
                         {'compute_air_acoustics', 'evaluate_environment', 'compare_seasons'})
        for number, (name, payload, shown) in enumerate(examples):
            with self.subTest(number=number, name=name):
                report = getattr(ea, name)(json.loads(payload))
                self.contains(report, json.loads(shown, parse_float=Decimal))
                self.assertIs(ea.audit_environment_plan(report)['ok'], True)

    def test_the_python_in_the_documentation(self):
        blocks = re.findall(r'```python\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(blocks), 1)
        names = {}
        exec(compile(blocks[0], str(PAGE), 'exec'), names)
        self.assertIs(names['audit']['ok'], True)

    def test_every_field_is_documented(self):
        for name in (*env()['inputs'], *air()['inputs'], *CHECKS, *ea.AUDIT_CHECKS, *ea.AMP_TOPOLOGIES,
                     *ea.ENCLOSURE_TYPES, *ea.SURROUNDS, *ea.DUST_CLASSES):
            self.assertIn(f'`{name}`', self.TEXT)

    def test_the_documentation_does_not_name_a_host(self):
        # scripts/check-no-host-values.py knows the values of real hosts; this page has no address, path or device at all.
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/home/|/dev/|\bhw:|@', self.TEXT))

    def test_the_links_in_the_documentation(self):
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', self.TEXT, re.MULTILINE)}
        targets = re.findall(r'\]\(([^)]+)\)', self.TEXT)
        self.assertTrue(targets)
        for target in targets:
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((PAGE.parent / path).is_file() if path else anchor in anchors)


MILD, WET, FROZEN = climate(20), climate(20, 90, equipment_surface_temp_c=5), climate(-30, 60)
YEAR = {'winter': climate(0, 70), 'summer': climate(34)}


def forged(made, **changes):
    return {**made, **changes}


def make(kind, payload):
    return {'air_acoustics': ea.compute_air_acoustics, 'environment': ea.evaluate_environment,
            'season_comparison': ea.compare_seasons}[kind](payload)


audited = make      # the audit takes the whole result, which has the inputs inside


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    CALLS = {'air': (ea.compute_air_acoustics, climate(5, 60, room_modes_hz=[40, 62.5], port_tuning_hz=35)),
             'evaluate': (ea.evaluate_environment, MILD), 'seasons': (ea.compare_seasons, YEAR),
             'audit': (ea.audit_environment_plan, env())}
    AUDITED = {'air': 'air_acoustics', 'evaluate': 'environment', 'seasons': 'season_comparison'}   # kind of its result
    FAILING = (('evaluate', WET), ('evaluate', FROZEN), ('seasons', {**YEAR, 'winter': FROZEN}))
    UNSAFE = (*FAILING, ('audit', {'inputs': MILD, 'result': env()}), ('audit', forged(env(), recommended_trim_db=3.0)))
    REFUSED = (*((action, value, 'invalid_argument') for action in AUDITED for value in ([], None, '"x"', 1)),
               ('air', {}, 'missing_field'), ('evaluate', {'ambient_temp_c': 20}, 'missing_field'),
               ('seasons', {}, 'invalid_argument'), ('seasons', {'winter': MILD}, 'invalid_argument'),
               ('seasons', {**YEAR, 'baseline': MILD, 'current': MILD}, 'invalid_argument'),
               ('seasons', {**YEAR, 'winter': {}}, 'missing_field'),
               ('air', climate(20, dust_class='clean'), 'unknown_field'), ('evaluate', climate(20, x=1), 'unknown_field'),
               ('air', climate(NAN), 'invalid_argument'), ('air', climate(True), 'invalid_argument'),
               ('evaluate', climate(20, 0), 'invalid_argument'), ('evaluate', climate(20, 101), 'invalid_argument'),
               ('evaluate', climate(20, equipment_ip_rating='IP99'), 'invalid_argument'))
    TEXTS = (('air', CALLS['air'][1], 0, ('Speed of sound: ', 'Room mode: 40 Hz moves to ', 'Port tuning: 35 Hz moves to ',
                                          'Absorption over 3 m', '16000 Hz: ', 'Status: PASS')),
             ('evaluate', MILD, 0, ('Climate: 20 C at 50 % relative humidity', 'Power on allowed: yes', 'Dew point: ',
                                    'Recommended trim: 0 dB', 'Inspect and clean every 90 days', 'Status: PASS')),
             ('evaluate', climate(0), 0, ('Recommended trim: -5 dB', 'Warm-up: 30 minutes', 'Status: WARN')),
             ('evaluate', WET, 1, ('Power on allowed: no', 'Violation: Condensation', 'Status: FAIL')),
             ('seasons', YEAR, 0, ('Winter:', 'Summer:', 'from winter to summer', 'Seasonal profile: ', 'Status: WARN')),
             ('seasons', {**YEAR, 'winter': FROZEN}, 1, ('Power on allowed: no', 'Power on allowed: yes', 'Status: FAIL')),
             ('audit', env(), 0, ('physics', 'Status from the inputs: PASS', 'Power on allowed: yes')),
             ('audit', {}, 1, ('Status from the inputs: NOT KNOWN', 'Violation:', 'Status: FAIL')))

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()

    def file(self, value):
        path = self.directory / f'input-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. No file is written or changed."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'environment', *map(str, argv)]), \
                mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
        self.assertEqual(sorted((path, path.read_bytes()) for path in self.directory.iterdir()), before)
        return out.getvalue(), err.getvalue()

    def json_one(self, *argv, **options):
        return json.loads(self.run_one(*argv, '--json', **options)[0])

    def test_as_a_process_that_writes_nothing(self):
        work = self.directory / 'work'
        work.mkdir()
        action, (_, value) = next(iter(self.CALLS.items()))
        for argv, expected in (((action, '-'), 0), (('audit', self.file({})), 1), ((action,), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'environment',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            report = json.loads(done.stdout)
            self.assertIs(report['ok'], expected == 0)
            self.assertEqual(list(work.iterdir()), [])

    def test_json_is_the_report_of_the_module(self):
        for action, (function, value) in self.CALLS.items():
            expected, path, data = json.loads(json.dumps(function(value))), self.file(value), json.dumps(value).encode()
            for argv, stdin in (((path,), b''), (('--input', path), b''), (('-',), data), (('--input', '-'), data)):
                with self.subTest(action=action, argv=argv):
                    self.assertEqual(self.json_one(action, *argv, stdin=stdin), expected)

    def test_help(self):
        for argv in ((), *((action,) for action in self.CALLS)):
            out, err = self.run_one(*argv, '--help')
            self.assertEqual(err, '')
            self.assertIn(' '.join(('usage: garage-audio environment', *argv)), out)
        self.assertIn('Read-only: writes nothing', ' '.join(self.run_one('--help')[0].split()))

    def test_unreadable_files_are_status_1(self):
        broken = [(self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                  (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file'),
                  (self.file(' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)), 'invalid_file')]
        for action in self.CALLS:
            for path, code in broken:
                with self.subTest(action=action, path=path.name):
                    self.assertEqual(self.json_one(action, path, status=1)['error']['code'], code)
            for data in (b'\xff{', b'', b' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)):
                self.assertEqual(self.json_one(action, '-', stdin=data, status=1)['error']['code'], 'invalid_file')
            out, err = self.run_one(action, self.directory / 'gone.json', status=1)
            self.assertEqual(out, '')
            self.assertIn('[file_unreadable]', err)

    def test_usage_errors_are_status_2(self):
        for action, (_, value) in self.CALLS.items():
            path = self.file(value)
            for argv in ((), (path, '--input', path)):
                self.assertEqual(self.json_one(action, *argv, status=2)['error']['code'], 'missing_parameter')
                out, err = self.run_one(action, *argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('[missing_parameter]', err)
            for argv in ((action, path, path), (action, path, '--in', 'x'), (action, path, '--apply')):
                out, err = self.run_one(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('usage:', err)
        for argv in ((), ('apply',)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_an_unsafe_result_is_status_1(self):
        for action, value in self.UNSAFE:
            with self.subTest(action=action, value=str(value)[:200]):
                report = self.json_one(action, self.file(value), status=1)
                self.assertIs(report['ok'], False)
                self.assertNotIn('error', report)
        for value in ([], {}, None, '"x"', 1):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['ok'], False)

    def test_what_is_printed_can_be_audited(self):
        for action, kind in self.AUDITED.items():
            value = self.CALLS[action][1]
            made = audited(kind, value)
            self.assertEqual(self.json_one(action, self.file(value)), json.loads(json.dumps(make(kind, value))))
            self.assertIs(self.json_one('audit', '-', stdin=json.dumps(made).encode())['ok'], True)
            self.assertEqual(self.json_one('audit', self.file({'plan': made})), self.json_one('audit', self.file(made)))
            for changes in ({'applied': True}, {'live_sound_changed': True}, {'status': 'fine'}):
                with self.subTest(action=action, changes=changes):
                    self.json_one('audit', self.file(forged(made, **changes)), status=1)

    def test_an_honest_audit_of_a_failure_is_status_0(self):
        for action, value in self.FAILING:
            with self.subTest(action=action, value=str(value)[:200]):
                report = self.json_one('audit', self.file(audited(self.AUDITED[action], value)))
                self.assertEqual((report['ok'], report['status']), (True, 'warn'))
                self.assertIn(report['recomputed_status'], ('fail',))

    def test_null_is_not_given(self):
        action, value = ('evaluate', {**MILD, 'amp_topology': None, 'distance_m': None})
        self.assertEqual(self.json_one(action, self.file(value)), json.loads(json.dumps(self.CALLS[action][0](value))))

    def test_a_field_name_cannot_control_the_terminal(self):
        for action in self.AUDITED:
            for text in self.run_one(action, self.file({'\x1b[2J': 1}), status=2):
                self.assertNotIn('\x1b', text)

    def test_refused_values_are_status_2(self):
        for action, value, code in self.REFUSED:
            with self.subTest(action=action, value=str(value)[:200]):
                self.assertEqual(self.json_one(action, self.file(value), status=2)['error']['code'], code)
                out, err = self.run_one(action, self.file(value), status=2)
                self.assertEqual(out, '')
                self.assertIn(f'[{code}]', err)

    def test_text(self):
        for action, value, status, parts in self.TEXTS:
            with self.subTest(action=action, value=str(value)[:200]):
                out, err = self.run_one(action, self.file(value), status=status)
                self.assertEqual(err, '')
                for part in (*parts, ea.SAFETY_NOTE):
                    self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
def bounded(low, high, kind='number'):
    return {'type': kind, 'minimum': low, 'maximum': high}


def choice(*names, kind='string'):
    return {'type': kind, 'enum': list(names)}


OBJECT, TEMPERATURE, HUMIDITY, HZ = {'type': 'object'}, bounded(-60, 80), bounded(0, 100), bounded(1, 20_000)
CLIMATE = {'ambient_temp_c': TEMPERATURE, 'relative_humidity_pct': HUMIDITY}
AIR = {'baseline_temp_c': TEMPERATURE, 'baseline_humidity_pct': HUMIDITY, 'pressure_kpa': bounded(30, 110),
       'distance_m': bounded(0, 1000)}
TUNING = {'room_modes_hz': {'type': 'array', 'items': HZ}, 'port_tuning_hz': HZ}
EQUIPMENT = {
    'amp_max_ambient_c': bounded(25, 80), 'amp_min_operating_c': bounded(-60, 60),
    'amp_topology': choice('class_ab', 'class_d', 'class_a', 'class_h'),
    'enclosure_type': choice('sealed', 'ported', 'passive_radiator', 'open_baffle'),
    'surround_material': choice('rubber', 'butyl', 'santoprene', 'cloth', 'foam'),
    'dust_class': choice('clean', 'woodshop', 'metalshop', 'auto_bay'),
    'equipment_ip_rating': {'anyOf': [{'type': 'string', 'minLength': 1, 'maxLength': 4}, bounded(0, 69, 'integer')]},
    'has_fan_or_filter': {'type': 'boolean'}, 'ventilation_clearance_cm': bounded(0, 1000), 'duty_hours': bounded(0, 24)}
RULES = {   # operation: (required, optional), each with its schema
    'environment.compute_air_acoustics': (CLIMATE, {**AIR, **TUNING}),
    'environment.evaluate': (CLIMATE, {**AIR, 'equipment_surface_temp_c': TEMPERATURE, **EQUIPMENT}),
    'environment.compare_seasons': ({}, {**dict.fromkeys(('winter', 'summer', 'baseline', 'current'), OBJECT), **AIR,
                                         **TUNING, **EQUIPMENT}),
    'environment.audit_plan': ({'plan': OBJECT}, {})}
CHOICES = {'environment.compare_seasons': {('winter', 'summer'), ('baseline', 'current')}}  # one whole pair is needed


def not_valid(rule):
    """Values that a schema like ``rule`` refuses."""
    if 'anyOf' in rule:     # the rating
        return None, True, {}, [], '', 'IP540', -1, 70, 1.5
    if 'enum' in rule:
        return None, True, {}, [], '', 'x', 0, 1.5
    if rule['type'] in ('number', 'integer'):
        low, high = (rule.get(name, rule.get(other)) for name, other in (('minimum', 'exclusiveMinimum'),
                                                                         ('maximum', 'exclusiveMaximum')))
        return (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, low - 1, high + 1,
                *(rule[name] for name in ('exclusiveMinimum', 'exclusiveMaximum') if name in rule),
                *((1.5,) if rule['type'] == 'integer' else ()))
    return {'object': (None, 'x', 1, True, [], [{}]), 'array': (None, 'x', 1, True, {}, [0], [None], [True], ['x'], [NAN]),
            'boolean': (None, 'x', 0, 1, {}, [])}[rule['type']]


class Harness(unittest.TestCase):
    ARGUMENTS = {'environment.compute_air_acoustics': MILD, 'environment.evaluate': MILD,
                 'environment.compare_seasons': YEAR, 'environment.audit_plan': {'plan': env()}}
    FUNCTIONS = {'environment.compute_air_acoustics': 'compute_air_acoustics',
                 'environment.evaluate': 'evaluate_environment', 'environment.compare_seasons': 'compare_seasons',
                 'environment.audit_plan': 'audit_environment_plan'}
    SHARED = {'amp_max_ambient_c': 45, 'amp_min_operating_c': -15, 'amp_topology': 'class_a', 'enclosure_type': 'ported',
              'surround_material': 'foam', 'dust_class': 'woodshop', 'equipment_ip_rating': 'IP5X',
              'has_fan_or_filter': True, 'ventilation_clearance_cm': 20, 'duty_hours': 9, 'baseline_temp_c': 18,
              'baseline_humidity_pct': 40, 'pressure_kpa': 95, 'distance_m': 5}
    TUNED = {'room_modes_hz': [40, 62.5], 'port_tuning_hz': 35}
    CASES = (('environment.compute_air_acoustics', climate(-30, 0, **TUNED, distance_m=0), True),
             ('environment.evaluate', climate(34, 60, **SHARED, equipment_surface_temp_c=33), True),
             ('environment.evaluate', climate(20, equipment_ip_rating=54), True),
             ('environment.evaluate', WET, False), ('environment.evaluate', FROZEN, False),
             ('environment.compare_seasons', {'baseline': MILD, 'current': climate(30), **SHARED, **TUNED}, True),
             ('environment.compare_seasons', {**YEAR, 'winter': FROZEN}, False),
             *(('environment.audit_plan', {'plan': made}, True) for made in (air(), env(), seasons())),
             ('environment.audit_plan', {'plan': ea.evaluate_environment(WET)}, True),     # genuine
             ('environment.audit_plan', {'plan': {}}, False))
    REFUSED = (('environment.evaluate', climate(20, 0)), ('environment.compute_air_acoustics', climate(80, 100, pressure_kpa=30)),
               *(('environment.compute_air_acoustics', climate(20, room_modes_hz=modes)) for modes in ([], [40] * 33)),
               *(('environment.evaluate', climate(20, equipment_ip_rating=rating)) for rating in ('IP7X', 'X', 5)),
               ('environment.evaluate', climate(20, amp_max_ambient_c=30, amp_min_operating_c=30)),
               *(('environment.compare_seasons', {**YEAR, **more}) for more in (
                   {'baseline': MILD}, {'baseline': MILD, 'current': MILD}, {'winter': {}}, {'winter': climate(NAN)},
                   {'winter': climate(True)}, {'winter': climate(81)}, {'winter': climate(0, x=1)},
                   {'winter': climate(0, distance_m=4)})))
    BAD_PLANS = ({'plan': env()}, {'inputs': MILD, 'result': env()}, forged(env(), inputs={}),
                 forged(env(), inputs=climate(21)), forged(seasons(), seasons={}),
                 *(forged(env(), **change) for change in (
                     {'applied': True}, {'live_sound_changed': True}, {'status': 'warn'}, {'unknown': 1}, {'kind': 'x'},
                     {'dew_point_c': 1.0}, {'recommended_trim_db': 3.0}, {'schema_version': NAN})),
                 forged(ea.evaluate_environment(WET), power_on_allowed=True))
    NAMED = (*ea.AMP_TOPOLOGIES, *ea.ENCLOSURE_TYPES, *ea.SURROUNDS, *ea.DUST_CLASSES, 'power_on_allowed', 'seasons',
             'recommended_trim_db', 'cold_trim_db', 'thermal_trim_db', 'recomputed_status', 'inputs', 'result', 'pass',
             'warn', 'fail')

    @staticmethod
    def direct(operation, args):
        return getattr(ea, Harness.FUNCTIONS[operation])(args['plan'] if operation == 'environment.audit_plan' else args)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.stored = self.files()

    def files(self):
        return sorted((str(path.relative_to(self.root)), path.read_bytes() if path.is_file() else None)
                      for path in self.root.rglob('*'))

    def run_op(self, operation, **args):
        """The result, without an application; nothing is stored, and the arguments stay as they are."""
        before = repr(args)
        result = self.store.execute(operation, args, None)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(repr(args), before)
        self.assertEqual(self.files(), self.stored)
        return result

    def invalid(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def failure(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(self.files(), self.stored)

    def unsafe(self, operation, report):
        """A result of the module that is not safe is never returned."""
        with self.subTest(operation=operation), \
                mock.patch.object(ea, self.FUNCTIONS[operation], return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('environment')}, set(RULES))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(environment\.\w+)` \|', contract, re.MULTILINE)), set(RULES))
        for name, (required, optional) in RULES.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), set(required))
                self.assertEqual(schema['properties'], {**required, **optional})
                self.assertEqual({tuple(item['required']) for item in schema.get('anyOf', ())}, CHOICES.get(name, set()))
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                _, _, needed, others, _, _ = row.split('|')
                for arguments, cell in ((required, needed), (optional, others)):
                    for argument, rule in arguments.items():
                        self.assertIn(f'`{argument}`', cell)
                        if 'minimum' in rule:
                            self.assertRegex(cell, rf"`{argument}` \({rule['minimum']:.10g} to {rule['maximum']:.10g}[,)]")
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_names_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### Environment operations\n')[1])[0]
        for name in self.NAMED:
            self.assertIn(f'`{name}`', section)
        self.assertIn('`garage-audio environment ', section)

    def test_results_are_those_of_the_module(self):
        for operation, args, passed in self.CASES:
            with self.subTest(operation=operation, args=str(args)[:200]):
                result = self.run_op(operation, **args)
                self.assertEqual(result, self.direct(operation, args))
                self.assertIs(result['ok'], passed)

    def test_wrong_arguments_are_refused(self):
        for name, args in self.ARGUMENTS.items():
            required, optional = RULES[name]
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in required:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
            if name in CHOICES:
                needed = {field for names in CHOICES[name] for field in names}
                self.invalid(name, **{key: value for key, value in args.items() if key not in needed})
            for names in CHOICES.get(name, ()):
                if len(names) > 1:     # half of it is not enough
                    self.invalid(name, **{names[0]: {}})
            for field, rule in {**required, **optional}.items():
                for value in not_valid(rule):
                    self.invalid(name, **{**args, field: value})

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for operation, args in self.ARGUMENTS.items():
            honest = self.run_op(operation, **args)
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'no'):
                    self.unsafe(operation, {**honest, flag: value})
                self.unsafe(operation, {key: value for key, value in honest.items() if key != flag})

    def test_refused_values(self):
        for operation, args in self.REFUSED:
            self.failure(operation, **args)

    def test_bad_plans_are_results(self):
        for made in ({}, {'x': 1}, *self.BAD_PLANS):
            with self.subTest(str(made)[:200]):
                result = self.run_op('environment.audit_plan', plan=made)
                self.assertIs(result['ok'], False)
                self.assertTrue(result['violations'])

    def test_a_boost_is_never_returned(self):
        for field in ('recommended_trim_db', 'cold_trim_db', 'thermal_trim_db'):
            for trim in (0.001, 3, NAN):
                self.unsafe('environment.evaluate', {**env(), field: trim})
                self.unsafe('environment.compare_seasons', change(seasons(), ('seasons', 'summer', field), trim))
                self.unsafe('environment.audit_plan', {**self.run_op('environment.audit_plan', plan=env()), field: trim})


if __name__ == '__main__':
    unittest.main()
