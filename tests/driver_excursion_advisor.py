"""The driver excursion advisor: validation, piston, port, voice coil, protection, audit and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers are
worked out here from the formulas, not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/driver_excursion_advisor.py.
"""
import ast
import contextlib
import io
import itertools
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import driver_excursion_advisor as dx

MODULE = ROOT / 'garage_audio/driver_excursion_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)  # None is "not given"
NOT_POSITIVE = (0, 0.0, -0.0, -1, -1e-9)
NOT_NAMES = (0, 1, True, '', 'unknown', 'Sealed', [], ['ported'], {}, NAN, b'ported')
DOUBLE_DB = 20 * math.log10(2)

# Typed in here on their own.
RHO, P_REF = 1.204, 2e-5
PRESETS = {'bookshelf_6_5_45hz_no_hpf': 'fail', 'bookshelf_6_5_80hz_hpf': 'pass', 'sub_12_ported_3in_port': 'warn',
           'sub_12_ported_4in_port': 'pass'}
ALPHAS = {'copper': 0.00393, 'aluminum': 0.00403}

SEALED = {'enclosure': 'sealed', 'sd_cm2': 480, 'xmax_mm': 14, 'target_spl_db': 95, 'frequency_hz': 30,
          'continuous_power_w': 50, 'rated_power_w': 300}
PORTED = {**SEALED, 'enclosure': 'ported', 'fb_hz': 28, 'port_area_cm2': 80}
ARGS = ('--enclosure', 'sealed', '--sd', '480', '--xmax', '14', '--spl', '95', '--frequency', '30', '--power', '50',
        '--rated-power', '300')
PORT_ARGS = ('--enclosure', 'ported', *ARGS[2:], '--fb', '28', '--port-area', '80')
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'inputs', 'excursion',
               'port_velocity', 'thermal', 'safe_max_spl_db', 'spl_limits_db', 'limited_by', 'protection', 'checks',
               'findings', 'recommendations', 'warnings', 'violations', 'assumptions', 'safety_note'}


def sealed(**changes):
    return dx.audit_driver_stress(**{**SEALED, **changes})


def ported(**changes):
    return dx.audit_driver_stress(**{**PORTED, **changes})


def excursion(spl, frequency, sd, angle=2 * math.pi):
    """mm, on its own: the volume acceleration of a point source gives the pressure."""
    peak_pa = P_REF * 10 ** (spl / 20) * math.sqrt(2)
    volume_acceleration = peak_pa * angle / RHO
    return volume_acceleration / (sd / 1e4) / (2 * math.pi * frequency) ** 2 * 1e3


def check(report, name):
    return next(item['status'] for item in report['checks'] if item['name'] == name)


def advice(report):
    return ' '.join(report['recommendations'])


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = dx.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        """The call raises the ValueError of the module, and its message starts with the parameter."""
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, dx.DriverExcursionAdvisorError)
        self.assertTrue(str(caught.exception).startswith(f'{name}:'), str(caught.exception))
        return caught.exception

    def refuses_all(self, name, function, values):
        for value in values:
            with self.subTest(value=repr(value)[:40]):
                self.refused(name, function, value)

    def rising(self, values):
        self.assertEqual(values, sorted(values))
        self.assertEqual(len(set(values)), len(values))

    def close(self, value, expected, relative=1e-9):
        self.assertTrue(math.isclose(value, expected, rel_tol=relative), f'{value} is not {expected}')


class PistonAreaTests(Case):
    def area(self, inches, fraction):
        return math.pi * (inches * 2.54 * fraction / 2) ** 2

    def test_small_drivers(self):
        for inches in (3, 4, 5.25, 6.5, 8):
            self.close(dx.piston_area(inches), self.area(inches, 0.80))

    def test_medium_drivers(self):
        for inches in (8.01, 10, 12, 14):
            self.close(dx.piston_area(inches), self.area(inches, 0.82))

    def test_large_drivers(self):
        for inches in (14.01, 15, 18, 21):
            self.close(dx.piston_area(inches), self.area(inches, 0.85))

    def test_near_typical_data_sheets(self):
        for inches, sd in ((6.5, 135), (8, 215), (10, 340), (12, 480), (15, 855), (18, 1180)):
            with self.subTest(inches=inches):
                self.assertLess(abs(dx.piston_area(inches) / sd - 1), 0.06)

    def test_rises_with_the_diameter(self):
        self.rising([dx.piston_area(inches / 4) for inches in range(4, 100)])

    def test_validated(self):
        self.refuses_all('nominal_diameter_in', dx.piston_area, (*NOT_NUMBERS, *NOT_POSITIVE, None, 35))

    def test_limits_are_inclusive(self):
        self.assertGreater(dx.piston_area(0.5), 0)
        self.assertGreater(dx.piston_area(34), 0)


