"""The thermal compression advisor: electro-thermal balance, heating, losses, verdicts, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The temperatures are
worked out here again by bisection and from the closed form of the heating curve. Run it with
PYTHONPATH=. python3 -B tests/thermal_compression_advisor.py.
"""
import ast
import contextlib
import dataclasses
import io
import json
import math
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import driver_excursion_advisor
from garage_audio import thermal_compression_advisor as tc

MODULE = ROOT / 'garage_audio/thermal_compression_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'empty': '',
               'list': [80], 'dict': {}, 'complex': 1j, 'bytes': b'80', 'huge': 10 ** 400}
NOT_NAMES = (0, 1, True, '', 'unknown', 'COPPER', ' copper', [], ['copper'], {}, NAN, b'copper')
ALPHAS = {'copper': 0.00393, 'aluminum': 0.00403, 'ccaw': 0.00403}
FORMERS = {'paper_kraft': 130.0, 'nomex_til': 170.0, 'aluminum': 185.0, 'kapton_polyimide': 200.0,
           'fiberglass_high_temp': 230.0}
STATUS = {'winter_garage_bookshelf_rock': 'PASS', 'mild_shop_20c_rock': 'PASS',
          'mild_shop_subwoofer_short_set': 'PASS', 'summer_garage_40c_sub_edm': 'WARN',
          'hot_shop_pa_woofer_club_6db': 'WARN', 'long_session_4h_pop_9db': 'WARN',
          'summer_40c_paper_bookshelf_pushed': 'FAIL', 'compressed_sine_3db_overload': 'FAIL',
          'unconditioned_45c_sub_runaway': 'FAIL'}
REASONS = {'winter_garage_bookshelf_rock': set(), 'mild_shop_20c_rock': set(), 'mild_shop_subwoofer_short_set': set(),
           'summer_garage_40c_sub_edm': {'COIL_NEAR_LIMIT'},
           'hot_shop_pa_woofer_club_6db': {'COIL_NEAR_LIMIT', 'COMPRESSION_HIGH'},
           'long_session_4h_pop_9db': {'COIL_NEAR_LIMIT'},
           'summer_40c_paper_bookshelf_pushed': {'COIL_OVER_LIMIT', 'POWER_OVER_RATING'},
           'compressed_sine_3db_overload': {'COIL_OVER_LIMIT', 'COMPRESSION_HIGH', 'POWER_OVERLOAD'},
           'unconditioned_45c_sub_runaway': {'COIL_OVER_LIMIT', 'COMPRESSION_SEVERE', 'POWER_OVER_RATING'}}
AMBIENTS = {'winter_garage_bookshelf_rock': -5, 'mild_shop_20c_rock': 20, 'mild_shop_subwoofer_short_set': 20,
            'summer_garage_40c_sub_edm': 40, 'hot_shop_pa_woofer_club_6db': 35, 'long_session_4h_pop_9db': 30,
            'summer_40c_paper_bookshelf_pushed': 40, 'compressed_sine_3db_overload': 22,
            'unconditioned_45c_sub_runaway': 45}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs', 'drive',
               'temperature', 'compression', 'spl', 'q_drift', 'safe_drive', 'timeline', 'findings', 'recommendations',
               'warnings', 'violations', 'not_judged', 'assumptions', 'safety_note'}
BASE = {'re_cold_ohm': 6.0, 'aes_power_w': 200.0, 'peak_drive_w': 800.0, 'sensitivity_db_1w1m': 90.0,
        'thermal_resistance_c_per_w': 0.8, 'thermal_time_constant_s': 900.0, 'qes_cold': 0.4, 'qms': 4.0,
        'former_class': 'kapton_polyimide'}
NAMES = {field.name for field in dataclasses.fields(tc.ThermalSetup)}
# (volts, ohm, C/W, ambient, wire)
CASES = {'winter': (20.0, 5.6, 1.9, -5.0, 'copper'), 'coldest': (12.0, 8.0, 0.5, -20.0, 'aluminum'),
         'reference': (30.0, 6.0, 1.0, 20.0, 'copper'), 'ccaw': (15.0, 5.6, 2.2, 40.0, 'ccaw'),
         'pa': (58.0, 5.5, 0.52, 35.0, 'copper'), 'hottest': (70.0, 3.4, 0.65, 60.0, 'aluminum'),
         'whisper': (0.01, 6.0, 1.0, 20.0, 'copper'), 'absurd': (1000.0, 50.0, 20.0, 60.0, 'copper')}


def audit(preset=None, **values):
    return tc.audit_thermal_compression(preset, **(values if preset else {**BASE, **values}))


def steady_by_bisection(volts, ohm, resistance, ambient, wire):
    """The steady state from the balance alone."""
    def surplus(coil):
        return volts ** 2 / (ohm * (1 + ALPHAS[wire] * (coil - 20))) * resistance - (coil - ambient)
    low, high = ambient, ambient + 1e6
    for _ in range(200):
        middle = (low + high) / 2
        low, high = (middle, high) if surplus(middle) > 0 else (low, middle)
    return low


def time_to_reach(coil, volts, ohm, resistance, tau, ambient, wire):
    """The seconds until the coil has this temperature: the integral of dT / (dT/dt), in partial fractions."""
    alpha, start = ALPHAS[wire], 1 + ALPHAS[wire] * (ambient - 20)
    heat = volts ** 2 / ohm * resistance
    up = (-start + math.sqrt(start ** 2 + 4 * alpha * heat)) / (2 * alpha)
    down, x = up + start / alpha, coil - ambient
    share = (start + alpha * up) / (alpha * (up + down))
    return -tau * (share * math.log1p(-x / up) + up / (up + down) * math.log1p(x / down))


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        with self.assertRaises(tc.ThermalCompressionAdvisorError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))
        return caught.exception


class ResistanceTests(Case):
    def test_reference_temperature(self):
        for wire in ALPHAS:
            self.assertEqual(tc.hot_resistance(6.2, 20, wire), 6.2)

    def test_copper_at_120(self):
        self.assertAlmostEqual(tc.hot_resistance(6, 120, 'copper'), 6 * 1.393, places=12)

    def test_aluminum_at_120(self):
        self.assertAlmostEqual(tc.hot_resistance(6, 120, 'aluminum'), 6 * 1.403, places=12)

    def test_ccaw_is_aluminum(self):
        for coil in (-20, 0, 20, 100, 230):
            self.assertEqual(tc.hot_resistance(4, coil, 'ccaw'), tc.hot_resistance(4, coil, 'aluminum'))

    def test_aluminum_rises_faster_and_falls_lower(self):
        self.assertGreater(tc.hot_resistance(4, 100, 'aluminum'), tc.hot_resistance(4, 100, 'copper'))
        self.assertLess(tc.hot_resistance(4, -20, 'aluminum'), tc.hot_resistance(4, -20, 'copper'))

    def test_below_the_reference(self):
        self.assertAlmostEqual(tc.hot_resistance(5.6, -5), 5.6 * (1 - 0.00393 * 25), places=12)

    def test_positive_over_the_whole_range(self):
        for wire in ALPHAS:
            for ambient in range(-20, 61):
                self.assertGreater(tc.hot_resistance(0.1, ambient, wire), 0)

    def test_the_same_as_the_driver_excursion_advisor(self):
        for wire in ('copper', 'aluminum'):
            for coil in (20.0, 75.0, 180.0):
                self.assertAlmostEqual(tc.hot_resistance(1, coil, wire),
                                       driver_excursion_advisor.resistance_ratio(coil, wire), places=12)

    def test_wire_table(self):
        self.assertEqual({name: tc.wire_alpha(name) for name in tc.WIRE_ALPHAS}, ALPHAS)

    def test_unknown_wire(self):
        for value in NOT_NAMES:
            self.refused('wire_material:', tc.wire_alpha, value)


