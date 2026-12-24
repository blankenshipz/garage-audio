#!/usr/bin/env python3
"""Tests of plan_room_modes.py. Standard library only.

  python3 -m unittest examples/room-modes/test_room_modes.py -v

Expected frequencies are worked out by hand from the formulas in the comments. All values are made up.
"""
import ast
import contextlib
import copy
import functools
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'room-modes' / 'plan_room_modes.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import placement_advisor, room_acoustics, sbir_reflection_advisor  # noqa: E402

EXPECTED = {
    'two-and-half-bay-insulated-pass': 'PASS', 'tall-workshop-side-sub-pass': 'PASS',
    'square-two-bay-concrete-fail': 'FAIL', 'double-length-bay-fail': 'FAIL', 'half-length-bench-null-fail': 'FAIL',
    'cold-winter-shop-warn': 'WARN', 'hot-summer-shop-warn': 'WARN', 'narrow-tandem-bay-warn': 'WARN',
    'three-car-garage-warn': 'WARN', 'corner-sub-shop-warn': 'WARN'}
GOOD, TALL, SQUARE, DOUBLE, HALF, COLD, HOT, NARROW, THREE_CAR, CORNER = EXPECTED
SQUARE_ROOM = {'length_m': 6.0, 'width_m': 6.0, 'height_m': 3.0}
GOOD_ROOM = {'length_m': 7.4, 'width_m': 5.2, 'height_m': 3.2, 'rt60_s': 0.3}
ERROR = r'\Aerror: [^\n]+\n\Z'

spec = importlib.util.spec_from_file_location('plan_room_modes', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT, flags=()):
    return subprocess.run([sys.executable, *flags, str(SCRIPT), *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


@functools.cache
def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def strict_json(text):
    return json.loads(text, parse_constant=refuse_constant)


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = strict_json(out)
    if code != (result['status'] == 'FAIL') or code != result['exit_code']:
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def text(*args):
    code, out, err = call(*args)
    if err or code not in (0, 1):
        raise AssertionError((code, err))
    return out


def options(**values):
    return [part for name, value in values.items() for part in ('--' + name.replace('_', '-'), str(value))]


def codes(result):
    return {item['code']: item['severity'] for item in result['findings']}


def problems(result):
    return {code for code, severity in codes(result).items() if severity != 'PASS'}


def frequencies(result):
    return {mode['label']: mode['frequency_hz'] for mode in result['modes']}


def axial(result, label):
    return next(mode for mode in result['axial_modes'] if mode['label'] == label)


def yaml_gains(value):
    """Every gain in YAML text, read with a regex and not with the code under test."""
    return [float(gain) for gain in re.findall(r'^\s+gain:\s*(\S+)$', value, re.MULTILINE)]


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, message=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(message, err)

    def assert_cut_only(self, result):
        """The YAML has only Peaking filters with a gain below zero, and as many as the JSON lists."""
        value = result['camilladsp_yaml']
        gains = yaml_gains(value)
        self.assertEqual(len(gains), len(result['cut_candidates']))
        self.assertEqual(len(gains), len(re.findall(r'^  \w+:$', value, re.MULTILINE)))
        for gain in gains:
            self.assertLess(gain, 0)
            self.assertGreaterEqual(gain, -6)
        self.assertEqual(re.findall(r'^      type: (.*)$', value, re.MULTILINE), ['Peaking'] * len(gains))
        self.assertTrue(value.startswith('# CANDIDATE ONLY: advice, not applied'))


class Presets(Case):
    def assert_preset(self, name, found):
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status']), (name, EXPECTED[name]))
        self.assertEqual(result['exit_code'], int(EXPECTED[name] == 'FAIL'))
        self.assertEqual(problems(result), found)
        return result

    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), tuple(EXPECTED))

    def test_names_end_with_their_status(self):
        for name, status in EXPECTED.items():
            self.assertTrue(name.endswith('-' + status.lower()))

    def test_good_shop_passes(self):
        self.assert_preset(GOOD, set())

    def test_tall_workshop_passes(self):
        self.assert_preset(TALL, set())

    def test_square_concrete_garage_fails(self):
        result = self.assert_preset(SQUARE, {'FLOOR_PLAN_COINCIDENCE', 'CLOSE_AXIAL_MODES', 'BONELLO', 'PROPORTIONS',
                                             'SUB_CORNER'})
        self.assertEqual([result['inputs'][name] for name in planner.ROOM], [6, 6, 3])

    def test_double_length_bay_fails(self):
        self.assert_preset(DOUBLE, {'FLOOR_PLAN_COINCIDENCE', 'CLOSE_AXIAL_MODES', 'BONELLO', 'PROPORTIONS'})

    def test_half_length_seat_fails_for_the_seat_only(self):
        self.assert_preset(HALF, {'LISTENER_LENGTH_NULL'})

    def test_cold_winter_warns(self):
        self.assertEqual(codes(self.assert_preset(COLD, {'TEMPERATURE_SHIFT', 'BONELLO'}))['TEMPERATURE_SHIFT'],
                         'WARN')

    def test_hot_summer_warns(self):
        self.assert_preset(HOT, {'TEMPERATURE_SHIFT'})

    def test_narrow_tandem_bay_warns(self):
        self.assert_preset(NARROW, {'CLOSE_AXIAL_MODES', 'BONELLO', 'PROPORTIONS'})

    def test_three_car_garage_warns(self):
        self.assert_preset(THREE_CAR, {'CLOSE_AXIAL_MODES', 'PROPORTIONS'})

    def test_corner_sub_warns(self):
        self.assert_preset(CORNER, {'SUB_CORNER'})

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', GOOD))

    def test_text_shows_status_and_exit_code(self):
        for name, status in EXPECTED.items():
            code, out, err = call('--preset', name)
            self.assertEqual((code, err), (int(status == 'FAIL'), ''))
            self.assertIn(f'\nOVERALL STATUS: {status}\n', out)
            self.assertIn('ILLUSTRATIVE EXAMPLE VALUES, not measurements', out)

    def test_every_problem_has_a_recommendation(self):
        for name in EXPECTED:
            for item in data('--preset', name)['findings']:
                self.assertEqual(item['recommendation'] is None, item['severity'] == 'PASS')


