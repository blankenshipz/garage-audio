"""Tests of the cut-only target-curve Auto-EQ engine. Synthetic: no sound, no device, no network."""
import ast
import cmath
import contextlib
import copy
import io
import json
import math
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import target_curve_autoeq_engine as eq
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.target_curve_autoeq_engine'
DOC = ROOT / 'docs' / 'target-curve-autoeq-engine.md'
NULL_PRESET = 'ported_sub_modal_peaks_and_null_flat'
SAFE = ('boomy_concrete_garage_harman_warm', 'bright_metal_shop_bk_tilt', 'workbench_podcast_speech_clear', NULL_PRESET)
UNSAFE = ('unsafe_positive_boost_eq', 'unsafe_fill_phase_nulls', 'unsafe_ported_subsonic_too_low')
GRID = eq.PRESET_GRID_HZ
REPORTS = {}


def report_of(name):
    if name not in REPORTS:
        REPORTS[name] = eq.analyze(name)
    return copy.deepcopy(REPORTS[name])


def bell(center, gain, width=0.2):
    return [gain * math.exp(-0.5 * (math.log2(freq / center) / width) ** 2) for freq in GRID]


def request(*curves, **more):
    """A flat 80 dB response plus bells, sealed, with the flat target."""
    return {'freqs_hz': list(GRID), 'measured_spl_db': [80 + sum(values) for values in zip(*curves)] or [80.0] * len(GRID),
            'target_curve': 'flat_reference', 'enclosure_type': 'sealed', **more}


def rbj_db(freq, center, gain, q, rate):
    """The cookbook formula by the analog prototype and the bilinear transform, independent of the module.

    H(s) = (s^2 + s A / Q + 1) / (s^2 + s / (A Q) + 1) with s = j tan(w / 2) / tan(w0 / 2).
    """
    amplitude = 10 ** (gain / 40)
    s = 1j * math.tan(math.pi * freq / rate) / math.tan(math.pi * center / rate)
    return 20 * math.log10(abs((s * s + s * amplitude / q + 1) / (s * s + s / (amplitude * q) + 1)))


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = eq.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


@contextlib.contextmanager
def json_file(value):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'input.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        yield str(path)


class BiquadTests(unittest.TestCase):
    def response(self, freqs, center, gain, q, rate=48000):
        return eq.bands_response_db([eq.Band(center, q, gain)], freqs, rate)

    def test_gain_at_the_centre_is_the_gain(self):
        for rate in eq.SAMPLE_RATES_HZ:
            for center in (40, 1000, 9000):
                self.assertAlmostEqual(self.response([center], center, -7.3, 2.1, rate)[0], -7.3, places=8)

    def test_matches_the_bilinear_prototype(self):
        for rate in eq.SAMPLE_RATES_HZ:
            for center, gain, q in ((63, -9, 1.5), (1000, -3, 0.7), (12000, -12, 8)):
                for freq, have in zip(GRID, self.response(GRID, center, gain, q, rate)):
                    self.assertAlmostEqual(have, rbj_db(freq, center, gain, q, rate), places=6)

    def test_matches_the_cookbook_coefficients(self):
        amplitude, w0 = 10 ** (-6 / 40), 2 * math.pi * 1000 / 48000
        alpha = math.sin(w0) / 4                # Q 2
        z = cmath.exp(-2j * math.pi * 1300 / 48000)
        top = (1 + alpha * amplitude) - 2 * math.cos(w0) * z + (1 - alpha * amplitude) * z * z
        low = (1 + alpha / amplitude) - 2 * math.cos(w0) * z + (1 - alpha / amplitude) * z * z
        self.assertAlmostEqual(self.response([1300], 1000, -6, 2)[0], 20 * math.log10(abs(top / low)), places=9)

    def test_symmetric_over_log_frequency_well_below_nyquist(self):
        low, high = self.response([50, 200], 100, -8, 2)
        self.assertAlmostEqual(low, high, places=3)

    def test_symmetric_in_warped_frequency(self):
        warp = math.tan(math.pi * 8000 / 48000)
        low, high = (48000 / math.pi * math.atan(warp * share) for share in (0.5, 2))
        self.assertAlmostEqual(*self.response([low, high], 8000, -8, 2), places=8)

    def test_bandwidth_at_half_the_gain(self):
        # in dB, the half-gain points are f0 / Q apart
        q, share = 2.0, 1 / 4
        low, high = (100 * (math.sqrt(1 + share ** 2) + sign * share) for sign in (-1, 1))
        for value in self.response([low, high], 100, -10, q):
            self.assertAlmostEqual(value, -5, places=2)

    def test_a_higher_q_is_narrower(self):
        self.assertLess(self.response([130], 100, -6, 1)[0], self.response([130], 100, -6, 6)[0])

    def test_far_away_it_does_nothing(self):
        for value in self.response([1, 23999], 1000, -12, 4):
            self.assertAlmostEqual(value, 0, places=2)

    def test_a_cut_is_never_above_zero(self):
        self.assertLessEqual(max(self.response(GRID, 500, -12, 0.7)), 1e-9)

    def test_bands_add_up_in_db(self):
        bands = [eq.Band(100, 2, -3), eq.Band(120, 3, -4)]
        self.assertAlmostEqual(eq.bands_response_db(bands, [110])[0],
                               rbj_db(110, 100, -3, 2, 48000) + rbj_db(110, 120, -4, 3, 48000), places=8)

    def test_no_bands_change_nothing(self):
        self.assertEqual(eq.bands_response_db([], [100, 200]), [0.0, 0.0])