class DriveTests(Case):
    def test_average_power(self):
        for crest, factor in ((0, 1), (10, 0.1), (20, 0.01), (3, 10 ** -0.3), (24, 10 ** -2.4)):
            self.assertAlmostEqual(tc.average_power(1000, crest), 1000 * factor, places=9)

    def test_voltage(self):
        self.assertAlmostEqual(tc.rms_voltage(150, 6), 30)
        self.assertEqual(tc.rms_voltage(0, 6), 0)

    def test_power_and_voltage_agree_at_the_reference(self):
        for power, ohm in ((1, 8), (37.5, 5.6), (900, 3.2)):
            self.assertAlmostEqual(tc.dissipated_power(tc.rms_voltage(power, ohm), ohm, 20), power, places=9)

    def test_a_hot_coil_takes_less(self):
        powers = [tc.dissipated_power(30, 6, coil) for coil in (20, 21, 50, 100, 200, 400)]
        self.assertEqual(powers, sorted(powers, reverse=True))
        self.assertEqual(len(set(powers)), len(powers))

    def test_a_cold_coil_takes_more(self):
        self.assertGreater(tc.dissipated_power(30, 6, -20), 150)

    def test_audit_drive(self):
        report = audit(crest_factor_db=9)
        cold = 800 * 10 ** -0.9
        self.assertAlmostEqual(report.drive.p_avg_cold_w, cold, places=9)
        self.assertAlmostEqual(report.drive.p_diss_cold_w, cold, places=9)
        self.assertAlmostEqual(report.drive.v_rms, math.sqrt(cold * 6), places=9)
        self.assertAlmostEqual(report.drive.p_diss_hot_w, report.drive.v_rms ** 2 / report.drive.re_hot_ohm, places=9)

    def test_trim_lowers_the_drive_but_not_the_nominal_power(self):
        full, less = audit(), audit(trim_db=-3)
        self.assertEqual(less.drive.p_avg_cold_w, full.drive.p_avg_cold_w)
        self.assertAlmostEqual(less.drive.p_diss_cold_w, full.drive.p_diss_cold_w * 10 ** -0.3, places=9)
        self.assertLess(less.temperature.t_vc_c, full.temperature.t_vc_c)

    def test_peq_is_not_counted_and_says_so(self):
        plain, cut = audit(), audit(peq_gains_db=[-6, 0])
        self.assertEqual(cut.temperature, plain.temperature)
        self.assertTrue(any(text.startswith('peq_gains_db:') for text in cut.not_judged))
        self.assertFalse(any(text.startswith('peq_gains_db:') for text in audit(peq_gains_db=[0]).not_judged))

    def test_a_higher_crest_is_cooler(self):
        found = [audit(crest_factor_db=crest).temperature.t_vc_c for crest in (0, 3, 6, 9, 12, 24)]
        self.assertEqual(found, sorted(found, reverse=True))


class SteadyStateTests(Case):
    def test_no_drive_stays_at_ambient(self):
        self.assertEqual(tc.steady_state_temperature(0, 6, 1, 35), 35)

    def test_rises_with_every_cause(self):
        base = tc.steady_state_temperature(30, 6, 1, 20)
        self.assertGreater(tc.steady_state_temperature(31, 6, 1, 20), base)
        self.assertGreater(tc.steady_state_temperature(30, 6, 1.1, 20), base)
        self.assertGreater(tc.steady_state_temperature(30, 6, 1, 21), base)
        self.assertLess(tc.steady_state_temperature(30, 7, 1, 20), base)

    def test_ambient_counts_less_than_fully(self):
        """A warmer garage raises the resistance too, and so takes away some power."""
        gain = tc.steady_state_temperature(30, 6, 1, 30) - tc.steady_state_temperature(30, 6, 1, 20)
        self.assertTrue(0 < gain < 10)

    def test_aluminum_ends_cooler(self):
        self.assertLess(tc.steady_state_temperature(30, 6, 1, 20, 'aluminum'),
                        tc.steady_state_temperature(30, 6, 1, 20, 'copper'))

    def test_residual_sign(self):
        steady = tc.steady_state_temperature(30, 6, 1, 20)
        self.assertLess(tc.equilibrium_residual(steady - 1, 30, 6, 1, 20), 0)
        self.assertGreater(tc.equilibrium_residual(steady + 1, 30, 6, 1, 20), 0)


def _add_heat_tests():
    """The steady state and the heating curve for every case, as tests of their own."""
    for name, (volts, ohm, resistance, ambient, wire) in CASES.items():
        args, tau = (volts, ohm, resistance), 700.0
        where = {'ambient_temp_c': ambient, 'wire_material': wire}

        def coil(time_s, args=args, where=where):
            return tc.coil_temperature(time_s, *args, tau, **where)

        def residual(self, args=args, where=where):
            steady = tc.steady_state_temperature(*args, **where)
            self.assertLess(abs(tc.equilibrium_residual(steady, *args, **where)), 1e-9)

        def quadratic(self, args=args, where=where, ambient=ambient, alpha=ALPHAS[wire]):
            steady = tc.steady_state_temperature(*args, **where)
            constant = ambient * (1 - 20 * alpha) + args[0] ** 2 * args[2] / args[1]
            terms = alpha * steady ** 2, (1 - 20 * alpha - alpha * ambient) * steady, -constant
            self.assertLess(abs(math.fsum(terms)), 1e-9 * max(1, *map(abs, terms)))

        def bisection(self, args=args, where=where, ambient=ambient, wire=wire):
            self.assertAlmostEqual(tc.steady_state_temperature(*args, **where),
                                   steady_by_bisection(*args, ambient, wire), places=7)

        def limits_itself(self, args=args, where=where, ambient=ambient, wire=wire):
            steady = tc.steady_state_temperature(*args, **where)
            self.assertGreater(steady, ambient)
            hot, cold = (tc.dissipated_power(args[0], args[1], item, wire) for item in (steady, ambient))
            self.assertLess(hot, cold)
            self.assertEqual(hot < args[0] ** 2 / args[1], steady > 20)

        def starts(self, coil=coil, ambient=ambient):
            self.assertEqual(coil(0), ambient)

        def initial_slope(self, coil=coil, args=args, ambient=ambient, wire=wire):
            """C_th dT/dt = P(T_amb) at the start."""
            step = 1e-3 * tau / (1 + args[0] ** 2 / args[1] * args[2])
            power = tc.dissipated_power(args[0], args[1], ambient, wire)
            slope = power * args[2] / tau
            self.assertAlmostEqual((coil(step) - ambient) / step / slope, 1, places=2)

        def monotonic(self, coil=coil, args=args, where=where):
            found = [coil(minutes * 60) for minutes in (0, 0.01, 0.5, 1, 2, 5, 10, 30, 60, 90, 120, 180, 240)]
            self.assertTrue(all(low < high for low, high in zip(found, found[1:])), found)
            self.assertLessEqual(found[-1], tc.steady_state_temperature(*args, **where))

        def converges(self, coil=coil, args=args, where=where):
            self.assertAlmostEqual(coil(1e6), tc.steady_state_temperature(*args, **where), places=9)

        def closed_form(self, coil=coil, args=args, ambient=ambient, wire=wire):
            for time_s in (30, 300, 1500):
                self.assertAlmostEqual(time_to_reach(coil(time_s), *args, tau, ambient, wire) / time_s, 1, places=6)

        def follows_the_equation(self, coil=coil, args=args, ambient=ambient, wire=wire):
            time_s, step = 400, 1.0
            slope = (coil(time_s + step) - coil(time_s - step)) / (2 * step)
            now = coil(time_s)
            wanted = (tc.dissipated_power(args[0], args[1], now, wire) * args[2] - (now - ambient)) / tau
            self.assertAlmostEqual(slope / wanted, 1, places=4)

        for kind, test in (('residual', residual), ('quadratic', quadratic), ('bisection', bisection),
                           ('limits_itself', limits_itself)):
            setattr(SteadyStateTests, f'test_{kind}_{name}', test)
        for kind, test in (('starts_at_ambient', starts), ('initial_slope', initial_slope), ('monotonic', monotonic),
                           ('converges', converges), ('closed_form', closed_form),
                           ('follows_the_equation', follows_the_equation)):
            setattr(TransientTests, f'test_{kind}_{name}', test)