class Frequencies(Case):
    """At 20 C, c = 331.3 * sqrt(293.15 / 273.15) = 343.2146 m/s."""

    def setUp(self):
        self.square = frequencies(data(*options(**SQUARE_ROOM, rt60_s=1.2)))
        self.good = frequencies(data(*options(**GOOD_ROOM, max_freq_hz=150)))

    def test_axial_length(self):
        self.assertAlmostEqual(self.good['(1,0,0)'], 23.19, 2)          # 343.2146 / 14.8

    def test_axial_width(self):
        self.assertAlmostEqual(self.good['(0,1,0)'], 33.00, 2)          # 343.2146 / 10.4

    def test_axial_height(self):
        self.assertAlmostEqual(self.good['(0,0,1)'], 53.63, 2)          # 343.2146 / 6.4

    def test_axial_harmonics(self):
        self.assertAlmostEqual(self.good['(2,0,0)'], 46.38, 2)
        self.assertAlmostEqual(self.good['(3,0,0)'], 69.57, 2)

    def test_tangential(self):
        self.assertAlmostEqual(self.good['(1,1,0)'], 40.33, 2)          # sqrt(23.190^2 + 33.001^2)

    def test_tangential_with_height(self):
        self.assertAlmostEqual(self.good['(1,0,1)'], 58.43, 2)          # sqrt(23.190^2 + 53.627^2)

    def test_oblique(self):
        self.assertAlmostEqual(self.good['(1,1,1)'], 67.10, 2)          # sqrt(40.334^2 + 53.627^2)

    def test_square_room(self):
        self.assertAlmostEqual(self.square['(1,0,0)'], 28.60, 2)        # 343.2146 / 12
        self.assertAlmostEqual(self.square['(1,1,0)'], 40.45, 2)        # 28.601 * sqrt(2)
        self.assertAlmostEqual(self.square['(1,1,1)'], 70.06, 2)        # 28.601 * sqrt(6)

    def test_function_with_a_pythagorean_room(self):
        # 2 and 1.5 m with c = 240: 60 and 80 Hz, together 100 Hz.
        self.assertAlmostEqual(planner.mode_frequency_hz((2, 1.5, 1), (1, 0, 0), 240), 60)
        self.assertAlmostEqual(planner.mode_frequency_hz((2, 1.5, 1), (0, 1, 0), 240), 80)
        self.assertAlmostEqual(planner.mode_frequency_hz((2, 1.5, 1), (1, 1, 0), 240), 100)

    def test_function_agrees_with_every_listed_mode(self):
        for name in EXPECTED:
            result = data('--preset', name)
            room = [result['inputs'][key] for key in planner.ROOM]
            speed = planner.speed_of_sound(result['inputs']['temperature_c'])
            for mode in result['modes']:
                self.assertAlmostEqual(mode['frequency_hz'], planner.mode_frequency_hz(room, mode['indices'], speed),
                                       delta=0.0051)

    def test_kind_is_the_number_of_dimensions(self):
        for mode in data('--preset', SQUARE)['modes']:
            self.assertEqual(mode['kind'],
                             ('axial', 'tangential', 'oblique')[2 - mode['indices'].count(0)])

    def test_no_mode_is_missing(self):
        result = data('--preset', SQUARE)
        unit, limit = 343.2146 / 12, result['schroeder_hz']             # (nx, ny, 2 nz) on a grid of 28.6 Hz
        count = sum(0 < unit * math.sqrt(x * x + y * y + 4 * z * z) <= limit
                    for x in range(9) for y in range(9) for z in range(5))
        self.assertEqual(len(result['modes']), count)

    def test_sorted_and_up_to_schroeder(self):
        for name in EXPECTED:
            result = data('--preset', name)
            values = [mode['frequency_hz'] for mode in result['modes']]
            self.assertEqual(values, sorted(values))
            self.assertLessEqual(values[-1], result['schroeder_hz'])

    def test_doubling_the_room_halves_the_frequencies(self):
        small, large = (planner.mode_frequency_hz((4 * k, 3 * k, 2.5 * k), (1, 2, 1), 343) for k in (1, 2))
        self.assertAlmostEqual(small, 2 * large)