class TargetTests(unittest.TestCase):
    def check(self, curve, points):
        for freq, wanted in points:
            self.assertAlmostEqual(eq.target_db(curve, freq), wanted, places=6, msg=f'{curve} {freq}')

    def test_flat(self):
        self.check('flat_reference', ((20, 0), (1000, 0), (20000, 0)))

    def test_harman_values(self):
        self.check('harman_garage_warm', ((20, 0), (50, 0), (100, -0.8), (200, -1.6), (1600, -4),
                                          (16000, -0.8 * math.log2(320)), (20000, -0.8 * math.log2(320))))

    def test_harman_slope(self):
        for freq in (60, 500, 7000):
            self.assertAlmostEqual(eq.target_db('harman_garage_warm', 2 * freq)
                                   - eq.target_db('harman_garage_warm', freq), -0.8)

    def test_bk_values(self):
        self.check('bk_gentle_tilt', ((20, 0), (200, 0), (400, -0.4), (3200, -1.6),
                                      (16000, -0.4 * math.log2(80)), (19000, -0.4 * math.log2(80))))

    def test_bk_slope(self):
        for freq in (250, 1000, 7000):
            self.assertAlmostEqual(eq.target_db('bk_gentle_tilt', 2 * freq) - eq.target_db('bk_gentle_tilt', freq), -0.4)

    def test_speech_values(self):
        self.check('workshop_speech_clear', ((20, -6), (40, -6), (math.sqrt(40 * 150), -3), (150, 0), (1000, 0),
                                             (6000, 0), (math.sqrt(6000 * 16000), -1.5), (16000, -3), (20000, -3)))

    def test_speech_rises_then_falls(self):
        low = [eq.target_db('workshop_speech_clear', freq) for freq in GRID if freq < 1000]
        high = [eq.target_db('workshop_speech_clear', freq) for freq in GRID if freq > 1000]
        self.assertEqual(low, sorted(low))
        self.assertEqual(high, sorted(high, reverse=True))

    def test_continuous(self):
        for curve in eq.TARGET_CURVES:
            for step in range(4000):
                freq = 20 * 2 ** (step / 400)
                self.assertLess(abs(eq.target_db(curve, freq * 2 ** (1 / 400)) - eq.target_db(curve, freq)), 0.02)

    def test_never_above_zero(self):
        self.assertTrue(all(eq.target_db(curve, freq) <= 0 for curve in eq.TARGET_CURVES for freq in GRID))

    def test_unknown_curve(self):
        with self.assertRaises(eq.AutoEqError):
            eq.target_db('loud', 100)