class TransientTests(Case):
    def test_no_drive_stays_at_ambient(self):
        self.assertEqual(tc.coil_temperature(3600, 0, 6, 1, 600, 5), 5)

    def test_a_session_one_second_longer_is_never_cooler(self):
        found = [tc.coil_temperature(second, 30, 6, 1, 60) for second in range(0, 1200)]
        self.assertTrue(all(low < high for low, high in zip(found, found[1:])))

    def test_never_falls_once_it_is_steady(self):
        found = [tc.coil_temperature(second, 30, 6, 1, 1) for second in range(20, 80)]
        self.assertEqual(found, sorted(found))
        self.assertLessEqual(found[-1], tc.steady_state_temperature(30, 6, 1))

    def test_only_the_ratio_of_time_and_constant_counts(self):
        self.assertAlmostEqual(tc.coil_temperature(600, 30, 6, 1, 300), tc.coil_temperature(1200, 30, 6, 1, 600),
                               places=10)

    def test_a_slower_coil_is_cooler(self):
        self.assertLess(tc.coil_temperature(600, 30, 6, 1, 1200), tc.coil_temperature(600, 30, 6, 1, 600))

    def test_without_the_feedback_it_would_be_a_plain_exponential(self):
        """At a tiny drive the resistance hardly moves, so the textbook curve comes out."""
        rise = tc.coil_temperature(600, 0.1, 6, 1, 600) - 20
        self.assertAlmostEqual(rise / (0.01 / 6 * (1 - math.exp(-1))), 1, places=4)

    def test_starts_with_the_resistance_of_a_cold_garage(self):
        report = audit(ambient_temp_c=-5)
        self.assertAlmostEqual(report.drive.re_ambient_ohm, 6 * (1 - 0.00393 * 25), places=12)
        self.assertGreater(report.drive.p_diss_ambient_w, report.drive.p_diss_cold_w)

    def test_timeline_milestones(self):
        for minutes, wanted in ((240, [0, 5, 15, 30, 60, 120, 240]), (45, [0, 5, 15, 30, 45]), (5, [0, 5]),
                                (0.5, [0, 0.5])):
            self.assertEqual([item.minutes for item in audit(session_minutes=minutes).timeline], wanted)

    def test_timeline_rises_and_ends_with_the_session(self):
        report = audit()
        for name, falls in (('t_vc_c', False), ('compression_db', False), ('p_diss_w', True)):
            found = [getattr(item, name) for item in report.timeline]
            self.assertEqual(found, sorted(found, reverse=falls))
        self.assertEqual(report.timeline[0].t_vc_c, 20)
        self.assertEqual(report.timeline[-1].t_vc_c, report.temperature.t_vc_c)
        self.assertAlmostEqual(report.timeline[-1].p_diss_w, report.drive.p_diss_hot_w, places=9)

    def test_longer_sessions_are_hotter(self):
        found = [audit(session_minutes=value).temperature.t_vc_c for value in (0.1, 1, 10, 60, 120, 239, 240)]
        self.assertTrue(all(low < high for low, high in zip(found, found[1:])))

    def test_temperature_section(self):
        heat = audit(session_minutes=20, ambient_temp_c=30).temperature
        self.assertAlmostEqual(heat.delta_t_c, heat.t_vc_c - 30, places=12)
        self.assertAlmostEqual(heat.margin_c, 200 - heat.t_vc_c, places=12)
        self.assertAlmostEqual(heat.steady_margin_c, 200 - heat.t_ss_c, places=12)
        self.assertAlmostEqual(heat.thermal_capacitance_j_per_c, 900 / 0.8, places=9)
        self.assertLess(abs(heat.equilibrium_residual_c), 1e-9)
        self.assertLess(heat.t_vc_c, heat.t_ss_c)

    def test_the_extremes_of_every_limit_work(self):
        for side in (0, 1):
            values = {name: limits[side] for name, limits in tc.LIMITS.items()}
            report = audit(**values, session_minutes=(0.001, 240)[side])
            self.assertTrue(math.isfinite(report.temperature.t_vc_c))
            self.assertLess(abs(report.temperature.equilibrium_residual_c), 1e-9)

    def test_the_fastest_and_hottest_coil(self):
        report = audit(peak_drive_w=20000, crest_factor_db=0, thermal_resistance_c_per_w=20, thermal_time_constant_s=1)
        self.assertLess(abs(report.temperature.equilibrium_residual_c), 1e-9)
        self.assertEqual(report.status, 'FAIL')


class LossTests(Case):
    def test_none_at_the_reference(self):
        self.assertEqual((tc.power_compression_db(20), tc.spl_loss_db(20)), (0, 0))

    def test_known_value(self):
        self.assertAlmostEqual(tc.power_compression_db(200), 10 * math.log10(1.7074), places=12)

    def test_the_spl_loss_is_twice_that(self):
        for coil in (-20, 50, 150, 300):
            self.assertAlmostEqual(tc.spl_loss_db(coil), 2 * tc.power_compression_db(coil), places=12)
            self.assertAlmostEqual(tc.spl_loss_db(coil), 20 * math.log10(1 + 0.00393 * (coil - 20)), places=12)

    def test_doubled_resistance(self):
        coil = 20 + 1 / 0.00403
        self.assertAlmostEqual(tc.power_compression_db(coil, 'ccaw'), 10 * math.log10(2), places=12)

    def test_negative_below_the_reference(self):
        self.assertLess(tc.power_compression_db(-5), 0)

    def test_the_same_as_the_driver_excursion_advisor(self):
        for coil in (20.0, 90.0, 199.0):
            self.assertAlmostEqual(tc.power_compression_db(coil), driver_excursion_advisor.power_compression(coil),
                                   places=5)

    def test_against_ambient(self):
        self.assertEqual(tc.power_compression_db(40, 'copper', 40), 0)
        self.assertAlmostEqual(tc.power_compression_db(150, 'copper', 40),
                               tc.power_compression_db(150) - tc.power_compression_db(40), places=12)

    def test_audit_section(self):
        report = audit(ambient_temp_c=-5)
        losses, ratio = report.compression, report.drive.resistance_ratio
        start = report.drive.re_ambient_ohm / 6
        self.assertAlmostEqual(losses.compression_db, 10 * math.log10(ratio), places=12)
        self.assertAlmostEqual(losses.worst_case_spl_loss_db, 20 * math.log10(ratio), places=12)
        self.assertAlmostEqual(losses.ambient_compression_db, 10 * math.log10(ratio / start), places=12)
        self.assertAlmostEqual(losses.net_spl_loss_db, 20 * math.log10(ratio / start), places=12)
        self.assertGreater(losses.steady_compression_db, losses.compression_db)

    def test_power_compression_is_the_lost_power(self):
        report = audit()
        self.assertAlmostEqual(10 * math.log10(report.drive.p_diss_cold_w / report.drive.p_diss_hot_w),
                               report.compression.compression_db, places=12)

    def test_levels(self):
        report = audit(crest_factor_db=9)
        levels, loss = report.spl, report.compression.worst_case_spl_loss_db
        self.assertAlmostEqual(levels.cold_rms_db, 90 + 10 * math.log10(800) - 9, places=9)
        self.assertAlmostEqual(levels.cold_peak_db, 90 + 10 * math.log10(800), places=9)
        self.assertAlmostEqual(levels.cold_rms_db - levels.hot_rms_db, loss, places=9)
        self.assertAlmostEqual(levels.cold_peak_db - levels.hot_peak_db, loss, places=9)

    def test_trim_lowers_both_levels(self):
        full, less = audit().spl, audit(trim_db=-6).spl
        self.assertAlmostEqual(full.cold_rms_db - less.cold_rms_db, 6, places=9)
        self.assertAlmostEqual(full.cold_peak_db - less.cold_peak_db, 6, places=9)
        self.assertLess(full.hot_rms_db - less.hot_rms_db, 6)


