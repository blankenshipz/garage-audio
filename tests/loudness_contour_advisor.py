"""The loudness contour advisor: ISO 226 contours, cut-only target and filters, verdicts, presets, YAML and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The contours are worked
out here again from the formula and compared with published values. Run it with
PYTHONPATH=. python3 -B tests/loudness_contour_advisor.py.
"""
import ast
import contextlib
import copy
import dataclasses
import io
import itertools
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
from garage_audio import audio_config, headphone_monitor_advisor
from garage_audio import loudness_contour_advisor as lc

MODULE = ROOT / 'garage_audio/loudness_contour_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '65', '', [65], {}, (65,), 1j, b'65', 10 ** 400, -10 ** 400)
NOT_NAMES = (0, 1, True, '', 'unknown', 'SEALED', [], ['sealed'], {}, NAN, b'sealed')
BASE = {'listening_spl_db': 65.0, 'reference_spl_db': 80.0, 'f3_hz': 55.0, 'enclosure_type': 'sealed'}
PORTED = {**BASE, 'f3_hz': 40.0, 'enclosure_type': 'ported'}
FREQUENCIES = (20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000,
               2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500)
# Published levels of the 40 phon contour of ISO 226:2003, rounded to 0.1 dB.
PHON_40 = (99.9, 93.9, 88.2, 82.6, 77.8, 73.1, 68.5, 64.4, 60.6, 56.7, 53.4, 50.4, 47.6, 45.0, 43.1, 41.3, 40.1, 40.0,
           41.8, 42.5, 39.2, 36.5, 35.6, 36.6, 40.0, 45.8, 51.8, 54.3, 51.5)
STATUS = {'late-night-workshop-pass': 'PASS', 'reference-level-flat-pass': 'PASS',
          'nearfield-workbench-bookshelf-pass': 'PASS', 'garage-sub-low-volume-pass': 'PASS',
          'midnight-whisper-deep-cut-warn': 'WARN', 'long-workshop-session-warn': 'WARN',
          'ported-sub-unprotected-warn': 'WARN', 'noisy-dac-whisper-fail': 'FAIL', 'extreme-attenuation-fail': 'FAIL'}
REASONS = {'midnight-whisper-deep-cut-warn': {'DEEP_CUT'}, 'long-workshop-session-warn': {'OVER_PLAY_CAP'},
           'ported-sub-unprotected-warn': {'SUBSONIC_MISSING'}, 'noisy-dac-whisper-fail': {'DEEP_CUT', 'SNR_LOST'},
           'extreme-attenuation-fail': {'EXTREME_CUT'}}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs',
               'peak_gain_db', 'peak_frequency_hz', 'midrange_cut_db', 'volume_makeup_db', 'system_snr_db',
               'residual_snr_db', 'limiter_dbfs', 'peak_level_dbfs', 'headroom_margin_db', 'ambient_margin_db', 'bands',
               'subsonic', 'play_cap', 'eq', 'findings', 'recommendations', 'warnings', 'violations', 'not_judged',
               'assumptions', 'safety_note'}
LEVEL_PAIRS = tuple((low, high) for low in range(20, 90, 10) for high in range(low + 10, 91, 10))
F3S = (None, 20.0, 32.0, 55.0, 90.0, 200.0)


def formula(freq, phon):
    """The formula of ISO 226:2003 for one row of the table."""
    alpha, transfer, threshold = next(row[1:] for row in lc.ISO226_TABLE if row[0] == freq)
    a = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (0.4 * 10 ** (((threshold + transfer) / 10) - 9)) ** alpha
    return (10 / alpha) * math.log10(a) - transfer + 94


def audit(preset=None, **values):
    return lc.audit_loudness_contour(preset, **values)


def base(**values):
    return audit(**{**BASE, **values})


def ported(**values):
    return audit(**{**PORTED, **values})


def peaking(**values):
    return {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 1000.0, 'q': 1.0, 'gain': -3.0, **values}}


def highpass(**values):
    return {'type': 'BiquadCombo', 'parameters': {'type': 'ButterworthHighpass', 'freq': 30.0, 'order': 4, **values}}


def limiter(**values):
    return {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False, **values}}


def read_yaml(text):
    """The small part of YAML that the snippet uses: maps by indentation, lists of names and plain scalars."""
    filters, pipeline, current = {}, [], None
    section = None
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        indent, body = len(line) - len(line.lstrip()), line.strip()
        if indent == 0:
            section = body
        elif section == 'filters:' and indent == 2:
            current = filters[scalar(body.removesuffix(':'))] = {}
        elif section == 'filters:' and body == 'parameters:':
            current['parameters'] = {}
        elif section == 'filters:':
            key, value = body.split(': ')
            (current if indent == 4 else current['parameters'])[key] = scalar(value)
        else:
            pipeline.append(body)
    return filters, pipeline


def scalar(text):
    if text in ('true', 'false'):
        return text == 'true'
    try:
        return json.loads(text)
    except ValueError:
        return text


class Case(unittest.TestCase):
    def codes(self, report):
        return {item.code: item.severity for item in report.findings}

    def has(self, report, code, severity):
        self.assertEqual(self.codes(report).get(code), severity, self.codes(report))

    def refused(self, start, function, *args, code=None, **kwargs):
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, lc.LoudnessContourAdvisorError)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)
        self.assertEqual(str(caught.exception), caught.exception.message)
        if code is not None:
            self.assertEqual(caught.exception.code, code)
        return caught.exception