class AnchorTests(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(eq.percentile([4, 1, 3, 2, 5], 25), 2)
        self.assertAlmostEqual(eq.percentile([1, 2, 3, 4], 25), 1.75)
        self.assertEqual(eq.percentile([7], 25), 7)

    def test_flat_response(self):
        self.assertAlmostEqual(eq.analyze(request())['anchor_offset_db'], 80)

    def test_only_200_to_4000_hz_counts(self):
        freqs = [100, 200, 1000, 4000, 5000]
        self.assertEqual(eq.anchor_offset_db(freqs, [0, 80, 80, 80, 200], 'flat_reference'), 80)

    def test_target_shape_is_taken_off(self):
        levels = [75 + eq.target_db('harman_garage_warm', freq) for freq in GRID]
        self.assertAlmostEqual(eq.anchor_offset_db(GRID, levels, 'harman_garage_warm'), 75)

    def test_peaks_do_not_lift_it(self):
        self.assertAlmostEqual(eq.analyze(request(bell(800, 10)))['anchor_offset_db'], 80, places=1)

    def test_target_and_excess_in_the_report(self):
        curves = report_of(SAFE[0])['curves']
        offset = report_of(SAFE[0])['anchor_offset_db']
        for freq, level, target, excess in zip(*(curves[key] for key in (
                'freqs_hz', 'measured_spl_db', 'target_db', 'excess_db'))):
            self.assertAlmostEqual(target, eq.target_db('harman_garage_warm', freq) + offset, places=3)
            self.assertAlmostEqual(excess, level - target, places=3)


class PlannerTests(unittest.TestCase):
    def check(self, report):
        given, found = report['settings'], report['metrics']
        self.assertLessEqual(len(report['bands']), given['max_bands'])
        for band in report['bands']:
            self.assertLessEqual(band['gain_db'], -0.5)
            self.assertGreaterEqual(band['gain_db'], given['max_cut_db'])
            self.assertGreaterEqual(band['q'], given['min_q'])
            self.assertLessEqual(band['q'], given['max_q'])
        self.assertLessEqual(max(report['curves']['eq_db']), 0)
        self.assertLessEqual(found['peak_band_rmse_after_db'], found['peak_band_rmse_before_db'])
        self.assertEqual(found['nulls_boosted_count'], 0)

    def test_presets_keep_every_bound(self):
        for name in SAFE:
            with self.subTest(name):
                self.check(report_of(name))

    def test_presets_get_better(self):
        for name in SAFE:
            found = report_of(name)['metrics']
            self.assertGreaterEqual(found['rmse_improvement_db'], 0.5)
            self.assertLess(found['max_positive_peak_after_db'], 1.0)
            self.assertAlmostEqual(found['rmse_improvement_db'], found['peak_band_rmse_before_db']
                                   - found['peak_band_rmse_after_db'], places=3)

    def test_metrics_from_an_independent_response(self):
        for name in SAFE:
            report = report_of(name)
            curves, found = report['curves'], report['metrics']
            after = [excess + sum(rbj_db(freq, band['freq_hz'], band['gain_db'], band['q'], 48000)
                                  for band in report['bands'])
                     for freq, excess in zip(curves['freqs_hz'], curves['excess_db'])]
            for key, values in (('before', curves['excess_db']), ('after', after)):
                kept = [max(value, 0) for value, excess in zip(values, curves['excess_db']) if excess >= -4]
                self.assertAlmostEqual(found[f'peak_band_rmse_{key}_db'],
                                       math.sqrt(sum(value ** 2 for value in kept) / len(kept)), places=3)
                self.assertAlmostEqual(found[f'max_positive_peak_{key}_db'], max(kept), places=3)

    def test_bands_sit_at_the_peaks(self):
        centers = [band['freq_hz'] for band in report_of(NULL_PRESET)['bands']]
        for peak in (42, 112):
            self.assertTrue(any(abs(math.log2(center / peak)) < 0.1 for center in centers))

    def test_recovers_a_known_filter(self):
        shape = [rbj_db(freq, 1000, 8, 3, 48000) for freq in GRID]
        report = eq.analyze(request(shape, max_bands=1))
        band = report['bands'][0]
        self.assertAlmostEqual(band['freq_hz'], 1000, delta=20)
        self.assertAlmostEqual(band['gain_db'], -8, delta=1)
        self.assertAlmostEqual(band['q'], 3, delta=1)

    def test_flat_response_needs_nothing(self):
        report = eq.analyze(request())
        self.assertEqual(report['bands'], [])
        self.assertNotIn('AUTOEQ_PEAKS_FLATTENED', report['flags'])

    def test_a_peak_below_1_db_is_left(self):
        self.assertEqual(eq.analyze(request(bell(100, 0.9)))['bands'], [])

    def test_max_bands(self):
        peaks = [bell(center, 9, 0.1) for center in (30, 60, 120, 400, 1500, 6000)]
        for count in (1, 3, 12):
            report = eq.analyze(request(*peaks, max_bands=count))
            self.check(report)
            if count < 6:
                self.assertEqual(len(report['bands']), count)
                self.assertTrue(any('is left' in text for text in report['warnings']))

    def test_more_bands_are_never_worse(self):
        peaks = [bell(center, 9, 0.1) for center in (30, 60, 120, 400)]
        errors = [eq.analyze(request(*peaks, max_bands=count))['metrics']['peak_band_rmse_after_db'] for count in (1, 2, 4)]
        self.assertEqual(errors, sorted(errors, reverse=True))

    def test_max_cut_limits_each_filter(self):
        report = eq.analyze(request(bell(100, 15), max_cut_db=-3.0))
        self.check(report)
        self.assertEqual(min(band['gain_db'] for band in report['bands']), -3.0)

    def test_tight_and_odd_q_range(self):
        report = eq.analyze(request(bell(100, 8, 0.05), bell(1000, 8, 0.8), min_q=1.2345, max_q=2.3456))
        self.check(report)
        self.assertTrue(report['bands'])

    def test_a_max_cut_above_the_smallest_cut_gives_no_filter(self):
        self.assertEqual(eq.analyze(request(bell(100, 8), max_cut_db=-0.2))['bands'], [])

    def test_every_sample_rate(self):
        for rate in eq.SAMPLE_RATES_HZ:
            report = eq.analyze(request(bell(100, 8), bell(12000, 6), sample_rate_hz=rate))
            self.check(report)
            self.assertIn('AUTOEQ_PEAKS_FLATTENED', report['flags'])

    def test_peak_at_the_edge_of_the_measurement(self):
        self.check(eq.analyze(request(bell(20, 9), bell(19000, 9))))

    def test_smallest_and_largest_inputs(self):
        for count in (16, 500):
            freqs = [40 * 200 ** (step / (count - 1)) for step in range(count)]
            freqs[-1] = 8000
            levels = [80 + 8 * math.exp(-0.5 * (math.log2(freq / 100) / 0.4) ** 2) for freq in freqs]
            self.check(eq.analyze(request(freqs_hz=freqs, measured_spl_db=levels)))

    def test_same_input_same_output(self):
        self.assertEqual(eq.analyze(SAFE[1]), report_of(SAFE[1]))

    def test_input_is_not_changed(self):
        value = request(bell(100, 8))
        before = copy.deepcopy(value)
        eq.analyze(value)
        self.assertEqual(value, before)

    def test_overall_level_does_not_matter(self):
        louder = request(bell(100, 8))
        louder['measured_spl_db'] = [value + 16 for value in louder['measured_spl_db']]
        self.assertEqual(eq.analyze(louder)['bands'], eq.analyze(request(bell(100, 8)))['bands'])


class NullTests(unittest.TestCase):
    def test_preset_null(self):
        report = report_of(NULL_PRESET)
        self.assertEqual(report['metrics']['nulls_detected_count'], 1)
        self.assertEqual(report['metrics']['nulls_boosted_count'], 0)
        self.assertEqual(len(report['nulls_skipped_hz']), 1)
        self.assertAlmostEqual(report['nulls_skipped_hz'][0], 69, delta=3)
        self.assertLess(report['nulls'][0]['depth_db'], -4)

    def test_no_null_point_rises(self):
        curves = report_of(NULL_PRESET)['curves']
        nulls = [change for change, excess in zip(curves['eq_db'], curves['excess_db']) if excess < -4]
        self.assertTrue(nulls)
        self.assertLessEqual(max(nulls), 0)

    def test_a_null_alone_gets_no_filter(self):
        report = eq.analyze(request(bell(70, -15)))
        self.assertEqual(report['bands'], [])
        self.assertIn('PHASE_NULLS_SAFELY_IGNORED', report['flags'])

    def test_a_null_does_not_move_the_filter_at_a_far_peak(self):
        with_null = eq.analyze(request(bell(70, -15, 0.08), bell(1000, 8)))['bands']
        self.assertEqual(with_null, eq.analyze(request(bell(1000, 8)))['bands'])

    def test_no_centre_inside_a_null(self):
        report = eq.analyze(request(bell(60, 9, 0.12), bell(80, -16, 0.1), bell(105, 9, 0.12)))
        self.assertTrue(report['bands'])
        for band in report['bands']:
            for null in report['nulls']:
                self.assertFalse(null['low_hz'] <= band['freq_hz'] <= null['high_hz'])

    def test_limit_is_4_db(self):
        self.assertEqual(eq.find_nulls([1, 2, 3], [0, -4.0, 0]), [])
        self.assertEqual(eq.find_nulls([1, 2, 3], [0, -4.01, 0])[0]['freq_hz'], 2)

    def test_runs_and_edges(self):
        found = eq.find_nulls([1, 2, 3, 4, 5], [-5, -9, 0, 0, -6])
        self.assertEqual([(item['low_hz'], item['freq_hz'], item['high_hz']) for item in found], [(1, 2, 2), (5, 5, 5)])

    def test_the_count_sees_a_boost(self):
        self.assertEqual(eq.count_boosted([eq.Band(100, 1, 3.0)], [0, -8], [0, 1]), 2)
        self.assertEqual(eq.count_boosted([eq.Band(100, 1, -3.0)], [0, -8], [0, -1]), 0)


class FlagTests(unittest.TestCase):
    def test_flags_of_each_preset(self):
        always = {'AUTOEQ_PEAKS_FLATTENED', 'CUT_ONLY_ZERO_BOOST_VERIFIED', 'SHELF_Q_BOUND_VERIFIED'}
        for name in SAFE:
            more = {'PHASE_NULLS_SAFELY_IGNORED', 'PORTED_SUBSONIC_HPF_VERIFIED'} if name == NULL_PRESET else set()
            self.assertEqual(set(report_of(name)['flags']), always | more, name)

    def test_warnings_outside_the_recommended_ranges(self):
        report = eq.analyze(request(max_cut_db=-20, min_q=0.5, max_q=12))
        self.assertEqual([text.split(':')[0] for text in report['warnings']], ['max_cut_db', 'min_q', 'max_q'])

    def test_warning_without_an_enclosure(self):
        value = request()
        del value['enclosure_type']
        self.assertTrue(eq.analyze(value)['warnings'][0].startswith('enclosure_type'))


class RefusalTests(unittest.TestCase):
    def refused(self, text, value=None, code=None, **more):
        value = {**request(), **more} if value is None else value
        with self.assertRaises(eq.AutoEqError) as caught:
            eq.analyze(value)
        self.assertIn(text, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)
        with json_file(value) as path:
            status, out, _ = run_main('--input', path, '--json')
        self.assertEqual(status, 2)
        self.assertIs(json.loads(out)['refused'], True)

    def test_positive_boost(self):
        self.refused('allow_positive_boost', allow_positive_boost=True, code='unsafe_request')

    def test_fill_nulls(self):
        self.refused('allow_fill_nulls', allow_fill_nulls=True, code='unsafe_request')

    def test_flags_must_be_false(self):
        for value in (1, 0, 'false', None):
            self.refused('allow_fill_nulls', allow_fill_nulls=value)

    def test_false_flags_are_fine(self):
        self.assertTrue(eq.analyze(request(allow_positive_boost=False, allow_fill_nulls=False))['ok'])

    def test_max_bands(self):
        for value in (0, 13, -1, 2.0, True, '8', None):
            self.refused('max_bands', max_bands=value)

    def test_max_cut(self):
        for value in (0, 0.0, 3, -24.1, True, 'deep', math.nan, -math.inf):
            self.refused('max_cut_db', max_cut_db=value)

    def test_q(self):
        for field in ('min_q', 'max_q'):
            for value in (0.49, 12.1, 0, True, math.nan, '1'):
                self.refused(field, **{field: value})

    def test_q_order(self):
        self.refused('min_q', min_q=3, max_q=2)

    def test_ends_of_the_ranges_are_allowed(self):
        self.assertTrue(eq.analyze(request(max_cut_db=-24, min_q=0.5, max_q=12, limiter_db=-0.1))['ok'])
        self.assertTrue(eq.analyze(request(min_q=2, max_q=2, limiter_db=-12, max_bands=12))['ok'])

    def test_limiter(self):
        for value in (0, -0.05, -12.1, 1, True, math.inf, '-1'):
            self.refused('limiter_db', limiter_db=value)

    def test_sample_rate(self):
        for value in (32000, 192000, 48000.0, True, '48000'):
            self.refused('sample_rate_hz', sample_rate_hz=value)

    def test_target_curve(self):
        for value in ('harman', '', None, 1, ['flat_reference']):
            self.refused('target_curve', target_curve=value)

    def test_lengths_differ(self):
        self.refused('measured_spl_db', measured_spl_db=[80.0] * (len(GRID) - 1))

    def test_too_few_or_too_many_points(self):
        for count in (0, 15, 501):
            values = [40 + 20 * step for step in range(count)]
            self.refused('freqs_hz', freqs_hz=values, measured_spl_db=values)

    def test_arrays_must_be_lists(self):
        for value in (None, 'abc', 80, {'a': 1}):
            self.refused('measured_spl_db', measured_spl_db=value)

    def test_frequencies_must_rise(self):
        for value in (GRID[4], GRID[3]):
            freqs = list(GRID)
            freqs[5] = value
            self.refused('must rise', freqs_hz=freqs)

    def test_span(self):
        for low, high in ((41, 9000), (30, 7999)):
            freqs = [low * (high / low) ** (step / 29) for step in range(29)] + [high]
            self.refused('must cover', freqs_hz=freqs, measured_spl_db=[80] * 30)

    def test_frequencies_beyond_the_sample_rate(self):
        self.refused('half the sample rate', freqs_hz=[*GRID[:-1], 24000])
        self.refused('freqs_hz', freqs_hz=[0, *GRID[1:]])

    def test_too_few_points_for_the_anchor(self):
        self.refused('anchor', freqs_hz=[20 + step for step in range(20)] + [8000], measured_spl_db=[80] * 21)

    def test_bad_numbers_in_the_arrays(self):
        for bad in (True, math.nan, math.inf, '80', None):
            for field, values in (('freqs_hz', GRID), ('measured_spl_db', [80.0] * len(GRID))):
                self.refused(f'{field}[7]', **{field: [*values[:7], bad, *values[8:]]})

    def test_a_huge_integer(self):
        self.refused('max_cut_db', max_cut_db=-10 ** 400)

    def test_ported_without_tuning(self):
        self.refused('fb_hz', enclosure_type='ported')

    def test_ported_high_pass_too_low(self):
        for tuning, corner in ((32, 23.9), (20, 17.9), (40, 29.9)):
            self.refused('too low', enclosure_type='ported', fb_hz=tuning, subsonic_hpf_hz=corner, code='unsafe_request')

    def test_bad_enclosure_values(self):
        self.refused('enclosure_type', enclosure_type='horn')
        self.refused('fb_hz', enclosure_type='ported', fb_hz=True)
        self.refused('fb_hz', enclosure_type='sealed', fb_hz=30)
        self.refused('subsonic_hpf_hz', subsonic_hpf_hz=math.nan)

    def test_missing_and_unknown_fields(self):
        for key in ('freqs_hz', 'measured_spl_db', 'target_curve'):
            value = request()
            del value[key]
            self.refused(key, value, code='missing_field')
        self.refused('unknown field', boost=3, code='unknown_field')

    def test_bad_name(self):
        for value in ('', 'a\nb', '# x', 5):
            self.refused('name', name=value)

    def test_not_an_object(self):
        for value in (None, 5, [1]):
            with self.assertRaises(eq.AutoEqError):
                eq.analyze(value)


class YamlTests(unittest.TestCase):
    def test_linter_has_no_findings_on_any_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = report_of(name)
                tuning = report['settings']['fb_hz']
                more = {'ported_sub_channels': [0, 1], 'port_tuning_hz': tuning} if tuning else {}
                lint = lint_dsp_config(parse_emitted_yaml(report['yaml']), speaker_mode='stereo', **more)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_order_and_values(self):
        for name in SAFE:
            report = report_of(name)
            config = parse_emitted_yaml(report['yaml'])
            for step in config['pipeline']:
                self.assertEqual(step['names'][0], 'subsonic_hpf')
                self.assertEqual(step['names'][-1], 'limiter')
                self.assertEqual(set(step['names']), set(config['filters']))
            cuts = [item['parameters'] for item in config['filters'].values() if item['type'] == 'Biquad']
            self.assertEqual([(item['type'], item['freq'], item['q'], item['gain']) for item in cuts],
                             [('Peaking', band['freq_hz'], band['q'], band['gain_db']) for band in report['bands']])
            limit = config['filters']['limiter']['parameters']['clip_limit']
            self.assertTrue(-12 <= limit <= -0.1)

    def test_the_whole_chain_never_boosts(self):
        for name in SAFE:
            found = analyze_chain_response(parse_emitted_yaml(report_of(name)['yaml']))
            for channel in found['channels']:
                self.assertLessEqual(channel['peak_gain_db'], 0.001)

    def test_ported_floor(self):
        self.assertEqual(eq.required_subsonic_hz(20), 18)
        self.assertEqual(eq.required_subsonic_hz(40), 30)
        for tuning in (15, 24, 33.3, 47):
            report = eq.analyze(request(enclosure_type='ported', fb_hz=tuning))
            values = parse_emitted_yaml(report['yaml'])['filters']['subsonic_hpf']['parameters']
            self.assertEqual((values['type'], values['order']), ('ButterworthHighpass', 4))
            self.assertGreaterEqual(values['freq'], max(18.0, 0.75 * tuning))
            self.assertIn('PORTED_SUBSONIC_HPF_VERIFIED', report['flags'])

    def test_a_given_high_pass_is_used(self):
        report = eq.analyze(request(enclosure_type='ported', fb_hz=32, subsonic_hpf_hz=24))
        self.assertIn('"freq": 24.0', report['yaml'])

    def test_sealed_rumble_guard(self):
        self.assertIn('"freq": 18.0', report_of(SAFE[0])['yaml'])

    def test_audit_finds_a_changed_text(self):
        text = report_of(NULL_PRESET)['yaml']
        gain = report_of(NULL_PRESET)['bands'][0]['gain_db']
        for old, new in ((f'"gain": {gain}', '"gain": 3.0'), ('"freq": 25.0', '"freq": 23.0'),
                         ('"clip_limit": -1.0', '"clip_limit": 0.0'), ('"Peaking"', '"Lowshelf"'),
                         ('"autoeq_cut_2", "limiter"]', '"limiter", "autoeq_cut_2"]')):
            self.assertIn(old, text)
            self.assertTrue(eq.audit_yaml(text.replace(old, new), fb_hz=32)[1], new)

    def test_a_boost_cannot_be_built(self):
        with self.assertRaises(eq.UnsafeRequestError):
            eq.build_camilladsp_config(eq.parse_request(request()), [eq.Band(100, 1, 0.1)])

    def test_emit_function(self):
        self.assertEqual(eq.emit_camilladsp_yaml(SAFE[0]), report_of(SAFE[0])['yaml'])


class CommandLineTests(unittest.TestCase):
    def test_preset_names(self):
        self.assertEqual(tuple(eq.PRESETS), SAFE + UNSAFE)

    def test_safe_presets(self):
        for name in SAFE:
            status, out, err = run_main('--preset', name)
            self.assertEqual((status, err), (0, ''))
            self.assertIn('0 violations, 0 warnings', out)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            status, out, err = run_main('--preset', name)
            self.assertEqual((status, out), (2, ''))
            self.assertTrue(err.startswith('error: '))

    def test_unsafe_presets_json(self):
        for name, field in zip(UNSAFE, ('allow_positive_boost', 'allow_fill_nulls', 'subsonic_hpf_hz')):
            status, out, _ = run_main('--preset', name, '--json')
            found = json.loads(out)
            self.assertEqual((status, found['ok'], found['refused']), (2, False, True))
            self.assertEqual(found['error']['code'], 'unsafe_request')
            self.assertIn(field, found['error']['message'])

    def test_unsafe_presets_emit_no_yaml(self):
        for name in UNSAFE:
            self.assertEqual(run_main('--preset', name, '--emit-yaml')[:2], (2, ''))

    def test_json(self):
        for name in SAFE:
            status, out, _ = run_main('--preset', name, '--json')
            self.assertEqual((status, json.loads(out)), (0, report_of(name)))

    def test_emit_yaml(self):
        self.assertEqual(run_main('--preset', SAFE[0], '--emit-yaml'), (0, report_of(SAFE[0])['yaml'], ''))

    def test_list_presets(self):
        status, out, _ = run_main('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(SAFE + UNSAFE)))

    def test_list_presets_json(self):
        found = json.loads(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_input_file(self):
        with json_file(request(bell(100, 8))) as path:
            status, out, _ = run_main('--input', path, '--json')
        self.assertEqual(status, 0)
        self.assertTrue(json.loads(out)['bands'])

    def test_unusable_files(self):
        for text in ('{', '"' + SAFE[0] + '"', '[]'):
            with json_file(text) as path:
                self.assertEqual(run_main('--input', path)[0], 2)
        self.assertEqual(run_main('--input', str(ROOT / 'no-such-file.json'))[0], 2)

    def test_usage_errors(self):
        for args in ((), ('--preset', 'nope'), ('--preset', SAFE[0], '--json', '--emit-yaml')):
            self.assertEqual(run_main(*args)[0], 2)

    def test_as_a_module(self):
        for name, wanted in ((SAFE[0], 0), (UNSAFE[0], 2)):
            done = subprocess.run([sys.executable, '-m', MODULE, '--preset', name], cwd=ROOT, capture_output=True,
                                  text=True, timeout=60)
            self.assertEqual(done.returncode, wanted)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        TESTS = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('target_curve_autoeq_engine.py', TESTS)
        self.assertEqual(TESTS.count('target_curve_autoeq_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(eq.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        text = DOC.read_text(encoding='utf-8')
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```(?:text|json|yaml)\n(.*?)\n```', text, re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))

    def test_example_input_in_the_guide_is_accepted(self):
        example = re.search(r'<!-- input -->\n```json\n(.*?)\n```', DOC.read_text(encoding='utf-8'), re.DOTALL)[1]
        self.assertTrue(eq.analyze(json.loads(example))['bands'])


if __name__ == '__main__':
    unittest.main()