class QDriftTests(Case):
    def test_cold(self):
        drift = tc.q_drift(0.4, 4, 20)
        self.assertAlmostEqual(drift.qts_cold, 1.6 / 4.4, places=12)
        self.assertEqual((drift.qes_hot, drift.delta_qes_pct, drift.peaking_shift_db), (0.4, 0, 0))

    def test_hot(self):
        drift, qes = tc.q_drift(0.4, 4, 120), 0.4 * 1.393
        self.assertAlmostEqual(drift.qes_hot, qes, places=12)
        self.assertAlmostEqual(drift.qts_hot, qes * 4 / (qes + 4), places=12)
        self.assertAlmostEqual(drift.delta_qes_pct, 39.3, places=9)
        self.assertAlmostEqual(drift.delta_qts_pct, 100 * (drift.qts_hot / drift.qts_cold - 1), places=9)
        self.assertAlmostEqual(drift.peaking_shift_db, 20 * math.log10(drift.qts_hot / drift.qts_cold), places=12)

    def test_qts_moves_less_than_qes(self):
        for qms in (0.5, 2, 10, 100):
            drift = tc.q_drift(0.5, qms, 180)
            self.assertTrue(0 < drift.delta_qts_pct < drift.delta_qes_pct)

    def test_a_large_qms_leaves_only_qes(self):
        drift = tc.q_drift(0.05, 100, 180)
        self.assertAlmostEqual(drift.delta_qts_pct, drift.delta_qes_pct, delta=0.1)

    def test_cold_garage_lowers_it(self):
        drift = tc.q_drift(0.4, 4, -20)
        self.assertLess(drift.delta_qts_pct, 0)
        self.assertLess(drift.peaking_shift_db, 0)

    def test_audit_uses_the_end_of_the_session(self):
        report = audit()
        self.assertEqual(report.q_drift, tc.q_drift(0.4, 4, report.temperature.t_vc_c))
        self.assertAlmostEqual(report.q_drift.qes_hot, 0.4 * report.drive.resistance_ratio, places=12)

    def test_never_changes_the_status(self):
        for name in STATUS:
            self.assertEqual(next(item for item in audit(name).findings if item.code == 'Q_DRIFT').severity, 'PASS')


class VerdictTests(Case):
    @staticmethod
    def verdict(coil=50.0, steady=None, former='kapton_polyimide', loss=0.0, hot=1.0, cold=1.0, rated=100.0):
        return tc.thermal_verdict(coil, coil if steady is None else steady, former, loss, hot, cold, rated)

    def test_former_table(self):
        self.assertEqual(tc.FORMER_MAX_C, FORMERS)

    def test_compression_limits(self):
        for loss, status in ((-1, 'PASS'), (2.499999, 'PASS'), (2.5, 'WARN'), (3.999999, 'WARN'), (4.0, 'FAIL'),
                             (9, 'FAIL')):
            self.assertEqual(self.verdict(loss=loss), status, loss)

    def test_hot_power_limit_must_be_exceeded(self):
        for hot, status in ((124.9, 'PASS'), (125.0, 'PASS'), (125.0001, 'FAIL')):
            self.assertEqual(self.verdict(hot=hot), status, hot)

    def test_cold_power_limit_must_be_exceeded(self):
        for cold, status in ((99.9, 'PASS'), (100.0, 'PASS'), (100.0001, 'WARN'), (1000, 'WARN')):
            self.assertEqual(self.verdict(cold=cold), status, cold)

    def test_a_failure_wins(self):
        self.assertEqual(self.verdict(coil=190, loss=4, cold=200), 'FAIL')

    def test_bad_numbers(self):
        for name in ('t_vc_c', 't_ss_c', 'compression_db', 'p_diss_hot_w', 'p_diss_cold_w', 'aes_power_w'):
            values = {'t_vc_c': 50, 't_ss_c': 50, 'former_class': 'aluminum', 'compression_db': 1, 'p_diss_hot_w': 1,
                      'p_diss_cold_w': 1, 'aes_power_w': 10}
            for value in NOT_NUMBERS.values():
                self.refused(name + ':', tc.thermal_verdict, **{**values, name: value})

    def test_the_audit_agrees(self):
        for preset in STATUS:
            for trim in (0, -1, -3, -8):
                report = audit(preset, trim_db=trim)
                self.assertEqual(report.status, tc.thermal_verdict(
                    report.temperature.t_vc_c, report.temperature.t_ss_c, report.setup.former_class,
                    report.compression.compression_db, report.drive.p_diss_hot_w, report.drive.p_diss_cold_w,
                    report.setup.aes_power_w))

    def test_a_short_session_that_would_burn_later_warns(self):
        report = audit(peak_drive_w=4000, aes_power_w=600, session_minutes=3)
        self.assertEqual(report.status, 'WARN')
        self.assertGreater(report.temperature.margin_c, 20)
        self.assertGreaterEqual(report.temperature.t_ss_c, 200)
        self.assertIn('COIL_OVER_LIMIT_LATER', {item.code for item in report.findings})

    def test_only_the_rating_is_exceeded(self):
        report = audit(aes_power_w=90)
        self.assertEqual({item.code for item in report.findings if item.severity != 'PASS'}, {'POWER_OVER_RATING'})

    def test_overload_alone(self):
        report = audit(aes_power_w=30)
        self.assertEqual({item.code for item in report.findings if item.severity != 'PASS'}, {'POWER_OVERLOAD'})
        self.assertFalse(report.ok)

    def test_the_former_decides(self):
        found = [audit(peak_drive_w=1700, aes_power_w=500, former_class=name).status for name in FORMERS]
        self.assertEqual(found, sorted(found, key=('FAIL', 'WARN', 'PASS').index))
        self.assertEqual({found[0], found[-1]}, {'FAIL', 'PASS'})

    def test_for_all_known_formers_the_temperature_speaks_first(self):
        """As the module text says: 2.5 dB is never reached outside the last 20 C of a former."""
        for wire in ALPHAS:
            for limit in FORMERS.values():
                self.assertLess(tc.power_compression_db(limit - 20, wire), 2.5)
                self.assertLess(tc.power_compression_db(limit, wire), 4)


def _add_former_tests():
    for name, limit in FORMERS.items():
        def over(self, name=name, limit=limit):
            self.assertEqual(self.verdict(limit, former=name), 'FAIL')
            self.assertEqual(self.verdict(math.nextafter(limit, 0), former=name), 'WARN')

        def near(self, name=name, limit=limit):
            self.assertEqual(self.verdict(limit - 20, former=name), 'WARN')
            self.assertEqual(self.verdict(math.nextafter(limit - 20, 0), former=name), 'PASS')

        def later(self, name=name, limit=limit):
            self.assertEqual(self.verdict(50, limit, name), 'WARN')
            self.assertEqual(self.verdict(50, math.nextafter(limit, 0), name), 'PASS')

        def in_the_audit(self, name=name, limit=limit):
            heat = audit(former_class=name).temperature
            self.assertEqual(heat.former_max_c, limit)
            self.assertAlmostEqual(heat.margin_c, limit - heat.t_vc_c, places=12)

        def safe(self, name=name, limit=limit):
            for wire in ALPHAS:
                for ambient in (-20, 20, 60):
                    power, reason = tc.safe_average_power(20000, 0.5, name, ambient, wire)
                    steady = tc.steady_state_temperature(tc.rms_voltage(power, 5), 5, 0.5, ambient, wire)
                    self.assertAlmostEqual(steady, limit - 20.1, places=6)
                    self.assertLess(tc.power_compression_db(steady, wire), 2.5)
                    self.assertEqual(reason, 'former_temperature')

        for kind, test in (('over_the_limit', over), ('within_20_degrees', near), ('steady_state', later),
                           ('in_the_audit', in_the_audit), ('safe_power', safe)):
            setattr(VerdictTests, f'test_{kind}_{name}', test)


