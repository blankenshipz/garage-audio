"""The subwoofer enclosure alignment engine: alignments, port, excursion, refusals, YAML, command line and guide.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Expected values are worked
out here again from the formulas and not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/subwoofer_enclosure_alignment_engine.py.
"""
import ast
import cmath
import contextlib
import copy
import dataclasses
import io
import json
import math
import random
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import subwoofer_enclosure_alignment_engine as se
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.subwoofer_excursion_protection_engine import parse_yaml

NAME = 'garage_audio.subwoofer_enclosure_alignment_engine'
MODULE = ROOT / 'garage_audio/subwoofer_enclosure_alignment_engine.py'
GUIDE = ROOT / 'docs/subwoofer-enclosure-alignment-engine.md'
NAN, INF = math.nan, math.inf
SAFE = ('sealed_12in_compact_qtc071', 'ported_12in_garage_28hz_tuning', 'ported_15in_high_output_24hz',
        'sealed_10in_under_bench_high_qtc')
UNSAFE = ('unsafe_ported_no_subsonic', 'unsafe_ported_subsonic_below_floor')
SEALED, PORTED = SAFE[0], SAFE[1]
BUTTERWORTH = 1 / math.sqrt(2)


def values(preset=PORTED, **changes):
    """The JSON of a preset with changes like driver__fs_hz=30; a value of ... removes the field."""
    data = copy.deepcopy(se.PRESETS[preset])
    del data['description']
    for key, value in changes.items():
        section, name = key.split('__')
        if value is ...:
            data.setdefault(section, {}).pop(name, None)
        else:
            data.setdefault(section, {})[name] = value
    return data


def system(preset=PORTED, **changes):
    return se.load_system(values(preset, **changes))


def results(preset=PORTED, **changes):
    return se.analyze(system(preset, **changes))['results']


def finding(report, check):
    return next(item for item in report['findings'] if item['check'] == check)


def run_main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = se.main(argv)
    return code, out.getvalue(), err.getvalue()


def module(*argv, data=None):
    """The command in a process of its own."""
    return subprocess.run([sys.executable, '-B', '-m', NAME, *argv], cwd=ROOT, capture_output=True, text=True,
                          input='' if data is None else data if isinstance(data, str) else json.dumps(data), timeout=60)


def phase_delay(response, frequency):
    """The group delay from the phase itself, by a central difference."""
    step = frequency * 1e-5
    turn = cmath.phase(response(frequency + step) / response(frequency - step))
    return -turn / (2 * math.pi * 2 * step)


class Case(unittest.TestCase):
    def refused(self, call, word='', code=None):
        with self.assertRaises(se.EnclosureAlignmentError) as caught:
            call()
        self.assertIn(word, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)


class DriverTests(Case):
    def test_ebp(self):
        self.assertAlmostEqual(se.efficiency_bandwidth_product(28, 0.4), 70)

    def test_recommendation_and_its_limits(self):
        for ebp, wanted in ((20, 'sealed'), (49.999, 'sealed'), (50, 'either'), (90, 'either'), (90.001, 'ported'),
                            (200, 'ported'), (None, 'unknown')):
            self.assertEqual(se.recommend_enclosure(ebp), wanted, ebp)

    def test_without_qes_the_ebp_is_unknown(self):
        found = results(driver__qes=...)
        self.assertIsNone(found['ebp_hz'])
        self.assertEqual((found['recommended_enclosure'], found['sensitivity_source']), ('unknown', 'from_qts'))

    def test_the_wrong_kind_of_box_warns(self):
        report = se.analyze(system(SEALED, driver__qts=0.2, driver__qes=0.22))
        self.assertEqual(finding(report, 'enclosure_type')['verdict'], 'warn')

    def test_qes_below_qts_is_impossible(self):
        self.refused(lambda: system(driver__qes=0.3), 'driver.qes')

    def test_implied_sensitivity(self):
        # The well-known form: 112.1 dB + 10 log10(9.64e-10 Fs^3 Vas / Qes), with Vas in litres.
        wanted = 112.1 + 10 * math.log10(9.64e-10 * 28 ** 3 * 100 / 0.39)
        self.assertAlmostEqual(se.implied_sensitivity_db(28, 0.39, 100), wanted, delta=0.15)

    def test_a_stated_sensitivity_is_used_and_checked(self):
        report = se.analyze(system(driver__sensitivity_db_1w1m=95.0))
        self.assertEqual(report['results']['sensitivity_source'], 'stated')
        self.assertEqual(finding(report, 'driver_parameters')['verdict'], 'warn')


