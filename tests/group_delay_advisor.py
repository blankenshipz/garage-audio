"""The group delay advisor: biquads, exact group delay, boxes, thresholds, verdicts, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The delays are worked out
here again from analog prototypes, finite differences and the equations of the box. Run it with
PYTHONPATH=. python3 -B tests/group_delay_advisor.py.
"""
import ast
import cmath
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
from garage_audio import audio_config
from garage_audio import group_delay_advisor as gd
from garage_audio import phase_advisor

MODULE = ROOT / 'garage_audio/group_delay_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '80', '', [80], {}, (80,), 1j, b'80', 10 ** 400, -10 ** 400)
NOT_NAMES = (0, 1, True, '', 'unknown', 'lr4', 'SEALED', [], ['LR4'], {}, NAN, b'LR4')
RATES = (8000, 44100, 48000, 96000, 192000, 384000)
FREQUENCIES = (20.0, 27.0, 40.0, 63.0, 80.0, 100.0, 160.0, 250.0)
FILTERS = tuple(name for name in gd.CROSSOVER_TOPOLOGIES if name != 'none')
SEALED = {'enclosure_type': 'sealed', 'enclosure_hz': 42.0, 'main_fc_hz': 55.0}
PORTED = {'enclosure_type': 'ported', 'enclosure_hz': 40.0, 'subsonic_topology': 'BW2', 'subsonic_hz': 28.0,
          'crossover_hz': 100.0, 'main_fc_hz': 55.0}
CUT = {'freq_hz': 45.0, 'q': 4.0, 'gain_db': -6.0}
STATUS = {'sealed-tight-lr4-pass': 'PASS', 'sealed-bessel-reference-pass': 'PASS', 'ported-balanced-lr4-pass': 'PASS',
          'ported-narrow-notch-warn': 'WARN', 'ported-stacked-subsonic-warn': 'WARN',
          'garage-pa-crossover-mismatch-warn': 'WARN', 'ported-lr8-ringing-fail': 'FAIL',
          'ported-missing-subsonic-fail': 'FAIL', 'one-note-bass-fail': 'FAIL'}
REASONS = {'ported-narrow-notch-warn': {'GROUP_DELAY_AUDIBLE', 'PEQ_NARROW'},
           'ported-stacked-subsonic-warn': {'GROUP_DELAY_AUDIBLE', 'SUBSONIC_STACKED'},
           'garage-pa-crossover-mismatch-warn': {'CROSSOVER_MISMATCH'},
           'ported-lr8-ringing-fail': {'GROUP_DELAY_EXCESSIVE'},
           'ported-missing-subsonic-fail': {'SUBSONIC_MISSING'},
           'one-note-bass-fail': {'GROUP_DELAY_EXCESSIVE', 'CROSSOVER_SPLIT', 'PEQ_NARROW', 'SUBSONIC_STACKED'}}
DOMINANT = {'sealed-tight-lr4-pass': 'crossover_lpf', 'sealed-bessel-reference-pass': 'crossover_lpf',
            'ported-balanced-lr4-pass': 'acoustic_enclosure', 'ported-narrow-notch-warn': 'acoustic_enclosure',
            'ported-stacked-subsonic-warn': 'subsonic_hpf', 'garage-pa-crossover-mismatch-warn': 'crossover_lpf',
            'ported-lr8-ringing-fail': 'crossover_lpf', 'ported-missing-subsonic-fail': 'acoustic_enclosure',
            'one-note-bass-fail': 'crossover_lpf'}
ADVICE = {'ported-narrow-notch-warn': 'Widen', 'ported-stacked-subsonic-warn': 'down to 24 Hz',
          'garage-pa-crossover-mismatch-warn': 'Set sub_delay_ms to 0.0',
          'ported-lr8-ringing-fail': 'LR4 instead of LR8', 'ported-missing-subsonic-fail': 'Add a BW4 subsonic',
          'one-note-bass-fail': 'LR4 instead of LR8'}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs',
               'audibility', 'crossover', 'recommended_subsonic_hz', 'curve', 'findings', 'recommendations',
               'warnings', 'violations', 'not_judged', 'assumptions', 'safety_note'}

# Denominators of the analog low-pass prototypes, lowest power first, written down from the textbook polynomials.
R2, A4, B4 = math.sqrt(2), 2 * math.sin(math.pi / 8), 2 * math.sin(3 * math.pi / 8)
PROTOTYPES = {'LR2': ((1, 1), (1, 1)), 'BW2': ((1, R2, 1),), 'LR4': ((1, R2, 1),) * 2,
              'BW4': ((1, A4, 1), (1, B4, 1)), 'LR8': ((1, A4, 1), (1, B4, 1)) * 2,
              'BS2': ((3, 3, 1),), 'BS4': ((105, 105, 45, 10, 1),)}


def _bessel_corner(coefficients):
    """Where the Bessel polynomial is at -3 dB, by bisection."""
    low, high = 0.5, 5.0
    for _ in range(100):
        middle = (low + high) / 2
        size = abs(sum(value * (1j * middle) ** power for power, value in enumerate(coefficients)))
        low, high = (middle, high) if size < coefficients[0] * R2 else (low, middle)
    return low


CORNERS = {name: _bessel_corner(PROTOTYPES[name][0]) if name.startswith('BS') else 1.0 for name in PROTOTYPES}


def analog(name, x):
    """(magnitude, normalized group delay) of a low-pass prototype at x times its corner."""
    corner, size, delay = CORNERS[name], 1.0, 0.0
    s = 1j * x * corner
    for part in PROTOTYPES[name]:
        value = sum(item * s ** power for power, item in enumerate(part))
        slope = sum(power * item * s ** (power - 1) for power, item in enumerate(part) if power)
        size *= part[0] / abs(value)
        delay += (slope / value).real * corner
    return size, delay


def expected(name, kind, corner, freq, rate):
    """(dB, ms) of a digital filter from its prototype: the bilinear transform is a warp of the frequency axis."""
    at_corner, at_freq = (math.tan(math.pi * item / rate) for item in (corner, freq))
    x, slope = at_freq / at_corner, (1 + at_freq ** 2) / 2 / at_corner      # slope: dx / d(omega)
    size, delay = analog(name, x if kind == 'lowpass' else 1 / x)
    if kind == 'highpass':                                                  # d(1/x) = -dx / x^2
        delay /= x * x
    return 20 * math.log10(size), 1000 * delay * slope / rate


def numeric_delay_ms(phase, freq):
    """-d(phase) / d(omega) by a central difference of the fourth order."""
    step = freq * 1e-3
    slope = (8 * (phase(freq + step) - phase(freq - step)) - phase(freq + 2 * step) + phase(freq - 2 * step))
    return -1000 * slope / (12 * step) / (2 * math.pi)


def audit(preset=None, **values):
    return gd.audit_group_delay(preset, **values)


def sealed(**values):
    return audit(**{**SEALED, **values})


def ported(**values):
    return audit(**{**PORTED, **values})


class Case(unittest.TestCase):
    def codes(self, report):
        return {item.code: item.severity for item in report.findings}

    def has(self, report, code, severity):
        self.assertEqual(self.codes(report).get(code), severity, self.codes(report))

    def refused(self, start, function, *args, code=None, **kwargs):
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, gd.GroupDelayAdvisorError)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)
        self.assertEqual(str(caught.exception), caught.exception.message)
        if code is not None:
            self.assertEqual(caught.exception.code, code)
        return caught.exception


def add(case, name, test):
    """Add a generated test; a name that is taken would hide a test."""
    name = 'test_' + re.sub(r'\W', '_', name)
    if name in vars(case):
        raise AssertionError(f'{name} is there twice')
    setattr(case, name, test)