class SafeDriveTests(Case):
    def test_the_rating_limits_a_well_cooled_driver(self):
        self.assertEqual(tc.safe_average_power(100, 0.1, 'kapton_polyimide'), (100, 'rated_power'))

    def test_the_compression_limits_a_former_that_stands_more(self):
        with mock.patch.dict(tc.FORMER_MAX_C, {'fiberglass_high_temp': 400.0}):
            power, reason = tc.safe_average_power(20000, 0.5, 'fiberglass_high_temp')
            steady = tc.steady_state_temperature(tc.rms_voltage(power, 5), 5, 0.5)
            self.assertEqual(reason, 'compression')
            self.assertTrue(2.49 < tc.power_compression_db(steady) < 2.5)

    def test_the_rating_holds_for_a_coil_below_20_degrees(self):
        power, _ = tc.safe_average_power(10, 0.5, 'nomex_til', -20)
        volts = tc.rms_voltage(power, 6)
        steady = tc.steady_state_temperature(volts, 6, 0.5, -20)
        self.assertLess(power, 10)
        self.assertLessEqual(tc.dissipated_power(volts, 6, steady), 10 + 1e-9)

    def test_a_hot_garage_leaves_less(self):
        found = [tc.safe_average_power(20000, 1, 'nomex_til', ambient)[0] for ambient in (-20, 0, 20, 40, 60)]
        self.assertEqual(found, sorted(found, reverse=True))

    def test_already_safe(self):
        safe = audit(session_minutes=60).safe_drive
        self.assertEqual((safe.derating_db, safe.recommended_trim_db, safe.recommended_limiter_dbfs), (0, 0, -1))
        self.assertNotIn('gain', safe.camilladsp_yaml)

    def test_peak_and_voltage(self):
        safe = audit(crest_factor_db=6).safe_drive
        self.assertAlmostEqual(safe.p_safe_peak_w, safe.p_safe_avg_w * 10 ** 0.6, places=9)
        self.assertAlmostEqual(safe.v_safe_rms, math.sqrt(safe.p_safe_avg_w * 6), places=9)

    def test_derating_is_the_exact_ratio(self):
        report = audit('compressed_sine_3db_overload')
        self.assertAlmostEqual(report.safe_drive.derating_db,
                               10 * math.log10(report.safe_drive.p_safe_avg_w / report.drive.p_diss_cold_w), places=12)

    def test_trim_and_limiter_come_down_together(self):
        report = audit('compressed_sine_3db_overload', trim_db=-1)
        safe = report.safe_drive
        total = 10 * math.log10(safe.p_safe_avg_w / report.drive.p_avg_cold_w)
        self.assertTrue(total - 0.1 <= safe.recommended_trim_db <= total)
        self.assertTrue(total - 1.1 <= safe.recommended_limiter_dbfs <= total - 1)

    def test_an_existing_trim_does_not_change_the_target(self):
        found = {audit('compressed_sine_3db_overload', trim_db=trim).safe_drive.recommended_trim_db
                 for trim in (0, -1, -2.5)}
        self.assertEqual(len(found), 1)

    def test_a_limiter_that_cannot_go_low_enough(self):
        report = audit(peak_drive_w=20000, crest_factor_db=3, limiter_dbfs=-6)
        self.assertEqual(report.safe_drive.recommended_limiter_dbfs, -12)
        self.assertFalse(report.safe_drive.limiter_reaches)
        self.assertTrue(any('trim has to stay' in text for text in report.recommendations()))

    def test_a_pass_with_a_derating_explains_it(self):
        report = audit(peak_drive_w=3000, aes_power_w=400, session_minutes=5)
        self.assertEqual(report.status, 'PASS')
        self.assertLess(report.safe_drive.derating_db, 0)
        self.assertEqual(report.recommendations(), ())
        self.assertTrue(any(text.startswith('derating_db:') for text in report.not_judged))

    def test_the_recommended_trim_always_passes(self):
        for peak in (100, 2000, 20000):
            for ambient in (-20, 20, 60):
                for former in FORMERS:
                    for wire in ('copper', 'aluminum'):
                        values = {'peak_drive_w': peak, 'ambient_temp_c': ambient, 'former_class': former,
                                  'wire_material': wire, 'crest_factor_db': 3}
                        safe = audit(**values).safe_drive
                        again = audit(**values, trim_db=safe.recommended_trim_db)
                        self.assertEqual((again.status, again.safe_drive.derating_db), ('PASS', 0), values)

    def test_the_recommended_trim_passes_right_on_a_tenth_of_a_db(self):
        """The cut is a whole number of 0.1 dB here, where rounding alone ended a float above the rating."""
        for rated in (30, 100, 150):
            for tenths in range(1, 101):
                values = {'aes_power_w': rated, 'peak_drive_w': rated * 10 ** (tenths / 100), 'crest_factor_db': 0,
                          'thermal_resistance_c_per_w': 0.1}
                safe = audit(**values).safe_drive
                self.assertTrue(-0.100001 <= safe.recommended_trim_db + tenths / 10 <= 1e-6, values)
                again = audit(**values, trim_db=safe.recommended_trim_db)
                self.assertEqual((again.status, again.safe_drive.derating_db), ('PASS', 0), values)

    def test_every_warning_and_failure_comes_with_a_cut(self):
        for preset, status in STATUS.items():
            if status != 'PASS':
                report = audit(preset)
                self.assertLess(report.safe_drive.derating_db, 0)
                self.assertTrue(any(text.startswith('Set the trim to') for text in report.recommendations()))

    def test_recommend_limiter(self):
        for ceiling, change, wanted in ((-1, 0, -1), (-1, -2.34, -3.4), (-0.1, 0, -0.1), (-0.15, 0, -0.2),
                                        (-1, -50, -12), (-12, -1, -12), (-11.95, 0, -12)):
            self.assertEqual(tc.recommend_limiter(ceiling, change), wanted)

    def test_recommend_limiter_never_goes_up(self):
        for change in (0.001, 3, NAN, INF, -INF, True, '-1', None):
            self.refused('change_db:', tc.recommend_limiter, -1, change)

    def test_recommend_limiter_stays_in_bounds(self):
        for ceiling in (-12, -6.05, -1, -0.1):
            for change in (0, -0.01, -1, -11.9, -1000):
                self.assertTrue(-12 <= tc.recommend_limiter(ceiling, change) <= -0.1)