class ContourTests(Case):
    def test_29_bands(self):
        self.assertEqual(tuple(row[0] for row in lc.ISO226_TABLE), FREQUENCIES)
        self.assertEqual(lc.ANCHORS_HZ, FREQUENCIES)

    def test_table_columns(self):
        for row in lc.ISO226_TABLE:
            self.assertEqual(len(row), 4)
            self.assertTrue(0.24 <= row[1] <= 0.54 and -32 <= row[2] <= 3 and -6 <= row[3] <= 79, row)

    def test_table_checksums(self):
        for column, total in ((1, 9.23), (2, -201.3), (3, 521.5)):
            self.assertAlmostEqual(math.fsum(row[column] for row in lc.ISO226_TABLE), total, 6)

    def test_reference_row(self):
        self.assertIn((1000.0, 0.250, 0.0, 2.4), lc.ISO226_TABLE)

    def test_1_khz_is_the_phon_exactly(self):
        for phon in (20, 33.3, 40, 65, 80, 90):
            self.assertEqual(lc.iso226_spl_db(1000, phon), phon)

    def test_the_formula_agrees_at_1_khz(self):
        for phon in range(20, 91, 5):
            self.assertAlmostEqual(formula(1000.0, phon), phon, delta=0.02)

    def test_levels_rise_from_the_midrange_to_the_bass(self):
        for phon in (20, 40, 60, 80):
            levels = [lc.iso226_spl_db(freq, phon) for freq in FREQUENCIES[:17]]
            self.assertEqual(levels, sorted(levels, reverse=True))

    def test_the_ear_is_most_sensitive_near_3_khz(self):
        for phon in (20, 40, 60, 80):
            self.assertEqual(min(FREQUENCIES, key=lambda freq: lc.iso226_spl_db(freq, phon)), 3150)

    def test_monotonic_with_the_phon_between_the_bands(self):
        for freq in (22, 28, 45, 90, 333, 999, 1001, 7000, 11000):
            levels = [lc.iso226_spl_db(freq, phon) for phon in range(20, 91)]
            self.assertTrue(all(low < high for low, high in zip(levels, levels[1:])))

    def test_interpolation_at_the_geometric_middle(self):
        for low, high in zip(FREQUENCIES, FREQUENCIES[1:]):
            middle = (lc.iso226_spl_db(low, 60) + lc.iso226_spl_db(high, 60)) / 2
            self.assertAlmostEqual(lc.iso226_spl_db(math.sqrt(low * high), 60), middle, 8)

    def test_interpolation_is_logarithmic(self):
        wanted = 0.75 * lc.iso226_spl_db(100, 50) + 0.25 * lc.iso226_spl_db(125, 50)
        self.assertAlmostEqual(lc.iso226_spl_db(100 * 1.25 ** 0.25, 50), wanted, 8)

    def test_interpolation_is_continuous(self):
        for freq, phon in itertools.product(FREQUENCIES[1:-1], (20, 55, 90)):
            here = lc.iso226_spl_db(freq, phon)
            for near in (freq * (1 - 1e-9), freq * (1 + 1e-9)):
                self.assertAlmostEqual(lc.iso226_spl_db(near, phon), here, 5)

    def test_interpolation_stays_between_its_neighbours(self):
        for low, high in zip(FREQUENCIES, FREQUENCIES[1:]):
            ends = sorted((lc.iso226_spl_db(low, 70), lc.iso226_spl_db(high, 70)))
            for part in (0.1, 0.5, 0.9):
                level = lc.iso226_spl_db(low * (high / low) ** part, 70)
                self.assertTrue(ends[0] - 1e-9 <= level <= ends[1] + 1e-9)

    def test_interpolation_is_monotonic_in_the_bass(self):
        levels = [lc.iso226_spl_db(20 * 40 ** (step / 200), 60) for step in range(201)]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_frequency_bounds(self):
        for freq in (19.99, 12500.01, 0, -100):
            self.refused('freq_hz:', lc.iso226_spl_db, freq, 60)

    def test_phon_bounds(self):
        for phon in (19.99, 90.01, 0, -20):
            self.refused('phon:', lc.iso226_spl_db, 100, phon)

    def test_bad_values(self):
        for value in (*NOT_NUMBERS, None):
            self.refused('freq_hz:', lc.iso226_spl_db, value, 60)
            self.refused('phon:', lc.iso226_spl_db, 100, value)


def _add_band_tests():
    def make(freq, published):
        def formula_is_exact(self):
            for phon in range(20, 91, 5):
                wanted = phon if freq == 1000 else formula(freq, phon)
                self.assertAlmostEqual(lc.iso226_spl_db(freq, phon), wanted, 9)

        def level_at_40_phon(self):
            self.assertAlmostEqual(lc.iso226_spl_db(freq, 40), published, delta=0.0501)

        def rises_with_the_phon(self):
            levels = [lc.iso226_spl_db(freq, phon) for phon in range(20, 91)]
            self.assertTrue(all(low < high for low, high in zip(levels, levels[1:])))
        return formula_is_exact, level_at_40_phon, rises_with_the_phon

    for freq, published in zip(FREQUENCIES, PHON_40):
        for test in make(freq, published):
            setattr(ContourTests, f"test_{str(freq).replace('.', '_')}_hz_{test.__name__}", test)


class DifferentialTests(Case):
    def test_same_levels_are_exactly_zero(self):
        for level, freq in itertools.product((20, 47.3, 65, 90), (*FREQUENCIES, 21.7, 333, 9999)):
            self.assertEqual(lc.differential_contour_db(freq, level, level), 0.0)

    def test_1_khz_is_exactly_zero(self):
        for low, high in LEVEL_PAIRS:
            self.assertEqual(lc.differential_contour_db(1000, low, high), 0.0)
            self.assertEqual(lc.differential_contour_db(1000, high, low), 0.0)

    def test_swapping_flips_the_sign(self):
        for (low, high), freq in itertools.product(LEVEL_PAIRS, (20, 41, 100, 1700, 8000, 12500)):
            self.assertAlmostEqual(lc.differential_contour_db(freq, low, high),
                                   -lc.differential_contour_db(freq, high, low), 9)

    def test_definition(self):
        for freq in (31.5, 77, 5000):
            wanted = (lc.iso226_spl_db(freq, 60) - 60) - (lc.iso226_spl_db(freq, 85) - 85)
            self.assertAlmostEqual(lc.differential_contour_db(freq, 60, 85), wanted, 9)

    def test_levels_add_up(self):
        for freq in (20, 100, 12500):
            parts = lc.differential_contour_db(freq, 50, 65) + lc.differential_contour_db(freq, 65, 80)
            self.assertAlmostEqual(lc.differential_contour_db(freq, 50, 80), parts, 9)

    def test_bass_needs_more_when_quiet(self):
        for (low, high), freq in itertools.product(LEVEL_PAIRS, FREQUENCIES[:15]):
            self.assertGreater(lc.differential_contour_db(freq, low, high), 0)

    def test_quieter_needs_more_bass(self):
        for freq in (31.5, 63, 125, 250):
            values = [lc.differential_contour_db(freq, level, 85) for level in range(85, 19, -5)]
            self.assertEqual(values, sorted(values))

    def test_lower_bass_needs_more(self):
        values = [lc.differential_contour_db(freq, 60, 80) for freq in FREQUENCIES[:18]]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_top_treble_needs_some(self):
        self.assertGreater(lc.differential_contour_db(12500, 60, 80), 2)

    def test_known_value(self):
        self.assertAlmostEqual(lc.differential_contour_db(63, 65, 80), 5.7, delta=0.05)

    def test_key_bands(self):
        self.assertEqual(tuple(lc.differential_curve(65, 80)), (31.5, 63, 125, 250, 1000, 4000, 8000, 12500))

    def test_curve_is_the_function(self):
        for freq, value in lc.differential_curve(55, 80, [22, 440, 11000]).items():
            self.assertEqual(value, lc.differential_contour_db(freq, 55, 80))

    def test_curve_wants_a_list(self):
        for value in (None, 100, '100', {100: 1}):
            self.refused('frequencies_hz:', lc.differential_curve, 65, 80, value)

    def test_curve_checks_each_frequency(self):
        self.refused('freq_hz:', lc.differential_curve, 65, 80, [100, 19])

    def test_no_minus_zero(self):
        self.assertEqual(math.copysign(1, lc.differential_contour_db(100, 60, 60)), 1)

    def test_bad_values(self):
        for value in (*NOT_NUMBERS, None, 19.9, 90.1):
            self.refused('listening_spl_db:', lc.differential_contour_db, 100, value, 80)
            self.refused('reference_spl_db:', lc.differential_contour_db, 100, 60, value)