class ExcursionTests(Case):
    def test_against_the_volume_acceleration(self):
        for spl, frequency, sd in itertools.product((70, 94, 100, 115), (20, 25, 50, 120), (135, 480, 1180)):
            with self.subTest(spl=spl, frequency=frequency, sd=sd):
                self.close(dx.excursion_for_spl(spl, frequency, sd), excursion(spl, frequency, sd))

    def test_free_field_against_the_volume_acceleration(self):
        self.close(dx.excursion_for_spl(100, 25, 480, 'free_field'), excursion(100, 25, 480, 4 * math.pi))

    def test_the_formula_in_the_docstring(self):
        x = dx.excursion_for_spl(100, 25, 480) / 1000
        p_rms = RHO * (2 * math.pi * 25) ** 2 * 0.048 * x / (2 * math.pi * math.sqrt(2))
        self.close(p_rms, 2.0)

    def test_12_inch_sub_at_25_hz(self):
        self.assertAlmostEqual(dx.excursion_for_spl(100, 25, 480), 12.46, 2)

    def test_12_inch_sub_from_its_nominal_diameter(self):
        self.assertTrue(8 < dx.excursion_for_spl(100, 25, dx.piston_area(12)) < 16)

    def test_half_the_frequency_takes_four_times(self):
        for frequency in (20, 37, 100, 500):
            self.close(dx.excursion_for_spl(95, frequency / 2, 480), 4 * dx.excursion_for_spl(95, frequency, 480))

    def test_6_db_more_takes_twice(self):
        for spl in (60, 90, 120):
            self.close(dx.excursion_for_spl(spl + DOUBLE_DB, 30, 480), 2 * dx.excursion_for_spl(spl, 30, 480))

    def test_20_db_more_takes_ten_times(self):
        self.close(dx.excursion_for_spl(110, 30, 480), 10 * dx.excursion_for_spl(90, 30, 480))

    def test_free_field_takes_twice_half_space(self):
        self.close(dx.excursion_for_spl(95, 30, 480, 'free_field'), 2 * dx.excursion_for_spl(95, 30, 480, 'half_space'))

    def test_twice_the_area_takes_half(self):
        self.close(dx.excursion_for_spl(95, 30, 960), dx.excursion_for_spl(95, 30, 480) / 2)

    def test_half_space_is_the_default(self):
        self.assertEqual(dx.excursion_for_spl(95, 30, 480), dx.excursion_for_spl(95, 30, 480, 'half_space'))

    def test_back_to_the_level(self):
        for spl, frequency, loading in itertools.product((60, 95, 130), (15, 60), ('half_space', 'free_field')):
            x = dx.excursion_for_spl(spl, frequency, 480, loading)
            self.assertAlmostEqual(dx.spl_for_excursion(x, frequency, 480, loading), spl, 9)

    def test_level_of_10_mm(self):
        # 1.204 * (2 pi 30)^2 * 0.048 * 0.01 / (2 pi sqrt 2) = 2.3109 Pa
        self.assertAlmostEqual(dx.spl_for_excursion(10, 30, 480), 101.255, 2)

    def test_level_rises_12_db_per_octave(self):
        self.assertAlmostEqual(dx.spl_for_excursion(5, 60, 480) - dx.spl_for_excursion(5, 30, 480), 2 * DOUBLE_DB, 9)

    def test_level_rises_with_excursion(self):
        self.rising([dx.spl_for_excursion(x, 30, 480) for x in (0.1, 1, 5, 20)])

    def test_level_is_validated(self):
        self.refuses_all('target_spl_db', lambda v: dx.excursion_for_spl(v, 30, 480), (*NOT_NUMBERS, None, 0, -5, 161))

    def test_frequency_is_validated(self):
        self.refuses_all('frequency_hz', lambda v: dx.excursion_for_spl(95, v, 480),
                         (*NOT_NUMBERS, *NOT_POSITIVE, None, 4.9, 501))

    def test_area_is_validated(self):
        self.refuses_all('sd_cm2', lambda v: dx.excursion_for_spl(95, 30, v),
                         (*NOT_NUMBERS, *NOT_POSITIVE, None, 0.4, 10001))

    def test_loading_is_validated(self):
        self.refuses_all('loading', lambda v: dx.excursion_for_spl(95, 30, 480, v), (*NOT_NAMES, None))

    def test_excursion_is_validated(self):
        self.refuses_all('x_peak_mm', lambda v: dx.spl_for_excursion(v, 30, 480), (*NOT_NUMBERS, *NOT_POSITIVE, None))


class PortTests(Case):
    def test_speed_of_sound(self):
        for celsius, expected in ((0, 331.3), (20, 343.2), (40, 354.7), (-20, 318.9)):
            self.assertAlmostEqual(dx.speed_of_sound(celsius), expected, 0)

    def test_speed_of_sound_from_the_absolute_temperature(self):
        self.close(dx.speed_of_sound(35), 331.3 * math.sqrt(308.15 / 273.15))

    def test_speed_of_sound_default_is_20_c(self):
        self.assertEqual(dx.speed_of_sound(), dx.speed_of_sound(20))

    def test_speed_of_sound_rises_with_the_temperature(self):
        self.rising([dx.speed_of_sound(celsius) for celsius in range(-40, 81, 10)])

    def test_speed_of_sound_is_validated(self):
        self.refuses_all('ambient_c', dx.speed_of_sound, (*NOT_NUMBERS, None, -41, 81))

    def test_area_of_a_port(self):
        self.close(dx.port_area(100), math.pi * 25)

    def test_area_of_more_ports(self):
        for count in range(1, 17):
            self.close(dx.port_area(76.2, count), count * math.pi * 3.81 ** 2)

    def test_twice_the_diameter_is_four_times_the_area(self):
        self.close(dx.port_area(150), 4 * dx.port_area(75))

    def test_diameter_is_validated(self):
        self.refuses_all('port_diameter_mm', dx.port_area, (*NOT_NUMBERS, *NOT_POSITIVE, None, 4.9, 1001))

    def test_count_is_validated(self):
        self.refuses_all('port_count', lambda v: dx.port_area(100, v), (*NOT_NUMBERS, *NOT_POSITIVE, None, 1.0, 17))

    def test_velocity(self):
        # 480 cm^2 * 10 mm = 480 cm^3 through 48 cm^2 is a stroke of 0.1 m
        self.close(dx.port_air_velocity(10, 480, 30, 48), 0.1 * 2 * math.pi * 30)

    def test_velocity_is_proportional(self):
        base = dx.port_air_velocity(10, 480, 30, 80)
        self.close(dx.port_air_velocity(20, 480, 30, 80), 2 * base)
        self.close(dx.port_air_velocity(10, 960, 30, 80), 2 * base)
        self.close(dx.port_air_velocity(10, 480, 60, 80), 2 * base)
        self.close(dx.port_air_velocity(10, 480, 30, 160), base / 2)

    def test_velocity_is_validated(self):
        valid = {'x_peak_mm': 10, 'sd_cm2': 480, 'fb_hz': 30, 'port_area_cm2': 80}
        for name in valid:
            self.refuses_all(name, lambda v, n=name: dx.port_air_velocity(**{**valid, n: v}),
                             (*NOT_NUMBERS, *NOT_POSITIVE, None))

    def test_recommended_area_is_at_the_limit(self):
        self.close(dx.port_air_velocity(10, 480, 30, dx.recommend_port(10, 480, 30)['min_area_cm2']), 17, 1e-6)

    def test_recommended_ports_are_below_the_limit(self):
        for x, fb in itertools.product((0.5, 3, 11.3, 25), (20, 33, 60)):
            for option in dx.recommend_port(x, 480, fb)['options']:
                with self.subTest(x=x, fb=fb, option=option):
                    area = dx.port_area(option['min_diameter_mm'], option['count'])
                    self.assertLess(dx.port_air_velocity(x, 480, fb, area), 17)

    def test_recommended_ports_are_the_smallest(self):
        for option in dx.recommend_port(11.3, 480, 33)['options']:
            area = dx.port_area(option['min_diameter_mm'] - 1.1, option['count'])
            self.assertGreater(dx.port_air_velocity(11.3, 480, 33, area), 17)

    def test_an_exact_size_gets_the_next_one(self):
        x = 17 / (2 * math.pi * 30 * 480 / dx.port_area(100)) * 1000
        self.assertEqual(dx.recommend_port(x, 480, 30)['options'][0]['min_diameter_mm'], 101)

    def test_more_ports_are_smaller(self):
        options = dx.recommend_port(10, 480, 30)['options']
        self.assertEqual([option['count'] for option in options], [1, 2, 3, 4])
        self.rising([option['min_diameter_mm'] for option in options][::-1])

    def test_diameter_in_inch(self):
        option = dx.recommend_port(10, 480, 30)['options'][0]
        self.assertAlmostEqual(option['min_diameter_in'] * 25.4, option['min_diameter_mm'], delta=0.13)

    def test_minimum_count(self):
        count = dx.recommend_port(10, 480, 30, port_diameter_mm=50)['min_count']
        self.assertLess(dx.port_air_velocity(10, 480, 30, dx.port_area(50, count)), 17)
        self.assertGreater(dx.port_air_velocity(10, 480, 30, dx.port_area(50, count - 1)), 17)

    def test_no_minimum_count_without_a_diameter(self):
        self.assertIsNone(dx.recommend_port(10, 480, 30)['min_count'])

    def test_the_mach_limit_counts_in_the_cold(self):
        cold = dx.recommend_port(10, 480, 30, -20)
        self.assertAlmostEqual(cold['max_velocity_mps'], 0.05 * 331.3 * math.sqrt(253.15 / 273.15), 6)
        self.assertGreater(cold['min_area_cm2'], dx.recommend_port(10, 480, 30)['min_area_cm2'])


