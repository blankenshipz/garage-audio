"""The dispersion and coverage engine: Bessel function, patterns, geometry, coverage, aiming, safety and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. J1 is worked out here
again from its integral. Run it with PYTHONPATH=. python3 -B tests/dispersion_coverage_engine.py.
"""
import ast
import contextlib
import functools
import io
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config
from garage_audio import dispersion_coverage_engine as dc

MODULE = ROOT / 'garage_audio/dispersion_coverage_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'list': [80],
               'dict': {}, 'huge': 10 ** 400}
STATUS = {'two_car_garage_bookshelf_wall': 'PASS', 'workshop_pa_horn_elevated': 'PASS',
          'nearfield_workbench_monitors': 'PASS', 'driveway_outdoor_patio_coverage': 'PASS',
          'directivity_mismatch_8in_woofer_warn': 'WARN', 'excessive_height_deadzone_warn': 'WARN',
          'positive_hf_boost_fail': 'FAIL', 'unsafe_tweeter_hpf_fail': 'FAIL'}
CODES = {'directivity_mismatch_8in_woofer_warn': ['DIRECTIVITY_MISMATCH_WARN'],
         'excessive_height_deadzone_warn': ['EXCESSIVE_HEIGHT_DEADZONE_WARN'],
         'positive_hf_boost_fail': ['POSITIVE_GAIN_FORBIDDEN'],
         'unsafe_tweeter_hpf_fail': ['UNSAFE_TWEETER_HPF_FAIL']}
COMMANDS = ('coverage', 'optimize-aim', 'directivity')
GOOD, WARNED, FAILED = ('two_car_garage_bookshelf_wall', 'excessive_height_deadzone_warn', 'positive_hf_boost_fail')
SPEAKER = {'name': 'main', 'x': 0.0, 'y': 0.0, 'z': 1.5, 'woofer_diameter_mm': 110.0, 'crossover_hz': 1800.0,
           'tweeter_diameter_mm': 25.0}
HORN = {'name': 'horn', 'x': 0.0, 'y': 0.0, 'z': 1.5, 'woofer_diameter_mm': 200.0, 'crossover_hz': 1000.0,
        'hf_type': 'horn', 'h_dispersion_deg': 90.0, 'v_dispersion_deg': 60.0}
ZONES = [{'name': 'workbench', 'x': 0.0, 'y': 2.0, 'z_ear': 1.5}, {'name': 'couch', 'x': 1.0, 'y': 4.0, 'z_ear': 1.0}]


def j1_by_integral(x, count=2000):
    """J1(x) = 1/pi * integral of cos(t - x sin t) from 0 to pi; the midpoint rule is exact here to rounding."""
    return math.fsum(math.cos(t - x * math.sin(t))
                     for t in ((index + 0.5) * math.pi / count for index in range(count))) / count


def speaker(**values):
    return {**SPEAKER, **values}


def horn(**values):
    return {**HORN, **values}


def zone(name='seat', x=0.0, y=2.0, z_ear=1.5):
    return {'name': name, 'x': x, 'y': y, 'z_ear': z_ear}


def cover(speakers=None, zones=None, **options):
    return dc.evaluate_zone_coverage(speakers or [SPEAKER], zones or ZONES, **options)


@functools.lru_cache(maxsize=None)
def preset_text(command, name):
    run = {'coverage': dc.evaluate_preset, 'optimize-aim': dc.optimize_preset, 'directivity': dc.directivity_preset}
    return json.dumps(run[command](name), allow_nan=False)


def preset(command, name):
    return json.loads(preset_text(command, name))


def label(value):
    return re.sub(r'\W', '_', str(value).replace('-', 'minus_'))


def add(cls, name, function, *args):
    """A test method of its own for each case."""
    name = 'test_' + label(name)
    assert not hasattr(cls, name), name

    def test(self):
        function(self, *args)
    setattr(cls, name, test)


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(dc.DispersionCoverageError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))
        return caught.exception

    def all_finite(self, value):
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, list):
            for item in value:
                self.all_finite(item)
        elif isinstance(value, float):
            self.assertTrue(math.isfinite(value))


# ---- Bessel --------------------------------------------------------------------------------------
class BesselTests(Case):
    def test_zero(self):
        self.assertEqual(dc.bessel_j1(0), 0.0)

    def test_small_values_are_half_of_x(self):
        self.assertAlmostEqual(dc.bessel_j1(1e-6) / 1e-6, 0.5, places=12)

    def test_tiny_value_does_not_vanish(self):
        self.assertAlmostEqual(dc.bessel_j1(1e-200) / 1e-200, 0.5, places=12)

    def test_maximum(self):
        self.assertAlmostEqual(dc.bessel_j1(1.8411837813), 0.5818652243, places=9)

    def test_no_step_between_the_two_expansions(self):
        self.assertAlmostEqual(dc.bessel_j1(12.0), dc.bessel_j1(math.nextafter(12.0, 13.0)), places=11)

    def test_very_large_values_stay_below_the_envelope(self):
        for x in (1e3, 1e5, 1e8, 1e300):
            self.assertLessEqual(abs(dc.bessel_j1(x)), math.sqrt(2 / math.pi / x) * 1.001)

    def test_dense_sweep(self):
        for step in range(0, 1200, 7):
            self.assertAlmostEqual(dc.bessel_j1(step / 10), j1_by_integral(step / 10, 400), places=10)


def _bessel_value(self, x):
    self.assertAlmostEqual(dc.bessel_j1(x), j1_by_integral(x), delta=1e-10)


def _bessel_odd(self, x):
    self.assertEqual(dc.bessel_j1(-x), -dc.bessel_j1(x))


def _bessel_zero(self, x):
    self.assertAlmostEqual(dc.bessel_j1(x), 0.0, places=9)
    self.assertLess(dc.bessel_j1(x - 0.01) * dc.bessel_j1(x + 0.01), 0)


for _x in (0.01, 0.1, 0.5, 1, 2, 3, 4, 5, 6, 7.5, 9, 10, 11, 11.9, 12, 12.1, 12.5, 13, 14, 15, 16, 18, 20, 25, 30,
           40, 50,
           64, 75, 90, 100, 120, 150):
    add(BesselTests, f'value_at_{_x}', _bessel_value, _x)
for _x in (0.3, 2.5, 8, 12, 12.7, 33, 100):
    add(BesselTests, f'odd_at_{_x}', _bessel_odd, _x)
for _index, _x in enumerate((3.8317059702, 7.0155866698, 10.1734681351, 13.3236919363, 16.4706300509, 19.6158585105)):
    add(BesselTests, f'zero_{_index + 1}', _bessel_zero, _x)
for _name, _value in NOT_NUMBERS.items():
    add(BesselTests, f'refuses_{_name}', lambda self, value: self.refused('x:', dc.bessel_j1, value), _value)