class TargetTests(Case):
    def test_never_above_zero(self):
        for (low, high), f3, freq in itertools.product(LEVEL_PAIRS, F3S, (20, 30, 70, 1000, 3000, 12500)):
            self.assertLessEqual(lc.target_db(freq, low, high, f3), 0)

    def test_peak_is_zero_in_the_band(self):
        for (low, high), f3 in itertools.product(LEVEL_PAIRS, F3S):
            values = [lc.target_db(freq, low, high, f3) for freq in (*FREQUENCIES, f3 or 31.5) if freq >= (f3 or 31.5)]
            self.assertAlmostEqual(max(values), 0, 9)

    def test_1_khz_is_the_midrange_cut(self):
        for (low, high), f3 in itertools.product(LEVEL_PAIRS, F3S):
            self.assertAlmostEqual(-lc.target_db(1000, low, high, f3), lc.midrange_cut_db(low, high, f3), 5)

    def test_shape_is_the_differential(self):
        for freq in (60, 200, 5000):
            self.assertAlmostEqual(lc.target_db(freq, 60, 80, 50),
                                   lc.differential_contour_db(freq, 60, 80) - lc.midrange_cut_db(60, 80, 50), 5)

    def test_cut_is_the_differential_at_f3(self):
        for f3 in (25, 40, 77, 110):
            self.assertAlmostEqual(lc.midrange_cut_db(60, 80, f3), lc.differential_contour_db(f3, 60, 80), 5)

    def test_higher_f3_never_cuts_more(self):
        for low, high in LEVEL_PAIRS:
            cuts = [lc.midrange_cut_db(low, high, f3) for f3 in range(20, 201, 5)]
            self.assertEqual(cuts, sorted(cuts, reverse=True))

    def test_cut_is_never_negative(self):
        for low, high in itertools.product(range(20, 91, 10), repeat=2):
            self.assertGreaterEqual(lc.midrange_cut_db(low, high, 60), 0)

    def test_quieter_cuts_more(self):
        cuts = [lc.midrange_cut_db(level, 85, 40) for level in range(85, 19, -5)]
        self.assertEqual(cuts, sorted(cuts))

    def test_without_f3_it_begins_at_31_5_hz(self):
        self.assertEqual(lc.midrange_cut_db(60, 80), lc.midrange_cut_db(60, 80, 31.5))

    def test_equal_levels_are_flat(self):
        for freq in FREQUENCIES:
            self.assertEqual(lc.target_db(freq, 70, 70, 50), 0)

    def test_above_the_reference_is_flat(self):
        for freq in FREQUENCIES:
            self.assertEqual(lc.compensation_db(freq, 85, 70, 50), 0)
            self.assertEqual(lc.target_db(freq, 85, 70, 50), 0)

    def test_compensation_in_the_band(self):
        self.assertEqual(lc.compensation_db(100, 60, 80, 50), lc.differential_contour_db(100, 60, 80))

    def test_taper_is_continuous_at_f3(self):
        self.assertAlmostEqual(lc.compensation_db(59.99999, 60, 80, 60), lc.compensation_db(60, 60, 80, 60), 4)

    def test_taper_falls_toward_the_bass(self):
        values = [lc.compensation_db(freq, 60, 80, 100) for freq in range(20, 101, 2)]
        self.assertEqual(values, sorted(values))

    def test_taper_is_half_at_one_octave(self):
        self.assertAlmostEqual(lc.compensation_db(50, 60, 80, 100), lc.compensation_db(100, 60, 80, 100) / 2)

    def test_taper_is_done_after_two_octaves(self):
        self.assertAlmostEqual(lc.compensation_db(25, 60, 80, 100), 0)
        self.assertAlmostEqual(lc.compensation_db(20, 60, 80, 100), 0)

    def test_taper_takes_at_most_12_db(self):
        self.assertAlmostEqual(lc.compensation_db(20, 20, 90, 80), lc.compensation_db(80, 20, 90, 80) - 12)

    def test_without_f3_there_is_no_taper(self):
        self.assertEqual(lc.compensation_db(20, 60, 80), lc.compensation_db(31.5, 60, 80))

    def test_f3_bounds(self):
        for value in (*NOT_NUMBERS, 19.9, 200.1, 0, -50):
            for function in (lc.midrange_cut_db, lc.camilladsp_filters):
                self.refused('f3_hz:', function, 60, 80, value)
            self.refused('f3_hz:', lc.target_db, 100, 60, 80, value)

    def test_target_checks_the_frequency(self):
        self.refused('freq_hz:', lc.target_db, 10, 60, 80)
        self.refused('freq_hz:', lc.compensation_db, NAN, 60, 80)


class FilterTests(Case):
    def test_all_gains_are_cuts_in_a_sweep(self):
        for (low, high), f3, box in itertools.product(LEVEL_PAIRS, F3S, (None, 'ported')):
            for entry in lc.assert_cut_only(lc.camilladsp_filters(low, high, f3, box)).values():
                self.assertLessEqual(entry['parameters'].get('gain', 0), 0)

    def test_the_response_never_rises_above_zero(self):
        """Worked out from the single responses, as filter_response_db itself is limited to 0 dB."""
        for (low, high), f3 in itertools.product(LEVEL_PAIRS[::3], F3S):
            for entry in lc.camilladsp_filters(low, high, f3).values():
                values = entry['parameters']
                if entry['type'] == 'Biquad':
                    for freq in FREQUENCIES:
                        self.assertLessEqual(lc._biquad_db(values['type'], values['freq'], values['q'], values['gain'],
                                                           freq), 1e-9)

    def test_steepest_allowed_shelf_does_not_overshoot(self):
        for kind, gain in itertools.product(('Lowshelf', 'Highshelf'), (-0.1, -3, -12, -24)):
            for freq in FREQUENCIES:
                level = lc._biquad_db(kind, 300, 0.7071, gain, freq)
                self.assertTrue(gain - 1e-3 <= level <= 1e-3, (kind, gain, freq, level))

    def test_biquads_against_known_points(self):
        self.assertAlmostEqual(lc._biquad_db('Peaking', 1000, 2, -6, 1000), -6, 9)
        for kind in ('Lowshelf', 'Highshelf'):
            self.assertAlmostEqual(lc._biquad_db(kind, 1000, 0.7, -6, 1000), -3, 9)
        self.assertAlmostEqual(lc._biquad_db('Lowshelf', 1000, 0.7, -6, 20), -6, 2)
        self.assertAlmostEqual(lc._biquad_db('Lowshelf', 1000, 0.7, -6, 12500), 0, 2)
        self.assertAlmostEqual(lc._biquad_db('Highshelf', 1000, 0.7, -6, 20), 0, 2)
        self.assertAlmostEqual(lc._biquad_db('Highshelf', 1000, 0.7, -6, 12500), -6, 2)

    def test_highpass_responses(self):
        self.assertAlmostEqual(lc._highpass_db('ButterworthHighpass', 50, 4, 50), -3.0103, 4)
        self.assertAlmostEqual(lc._highpass_db('LinkwitzRileyHighpass', 50, 4, 50), -6.0206, 4)
        self.assertAlmostEqual(lc._highpass_db('ButterworthHighpass', 80, 4, 20), -48.165, 2)

    def test_the_filters_follow_the_target(self):
        """Within 0.05 dB for every dB between the two levels."""
        for (low, high), f3 in itertools.product(((65, 80), (50, 82), (35, 85), (20, 90)), F3S):
            filters = lc.camilladsp_filters(low, high, f3)
            for freq in FREQUENCIES:
                if freq >= (f3 or 31.5):
                    self.assertAlmostEqual(lc.filter_response_db(filters, freq), lc.target_db(freq, low, high, f3),
                                           delta=0.05 * (high - low))

    def test_typical_fit_is_below_0_7_db(self):
        for f3 in (32, 55, 80, 120):
            self.assertLess(audit(listening_spl_db=65, reference_spl_db=80, f3_hz=f3).max_fit_error_db, 0.7)

    def test_the_sealed_filters_taper_below_f3(self):
        filters = lc.camilladsp_filters(60, 80, 80, 'sealed')
        self.assertEqual(filters['loudness_taper']['parameters']['freq'], 40)
        self.assertLess(lc.filter_response_db(filters, 25), lc.filter_response_db(filters, 80) - 4)

    def test_no_taper_shelf_with_a_highpass(self):
        self.assertNotIn('loudness_taper', lc.camilladsp_filters(60, 80, 40, 'ported'))

    def test_a_highpass_far_below_f3_keeps_the_taper_shelf(self):
        for corner, kept in ((10, True), (41, True), (41.25, False), (44, False)):
            filters = lc.camilladsp_filters(60, 80, 55, 'sealed', corner)
            self.assertEqual('loudness_taper' in filters, kept, corner)
        filters = lc.camilladsp_filters(60, 80, 55, 'sealed', 10)
        self.assertLess(abs(lc.filter_response_db(filters, 31.5) - lc.target_db(31.5, 60, 80, 55)), 0.5)

    def test_no_taper_shelf_without_f3(self):
        self.assertNotIn('loudness_taper', lc.camilladsp_filters(60, 80))

    def test_equal_levels_need_only_the_limiter(self):
        self.assertEqual(list(lc.camilladsp_filters(80, 80, 50)), ['loudness_limiter'])

    def test_above_the_reference_only_the_limiter(self):
        self.assertEqual(list(lc.camilladsp_filters(85, 80, 50)), ['loudness_limiter'])

    def test_order(self):
        names = list(lc.camilladsp_filters(50, 85, 35, 'ported'))
        self.assertEqual((names[0], names[-1]), ('loudness_subsonic', 'loudness_limiter'))

    def test_limiter(self):
        for value in (-12, -6.5, -0.1):
            self.assertEqual(lc.camilladsp_filters(65, 80, limiter_dbfs=value)['loudness_limiter'],
                             {'type': 'Limiter', 'parameters': {'clip_limit': value, 'soft_clip': False}})

    def test_limiter_bounds(self):
        for value in (*NOT_NUMBERS, None, -12.01, -0.09, 0, 3):
            self.refused('limiter_dbfs:', lc.camilladsp_filters, 65, 80, limiter_dbfs=value)

    def test_bad_enclosure(self):
        for value in NOT_NAMES:
            self.refused('enclosure_type:', lc.camilladsp_filters, 65, 80, 50, value)

    def test_same_values_same_filters(self):
        first = lc.camilladsp_filters(65, 80, 50)
        first['loudness_mid']['parameters']['gain'] = 6
        self.assertLess(lc.camilladsp_filters(65, 80, 50)['loudness_mid']['parameters']['gain'], 0)

    def test_response_checks_its_filters(self):
        self.refused('filters[a]:', lc.filter_response_db, {'a': peaking(gain=1), 'z': limiter()}, 100)
        self.refused('freq_hz:', lc.filter_response_db, {'z': limiter()}, 5)

    def test_response_without_the_highpass(self):
        filters = {'a': highpass(), 'z': limiter()}
        self.assertEqual(lc.filter_response_db(filters, 20, highpass=False), 0)
        self.assertLess(lc.filter_response_db(filters, 20), -10)


