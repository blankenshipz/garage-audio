"""The port velocity advisor: Helmholtz length, air velocity, pipe resonance, subsonic floor, presets, command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected physics is
worked out here again from the plain formulas. Run it with PYTHONPATH=. python3 -B tests/port_velocity_advisor.py.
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
from garage_audio import port_velocity_advisor as pv

MODULE = ROOT / 'garage_audio/port_velocity_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'empty': '',
               'list': [80], 'dict': {}, 'complex': 1j, 'bytes': b'80', 'huge': 10 ** 400}
NOT_NAMES = (0, 1, True, '', 'unknown', 'SLOT', ' slot', [], ['slot'], {}, NAN, b'slot')
FACTORS = {'unflared': 0.732, 'unflared_both': 0.732, 'flared_one': 0.614, 'flared_both': 0.5, 'slot_boundary': 2.227}
SPEEDS = {'unflared': (14, 17), 'unflared_both': (14, 17), 'slot_boundary': (14, 17), 'flared_one': (22, 30),
          'flared_both': (22, 30)}
TEMPERATURES = (-20, -10, 0, 10, 20, 30, 40, 50, 60)
STATUS = {'shop_12in_flared_4in_aero': 'PASS', 'garage_15in_dual_4in_aero': 'PASS', 'birch_18in_slot_port': 'PASS',
          'shop_12in_straight_4in_pipe': 'WARN', 'garage_15in_thin_slot': 'WARN', 'low_tuned_10in_long_ports': 'WARN',
          'undersized_3in_pvc_12in': 'FAIL', 'long_port_pipe_leak': 'FAIL', 'missing_subsonic_15in': 'FAIL'}
REASONS = {'shop_12in_flared_4in_aero': set(), 'garage_15in_dual_4in_aero': set(), 'birch_18in_slot_port': set(),
           'shop_12in_straight_4in_pipe': {'PORT_NEAR_CHUFFING'}, 'garage_15in_thin_slot': {'SLOT_THIN'},
           'low_tuned_10in_long_ports': {'PORT_TOO_LONG', 'PIPE_RESONANCE_NEAR'},
           'undersized_3in_pvc_12in': {'PORT_CHUFFING'},
           'long_port_pipe_leak': {'PORT_TOO_LONG', 'PIPE_RESONANCE_LEAK'},
           'missing_subsonic_15in': {'SUBSONIC_MISSING'}}
# (m/s, cm of physical length, Hz of pipe resonance)
METRICS = {'shop_12in_flared_4in_aero': (13.29, 40.1, 380), 'garage_15in_dual_4in_aero': (8.72, 45.0, 337),
           'birch_18in_slot_port': (6.84, 16.0, 259), 'shop_12in_straight_4in_pipe': (15.50, 37.7, 380),
           'garage_15in_thin_slot': (5.70, 39.6, 216), 'low_tuned_10in_long_ports': (4.44, 106.4, 154),
           'undersized_3in_pvc_12in': (24.87, 21.5, 632), 'long_port_pipe_leak': (4.26, 136.0, 122),
           'missing_subsonic_15in': (8.72, 46.7, 331)}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs', 'port',
               'helmholtz', 'air', 'pipe', 'subsonic', 'safe_port', 'safe_settings', 'findings', 'recommendations',
               'warnings', 'violations', 'assumptions', 'safety_note'}
BASE = {'port_type': 'circular', 'flaring': 'flared_both', 'diameter_cm': 10.0, 'vb_liters': 60.0, 'fb_hz': 30.0,
        'sd_cm2': 480.0, 'xmax_mm': 10.0, 'crossover_hz': 80.0, 'subsonic_hz': 24.0}
SLOT = {'port_type': 'slot', 'flaring': 'unflared', 'slot_width_cm': 30.0, 'slot_height_cm': 6.0, 'vb_liters': 120.0,
        'fb_hz': 30.0, 'sd_cm2': 810.0, 'xmax_mm': 10.0, 'crossover_hz': 80.0, 'subsonic_hz': 24.0}
SLOT_SIZES = ('slot_width_cm', 'slot_height_cm')
NAMES = {field.name for field in dataclasses.fields(pv.PortSetup)}
YAML = pv.render_camilladsp_yaml(24, -1, -3)


def audit(preset=None, **values):
    return pv.audit_port_velocity(preset, **(values if preset else {**BASE, **values}))


def slot(**values):
    return pv.audit_port_velocity(**{**SLOT, **values})


def codes(report, *severities):
    return {item.code for item in report.findings if item.severity in (severities or ('WARN', 'FAIL'))}


def sound(ambient=20):
    return 331.3 * math.sqrt(1 + ambient / 273.15)


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        with self.assertRaises(pv.PortVelocityAdvisorError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))
        return caught.exception


class SoundTests(Case):
    def test_zero(self):
        self.assertEqual(pv.speed_of_sound(0), 331.3)

    def test_default_is_20(self):
        self.assertEqual(pv.speed_of_sound(), pv.speed_of_sound(20))
        self.assertAlmostEqual(pv.speed_of_sound(), 343.2, places=1)

    def test_rises(self):
        found = [pv.speed_of_sound(item) for item in TEMPERATURES]
        self.assertEqual(found, sorted(set(found)))

    def test_velocity_does_not_depend_on_it_but_mach_does(self):
        cold, hot = audit(ambient_temp_c=-20), audit(ambient_temp_c=60)
        self.assertEqual(cold.air.v_port_mps, hot.air.v_port_mps)
        self.assertGreater(cold.air.mach, hot.air.mach)


class GeometryTests(Case):
    def test_circular_area(self):
        self.assertAlmostEqual(pv.circular_area_cm2(10), 25 * math.pi, places=12)
        self.assertAlmostEqual(pv.circular_area_cm2(10, 3), 75 * math.pi, places=12)

    def test_slot_area(self):
        self.assertEqual(pv.slot_area_cm2(30, 5), 150)
        self.assertEqual(pv.slot_area_cm2(30, 5, 2), 300)

    def test_equivalent_diameter_of_a_circle(self):
        for diameter in (1, 7.7, 10.2, 40):
            self.assertAlmostEqual(pv.equivalent_diameter_cm(pv.circular_area_cm2(diameter)), diameter, places=12)

    def test_equivalent_diameter_of_a_slot(self):
        self.assertAlmostEqual(slot().port.equivalent_diameter_cm, math.sqrt(4 * 180 / math.pi), places=12)

    def test_equivalent_diameter_is_that_of_one_port(self):
        one, four = audit(port_count=1).port, audit(port_count=4).port
        self.assertEqual(one.equivalent_diameter_cm, four.equivalent_diameter_cm)

    def test_count_scales_the_area(self):
        one, three = audit().port, audit(port_count=3).port
        self.assertEqual(one.area_single_cm2, three.area_single_cm2)
        self.assertAlmostEqual(three.area_total_cm2, 3 * one.area_total_cm2, places=9)

    def test_aspect_either_way(self):
        self.assertEqual(pv.slot_aspect_ratio(40, 5), 8)
        self.assertEqual(pv.slot_aspect_ratio(5, 40), 8)
        self.assertEqual(pv.slot_aspect_ratio(5, 5), 1)

    def test_circular_has_no_aspect(self):
        report = audit()
        self.assertIsNone(report.port.aspect_ratio)
        self.assertNotIn('slot_aspect', {item.category for item in report.findings})


class HelmholtzTests(Case):
    def test_effective_length(self):
        area, volume = 0.0081, 0.06
        self.assertAlmostEqual(pv.effective_length_m(81, 60, 30),
                               sound() ** 2 * area / (4 * math.pi ** 2 * 900 * volume), places=12)

    def test_the_length_gives_the_tuning_back(self):
        for report in (audit(), audit(port_count=3), slot(), slot(port_count=2)):
            tuning, setup = report.helmholtz, report.setup
            length = (tuning.l_phys_cm + tuning.end_correction_cm) / 100
            back = tuning.speed_of_sound_mps / (2 * math.pi) * math.sqrt(
                report.port.area_total_cm2 / 1e4 / (setup.vb_liters / 1000 * length))
            self.assertAlmostEqual(back, 30, places=9)

    def test_scaling(self):
        base = pv.effective_length_m(80, 60, 30)
        self.assertAlmostEqual(pv.effective_length_m(160, 60, 30), base * 2)
        self.assertAlmostEqual(pv.effective_length_m(80, 120, 30), base / 2)
        self.assertAlmostEqual(pv.effective_length_m(80, 60, 60), base / 4)

    def test_two_ports_are_twice_as_long(self):
        self.assertAlmostEqual(audit(port_count=2).helmholtz.l_eff_m, 2 * audit().helmholtz.l_eff_m, places=12)

    def test_physical_length(self):
        self.assertAlmostEqual(pv.physical_length_m(0.5, 10, 'unflared'), 0.5 - 0.0732, places=12)

    def test_centimetres_agree(self):
        tuning = audit().helmholtz
        self.assertAlmostEqual(tuning.l_eff_cm, tuning.l_eff_m * 100)
        self.assertAlmostEqual(tuning.l_phys_cm, tuning.l_phys_m * 100)

    def test_canonical_table(self):
        self.assertEqual(pv.END_CORRECTIONS, {key: value for key, value in FACTORS.items() if key != 'unflared_both'})

    def test_negative_length_fails(self):
        report = audit(vb_liters=1000, diameter_cm=10)
        self.assertLess(report.helmholtz.l_phys_m, 0)
        self.assertEqual(codes(report), {'PORT_IMPOSSIBLE'})
        self.assertEqual(report.status, 'FAIL')

    def test_tiny_length_warns(self):
        self.assertEqual(self.with_length(0.01).status, 'WARN')
        self.assertEqual(codes(self.with_length(0.01)), {'PORT_TOO_SHORT'})

    def test_just_long_enough_passes(self):
        self.assertEqual(codes(self.with_length(0.0201)), set())

    @staticmethod
    def with_length(length):
        """The base port in the box that gives it this physical length."""
        volume = sound() ** 2 * 25e-4 * math.pi / (4 * math.pi ** 2 * 900 * (length + 0.05))
        return audit(vb_liters=volume * 1000)

    def test_long_warns(self):
        self.assertIn('PORT_TOO_LONG', codes(audit(port_count=2, vb_liters=40)))

    def test_length_verdict_limits(self):
        edge = 1.5 * 0.064 ** (1 / 3)
        for length, wanted in ((-1, 'FAIL'), (0, 'FAIL'), (1e-6, 'WARN'), (0.0199, 'WARN'), (0.02, 'PASS'),
                               (edge - 1e-6, 'PASS'), (edge + 1e-6, 'WARN')):
            self.assertEqual(pv.length_verdict(length, 64), wanted, length)

    def test_zero_length_fails_and_negative_zero_too(self):
        self.assertEqual(pv.length_verdict(-0.0, 60), 'FAIL')


class SlotTests(Case):
    def test_verdict_limits(self):
        for ratio, wanted in ((1, 'PASS'), (7.99, 'PASS'), (8, 'PASS'), (8.001, 'WARN'), (12, 'WARN'), (16, 'WARN'),
                              (16.001, 'FAIL'), (100, 'FAIL')):
            self.assertEqual(pv.aspect_verdict(ratio), wanted, ratio)

    def test_exactly_8_in_decimals(self):
        for height in (0.6, 1.1, 2.3, 4.7, 5.9):
            self.assertEqual(pv.aspect_verdict(pv.slot_aspect_ratio(round(8 * height, 1), height)), 'PASS')

    def test_audit_pass(self):
        self.assertEqual(slot(slot_width_cm=40, slot_height_cm=5).status, 'PASS')

    def test_audit_warn(self):
        self.assertEqual(codes(slot(slot_width_cm=45, slot_height_cm=4.5)), {'SLOT_THIN'})

    def test_audit_fail(self):
        report = slot(slot_width_cm=60, slot_height_cm=3)
        self.assertEqual(codes(report, 'FAIL'), {'SLOT_PINCHED'})

    def test_upright_slot(self):
        self.assertEqual(codes(slot(slot_width_cm=4.5, slot_height_cm=45)), {'SLOT_THIN'})

    def test_boundary_slot_is_shorter(self):
        self.assertLess(slot(flaring='slot_boundary').helmholtz.l_phys_m, slot().helmholtz.l_phys_m)

    def test_boundary_is_for_slots_only(self):
        self.refused('flaring:', audit, flaring='slot_boundary')


class VelocityTests(Case):
    def test_volume_velocity(self):
        self.assertAlmostEqual(pv.peak_volume_velocity(500, 10, 30), 2 * math.pi * 30 * 5e-4, places=12)

    def test_velocity(self):
        self.assertAlmostEqual(pv.port_velocity(0.1, 100), 10, places=12)

    def test_audit(self):
        air = audit().air
        flow = 2 * math.pi * 30 * 0.048 * 0.01
        self.assertAlmostEqual(air.displaced_volume_cm3, 480, places=9)
        self.assertAlmostEqual(air.u_peak_m3s, flow, places=12)
        self.assertAlmostEqual(air.v_port_mps, flow / (math.pi * 0.05 ** 2), places=9)
        self.assertAlmostEqual(air.mach, air.v_port_mps / sound(), places=12)

    def test_trim_is_a_voltage(self):
        self.assertAlmostEqual(audit(trim_db=-20).air.v_port_mps, audit().air.v_port_mps / 10, places=9)
        self.assertAlmostEqual(audit(trim_db=-6).air.v_port_mps / audit().air.v_port_mps, 10 ** -0.3, places=9)

    def test_linear_in_each_cause(self):
        base = audit().air.v_port_mps
        for name, value in (('sd_cm2', 960), ('xmax_mm', 20), ('fb_hz', 60)):
            self.assertAlmostEqual(audit(**{name: value}).air.v_port_mps, 2 * base, places=9)

    def test_two_ports_halve_it(self):
        self.assertAlmostEqual(audit(port_count=2).air.v_port_mps, audit().air.v_port_mps / 2, places=9)

    def test_flares_save_a_port(self):
        self.assertEqual(audit(xmax_mm=16).status, 'PASS')
        self.assertEqual(audit(xmax_mm=16, flaring='unflared').status, 'FAIL')

    def test_flares_are_advised_only_where_they_help(self):
        def advised(**values):
            return any('Flares' in text for text in audit(**values).recommendations())
        self.assertTrue(advised(xmax_mm=14, flaring='unflared'))
        self.assertFalse(advised(xmax_mm=40, flaring='unflared'))
        self.assertFalse(advised(xmax_mm=20, flaring='flared_both'))


class PipeTests(Case):
    def test_formula(self):
        self.assertAlmostEqual(pv.pipe_resonance_hz(0.5), sound(), places=9)

    def test_uses_the_effective_length(self):
        report = audit()
        self.assertAlmostEqual(report.pipe.f_pipe_hz, sound() / (2 * report.helmholtz.l_eff_m), places=9)
        self.assertAlmostEqual(report.pipe.ratio, report.pipe.f_pipe_hz / 80, places=12)

    def test_verdict_limits(self):
        for pipe, wanted in ((0, 'FAIL'), (149.999, 'FAIL'), (150, 'WARN'), (200, 'WARN'), (249.999, 'WARN'),
                             (250, 'PASS'), (1000, 'PASS')):
            self.assertEqual(pv.pipe_verdict(pipe, 100), wanted, pipe)

    def test_crossover_moves_the_verdict(self):
        pipe = audit().pipe.f_pipe_hz
        for ratio, wanted in ((2.6, set()), (2.4, {'PIPE_RESONANCE_NEAR'}), (1.6, {'PIPE_RESONANCE_NEAR'})):
            self.assertEqual(codes(audit(crossover_hz=pipe / ratio)), wanted)

    def test_leak_fails(self):
        report = audit(vb_liters=30, crossover_hz=150)
        self.assertLess(report.pipe.ratio, 1.5)
        self.assertEqual(codes(report, 'FAIL'), {'PIPE_RESONANCE_LEAK'})

    def test_recommended_crossover_passes(self):
        limit = audit('long_port_pipe_leak').pipe.max_crossover_hz
        self.assertEqual(audit('long_port_pipe_leak', crossover_hz=limit).status, 'WARN')
        self.assertEqual(codes(audit('long_port_pipe_leak', crossover_hz=limit)), {'PORT_TOO_LONG'})

    def test_no_crossover_below_the_range_is_advised(self):
        report = audit(vb_liters=10, crossover_hz=80)
        self.assertLess(report.pipe.max_crossover_hz, 30)
        self.assertFalse(any('Lower the crossover' in text for text in report.recommendations()))


class SafePortTests(Case):
    CASES = {'flared': BASE, 'unflared': {**BASE, 'flaring': 'unflared'}, 'loud': {**BASE, 'xmax_mm': 30},
             'three_ports': {**BASE, 'port_count': 3}, 'trimmed': {**BASE, 'trim_db': -7.3}, 'slot': SLOT,
             'two_slots': {**SLOT, 'port_count': 2}, 'loud_slot': {**SLOT, 'xmax_mm': 28},
             'boundary_slot': {**SLOT, 'flaring': 'slot_boundary', 'xmax_mm': 28}}

    def test_minimum(self):
        self.assertAlmostEqual(pv.minimum_area_cm2(0.14, 'unflared'), 100, places=9)
        self.assertAlmostEqual(pv.minimum_area_cm2(0.22, 'flared_both'), 100, places=9)

    def test_trim_examples(self):
        self.assertEqual(pv.recommend_trim(28, 'unflared'), (-6.1, True))
        self.assertEqual(pv.recommend_trim(5, 'unflared'), (0.0, True))
        self.assertEqual(pv.recommend_trim(5, 'unflared', -2.5), (-2.5, True))
        self.assertEqual(pv.recommend_trim(0, 'unflared'), (0.0, True))

    def test_trim_exactly_on_the_limit_goes_below_it(self):
        self.assertEqual(pv.recommend_trim(14, 'unflared'), (-0.1, True))
        self.assertEqual(pv.recommend_trim(22, 'flared_one', -3), (-3.1, True))

    def test_trim_is_always_a_cut_and_quiet(self):
        for step in range(1, 400):
            velocity = step / 4
            trim, reaches = pv.recommend_trim(velocity, 'unflared')
            self.assertTrue(reaches)
            self.assertLessEqual(trim, 0)
            self.assertLess(velocity * 10 ** (trim / 20), 14)

    def test_trim_out_of_reach(self):
        self.assertEqual(pv.recommend_trim(1e6, 'unflared'), (-60.0, False))
        report = audit(diameter_cm=1, sd_cm2=5000, xmax_mm=100)
        self.assertFalse(report.safe_settings.trim_reaches)
        self.assertTrue(any(text.startswith('No trim') for text in report.recommendations()))
        self.assertTrue(pv.assert_cut_only(camilladsp_yaml=report.safe_settings.camilladsp_yaml))

    def test_a_port_that_cannot_fit_is_said(self):
        report = audit(vb_liters=5000, xmax_mm=30)
        self.assertLess(report.safe_port.length_cm, 0)
        self.assertTrue(any('does not fit this tuning' in text for text in report.recommendations()))


def _add_physics_tests():
    for ambient in TEMPERATURES:
        label = str(ambient).replace('-', 'minus_')

        def speed(self, ambient=ambient):
            self.assertAlmostEqual(pv.speed_of_sound(ambient), sound(ambient), places=12)
            self.assertAlmostEqual(pv.speed_of_sound(ambient), driver_excursion_advisor.speed_of_sound(ambient),
                                   places=12)

        def report(self, ambient=ambient):
            found, base = audit(ambient_temp_c=ambient), audit()
            ratio = sound(ambient) / sound()
            self.assertAlmostEqual(found.helmholtz.l_eff_m / base.helmholtz.l_eff_m, ratio ** 2, places=9)
            self.assertAlmostEqual(found.pipe.f_pipe_hz / base.pipe.f_pipe_hz, 1 / ratio, places=9)
            self.assertAlmostEqual(found.air.mach / base.air.mach, 1 / ratio, places=9)

        setattr(SoundTests, f'test_speed_at_{label}', speed)
        setattr(SoundTests, f'test_report_at_{label}', report)

    for flaring, factor in FACTORS.items():
        def correction(self, flaring=flaring, factor=factor):
            self.assertEqual(pv.end_correction_factor(flaring), factor)
            tuning = slot(flaring=flaring).helmholtz
            self.assertEqual(tuning.end_correction_k, factor)
            self.assertAlmostEqual(tuning.l_eff_cm - tuning.l_phys_cm, factor * math.sqrt(4 * 180 / math.pi), places=9)
        setattr(HelmholtzTests, f'test_end_correction_{flaring}', correction)

        quiet, loud = SPEEDS[flaring]
        for name, velocity, wanted in (
                ('still', 0, 'PASS'), ('below_quiet', math.nextafter(quiet, 0), 'PASS'), ('at_quiet', quiet, 'WARN'),
                ('between', (quiet + loud) / 2, 'WARN'), ('at_loud', loud, 'WARN'),
                ('above_loud', math.nextafter(loud, INF), 'FAIL'), ('storm', 100, 'FAIL')):
            def verdict(self, flaring=flaring, velocity=velocity, wanted=wanted):
                self.assertEqual(pv.chuffing_verdict(velocity, flaring), wanted)
            setattr(VelocityTests, f'test_{flaring}_{name}', verdict)

        def audited(self, flaring=flaring, limits=(quiet, loud)):
            """The same limits through the whole audit, a little beside each one."""
            per_mm = slot(flaring=flaring, xmax_mm=1).air.v_port_mps
            for velocity, wanted in ((limits[0] - 0.001, 'PASS'), (limits[0] + 0.001, 'WARN'),
                                     (limits[1] - 0.001, 'WARN'), (limits[1] + 0.001, 'FAIL')):
                found = slot(flaring=flaring, xmax_mm=velocity / per_mm)
                self.assertAlmostEqual(found.air.v_port_mps, velocity, places=9)
                self.assertEqual(found.findings[0].severity, wanted)
        setattr(VelocityTests, f'test_audit_limits_{flaring}', audited)


def _add_safe_port_tests():
    for name, values in SafePortTests.CASES.items():
        def rebuilt(**changes):
            return pv.audit_port_velocity(**{key: value for key, value in changes.items() if value is not None})

        def area(self, values=values):
            report = rebuilt(**values)
            safe, quiet = report.safe_port, report.air.pass_below_mps
            self.assertAlmostEqual(safe.min_area_cm2, report.air.u_peak_m3s / quiet * 1e4, places=9)
            self.assertAlmostEqual(safe.recommended_area_cm2, safe.min_area_cm2 * 1.05, places=9)

        def circular(self, values=values):
            safe = rebuilt(**values).safe_port
            flaring = 'unflared' if values['flaring'] == 'slot_boundary' else values['flaring']
            for diameter, count in ((safe.single_diameter_cm, 1),
                                    (safe.diameter_per_port_cm, values.get('port_count', 1))):
                self.assertGreaterEqual(pv.circular_area_cm2(diameter, count), safe.recommended_area_cm2 - 1e-9)
                found = rebuilt(**{**values, 'port_type': 'circular', 'slot_width_cm': None, 'slot_height_cm': None,
                                   'diameter_cm': diameter, 'port_count': count, 'flaring': flaring})
                self.assertEqual(found.findings[0].severity, 'PASS')
                if values['port_type'] == 'circular' and count == values.get('port_count', 1):
                    self.assertAlmostEqual(found.helmholtz.l_phys_cm, safe.length_cm, places=9)
                    self.assertAlmostEqual(found.pipe.f_pipe_hz, safe.f_pipe_hz, places=9)

        def slots(self, values=values):
            safe = rebuilt(**values).safe_port
            self.assertLessEqual(pv.slot_aspect_ratio(safe.slot_width_cm, safe.slot_height_cm), 8)
            found = rebuilt(**{**values, 'port_type': 'slot', 'diameter_cm': None,
                               'slot_width_cm': safe.slot_width_cm, 'slot_height_cm': safe.slot_height_cm})
            self.assertEqual(found.findings[0].severity, 'PASS')
            if values['port_type'] == 'slot':
                self.assertAlmostEqual(found.helmholtz.l_phys_cm, safe.length_cm, places=9)

        def trim(self, values=values):
            report = rebuilt(**values)
            wanted = report.safe_settings.recommended_trim_db
            self.assertLessEqual(wanted, report.setup.trim_db)
            self.assertEqual(rebuilt(**{**values, 'trim_db': wanted}).findings[0].severity, 'PASS')

        for kind, test in (('area', area), ('circular', circular), ('slots', slots), ('trim', trim)):
            setattr(SafePortTests, f'test_{kind}_{name}', test)


class SubsonicTests(Case):
    def test_floor(self):
        for tuning, wanted in ((10, 18), (20, 18), (24, 18), (28, 21), (30, 22.5), (40, 30)):
            self.assertAlmostEqual(pv.subsonic_floor_hz(tuning), wanted, places=12)

    def test_verdict_limits(self):
        for corner, wanted in ((None, 'FAIL'), (0, 'FAIL'), (5, 'FAIL'), (22.49, 'FAIL'), (22.5, 'PASS'),
                               (28.5, 'PASS'), (28.51, 'WARN'), (30, 'WARN'), (35, 'WARN')):
            self.assertEqual(pv.subsonic_verdict(corner, 30), wanted, corner)

    def test_18_hz_is_the_least_for_a_low_tuning(self):
        self.assertEqual(pv.subsonic_verdict(17.9, 20), 'FAIL')
        self.assertEqual(pv.subsonic_verdict(18, 20), 'PASS')

    def test_a_decimal_floor_is_not_below_itself(self):
        for tenths in range(240, 1000):
            tuning = tenths / 10
            self.assertEqual(pv.subsonic_verdict(round(0.75 * tuning, 3), tuning), 'PASS', tuning)

    def test_disabled(self):
        self.assertEqual(pv.subsonic_verdict(24, 30, False), 'FAIL')
        report = audit(subsonic_enabled=False)
        self.assertEqual((codes(report), report.subsonic.corner_hz), ({'SUBSONIC_MISSING'}, None))

    def test_none_zero_and_not_given(self):
        missing = {key: value for key, value in BASE.items() if key != 'subsonic_hz'}
        for report in (audit(subsonic_hz=None), audit(subsonic_hz=0), audit(subsonic_hz=-0.0),
                       pv.audit_port_velocity(**missing)):
            self.assertEqual((report.status, codes(report)), ('FAIL', {'SUBSONIC_MISSING'}))
            self.assertIsNone(report.setup.subsonic_hz)

    def test_none_replaces_that_of_a_preset(self):
        self.assertEqual(audit('shop_12in_flared_4in_aero', subsonic_hz=None).status, 'FAIL')

    def test_below_the_floor(self):
        self.assertEqual(codes(audit(subsonic_hz=20), 'FAIL'), {'SUBSONIC_TOO_LOW'})

    def test_too_high(self):
        report = audit(subsonic_hz=29.5)
        self.assertEqual((report.status, codes(report)), ('WARN', {'SUBSONIC_TOO_HIGH'}))
        self.assertEqual(report.safe_settings.subsonic_hz, 22.5)

    def test_very_low_tuning_keeps_18_hz(self):
        report = audit(fb_hz=18, subsonic_hz=18, port_count=1, vb_liters=300)
        self.assertEqual(codes(report), {'SUBSONIC_TOO_HIGH'})
        self.assertTrue(report.recommendations()[0].startswith('Keep it'))

    def test_a_good_corner_is_kept(self):
        self.assertEqual(audit(subsonic_hz=25.3).safe_settings.subsonic_hz, 25.3)

    def test_a_corner_within_the_tolerance_of_18_hz(self):
        report = audit(fb_hz=24, subsonic_hz=18 - 1e-10, vb_liters=100)
        self.assertEqual(report.safe_settings.subsonic_hz, 18)

    def test_the_recommended_corner_always_passes(self):
        for tenths in range(190, 700, 7):
            report = audit(fb_hz=tenths / 10, subsonic_hz=None)
            corner = report.subsonic.recommended_hz
            self.assertEqual(pv.subsonic_verdict(corner, tenths / 10), 'PASS', tenths)
            self.assertIn(f'freq: {corner!r}\n', report.safe_settings.camilladsp_yaml)

    def test_values(self):
        for value in (*NOT_NUMBERS.values(), -1, -1e-9, 250.1):
            self.refused('subsonic_hz:', audit, subsonic_hz=value)

    def test_enabled_is_a_flag(self):
        for value in (0, 1, 'no', '', [], NAN):
            self.refused('subsonic_enabled:', audit, subsonic_enabled=value)

    def test_order_of_the_frequencies(self):
        self.refused('fb_hz:', audit, fb_hz=80)
        self.refused('subsonic_hz:', audit, subsonic_hz=80)


class CutOnlyTests(Case):
    def test_good(self):
        self.assertTrue(pv.assert_cut_only())
        self.assertTrue(pv.assert_cut_only(-3, -1, YAML))

    def test_trim(self):
        for value in (5e-324, 0.1, 6, NAN, INF, True, '0', None):
            self.refused('trim_db:', pv.assert_cut_only, value)

    def test_limiter(self):
        for value in (0, -0.09, -12.1, 1, NAN, True, '-1'):
            self.refused('limiter_dbfs:', pv.assert_cut_only, 0, value)

    def test_yaml_gain(self):
        for value in ('0.1', '+3', '3.0', '1e1', '.nan', '.inf', 'nan', 'inf', '', '*boost', '"3"', 'x'):
            self.refused('camilladsp_yaml gain:', pv.assert_cut_only, camilladsp_yaml=YAML.replace('-3.0', value))

    def test_yaml_gain_elsewhere(self):
        for line in ('gain: 3', '"gain": 3', "'gain' : 3", '{gain: 3}', '# gain: 3', 'x: {freq: 40, gain: 2}'):
            self.refused('camilladsp_yaml gain:', pv.assert_cut_only, camilladsp_yaml=YAML + line + '\n')

    def test_yaml_gain_db(self):
        self.refused('camilladsp_yaml gain_db:', pv.assert_cut_only, camilladsp_yaml=YAML + 'gain_db: 0.5\n')

    def test_yaml_cuts_pass(self):
        for value in ('0', '0.0', '-0.1', '"-6"', '-60'):
            self.assertTrue(pv.assert_cut_only(camilladsp_yaml=YAML.replace('-3.0', value)))

    def test_yaml_linear_scale(self):
        self.refused('camilladsp_yaml scale:', pv.assert_cut_only, camilladsp_yaml=YAML.replace('dB', 'linear'))

    def test_yaml_limiter(self):
        for value in ('0', '0.0', '3', '-13', 'x'):
            self.refused('camilladsp_yaml clip_limit:', pv.assert_cut_only,
                         camilladsp_yaml=YAML.replace('clip_limit: -1.0', 'clip_limit: ' + value))

    def test_yaml_needs_the_limiter(self):
        for text in ('', 'filters:\n', YAML.replace('      clip_limit: -1.0\n', ''),
                     YAML.replace('type: Limiter', '# type: Limiter')):
            self.refused('camilladsp_yaml: needs a Limiter', pv.assert_cut_only, camilladsp_yaml=text)

    def test_yaml_needs_the_subsonic(self):
        for text in (YAML.replace('      freq: 24.0\n', ''), YAML.replace('freq: 24.0', 'freq: 10'),
                     YAML.replace('freq: 24.0', 'freq: x'), YAML.replace('freq: 24.0', '# freq: 24.0')):
            self.refused('camilladsp_yaml: needs a ButterworthHighpass', pv.assert_cut_only, camilladsp_yaml=text)

    def test_yaml_unknown_filters(self):
        for kind in ('Conv', 'Volume', 'Loudness', 'Biquad', 'Peaking', 'Free', ''):
            self.refused('camilladsp_yaml type:', pv.assert_cut_only, camilladsp_yaml=YAML + f'type: {kind}\n')

    def test_yaml_is_a_text(self):
        for value in (1, b'', [], {}):
            self.refused('camilladsp_yaml:', pv.assert_cut_only, camilladsp_yaml=value)

    def test_render(self):
        self.assertIn('names: [port_trim, port_subsonic, port_limiter]', YAML)
        for part in ('gain: -3.0', 'scale: dB', 'type: BiquadCombo', 'type: ButterworthHighpass', 'freq: 24.0',
                     'order: 4', 'clip_limit: -1.0'):
            self.assertIn(part, YAML)

    def test_render_without_a_trim(self):
        text = pv.render_camilladsp_yaml(24)
        self.assertNotIn('gain', text)
        self.assertIn('names: [port_subsonic, port_limiter]', text)

    def test_render_rounds_down(self):
        text = pv.render_camilladsp_yaml(24, -1.01, -0.01)
        self.assertIn('gain: -0.1', text)
        self.assertIn('clip_limit: -1.1', text)

    def test_render_at_the_limits(self):
        for ceiling in (-12, -0.1):
            self.assertIn(f'clip_limit: {ceiling:.1f}', pv.render_camilladsp_yaml(18, ceiling, -60))

    def test_render_refuses(self):
        self.refused('trim_db:', pv.render_camilladsp_yaml, 24, -1, 0.1)
        self.refused('limiter_dbfs:', pv.render_camilladsp_yaml, 24, 0)
        for corner in (None, 0, 17.9):
            self.refused('subsonic_hz:', pv.render_camilladsp_yaml, corner)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(set(pv.PRESETS), set(STATUS))

    def test_three_of_each(self):
        found = [audit(name).status for name in pv.PRESETS]
        self.assertEqual({level: found.count(level) for level in pv.SEVERITIES}, {'PASS': 3, 'WARN': 3, 'FAIL': 3})

    def test_list_is_a_copy(self):
        pv.list_presets()['birch_18in_slot_port']['fb_hz'] = 1
        self.assertEqual(pv.PRESETS['birch_18in_slot_port']['fb_hz'], 30)

    def test_unknown(self):
        for value in (*NOT_NAMES[:-1], b'x'):
            self.refused('preset:', pv.audit_port_velocity, value)

    def test_replaced_value(self):
        self.assertEqual(audit('shop_12in_flared_4in_aero', trim_db=-2).setup.trim_db, -2)

    def test_another_port_type(self):
        report = audit('shop_12in_flared_4in_aero', port_type='slot', slot_width_cm=20, slot_height_cm=5)
        self.assertEqual((report.setup.diameter_cm, report.setup.flaring), (None, 'flared_both'))
        report = audit('birch_18in_slot_port', port_type='circular', diameter_cm=20)
        self.assertEqual((report.setup.slot_width_cm, report.setup.slot_height_cm, report.setup.flaring),
                         (None, None, 'unflared'))

    def test_another_port_type_needs_its_size(self):
        self.assertEqual(self.refused('diameter_cm:', audit, 'birch_18in_slot_port', port_type='circular').code,
                         'missing_field')


def _add_preset_tests():
    for name in STATUS:
        def status(self, name=name):
            self.assertEqual(audit(name).status, STATUS[name])

        def reasons(self, name=name):
            self.assertEqual(codes(audit(name)), REASONS[name])

        def metrics(self, name=name):
            report, (velocity, length, pipe) = audit(name), METRICS[name]
            self.assertAlmostEqual(report.air.v_port_mps, velocity, delta=0.006)
            self.assertAlmostEqual(report.helmholtz.l_phys_cm, length, delta=0.06)
            self.assertAlmostEqual(report.pipe.f_pipe_hz, pipe, delta=0.6)

        def schema(self, name=name):
            found = audit(name).to_dict()
            self.assertEqual(set(found), REPORT_KEYS)
            self.assertEqual((found['schema_version'], found['kind'], found['applied'], found['live_sound_changed'],
                              found['ok'], found['preset']),
                             (1, 'port_velocity_audit', False, False, STATUS[name] != 'FAIL', name))
            self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)

        def round_trip(self, name=name):
            report = audit(name)
            again = pv.audit_port_velocity(**json.loads(json.dumps(report.to_dict()['inputs'])))
            self.assertEqual(dataclasses.replace(again, preset=name), report)

        def snippet(self, name=name):
            settings = audit(name).safe_settings
            self.assertTrue(pv.assert_cut_only(settings.recommended_trim_db, settings.limiter_dbfs,
                                               settings.camilladsp_yaml))

        def cure(self, name=name):
            """With the settings of the snippet nothing is left but the shape of the port."""
            settings = audit(name).safe_settings
            found = audit(name, trim_db=settings.recommended_trim_db, subsonic_hz=settings.subsonic_hz)
            self.assertLessEqual(codes(found), {'SLOT_THIN', 'PORT_TOO_LONG', 'PIPE_RESONANCE_NEAR',
                                                'PIPE_RESONANCE_LEAK'})

        def command_line(self, name=name):
            code, out, err = CommandLineTests.run_main('--preset', name)
            self.assertEqual((code, err), (int(STATUS[name] == 'FAIL'), ''))
            self.assertTrue(out.startswith(f'Port velocity: {STATUS[name]} ({name})'))

        def emitted(self, name=name):
            code, out, err = CommandLineTests.run_main('--preset', name, '--emit-yaml')
            self.assertEqual((code, out, err),
                             (int(STATUS[name] == 'FAIL'), audit(name).safe_settings.camilladsp_yaml, ''))

        for kind, test in (('status', status), ('reasons', reasons), ('metrics', metrics), ('schema', schema),
                           ('round_trip', round_trip), ('snippet', snippet), ('cure', cure),
                           ('command_line', command_line), ('emitted', emitted)):
            setattr(PresetTests, f'test_{kind}_{name}', test)


class ValidationTests(Case):
    def test_defaults(self):
        setup = pv.PortSetup('circular', 60, 30, 480, 10, diameter_cm=10)
        self.assertEqual((setup.port_count, setup.flaring, setup.crossover_hz, setup.subsonic_hz,
                          setup.subsonic_enabled, setup.limiter_dbfs, setup.trim_db, setup.ambient_temp_c,
                          setup.play_cap_min), (1, 'unflared', 80, None, True, -1, 0, 20, 240))

    def test_required(self):
        for base, names in ((BASE, ('port_type', 'diameter_cm', 'vb_liters', 'fb_hz', 'sd_cm2', 'xmax_mm')),
                            (SLOT, SLOT_SIZES)):
            for name in names:
                values = {key: value for key, value in base.items() if key != name}
                self.assertEqual(self.refused(name + ':', pv.audit_port_velocity, **values).code, 'missing_field')

    def test_sizes_of_the_other_type(self):
        self.refused('slot_width_cm:', audit, slot_width_cm=10)
        self.refused('slot_height_cm:', audit, slot_height_cm=10)
        self.refused('diameter_cm:', slot, diameter_cm=10)

    def test_unknown_argument(self):
        self.assertEqual(self.refused('boost_db:', audit, boost_db=3).code, 'unknown_field')

    def test_names(self):
        for value in NOT_NAMES:
            self.refused('port_type:', audit, port_type=value)
            self.refused('flaring:', audit, flaring=value)

    def test_alias_is_stored_canonical(self):
        self.assertEqual(audit(flaring='unflared_both'), audit(flaring='unflared'))
        self.assertEqual(audit(flaring='unflared_both').setup.flaring, 'unflared')

    def test_port_count(self):
        self.assertEqual(audit(port_count=16).setup.port_count, 16)
        for value in (0, -1, 17, 1.0, 1.5, *NOT_NUMBERS.values()):
            self.refused('port_count:', audit, port_count=value)

    def test_play_cap(self):
        self.assertEqual(audit(play_cap_min=240).setup.play_cap_min, 240)
        for value in (240.0001, 241, 1440, 0, -0.0, -1, *NOT_NUMBERS.values()):
            self.refused('play_cap_min:', audit, play_cap_min=value)

    def test_integers_become_floats(self):
        self.assertIs(type(audit(vb_liters=60).setup.vb_liters), float)

    def test_error_payload(self):
        error = self.refused('trim_db:', audit, trim_db=1)
        self.assertEqual((error.message, error.code), (str(error), 'invalid_argument'))
        self.assertEqual(pv.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            audit().setup.trim_db = 3

    def test_the_setup_checks_itself(self):
        self.refused('trim_db:', pv.PortSetup, **BASE, trim_db=1)

    def test_a_none_in_the_setup(self):
        self.refused('trim_db:', pv.PortSetup, **BASE, trim_db=None)

    def test_helpers_refuse_bad_values(self):
        calls = {'ambient_temp_c': pv.speed_of_sound, 'diameter_cm': pv.circular_area_cm2,
                 'slot_width_cm': lambda value: pv.slot_area_cm2(value, 5),
                 'slot_height_cm': lambda value: pv.slot_aspect_ratio(5, value),
                 'area_cm2': pv.equivalent_diameter_cm, 'vb_liters': lambda value: pv.effective_length_m(80, value, 30),
                 'fb_hz': pv.subsonic_floor_hz, 'l_eff_m': pv.pipe_resonance_hz,
                 'd_eq_cm': lambda value: pv.physical_length_m(1, value),
                 'sd_cm2': lambda value: pv.peak_volume_velocity(value, 10, 30),
                 'xmax_mm': lambda value: pv.peak_volume_velocity(500, value, 30),
                 'u_peak_m3s': pv.minimum_area_cm2, 'v_port_mps': pv.chuffing_verdict,
                 'f_pipe_hz': lambda value: pv.pipe_verdict(value, 80),
                 'crossover_hz': lambda value: pv.pipe_verdict(200, value), 'aspect_ratio': pv.aspect_verdict,
                 'flaring': pv.end_correction_factor, 'port_count': lambda value: pv.circular_area_cm2(10, value)}
        for name, call in calls.items():
            for value in (*NOT_NUMBERS.values(), None, -1000):
                self.refused(name + ':', call, value)


def _add_validation_tests():
    for name, (low, high, _) in pv.LIMITS.items():
        run = slot if name in SLOT_SIZES else audit

        for kind, value in NOT_NUMBERS.items():
            def bad(self, name=name, value=value, run=run):
                self.refused(name + ':', run, **{name: value})
            setattr(ValidationTests, f'test_{name}_refuses_{kind}', bad)

        def outside(self, name=name, low=low, high=high, run=run):
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF), low - 1000, high + 100000):
                self.refused(name + ':', run, **{name: value})

        def edges(self, name=name, low=low, high=high, run=run):
            """Both ends of the range give a whole report that is plain JSON."""
            others = {'crossover_hz': 250.0} if name == 'fb_hz' else {'fb_hz': 25.0} if name == 'crossover_hz' else {}
            for value in (low, high):
                report = run(**{**others, name: value})
                self.assertEqual(getattr(report.setup, name), value)
                json.dumps(report.to_dict(), allow_nan=False)

        setattr(ValidationTests, f'test_{name}_outside', outside)
        setattr(ValidationTests, f'test_{name}_edges', edges)


class ReportTests(Case):
    def test_findings_and_texts_agree(self):
        for preset in STATUS:
            found = audit(preset).to_dict()
            self.assertEqual(len(found['warnings']) + len(found['violations']), len(REASONS[preset]))
            wanted = {'chuffing', 'port_length', 'pipe_resonance', 'subsonic', 'limits'}
            if found['inputs']['port_type'] == 'slot':
                wanted.add('slot_aspect')
            self.assertEqual({item['category'] for item in found['findings']}, wanted)

    def test_everything_that_did_not_pass_has_advice(self):
        for preset in STATUS:
            for item in audit(preset).findings:
                self.assertEqual(bool(item.recommendations), item.severity != 'PASS')

    def test_failures_come_first(self):
        report = audit('long_port_pipe_leak')
        self.assertTrue(report.recommendations()[0].startswith('Lower the crossover'))

    def test_no_minus_zero(self):
        self.assertNotIn('-0.0,', json.dumps(audit(trim_db=-0.0).to_dict()))

    def test_deterministic(self):
        self.assertEqual(audit().to_dict(), audit().to_dict())

    def test_inputs_cover_every_field(self):
        self.assertEqual(set(audit().to_dict()['inputs']), NAMES)


class CommandLineTests(Case):
    ARGS = ('--preset', 'shop_12in_flared_4in_aero')
    SLOT_ARGS = ('--preset', 'birch_18in_slot_port')
    WANTED = {'flaring': 'flared_one', 'diameter_cm': 12.5, 'port_count': 2, 'vb_liters': 77.0, 'fb_hz': 27.0,
              'sd_cm2': 444.0, 'xmax_mm': 9.5, 'crossover_hz': 95.0, 'subsonic_hz': 23.5, 'limiter_dbfs': -2.5,
              'trim_db': -1.5, 'ambient_temp_c': 33.0, 'play_cap_min': 77.0}
    SLOT_WANTED = {'slot_width_cm': 44.0, 'slot_height_cm': 7.5}

    @staticmethod
    def run_main(*argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = pv.main(list(argv))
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
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.port_velocity_advisor', *argv],
                              cwd=ROOT, text=True, timeout=60, **options)

    def test_json(self):
        code, out, _ = self.run_main(*self.ARGS, '--json')
        self.assertEqual((code, json.loads(out)), (0, audit(self.ARGS[1]).to_dict()))

    def test_list_presets(self):
        code, out, _ = self.run_main('--list-presets')
        self.assertEqual(code, 0)
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        code, out, _ = self.run_main('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, pv.list_presets()))

    def test_all(self):
        code, out, _ = self.run_main('--all')
        self.assertEqual((code, out.count('Port velocity: ')), (1, 9))
        for name, status in STATUS.items():
            self.assertRegex(out, rf'(?m)^  {status}  {name} ')

    def test_all_json(self):
        code, out, _ = self.run_main('--all', '--json')
        found = json.loads(out)
        self.assertEqual((code, found['kind'], found['status'], found['ok'], found['applied'],
                          found['live_sound_changed']), (1, 'port_velocity_audit_set', 'FAIL', False, False, False))
        self.assertEqual({item['preset']: item['status'] for item in found['reports']}, STATUS)

    def test_all_with_a_replaced_value(self):
        out = self.run_main('--all', '--no-subsonic', '--json')[1]
        self.assertEqual({item['status'] for item in json.loads(out)['reports']}, {'FAIL'})

    def test_all_with_a_bad_value(self):
        self.assertIn('trim_db:', self.bad('--all', '--trim-db', '1'))

    def test_without_a_preset(self):
        argv = [part for name, value in {**self.WANTED, 'port_type': 'circular'}.items()
                for part in ('--' + name.replace('_', '-'), str(value))]
        code, out, _ = self.run_main(*argv, '--json')
        self.assertIn(code, (0, 1))
        self.assertEqual(json.loads(out)['inputs'],
                         {**self.WANTED, 'port_type': 'circular', 'slot_width_cm': None, 'slot_height_cm': None,
                          'subsonic_enabled': True})

    def test_the_options_cover_every_field(self):
        self.assertEqual({*self.WANTED, *self.SLOT_WANTED, 'port_type', 'subsonic_enabled'}, NAMES)

    def test_port_type(self):
        out = self.run_main(*self.ARGS, '--port-type', 'slot', '--slot-width-cm', '20', '--slot-height-cm', '5',
                            '--json')[1]
        self.assertEqual(json.loads(out)['inputs']['port_type'], 'slot')

    def test_every_flaring(self):
        for flaring in FACTORS:
            out = self.run_main(*self.SLOT_ARGS, '--flaring', flaring, '--json')[1]
            self.assertEqual(json.loads(out)['helmholtz']['end_correction_k'], FACTORS[flaring])

    def test_no_subsonic(self):
        for argv in (('--subsonic-hz', '0'), ('--subsonic-hz', 'none'), ('--subsonic-hz', 'None'), ('--no-subsonic',)):
            code, out, err = self.run_main(*self.ARGS, *argv)
            self.assertEqual((code, err), (1, ''))
            self.assertIn('[FAIL] SUBSONIC_MISSING', out)

    def test_low_subsonic(self):
        code, out, _ = self.run_main(*self.ARGS, '--subsonic-hz', '15')
        self.assertEqual(code, 1)
        self.assertIn('[FAIL] SUBSONIC_TOO_LOW', out)

    def test_invalid_subsonic(self):
        for value in ('-1', '-20.5', 'nan', 'inf', '1e9'):
            self.assertIn('error: subsonic_hz:', self.bad(*self.ARGS, '--subsonic-hz', value))
        for value in ('off', '', '-inf'):
            self.assertIn('--subsonic-hz', self.bad(*self.ARGS, '--subsonic-hz', value))

    def test_subsonic_options_exclude_each_other(self):
        self.bad(*self.ARGS, '--subsonic-hz', '24', '--no-subsonic')

    def test_emit_yaml_of_a_box_without_a_subsonic_has_one(self):
        code, out, _ = self.run_main(*self.ARGS, '--no-subsonic', '--emit-yaml')
        self.assertEqual(code, 1)
        self.assertIn('freq: 22.5\n', out)
        self.assertTrue(out.startswith('filters:\n'))
        self.assertTrue(pv.assert_cut_only(camilladsp_yaml=out))

    def test_emit_yaml_stands_alone(self):
        for argv in (('--all',), ('--list-presets',), (*self.ARGS, '--json')):
            self.bad(*argv, '--emit-yaml')

    def test_emit_yaml_refuses(self):
        self.bad(*self.ARGS, '--emit-yaml', '--trim-db', '0.5')

    def test_emit_yaml_is_checked_again(self):
        with mock.patch.object(pv, 'render_camilladsp_yaml', return_value=YAML.replace('-3.0', '3.0')):
            self.assertIn('gain', self.bad(*self.ARGS, '--emit-yaml'))

    def test_nothing_given(self):
        self.assertIn('is required', self.bad())

    def test_unknown_preset(self):
        self.assertIn('error: preset:', self.bad('--preset', 'unknown'))

    def test_modes_exclude_each_other(self):
        self.bad('--all', *self.ARGS)
        self.bad('--all', '--list-presets')

    def test_wrong_arguments(self):
        for argv in (('--boost', '3'), ('--fb-hz',), ('--fb-hz', 'high'), ('two\nlines',), ('--ambient', '3'),
                     ('--port-count', '1.5')):
            self.bad(*self.ARGS, *argv)

    def test_invalid_value_with_json(self):
        code, out, err = self.run_main(*self.ARGS, '--fb-hz', '0', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: fb_hz:'))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_text_shows_all_parts(self):
        out = self.run_main('--preset', 'undersized_3in_pvc_12in')[1]
        for part in ('Box', 'Driver', 'Port', 'Length', 'Air velocity', 'Mach', 'Pipe resonance', 'Subsonic',
                     'Smallest area', 'Limits', 'Checks:', '[FAIL]', 'Recommendations:', 'Assumptions:', 'clip_limit',
                     'Read-only'):
            self.assertIn(part, out)

    def test_as_a_module(self):
        for name, code in (('birch_18in_slot_port', 0), ('garage_15in_thin_slot', 0), ('missing_subsonic_15in', 1)):
            done = self.module('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (code, ''))
            self.assertEqual(json.loads(done.stdout)['status'], STATUS[name])

    def test_invalid_as_a_module(self):
        done = self.module('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: preset:'))

    def left(self, *argv, stderr=subprocess.PIPE):
        """Run the module with a stdout whose reader has gone."""
        read, write = os.pipe()
        os.close(read)
        try:
            return self.module(*argv, capture_output=False, stdout=write, stderr=stderr)
        finally:
            os.close(write)

    def test_a_reader_that_left_keeps_the_verdict(self):
        failing = ('--preset', 'missing_subsonic_15in')
        for argv, code in ((self.ARGS, 0), ((*self.ARGS, '--json'), 0), ((*self.ARGS, '--emit-yaml'), 0),
                           (('--preset', 'garage_15in_thin_slot'), 0), (('--list-presets',), 0),
                           (('--list-presets', '--json'), 0), (('--help',), 0), (failing, 1),
                           ((*failing, '--json'), 1), ((*failing, '--emit-yaml'), 1), (('--all',), 1),
                           (('--all', '--json'), 1)):
            with self.subTest(argv=argv):
                done = self.left(*argv)
                self.assertEqual((done.returncode, done.stderr), (code, ''))

    def test_a_reader_that_left_keeps_invalid(self):
        # Only the usual error line, and nothing about the pipe.
        for argv in (('--bogus',), ('--preset', 'unknown'), (*self.ARGS, '--fb-hz', '0', '--json')):
            with self.subTest(argv=argv):
                done = self.left(*argv)
                self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1))
                self.assertTrue(done.stderr.startswith('error: '))

    def test_a_reader_of_both_streams_that_left(self):
        for argv, code in ((self.ARGS, 0), (('--all',), 1), (('--bogus',), 2), (('--preset', 'unknown', '--json'), 2)):
            with self.subTest(argv=argv):
                self.assertEqual(self.left(*argv, stderr=subprocess.STDOUT).returncode, code)

    def test_a_reader_that_leaves_halfway(self):
        with subprocess.Popen([sys.executable, '-m', 'garage_audio.port_velocity_advisor', '--all', '--json'], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            self.assertEqual(process.stdout.readline(), '{\n')
            process.stdout.close()
            self.assertEqual((process.stderr.read(), process.wait(60)), ('', 1))

    def test_a_closed_stdout(self):
        for name, code in (('birch_18in_slot_port', 0), ('missing_subsonic_15in', 1)):
            with mock.patch.object(pv.sys, 'stdout', None):
                self.assertEqual(pv.main(['--preset', name]), code)

    def test_broken_pipe_while_printing(self):
        for name, code in (('birch_18in_slot_port', 0), ('missing_subsonic_15in', 1), ('unknown', 2)):
            with open(os.devnull, 'w') as target, mock.patch.object(pv.sys, 'stderr', io.StringIO()) as err, \
                    mock.patch.object(pv.sys, 'stdout', mock.Mock(fileno=target.fileno)) as out:
                out.write.side_effect = BrokenPipeError
                self.assertEqual(pv.main(['--preset', name, '--json']), code)
                out.write.assert_called()
            self.assertEqual(err.getvalue().count('\n'), int(code == 2))

    def test_one_port_is_recommended_once(self):
        for name, wanted in (('undersized_3in_pvc_12in', 1), ('garage_15in_dual_4in_aero', 2)):
            sizes = re.search(r'recommended:\n +(.*)', self.run_main('--preset', name)[1]).group(1).split(', or ')
            self.assertEqual(len(sizes), wanted + 1)
            self.assertEqual(len(sizes), len(set(sizes)))


def _add_command_line_tests():
    for args, options in ((CommandLineTests.ARGS, CommandLineTests.WANTED),
                          (CommandLineTests.SLOT_ARGS, CommandLineTests.SLOT_WANTED)):
        for name, wanted in options.items():
            option = '--' + name.replace('_', '-')

            def replaces(self, name=name, wanted=wanted, option=option, args=args):
                out = self.run_main(*args, option, str(wanted), '--json')[1]
                self.assertEqual(json.loads(out)['inputs'], {**audit(args[1]).setup.to_dict(), name: wanted})

            def refuses(self, name=name, wanted=wanted, option=option, args=args):
                values = {str: ('unknown',), int: ('0', '17', '-1')}.get(type(wanted), ('nan', 'inf', '1e9'))
                for value in values:
                    self.assertIn(f'error: {name}:', self.bad(*args, option, value))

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
        pattern = r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/\w|\.ts\.net|\.loc[a]l\b|\bhw:\d|://\w'
        for text in (self.TEXT, Path(__file__).read_text(encoding='utf-8'), json.dumps(pv.list_presets()),
                     json.dumps(audit('undersized_3in_pvc_12in').to_dict())):
            self.assertIsNone(re.search(pattern, text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(pv).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 7)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertIn("    'thermal_compression_advisor.py',\n    'port_velocity_advisor.py',\n", text)
        self.assertEqual(text.count("'port_velocity_advisor.py'"), 1)


_add_physics_tests()
_add_safe_port_tests()
_add_preset_tests()
_add_validation_tests()
_add_command_line_tests()


if __name__ == '__main__':
    unittest.main()