class SealedTests(Case):
    def test_qtc_and_fc(self):
        for fs, qts, vas, vb in ((24, 0.45, 90, 61.3), (30, 0.5, 40, 16), (20, 0.3, 300, 50)):
            alpha, qtc, fc = se.sealed_alignment(fs, qts, vas, vb)
            self.assertAlmostEqual(alpha, vas / vb, places=12)
            self.assertAlmostEqual(qtc, qts * math.sqrt(1 + vas / vb), places=12)
            self.assertAlmostEqual(fc, fs * math.sqrt(1 + vas / vb), places=12)

    def test_the_report_has_them_too(self):
        found = results(SEALED)
        self.assertAlmostEqual(found['qtc'], 0.45 * math.sqrt(1 + 90 / 61.3), places=6)
        self.assertAlmostEqual(found['fc_hz'], 24 * math.sqrt(1 + 90 / 61.3), places=6)

    def test_butterworth_f3_is_fc(self):
        self.assertAlmostEqual(se.sealed_f3_hz(37.5, BUTTERWORTH), 37.5, places=10)

    def test_the_level_at_f3_is_half_the_power(self):
        for qtc in (0.4, 0.5, 0.6, BUTTERWORTH, 0.9, 1.2, 2.0):
            level = abs(se.sealed_response(se.sealed_f3_hz(40, qtc), 40, qtc)) ** 2
            self.assertAlmostEqual(level, 0.5, places=12)

    def test_f3_moves_with_qtc(self):
        self.assertGreater(se.sealed_f3_hz(40, 0.5), 40)
        self.assertLess(se.sealed_f3_hz(40, 1.0), 40)

    def test_the_level_at_fc_is_qtc(self):
        self.assertAlmostEqual(abs(se.sealed_response(40, 40, 0.9)), 0.9, places=12)

    def test_slope_is_12_db_per_octave(self):
        low = [20 * math.log10(abs(se.sealed_response(f, 40, 0.7))) for f in (0.5, 1)]
        self.assertAlmostEqual(low[1] - low[0], 12.04, delta=0.01)

    def test_group_delay_is_the_derivative_of_the_phase(self):
        for f in (10, 25, 40, 90):
            wanted = phase_delay(lambda x: se.sealed_response(x, 40, 0.8), f)
            self.assertAlmostEqual(se.sealed_group_delay_s(f, 40, 0.8), wanted, delta=1e-8)

    def test_group_delay_at_fc(self):
        # tau(Fc) = 2 Q / omega_c for a 2nd-order high-pass.
        self.assertAlmostEqual(se.sealed_group_delay_s(40, 40, 0.8), 2 * 0.8 / (2 * math.pi * 40), places=12)

    def test_peak(self):
        self.assertEqual(se.sealed_peak_db(0.7), 0)
        highest = max(abs(se.sealed_response(f / 10, 40, 1.1)) for f in range(200, 2000))
        self.assertAlmostEqual(se.sealed_peak_db(1.1), 20 * math.log10(highest), places=4)

    def test_the_cone_moves_most_at_low_frequencies(self):
        points = se.sweep(system(SEALED), 6)['points']
        moves = [point['unprotected_excursion_mm'] for point in points]
        self.assertEqual(moves, sorted(moves, reverse=True))

    def test_a_smaller_box_moves_the_cone_less(self):
        self.assertLess(results(SEALED, enclosure__volume_liters=30.0)['peak_excursion_mm'],
                        results(SEALED)['peak_excursion_mm'])

    def test_a_high_qtc_warns(self):
        report = se.analyze(system(SEALED, enclosure__volume_liters=8.0))
        self.assertEqual(finding(report, 'sealed_qtc')['verdict'], 'warn')