class CutOnlyTests(Case):
    def bad(self, start='filters[a]:', **filters):
        self.refused(start, lc.assert_cut_only, {'z': limiter(), **filters}, code='unsafe_filter')

    def test_returns_good_filters(self):
        filters = {'a': highpass(), 'b': peaking(), 'c': peaking(type='Lowshelf', q=0.7),
                   'd': peaking(type='Highshelf', q=0.7), 'z': limiter()}
        before = copy.deepcopy(filters)
        self.assertIs(lc.assert_cut_only(filters), filters)
        self.assertEqual(filters, before)

    def test_zero_gain_is_allowed(self):
        lc.assert_cut_only({'a': peaking(gain=0), 'z': limiter()})

    def test_positive_gain(self):
        for kind, gain in itertools.product(('Peaking', 'Lowshelf', 'Highshelf'), (1e-9, 0.1, 3, 24)):
            self.bad(a=peaking(type=kind, q=0.7, gain=gain))

    def test_too_deep(self):
        self.bad(a=peaking(gain=-24.1))

    def test_gain_is_no_number(self):
        for value in (*NOT_NUMBERS, None):
            self.bad(a=peaking(gain=value))

    def test_bad_q(self):
        for value in (*NOT_NUMBERS, None, 0, -1, 0.29, 10.1):
            self.bad(a=peaking(q=value))

    def test_resonant_shelf(self):
        for kind, q in itertools.product(('Lowshelf', 'Highshelf'), (0.39, 0.71, 1, 5)):
            self.bad(a=peaking(type=kind, q=q))

    def test_bad_frequency(self):
        for value in (*NOT_NUMBERS, None, 0, -100, 9.9, 20001):
            self.bad(a=peaking(freq=value))

    def test_unknown_biquad(self):
        for value in ('Notch', 'Highpass', 'Lowpass', 'peaking', 'Free', '', None, 1, [], {}):
            self.bad(a=peaking(type=value))

    def test_unknown_filter(self):
        for kind in ('Gain', 'Conv', 'Volume', 'Loudness', 'biquad', '', None, 1, [], {}):
            self.bad(a={'type': kind, 'parameters': {'gain': -3}})

    def test_filter_is_no_object(self):
        for value in (None, 1, 'Biquad', [], [peaking()], ()):
            self.bad(a=value)

    def test_parameters_are_no_object(self):
        for value in (None, 1, 'x', []):
            self.bad(a={'type': 'Biquad', 'parameters': value})

    def test_missing_parameters(self):
        self.bad(a={'type': 'Biquad'})
        for key in ('type', 'freq', 'q', 'gain'):
            entry = peaking()
            del entry['parameters'][key]
            self.bad(a=entry)

    def test_unknown_parameters(self):
        self.bad(a=peaking(boost=3))
        self.bad(a={**peaking(), 'gain': 3})
        self.bad(a=highpass(gain=3))
        self.bad(a=limiter(gain=3))

    def test_missing_limiter(self):
        for filters in ({}, {'a': peaking()}):
            self.refused('filters:', lc.assert_cut_only, filters, code='unsafe_filter')

    def test_two_limiters(self):
        self.bad('filters:', a=limiter())

    def test_limiter_ceiling(self):
        for value in (*NOT_NUMBERS, None, 0, 0.5, -0.09, -12.1):
            self.refused('filters[z]:', lc.assert_cut_only, {'z': limiter(clip_limit=value)}, code='unsafe_filter')

    def test_limiter_ceiling_edges(self):
        for value in (-12, -12.0, -0.1):
            lc.assert_cut_only({'z': limiter(clip_limit=value)})

    def test_soft_clip(self):
        for value in (True, None, 0, 'false'):
            self.refused('filters[z]:', lc.assert_cut_only, {'z': limiter(soft_clip=value)})

    def test_two_highpasses(self):
        self.bad('filters:', a=highpass(), b=highpass(freq=20))

    def test_highpass_order(self):
        for value in (0, 1, 3, 6, 8, 4.0, True, '4', None):
            self.bad(a=highpass(order=value))

    def test_highpass_type(self):
        for value in ('ButterworthLowpass', 'LinkwitzRileyLowpass', 'Tilt', None, 1, []):
            self.bad(a=highpass(type=value))
        for value in ('ButterworthHighpass', 'LinkwitzRileyHighpass'):
            lc.assert_cut_only({'a': highpass(type=value), 'z': limiter()})

    def test_highpass_frequency(self):
        for value in (*NOT_NUMBERS, None, 0, 9.9, 200.1):
            self.bad(a=highpass(freq=value))

    def test_too_many_filters(self):
        self.bad('filters:', **{f'p{number}': peaking() for number in range(9)})
        lc.assert_cut_only({'z': limiter(), **{f'p{number}': peaking() for number in range(8)}})

    def test_no_object(self):
        for value in (None, [], 'x', 1, [limiter()]):
            self.refused('filters:', lc.assert_cut_only, value, code='unsafe_filter')

    def test_names(self):
        for value in ('', 'a b', 'a:\n  gain', '#a', '1a', 1, None, 'a' * 65, 'a\n'):
            self.refused('filters:', lc.assert_cut_only, {value: limiter()}, code='unsafe_filter')