class Temperature(Case):
    def test_20_degrees(self):
        self.assertAlmostEqual(planner.speed_of_sound(20), 343.21, 2)

    def test_0_degrees(self):
        self.assertAlmostEqual(planner.speed_of_sound(0), 331.3, 9)

    def test_winter_is_slower(self):
        self.assertAlmostEqual(planner.speed_of_sound(-10), 325.18, 2)

    def test_summer_is_faster(self):
        self.assertAlmostEqual(planner.speed_of_sound(40), 354.73, 2)

    def test_same_as_the_advisor(self):
        for value in (-40, -5, 0, 20, 60):
            self.assertEqual(planner.speed_of_sound(value), sbir_reflection_advisor.speed_of_sound(value))

    def test_modes_scale_with_the_speed(self):
        cold, warm = (frequencies(data(*options(**GOOD_ROOM, max_freq_hz=200, temperature_c=value)))
                      for value in (-10, 20))
        for label in ('(1,0,0)', '(0,2,0)', '(1,1,0)', '(1,1,1)', '(2,1,2)'):
            self.assertAlmostEqual(cold[label] / warm[label], math.sqrt(263.15 / 293.15), 3)

    def test_shift_is_reported(self):
        self.assertAlmostEqual(data('--preset', COLD)['mode_shift_vs_20c_pct'], -5.25, 2)
        self.assertAlmostEqual(data('--preset', HOT)['mode_shift_vs_20c_pct'], 3.35, 2)
        self.assertEqual(data()['mode_shift_vs_20c_pct'], 0)

    def test_limits_of_the_warning(self):
        for value, warns in ((2, True), (3, False), (20, False), (37, False), (38, True)):
            result = data('--temperature-c', str(value), '--preset', GOOD)
            self.assertEqual('TEMPERATURE_SHIFT' in problems(result), warns, value)

    def test_text_says_lower_or_higher(self):
        self.assertIn('5.3% lower', ' '.join(text('--preset', COLD).split()))
        self.assertIn('3.4% higher', ' '.join(text('--preset', HOT).split()))

    def test_schroeder_does_not_depend_on_it(self):
        self.assertEqual(data('--preset', COLD)['schroeder_hz'], data()['schroeder_hz'])

    def test_speed_outside_the_mode_analysis_is_refused(self):
        for speed in (299.0, 401.0, math.nan):
            with mock.patch.object(planner.sbir, 'speed_of_sound', return_value=speed), \
                    self.assertRaisesRegex(planner.PlanError, 'temperature_c: gives a speed of sound'):
                planner.speed_of_sound(20)

    def test_limits(self):
        for value in ('-40', '60'):
            self.assertEqual(data('--preset', GOOD, '--temperature-c', value)['status'], 'WARN')
        for value in ('-40.1', '60.1', '-274', '500'):
            self.assert_refused('--preset', GOOD, '--temperature-c', value, message='--temperature-c')


class Schroeder(Case):
    def test_formula(self):
        self.assertAlmostEqual(planner.schroeder_hz((5, 5, 4), 1.0), 200)              # 2000 * sqrt(1 / 100)

    def test_square_garage(self):
        self.assertAlmostEqual(data('--preset', SQUARE)['schroeder_hz'], 210.82, 2)     # 2000 * sqrt(1.2 / 108)

    def test_four_times_the_rt60_doubles_it(self):
        self.assertAlmostEqual(planner.schroeder_hz((6, 5, 3), 1.2), 2 * planner.schroeder_hz((6, 5, 3), 0.3))

    def test_same_as_the_mode_analysis(self):
        self.assertEqual(data()['schroeder_hz'],
                         room_acoustics.analyze_room_modes(7.4, 5.2, 3.2, rt60_s=0.3)['schroeder']['frequency_hz'])

    def test_default_rt60_is_named_as_an_assumption(self):
        result = data(*options(**SQUARE_ROOM))
        self.assertEqual(result['inputs']['rt60_s'], 0.5)
        self.assertTrue(any('--rt60-s was not given: 0.5 s' in item for item in result['assumptions']))

    def test_nothing_above_it_is_judged(self):
        result = data(*options(length_m=50, width_m=50, height_m=50, rt60_s=0.05))      # 1.26 Hz, no mode is lower
        self.assertEqual((result['modes'], result['axial_clusters'], result['cut_candidates']), ([], [], []))
        self.assertTrue(any(item.startswith('Bonello') for item in result['not_judged']))
        self.assertIn('filters: {}', result['camilladsp_yaml'])

    def test_very_small_live_room(self):
        result = data(*options(length_m=1, width_m=1, height_m=1, rt60_s=10))
        self.assertLessEqual(result['modes'][-1]['frequency_hz'], 1000)
        self.assertTrue(any('above 1000 Hz' in item for item in result['assumptions']))