class PortedTests(Case):
    ARGS = 28.0, 0.36, 100.0, 85.0, 24.0, 7.0

    @staticmethod
    def network(f, fs, qts, vas, vb, fb, ql):
        """(H, cone) from the acoustic network: moving mass, suspension and losses against port, leak and air."""
        s, h = 1j * f / fs, fb / fs
        spring = (vas / vb) * s ** 2 / (s ** 2 + s * h / ql + h ** 2)
        cone = s ** 2 / (s ** 2 + s / qts + 1 + spring)
        return cone * s ** 2 / (s ** 2 + s * h / ql + h ** 2), cone

    def test_response_is_that_of_the_network(self):
        coefficients = se.ported_coefficients(*self.ARGS)
        for f in (8, 15, 24, 28, 40, 100):
            self.assertAlmostEqual(abs(se.ported_response(f, coefficients) - self.network(f, *self.ARGS)[0]), 0, places=12)

    def test_cone_is_that_of_the_network(self):
        item = system(enclosure__tuning_hz=24.0)
        for f in (8, 15, 24, 28, 40, 100):
            cone = se._motion(item, se._box(item), f)[1]
            self.assertAlmostEqual(abs(cone - self.network(f, *self.ARGS)[1]), 0, places=12)

    def test_lossless_coefficients(self):
        f0, a3, a2, a1 = se.ported_coefficients(28, 0.36, 100, 85, 24, 1e9)
        h, alpha = 24 / 28, 100 / 85
        self.assertAlmostEqual(f0, math.sqrt(28 * 24))
        self.assertAlmostEqual(a3, 1 / (0.36 * math.sqrt(h)), places=6)
        self.assertAlmostEqual(a2, (1 + alpha + h ** 2) / h, places=6)
        self.assertAlmostEqual(a1, math.sqrt(h) / 0.36, places=6)

    def test_butterworth_alignment(self):
        # The lossless B4: h = 1, alpha = sqrt(2), Qts = 0.3827 and F3 = Fs.
        coefficients = se.ported_coefficients(30, 1 / math.sqrt(4 + 2 * math.sqrt(2)), math.sqrt(2) * 50, 50, 30, 1e9)
        self.assertAlmostEqual(coefficients[1], 2.6131, places=4)
        self.assertAlmostEqual(coefficients[2], 3.4142, places=4)
        self.assertAlmostEqual(se.ported_f3_hz(coefficients), 30, places=4)

    def test_f3_is_half_the_power(self):
        for changes in ({}, {'driver__qts': 0.2, 'driver__qes': 0.22}, {'enclosure__tuning_hz': 20.0}):
            fixed = se._box(system(**changes))
            self.assertAlmostEqual(abs(se.ported_response(se.ported_f3_hz(fixed), fixed)) ** 2, 0.5, places=9)

    def test_slope_is_24_db_per_octave(self):
        fixed = se._box(system())
        low = [20 * math.log10(abs(se.ported_response(f, fixed))) for f in (0.05, 0.1)]
        self.assertAlmostEqual(low[1] - low[0], 24.08, delta=0.02)

    def test_group_delay_is_the_derivative_of_the_phase(self):
        fixed = se._box(system())
        for f in (12, 20, 28, 50, 100):
            wanted = phase_delay(lambda x: se.ported_response(x, fixed), f)
            self.assertAlmostEqual(se.ported_group_delay_s(f, fixed), wanted, delta=1e-7)

    def test_ported_group_delay_is_above_that_of_a_sealed_box(self):
        self.assertGreater(results()['peak_group_delay_ms'], results(SEALED)['peak_group_delay_ms'])

    def test_cone_null_at_the_tuning_without_losses(self):
        item = system(enclosure__ql=1e6)
        box = se._box(item)
        at_fb = se._point(item, box, 28.0)['unprotected_excursion_mm']
        for f in (24.0, 32.0):
            self.assertGreater(se._point(item, box, f)['unprotected_excursion_mm'], 1000 * at_fb)

    def test_cone_minimum_near_the_tuning_with_losses(self):
        found = results()
        self.assertAlmostEqual(found['excursion_dip_mm_at_hz'], 28, delta=1)
        self.assertLess(found['excursion_dip_mm'], found['unloading_excursion_mm'] / 5)

    def test_the_cone_unloads_below_the_tuning(self):
        points = [point for point in se.sweep(system(), 12)['points'] if point['frequency_hz'] <= 28]
        moves = [point['unprotected_excursion_mm'] for point in points]
        self.assertEqual(moves, sorted(moves, reverse=True))
        self.assertGreater(moves[0], 5 * moves[-1])

    def test_far_below_the_tuning_the_box_has_no_spring(self):
        item = system()
        self.assertAlmostEqual(abs(se._motion(item, se._box(item), 0.01)[1]) / (0.01 / 28) ** 2, 1, places=3)

    def test_the_high_pass_holds_the_cone(self):
        found = results()
        self.assertGreater(found['unprotected_peak_excursion_mm'], 14)
        self.assertLess(found['peak_excursion_mm'], 14)

    def test_excursion_agrees_with_the_level_of_a_piston(self):
        # In a sealed box all sound is from the cone: p = rho omega^2 Sd x / (2 pi r).
        point = se.sweep(system(SEALED), 1)['points'][1]
        omega, x = 2 * math.pi * point['frequency_hz'], point['excursion_mm'] / 1000 / math.sqrt(2)
        pressure = 1.204 * omega ** 2 * 480e-4 * x / (2 * math.pi)
        self.assertAlmostEqual(20 * math.log10(pressure / 20e-6), point['spl_db'], places=4)