class CutOnlyTests(Case):
    GOOD = tc.render_camilladsp_yaml(-3.0, -2.0)

    def yaml(self, text):
        return self.refused('camilladsp_yaml', tc.assert_cut_only, camilladsp_yaml=text)

    def test_cuts(self):
        for value in (0, 0.0, -0.0, -0.1, -60):
            self.assertIs(tc.assert_cut_only(value), True)

    def test_boosts(self):
        for value in (5e-324, 0.01, 1, 60, *NOT_NUMBERS.values()):
            self.refused('trim_db:', tc.assert_cut_only, value)

    def test_peq(self):
        self.assertTrue(tc.assert_cut_only(0, [0, -3, -6.5]))
        self.refused('peq_gains_db[1]:', tc.assert_cut_only, 0, [-3, 0.1])

    def test_peq_not_a_list(self):
        for value in ('-3', -3, {-3}, {'gain': -3}, None, True):
            self.refused('peq_gains_db:', tc.assert_cut_only, 0, value)

    def test_too_many_peq(self):
        self.assertTrue(tc.assert_cut_only(0, [-1] * 32))
        self.refused('peq_gains_db:', tc.assert_cut_only, 0, [-1] * 33)

    def test_limiter(self):
        for value in (-12, -12.0, -6, -0.1):
            self.assertTrue(tc.assert_cut_only(limiter_dbfs=value))
        for value in (-12.0001, -0.0999, 0, 1, *NOT_NUMBERS.values()):
            self.refused('limiter_dbfs:', tc.assert_cut_only, limiter_dbfs=value)

    def test_rendered_snippets_pass(self):
        for trim in (0, -0.01, -0.1, -7.77, -60):
            for ceiling in (-12, -11.97, -1, -0.15, -0.1):
                self.assertTrue(tc.assert_cut_only(camilladsp_yaml=tc.render_camilladsp_yaml(trim, ceiling)))

    def test_rendered_text(self):
        self.assertEqual(self.GOOD, 'filters:\n  thermal_trim:\n    type: Gain\n    parameters:\n      gain: -3.0\n'
                         '      scale: dB\n  thermal_limiter:\n    type: Limiter\n    parameters:\n'
                         '      clip_limit: -2.0\n      soft_clip: false\npipeline:\n  - type: Filter\n'
                         '    channels: [0]  # the outputs that play this driver\n'
                         '    names: [thermal_trim, thermal_limiter]\n')

    def test_without_a_trim_there_is_no_gain(self):
        text = tc.render_camilladsp_yaml(0, -1)
        self.assertNotIn('Gain', text)
        self.assertIn('names: [thermal_limiter]', text)

    def test_rendering_refuses_a_boost(self):
        self.refused('trim_db:', tc.render_camilladsp_yaml, 0.1, -1)
        self.refused('limiter_dbfs:', tc.render_camilladsp_yaml, -1, 0)

    def test_yaml_boost(self):
        for value in ('0.1', '+3', '3.0', '1e1', '.inf', 'nan', '0x3', '', '~', '!!float 3', '"3"', '1_0'):
            self.yaml(self.GOOD.replace('gain: -3.0', f'gain: {value}'))

    def test_yaml_boost_in_other_forms(self):
        for extra in ('x: {gain: 3}', 'x: {"gain": 3}', 'x: {"gain":3}', "'gain': 3", 'gain : 3', '- gain: 3',
                      '# gain: 3', 'gain:\n  3'):
            self.yaml(self.GOOD + extra + '\n')

    def test_yaml_limiter_out_of_bounds(self):
        for value in ('0.0', '-0.05', '-12.1', '3', 'nan', ''):
            self.yaml(self.GOOD.replace('clip_limit: -2.0', f'clip_limit: {value}'))

    def test_yaml_without_a_limiter(self):
        for text in ('', 'filters: {}', self.GOOD.replace('type: Limiter', 'type: Gain'),
                     self.GOOD.replace('clip_limit: -2.0', '# clip_limit: -2.0'),
                     self.GOOD.replace('    type: Limiter', '    # type: Limiter')):
            self.yaml(text)

    def test_yaml_linear_scale(self):
        """A linear gain of -2 is a boost of 6 dB."""
        self.yaml(self.GOOD.replace('scale: dB', 'scale: linear'))

    def test_yaml_unknown_filters(self):
        for name in ('Conv', 'Loudness', 'Free', 'Volume', 'Mixer', 'gain'):
            self.yaml(self.GOOD + f'x:\n  type: {name}\n')

    def test_yaml_cut_peq(self):
        self.assertTrue(tc.assert_cut_only(camilladsp_yaml=self.GOOD + 'x: {type: Peaking, gain: -4.5}\n'))

    def test_yaml_shelves(self):
        """With a high Q a shelf boosts next to its corner, also with a negative gain."""
        for name in ('Lowshelf', 'Highshelf'):
            self.yaml(self.GOOD.replace('pipeline:', '  shelf:\n    type: Biquad\n    parameters:\n'
                                        f'      type: {name}\n      freq: 100\n      q: 10\n      gain: -6.0\n'
                                        'pipeline:'))
            self.yaml(self.GOOD + f'x: {{type: {name}, freq: 100, q: 10, gain: -6.0}}\n')

    def test_yaml_limiter_not_in_the_pipeline(self):
        names = 'names: [thermal_trim, thermal_limiter]'
        step = '  - type: Filter\n    channels: [1]\n    '
        for text in (self.GOOD.replace(names, 'names: [thermal_trim]'), self.GOOD.replace(names, 'names: []'),
                     self.GOOD.replace(names, 'names: [thermal_limiter, thermal_trim]'),
                     self.GOOD.replace(names, 'names: [thermal_trim]  # thermal_limiter'),
                     self.GOOD.replace(names, 'names: [thermal_trim, other_limiter]'),
                     self.GOOD.replace(names, 'names: *chain'), self.GOOD.replace('    ' + names + '\n', ''),
                     self.GOOD.replace(names, 'names:\n      - thermal_limiter\n      - thermal_trim'),
                     self.GOOD[:self.GOOD.index('pipeline:')],
                     self.GOOD.replace(names, 'names: [thermal_trim]') + 'x: {names: [thermal_limiter]}\n',
                     self.GOOD + step + 'names: [thermal_trim]\n', self.GOOD + step + 'names:\n    - thermal_trim\n'):
            self.assertIn('last of the names', str(self.yaml(text)), text)

    def test_yaml_limiter_last_in_other_forms(self):
        names = 'names: [thermal_trim, thermal_limiter]'
        limiter = ('  thermal_limiter:\n    type: Limiter\n    parameters:\n      clip_limit: -2.0\n'
                   '      soft_clip: false\n')
        self.assertIn(limiter, self.GOOD)
        for text in (self.GOOD.replace(names, 'names: ["thermal_trim", "thermal_limiter"]'),
                     self.GOOD.replace(names, 'names:\n      - thermal_trim\n\n      - thermal_limiter  # last'),
                     self.GOOD.replace(names, 'names:\n    - thermal_trim\n    - thermal_limiter') +
                     '  - type: Filter\n    channels: [1]\n    names: [thermal_limiter]\n',
                     self.GOOD.replace(limiter, '  thermal_limiter: {type: Limiter, parameters: {clip_limit: -2.0}}\n'),
                     self.GOOD.replace(limiter, '  thermal_limiter: {parameters: {clip_limit: -2.0}, type: Limiter}\n'),
                     self.GOOD.replace(limiter, '  thermal_limiter:\n    parameters:\n      clip_limit: -2.0\n'
                                       '    type: Limiter\n'),
                     self.GOOD.replace('pipeline:', '  cut:\n    type: Biquad\n    parameters:\n      type: Peaking\n'
                                       '      freq: 100\n      q: 2\n      gain: -4.5\npipeline:')
                     .replace('[thermal_trim,', '[thermal_trim, cut,'),
                     self.GOOD.replace('\n', '\r\n')):
            self.assertTrue(tc.assert_cut_only(camilladsp_yaml=text), text)

    def test_yaml_hidden_keys(self):
        for extra in (r'x: {"ga\u0069n": 12}', r'x: {"g\x61in": 12}', r'"ga\u0069n": 12', '? gain\n: 12',
                      'x:\n  ? gain\n  : 12', 'x:\n  ? "gain"\n  : 12', 'x: {? gain\n : 12}',
                      'x:\n  - ? gain\n    : 12'):
            self.assertIn('can hide a gain', str(self.yaml(self.GOOD + extra + '\n')), extra)

    def test_yaml_not_a_text(self):
        for value in (1, True, [], {}, b'gain: -3'):
            self.yaml(value)

    def test_the_audit_refuses_boosts(self):
        self.refused('trim_db:', audit, trim_db=0.1)
        self.refused('peq_gains_db[0]:', audit, peq_gains_db=[3])


class PresetTests(Case):
    def test_nine_with_three_of_each(self):
        self.assertEqual(set(tc.PRESETS), set(STATUS))
        found = [audit(name).status for name in tc.PRESETS]
        self.assertEqual([found.count(item) for item in ('PASS', 'WARN', 'FAIL')], [3, 3, 3])

    def test_the_list_is_a_copy(self):
        listed = tc.list_presets()
        listed['mild_shop_20c_rock']['peak_drive_w'] = 1
        self.assertNotEqual(tc.PRESETS['mild_shop_20c_rock']['peak_drive_w'], 1)

    def test_every_former_and_wire_is_shown(self):
        self.assertEqual({item['former_class'] for item in tc.PRESETS.values()}, set(FORMERS))
        self.assertEqual({item['wire_material'] for item in tc.PRESETS.values()}, set(ALPHAS))

    def test_unknown(self):
        for value in (*NOT_NAMES[:6], [], {}):
            self.refused('preset:', tc.audit_thermal_compression, value)

    def test_stated_values_win(self):
        self.assertEqual(audit('mild_shop_20c_rock', ambient_temp_c=45).setup.ambient_temp_c, 45)

    def test_none_keeps_the_preset(self):
        self.assertEqual(audit('mild_shop_20c_rock', ambient_temp_c=None), audit('mild_shop_20c_rock'))

    def test_the_severe_one_has_4_db(self):
        self.assertGreaterEqual(audit('unconditioned_45c_sub_runaway').compression.compression_db, 4)

    def test_the_long_one_plays_for_the_whole_cap(self):
        self.assertEqual(audit('long_session_4h_pop_9db').setup.session_minutes, 240)