class CoilTests(Case):
    def test_rise_at_the_rated_power(self):
        self.close(dx.coil_temperature(300, 300), 170)

    def test_rise_is_proportional(self):
        for share in (0.1, 0.25, 0.5, 0.8, 1.5):
            self.close(dx.coil_temperature(200 * share, 200, 30), 30 + 150 * share)

    def test_stated_rise(self):
        self.close(dx.coil_temperature(50, 100, 25, 200), 125)

    def test_resistance(self):
        for (material, alpha), celsius in itertools.product(ALPHAS.items(), (-20, 20, 70, 170, 200)):
            self.close(dx.resistance_ratio(celsius, material), 1 + alpha * (celsius - 20))

    def test_no_change_at_20_c(self):
        self.assertEqual(dx.resistance_ratio(20), 1)
        self.assertEqual(dx.power_compression(20), 0)

    def test_compression(self):
        for (material, alpha), celsius in itertools.product(ALPHAS.items(), (50, 120, 170, 250)):
            self.close(dx.power_compression(celsius, material), 10 * math.log10(1 + alpha * (celsius - 20)))

    def test_compression_of_a_known_case(self):
        self.assertAlmostEqual(dx.power_compression(170), 2.0127, 3)

    def test_a_cold_coil_has_a_negative_loss(self):
        self.assertLess(dx.power_compression(-20), 0)

    def test_aluminum_loses_more(self):
        self.assertGreater(dx.power_compression(150, 'aluminum'), dx.power_compression(150, 'copper'))

    def test_copper_is_the_default(self):
        self.assertEqual(dx.power_compression(150), dx.power_compression(150, 'copper'))

    def test_rises_with_the_power(self):
        self.rising([dx.power_compression(dx.coil_temperature(watts, 300)) for watts in (1, 10, 100, 300, 600)])

    def test_rises_with_the_ambient_temperature(self):
        self.rising([dx.power_compression(dx.coil_temperature(100, 300, celsius)) for celsius in (-40, 0, 20, 45, 80)])

    def test_a_higher_rating_stays_cooler(self):
        self.rising([dx.coil_temperature(100, rated) for rated in (800, 400, 200, 100)])

    def test_coil_temperature_is_validated(self):
        for name, low, high in (('continuous_power_w', 0.009, 20001), ('rated_power_w', 0.009, 20001)):
            valid = {'continuous_power_w': 50, 'rated_power_w': 100}
            self.refuses_all(name, lambda v, n=name: dx.coil_temperature(**{**valid, n: v}),
                             (*NOT_NUMBERS, *NOT_POSITIVE, None, low, high))

    def test_ambient_is_validated(self):
        self.refuses_all('ambient_c', lambda v: dx.coil_temperature(50, 100, v), (*NOT_NUMBERS, None, -40.1, 80.1))

    def test_stated_rise_is_validated(self):
        self.refuses_all('rated_coil_rise_c', lambda v: dx.coil_temperature(50, 100, 20, v),
                         (*NOT_NUMBERS, *NOT_POSITIVE, None, 49, 251))

    def test_material_is_validated(self):
        self.refuses_all('coil_material', lambda v: dx.power_compression(100, v), (*NOT_NAMES, None, 'silver'))

    def test_coil_is_validated(self):
        self.refuses_all('coil_c', dx.resistance_ratio, (*NOT_NUMBERS, None, -41))


class LimiterTests(Case):
    def test_clamp_keeps_what_is_inside(self):
        for value in (-12, -11.9, -6, -1, -0.1):
            self.assertEqual(dx.clamp_limiter(value), value)

    def test_clamp_from_above(self):
        for value in (-0.0999, -0.0, 0, 3, 100):
            self.assertEqual(dx.clamp_limiter(value), -0.1)

    def test_clamp_from_below(self):
        for value in (-12.001, -20, -1000):
            self.assertEqual(dx.clamp_limiter(value), -12)

    def test_clamp_is_validated(self):
        self.refuses_all('limiter_dbfs', dx.clamp_limiter, (*NOT_NUMBERS, None))

    def test_assert_keeps_what_is_inside(self):
        for value in (-12, -12.0, -3, -0.1):
            self.assertEqual(dx.assert_limiter(value), value)
            self.assertIs(type(dx.assert_limiter(value)), float)

    def test_assert_refuses_what_is_outside(self):
        for value in (-12.0001, -0.0999, 0, 1, *NOT_NUMBERS, None):
            with self.subTest(value=repr(value)[:40]):
                self.assertEqual(self.refused('limiter_dbfs', dx.assert_limiter, value).code, 'unsafe_limiter')

    def test_default_is_minus_1(self):
        self.assertEqual(sealed()['protection']['limiter_dbfs'], -1)

    def test_lowered_by_the_excess(self):
        report = sealed(target_spl_db=106)
        self.assertAlmostEqual(report['protection']['limiter_dbfs'], -1 - (106 - report['safe_max_spl_db']), 6)
        self.assertTrue(report['protection']['limiter_sufficient'])

    def test_far_too_loud_is_clamped_and_said(self):
        report = sealed(target_spl_db=130)
        self.assertEqual(report['protection']['limiter_dbfs'], -12)
        self.assertFalse(report['protection']['limiter_sufficient'])
        self.assertIn('amplifier down', advice(report))

    def test_always_in_the_range(self):
        for spl, frequency, xmax, power in itertools.product(range(40, 161, 8), (5, 30, 500), (0.1, 5, 100),
                                                             (0.01, 300, 20000)):
            for report in (sealed(target_spl_db=spl, frequency_hz=frequency, xmax_mm=xmax, continuous_power_w=power),
                           ported(target_spl_db=spl, frequency_hz=frequency, xmax_mm=xmax, continuous_power_w=power)):
                limiter = report['protection']['limiter_dbfs']
                self.assertTrue(-12 <= limiter <= -0.1, limiter)
                self.assertEqual(report['protection']['filters']['driver_limiter']['parameters']['clip_limit'], limiter)

    def test_always_in_the_range_for_presets(self):
        for name in PRESETS:
            self.assertTrue(-12 <= dx.audit_driver_stress(preset=name)['protection']['limiter_dbfs'] <= -0.1)