class YamlTests(Case):
    def test_round_trip(self):
        for f3, box in itertools.product(F3S, (None, 'sealed', 'ported')):
            filters = lc.camilladsp_filters(55, 85, f3, box)
            self.assertEqual(read_yaml(lc.camilladsp_yaml(filters))[0], filters)

    def test_pipeline(self):
        filters = lc.camilladsp_filters(65, 80, 40, 'ported')
        pipeline = read_yaml(lc.camilladsp_yaml(filters))[1]
        self.assertEqual(pipeline, ['- type: Filter', 'channels: [0, 1]', 'names:', *(f'- {name}' for name in filters)])

    def test_channels(self):
        self.assertIn('channels: [2]\n', lc.camilladsp_yaml({'z': limiter()}, [2]))

    def test_bad_channels(self):
        for value in (None, [], 0, '01', [0, 0], [-1], [64], [True], [0.0], ['0'], {0: 1}):
            self.refused('channels:', lc.camilladsp_yaml, {'z': limiter()}, value)

    def test_unsafe_filters_give_no_yaml(self):
        self.refused('filters[a]:', lc.camilladsp_yaml, {'a': peaking(gain=0.1), 'z': limiter()})

    def test_only_cuts_in_the_text(self):
        for (low, high), f3 in itertools.product(LEVEL_PAIRS, F3S):
            text = lc.camilladsp_yaml(lc.camilladsp_filters(low, high, f3))
            gains = re.findall(r'gain: (.*)', text)
            self.assertTrue(gains or lc.midrange_cut_db(low, high, f3) < 0.1)
            self.assertTrue(all(float(gain) <= 0 for gain in gains), gains)

    def test_types_stay(self):
        text = lc.camilladsp_yaml({'a': highpass(), 'z': limiter()})
        self.assertIn('order: 4\n', text)
        self.assertIn('freq: 30.0\n', text)
        self.assertIn('soft_clip: false\n', text)

    def test_words_of_yaml_are_quoted(self):
        for name in ('on', 'null', 'yes', 'n', 'true'):
            self.assertIn(f'  "{name}":\n', lc.camilladsp_yaml({name: limiter()}))

    def test_no_exponents(self):
        self.assertNotRegex(lc.camilladsp_yaml({'a': peaking(gain=-1e-5), 'z': limiter()}), r'\de-')

    def test_plain_text(self):
        text = lc.camilladsp_yaml(lc.camilladsp_filters(65, 80, 50))
        self.assertTrue(text.isascii() and text.endswith('\n'))
        self.assertNotIn('\t', text)


class SubsonicTests(Case):
    def test_recommended(self):
        for f3, wanted in ((20, 16), (32, 25.6), (35, 28), (100, 80), (200, 160)):
            self.assertEqual(lc.recommended_subsonic_hpf_hz(f3), wanted)

    def test_recommended_is_in_the_safe_range(self):
        for f3 in range(20, 201):
            corner = lc.recommended_subsonic_hpf_hz(f3)
            self.assertTrue(15 <= corner <= 160 and 0.75 <= corner / f3 <= 0.85)

    def test_recommended_checks_f3(self):
        for value in (*NOT_NUMBERS, None, 10):
            self.refused('f3_hz:', lc.recommended_subsonic_hpf_hz, value)

    def test_ported_gets_a_highpass(self):
        self.assertEqual(lc.camilladsp_filters(65, 80, 40, 'ported')['loudness_subsonic'], {
            'type': 'BiquadCombo', 'parameters': {'type': 'ButterworthHighpass', 'freq': 32.0, 'order': 4}})

    def test_sealed_gets_none(self):
        self.assertNotIn('loudness_subsonic', lc.camilladsp_filters(65, 80, 40, 'sealed'))

    def test_missing_warns(self):
        report = ported()
        self.has(report, 'SUBSONIC_MISSING', 'WARN')
        self.assertEqual((report.subsonic.stated_hz, report.subsonic.used_hz), (None, 32))

    def test_missing_without_compensation_passes(self):
        self.has(ported(listening_spl_db=80), 'SUBSONIC_NOT_STRESSED', 'PASS')

    def test_missing_without_f3_warns(self):
        report = audit(listening_spl_db=65, reference_spl_db=80, enclosure_type='ported')
        self.has(report, 'SUBSONIC_MISSING', 'WARN')
        self.assertIsNone(report.subsonic.used_hz)
        self.assertIn('f3_hz', ' '.join(report.recommendations()))

    def test_good(self):
        for corner in (30, 32, 34, 40):
            report = ported(subsonic_hpf_hz=corner)
            self.has(report, 'SUBSONIC_OK', 'PASS')
            self.assertEqual(report.subsonic.used_hz, corner)

    def test_low_warns_and_is_replaced(self):
        for corner in (20, 25, 29.9):
            report = ported(subsonic_hpf_hz=corner)
            self.has(report, 'SUBSONIC_LOW', 'WARN')
            self.assertEqual(report.subsonic.used_hz, 32)

    def test_far_too_low_fails_and_is_replaced(self):
        for corner in (10, 15, 19.9):
            report = ported(subsonic_hpf_hz=corner)
            self.has(report, 'SUBSONIC_UNSAFE', 'FAIL')
            self.assertEqual(report.filters()['loudness_subsonic']['parameters']['freq'], 32)

    def test_low_is_judged_without_compensation_too(self):
        self.has(ported(listening_spl_db=80, subsonic_hpf_hz=15), 'SUBSONIC_UNSAFE', 'FAIL')

    def test_high_warns(self):
        for box in ('sealed', 'ported'):
            self.has(base(enclosure_type=box, subsonic_hpf_hz=60), 'SUBSONIC_HIGH', 'WARN')

    def test_low_is_fine_for_sealed(self):
        report = base(subsonic_hpf_hz=20)
        self.has(report, 'SUBSONIC_OK', 'PASS')
        self.assertEqual(report.subsonic.used_hz, 20)

    def test_sealed_without_one_is_not_judged(self):
        self.assertFalse([code for code in self.codes(base()) if code.startswith('SUBSONIC')])

    def test_stated_without_f3_is_not_judged(self):
        report = audit(listening_spl_db=65, reference_spl_db=80, enclosure_type='ported', subsonic_hpf_hz=25)
        self.assertEqual((report.status, report.subsonic.used_hz), ('WARN', 25))
        self.has(report, 'SUBSONIC_UNVERIFIED', 'WARN')
        self.assertIn('subsonic_hpf_hz:', ' '.join(report.not_judged))
        for box in (None, 'sealed'):
            report = audit(listening_spl_db=65, reference_spl_db=80, enclosure_type=box, subsonic_hpf_hz=60)
            self.assertEqual(report.status, 'PASS')
            self.assertFalse([code for code in self.codes(report) if code.startswith('SUBSONIC')])
            self.assertIn('subsonic_hpf_hz: cannot be judged without f3_hz.', report.not_judged)

    def test_ported_with_a_useless_highpass_and_no_f3_never_passes(self):
        for listening in (60, 80):                  # also with nothing to compensate
            report = audit(listening_spl_db=listening, reference_spl_db=80, enclosure_type='ported',
                           subsonic_hpf_hz=10)
            self.assertEqual(report.status, 'WARN')
            self.has(report, 'SUBSONIC_UNVERIFIED', 'WARN')
            self.assertIn('State f3_hz', ' '.join(report.to_dict()['recommendations']))

    def test_the_highpass_protects_below_the_tuning(self):
        filters = lc.camilladsp_filters(60, 80, 80, 'ported')
        self.assertLess(lc.filter_response_db(filters, 32), -20)
        self.assertGreater(lc.filter_response_db(filters, 80), -2)