class BiquadTests(Case):
    def test_normalized(self):
        for item in (gd.lowpass_biquad(80, 0.7), gd.highpass_biquad(80, 0.7), gd.peaking_biquad(80, 3, -6)):
            self.assertEqual((len(item), item[3]), (6, 1.0))

    def test_cookbook_lowpass(self):
        w = 2 * math.pi * 1000 / 48000
        alpha, cosine = math.sin(w) / (2 * 0.8), math.cos(w)
        wanted = [(1 - cosine) / 2, 1 - cosine, (1 - cosine) / 2, 1 + alpha, -2 * cosine, 1 - alpha]
        for value, other in zip(gd.lowpass_biquad(1000, 0.8), wanted):
            self.assertAlmostEqual(value, other / wanted[3], 14)

    def test_cookbook_highpass(self):
        w = 2 * math.pi * 1000 / 48000
        alpha, cosine = math.sin(w) / (2 * 0.8), math.cos(w)
        wanted = [(1 + cosine) / 2, -1 - cosine, (1 + cosine) / 2, 1 + alpha, -2 * cosine, 1 - alpha]
        for value, other in zip(gd.highpass_biquad(1000, 0.8), wanted):
            self.assertAlmostEqual(value, other / wanted[3], 14)

    def test_cookbook_peaking(self):
        w, a = 2 * math.pi * 1000 / 48000, 10 ** (-9 / 40)
        alpha, cosine = math.sin(w) / (2 * 3), math.cos(w)
        wanted = [1 + alpha * a, -2 * cosine, 1 - alpha * a, 1 + alpha / a, -2 * cosine, 1 - alpha / a]
        for value, other in zip(gd.peaking_biquad(1000, 3, -9), wanted):
            self.assertAlmostEqual(value, other / wanted[3], 14)

    def test_poles_are_inside_the_unit_circle(self):
        for rate in RATES:
            for name in FILTERS:
                for item in gd.crossover_biquads(name, 'lowpass', 30, rate):
                    self.assertLess(item[5], 1)
                    self.assertLess(abs(item[4]), 1 + item[5])

    def test_lowpass_passes_dc_and_highpass_blocks_it(self):
        low, high = gd.lowpass_biquad(80, 0.7), gd.highpass_biquad(80, 0.7)
        self.assertAlmostEqual(sum(low[:3]) / sum(low[3:]), 1, 9)
        self.assertAlmostEqual(sum(high[:3]), 0, 14)

    def test_a_cut_reaches_its_gain_at_its_centre(self):
        for gain in (-0.5, -3, -6, -12, -24):
            self.assertAlmostEqual(gd.biquad_response(gd.peaking_biquad(45, 5, gain), 45).magnitude_db, gain, 6)

    def test_a_cut_never_boosts(self):
        cut = gd.peaking_biquad(45, 5, -12)
        self.assertTrue(all(gd.biquad_response(cut, freq).magnitude_db <= 1e-9 for freq in range(1, 500)))

    def test_a_cut_of_0_db_does_nothing(self):
        item = gd.biquad_response(gd.peaking_biquad(45, 5, 0), 47)
        self.assertEqual((item.magnitude_db, item.phase_rad, item.group_delay_ms), (0, 0, 0))

    def test_coefficients_are_normalized_by_a0(self):
        item = gd.lowpass_biquad(80, 0.7)
        scaled = tuple(-3 * value for value in item)
        self.assertAlmostEqual(abs(gd.biquad_h(scaled, 60) - gd.biquad_h(item, 60)), 0, 9)
        self.assertAlmostEqual(gd.biquad_response(scaled, 60).group_delay_ms,
                               gd.biquad_response(item, 60).group_delay_ms, 6)

    def test_pure_delay(self):
        item = gd.biquad_response((0, 0, 1, 1, 0, 0), 100, 48000)
        self.assertAlmostEqual(item.group_delay_ms, 2 / 48, 12)
        self.assertAlmostEqual(item.magnitude_db, 0, 12)

    def test_first_order_filter(self):
        """A one-pole filter as a biquad: tau = (p cos w - p^2) / (1 - 2 p cos w + p^2) samples."""
        pole, w = 0.9, 2 * math.pi * 500 / 48000
        wanted = (pole * math.cos(w) - pole ** 2) / (1 - 2 * pole * math.cos(w) + pole ** 2)
        self.assertAlmostEqual(gd.biquad_response((0.1, 0, 0, 1, -pole, 0), 500).group_delay_ms, wanted / 48, 10)

    def test_h_agrees_with_the_response(self):
        for item in (gd.lowpass_biquad(80, 0.7), gd.highpass_biquad(25, 1.2), gd.peaking_biquad(45, 9, -9)):
            for freq in FREQUENCIES:
                found = gd.biquad_response(item, freq)
                self.assertAlmostEqual(abs(gd.biquad_h(item, freq)
                                           - cmath.rect(10 ** (found.magnitude_db / 20), found.phase_rad)), 0, 9)

    def test_group_delay_in_the_centre_of_a_cut_is_negative(self):
        """2 Q (A - 1/A) / omega for the analog prototype."""
        size = 10 ** (-6 / 40)
        self.assertAlmostEqual(gd.biquad_response(gd.peaking_biquad(45, 5, -6), 45).group_delay_ms,
                               1000 * 10 * (size - 1 / size) / (2 * math.pi * 45), 2)

    def test_the_skirts_are_where_a_cut_lags_most(self):
        """Within 1 % of the largest delay that a fine search finds."""
        for q, gain in ((5, -6), (8, -3), (12, -20)):
            cut = gd.peaking_biquad(60, q, gain)
            top = max(gd.biquad_response(cut, freq).group_delay_ms for freq in gd._skirts_hz(gd.PeqNotch(60, q, gain)))
            found = max(gd.biquad_response(cut, 30 + index / 20).group_delay_ms for index in range(1200))
            self.assertGreater(top, 0)
            self.assertAlmostEqual(top / found, 1, delta=0.01)

    def test_a_narrower_cut_lags_more(self):
        peaks = [gd.biquad_response(gd.peaking_biquad(60, q, -6), gd._skirts_hz(gd.PeqNotch(60, q, -6))[0])
                 .group_delay_ms for q in (2, 4, 6, 8, 12)]
        self.assertEqual(peaks, sorted(peaks))

    def test_bad_coefficients(self):
        for value in (None, 3, 'abcdef', (), (1,) * 5, (1,) * 7, (1, 0, 0, 0, 0, 0), (1, 0, 0, 1, 0, NAN),
                      (1, 0, 0, 1, 0, True), (1, 0, 0, 1, 0, '0')):
            self.refused('coefficients:', gd.biquad_response, value, 50)
            self.refused('coefficients:', gd.biquad_h, value, 50)

    def test_on_a_zero(self):
        self.refused('freq_hz:', gd.biquad_response, (0, 0, 0, 1, 0, 0), 50)

    def test_above_half_the_sample_rate(self):
        for function in (gd.lowpass_biquad, gd.highpass_biquad):
            self.refused('freq_hz: must be below half', function, 4000, 0.7, 8000)
        self.refused('freq_hz: must be below half', gd.biquad_response, (1, 0, 0, 1, 0, 0), 24000)

    def test_design_refuses_what_is_no_number(self):
        for value in NOT_NUMBERS:
            self.refused('freq_hz:', gd.lowpass_biquad, value, 0.7)
            self.refused('q:', gd.highpass_biquad, 80, value)
            self.refused('gain_db:', gd.peaking_biquad, 80, 1, value)
            self.refused('sample_rate_hz:', gd.lowpass_biquad, 80, 0.7, value)

    def test_design_refuses_a_boost(self):
        self.refused('gain_db:', gd.peaking_biquad, 80, 1, 0.01)


class FilterTests(Case):
    """Generated below for every topology."""

    def test_none_is_empty(self):
        for kind in gd.KINDS:
            self.assertEqual(gd.crossover_biquads('none', kind, 80), ())

    def test_number_of_biquads(self):
        for name, count in {'LR2': 1, 'LR4': 2, 'LR8': 4, 'BW2': 1, 'BW4': 2, 'BS2': 1, 'BS4': 2}.items():
            self.assertEqual(len(gd.crossover_biquads(name, 'lowpass', 80)), count)

    def test_bad_names(self):
        for value in NOT_NAMES:
            self.refused('topology:', gd.crossover_biquads, value, 'lowpass', 80)
            self.refused('kind:', gd.crossover_biquads, 'LR4', value, 80)

    def test_linkwitz_riley_4_is_butterworth_2_twice(self):
        self.assertEqual(gd.crossover_biquads('LR4', 'lowpass', 80), gd.crossover_biquads('BW2', 'lowpass', 80) * 2)

    def test_linkwitz_riley_8_is_butterworth_4_twice(self):
        self.assertEqual(gd.crossover_biquads('LR8', 'highpass', 80), gd.crossover_biquads('BW4', 'highpass', 80) * 2)

    def test_linkwitz_riley_4_and_8_sum_flat(self):
        for name in ('LR4', 'LR8'):
            for freq in FREQUENCIES:
                total = 0
                for kind in gd.KINDS:
                    part = 1
                    for item in gd.crossover_biquads(name, kind, 80):
                        part *= gd.biquad_h(item, freq)
                    total += part
                self.assertAlmostEqual(abs(total), 1, 6)

    def test_a_steeper_filter_of_one_family_lags_more(self):
        for names in (('LR2', 'LR4', 'LR8'), ('BW2', 'BW4')):
            found = [gd.cascade_response(gd.crossover_biquads(name, 'lowpass', 80), 80).group_delay_ms
                     for name in names]
            self.assertEqual(found, sorted(found))

    def test_bessel_overshoots_least(self):
        """The delay of a Bessel low-pass never rises above that at the lowest frequency."""
        for name, rises in (('BS2', False), ('BS4', False), ('BW2', True), ('BW4', True)):
            parts = gd.crossover_biquads(name, 'lowpass', 80)
            start = gd.cascade_response(parts, 1).group_delay_ms
            top = max(gd.cascade_response(parts, freq).group_delay_ms for freq in range(2, 200))
            self.assertEqual(top > start * 1.01, rises, name)

    def test_delay_is_inverse_to_the_corner(self):
        for name in FILTERS:
            low, high = (gd.cascade_response(gd.crossover_biquads(name, 'lowpass', corner), corner).group_delay_ms
                         for corner in (50, 100))
            self.assertAlmostEqual(low / high, 2, 3)

    def test_corner_group_delay_in_closed_form(self):
        """Sum of 2 Q over 2 pi fc; 1/1000 is left for the warp of the bilinear transform."""
        for name, cycles in (('LR2', 1), ('BW2', R2), ('LR4', 2 * R2), ('BW4', 2 / A4 + 2 / B4),
                             ('LR8', 4 / A4 + 4 / B4)):
            for kind in gd.KINDS:
                found = gd.cascade_response(gd.crossover_biquads(name, kind, 80), 80).group_delay_ms
                self.assertAlmostEqual(found / (1000 * cycles / (2 * math.pi * 80)), 1, 3)