# ---- piston --------------------------------------------------------------------------------------
class PistonTests(Case):
    def test_ka(self):
        self.assertAlmostEqual(dc.ka_value(200, 1000), 2 * math.pi * 1000 / 343 * 0.1, places=12)

    def test_ka_with_another_speed_of_sound(self):
        self.assertAlmostEqual(dc.ka_value(200, 1000, 350) * 350, dc.ka_value(200, 1000) * 343, places=9)

    def test_ka_grows_with_size_and_frequency(self):
        self.assertAlmostEqual(dc.ka_value(200, 2000), 4 * dc.ka_value(100, 1000), places=12)

    def test_a_null_is_the_floor(self):
        freq = 3.8317059702 * 343 / (2 * math.pi * 0.1)         # the first null at 90 degrees
        self.assertEqual(dc.piston_directivity_db(200, freq, 90), dc.FLOOR_DB)

    def test_the_first_side_lobe(self):
        # The largest side lobe of a piston is 17.6 dB down, near x = 5.136.
        freq = 5.13562 * 343 / (2 * math.pi * 0.1)
        self.assertAlmostEqual(dc.piston_directivity_db(200, freq, 90), -17.57, places=2)

    def test_the_side_lobe_has_the_opposite_sign(self):
        self.assertLess(dc.piston_directivity(200, 5.13562 * 343 / (2 * math.pi * 0.1), 90), 0)

    def test_minus_3_db_at_1616(self):
        freq = 1.61634 * 343 / (2 * math.pi * 0.05)
        self.assertAlmostEqual(dc.piston_directivity_db(100, freq, 90), -3.01, places=2)

    def test_larger_is_narrower(self):
        levels = [dc.piston_directivity_db(size, 1000, 45) for size in (50, 100, 150, 200, 250)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_higher_is_narrower(self):
        levels = [dc.piston_directivity_db(100, freq, 45) for freq in (125, 250, 500, 1000, 2000, 4000)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_falls_with_the_angle_in_the_main_lobe(self):
        levels = [dc.piston_directivity_db(100, 2000, angle) for angle in range(0, 91, 10)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_small_drivers_are_omnidirectional_in_the_bass(self):
        self.assertGreater(dc.piston_directivity_db(165, 125, 90), -0.1)

    def test_the_box_shades_the_rear(self):
        self.assertLess(dc._boxed_piston(25, 8000, 180, 343.0), dc._boxed_piston(25, 8000, 90, 343.0) - 15)

    def test_the_box_hardly_shades_the_bass(self):
        self.assertGreater(dc._boxed_piston(165, 125, 180, 343.0), -2)

    def test_no_step_at_the_side_of_the_box(self):
        self.assertAlmostEqual(dc._boxed_piston(25, 8000, 90, 343.0), dc._boxed_piston(25, 8000, 90.0001, 343.0),
                               places=3)


def _piston_formula(self, size, freq):
    ka = 2 * math.pi * freq / 343 * size / 2000
    for angle in (5, 15, 30, 45, 60, 75, 90):
        x = ka * math.sin(math.radians(angle))
        wanted = 2 * j1_by_integral(x, 400) / x
        self.assertAlmostEqual(dc.piston_directivity(size, freq, angle), wanted, places=9)
        level = 20 * math.log10(abs(wanted))
        self.assertAlmostEqual(dc.piston_directivity_db(size, freq, angle), max(-40, level), places=5)


def _piston_axis(self, freq):
    for size in (19, 25, 110, 165, 260, 460):
        self.assertEqual(dc.piston_directivity(size, freq, 0), 1.0)
        self.assertEqual(dc.piston_directivity_db(size, freq, 0), 0.0)


def _piston_symmetric(self, angle):
    for freq in dc.BANDS_HZ:
        level = dc.piston_directivity_db(165, freq, angle)
        self.assertAlmostEqual(level, dc.piston_directivity_db(165, freq, -angle), places=9)
        self.assertTrue(-40 <= level <= 0)


for _size in (19, 25, 34, 110, 165, 260, 380):
    for _freq in (500, 2000, 8000, 16000):
        add(PistonTests, f'formula_{_size}_mm_{_freq}_hz', _piston_formula, _size, _freq)
for _freq in dc.BANDS_HZ:
    add(PistonTests, f'on_axis_{_freq}_hz', _piston_axis, _freq)
for _angle in (1, 15, 30, 45, 60, 90, 135, 180):
    add(PistonTests, f'symmetric_at_{_angle}', _piston_symmetric, _angle)
for _name, _value in NOT_NUMBERS.items():
    add(PistonTests, f'refuses_diameter_{_name}',
        lambda self, value: self.refused('diameter_mm:', dc.piston_directivity_db, value, 1000, 10), _value)
for _name, _args in {'diameter_mm': (-25, 1000, 0), 'freq_hz': (25, 0, 0), 'theta_deg': (25, 1000, 400),
                     'speed_of_sound_mps': (25, 1000, 0, 0)}.items():
    add(PistonTests, f'refuses_range_of_{_name}',
        lambda self, name, args: self.refused(name + ':', dc.piston_directivity_db, *args), _name, _args)


# ---- horn ----------------------------------------------------------------------------------------
class HornTests(Case):
    def test_on_axis(self):
        for freq in dc.BANDS_HZ:
            self.assertEqual(dc.horn_directivity_db(0, 0, freq, 90, 60, 1000), 0.0)

    def test_horizontal_and_vertical_add_up(self):
        both = dc.horn_directivity_db(20, 10, 4000, 90, 60)
        self.assertAlmostEqual(both, dc.horn_directivity_db(20, 0, 4000, 90, 60)
                               + dc.horn_directivity_db(0, 10, 4000, 90, 60), places=12)

    def test_both_edges_are_12_db_down(self):
        self.assertAlmostEqual(dc.horn_directivity_db(45, 30, 4000, 90, 60), -12.0, places=12)

    def test_never_below_the_floor(self):
        self.assertEqual(dc.horn_directivity_db(180, 90, 16000, 40, 20), dc.FLOOR_DB)

    def test_constant_above_the_cutoff(self):
        self.assertEqual(len({dc.horn_directivity_db(30, 10, freq, 90, 60, 1000) for freq in (1000, 2000, 16000)}), 1)

    def test_wider_below_the_cutoff(self):
        levels = [dc.horn_directivity_db(45, 0, freq, 90, 60, 1000) for freq in (1000, 800, 500, 250, 125)]
        self.assertEqual(levels, sorted(levels))
        self.assertAlmostEqual(levels[2], -1.5, places=12)      # twice as wide at half of the frequency

    def test_no_step_at_the_cutoff(self):
        self.assertAlmostEqual(dc.horn_directivity_db(45, 20, 999.999, 90, 60, 1000),
                               dc.horn_directivity_db(45, 20, 1000, 90, 60, 1000), places=4)

    def test_the_bass_is_never_wider_than_all_around(self):
        self.assertAlmostEqual(dc.horn_directivity_db(180, 0, 20, 90, 60, 20000), -6.0, places=12)

    def test_smooth_around_the_axis(self):
        self.assertGreater(dc.horn_directivity_db(1, 1, 8000, 90, 60), -0.02)

    def test_the_axis_of_a_speaker(self):
        self.assertAlmostEqual(dc._speaker_db(dc.Speaker(**HORN), 4000, 0, 0, 0, 343.0), 0.0, places=12)

    def test_waveguide_is_the_same_as_horn(self):
        one, other = (cover([horn(hf_type=kind)])['metrics'] for kind in ('horn', 'waveguide'))
        self.assertEqual(one, other)

    def test_piston_is_the_same_as_dome(self):
        one, other = (cover([speaker(hf_type=kind)])['metrics'] for kind in ('dome', 'piston'))
        self.assertEqual(one, other)

    def test_refuses_a_dispersion_of_0(self):
        self.refused('h_dispersion_deg:', dc.horn_directivity_db, 0, 0, 1000, 0, 60)

    def test_refuses_more_than_180(self):
        self.refused('v_dispersion_deg:', dc.horn_directivity_db, 0, 0, 1000, 90, 181)

    def test_refuses_a_negative_cutoff(self):
        self.refused('pattern_cutoff_hz:', dc.horn_directivity_db, 0, 0, 1000, 90, 60, -5)


def _horn_edges(self, wide, high, freq):
    self.assertAlmostEqual(dc.horn_directivity_db(wide / 2, 0, freq, wide, high), -6.0, places=12)
    self.assertAlmostEqual(dc.horn_directivity_db(0, high / 2, freq, wide, high), -6.0, places=12)


def _horn_symmetry(self, wide, high):
    for h_angle in (5, 20, 40, 70):
        for v_angle in (3, 15, 35):
            self.assertEqual(len({dc.horn_directivity_db(h * h_angle, v * v_angle, 4000, wide, high)
                                  for h in (-1, 1) for v in (-1, 1)}), 1)


for _wide, _high in ((60, 40), (80, 60), (90, 40), (90, 60), (100, 100), (120, 80)):
    for _freq in (1000, 8000, 16000):
        add(HornTests, f'edges_{_wide}_x_{_high}_{_freq}_hz', _horn_edges, _wide, _high, _freq)
    add(HornTests, f'symmetry_{_wide}_x_{_high}', _horn_symmetry, _wide, _high)
for _name, _value in NOT_NUMBERS.items():
    add(HornTests, f'refuses_dispersion_{_name}',
        lambda self, value: self.refused('h_dispersion_deg:', dc.horn_directivity_db, 0, 0, 1000, value, 60), _value)


# ---- crossover -----------------------------------------------------------------------------------
class CrossoverTests(Case):
    def test_the_angles(self):
        self.assertEqual([step['angle_deg'] for step in dc.crossover_match(speaker())['steps']], [30, 45, 60])

    def test_ka_at_the_crossover(self):
        self.assertAlmostEqual(dc.crossover_match(speaker())['woofer_ka'], dc.ka_value(110, 1800), places=12)

    def test_dome_steps(self):
        for step in dc.crossover_match(speaker())['steps']:
            wanted = (dc.piston_directivity_db(25, 1800, step['angle_deg'])
                      - dc.piston_directivity_db(110, 1800, step['angle_deg']))
            self.assertAlmostEqual(step['step_db'], wanted, places=12)

    def test_dome_steps_are_the_same_upwards(self):
        for step in dc.crossover_match(speaker())['steps']:
            self.assertEqual(step['step_db'], step['vertical_step_db'])

    def test_horn_steps(self):
        match = dc.crossover_match(horn())
        self.assertAlmostEqual(match['steps'][1]['hf_db'], -6.0, places=12)
        self.assertLess(match['steps'][2]['vertical_step_db'], match['steps'][2]['step_db'])

    def test_the_largest_step(self):
        match = dc.crossover_match(horn())
        self.assertEqual(match['max_step_db'], max(abs(step['step_db']) for step in match['steps']))

    def test_a_good_match(self):
        self.assertFalse(dc.crossover_match(speaker())['mismatch'])

    def test_ka_alone_is_enough(self):
        match = dc.crossover_match(speaker(woofer_diameter_mm=125))
        self.assertGreaterEqual(match['woofer_ka'], 2.0)
        self.assertLess(match['max_step_db'], 4.0)
        self.assertTrue(match['mismatch'])

    def test_a_step_alone_is_enough(self):
        match = dc.crossover_match(horn(woofer_diameter_mm=100, h_dispersion_deg=60.0))
        self.assertLess(match['woofer_ka'], 2.0)
        self.assertTrue(match['mismatch'])

    def test_exactly_ka_2_counts(self):
        with mock.patch.object(dc, 'WARN_KA', dc.ka_value(110, 1800)):
            self.assertTrue(dc.crossover_match(speaker())['mismatch'])

    def test_the_warning_names_the_speaker(self):
        found = dc.analyze_directivity([speaker(), speaker(name='big', woofer_diameter_mm=165)])['findings']
        self.assertEqual([(item['code'], item['subject']) for item in found], [('DIRECTIVITY_MISMATCH_WARN', 'big')])

    def test_the_polar_table(self):
        report = dc.analyze_directivity([horn()])
        rows = report['speakers'][0]['polar']
        self.assertEqual([row['freq_hz'] for row in rows], list(dc.BANDS_HZ))
        for row in rows:
            self.assertEqual((row['horizontal_db'][0], row['vertical_db'][0]), (0, 0))
        self.assertAlmostEqual(rows[-1]['horizontal_db'][3], -6.0, delta=0.01)

    def test_the_sum_at_the_crossover_is_the_mean_amplitude(self):
        item = dc.Speaker(**SPEAKER)
        woofer, dome = (10 ** (dc.piston_directivity_db(size, 1800, 60) / 20) for size in (110, 25))
        self.assertAlmostEqual(dc._speaker_db(item, 1800, 60, 0, 60, 343.0), 20 * math.log10((woofer + dome) / 2),
                               places=9)


def _oversized(self, size, freq, wanted):
    report = dc.analyze_directivity([speaker(woofer_diameter_mm=size, crossover_hz=freq)])
    self.assertEqual(report['warnings'], ['DIRECTIVITY_MISMATCH_WARN'] if wanted else [])
    self.assertEqual((report['ok'], report['status']), (True, 'WARN' if wanted else 'PASS'))


for _size, _freq, _wanted in ((85, 2000, False), (85, 2400, False), (85, 3000, True), (110, 1500, False),
                              (110, 2500, True), (135, 1500, False), (135, 2000, True), (165, 1200, False),
                              (165, 1800, True), (165, 2800, True), (210, 900, False), (210, 1500, True),
                              (260, 800, False), (260, 1200, True), (330, 1000, True)):
    add(CrossoverTests, f'{_size}_mm_at_{_freq}_hz', _oversized, _size, _freq, _wanted)


# ---- geometry ------------------------------------------------------------------------------------
class GeometryTests(Case):
    def test_the_same_place(self):
        found = dc.listening_geometry((1, 1, 1), 30, 10, (1, 1, 1))
        self.assertEqual(set(found.values()), {0.0})

    def test_distance(self):
        self.assertAlmostEqual(dc.listening_geometry((1, 2, 3), 0, 0, (3, 5, 9))['distance_m'], 7.0, places=12)

    def test_cosines_multiply(self):
        for listener in ((1, 3, 2), (-2, 1, 0), (0.5, -2, 4)):
            found = dc.listening_geometry((0, 0, 1), 25, -15, listener)
            self.assertAlmostEqual(math.cos(math.radians(found['theta_deg'])),
                                   math.cos(math.radians(found['h_angle_deg']))
                                   * math.cos(math.radians(found['v_angle_deg'])), places=12)

    def test_theta_is_the_angle_to_the_aim_vector(self):
        for listener in ((1, 3, 2), (-2, 1, 0), (0.5, -2, 4)):
            aim, distance = dc.aim_vector(40, -20), math.hypot(*listener)
            wanted = math.degrees(math.acos(sum(a * b for a, b in zip(aim, listener)) / distance))
            self.assertAlmostEqual(dc.listening_geometry((0, 0, 0), 40, -20, listener)['theta_deg'], wanted, places=9)

    def test_the_axes_are_orthonormal(self):
        axes = dc._axes(33, -21)
        for i, one in enumerate(axes):
            for j, other in enumerate(axes):
                self.assertAlmostEqual(sum(a * b for a, b in zip(one, other)), float(i == j), places=12)

    def test_moving_everything_changes_nothing(self):
        one = dc.listening_geometry((0, 0, 1), 10, -5, (1, 3, 2))
        other = dc.listening_geometry((5, -4, 3), 10, -5, (6, -1, 4))
        for key in one:
            self.assertAlmostEqual(one[key], other[key], places=9)

    def test_turning_everything_changes_nothing(self):
        one = dc.listening_geometry((0, 0, 0), 0, 0, (1, 2, 0.5))
        other = dc.listening_geometry((0, 0, 0), 90, 0, (2, -1, 0.5))
        for key in one:
            self.assertAlmostEqual(one[key], other[key], places=9)

    def test_refuses_two_coordinates(self):
        self.refused('position:', dc.listening_geometry, (1, 2), 0, 0, (1, 2, 3))

    def test_refuses_nan(self):
        self.refused('listener.z:', dc.listening_geometry, (1, 2, 3), 0, 0, (1, 2, NAN))

    def test_refuses_a_steep_tilt(self):
        self.refused('tilt_deg:', dc.aim_vector, 0, -91)


def _aim(self, azimuth, tilt, wanted):
    for found, value in zip(dc.aim_vector(azimuth, tilt), wanted):
        self.assertAlmostEqual(found, value, places=12)


def _angles(self, azimuth, tilt, listener, h_angle, v_angle):
    found = dc.listening_geometry((0, 0, 0), azimuth, tilt, listener)
    self.assertAlmostEqual(found['h_angle_deg'], h_angle, places=9)
    self.assertAlmostEqual(found['v_angle_deg'], v_angle, places=9)


def _on_axis(self, azimuth, tilt):
    listener = [3 * value for value in dc.aim_vector(azimuth, tilt)]
    found = dc.listening_geometry((0, 0, 0), azimuth, tilt, listener)
    self.assertAlmostEqual(found['theta_deg'], 0.0, places=6)
    self.assertAlmostEqual(found['distance_m'], 3.0, places=12)


def _loss(self, distance, wanted):
    self.assertAlmostEqual(dc.distance_loss_db(distance), wanted, places=6)


_half = math.sqrt(0.5)
for _name, _case in {'forward': (0, 0, (0, 1, 0)), 'right': (90, 0, (1, 0, 0)), 'left': (-90, 0, (-1, 0, 0)),
                     'back': (180, 0, (0, -1, 0)), 'down': (0, -90, (0, 0, -1)), 'up': (0, 90, (0, 0, 1)),
                     'right_down': (90, -45, (_half, 0, -_half)), 'diagonal': (45, 0, (_half, _half, 0))}.items():
    add(GeometryTests, f'aim_{_name}', _aim, *_case)
for _name, _case in {'to_the_right': (0, 0, (1, 1, 0), 45, 0), 'to_the_left': (0, 0, (-1, 1, 0), -45, 0),
                     'above': (0, 0, (0, 1, 1), 0, 45), 'below': (0, 0, (0, 1, -1), 0, -45),
                     'toed_in': (30, 0, (0, 1, 0), -30, 0), 'tilted_down': (0, -20, (0, 1, 0), 0, 20),
                     'tilted_towards': (0, -45, (0, 1, -1), 0, 0), 'straight_below': (0, 0, (0, 0, -2), 0, -90),
                     'behind': (0, 0, (0, -1, 0), 180, 0), 'beside': (0, 0, (2, 0, 0), 90, 0)}.items():
    add(GeometryTests, f'listener_{_name}', _angles, *_case)
for _azimuth in (-120, -30, 0, 45, 170):
    for _tilt in (-60, -15, 20):
        add(GeometryTests, f'on_the_axis_{_azimuth}_{_tilt}', _on_axis, _azimuth, _tilt)
for _distance, _wanted in ((1, 0), (2, 6.020600), (4, 12.041200), (10, 20), (0.5, -6.020600), (0.25, -12.041200),
                           (0.1, -12.041200), (0, -12.041200)):
    add(GeometryTests, f'loss_at_{_distance}_m', _loss, _distance, _wanted)


# ---- coverage ------------------------------------------------------------------------------------
class CoverageTests(Case):
    def test_on_axis_at_1_m(self):
        row = cover(zones=[zone(y=1.0)])['zones'][0]
        self.assertEqual(set(row['band_spl_db'].values()), {90.0})
        self.assertEqual((row['spl_db'], row['hf_tilt_db']), (90.0, 0.0))

    def test_twice_the_distance_is_6_db(self):
        near, far = cover(zones=[zone('near', y=1.0), zone('far', y=2.0)])['zones']
        self.assertAlmostEqual(near['spl_db'] - far['spl_db'], 6.0206, places=4)

    def test_two_equal_speakers_are_3_db_louder(self):
        one = cover([speaker()])['zones'][0]['spl_db']
        two = cover([speaker(), speaker(name='second')])['zones'][0]['spl_db']
        self.assertAlmostEqual(two - one, 3.0103, places=4)

    def test_eight_equal_speakers_are_9_db_louder(self):
        one = cover([speaker()])['zones'][0]['spl_db']
        many = cover([speaker(name=str(index)) for index in range(8)])['zones'][0]['spl_db']
        self.assertAlmostEqual(many - one, 9.0309, places=4)

    def test_each_band_is_the_sum_of_the_powers(self):
        for row in preset('coverage', GOOD)['zones']:
            for band, level in row['band_spl_db'].items():
                power = sum(10 ** (share['band_spl_db'][band] / 10) for share in row['speakers'])
                self.assertAlmostEqual(level, 10 * math.log10(power), places=5)

    def test_the_level_is_the_mean_power_of_the_bands(self):
        for row in preset('coverage', WARNED)['zones']:
            power = statistics.fmean(10 ** (level / 10) for level in row['band_spl_db'].values())
            self.assertAlmostEqual(row['spl_db'], 10 * math.log10(power), places=5)

    def test_hf_tilt(self):
        for row in preset('coverage', WARNED)['zones']:
            self.assertAlmostEqual(row['hf_tilt_db'], row['band_spl_db']['8000'] - row['band_spl_db']['1000'],
                                   places=5)

    def test_off_the_axis_is_duller(self):
        ahead, aside = cover(zones=[zone('ahead'), zone('aside', x=2.0, y=0.5)])['zones']
        self.assertLess(aside['hf_tilt_db'], ahead['hf_tilt_db'])

    def test_uniformity(self):
        report = preset('coverage', GOOD)
        levels = [row['spl_db'] for row in report['zones']]
        self.assertAlmostEqual(report['metrics']['spread_db'], max(levels) - min(levels), places=5)
        self.assertAlmostEqual(report['metrics']['std_dev_db'], statistics.pstdev(levels), places=5)
        self.assertAlmostEqual(report['metrics']['mean_spl_db'], statistics.fmean(levels), places=5)

    def test_one_zone_is_even(self):
        metrics = cover(zones=[zone()])['metrics']
        self.assertEqual((metrics['spread_db'], metrics['std_dev_db'], metrics['hf_spread_db']), (0, 0, 0))

    def test_spread_of_each_band(self):
        report = preset('coverage', GOOD)
        for band, spread in report['metrics']['band_spread_db'].items():
            levels = [row['band_spl_db'][band] for row in report['zones']]
            self.assertAlmostEqual(spread, max(levels) - min(levels), places=5)

    def test_worst_roll_off(self):
        report = preset('coverage', WARNED)
        self.assertAlmostEqual(report['metrics']['worst_hf_rolloff_db'],
                               -min(row['hf_tilt_db'] for row in report['zones']), places=5)

    def test_mirrored_zones_are_equal(self):
        left, right = cover(zones=[zone('left', x=-1.2), zone('right', x=1.2)])['zones']
        self.assertEqual(left['band_spl_db'], right['band_spl_db'])

    def test_a_trim_lowers_every_band(self):
        plain, cut = cover()['zones'][1], cover([speaker(trim_db=-4.0)])['zones'][1]
        for band in plain['band_spl_db']:
            self.assertAlmostEqual(plain['band_spl_db'][band] - cut['band_spl_db'][band], 4.0, places=5)

    def test_an_eq_cut_at_its_centre(self):
        cut = cover([speaker(eq_bands=[{'freq_hz': 1000, 'gain_db': -5.0, 'q': 2.0}])], [zone(y=1.0)])
        levels = cut['zones'][0]['band_spl_db']
        self.assertAlmostEqual(levels['1000'], 85.0, places=5)
        self.assertGreater(levels['8000'], 89.9)

    def test_a_narrow_cut_is_narrower(self):
        wide, narrow = (cover([speaker(eq_bands=[{'freq_hz': 1000, 'gain_db': -6, 'q': q}])], [zone(y=1.0)])
                        ['zones'][0]['band_spl_db']['2000'] for q in (0.5, 5.0))
        self.assertLess(wide, narrow)

    def test_a_boost_is_not_counted(self):
        boosted = cover([speaker(trim_db=6.0, eq_bands=[{'freq_hz': 8000, 'gain_db': 9.0}])])
        self.assertEqual(boosted['zones'], cover()['zones'])

    def test_the_main_speaker_is_the_loudest(self):
        row = cover([speaker(name='far', y=-8.0), speaker(name='near')], [zone()])['zones'][0]
        self.assertEqual(row['main_speaker'], 'near')

    def test_a_zone_at_the_speaker_is_finite(self):
        self.all_finite(cover(zones=[zone(x=0.0, y=0.0, z_ear=1.5)]))

    def test_all_around_is_finite(self):
        places = [zone(str(i), 2 * math.sin(i), 2 * math.cos(i), 1.5 + math.sin(3 * i)) for i in range(16)]
        self.all_finite(cover([horn(), speaker()], places))

    def test_behind_is_duller_than_ahead(self):
        ahead, behind = cover(zones=[zone('ahead', y=2.0), zone('behind', y=-2.0)])['zones']
        self.assertLess(behind['hf_tilt_db'], ahead['hf_tilt_db'] - 3)

    def test_the_speed_of_sound(self):
        cold, hot = (cover(speed_of_sound_mps=speed)['zones'][1]['band_spl_db']['16000'] for speed in (320, 360))
        self.assertLess(cold, hot)

    def test_dataclasses_are_the_same_as_dicts(self):
        made = cover([dc.Speaker(**SPEAKER)], [dc.Zone(**item) for item in ZONES])
        self.assertEqual(made, cover())

    def test_the_inputs_are_not_changed(self):
        speakers, zones = [speaker(eq_bands=[{'freq_hz': 100, 'gain_db': -1}])], [zone()]
        before = json.dumps([speakers, zones])
        cover(speakers, zones)
        dc.optimize_speaker_aim(speakers, zones)
        self.assertEqual(json.dumps([speakers, zones]), before)

    def test_reported_speakers_can_be_put_in_again(self):
        report = preset('coverage', GOOD)
        self.assertEqual(cover(report['speakers'], dc.list_presets()[GOOD]['zones'])['metrics'], report['metrics'])

    def test_a_high_speaker_warns(self):
        found = cover([horn(z=5.0)], [zone(y=2.0)])['findings']
        self.assertIn('EXCESSIVE_HEIGHT_DEADZONE_WARN', [item['code'] for item in found])
        self.assertIn('tilt them down', found[-1]['message'])

    def test_tilting_it_down_helps(self):
        tilted = cover([horn(z=5.0, tilt_deg=-60.0)], [zone(y=2.0)])
        self.assertNotIn('EXCESSIVE_HEIGHT_DEADZONE_WARN', tilted['warnings'])

    def test_a_large_spread_warns(self):
        report = cover(zones=[zone('near', y=0.5), zone('far', y=9.0)])
        self.assertEqual(report['warnings'], ['EXCESSIVE_HEIGHT_DEADZONE_WARN'])
        self.assertIn('height is not the cause', report['findings'][0]['message'])

    def test_a_deep_treble_cut_is_dull_but_safe(self):
        report = cover([speaker(eq_bands=[{'freq_hz': 8000, 'gain_db': -12}])])
        self.assertEqual((report['status'], report['violations']), ('WARN', []))
        self.assertIn('EQ cuts', report['findings'][0]['message'])

    def test_a_large_spread_of_the_treble_alone_warns(self):
        report = cover([horn(woofer_diameter_mm=100)], [zone('ahead'), zone('aside', x=2.0, y=0.6)])
        self.assertLess(report['metrics']['spread_db'], 10)
        self.assertIn('at 8 kHz', report['findings'][-1]['message'])

    def test_refuses_no_zones(self):
        self.refused('zones:', dc.evaluate_zone_coverage, [SPEAKER], None)
        self.refused('zones:', dc.evaluate_zone_coverage, [SPEAKER], [])

    def test_refuses_too_many(self):
        self.refused('zones:', cover, zones=[zone(str(index)) for index in range(17)])
        self.refused('speakers:', cover, [speaker(name=str(index)) for index in range(9)])

    def test_refuses_the_same_name_twice(self):
        self.refused('zones:', cover, zones=[zone(), zone()])
        self.refused('speakers:', cover, [speaker(), speaker()])


# ---- safety --------------------------------------------------------------------------------------
class SafetyTests(Case):
    def test_the_bounds_of_the_repository(self):
        self.assertEqual(dc.DELAY_RANGE_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(dc.MIN_TWEETER_HPF_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual((dc.LOWEST_TRIM_DB, dc.MAX_GAIN_DB), audio_config.ALIGNMENT_LIMITS['trim_db'])

    def test_every_violation_at_once(self):
        report = cover([speaker(trim_db=1, active_biamp=True, limiter_dbfs=0, delay_ms=21)], play_cap_min=300)
        self.assertEqual(report['violations'], sorted((
            'POSITIVE_GAIN_FORBIDDEN', 'UNSAFE_TWEETER_HPF_FAIL', 'LIMITER_RANGE_FAIL', 'DELAY_RANGE_FAIL',
            'PLAY_CAP_FAIL')))

    def test_the_second_speaker_is_checked(self):
        found = cover([speaker(), speaker(name='second', trim_db=0.5)])['findings']
        self.assertEqual([item['subject'] for item in found], ['second'])

    def test_the_second_band_is_checked(self):
        bands = [{'freq_hz': 100, 'gain_db': -3}, {'freq_hz': 9000, 'gain_db': 0.1}]
        self.assertEqual(cover([speaker(eq_bands=bands)])['violations'], ['POSITIVE_GAIN_FORBIDDEN'])

    def test_a_failure_wins_over_a_warning(self):
        report = cover([speaker(woofer_diameter_mm=165, trim_db=1)])
        self.assertEqual((report['status'], report['warnings']), ('FAIL', ['DIRECTIVITY_MISMATCH_WARN']))

    def test_minus_zero_is_reported_as_zero(self):
        report = cover([speaker(trim_db=-0.0, delay_ms=-0.0, eq_bands=[{'freq_hz': 1000, 'gain_db': -0.0}])])
        self.assertEqual((report['status'], report['findings']), ('PASS', []))
        self.assertNotIn('-0.0', json.dumps(report['speakers']))

    def test_a_message_never_shows_a_value_as_the_bound_it_breaks(self):
        found = cover([speaker(tweeter_hpf_hz=799.9999, limiter_dbfs=-0.0999999, delay_ms=20.000001)],
                      play_cap_min=240.00001)['findings']
        for item, value in zip(found, ('240.00001 min', '799.9999 Hz', '-0.0999999 dBFS', '20.000001 ms')):
            self.assertIn(f' {value}. It must', item['message'])

    def test_a_boost_among_deep_cuts_is_found(self):
        bands = [{'freq_hz': 1000, 'gain_db': -20}] * 15 + [{'freq_hz': 1000, 'gain_db': 1e-6}]
        self.assertEqual(cover([speaker(trim_db=-60, eq_bands=bands)])['violations'], ['POSITIVE_GAIN_FORBIDDEN'])

    def test_the_deepest_cuts_stay_finite(self):
        bands = [{'freq_hz': 1000, 'gain_db': -60, 'q': 0.1}] * 16
        self.all_finite(cover([speaker(trim_db=-60, eq_bands=bands)], [zone(x=100.0, y=100.0, z_ear=100.0)]))


# field, value, the code of the failure or None
SAFETY = [('trim_db', value, 'POSITIVE_GAIN_FORBIDDEN' if value > 0 else None)
          for value in (-24, -0.1, -0.0, 0, 5e-324, 1e-9, 0.1, 3, 1000)]
SAFETY += [('eq_gain', value, 'POSITIVE_GAIN_FORBIDDEN' if value > 0 else None)
           for value in (-12, -0.0, 0, 1e-9, 0.5, 6)]
SAFETY += [('tweeter_hpf_hz', value, 'UNSAFE_TWEETER_HPF_FAIL' if value < 800 else None)
           for value in (-1, 0, 500, 799.99, math.nextafter(800, 0), 800, 2500)]
SAFETY += [('limiter_dbfs', value, None if -12 <= value <= -0.1 else 'LIMITER_RANGE_FAIL')
           for value in (-20, -12.01, math.nextafter(-12, -13), -12, -6, -0.1, math.nextafter(-0.1, 0), -0.09, -0.0, 0,
                         1)]
SAFETY += [('delay_ms', value, None if 0 <= value <= 20 else 'DELAY_RANGE_FAIL')
           for value in (-1, -0.01, -5e-324, -0.0, 0, 10, 20, math.nextafter(20, 21), 20.01, 25)]
SAFETY += [('play_cap_min', value, None if 0 < value <= 240 else 'PLAY_CAP_FAIL')
           for value in (-5, -1, -0.0, 0, 5e-324, 0.5, 60, 240, math.nextafter(240, 241), 241, 480)]


def _safety(self, field, value, code):
    options, values = {}, {}
    if field == 'play_cap_min':
        options = {field: value}
    elif field == 'eq_gain':
        values = {'eq_bands': [{'freq_hz': 250, 'gain_db': value}]}
    else:
        values = {field: value}
    for biamp in (False, True):
        extra = {'active_biamp': True, 'tweeter_hpf_hz': 1800.0} if biamp else {}
        for report in (cover([speaker(**{**extra, **values})], **options),
                       dc.analyze_directivity([speaker(**{**extra, **values})], **options)):
            self.assertEqual(report['violations'], [code] if code else [])
            self.assertEqual((report['ok'], report['status']), (not code, 'FAIL' if code else 'PASS'))
            self.assertFalse(report['applied'] or report['live_sound_changed'])


for _field, _value, _code in SAFETY:
    add(SafetyTests, f'{_field}_{_value}', _safety, _field, _value, _code)
for _biamp, _hpf, _bad in ((True, None, True), (False, None, False), (True, 800.0, False), (False, 700.0, True)):
    add(SafetyTests, f'biamp_{_biamp}_with_{_hpf}', lambda self, biamp, hpf, bad: self.assertEqual(
        cover([speaker(active_biamp=biamp, tweeter_hpf_hz=hpf)])['violations'],
        ['UNSAFE_TWEETER_HPF_FAIL'] if bad else []), _biamp, _hpf, _bad)


# ---- aiming --------------------------------------------------------------------------------------
class AimTests(Case):
    AWAY = [speaker(azimuth_deg=40.0, tilt_deg=10.0, z=3.0)]

    def test_a_poor_aim_gets_better(self):
        report = dc.optimize_speaker_aim([horn(z=4.0)], [zone('one', y=2.5), zone('two', x=1.0, y=5.0)])
        self.assertGreater(report['improvement']['worst_hf_rolloff_db'], 3)
        self.assertLess(report['speakers'][0]['tilt_deg'], -10)

    def test_one_zone_gets_the_axis(self):
        item = dc.optimize_speaker_aim([horn(azimuth_deg=30.0, z=3.0)], [zone(y=3.0)])['speakers'][0]
        self.assertAlmostEqual(item['azimuth_deg'], 0.0, delta=5)
        self.assertAlmostEqual(item['tilt_deg'], -26.57, delta=5)

    def test_the_mismatch_stays(self):
        self.assertEqual(preset('optimize-aim', 'directivity_mismatch_8in_woofer_warn')['status'], 'WARN')

    def test_the_height_preset_is_solved(self):
        report = preset('optimize-aim', WARNED)
        self.assertEqual((report['baseline']['status'], report['optimized']['status'], report['status']),
                         ('WARN', 'PASS', 'PASS'))

    def test_the_same_result_every_time(self):
        run = [json.dumps(dc.optimize_speaker_aim(self.AWAY, ZONES)) for _ in range(2)]
        self.assertEqual(*run)

    def test_a_fixed_mount_does_not_move(self):
        report = dc.optimize_speaker_aim([speaker(azimuth_deg=20.0, tilt_deg=-5.0, azimuth_swing_deg=0.0,
                                                  tilt_min_deg=-5.0, tilt_max_deg=-5.0)], ZONES)
        self.assertEqual((report['speakers'][0]['azimuth_deg'], report['speakers'][0]['tilt_deg']), (20, -5))
        self.assertEqual(set(report['improvement'].values()), {0})

    def test_stays_within_the_swing(self):
        item = dc.optimize_speaker_aim([horn(azimuth_deg=80.0, azimuth_swing_deg=15.0)], ZONES)['speakers'][0]
        self.assertTrue(65 <= item['azimuth_deg'] <= 95, item)

    def test_stays_within_the_tilt(self):
        item = dc.optimize_speaker_aim([horn(z=5.0, tilt_min_deg=-12.0)], ZONES)['speakers'][0]
        self.assertTrue(-12 <= item['tilt_deg'] <= 10, item)

    def test_the_mount_azimuth_is_the_middle(self):
        item = dc.optimize_speaker_aim([horn(azimuth_deg=0.0, mount_azimuth_deg=40.0, azimuth_swing_deg=10.0)],
                                       ZONES)['speakers'][0]
        self.assertTrue(30 <= item['azimuth_deg'] <= 50, item)

    def test_across_the_back(self):
        report = dc.optimize_speaker_aim([horn(azimuth_deg=175.0, y=5.0)], [zone(x=0.8, y=1.0), zone('b', x=-1.0, y=1)])
        item = report['speakers'][0]
        self.assertTrue(-180 <= item['azimuth_deg'] <= 180)
        self.assertLessEqual(abs(item['azimuth_change_deg']), 45)

    def test_without_trims(self):
        self.assertIsNone(dc.optimize_speaker_aim(self.AWAY, ZONES, recommend_trims=False)['trims'])

    def test_refuses_an_unclear_trim_switch(self):
        self.refused('recommend_trims:', dc.optimize_speaker_aim, self.AWAY, ZONES, recommend_trims=1)

    def test_one_speaker_gets_no_trim(self):
        self.assertEqual(dc.optimize_speaker_aim(self.AWAY, ZONES)['trims']['speakers'][0]['extra_cut_db'], 0)

    def test_a_loud_speaker_is_turned_down(self):
        fixed = {'azimuth_swing_deg': 0.0, 'tilt_min_deg': 0.0, 'tilt_max_deg': 0.0}
        speakers = [speaker(name='loud', x=-3.0, spl_1m_db=96.0, **fixed), speaker(name='soft', x=3.0, **fixed)]
        zones = [zone('one', x=-3.0, y=3.0), zone('two', x=3.0, y=3.0)]
        trims = dc.optimize_speaker_aim(speakers, zones)['trims']
        self.assertEqual([item['extra_cut_db'] for item in trims['speakers']], [-6, 0])
        self.assertGreater(trims['improvement']['spread_db'], 3)

    def test_an_existing_trim_is_kept(self):
        trims = dc.optimize_speaker_aim([speaker(trim_db=-3.0)], ZONES)['trims']
        self.assertEqual(trims['speakers'][0]['recommended_trim_db'], -3)

    def test_a_forbidden_boost_is_never_recommended(self):
        report = dc.optimize_speaker_aim([speaker(trim_db=5.0)], ZONES)
        self.assertEqual((report['status'], report['trims']['speakers'][0]['recommended_trim_db']), ('FAIL', 0))

    def test_not_below_the_lowest_trim(self):
        speakers = [speaker(name='a', x=-3.0, spl_1m_db=120.0, trim_db=-23.0), speaker(name='b', x=3.0)]
        for item in dc.optimize_speaker_aim(speakers, ZONES)['trims']['speakers']:
            self.assertGreaterEqual(item['recommended_trim_db'], -24)

    def test_rounding_does_not_pass_a_stop_of_the_mount(self):
        for low, high in ((-5.0000004, -5.0000004), (-20.0000004, -20.0000003), (-45.0, -40.0000007),
                          (-5.0000006, 10.0)):
            item = dc.optimize_speaker_aim([horn(z=3.0, tilt_min_deg=low, tilt_max_deg=high)], ZONES,
                                           recommend_trims=False)['speakers'][0]
            self.assertTrue(low <= item['tilt_deg'] <= high, item)
        item = dc.optimize_speaker_aim([horn(azimuth_deg=60.0, azimuth_swing_deg=10.0000004)], ZONES,
                                       recommend_trims=False)['speakers'][0]
        self.assertLessEqual(60 - item['azimuth_deg'], 10.0000004 + 1e-9)

    def test_any_mount_and_trim_is_respected(self):
        rng = random.Random(219)
        for _ in range(40):
            speakers = []
            for name in 'ab'[:rng.randint(1, 2)]:
                low = rng.uniform(-90, 45)
                speakers.append(speaker(
                    name=name, x=rng.uniform(-4, 4), z=rng.uniform(0, 5), azimuth_deg=rng.uniform(-180, 180),
                    tilt_deg=rng.uniform(-90, 90), mount_azimuth_deg=rng.choice((None, rng.uniform(-180, 180))),
                    azimuth_swing_deg=rng.uniform(0, 30), tilt_min_deg=low,
                    tilt_max_deg=min(45, low + rng.uniform(0, 40)),
                    trim_db=rng.choice((6.0, 1e-9, 0.0, -0.25, -23.7, -24.0, -59.9))))
            report = dc.optimize_speaker_aim(speakers, ZONES)
            for old, new, trim in zip(speakers, report['speakers'], report['trims']['speakers']):
                mount = old['azimuth_deg'] if old['mount_azimuth_deg'] is None else old['mount_azimuth_deg']
                self.assertLessEqual(abs((new['azimuth_deg'] - mount + 180) % 360 - 180),
                                     old['azimuth_swing_deg'] + 1e-9)
                self.assertTrue(old['tilt_min_deg'] <= new['tilt_deg'] <= old['tilt_max_deg'], (old, new))
                self.assertLessEqual(trim['extra_cut_db'], 0)
                self.assertLessEqual(trim['recommended_trim_db'], min(0, old['trim_db']))

    def test_the_text_does_not_round_a_trim_up(self):
        text = dc._aim_text(dc.optimize_speaker_aim([speaker(trim_db=-0.25)], ZONES))
        self.assertIn('-0.25 dB\n', text)
        self.assertNotIn('-0.2 dB', text)

    def test_the_metrics_belong_to_the_aims(self):
        report, values = preset('optimize-aim', GOOD), dc.list_presets()[GOOD]
        for item, found in zip(values['speakers'], report['speakers']):
            item.update(azimuth_deg=found['azimuth_deg'], tilt_deg=found['tilt_deg'])
        self.assertEqual(cover(values['speakers'], values['zones'])['metrics'], report['optimized']['metrics'])


def _aim_not_worse(self, name):
    report = preset('optimize-aim', name)
    self.assertGreaterEqual(report['improvement']['spread_db'], -1e-6)
    self.assertGreaterEqual(report['improvement']['worst_hf_rolloff_db'], -1e-6)
    for key, value in report['improvement'].items():
        self.assertAlmostEqual(value, report['baseline']['metrics'][key] - report['optimized']['metrics'][key],
                               places=5)


def _aim_bounds(self, name):
    for item in preset('optimize-aim', name)['speakers']:
        self.assertLessEqual(abs(item['azimuth_change_deg']), 45)
        self.assertTrue(-45 <= item['tilt_deg'] <= 10)


def _aim_cuts(self, name):
    trims = preset('optimize-aim', name)['trims']
    for item in trims['speakers']:
        self.assertTrue(-6 <= item['extra_cut_db'] <= 0)
        self.assertTrue(-24 <= item['recommended_trim_db'] <= 0)
    self.assertGreaterEqual(trims['improvement']['spread_db'], -1e-6)


def _aim_search(self, azimuth, tilt):
    zones = [zone('one', x=-1.0, y=3.0), zone('two', x=1.0, y=4.0)]
    report = dc.optimize_speaker_aim([horn(z=2.5, azimuth_deg=azimuth, tilt_deg=tilt)], zones, recommend_trims=False)
    self.assertLess(report['optimized']['metrics']['worst_hf_rolloff_db'], 2.5)
    self.assertGreaterEqual(report['improvement']['spread_db'], -1e-6)


for _name in STATUS:
    add(AimTests, f'not_worse_{_name}', _aim_not_worse, _name)
    add(AimTests, f'within_bounds_{_name}', _aim_bounds, _name)
    add(AimTests, f'cut_only_{_name}', _aim_cuts, _name)
for _azimuth in (-40, 0, 40):
    for _tilt in (-40, 0, 10):
        add(AimTests, f'from_{_azimuth}_{_tilt}', _aim_search, _azimuth, _tilt)


# ---- presets -------------------------------------------------------------------------------------
class PresetTests(Case):
    def test_the_names(self):
        self.assertEqual(list(dc.PRESETS), list(STATUS))

    def test_a_copy(self):
        dc.list_presets()[GOOD]['speakers'][0]['x'] = 99
        self.assertNotEqual(dc.PRESETS[GOOD]['speakers'][0]['x'], 99)

    def test_unknown(self):
        for name in ('unknown', '', None, 1, [], GOOD.upper()):
            self.assertEqual(self.refused('preset:', dc.evaluate_preset, name).code, 'unknown_preset')


def _preset_verdict(self, name):
    report = preset('coverage', name)
    self.assertEqual((report['status'], report['ok'], report['preset']), (STATUS[name], STATUS[name] != 'FAIL', name))


def _preset_codes(self, name):
    report = preset('coverage', name)
    self.assertEqual(sorted({item['code'] for item in report['findings']}), CODES.get(name, []))
    self.assertEqual(sorted(report['warnings'] + report['violations']), CODES.get(name, []))


def _preset_metrics(self, name):
    metrics = preset('coverage', name)['metrics']
    self.assertTrue(0 < metrics['std_dev_db'] <= metrics['spread_db'] < 10)
    self.assertTrue(60 < metrics['min_spl_db'] <= metrics['mean_spl_db'] <= metrics['max_spl_db'] < 100)
    limit = name == WARNED
    self.assertEqual(metrics['worst_hf_rolloff_db'] > 8, limit)
    self.assertEqual(metrics['worst_vertical_deg'] > 35, limit)


def _preset_directivity(self, name):
    wanted = {WARNED: 'PASS'}.get(name, STATUS[name])
    self.assertEqual(preset('directivity', name)['status'], wanted)


def _preset_safe_values(self, name):
    values = dc.PRESETS[name]
    gains = [band['gain_db'] for item in values['speakers'] for band in item.get('eq_bands', ())]
    self.assertEqual(max(gains, default=0) > 0, name == FAILED)
    self.assertTrue(values['description'])
    self.assertEqual(dc.load_config(json.dumps(values)), values)


for _name in STATUS:
    for _title, _function in (('verdict', _preset_verdict), ('codes', _preset_codes), ('metrics', _preset_metrics),
                              ('directivity', _preset_directivity), ('values', _preset_safe_values)):
        add(PresetTests, f'{_title}_{_name}', _function, _name)
    for _command in COMMANDS:
        add(PresetTests, f'finite_{_command}_{_name}',
            lambda self, command, name: self.all_finite(preset(command, name)), _command, _name)


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    def test_unknown_fields(self):
        self.assertEqual(self.refused('speakers[0]:', cover, [speaker(boost=1)]).code, 'unknown_field')
        self.assertEqual(self.refused('zones[0]:', cover, zones=[{**zone(), 'z': 1}]).code, 'unknown_field')

    def test_not_objects(self):
        for value in (None, 1, 'main', [], True):
            self.refused('speakers[0]:', dc.evaluate_zone_coverage, [value], ZONES)

    def test_not_lists(self):
        for value in (None, {}, 'main', 3, []):
            self.refused('speakers:', dc.evaluate_zone_coverage, value, ZONES)

    def test_names(self):
        for value in ('', ' ', 'a\nb', '\x1b[31m', 'x' * 65, 7, None, True, '\ud800'):
            self.refused('speakers[0].name:', cover, [speaker(name=value)])

    def test_hf_types(self):
        for value in ('', 'ribbon', 'Dome', None, 1, []):
            self.refused('speakers[0].hf_type:', cover, [speaker(hf_type=value)])

    def test_biamp_must_be_a_bool(self):
        for value in (1, 0, 'true', None):
            self.refused('speakers[0].active_biamp:', cover, [speaker(active_biamp=value)])

    def test_a_dome_without_a_diameter(self):
        self.refused('speakers[0].tweeter_diameter_mm:', cover, [speaker(tweeter_diameter_mm=None)])

    def test_a_dome_with_a_dispersion(self):
        self.refused('speakers[0].h_dispersion_deg:', cover, [speaker(h_dispersion_deg=90)])

    def test_a_horn_with_a_diameter(self):
        self.refused('speakers[0].tweeter_diameter_mm:', cover, [horn(tweeter_diameter_mm=25)])

    def test_a_horn_without_a_dispersion(self):
        self.refused('speakers[0].v_dispersion_deg:', cover, [horn(v_dispersion_deg=None)])

    def test_tilt_limits_in_the_wrong_order(self):
        self.refused('speakers[0].tilt_min_deg:', cover, [speaker(tilt_min_deg=5, tilt_max_deg=-5)])

    def test_eq_bands(self):
        for value in (None, {}, 'x', [{'freq_hz': 1000, 'gain_db': 0}] * 17):
            self.refused('speakers[0].eq_bands:', cover, [speaker(eq_bands=value)])
        self.refused('speakers[0].eq_bands[0].gain_db:', cover, [speaker(eq_bands=[{'freq_hz': 1000}])])

    def test_absurd_cuts(self):
        self.refused('speakers[0].trim_db:', cover, [speaker(trim_db=-61)])

    def test_error_payload(self):
        self.assertEqual(dc.error_payload(dc.DispersionCoverageError('x: y')),
                         {'code': 'invalid_argument', 'message': 'x: y'})


def _refuses_speaker(self, name, value):
    base = horn() if name in ('h_dispersion_deg', 'v_dispersion_deg', 'pattern_cutoff_hz') else speaker()
    self.refused(f'speakers[0].{name}:', cover, [{**base, name: value}])


def _refuses_all_kinds(self, name):
    for value in NOT_NUMBERS.values():
        _refuses_speaker(self, name, value)


def _refuses_missing(self, kind, name):
    speakers, zones = [speaker()], [zone()]
    del (speakers if kind == 'speakers' else zones)[0][name]
    self.assertEqual(self.refused(f'{kind}[0].{name}:', cover, speakers, zones).code, 'missing_field')


for _name in ('x', 'y', 'z', 'azimuth_deg', 'tilt_deg', 'woofer_diameter_mm', 'crossover_hz', 'tweeter_diameter_mm',
              'h_dispersion_deg', 'v_dispersion_deg', 'pattern_cutoff_hz', 'spl_1m_db', 'trim_db', 'tweeter_hpf_hz',
              'limiter_dbfs', 'delay_ms', 'mount_azimuth_deg', 'azimuth_swing_deg', 'tilt_min_deg', 'tilt_max_deg'):
    add(ValidationTests, f'not_a_number_{_name}', _refuses_all_kinds, _name)
for _name, _value in (('woofer_diameter_mm', -110), ('woofer_diameter_mm', 0), ('tweeter_diameter_mm', -25),
                      ('crossover_hz', 0), ('h_dispersion_deg', -90), ('v_dispersion_deg', 0), ('azimuth_deg', 181),
                      ('tilt_deg', -91), ('x', 101), ('spl_1m_db', 200), ('pattern_cutoff_hz', 0),
                      ('azimuth_swing_deg', -1)):
    add(ValidationTests, f'range_{_name}_{_value}', _refuses_speaker, _name, _value)
for _name in ('name', 'x', 'y', 'z', 'woofer_diameter_mm', 'crossover_hz'):
    add(ValidationTests, f'missing_speaker_{_name}', _refuses_missing, 'speakers', _name)
for _name in ('name', 'x', 'y', 'z_ear'):
    add(ValidationTests, f'missing_zone_{_name}', _refuses_missing, 'zones', _name)
for _name, _value in NOT_NUMBERS.items():
    add(ValidationTests, f'zone_{_name}',
        lambda self, value: self.refused('zones[0].x:', cover, zones=[zone(x=value)]), _value)
    add(ValidationTests, f'eq_gain_{_name}', lambda self, value: self.refused(
        'speakers[0].eq_bands[0].gain_db:', cover, [speaker(eq_bands=[{'freq_hz': 1000, 'gain_db': value}])]), _value)
    add(ValidationTests, f'play_cap_{_name}',
        lambda self, value: self.refused('play_cap_min:', cover, play_cap_min=value), _value)


# ---- JSON ----------------------------------------------------------------------------------------
class JsonTests(Case):
    def test_text_and_bytes(self):
        self.assertEqual(dc.load_config('{"speakers": []}'), dc.load_config(b'{"speakers": []}'))

    def test_a_byte_order_mark(self):
        self.assertEqual(dc.load_config(b'\xef\xbb\xbf{}'), {})

    def test_the_largest_size(self):
        self.assertEqual(dc.load_config('{}' + ' ' * (dc.MAX_JSON_BYTES - 2)), {})

    def test_one_byte_more(self):
        self.assertEqual(self.refused('input:', dc.load_config, '{}' + ' ' * (dc.MAX_JSON_BYTES - 1)).code, 'too_large')

    def test_the_size_counts_bytes(self):
        text = '{"a": "' + 'é' * (dc.MAX_JSON_BYTES // 2) + '"}'
        self.assertEqual(self.refused('input:', dc.load_config, text).code, 'too_large')

    def test_the_deepest_level(self):
        self.assertTrue(dc.load_config('{"a": ' + '[' * 31 + ']' * 31 + '}'))

    def test_one_level_more(self):
        self.assertEqual(self.refused('input:', dc.load_config, '{"a": ' + '[' * 32 + ']' * 32 + '}').code, 'too_deep')

    def test_very_deep(self):
        self.assertEqual(self.refused('input:', dc.load_config, '[' * 500000).code, 'too_deep')
        self.assertEqual(self.refused('input:', dc.load_config, '{"a":' * 100000).code, 'too_deep')

    def test_brackets_in_a_text_are_no_levels(self):
        value = {'a': '[' * 100 + '"' + '{' * 100}
        self.assertEqual(dc.load_config(json.dumps(value)), value)

    def test_many_brackets_side_by_side(self):
        self.assertEqual(len(dc.load_config('{"a": [' + ','.join(['[]'] * 100) + ']}')['a']), 100)

    def test_the_same_key_twice(self):
        self.refused('input: has the same key', dc.load_config, '{"a": 1, "a": 2}')

    def test_not_text(self):
        for value in (None, 3, {}, []):
            self.refused('input:', dc.load_config, value)


for _index, _text in enumerate(('', '{', '{]', "{'a': 1}", '{"a": 1,}', 'nothing', '{"a": 01}', b'\xff\xfe',
                                b'{"a": "\xff"}',
                                '"\ud800"', '{"a": ' + '9' * 5000 + '}')):
    add(JsonTests, f'malformed_{_index}',
        lambda self, text: self.assertEqual(self.refused('input:', dc.load_config, text).code, 'invalid_json'), _text)
for _text in ('NaN', 'Infinity', '-Infinity'):
    add(JsonTests, f'constant_{_text}',
        lambda self, text: self.refused('input: has ' + text, dc.load_config, '{"a": ' + text + '}'), _text)
for _text in ('[]', '1', 'null', '"text"', 'true'):
    add(JsonTests, f'no_object_{_text}',
        lambda self, text: self.refused('input: must be an object', dc.load_config, text), _text)


# ---- command line --------------------------------------------------------------------------------
class CommandLineTests(Case):
    @staticmethod
    def run_main(*argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = dc.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    @staticmethod
    def module(*argv, **options):
        options = {'capture_output': True, **options}
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.dispersion_coverage_engine', *argv],
                              cwd=ROOT, text=True, timeout=60, **options)

    def file(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'input.json'
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        return str(path)

    def test_presets(self):
        code, out, err = self.run_main('presets')
        self.assertEqual((code, err), (0, ''))
        for name in STATUS:
            self.assertIn(name, out)

    def test_presets_json(self):
        code, out, _ = self.run_main('presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, dc.list_presets()))

    def test_nothing_given(self):
        self.bad()
        for command in ('coverage', 'optimize-aim', 'directivity'):
            self.bad(command)

    def test_wrong_arguments(self):
        for argv in (('unknown',), ('presets', '--all'), ('coverage', '--boost', '3'), ('coverage', '--preset'),
                     ('coverage', '--all', '--preset', GOOD), ('coverage', '--all', '--diameter-mm', '100'),
                     ('coverage', '--al'), ('directivity', '--xo-hz', 'high'), ('two\nlines',)):
            self.bad(*argv)

    def test_help(self):
        for argv in (('--help',), ('coverage', '--help'), ('optimize-aim', '-h'), ('directivity', '-h'),
                     ('presets', '-h')):
            code, out, err = self.run_main(*argv)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('usage: python3 -m garage_audio.dispersion_coverage_engine', out)

    def test_no_trims(self):
        out = self.run_main('optimize-aim', '--preset', GOOD, '--no-trims', '--json')[1]
        self.assertIsNone(json.loads(out)['trims'])
        self.assertNotIn('Trims', self.run_main('optimize-aim', '--preset', GOOD, '--no-trims')[1])

    def test_standalone_dome(self):
        code, out, _ = self.run_main('directivity', '--diameter-mm', '165', '--xo-hz', '2800', '--json')
        found = json.loads(out)
        self.assertEqual((code, found['warnings']), (0, ['DIRECTIVITY_MISMATCH_WARN']))
        self.assertAlmostEqual(found['speakers'][0]['woofer_ka'], dc.ka_value(165, 2800), places=5)

    def test_standalone_horn(self):
        out = self.run_main('directivity', '--diameter-mm', '100', '--xo-hz', '1500', '--h-disp-deg', '90',
                            '--v-disp-deg', '60', '--json')[1]
        step = json.loads(out)['speakers'][0]['steps'][1]
        self.assertEqual(step['hf_db'], -6)

    def test_standalone_round_horn(self):
        out = self.run_main('directivity', '--diameter-mm', '100', '--xo-hz', '1500', '--v-disp-deg', '80', '--json')[1]
        for step in json.loads(out)['speakers'][0]['steps']:
            self.assertEqual(step['step_db'], step['vertical_step_db'])

    def test_standalone_needs_both(self):
        self.assertIn('--xo-hz', self.bad('directivity', '--diameter-mm', '100'))
        self.assertIn('--diameter-mm', self.bad('directivity', '--xo-hz', '1000'))

    def test_standalone_refuses_dome_and_horn(self):
        self.bad('directivity', '--diameter-mm', '100', '--xo-hz', '1500', '--tweeter-mm', '25', '--h-disp-deg', '90')

    def test_options_replace_a_preset(self):
        out = self.run_main('directivity', '--preset', GOOD, '--diameter-mm', '200', '--json')[1]
        self.assertEqual([item['woofer_diameter_mm'] for item in json.loads(out)['speakers']], [200, 200])

    def test_a_dome_replaces_a_horn(self):
        out = self.run_main('directivity', '--preset', 'workshop_pa_horn_elevated', '--tweeter-mm', '34', '--json')[1]
        self.assertEqual(json.loads(out)['speakers'][0]['hf_type'], 'dome')

    def test_a_horn_keeps_its_other_angle(self):
        out = self.run_main('directivity', '--preset', 'workshop_pa_horn_elevated', '--h-disp-deg', '120', '--json')[1]
        polar = json.loads(out)['speakers'][0]['polar'][-1]
        self.assertAlmostEqual(polar['horizontal_db'][4], -6, places=2)     # 60 of 120 degrees
        self.assertAlmostEqual(polar['vertical_db'][2], -6, places=2)       # still 30 of 60

    def test_the_input_is_the_format_of_the_presets(self):
        for name in (GOOD, FAILED):
            path = self.file(dc.PRESETS[name])
            code, out, _ = self.run_main('coverage', '--input', path, '--json')
            self.assertEqual(code, 1 if name == FAILED else 0)
            self.assertEqual(json.loads(out), {**preset('coverage', name), 'preset': None})

    def test_input_for_the_other_commands(self):
        path = self.file({'speakers': [SPEAKER], 'zones': ZONES})
        self.assertEqual(self.run_main('optimize-aim', '--input', path)[0], 0)
        self.assertEqual(self.run_main('directivity', '--input', path)[0], 0)

    def test_directivity_needs_no_zones(self):
        path = self.file({'speakers': [SPEAKER]})
        self.assertEqual(self.run_main('directivity', '--input', path)[0], 0)
        self.assertIn('zones: is required', self.bad('coverage', '--input', path))

    def test_input_without_speakers(self):
        self.assertIn('speakers: is required', self.bad('directivity', '--input', self.file({'zones': ZONES})))

    def test_input_with_an_unknown_field(self):
        self.bad('coverage', '--input', self.file({'speakers': [SPEAKER], 'zones': ZONES, 'x': 1}))

    def test_input_play_cap(self):
        path = self.file({'speakers': [SPEAKER], 'zones': ZONES, 'play_cap_min': 241})
        for command in COMMANDS:
            self.assertEqual(self.run_main(command, '--input', path)[0], 1)

    def test_input_with_a_bool_as_a_number(self):
        path = self.file({'speakers': [speaker(trim_db=True)], 'zones': ZONES})
        self.assertIn('speakers[0].trim_db:', self.bad('coverage', '--input', path))

    def test_input_too_large(self):
        self.assertIn('larger', self.bad('coverage', '--input', self.file(b' ' * (dc.MAX_JSON_BYTES + 1))))

    def test_input_too_deep(self):
        self.assertIn('deeper', self.bad('coverage', '--input', self.file(b'[' * 1000)))

    def test_input_with_nan(self):
        self.assertIn('NaN', self.bad('coverage', '--input', self.file(b'{"play_cap_min": NaN}')))

    def test_every_command_refuses_a_hostile_input(self):
        plain = json.dumps({'speakers': [SPEAKER], 'zones': ZONES})
        for command in COMMANDS:
            for words, data in (('larger', b'{}' + b' ' * dc.MAX_JSON_BYTES),
                                ('deeper', b'{"speakers":' + b'[' * 50000),
                                ('Infinity', plain.replace('110.0', '-Infinity').encode()),
                                ('finite', plain.replace('110.0', '1e999').encode()),
                                ('finite', plain.replace('110.0', '9' * 400).encode()),
                                ('finite', plain.replace('110.0', 'false').encode())):
                with self.subTest(command=command, words=words):
                    self.assertIn(words, self.bad(command, '--input', self.file(data)))

    def test_input_that_is_missing(self):
        self.assertIn('cannot be read', self.bad('coverage', '--input', self.file({}) + '.missing'))

    def test_input_that_is_a_directory(self):
        self.bad('coverage', '--input', os.path.dirname(self.file({})))

    def test_input_with_a_null_byte_in_its_name(self):
        self.bad('coverage', '--input', 'a\0b')

    def test_standard_input(self):
        done = self.module('coverage', '--input', '-', '--json', input=json.dumps(dc.PRESETS[GOOD]))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout)['status'], 'PASS')

    def test_an_error_with_json(self):
        code, out, err = self.run_main('coverage', '--preset', 'unknown', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'unknown_preset', 1))

    def test_a_name_that_the_terminal_does_not_have(self):
        raw = io.BytesIO()
        with mock.patch.object(sys, 'stdout', io.TextIOWrapper(raw, encoding='ascii')):
            self.assertEqual(dc.main(['coverage', '--input', self.file({'speakers': [speaker(name='Tür')],
                                                                       'zones': ZONES})]), 0)
            self.assertIn(b'T\\xfcr', raw.getvalue())


def _cli_text(self, command, name):
    report = preset(command, name)
    code, out, err = self.run_main(command, '--preset', name)
    self.assertEqual((code, err), (0 if report['ok'] else 1, ''))
    self.assertIn(f": {report['status']} ({name})", out)
    for item in report['findings']:
        self.assertIn(f"[{item['severity']}] {item['code']}", out)


def _cli_json(self, command, name):
    code, out, err = self.run_main(command, '--preset', name, '--json')
    self.assertEqual((code, err, json.loads(out)), (0 if preset(command, name)['ok'] else 1, '', preset(command, name)))


def _cli_all(self, command):
    code, out, err = self.run_main(command, '--all')
    self.assertEqual((code, err), (1, ''))
    for name in STATUS:
        self.assertRegex(out, rf"(?m)^  {preset(command, name)['status']}  {name}$")


def _cli_all_json(self, command):
    code, out, _ = self.run_main(command, '--all', '--json')
    found = json.loads(out)
    self.assertEqual((code, found['ok'], found['status'], found['applied']), (1, False, 'FAIL', False))
    self.assertEqual(found['reports'], [preset(command, name) for name in STATUS])


for _command in COMMANDS:
    add(CommandLineTests, f'all_{_command}', _cli_all, _command)
    add(CommandLineTests, f'all_json_{_command}', _cli_all_json, _command)
    for _name in (GOOD, WARNED, FAILED, 'unsafe_tweeter_hpf_fail'):
        add(CommandLineTests, f'text_{_command}_{_name}', _cli_text, _command, _name)
        add(CommandLineTests, f'json_{_command}_{_name}', _cli_json, _command, _name)
for _value in ('nan', 'inf', '-inf', '0', '-5', '1e9'):
    add(CommandLineTests, f'diameter_{_value}', lambda self, value: self.assertIn(
        'woofer_diameter_mm:', self.bad('directivity', f'--diameter-mm={value}', '--xo-hz', '1000')), _value)


# ---- a reader that left --------------------------------------------------------------------------
class BrokenPipeTests(Case):
    def test_both_streams(self):
        read, write = os.pipe()
        os.close(read)
        try:
            done = CommandLineTests.module('coverage', '--preset', 'unknown', capture_output=False, stdout=write,
                                           stderr=write)
        finally:
            os.close(write)
        self.assertEqual(done.returncode, 2)

    def test_a_closed_stdout(self):
        for name, code in ((GOOD, 0), (FAILED, 1)):
            with mock.patch.object(dc.sys, 'stdout', None):
                self.assertEqual(dc.main(['coverage', '--preset', name]), code)

    def test_a_stream_without_a_file(self):
        class Gone(io.StringIO):
            def write(self, text):
                raise BrokenPipeError
        for name, code in ((GOOD, 0), (WARNED, 0), (FAILED, 1), ('unknown', 2)):
            error = io.StringIO()
            with mock.patch.object(dc.sys, 'stdout', Gone()), mock.patch.object(dc.sys, 'stderr', error):
                self.assertEqual(dc.main(['coverage', '--preset', name, '--json']), code)
            self.assertEqual(error.getvalue(), '')


def _reader_left(self, code, argv):
    read, write = os.pipe()
    os.close(read)
    try:
        done = CommandLineTests.module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
    finally:
        os.close(write)
    self.assertEqual((done.returncode, done.stderr), (code, ''))


for _code, _argv in ((0, ('--help',)), (0, ('coverage', '--help')), (0, ('optimize-aim', '--help')),
                     (0, ('directivity', '--help')), (0, ('presets', '--help')), (0, ('presets',)),
                     (0, ('presets', '--json')), (1, ('coverage', '--all')), (1, ('coverage', '--all', '--json')),
                     (1, ('directivity', '--all')), (1, ('directivity', '--all', '--json')),
                     (1, ('optimize-aim', '--all')), (1, ('optimize-aim', '--all', '--json')),
                     (2, ('coverage', '--preset', 'unknown', '--json')),
                     (2, ('optimize-aim', '--input', 'missing.json', '--json')),
                     (2, ('directivity', '--diameter-mm', 'nan', '--xo-hz', '1000', '--json'))):
    add(BrokenPipeTests, '_'.join(_argv), _reader_left, _code, _argv)
for _command in COMMANDS:
    for _code, _name in ((0, GOOD), (0, WARNED), (1, FAILED)):
        add(BrokenPipeTests, f'{_command}_{_name}', _reader_left, _code, (_command, '--preset', _name))


# ---- the module ----------------------------------------------------------------------------------
class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        found = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                found |= {item.name.split('.')[0] for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                found.add(node.module.split('.')[0])
        self.assertLessEqual(found, set(sys.stdlib_module_names))
        self.assertFalse(found & {'socket', 'subprocess', 'urllib', 'http', 'random'})

    def test_does_not_read_the_environment(self):
        self.assertIsNone(re.search(r'environ|getenv', self.TEXT))

    def test_no_host_values(self):
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.local\b|\bhw:|://', self.TEXT))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("    'dispersion_coverage_engine.py',\n"), 1)


# ---- the page ------------------------------------------------------------------------------------
class DocumentTests(Case):
    TEXT = (ROOT / 'docs/dispersion-coverage-engine.md').read_text(encoding='utf-8')

    def test_every_output_is_that_of_its_command(self):
        # A command, perhaps with a here-document, and the output below it. Nothing is run by a shell.
        blocks = re.findall(r'```sh\npython3 -m garage_audio\.dispersion_coverage_engine ([^\n]*)\n'
                            r'(?:([^`]*)\nEOF\n)?```\n\n```text\n(.*?)\n```', self.TEXT, re.S)
        self.assertEqual(len(blocks), 10)
        self.assertEqual({line.split()[0] for line, _, _ in blocks}, {'presets', *COMMANDS})
        for line, data, wanted in blocks:
            with self.subTest(line):
                line, _, with_code = line.partition('; echo')
                argv = line.partition(' <<')[0].split()
                with mock.patch.object(dc.sys, 'stdin', io.TextIOWrapper(io.BytesIO(data.encode()))):
                    code, out, _ = CommandLineTests.run_main(*argv)
                self.assertEqual(out + (f'exit {code}\n' if with_code else ''), wanted + '\n')

    def test_the_python_example(self):
        code, wanted = re.search(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.S).groups()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, 'example', 'exec'), {})
        self.assertEqual(out.getvalue(), wanted)

    def test_the_table_of_ka(self):
        rows = re.findall(r'^\| (\d+) mm \| [\d.]+ inch \| (\d+) Hz \|$', self.TEXT, re.M)
        self.assertEqual(len(rows), 7)
        for size, freq in rows:
            self.assertAlmostEqual(dc.ka_value(int(size), int(freq)), 2, places=2)

    def test_every_field_code_and_preset_is_there(self):
        for cls in (dc.Speaker, dc.Zone, dc.EqBand):
            for name in cls.__dataclass_fields__:
                self.assertIn(f'`{name}`', self.TEXT)
        for name in (*STATUS, *re.findall(r"'([A-Z_]+_(?:FAIL|WARN|FORBIDDEN))'", ModuleTests.TEXT)):
            self.assertIn(name, self.TEXT)


if __name__ == '__main__':
    unittest.main()