class VerdictTests(Case):
    def cut_level(self, wanted, f3=20):
        """The listening level at which the midrange is cut by this much, for a reference of 90 dB."""
        low, high = 20.0, 90.0
        for _ in range(60):
            middle = (low + high) / 2
            low, high = (middle, high) if lc.midrange_cut_db(middle, 90, f3) > wanted else (low, middle)
        return high

    def at_cut(self, wanted, **values):
        return audit(listening_spl_db=self.cut_level(wanted), reference_spl_db=90, f3_hz=20, system_snr_db=140,
                     **values)

    def test_depth(self):
        for cut, code, severity in ((11.9, 'CUT_DEPTH_OK', 'PASS'), (12.1, 'DEEP_CUT', 'WARN'),
                                    (19.9, 'DEEP_CUT', 'WARN'), (20.1, 'EXTREME_CUT', 'FAIL')):
            report = self.at_cut(cut)
            self.assertAlmostEqual(report.levels.midrange_cut_db, cut, 4)
            self.has(report, code, severity)
            self.assertEqual(report.status, severity)

    def test_exactly_12_and_20_db_are_on_the_better_side(self):
        budget = base().levels
        self.assertEqual(lc._judge_depth(dataclasses.replace(budget, midrange_cut_db=12.0)).severity, 'PASS')
        self.assertEqual(lc._judge_depth(dataclasses.replace(budget, midrange_cut_db=20.0)).severity, 'WARN')

    def test_depth_texts_do_not_show_the_limit(self):
        budget = base().levels
        self.assertIn('12.1 dB', lc._judge_depth(dataclasses.replace(budget, midrange_cut_db=12.01)).message)
        self.assertIn('20.1 dB', lc._judge_depth(dataclasses.replace(budget, midrange_cut_db=20.01)).message)

    def test_residual_snr(self):
        for snr in (80, 96, 120):
            levels = base(system_snr_db=snr).levels
            self.assertAlmostEqual(levels.residual_snr_db, snr - levels.midrange_cut_db)

    def test_snr(self):
        cut = base().levels.midrange_cut_db
        for left, code, severity in ((75.001, 'SNR_OK', 'PASS'), (75, 'SNR_OK', 'PASS'), (74.99, 'LOW_SNR', 'WARN'),
                                     (60, 'LOW_SNR', 'WARN'), (59.99, 'SNR_LOST', 'FAIL')):
            report = base(system_snr_db=left + cut)
            self.has(report, code, severity)
            self.assertEqual(report.status, severity)

    def test_snr_text_does_not_show_the_limit(self):
        report = base(system_snr_db=74.99 + base().levels.midrange_cut_db)
        self.assertIn('74.9 dB', report.to_dict()['warnings'][0])

    def test_snr_is_judged_without_a_cut(self):
        self.has(audit(listening_spl_db=80, reference_spl_db=80, system_snr_db=55), 'SNR_LOST', 'FAIL')

    def test_default_snr(self):
        self.assertEqual(base().setup.system_snr_db, 96)

    def test_headroom_formula(self):
        levels = base(limiter_dbfs=-3).levels
        peak = -6 + 65 - 80 + levels.midrange_cut_db
        self.assertAlmostEqual(levels.peak_level_dbfs, peak)
        self.assertAlmostEqual(levels.headroom_margin_db, -3 - peak)

    def test_reference_peak_is_the_headroom_of_the_speaker_config(self):
        self.assertEqual(lc.REFERENCE_PEAK_DBFS, audio_config.SPEC['properties']['headroom_db']['maximum'])

    def test_limiter_at_work(self):
        flat = {'listening_spl_db': 80, 'reference_spl_db': 80}
        self.has(audit(**flat, limiter_dbfs=-6), 'HEADROOM_OK', 'PASS')
        report = audit(**flat, limiter_dbfs=-6.5)
        self.has(report, 'LIMITER_ACTIVE', 'WARN')
        self.assertAlmostEqual(report.levels.headroom_margin_db, -0.5)

    def test_quieter_never_costs_headroom(self):
        margins = [base(listening_spl_db=level).levels.headroom_margin_db for level in range(80, 19, -5)]
        self.assertEqual(margins, sorted(margins))

    def test_makeup_is_the_cut(self):
        levels = base().levels
        self.assertEqual(levels.volume_makeup_db, levels.midrange_cut_db)

    def test_play_cap(self):
        for minutes, code, severity in ((0.1, 'PLAY_CAP_OK', 'PASS'), (240, 'PLAY_CAP_OK', 'PASS'),
                                        (240.01, 'OVER_PLAY_CAP', 'WARN'), (1440, 'OVER_PLAY_CAP', 'WARN')):
            report = base(session_minutes=minutes)
            self.has(report, code, severity)
            self.assertEqual(report.play_cap.within_cap, severity == 'PASS')
            self.assertEqual(report.status, severity)

    def test_play_cap_is_always_in_the_report(self):
        self.assertEqual(base().to_dict()['play_cap'],
                         {'session_minutes': None, 'play_cap_minutes': 240, 'within_cap': None})
        self.assertIn('session_minutes:', ' '.join(base().not_judged))

    def test_same_limits_as_the_headphone_advisor(self):
        self.assertEqual((lc.PLAY_CAP_MIN, lc.MIN_AMBIENT_MARGIN_DB, lc.LIMITS['session_minutes'][:2]),
                         (headphone_monitor_advisor.PLAY_CAP_MIN, headphone_monitor_advisor.MIN_SNR_DB,
                          headphone_monitor_advisor.DOSE_LIMITS['session_minutes']))

    def test_ambient(self):
        for noise, code, severity in ((40, 'AMBIENT_OK', 'PASS'), (55, 'AMBIENT_OK', 'PASS'),
                                      (55.1, 'MASKED_BY_AMBIENT', 'WARN'), (80, 'MASKED_BY_AMBIENT', 'WARN')):
            report = base(ambient_noise_dba=noise)
            self.has(report, code, severity)
            self.assertAlmostEqual(report.levels.ambient_margin_db, 65 - noise)

    def test_ambient_below_and_above(self):
        texts = [base(ambient_noise_dba=noise).to_dict()['warnings'][0] for noise in (80, 60)]
        self.assertIn('15.0 dB below', texts[0])
        self.assertIn('5.0 dB above', texts[1])

    def test_ambient_is_not_rounded_up_to_the_limit(self):
        report = base(ambient_noise_dba=55.04)
        self.has(report, 'MASKED_BY_AMBIENT', 'WARN')
        self.assertIn('is 9.9 dB above', report.to_dict()['warnings'][0])
        self.assertIn('is 0.1 dB below', base(ambient_noise_dba=65.04).to_dict()['warnings'][0])

    def test_ambient_not_given(self):
        self.assertIsNone(base().levels.ambient_margin_db)
        self.assertIn('ambient_noise_dba:', ' '.join(base().not_judged))

    def test_above_the_reference(self):
        report = base(listening_spl_db=84)
        self.has(report, 'ABOVE_REFERENCE', 'WARN')
        self.assertEqual((report.status, report.levels.midrange_cut_db, report.levels.peak_frequency_hz),
                         ('WARN', 0, None))
        self.assertLess(report.bands[0].differential_db, 0)
        self.assertEqual({item.target_db for item in report.bands}, {0})

    def test_at_the_reference(self):
        report = base(listening_spl_db=80)
        self.has(report, 'NO_COMPENSATION_NEEDED', 'PASS')
        self.assertEqual((report.status, report.max_fit_error_db), ('PASS', 0))

    def test_hardly_below_the_reference(self):
        report = base(listening_spl_db=79.99)
        self.has(report, 'NO_COMPENSATION_NEEDED', 'PASS')
        self.assertEqual(list(report.filters()), ['loudness_limiter'])

    def test_compensation(self):
        report = base()
        self.has(report, 'COMPENSATION_READY', 'PASS')
        self.assertEqual(report.levels.peak_frequency_hz, 55)

    def test_worst_finding_decides(self):
        report = base(system_snr_db=60, session_minutes=300)
        self.assertEqual((report.status, report.ok), ('FAIL', False))

    def test_not_judged_without_optional_values(self):
        texts = audit(listening_spl_db=65, reference_spl_db=80).not_judged
        self.assertEqual([text.split(':')[0] for text in texts],
                         ['f3_hz', 'enclosure_type', 'ambient_noise_dba', 'session_minutes'])

    def test_everything_given(self):
        self.assertEqual(base(ambient_noise_dba=40, session_minutes=60).not_judged, ())

    def test_treble_above_80_phon_is_extrapolated(self):
        self.assertIn('treble:', ' '.join(base(reference_spl_db=80.1).not_judged))
        self.assertNotIn('treble:', ' '.join(base().not_judged))