class SplTests(Case):
    def test_range_of_the_table(self):
        points = se.sweep(system(), 3)['points']
        self.assertEqual((points[0]['frequency_hz'], points[-1]['frequency_hz']), (15, 120))
        self.assertIn(28.0, [point['frequency_hz'] for point in points])

    def test_the_limit_is_xmax_or_the_rated_power(self):
        for point in se.sweep(system(), 6)['points']:
            free = 100 * 10 ** ((point['max_spl_db'] - point['spl_db']) / 10) * point['power_w'] / 100
            if point['limited_by'] == 'xmax':
                self.assertAlmostEqual(point['max_spl_db'], point['excursion_limited_spl_db'], places=5)
                self.assertLess(free, 400)
            else:
                self.assertAlmostEqual(free, 400, places=2)
                self.assertLess(point['max_spl_db'], point['excursion_limited_spl_db'])

    def test_twice_the_xmax_is_6_db(self):
        one, two = (se.sweep(system(SEALED, driver__xmax_mm=xmax), 1)['points'][0] for xmax in (7.0, 14.0))
        self.assertAlmostEqual(two['excursion_limited_spl_db'] - one['excursion_limited_spl_db'], 6.0206, places=3)

    def test_four_times_the_power_is_twice_the_excursion(self):
        one, two = (results(SEALED, dsp__amp_watts=watts)['peak_excursion_mm'] for watts in (50.0, 200.0))
        self.assertAlmostEqual(two / one, 2, places=5)

    def test_too_much_power_fails(self):
        report = se.analyze(system(SEALED, dsp__amp_watts=300.0))
        self.assertEqual((report['verdict'], finding(report, 'cone_excursion')['verdict']), ('fail', 'fail'))

    def test_the_advised_power_is_exact(self):
        watts = results(SEALED, dsp__amp_watts=300.0)['max_amp_watts']
        self.assertAlmostEqual(results(SEALED, dsp__amp_watts=watts)['peak_excursion_mm'], 14, places=4)

    def test_more_than_the_rated_power_fails(self):
        report = se.analyze(system(SEALED, dsp__amp_watts=600.0))
        self.assertEqual(finding(report, 'rated_power')['verdict'], 'fail')


class PortTests(Case):
    def test_length(self):
        area = math.pi * 14 ** 2 / 4
        wanted = 343 ** 2 * area * 1e-4 / ((2 * math.pi * 28) ** 2 * 0.085)
        self.assertAlmostEqual(se.port_effective_length_m(area, 28, 85), wanted, places=12)
        self.assertAlmostEqual(se.port_length_cm(area, 28, 85, 14), 100 * wanted - 0.732 * 14, places=10)
        self.assertAlmostEqual(results()['port_length_cm'], 100 * wanted - 0.732 * 14, places=5)

    def test_end_corrections(self):
        one, both = (se.port_length_cm(150, 28, 85, 14, ends) for ends in ('one_flanged', 'both_flanged'))
        self.assertAlmostEqual(one - both, (0.85 - 0.732) * 14, places=10)

    def test_the_length_gives_the_tuning_back(self):
        found = results()
        effective = (found['port_length_cm'] + 0.732 * 14) / 100
        tuning = 343 / (2 * math.pi) * math.sqrt(found['port_area_cm2'] * 1e-4 / (0.085 * effective))
        self.assertAlmostEqual(tuning, 28, places=5)

    def test_pipe_resonance(self):
        self.assertAlmostEqual(se.pipe_resonance_hz(0.686), 250)
        found = results()
        effective = (found['port_length_cm'] + 0.732 * 14) / 100
        self.assertAlmostEqual(found['pipe_resonance_hz'], 343 / (2 * effective), places=4)

    def test_pipe_resonance_warns_below_three_times_the_crossover(self):
        pipe = results()['pipe_resonance_hz']
        for crossover, wanted in ((pipe / 3 - 0.01, 'pass'), (pipe / 3 + 0.01, 'warn')):
            report = se.analyze(system(dsp__crossover_hz=crossover))
            self.assertEqual(finding(report, 'pipe_resonance')['verdict'], wanted)

    def test_velocity_is_inverse_to_the_area(self):
        speeds = [results(enclosure__port_diameter_cm=..., enclosure__port_area_cm2=area)['peak_port_velocity_mps']
                  for area in (100.0, 200.0, 400.0)]
        self.assertAlmostEqual(speeds[0] / speeds[1], 2, places=5)
        self.assertAlmostEqual(speeds[1] / speeds[2], 2, places=5)

    def test_velocity_is_that_of_the_air_volume(self):
        # At the tuning of a box without losses all sound is from the port.
        item = system(enclosure__ql=1e6)
        point = se._point(item, se._box(item), 28.0)
        pressure = 20e-6 * 10 ** (point['spl_db'] / 20)
        flow = pressure * 2 * math.pi / (1.204 * 2 * math.pi * 28) * math.sqrt(2)
        self.assertAlmostEqual(point['port_velocity_mps'], flow / (math.pi * 0.14 ** 2 / 4), places=4)

    def test_mach(self):
        found = results()
        self.assertAlmostEqual(found['peak_port_mach'], found['peak_port_velocity_mps'] / 343, places=6)

    def test_limits_of_the_air_speed(self):
        for speed, wanted in ((0, 'none'), (16.99, 'none'), (17.0, 'chuffing'), (34.2, 'chuffing'), (34.3, 'compression')):
            self.assertEqual(se.port_risk(speed), wanted, speed)
        for bad in (-1, NAN, INF, True, '17'):
            self.refused(lambda: se.port_risk(bad), 'velocity_mps')

    def test_a_small_port_chuffs_and_a_tiny_one_compresses(self):
        for diameter, verdict in ((12.0, 'warn'), (7.0, 'fail')):
            report = se.analyze(system(enclosure__port_diameter_cm=diameter))
            self.assertEqual(finding(report, 'port_velocity')['verdict'], verdict)

    def test_two_ports(self):
        one, two = results(), results(enclosure__port_count=2)
        self.assertAlmostEqual(two['port_area_cm2'], 2 * one['port_area_cm2'], places=4)
        self.assertAlmostEqual(two['port_effective_length_cm'], 2 * one['port_effective_length_cm'], places=4)

    def test_a_port_that_cannot_be_built_fails(self):
        report = se.analyze(system(enclosure__port_diameter_cm=2.0, enclosure__tuning_hz=60.0, dsp__subsonic_hpf_hz=45.0))
        self.assertLessEqual(report['results']['port_length_cm'], 0)
        self.assertEqual(finding(report, 'port_length')['verdict'], 'fail')

    def test_a_very_long_port_warns(self):
        report = se.analyze(system(enclosure__port_diameter_cm=20.0))
        self.assertEqual(finding(report, 'port_length')['verdict'], 'warn')


