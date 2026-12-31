"""The excess phase engine: phase, group delay, classes, safety bounds, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The phases and delays are
worked out here again from polynomials in s, their derivatives and image sources. Run it with
PYTHONPATH=. python3 -B tests/excess_phase_engine.py.
"""
import ast
import cmath
import contextlib
import dataclasses
import functools
import io
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config
from garage_audio import excess_phase_engine as ep

MODULE = ROOT / 'garage_audio/excess_phase_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'none': None,
               'list': [1.0], 'dict': {}, 'complex': 1j, 'bytes': b'1', 'huge_int': 10 ** 400}
# name: (verdict, classes, exit status)
EXPECTED = {
    'clean_sealed_room_min_phase': ('PASS', set(), 0),
    'concrete_garage_modal_peak_eq_safe': ('PASS', {ep.CUT_SAFE}, 0),
    'sbir_wall_null_excess_phase_warn': ('WARN', {ep.DO_NOT_EQ, ep.CUT_SAFE}, 0),
    'ported_sub_high_gd_28hz_warn': ('WARN', {ep.PORTED_WARN}, 0),
    'misaligned_sub_crossover_excess_gd_warn': ('WARN', {ep.CROSSOVER_WARN}, 0),
    'comb_filter_workbench_reflection_warn': ('WARN', {ep.DO_NOT_EQ, ep.CUT_SAFE}, 0),
    'positive_eq_boost_fail': ('FAIL', {ep.DO_NOT_EQ, ep.CUT_SAFE}, 1),
    'excessive_delay_fail': ('FAIL', {ep.CROSSOVER_WARN}, 1)}
COMMANDS = ('analyze', 'eligibility')


# ---- references, independent of the module --------------------------------------------------------
def log_grid(per_octave=48, low=20.0, high=20000.0):
    steps = math.floor(per_octave * math.log2(high / low) + 1e-9)
    return [low * 2 ** (index / per_octave) for index in range(steps + 1)]


GRID = log_grid()


class Rational:
    """N(s) / D(s) with s = j f / f0, lowest power first."""

    def __init__(self, f0, top, bottom):
        self.f0, self.top, self.bottom = f0, top, bottom

    def __call__(self, freq):
        s = 1j * freq / self.f0
        return self._value(self.top, s) / self._value(self.bottom, s)

    @staticmethod
    def _value(parts, s):
        return sum(part * s ** power for power, part in enumerate(parts))

    def delay_ms(self, freq):
        s = 1j * freq / self.f0
        slope = [sum(k * part * s ** (k - 1) for k, part in enumerate(parts) if k) / self._value(parts, s)
                 for parts in (self.top, self.bottom)]
        return -1000 * (slope[0] - slope[1]).real / (2 * math.pi * self.f0)


def peak(freq, q, gain_db):
    size = 10 ** (gain_db / 40)
    return Rational(freq, (1, size / q, 1), (1, 1 / size / q, 1))


def allpass(freq, q):
    return Rational(freq, (1, -1 / q, 1), (1, 1 / q, 1))


def null(freq, zero_q, pole_q=1.0):
    """The dip of a cancellation: like a notch, but with its zeros in the right half plane."""
    return Rational(freq, (1, -1 / zero_q, 1), (1, 1 / pole_q, 1))


def notch(freq, zero_q, pole_q=1.0):
    return Rational(freq, (1, 1 / zero_q, 1), (1, 1 / pole_q, 1))


def highpass(freq, q):
    return Rational(freq, (0, 0, 1), (1, 1 / q, 1))


def lowpass(freq, q):
    return Rational(freq, (1,), (1, 1 / q, 1))


def delayed(ms):
    return lambda freq: cmath.exp(-2j * math.pi * freq * ms / 1000)


def reflected(ms, size):
    return lambda freq: 1 + size * delayed(ms)(freq)


def lr4(crossover, late_ms=0.0, sign=1):
    low, high, late = lowpass(crossover, math.sqrt(0.5)), highpass(crossover, math.sqrt(0.5)), delayed(late_ms)
    return lambda freq: sign * low(freq) ** 2 * late(freq) + high(freq) ** 2


def together(*parts):
    return lambda freq: math.prod(part(freq) for part in parts)


def measured(response, freqs=GRID):
    values = [response(freq) for freq in freqs]
    return (list(freqs), [20 * math.log10(abs(value)) for value in values],
            [math.degrees(cmath.phase(value)) for value in values])


def split(response, freqs=GRID, **options):
    return ep.decompose_phase(*measured(response, freqs), **options)


def classify(response, freqs=GRID, **context):
    return ep.classify_eq_eligibility(split(response, freqs), **context)


def at(parts, name, freq):
    index = min(range(len(parts.freq_hz)), key=lambda k: abs(parts.freq_hz[k] - freq))
    return getattr(parts, name)[index]


def payload(response=lambda freq: 1.0, **fields):
    return {**dict(zip(ep.CURVE_FIELDS, measured(response, log_grid(6)))), **fields}


@functools.lru_cache(maxsize=None)
def preset_report(name):
    return ep.analyze_excess_phase(ep.preset_payload(name))