def _add_preset_tests():
    for name in STATUS:
        def status(self, name=name):
            report = audit(name)
            self.assertEqual((report.status, report.ok), (STATUS[name], STATUS[name] != 'FAIL'))

        def reasons(self, name=name):
            self.assertEqual({item.code for item in audit(name).findings if item.severity != 'PASS'}, REASONS[name])

        def not_on_the_edge(self, name=name):
            """Half a degree of ambient or 1 % of drive must not turn an example into another verdict."""
            values = tc.PRESETS[name]
            for change in (-0.5, 0.5):
                self.assertEqual(audit(name, ambient_temp_c=values['ambient_temp_c'] + change).status, STATUS[name])
            for factor in (0.99, 1.01):
                self.assertEqual(audit(name, peak_drive_w=values['peak_drive_w'] * factor).status, STATUS[name])

        def schema(self, name=name):
            found = audit(name).to_dict()
            self.assertEqual(set(found), REPORT_KEYS)
            self.assertEqual((found['schema_version'], found['kind'], found['applied'], found['live_sound_changed'],
                              found['preset']), (1, 'thermal_compression_audit', False, False, name))
            self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)

        def round_trip(self, name=name):
            report = audit(name)
            again = tc.audit_thermal_compression(**json.loads(json.dumps(report.to_dict()['inputs'])))
            self.assertEqual(dataclasses.replace(again, preset=name), report)

        def ambient(self, name=name):
            self.assertEqual(audit(name).temperature.ambient_temp_c, AMBIENTS[name])

        def balance(self, name=name):
            report = audit(name)
            heat, resistance = report.temperature, report.setup.thermal_resistance_c_per_w
            self.assertLess(abs(heat.t_ss_c - heat.ambient_temp_c - report.drive.p_diss_ss_w * resistance), 1e-9)

        def cure(self, name=name):
            safe = audit(name).safe_drive
            self.assertEqual(audit(name, trim_db=safe.recommended_trim_db).status, 'PASS')
            self.assertTrue(tc.assert_cut_only(safe.recommended_trim_db, (), safe.recommended_limiter_dbfs,
                                               safe.camilladsp_yaml))

        def command_line(self, name=name):
            code, out, err = CommandLineTests.run_main('--preset', name)
            self.assertEqual((code, err), (int(STATUS[name] == 'FAIL'), ''))
            self.assertTrue(out.startswith(f'Thermal compression: {STATUS[name]} ({name})'))

        for kind, test in (('status', status), ('reasons', reasons), ('not_on_the_edge', not_on_the_edge),
                           ('schema', schema), ('round_trip', round_trip), ('ambient', ambient), ('balance', balance),
                           ('cure', cure), ('command_line', command_line)):
            setattr(PresetTests, f'test_{kind}_{name}', test)


class ValidationTests(Case):
    def test_defaults(self):
        setup = audit().setup
        self.assertEqual((setup.wire_material, setup.crest_factor_db, setup.ambient_temp_c, setup.session_minutes,
                          setup.limiter_dbfs, setup.trim_db, setup.peq_gains_db), ('copper', 9, 20, 240, -1, 0, ()))

    def test_required(self):
        for name in BASE:
            values = {key: value for key, value in BASE.items() if key != name}
            self.assertEqual(self.refused(name + ':', tc.audit_thermal_compression, **values).code, 'missing_field')

    def test_unknown_argument(self):
        self.assertEqual(self.refused('boost_db:', audit, boost_db=3).code, 'unknown_field')

    def test_names(self):
        for value in NOT_NAMES:
            self.refused('wire_material:', audit, wire_material=value)
            self.refused('former_class:', audit, former_class=value)

    def test_play_cap(self):
        self.assertEqual(audit(session_minutes=240).setup.session_minutes, 240)
        for value in (240.0001, 241, 1440, 0, -0.0, -1, *NOT_NUMBERS.values()):
            self.refused('session_minutes:', audit, session_minutes=value)

    def test_power_alias(self):
        values = {key: value for key, value in BASE.items() if key != 'aes_power_w'}
        self.assertEqual(tc.audit_thermal_compression(**values, rated_thermal_power_w=200), audit())
        self.assertEqual(audit('mild_shop_20c_rock', rated_thermal_power_w=99).setup.aes_power_w, 99)

    def test_power_alias_conflict(self):
        self.refused('rated_thermal_power_w:', audit, rated_thermal_power_w=200)

    def test_power_alias_values(self):
        for value in (0, -1, *NOT_NUMBERS.values()):
            self.refused('rated_thermal_power_w:', audit, 'mild_shop_20c_rock', rated_thermal_power_w=value)

    def test_integers_become_floats(self):
        self.assertIs(type(audit(peak_drive_w=800).setup.peak_drive_w), float)

    def test_error_payload(self):
        error = self.refused('trim_db:', audit, trim_db=1)
        self.assertEqual(tc.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            audit().setup.trim_db = 3

    def test_the_setup_checks_itself(self):
        self.refused('trim_db:', tc.ThermalSetup, **BASE, trim_db=1)

    def test_helpers_refuse_bad_values(self):
        calls = {'coil_temp_c': lambda value: tc.hot_resistance(6, value),
                 're_cold_ohm': lambda value: tc.hot_resistance(value, 20),
                 'peak_drive_w': lambda value: tc.average_power(value, 9),
                 'crest_factor_db': lambda value: tc.average_power(100, value),
                 'average_power_w': lambda value: tc.rms_voltage(value, 6),
                 'v_rms': lambda value: tc.dissipated_power(value, 6, 20),
                 'time_s': lambda value: tc.coil_temperature(value, 30, 6, 1, 600),
                 'thermal_time_constant_s': lambda value: tc.coil_temperature(60, 30, 6, 1, value),
                 'thermal_resistance_c_per_w': lambda value: tc.steady_state_temperature(30, 6, value),
                 'ambient_temp_c': lambda value: tc.steady_state_temperature(30, 6, 1, value),
                 'reference_c': lambda value: tc.power_compression_db(50, 'copper', value),
                 'qes_cold': lambda value: tc.q_drift(value, 4, 50), 'qms': lambda value: tc.q_drift(0.4, value, 50),
                 'aes_power_w': lambda value: tc.safe_average_power(value, 1, 'aluminum'),
                 'former_class': lambda value: tc.safe_average_power(100, 1, value)}
        for name, call in calls.items():
            for value in (*NOT_NUMBERS.values(), None, -1000):
                self.refused(name + ':', call, value)


def _add_validation_tests():
    for name, (low, high, _) in tc.LIMITS.items():
        for kind, value in NOT_NUMBERS.items():
            def bad(self, name=name, value=value):
                self.refused(name + ':', audit, **{name: value})
            setattr(ValidationTests, f'test_{name}_refuses_{kind}', bad)

        def outside(self, name=name, low=low, high=high):
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF), low - 1000, high + 100000):
                self.refused(name + ':', audit, **{name: value})

        def edges(self, name=name, low=low, high=high):
            for value in (low, high):
                self.assertEqual(getattr(audit(**{name: value}).setup, name), value)

        setattr(ValidationTests, f'test_{name}_outside', outside)
        setattr(ValidationTests, f'test_{name}_edges', edges)