def _add_filter_tests():
    def make(name, kind):
        def cascade(freq, corner=80.0, rate=48000):
            return gd.cascade_response(gd.crossover_biquads(name, kind, corner, rate), freq, rate)

        def matches_its_prototype(self):
            for freq in FREQUENCIES:
                level, delay = expected(name, kind, 80, freq, 48000)
                self.assertAlmostEqual(cascade(freq).magnitude_db, level, 6)
                self.assertAlmostEqual(cascade(freq).group_delay_ms, delay, 6)

        def is_the_slope_of_the_phase(self):
            for freq in FREQUENCIES:
                self.assertAlmostEqual(cascade(freq).group_delay_ms,
                                       numeric_delay_ms(lambda f: cascade(f).phase_rad, freq), 5)

        def has_its_corner(self):
            wanted = 20 * math.log10(0.5 if name.startswith('LR') else math.sqrt(0.5))
            for corner in (30, 80, 250):
                self.assertAlmostEqual(cascade(corner, corner).magnitude_db, wanted, 6)

        def passes_and_stops(self):
            order = int(name[2:])
            passing, stopping = (4000, 4) if kind == 'highpass' else (4, 1600)
            self.assertAlmostEqual(cascade(passing).magnitude_db, 0, 1)
            self.assertLess(cascade(stopping).magnitude_db, -6 * order * math.log2(20) + 4 * order)

        def has_a_continuous_phase(self):
            phases = [cascade(20 * 2 ** (index / 48)).phase_rad for index in range(176)]
            self.assertTrue(all(0 < one - two < 0.5 for one, two in zip(phases, phases[1:])))

        def scales_with_the_sample_rate(self):
            for rate in RATES:
                for freq in (30, 80, 200):
                    level, delay = expected(name, kind, 80, freq, rate)
                    self.assertAlmostEqual(cascade(freq, 80, rate).magnitude_db, level, 5)
                    self.assertAlmostEqual(cascade(freq, 80, rate).group_delay_ms, delay, 5)

        def adds_up(self):
            parts = gd.crossover_biquads(name, kind, 80)
            for freq in FREQUENCIES:
                alone = [gd.biquad_response(item, freq) for item in parts]
                for field in ('magnitude_db', 'phase_rad', 'group_delay_ms'):
                    self.assertAlmostEqual(getattr(cascade(freq), field),
                                           sum(getattr(item, field) for item in alone), 12)
        return (matches_its_prototype, is_the_slope_of_the_phase, has_its_corner, passes_and_stops,
                has_a_continuous_phase, scales_with_the_sample_rate, adds_up)

    for name in FILTERS:
        for tests in zip(*(make(name, kind) for kind in gd.KINDS)):
            def both_kinds(self, tests=tests):
                for kind, test in zip(gd.KINDS, tests):
                    with self.subTest(kind=kind):
                        test(self)
            add(FilterTests, f'{name}_{tests[0].__name__}', both_kinds)

        def both_branches_lag_alike(self, name=name):
            for freq in FREQUENCIES if not name.startswith('BS') else (80.0,):
                low, high = (gd.cascade_response(gd.crossover_biquads(name, kind, 80), freq).group_delay_ms
                             for kind in gd.KINDS)
                self.assertAlmostEqual(low, high, 6)
        add(FilterTests, f'{name}_both_branches_lag_alike', both_branches_lag_alike)