class RefusalTests(Case):
    """What is never clamped."""

    def test_floor(self):
        self.assertEqual(se.hpf_floor_hz(20), 18)
        self.assertAlmostEqual(se.hpf_floor_hz(40), 28)

    def test_disabled_high_pass(self):
        for value in (..., None, 0, 0.0, -0.0):
            self.refused(lambda: system(dsp__subsonic_hpf_hz=value), 'mandatory', 'unsafe_highpass')

    def test_high_pass_below_the_floor(self):
        for tuning, corner in ((28.0, 19.59), (20.0, 17.99), (40.0, 27.9), (28.0, 5.0), (28.0, -23.0)):
            self.refused(lambda: system(enclosure__tuning_hz=tuning, dsp__subsonic_hpf_hz=corner), 'refused',
                         'unsafe_highpass')

    def test_high_pass_at_the_floor(self):
        for tuning, corner in ((28.0, 19.6), (20.0, 18.0), (40.0, 28.0)):
            self.assertEqual(system(enclosure__tuning_hz=tuning, dsp__subsonic_hpf_hz=corner).dsp.subsonic_hpf_hz, corner)

    def test_high_pass_that_is_no_number(self):
        for value in (True, False, 'off', NAN, INF, [], 81.0):
            self.refused(lambda: system(dsp__subsonic_hpf_hz=value), 'dsp.subsonic_hpf_hz')

    def test_a_ported_system_cannot_be_made_in_python_either(self):
        safe = system()
        self.refused(lambda: dataclasses.replace(safe, dsp=se.Dsp()), 'mandatory', 'unsafe_highpass')

    def test_a_sealed_box_needs_none(self):
        self.assertEqual(system(SEALED).dsp.subsonic_hpf_hz, 0)
        self.assertEqual(system(SEALED, dsp__subsonic_hpf_hz=20.0).dsp.subsonic_hpf_hz, 20)

    def test_gains(self):
        for changes in ({'dsp__gain_db': 0.1}, {'dsp__gain_db': 1e-12}, {'dsp__shelf_gain_db': 3.0},
                        {'dsp__eq': [{'freq_hz': 30.0, 'gain_db': 6.0}]}):
            for preset in (SEALED, PORTED):
                self.refused(lambda: system(preset, **changes), 'only cuts', 'unsafe_setting')

    def test_shelf_q(self):
        self.assertEqual(system(dsp__shelf_q=0.7071).dsp.shelf_q, 0.7071)
        self.refused(lambda: system(dsp__shelf_q=0.70711), 'shelf_q', 'unsafe_setting')

    def test_limiter(self):
        for value in (-12.0, -0.1):
            self.assertEqual(system(dsp__limiter_dbfs=value).dsp.limiter_dbfs, value)
        for value in (-12.01, -0.09, 0.0, 3.0):
            self.refused(lambda: system(dsp__limiter_dbfs=value), 'limiter_dbfs', 'unsafe_setting')

    def test_every_driver_number(self):
        for name in se.Driver.LIMITS:
            for value in (0, -1.0, NAN, INF, -INF, True, '30', [], 10 ** 400):
                self.refused(lambda: system(**{f'driver__{name}': value}), f'driver.{name}')

    def test_every_box_number(self):
        for name in ('volume_liters', 'tuning_hz', 'port_diameter_cm', 'ql'):
            for value in (0, -1.0, NAN, INF, True, '30'):
                self.refused(lambda: system(**{f'enclosure__{name}': value}), f'enclosure.{name}')

    def test_enclosure_type(self):
        for value in ('vented', 'bandpass', 'Ported', '', 1, []):
            self.refused(lambda: system(enclosure__type=value), 'enclosure.type')

    def test_a_sealed_box_has_no_port(self):
        self.refused(lambda: system(SEALED, enclosure__tuning_hz=28.0), 'tuning_hz', 'conflict')

    def test_a_ported_box_needs_tuning_and_one_port_size(self):
        self.refused(lambda: system(enclosure__tuning_hz=...), 'tuning_hz', 'missing_field')
        self.refused(lambda: system(enclosure__port_diameter_cm=...), 'port_diameter_cm', 'missing_field')
        self.refused(lambda: system(enclosure__port_area_cm2=150.0), 'port_diameter_cm', 'conflict')

    def test_unknown_missing_and_null(self):
        self.refused(lambda: system(driver__fs=28.0), 'unknown field')
        self.refused(lambda: system(driver__fs_hz=...), 'driver.fs_hz', 'missing_field')
        self.refused(lambda: system(driver__qes=None), 'null')
        self.refused(lambda: se.load_system({**values(), 'room': {}}), 'unknown section')
        self.refused(lambda: se.load_system({'driver': values()['driver']}), 'enclosure', 'missing_field')
        self.refused(lambda: se.load_system([]), 'input')

    def test_eq(self):
        for value in (5, {}, [1], [{'freq_hz': 30.0}], [{'freq_hz': 30.0, 'gain_db': -1.0}] * 17):
            self.refused(lambda: system(dsp__eq=value), 'dsp.eq')

    def test_round_trip(self):
        for name in SAFE:
            data = se.preset_system(name).to_dict()
            self.assertEqual(se.load_system(json.loads(json.dumps(data))).to_dict(), data)