@functools.lru_cache(maxsize=None)
def cached_main(*argv):
    """(exit status, stdout, stderr)"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = ep.main(list(argv))
        except SystemExit as stop:          # --help
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def module(*argv, **options):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.excess_phase_engine', *argv], cwd=ROOT,
                          **{'capture_output': True, 'text': True, 'timeout': 60, **options})


class Case(unittest.TestCase):
    def refused(self, start, function, *args, code=None, **kwargs):
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ep.ExcessPhaseEngineError)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)
        if code is not None:
            self.assertEqual(caught.exception.code, code)

    def close(self, found, wanted, delta):
        self.assertEqual(len(found), len(wanted))
        for index, (one, other) in enumerate(zip(found, wanted)):
            self.assertAlmostEqual(one, other, delta=delta, msg=index)

    def only(self, found, name):
        items = [item for item in found.anomalies if item.classification == name]
        self.assertEqual(len(items), 1, found.to_dict())
        return items[0]


def add(case, name, test):
    """Add a generated test; a name that is taken would hide a test."""
    name = 'test_' + re.sub(r'\W', '_', name)
    if name in vars(case):
        raise AssertionError(f'{name} is there twice')
    setattr(case, name, test)


# ---- phase ---------------------------------------------------------------------------------------
class UnwrapTests(Case):
    CASES = {
        'empty': ([], []), 'single': ([170.0], [170.0]), 'no_jump': ([0, 90, 180], [0, 90, 180]),
        'falls_through_minus_180': ([-170, 170], [-170, -190]), 'rises_through_180': ([170, -170], [170, 190]),
        'back_and_forth': ([170, -170, 170], [170, 190, 170]),
        'two_turns_down': ([0, -120, 120, 0, -120, 120, 0], [0, -120, -240, -360, -480, -600, -720]),
        'two_turns_up': ([0, 120, -120, 0, 120, -120, 0], [0, 120, 240, 360, 480, 600, 720]),
        'a_step_of_several_turns': ([0, 1090], [0, 10]), 'several_turns_down': ([5, -1085], [5, -5]),
        'just_half_a_turn_up_stays': ([0, 180], [0, 180]), 'just_half_a_turn_down_stays': ([0, -180], [0, -180]),
        'one_and_a_half_turns_up': ([0, 540], [0, 180]), 'one_and_a_half_turns_down': ([0, -540], [0, -180]),
        'the_first_value_stays': ([725, 6], [725, 726]), 'constant': ([-180] * 4, [-180] * 4)}

    def test_radians_like_degrees(self):
        values = [random.Random(3).uniform(-180, 180) for _ in range(200)]
        self.close([math.degrees(value) for value in ep.unwrap_phase_rad([math.radians(value) for value in values])],
                   ep.unwrap_phase_deg(values), 1e-6)

    def test_whole_turns_only(self):
        values = [random.Random(4).uniform(-180, 180) for _ in range(300)]
        for old, new in zip(values, ep.unwrap_phase_deg(values)):
            self.assertAlmostEqual(math.remainder(new - old, 360), 0, places=8)

    def test_no_large_step_is_left(self):
        found = ep.unwrap_phase_deg([random.Random(5).uniform(-999, 999) for _ in range(300)])
        self.assertLessEqual(max(abs(b - a) for a, b in zip(found, found[1:])), 180 + 1e-9)

    def test_twice_is_like_once(self):
        found = ep.unwrap_phase_deg([170, -170, 10, -100, 150])
        self.assertEqual(ep.unwrap_phase_deg(found), found)

    def test_the_input_is_not_changed(self):
        values = [170.0, -170.0]
        ep.unwrap_phase_deg(values)
        self.assertEqual(values, [170.0, -170.0])

    def test_no_list(self):
        for value in (None, 1.0, 'abc', {1.0}):
            self.refused('phase_deg:', ep.unwrap_phase_deg, value)
            self.refused('phase_rad:', ep.unwrap_phase_rad, value)


def _add_unwrap_tests():
    for name, (values, wanted) in UnwrapTests.CASES.items():
        add(UnwrapTests, f'degrees_{name}', lambda self, v=values, w=wanted: self.close(ep.unwrap_phase_deg(v), w, 1e-9))
        add(UnwrapTests, f'radians_{name}', lambda self, v=values, w=wanted: self.close(
            ep.unwrap_phase_rad([math.radians(item) for item in v]), [math.radians(item) for item in w], 1e-9))
    for slope in (-170.0, -95.0, -10.0, 33.0, 179.0):
        def ramp(self, slope=slope):
            true = [slope * index for index in range(50)]
            self.close(ep.unwrap_phase_deg([math.remainder(value, 360) for value in true]), true, 1e-6)
        add(UnwrapTests, f'ramp_{slope}', ramp)
    for name, bad in NOT_NUMBERS.items():
        add(UnwrapTests, f'refuses_{name}', lambda self, b=bad: self.refused(
            'phase_deg[1]:', ep.unwrap_phase_deg, [0.0, b]))


class PropagationTests(Case):
    def test_without_levels(self):
        freqs, _, phases = measured(delayed(4.2))
        self.assertAlmostEqual(ep.estimate_propagation_delay_ms(freqs, phases), 4.2, places=4)

    def test_minimum_phase_is_left_out(self):
        freqs, mags, phases = measured(together(delayed(4.2), lowpass(5000.0, 0.7)))
        self.assertAlmostEqual(ep.estimate_propagation_delay_ms(freqs, phases, mags), 4.2, delta=0.01)
        self.assertGreater(ep.estimate_propagation_delay_ms(freqs, phases), 4.21)

    def test_with_noise(self):
        noise = random.Random(7)
        freqs, mags, phases = measured(delayed(6.0))
        found = ep.estimate_propagation_delay_ms(freqs, [value + noise.gauss(0, 4) for value in phases], mags)
        self.assertAlmostEqual(found, 6.0, delta=0.03)

    def test_not_fooled_by_a_late_subwoofer(self):
        self.assertAlmostEqual(split(together(lr4(80.0, 9.0), delayed(5.0))).propagation_delay_ms, 5.0, delta=0.03)

    def test_with_polarity_inverted(self):
        self.assertAlmostEqual(split(lambda freq: -delayed(3.0)(freq)).propagation_delay_ms, 3.0, places=4)

    def test_a_bass_only_measurement(self):
        self.assertAlmostEqual(split(delayed(3.0), log_grid(48, 20.0, 400.0)).propagation_delay_ms, 3.0, places=4)

    def test_an_even_grid_takes_the_shorter_answer(self):
        """50 Hz apart, 4 ms and 24 ms are the same measurement."""
        self.assertAlmostEqual(split(delayed(24.0), [50.0 * k for k in range(1, 401)]).propagation_delay_ms, 4.0,
                               places=4)

    def test_the_flag(self):
        for value in (0, 1, None, 'true', 1.0):
            self.refused('remove_propagation_delay:', split, delayed(1.0), remove_propagation_delay=value)

    def test_an_irregular_grid_takes_no_long_time(self):
        freqs = [20 + 0.1 * k for k in range(8000)] + [20000.0]
        start = time.monotonic()
        split(delayed(1.0), freqs)
        self.assertLess(time.monotonic() - start, 20)


def _add_propagation_tests():
    for delay in (0.0, 0.05, 1.0, 2.9, 5.0, 17.3, 40.0, 150.0, -0.3):
        def removed(self, delay=delay):
            parts = split(delayed(delay))
            self.assertAlmostEqual(parts.propagation_delay_ms, delay, places=4)
            self.assertTrue(parts.propagation_delay_removed)
            self.assertLess(max(map(abs, parts.tau_excess_ms)), 1e-3)
            self.assertLess(max(map(abs, parts.phi_excess_deg)), 0.1)

        def kept(self, delay=delay):
            parts = split(delayed(delay), remove_propagation_delay=False)
            self.assertFalse(parts.propagation_delay_removed)
            self.close(parts.tau_excess_ms, [delay] * len(GRID), 1e-3)
            self.close(parts.tau_total_ms, [delay] * len(GRID), 1e-3)
        add(PropagationTests, f'pure_delay_removed_{delay}', removed)
        add(PropagationTests, f'pure_delay_kept_{delay}', kept)
    for per_octave in (12, 24, 96):
        add(PropagationTests, f'grid_of_{per_octave}', lambda self, n=per_octave: self.assertAlmostEqual(
            split(delayed(8.0), log_grid(n)).propagation_delay_ms, 8.0, places=3))


class MinimumPhaseTests(Case):
    def test_flat_is_zero(self):
        for level in (-60.0, 0.0, 85.0):
            self.close(ep.compute_minimum_phase(GRID, [level] * len(GRID)), [0.0] * len(GRID), 1e-6)

    def test_a_constant_slope_is_a_constant_phase(self):
        """6.02 dB per octave down is an integrator: -90 degrees, away from the ends."""
        found = ep.compute_minimum_phase(GRID, [-20 * math.log10(freq) for freq in GRID])
        for freq, value in zip(GRID, found):
            if 200 < freq < 2000:
                self.assertAlmostEqual(value, -90, delta=4)

    def test_level_offset_changes_nothing(self):
        freqs, mags, _ = measured(peak(100.0, 5.0, 9.0))
        self.close(ep.compute_minimum_phase(freqs, mags), ep.compute_minimum_phase(freqs, [v + 90 for v in mags]), 1e-6)

    def test_a_cut_is_the_mirror_of_a_boost(self):
        boost, cut = (ep.compute_minimum_phase(*measured(peak(100.0, 4.0, gain))[:2]) for gain in (9.0, -9.0))
        self.close(boost, [-value for value in cut], 1e-6)

    def test_two_filters_add_up(self):
        one, two = peak(60.0, 4.0, 8.0), peak(900.0, 3.0, -7.0)
        single = [ep.compute_minimum_phase(*measured(part)[:2]) for part in (one, two)]
        self.close(ep.compute_minimum_phase(*measured(together(one, two))[:2]), list(map(sum, zip(*single))), 1.0)

    def test_the_kernel_integral(self):
        """Against the midpoint rule in v = sqrt(u), which takes the logarithmic pole away."""
        for end in (0.05, 0.5, 0.999, 1.001, 2.0, 6.0):
            step = math.sqrt(end) / 20000
            wanted = sum(math.log(1 / math.tanh(((k + 0.5) * step) ** 2 / 2)) * 2 * (k + 0.5) * step * step
                         for k in range(20000))
            self.assertAlmostEqual(ep._kernel_integral(end), wanted, delta=2e-5)
            self.assertEqual(ep._kernel_integral(-end), -ep._kernel_integral(end))
        self.assertAlmostEqual(ep._kernel_integral(50.0), math.pi ** 2 / 4, places=12)

    def test_a_linear_grid(self):
        filter_ = peak(300.0, 4.0, 9.0)
        parts = split(together(filter_, delayed(5.0)), [20 + 10.0 * k for k in range(1999)])
        self.assertLess(abs(at(parts, 'phi_excess_deg', 300)), 3)
        self.assertLess(abs(at(parts, 'tau_excess_ms', 300)), 0.3)

    def test_a_large_measurement_is_fast(self):
        freqs = [20 + 2.4 * k for k in range(ep.MAX_POINTS)]
        curves = measured(together(peak(100.0, 4.0, 9.0), delayed(3.0)), freqs)
        start = time.monotonic()
        ep.analyze_excess_phase(dict(zip(ep.CURVE_FIELDS, curves)))
        self.assertLess(time.monotonic() - start, 10)

    def test_inverted_polarity_is_a_constant(self):
        parts = split(lambda freq: -peak(100.0, 4.0, 9.0)(freq))
        for value in parts.phi_excess_deg:
            self.assertAlmostEqual(abs(value), 180, delta=2)

    def test_a_deep_measured_zero_gives_finite_numbers(self):
        parts = ep.decompose_phase(GRID, [-200.0 if k == 100 else 0.0 for k in range(len(GRID))], [0.0] * len(GRID))
        for name in ('phi_min_deg', 'phi_excess_deg', 'tau_total_ms', 'tau_min_ms', 'tau_excess_ms'):
            self.assertTrue(all(map(math.isfinite, getattr(parts, name))))


def _add_minimum_phase_tests():
    for freq in (50.0, 100.0, 400.0, 1000.0, 5000.0):
        for q, gain in ((1.5, 6.0), (5.0, 9.0), (8.0, 12.0), (4.0, -10.0)):
            filter_, label = peak(freq, q, gain), f'{freq:g}_q{q:g}_{gain:g}dB'

            def phase(self, f=filter_, freq=freq):
                found = ep.compute_minimum_phase(*measured(f)[:2])
                for item, value in zip(GRID, found):
                    if freq / 4 < item < freq * 4 and 25 < item < 16000:
                        self.assertAlmostEqual(value, math.degrees(cmath.phase(f(item))), delta=2.5, msg=item)

            def excess(self, f=filter_, freq=freq):
                parts = split(f)
                self.assertAlmostEqual(parts.propagation_delay_ms, 0, delta=0.01)
                self.assertLess(abs(at(parts, 'phi_excess_deg', freq)), 2)
                self.assertLess(abs(at(parts, 'tau_excess_ms', freq)), 0.05 * abs(f.delay_ms(freq)) + 0.02)
            add(MinimumPhaseTests, f'phase_{label}', phase)
            add(MinimumPhaseTests, f'no_excess_{label}', excess)
    for name, response in (('sealed', highpass(35.0, 0.7)), ('lowpass', lowpass(6000.0, 0.7)),
                           ('notch', notch(200.0, 6.0)), ('weak_reflection', reflected(1.0, 0.5))):
        def small(self, response=response):
            parts = split(response)
            for freq, value in zip(GRID, parts.phi_excess_deg):
                if 100 < freq < 5000:
                    self.assertAlmostEqual(value, 0, delta=6, msg=freq)
        add(MinimumPhaseTests, f'no_excess_{name}', small)


class ExcessTests(Case):
    """Responses that are not minimum phase."""

    def test_the_level_of_an_allpass_says_nothing(self):
        self.close(split(allpass(100.0, 2.0)).phi_min_deg, [0.0] * len(GRID), 1e-6)

    def test_a_null_differs_from_a_notch_only_in_phase(self):
        bad, good = split(null(120.0, 8.0)), split(notch(120.0, 8.0))
        self.close(bad.mag_db, good.mag_db, 1e-9)
        self.close(bad.phi_min_deg, good.phi_min_deg, 1e-9)
        self.assertLess(abs(at(good, 'tau_excess_ms', 120)), 1)
        self.assertGreater(at(bad, 'tau_excess_ms', 120), 30)

    def test_a_reflection_turns_the_phase_only_if_it_is_louder(self):
        for size, low, high in ((0.8, 0, 8), (1 / 0.8, 200, 400)):
            parts = split(reflected(1.0, size))
            turn = abs(at(parts, 'phi_excess_deg', 700) - at(parts, 'phi_excess_deg', 300))
            self.assertTrue(low <= turn <= high, (size, turn))

    def test_a_loud_reflection_at_its_null(self):
        """1 + a exp(-j w T) with a above 1 has the excess delay T (a + 1) / (a - 1) at its nulls."""
        parts = split(together(reflected(2.0, 1.25), delayed(-1.0)), log_grid(96), remove_propagation_delay=False)
        self.assertAlmostEqual(at(parts, 'tau_excess_ms', 250) + 1.0, 2.0 * 2.25 / 0.25, delta=1.0)


def _add_excess_tests():
    for freq in (60.0, 100.0, 500.0, 2000.0):
        for q in (0.7, 2.0, 5.0):
            def pass_through(self, freq=freq, q=q):
                part = allpass(freq, q)
                parts = split(part)
                offset = parts.propagation_delay_ms
                for item in (freq / 1.5, freq, freq * 1.5):
                    found = at(parts, 'tau_excess_ms', item) + offset
                    real = min(GRID, key=lambda value: abs(value - item))
                    self.assertAlmostEqual(found, part.delay_ms(real), delta=0.03 * part.delay_ms(freq))
                self.assertGreater(at(parts, 'tau_excess_ms', freq), 0)
            add(ExcessTests, f'allpass_{freq:g}_q{q:g}', pass_through)
        for q in (4.0, 8.0):
            def dip(self, freq=freq, q=q):
                part, mirror = null(freq, q), notch(freq, q)
                parts = split(part)
                real = min(GRID, key=lambda value: abs(value - freq))
                wanted = part.delay_ms(real) - mirror.delay_ms(real)
                self.assertAlmostEqual(at(parts, 'tau_excess_ms', freq) + parts.propagation_delay_ms, wanted,
                                       delta=0.08 * wanted)
                self.assertLess(parts.phi_excess_deg[-1] - parts.phi_excess_deg[0], -300)
            add(ExcessTests, f'null_{freq:g}_q{q:g}', dip)


class DecompositionTests(Case):
    def test_group_delay_unwraps(self):
        freqs, _, phases = measured(delayed(2.0), log_grid(96))
        self.close(ep.group_delay_ms(freqs, phases), [2.0] * len(freqs), 1e-6)

    def test_group_delay_is_exact_for_a_parabola(self):
        freqs = [20.0, 23.0, 31.0, 40.0, 44.0, 60.0, 61.0, 75.0, 90.0, 100.0, 130.0, 135.0, 150.0, 170.0, 190.0, 200.0]
        self.close(ep.group_delay_ms(freqs, [-0.004 * freq ** 2 for freq in freqs]),
                   [1000 * 0.008 * freq / 360 for freq in freqs], 1e-9)

    def test_total_is_the_measured_phase(self):
        freqs, mags, phases = measured(together(peak(60.0, 5.0, 9.0), reflected(2.0, 1.2), delayed(7.0)))
        parts = ep.decompose_phase(freqs, mags, phases, remove_propagation_delay=False)
        for found, given in zip(parts.phi_total_deg, phases):
            self.assertAlmostEqual(math.remainder(found - given, 360), 0, delta=1e-6)

    def test_the_first_excess_phase_is_within_half_a_turn(self):
        for delay in (0.0, 33.0, 90.0):
            self.assertLessEqual(abs(split(together(delayed(delay), allpass(30.0, 1.0))).phi_excess_deg[0]), 180)

    def test_frozen_and_plain(self):
        parts = split(delayed(1.0))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            parts.mag_db = ()
        json.dumps(parts.to_dict(), allow_nan=False)


def _add_decomposition_tests():
    for name, response in (('peak', peak(80.0, 5.0, 9.0)), ('allpass', allpass(90.0, 2.0)), ('null', null(300.0, 6.0)),
                           ('late', delayed(12.0)), ('crossover', lr4(80.0, 9.0)), ('comb', reflected(1.5, 1.2)),
                           ('ported', together(highpass(30.0, 1.2), highpass(30.0, 0.6)))):
        for removed in (True, False):
            def adds_up(self, response=response, removed=removed):
                parts = split(response, remove_propagation_delay=removed)
                self.close(parts.phi_total_deg, list(map(sum, zip(parts.phi_min_deg, parts.phi_excess_deg))), 1e-9)
                self.close(parts.tau_total_ms, list(map(sum, zip(parts.tau_min_ms, parts.tau_excess_ms))), 1e-9)
                self.close(parts.tau_total_ms, ep._delays(parts.freq_hz, parts.phi_total_deg), 1e-6)
            add(DecompositionTests, f'{name}_adds_up_{"removed" if removed else "kept"}', adds_up)

        def same_classes(self, response=response):
            """The time of flight is never judged, whether it is in the curves or not."""
            found = [ep.classify_eq_eligibility(split(together(response, delayed(6.0)), remove_propagation_delay=flag))
                     for flag in (True, False)]
            self.assertEqual(*([(item.classification, item.freq_hz) for item in result.anomalies] for result in found))
            for one, other in zip(found[0].anomalies, found[1].anomalies):
                self.assertAlmostEqual(one.excess_gd_ms, other.excess_gd_ms, delta=1e-6)
                self.assertAlmostEqual(one.total_gd_ms, other.total_gd_ms, delta=1e-6)
        add(DecompositionTests, f'{name}_same_classes', same_classes)


# ---- threshold -----------------------------------------------------------------------------------
class ThresholdTests(Case):
    def test_continuous(self):
        freqs = log_grid(192)
        values = [ep.group_delay_audibility_threshold_ms(freq) for freq in freqs]
        self.assertLess(max(abs(b - a) for a, b in zip(values, values[1:])), 0.1)
        self.assertTrue(all(1.5 <= value <= 20 for value in values))

    def test_falls_up_to_1_khz(self):
        values = [ep.group_delay_audibility_threshold_ms(freq) for freq in log_grid(24, 20.0, 1000.0)]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_straight_over_log_frequency(self):
        for (low, first), (high, last) in zip(ep.AUDIBILITY_MS, ep.AUDIBILITY_MS[1:]):
            self.assertAlmostEqual(ep.group_delay_audibility_threshold_ms(math.sqrt(low * high)), (first + last) / 2)

    def test_exceedance_of_a_known_delay(self):
        found = ep._audibility(tuple(GRID), (3.0,) * len(GRID))
        self.assertTrue(found.exceeded)
        self.assertAlmostEqual(found.worst_ratio, 2.0)
        self.assertTrue(1000 <= found.worst_freq_hz <= 4000)
        self.assertEqual(len(found.bands), 1)
        self.assertAlmostEqual(found.bands[0].from_hz, 270, delta=15)
        self.assertAlmostEqual(found.exceeded_share, math.log2(17800 / 270) / math.log2(17800 / 22.4), delta=0.02)

    def test_negative_delay_counts_too(self):
        found = ep._audibility(tuple(GRID), (-3.0,) * len(GRID))
        self.assertEqual((found.exceeded, found.worst_ms), (True, -3.0))
        self.assertAlmostEqual(found.worst_ratio, 2.0)

    def test_nothing_above(self):
        found = ep._audibility(tuple(GRID), (1.0,) * len(GRID))
        self.assertEqual((found.exceeded, found.bands, found.exceeded_share), (False, (), 0.0))

    def test_two_bands(self):
        found = ep._audibility(tuple(GRID), tuple(50.0 if 50 < f < 60 or 500 < f < 600 else 0.0 for f in GRID))
        self.assertEqual(len(found.bands), 2)
        self.assertTrue(50 < found.bands[0].peak_freq_hz < 60 and 500 < found.bands[1].from_hz < 520)

    def test_the_ends_are_not_judged(self):
        found = ep._audibility(tuple(GRID), tuple(99.0 if f < 22 or f > 18500 else 0.0 for f in GRID))
        self.assertFalse(found.exceeded)


def _add_threshold_tests():
    for freq, value in ep.AUDIBILITY_MS:
        add(ThresholdTests, f'anchor_{freq:g}', lambda self, f=freq, v=value: self.assertAlmostEqual(
            ep.group_delay_audibility_threshold_ms(f), v))
    for freq, low, high in ((20, 19, 21), (40, 16, 18), (100, 6, 7), (250, 3, 3.4), (500, 1.9, 2.1), (2000, 1.5, 1.5),
                            (16000, 1.9, 2.1), (28, 17, 20)):
        add(ThresholdTests, f'about_{freq}', lambda self, f=freq, a=low, b=high: self.assertTrue(
            a <= ep.group_delay_audibility_threshold_ms(f) <= b))
    for name, bad in {**NOT_NUMBERS, 'low': 19.999, 'high': 20000.1, 'zero': 0, 'negative': -100.0}.items():
        add(ThresholdTests, f'refuses_{name}', lambda self, b=bad: self.refused(
            'freq_hz:', ep.group_delay_audibility_threshold_ms, b))


# ---- classifier ----------------------------------------------------------------------------------
class ClassifierTests(Case):
    def test_flat_has_nothing(self):
        found = classify(lambda freq: 1.0)
        self.assertEqual((found.verdict, found.anomalies, found.peq_recommendations, found.remedies),
                         ('PASS', (), (), ()))

    def test_a_small_peak_is_no_anomaly(self):
        self.assertEqual(classify(peak(100.0, 5.0, 2.5)).anomalies, ())

    def test_a_deep_cut_stays_within_the_runtime(self):
        self.assertEqual(self.only(classify(peak(100.0, 5.0, 20.0)), ep.CUT_SAFE).peq.gain_db, -12.0)

    def test_a_narrow_peak_stays_within_the_runtime(self):
        self.assertEqual(self.only(classify(peak(100.0, 16.0, 12.0), log_grid(96)), ep.CUT_SAFE).peq.q, 10.0)

    def test_runtime_limits_are_those_of_audio_config(self):
        limits = audio_config.EQ_LIMITS
        self.assertEqual((ep.RUNTIME_EQ['gain_db'], ep.RUNTIME_EQ['q'], ep.RUNTIME_EQ['freq_hz'],
                          ep.RUNTIME_EQ['max_filters']),
                         (limits['gain'], limits['q'], limits['freq'], limits['max_filters']))
        self.assertEqual(ep.DELAY_LIMITS_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])

    def test_a_peak_above_the_runtime_range(self):
        found = classify(peak(3000.0, 5.0, 9.0))
        item = self.only(found, ep.CUT_SAFE)
        self.assertLess(item.peq.gain_db, 0)
        self.assertFalse(item.peq_within_runtime_limits)
        self.assertIn('1000 Hz', item.reason)
        self.assertEqual(found.peq_recommendations, ())

    def test_no_more_filters_than_the_runtime_takes(self):
        found = classify(together(*(peak(freq, 8.0, 9.0) for freq in (30, 45, 68, 100, 150, 225, 340, 500))))
        self.assertGreater(found.counts()[ep.CUT_SAFE], 6)
        self.assertEqual(len(found.peq_recommendations), 6)
        self.assertTrue(any('6 deepest' in note for note in found.notes))

    def test_the_cut_flattens_the_peak(self):
        cut = self.only(classify(peak(100.0, 5.0, 9.0)), ep.CUT_SAFE).peq
        after = together(peak(100.0, 5.0, 9.0), peak(cut.freq_hz, cut.q, cut.gain_db))
        self.assertLess(max(abs(value) for value in measured(after)[1]), 2.0)

    def test_a_minimum_phase_dip_is_left_alone(self):
        found = classify(notch(120.0, 8.0))
        self.assertEqual((found.verdict, found.anomalies, len(found.minimum_phase_dips)), ('PASS', (), 1))
        self.assertAlmostEqual(found.minimum_phase_dips[0]['freq_hz'], 120, delta=2)

    def test_the_same_level_with_excess_phase_is_not(self):
        found = classify(null(120.0, 8.0))
        item = self.only(found, ep.DO_NOT_EQ)
        self.assertEqual((found.verdict, item.kind, item.peq, found.minimum_phase_dips), ('WARN', 'dip', None, ()))
        self.assertGreater(abs(item.excess_turn_deg), 180)

    def test_a_peak_beside_a_null_is_still_safe(self):
        found = classify(together(peak(45.0, 6.0, 10.0), null(300.0, 6.0)))
        self.assertAlmostEqual(self.only(found, ep.CUT_SAFE).freq_hz, 45, delta=1)
        self.assertAlmostEqual(self.only(found, ep.DO_NOT_EQ).freq_hz, 300, delta=5)

    def test_the_peaks_of_a_comb_are_not_safe(self):
        found = classify(reflected(0.5, 1.3), log_grid(48, 20.0, 5000.0))
        between = [item for item in found.anomalies if item.kind == 'peak' and 1500 < item.freq_hz < 2500]
        self.assertEqual([item.classification for item in between], [ep.DO_NOT_EQ])

    def test_an_allpass_has_an_anomaly_without_a_dip(self):
        item = self.only(classify(allpass(80.0, 4.0)), ep.DO_NOT_EQ)
        self.assertEqual((item.kind, item.q, item.peq), ('group_delay', None, None))
        self.assertAlmostEqual(item.freq_hz, 80, delta=2)
        self.assertEqual(item.remedies[0].kind, 'delay_alignment')

    def test_what_is_too_narrow_is_not_judged(self):
        found = classify(peak(log_grid(24)[136], 90.0, 12.0), log_grid(24))
        self.assertEqual(found.anomalies, ())
        self.assertTrue(any('too narrow' in note for note in found.notes))

    def test_a_coarse_measurement_gets_a_note(self):
        self.assertTrue(any('octaves apart' in note for note in classify(peak(100.0, 2.0, 9.0), log_grid(6)).notes))
        self.assertEqual(classify(peak(100.0, 2.0, 9.0)).notes, ())

    def test_a_short_measurement_gets_a_note(self):
        found = classify(peak(60.0, 4.0, 9.0), log_grid(48, 20.0, 500.0))
        self.assertTrue(any('time of flight' in note for note in found.notes))
        self.only(found, ep.CUT_SAFE)

    def test_many_anomalies_are_cut_off(self):
        found = classify(reflected(4.0, 1.4), log_grid(192))
        self.assertEqual(len(found.anomalies), ep.MAX_ANOMALIES)
        self.assertTrue(any('not listed' in note for note in found.notes))

    def test_noise_does_not_change_the_class(self):
        noise = random.Random(11)
        for part, name in ((peak(60.0, 5.0, 9.0), ep.CUT_SAFE), (null(120.0, 6.0), ep.DO_NOT_EQ)):
            freqs, mags, phases = measured(together(part, delayed(4.0)))
            found = ep.classify_eq_eligibility(ep.decompose_phase(
                freqs, [value + noise.gauss(0, 0.3) for value in mags], [value + noise.gauss(0, 2) for value in phases]))
            self.assertEqual({item.classification for item in found.anomalies}, {name})

    # The port.
    PORT = staticmethod(together(highpass(28.0, 1.3), highpass(28.0, 0.7)))

    def test_ported(self):
        found = classify(self.PORT, enclosure_type='ported', fb_hz=28.0)
        item = self.only(found, ep.PORTED_WARN)
        self.assertTrue(14 <= item.freq_hz <= 35)
        self.assertGreater(item.total_gd_ms, item.threshold_ms)
        self.assertIsNone(item.peq)
        self.assertEqual({remedy.kind for remedy in item.remedies}, {'subsonic_hpf', 'tuning_check',
                                                                     'sealed_comparison'})
        self.assertEqual(item.remedies[0].subsonic_hz, 21.0)

    def test_the_port_is_only_judged_if_there_is_one(self):
        for context in ({}, {'enclosure_type': 'sealed'}, {'fb_hz': 28.0}):
            self.assertEqual(classify(self.PORT, **context).counts()[ep.PORTED_WARN], 0)

    def test_a_well_damped_port_passes(self):
        found = classify(together(highpass(35.0, 0.55), highpass(35.0, 0.5)), enclosure_type='ported', fb_hz=35.0)
        self.assertEqual(found.verdict, 'PASS')

    def test_a_port_with_a_room_mode(self):
        found = classify(together(self.PORT, peak(30.0, 6.0, 12.0)), enclosure_type='ported', fb_hz=28.0)
        self.assertIn('room mode', self.only(found, ep.PORTED_WARN).reason)

    def test_a_port_below_the_measurement(self):
        found = classify(lambda freq: 1.0, enclosure_type='ported', fb_hz=12.0)
        self.assertTrue(any('no judged point' in note for note in found.notes))

    # The crossover.
    def test_an_aligned_crossover_passes(self):
        for crossover in (60.0, 80.0, 120.0):
            self.assertEqual(classify(lr4(crossover), crossover_hz=crossover).verdict, 'PASS')

    def test_the_delay_is_not_disturbed_by_the_box_and_the_room(self):
        room = together(highpass(28.0, 0.7), peak(42.0, 5.0, 8.0), peak(110.0, 4.0, 6.0), delayed(5.0))
        for late in (-13.0, 9.0, 14.0, 20.0):
            found = classify(together(lr4(80.0, late), room), crossover_hz=80.0)
            delay = next(item for item in found.remedies if item.kind == 'delay_alignment')
            self.assertEqual(delay.delayed_branch, 'main' if late > 0 else 'sub')
            self.assertAlmostEqual(delay.required_delay_ms, abs(late), delta=0.5, msg=late)
            mode = min(found.anomalies, key=lambda item: abs(item.freq_hz - 42))
            self.assertEqual((mode.kind, mode.classification), ('peak', ep.CUT_SAFE), late)

    def test_no_delay_is_made_up_for_what_is_no_crossover(self):
        found = classify(null(80.0, 6.0), crossover_hz=80.0)
        remedies = self.only(found, ep.CROSSOVER_WARN).remedies
        self.assertEqual([item.kind for item in remedies], ['crossover_check'])
        self.assertIn('no delay is suggested', remedies[0].text)

    def test_a_late_subwoofer_without_a_stated_crossover(self):
        self.assertEqual(classify(lr4(80.0, 9.0)).counts()[ep.DO_NOT_EQ], 1)

    def test_a_null_elsewhere_is_no_crossover(self):
        found = classify(null(400.0, 6.0), crossover_hz=80.0)
        self.assertEqual((found.counts()[ep.CROSSOVER_WARN], found.counts()[ep.DO_NOT_EQ]), (0, 1))

    def test_a_mode_at_the_crossover_is_still_safe(self):
        self.only(classify(peak(80.0, 5.0, 9.0), crossover_hz=80.0), ep.CUT_SAFE)

    # Arguments.
    def test_the_context_is_checked(self):
        parts = split(lambda freq: 1.0)
        for name, values in (('crossover_hz', (0, 29.9, 501, NAN, True, '80')), ('fb_hz', (0, 9.9, 121, INF, False)),
                             ('enclosure_type', ('horn', 1, True, [], {}, ''))):
            for value in values:
                self.refused(name + ':', ep.classify_eq_eligibility, parts, **{name: value})

    def test_ported_needs_its_tuning(self):
        self.refused('fb_hz: is required', ep.classify_eq_eligibility, split(lambda freq: 1.0), enclosure_type='ported')

    def test_needs_a_decomposition(self):
        self.refused('decomposition:', ep.classify_eq_eligibility, {})

    def test_a_filter_can_not_boost(self):
        for gain in (1e-9, 3.0, NAN):
            self.refused('gain_db:', ep.PeqFilter, 100.0, 4.0, gain)


def _add_classifier_tests():
    for freq in (32.0, 45.0, 63.0, 100.0, 200.0, 600.0):
        for gain in (6.0, 10.0):
            def mode(self, freq=freq, gain=gain):
                found = classify(together(peak(freq, 5.0, gain), delayed(4.0)))
                item = self.only(found, ep.CUT_SAFE)
                self.assertEqual((found.verdict, item.kind, item.severity, item.remedies), ('PASS', 'peak', 'PASS', ()))
                self.assertAlmostEqual(item.peq.freq_hz, freq, delta=0.02 * freq)
                self.assertAlmostEqual(item.peq.gain_db, -gain, delta=0.35 * gain)
                self.assertLessEqual(-item.peq.gain_db, gain)
                self.assertAlmostEqual(item.peq.q, 5.0, delta=1.8)
                self.assertEqual(found.peq_recommendations, (item.peq,))
            add(ClassifierTests, f'mode_{freq:g}_{gain:g}dB', mode)
    for freq in (40.0, 70.0, 120.0, 250.0, 700.0, 2000.0):
        def cancelled(self, freq=freq):
            found = classify(together(null(freq, 6.0), delayed(4.0)))
            item = self.only(found, ep.DO_NOT_EQ)
            self.assertEqual((found.verdict, item.severity, item.peq), ('WARN', 'WARN', None))
            self.assertAlmostEqual(item.freq_hz, freq, delta=0.02 * freq)
            self.assertIn('Never boost', item.reason)
            place, foam, delay = item.remedies
            self.assertEqual((place.kind, foam.kind, delay.kind), ('placement', 'absorption', 'delay_alignment'))
            self.assertAlmostEqual(place.boundary_distance_m, 343 / 4 / item.freq_hz)
            self.assertAlmostEqual(delay.required_delay_ms, 500 / item.freq_hz)
        add(ClassifierTests, f'null_{freq:g}', cancelled)
    for crossover in (60.0, 80.0, 100.0):
        for late in (9.0, 12.0, 15.0, 27.0):
            def misaligned(self, crossover=crossover, late=late):
                found = classify(together(lr4(crossover, late), delayed(3.0)), crossover_hz=crossover)
                self.assertEqual((found.verdict, found.counts()[ep.DO_NOT_EQ]), ('WARN', 0))
                item = next(item for item in found.anomalies if item.classification == ep.CROSSOVER_WARN)
                self.assertTrue(math.sqrt(0.5) <= item.freq_hz / crossover <= math.sqrt(2))
                delay, check = item.remedies
                self.assertEqual((delay.kind, delay.delayed_branch, check.kind),
                                 ('delay_alignment', 'main', 'crossover_check'))
                self.assertAlmostEqual(delay.required_delay_ms, late, delta=0.5)
                self.assertTrue(0 <= delay.recommended_delay_ms <= 20)
                self.assertEqual(delay.exceeds_runtime_cap, late > 20)
                self.assertEqual('20.0 ms runtime cap' in delay.text, late > 20)
            add(ClassifierTests, f'crossover_{crossover:g}_late_{late:g}', misaligned)
    for required, given, beyond in ((0.0, 0.0, False), (19.99, 19.99, False), (20.0, 20.0, False),
                                    (20.01, 20.0, True), (500.0, 20.0, True)):
        def capped(self, required=required, given=given, beyond=beyond):
            found = ep._late('Delay it.', 80.0, required, 'main')
            self.assertEqual((found.required_delay_ms, found.recommended_delay_ms, found.exceeds_runtime_cap),
                             (required, given, beyond))
            self.assertEqual('runtime cap' in found.text, beyond)
        add(ClassifierTests, f'delay_remedy_{required}', capped)
    for seed in range(12):
        def never_a_boost(self, seed=seed):
            """Whatever the room, only cuts within the runtime limits and delays from 0 to 20 ms come out."""
            dice = random.Random(seed)
            parts = [delayed(dice.uniform(0, 15)), highpass(dice.uniform(15, 40), dice.uniform(0.5, 1.2))]
            parts += [peak(dice.uniform(25, 900), dice.uniform(2, 9), dice.uniform(-15, 15)) for _ in range(5)]
            parts += [null(dice.uniform(40, 900), dice.uniform(3, 9)), reflected(dice.uniform(0.3, 6), 1.1)]
            found = classify(together(*parts), crossover_hz=80.0, enclosure_type='ported', fb_hz=30.0)
            self.assertTrue(found.anomalies)
            for item in found.anomalies:
                self.assertIn(item.classification, ep.CLASSES)
                self.assertEqual(item.peq is not None, item.classification == ep.CUT_SAFE)
                self.assertTrue(item.peq is None or item.peq.gain_db < 0)
                self.assertTrue(item.remedies or item.kind == 'peak')
            for peq in found.peq_recommendations:
                audio_config_ranges = zip((peq.gain_db, peq.q, peq.freq_hz), ((-12, 0), (0.5, 10), (20, 1000)))
                self.assertTrue(all(low <= value <= high for value, (low, high) in audio_config_ranges))
            for remedy in found.remedies:
                self.assertTrue(remedy.recommended_delay_ms is None or 0 <= remedy.recommended_delay_ms <= 20)
            json.dumps(found.to_dict(), allow_nan=False)
        add(ClassifierTests, f'never_a_boost_{seed}', never_a_boost)


# ---- safety --------------------------------------------------------------------------------------
def boost(gain):
    return {'eq_filters': [{'freq_hz': 100.0, 'q': 4.0, 'gain_db': gain}]}


class SafetyTests(Case):
    def test_defaults_are_safe(self):
        found = ep.audit_safety()
        self.assertEqual([(item.code, item.severity) for item in found], [('SAFETY_BOUNDS_OK', 'PASS')])

    def test_every_violation_is_reported(self):
        found = ep.audit_safety(**boost(3), delay_ms=-1, sub_delay_ms=21, limiter_dbfs=0, sweep_ceiling_dbfs=-6,
                                identify_ceiling_dbfs=-10, play_cap_min=600)
        self.assertEqual([item.code for item in found], [
            'POSITIVE_GAIN_FORBIDDEN', 'UNSAFE_DELAY_OUT_OF_RANGE', 'UNSAFE_DELAY_OUT_OF_RANGE',
            'LIMITER_CEILING_OUT_OF_RANGE', 'SWEEP_CEILING_EXCEEDED', 'IDENTIFY_CEILING_EXCEEDED', 'PLAY_CAP_EXCEEDED'])
        self.assertEqual({item.severity for item in found}, {'FAIL'})

    def test_one_boost_among_cuts(self):
        filters = [boost(gain)['eq_filters'][0] for gain in (-6, -3, 0.5, 0)]
        found = ep.audit_safety(eq_filters=filters)
        self.assertEqual([(item.field, item.value) for item in found], [('eq_filters[2].gain_db', 0.5)])

    def test_a_tiny_boost_is_not_rounded_away(self):
        self.assertEqual(ep.audit_safety(**boost(1e-9))[0].to_dict()['value'], 1e-9)

    def test_malformed_filters(self):
        good = boost(-3)['eq_filters'][0]
        for value in (None, {}, 'x', [None], [[]], [{}], [{**good, 'extra': 1}], [{'freq_hz': 100, 'q': 4}],
                      [{**good, 'freq_hz': 19}], [{**good, 'q': 0}], [{**good, 'q': NAN}], [good] * 17):
            self.refused('eq_filters', ep.audit_safety, eq_filters=value)

    def test_unknown_setting(self):
        self.refused("'gain_db': is not a known", ep.audit_safety, gain_db=3, code='unknown_field')


SAFETY = {
    'POSITIVE_GAIN_FORBIDDEN': (boost, (0.0, -0.0, 0, -0.1, -12.0, -60), (1e-9, 0.1, 6, 6.0, 40.0)),
    'LIMITER_CEILING_OUT_OF_RANGE': (lambda value: {'limiter_dbfs': value}, (-12.0, -12, -6.0, -1, -0.1),
                                     (-12.0001, -20, -0.0999, 0.0, 0, 3.0)),
    'SWEEP_CEILING_EXCEEDED': (lambda value: {'sweep_ceiling_dbfs': value}, (-12.0, -12, -30.5), (-11.999, -6, 0, 3)),
    'IDENTIFY_CEILING_EXCEEDED': (lambda value: {'identify_ceiling_dbfs': value}, (-20.0, -20, -40.5),
                                  (-19.999, -12, 0, 1)),
    'PLAY_CAP_EXCEEDED': (lambda value: {'play_cap_min': value}, (240.0, 240, 0.5, 90), (240.001, 241, 0, 0.0, -5)),
}
DELAY_NAMES = ('delay_ms', 'sub_delay_ms', 'main_delay_ms', 'left_surround_delay_ms')


def _add_safety_tests():
    cases = dict(SAFETY)
    rows = [(code, code.lower(), make, good, bad) for code, (make, good, bad) in cases.items()]
    rows += [('UNSAFE_DELAY_OUT_OF_RANGE', name, lambda value, name=name: {name: value}, (0.0, -0.0, 0, 7.3, 20.0, 20),
              (-1e-9, -1, 20.0001, 21, 500.0)) for name in DELAY_NAMES]
    for code, label, make, good, bad in rows:
        for index, value in enumerate(good):
            def allowed(self, make=make, value=value):
                report = ep.analyze_excess_phase(payload(**make(value)))
                self.assertEqual((report.verdict, report.ok, report.safety[0].code), ('PASS', True, 'SAFETY_BOUNDS_OK'))
            add(SafetyTests, f'{label}_allows_{index}_{value}', allowed)
        for index, value in enumerate(bad):
            def forbidden(self, make=make, value=value, code=code):
                report = ep.analyze_excess_phase(payload(**make(value)))
                self.assertEqual((report.verdict, report.ok), ('FAIL', False))
                self.assertEqual([(item.code, item.value) for item in report.safety], [(code, value)])
            add(SafetyTests, f'{label}_forbids_{index}_{value}', forbidden)
        for name, value in NOT_NUMBERS.items():
            add(SafetyTests, f'{label}_refuses_{name}', lambda self, make=make, v=value: self.refused(
                '', ep.analyze_excess_phase, payload(**make(v))))


# ---- payload -------------------------------------------------------------------------------------
class PayloadTests(Case):
    def test_points_are_like_lists(self):
        lists = payload(peak(100.0, 3.0, 9.0))
        rows = list(zip(*(lists[name] for name in ep.CURVE_FIELDS)))
        wanted = ep.analyze_excess_phase(lists).to_dict()
        for points in (rows, [list(row) for row in rows], [dict(zip(ep.CURVE_FIELDS, row)) for row in rows]):
            self.assertEqual(ep.analyze_excess_phase({'points': points}).to_dict(), wanted)

    def test_the_payload_is_not_changed(self):
        given = ep.preset_payload('positive_eq_boost_fail')
        before = json.dumps(given)
        ep.analyze_excess_phase(given)
        self.assertEqual(json.dumps(given), before)

    def test_no_object(self):
        for value in (None, [], 'x', 1, True):
            self.refused('input:', ep.analyze_excess_phase, value)

    def test_missing_curves(self):
        for name in ep.CURVE_FIELDS:
            given = payload()
            del given[name]
            self.refused('input: needs points', ep.analyze_excess_phase, given)
        self.refused('input: needs points', ep.analyze_excess_phase, {})

    def test_both_forms(self):
        self.refused('input: has both', ep.analyze_excess_phase, payload(points=[[20, 0, 0]]))

    def test_bad_points(self):
        for value in ([], None, {}, 'x', [1], [[1, 2]], [[20, 0, 0, 0]], [{'freq_hz': 20}], [None]):
            self.refused('points', ep.analyze_excess_phase, {'points': value})

    def test_unknown_field(self):
        self.refused("'gain'", ep.analyze_excess_phase, payload(gain=1), code='unknown_field')

    def test_names_that_are_no_text(self):
        self.refused('input: all names', ep.analyze_excess_phase, {**payload(), 1: 2})

    def test_label(self):
        self.assertEqual(ep.analyze_excess_phase(payload(name='left seat')).name, 'left seat')
        for value in ('', 'x' * 65, 'a\nb', '\x1b[31m', 1, True, 'caf\u00e9'):
            self.refused('name:', ep.analyze_excess_phase, payload(name=value))

    def test_unequal_lengths(self):
        for name in ('mag_db', 'phase_deg'):
            given = payload()
            given[name] = given[name][:-1]
            self.refused(name + ':', ep.analyze_excess_phase, given)

    def test_number_of_points(self):
        self.refused('freq_hz: must have at least 16', ep.decompose_phase, GRID[:15], [0.0] * 15, [0.0] * 15)
        ep.decompose_phase(log_grid(3)[:16], [0.0] * 16, [0.0] * 16)
        many = ep.MAX_POINTS + 1
        self.refused('freq_hz:', ep.decompose_phase, [20 + k for k in range(many)], [0] * many, [0] * many,
                     code='too_large')
        self.refused('points:', ep.analyze_excess_phase, {'points': [[20, 0, 0]] * many}, code='too_large')

    def test_order(self):
        flat = [0.0] * len(GRID)
        for freqs in (GRID[::-1], [GRID[0], *GRID[:-1]], [*GRID[:5], GRID[7], GRID[6], GRID[5], *GRID[8:]]):
            self.refused('freq_hz[', ep.decompose_phase, freqs, flat, flat)

    def test_equal_and_nearly_equal_frequencies(self):
        """Two floats that differ can still have the same logarithm, which was a division by zero."""
        for index in (1, 5, 40, len(GRID) - 1):
            below = GRID[index - 1]
            for value, reason in ((below, 'must be above'), (math.nextafter(below, INF), 'is too close'),
                                  (below * (1 + 1e-7), 'is too close')):
                given = {**payload(), **dict(zip(ep.CURVE_FIELDS, measured(delayed(1.0))))}
                given['freq_hz'][index] = value
                self.refused(f'freq_hz[{index}]: {reason}', ep.analyze_excess_phase, given)
                rows = [list(row) for row in zip(*(given[name] for name in ep.CURVE_FIELDS))]
                self.refused(f'freq_hz[{index}]: {reason}', ep.analyze_excess_phase, {'points': rows})
        freqs = list(GRID)
        freqs[5] = freqs[4] * (1 + 2e-6)
        json.dumps(split(delayed(1.0), freqs).to_dict(), allow_nan=False)

    def test_bad_numbers_inside_points(self):
        rows = [list(row) for row in zip(*(payload()[name] for name in ep.CURVE_FIELDS))]
        for column, field in enumerate(ep.CURVE_FIELDS):
            for bad in NOT_NUMBERS.values():
                changed = [list(row) for row in rows]
                changed[4][column] = bad
                for points in (changed, [dict(zip(ep.CURVE_FIELDS, row)) for row in changed]):
                    self.refused(f'{field}[4]:', ep.analyze_excess_phase, {'points': points})

    def test_bad_numbers_inside_filters(self):
        for field in ('freq_hz', 'q', 'gain_db'):
            for bad in NOT_NUMBERS.values():
                item = {**boost(-3)['eq_filters'][0], field: bad}
                self.refused(f'eq_filters[1].{field}:', ep.analyze_excess_phase,
                             payload(eq_filters=[boost(-3)['eq_filters'][0], item]))

    def test_band(self):
        flat = [0.0] * 20
        for freqs in ([19.9, *range(21, 40)], [0, *range(21, 40)], [-5, *range(21, 40)], [*range(20, 39), 20001]):
            self.refused('freq_hz[', ep.decompose_phase, freqs, flat, flat)

    def test_span(self):
        self.refused('freq_hz: must span', ep.decompose_phase, [100 + k for k in range(20)], [0.0] * 20, [0.0] * 20)

    def test_level_and_phase_limits(self):
        for name, value in (('mag_db', 201), ('mag_db', -201), ('phase_deg', 2e7)):
            given = payload()
            given[name][3] = value
            self.refused(f'{name}[3]:', ep.analyze_excess_phase, given)

    def test_deep_objects(self):
        deep = []
        for _ in range(100_000):
            deep = [deep]
        for given in (payload(eq_filters=deep), payload(name=deep), {'points': deep}):
            self.refused('input: is nested deeper', ep.analyze_excess_phase, given, code='too_large')
        while deep:                         # taken apart here, as freeing it at once is recursive too
            deep = deep.pop()

    def test_an_object_that_holds_itself(self):
        loop = []
        loop.append(loop)
        self.refused('input:', ep.analyze_excess_phase, payload(eq_filters=loop), code='too_large')

    def test_an_object_that_grows_with_its_depth(self):
        wide = [0] * 10
        for _ in range(12):
            wide = [wide] * 10
        self.refused('input: has more than', ep.analyze_excess_phase, payload(eq_filters=wide), code='too_large')


class JsonTests(Case):
    def test_good(self):
        for text in ('{"a": [1, 2.5, "x"]}', b'{"a": [1, 2.5, "x"]}', b'\xef\xbb\xbf{"a": [1, 2.5, "x"]}'):
            self.assertEqual(ep.parse_json(text), {'a': [1, 2.5, 'x']})

    def test_depth_limit(self):
        for depth, good in ((ep.MAX_JSON_DEPTH, True), (ep.MAX_JSON_DEPTH + 1, False), (100_000, False)):
            for left, right in (('[', ']'), ('{"a":', '}')):
                text = '{"a":' + left * (depth - 1) + '1' + right * (depth - 1) + '}'
                if good:
                    ep.parse_json(text)
                else:
                    self.refused('input: is nested deeper', ep.parse_json, text, code='too_large')

    def test_brackets_in_texts_are_no_depth(self):
        self.assertEqual(ep.parse_json(json.dumps({'a': '[' * 100 + '"\\' + '{' * 100})),
                         {'a': '[' * 100 + '"\\' + '{' * 100})

    def test_size_limit(self):
        for extra, good in ((0, True), (1, False)):
            text = '{"a": 1}'.ljust(ep.MAX_JSON_BYTES + extra)
            if good:
                self.assertEqual(ep.parse_json(text), {'a': 1})
            else:
                self.refused('input: is larger', ep.parse_json, text, code='too_large')

    def test_size_is_counted_in_bytes(self):
        self.refused('input: is larger', ep.parse_json, '{"a": "' + '\u20ac' * 400_000 + '"}', code='too_large')

    def test_an_overflowing_literal_is_caught_later(self):
        self.refused('delay_ms:', ep.analyze_excess_phase, {**payload(), **ep.parse_json('{"delay_ms": 1e999}')})


def _add_payload_tests():
    for field in ep.CURVE_FIELDS:
        for name, bad in NOT_NUMBERS.items():
            def refuses(self, field=field, bad=bad):
                given = payload()
                given[field][4] = bad
                self.refused(f'{field}[4]:', ep.analyze_excess_phase, given)
            add(PayloadTests, f'{field}_refuses_{name}', refuses)
        for name, bad in {'none': None, 'text': 'abc', 'number': 1.0, 'dict': {}, 'empty': []}.items():
            add(PayloadTests, f'{field}_as_{name}', lambda self, f=field, b=bad: self.refused(
                f + ':', ep.analyze_excess_phase, payload(**{f: b})))
    for name, text in {
            'empty': '', 'cut_off': '{"a": 1', 'nan': '{"a": NaN}', 'infinity': '{"a": Infinity}',
            'minus_infinity': '{"a": -Infinity}', 'twice': '{"a": 1, "a": 2}', 'list': '[1]', 'number': '1',
            'null': 'null', 'text': '"a"', 'trailing': '{} x', 'no_utf8': b'{"a": "\xff"}', 'surrogate': '{"\ud800": 1}',
            'long_int': '{"a": ' + '9' * 5000 + '}', 'closed_too_often': '{}' + ']' * 9, 'object': {}, 'none': None,
            }.items():
        add(JsonTests, f'refuses_{name}', lambda self, t=text: self.refused('input:', ep.parse_json, t))


# ---- presets and command line --------------------------------------------------------------------
class PresetTests(Case):
    def test_the_list(self):
        self.assertEqual(set(ep.PRESETS), set(EXPECTED))
        self.assertGreaterEqual(len(ep.list_presets()), 8)

    def test_unknown(self):
        for name in ('', 'x', None, 1, [], True):
            self.refused('preset:', ep.preset_payload, name)

    def test_payloads_are_new_every_time(self):
        ep.preset_payload('positive_eq_boost_fail')['eq_filters'][0]['gain_db'] = -99
        ep.preset_payload('positive_eq_boost_fail')['mag_db'][0] = -99
        self.assertEqual(ep.preset_payload('positive_eq_boost_fail')['eq_filters'][0]['gain_db'], 6.0)
        self.assertNotEqual(ep.preset_payload('positive_eq_boost_fail')['mag_db'][0], -99)

    def test_the_garage_modes_are_found(self):
        cuts = preset_report('concrete_garage_modal_peak_eq_safe').eligibility.peq_recommendations
        self.assertEqual(len(cuts), 3)
        for cut, freq in zip(cuts, (34, 57, 88)):
            self.assertAlmostEqual(cut.freq_hz, freq, delta=1)
            self.assertLess(cut.gain_db, -3)

    def test_the_wall_is_found_where_it_is(self):
        found = next(item for item in preset_report('sbir_wall_null_excess_phase_warn').eligibility.anomalies
                     if item.classification == ep.DO_NOT_EQ)
        self.assertAlmostEqual(found.remedies[0].boundary_distance_m, 0.9, delta=0.1)

    def test_the_late_subwoofer_is_measured(self):
        found = preset_report('misaligned_sub_crossover_excess_gd_warn').eligibility.remedies[0]
        self.assertAlmostEqual(found.recommended_delay_ms, 9.0, delta=0.3)

    def test_more_than_the_runtime_takes(self):
        found = preset_report('excessive_delay_fail').eligibility.remedies[0]
        self.assertEqual((found.recommended_delay_ms, found.exceeds_runtime_cap), (20.0, True))

    def test_codes(self):
        for name, code in (('positive_eq_boost_fail', 'POSITIVE_GAIN_FORBIDDEN'),
                           ('excessive_delay_fail', 'UNSAFE_DELAY_OUT_OF_RANGE')):
            self.assertEqual([item.code for item in preset_report(name).safety], [code])


def _add_preset_tests():
    for name, (verdict, classes, status) in EXPECTED.items():
        def judged(self, name=name, verdict=verdict, classes=classes):
            report = preset_report(name)
            self.assertEqual((report.verdict, report.ok), (verdict, verdict != 'FAIL'))
            self.assertEqual({item.classification for item in report.eligibility.anomalies}, classes)

        def described(self, name=name, verdict=verdict, classes=classes):
            found = next(item for item in ep.list_presets() if item['name'] == name)
            self.assertEqual(found['expected_verdict'], verdict)
            self.assertTrue(found['expected_class'] in classes if classes else found['expected_class'] is None)
            self.assertTrue(found['description'])

        def flight(self, name=name):
            self.assertAlmostEqual(preset_report(name).decomposition.propagation_delay_ms, ep.PRESETS[name][3],
                                   delta=0.05)

        def only_cuts(self, name=name):
            def gains(value):
                if isinstance(value, dict):
                    for key, item in value.items():
                        if key == 'gain_db':
                            yield item
                        yield from gains(item)
                elif isinstance(value, list):
                    for item in value:
                        yield from gains(item)
            self.assertTrue(all(gain <= 0 for gain in gains(preset_report(name).to_dict()['eligibility'])))

        def repeatable(self, name=name):
            self.assertEqual(ep.analyze_excess_phase(ep.preset_payload(name)).to_dict(), preset_report(name).to_dict())

        def through_json(self, name=name):
            again = ep.parse_json(json.dumps(ep.preset_payload(name)))
            self.assertEqual(ep.analyze_excess_phase(again).to_dict(), preset_report(name).to_dict())
        for label, test in (('judged', judged), ('described', described), ('flight', flight), ('only_cuts', only_cuts),
                            ('repeatable', repeatable), ('through_json', through_json)):
            add(PresetTests, f'{label}_{name}', test)
        for command in COMMANDS:
            def as_text(self, name=name, command=command, verdict=verdict, status=status, classes=classes):
                code, out, err = cached_main(command, '--preset', name)
                self.assertEqual((code, err), (status, ''))
                self.assertTrue(out.isascii())
                self.assertIn(f': {verdict}', out.splitlines()[0])
                for part in (name, 'Safety:', 'Read-only', *classes):
                    self.assertIn(part, out)
                self.assertEqual('limit ms' in out, command == 'analyze')

            def as_json(self, name=name, command=command, verdict=verdict, status=status):
                code, out, err = cached_main(command, '--preset', name, '--json')
                self.assertEqual((code, err), (status, ''))
                found = json.loads(out, parse_constant=self.fail)
                self.assertEqual((found['verdict'], found['ok'], found['applied'], found['name']),
                                 (verdict, not status, False, name))
                self.assertEqual('curves' in found, command == 'analyze')
            add(CommandLineTests, f'{command}_{name}', as_text)
            add(CommandLineTests, f'{command}_{name}_json', as_json)


class CommandLineTests(Case):
    def bad(self, *argv):
        """The one line on stderr of a refusal."""
        code, out, err = cached_main(*argv)
        self.assertEqual((code, err.count('\n')), (2, 1), err)
        self.assertTrue(err.startswith('error: '), err)
        if '--json' in argv:
            found = json.loads(out)
            self.assertFalse(found['ok'])
            self.assertEqual(err, f"error: {found['error']['message']}\n")
        else:
            self.assertEqual(out, '')
        return err

    def file(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'measurement.json'
        path.write_bytes(data if type(data) is bytes else json.dumps(data).encode())
        return str(path)

    def from_stdin(self, data, *argv):
        with mock.patch.object(ep.sys, 'stdin', io.TextIOWrapper(io.BytesIO(data))):
            return cached_main.__wrapped__(*argv, '--input', '-')

    def test_all(self):
        for command in COMMANDS:
            code, out, err = cached_main(command, '--all')
            self.assertEqual((code, err), (1, ''))
            for name in EXPECTED:
                self.assertIn(name, out)

    def test_all_as_json(self):
        for command in COMMANDS:
            code, out, _ = cached_main(command, '--all', '--json')
            found = json.loads(out)
            self.assertEqual((code, found['ok']), (1, False))
            self.assertEqual({item['name']: item['verdict'] for item in found['reports']},
                             {name: item[0] for name, item in EXPECTED.items()})

    def test_curves_have_all_parts(self):
        found = json.loads(cached_main('analyze', '--preset', 'clean_sealed_room_min_phase', '--json')[1])
        curves = {name: value for name, value in found['curves'].items() if type(value) is list}
        self.assertEqual(set(curves), {'freq_hz', 'mag_db', 'phi_total_deg', 'phi_min_deg', 'phi_excess_deg',
                                       'tau_total_ms', 'tau_min_ms', 'tau_excess_ms', 'threshold_ms'})
        self.assertEqual({len(value) for value in curves.values()}, {found['summary']['points']})
        self.assertEqual(set(found['audibility']), {'excess', 'total'})

    def test_input_file(self):
        for command in COMMANDS:
            for name in ('sbir_wall_null_excess_phase_warn', 'positive_eq_boost_fail'):
                code, out, _ = cached_main(command, '--input', self.file(ep.preset_payload(name)), '--json')
                self.assertEqual(code, EXPECTED[name][2])
                self.assertEqual(out, cached_main(command, '--preset', name, '--json')[1])

    def test_stdin(self):
        for command in COMMANDS:
            code, out, err = self.from_stdin(json.dumps(ep.preset_payload('excessive_delay_fail')).encode(), command)
            self.assertEqual((code, out, err), cached_main(command, '--preset', 'excessive_delay_fail'))

    def test_stdin_that_is_closed(self):
        with mock.patch.object(ep.sys, 'stdin', None):
            self.assertEqual(cached_main.__wrapped__('analyze', '--input', '-')[0], 2)

    def test_bad_input(self):
        for data in (b'', b'{', b'[]', b'{"a": NaN}', b'\xff', b'[' * 100_000, b' ' * (ep.MAX_JSON_BYTES + 1),
                     b'{"points": []}'):
            path = self.file(data)
            for command in COMMANDS:
                self.bad(command, '--input', path)
                self.bad(command, '--input', path, '--json')
                self.assertEqual(self.from_stdin(data, command)[0], 2)

    def test_input_that_cannot_be_read(self):
        for path in ('missing/file.json', str(ROOT), 'a\0b'):
            self.assertIn('input:', self.bad('analyze', '--input', path))

    def test_an_error_does_not_show_the_path(self):
        self.assertNotIn('missing', self.bad('analyze', '--input', 'missing/file.json'))

    def test_overrides(self):
        clean = ('analyze', '--preset', 'clean_sealed_room_min_phase', '--json')
        for argv, code in ((('--delay-ms', '20.5'), 'UNSAFE_DELAY_OUT_OF_RANGE'),
                           (('--sub-delay-ms', '-1'), 'UNSAFE_DELAY_OUT_OF_RANGE'),
                           (('--main-delay-ms', '21'), 'UNSAFE_DELAY_OUT_OF_RANGE'),
                           (('--limiter-dbfs', '0'), 'LIMITER_CEILING_OUT_OF_RANGE'),
                           (('--limiter-dbfs', '-13'), 'LIMITER_CEILING_OUT_OF_RANGE'),
                           (('--sweep-ceiling-dbfs', '-6'), 'SWEEP_CEILING_EXCEEDED'),
                           (('--identify-ceiling-dbfs', '-12'), 'IDENTIFY_CEILING_EXCEEDED'),
                           (('--play-cap-min', '241'), 'PLAY_CAP_EXCEEDED'),
                           (('--play-cap-min', '0'), 'PLAY_CAP_EXCEEDED'),
                           (('--peq', '45:4:3'), 'POSITIVE_GAIN_FORBIDDEN')):
            for command in COMMANDS:
                status, out, err = cached_main(command, *clean[1:], *argv)
                self.assertEqual((status, err, json.loads(out)['findings'][0]['code']), (1, '', code), argv)

    def test_every_bound_itself_is_safe_and_the_next_number_is_not(self):
        for option, good, bad in (
                ('--delay-ms', '0', -1e-9), ('--delay-ms', '20', math.nextafter(20, INF)),
                ('--sub-delay-ms', '20', math.nextafter(20, INF)), ('--main-delay-ms', '20', math.nextafter(20, INF)),
                ('--limiter-dbfs', '-12', math.nextafter(-12, -INF)), ('--limiter-dbfs', '-0.1', math.nextafter(-0.1, 0)),
                ('--sweep-ceiling-dbfs', '-12', math.nextafter(-12, 0)),
                ('--identify-ceiling-dbfs', '-20', math.nextafter(-20, 0)),
                ('--play-cap-min', '240', math.nextafter(240, INF)), ('--play-cap-min', '1e-9', 0.0),
                ('--peq', '45:4:0', '45:4:5e-324')):
            for value, status in ((good, 0), (bad if type(bad) is str else f'{bad:.20f}', 1)):
                self.assertEqual(cached_main('eligibility', '--preset', 'clean_sealed_room_min_phase',
                                             f'{option}={value}')[0], status, (option, value))

    def test_hostile_files(self):
        """Status 2 and one line on stderr, from a file with bad parts anywhere."""
        text = json.dumps(payload(name='x', delay_ms=1, eq_filters=boost(-3)['eq_filters']))
        cases = [text.replace('"delay_ms": 1', f'"delay_ms": {bad}') for bad in
                 ('NaN', 'Infinity', '-Infinity', 'true', 'false', '1e999', 'null', '"1"')]
        cases += [text.replace('"gain_db": -3', f'"gain_db": {bad}') for bad in ('NaN', '-Infinity', 'true', '-1e999')]
        cases += [text.replace('"name": "x"', '"name": ' + left * 2000 + '1' + right * 2000)
                  for left, right in (('[', ']'), ('{"a":', '}'))]
        cases.append(text.ljust(ep.MAX_JSON_BYTES + 1))
        for case in cases:
            self.assertNotEqual(case, text)
            path = self.file(case.encode())
            for command in COMMANDS:
                self.bad(command, '--input', path)
                self.bad(command, '--input', path, '--json')

    def test_safe_overrides(self):
        code, out, _ = cached_main('analyze', '--preset', 'positive_eq_boost_fail', '--peq', '177:2:-4', '--delay-ms',
                                   '20', '--limiter-dbfs', '-12', '--play-cap-min', '240', '--json')
        self.assertEqual((code, json.loads(out)['verdict']), (0, 'WARN'))

    def test_context_overrides(self):
        out = cached_main('eligibility', '--preset', 'misaligned_sub_crossover_excess_gd_warn', '--crossover-hz', '300',
                          '--json')[1]
        self.assertEqual(json.loads(out)['summary']['counts'][ep.CROSSOVER_WARN], 0)
        out = cached_main('eligibility', '--preset', 'ported_sub_high_gd_28hz_warn', '--enclosure-type', 'sealed',
                          '--json')[1]
        self.assertEqual(json.loads(out)['verdict'], 'PASS')

    def test_keep_the_time_of_flight(self):
        out = cached_main('analyze', '--preset', 'clean_sealed_room_min_phase', '--keep-propagation-delay', '--json')[1]
        found = json.loads(out)
        self.assertFalse(found['summary']['propagation_delay_removed'])
        self.assertAlmostEqual(found['curves']['tau_excess_ms'][-50], 2.9, delta=0.05)
        self.assertEqual(found['verdict'], 'PASS')

    def test_thresholds(self):
        code, out, err = cached_main('thresholds')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(len(out.splitlines()), len(ep.REFERENCE_HZ) + 2)

    def test_thresholds_as_json(self):
        found = json.loads(cached_main('thresholds', '--json')[1])['thresholds']
        self.assertEqual([item['freq_hz'] for item in found], list(ep.REFERENCE_HZ))
        self.assertEqual((found[0]['threshold_ms'], found[-1]['threshold_ms']), (20.0, 2.0))

    def test_threshold_at_one_frequency(self):
        found = json.loads(cached_main('thresholds', '--freq', '100', '--json')[1])['thresholds']
        self.assertEqual(found, [{'freq_hz': 100.0, 'threshold_ms': 6.5, 'cycles': 0.65}])
        self.assertIn('6.50', cached_main('thresholds', '--freq', '100')[1])

    def test_bad_thresholds(self):
        for value in ('0', '19.9', '20001', 'nan', 'inf', 'low'):
            self.assertIn('freq', self.bad('thresholds', '--freq', value))
            self.bad('thresholds', '--freq', value, '--json')

    def test_presets(self):
        code, out, err = cached_main('presets')
        self.assertEqual((code, err), (0, ''))
        for name in EXPECTED:
            self.assertIn(name, out)

    def test_presets_as_json(self):
        self.assertEqual(json.loads(cached_main('presets', '--json')[1])['presets'], ep.list_presets())

    def test_wrong_arguments(self):
        preset = ('--preset', 'clean_sealed_room_min_phase')
        for argv in ((), ('unknown',), ('analyze',), ('eligibility',), ('analyze', '--preset'),
                     ('analyze', '--preset', 'unknown'), ('analyze', *preset, '--all'),
                     ('analyze', *preset, '--input', '-'), ('analyze', *preset, '--boost', '3'),
                     ('analyze', *preset, '--delay', '3'), ('analyze', *preset, '--delay-ms', 'x'),
                     ('analyze', *preset, '--delay-ms', 'nan'), ('analyze', *preset, '--limiter-dbfs', 'inf'),
                     ('analyze', *preset, '--peq', '45'), ('analyze', *preset, '--peq', '45:4:nan'),
                     ('analyze', *preset, '--enclosure-type', 'horn'), ('presets', 'x'), ('thresholds', '--all'),
                     ('analyze', *preset, '--enclosure-type', 'ported')):
            self.bad(*argv)
            self.bad(*argv, '--json')

    def test_foreign_text_stays_on_one_ascii_line(self):
        self.assertTrue(self.bad('analyze', '--preset', 'a', 'two\nlines\u20ac').isascii())

    def test_help(self):
        for argv in (('--help',), *((name, '--help') for name in ('analyze', 'eligibility', 'thresholds', 'presets'))):
            code, out, err = cached_main(*argv)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('usage:', out)

    def test_as_a_module(self):
        for argv, code in ((('presets',), 0), (('eligibility', '--preset', 'positive_eq_boost_fail'), 1)):
            done = module(*argv)
            self.assertEqual((done.returncode, done.stderr), (code, ''))
        done = module('analyze', '--input', '-', input='[' * 200_000)
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: input: is nested deeper'))


class ClosedPipeTests(Case):
    """A reader that has left: no traceback, nothing on stderr, and the verdict still counts."""

    CASES = {
        **{f'{command}_{label}': ((command, *argv), code) for command in COMMANDS for label, argv, code in (
            ('pass', ('--preset', 'clean_sealed_room_min_phase'), 0),
            ('warn', ('--preset', 'sbir_wall_null_excess_phase_warn'), 0),
            ('fail', ('--preset', 'positive_eq_boost_fail'), 1),
            ('fail_json', ('--preset', 'excessive_delay_fail', '--json'), 1),
            ('all', ('--all',), 1), ('all_json', ('--all', '--json'), 1),
            ('unknown_json', ('--preset', 'unknown', '--json'), 2), ('usage_json', ('--json',), 2),
            ('help', ('--help',), 0))},
        'thresholds': (('thresholds',), 0), 'thresholds_json': (('thresholds', '--json'), 0),
        'thresholds_bad_json': (('thresholds', '--freq', '1', '--json'), 2), 'thresholds_help': (
            ('thresholds', '--help'), 0),
        'presets': (('presets',), 0), 'presets_json': (('presets', '--json'), 0), 'presets_help': (
            ('presets', '--help'), 0), 'help': (('--help',), 0)}

    def test_a_reader_that_takes_one_line(self):
        """Like head -n 1: the output is larger than the pipe, so the writer is stopped in the middle."""
        for name, code in (('clean_sealed_room_min_phase', 0), ('positive_eq_boost_fail', 1)):
            with subprocess.Popen([sys.executable, '-B', '-m', 'garage_audio.excess_phase_engine', 'analyze',
                                   '--preset', name, '--json'], cwd=ROOT, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as child:
                self.assertEqual(child.stdout.readline(), b'{\n')
                child.stdout.close()
                self.assertEqual((child.stderr.read(), child.wait(60)), (b'', code))

    def test_an_error_without_json_is_still_told(self):
        """It goes to stderr only, so a closed stdout does not matter."""
        read, write = os.pipe()
        os.close(read)
        try:
            done = module('analyze', '--preset', 'unknown', capture_output=False, stdout=write, stderr=subprocess.PIPE)
        finally:
            os.close(write)
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1))

    def test_a_reader_that_left_both_streams(self):
        """Like 2>&1 | head: an error that nobody reads still ends with status 2."""
        for argv, code in ((('analyze', '--preset', 'unknown'), 2), (('analyze', '--preset', 'unknown', '--json'), 2),
                           (('eligibility',), 2), (('thresholds', '--freq', 'nan'), 2), (('presets', 'x'), 2), ((), 2),
                           (('eligibility', '--preset', 'positive_eq_boost_fail'), 1), (('--help',), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = module(*argv, capture_output=False, stdout=write, stderr=write)
            finally:
                os.close(write)
            self.assertEqual(done.returncode, code, argv)

    def test_no_stderr_at_all(self):
        """The message must not end up in stdout instead."""
        out = io.StringIO()
        with mock.patch.object(ep.sys, 'stderr', None), contextlib.redirect_stdout(out):
            self.assertEqual(ep.main(['analyze', '--preset', 'unknown']), 2)
        self.assertEqual(out.getvalue(), '')

    def test_no_stdout_at_all(self):
        for name, code in (('clean_sealed_room_min_phase', 0), ('positive_eq_boost_fail', 1)):
            with mock.patch.object(ep.sys, 'stdout', None):
                self.assertEqual(ep.main(['eligibility', '--preset', name]), code)


def _add_closed_pipe_tests():
    for name, (argv, code) in ClosedPipeTests.CASES.items():
        def closed(self, argv=argv, code=code):
            read, write = os.pipe()
            os.close(read)
            try:
                done = module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (code, ''))
        add(ClosedPipeTests, name, closed)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_touches_the_system_only_for_a_broken_pipe(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_no_host_values(self):
        for text in (self.TEXT, json.dumps(ep.list_presets())):
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen(self):
        found = [value for value in vars(ep).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 8)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'excess_phase_engine.py'"), 1)


_add_unwrap_tests()
_add_propagation_tests()
_add_minimum_phase_tests()
_add_excess_tests()
_add_decomposition_tests()
_add_threshold_tests()
_add_classifier_tests()
_add_safety_tests()
_add_payload_tests()
_add_preset_tests()
_add_closed_pipe_tests()


if __name__ == '__main__':
    unittest.main()