class ValidationTests(Case):
    def test_required(self):
        self.refused('listening_spl_db: is required', audit, code='missing_field')
        self.refused('reference_spl_db: is required', audit, listening_spl_db=60, code='missing_field')

    def test_unknown_field(self):
        self.refused('boost_db:', base, boost_db=3, code='unknown_field')

    def test_enclosure(self):
        for value in NOT_NAMES:
            self.refused('enclosure_type:', base, enclosure_type=value, code='invalid_argument')

    def test_preset_names(self):
        for value in (*NOT_NAMES, 'late-night-workshop'):
            self.refused('preset:', audit, value)

    def test_error_payload(self):
        error = self.refused('f3_hz:', base, f3_hz=5)
        self.assertEqual(lc.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_defaults_cannot_be_none_in_the_setup(self):
        for name in ('system_snr_db', 'limiter_dbfs'):
            self.refused(f'{name}:', lc.LoudnessContourSetup, **{**BASE, name: None})

    def test_integers_become_floats(self):
        self.assertIs(type(base(f3_hz=50).setup.f3_hz), float)

    def test_no_minus_zero(self):
        self.assertEqual(math.copysign(1, base(ambient_noise_dba=-0.0).setup.ambient_noise_dba), 1)


NUMBERS = ('listening_spl_db', 'reference_spl_db', 'f3_hz', 'subsonic_hpf_hz', 'system_snr_db', 'ambient_noise_dba',
           'session_minutes', 'limiter_dbfs')


def _add_validation_tests():
    def make(name):
        low, high, _ = lc.LIMITS[name]

        def refuses_what_is_no_number(self):
            for value in NOT_NUMBERS:
                self.refused(f'{name}: must be a finite number', base, **{name: value}, code='invalid_argument')

        def refuses_what_is_out_of_bounds(self):
            for value in (low - 0.01, high + 0.01, -1e6, 1e6):
                self.refused(f'{name}:', base, **{name: value}, code='invalid_argument')

        def takes_its_bounds(self):
            for value in (low, high):
                self.assertEqual(getattr(base(**{name: value}).setup, name), value)
        return refuses_what_is_no_number, refuses_what_is_out_of_bounds, takes_its_bounds

    for name in NUMBERS:
        for test in make(name):
            setattr(ValidationTests, f'test_{name}_{test.__name__}', test)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(set(lc.PRESETS), set(STATUS))
        self.assertEqual(set(lc.list_presets()), set(STATUS))

    def test_names_tell_the_status(self):
        for name, status in STATUS.items():
            self.assertTrue(name.endswith('-' + status.lower()))

    def test_the_list_is_a_copy(self):
        lc.list_presets()['late-night-workshop-pass']['f3_hz'] = 1
        self.assertEqual(lc.PRESETS['late-night-workshop-pass']['f3_hz'], 55)

    def test_a_stated_value_replaces_the_one_of_the_preset(self):
        self.assertEqual(audit('long-workshop-session-warn', session_minutes=200).status, 'PASS')
        self.assertEqual(audit('ported-sub-unprotected-warn', subsonic_hpf_hz=28).status, 'PASS')

    def test_none_keeps_the_value_of_the_preset(self):
        name = 'noisy-dac-whisper-fail'
        self.assertEqual(audit(name, system_snr_db=None), audit(name))


def _add_preset_tests():
    def make(name, status):
        def has_its_status(self):
            report = audit(name)
            self.assertEqual((report.status, report.ok, report.preset), (status, status != 'FAIL', name))

        def has_its_reasons(self):
            found = {code for code, severity in self.codes(audit(name)).items() if severity != 'PASS'}
            self.assertEqual(found, REASONS.get(name, set()))

        def is_cut_only(self):
            filters = audit(name).filters()
            self.assertIs(lc.assert_cut_only(filters), filters)
            self.assertTrue(all(entry['parameters'].get('gain', 0) <= 0 for entry in filters.values()))

        def yaml_is_cut_only(self):
            report = audit(name).to_dict()['eq']
            self.assertEqual(read_yaml(report['camilladsp_yaml'])[0], report['camilladsp_filters'])
            for gain in re.findall(r'gain: (.*)', report['camilladsp_yaml']):
                self.assertLess(float(gain), 0)

        def survives_json(self):
            report = audit(name).to_dict()
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

        def inputs_give_the_same_report(self):
            first = audit(name)
            again = audit(**json.loads(json.dumps(first.to_dict()['inputs'])))
            self.assertEqual(dataclasses.replace(first, preset=None), again)

        def has_a_description(self):
            self.assertTrue(lc.PRESETS[name]['description'])
        return (has_its_status, has_its_reasons, is_cut_only, yaml_is_cut_only, survives_json,
                inputs_give_the_same_report, has_a_description)

    for name, status in STATUS.items():
        for test in make(name, status):
            setattr(PresetTests, f"test_{name.replace('-', '_')}_{test.__name__}", test)


class ReportTests(Case):
    def test_keys(self):
        for report in (base(), ported(ambient_noise_dba=40, session_minutes=60), base(listening_spl_db=85)):
            self.assertEqual(set(report.to_dict()), REPORT_KEYS)

    def test_nothing_is_applied(self):
        report = base().to_dict()
        self.assertEqual((report['schema_version'], report['kind'], report['applied'], report['live_sound_changed']),
                         (1, 'loudness_contour', False, False))

    def test_bands(self):
        bands = base().to_dict()['bands']
        self.assertEqual([item['freq_hz'] for item in bands], [31.5, 63, 125, 250, 1000, 4000, 8000, 12500])
        self.assertEqual([item['in_usable_band'] for item in bands], [False] + [True] * 7)

    def test_band_values(self):
        for item in base().bands:
            self.assertEqual(item.listening_contour_db, lc.iso226_spl_db(item.freq_hz, 65))
            self.assertEqual(item.reference_contour_db, lc.iso226_spl_db(item.freq_hz, 80))
            self.assertEqual(item.target_db, lc.target_db(item.freq_hz, 65, 80, 55))

    def test_warnings_and_violations(self):
        report = base(system_snr_db=60, session_minutes=300).to_dict()
        self.assertEqual((len(report['warnings']), len(report['violations'])), (1, 1))
        self.assertEqual(len(report['recommendations']), 2)
        self.assertIn('converter', report['recommendations'][0])

    def test_a_pass_recommends_nothing(self):
        self.assertEqual(base().recommendations(), ())

    def parts(self):
        report = ported(ambient_noise_dba=40, session_minutes=60)
        return (report, report.setup, report.bands[0], report.levels, report.subsonic, report.play_cap,
                report.findings[0])

    def test_everything_is_frozen(self):
        for item in self.parts():
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(item, dataclasses.fields(item)[0].name, None)

    def test_every_part_has_a_plain_dict(self):
        for item in self.parts():
            data = item.to_dict()
            self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)

    def test_same_values_same_report(self):
        self.assertEqual(base().to_dict(), base().to_dict())

    def test_finding_codes_are_unique(self):
        report = ported(ambient_noise_dba=40, session_minutes=60)
        self.assertEqual(len(self.codes(report)), len(report.findings))