class JsonTests(Case):
    def test_what_is_refused(self):
        for text in ('{"driver": NaN}', '[Infinity]', '{"a": 1, "a": 2}', '{', '', '[' * 60000, '1' * 5000):
            self.refused(lambda: se.parse_json(text.encode()), 'input', 'invalid_json')
        self.refused(lambda: se.parse_json(b'\xff'), 'input', 'invalid_json')

    def test_size(self):
        self.assertEqual(se.parse_json(b'1' + b' ' * (se.MAX_INPUT_BYTES - 1)), 1)
        self.refused(lambda: se.parse_json(b'1' + b' ' * se.MAX_INPUT_BYTES), 'larger', 'invalid_json')

    def test_a_number_that_overflows(self):
        text = json.dumps(values()).replace('"fs_hz": 28.0', '"fs_hz": 1e999')
        self.refused(lambda: se.load_system(se.parse_json(text.encode())), 'driver.fs_hz')


class YamlTests(Case):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name=name):
                item = se.preset_system(name)
                options = ({'ported_sub_channels': [0, 1], 'port_tuning_hz': item.enclosure.tuning_hz}
                           if item.ported else {})
                report = lint_dsp_config(parse_yaml(se.emit_camilladsp_yaml(item)), **options)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_the_limiter_is_last(self):
        for name in SAFE:
            config = se.camilladsp_config(se.preset_system(name))
            self.assertEqual(config['pipeline'][-1]['names'][-1], 'output_limiter')
            self.assertEqual(config['filters']['output_limiter']['type'], 'Limiter')

    def test_the_high_pass_is_there_for_a_ported_box_only(self):
        self.assertEqual(se.camilladsp_config(system())['filters']['subsonic_highpass']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 23.0, 'order': 4})
        self.assertNotIn('subsonic_highpass', se.camilladsp_config(system(SEALED))['filters'])

    def test_neutral_devices(self):
        devices = se.camilladsp_config(system())['devices']
        self.assertEqual((devices['capture']['type'], devices['playback']['type']), ('Stdin', 'Stdout'))
        self.assertNotIn('device', {**devices['capture'], **devices['playback']})

    def test_the_text_says_what_the_config_says(self):
        for name in SAFE:
            item = se.preset_system(name)
            self.assertEqual(parse_yaml(se.emit_camilladsp_yaml(item)), se.camilladsp_config(item))

    def test_no_exponents(self):
        text = se.emit_camilladsp_yaml(system(dsp__gain_db=-1e-5, dsp__shelf_gain_db=-1e-9))
        self.assertIn('gain: -0.00001\n', text)
        self.assertIsNone(re.search(r'\d[eE][-+]?\d', text))

    def test_rounding_is_to_the_safe_side(self):
        tuning = 33.000000571
        item = system(enclosure__tuning_hz=tuning, dsp__subsonic_hpf_hz=0.7 * tuning, dsp__limiter_dbfs=-0.1000004)
        filters = parse_yaml(se.emit_camilladsp_yaml(item))['filters']
        self.assertGreaterEqual(filters['subsonic_highpass']['parameters']['freq'], 0.7 * tuning)
        self.assertLessEqual(filters['output_limiter']['parameters']['clip_limit'], -0.1000004)

    def test_level_of_the_model_is_that_of_the_configuration(self):
        item = system(dsp__gain_db=-3.0, dsp__shelf_gain_db=-4.0, dsp__eq=[{'freq_hz': 50.0, 'gain_db': -5.0, 'q': 2.0}],
                      dsp__limiter_dbfs=-0.1)
        spots = [20.0, 28.0, 50.0, 100.0]
        response = analyze_chain_response(se.camilladsp_config(item), frequencies_hz=spots)
        found = response['channels'][0]['magnitude_db']
        for spot, level in zip(spots, found):
            self.assertAlmostEqual(level, se._levels(item.dsp, spot)[1], delta=0.02)

    def test_a_failed_design_has_no_configuration(self):
        with self.assertRaises(se.UnsafeDesignError):
            se.emit_camilladsp_yaml(system(SEALED, dsp__amp_watts=300.0))

    def test_a_warning_of_the_linter_stops_it(self):
        for change in ({'verdict': 'warn'}, {'warnings': ['x']}, {'violations': ['x']}):
            with mock.patch.object(se, 'lint_dsp_config', return_value={
                    'verdict': 'pass', 'violations': [], 'warnings': [], **change}):
                self.refused(lambda: se.emit_camilladsp_yaml(system()), 'linter', 'unsafe_config')

    def test_random_systems_never_get_an_unsafe_configuration(self):
        source, written = random.Random(287), 0
        for _ in range(60):
            tuning = source.uniform(15, 50)
            item = system(enclosure__tuning_hz=tuning, dsp__subsonic_hpf_hz=min(80, se.hpf_floor_hz(tuning)
                          * source.uniform(1, 1.3)), dsp__gain_db=-source.uniform(0, 10),
                          dsp__shelf_gain_db=-source.uniform(0, 12), dsp__shelf_q=source.uniform(0.1, 0.7071),
                          dsp__limiter_dbfs=source.uniform(-12, -0.1), dsp__amp_watts=source.uniform(5, 400),
                          enclosure__port_diameter_cm=source.uniform(8, 20))
            try:
                config = parse_yaml(se.emit_camilladsp_yaml(item))
            except se.UnsafeDesignError:
                continue
            report = lint_dsp_config(config, ported_sub_channels=[0, 1], port_tuning_hz=tuning)
            self.assertEqual((report['verdict'], report['warnings']), ('pass', []))
            written += 1
        self.assertGreater(written, 20)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(tuple(se.PRESETS), SAFE + UNSAFE)

    def test_the_safe_ones_pass(self):
        for name in SAFE:
            report = se.analyze(se.preset_system(name))
            self.assertEqual({item['verdict'] for item in report['findings']}, {'pass'}, name)

    def test_the_unsafe_ones_are_refused(self):
        for name in UNSAFE:
            self.refused(lambda: se.preset_system(name), 'subsonic_hpf_hz', 'unsafe_highpass')

    def test_what_the_names_say(self):
        self.assertAlmostEqual(results(SEALED)['qtc'], 0.71, delta=0.005)
        self.assertGreater(results(SAFE[3])['qtc'], 0.9)
        self.assertEqual([se.PRESETS[name]['enclosure']['tuning_hz'] for name in SAFE[1:3]], [28, 24])

    def test_the_list_is_a_copy(self):
        se.list_presets()[SEALED]['driver']['fs_hz'] = 1
        self.assertEqual(se.PRESETS[SEALED]['driver']['fs_hz'], 24)

    def test_unknown(self):
        self.refused(lambda: se.preset_system('nope'), 'preset')