class ReportTests(Case):
    def test_findings_and_texts_agree(self):
        for preset in STATUS:
            found = audit(preset).to_dict()
            self.assertEqual(len(found['warnings']) + len(found['violations']), len(REASONS[preset]))
            self.assertEqual({item['category'] for item in found['findings']},
                             {'temperature', 'compression', 'power', 'q_drift', 'limits'})

    def test_no_minus_zero(self):
        self.assertNotIn('-0.0,', json.dumps(audit(trim_db=-0.0).to_dict()))

    def test_deterministic(self):
        self.assertEqual(audit().to_dict(), audit().to_dict())

    def test_inputs_cover_every_field(self):
        self.assertEqual(set(audit().to_dict()['inputs']), NAMES)


class CommandLineTests(Case):
    ARGS = ('--preset', 'mild_shop_20c_rock')
    WANTED = {'ambient_temp_c': 33.0, 'crest_factor_db': 7.5, 'peak_drive_w': 345.0, 'aes_power_w': 123.0,
              're_cold_ohm': 3.3, 'sensitivity_db_1w1m': 93.5, 'thermal_resistance_c_per_w': 0.77,
              'thermal_time_constant_s': 777.0, 'wire_material': 'ccaw', 'former_class': 'aluminum', 'qes_cold': 0.33,
              'qms': 3.3, 'session_minutes': 77.0, 'limiter_dbfs': -2.5, 'trim_db': -1.5}

    @staticmethod
    def run_main(*argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = tc.main(list(argv))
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
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.thermal_compression_advisor', *argv],
                              cwd=ROOT, text=True, timeout=60, **options)

    def test_json(self):
        code, out, _ = self.run_main(*self.ARGS, '--json')
        self.assertEqual((code, json.loads(out)), (0, audit('mild_shop_20c_rock').to_dict()))

    def test_list_presets(self):
        code, out, _ = self.run_main('--list-presets')
        self.assertEqual(code, 0)
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        code, out, _ = self.run_main('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, tc.list_presets()))

    def test_all(self):
        code, out, _ = self.run_main('--all')
        self.assertEqual((code, out.count('Thermal compression: ')), (1, 9))
        for name, status in STATUS.items():
            self.assertRegex(out, rf'(?m)^  {status}  {name} ')

    def test_all_json(self):
        code, out, _ = self.run_main('--all', '--json')
        found = json.loads(out)
        self.assertEqual((code, found['status'], found['ok'], found['applied'], found['live_sound_changed']),
                         (1, 'FAIL', False, False, False))
        self.assertEqual({item['preset']: item['status'] for item in found['reports']}, STATUS)

    def test_all_with_a_trim_that_saves_them(self):
        code, out, _ = self.run_main('--all', '--trim-db', '-10', '--json')
        self.assertEqual((code, json.loads(out)['status']), (0, 'PASS'))

    def test_all_with_a_bad_value(self):
        self.assertIn('trim_db:', self.bad('--all', '--trim-db', '1'))

    def test_all_options_together(self):
        argv = [part for name, value in self.WANTED.items() for part in ('--' + name.replace('_', '-'), str(value))]
        code, out, _ = self.run_main(*argv, '--json')
        self.assertIn(code, (0, 1))
        self.assertEqual(json.loads(out)['inputs'], {**self.WANTED, 'peq_gains_db': []})

    def test_the_options_cover_every_field(self):
        self.assertEqual({*self.WANTED, 'peq_gains_db'}, NAMES)

    def test_nothing_given(self):
        self.assertIn('is required', self.bad())

    def test_unknown_preset(self):
        self.assertIn('error: preset:', self.bad('--preset', 'unknown'))

    def test_modes_exclude_each_other(self):
        self.bad('--all', *self.ARGS)
        self.bad('--all', '--list-presets')

    def test_wrong_arguments(self):
        for argv in (('--boost', '3'), ('--qms',), ('--qms', 'high'), ('two\nlines',), ('--ambient', '3')):
            self.bad(*self.ARGS, *argv)

    def test_invalid_value_with_json(self):
        code, out, err = self.run_main(*self.ARGS, '--qms', '0', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: qms:'))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_text_shows_all_parts(self):
        out = self.run_main('--preset', 'unconditioned_45c_sub_runaway')[1]
        for part in ('Driver', 'Drive', 'Session', 'Coil', 'Resistance', 'Compression', 'SPL at 1 m', 'Safe drive',
                     'Minutes', 'Checks:', '[FAIL]', 'Recommendations:', 'Assumptions:', 'clip_limit', 'Read-only'):
            self.assertIn(part, out)

    def test_as_a_module(self):
        for name, code in (('mild_shop_20c_rock', 0), ('long_session_4h_pop_9db', 0),
                           ('compressed_sine_3db_overload', 1)):
            done = self.module('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (code, ''))
            self.assertEqual(json.loads(done.stdout)['status'], STATUS[name])

    def test_invalid_as_a_module(self):
        done = self.module('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: preset:'))

    def test_a_reader_that_left(self):
        """A pipe without a reader: no traceback, and the verdict still counts."""
        for argv, code in ((self.ARGS, 0), ((*self.ARGS, '--json'), 0),
                           (('--preset', 'compressed_sine_3db_overload'), 1),
                           (('--preset', 'compressed_sine_3db_overload', '--json'), 1), (('--all',), 1),
                           (('--all', '--json'), 1), (('--list-presets',), 0), (('--list-presets', '--json'), 0),
                           (('--help',), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = self.module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (code, ''), argv)

    def test_a_reader_that_left_does_not_hide_a_refusal(self):
        read, write = os.pipe()
        os.close(read)
        try:
            done = self.module(*self.ARGS, '--qms', '0', '--json', capture_output=False, stdout=write,
                               stderr=subprocess.PIPE)
        finally:
            os.close(write)
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1))
        self.assertTrue(done.stderr.startswith('error: qms:'))

    def test_a_closed_stdout(self):
        for name, code in (('mild_shop_20c_rock', 0), ('compressed_sine_3db_overload', 1)):
            with mock.patch.object(tc.sys, 'stdout', None):
                self.assertEqual(tc.main(['--preset', name]), code)

    def test_broken_pipe_while_printing(self):
        def broken(*_, file=None, **__):
            if file is None:                        # and not for the error on stderr
                raise BrokenPipeError

        for argv, code in ((self.ARGS, 0), (('--preset', 'compressed_sine_3db_overload'), 1), (('--all',), 1),
                           (('--list-presets',), 0), (('--preset', 'unknown', '--json'), 2)):
            with open(os.devnull, 'w') as target, mock.patch.object(tc.sys, 'stdout', target), \
                    mock.patch.object(tc, 'print', broken, create=True):
                self.assertEqual(tc.main(list(argv)), code)


def _add_command_line_tests():
    for name, wanted in CommandLineTests.WANTED.items():
        option = '--' + name.replace('_', '-')

        def replaces(self, name=name, wanted=wanted, option=option):
            out = self.run_main(*self.ARGS, option, str(wanted), '--json')[1]
            self.assertEqual(json.loads(out)['inputs'],
                             {**audit('mild_shop_20c_rock').setup.to_dict(), name: wanted})

        def refuses(self, name=name, wanted=wanted, option=option):
            for value in ('unknown',) if type(wanted) is str else ('nan', 'inf', '1e9'):
                self.assertIn(f'error: {name}:', self.bad(*self.ARGS, option, value))

        setattr(CommandLineTests, f'test_option_{name}', replaces)
        setattr(CommandLineTests, f'test_option_{name}_refuses', refuses)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_opens_nothing(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile', 'input'})

    def test_touches_the_system_only_for_a_broken_pipe(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_no_host_values(self):
        for text in (self.TEXT, json.dumps(tc.list_presets()),
                     json.dumps(audit('unconditioned_45c_sub_runaway').to_dict())):
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\.local\b|\bhw:|://',
                                        text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(tc).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 7)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertIn("    'group_delay_advisor.py',\n    'thermal_compression_advisor.py',\n", text)
        self.assertEqual(text.count("'thermal_compression_advisor.py'"), 1)


_add_heat_tests()
_add_former_tests()
_add_preset_tests()
_add_validation_tests()
_add_command_line_tests()


if __name__ == '__main__':
    unittest.main()
