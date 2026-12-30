"""The FIR filter engine: transforms, windows, designs, judgements, CamillaDSP output, JSON input and command line.

Synthetic only: nothing here opens a device or a network socket. The transforms are compared with a direct sum, the
Bessel function with its integral, and the emitted YAML is read back with the reader of examples/dsp-linter. Run it with
PYTHONPATH=. python3 -B tests/fir_filter_engine.py.
"""
import ast
import cmath
import contextlib
from concurrent.futures import ThreadPoolExecutor
import dataclasses
import functools
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import fir_filter_engine as fir

MODULE = ROOT / 'garage_audio/fir_filter_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'empty': '',
               'list': [80], 'dict': {}, 'complex': 1j, 'bytes': b'80', 'huge': 10 ** 400}
VERDICTS = {'linear_phase_2k_tweeter_hpf_safe': ('PASS', ()), 'min_phase_80hz_sub_lpf_safe': ('PASS', ()),
            'low_latency_tv_fir_safe': ('PASS', ()),
            'high_taps_preringing_warn': ('WARN', ('FIR_PRERINGING_AUDIBLE_WARN',)),
            'lip_sync_latency_exceeded_warn': ('WARN', ('FIR_LATENCY_BUDGET_EXCEEDED',)),
            'too_few_taps_40hz_warn': ('WARN', ('FIR_TAPS_INSUFFICIENT_LOW_FREQ',)),
            'positive_passband_boost_fail': ('FAIL', ('FIR_POSITIVE_GAIN_FORBIDDEN',)),
            'unsafe_tweeter_hpf_fail': ('FAIL', ('UNSAFE_TWEETER_HPF_FAIL',)),
            'unsafe_ported_subsonic_fail': ('FAIL', ('UNSAFE_PORTED_SUBSONIC_FAIL',))}
METRICS = {'num_taps', 'fft_size', 'max_gain_db', 'max_gain_hz', 'audio_band_max_db', 'audio_band_min_db',
           'main_peak_index', 'group_delay_ms', 'total_latency_ms', 'pre_ringing_energy_ratio', 'pre_ringing_energy_db',
           'pre_ringing_duration_ms', 'freq_resolution_hz', 'phase_type', 'partition_size', 'num_partitions',
           'est_mflops', 'est_cpu_pct_rpi4', 'est_memory_kb'}
# Values that are not the default, for each kind of filter.
KINDS = {'lowpass': {'cutoff_hz': 1000.0}, 'highpass': {'cutoff_hz': 2000.0},
         'bandpass': {'cutoff_hz': 1000.0, 'high_cutoff_hz': 5000.0},
         'cut_only_shelf': {'cutoff_hz': 1000.0, 'gain_db': -9.0}}
HIGHPASS = {'filter_type': 'highpass', 'cutoff_hz': 2000.0}
SHORT = {**HIGHPASS, 'num_taps': 63}


CHECK_DESIGN = fir.check_design             # some tests replace the one of the module


@functools.lru_cache(maxsize=None)
def _made(items):
    return CHECK_DESIGN(**dict(items))


def design(preset=None, **values):
    """A design, made once: it cannot be changed."""
    return _made(tuple(sorted({**values, **({'preset': preset} if preset else {})}.items())))


def matrix(kind, window, phase):
    return design(filter_type=kind, window=window, phase=phase, num_taps=255, **KINDS[kind])


def direct(values, size):
    """The transform by its definition."""
    return [sum(value * cmath.exp(-2j * math.pi * index * number / size) for index, value in enumerate(values))
            for number in range(size)]


def noise(count, seed=7):
    source = random.Random(seed)
    return [source.uniform(-1, 1) for _ in range(count)]


def codes(judged):
    return {item.code for item in judged.findings}


def by_code(judged, code):
    return next(item for item in judged.findings if item.code == code)


@functools.lru_cache(maxsize=None)
def yaml_reader():
    spec = importlib.util.spec_from_file_location('lint_dsp_config', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **values):
        with self.assertRaises(fir.FIRFilterEngineError) as caught:
            function(*args, **values)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        return caught.exception

    def near(self, found, wanted, delta=1e-9):
        self.assertEqual(len(found), len(wanted))
        self.assertLessEqual(max(abs(a - b) for a, b in zip(found, wanted)), delta)


def add(case, name, function, *args):
    """A test method that calls ``function(self, *args)``."""
    def test(self):
        function(self, *args)
    assert not hasattr(case, 'test_' + name), name
    test.__name__ = 'test_' + name
    setattr(case, test.__name__, test)


# ---- transforms ----------------------------------------------------------------------------------
class TransformTests(Case):
    def test_impulse_is_flat(self):
        self.near(fir.fft([1.0] + [0.0] * 15), [1] * 16)

    def test_late_impulse_only_turns_the_phase(self):
        self.near([abs(value) for value in fir.fft([0, 0, 0, 1, 0, 0, 0, 0])], [1] * 8)

    def test_constant_is_only_at_zero(self):
        self.near(fir.fft([1.0] * 32), [32] + [0] * 31)

    def test_alternating_is_only_at_half_the_rate(self):
        self.near(fir.fft([1.0, -1.0] * 16), [0] * 16 + [32] + [0] * 15)

    def test_linear(self):
        a, b = noise(64), noise(64, 8)
        wanted = [2 * x - 3 * y for x, y in zip(fir.fft(a), fir.fft(b))]
        self.near(fir.fft([2 * x - 3 * y for x, y in zip(a, b)]), wanted)

    def test_complex_values(self):
        values = [complex(a, b) for a, b in zip(noise(16), noise(16, 9))]
        self.near(fir.fft(values), direct(values, 16))

    def test_product_is_circular_convolution(self):
        a, b = noise(16), noise(16, 8)
        wanted = [sum(a[k] * b[(n - k) % 16] for k in range(16)) for n in range(16)]
        self.near(fir.ifft([x * y for x, y in zip(fir.fft(a), fir.fft(b))]), wanted)

    def test_explicit_size_pads(self):
        self.near(fir.fft([1, 2, 3], 16), direct([1, 2, 3], 16))

    def test_rfft_refuses_complex(self):
        self.refused('values:', fir.rfft, [1j, 0])

    def test_fft_refuses_wrong_sizes(self):
        for size in (3, 2, 0, -4, True, 4.0, '8', 2 * fir.MAX_FFT):
            with self.subTest(size):
                self.refused('size:', fir.fft, [1, 2, 3, 4], size)

    def test_ifft_refuses_another_length(self):
        self.refused('size:', fir.ifft, [1, 2, 3])

    def test_fft_refuses_no_values(self):
        for values in ([], None, 'abcd', 5):
            with self.subTest(values):
                self.refused('values:', fir.fft, values)

    def test_fft_refuses_what_is_no_number(self):
        for value in (NAN, INF, True, '1', None, complex(NAN, 0)):
            with self.subTest(value):
                self.refused('values[1]:', fir.fft, [1.0, value])

    def test_large_transform_is_accurate(self):
        values = noise(4096)
        self.near(fir.ifft(fir.fft(values)), values, 1e-12)


def _definition(self, size):
    values = noise(size)
    self.near(fir.fft(values), direct(values, size), 1e-10 * size)


def _parseval(self, size):
    values = noise(size)
    self.assertAlmostEqual(sum(abs(value) ** 2 for value in fir.fft(values)) / size, sum(v * v for v in values), 9)


def _round_trip(self, size):
    values = noise(size)
    self.near(fir.ifft(fir.fft(values)), values, 1e-12)