class CommandLineTests(Case):
    def refusal(self, done, word):
        """Exit status 2, JSON on the standard output, one line of text and no traceback."""
        self.assertEqual(done.returncode, 2, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report['ok'], report['refused']), (False, True))
        self.assertIn(word, report['error']['message'])
        self.assertTrue(done.stderr.startswith('error: '))
        self.assertEqual(done.stderr.count('\n'), 1)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for command in ('analyze', 'sweep', 'emit-yaml'):
                with self.subTest(name=name, command=command):
                    self.refusal(module(command, '--preset', name, '--json'), 'subsonic_hpf_hz')

    def test_a_refusal_as_text(self):
        done = module('emit-yaml', '--preset', UNSAFE[0])
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: dsp.subsonic_hpf_hz'))

    def test_every_hard_limit(self):
        for changes, word in (({'dsp__subsonic_hpf_hz': None}, 'subsonic_hpf_hz'),
                              ({'dsp__subsonic_hpf_hz': 19.5}, 'subsonic_hpf_hz'),
                              ({'dsp__gain_db': 1.0}, 'gain_db'), ({'dsp__shelf_gain_db': 1.0}, 'shelf_gain_db'),
                              ({'dsp__eq': [{'freq_hz': 30.0, 'gain_db': 3.0}]}, 'gain_db'),
                              ({'dsp__shelf_q': 0.8}, 'shelf_q'), ({'dsp__limiter_dbfs': 0.0}, 'limiter_dbfs'),
                              ({'dsp__limiter_dbfs': -13.0}, 'limiter_dbfs'), ({'driver__vas_liters': -5.0}, 'vas_liters'),
                              ({'enclosure__volume_liters': 0.0}, 'volume_liters'),
                              ({'enclosure__type': 'bandpass'}, 'enclosure.type')):
            with self.subTest(changes=changes):
                self.refusal(module('analyze', '--input', '-', '--json', data=values(**changes)), word)

    def test_bad_json(self):
        for text in ('{"driver": NaN}', '{"name": "a", "name": "b"}', 'nonsense', ''):
            self.refusal(module('analyze', '--input', '-', '--json', data=text), 'input')

    def test_wrong_arguments(self):
        for argv in ((), ('analyze',), ('analyze', '--preset', 'nope'), ('analyze', '--all', '--preset', SEALED),
                     ('emit-yaml', '--all'), ('sweep', '--preset', SEALED, '--points-per-octave', '5')):
            code, out, err = run_main(*argv)
            self.assertEqual((code, out), (2, ''), argv)
            self.assertTrue(err.startswith('error: '))

    def test_json_report(self):
        for name in SAFE:
            code, out, err = run_main('analyze', '--preset', name, '--json')
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(json.loads(out), json.loads(json.dumps(se.analyze(se.preset_system(name)))))

    def test_json_of_the_configuration(self):
        done = module('emit-yaml', '--preset', PORTED, '--json')
        report = json.loads(done.stdout)
        self.assertEqual((done.returncode, report['linter']), (0, {'verdict': 'pass', 'violations': [], 'warnings': []}))
        self.assertEqual(parse_yaml(report['camilladsp_yaml']), report['camilladsp_config'])

    def test_all_includes_the_refused_ones(self):
        code, out, _ = run_main('analyze', '--all', '--json')
        reports = json.loads(out)['reports']
        self.assertEqual((code, [item['name'] for item in reports]), (2, list(se.PRESETS)))
        self.assertEqual([item['refused'] for item in reports], [False] * 4 + [True] * 2)

    def test_presets(self):
        self.assertEqual(json.loads(run_main('presets', '--json')[1]), se.list_presets())
        text = run_main('presets')[1]
        for name in se.PRESETS:
            self.assertIn(name, text)

    def test_a_valid_design_that_fails_ends_with_1(self):
        data = values(SEALED, dsp__amp_watts=300.0)
        self.assertEqual(module('analyze', '--input', '-', data=data).returncode, 1)
        done = module('emit-yaml', '--input', '-', data=data)
        self.assertEqual((done.returncode, done.stdout), (1, ''))

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'sub.json')
            path.write_text(json.dumps(values()), encoding='utf-8')
            self.assertEqual(run_main('analyze', '--input', str(path))[0], 0)
            for bad in (folder, str(path) + 'x', 'a\0b'):
                self.assertEqual(run_main('analyze', '--input', bad)[0], 2)

    def test_help(self):
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stdout(io.StringIO()):
            se.main(['--help'])
        self.assertEqual(caught.exception.code, 0)