class CommandLineTests(Case):
    ARGS = ('--listening-spl-db', '65', '--reference-spl-db', '80')

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = lc.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def module(self, *argv):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.loudness_contour_advisor', *argv], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)

    def test_exit_status_of_every_preset(self):
        for name, status in STATUS.items():
            code, out, err = self.run_main('--preset', name)
            self.assertEqual((code, err), (1 if status == 'FAIL' else 0, ''))
            self.assertTrue(out.startswith(f'Loudness contour: {status}\n'))

    def test_json_is_the_report(self):
        for name in STATUS:
            self.assertEqual(json.loads(self.run_main('--preset', name, '--json')[1]), audit(name).to_dict())

    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]), lc.list_presets())

    def test_overrides(self):
        code, out, _ = self.run_main('--preset', 'noisy-dac-whisper-fail', '--system-snr-db', '110', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['status'], report['inputs']['system_snr_db']), (0, 'WARN', 110))

    def test_every_field_has_an_option(self):
        wanted = {'listening_spl_db': 62.0, 'reference_spl_db': 79.0, 'f3_hz': 41.0, 'enclosure_type': 'ported',
                  'subsonic_hpf_hz': 33.0, 'system_snr_db': 101.0, 'ambient_noise_dba': 38.0, 'session_minutes': 77.0,
                  'limiter_dbfs': -4.0}
        self.assertEqual(set(wanted), {field.name for field in dataclasses.fields(lc.LoudnessContourSetup)})
        argv = [part for name, value in wanted.items() for part in ('--' + name.replace('_', '-'), str(value))]
        self.assertEqual(json.loads(self.run_main(*argv, '--json')[1])['inputs'], wanted)

    def test_text_shows_all_parts(self):
        out = self.run_main('--preset', 'ported-sub-unprotected-warn')[1]
        for part in ('Levels', 'Midrange cut', 'SNR', 'Headroom', 'Play cap', '12500', 'Checks:', 'Not judged:',
                     'Recommendations:', 'Equalizer:', 'Assumptions:', 'CamillaDSP:', 'loudness_subsonic', 'Read-only'):
            self.assertIn(part, out)

    def test_text_without_a_session(self):
        self.assertIn('no session given, cap 240 min', self.run_main(*self.ARGS)[1])

    def test_nothing_given(self):
        self.assertIn('listening_spl_db: is required', self.bad())

    def test_unknown_preset(self):
        self.assertIn('preset:', self.bad('--preset', 'unknown'))

    def test_unknown_enclosure(self):
        self.assertIn('enclosure_type:', self.bad(*self.ARGS, '--enclosure-type', 'horn'))

    def test_bad_numbers(self):
        for name in NUMBERS:
            for value in ('nan', 'inf', '-inf', '1e999'):
                self.assertIn(f'{name}:', self.bad(*self.ARGS, f"--{name.replace('_', '-')}={value}"))

    def test_not_a_number(self):
        self.bad(*self.ARGS, '--f3-hz', 'low')

    def test_missing_value(self):
        self.bad('--listening-spl-db')

    def test_unknown_option(self):
        self.bad(*self.ARGS, '--boost', '3')

    def test_no_abbreviations(self):
        self.bad('--listening', '65')

    def test_unsafe_limiter(self):
        self.assertIn('limiter_dbfs:', self.bad(*self.ARGS, '--limiter-dbfs', '0'))

    def test_invalid_value_with_json(self):
        code, out, err = self.run_main('--listening-spl-db', '5', '--reference-spl-db', '80', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: listening_spl_db:'))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_as_a_module(self):
        for name, wanted in (('late-night-workshop-pass', 0), ('long-workshop-session-warn', 0),
                             ('extreme-attenuation-fail', 1)):
            done = self.module('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (wanted, ''))
            self.assertEqual(json.loads(done.stdout)['status'], STATUS[name])

    def test_invalid_as_a_module(self):
        done = self.module('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: preset:'))

    def closed(self, *args):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.loudness_contour_advisor', *args],
                                  stdout=writer, stderr=subprocess.PIPE, text=True, cwd=ROOT, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_a_reader_that_left_keeps_the_verdict(self):
        for args, code in ((('--preset', 'late-night-workshop-pass'), 0), (('--preset', 'noisy-dac-whisper-fail'), 1),
                           (('--list-presets',), 0), (('--help',), 0)):
            for more in ((), ('--json',)):
                self.assertEqual(self.closed(*args, *more), (code, ''), (args, more))

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_a_reader_that_left_with_invalid_input(self):
        code, err = self.closed(*self.ARGS, '--limiter-dbfs', '0', '--json')
        self.assertEqual((code, err.count('\n')), (2, 1), err)
        self.assertTrue(err.startswith('error: limiter_dbfs:'))

    def test_a_closed_stdout(self):
        """Python sets sys.stdout to None then."""
        for name, code in (('late-night-workshop-pass', 0), ('noisy-dac-whisper-fail', 1)):
            with mock.patch.object(lc.sys, 'stdout', None):
                self.assertEqual(lc.main(['--preset', name]), code)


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

    def test_no_host_values(self):
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', self.TEXT))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(lc).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 6)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'loudness_contour_advisor.py'"), 1)


_add_band_tests()
_add_validation_tests()
_add_preset_tests()


if __name__ == '__main__':
    unittest.main()