def _real(self, size):
    values = noise(size)
    self.near(fir.rfft(values), fir.fft(values)[:size // 2 + 1], 1e-11)


def _padding(self, count):
    size = 1 << (count - 1).bit_length()
    self.near(fir.fft(noise(count)), direct(noise(count), size), 1e-10)


def _tone(self, bin_number):
    values = [math.cos(2 * math.pi * bin_number * index / 64) for index in range(64)]
    levels = [abs(value) for value in fir.rfft(values)]
    self.near(levels, [(64 if bin_number in (0, 32) else 32) if index == bin_number else 0 for index in range(33)])


for size in (1, 2, 4, 8, 16, 64, 128):
    add(TransformTests, f'definition_{size}', _definition, size)
for size in (2, 8, 64, 512, 2048):
    add(TransformTests, f'parseval_{size}', _parseval, size)
    add(TransformTests, f'round_trip_{size}', _round_trip, size)
for size in (1, 2, 4, 8, 32, 256):
    add(TransformTests, f'real_{size}', _real, size)
for size in (3, 5, 7, 12, 33, 100):
    add(TransformTests, f'padding_{size}', _padding, size)
for size in (0, 1, 5, 16, 31, 32):
    add(TransformTests, f'tone_{size}', _tone, size)


# ---- windows -------------------------------------------------------------------------------------
class WindowTests(Case):
    def test_bessel_is_even(self):
        self.assertEqual(fir.bessel_i0(-3.3), fir.bessel_i0(3.3))

    def test_bessel_does_not_overflow(self):
        self.assertTrue(math.isfinite(fir.bessel_i0(700)))

    def test_bessel_refuses(self):
        for value in (*NOT_NUMBERS.values(), None, 701):
            with self.subTest(value):
                self.refused('x:', fir.bessel_i0, value)

    def test_kaiser_without_beta_is_a_rectangle(self):
        self.assertEqual(fir.window_values('kaiser', 9, 0), (1.0,) * 9)

    def test_higher_beta_is_narrower(self):
        levels = [fir.window_values('kaiser', 33, beta)[4] for beta in (0, 2, 5, 9, 14)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_unknown_window(self):
        for value in ('Hann', 'boxcar', '', None, 1, ['hann']):
            with self.subTest(value):
                self.refused('window:', fir.window_values, value, 9)

    def test_wrong_count(self):
        for value in (0, -1, 2.0, True, None, 65537):
            with self.subTest(value):
                self.refused('num_taps:', fir.window_values, 'hann', value)

    def test_wrong_beta(self):
        for value in (*NOT_NUMBERS.values(), None, -0.1, 30.1):
            with self.subTest(value):
                self.refused('kaiser_beta:', fir.window_values, 'kaiser', 9, value)


def _bessel(self, x, wanted):
    self.assertAlmostEqual(fir.bessel_i0(x) / wanted, 1.0, 12)


def _bessel_integral(self, x):
    count = 200                             # the trapezoidal rule converges very fast for a periodic function
    wanted = math.fsum(math.exp(x * math.cos(math.pi * (index + 0.5) / count)) for index in range(count)) / count
    self.assertAlmostEqual(fir.bessel_i0(x) / wanted, 1.0, 12)


def _window_shape(self, window, count):
    values = fir.window_values(window, count)
    self.assertEqual(len(values), count)
    self.assertEqual(values, values[::-1])
    self.assertTrue(all(0 <= value <= 1 + 1e-12 for value in values))
    self.assertAlmostEqual(max(values), values[count // 2])
    if count % 2:
        self.assertAlmostEqual(values[count // 2], 1.0, 12)


def _window_formula(self, window, edge, quarter):
    values = fir.window_values(window, 9)
    self.assertAlmostEqual(values[0], edge, 12)
    self.assertAlmostEqual(values[2], quarter, 12)


for x, wanted in ((0, 1.0), (1, 1.2660658777520084), (2, 2.2795853023360673), (5, 27.239871823604442),
                  (10, 2815.716628466254)):
    add(WindowTests, f'bessel_{x}', _bessel, x, wanted)
for x in (0.1, 0.5, 3, 8, 14, 25):
    add(WindowTests, f'bessel_integral_{x}'.replace('.', '_'), _bessel_integral, x)
for window in fir.WINDOWS:
    for size in (1, 2, 3, 8, 65, 256):
        add(WindowTests, f'shape_{window}_{size}', _window_shape, window, size)
KAISER_EDGE = 1 / 27.239871823604442
for window, edge, quarter in (('hann', 0, 0.5), ('hamming', 0.08, 0.54), ('blackman', 0, 0.34),
                              ('kaiser', KAISER_EDGE, KAISER_EDGE * fir.bessel_i0(5 * math.sqrt(0.75)))):
    add(WindowTests, f'formula_{window}', _window_formula, window, edge, quarter)


# ---- designs -------------------------------------------------------------------------------------
class DesignTests(Case):
    def test_high_shelf(self):
        made = design(filter_type='cut_only_shelf', shelf_type='high', cutoff_hz=1000.0, gain_db=-6.0)
        low, corner, high = fir.magnitude_db(made.taps, [50, 1000, 10000])
        self.assertAlmostEqual(low, 0, delta=0.02)
        self.assertAlmostEqual(high, -6, delta=0.02)
        self.assertTrue(-3.5 < corner < -2)

    def test_shelf_without_gain_is_an_impulse(self):
        made = design(filter_type='cut_only_shelf', cutoff_hz=1000.0, num_taps=9)
        self.near(made.taps, [0, 0, 0, 0, 1, 0, 0, 0, 0], 2e-6)

    def test_trim_lowers_the_passband(self):
        self.assertAlmostEqual(design(**SHORT, gain_db=-6.0).analysis.max_gain_db, -6, 4)

    def test_even_number_of_taps_is_lowered(self):
        made = design(**HIGHPASS, num_taps=256)
        self.assertEqual((made.spec.num_taps, len(made.taps)), (255, 255))

    def test_smallest_kernel(self):
        self.assertEqual(len(design(**HIGHPASS, num_taps=3).taps), 3)

    def test_hann_with_three_taps_is_an_impulse(self):
        self.near(design(cutoff_hz=1000.0, num_taps=3, window='hann').taps, [0, 1, 0], 2e-6)

    def test_highpass_blocks_direct_current(self):
        self.assertAlmostEqual(sum(design(**HIGHPASS).taps), 0, 12)

    def test_more_beta_lowers_the_stopband(self):
        rest = [max(fir.magnitude_db(design(cutoff_hz=1000.0, kaiser_beta=beta).taps, range_hz()))
                for beta in (2.0, 5.0, 9.0)]
        self.assertEqual(rest, sorted(rest, reverse=True))

    def test_safe_design_returns_the_same_as_the_check(self):
        self.assertEqual(fir.design_safe_fir(**SHORT), design(**SHORT))

    def test_safe_design_refuses_a_boost(self):
        error = self.refused('FIR_POSITIVE_GAIN_FORBIDDEN', fir.design_safe_fir, **SHORT, gain_db=0.1)
        self.assertIsInstance(error, fir.FIRSafetyError)
        self.assertEqual(error.code, 'FIR_POSITIVE_GAIN_FORBIDDEN')
        self.assertEqual([item.severity for item in error.findings], ['FAIL'])

    def test_safe_design_refuses_a_boosting_shelf(self):
        for phase in fir.PHASES:
            for side in fir.SHELF_TYPES:
                with self.subTest(phase=phase, side=side):
                    self.refused('FIR_POSITIVE_GAIN_FORBIDDEN', fir.design_safe_fir, filter_type='cut_only_shelf',
                                 cutoff_hz=1000.0, gain_db=4.0, phase=phase, shelf_type=side, num_taps=63)

    def test_safe_design_refuses_a_low_tweeter(self):
        self.refused('UNSAFE_TWEETER_HPF_FAIL', fir.design_safe_fir, 'unsafe_tweeter_hpf_fail')

    def test_safe_design_refuses_a_ported_box(self):
        self.refused('UNSAFE_PORTED_SUBSONIC_FAIL', fir.design_safe_fir, **SHORT, enclosure_type='ported')

    def test_safe_design_allows_a_warning(self):
        self.assertEqual(fir.design_safe_fir('too_few_taps_40hz_warn').verdict, 'WARN')

    def test_values_replace_those_of_the_preset(self):
        made = design('linear_phase_2k_tweeter_hpf_safe', cutoff_hz=3000.0)
        self.assertEqual((made.spec.cutoff_hz, made.spec.role), (3000.0, 'tweeter'))

    def test_none_is_not_given(self):
        self.assertEqual(fir.check_design(**SHORT, window=None).spec.window, 'kaiser')

    def test_results_are_frozen(self):
        for item in (design(**SHORT), design(**SHORT).spec, design(**SHORT).analysis, design(**SHORT).findings[0]):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                item.code = 'x'

    def test_minimum_phase_of_one_tap(self):
        self.assertEqual(fir.minimum_phase_taps([-0.5]), (0.5,))

    def test_minimum_phase_moves_a_zero_inside(self):
        self.near(fir.minimum_phase_taps([0.25, 1.0]), [1.0, 0.25])

    def test_minimum_phase_keeps_a_minimum_phase_kernel(self):
        taps = [0.5 * 0.7 ** index for index in range(40)]
        self.near(fir.minimum_phase_taps(taps), taps, 1e-6)

    def test_minimum_phase_has_its_energy_first(self):
        for kind in KINDS:
            linear, minimum = (matrix(kind, 'kaiser', phase).taps for phase in fir.PHASES)
            total = sum(tap * tap for tap in linear)
            for count in (10, 40, 90, 127):
                with self.subTest(kind=kind, count=count):
                    self.assertGreaterEqual(sum(tap * tap for tap in minimum[:count]) + 1e-3 * total,
                                            sum(tap * tap for tap in linear[:count]))


def range_hz():
    return list(range(1500, 24000, 250))


def _shape(self, kind, window, phase):
    made = matrix(kind, window, phase)
    levels = dict(zip((20, 100, 1000, 2500, 5000, 12000), fir.magnitude_db(
        made.taps, [20, 100, 1000, 2500, 5000, 12000])))
    if kind == 'lowpass':
        self.assertAlmostEqual(levels[20], 0, delta=0.1)
        self.assertAlmostEqual(levels[1000], -6, 0)
        self.assertLess(levels[5000], -45)
    elif kind == 'highpass':
        self.assertLess(levels[100], -30)
        self.assertAlmostEqual(levels[5000], 0, delta=0.1)
    elif kind == 'bandpass':
        self.assertLess(levels[20], -30)
        self.assertAlmostEqual(levels[2500], 0, delta=0.1)
        self.assertLess(levels[12000], -45)
    else:
        self.assertAlmostEqual(levels[20], -9, delta=0.1)
        self.assertAlmostEqual(levels[5000], 0, delta=0.1)


def _cut_only(self, kind, window, phase):
    made = matrix(kind, window, phase)
    self.assertLessEqual(made.analysis.max_gain_db, 0)
    self.assertGreater(made.analysis.max_gain_db, -0.05)
    self.assertNotIn('FIR_POSITIVE_GAIN_FORBIDDEN', made.codes)
    dense = max(abs(value) for value in fir.rfft(list(made.taps), 16384))
    self.assertLessEqual(dense, 1.0)


def _phase(self, kind, window, phase):
    made = matrix(kind, window, phase)
    self.assertEqual(made.analysis.phase_type, phase + '_phase')
    if phase == 'linear':
        self.near(made.taps, made.taps[::-1], 1e-15)
        self.assertEqual(made.analysis.main_peak_index, 127)


def _same_magnitude(self, kind, window):
    freqs = [index * 120.0 for index in range(201)]
    linear, minimum = ([10 ** (level / 20) for level in fir.magnitude_db(matrix(kind, window, phase).taps, freqs)]
                       for phase in fir.PHASES)
    self.near(linear, minimum, 3e-4)


def _earlier(self, kind, window):
    linear, minimum = (matrix(kind, window, phase).analysis for phase in fir.PHASES)
    self.assertLess(minimum.group_delay_ms, 0.5 * linear.group_delay_ms)
    self.assertLess(minimum.pre_ringing_duration_ms, 0.5 * linear.pre_ringing_duration_ms)
    self.assertNotIn('FIR_PRERINGING_AUDIBLE_WARN', minimum.codes)


def _less_preringing(self, kind):
    linear, minimum = (matrix(kind, 'kaiser', phase).analysis for phase in fir.PHASES)
    self.assertLess(minimum.pre_ringing_energy_ratio, linear.pre_ringing_energy_ratio)


def _rate(self, rate, kind):
    made = design(filter_type=kind, sample_rate_hz=rate, num_taps=127, **KINDS[kind])
    self.assertLessEqual(made.analysis.max_gain_db, 0)
    self.assertEqual(made.analysis.context.sample_rate_hz, rate)
    self.assertAlmostEqual(made.analysis.group_delay_ms, 63 / rate * 1000)


for kind in KINDS:
    for window in fir.WINDOWS:
        for phase in fir.PHASES:
            add(DesignTests, f'shape_{kind}_{window}_{phase}', _shape, kind, window, phase)
            add(DesignTests, f'cut_only_{kind}_{window}_{phase}', _cut_only, kind, window, phase)
            add(DesignTests, f'phase_{kind}_{window}_{phase}', _phase, kind, window, phase)
        add(DesignTests, f'same_magnitude_{kind}_{window}', _same_magnitude, kind, window)
        add(DesignTests, f'earlier_{kind}_{window}', _earlier, kind, window)
    for rate in fir.SAMPLE_RATES_HZ:
        add(DesignTests, f'rate_{rate}_{kind}', _rate, rate, kind)
# Not for the others: there the highest value is the second extreme, although it comes far earlier.
for kind in ('lowpass', 'cut_only_shelf'):
    add(DesignTests, f'less_preringing_{kind}', _less_preringing, kind)


# ---- analysis ------------------------------------------------------------------------------------
class AnalysisTests(Case):
    def test_unit_impulse(self):
        found = fir.analyze_fir_taps([1.0])
        self.assertEqual((found.verdict, found.max_gain_db, found.main_peak_index, found.group_delay_ms),
                         ('PASS', 0.0, 0, 0.0))
        self.assertEqual((found.pre_ringing_energy_ratio, found.pre_ringing_energy_db), (0.0, fir.FLOOR_DB))
        self.assertEqual(found.pre_ringing_duration_ms, 0.0)

    def test_delayed_impulse_has_latency_but_no_ringing(self):
        found = fir.analyze_fir_taps([0.0] * 480 + [1.0])
        self.assertAlmostEqual(found.group_delay_ms, 10)
        self.assertEqual((found.pre_ringing_energy_ratio, found.pre_ringing_duration_ms, found.verdict),
                         (0.0, 0.0, 'PASS'))

    def test_energy_before_the_peak(self):
        found = fir.analyze_fir_taps([0.3, 0.1, 0.5, 0.05])
        self.assertAlmostEqual(found.pre_ringing_energy_ratio, 0.1 / 0.3525)
        self.assertAlmostEqual(found.pre_ringing_energy_db, 10 * math.log10(0.1 / 0.3525))
        self.assertEqual(found.main_peak_index, 2)

    def test_duration_starts_at_60_db(self):
        for level, wanted in ((0.00051, 3), (0.00049, 1)):
            with self.subTest(level):
                found = fir.analyze_fir_taps([level, 0.0, 0.1, 0.5])
                self.assertAlmostEqual(found.pre_ringing_duration_ms, wanted / 48)

    def test_negative_peak_counts(self):
        self.assertEqual(fir.analyze_fir_taps([0.1, -0.6, 0.2]).main_peak_index, 1)

    def test_resolution(self):
        self.assertEqual(fir.analyze_fir_taps([0.5] + [0.0] * 479).freq_resolution_hz, 100)

    def test_transform_is_padded(self):
        for count, wanted in ((1, 2048), (256, 2048), (257, 4096), (4095, 32768)):
            with self.subTest(count):
                self.assertEqual(fir.analyze_fir_taps([0.5] + [0.0] * (count - 1)).fft_size, wanted)

    def test_peak_between_the_bins(self):
        for turns in (0.0803, 0.1234, 0.2501, 0.3777):
            taps = [math.cos(2 * math.pi * turns * (index - 100)) / 101 for index in range(201)]
            dense = max(abs(value) for value in fir.rfft(taps, 131072))
            gain, freq = fir.peak_gain(taps)
            with self.subTest(turns):
                self.assertGreaterEqual(gain, 20 * math.log10(dense) - 1e-9)
                self.assertAlmostEqual(gain, 20 * math.log10(dense), 5)
                self.assertAlmostEqual(freq, turns * 48000, delta=3)

    def test_random_kernels_are_not_underestimated(self):
        for seed in range(12):
            taps = noise(40 + seed, seed)
            dense = max(abs(value) for value in fir.rfft(taps, 16384))
            self.assertGreaterEqual(fir.peak_gain(taps)[0], 20 * math.log10(dense) - 1e-9)

    def test_peak_at_the_ends(self):
        self.assertEqual(fir.peak_gain([0.5, 0.5]), (0.0, 0.0))
        self.assertEqual(fir.peak_gain([0.5, -0.5]), (0.0, 24000.0))

    def test_ultrasonic_boost_fails_at_96_khz(self):
        taps = [-0.05, 1.0, -0.05] + [0.0] * 5
        found = fir.analyze_fir_taps(taps, 96000)
        self.assertGreater(found.max_gain_hz, 40000)
        self.assertLess(found.audio_band_max_db, found.max_gain_db)
        self.assertIn('FIR_POSITIVE_GAIN_FORBIDDEN', found.codes)

    def test_gain_tolerance(self):
        for gain, failed in ((-0.1, False), (0.0, False), (0.0009, False), (0.0011, True), (0.1, True), (6.0, True)):
            with self.subTest(gain):
                found = fir.analyze_fir_taps([10 ** (gain / 20)])
                self.assertEqual('FIR_POSITIVE_GAIN_FORBIDDEN' in found.codes, failed)
                self.assertEqual(found.ok, not failed)

    def test_unnormalized_kernel_fails(self):
        self.assertIn('FIR_POSITIVE_GAIN_FORBIDDEN', fir.analyze_fir_taps([0.4, 0.8, 0.4]).codes)

    def test_phase_types(self):
        minimum = matrix('lowpass', 'kaiser', 'minimum').taps
        for name, taps, wanted in (
                ('symmetric', [0.1, 0.5, 0.1], 'linear_phase'), ('even', [0.4, 0.4], 'linear_phase'),
                ('antisymmetric', [0.4, 0.0, -0.4], 'linear_phase'), ('padded', [0, 0, .1, .5, .1], 'linear_phase'),
                ('decay', [0.5, 0.25, 0.12], 'minimum_phase'), ('late', [0.0] * 9 + list(minimum), 'minimum_phase'),
                ('reversed', minimum[::-1], 'mixed_phase'), ('echo', [0.05] + [0] * 300 + [.9], 'mixed_phase'),
                ('noise', [value / 100 for value in noise(100)], 'mixed_phase')):
            with self.subTest(name):
                self.assertEqual(fir.analyze_fir_taps(list(taps)).phase_type, wanted)

    def test_linear_lowpass_rings(self):
        self.assertIn('FIR_PRERINGING_AUDIBLE_WARN', matrix('lowpass', 'kaiser', 'linear').codes)

    def test_early_echo_rings_by_its_duration(self):
        for count, warned in ((239, False), (241, True)):
            with self.subTest(count):
                found = fir.analyze_fir_taps([0.01] + [0.0] * (count - 1) + [0.9])
                self.assertLess(found.pre_ringing_energy_ratio, 0.05)
                self.assertEqual('FIR_PRERINGING_AUDIBLE_WARN' in found.codes, warned)

    def test_rise_of_a_minimum_phase_kernel_is_reported_and_passes(self):
        found = matrix('lowpass', 'kaiser', 'minimum')
        self.assertGreater(found.analysis.pre_ringing_energy_ratio, 0.05)
        self.assertEqual(by_code(found, 'PRERINGING_OK').severity, 'PASS')

    def test_latency_budget(self):
        taps = [0.0] * 480 + [1.0]          # 10 ms
        for budget, delay, exceeded in ((10.0, 0.0, False), (9.99, 0.0, True), (12.0, 2.0, False), (12.0, 2.1, True)):
            with self.subTest(budget=budget, delay=delay):
                found = fir.analyze_fir_taps(taps, latency_budget_ms=budget, delay_ms=delay)
                self.assertEqual('FIR_LATENCY_BUDGET_EXCEEDED' in found.codes, exceeded)
                self.assertEqual('LATENCY_OK' in codes(found), not exceeded)
                self.assertAlmostEqual(found.total_latency_ms, 10 + delay)

    def test_latency_can_fail(self):
        for severity in ('WARN', 'FAIL'):
            found = fir.analyze_fir_taps([0.0, 1.0], latency_budget_ms=0, latency_severity=severity)
            self.assertEqual(found.verdict, severity)

    def test_no_budget_no_judgement(self):
        self.assertFalse(codes(fir.analyze_fir_taps([1.0])) & {'LATENCY_OK', 'FIR_LATENCY_BUDGET_EXCEEDED'})

    def test_resolution_limit(self):
        for target, warned in ((200.0, False), (199.0, True), (40.0, True)):
            for name in ('target_cutoff_hz', 'cutoff_hz'):
                with self.subTest(target=target, name=name):
                    found = fir.analyze_fir_taps([0.5] + [0.0] * 479, **{name: target})
                    self.assertEqual('FIR_TAPS_INSUFFICIENT_LOW_FREQ' in found.codes, warned)

    def test_target_wins_over_cutoff(self):
        found = fir.analyze_fir_taps([0.5] + [0.0] * 479, cutoff_hz=40.0, target_cutoff_hz=1000.0)
        self.assertNotIn('FIR_TAPS_INSUFFICIENT_LOW_FREQ', found.codes)

    def test_needed_taps_are_enough(self):
        detail = by_code(design('too_few_taps_40hz_warn'), 'FIR_TAPS_INSUFFICIENT_LOW_FREQ').detail
        self.assertEqual(detail['needed_taps'], 2400)
        found = fir.analyze_fir_taps([0.5] + [0.0] * 2399, target_cutoff_hz=40.0)
        self.assertNotIn('FIR_TAPS_INSUFFICIENT_LOW_FREQ', found.codes)

    def test_no_target_no_judgement(self):
        self.assertNotIn('TAPS_OK', codes(fir.analyze_fir_taps([1.0])))

    def test_minimum_and_maximum_in_the_audio_band(self):
        found = matrix('bandpass', 'kaiser', 'linear').analysis
        self.assertLess(found.audio_band_min_db, -45)
        self.assertAlmostEqual(found.audio_band_max_db, 0, 2)

    def test_most_taps(self):
        found = fir.analyze_fir_taps([0.5] + [0.0] * (fir.MAX_TAPS - 1))
        self.assertEqual((found.num_taps, found.fft_size), (65536, 262144))

    def test_magnitude(self):
        self.near(fir.magnitude_db([0.5, 0.5], [0, 12000, 24000]), [0, -3.0102999566, fir.FLOOR_DB], 1e-9)

    def test_magnitude_refuses(self):
        self.refused('freqs_hz:', fir.magnitude_db, [1.0], 100)
        for value in (-1, 24001, NAN, True, '5'):
            with self.subTest(value):
                self.refused('freqs_hz[0]:', fir.magnitude_db, [1.0], [value])

    def test_dictionary_is_json(self):
        found = fir.analyze_fir_taps([0.5, 0.1]).to_dict()
        self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)
        self.assertEqual(set(found['metrics']), METRICS)
        self.assertFalse(found['applied'] or found['live_sound_changed'])

    def test_every_finding_has_its_parts(self):
        for name in VERDICTS:
            for item in design(name).findings:
                self.assertIn(item.severity, fir.SEVERITIES)
                self.assertTrue(item.message and item.detail)


class LoadTests(Case):
    def test_partitions(self):
        for count, wanted in ((1, 1), (1024, 1), (1025, 2), (4096, 4), (65536, 64)):
            with self.subTest(count):
                self.assertEqual(fir.convolution_cost(count)['num_partitions'], wanted)

    def test_formula(self):
        found = fir.convolution_cost(2048, 48000, 1024)
        wanted = (5 * 2048 * 11 + 8 * 1025 * 2) * 48000 / 1024 / 1e6
        self.assertAlmostEqual(found['est_mflops'], wanted)
        self.assertAlmostEqual(found['est_cpu_pct_rpi4'], wanted / 1500 * 100)
        self.assertAlmostEqual(found['est_memory_kb'], (2 * 2 * 1025 * 16 + 2 * 2048 * 8) / 1024)

    def test_default_partition_follows_the_rate(self):
        self.assertEqual([fir.convolution_cost(9, rate)['partition_size'] for rate in fir.SAMPLE_RATES_HZ],
                         [1024, 1024, 2048, 2048])

    def test_more_taps_cost_more(self):
        costs = [fir.convolution_cost(count)['est_mflops'] for count in (1024, 4096, 16384, 65536)]
        self.assertEqual(costs, sorted(set(costs)))

    def test_refuses(self):
        for value in (0, 100, 32, 131072, 1024.0, True, '1024'):
            with self.subTest(value):
                self.refused('partition_size:', fir.convolution_cost, 100, 48000, value)


# ---- protection ----------------------------------------------------------------------------------
class ProtectionTests(Case):
    def test_impulse_does_not_protect_a_tweeter(self):
        found = fir.analyze_fir_taps([1.0], role='tweeter', cutoff_hz=2000.0)
        self.assertIn('UNSAFE_TWEETER_HPF_FAIL', found.codes)
        self.assertIn('it leaves', by_code(found, 'UNSAFE_TWEETER_HPF_FAIL').message)

    def test_kernel_alone_can_prove_the_protection(self):
        taps = design('linear_phase_2k_tweeter_hpf_safe').taps
        self.assertEqual(fir.analyze_fir_taps(taps, role='tweeter').codes, ())

    def test_low_kernel_without_a_stated_corner_fails(self):
        taps = design(filter_type='highpass', cutoff_hz=300.0, num_taps=1023).taps
        self.assertIn('UNSAFE_TWEETER_HPF_FAIL', fir.analyze_fir_taps(taps, role='tweeter').codes)

    def test_other_filters_do_not_protect_a_tweeter(self):
        for kind in ('lowpass', 'cut_only_shelf'):
            with self.subTest(kind):
                self.assertIn('UNSAFE_TWEETER_HPF_FAIL', design(
                    filter_type=kind, cutoff_hz=3000.0, role='tweeter', num_taps=255).codes)

    def test_bandpass_protects_a_tweeter(self):
        self.assertIn('TWEETER_HPF_OK', codes(design(filter_type='bandpass', cutoff_hz=2500.0, role='tweeter',
                                                     high_cutoff_hz=15000.0)))

    def test_other_roles_can_be_low(self):
        for role in set(fir.ROLES) - {'tweeter'}:
            with self.subTest(role):
                self.assertFalse(codes(design(**{**SHORT, 'cutoff_hz': 500.0}, role=role))
                                 & {'UNSAFE_TWEETER_HPF_FAIL', 'TWEETER_HPF_OK'})

    def test_sealed_box_needs_no_subsonic(self):
        self.assertEqual(fir.analyze_fir_taps([1.0], enclosure_type='sealed').codes, ())

    def test_sealed_box_has_no_tuning(self):
        self.refused('port_tuning_hz:', fir.analyze_fir_taps, [1.0], enclosure_type='sealed', port_tuning_hz=30.0)

    def test_tuning_alone_means_ported(self):
        self.assertIn('UNSAFE_PORTED_SUBSONIC_FAIL', fir.analyze_fir_taps([1.0], port_tuning_hz=30.0).codes)

    def test_floor_is_in_the_detail(self):
        detail = by_code(design('unsafe_ported_subsonic_fail'), 'UNSAFE_PORTED_SUBSONIC_FAIL').detail
        self.assertAlmostEqual(detail['floor_hz'], 22.4)


def _tweeter(self, cutoff, safe):
    made = design(filter_type='highpass', cutoff_hz=cutoff, num_taps=1023, phase='minimum', role='tweeter')
    self.assertEqual('UNSAFE_TWEETER_HPF_FAIL' in made.codes, not safe)
    self.assertEqual(made.ok, safe)


def _ported(self, tuning, corner, safe):
    values = {'enclosure_type': 'ported', 'port_tuning_hz': tuning, 'subsonic_hpf_hz': corner}
    found = fir.analyze_fir_taps([1.0], **values)
    self.assertEqual(found.codes, () if safe else ('UNSAFE_PORTED_SUBSONIC_FAIL',))
    self.assertEqual(found.verdict, 'PASS' if safe else 'FAIL')


def _bound(self, name, value, allowed):
    if allowed:
        self.assertEqual(getattr(fir.analyze_fir_taps([1.0], **{name: value}).context, name), value)
    else:
        self.refused(name + ':', fir.analyze_fir_taps, [1.0], **{name: value})
        self.refused(name + ':', fir.design_safe_fir, **SHORT, **{name: value})


for cutoff, safe in ((400.0, False), (799.0, False), (799.99, False), (800.0, True), (1200.0, True), (5000.0, True)):
    add(ProtectionTests, f'tweeter_{cutoff}'.replace('.', '_'), _tweeter, cutoff, safe)
for index, row in enumerate(((None, None, False), (None, 17.9, False), (None, 18.0, True), (20.0, 17.9, False),
                             (20.0, 18.0, True), (32.0, 22.3, False), (32.0, 22.4, True), (40.0, 27.9, False),
                             (40.0, 28.0, True), (40.0, None, False))):
    add(ProtectionTests, f'ported_{index}', _ported, *row)
for name, rows in {
        'limiter_dbfs': ((-12.1, False), (-12.0, True), (-6.0, True), (-0.1, True), (-0.09, False), (0.0, False)),
        'delay_ms': ((-0.01, False), (0.0, True), (7.5, True), (20.0, True), (20.01, False)),
        'play_cap_minutes': ((0.0, False), (0.9, False), (1.0, True), (240.0, True), (240.1, False))}.items():
    for value, allowed in rows:
        add(ProtectionTests, f'bound_{name}_{value}'.replace('.', '_').replace('-', 'minus_'), _bound, name, value,
            allowed)


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    def test_taps_have_to_be_a_list(self):
        for value in (None, 1.0, 'abc', {}, {1.0}, iter([1.0]), [], ()):
            with self.subTest(value):
                self.refused('taps:', fir.analyze_fir_taps, value)

    def test_too_many_taps(self):
        self.refused('taps:', fir.analyze_fir_taps, [0.0] * (fir.MAX_TAPS + 1))

    def test_silent_taps(self):
        for value in (0.0, 1e-200, 5e-324):
            with self.subTest(value):
                self.refused('taps:', fir.analyze_fir_taps, [value] * 4)

    def test_huge_tap(self):
        self.refused('taps[1]:', fir.analyze_fir_taps, [0.0, 1e308])

    def test_tuple_and_whole_numbers(self):
        self.assertEqual(fir.analyze_fir_taps((1, 0)).max_gain_db, 0)

    def test_sample_rate_as_a_float(self):
        self.assertIs(type(fir.analyze_fir_taps([1.0], 48000.0).context.sample_rate_hz), int)

    def test_unknown_arguments(self):
        self.assertEqual(self.refused('colour:', fir.analyze_fir_taps, [1.0], colour='red').code, 'unknown_field')
        self.assertEqual(self.refused('colour:', fir.check_design, **SHORT, colour='red').code, 'unknown_field')

    def test_design_values_do_not_fit_taps(self):
        self.refused('window:', fir.analyze_fir_taps, [1.0], window='hann')

    def test_unknown_preset(self):
        for value in ('nothing', '', 1, ['x']):
            with self.subTest(value):
                self.refused('preset:', fir.check_design, value)

    def test_cutoff_is_required(self):
        self.assertEqual(self.refused('cutoff_hz:', fir.check_design).code, 'missing_field')

    def test_bandpass_corners(self):
        values = {'filter_type': 'bandpass', 'cutoff_hz': 1000.0}
        self.refused('high_cutoff_hz: is required', fir.check_design, **values)
        for value in (500.0, 1000.0):
            self.refused('high_cutoff_hz: must be above', fir.check_design, **values, high_cutoff_hz=value)

    def test_high_cutoff_only_for_a_bandpass(self):
        self.refused('high_cutoff_hz: is only', fir.check_design, **SHORT, high_cutoff_hz=5000.0)

    def test_corner_above_half_the_rate(self):
        for name in ('cutoff_hz', 'target_cutoff_hz'):
            for value in (24000.0, 30000.0):
                with self.subTest(name=name, value=value):
                    self.refused(name + ':', fir.check_design, **{**SHORT, name: value})
        self.assertTrue(fir.check_design(filter_type='lowpass', cutoff_hz=30000.0, sample_rate_hz=96000, num_taps=9))

    def test_severity_cannot_be_pass(self):
        self.refused('latency_severity:', fir.analyze_fir_taps, [1.0], latency_severity='PASS')

    def test_payload(self):
        error = self.refused('cutoff_hz:', fir.check_design)
        self.assertEqual(fir.error_payload(error), {'code': error.code, 'message': str(error)})


def _no_number(self, name, value):
    self.refused(name + ':', fir.check_design, **{**SHORT, name: value})


def _no_tap(self, value):
    self.refused('taps[1]:', fir.analyze_fir_taps, [0.5, value])


def _no_rate(self, value):
    self.refused('sample_rate_hz:', fir.analyze_fir_taps, [1.0], value)


def _no_count(self, value):
    self.refused('num_taps:', fir.check_design, **{**HIGHPASS, 'num_taps': value})


def _no_choice(self, name):
    for value in ('unknown', '', 'LINEAR', 1, True, ['kaiser'], NAN):
        with self.subTest(value):
            self.refused(name + ':', fir.check_design, **{**SHORT, name: value})


for name in fir.LIMITS:
    for label in ('nan', 'inf', 'minus_inf', 'true', 'text', 'huge'):
        add(ValidationTests, f'{name}_{label}', _no_number, name, NOT_NUMBERS[label])
for label, value in {**NOT_NUMBERS, 'none': None}.items():
    add(ValidationTests, f'tap_{label}', _no_tap, value)
    add(ValidationTests, f'rate_{label}', _no_rate, value)
for value in (0, 8000, 32000, 47999, 192000, -48000):
    add(ValidationTests, f'rate_{value}'.replace('-', 'minus_'), _no_rate, value)
for label, value in {'negative': -5, 'zero': 0, 'one': 1, 'two': 2, 'over': 65537, 'float': 63.0, 'true': True,
                     'text': '63', 'huge': 10 ** 400}.items():
    add(ValidationTests, f'count_{label}', _no_count, value)
for name in ('filter_type', 'shelf_type', 'window', 'phase', 'role', 'enclosure_type', 'latency_severity'):
    add(ValidationTests, f'choice_{name}', _no_choice, name)


# ---- presets -------------------------------------------------------------------------------------
class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(fir.PRESETS), list(VERDICTS))

    def test_list_is_a_copy(self):
        fir.list_presets()['low_latency_tv_fir_safe']['cutoff_hz'] = 1
        self.assertEqual(fir.PRESETS['low_latency_tv_fir_safe']['cutoff_hz'], 100.0)


def _preset_verdict(self, name):
    made = design(name)
    self.assertEqual((made.verdict, made.codes), VERDICTS[name])
    self.assertEqual(made.ok, made.verdict != 'FAIL')


def _preset_json(self, name):
    found = design(name).to_dict()
    self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)
    self.assertEqual((found['preset'], found['verdict']), (name, VERDICTS[name][0]))
    if found['ok']:
        self.assertEqual(tuple(found['taps']), design(name).taps)
    else:
        self.assertIsNone(found['taps'])


def _preset_inputs(self, name):
    again = fir.check_design(**design(name).to_dict()['inputs'])
    self.assertEqual(again.taps, design(name).taps)


def _preset_exit(self, name):
    status, out, err = run('design', '--preset', name, '--json')
    self.assertEqual((status, err), (int(VERDICTS[name][0] == 'FAIL'), ''))
    self.assertEqual(json.loads(out), design(name).to_dict())


# ---- CamillaDSP ----------------------------------------------------------------------------------
class CamillaTests(Case):
    def lint(self, config, verdict='pass', **options):
        report = dsp_linter.lint_dsp_config(config, **options)
        self.assertEqual(report['verdict'], verdict, report)
        return report

    def test_order_of_the_filters(self):
        config = fir.build_camilladsp_config([0.5], delay_ms=3.0, subsonic_hpf_hz=20.0)
        self.assertEqual(config['pipeline'][0]['names'], ['fir_subsonic', 'fir_kernel', 'fir_delay', 'fir_limiter'])

    def test_no_delay_filter_without_a_delay(self):
        self.assertEqual(list(fir.build_camilladsp_config([0.5])['filters']), ['fir_kernel', 'fir_limiter'])

    def test_values_reach_the_filters(self):
        filters = fir.build_camilladsp_config([0.5, 0.25], delay_ms=3.5, limiter_dbfs=-2.5)['filters']
        self.assertEqual(filters['fir_kernel'], {'type': 'Conv', 'parameters': {'type': 'Values',
                                                                                'values': [0.5, 0.25]}})
        self.assertEqual(filters['fir_delay']['parameters'], {'delay': 3.5, 'unit': 'ms'})
        self.assertEqual(filters['fir_limiter']['parameters']['clip_limit'], -2.5)

    def test_limits_of_the_delay_and_the_limiter(self):
        for name, values in (('delay_ms', (-1.0, 20.1)), ('limiter_dbfs', (0.0, -12.1))):
            for value in values:
                with self.subTest(name=name, value=value):
                    self.refused(name + ':', fir.emit_camilladsp_yaml, [0.5], **{name: value})

    def test_channels(self):
        config = fir.build_camilladsp_config(design(**SHORT), channels=4)
        self.assertEqual(config['pipeline'][0]['channels'], [0, 1, 2, 3])
        self.assertEqual(len(self.lint(config)['channels']), 4)

    def test_wrong_channels(self):
        for value in (0, 33, 1.0, True, None):
            with self.subTest(value):
                self.refused('channels:', fir.build_camilladsp_config, [0.5], value)

    def test_unsafe_kernels_are_not_emitted(self):
        for name in (name for name, (verdict, _) in VERDICTS.items() if verdict == 'FAIL'):
            with self.subTest(name), self.assertRaises(fir.FIRSafetyError):
                fir.emit_camilladsp_yaml(design(name))
        with self.assertRaises(fir.FIRSafetyError):
            fir.build_camilladsp_config([1.1])

    def test_design_has_its_context(self):
        self.refused('delay_ms:', fir.build_camilladsp_config, design(**SHORT), delay_ms=1.0)

    def test_taps_and_design_give_the_same(self):
        made = design(**SHORT)
        self.assertEqual(fir.build_camilladsp_config(made.taps), fir.build_camilladsp_config(made))
        self.assertEqual(fir.emit_camilladsp_yaml(made.taps), fir.emit_camilladsp_yaml(made))

    def test_ported_subwoofer_passes_the_linter(self):
        made = design(cutoff_hz=400.0, num_taps=255, phase='minimum', role='subwoofer', port_tuning_hz=30.0,
                      subsonic_hpf_hz=25.0, delay_ms=5.0)
        config = fir.build_camilladsp_config(made)
        checked = fir.verify_camilladsp_config(config, ported_sub_channels=[0], port_tuning_hz=30.0)
        self.assertTrue(checked['lintable'] and checked['safe'])
        self.assertEqual(checked['report']['verdict'], 'pass')
        self.assertEqual(checked['report']['channels'][0]['delay_ms'], 5.0)

    def test_linter_agrees_on_the_peak(self):
        made = design(**HIGHPASS, gain_db=-4.0)
        report = self.lint(fir.build_camilladsp_config(made))
        self.assertAlmostEqual(report['channels'][0]['peak_gain_db'], -4.0, 3)
        self.assertEqual(report['channels'][0]['limiter_ceiling_db'], -1.0)

    def test_linter_finds_a_changed_tap(self):
        config = fir.build_camilladsp_config(design(**SHORT))
        config['filters']['fir_kernel']['parameters']['values'][31] = 2.0
        self.assertFalse(fir.verify_camilladsp_config(config)['safe'])

    def test_256_taps_are_the_most_for_the_linter(self):
        for count, lintable in ((256, True), (257, False)):
            with self.subTest(count):
                config = fir.build_camilladsp_config([0.5] + [0.0] * (count - 1))
                found = fir.verify_camilladsp_config(config)
                self.assertEqual((found['lintable'], found['safe']), (lintable, True if lintable else None))
                self.assertEqual(found['reason'] is None, lintable)

    def test_verify_refuses_other_things(self):
        for value in (None, {}, [], {'filters': {}}):
            with self.subTest(value):
                self.refused('config:', fir.verify_camilladsp_config, value)
        self.refused('port_tuning_hz:', fir.verify_camilladsp_config, fir.build_camilladsp_config([0.5]),
                     port_tuning_hz=-1)

    def test_small_numbers_are_numbers_in_yaml(self):
        text = fir.emit_camilladsp_yaml([0.5, 1e-05, -2e-17, 0.0])
        self.assertIn('- 1.0e-05\n', text)
        self.assertEqual(yaml_reader().parse_yaml(text)['filters']['fir_kernel']['parameters']['values'],
                         [0.5, 1e-05, -2e-17, 0.0])

    def test_no_host_values(self):
        text = fir.emit_camilladsp_yaml(design(**SHORT))
        self.assertEqual([line.split('"')[1] for line in text.splitlines() if 'device:' in line],
                         ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])
        for word in ('/home', '/Users', '192.168', '://'):
            self.assertNotIn(word, text)

    def test_warnings_and_play_cap_are_comments(self):
        text = fir.emit_camilladsp_yaml(design('high_taps_preringing_warn', play_cap_minutes=90.0))
        self.assertIn('# WARN FIR_PRERINGING_AUDIBLE_WARN', text)
        self.assertIn('at most 90 min', text)


def _yaml_round_trip(self, name):
    config = fir.build_camilladsp_config(design(name), 2)
    self.assertEqual(yaml_reader().parse_yaml(fir.emit_camilladsp_yaml(design(name), 2)), config)


def _linted(self, kind, phase):
    made = design(filter_type=kind, window='kaiser', phase=phase, num_taps=255, **KINDS[kind])
    config = yaml_reader().parse_yaml(fir.emit_camilladsp_yaml(made))
    report = self.lint(config)
    self.assertLessEqual(report['channels'][0]['peak_gain_db'], 0.001)
    self.assertEqual(report['sample_rate_hz'], 48000)


for name in VERDICTS:
    add(PresetTests, f'verdict_{name}', _preset_verdict, name)
    add(PresetTests, f'json_{name}', _preset_json, name)
    add(PresetTests, f'inputs_{name}', _preset_inputs, name)
    add(PresetTests, f'exit_{name}', _preset_exit, name)
    if VERDICTS[name][0] != 'FAIL':
        add(CamillaTests, f'yaml_{name}', _yaml_round_trip, name)
for kind in KINDS:
    for phase in fir.PHASES:
        add(CamillaTests, f'linted_{kind}_{phase}', _linted, kind, phase)


# ---- command line --------------------------------------------------------------------------------
class Stdin:
    def __init__(self, data):
        self.buffer = io.BytesIO(data)


def run(*args, stdin=b''):
    """(exit status, stdout, stderr) of the command line, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(sys, 'stdin', Stdin(stdin)):
        try:
            status = fir.main(list(args))
        except SystemExit as stopped:
            status = stopped.code
    return status, out.getvalue(), err.getvalue()


class CommandLineTests(Case):
    ARGS = ('--filter-type', 'highpass', '--cutoff-hz', '2000', '--taps', '63')

    def bad(self, *args, stdin=b''):
        status, out, err = run(*args, stdin=stdin)
        self.assertEqual((status, out), (2, ''), err)
        self.assertTrue(err.startswith('error: ') and err.count('\n') == 1, err)
        return err

    def test_design_text(self):
        status, out, err = run('design', *self.ARGS)
        self.assertEqual((status, err), (0, ''))
        for text in ('FIR filter: PASS', '63 taps at 48000 Hz', '[PASS] CUT_ONLY_OK', 'Read-only'):
            self.assertIn(text, out)
        self.assertNotIn('-0.000', out)

    def test_design_json(self):
        status, out, _ = run('design', *self.ARGS, '--json')
        self.assertEqual((status, json.loads(out)), (0, design(**SHORT).to_dict()))

    def test_analyze_leaves_out_the_taps(self):
        found = json.loads(run('analyze', *self.ARGS, '--json')[1])
        self.assertEqual(found, design(**SHORT).to_dict(with_taps=False))

    def test_analyze_taps(self):
        for data in (b'[0.5, 0.25]', b'{"taps": [0.5, 0.25]}', b'\xef\xbb\xbf[0.5, 0.25]'):
            with self.subTest(data):
                status, out, _ = run('analyze', '--input', '-', '--json', stdin=data)
                self.assertEqual((status, json.loads(out)), (0, fir.analyze_fir_taps([0.5, 0.25]).to_dict()))

    def test_analyze_unsafe_taps(self):
        status, out, err = run('analyze', '--input', '-', stdin=b'[0.9, 0.9]')
        self.assertEqual((status, err), (1, ''))
        self.assertIn('[FAIL] FIR_POSITIVE_GAIN_FORBIDDEN', out)

    def test_options_win_over_the_input(self):
        out = run('analyze', '--input', '-', '--fs', '96000', '--json', stdin=b'{"taps": [1], "fs": 44100}')[1]
        self.assertEqual(json.loads(out)['inputs']['sample_rate_hz'], 96000)

    def test_input_wins_over_the_preset(self):
        data = b'{"preset": "low_latency_tv_fir_safe", "taps": 255, "cutoff_hz": 500}'
        found = json.loads(run('design', '--input', '-', '--json', stdin=data)[1])
        self.assertEqual((found['preset'], found['inputs']['num_taps'], found['inputs']['cutoff_hz']),
                         ('low_latency_tv_fir_safe', 255, 500.0))

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'design.json'
            path.write_text(json.dumps({**SHORT, 'num_taps': 63}))
            self.assertEqual(json.loads(run('design', '--input', str(path), '--json')[1]), design(**SHORT).to_dict())

    def test_unreadable_files(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in (folder, folder + '/missing.json', 'a\0b', '/dev/null'):
                with self.subTest(path):
                    self.assertIn('input:', self.bad('analyze', '--input', path))

    def test_input_that_is_no_object(self):
        for data in (b'1', b'"text"', b'null', b'true'):
            with self.subTest(data):
                self.assertIn('input:', self.bad('analyze', '--input', '-', stdin=data))

    def test_input_with_two_names_for_one_value(self):
        self.assertIn('fs:', self.bad('analyze', '--input', '-', stdin=b'{"taps": [1], "fs": 1, "sample_rate_hz": 1}'))

    def test_input_with_unknown_fields(self):
        self.assertIn('colour:', self.bad('analyze', '--input', '-', stdin=b'{"taps": [1], "colour": 1}'))

    def test_strange_field_names_stay_on_one_line(self):
        err = self.bad('analyze', '--input', '-', stdin=b'{"taps": [1], "a\\n\\u001b[2J\\ud800": 1}')
        self.assertNotIn('\x1b', err)

    def test_input_with_wrong_types(self):
        for data in (b'{"taps": "12"}', b'{"taps": [true]}', b'{"taps": ["1"]}', b'{"taps": [null]}', b'[1e999]',
                     b'{"taps": true}', b'{"taps": [1], "delay_ms": true}', b'{"taps": 63.5, "cutoff_hz": 100}'):
            with self.subTest(data):
                self.bad('analyze', '--input', '-', stdin=data)

    def test_design_does_not_take_taps(self):
        self.assertIn('use analyze', self.bad('design', '--input', '-', stdin=b'[1.0]'))

    def test_taps_with_a_preset(self):
        self.assertIn('taps:', self.bad('analyze', '--preset', 'low_latency_tv_fir_safe', '--input', '-', stdin=b'[1]'))

    def test_error_as_json(self):
        status, out, err = run('design', '--cutoff-hz', 'nan', '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'invalid_argument'))
        self.assertTrue(err.startswith('error: cutoff_hz:'))

    def test_emit_yaml(self):
        status, out, err = run('emit-yaml', *self.ARGS, '--channels', '2', '--delay-ms', '2.5')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(out, fir.emit_camilladsp_yaml(design(**SHORT, delay_ms=2.5), 2))

    def test_emit_yaml_json(self):
        status, out, _ = run('emit-yaml', *self.ARGS, '--json')
        found = json.loads(out)
        self.assertEqual((status, found['config']), (0, fir.build_camilladsp_config(design(**SHORT))))
        self.assertTrue(found['lint']['safe'])
        self.assertEqual(yaml_reader().parse_yaml(found['yaml']), found['config'])

    def test_emit_yaml_checks_the_ported_channels(self):
        out = run('emit-yaml', '--cutoff-hz', '400', '--taps', '255', '--port-tuning-hz', '30', '--subsonic-hpf-hz',
                  '25', '--channels', '2', '--json')[1]
        roles = [item['role'] for item in json.loads(out)['lint']['report']['channels']]
        self.assertEqual(roles, ['ported_sub', 'ported_sub'])

    def test_emit_yaml_from_taps(self):
        out = run('emit-yaml', '--input', '-', '--limiter-dbfs', '-3', stdin=b'[0.5, 0.25]')[1]
        self.assertEqual(out, fir.emit_camilladsp_yaml([0.5, 0.25], limiter_dbfs=-3.0))

    def test_emit_yaml_keeps_an_unsafe_filter(self):
        status, out, err = run('emit-yaml', '--preset', 'unsafe_tweeter_hpf_fail')
        self.assertEqual((status, out), (1, ''))
        self.assertTrue(err.startswith('UNSAFE_TWEETER_HPF_FAIL: '))
        found = json.loads(run('emit-yaml', '--preset', 'unsafe_tweeter_hpf_fail', '--json')[1])
        self.assertEqual((found['ok'], found['config'], found['yaml']), (False, None, None))

    def test_emit_yaml_wrong_channels(self):
        self.assertIn('channels:', self.bad('emit-yaml', *self.ARGS, '--channels', '0'))

    def test_presets_text(self):
        status, out, _ = run('presets')
        self.assertEqual(status, 0)
        self.assertTrue(all(name in out for name in VERDICTS))

    def test_presets_json(self):
        self.assertEqual(json.loads(run('presets', '--json')[1]), fir.list_presets())

    def test_presets_need_a_choice_for_options(self):
        self.assertIn('--all', self.bad('presets', '--taps', '63'))

    def test_presets_one(self):
        self.assertEqual(run('presets', '--preset', 'too_few_taps_40hz_warn')[0], 0)
        self.assertEqual(run('presets', '--preset', 'unsafe_tweeter_hpf_fail')[0], 1)

    def test_all(self):
        with mock.patch.object(fir, 'check_design', design):
            for command in ('presets', 'analyze', 'design'):
                with self.subTest(command):
                    status, out, _ = run(command, '--all', '--json')
                    found = json.loads(out)
                    self.assertEqual((status, found['verdict']), (1, 'FAIL'))
                    self.assertEqual({item['preset']: item['verdict'] for item in found['reports']},
                                     {name: verdict for name, (verdict, _) in VERDICTS.items()})
                    self.assertEqual('taps' in found['reports'][0], command == 'design')

    def test_all_text(self):
        with mock.patch.object(fir, 'check_design', design):
            status, out, _ = run('analyze', '--all')
        self.assertEqual((status, out.count('FIR filter: ')), (1, len(VERDICTS)))
        self.assertIn('Summary:', out)

    def test_all_excludes_others(self):
        self.bad('analyze', '--all', '--preset', 'low_latency_tv_fir_safe')
        self.assertIn('input:', self.bad('analyze', '--all', '--input', '-'))
        self.bad('emit-yaml', '--all')

    def test_wrong_arguments(self):
        for args in ((), ('unknown',), ('design', '--colour', 'red'), ('design', '--taps', '6.5'),
                     ('design', '--cutoff', '100'), ('design', '--gain-db', '-inf'), ('design', '--preset', 'x'),
                     ('design', *self.ARGS, 'left')):
            with self.subTest(args):
                self.bad(*args)

    def test_help(self):
        for args in (('--help',), *((name, '--help') for name in ('design', 'analyze', 'emit-yaml', 'presets'))):
            with self.subTest(args):
                status, out, err = run(*args)
                self.assertEqual((status, err), (0, ''))
                self.assertIn('usage:', out)

    def test_closed_output(self):
        with mock.patch.object(sys, 'stdout', None):
            self.assertEqual(fir.main(['design', *self.ARGS]), 0)

    def test_closed_error_output_does_not_reach_stdout(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, 'stderr', None):
            self.assertEqual(fir.main(['design', '--cutoff-hz', '1']), 2)
        self.assertEqual(out.getvalue(), '')


def _option(self, option, text, name, wanted):
    args = [*self.ARGS, option, text, *(['--high-cutoff-hz', '9000'] if wanted == 'bandpass' else [])]
    status, out, _ = run('analyze', *args, '--json')
    self.assertIn(status, (0, 1))
    self.assertEqual(json.loads(out)['inputs'][name], wanted)


def _bad_number(self, option, name):
    for value in ('nan', 'inf', '1e9'):
        self.assertIn(f'error: {name}:', self.bad('design', *self.ARGS, option, value))


for option, text, name, wanted in (
        ('--fs', '96000', 'sample_rate_hz', 96000), ('--taps', '65', 'num_taps', 65),
        ('--filter-type', 'bandpass', 'filter_type', 'bandpass'), ('--cutoff-hz', '3000', 'cutoff_hz', 3000.0),
        ('--target-cutoff-hz', '2500', 'target_cutoff_hz', 2500.0), ('--shelf-type', 'high', 'shelf_type', 'high'),
        ('--window', 'hann', 'window', 'hann'), ('--phase', 'minimum', 'phase', 'minimum'),
        ('--kaiser-beta', '7', 'kaiser_beta', 7.0), ('--gain-db', '-3', 'gain_db', -3.0),
        ('--limiter-dbfs', '-4', 'limiter_dbfs', -4.0), ('--delay-ms', '3', 'delay_ms', 3.0),
        ('--latency-budget-ms', '9', 'latency_budget_ms', 9.0),
        ('--latency-severity', 'FAIL', 'latency_severity', 'FAIL'), ('--role', 'midrange', 'role', 'midrange'),
        ('--enclosure-type', 'ported', 'enclosure_type', 'ported'), ('--port-tuning-hz', '33', 'port_tuning_hz', 33.0),
        ('--subsonic-hpf-hz', '26', 'subsonic_hpf_hz', 26.0), ('--play-cap-minutes', '60', 'play_cap_minutes', 60.0)):
    add(CommandLineTests, 'option_' + name, _option, option, text, name, wanted)
    if type(wanted) in (int, float) and name != 'num_taps':
        add(CommandLineTests, 'bad_' + name, _bad_number, option, name)


# ---- broken pipes --------------------------------------------------------------------------------
class PipeTests(Case):
    """A real process whose reader has already left: the verdict stays and stderr has no traceback."""

    def closed(self, *args, both=False):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.fir_filter_engine', *args], cwd=ROOT,
                                  stdin=subprocess.DEVNULL, stdout=writer, stderr=writer if both else subprocess.PIPE,
                                  timeout=60)
        finally:
            os.close(writer)
        return done.returncode, (done.stderr or b'').decode()

    def test_both_closed(self):
        self.assertEqual(self.closed('design', '--cutoff-hz', '1', both=True)[0], 2)

    def test_error(self):
        status, err = self.closed('design', '--play-cap-minutes', '241', '--cutoff-hz', '100')
        self.assertEqual((status, err), (2, 'error: play_cap_minutes: must be a finite number from 1 to 240 min\n'))

    def test_reader_that_leaves_early(self):
        for name, wanted in (('linear_phase_2k_tweeter_hpf_safe', 0), ('unsafe_tweeter_hpf_fail', 1)):
            with self.subTest(name), subprocess.Popen(
                    [sys.executable, '-B', '-m', 'garage_audio.fir_filter_engine', 'analyze', '--preset', name],
                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                process.stdout.close()
                self.assertEqual((process.stderr.read(), process.wait(60)), (b'', wanted))

    def test_deep_input_in_a_real_process(self):
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.fir_filter_engine', 'analyze', '--input', '-'],
                              cwd=ROOT, input=b'[' * 500000, capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (2, b'', b'error: input: nested deeper than 32 levels\n'))

    def test_error_as_json(self):
        status, err = self.closed('design', '--cutoff-hz', '1', '--json')
        self.assertEqual(status, 2)
        self.assertTrue(err.startswith('error: cutoff_hz:') and err.count('\n') == 1, err)


def _pipe(self, status, *args):
    self.assertEqual(self.closed(*args), (status, ''))


for label, status, args in (
        ('pass', 0, ('design', '--preset', 'linear_phase_2k_tweeter_hpf_safe')),
        ('pass_json', 0, ('design', '--preset', 'linear_phase_2k_tweeter_hpf_safe', '--json')),
        ('warn', 0, ('analyze', '--preset', 'too_few_taps_40hz_warn')),
        ('fail', 1, ('analyze', '--preset', 'unsafe_tweeter_hpf_fail')),
        ('fail_json', 1, ('analyze', '--preset', 'unsafe_tweeter_hpf_fail', '--json')),
        ('yaml', 0, ('emit-yaml', '--preset', 'linear_phase_2k_tweeter_hpf_safe')),
        ('warn_json', 0, ('analyze', '--preset', 'too_few_taps_40hz_warn', '--json')),
        ('warn_yaml', 0, ('emit-yaml', '--preset', 'too_few_taps_40hz_warn')),
        ('fail_preset', 1, ('presets', '--preset', 'unsafe_tweeter_hpf_fail')),
        ('list', 0, ('presets',)), ('help', 0, ('--help',)), ('design_help', 0, ('design', '--help'))):
    add(PipeTests, label, _pipe, status, *args)


# ---- JSON input ----------------------------------------------------------------------------------
class JsonTests(Case):
    def test_reads_bytes_and_text(self):
        self.assertEqual(fir.parse_json_input(b'{"a": [1, 2.5]}'), {'a': [1, 2.5]})
        self.assertEqual(fir.parse_json_input('[1]'), [1])

    def test_depth(self):
        deepest = '[' * fir.MAX_JSON_DEPTH + ']' * fir.MAX_JSON_DEPTH
        self.assertTrue(fir.parse_json_input(deepest))
        self.refused('input: nested', fir.parse_json_input, '[' + deepest + ']')

    def test_very_deep(self):
        for text in ('[' * 500000, '{"a":' * 100000, '[{"a":' * 90000):
            self.refused('input: nested', fir.parse_json_input, text)

    def test_brackets_in_a_text_are_no_depth(self):
        self.assertEqual(fir.parse_json_input(json.dumps(['["\\' * 100])), ['["\\' * 100])

    def test_many_lists_in_a_row_are_not_deep(self):
        self.assertEqual(len(fir.parse_json_input('[' + ','.join(['[]'] * 500) + ']')), 500)

    def test_size(self):
        padding = b' ' * (fir.MAX_INPUT_BYTES - 3)
        self.assertEqual(fir.parse_json_input(b'[1]' + padding), [1])
        self.refused('input: larger', fir.parse_json_input, b'[1]' + padding + b' ')

    def test_oversized_input_on_the_command_line(self):
        status, _, err = run('analyze', '--input', '-', stdin=b' ' * (fir.MAX_INPUT_BYTES + 1))
        self.assertEqual(status, 2)
        self.assertIn('larger than', err)

    def test_not_finite(self):
        for text in ('[NaN]', '[Infinity]', '[-Infinity]', '{"a": NaN}'):
            with self.subTest(text):
                self.refused('input:', fir.parse_json_input, text)

    def test_repeated_key(self):
        self.refused('input: a key', fir.parse_json_input, '{"a": 1, "a": 2}')

    def test_other_types(self):
        for value in (None, 1, [1], {}):
            with self.subTest(value):
                self.refused('input:', fir.parse_json_input, value)


def _malformed(self, data):
    self.assertEqual(self.refused('input:', fir.parse_json_input, data).code, 'invalid_input')
    self.assertEqual(run('analyze', '--input', '-', stdin=data)[0], 2)


for label, data in {'empty': b'', 'open': b'[1, 2', 'comma': b'[1,]', 'words': b'taps', 'quotes': b"{'a': 1}",
                    'two': b'[1] [2]', 'closed': b']', 'not_utf8': b'["\xff"]', 'nul': b'\0', 'utf16': b'\xff\xfe[\0',
                    'digits': b'[' + b'9' * 5000 + b']'}.items():
    add(JsonTests, f'malformed_{label}', _malformed, data)


class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom) and not node.level}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_writes_nothing_and_starts_nothing(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        self.assertFalse(names & {'subprocess', 'socket', 'shutil', 'urllib', 'ctypes'})
        self.assertFalse([node for node in ast.walk(self.TREE) if isinstance(node, ast.Call)
                          and getattr(node.func, 'id', None) == 'open'])

    def test_public_functions_have_a_docstring(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)


# ---- boundaries and attacks ----------------------------------------------------------------------
class BoundaryTests(Case):
    """The last value that is safe and the next one that is not."""

    def test_tweeter_floor(self):
        for cutoff, safe in ((800.0, True), (math.nextafter(800.0, 0), False), (799.999, False)):
            with self.subTest(cutoff):
                made = design(filter_type='highpass', cutoff_hz=cutoff, num_taps=1023, role='tweeter')
                self.assertEqual((made.ok, 'UNSAFE_TWEETER_HPF_FAIL' in made.codes), (safe, not safe))

    def test_stated_corner_cannot_talk_a_kernel_safe(self):
        low = design(filter_type='highpass', cutoff_hz=400.0, num_taps=1023).taps
        for stated in (800.0, 2000.0, 20000.0):
            self.assertFalse(fir.analyze_fir_taps(low, role='tweeter', cutoff_hz=stated).ok)

    def test_ported_floor(self):
        for tuning in (18.0, 25.0, 18 / 0.7, 26.0, 33.3, 47.1, 200.0):
            floor = max(18.0, 0.7 * tuning)
            for corner, safe in ((floor, True), (floor - 0.001, False)):
                with self.subTest(tuning=tuning, corner=corner):
                    found = fir.analyze_fir_taps([0.5], port_tuning_hz=tuning, subsonic_hpf_hz=corner)
                    self.assertEqual((found.ok, 'UNSAFE_PORTED_SUBSONIC_FAIL' in found.codes), (safe, not safe))

    def test_neighbours_of_the_limits(self):
        for name in ('limiter_dbfs', 'delay_ms', 'play_cap_minutes'):
            low, high, _ = fir.LIMITS[name]
            for value in (low, high):
                self.assertEqual(getattr(fir.FIRContext(**{name: value}), name), value)
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF)):
                with self.subTest(name=name, value=value):
                    self.refused(name + ':', fir.FIRContext, **{name: value})

    def test_limits_on_the_command_line(self):
        for option, good, bad in (('--limiter-dbfs', ('-12.0', '-0.1'), ('-12.001', '-0.099', '0', '3')),
                                  ('--delay-ms', ('0.0', '20.0'), ('-0.001', '20.001')),
                                  ('--play-cap-minutes', ('1', '240'), ('0', '0.999', '240.001', '241'))):
            for value in good:
                with self.subTest(option=option, value=value):
                    self.assertEqual(run('analyze', '--input', '-', option, value, stdin=b'[0.5]')[0], 0)
            for value in bad:
                with self.subTest(option=option, value=value):
                    status, out, err = run('analyze', '--input', '-', option, value, stdin=b'[0.5]')
                    self.assertEqual((status, out, err.count('\n')), (2, '', 1), err)

    def test_numbers_that_are_none_in_json(self):
        for name in fir.LIMITS:
            for value in ('true', 'false', 'NaN', 'Infinity', '-Infinity', '1e999', '"1"', '[]'):
                with self.subTest(name=name, value=value):
                    others = {key: item for key, item in SHORT.items() if key != name}
                    data = f'{json.dumps(others)[:-1]}, "{name}": {value}}}'
                    status, out, _ = run('design', '--input', '-', stdin=data.encode())
                    self.assertEqual((status, out), (2, ''))

    def test_peak_between_bins_of_the_longest_kernel(self):
        # The transform is only four times as long here, so the raw bins are up to 0.2 dB too low.
        count, turns = fir.MAX_TAPS, (12345 + 0.125) / fir.MAX_TAPS
        taps = [2.0003 / count * math.cos(2 * math.pi * turns * index) for index in range(count)]
        self.assertGreater(fir.peak_gain(taps)[0], fir.GAIN_EPSILON_DB)

    def test_exchanged_taps_are_measured_again(self):
        made = design(**SHORT)
        for forged in (dataclasses.replace(made, taps=(3.0,)), dataclasses.replace(made, taps=(0.9, 0.9))):
            self.assertTrue(forged.ok)      # the old analysis
            for function in (fir.build_camilladsp_config, fir.emit_camilladsp_yaml):
                with self.assertRaises(fir.FIRSafetyError) as caught:
                    function(forged)
                self.assertEqual(caught.exception.code, 'FIR_POSITIVE_GAIN_FORBIDDEN')
        self.refused('taps[0]:', fir.build_camilladsp_config, dataclasses.replace(made, taps=(NAN,)))

    def test_linter_accepts_what_the_gain_tolerance_accepts(self):
        config = fir.build_camilladsp_config([10 ** (0.0009 / 20)])
        self.assertTrue(fir.verify_camilladsp_config(config)['safe'])

    def test_linter_accepts_the_lowest_ported_corner(self):
        for tuning in (25.0, 30.0, 60.0):
            corner = max(18.0, 0.7 * tuning)
            made = design(cutoff_hz=400.0, num_taps=255, phase='minimum', port_tuning_hz=tuning, subsonic_hpf_hz=corner)
            config = yaml_reader().parse_yaml(fir.emit_camilladsp_yaml(made))
            with self.subTest(tuning):
                report = dsp_linter.lint_dsp_config(config, ported_sub_channels=[0], port_tuning_hz=tuning)
                self.assertEqual((report['verdict'], report['safe']), ('pass', True), report)


class FullOutputTests(Case):
    """An output that cannot be written is an error, and never looks like a verdict."""

    def full(self, *args):
        with open('/dev/full', 'w') as sink:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.fir_filter_engine', *args], cwd=ROOT,
                                  stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.PIPE, timeout=60)
        return done.returncode, done.stderr.decode()

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_full_disk(self):
        for args, start in ((('design', '--preset', 'linear_phase_2k_tweeter_hpf_safe'), 'error: output:'),
                            (('analyze', '--preset', 'unsafe_tweeter_hpf_fail', '--json'), 'error: output:'),
                            (('--help',), 'error: output:'),
                            (('design', '--cutoff-hz', '1', '--json'), 'error: cutoff_hz:')):
            with self.subTest(args):
                status, err = self.full(*args)
                self.assertEqual((status, err.count('\n')), (2, 1), err)
                self.assertTrue(err.startswith(start), err)


# ---- documentation -------------------------------------------------------------------------------
class DocumentationTests(Case):
    TEXT = (ROOT / 'docs/fir-filter-engine.md').read_text(encoding='utf-8')
    EXAMPLE = re.compile(r'^```(sh|python)\n(.*?)^```\n\n```(?:text|json|yaml)\n(.*?)^```$', re.S | re.M)

    def test_examples_print_what_the_page_shows(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertEqual(len(examples), len(re.findall(r'^```(?:sh|python)$', self.TEXT, re.M)))

        def output(example):
            kind, code, _ = example
            command = ['bash', '-c', code] if kind == 'sh' else [sys.executable, '-B', '-c', code]
            return subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=120).stdout.decode()
        with ThreadPoolExecutor(4) as pool:
            for (_, code, wanted), found in zip(examples, pool.map(output, examples)):
                with self.subTest(code):
                    self.assertEqual(found, wanted)

    def test_every_preset_with_its_verdict(self):
        for name, (verdict, found) in VERDICTS.items():
            row = next(line for line in self.TEXT.splitlines() if line.startswith(f'| `{name}`'))
            for text in (verdict, *found):
                self.assertIn(f'`{text}`', row)

    def test_every_option_is_listed(self):
        for name in fir._HELP:
            self.assertIn(f"`{fir._OPTIONS.get(name, '--' + name.replace('_', '-'))}`", self.TEXT)

    def test_no_host_values(self):
        for path in (MODULE, ROOT / 'docs/fir-filter-engine.md'):
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(re.search(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])|/(?:home|Users)/'
                                        r'|(?i:(?<![0-9a-f])[0-9a-f]{2}(?::[0-9a-f]{2}){5})', text), path)


if __name__ == '__main__':
    unittest.main()