class HighpassTests(Case):
    def test_ported_is_08_of_the_tuning(self):
        for fb in (25, 28, 40, 55):
            self.assertAlmostEqual(dx.recommend_highpass(0.5, 14, 30, 'ported', fb), 0.8 * fb, 6)

    def test_sealed_is_20_hz(self):
        self.assertEqual(dx.recommend_highpass(0.5, 14, 30, 'sealed'), 20)

    def test_excursion_raises_it(self):
        for enclosure, fb in (('sealed', None), ('ported', 28)):
            # four times 80 % of Xmax needs twice the frequency
            self.assertAlmostEqual(dx.recommend_highpass(4 * 0.8 * 14, 14, 30, enclosure, fb), 60, 6)

    def test_the_level_is_safe_from_there_on(self):
        for spl, frequency in itertools.product((90, 100, 108, 115), (20, 30, 60)):
            report = ported(target_spl_db=spl, frequency_hz=frequency)
            self.assertLessEqual(excursion(spl, report['protection']['highpass_hz'], 480), 0.8 * 14 * (1 + 1e-6))

    def test_it_does_not_depend_on_the_audited_frequency(self):
        low, high = (dx.audit_driver_stress(preset=name)['protection']['highpass_hz']
                     for name in ('bookshelf_6_5_45hz_no_hpf', 'bookshelf_6_5_80hz_hpf'))
        self.assertEqual(low, high)
        self.assertGreater(high, 45)

    def test_500_hz_at_most(self):
        self.assertEqual(sealed(target_spl_db=160)['protection']['highpass_hz'], 500)

    def test_rounded_up(self):
        self.assertAlmostEqual(dx.recommend_highpass(0.5, 14, 30, 'ported', 28.03), 22.5, 6)

    def test_rises_with_the_level(self):
        self.rising([sealed(target_spl_db=spl)['protection']['highpass_hz'] for spl in (100, 105, 110, 115)])

    def test_ported_needs_the_tuning(self):
        self.assertEqual(self.refused('fb_hz', dx.recommend_highpass, 1, 14, 30, 'ported').code, 'missing_field')

    def test_validated(self):
        valid = {'x_peak_mm': 5, 'xmax_mm': 14, 'frequency_hz': 30, 'enclosure': 'ported', 'fb_hz': 28}
        for name in ('x_peak_mm', 'xmax_mm', 'frequency_hz', 'fb_hz'):
            self.refuses_all(name, lambda v, n=name: dx.recommend_highpass(**{**valid, n: v}),
                             (*NOT_NUMBERS, *NOT_POSITIVE, None))
        self.refuses_all('enclosure', lambda v: dx.recommend_highpass(**{**valid, 'enclosure': v}), NOT_NAMES)

    def test_filters(self):
        protection = ported()['protection']
        self.assertEqual(protection['filters'], {
            'driver_highpass': {'type': 'BiquadCombo', 'parameters': {
                'type': 'ButterworthHighpass', 'freq': protection['highpass_hz'], 'order': 4}},
            'driver_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}}})


class ValidationTests(Case):
    """Every argument of the audit."""

    def numbers(self, name, *outside, base=SEALED):
        self.refuses_all(name, lambda v: dx.audit_driver_stress(**{**base, name: v}), (*NOT_NUMBERS, *outside))

    def missing(self, name, base=SEALED):
        error = self.refused(name, dx.audit_driver_stress, **{**base, name: None})
        self.assertEqual(error.code, 'missing_field')

    def test_sd(self):
        self.numbers('sd_cm2', *NOT_POSITIVE, 0.49, 10001)

    def test_nominal_diameter(self):
        self.numbers('nominal_diameter_in', *NOT_POSITIVE, 0.4, 35, base={**SEALED, 'sd_cm2': None})

    def test_xmax(self):
        self.numbers('xmax_mm', *NOT_POSITIVE, 0.09, 101)

    def test_xmech(self):
        self.numbers('xmech_mm', *NOT_POSITIVE, 201)

    def test_target_spl(self):
        self.numbers('target_spl_db', 39, 161, -10)

    def test_frequency(self):
        self.numbers('frequency_hz', *NOT_POSITIVE, 4.9, 501)

    def test_continuous_power(self):
        self.numbers('continuous_power_w', *NOT_POSITIVE, 20001)

    def test_rated_power(self):
        self.numbers('rated_power_w', *NOT_POSITIVE, 20001)

    def test_ambient(self):
        self.numbers('ambient_c', -41, 81)

    def test_coil_rise(self):
        self.numbers('rated_coil_rise_c', *NOT_POSITIVE, 49, 251)

    def test_fb(self):
        self.numbers('fb_hz', *NOT_POSITIVE, 4, 201, base=PORTED)

    def test_port_area(self):
        self.numbers('port_area_cm2', *NOT_POSITIVE, 10001, base=PORTED)

    def test_port_diameter(self):
        self.numbers('port_diameter_mm', *NOT_POSITIVE, 4, 1001, base={**PORTED, 'port_area_cm2': None})

    def test_port_count(self):
        self.numbers('port_count', *NOT_POSITIVE, 1.0, 1.5, 17,
                     base={**PORTED, 'port_area_cm2': None, 'port_diameter_mm': 100})

    def test_enclosure(self):
        self.refuses_all('enclosure', lambda v: sealed(enclosure=v), (*NOT_NAMES, 'horn'))

    def test_loading(self):
        self.refuses_all('loading', lambda v: sealed(loading=v), (*NOT_NAMES, 'quarter_space'))

    def test_coil_material(self):
        self.refuses_all('coil_material', lambda v: sealed(coil_material=v), (*NOT_NAMES, 'aluminium'))

    def test_preset(self):
        self.refuses_all('preset', lambda v: dx.audit_driver_stress(preset=v), NOT_NAMES)

    def test_xmech_below_xmax(self):
        for xmech in (13.999, 5, 0.1):
            self.assertIn('xmax_mm', str(self.refused('xmech_mm', sealed, xmech_mm=xmech)))

    def test_xmech_equal_to_xmax(self):
        self.assertEqual(sealed(xmech_mm=14)['excursion']['xmech_mm'], 14)

    def test_required_values(self):
        for name in SEALED:
            with self.subTest(name=name):
                self.missing(name)

    def test_required_values_of_ported(self):
        for name in ('fb_hz', 'port_area_cm2'):
            with self.subTest(name=name):
                self.missing(name, PORTED)

    def test_nothing_given(self):
        self.refused('enclosure', dx.audit_driver_stress)

    def test_count_without_a_diameter(self):
        self.refused('port_area_cm2', ported, port_area_cm2=None, port_count=2)

    def test_sd_and_diameter_conflict(self):
        self.assertEqual(self.refused('nominal_diameter_in', sealed, nominal_diameter_in=12).code, 'conflict')

    def test_port_area_and_diameter_conflict(self):
        self.assertEqual(self.refused('port_diameter_mm', ported, port_diameter_mm=100).code, 'conflict')
        self.assertEqual(self.refused('port_count', ported, port_count=2).code, 'conflict')

    def test_sealed_takes_no_port(self):
        for name, value in (('fb_hz', 28), ('port_area_cm2', 80), ('port_diameter_mm', 100), ('port_count', 1)):
            self.assertEqual(self.refused(name, sealed, **{name: value}).code, 'conflict')

    def test_only_keywords(self):
        with self.assertRaises(TypeError):
            dx.audit_driver_stress('sub_12_ported_3in_port')

    def test_unknown_keyword(self):
        with self.assertRaises(TypeError):
            sealed(colour='red')

    def test_the_error_is_a_value_error_with_a_payload(self):
        error = self.refused('xmax_mm', sealed, xmax_mm=-1)
        self.assertEqual(dx.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_the_corners_of_all_limits(self):
        limits = {name: dx.LIMITS[name][:2] for name in ('sd_cm2', 'xmax_mm', 'target_spl_db', 'frequency_hz',
                                                        'continuous_power_w', 'rated_power_w', 'fb_hz')}
        for corner in itertools.product(*limits.values()):
            for port in ({'port_diameter_mm': 5}, {'port_diameter_mm': 1000, 'port_count': 16}):
                report = dx.audit_driver_stress(enclosure='ported', **dict(zip(limits, corner)), **port)
                json.dumps(report, allow_nan=False)
                self.assertTrue(-12 <= report['protection']['limiter_dbfs'] <= -0.1)


class AuditExcursionTests(Case):
    def at(self, share, **changes):
        """The audit at this share of an Xmax of 14 mm."""
        return sealed(target_spl_db=dx.spl_for_excursion(14 * share, 30, 480), **changes)

    def test_values(self):
        part, x = sealed(xmech_mm=20)['excursion'], excursion(95, 30, 480)
        self.assertAlmostEqual(part['x_peak_mm'], x, 5)
        self.assertAlmostEqual(part['xmax_utilization_pct'], 100 * x / 14, 5)
        self.assertAlmostEqual(part['xmech_utilization_pct'], 100 * x / 20, 5)

    def test_xmax_limited_level(self):
        level = sealed()['excursion']['xmax_limited_spl_db']
        self.assertAlmostEqual(excursion(level, 30, 480), 14, 5)

    def test_low_excursion_passes(self):
        self.assertEqual(check(self.at(0.5), 'excursion'), 'pass')

    def test_just_below_80_percent_passes(self):
        self.assertEqual(check(self.at(0.7999), 'excursion'), 'pass')

    def test_80_percent_warns(self):
        report = self.at(0.8)
        self.assertEqual((check(report, 'excursion'), report['ok']), ('warn', True))

    def test_100_percent_warns(self):
        self.assertEqual(check(self.at(1), 'excursion'), 'warn')

    def test_above_100_percent_fails(self):
        report = self.at(1.0001)
        self.assertEqual((check(report, 'excursion'), report['status'], report['ok']), ('fail', 'fail', False))

    def test_xmech(self):
        for share, expected in ((1, 'pass'), (20 / 14, 'pass'), (20.01 / 14, 'fail')):
            self.assertEqual(check(self.at(share, xmech_mm=20), 'mechanical_limit'), expected)

    def test_without_xmech(self):
        report = sealed()
        self.assertIsNone(report['excursion']['xmech_mm'])
        self.assertIsNone(report['excursion']['xmech_utilization_pct'])
        self.assertNotIn('mechanical_limit', [item['name'] for item in report['checks']])

    def test_half_the_frequency(self):
        self.assertAlmostEqual(sealed(frequency_hz=15)['excursion']['x_peak_mm'],
                               4 * sealed()['excursion']['x_peak_mm'], 4)

    def test_6_db_more(self):
        self.assertAlmostEqual(sealed(target_spl_db=95 + DOUBLE_DB)['excursion']['x_peak_mm'],
                               2 * sealed()['excursion']['x_peak_mm'], 4)

    def test_loading(self):
        self.assertAlmostEqual(sealed(loading='free_field')['excursion']['x_peak_mm'],
                               2 * sealed()['excursion']['x_peak_mm'], 4)
        self.assertEqual(sealed()['inputs']['loading'], 'half_space')

    def test_nominal_diameter(self):
        part = sealed(sd_cm2=None, nominal_diameter_in=12)['excursion']
        self.assertAlmostEqual(part['sd_cm2'], math.pi * (12 * 2.54 * 0.82 / 2) ** 2, 5)
        self.assertEqual(part['sd_source'], 'nominal_diameter_in')
        self.assertEqual(sealed()['excursion']['sd_source'], 'sd_cm2')


class AuditPortTests(Case):
    def at(self, velocity, ambient=20, **changes):
        """The audit with a port that has this air velocity."""
        area = 2 * math.pi * 28 * excursion(95, 30, 480) / 1000 * 480 / velocity
        return ported(port_area_cm2=area, ambient_c=ambient, **changes)

    def test_values(self):
        part = ported()['port_velocity']
        velocity = 2 * math.pi * 28 * 0.048 * excursion(95, 30, 480) / 1000 / 0.008
        self.assertAlmostEqual(part['peak_velocity_mps'], velocity, 5)
        self.assertAlmostEqual(part['mach'], velocity / (331.3 * math.sqrt(293.15 / 273.15)), 5)

    def test_sealed_has_none(self):
        report = sealed()
        self.assertIsNone(report['port_velocity'])
        self.assertIsNone(report['spl_limits_db']['port_velocity'])
        self.assertFalse({'port_velocity', 'tuning'} & {item['name'] for item in report['checks']})

    def test_just_below_17_passes(self):
        self.assertEqual(check(self.at(16.999), 'port_velocity'), 'pass')

    def test_17_warns(self):
        report = self.at(17)
        self.assertEqual((check(report, 'port_velocity'), report['ok']), ('warn', True))
        self.assertLess(report['port_velocity']['mach'], 0.05)

    def test_just_below_34_warns(self):
        self.assertEqual(check(self.at(33.999), 'port_velocity'), 'warn')

    def test_34_fails(self):
        report = self.at(34)
        self.assertEqual((check(report, 'port_velocity'), report['ok']), ('fail', False))
        self.assertLess(report['port_velocity']['mach'], 0.10)

    def test_mach_005_warns_in_the_cold(self):
        limit = 0.05 * 331.3                # 16.6 m/s at 0 C
        self.assertEqual(check(self.at(limit + 0.001, 0), 'port_velocity'), 'warn')
        self.assertEqual(check(self.at(limit - 0.001, 0), 'port_velocity'), 'pass')

    def test_mach_010_fails_in_the_cold(self):
        limit = 0.10 * 331.3
        self.assertEqual(check(self.at(limit + 0.001, 0), 'port_velocity'), 'fail')
        self.assertEqual(check(self.at(limit - 0.001, 0), 'port_velocity'), 'warn')

    def test_a_larger_port_lowers_mach(self):
        machs = [ported(port_area_cm2=area)['port_velocity']['mach'] for area in (320, 160, 80, 40, 20)]
        self.rising(machs)

    def test_a_larger_diameter_or_count_lowers_mach(self):
        def mach(diameter, count):
            return ported(port_area_cm2=None, port_diameter_mm=diameter, port_count=count)['port_velocity']['mach']
        self.assertLess(mach(100, 1), mach(75, 1))
        self.assertAlmostEqual(mach(75, 2), mach(75, 1) / 2, 5)

    def test_hot_air_lowers_mach(self):
        self.assertLess(ported(ambient_c=45)['port_velocity']['mach'], ported(ambient_c=0)['port_velocity']['mach'])

    def test_area_and_diameter_agree(self):
        by_area = ported(port_area_cm2=math.pi * 25)['port_velocity']
        by_diameter = ported(port_area_cm2=None, port_diameter_mm=100)['port_velocity']
        self.assertAlmostEqual(by_area['peak_velocity_mps'], by_diameter['peak_velocity_mps'], 5)
        self.assertEqual((by_diameter['port_diameter_mm'], by_diameter['port_count']), (100, 1))
        self.assertEqual((by_area['port_diameter_mm'], by_area['port_count']), (None, None))

    def test_the_recommended_port_passes(self):
        for ambient in (-20, 20, 45):
            report = self.at(40, ambient)
            for option in report['port_velocity']['recommended_port']['options']:
                better = ported(port_area_cm2=None, port_diameter_mm=option['min_diameter_mm'],
                                port_count=option['count'], ambient_c=ambient)
                self.assertEqual(check(better, 'port_velocity'), 'pass')

    def test_the_recommended_count_passes(self):
        changes = {'port_area_cm2': None, 'port_diameter_mm': 40, 'target_spl_db': 100}
        report = ported(**changes)
        self.assertEqual(check(report, 'port_velocity'), 'fail')
        count = report['port_velocity']['recommended_port']['min_count']
        self.assertEqual(check(ported(**changes, port_count=count), 'port_velocity'), 'pass')

    def test_the_advice_names_the_port(self):
        report = self.at(20)
        diameter = report['port_velocity']['recommended_port']['options'][0]['min_diameter_mm']
        self.assertIn(f'one of {diameter:g} mm', advice(report))

    def test_below_the_tuning_the_port_moves_more(self):
        # In a lossless ported box the port moves (Fb / f)^2 of the air that gives the level.
        for frequency in (22, 24, 27.9):
            with self.subTest(frequency=frequency):
                metres = excursion(95, frequency, 480) / 1000 * (28 / frequency) ** 2
                velocity = 2 * math.pi * frequency * metres * 0.048 / 0.008
                part = ported(frequency_hz=frequency)['port_velocity']
                self.assertAlmostEqual(part['peak_velocity_mps'], velocity, 5)

    def test_never_below_the_velocity_of_a_lossless_box(self):
        for frequency in (23, 28, 35, 60):
            metres = excursion(95, frequency, 480) / 1000 * (28 / frequency) ** 2
            velocity = 2 * math.pi * frequency * metres * 0.048 / 0.008
            part = ported(frequency_hz=frequency)['port_velocity']
            self.assertGreaterEqual(part['peak_velocity_mps'], velocity - 1e-5)

    def test_the_recommended_port_passes_below_the_tuning(self):
        report = ported(frequency_hz=23, port_area_cm2=30)
        self.assertIn('at 23 Hz', next(c['message'] for c in report['checks'] if c['name'] == 'port_velocity'))
        self.assertNotEqual(check(report, 'port_velocity'), 'pass')
        for option in report['port_velocity']['recommended_port']['options']:
            better = ported(frequency_hz=23, port_area_cm2=None, port_diameter_mm=option['min_diameter_mm'],
                            port_count=option['count'])
            self.assertEqual(check(better, 'port_velocity'), 'pass')

    def test_far_below_the_tuning_warns(self):
        self.assertEqual(check(ported(frequency_hz=22), 'tuning'), 'warn')
        self.assertEqual(check(ported(frequency_hz=28), 'tuning'), 'pass')

    def test_exactly_at_08_of_the_tuning_passes(self):
        for fb in (28, 35, 41, 55):
            self.assertEqual(check(ported(frequency_hz=0.8 * fb, fb_hz=fb), 'tuning'), 'pass')


class AuditHeatTests(Case):
    def test_values(self):
        part = sealed(continuous_power_w=150, ambient_c=35)['thermal']
        ratio = 1 + 0.00393 * (35 + 75 - 20)
        self.assertAlmostEqual(part['coil_c'], 110, 6)
        self.assertAlmostEqual(part['coil_rise_c'], 75, 6)
        self.assertAlmostEqual(part['power_utilization_pct'], 50, 6)
        self.assertAlmostEqual(part['resistance_ratio'], ratio, 6)
        self.assertAlmostEqual(part['compression_db'], 10 * math.log10(ratio), 5)
        self.assertAlmostEqual(part['worst_case_spl_loss_db'], 20 * math.log10(ratio), 5)

    def test_defaults(self):
        part = sealed()['thermal']
        self.assertEqual((part['ambient_c'], part['coil_material'], part['rated_coil_rise_c'], part['reference_c']),
                         (20, 'copper', 150, 20))

    def test_low_power_passes(self):
        report = sealed()
        for name in ('thermal_power', 'coil_temperature', 'power_compression'):
            self.assertEqual(check(report, name), 'pass')

    def test_a_high_duty_warns_from_80_percent(self):
        self.assertEqual(check(sealed(continuous_power_w=239.9), 'thermal_power'), 'pass')
        self.assertEqual(check(sealed(continuous_power_w=240), 'thermal_power'), 'warn')

    def test_the_rated_power_warns(self):
        report = sealed(continuous_power_w=300)
        self.assertEqual((check(report, 'thermal_power'), report['ok']), ('warn', True))

    def test_above_the_rated_power_fails(self):
        report = sealed(continuous_power_w=300.1)
        self.assertEqual((check(report, 'thermal_power'), report['ok']), ('fail', False))

    def test_compression_warns_from_2_db(self):
        for material, alpha in ALPHAS.items():
            limit = 20 + (10 ** 0.2 - 1) / alpha
            for offset, expected in ((-0.01, 'pass'), (0.01, 'warn')):
                watts = 300 * (limit + offset - 60) / 150
                report = sealed(continuous_power_w=watts, ambient_c=60, coil_material=material)
                self.assertEqual(check(report, 'power_compression'), expected)

    def test_coil_fails_from_200_c(self):
        for ambient, expected in ((49.99, 'pass'), (50, 'fail'), (60, 'fail')):
            report = sealed(continuous_power_w=300, ambient_c=ambient)
            self.assertEqual(check(report, 'coil_temperature'), expected)
            self.assertEqual(report['ok'], expected == 'pass')

    def test_more_power_raises_compression(self):
        self.rising([sealed(continuous_power_w=watts)['thermal']['compression_db'] for watts in (10, 50, 150, 300)])

    def test_a_hotter_garage_raises_compression(self):
        self.rising([sealed(ambient_c=celsius)['thermal']['compression_db'] for celsius in (-10, 10, 25, 40, 55)])

    def test_aluminum(self):
        self.assertGreater(sealed(coil_material='aluminum')['thermal']['compression_db'],
                           sealed()['thermal']['compression_db'])

    def test_a_stated_rise(self):
        self.assertAlmostEqual(sealed(continuous_power_w=150, rated_coil_rise_c=200)['thermal']['coil_c'], 120, 6)


class SafeLevelTests(Case):
    def test_by_excursion(self):
        report = sealed(target_spl_db=104)
        exact = dx.spl_for_excursion(0.8 * 14, 30, 480)
        self.assertEqual(report['limited_by'], 'excursion')
        self.assertTrue(0 < exact - report['safe_max_spl_db'] <= 0.1002)

    def test_by_the_port(self):
        report = ported(port_area_cm2=20)
        self.assertEqual(report['limited_by'], 'port_velocity')
        velocity = report['port_velocity']['peak_velocity_mps']
        exact = 95 + 20 * math.log10(17 / velocity)
        self.assertTrue(0 < exact - report['safe_max_spl_db'] <= 0.1002)

    def test_by_heat(self):
        report = sealed(continuous_power_w=600)
        self.assertEqual(report['limited_by'], 'thermal')
        self.assertTrue(0 < 95 + 10 * math.log10(240 / 600) - report['safe_max_spl_db'] <= 0.1002)

    def test_it_is_the_lowest_limit(self):
        for report in (sealed(), ported(), ported(port_area_cm2=10), ported(continuous_power_w=900)):
            limits = [value for value in report['spl_limits_db'].values() if value is not None]
            self.assertEqual(report['safe_max_spl_db'], min(limits))

    def test_it_does_not_depend_on_the_target(self):
        for spl in (80, 95, 110):
            self.assertEqual(sealed(target_spl_db=spl)['spl_limits_db']['excursion'],
                             sealed()['spl_limits_db']['excursion'])

    def test_the_safe_level_passes(self):
        cases = itertools.product((95, 105, 115), (20, 80), (50, 280, 700), (-10, 20, 45), ('copper', 'aluminum'))
        for spl, area, watts, ambient, material in cases:
            with self.subTest(spl=spl, area=area, watts=watts, ambient=ambient, material=material):
                changes = {'port_area_cm2': area, 'ambient_c': ambient, 'coil_material': material}
                safe = ported(target_spl_db=spl, continuous_power_w=watts, **changes)['safe_max_spl_db']
                again = ported(target_spl_db=safe, continuous_power_w=watts * 10 ** ((safe - spl) / 10), **changes)
                self.assertEqual(again['status'], 'pass')

    def test_a_target_above_it_is_said(self):
        self.assertIn('Play at most', advice(sealed(target_spl_db=110)))
        self.assertNotIn('Play at most', advice(sealed()))


class ReportTests(Case):
    def test_keys(self):
        for report in (sealed(), ported(), sealed(target_spl_db=120)):
            self.assertEqual(set(report), REPORT_KEYS)

    def test_statuses(self):
        for report, status in ((sealed(), 'pass'), (sealed(continuous_power_w=290), 'warn'),
                               (sealed(target_spl_db=120), 'fail')):
            self.assertEqual((report['status'], report['ok']), (status, status != 'fail'))

    def test_json(self):
        for report in (sealed(), ported(), sealed(target_spl_db=160), ported(xmech_mm=20)):
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_a_pass_has_no_findings(self):
        report = ported()
        self.assertEqual((report['findings'], report['warnings'], report['violations']), ([], [], []))

    def test_findings_have_advice(self):
        report = ported(target_spl_db=125, port_area_cm2=10, continuous_power_w=900, frequency_hz=20, xmech_mm=20)
        self.assertEqual({item['check'] for item in report['findings']},
                         {item['name'] for item in report['checks']})
        for item in report['findings']:
            self.assertTrue(item['recommendation'])
            self.assertIn(item['recommendation'], report['recommendations'])

    def test_failures_come_first_in_the_advice(self):
        report = ported(continuous_power_w=290, port_area_cm2=5)
        self.assertIn('of port', report['recommendations'][0])

    def test_warnings_and_violations(self):
        report = sealed(target_spl_db=120, continuous_power_w=290)
        self.assertIn('Xmax', report['violations'][0])
        self.assertTrue(any('290 W' in text for text in report['warnings']))

    def test_nothing_is_applied(self):
        report = sealed()
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))
        self.assertIn('Read-only', report['safety_note'])

    def test_assumptions(self):
        self.assertIn('rigid piston', ' '.join(sealed()['assumptions']))

    def test_changing_a_report_does_not_change_the_next(self):
        expected = sealed()
        report = sealed()
        report['assumptions'].clear()
        report['protection'].clear()
        self.assertEqual(sealed(), expected)

    def test_ints_and_floats_agree(self):
        self.assertEqual(sealed(), sealed(**{name: float(value) for name, value in SEALED.items()
                                             if type(value) is int}))


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(set(dx.list_presets()), set(PRESETS))

    def test_statuses(self):
        for name, status in PRESETS.items():
            with self.subTest(name=name):
                self.assertEqual(dx.audit_driver_stress(preset=name)['status'], status)

    def test_it_is_a_copy(self):
        dx.list_presets()['sub_12_ported_3in_port'].clear()
        self.assertTrue(dx.list_presets()['sub_12_ported_3in_port'])

    def test_the_4_inch_port_is_quieter(self):
        three, four = (dx.audit_driver_stress(preset=f'sub_12_ported_{size}in_port')['port_velocity']['mach']
                       for size in (3, 4))
        self.close(three / four, 16 / 9, 1e-4)

    def test_the_high_pass_saves_the_bookshelf_speaker(self):
        low = dx.audit_driver_stress(preset='bookshelf_6_5_45hz_no_hpf')
        high = dx.audit_driver_stress(preset='bookshelf_6_5_80hz_hpf')
        self.close(low['excursion']['x_peak_mm'] / high['excursion']['x_peak_mm'], (80 / 45) ** 2, 1e-5)

    def test_a_stated_value_wins(self):
        report = dx.audit_driver_stress(preset='sub_12_ported_3in_port', target_spl_db=90)
        self.assertEqual((report['inputs']['target_spl_db'], report['status']), (90, 'pass'))

    def test_a_diameter_replaces_sd(self):
        report = dx.audit_driver_stress(preset='sub_12_ported_3in_port', nominal_diameter_in=15)
        self.assertEqual(report['excursion']['sd_source'], 'nominal_diameter_in')

    def test_an_area_replaces_the_diameter(self):
        report = dx.audit_driver_stress(preset='sub_12_ported_3in_port', port_area_cm2=200)
        self.assertEqual(report['port_velocity']['port_area_cm2'], 200)

    def test_sealed_drops_the_port(self):
        report = dx.audit_driver_stress(preset='sub_12_ported_3in_port', enclosure='sealed')
        self.assertIsNone(report['port_velocity'])

    def test_stated_values_are_still_checked(self):
        self.refused('xmech_mm', dx.audit_driver_stress, preset='sub_12_ported_3in_port', xmech_mm=5)
        self.refused('xmax_mm', dx.audit_driver_stress, preset='sub_12_ported_3in_port', xmax_mm=NAN)


class CommandLineTests(Case):
    def module(self, *argv):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.driver_excursion_advisor', *argv],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)

    def test_pass_is_0(self):
        self.assertEqual(run(*ARGS)[0], 0)

    def test_warn_is_0(self):
        code, out, _ = run(*ARGS, '--power', '290')
        self.assertEqual(code, 0)
        self.assertIn('WARN', out)

    def test_fail_is_1(self):
        code, out, _ = run(*ARGS, '--spl', '120')
        self.assertEqual(code, 1)
        self.assertIn('FAIL', out)

    def test_json(self):
        code, out, err = run(*ARGS, '--json')
        self.assertEqual((code, json.loads(out), err), (0, sealed(), ''))

    def test_json_of_ported(self):
        self.assertEqual(json.loads(run(*PORT_ARGS, '--json')[1]), ported())

    def test_every_option(self):
        out = run('--enclosure', 'ported', '--diameter', '12', '--xmax', '14', '--xmech', '20', '--spl', '98',
                  '--frequency', '32', '--loading', 'free_field', '--fb', '30', '--port-diameter', '100',
                  '--port-count', '2', '--power', '80', '--rated-power', '250', '--coil', 'aluminum', '--ambient', '35',
                  '--coil-rise', '170', '--json')[1]
        self.assertEqual(json.loads(out), dx.audit_driver_stress(
            enclosure='ported', nominal_diameter_in=12, xmax_mm=14, xmech_mm=20, target_spl_db=98, frequency_hz=32,
            loading='free_field', fb_hz=30, port_diameter_mm=100, port_count=2, continuous_power_w=80,
            rated_power_w=250, coil_material='aluminum', ambient_c=35, rated_coil_rise_c=170))

    def test_every_preset(self):
        for name, status in PRESETS.items():
            code, out, _ = run('--preset', name, '--json')
            self.assertEqual((code, json.loads(out)['status']), (1 if status == 'fail' else 0, status))

    def test_a_preset_with_another_value(self):
        self.assertEqual(run('--preset', 'bookshelf_6_5_45hz_no_hpf', '--spl', '80')[0], 0)

    def test_text_shows_the_values(self):
        out = run('--preset', 'sub_12_ported_3in_port')[1]
        for part in ('Excursion', 'Mach', 'Voice coil', 'Safe maximum SPL', 'High-pass', 'Limiter', 'Checks:',
                     'Recommendations:', 'Assumptions:', 'Read-only'):
            self.assertIn(part, out)

    def test_text_of_sealed(self):
        self.assertIn('not applicable (sealed)', run(*ARGS)[1])

    def test_list_presets(self):
        code, out, _ = run('--list-presets')
        self.assertEqual(code, 0)
        for name in PRESETS:
            self.assertIn(name, out)

    def test_list_presets_as_json(self):
        code, out, _ = run('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, dx.list_presets()))

    def test_invalid_values_are_2(self):
        for name, *argv in (('xmax_mm', '--xmax', 'nan'), ('xmax_mm', '--xmax', '0'), ('sd_cm2', '--sd', '-1'),
                            ('target_spl_db', '--spl', 'inf'), ('frequency_hz', '--frequency', '0'),
                            ('continuous_power_w', '--power', '0'), ('rated_power_w', '--rated-power', '-5'),
                            ('xmech_mm', '--xmech', '5'), ('enclosure', '--enclosure', 'horn'),
                            ('loading', '--loading', 'x'), ('coil_material', '--coil', 'x'),
                            ('preset', '--preset', 'x'), ('fb_hz', '--fb', '30'),
                            ('nominal_diameter_in', '--diameter', '12')):
            with self.subTest(argv=argv):
                code, out, err = run(*ARGS, *argv)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith(f'error: {name}:'), err)

    def test_invalid_values_as_json(self):
        code, out, err = run(*ARGS, '--xmax', '0', '--json')
        self.assertEqual((code, err, json.loads(out)['code']), (2, '', 'invalid_argument'))

    def test_missing_values_are_2(self):
        for argv in ((), ARGS[:-2], ARGS[2:], ('--json',), PORT_ARGS[:-2]):
            self.assertEqual(run(*argv)[0], 2)

    def test_wrong_arguments_are_2(self):
        for argv in (('--xmax', 'abc'), ('--unknown',), ('--freq', '5'), ('extra',), ('--port-count', '1.5')):
            self.assertEqual(run(*ARGS, *argv)[0], 2)

    def test_help(self):
        code, out, _ = run('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)
        self.assertIn('--preset', out)

    def test_as_a_module(self):
        done = self.module(*ARGS, '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout), done.stderr), (0, sealed(), ''))

    def test_exit_status_as_a_module(self):
        self.assertEqual(self.module('--preset', 'bookshelf_6_5_45hz_no_hpf').returncode, 1)
        done = self.module('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: preset:'))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_imports(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(names, {'argparse', 'json', 'math', 'sys'})
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertFalse([node for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)])

    def test_opens_nothing(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile', 'input'})

    def test_no_host_values(self):
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', self.TEXT))

    def test_public_functions_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_docstring_has_the_formulas(self):
        text = ' '.join(dx.__doc__.split())
        for part in ('p_rms = rho0 * omega^2 * Sd * X_peak / (Omega * r * sqrt(2))', '20 log10(p_rms / 20 uPa)',
                     '2 pi Fb * Sd * X_peak / Sp', '331.3 * sqrt(1 + T / 273.15)', '1 + alpha * (T_coil - 20 C)',
                     '10 log10(R_hot / R_cold)', '-12.0 to -0.1 dBFS'):
            self.assertIn(part, text)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'driver_excursion_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
