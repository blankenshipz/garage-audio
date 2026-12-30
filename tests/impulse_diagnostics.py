"""Decay, clarity, reflections, polarity, noise, safe levels, presets, JSON input and command line of the impulse engine.

Standard library only, on a temporary directory. No device, sound or network. Every value is synthetic, and the
expected numbers are worked out here from the formulas, not taken from the module.

``@table(...)`` makes one test method for each row, so that each boundary runs, fails and is counted on its own.
"""
import contextlib
import functools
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import impulse_diagnostics as ir

ROOT = Path(__file__).resolve().parents[1]
RATE = 8000
NAN, INF = math.nan, math.inf
HUGE = 10 ** 400  # an int that no float can hold
BAD_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'list': [1],
               'huge_int': HUGE}
Error = ir.ImpulseDiagnosticsError


# ---- helpers -------------------------------------------------------------------------------------
def table(rows):
    """Turn a test method into one method per row; ``rows`` maps the end of its name to its arguments."""
    def mark(function):
        function.rows = rows
        return function
    return mark


def expand(cls):
    """Class decorator that puts the methods of each ``@table`` in its place."""
    for name, function in list(vars(cls).items()):
        rows = getattr(function, 'rows', None)
        if rows is None:
            continue
        delattr(cls, name)
        for label, arguments in rows.items():
            full = f'{name}__{label}'
            if hasattr(cls, full):
                raise RuntimeError(f'{full} exists twice')

            def method(self, function=function, arguments=arguments):
                function(self, *(arguments if isinstance(arguments, tuple) else (arguments,)))
            method.__name__, method.__doc__ = full, None
            setattr(cls, full, method)
    return cls


def label(value):
    return re.sub(r'\W', '_', str(value).replace('-', 'minus_').replace('.', 'p'))


def rows(*values):
    return {label(value): (value,) for value in values}


def exponential(rt60, seconds=None, peak=0.5, rate=RATE):
    """A pure decay of 60 dB in ``rt60``, by default for 84 dB."""
    step = 10 ** (-3 / (rt60 * rate))
    return [peak * step ** index for index in range(round((seconds or 1.4 * rt60) * rate))]


def spikes(*pulses, seconds=0.5, rate=RATE):
    """Digital silence with pulses of (time in ms, amplitude)."""
    values = [0.0] * round(seconds * rate)
    for milliseconds, amplitude in pulses:
        values[round(milliseconds * rate / 1000)] = amplitude
    return values


def two_slopes(fast=0.05, slow=2.0, knee_db=-49.0, seconds=1.2):
    """A decay that falls fast to ``knee_db`` and slowly after it, as in coupled rooms.

    The slow part has slow / fast = 40 times the energy at the same level, so that the knee of the integral is 16 dB
    higher, at -33 dB and within the range of T30.
    """
    knee = knee_db / -60 * fast
    return [0.5 * 10 ** ((-60 * time / fast if time < knee else knee_db - 60 * (time - knee) / slow) / 20)
            for time in (index / RATE for index in range(round(seconds * RATE)))]


def constant_noise(snr_db, before=0, count=4000):
    """A pulse of 0.5 with a constant alternating noise that is exactly ``snr_db`` below it."""
    level = 0.5 * 10 ** (-snr_db / 20)
    values = [level * (-1) ** index for index in range(count)]
    values[before] = 0.5
    return values


def audit(**changes):
    """The report on a good synthetic room at a low rate, with changes."""
    return ir.audit_impulse(**{'rt60_s': 0.45, 'sample_rate_hz': RATE, 'noise_floor_dbfs': -90.0, 'seed': 1,
                               **changes})


def codes(report):
    findings = report['findings'] if isinstance(report, dict) else [item.to_dict() for item in report.findings]
    return [item['code'] for item in findings]


@functools.cache
def preset(name):
    return ir.audit_impulse(name)