class CascadeTests(Case):
    PARTS = (*gd.crossover_biquads('LR4', 'lowpass', 80), *gd.crossover_biquads('BW4', 'highpass', 24),
             gd.peaking_biquad(45, 8, -9), gd.peaking_biquad(62, 3, -4))

    def test_empty(self):
        self.assertEqual(gd.cascade_response((), 50), gd.Response(50, 0, 0, 0))

    def test_mixed_cascade_is_the_slope_of_its_phase(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(gd.cascade_response(self.PARTS, freq).group_delay_ms, numeric_delay_ms(
                lambda f: gd.cascade_response(self.PARTS, f).phase_rad, freq), 5)

    def test_order_does_not_matter(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(gd.cascade_response(self.PARTS, freq).group_delay_ms,
                                   gd.cascade_response(self.PARTS[::-1], freq).group_delay_ms, 10)

    def test_product_of_h(self):
        for freq in FREQUENCIES:
            value = 1
            for item in self.PARTS:
                value *= gd.biquad_h(item, freq)
            found = gd.cascade_response(self.PARTS, freq)
            self.assertAlmostEqual(20 * math.log10(abs(value)), found.magnitude_db, 9)
            self.assertAlmostEqual(math.remainder(math.degrees(cmath.phase(value)) - found.phase_deg, 360), 0, 6)

    def test_not_a_list(self):
        for value in (None, 3, 'x', {}):
            self.refused('biquads:', gd.cascade_response, value, 50)

    def test_only_equal_frequencies_add_up(self):
        with self.assertRaises(TypeError):
            gd.Response(50, 0, 0, 0) + gd.Response(60, 0, 0, 0)
        with self.assertRaises(TypeError):
            gd.Response(50, 0, 0, 0) + 1

    def test_derived_values(self):
        item = gd.Response(50.0, -3.0, -1.5 * math.pi, 10.0)
        self.assertAlmostEqual(item.phase_deg, -270)
        self.assertAlmostEqual(item.wrapped_phase_deg, 90)
        self.assertAlmostEqual(item.group_delay_cycles, 0.5)

    def test_response_as_json(self):
        data = gd.cascade_response(self.PARTS, 50).to_dict()
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(set(data), {'freq_hz', 'magnitude_db', 'phase_rad', 'group_delay_ms', 'phase_deg',
                                     'wrapped_phase_deg', 'group_delay_cycles'})


class SealedTests(Case):
    def test_delay_at_the_corner(self):
        for q in (0.5, 0.707, 1.0, 1.5):
            self.assertAlmostEqual(gd.sealed_response(40, 40, q).group_delay_ms, 1000 * 2 * q / (2 * math.pi * 40), 9)

    def test_level_at_the_corner_is_q(self):
        for q in (0.5, 0.707, 1.0, 1.5):
            self.assertAlmostEqual(gd.sealed_response(40, 40, q).magnitude_db, 20 * math.log10(q), 9)

    def test_closed_form(self):
        for freq in FREQUENCIES:
            x, q = freq / 45, 0.8
            wanted = 1000 / (2 * math.pi * 45) * (1 + x * x) / q / ((1 - x * x) ** 2 + (x / q) ** 2)
            self.assertAlmostEqual(gd.sealed_response(freq, 45, q).group_delay_ms, wanted, 9)

    def test_slope_of_the_phase(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(gd.sealed_response(freq, 45, 1.1).group_delay_ms, numeric_delay_ms(
                lambda f: gd.sealed_response(f, 45, 1.1).phase_rad, freq), 6)

    def test_rises_with_qtc_at_the_corner(self):
        found = [gd.sealed_response(45, 45, q / 10).group_delay_ms for q in range(3, 21)]
        self.assertEqual(found, sorted(found))

    def test_falls_with_qtc_far_above_the_corner(self):
        found = [gd.sealed_response(200, 45, q / 10).group_delay_ms for q in range(5, 21)]
        self.assertEqual(found, sorted(found, reverse=True))

    def test_lower_box_lags_less_at_the_crossover(self):
        found = [gd.sealed_response(80, corner).group_delay_ms for corner in (25, 35, 45, 60)]
        self.assertEqual(found, sorted(found))

    def test_phase_goes_from_180_to_0(self):
        self.assertAlmostEqual(gd.sealed_response(0.1, 45).phase_deg, 180, 0)
        self.assertAlmostEqual(gd.sealed_response(45, 45).phase_deg, 90, 9)
        self.assertLess(gd.sealed_response(20000, 45).phase_deg, 1)

    def test_agrees_with_the_phase_advisor(self):
        section = {'type': 'sealed', 'fc_hz': 45.0, 'qtc': 0.9}
        for freq in FREQUENCIES:
            self.assertAlmostEqual(gd.sealed_response(freq, 45, 0.9).group_delay_ms,
                                   phase_advisor._section_delay_ms(section, freq), 9)

    def test_invalid(self):
        for value in (*NOT_NUMBERS, 9.9, 251):
            self.refused('fc_hz:', gd.sealed_response, 50, value)
        for value in (*NOT_NUMBERS, 0.2, 2.1):
            self.refused('qtc:', gd.sealed_response, 50, 45, value)
        for value in (*NOT_NUMBERS, 0, -5):
            self.refused('freq_hz:', gd.sealed_response, value, 45)


class PortedTests(Case):
    def test_closed_form_at_the_tuning(self):
        """2 (1/Qts + 1/QL) / (alpha + 1/(Qts QL)) for fs = fb."""
        for q, leakage in ((0.38, 7), (0.3, 5), (0.5, 20)):
            one, two = 1 / q, 1 / leakage
            wanted = 2 * (one + two) / (R2 + one * two) * 1000 / (2 * math.pi * 32)
            self.assertAlmostEqual(gd.ported_response(32, 32, None, leakage, q).group_delay_ms, wanted, 9)

    def test_equations_of_the_box(self):
        """The volume velocity of driver, leak and port, worked out from the coupled resonances."""
        fb, fs, leakage, q = 30.0, 38.0, 9.0, 0.42
        for freq in FREQUENCIES:
            s = 1j * freq
            box = s * s / fb ** 2 + s / (leakage * fb) + 1
            driver = s * s / fs ** 2 + s / (q * fs) + 1
            value = s ** 4 / (fb * fs) ** 2 / (driver * box + R2 * s * s / fb ** 2)
            found = gd.ported_response(freq, fb, fs, leakage, q)
            self.assertAlmostEqual(found.magnitude_db, 20 * math.log10(abs(value)), 9)
            self.assertAlmostEqual(math.remainder(found.phase_rad - cmath.phase(value), 2 * math.pi), 0, 9)

    def test_slope_of_the_phase(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(gd.ported_response(freq, 32, 28, 7, 0.45).group_delay_ms, numeric_delay_ms(
                lambda f: gd.ported_response(f, 32, 28, 7, 0.45).phase_rad, freq), 5)

    def test_butterworth_4_without_losses(self):
        """Almost: a leakage Q of 100 is the most that can be stated."""
        for freq in FREQUENCIES:
            wanted = -10 * math.log10(1 + (32 / freq) ** 8)
            self.assertAlmostEqual(gd.ported_response(freq, 32, None, 100, 0.3827).magnitude_db, wanted, 0)

    def test_agrees_with_the_phase_advisor(self):
        section = {'type': 'ported', 'fb_hz': 32.0, 'ql': 7.0}
        total = 1 / (phase_advisor._B4_A + phase_advisor._B4_B)     # its lossless B4 driver
        for freq in FREQUENCIES:
            self.assertAlmostEqual(gd.ported_response(freq, 32, None, 7, total).group_delay_ms,
                                   phase_advisor._section_delay_ms(section, freq), 1)

    def test_lags_more_than_a_sealed_box(self):
        for freq in (20, 25, 32, 40, 63, 80):
            self.assertGreater(gd.ported_response(freq, 32).group_delay_ms, gd.sealed_response(freq, 32).group_delay_ms)

    def test_rises_with_ql_at_the_tuning(self):
        found = [gd.ported_response(32, 32, None, leakage).group_delay_ms for leakage in (1, 2, 3, 5, 7, 10, 15, 100)]
        self.assertEqual(found, sorted(found))

    def test_a_lower_tuning_lags_longer_at_the_tuning(self):
        found = [gd.ported_response(tuning, tuning).group_delay_ms for tuning in (20, 25, 32, 40, 50)]
        self.assertEqual(found, sorted(found, reverse=True))
        self.assertAlmostEqual(found[0] * 20, found[-1] * 50, 9)

    def test_a_lower_tuning_lags_less_at_the_crossover(self):
        found = [gd.ported_response(80, tuning).group_delay_ms for tuning in (20, 25, 32, 40, 50)]
        self.assertEqual(found, sorted(found))

    def test_a_weak_motor_rings_more(self):
        top = [max(gd.ported_response(freq, 32, None, 7, q).group_delay_cycles for freq in range(20, 80))
               for q in (0.5, 0.6, 0.8, 1.0)]
        self.assertEqual(top, sorted(top))

    def test_the_default_driver_resonance_is_the_tuning(self):
        self.assertEqual(gd.ported_response(40, 32), gd.ported_response(40, 32, 32))
        self.assertNotEqual(gd.ported_response(40, 32), gd.ported_response(40, 32, 25))

    def test_the_phase_is_continuous(self):
        for q in (0.2, 0.38, 1.2):
            phases = [gd.ported_response(5 * 2 ** (index / 48), 32, 30, 7, q).phase_deg for index in range(300)]
            self.assertTrue(all(0 < one - two < 40 for one, two in zip(phases, phases[1:])))
            self.assertLess(phases[0], 360)
            self.assertGreater(phases[-1], 0)

    def test_falls_with_24_db_per_octave(self):
        self.assertAlmostEqual(gd.ported_response(2, 32).magnitude_db - gd.ported_response(1, 32).magnitude_db,
                               24.08, 0)

    def test_invalid(self):
        for index, (name, low, high) in enumerate((('fb_hz', 9, 151), ('fs_hz', 9, 151), ('ql', 0.9, 101),
                                                   ('qts', 0.09, 1.6))):
            for value in (*NOT_NUMBERS, low, high):
                values = [32.0, 32.0, 7.0, 0.38]
                values[index] = value
                self.refused(f'{name}:', gd.ported_response, 50, *values)


class ThresholdTests(Case):
    def test_anchors(self):
        wanted = {20: 50, 25: 45, 31.5: 32, 40: 25, 50: 20, 63: 16, 80: 12, 100: 10, 125: 8, 160: 6, 200: 4, 250: 4}
        for freq, threshold in wanted.items():
            self.assertAlmostEqual(gd.audibility_threshold_ms(freq), threshold, 12)

    def test_between_the_anchors(self):
        self.assertAlmostEqual(gd.audibility_threshold_ms(math.sqrt(80 * 100)), 11)
        self.assertAlmostEqual(gd.audibility_threshold_ms(math.sqrt(20 * 25)), 47.5)

    def test_flat_at_the_top(self):
        self.assertEqual(gd.audibility_threshold_ms(225), 4)

    def test_never_rises(self):
        found = [gd.audibility_threshold_ms(20 + index / 4) for index in range(921)]
        self.assertEqual(found, sorted(found, reverse=True))

    def test_about_one_cycle(self):
        for freq, threshold in zip(gd.REFERENCE_HZ, gd.THRESHOLD_MS):
            self.assertTrue(0.79 < freq * threshold / 1000 < 1.13, freq)

    def test_outside(self):
        for value in (19.99, 250.01, 0, -20, *NOT_NUMBERS):
            self.refused('freq_hz:', gd.audibility_threshold_ms, value)

    def test_limits_are_inclusive(self):
        for value, status in ((0, 'PASS'), (1.0, 'PASS'), (1 + 1e-9, 'PASS'), (1.0001, 'WARN'), (1.5, 'WARN'),
                              (1.5001, 'FAIL')):
            self.assertEqual(gd._severity(value, gd.WARN_RATIO, gd.FAIL_RATIO), status)


class CutOnlyTests(Case):
    def test_notches_and_dicts(self):
        notch = gd.PeqNotch(45, 4, -6)
        self.assertEqual(gd.assert_cut_only([notch, CUT]), (notch, notch))

    def test_empty(self):
        self.assertEqual(gd.assert_cut_only(()), ())

    def test_zero_and_negative_gains_pass(self):
        for gain in (0, -0.0, 0.0, -0.01, -6, -24):
            self.assertEqual(gd.assert_cut_only([{**CUT, 'gain_db': gain}])[0].gain_db, gain)

    def test_any_boost_is_refused(self):
        for gain in (5e-324, 1e-9, 0.01, 1, 6, 1000):
            self.refused('peq_notches[0].gain_db: must not be above 0 dB', gd.assert_cut_only,
                         [{**CUT, 'gain_db': gain}], code='unsafe_filter')
            self.refused('gain_db: must not be above 0 dB', gd.PeqNotch, 45, 4, gain, code='unsafe_filter')

    def test_a_boost_behind_a_cut(self):
        self.refused('peq_notches[1].gain_db:', gd.assert_cut_only, [CUT, {**CUT, 'gain_db': 3}])

    def test_a_boost_in_the_audit(self):
        self.refused('peq_notches[0].gain_db:', sealed, peq_notches=[{**CUT, 'gain_db': 0.1}], code='unsafe_filter')

    def test_a_manipulated_notch_is_checked_again(self):
        notch = gd.PeqNotch(45, 4, -6)
        object.__setattr__(notch, 'gain_db', 6.0)
        self.refused('peq_notches[0].gain_db:', gd.assert_cut_only, [notch], code='unsafe_filter')

    def test_no_minus_zero(self):
        self.assertEqual(math.copysign(1, gd.PeqNotch(45, 4, -0.0).gain_db), 1)

    def test_not_a_list(self):
        for value in (None, CUT, 'x', 3, {1}):
            self.refused('peq_notches:', gd.assert_cut_only, value)

    def test_not_a_notch(self):
        for value in (None, 3, 'x', (45, 4, -6), {}, {**CUT, 'boost': 3}, {'freq_hz': 45, 'q': 4}):
            self.refused('peq_notches[0]: must have exactly', gd.assert_cut_only, [value])

    def test_at_most_16(self):
        self.assertEqual(len(gd.assert_cut_only([CUT] * 16)), 16)
        self.refused('peq_notches:', gd.assert_cut_only, [CUT] * 17)


def _add_cut_only_tests():
    for name, (low, high, _) in gd.PEQ_LIMITS.items():
        def no_number(self, name=name):
            for value in NOT_NUMBERS:
                self.refused(f'peq_notches[0].{name}:', gd.assert_cut_only, [{**CUT, name: value}])

        def out_of_bounds(self, name=name, low=low, high=high):
            for value in (low - 0.01, high + 0.01):
                self.refused(f'{name}:', gd.PeqNotch, **{**CUT, name: value})

        def bounds(self, name=name, low=low, high=high):
            for value in (low, high):
                self.assertEqual(getattr(gd.PeqNotch(**{**CUT, name: value}), name), value)
        for test in (no_number, out_of_bounds, bounds):
            add(CutOnlyTests, f'{name}_{test.__name__}', test)


class CurveTests(Case):
    def test_grid_has_the_reference_and_critical_frequencies(self):
        report = ported(crossover_hz=93.0, enclosure_hz=33.0, subsonic_hz=24.5, peq_notches=[{**CUT, 'freq_hz': 47.3}])
        found = {item.freq_hz for item in report.curve}
        self.assertLessEqual({93.0, 33.0, 24.5, 47.3, *gd.REFERENCE_HZ}, found)

    def test_grid_has_sixth_octaves(self):
        found = [item.freq_hz for item in sealed().curve]
        self.assertTrue(all(high / low <= 2 ** (1 / 6) + 1e-9 for low, high in zip(found, found[1:])))
        for index in range(22):
            self.assertIn(20 * 2 ** (index / 6), found)

    def test_grid_is_ascending_within_20_to_250(self):
        report = ported(enclosure_hz=18.0, subsonic_hz=13.0, peq_notches=[{**CUT, 'freq_hz': 20, 'q': 0.3}])
        found = [item.freq_hz for item in report.curve]
        self.assertEqual(found, sorted(set(found)))
        self.assertEqual((found[0], found[-1]), (20, 250))

    def test_grid_has_the_skirts_of_a_cut(self):
        found = [item.freq_hz for item in sealed(peq_notches=[CUT]).curve]
        for freq in gd._skirts_hz(gd.PeqNotch(**CUT)):
            self.assertIn(freq, found)

    def test_the_grid_misses_no_lag_beside_a_narrow_cut(self):
        """The largest ratio on the grid is that of a grid 50 times as fine."""
        notch = {'freq_hz': 47.0, 'q': 14.0, 'gain_db': -9.0}
        report = sealed(peq_notches=[notch])
        sub, _ = gd._branches(report.setup)
        fine = max(sum(item.group_delay_ms for item in sub(freq).values()) / gd.audibility_threshold_ms(freq)
                   for freq in (20 * 12.5 ** (index / 1000) for index in range(1001)))
        self.assertAlmostEqual(report.audibility.worst_ratio_to_threshold, fine, 1)

    def test_the_grid_misses_no_resonance_of_the_box(self):
        """An underdamped box with fs far from fb, and overlapping cuts, peak between the 1/6 octaves."""
        for values in ({'enclosure_hz': 98.2, 'fs_hz': 34.6, 'ql': 32, 'qts': 1.0, 'crossover_hz': 73.3,
                        'crossover_topology': 'BW4', 'subsonic_topology': 'none'},
                       {'enclosure_hz': 57.6, 'fs_hz': 15.1, 'ql': 45, 'qts': 0.62, 'crossover_hz': 222},
                       {'peq_notches': [{'freq_hz': 60, 'q': 12, 'gain_db': -15},
                                        {'freq_hz': 66, 'q': 12, 'gain_db': -15}]}):
            report = ported(**values)
            sub, _ = gd._branches(report.setup)
            fine = [(sum(item.group_delay_ms for item in sub(freq).values()), gd.audibility_threshold_ms(freq))
                    for freq in (20 * 12.5 ** (index / 2000) for index in range(2001))]
            self.assertAlmostEqual(report.audibility.worst_ratio_to_threshold / max(a / b for a, b in fine), 1,
                                   delta=0.02)
            self.assertAlmostEqual(report.audibility.peak_gd_ms / max(fine)[0], 1, delta=0.02)

    def test_a_resonance_between_the_grid_points_fails(self):
        """The 1/6 octaves alone see 0.65 of the threshold here, although it is more than 5 times as much."""
        report = ported(enclosure_hz=102.6376, fs_hz=25.6495, ql=42.877, qts=0.73715, crossover_topology='none',
                        subsonic_hz=77, peq_notches=[{'freq_hz': 100.82, 'q': 1.283, 'gain_db': -21.325},
                                                     {'freq_hz': 64.958, 'q': 6.735, 'gain_db': -18.6885}])
        self.has(report, 'GROUP_DELAY_EXCESSIVE', 'FAIL')

    def test_stages_add_up_at_every_point(self):
        for report in (ported(peq_notches=[CUT]), sealed(), audit('one-note-bass-fail')):
            for item in report.curve:
                self.assertAlmostEqual(item.group_delay_ms, item.crossover_lpf_ms + item.subsonic_hpf_ms
                                       + item.peq_notches_ms + item.acoustic_enclosure_ms, 9)

    def test_point_is_the_sum_of_the_parts(self):
        report = ported(peq_notches=[CUT])
        for item in report.curve:
            freq = item.freq_hz
            total = (gd.cascade_response(gd.crossover_biquads('LR4', 'lowpass', 100), freq)
                     + gd.cascade_response(gd.crossover_biquads('BW2', 'highpass', 28), freq)
                     + gd.cascade_response([gd.peaking_biquad(45, 4, -6)], freq) + gd.ported_response(freq, 40))
            self.assertAlmostEqual(item.group_delay_ms, total.group_delay_ms, 9)
            self.assertAlmostEqual(item.magnitude_db, total.magnitude_db, 9)
            self.assertAlmostEqual(item.phase_deg, total.phase_deg, 9)

    def test_point_against_the_threshold(self):
        for item in ported().curve:
            self.assertEqual(item.threshold_ms, gd.audibility_threshold_ms(item.freq_hz))
            self.assertAlmostEqual(item.ratio_to_threshold * item.threshold_ms, item.group_delay_ms, 9)
            self.assertAlmostEqual(item.group_delay_cycles, item.group_delay_ms * item.freq_hz / 1000, 12)
            self.assertLessEqual(abs(item.wrapped_phase_deg), 180)

    def test_main_branch(self):
        for item in sealed(main_qtc=0.9).curve:
            wanted = (gd.cascade_response(gd.crossover_biquads('LR4', 'highpass', 80), item.freq_hz)
                      + gd.sealed_response(item.freq_hz, 55, 0.9)).group_delay_ms
            self.assertAlmostEqual(item.main_group_delay_ms, wanted, 9)

    def test_no_crossover(self):
        for item in sealed(crossover_topology='none', main_fc_hz=None).curve:
            self.assertEqual((item.crossover_lpf_ms, item.main_group_delay_ms), (0, 0))

    def test_alignment_delay_does_not_ring(self):
        self.assertEqual(sealed(sub_delay_ms=9, main_delay_ms=9).curve, sealed().curve)

    def test_sample_rate_changes_little(self):
        for low, high in zip(ported(sample_rate_hz=8000).curve, ported(sample_rate_hz=384000).curve):
            self.assertAlmostEqual(low.group_delay_ms, high.group_delay_ms, 1)


class AudibilityTests(Case):
    def test_values_belong_together(self):
        for name in STATUS:
            report = audit(name)
            found = report.audibility
            worst = max(report.curve, key=lambda item: item.ratio_to_threshold)
            self.assertEqual((found.worst_freq_hz, found.gd_ms_at_worst, found.threshold_ms_at_worst),
                             (worst.freq_hz, worst.group_delay_ms, worst.threshold_ms))
            self.assertAlmostEqual(found.worst_ratio_to_threshold, found.gd_ms_at_worst / found.threshold_ms_at_worst)
            self.assertAlmostEqual(found.gd_cycles_at_worst, found.gd_ms_at_worst * found.worst_freq_hz / 1000)
            self.assertAlmostEqual(found.peak_gd_cycles, found.peak_gd_ms * found.peak_freq_hz / 1000)

    def test_peak_and_lowest(self):
        report = sealed(peq_notches=[{**CUT, 'gain_db': -12, 'q': 8}])
        delays = [item.group_delay_ms for item in report.curve]
        self.assertEqual((report.audibility.peak_gd_ms, report.audibility.lowest_gd_ms), (max(delays), min(delays)))
        self.assertEqual(report.audibility.lowest_freq_hz, 45)
        self.assertLess(report.audibility.lowest_gd_ms, 0)

    def test_stages_add_up_at_the_worst_frequency(self):
        for name in STATUS:
            found = audit(name).audibility
            self.assertEqual(tuple(item.stage for item in found.stages), gd.STAGES)
            self.assertAlmostEqual(sum(item.group_delay_ms for item in found.stages), found.gd_ms_at_worst, 9)

    def test_shares(self):
        for name in STATUS:
            found = audit(name).audibility
            self.assertAlmostEqual(sum(abs(item.share_percent) for item in found.stages), 100, 9)
            for item in found.stages:
                self.assertGreaterEqual(item.share_percent * item.group_delay_ms, 0)

    def test_shares_are_parts_of_the_total_if_all_lag(self):
        found = ported().audibility
        for item in found.stages:
            self.assertAlmostEqual(item.share_percent, 100 * item.group_delay_ms / found.gd_ms_at_worst, 9)

    def test_peak_of_each_stage(self):
        report = ported(peq_notches=[CUT])
        for item in report.audibility.stages:
            self.assertEqual(item.peak_ms, max(getattr(point, item.stage + '_ms') for point in report.curve))
            self.assertGreaterEqual(item.peak_ms, item.group_delay_ms)

    def test_unused_stages_are_zero(self):
        stages = {item.stage: item for item in sealed().audibility.stages}
        for name in ('subsonic_hpf', 'peq_notches'):
            self.assertEqual((stages[name].group_delay_ms, stages[name].share_percent, stages[name].peak_ms), (0, 0, 0))

    def test_dominant_box(self):
        self.assertEqual(sealed(crossover_topology='none').audibility.dominant_stage, 'acoustic_enclosure')

    def test_dominant_notch(self):
        report = sealed(crossover_topology='none', enclosure_hz=20, peq_notches=[
            {'freq_hz': 100, 'q': 20, 'gain_db': -20}])
        self.assertEqual(report.audibility.dominant_stage, 'peq_notches')

    def test_dominant_is_the_largest(self):
        for name in STATUS:
            found = audit(name).audibility
            largest = max(found.stages, key=lambda item: item.group_delay_ms)
            self.assertEqual(found.dominant_stage, largest.stage)

    def test_verdict_follows_the_ratio(self):
        seen = set()
        for topology in ('LR2', 'LR4', 'LR8'):
            for corner in (50, 60, 80, 120):
                report = ported(crossover_topology=topology, crossover_hz=corner)
                ratio = report.audibility.worst_ratio_to_threshold
                wanted = 'PASS' if ratio <= 1 else 'WARN' if ratio <= 1.5 else 'FAIL'
                self.assertEqual(report.audibility.status, wanted)
                seen.add(wanted)
        self.assertEqual(seen, {'PASS', 'WARN', 'FAIL'})

    def test_electronics_and_box_are_judged_together(self):
        """Neither the filters nor the box are too slow alone, but both together are."""
        together = audit('ported-stacked-subsonic-warn')
        point = next(item for item in together.curve if item.freq_hz == together.audibility.worst_freq_hz)
        self.assertLess(point.acoustic_enclosure_ms, point.threshold_ms)
        self.assertLess(point.crossover_lpf_ms + point.subsonic_hpf_ms, point.threshold_ms)
        self.assertGreater(point.group_delay_ms, point.threshold_ms)

    def test_message_names_the_dominant_stage(self):
        text = next(item.message for item in audit('ported-stacked-subsonic-warn').findings
                    if item.category == 'audibility')
        self.assertIn('the subsonic high-pass', text)

    def test_a_ratio_is_not_rounded_down_to_the_limit(self):
        self.assertEqual((gd._up(1.0), gd._up(1.0001), gd._up(1.501), gd._up(0.0)), ('1.00', '1.01', '1.51', '0.00'))


class CrossoverTests(Case):
    def test_only_the_box_and_subsonic_remain_with_equal_filters(self):
        found = ported(main_fc_hz=None).crossover
        extra = (gd.cascade_response(gd.crossover_biquads('BW2', 'highpass', 28), 100)
                 + gd.ported_response(100, 40)).group_delay_ms
        self.assertAlmostEqual(found.minimum_phase_delta_ms, extra, 6)

    def test_equal_boxes_cancel(self):
        found = sealed(enclosure_hz=50, main_fc_hz=50, main_qtc=0.707).crossover
        self.assertAlmostEqual(found.delta_tau_g_ms, 0, 6)
        self.assertEqual(found.status, 'PASS')

    def test_delays_count_in_the_net_value_only(self):
        plain, delayed = sealed().crossover, sealed(sub_delay_ms=5, main_delay_ms=2).crossover
        self.assertEqual(plain.minimum_phase_delta_ms, delayed.minimum_phase_delta_ms)
        self.assertAlmostEqual(delayed.delta_tau_g_ms, plain.delta_tau_g_ms + 3)
        self.assertAlmostEqual(delayed.sub_arrival_ms, delayed.sub_minimum_phase_ms + 5)
        self.assertAlmostEqual(delayed.main_arrival_ms, delayed.main_minimum_phase_ms + 2)

    def test_cycles(self):
        found = sealed(sub_delay_ms=5).crossover
        self.assertAlmostEqual(found.delta_cycles, found.delta_tau_g_ms * 80 / 1000)

    def test_verdicts_on_both_sides(self):
        """One period at 80 Hz is 12.5 ms."""
        base = sealed(enclosure_hz=50, main_fc_hz=50)
        self.assertAlmostEqual(base.crossover.delta_tau_g_ms, 0, 6)
        for delay, status in ((3.12, 'PASS'), (3.14, 'WARN'), (6.24, 'WARN'), (6.26, 'FAIL')):
            for name in ('sub_delay_ms', 'main_delay_ms'):
                self.assertEqual(sealed(enclosure_hz=50, main_fc_hz=50, **{name: delay}).crossover.status, status)

    def test_findings(self):
        self.has(sealed(), 'CROSSOVER_ALIGNED', 'PASS')
        self.has(sealed(sub_delay_ms=5), 'CROSSOVER_MISMATCH', 'WARN')
        self.has(sealed(sub_delay_ms=9), 'CROSSOVER_SPLIT', 'FAIL')

    def test_message_tells_who_is_late(self):
        for name, word in (('sub_delay_ms', 'after'), ('main_delay_ms', 'before')):
            text = next(item.message for item in sealed(**{name: 5}).findings if item.category == 'crossover')
            self.assertIn(f'{word} the mains', text)

    def test_not_judged_without_a_crossover(self):
        report = sealed(crossover_topology='none', sub_delay_ms=15)
        self.assertIsNone(report.crossover.status)
        self.assertNotIn('crossover', {item.category for item in report.findings})
        self.assertTrue(any(text.startswith('crossover:') for text in report.not_judged))

    def test_the_recommended_delays_align(self):
        for values in ({'sub_delay_ms': 9}, {'main_delay_ms': 9}, {'sub_delay_ms': 4, 'main_delay_ms': 20}):
            for build in (sealed, ported):
                found = build(**values).crossover
                again = build(sub_delay_ms=found.recommended_sub_delay_ms,
                              main_delay_ms=found.recommended_main_delay_ms)
                self.assertAlmostEqual(again.crossover.delta_tau_g_ms, 0, 9)

    def test_alignment_delays(self):
        for given, wanted in (((3, 0, 0), (0, 3)), ((-3, 0, 0), (3, 0)), ((0, 0, 0), (0, 0)), ((3, 5, 0), (0, 3)),
                              ((-3, 5, 0), (3, 0)), ((3, 0, 5), (0, 3)), ((-3, 0, 5), (3, 0)), ((2, 1, 10), (1, 3)),
                              ((2, 7, 10), (7, 9))):
            found = gd.alignment_delays_ms(*given)
            self.assertAlmostEqual(given[0] + found[0] - found[1], 0, 12)
            self.assertGreaterEqual(min(found), 0)
            self.assertEqual(found, wanted)

    def test_alignment_delays_stay_within_their_limits(self):
        self.assertEqual(gd.alignment_delays_ms(500), (0, 20))
        self.assertEqual(gd.alignment_delays_ms(-500), (20, 0))

    def test_delay_limits_are_those_of_the_runtime(self):
        self.assertEqual(gd.LIMITS['sub_delay_ms'][:2], audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(gd.LIMITS['main_delay_ms'][:2], audio_config.ALIGNMENT_LIMITS['delay_ms'])

    def test_a_capped_recommendation_says_so(self):
        report = audit(enclosure_type='ported', enclosure_hz=30, crossover_hz=30, crossover_topology='LR8',
                       subsonic_topology='BW4', subsonic_hz=28.5, ql=100, qts=0.38, fs_hz=10)
        found = report.crossover
        self.assertGreater(found.minimum_phase_delta_ms, 20)
        self.assertEqual((found.recommended_sub_delay_ms, found.recommended_main_delay_ms), (0, 20))
        text = ' '.join(report.to_dict()['recommendations'])
        self.assertIn('main_delay_ms to 20.0', text)
        self.assertIn("exceeds the 20 ms runtime delay limit (ALIGNMENT_LIMITS['delay_ms'])", text)
        self.assertIn('capped at 20 ms', text)

    def test_a_recommendation_within_the_limit_has_no_note(self):
        for name in ('sub_delay_ms', 'main_delay_ms'):
            text = ' '.join(sealed(**{name: 20}).to_dict()['recommendations'])
            self.assertIn('Set sub_delay_ms to', text)
            self.assertNotIn('runtime delay limit', text)

    def test_alignment_delays_invalid(self):
        for value in NOT_NUMBERS:
            self.refused('minimum_phase_delta_ms:', gd.alignment_delays_ms, value)
            self.refused('sub_delay_ms:', gd.alignment_delays_ms, 1, value)
            self.refused('main_delay_ms:', gd.alignment_delays_ms, 1, 0, value)


class SafetyTests(Case):
    def test_ported_without_a_subsonic_highpass(self):
        report = ported(subsonic_topology='none')
        self.has(report, 'SUBSONIC_MISSING', 'FAIL')
        self.assertFalse(report.ok)

    def test_sealed_needs_none(self):
        self.assertNotIn('subsonic', {item.category for item in sealed().findings})
        self.assertIsNone(sealed().recommended_subsonic_hz)

    def test_ratio_of_the_subsonic_highpass(self):
        for corner, code, severity in ((21.9, 'SUBSONIC_TOO_LOW', 'FAIL'), (22.0, 'SUBSONIC_OK', 'PASS'),
                                       (30.0, 'SUBSONIC_OK', 'PASS'), (38.0, 'SUBSONIC_OK', 'PASS'),
                                       (38.1, 'SUBSONIC_STACKED', 'WARN'), (60.0, 'SUBSONIC_STACKED', 'WARN')):
            self.has(ported(subsonic_hz=corner), code, severity)

    def test_the_limits_hold_for_every_tuning(self):
        """0.55 * fb and 0.95 * fb are allowed, whatever the rounding of the product."""
        for tuning in range(20, 60):
            for ratio in (0.55, 0.95):
                self.has(ported(enclosure_hz=tuning, subsonic_hz=ratio * tuning), 'SUBSONIC_OK', 'PASS')

    def test_every_topology_protects(self):
        for topology in ('BW2', 'BW4', 'LR4'):
            self.has(ported(subsonic_topology=topology), 'SUBSONIC_OK', 'PASS')

    def test_recommended_corner(self):
        self.assertEqual(ported().recommended_subsonic_hz, 30)
        self.assertEqual(gd.recommended_subsonic_hz(32), 24)
        for value in (*NOT_NUMBERS, 9, 151):
            self.refused('fb_hz:', gd.recommended_subsonic_hz, value)

    def test_the_recommended_corner_is_judged_safe(self):
        for tuning in range(20, 60):
            self.has(ported(enclosure_hz=tuning, subsonic_hz=gd.recommended_subsonic_hz(tuning)), 'SUBSONIC_OK',
                     'PASS')

    def test_limiter(self):
        for value in (-12.0, -6, -0.1):
            self.assertEqual(sealed(limiter_dbfs=value).setup.limiter_dbfs, value)
        for value in (-12.01, -0.09, 0, 3):
            self.refused('limiter_dbfs:', sealed, limiter_dbfs=value)

    def test_play_cap(self):
        for value in (1e-6, 60, 240):
            self.assertEqual(sealed(play_cap_min=value).setup.play_cap_min, value)
        for value in (0, -0.0, -1, 240.01, 1e9, *NOT_NUMBERS):
            self.refused('play_cap_min:', sealed, play_cap_min=value)

    def test_negative_delays(self):
        for name in ('sub_delay_ms', 'main_delay_ms'):
            self.refused(f'{name}:', sealed, **{name: -0.001})

    def test_defaults(self):
        setup = audit(enclosure_type='sealed', enclosure_hz=40).setup
        self.assertEqual((setup.limiter_dbfs, setup.play_cap_min, setup.sample_rate_hz, setup.crossover_topology,
                          setup.qtc, setup.ql, setup.qts, setup.sub_delay_ms, setup.main_delay_ms),
                         (-1, 240, 48000, 'LR4', 0.707, 7, 0.38, 0, 0))

    def test_limits_are_in_the_report(self):
        text = next(item.message for item in sealed(limiter_dbfs=-3, play_cap_min=90).findings
                    if item.code == 'LIMITS_OK')
        self.assertIn('-3 dBFS', text)
        self.assertIn('90 min', text)


class AdviceTests(Case):
    def advice(self, report):
        return '\n'.join(report.recommendations())

    def test_a_pass_recommends_nothing(self):
        self.assertEqual(sealed().recommendations(), ())

    def test_lr8_to_lr4(self):
        self.assertIn('Use LR4 instead of LR8', self.advice(audit('ported-lr8-ringing-fail')))

    def test_a_stated_improvement_is_true(self):
        report = audit('ported-lr8-ringing-fail')
        text = next(item for item in report.recommendations() if 'LR4 instead' in item)
        before, after = map(float, re.search(r'from ([\d.]+) to ([\d.]+)\.$', text).groups())
        changed = audit('ported-lr8-ringing-fail', crossover_topology='LR4')
        self.assertAlmostEqual(report.audibility.worst_ratio_to_threshold, before, delta=0.0101)
        self.assertAlmostEqual(changed.audibility.worst_ratio_to_threshold, after, delta=0.0101)

    def test_narrow_notch(self):
        self.has(sealed(peq_notches=[{**CUT, 'q': 8}]), 'PEQ_NARROW', 'WARN')
        self.has(sealed(peq_notches=[{**CUT, 'q': 7.99}]), 'PEQ_OK', 'PASS')
        self.assertIn('Q 6 or less', self.advice(sealed(peq_notches=[{**CUT, 'q': 8}])))

    def test_a_narrow_notch_of_0_db_is_harmless(self):
        self.has(sealed(peq_notches=[{**CUT, 'q': 20, 'gain_db': 0}]), 'PEQ_OK', 'PASS')

    def test_narrow_notches_are_named(self):
        text = next(item.message for item in audit('one-note-bass-fail').findings if item.code == 'PEQ_NARROW')
        self.assertIn('34 Hz (Q 12), 52 Hz (Q 10)', text)

    def test_no_notch_finding_without_notches(self):
        self.assertNotIn('peq', {item.category for item in sealed().findings})

    def test_missing_highpass(self):
        text = self.advice(ported(subsonic_topology='none'))
        self.assertIn('Add a BW4 subsonic high-pass at 30 Hz', text)
        ratio = float(re.search(r'worst ratio is ([\d.]+) with it', text)[1])
        changed = ported(subsonic_topology='BW4', subsonic_hz=30)
        self.assertAlmostEqual(changed.audibility.worst_ratio_to_threshold, ratio, delta=0.0101)

    def test_missing_highpass_above_the_crossover(self):
        """The recommended corner of 30 Hz is not below the crossover, so it cannot be tried out."""
        report = ported(subsonic_topology='none', enclosure_hz=40, crossover_hz=30)
        self.has(report, 'SUBSONIC_MISSING', 'FAIL')
        self.assertIn('raise crossover_hz too', self.advice(report))

    def test_low_highpass_moves_up(self):
        self.assertIn('up to 30 Hz', self.advice(ported(subsonic_hz=15)))

    def test_low_highpass_that_cannot_move_up_below_the_crossover(self):
        """75 Hz would be refused with a crossover at 60 Hz, so the advice must say what else to change."""
        report = ported(enclosure_hz=100, crossover_hz=60, subsonic_hz=20)
        self.has(report, 'SUBSONIC_TOO_LOW', 'FAIL')
        self.assertIn('up to 75 Hz, 0.75 of the port tuning. That is not below the crossover', self.advice(report))
        self.assertNotIn('not below the crossover', self.advice(ported(subsonic_hz=15)))

    def test_high_highpass_moves_down(self):
        self.assertIn('down to 30 Hz', self.advice(ported(subsonic_hz=39)))

    def test_sealed_alternative(self):
        self.assertIn('Consider a sealed alignment', self.advice(audit('ported-stacked-subsonic-warn')))

    def test_better_damped_box(self):
        report = sealed(crossover_topology='LR8', crossover_hz=50, enclosure_hz=60, qtc=1.8)
        self.assertNotEqual(report.audibility.status, 'PASS')
        self.assertIn('larger or better damped box', self.advice(report))

    def test_fallback_names_the_stage(self):
        report = sealed(crossover_hz=35, crossover_topology='BW4', enclosure_hz=20)
        changed = dataclasses.replace(report.audibility, dominant_stage='crossover_lpf')
        self.assertEqual(gd._delay_advice(report.setup, changed), (gd._STAGE_ADVICE['crossover_lpf'],))
        self.assertEqual(set(gd._STAGE_ADVICE), set(gd.STAGES))

    def test_every_offered_change_helps(self):
        for name in STATUS:
            for text in audit(name).recommendations():
                found = re.search(r'from ([\d.]+) to ([\d.]+)\.$', text)
                if found:
                    self.assertGreater(float(found[1]), float(found[2]))

    def test_delays(self):
        text = self.advice(audit('garage-pa-crossover-mismatch-warn'))
        self.assertIn('main_delay_ms to 1.2', text)
        self.assertIn('polarity', text)

    def test_nothing_twice(self):
        for name in STATUS:
            texts = audit(name).recommendations()
            self.assertEqual(len(texts), len(set(texts)))
            self.assertFalse([one for one in texts for two in texts if one != two and two.startswith(one)])

    def test_failures_first(self):
        report = ported(subsonic_topology='none', peq_notches=[{**CUT, 'q': 9, 'gain_db': -1}])
        self.assertIn('Add a BW4', report.recommendations()[0])
        self.assertIn('Widen', self.advice(report))


class NotJudgedTests(Case):
    def notes(self, report):
        return {text.split(':')[0] for text in report.not_judged}

    def test_nothing(self):
        self.assertEqual(sealed().not_judged, ())

    def test_below_20_hz(self):
        self.assertEqual(self.notes(ported(enclosure_hz=18, subsonic_hz=13)), {'subsonic_hz', 'enclosure_hz'})

    def test_negative_delay(self):
        self.assertIn('negative group delay', self.notes(sealed(peq_notches=[{**CUT, 'q': 10, 'gain_db': -12}])))

    def test_flat_mains(self):
        self.assertEqual(self.notes(sealed(main_fc_hz=None)), {'main_fc_hz'})

    def test_values_without_effect(self):
        self.assertEqual(self.notes(sealed(subsonic_hz=25, fs_hz=30)), {'subsonic_hz', 'fs_hz'})
        self.assertEqual(self.notes(sealed(main_fc_hz=None, main_qtc=0.8)), {'main_fc_hz', 'main_qtc'})


class ValidationTests(Case):
    def test_required(self):
        self.refused('enclosure_type: is required', audit, code='missing_field')
        self.refused('enclosure_hz: is required', audit, enclosure_type='sealed', code='missing_field')

    def test_subsonic_needs_a_corner(self):
        self.refused('subsonic_hz: is required', sealed, subsonic_topology='BW4', code='missing_field')

    def test_subsonic_below_the_crossover(self):
        for corner in (80, 90):
            self.refused('subsonic_hz: must be below', sealed, subsonic_topology='BW4', subsonic_hz=corner)
        self.assertEqual(sealed(subsonic_topology='BW4', subsonic_hz=90, crossover_topology='none')
                         .setup.subsonic_hz, 90)

    def test_unknown_field(self):
        self.refused('boost_db:', audit, boost_db=3, code='unknown_field')

    def test_names(self):
        for name in ('enclosure_type', 'crossover_topology', 'subsonic_topology'):
            for value in NOT_NAMES:
                self.refused(f'{name}:', sealed, **{name: value})

    def test_subsonic_takes_no_other_crossover_topology(self):
        for value in ('LR2', 'LR8', 'BS2', 'BS4'):
            self.refused('subsonic_topology:', sealed, subsonic_topology=value, subsonic_hz=20)

    def test_presets(self):
        for value in (*NOT_NAMES, 'ported'):
            self.refused('preset:', audit, value)

    def test_error_payload(self):
        error = self.refused('qtc:', sealed, qtc=9)
        self.assertEqual(gd.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_defaults_cannot_be_none_in_the_setup(self):
        for name in ('qtc', 'ql', 'qts', 'crossover_hz', 'sub_delay_ms', 'main_delay_ms', 'limiter_dbfs',
                     'play_cap_min', 'sample_rate_hz', 'crossover_topology', 'subsonic_topology', 'peq_notches'):
            self.refused(f'{name}:', gd.GroupDelaySetup, **{**SEALED, name: None})

    def test_integers_become_floats(self):
        self.assertIs(type(sealed(crossover_hz=90).setup.crossover_hz), float)

    def test_no_minus_zero(self):
        self.assertEqual(math.copysign(1, sealed(sub_delay_ms=-0.0).setup.sub_delay_ms), 1)


NUMBERS = tuple(gd.LIMITS)


def _add_validation_tests():
    def make(name):
        low, high, _ = gd.LIMITS[name]
        base = {**SEALED, 'crossover_topology': 'none'}

        def refuses_other_values(self):
            for value in NOT_NUMBERS:
                self.refused(f'{name}: must be a finite number', audit, **{**base, name: value},
                             code='invalid_argument')
            for value in (low - 0.01, high + 0.01, -1e6, 1e6):
                self.refused(f'{name}:', audit, **{**base, name: value}, code='invalid_argument')

        def takes_its_bounds(self):
            for value in (low, high):
                self.assertEqual(getattr(audit(**{**base, name: value}).setup, name), value)
        return refuses_other_values, takes_its_bounds

    for name in NUMBERS:
        for test in make(name):
            add(ValidationTests, f'{name}_{test.__name__}', test)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(set(gd.PRESETS), set(STATUS))
        self.assertEqual(gd.list_presets(), gd.PRESETS)

    def test_three_of_each_status(self):
        self.assertEqual({status: list(STATUS.values()).count(status) for status in gd.SEVERITIES},
                         {'PASS': 3, 'WARN': 3, 'FAIL': 3})

    def test_names_tell_the_status(self):
        for name, status in STATUS.items():
            self.assertTrue(name.endswith('-' + status.lower()))

    def test_cut_only_and_described(self):
        for values in gd.PRESETS.values():
            self.assertTrue(all(item.gain_db < 0 for item in gd.assert_cut_only(values.get('peq_notches', ()))))
            self.assertTrue(values['description'])

    def test_the_list_is_a_deep_copy(self):
        found = gd.list_presets()['one-note-bass-fail']
        found['peq_notches'][0]['gain_db'] = 6
        found['crossover_hz'] = 1
        self.assertEqual(gd.PRESETS['one-note-bass-fail']['peq_notches'][0]['gain_db'], -9)
        self.assertEqual(gd.PRESETS['one-note-bass-fail']['crossover_hz'], 70)

    def test_a_stated_value_replaces_the_one_of_the_preset(self):
        self.assertEqual(audit('garage-pa-crossover-mismatch-warn', sub_delay_ms=0).status, 'PASS')
        self.assertEqual(audit('ported-narrow-notch-warn', peq_notches=()).status, 'PASS')
        self.assertEqual(audit('ported-missing-subsonic-fail', subsonic_topology='BW2', subsonic_hz=22).status, 'PASS')

    def test_none_keeps_the_value_of_the_preset(self):
        self.assertEqual(audit('ported-lr8-ringing-fail', crossover_topology=None), audit('ported-lr8-ringing-fail'))

    def test_a_preset_can_lose_its_highpass(self):
        self.has(audit('ported-balanced-lr4-pass', subsonic_topology='none'), 'SUBSONIC_MISSING', 'FAIL')


def _add_preset_tests():
    def make(name, status):
        def has_its_status(self):
            report = audit(name)
            self.assertEqual((report.status, report.ok, report.preset), (status, status != 'FAIL', name))

        def has_its_reasons(self):
            found = {code for code, severity in self.codes(audit(name)).items() if severity != 'PASS'}
            self.assertEqual(found, REASONS.get(name, set()))

        def has_its_dominant_stage(self):
            self.assertEqual(audit(name).audibility.dominant_stage, DOMINANT[name])

        def has_its_advice(self):
            text = '\n'.join(audit(name).recommendations())
            self.assertIn(ADVICE.get(name, ''), text)
            self.assertEqual(bool(text), status != 'PASS')

        def survives_json(self):
            report = audit(name).to_dict()
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

        def inputs_give_the_same_report(self):
            first = audit(name)
            again = audit(**json.loads(json.dumps(first.to_dict()['inputs'])))
            self.assertEqual(dataclasses.replace(first, preset=None), again)

        return (has_its_status, has_its_reasons, has_its_dominant_stage, has_its_advice, survives_json,
                inputs_give_the_same_report)

    for name, status in STATUS.items():
        for test in make(name, status):
            add(PresetTests, f'{name}_{test.__name__}', test)


class ReportTests(Case):
    def test_keys(self):
        for report in (sealed(), ported(peq_notches=[CUT]), sealed(crossover_topology='none')):
            self.assertEqual(set(report.to_dict()), REPORT_KEYS)

    def test_nothing_is_applied(self):
        report = sealed().to_dict()
        self.assertEqual((report['schema_version'], report['kind'], report['applied'], report['live_sound_changed']),
                         (1, 'group_delay', False, False))

    def test_warnings_and_violations(self):
        report = ported(subsonic_topology='none', sub_delay_ms=4).to_dict()
        self.assertEqual((len(report['warnings']), len(report['violations'])), (1, 1))
        self.assertFalse(report['ok'])

    def test_the_worst_finding_decides(self):
        self.assertEqual(sealed(sub_delay_ms=5).status, 'WARN')
        self.assertEqual(sealed(sub_delay_ms=9).status, 'FAIL')

    def parts(self):
        report = ported(peq_notches=[CUT])
        return (report, report.setup, report.setup.peq_notches[0], report.audibility, report.audibility.stages[0],
                report.crossover, report.curve[0], report.findings[0], gd.cascade_response((), 50))

    def test_everything_is_frozen(self):
        for item in self.parts():
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(item, dataclasses.fields(item)[0].name, None)

    def test_every_part_has_a_plain_dict(self):
        for item in self.parts():
            data = item.to_dict()
            self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)

    def test_same_values_same_report(self):
        self.assertEqual(ported(peq_notches=[CUT]).to_dict(), ported(peq_notches=(gd.PeqNotch(**CUT),)).to_dict())

    def test_finding_codes_are_unique(self):
        report = ported(peq_notches=[CUT])
        self.assertEqual(len(self.codes(report)), len(report.findings))

    def test_the_input_is_not_changed(self):
        notches = [dict(CUT)]
        sealed(peq_notches=notches)
        self.assertEqual(notches, [CUT])


class CommandLineTests(Case):
    ARGS = ('--enclosure-type', 'sealed', '--enclosure-hz', '42')
    WANTED = {'sample_rate_hz': 96000.0, 'crossover_topology': 'BW4', 'crossover_hz': 91.0, 'subsonic_topology': 'LR4',
              'subsonic_hz': 26.0, 'enclosure_type': 'ported', 'enclosure_hz': 33.0, 'qtc': 0.8, 'ql': 9.0,
              'fs_hz': 29.0, 'qts': 0.41, 'sub_delay_ms': 1.5, 'main_delay_ms': 3.5, 'main_fc_hz': 61.0,
              'main_qtc': 0.9, 'limiter_dbfs': -4.0, 'play_cap_min': 77.0}

    @staticmethod
    def option(name):
        return '--sample-rate' if name == 'sample_rate_hz' else '--' + name.replace('_', '-')

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = gd.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def module(self, *argv, **kwargs):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.group_delay_advisor', *argv], cwd=ROOT,
                              text=True, timeout=60, **{'capture_output': True, **kwargs})

    def test_exit_status_of_every_preset(self):
        for name, status in STATUS.items():
            code, out, err = self.run_main('--preset', name)
            self.assertEqual((code, err), (1 if status == 'FAIL' else 0, ''))
            self.assertTrue(out.startswith(f'Group delay: {status}\n'))

    def test_each_option_replaces_only_its_value_of_the_preset(self):
        preset = 'ported-balanced-lr4-pass'
        inputs = audit(preset).setup.to_dict()
        for name, value in self.WANTED.items():
            with self.subTest(option=name):
                _, out, err = self.run_main('--preset', preset, self.option(name), str(value), '--json')
                self.assertEqual((json.loads(out)['inputs'], err), ({**inputs, name: value}, ''))

    def test_not_finite(self):
        for name in (*NUMBERS, 'play_cap_min'):
            for value in ('nan', 'inf', '-inf', '1e999'):
                self.assertIn(f'error: {name}:', self.bad(*self.ARGS, f'{self.option(name)}={value}'))

    def test_json_is_the_report(self):
        for name in STATUS:
            self.assertEqual(json.loads(self.run_main('--preset', name, '--json')[1]), audit(name).to_dict())

    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]),
                         json.loads(json.dumps(gd.list_presets())))

    def test_the_options_cover_every_field(self):
        self.assertEqual({*self.WANTED, 'peq_notches'},
                         {field.name for field in dataclasses.fields(gd.GroupDelaySetup)})

    def test_all_options_together(self):
        argv = [part for name, value in self.WANTED.items() for part in (self.option(name), str(value))]
        code, out, _ = self.run_main(*argv, '--peq', '45:4:-6', '--peq', '61:3:-2.5', '--json')
        self.assertIn(code, (0, 1))
        self.assertEqual(json.loads(out)['inputs'], {**self.WANTED, 'peq_notches': [
            CUT, {'freq_hz': 61.0, 'q': 3.0, 'gain_db': -2.5}]})

    def test_peq_replaces_that_of_the_preset(self):
        out = self.run_main('--preset', 'ported-narrow-notch-warn', '--peq', '45:2:-3', '--json')[1]
        self.assertEqual(json.loads(out)['inputs']['peq_notches'], [{'freq_hz': 45, 'q': 2, 'gain_db': -3}])

    def test_bad_peq(self):
        for value in ('', '45', '45:4', '45:4:-6:1', 'a:4:-6', '45:4:', '45,4,-6', '::'):
            self.assertIn('--peq', self.bad(*self.ARGS, '--peq', value))

    def test_peq_values_are_checked(self):
        for value, name in (('45:4:0.5', 'gain_db'), ('45:4:nan', 'gain_db'), ('inf:4:-6', 'freq_hz'),
                            ('5:4:-6', 'freq_hz'), ('45:0:-6', 'q'), ('45:99:-6', 'q'), ('45:4:-60', 'gain_db')):
            self.assertIn(f'error: peq_notches[0].{name}:', self.bad(*self.ARGS, '--peq', value))

    def test_text_shows_all_parts(self):
        out = self.run_main('--preset', 'one-note-bass-fail')[1]
        for part in ('Box', 'Crossover', 'Subsonic', 'Notches', 'Largest delay', 'Worst for the ear', 'Arrival',
                     'Limits', 'Stages at', *gd.STAGES, '(dominant)', '31.5', 'Checks:', '[FAIL]', 'Not judged:',
                     'Recommendations:', 'Assumptions:', 'Read-only'):
            self.assertIn(part, out)

    def test_text_shows_every_reference_frequency(self):
        out = self.run_main('--preset', 'sealed-tight-lr4-pass')[1]
        for freq in gd.REFERENCE_HZ:
            self.assertRegex(out, rf'(?m)^  {freq:g} ')

    def test_nothing_given(self):
        self.assertIn('enclosure_type: is required', self.bad())

    def test_unknown_names(self):
        for option, name in (('--preset', 'preset'), ('--crossover-topology', 'crossover_topology'),
                             ('--subsonic-topology', 'subsonic_topology'), ('--enclosure-type', 'enclosure_type')):
            self.assertIn(f'error: {name}:', self.bad(*self.ARGS, option, 'horn'))

    def test_not_a_number(self):
        self.bad(*self.ARGS, '--crossover-hz', 'low')

    def test_missing_value(self):
        self.bad('--enclosure-hz')

    def test_unknown_option(self):
        self.bad(*self.ARGS, '--boost', '3')

    def test_no_abbreviations(self):
        self.bad(*self.ARGS, '--crossover-t', 'LR4')

    def test_an_error_stays_on_one_line(self):
        self.bad(*self.ARGS, 'two\nlines')

    def test_invalid_value_with_json(self):
        code, out, err = self.run_main(*self.ARGS, '--qtc', '9', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: qtc:'))

    def test_delays_above_the_runtime_limit(self):
        for name in ('sub_delay_ms', 'main_delay_ms'):
            self.assertIn(f'{name}: must be a finite number from 0 to 20 ms',
                          self.bad(*self.ARGS, self.option(name), '25'))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_as_a_module(self):
        done = self.module('--preset', 'ported-lr8-ringing-fail', '--json')
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(json.loads(done.stdout)['status'], 'FAIL')

    def test_invalid_as_a_module(self):
        done = self.module('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: preset:'))

    def test_a_reader_that_left(self):
        """A pipe without a reader: no traceback, and the verdict still counts."""
        for argv, code in ((('--preset', 'sealed-tight-lr4-pass'), 0),
                           (('--preset', 'sealed-tight-lr4-pass', '--json'), 0),
                           (('--preset', 'one-note-bass-fail'), 1), (('--preset', 'one-note-bass-fail', '--json'), 1),
                           (('--list-presets',), 0), (('--help',), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = self.module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (code, ''), argv)

    def test_a_closed_stdout(self):
        """Python sets sys.stdout to None then. That is no traceback with the exit status of a FAIL."""
        for name, code in (('sealed-tight-lr4-pass', 0), ('one-note-bass-fail', 1)):
            with mock.patch.object(gd.sys, 'stdout', None):
                self.assertEqual(gd.main(['--preset', name]), code)

    def test_broken_pipe_while_printing(self):
        def broken(*_, file=None, **__):
            if file is None:                        # and not for the error on stderr
                raise BrokenPipeError

        for argv, code in ((('--preset', 'sealed-tight-lr4-pass'), 0), (('--preset', 'one-note-bass-fail'), 1),
                           (('--list-presets',), 0), (('--preset', 'unknown', '--json'), 2)):
            with open(os.devnull, 'w') as target, mock.patch.object(gd.sys, 'stdout', target), \
                    mock.patch.object(gd, 'print', broken, create=True):
                self.assertEqual(gd.main(list(argv)), code)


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
        for text in (self.TEXT, json.dumps(gd.list_presets()), json.dumps(audit('one-note-bass-fail').to_dict())):
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(gd).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 7)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'group_delay_advisor.py'"), 1)


_add_filter_tests()
_add_cut_only_tests()
_add_validation_tests()
_add_preset_tests()


if __name__ == '__main__':
    unittest.main()