class Coincidence(Case):
    def test_square_room_has_the_triple(self):
        same = {item['frequency_hz']: set(item['modes']) for item in data('--preset', SQUARE)['degenerate_modes']}
        self.assertEqual(same[28.6], {'(1,0,0)', '(0,1,0)'})
        self.assertEqual(same[57.2], {'(2,0,0)', '(0,2,0)', '(0,0,1)'})

    def test_square_room_height_mode_is_twice_the_length_mode(self):
        found = frequencies(data('--preset', SQUARE))
        self.assertAlmostEqual(found['(0,0,1)'], 2 * found['(1,0,0)'], 2)

    def test_coincident_pairs(self):
        first = data('--preset', SQUARE)['axial_clusters'][0]
        self.assertEqual((set(first['axes']), first['difference_pct'], first['coincident']),
                         ({'length', 'width'}, 0, True))

    def test_almost_square_fails_up_to_5_percent(self):
        for width, fails in ((5.9, True), (5.72, True), (5.70, False), (4.5, False)):
            result = data(*options(length_m=6, width_m=width, height_m=2.7, rt60_s=0.5))
            self.assertEqual('FLOOR_PLAN_COINCIDENCE' in problems(result), fails, width)

    def test_wider_than_long_fails_too(self):
        self.assertIn('FLOOR_PLAN_COINCIDENCE', problems(data(*options(length_m=4, width_m=8, height_m=2.7))))

    def test_high_order_coincidence_only_warns(self):
        found = codes(data('--preset', NARROW))                         # (3,0,0) meets (0,1,0)
        self.assertEqual(found['CLOSE_AXIAL_MODES'], 'WARN')
        self.assertNotIn('FLOOR_PLAN_COINCIDENCE', found)

    def test_height_coincidence_only_warns(self):
        result = data(*options(length_m=6.4, width_m=4.6, height_m=3.2))    # (2,0,0) meets (0,0,1)
        self.assertEqual((result['status'], codes(result)['CLOSE_AXIAL_MODES']), ('WARN', 'WARN'))

    def test_floor_plan_rule(self):
        def pair(first, second, *axes):
            return {'modes': [first, second], 'axes': list(axes)}
        self.assertTrue(planner.is_floor_plan_cluster(pair('(1,0,0)', '(0,1,0)', 'length', 'width')))
        self.assertTrue(planner.is_floor_plan_cluster(pair('(0,1,0)', '(2,0,0)', 'width', 'length')))
        self.assertFalse(planner.is_floor_plan_cluster(pair('(0,1,0)', '(3,0,0)', 'width', 'length')))
        self.assertFalse(planner.is_floor_plan_cluster(pair('(2,0,0)', '(0,0,1)', 'length', 'height')))

    def test_every_cluster_is_below_schroeder_and_close(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for pair in result['axial_clusters']:
                low, high = pair['frequencies_hz']
                self.assertLessEqual(high, result['schroeder_hz'])
                self.assertLessEqual(high / low, 1.0505)

    def test_good_room_has_none(self):
        self.assertEqual(data()['axial_clusters'], [])


class Bonello(Case):
    def test_square_room_fails(self):
        self.assertFalse(data('--preset', SQUARE)['bonello']['passes'])

    def test_good_room_never_falls(self):
        counts = [band['mode_count'] for band in data()['bonello']['bands']]
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(codes(data())['BONELLO'], 'PASS')

    def test_counts_match_the_listed_modes(self):
        result = data('--preset', SQUARE)
        for band in result['bonello']['bands']:
            self.assertEqual(band['mode_count'], sum(band['low_hz'] <= mode['frequency_hz'] < band['high_hz']
                                                     for mode in result['modes']))

    def test_failing_bands_are_those_that_fall(self):
        bonello = data('--preset', SQUARE)['bonello']
        fallen = [second['center_hz'] for first, second in zip(bonello['bands'], bonello['bands'][1:])
                  if second['mode_count'] < first['mode_count']]
        self.assertEqual([band['center_hz'] for band in bonello['failing_bands']], fallen)

    def test_bands_end_at_schroeder(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertLessEqual(result['bonello']['bands'][-1]['high_hz'], result['schroeder_hz'])


class Proportions(Case):
    def test_good_room_is_in_the_bolt_area(self):
        self.assertTrue(data()['ratios']['in_bolt_area'])
        self.assertEqual(data()['ratios']['normalized'], [1.0, 1.625, 2.312])

    def test_square_room_is_not(self):
        self.assertEqual(data('--preset', SQUARE)['ratios']['normalized'], [1.0, 2.0, 2.0])
        self.assertEqual(codes(data('--preset', SQUARE))['PROPORTIONS'], 'WARN')


class Positions(Case):
    def test_pressure_at_the_walls(self):
        for order in range(1, 9):
            self.assertAlmostEqual(planner.axial_pressure(order, 0), 1)
            self.assertAlmostEqual(planner.axial_pressure(order, 1), 1)

    def test_pressure_in_the_middle(self):
        for order in range(1, 9):
            self.assertAlmostEqual(planner.axial_pressure(order, 0.5), 1 - order % 2)

    def test_second_mode_is_null_at_the_quarters(self):
        self.assertAlmostEqual(planner.axial_pressure(2, 0.25), 0)
        self.assertAlmostEqual(planner.axial_pressure(2, 0.75), 0)

    def test_third_mode(self):
        self.assertAlmostEqual(planner.axial_pressure(3, 1 / 6), 0)
        self.assertAlmostEqual(planner.axial_pressure(3, 1 / 3), 1)

    def test_known_value(self):
        self.assertAlmostEqual(planner.axial_pressure(1, 1 / 3), 0.5)       # cos(60 degrees)

    def test_pressure_is_symmetric(self):
        for order in range(1, 5):
            self.assertAlmostEqual(planner.axial_pressure(order, 0.38), planner.axial_pressure(order, 0.62))

    def test_report_of_the_half_length_seat(self):
        result = data('--preset', HALF)
        self.assertEqual(axial(result, '(1,0,0)')['listener_pressure'], 0)
        self.assertEqual(axial(result, '(2,0,0)')['listener_pressure'], 1)

    def test_height_uses_the_ear_height(self):
        self.assertAlmostEqual(axial(data(), '(0,0,1)')['listener_pressure'], math.cos(math.pi * 1.2 / 3.2), 3)

    def test_sub_stands_on_the_floor(self):
        self.assertEqual(axial(data(), '(0,0,1)')['sub_pressure'], 1)

    def test_limits_of_the_length_null(self):
        for value, fails in ((0.46, False), (0.47, True), (0.5, True), (0.53, True), (0.54, False)):
            result = data('--preset', GOOD, '--listener-x-frac', str(value))
            self.assertEqual((result['status'], 'LISTENER_LENGTH_NULL' in problems(result)),
                             ('FAIL' if fails else 'PASS', fails), value)

    def test_width_null_warns(self):
        # The centred stereo seat sits in the first width null; placement_advisor treats it as a small penalty.
        result = data('--preset', GOOD, '--listener-y-frac', '0.5')
        self.assertEqual((result['status'], problems(result)), ('WARN', {'LISTENER_WIDTH_NULL'}))
        self.assertEqual(result['exit_code'], 0)

    def test_limits_are_those_of_the_placement_advisor(self):
        self.assertEqual(planner.CENTRE_NULL, placement_advisor.CENTRE_NULL)
        self.assertEqual((planner.WALL_BUILDUP_M, planner.BEST_SEAT), (0.5, 0.38))

    def test_seat_at_the_rear_wall_warns(self):
        result = data('--preset', GOOD, '--listener-x-frac', '0.95')        # 0.37 m
        self.assertEqual((result['status'], problems(result)), ('WARN', {'LISTENER_LENGTH_WALL'}))

    def test_seat_at_the_side_wall_warns(self):
        self.assertEqual(problems(data('--preset', GOOD, '--listener-y-frac', '0.05')), {'LISTENER_WIDTH_WALL'})

    def test_null_advice_names_the_38_percent_seat(self):
        out = ' '.join(text('--preset', HALF).split())
        self.assertIn('Move the seat to about 2.81 m from the front wall', out)         # 0.38 * 7.4
        self.assertIn('Never boost this null', out)

    def test_corner_rule(self):
        for place in ((0, 0, 0), (1, 1, 0), (0.1, 0.9, 1), (0.05, 1, 0)):
            self.assertTrue(planner.in_corner(place), place)
        for place in ((0.11, 0, 0), (0, 0.5, 0), (0, 0, 0.5)):
            self.assertFalse(planner.in_corner(place), place)

    def test_every_corner_warns(self):
        for x in ('0', '1'):
            for y in ('0', '1'):
                self.assertEqual(problems(data('--preset', GOOD, '--sub-x-frac', x, '--sub-y-frac', y)),
                                 {'SUB_CORNER'})

    def test_corner_sub_excites_every_axial_mode(self):
        for mode in data('--preset', SQUARE)['axial_modes']:
            self.assertEqual(mode['sub_pressure'], 1)

    def test_corner_is_worse_with_clusters(self):
        self.assertIn('This is worse here', ' '.join(text('--preset', SQUARE).split()))
        self.assertNotIn('This is worse here', ' '.join(text('--preset', CORNER).split()))

    def test_sub_halfway_up_is_not_in_a_corner(self):
        self.assertEqual(data('--preset', CORNER, '--sub-z-frac', '0.5')['status'], 'PASS')

    def test_positions_are_not_judged_when_not_given(self):
        result = data(*options(**GOOD_ROOM))
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(len(result['not_judged']), 4)
        self.assertFalse({'LISTENER_POSITION', 'SUB_POSITION'} & set(codes(result)))
        self.assertIsNone(result['axial_modes'][0]['listener_pressure'])

    def test_half_a_position(self):
        result = data(*options(**GOOD_ROOM, listener_x_frac=0.5, sub_x_frac=0))
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual([item.split(':')[0] for item in result['not_judged']], ['--listener-y-frac', '--sub-y-frac'])

    def test_default_ear_height(self):
        self.assertEqual(data(*options(**GOOD_ROOM, listener_x_frac=0.4))['inputs']['listener_z_m'], 1.2)

    def test_ears_above_the_ceiling_are_refused(self):
        self.assert_refused('--preset', GOOD, '--listener-z-m', '3.3', message='--listener-z-m: 3.3 m is above')
        self.assertEqual(call('--preset', GOOD, '--listener-z-m', '3.2')[0], 0)


class Cuts(Case):
    def test_presets(self):
        for name in EXPECTED:
            with self.subTest(name):
                self.assert_cut_only(data('--preset', name))

    def test_grid_of_overrides(self):
        for x in (0, 0.25, 0.38, 0.5, 1):
            for sub in (0, 0.5, 1):
                for rt60 in (0.05, 0.6, 10):
                    self.assert_cut_only(data('--preset', SQUARE, *options(
                        listener_x_frac=x, listener_y_frac=x, sub_x_frac=sub, sub_y_frac=sub, rt60_s=rt60)))

    def test_grid_of_rooms(self):
        for length in (1, 3.5, 8, 50):
            for width in (1, 4, 50):
                for temperature in (-40, 60):
                    self.assert_cut_only(data(*options(length_m=length, width_m=width, height_m=2.5,
                                                       temperature_c=temperature)))

    def test_text_output_has_no_boost(self):
        gains = yaml_gains(text('--all'))
        self.assertGreater(len(gains), 10)
        self.assertLess(max(gains), 0)

    def test_guard_refuses_a_boost(self):
        for gain in (0.1, 3, math.nan, math.inf):
            with self.assertRaises(AssertionError):
                planner.assert_cut_only([{'type': 'Peaking', 'gain_db': gain}])

    def test_guard_refuses_other_filters(self):
        with self.assertRaises(AssertionError):
            planner.assert_cut_only([{'type': 'Lowshelf', 'gain_db': -3.0}])

    def test_guard_accepts_cuts(self):
        cuts = [{'type': 'Peaking', 'gain_db': -3.0}, {'type': 'Peaking', 'gain_db': 0.0}]
        self.assertIs(planner.assert_cut_only(cuts), cuts)

    def test_yaml_writer_uses_the_guard(self):
        cut = {'type': 'Peaking', 'freq_hz': 50.0, 'q': 4.0, 'gain_db': 1.0, 'modes': ['x'], 'reason': 'y'}
        with self.assertRaises(AssertionError):
            planner.camilladsp_yaml([cut], 20)

    def test_a_boost_in_the_table_never_gets_out(self):
        with mock.patch.object(planner, 'CUT_DB', {1: 3.0, 2: 3.0, 3: 3.0}), self.assertRaises(AssertionError):
            planner.build_plan(SQUARE)

    def test_guard_survives_optimized_python(self):
        program = ('import importlib.util, sys\n'
                   'spec = importlib.util.spec_from_file_location("p", sys.argv[1])\n'
                   'p = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(p)\n'
                   'try:\n    p.assert_cut_only([{"type": "Peaking", "gain_db": 1.0}])\n'
                   'except AssertionError:\n    print("refused")\n')
        done = subprocess.run([sys.executable, '-O', '-c', program, str(SCRIPT)], capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(done.stdout, 'refused\n')

    def test_exact_yaml(self):
        cut = {'type': 'Peaking', 'freq_hz': 57.2, 'q': 8.0, 'gain_db': -6.0, 'modes': ['(2,0,0)'], 'reason': 'why'}
        self.assertEqual(planner.camilladsp_yaml([cut], 20).splitlines()[2:], [
            'filters:', '  room_mode_cut_1:', '    # (2,0,0): why', '    type: Biquad', '    parameters:',
            '      type: Peaking', '      freq: 57.2', '      q: 8.0', '      gain: -6.0'])

    def test_triple_gets_the_deepest_cut(self):
        first = data('--preset', SQUARE)['cut_candidates'][0]
        self.assertEqual((first['freq_hz'], first['gain_db'], set(first['modes'])),
                         (57.2, -6.0, {'(2,0,0)', '(0,2,0)', '(0,0,1)'}))

    def test_no_cut_for_a_mode_in_a_null(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for cut in result['cut_candidates']:
                for label in cut['modes']:
                    mode = axial(result, label)
                    self.assertGreaterEqual(min(mode['listener_pressure'], mode['sub_pressure']), planner.NODE)

    def test_skipped_cluster_is_explained(self):
        self.assertTrue(any('28.6 Hz' in item for item in data('--preset', SQUARE)['cuts_skipped']))

    def test_range_quality_and_number(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertLessEqual(len(result['cut_candidates']), planner.MAX_CUTS)
            for cut in result['cut_candidates']:
                self.assertTrue(20 <= cut['freq_hz'] <= min(200, result['schroeder_hz']))
                self.assertTrue(3 <= cut['q'] <= 8)

    def test_cuts_follow_the_temperature(self):
        cold, warm = (data('--preset', name)['cut_candidates'][0] for name in (COLD, GOOD))
        self.assertEqual(cold['modes'], warm['modes'])
        self.assertLess(cold['freq_hz'], warm['freq_hz'])

    def test_unknown_positions_allow_only_clusters(self):
        self.assertEqual(data(*options(**GOOD_ROOM))['cut_candidates'], [])
        self.assertTrue(data(*options(**SQUARE_ROOM))['cut_candidates'])


class All(Case):
    def test_text(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))
        for name, status in EXPECTED.items():
            self.assertIn(f'\n  [{status}] {name}\n', out)

    def test_json(self):
        result = data('--all')
        self.assertEqual(result['plans'], [data('--preset', name) for name in EXPECTED])
        self.assertEqual((result['kind'], result['read_only'], result['applied']), ('room_mode_plans', True, False))

    def test_exit_status_without_a_failure(self):
        for name, status in ((TALL, 'PASS'), (COLD, 'WARN')):
            with mock.patch.object(planner, 'PRESETS', {key: planner.PRESETS[key] for key in (GOOD, name)}):
                result = planner.build_all()
            self.assertEqual((result['status'], result['exit_code']), (status, 0))

    def test_refuses_values(self):
        for name in planner.OPTIONS:
            self.assert_refused('--all', planner.OPTIONS[name], '1' if name != 'max_freq_hz' else '100',
                                message=f'{planner.OPTIONS[name]}: cannot be combined with --all')

    def test_refuses_a_preset(self):
        self.assert_refused('--all', '--preset', GOOD, message='not allowed with')


class Listing(Case):
    def test_text(self):
        code, out, _ = call('--list-presets')
        self.assertEqual(code, 0)
        for name, status in EXPECTED.items():
            self.assertIn(f'\n  {name} [{status}]: ', out)
        self.assertEqual(out.count('(default)'), 1)
        self.assertIn('illustrative example values, not measurements', out)

    def test_json(self):
        result = strict_json(call('--list-presets', '--json')[1])
        self.assertEqual({item['preset']: item['status'] for item in result['presets']}, EXPECTED)
        self.assertEqual((result['default'], result['illustrative_values']), (GOOD, True))

    def test_refuses_values_and_all(self):
        self.assert_refused('--list-presets', '--length-m', '5', message='--length-m: cannot be combined')
        self.assert_refused('--list-presets', '--all', message='not allowed with')


class Overrides(Case):
    def assert_override(self, **values):
        result = data('--preset', GOOD, *options(**values))
        self.assertEqual(result['overrides'], values)
        self.assertEqual(result['inputs'], {**data()['inputs'], **values})
        return result

    def test_length(self):
        self.assertEqual(self.assert_override(length_m=5.2)['status'], 'FAIL')

    def test_width(self):
        self.assertEqual(self.assert_override(width_m=7.4)['status'], 'FAIL')

    def test_height(self):
        self.assertEqual(self.assert_override(height_m=2.2)['status'], 'WARN')

    def test_rt60(self):
        self.assertGreater(self.assert_override(rt60_s=1.2)['schroeder_hz'], data()['schroeder_hz'])

    def test_temperature(self):
        self.assertEqual(self.assert_override(temperature_c=-10)['modes'], data('--preset', COLD)['modes'])

    def test_listener(self):
        self.assert_override(listener_x_frac=0.4, listener_y_frac=0.6, listener_z_m=1.0)

    def test_sub(self):
        self.assert_override(sub_x_frac=0.5, sub_y_frac=1.0, sub_z_frac=0.1)

    def test_repairing_a_failing_preset(self):
        self.assertEqual(data('--preset', HALF, '--listener-x-frac', '0.38')['status'], 'PASS')

    def test_max_freq_changes_the_list_and_not_the_verdict(self):
        for name in EXPECTED:
            base = data('--preset', name)
            for limit in ('30', '250'):
                result = data('--preset', name, '--max-freq-hz', limit)
                for key in ('status', 'findings', 'cut_candidates', 'bonello', 'axial_clusters', 'degenerate_modes'):
                    self.assertEqual(result[key], base[key])
                self.assertLessEqual(result['modes'][-1]['frequency_hz'], float(limit))
        self.assertGreater(len(data('--max-freq-hz', '250', '--preset', GOOD)['modes']), len(data()['modes']))

    def test_text_names_the_overrides(self):
        self.assertIn('Overrides:\n  --length-m 7.5\n', text('--preset', GOOD, '--length-m', '7.5'))

    def test_own_values_are_not_mixed_with_a_preset(self):
        result = data(*options(**SQUARE_ROOM))
        self.assertIsNone(result['preset'])
        self.assertEqual(set(result['inputs']), {*planner.ROOM, 'rt60_s', 'temperature_c'})
        self.assertIn('Preset: none', text(*options(**SQUARE_ROOM)))

    def test_presets_stay_unchanged(self):
        before = copy.deepcopy(planner.PRESETS)
        planner.build_plan(GOOD, {'length_m': 5})
        self.assertEqual(planner.PRESETS, before)


class Invalid(Case):
    def test_unknown_preset(self):
        self.assert_refused('--preset', 'nope', message='nope')

    def test_not_a_number(self):
        for value in ('nan', 'inf', '-inf', 'Infinity', 'abc', '', ' ', '1,5', '0x10', '1_0', '١', '1e999'):
            self.assert_refused('--preset', GOOD, f'--length-m={value}', message='--length-m')

    def test_every_option_refuses_nan(self):
        for option in planner.OPTIONS.values():
            self.assert_refused('--preset', GOOD, option, 'nan', message=option)

    def test_every_option_refuses_values_outside_its_limits(self):
        for name, (low, high, *_) in planner.LIMITS.items():
            for value in (low - 0.01, high + 0.01):
                self.assert_refused('--preset', GOOD, f'{planner.OPTIONS[name]}={value}', message=planner.OPTIONS[name])

    def test_fractions(self):
        for name in planner.OPTIONS:
            if name.endswith('_frac'):
                self.assertEqual(planner.LIMITS[name][:2], (0, 1))
                self.assert_refused('--preset', GOOD, f'{planner.OPTIONS[name]}=38', message='from 0 to 1')

    def test_room_needs_all_three_dimensions(self):
        self.assert_refused('--length-m', '6', message='--width-m, --height-m: required')
        self.assert_refused('--temperature-c', '5', message='--length-m, --width-m, --height-m: required')

    def test_missing_value(self):
        self.assert_refused('--length-m', message='expected one argument')

    def test_unknown_option_and_positional(self):
        self.assert_refused('--boost', '3', message='unrecognized')
        self.assert_refused('extra', message='unrecognized')

    def test_abbreviations(self):
        self.assert_refused('--length', '6', message='unrecognized')

    def test_newline_stays_on_one_line(self):
        self.assert_refused('one\ntwo', message='one two')

    def test_too_many_modes(self):
        self.assert_refused(*options(length_m=50, width_m=50, height_m=50, max_freq_hz=1000), message='--max-freq-hz')

    def test_json_with_text_format(self):
        code, out, err = call('--json', '--format', 'text')
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ERROR)

    def test_unknown_format(self):
        code, out, err = call('--format', 'xml')
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ERROR)

    def test_functions_refuse_bad_values(self):
        for values in ({'length_m': True}, {'length_m': '6'}, {'length_m': math.nan}, {'colour': 1}):
            with self.assertRaises(planner.PlanError):
                planner.build_plan(GOOD, values)
        with self.assertRaises(planner.PlanError):
            planner.build_plan('nope')

    def test_limits_themselves_are_accepted(self):
        for size in ('1', '50'):
            self.assertIn(call('--length-m', size, '--width-m', size, '--height-m', size)[0], (0, 1))


class Output(Case):
    def test_json_marks_read_only(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual((result['read_only'], result['applied'], result['live_sound_changed']),
                             (True, False, False))
            self.assertEqual(result['kind'], 'room_mode_plan')

    def test_format_json_is_the_same_as_json(self):
        self.assertEqual(call('--format', 'json'), call('--json'))
        self.assertEqual(call('--format', 'json', '--json'), call('--json'))
        self.assertEqual(call('--format', 'text'), call())

    def test_text_lines_are_not_too_long(self):
        for line in text('--all').splitlines():
            self.assertLessEqual(len(line), planner.WIDTH, line)

    def test_text_has_every_finding_and_the_yaml(self):
        for name in EXPECTED:
            result, out = data('--preset', name), text('--preset', name)
            self.assertIn(result['camilladsp_yaml'], out)
            for code, severity in codes(result).items():
                self.assertIn(f'[{severity}] {code}: ', out)

    def test_worst_finding_decides(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['status'], max(codes(result).values(), key=('PASS', 'WARN', 'FAIL').index))

    def test_deterministic(self):
        self.assertEqual(planner.build_all(), planner.build_all())

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for option in (*planner.OPTIONS.values(), '--preset', '--all', '--list-presets', '--json', '--format'):
            self.assertIn(option, out)
        for name in EXPECTED:
            self.assertIn(name, out)


class CommandLine(Case):
    def test_exit_status_of_every_preset(self):
        for name, status in EXPECTED.items():
            done = run('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''), name)
            self.assertIn(f'OVERALL STATUS: {status}\n', done.stdout)

    def test_error(self):
        done = run('--length-m', 'nan')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, ERROR)

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_repeated_runs_are_identical(self):
        self.assertEqual(run('--all', '--json').stdout, run('--all', '--json').stdout)

    def test_works_from_another_directory_and_writes_nothing(self):
        before = sorted(SCRIPT.parent.rglob('*'))
        with tempfile.TemporaryDirectory() as folder:
            done = run('--json', cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(done.stdout, call('--json')[1])
        self.assertEqual(sorted(SCRIPT.parent.rglob('*')), before)


@unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
class BrokenPipeTest(Case):
    def closed(self, *args):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, str(SCRIPT), *args], stdout=writer, stderr=subprocess.PIPE,
                                  text=True, cwd=ROOT, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_reports_keep_the_verdict(self):
        for args, code in (((), 0), (('--preset', SQUARE), 1), (('--all',), 1), (('--list-presets',), 0)):
            for more in ((), ('--json',)):
                self.assertEqual(self.closed(*args, *more), (code, ''), (args, more))

    def test_help(self):
        self.assertEqual(self.closed('--help'), (0, ''))

    def test_invalid_input_is_still_reported(self):
        code, err = self.closed('--preset', 'x')
        self.assertEqual(code, 2)
        self.assertRegex(err, ERROR)


class Source(Case):
    def test_imports_are_harmless(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {item.name for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'argparse', 'json', 'math', 'os', 'pathlib', 're', 'sys', 'textwrap',
                                 'garage_audio'})

    def test_nothing_is_opened_or_written(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        # Only os.devnull may be opened, for what is left to print when the reader of a pipe has stopped.
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        sinks = [node for node in calls if ast.unparse(node) == 'os.open(os.devnull, os.O_WRONLY)']
        self.assertEqual(len(sinks), 1)
        called = {getattr(node.func, 'attr', getattr(node.func, 'id', None)) for node in calls if node not in sinks}
        self.assertFalse(called & {'open', 'write_text', 'write_bytes', 'unlink', 'mkdir', 'eval', 'exec', 'system'})
        used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})


if __name__ == '__main__':
    unittest.main()