def run(*arguments):
    """(exit code, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = ir.main(list(arguments))
        except SystemExit as end:
            code = end.code or 0
    return code, out.getvalue(), err.getvalue()


# ---- decay ---------------------------------------------------------------------------------------
@expand
class EnergyDecay(unittest.TestCase):
    @table({f'rt60_{label(rt60)}__{level}_db': (rt60, level)
            for rt60 in (0.25, 0.5, 0.8, 1.4) for level in (-5, -10, -20, -30, -50)})
    def test_curve_falls_on_the_line(self, rt60, level):
        """Within 1.5 samples and 0.1 % of RT60, as the end of the decay is subtracted as if it were noise."""
        curve = {item['level_db']: item['time_ms'] for item in ir.energy_decay(exponential(rt60), RATE).curve}
        self.assertAlmostEqual(curve[level], 1000 * rt60 * level / -60, delta=1.5 * 1000 / RATE + rt60)

    def test_curve_starts_at_zero(self):
        self.assertEqual(ir.energy_decay(exponential(0.5), RATE).curve[0], {'level_db': 0.0, 'time_ms': 0.0})

    def test_curve_times_never_fall(self):
        times = [item['time_ms'] for item in audit().decay.curve]
        self.assertEqual(times, sorted(times))

    def test_curve_ends_within_the_range(self):
        decay = audit(noise_floor_dbfs=-70.0).decay
        self.assertLessEqual(-decay.curve[-1]['level_db'], decay.decay_range_db)

    def test_backward_integral_without_noise(self):
        self.assertEqual(ir._energy_curve([4.0, 2.0, 1.0], 0.0, 3, 0.0), [7.0, 3.0, 1.0])

    def test_backward_integral_subtracts_the_noise(self):
        self.assertEqual(ir._energy_curve([4.0, 2.0, 1.0], 0.5, 3, 0.0), [5.5, 2.0, 0.5])

    def test_backward_integral_adds_the_energy_beyond(self):
        self.assertEqual(ir._energy_curve([4.0, 2.0, 1.0], 0.0, 3, 1.5), [8.5, 4.5, 2.5])

    def test_backward_integral_ends_where_told(self):
        self.assertEqual(ir._energy_curve([4.0, 2.0, 1.0], 0.0, 2, 0.0), [6.0, 2.0])

    def test_backward_integral_never_rises(self):
        curve = ir._energy_curve([4.0, 0.0, 1.0, 0.0], 0.5, 4, 0.0)
        self.assertEqual(curve, sorted(curve, reverse=True))

    @table(rows(-50.0, -60.0, -70.0, -80.0))
    def test_truncation_is_where_the_tail_meets_the_noise(self, floor):
        rt60, tail = 0.5, 0.5 * 0.1 / math.sqrt(3)  # the RMS of an even distribution
        crossing = 1000 * rt60 * (20 * math.log10(tail) - floor) / 60
        found = audit(rt60_s=rt60, noise_floor_dbfs=floor, duration_s=1.0).decay.truncation_ms
        self.assertAlmostEqual(found, crossing, delta=40)

    def test_truncation_comes_earlier_with_more_noise(self):
        ends = [audit(noise_floor_dbfs=floor).decay.truncation_ms for floor in (-50.0, -65.0, -80.0)]
        self.assertEqual(ends, sorted(set(ends)))

    def test_noise_does_not_lengthen_the_decay(self):
        """Without truncation, 1.5 s of noise at -70 dBFS would add a long flat tail."""
        self.assertAlmostEqual(audit(noise_floor_dbfs=-70.0, duration_s=2.0).decay.rt60_s, 0.45, delta=0.45 * 0.05)

    @table(rows(1, 100, 4000, 16000))
    def test_padding_does_not_change_the_decay(self, count):
        values = exponential(0.5)
        plain, padded = (ir.energy_decay(item, RATE) for item in (values, values + [0.0] * count))
        self.assertEqual(padded, plain)

    def test_time_before_the_arrival_does_not_count(self):
        values = exponential(0.5)
        self.assertAlmostEqual(ir.energy_decay([0.0] * 400 + values, RATE).t30_s, ir.energy_decay(values, RATE).t30_s,
                               places=4)

    def test_level_does_not_change_the_decay(self):
        quiet, loud = (ir.energy_decay(exponential(0.5, peak=peak), RATE).t30_s for peak in (0.01, 0.9))
        self.assertAlmostEqual(quiet, loud, places=9)

    def test_only_noise_has_no_decay(self):
        decay = ir.energy_decay(constant_noise(10), RATE)
        self.assertEqual((decay.rt60_s, decay.decay_range_db, decay.curve), (None, 0.0, ()))

    def test_one_pulse_has_no_decay(self):
        self.assertIsNone(ir.energy_decay(spikes((0, 0.5)), RATE).rt60_s)


TIMES = (0.25, 0.5, 0.8, 1.4)
FITS = ('edt_s', 't20_s', 't30_s')


@expand
class Regression(unittest.TestCase):
    @table({f'{fit}__{label(rt60)}': (rt60, fit) for rt60 in TIMES for fit in FITS})
    def test_pure_decay(self, rt60, fit):
        self.assertAlmostEqual(getattr(ir.energy_decay(exponential(rt60), RATE), fit), rt60, delta=rt60 * 0.001)

    @table({f'{fit}__{label(rt60)}': (rt60, fit) for rt60 in TIMES for fit in FITS})
    def test_synthetic_room(self, rt60, fit):
        self.assertAlmostEqual(getattr(audit(rt60_s=rt60, sample_rate_hz=16000).decay, fit), rt60, delta=rt60 * 0.08)

    @table({f'{rate}_hz': (rate,) for rate in (8000, 22050, 44100, 48000, 96000)})
    def test_sample_rate_does_not_matter(self, rate):
        self.assertAlmostEqual(ir.energy_decay(exponential(0.3, rate=rate), rate).t30_s, 0.3, delta=0.0003)

    @table(rows(*TIMES))
    def test_pure_decay_has_a_perfect_fit(self, rt60):
        self.assertGreater(ir.energy_decay(exponential(rt60), RATE).r_squared, 0.99999)

    # A pure decay that ends after some dB reaches about that far above its own end.
    @table({'t30': (55, 'T30'), 't20': (40, 'T20'), 'edt': (27, 'EDT'), 'none': (15, None)})
    def test_source_falls_back(self, decibels, source):
        decay = ir.energy_decay(exponential(0.8, 0.8 * decibels / 60), RATE)
        self.assertEqual(decay.rt60_source, source)
        self.assertEqual(decay.rt60_s, {'T30': decay.t30_s, 'T20': decay.t20_s, 'EDT': decay.edt_s, None: None}[source])

    @table({'t30': (55, (True, True, True)), 't20': (40, (True, True, False)), 'edt': (27, (True, False, False)),
            'none': (15, (False, False, False))})
    def test_a_fit_needs_its_range(self, decibels, available):
        decay = ir.energy_decay(exponential(0.8, 0.8 * decibels / 60), RATE)
        self.assertEqual(tuple(getattr(decay, fit) is not None for fit in FITS), available)

    @table({'high_noise': (-70.0, 'T20'), 'low_noise': (-90.0, 'T30'), 'too_much_noise': (-40.0, None)})
    def test_source_falls_back_with_noise(self, floor, source):
        self.assertEqual(audit(rt60_s=0.8, noise_floor_dbfs=floor, sample_rate_hz=16000).decay.rt60_source, source)

    def test_unknown_rt60_is_a_warning(self):
        report = audit(noise_floor_dbfs=-40.0)
        self.assertIn('RT60_UNAVAILABLE_WARN', codes(report))
        self.assertIsNone(report.decay.room_class)
        self.assertEqual(report.recommended_eq_cuts, ())

    def test_unknown_rt60_has_no_fit(self):
        decay = audit(noise_floor_dbfs=-40.0).decay
        self.assertEqual((decay.rt60_source, decay.r_squared), (None, None))

    def test_line_of_exact_points(self):
        slope, offset, r_squared = ir._line([0, 1, 2, 3], [1, 3, 5, 7])
        self.assertEqual((slope, offset, r_squared), (2, 1, 1))

    def test_line_r_squared_by_hand(self):
        """Sxy^2 / (Sxx Syy) is 1 / (2 * 2/3) for the first and 1 / (2 * 2) for the second."""
        self.assertAlmostEqual(ir._line([0, 1, 2], [0, 1, 1])[2], 0.75)
        self.assertAlmostEqual(ir._line([0, 1, 2], [0, 2, 1])[2], 0.25)

    def test_line_through_equal_times_is_none(self):
        self.assertIsNone(ir._line([1, 1], [0, 5]))

    def test_line_through_one_point_is_none(self):
        self.assertIsNone(ir._line([1], [0]))

    def test_flat_line_explains_nothing(self):
        self.assertEqual(ir._line([0, 1, 2], [4, 4, 4])[2], 0.0)

    def test_two_slopes_have_a_poor_fit(self):
        self.assertLess(ir.energy_decay(two_slopes(), RATE).r_squared, 0.90)

    def test_two_slopes_warn(self):
        self.assertIn('NON_EXPONENTIAL_DECAY_WARN', codes(ir.audit_impulse(samples=two_slopes(), sample_rate_hz=RATE)))

    def test_two_slopes_do_not_fail(self):
        self.assertEqual(ir.audit_impulse(samples=two_slopes(), sample_rate_hz=RATE).status, 'WARN')

    def test_one_slope_does_not_warn(self):
        self.assertNotIn('NON_EXPONENTIAL_DECAY_WARN', codes(audit()))

    @table({'below': (0.8999, True), 'at_limit': (0.90, False), 'above': (0.9001, False), 'zero': (0.0, True)})
    def test_r_squared_limit(self, r_squared, warned):
        decay = ir.Decay(0.5, 0.5, 0.5, 0.5, 'T30', r_squared, 'ideal_garage', 60.0, 500.0, ())
        found = [item.code for item in ir._judge_decay(decay)[0]]
        self.assertEqual('NON_EXPONENTIAL_DECAY_WARN' in found, warned)


@expand
class RoomClass(unittest.TestCase):
    @table({label(value): (value, name) for value, name in (
        (0.05, 'dry'), (0.2, 'dry'), (0.349, 'dry'), (0.34999, 'dry'),
        (0.35, 'ideal_garage'), (0.351, 'ideal_garage'), (0.5, 'ideal_garage'), (0.649, 'ideal_garage'),
        (0.65, 'ideal_garage'), (0.65001, 'live_warn'), (0.651, 'live_warn'), (0.9, 'live_warn'),
        (1.099, 'live_warn'), (1.10, 'live_warn'), (1.10001, 'cavernous_warn'), (1.101, 'cavernous_warn'),
        (5.0, 'cavernous_warn'), (1, 'live_warn'))})
    def test_boundaries(self, value, name):
        self.assertEqual(ir.classify_rt60(value), name)

    @table({**BAD_NUMBERS, 'zero': 0, 'negative': -0.5, 'none': None})
    def test_refuses(self, value):
        with self.assertRaisesRegex(Error, '^rt60_s'):
            ir.classify_rt60(value)

    @table({'dry': (0.25, 'RT60_OK'), 'ideal_garage': (0.5, 'RT60_OK'), 'live_warn': (0.8, 'RT60_LIVE_WARN'),
            'cavernous_warn': (1.4, 'RT60_CAVERNOUS_WARN')})
    def test_finding(self, rt60, code):
        self.assertIn(code, codes(audit(rt60_s=rt60)))

    @table({'dry': (0.25, 0), 'ideal_garage': (0.5, 0), 'live_warn': (0.8, 1), 'cavernous_warn': (1.4, 1)})
    def test_eq_is_only_cut(self, rt60, count):
        cuts = audit(rt60_s=rt60).recommended_eq_cuts
        self.assertEqual(len(cuts), count)
        self.assertTrue(all(cut.gain_db <= 0 for cut in cuts))

    @table(rows(0.1, 1e-9, 3.0, NAN, INF, True))
    def test_a_boost_cannot_be_recommended(self, gain):
        with self.assertRaises(Error):
            ir.EqCut(100.0, 1.0, gain, 'x')

    def test_a_cut_of_zero_is_allowed(self):
        self.assertEqual(ir.EqCut(100.0, 1.0, 0.0, 'x').gain_db, 0.0)


# ---- clarity -------------------------------------------------------------------------------------
@expand
class ClarityMetrics(unittest.TestCase):
    def measure(self, *pulses):
        return ir.clarity(spikes(*pulses), RATE)

    def test_only_early(self):
        result = self.measure((0, 0.5))
        self.assertEqual((result.c50_db, result.c80_db, result.d50_percent), (100.0, 100.0, 100.0))

    def test_early_reflection_is_early(self):
        self.assertAlmostEqual(self.measure((0, 0.5), (30, 0.4)).d50_percent, 100.0)

    def test_equal_halves_have_c50_of_zero(self):
        self.assertAlmostEqual(self.measure((0, 0.5), (100, 0.5)).c50_db, 0.0)

    def test_equal_halves_have_c80_of_zero(self):
        self.assertAlmostEqual(self.measure((0, 0.5), (100, 0.5)).c80_db, 0.0)

    def test_equal_halves_have_d50_of_fifty(self):
        self.assertAlmostEqual(self.measure((0, 0.5), (100, 0.5)).d50_percent, 50.0)

    def test_between_the_limits_counts_only_for_c80(self):
        result = self.measure((0, 0.5), (60, 0.5))
        self.assertAlmostEqual(result.c50_db, 0.0)
        self.assertEqual(result.c80_db, 100.0)

    LATE = ((0, 0.5), (100, 0.5), (150, 0.5), (200, 0.5))

    def test_late_dominant_c50(self):
        self.assertAlmostEqual(self.measure(*self.LATE).c50_db, 10 * math.log10(1 / 3))

    def test_late_dominant_c80(self):
        self.assertAlmostEqual(self.measure(*self.LATE).c80_db, 10 * math.log10(1 / 3))

    def test_late_dominant_d50(self):
        self.assertAlmostEqual(self.measure(*self.LATE).d50_percent, 25.0)

    @table({'c50_before': (49.875, 'c50_db', 100.0), 'c50_at': (50, 'c50_db', 0.0),
            'c80_before': (79.875, 'c80_db', 100.0), 'c80_at': (80, 'c80_db', 0.0)})
    def test_limit(self, milliseconds, field, expected):
        self.assertAlmostEqual(getattr(self.measure((0, 0.5), (milliseconds, 0.5)), field), expected)

    @table({f'{field}__{label(rt60)}': (rt60, field, limit) for rt60 in TIMES
            for field, limit in (('c50_db', 0.05), ('c80_db', 0.08))})
    def test_exponential_ratio(self, rt60, field, limit):
        """The energy after t is 10^(-6 t / rt60) of the whole."""
        late = 10 ** (-6 * limit / rt60)
        found = getattr(ir.clarity(exponential(rt60), RATE), field)
        self.assertAlmostEqual(found, 10 * math.log10((1 - late) / late), delta=0.02)

    @table(rows(*TIMES))
    def test_exponential_d50(self, rt60):
        self.assertAlmostEqual(ir.clarity(exponential(rt60), RATE).d50_percent, 100 * (1 - 10 ** (-0.3 / rt60)),
                               delta=0.05)

    def test_delay_of_the_arrival_does_not_matter(self):
        self.assertAlmostEqual(self.measure((20, 0.5), (120, 0.5)).c50_db, 0.0)

    def test_noise_after_the_decay_does_not_count(self):
        short, long = (audit(noise_floor_dbfs=-60.0, duration_s=seconds).clarity.c50_db for seconds in (0.6, 3.0))
        self.assertAlmostEqual(short, long, delta=0.3)

    @table({'below': (1.99, 'LOW_CLARITY_WARN'), 'at_limit': (2.0, 'CLARITY_OK'), 'above': (2.01, 'CLARITY_OK')})
    def test_finding(self, c50, code):
        self.assertEqual(ir._judge_clarity(ir.Clarity(c50, 5.0, 60.0)).code, code)


# ---- reflections ---------------------------------------------------------------------------------
DELAYS = (1, 2.5, 5, 10, 20, 40)


@expand
class Reflections(unittest.TestCase):
    def find(self, *pulses, **options):
        return ir.find_reflections(spikes((10, 0.5), *((10 + time, 0.5 * gain) for time, gain in pulses)), RATE,
                                   **options)

    def one(self, milliseconds, gain=0.4, **options):
        found = self.find((milliseconds, gain), **options)
        self.assertEqual(len(found), 1)
        return found[0]

    @table(rows(*DELAYS))
    def test_delay(self, milliseconds):
        self.assertAlmostEqual(self.one(milliseconds).delay_ms, milliseconds)

    @table(rows(*DELAYS))
    def test_path_in_metres(self, milliseconds):
        self.assertAlmostEqual(self.one(milliseconds).delta_m, 0.343 * milliseconds)

    @table(rows(*DELAYS))
    def test_path_in_feet(self, milliseconds):
        self.assertAlmostEqual(self.one(milliseconds).delta_ft, 0.343 * milliseconds / 0.3048)

    @table(rows(*DELAYS))
    def test_first_null(self, milliseconds):
        self.assertAlmostEqual(self.one(milliseconds).f_null_hz, 500 / milliseconds)

    @table(rows(*DELAYS))
    def test_comb_spacing(self, milliseconds):
        self.assertAlmostEqual(self.one(milliseconds).f_comb_hz, 1000 / milliseconds)

    @table(rows(0.9, 0.5, 0.25, 0.13))
    def test_level(self, gain):
        self.assertAlmostEqual(self.one(5, gain).rel_db, 20 * math.log10(gain))

    @table(rows(0.875, 0.5, 40.125, 60))
    def test_outside_the_window(self, milliseconds):
        self.assertEqual(self.find((milliseconds, 0.4)), ())

    @table({'above': (-17.9, 1), 'at_limit': (-18.0, 0), 'below': (-18.1, 0)})
    def test_threshold(self, level, count):
        self.assertEqual(len(self.find((5, 10 ** (level / 20)))), count)

    @table({'loud': (5, -3.0, True), 'at_level': (5, -6.0, True), 'below_level': (5, -6.01, False),
            'at_time': (15, -6.0, True), 'after_time': (15.125, -3.0, False), 'late': (30, -1.0, False),
            'first': (1, -1.0, True)})
    def test_severe(self, milliseconds, level, severe):
        self.assertIs(self.one(milliseconds, 10 ** (level / 20)).severe, severe)

    @table({'severe': (0.6, 'SEVERE_EARLY_REFLECTION_WARN'), 'mild': (0.3, 'REFLECTIONS_OK')})
    def test_finding(self, gain, code):
        report = audit(early_reflections=[{'delay_ms': 5, 'gain_linear': gain}])
        self.assertIn(code, codes(report))

    def test_inverted_reflection_is_found(self):
        self.assertAlmostEqual(self.one(5, -0.5).rel_db, 20 * math.log10(0.5))

    def test_neighbouring_samples_count_once(self):
        found = self.find((5, 0.4), (5.125, 0.5), (5.25, 0.4))
        self.assertEqual([item.delay_ms for item in found], [5.125])

    def test_equal_neighbours_count_once(self):
        self.assertEqual([item.delay_ms for item in self.find((5, 0.4), (5.125, 0.4))], [5.0])

    def test_ringing_counts_once(self):
        self.assertEqual(len(self.find((5, 0.5), (5.25, -0.45), (5.5, 0.4))), 1)

    def test_separate_reflections_count_each(self):
        self.assertEqual([item.delay_ms for item in self.find((5, 0.4), (6, 0.5), (9, 0.3))], [5.0, 6.0, 9.0])

    def test_each_severe_reflection_has_one_finding(self):
        report = audit(early_reflections=[{'delay_ms': time, 'gain_linear': 0.6} for time in (3, 8)])
        self.assertEqual(codes(report).count('SEVERE_EARLY_REFLECTION_WARN'), 2)

    def test_direct_sound_is_no_reflection(self):
        self.assertEqual(self.find(), ())

    def test_noise_is_no_reflection(self):
        generator = random.Random(1)
        values = [0.5] + [generator.gauss(0, 0.05) for _ in range(4000)]
        self.assertEqual(ir.find_reflections(values, RATE), ())

    def test_speed_of_sound(self):
        self.assertAlmostEqual(self.one(10, speed_of_sound_mps=330.0).delta_m, 3.3)

    def test_surface_of_a_synthetic_reflection(self):
        report = audit(early_reflections=[{'delay_ms': 5, 'gain_linear': 0.4, 'surface': 'floor'}])
        self.assertEqual([item.surface for item in report.reflections], ['floor'])

    def test_surface_of_samples_is_unknown(self):
        self.assertIsNone(self.one(5).surface)

    def test_advice_never_boosts(self):
        report = audit(early_reflections=[{'delay_ms': 5, 'gain_linear': 0.6}])
        text = next(item.recommendation for item in report.findings if item.code == 'SEVERE_EARLY_REFLECTION_WARN')
        self.assertIn('Do not boost at 100 Hz', text)


# ---- direct sound --------------------------------------------------------------------------------
@expand
class Direct(unittest.TestCase):
    @table(rows(0, 5, 12.5, 100))
    def test_arrival(self, milliseconds):
        direct = ir.find_direct(spikes((milliseconds, 0.5)), RATE)
        self.assertEqual((direct.index, direct.arrival_ms), (milliseconds * RATE / 1000, milliseconds))

    @table({'positive': (0.5, 'positive'), 'inverted': (-0.5, 'inverted')})
    def test_polarity(self, peak, polarity):
        self.assertEqual(ir.find_direct(spikes((5, peak)), RATE).polarity, polarity)

    @table({'positive': (1, False), 'inverted': (-1, True)})
    def test_polarity_finding(self, polarity, warned):
        report = audit(polarity=polarity)
        self.assertEqual('INVERTED_POLARITY_WARN' in codes(report), warned)
        self.assertEqual(report.status, 'WARN' if warned else 'PASS')

    def test_inverted_reflection_does_not_invert(self):
        self.assertEqual(ir.find_direct(spikes((5, 0.5), (9, -0.4)), RATE).polarity, 'positive')

    def test_first_of_equal_peaks(self):
        self.assertEqual(ir.find_direct(spikes((5, 0.5), (9, -0.5)), RATE).arrival_ms, 5.0)

    @table({'below': (0.9989, False), 'at_limit': (0.999, True), 'full_scale': (1.0, True), 'over': (1.5, True),
            'negative_below': (-0.9989, False), 'negative_at_limit': (-0.999, True), 'negative_full': (-1.0, True)})
    def test_clipping(self, peak, clipped):
        self.assertIs(ir.find_direct(spikes((5, peak)), RATE).clipped, clipped)
        report = ir.audit_impulse(samples=spikes((5, peak)), sample_rate_hz=RATE)
        self.assertEqual('CLIPPED_IMPULSE' in codes(report), clipped)
        self.assertIs(report.ok, not clipped)

    def test_clipped_and_inverted_are_both_reported(self):
        found = codes(ir.audit_impulse(samples=spikes((5, -1.0)), sample_rate_hz=RATE))
        self.assertLessEqual({'CLIPPED_IMPULSE', 'INVERTED_POLARITY_WARN'}, set(found))

    @table({'full': (1.0, 0.0), 'half': (0.5, 20 * math.log10(0.5)), 'tenth': (0.1, -20.0)})
    def test_level(self, peak, level):
        self.assertAlmostEqual(ir.find_direct(spikes((5, peak)), RATE).peak_dbfs, level)

    @table(rows(1000, 4000, 16000))
    def test_crest_factor_of_a_pulse(self, count):
        """One pulse in n samples has an RMS of peak / sqrt(n)."""
        values = [0.5] + [0.0] * (count - 1)
        self.assertAlmostEqual(ir.find_direct(values, RATE).crest_factor_db, 10 * math.log10(count))

    def test_crest_factor_of_a_square_wave(self):
        self.assertAlmostEqual(ir.find_direct([0.5, -0.5] * 1000, RATE).crest_factor_db, 0.0)

    def test_crest_factor_does_not_depend_on_level(self):
        quiet, loud = (ir.find_direct(exponential(0.5, peak=peak), RATE).crest_factor_db for peak in (0.01, 0.9))
        self.assertAlmostEqual(quiet, loud)

    def test_silence_is_refused(self):
        with self.assertRaisesRegex(Error, 'silent'):
            ir.find_direct([0.0] * 4000, RATE)

    def test_too_little_after_the_peak_is_refused(self):
        with self.assertRaisesRegex(Error, 'from the peak on'):
            ir.find_direct(spikes((450, 0.5)), RATE)


# ---- noise ---------------------------------------------------------------------------------------
@expand
class Noise(unittest.TestCase):
    @table(rows(10, 20, 35, 60, 90))
    def test_snr_from_the_tail(self, snr):
        self.assertAlmostEqual(ir.estimate_noise(constant_noise(snr), RATE).snr_db, snr)

    @table(rows(10, 20, 35, 60, 90))
    def test_snr_from_both(self, snr):
        noise = ir.estimate_noise(constant_noise(snr, before=400), RATE)
        self.assertAlmostEqual(noise.pre_arrival_rms_dbfs, noise.tail_rms_dbfs)
        self.assertAlmostEqual(noise.snr_db, snr)

    @table({'unusable': (19.9, 'UNUSABLE_SNR_FAIL', False), 'at_fail': (20.0, 'LOW_SNR_WARN', True),
            'low': (30.0, 'LOW_SNR_WARN', True), 'below_warn': (34.9, 'LOW_SNR_WARN', True),
            'at_warn': (35.0, 'SNR_OK', True), 'good': (60.0, 'SNR_OK', True), 'very_poor': (5.0, 'UNUSABLE_SNR_FAIL',
                                                                                          False)})
    def test_finding(self, snr, code, ok):
        report = ir.audit_impulse(samples=constant_noise(snr), sample_rate_hz=RATE)
        found = set(codes(report)) & {'UNUSABLE_SNR_FAIL', 'LOW_SNR_WARN', 'SNR_OK'}
        self.assertEqual((found, report.ok), ({code}, ok))

    def mixed(self, before, tail):
        return [before * (-1) ** index for index in range(400)] + [0.5] + [tail * (-1) ** index for index in range(4000)]

    @table({'pre_arrival': (0.01, 0.001, 'pre_arrival'), 'tail': (0.001, 0.01, 'tail')})
    def test_the_larger_one_counts(self, before, tail, source):
        noise = ir.estimate_noise(self.mixed(before, tail), RATE)
        self.assertEqual(noise.source, source)
        self.assertAlmostEqual(noise.noise_floor_dbfs, -40.0)

    def test_both_are_reported(self):
        noise = ir.estimate_noise(self.mixed(0.01, 0.001), RATE)
        self.assertAlmostEqual(noise.pre_arrival_rms_dbfs, -40.0)
        self.assertAlmostEqual(noise.tail_rms_dbfs, -60.0)

    @table({'too_short': (31, False), 'long_enough': (32, True)})
    def test_time_before_the_arrival(self, before, available):
        noise = ir.estimate_noise(constant_noise(40, before=before), RATE)
        self.assertEqual(noise.pre_arrival_rms_dbfs is not None, available)

    @table(rows(1, 100, 400, 3000, 8000, 40000))
    def test_padding_does_not_hide_the_noise(self, count):
        """Zeros after an unusable recording once gave an SNR of 194 dB and no failure."""
        report = ir.audit_impulse(samples=constant_noise(14) + [0.0] * count, sample_rate_hz=RATE)
        self.assertAlmostEqual(report.noise.snr_db, 14.0)
        self.assertIn('UNUSABLE_SNR_FAIL', codes(report))
        self.assertFalse(report.ok)

    def test_a_pulse_in_silence_is_not_its_own_noise(self):
        self.assertGreater(ir.estimate_noise(spikes((0, 0.5), (60, 0.5)), RATE).snr_db, 100)

    def test_direct_to_noise(self):
        """The window from 0.5 ms before to 1 ms after has 13 samples at 8 kHz."""
        values = constant_noise(60, before=400)
        level = 0.5 * 10 ** -3
        expected = 10 * math.log10((0.25 + 12 * level ** 2) / 13) - 20 * math.log10(level)
        self.assertAlmostEqual(ir.estimate_noise(values, RATE).direct_to_noise_db, expected)

    @table(rows(-40.0, -60.0, -80.0))
    def test_synthetic_floor(self, floor):
        noise = ir.estimate_noise(ir.synthesize_garage_ir(0.3, noise_floor_dbfs=floor, sample_rate_hz=RATE,
                                                          duration_s=1.0), RATE)
        self.assertAlmostEqual(noise.tail_rms_dbfs, floor, delta=1.0)


# ---- safety --------------------------------------------------------------------------------------
LEVEL_CASES = {
    'sweep_level_dbfs': ('UNSAFE_SWEEP_LEVEL', (-12.0, -12.001, -20.0, -60.0), (-11.999, -11.9999999, -6.0, 0.0, 3.0)),
    'identify_level_dbfs': ('UNSAFE_IDENTIFY_LEVEL', (-20.0, -20.001, -30.0), (-19.999, -12.0, 0.0)),
    'limiter_ceiling_dbfs': ('UNSAFE_LIMITER_CEILING', (-12.0, -11.999, -1.0, -0.101, -0.1),
                             (-12.001, -20.0, -0.099, 0.0, 1.0)),
    'play_cap_minutes': ('PLAY_CAP_EXCEEDED', (240, 239.9, 1, 240.0), (240.001, 241, 300, 1440)),
    'eq_cuts_db': ('POSITIVE_EQ_GAIN', ((), (0.0,), (-3.0, 0), (-12,)), ((0.001,), (-3.0, 0.1), (6,))),
    'peq_gains_db': ('POSITIVE_EQ_GAIN', ((), (0.0,), (-3.0, 0), (-12,)), ((0.001,), (-3.0, 0.1), (6,)))}


@expand
class Safety(unittest.TestCase):
    @table({f'{name}__{index}_{label(value)}': (name, value) for name, (_, safe, _) in LEVEL_CASES.items()
            for index, value in enumerate(safe)})
    def test_safe(self, name, value):
        self.assertEqual([item.code for item in ir.check_safety(**{name: value})], ['SAFETY_OK'])

    @table({f'{name}__{index}_{label(value)}': (name, value, code) for name, (code, _, unsafe) in LEVEL_CASES.items()
            for index, value in enumerate(unsafe)})
    def test_unsafe(self, name, value, code):
        found = ir.check_safety(**{name: value})
        self.assertEqual([(item.code, item.severity) for item in found], [(code, 'FAIL')])

    @table({name: (name, unsafe[-1], code) for name, (code, _, unsafe) in LEVEL_CASES.items()})
    def test_unsafe_level_fails_the_audit(self, name, value, code):
        report = audit(**{name: value})
        self.assertIn(code, codes(report))
        self.assertFalse(report.ok)

    @table({f'{name}__{kind}': (name, value) for name in list(LEVEL_CASES)[:4] for kind, value in BAD_NUMBERS.items()})
    def test_level_refuses(self, name, value):
        with self.assertRaisesRegex(Error, f'^{name}'):
            ir.check_safety(**{name: value})

    @table({f'{name}__{kind}': (name, value) for name in list(LEVEL_CASES)[4:] for kind, value in BAD_NUMBERS.items()})
    def test_gain_refuses(self, name, value):
        with self.assertRaisesRegex(Error, rf'^{name}\[1\]'):
            ir.check_safety(**{name: [-1.0, value]})

    @table({'text': '-3', 'number': -3, 'object': {}, 'too_many': [-1.0] * 33})
    def test_gains_must_be_a_short_list(self, value):
        with self.assertRaisesRegex(Error, '^eq_cuts_db'):
            ir.check_safety(eq_cuts_db=value)

    def test_play_cap_of_zero_is_no_cap(self):
        with self.assertRaises(Error):
            ir.check_safety(play_cap_minutes=0)

    def test_defaults_are_safe(self):
        self.assertEqual([item.code for item in ir.check_safety()], ['SAFETY_OK'])

    def test_all_violations_are_reported(self):
        found = ir.check_safety(sweep_level_dbfs=0, identify_level_dbfs=0, limiter_ceiling_dbfs=0,
                                play_cap_minutes=999, eq_cuts_db=[1], peq_gains_db=[1])
        self.assertEqual([item.code for item in found], [code for code, _, _ in LEVEL_CASES.values()])

    def test_unknown_level(self):
        with self.assertRaises(Error) as caught:
            ir.check_safety(volume=1)
        self.assertEqual(caught.exception.code, 'unknown_field')


# ---- input values --------------------------------------------------------------------------------
SYNTHETIC_NUMBERS = ('rt60_s', 'noise_floor_dbfs', 'direct_delay_ms', 'sample_rate_hz', 'duration_s', 'peak_amplitude',
                     'diffuse_gain', 'polarity', 'seed')


@expand
class InvalidValues(unittest.TestCase):
    @table({f'{name}__{kind}': (name, value) for name in SYNTHETIC_NUMBERS for kind, value in BAD_NUMBERS.items()})
    def test_synthesis_refuses(self, name, value):
        with self.assertRaisesRegex(Error, f'^{name}'):
            ir.synthesize_garage_ir(**{'rt60_s': 0.3, 'sample_rate_hz': RATE, name: value})

    @table({f'{name}__{kind}': (name, value) for name in ('delay_ms', 'gain_linear')
            for kind, value in BAD_NUMBERS.items()})
    def test_reflection_refuses(self, name, value):
        with self.assertRaisesRegex(Error, rf'^early_reflections\[0\]\.{name}'):
            ir.synthesize_garage_ir(0.3, [{'delay_ms': 5, 'gain_linear': 0.5, name: value}], sample_rate_hz=RATE)

    @table(BAD_NUMBERS)
    def test_speed_of_sound_refuses(self, value):
        with self.assertRaisesRegex(Error, '^speed_of_sound_mps'):
            audit(speed_of_sound_mps=value)

    @table({f'{place}__{kind}': (place, value) for place in (0, 1000, 3999)
            for kind, value in {**BAD_NUMBERS, 'none': None}.items()})
    def test_sample_refuses(self, place, value):
        values = exponential(0.5, 0.5)
        values[place] = value
        with self.assertRaisesRegex(Error, rf'^samples\[{place}\]'):
            ir.audit_impulse(samples=values, sample_rate_hz=RATE)

    @table({'text': '0.5', 'number': 0.5, 'object': {}, 'empty': [], 'too_short': [0.5] * 799})
    def test_samples_must_be_a_long_list(self, value):
        with self.assertRaisesRegex(Error, '^samples'):
            ir.audit_impulse(samples=value, sample_rate_hz=RATE)

    @table({'rate_low': ('sample_rate_hz', 7999), 'rate_high': ('sample_rate_hz', 192001),
            'rate_fraction': ('sample_rate_hz', 44100.5), 'rt60_low': ('rt60_s', 0.049), 'rt60_high': ('rt60_s', 5.01),
            'polarity_zero': ('polarity', 0), 'polarity_two': ('polarity', 2), 'seed_negative': ('seed', -1),
            'seed_fraction': ('seed', 1.5), 'gain_negative': ('diffuse_gain', -0.1)})
    def test_out_of_range(self, name, value):
        with self.assertRaisesRegex(Error, f'^{name}'):
            audit(**{name: value})

    def test_too_many_samples(self):
        with mock.patch.object(ir, 'MAX_SAMPLES', 3999), self.assertRaisesRegex(Error, '^samples'):
            ir.find_direct([0.5] * 4000, RATE)

    def test_too_many_reflections(self):
        with self.assertRaisesRegex(Error, '^early_reflections'):
            audit(early_reflections=[{'delay_ms': 5, 'gain_linear': 0.1}] * 33)

    def test_reflection_after_the_end(self):
        with self.assertRaisesRegex(Error, 'after the end'):
            audit(duration_s=0.15, direct_delay_ms=60, early_reflections=[{'delay_ms': 100, 'gain_linear': 0.1}])

    def test_reflection_with_an_unknown_field(self):
        with self.assertRaisesRegex(Error, '^early_reflections'):
            audit(early_reflections=[{'delay_ms': 5, 'gain_linear': 0.1, 'x': 1}])

    def test_surface_with_a_line_break(self):
        with self.assertRaisesRegex(Error, 'surface'):
            audit(early_reflections=[{'delay_ms': 5, 'gain_linear': 0.1, 'surface': 'a\nb'}])

    def test_samples_and_synthesis_exclude_each_other(self):
        with self.assertRaisesRegex(Error, 'cannot be combined with rt60_s'):
            ir.audit_impulse(samples=exponential(0.5), sample_rate_hz=RATE, rt60_s=0.5)

    def test_nothing_to_judge(self):
        with self.assertRaisesRegex(Error, '^samples: is required'):
            ir.audit_impulse()

    def test_unknown_argument(self):
        with self.assertRaises(Error) as caught:
            audit(volume=1)
        self.assertEqual(caught.exception.code, 'unknown_field')

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(Error, ValueError))


class Synthesis(unittest.TestCase):
    def test_is_repeatable(self):
        self.assertEqual(ir.synthesize_garage_ir(0.3, seed=4), ir.synthesize_garage_ir(0.3, seed=4))

    def test_seed_changes_the_samples(self):
        self.assertNotEqual(ir.synthesize_garage_ir(0.3, seed=4), ir.synthesize_garage_ir(0.3, seed=5))

    def test_duration(self):
        self.assertEqual(len(ir.synthesize_garage_ir(0.3, sample_rate_hz=RATE, duration_s=0.7)), 5600)

    def test_default_duration(self):
        """5 ms before the direct sound and 75 dB of decay."""
        self.assertEqual(len(ir.synthesize_garage_ir(0.8, sample_rate_hz=RATE)), 8040)

    def test_peak(self):
        values = ir.synthesize_garage_ir(0.3, sample_rate_hz=RATE, noise_floor_dbfs=-160.0, peak_amplitude=0.25)
        self.assertAlmostEqual(values[40], 0.25, places=6)

    def test_reflection_has_its_gain(self):
        values = ir.synthesize_garage_ir(0.3, [{'delay_ms': 5, 'gain_linear': 0.4}], -160.0, sample_rate_hz=RATE)
        self.assertAlmostEqual(values[80], 0.2, places=6)

    def test_polarity_negates(self):
        plus, minus = (ir.synthesize_garage_ir(0.3, noise_floor_dbfs=-160.0, polarity=sign, sample_rate_hz=RATE)[40]
                       for sign in (1, -1))
        self.assertAlmostEqual(plus, -minus, places=6)

    def test_clips_at_full_scale(self):
        values = ir.synthesize_garage_ir(0.3, sample_rate_hz=RATE, peak_amplitude=4.0)
        self.assertEqual(max(map(abs, values)), 1.0)

    def test_accepts_the_dataclass(self):
        item = ir.EarlyReflection(5.0, 0.4, 'floor')
        self.assertEqual(ir.synthesize_garage_ir(0.3, [item]),
                         ir.synthesize_garage_ir(0.3, [{'delay_ms': 5.0, 'gain_linear': 0.4}]))


# ---- presets -------------------------------------------------------------------------------------
# Status, exit code, all codes that are no PASS, RT60, class, polarity, and the reflections as (ms, dB).
PRESETS = {
    'treated-2car-garage': ('PASS', 0, [], 0.45, 'ideal_garage', 'positive', [(4.0, -13.98), (9.0, -15.92)]),
    'nearfield-workbench-desk': ('PASS', 0, [], 0.3, 'dry', 'positive', [(1.5, -9.12)]),
    'bare-concrete-cavern': (
        'WARN', 0, ['RT60_CAVERNOUS_WARN', 'LOW_CLARITY_WARN', *['SEVERE_EARLY_REFLECTION_WARN'] * 2], 1.8,
        'cavernous_warn', 'positive', [(2.5, -2.50), (8.0, -4.44), (21.0, -6.94)]),
    'workbench-comb-bounce': ('WARN', 0, ['SEVERE_EARLY_REFLECTION_WARN'], 0.45, 'ideal_garage', 'positive',
                              [(3.2, -3.5)]),
    'inverted-wiring-sub': ('WARN', 0, ['INVERTED_POLARITY_WARN', 'RT60_LIVE_WARN', 'LOW_CLARITY_WARN'], 0.95,
                            'live_warn', 'inverted', [(12.0, -10.46)]),
    'unsafe-sweep-level-6dbfs': ('FAIL', 1, ['UNSAFE_SWEEP_LEVEL'], 0.45, 'ideal_garage', 'positive', []),
    'clipped-mic-preamp': (
        'FAIL', 1, ['CLIPPED_IMPULSE', 'UNUSABLE_SNR_FAIL', 'RT60_UNAVAILABLE_WARN', 'LOW_CLARITY_WARN'], None, None,
        'positive', []),
    'unsafe-limiter-and-playcap': ('FAIL', 1, ['UNSAFE_LIMITER_CEILING', 'PLAY_CAP_EXCEEDED'], 0.45, 'ideal_garage',
                                   'positive', [])}


@expand
class Presets(unittest.TestCase):
    @table({label(name): (name,) for name in PRESETS})
    def test_status(self, name):
        self.assertEqual(preset(name).status, PRESETS[name][0])

    @table({label(name): (name,) for name in PRESETS})
    def test_exit_code(self, name):
        code, out, err = run('--preset', name)
        self.assertEqual((code, err), (PRESETS[name][1], ''))
        self.assertIn(f'({name}): {PRESETS[name][0]}', out)

    @table({label(name): (name,) for name in PRESETS})
    def test_findings(self, name):
        self.assertEqual([item.code for item in preset(name).findings if item.severity != 'PASS'], PRESETS[name][2])

    @table({label(name): (name,) for name in PRESETS})
    def test_decay(self, name):
        decay, rt60 = preset(name).decay, PRESETS[name][3]
        self.assertEqual((decay.room_class, decay.rt60_source), (PRESETS[name][4], rt60 and 'T30'))
        if rt60 is None:
            self.assertIsNone(decay.rt60_s)
        else:
            self.assertAlmostEqual(decay.rt60_s, rt60, delta=rt60 * 0.02)
            self.assertGreater(decay.r_squared, 0.99)

    @table({label(name): (name,) for name in PRESETS})
    def test_direct_sound_and_reflections(self, name):
        report = preset(name)
        self.assertEqual(report.direct.polarity, PRESETS[name][5])
        self.assertEqual(len(report.reflections), len(PRESETS[name][6]))
        for item, (milliseconds, level) in zip(report.reflections, PRESETS[name][6]):
            self.assertAlmostEqual(item.delay_ms, milliseconds, delta=0.5 * 1000 / 48000 + 1e-9)
            self.assertAlmostEqual(item.rel_db, level, delta=0.05)

    @table({label(name): (name,) for name in PRESETS})
    def test_eq_is_only_cut(self, name):
        self.assertTrue(all(cut.gain_db <= 0 for cut in preset(name).recommended_eq_cuts))

    @table({label(name): (name,) for name in PRESETS})
    def test_report_is_strict_json(self, name):
        data = preset(name).to_dict()
        self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)

    def test_names(self):
        self.assertEqual(list(ir.PRESETS), list(PRESETS))

    def test_listed_presets_are_a_copy(self):
        ir.list_presets()['treated-2car-garage']['early_reflections'][0]['delay_ms'] = 99
        self.assertEqual(ir.PRESETS['treated-2car-garage']['early_reflections'][0]['delay_ms'], 4.0)

    def test_value_replaces_that_of_the_preset(self):
        self.assertTrue(ir.audit_impulse('unsafe-sweep-level-6dbfs', sweep_level_dbfs=-12.0).ok)

    @table({'unknown': 'nope', 'empty': '', 'number': 1, 'bool': True, 'list': []})
    def test_unknown_preset(self, name):
        with self.assertRaisesRegex(Error, '^preset'):
            ir.audit_impulse(name)

    def test_clipped_preset_has_a_poor_snr(self):
        self.assertAlmostEqual(preset('clipped-mic-preamp').noise.snr_db, 15.0, delta=1.0)

    def test_clipped_preset_is_at_full_scale(self):
        self.assertEqual(preset('clipped-mic-preamp').direct.peak, 1.0)


# ---- command line --------------------------------------------------------------------------------
@expand
class CommandLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, content):
        path = self.folder / 'input.json'
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        return str(path)

    def refused(self, content, message):
        code, out, err = run('--input', self.file(content))
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))
        self.assertRegex(err, f'^error: .*{message}')

    def test_preset_json(self):
        code, out, err = run('--preset', 'treated-2car-garage', '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), preset('treated-2car-garage').to_dict())

    def test_all_has_the_worst_exit_code(self):
        code, out, _ = run('--all')
        self.assertEqual((code, out.count('Impulse response (')), (1, 8))

    def test_all_json(self):
        code, out, _ = run('--all', '--json')
        data = json.loads(out)
        self.assertEqual((code, data['ok'], [item['preset'] for item in data['reports']]), (1, False, list(PRESETS)))

    def test_list_presets(self):
        code, out, err = run('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(all(name in out for name in PRESETS))

    def test_list_presets_json(self):
        code, out, _ = run('--list-presets', '--json')
        self.assertEqual((code, list(json.loads(out))), (0, list(PRESETS)))

    def test_help(self):
        code, out, err = run('--help')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('--list-presets', out)

    @table({'nothing': (), 'only_json': ('--json',), 'unknown_flag': ('--all', '--volume'),
            'abbreviation': ('--pre', 'treated-2car-garage'), 'two_actions': ('--all', '--list-presets'),
            'preset_and_input': ('--preset', 'treated-2car-garage', '--input', 'x'), 'no_name': ('--preset',),
            'no_path': ('--input',), 'positional': ('--all', 'x'), 'unknown_preset': ('--preset', 'nope'),
            'empty_preset': ('--preset', '')})
    def test_wrong_arguments(self, *arguments):
        code, out, err = run(*arguments)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))
        self.assertTrue(err.startswith('error: '))

    def test_input_samples(self):
        path = self.file({'samples': exponential(0.5), 'sample_rate_hz': RATE})
        code, out, _ = run('--input', path, '--json')
        data = json.loads(out)
        self.assertEqual((code, data['source'], data['preset']), (0, 'samples', None))
        self.assertAlmostEqual(data['decay']['rt60_s'], 0.5, places=3)

    def test_input_synthetic(self):
        code, out, _ = run('--input', self.file({'rt60_s': 0.5, 'sample_rate_hz': RATE}), '--json')
        self.assertEqual((code, json.loads(out)['source']), (0, 'synthetic'))

    def test_input_that_fails(self):
        code, out, _ = run('--input', self.file({'rt60_s': 0.5, 'sample_rate_hz': RATE, 'sweep_level_dbfs': -3}))
        self.assertEqual(code, 1)
        self.assertIn('[FAIL] UNSAFE_SWEEP_LEVEL', out)

    def test_input_is_not_changed(self):
        path = self.file({'rt60_s': 0.5, 'sample_rate_hz': RATE})
        before = Path(path).read_bytes()
        run('--input', path)
        self.assertEqual(Path(path).read_bytes(), before)

    @table({'nan': b'NaN', 'inf': b'Infinity', 'minus_inf': b'-Infinity', 'overflow': b'1e999', 'true': b'true',
            'false': b'false', 'text': b'"0.5"', 'too_many_digits': b'1' * 5000})
    def test_input_refuses_the_number(self, value):
        self.refused(b'{"rt60_s": ' + value + b'}', '')

    @table({'nan': b'NaN', 'inf': b'Infinity', 'minus_inf': b'-Infinity', 'overflow': b'1e999', 'true': b'true',
            'null': b'null'})
    def test_input_refuses_the_sample(self, value):
        self.refused(b'{"sample_rate_hz": 8000, "samples": [' + value + b', 0.5' * 1000 + b']}', '')

    @table({'empty': (b'', 'not valid JSON'), 'cut_off': (b'{"rt60_s": 0.5', 'not valid JSON'),
            'words': (b'hello', 'not valid JSON'), 'not_utf8': (b'{"\xff": 1}', 'not valid JSON'),
            'list': (b'[1]', 'must be a JSON object'), 'number': (b'1', 'must be a JSON object'),
            'null': (b'null', 'must be a JSON object'), 'no_values': (b'{}', 'samples: is required'),
            'twice': (b'{"rt60_s": 0.5, "rt60_s": 0.6}', 'twice'), 'unknown': (b'{"volume": 1}', 'not a known'),
            'preset': (b'{"preset": "treated-2car-garage"}', 'not a known')})
    def test_malformed_input(self, content, message):
        self.refused(content, message)

    def test_missing_file(self):
        code, out, err = run('--input', str(self.folder / 'none.json'))
        self.assertEqual((code, out, err), (2, '', 'error: input: cannot be read, No such file or directory\n'))

    def test_folder(self):
        code, _, err = run('--input', str(self.folder))
        self.assertEqual(code, 2)
        self.assertIn('not a regular file', err)

    def test_pipe_does_not_block(self):
        path = self.folder / 'pipe'
        os.mkfifo(path)
        self.assertEqual(run('--input', str(path))[0], 2)

    def test_error_as_json(self):
        code, out, err = run('--input', str(self.folder / 'none.json'), '--json')
        data = json.loads(out)
        self.assertEqual((code, err, data['ok'], data['error']['code']), (2, '', False, 'invalid_input'))

    @table({'lists': (b'[', b']'), 'objects': (b'{"a":', b'}')})
    def test_depth_limit(self, opening, closing):
        inner = b'1'
        ir._check_depth((opening * 16 + inner + closing * 16).decode())
        with self.assertRaisesRegex(Error, 'nested deeper than 16'):
            ir._check_depth((opening * 17 + inner + closing * 17).decode())

    def test_very_deep_input(self):
        self.refused(b'{"samples": ' + b'[' * 200000, 'nested deeper')

    def test_brackets_in_texts_have_no_depth(self):
        ir._check_depth(json.dumps(['[' * 50, '\\"' + '{' * 50]))

    def test_neighbours_have_no_depth(self):
        ir._check_depth('[' + '[],' * 100 + '[]]')

    @table({'at_limit': (0, True), 'above': (1, False)})
    def test_size_limit(self, extra, accepted):
        content = b'{"rt60_s": 0.5}'
        content += b' ' * (ir.MAX_JSON_BYTES - len(content) + extra)
        if accepted:
            self.assertEqual(ir.load_json(self.file(content)), {'rt60_s': 0.5})
        else:
            self.refused(content, 'larger than')

    def test_parser_takes_only_bytes(self):
        with self.assertRaises(Error):
            ir.parse_json('{}')


@expand
class ClosedPipe(unittest.TestCase):
    """The reader has gone before the first byte; the verdict counts all the same."""

    @table({'pass': (0, '--preset', 'treated-2car-garage'), 'warn': (0, '--preset', 'bare-concrete-cavern'),
            'fail': (1, '--preset', 'clipped-mic-preamp'), 'pass_json': (0, '--preset', 'treated-2car-garage', '--json'),
            'fail_json': (1, '--preset', 'clipped-mic-preamp', '--json'), 'all': (1, '--all'),
            'invalid_json': (2, '--input', '/nonexistent/x.json', '--json'),
            'invalid_preset_json': (2, '--preset', 'nope', '--json'), 'help': (0, '--help'),
            'list_presets': (0, '--list-presets'), 'list_presets_json': (0, '--list-presets', '--json')})
    def test_stdout(self, expected, *arguments):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-m', 'garage_audio.impulse_diagnostics', *arguments], cwd=ROOT,
                                  stdin=subprocess.DEVNULL, stdout=writer, stderr=subprocess.PIPE, timeout=30)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (expected, b''))

    @table({'invalid_file': ('--input', '/nonexistent/x.json'), 'wrong_flag': ('--volume',)})
    def test_stderr(self, *arguments):
        """An error in plain text goes to stderr, which may be closed as well."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-m', 'garage_audio.impulse_diagnostics', *arguments], cwd=ROOT,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=writer, timeout=30)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stdout), (2, b''))


class Report(unittest.TestCase):
    def test_good_room_passes(self):
        report = audit()
        self.assertEqual((report.status, report.ok), ('PASS', True))

    def test_status_is_the_worst(self):
        self.assertEqual(audit(polarity=-1, sweep_level_dbfs=0).status, 'FAIL')

    def test_none_stands_for_not_given(self):
        self.assertEqual(audit(sweep_level_dbfs=None).to_dict(), audit().to_dict())

    def test_samples_are_not_changed(self):
        values = exponential(0.5)
        before = list(values)
        ir.audit_impulse(samples=values, sample_rate_hz=RATE)
        self.assertEqual(values, before)

    def test_samples_give_the_same_as_their_synthesis(self):
        plan = {'rt60_s': 0.45, 'sample_rate_hz': RATE, 'seed': 1}
        report = ir.audit_impulse(samples=ir.synthesize_garage_ir(**plan), sample_rate_hz=RATE)
        self.assertEqual(report.decay, ir.audit_impulse(**plan).decay)

    def test_every_warning_has_advice(self):
        for name in PRESETS:
            for item in preset(name).findings:
                self.assertEqual(item.recommendation is None, item.severity == 'PASS', item.code)


if __name__ == '__main__':
    unittest.main()