class GuideTests(Case):
    TEXT = GUIDE.read_text(encoding='utf-8')

    def test_every_output_is_verbatim(self):
        shown = re.findall(r'```sh\npython3 -m ' + re.escape(NAME) + r' ([^\n|]+); echo "exit \$\?"\n```\n\n'
                           r'```(?:text|yaml|json)\n(.*?)```', self.TEXT, re.S)
        self.assertGreaterEqual(len(shown), 6)
        for argv, wanted in shown:
            with self.subTest(argv=argv):
                code, out, err = run_main(*shlex.split(argv))
                self.assertEqual(f'{out}{err}exit {code}\n', wanted)

    def test_the_json_example_works(self):
        example = json.loads(re.search(r'```json\n(\{\n  "name".*?)```', self.TEXT, re.S)[1])
        self.assertTrue(se.analyze(se.load_system(example))['ok'])

    def test_every_check_is_explained(self):
        checks = set(re.findall(r"add\('([a-z_]+)'", MODULE.read_text(encoding='utf-8')))
        self.assertEqual(len(checks), 9)
        for check in checks:
            self.assertIn(f'| `{check}` |', self.TEXT)


class ModuleTests(Case):
    def test_standard_library_only(self):
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                self.assertTrue({item.name.split('.')[0] for item in node.names} <= sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                self.assertIn(node.module.split('.')[0], sys.stdlib_module_names)

    def test_the_synthetic_runner_has_this_suite_last(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("    'subwoofer_enclosure_alignment_engine.py',\n)\n"), 1)


if __name__ == '__main__':
    unittest.main()
