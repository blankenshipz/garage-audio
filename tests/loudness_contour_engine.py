"""Loudness contour engine. Synthetic, standard library only."""
import ast
import contextlib
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import equal_loudness_contour_engine as other
from garage_audio import loudness_contour_engine as lc
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.loudness_contour_engine'
SAFE = [name for name in lc.PRESETS if not name.startswith('unsafe_')]
UNSAFE = [name for name in lc.PRESETS if name.startswith('unsafe_')]
FLAT, EVENING, NIGHT, PODCAST = SAFE
DOC = ROOT / 'docs/loudness-contour-engine.md'
DENSE_HZ = [20 * 1000 ** (step / 200) for step in range(200)]


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = lc.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def report(name, **changes):
    return lc.analyze({**lc.preset_values(name), **changes})


def config(name, **changes):
    return lc.dsp_config({**lc.preset_values(name), **changes})


def names(built):
    return built['pipeline'][-1]['names']


class Case(unittest.TestCase):
    def refused(self, code, call, *args):
        with self.assertRaises(lc.LoudnessContourError) as caught:
            call(*args)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message


class ContourTests(Case):
    def test_table_is_the_2003_table_of_the_other_engine(self):
        self.assertEqual(lc.ISO226_2003_TABLE, other.ISO226_2003_TABLE)

    def test_table_has_29_third_octaves(self):
        self.assertEqual((len(lc.CONTOUR_HZ), lc.CONTOUR_HZ[0], lc.CONTOUR_HZ[-1]), (29, 20.0, 12500.0))
        for low, high in zip(lc.CONTOUR_HZ, lc.CONTOUR_HZ[1:]):
            self.assertAlmostEqual(math.log2(high / low), 1 / 3, delta=0.03)

    def test_1khz_is_the_phon_at_20(self):
        self.assertAlmostEqual(lc.iso226_spl_db(1000, 20), 20, delta=0.1)

    def test_1khz_is_the_phon_at_40(self):
        self.assertAlmostEqual(lc.iso226_spl_db(1000, 40), 40, delta=0.1)

    def test_1khz_is_the_phon_at_60(self):
        self.assertAlmostEqual(lc.iso226_spl_db(1000, 60), 60, delta=0.1)

    def test_1khz_is_the_phon_at_80(self):
        self.assertAlmostEqual(lc.iso226_spl_db(1000, 80), 80, delta=0.1)

    def test_1khz_is_the_phon_at_90(self):
        self.assertAlmostEqual(lc.iso226_spl_db(1000, 90), 90, delta=0.1)

    def test_1khz_is_the_phon_at_every_whole_level(self):
        for phon in range(20, 91):
            self.assertAlmostEqual(lc.iso226_spl_db(1000, phon), phon, delta=0.02)

    def test_31_5_hz_recalculated(self):
        # The equation with the constants of the 31.5 Hz row written out.
        for phon in (20, 40, 60, 80, 90):
            a = 0.00447 * (10 ** (phon / 40) - 1.15) + (0.4 * 10 ** (3.65 - 9)) ** 0.48
            self.assertAlmostEqual(lc.iso226_spl_db(31.5, phon), math.log10(a) / 0.048 + 23 + 94, places=6)

    def test_63_hz_recalculated(self):
        for phon in (20, 40, 60, 80, 90):
            a = 0.00447 * (10 ** (phon / 40) - 1.15) + (0.4 * 10 ** (2.45 - 9)) ** 0.409
            self.assertAlmostEqual(lc.iso226_spl_db(63, phon), math.log10(a) / 0.0409 + 13 + 94, places=6)

    def test_published_40_phon_contour(self):
        for freq, level in ((20, 99.85), (31.5, 88.17), (63, 73.08), (125, 60.59), (4000, 36.65), (12500, 51.49)):
            self.assertAlmostEqual(lc.iso226_spl_db(freq, 40), level, delta=0.02)

    def test_bass_needs_far_more_level_than_the_phon(self):
        for phon in (20, 40, 60, 80):
            self.assertGreater(lc.iso226_spl_db(31.5, phon), phon + 25)
            self.assertGreater(lc.iso226_spl_db(63, phon), phon + 15)

    def test_bass_contours_are_closer_together(self):
        for freq in (20, 31.5, 63):
            self.assertLess(lc.iso226_spl_db(freq, 80) - lc.iso226_spl_db(freq, 40), 30)

    def test_ear_is_most_sensitive_near_3_to_4_khz(self):
        for phon in (20, 40, 60, 80):
            best = min(lc.CONTOUR_HZ, key=lambda freq: lc.iso226_spl_db(freq, phon))
            self.assertIn(best, (3150.0, 4000.0))

    def test_level_rises_with_the_phon(self):
        for freq in lc.CONTOUR_HZ:
            levels = [lc.iso226_spl_db(freq, phon) for phon in range(20, 91, 5)]
            self.assertEqual(levels, sorted(set(levels)))

    def test_interpolation_stays_between_the_neighbours(self):
        for low, high in zip(lc.CONTOUR_HZ, lc.CONTOUR_HZ[1:]):
            ends = sorted((lc.iso226_spl_db(low, 60), lc.iso226_spl_db(high, 60)))
            middle = lc.iso226_spl_db(math.sqrt(low * high), 60)
            self.assertAlmostEqual(middle, sum(ends) / 2, places=6)

    def test_phon_outside_20_to_90_is_refused(self):
        for phon in (19.99, 90.01, 0, -20, 120):
            self.refused('phon_out_of_range', lc.iso226_spl_db, 1000, phon)

    def test_frequency_outside_the_table_is_refused(self):
        for freq in (19.9, 12501, 0, -100):
            self.refused('invalid_input', lc.iso226_spl_db, freq, 60)

    def test_no_numbers_are_refused(self):
        for value in (True, None, '60', math.nan, math.inf, 10 ** 400, [60]):
            self.refused('invalid_input', lc.iso226_spl_db, 1000, value)
            self.refused('invalid_input', lc.iso226_spl_db, value, 60)


class CurveTests(Case):
    def test_differential_by_hand_at_63_hz(self):
        expected = (lc.iso226_spl_db(63, 62) - 62) - (lc.iso226_spl_db(63, 82) - 82)
        self.assertAlmostEqual(lc.differential_curve_db(82, 62)[lc.CONTOUR_HZ.index(63.0)], expected, places=9)

    def test_differential_is_zero_at_equal_levels(self):
        self.assertTrue(all(value == 0 for value in lc.differential_curve_db(82, 82)))

    def test_differential_at_1khz_is_zero(self):
        self.assertAlmostEqual(lc.differential_curve_db(82, 55)[lc.CONTOUR_HZ.index(1000.0)], 0, delta=0.02)

    def test_differential_is_positive_in_the_bass(self):
        for freq, value in zip(lc.CONTOUR_HZ, lc.differential_curve_db(82, 62)):
            if freq <= 500:
                self.assertGreater(value, 0)

    def test_peak_is_exactly_zero(self):
        for listening in range(20, 82):
            self.assertEqual(max(lc.normalized_curve_db(82, listening)), 0.0)

    def test_never_positive(self):
        for reference in range(25, 91, 5):
            for listening in range(20, reference, 5):
                self.assertTrue(all(value <= 0 for value in lc.normalized_curve_db(reference, listening)))

    def test_peak_is_at_20_hz(self):
        curve = lc.normalized_curve_db(82, 65)
        self.assertEqual(curve.index(0.0), 0)

    def test_presence_is_cut_the_most(self):
        curve = lc.normalized_curve_db(82, 65)
        self.assertIn(lc.CONTOUR_HZ[curve.index(min(curve))], (3150.0, 4000.0, 5000.0))

    def test_shape_is_the_differential(self):
        delta, curve = lc.differential_curve_db(82, 65), lc.normalized_curve_db(82, 65)
        for one, two in zip(delta, curve):
            self.assertAlmostEqual(one - two, max(delta), places=9)

    def test_depth_grows_as_listening_gets_quieter(self):
        depths = [-min(lc.normalized_curve_db(82, listening)) for listening in range(82, 19, -1)]
        self.assertEqual(depths, sorted(set(depths)))

    def test_depth_grows_with_the_reference(self):
        depths = [-min(lc.normalized_curve_db(reference, 60)) for reference in range(60, 91)]
        self.assertEqual(depths, sorted(set(depths)))

    def test_flat_at_the_reference(self):
        self.assertEqual(set(lc.normalized_curve_db(82, 82)), {0.0})

    def test_flat_above_the_reference(self):
        self.assertEqual(set(lc.normalized_curve_db(70, 85)), {0.0})

    def test_scaling_reaches_the_limit_and_keeps_the_shape(self):
        whole, scaled = lc.normalized_curve_db(82, 55), lc.normalized_curve_db(82, 55, 6)
        self.assertAlmostEqual(min(scaled), -6, places=9)
        for one, two in zip(whole, scaled):
            self.assertAlmostEqual(two, one * 6 / -min(whole), places=9)

    def test_scaled_curve_still_peaks_at_zero(self):
        for limit in (0.5, 3, 10):
            self.assertEqual(max(lc.normalized_curve_db(82, 40, limit)), 0.0)

    def test_a_loose_limit_changes_nothing(self):
        self.assertEqual(lc.normalized_curve_db(82, 65), lc.normalized_curve_db(82, 65, 24))

    def test_a_negative_limit_is_refused(self):
        self.refused('invalid_input', lc.normalized_curve_db, 82, 65, -6)


class FilterTests(Case):
    def test_biquads_match_the_linter_response(self):
        built = config(EVENING)
        points = [20, 63, 200, 1000, 4000, 12500]
        found = analyze_chain_response(built, frequencies_hz=points)['channels'][0]['magnitude_db']
        for freq, level in zip(points, found):
            self.assertAlmostEqual(level, lc.fitted_level_db(report(EVENING)['fit'], freq), delta=0.001)

    def test_shelf_reaches_its_gain_and_half_at_the_corner(self):
        self.assertAlmostEqual(lc.biquad_db('Highshelf', 23999, 200, -8, 0.5), -8, places=3)
        self.assertAlmostEqual(lc.biquad_db('Highshelf', 200, 200, -8, 0.5), -4, places=6)

    def test_peaking_has_its_gain_at_the_centre(self):
        self.assertAlmostEqual(lc.biquad_db('Peaking', 2500, 2500, -3, 0.5), -3, places=6)

    def test_shelf_overshoots_above_the_q_limit_only(self):
        def peak(q):
            return max(lc.biquad_db('Highshelf', freq, 200, -10, q) for freq in DENSE_HZ)
        self.assertLessEqual(peak(lc.BUTTERWORTH_Q), 1e-9)
        self.assertGreater(peak(1.2), 0.3)

    def test_no_boost_at_any_frequency(self):
        for name in (EVENING, NIGHT, PODCAST):
            fit = report(name)['fit']
            self.assertLessEqual(max(lc.fitted_level_db(fit, freq) for freq in DENSE_HZ), 0)

    def test_no_boost_at_the_extremes(self):
        for q in (0.3, lc.BUTTERWORTH_Q):
            fit = lc.analyze({'reference_spl_db': 90, 'listening_spl_db': 20, 'max_compensation_cut_db': 24,
                              'shelf_q': q})['fit']
            self.assertLessEqual(max(lc.fitted_level_db(fit, freq) for freq in DENSE_HZ), 0)

    def test_fitted_cut_respects_the_limit(self):
        for name in (EVENING, NIGHT, PODCAST):
            result = report(name)
            deepest = min(lc.fitted_level_db(result['fit'], freq) for freq in DENSE_HZ)
            self.assertGreaterEqual(deepest, -result['applied_cut_db'] - 0.05)

    def test_fit_is_close(self):
        for name in (EVENING, NIGHT, PODCAST):
            fit = report(name)['fit']
            self.assertLess(fit['rms_error_db'], 0.7)
            self.assertLess(fit['max_error_db'], 2)

    def test_fit_error_is_that_of_the_emitted_filters(self):
        result = report(NIGHT)
        errors = [lc.fitted_level_db(result['fit'], item['freq_hz']) - item['gain_db']
                  for item in result['target_curve']]
        self.assertAlmostEqual(max(map(abs, errors)), result['fit']['max_error_db'], places=4)
        self.assertAlmostEqual(math.sqrt(sum(e * e for e in errors) / 29), result['fit']['rms_error_db'], places=4)

    def test_fit_is_deterministic(self):
        curve = lc.normalized_curve_db(82, 60)
        self.assertEqual(lc.fit_filters(curve, 0.5), lc.fit_filters(curve, 0.5))

    def test_flat_curve_has_no_fit(self):
        self.assertIsNone(lc.fit_filters((0.0,) * 29, 0.5))


class ConfigTests(Case):
    def lint(self, built, **options):
        found = lint_dsp_config(built, **options)
        self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_flat_preset_passes_the_linter(self):
        self.lint(config(FLAT))

    def test_evening_preset_passes_the_linter(self):
        self.lint(config(EVENING))

    def test_night_preset_passes_the_linter_as_ported(self):
        self.lint(config(NIGHT), ported_sub_channels=[0, 1], port_tuning_hz=28)

    def test_podcast_preset_passes_the_linter(self):
        self.lint(config(PODCAST))

    def test_a_grid_of_levels_passes_the_linter(self):
        for reference in (30, 60, 90):
            for listening in (20, 29.99, 50, 90):
                self.lint(lc.dsp_config({'reference_spl_db': reference, 'listening_spl_db': listening}))

    def test_limiter_is_last(self):
        for name in SAFE:
            built = config(name)
            self.assertEqual(built['pipeline'][-1]['type'], 'Filter')
            self.assertEqual(built['filters'][names(built)[-1]]['type'], 'Limiter')

    def test_one_limiter_only(self):
        for name in SAFE:
            kinds = [item['type'] for item in config(name)['filters'].values()]
            self.assertEqual(kinds.count('Limiter'), 1)

    def test_limiter_level_is_used(self):
        self.assertEqual(config(EVENING, limiter_dbfs=-6)['filters']['limiter']['parameters']['clip_limit'], -6.0)

    def test_all_filters_are_in_the_pipeline_on_both_channels(self):
        for name in SAFE:
            built = config(name)
            self.assertEqual(names(built), list(built['filters']))
            self.assertEqual(built['pipeline'][-1]['channels'], [0, 1])

    def test_gains_are_cuts(self):
        for name in SAFE:
            for item in config(name)['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_shelf_q_is_within_the_limit(self):
        for name in (EVENING, NIGHT, PODCAST):
            shelf = config(name)['filters']['loudness_shelf']['parameters']
            self.assertEqual(shelf['type'], 'Highshelf')
            self.assertLessEqual(shelf['q'], 0.7071)

    def test_flat_preset_has_only_the_limiter(self):
        self.assertEqual(names(config(FLAT)), ['limiter'])

    def test_only_the_ported_preset_has_a_highpass(self):
        self.assertEqual([name for name in SAFE if 'subsonic_highpass' in config(name)['filters']], [NIGHT])

    def test_night_highpass_is_21_hz(self):
        self.assertEqual(config(NIGHT)['filters']['subsonic_highpass']['parameters'],
                         {'type': 'Highpass', 'freq': 21.0, 'q': 0.7071})

    def test_volume_limit_is_zero(self):
        self.assertEqual(config(EVENING)['devices']['volume_limit'], 0.0)

    def test_yaml_has_every_filter(self):
        for name in SAFE:
            built = config(name)
            text = lc.render_yaml(built)
            for item in built['filters']:
                self.assertIn(f'\n  {item}:\n', text)
            self.assertIn(f"names: [{', '.join(names(built))}]", text)

    def test_yaml_has_the_exact_numbers(self):
        text = lc.render_yaml(config(NIGHT))
        for item in config(NIGHT)['filters'].values():
            for key, value in item['parameters'].items():
                if key != 'type':
                    self.assertIn(value, [float(found) for found in re.findall(rf'\b{key}: (\S+)', text)])


class ReportTests(Case):
    def test_safe_presets_pass(self):
        for name in SAFE:
            result = report(name)
            self.assertEqual((result['verdict'], result['refused']), ('pass', False))

    def test_nothing_is_applied(self):
        self.assertEqual({report(name)[key] for name in SAFE for key in ('applied', 'live_sound_changed')}, {False})

    def test_flat_preset(self):
        result = report(FLAT)
        self.assertEqual((result['mode'], result['headroom_preserved_db'], result['fit']), ('flat_bypass', 0.0, None))

    def test_evening_preset(self):
        result = report(EVENING)
        self.assertEqual((result['mode'], result['cut_scale']), ('cut_only', 1.0))
        self.assertAlmostEqual(result['applied_cut_db'], 9.57, delta=0.01)

    def test_night_preset(self):
        result = report(NIGHT)
        self.assertAlmostEqual(result['applied_cut_db'], 15.21, delta=0.01)
        self.assertEqual((result['max_play_minutes'], result['subsonic_hpf_hz']), (120.0, 21.0))

    def test_podcast_preset_is_scaled_to_a_mild_cut(self):
        result = report(PODCAST)
        self.assertAlmostEqual(result['applied_cut_db'], 5, places=5)
        self.assertLess(result['cut_scale'], 1)

    def test_podcast_speech_band_is_even(self):
        speech = [item['gain_db'] for item in report(PODCAST)['target_curve'] if 300 <= item['freq_hz'] <= 4000]
        self.assertLess(max(speech) - min(speech), 2)

    def test_headroom_is_the_range_of_the_differential(self):
        delta = lc.differential_curve_db(82, 65)
        self.assertAlmostEqual(report(EVENING)['headroom_preserved_db'], max(delta) - min(delta), places=5)

    def test_headroom_counts_only_the_applied_cut(self):
        self.assertAlmostEqual(report(EVENING, max_compensation_cut_db=4)['headroom_preserved_db'], 4, places=5)

    def test_listening_above_the_reference_is_a_flat_bypass(self):
        self.assertEqual(report(EVENING, listening_spl_db=85)['mode'], 'flat_bypass')

    def test_required_compensation_above_the_reference_is_refused(self):
        self.refused('listening_above_reference', lc.analyze, {'listening_spl_db': 85, 'require_compensation': True})

    def test_required_compensation_at_or_below_the_reference_passes(self):
        for level in (65, 82):
            self.assertEqual(report(EVENING, listening_spl_db=level, require_compensation=True)['verdict'], 'pass')

    def test_input_is_not_changed(self):
        values = {'listening_spl_db': 60}
        lc.analyze(values)
        self.assertEqual(values, {'listening_spl_db': 60})


class RefusalTests(Case):
    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(lc.LoudnessContourError, ValueError))

    def test_unsafe_boost_preset(self):
        self.refused('unsafe_override', report, 'unsafe_positive_bass_loudness_boost')

    def test_unsafe_shelf_q_preset(self):
        self.refused('unsafe_shelf_q', report, 'unsafe_shelf_q_overshoot')

    def test_unsafe_play_cap_preset(self):
        self.refused('unsafe_play_time', report, 'unsafe_play_cap_over_240min')

    def test_every_unsafe_flag(self):
        for name in lc.UNSAFE_FLAGS:
            self.refused('unsafe_override', lc.analyze, {name: True})

    def test_flags_must_be_booleans(self):
        for name in (*lc.UNSAFE_FLAGS, 'require_compensation'):
            for value in (1, 0, 'no', None):
                self.refused('invalid_input', lc.analyze, {name: value})

    def test_shelf_q_just_above_the_limit(self):
        self.refused('unsafe_shelf_q', lc.analyze, {'shelf_q': 0.7072})

    def test_limiter_outside_its_range(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refused('unsafe_limiter', lc.analyze, {'limiter_dbfs': value})

    def test_limiter_at_its_bounds(self):
        for value in (-12, -0.1):
            self.assertEqual(lc.analyze({'limiter_dbfs': value})['limiter_dbfs'], value)

    def test_play_time_outside_its_range(self):
        for value in (0, 0.99, 240.01, 1000, -5):
            self.refused('unsafe_play_time', lc.analyze, {'max_play_minutes': value})

    def test_play_time_at_its_bounds(self):
        for value in (1, 240):
            self.assertEqual(lc.analyze({'max_play_minutes': value})['max_play_minutes'], value)

    def test_levels_outside_20_to_90_phon(self):
        for name in ('reference_spl_db', 'listening_spl_db'):
            for value in (19.9, 90.1):
                self.refused('phon_out_of_range', lc.analyze, {name: value})

    def test_subsonic_floor(self):
        self.assertEqual([lc.subsonic_floor_hz(fb) for fb in (15, 24, 28, 40)], [18.0, 18.0, 21.0, 30.0])

    def test_subsonic_below_the_floor(self):
        self.refused('unsafe_subsonic_hpf', lc.analyze, {'fb_hz': 28, 'subsonic_hpf_hz': 20.9})

    def test_subsonic_below_18_hz(self):
        self.refused('unsafe_subsonic_hpf', lc.analyze, {'fb_hz': 16, 'subsonic_hpf_hz': 17.9})

    def test_subsonic_defaults_to_the_floor(self):
        self.assertEqual(lc.analyze({'fb_hz': 40})['subsonic_hpf_hz'], 30.0)

    def test_subsonic_needs_a_tuning(self):
        self.refused('invalid_input', lc.analyze, {'subsonic_hpf_hz': 25})

    def test_every_number_refuses_what_is_none(self):
        for name in lc.LIMITS:
            for value in (True, False, '5', math.nan, math.inf, -math.inf, [1], 10 ** 400):
                self.refused('invalid_input', lc.analyze, {name: value})

    def test_required_numbers_refuse_none(self):
        for name in lc.LIMITS:
            if name not in lc.OPTIONAL:
                self.refused('invalid_input', lc.analyze, {name: None})

    def test_unknown_input_and_wrong_container(self):
        self.refused('invalid_input', lc.analyze, {'bass_boost_db': 6})
        self.refused('invalid_input', lc.analyze, [('shelf_q', 0.5)])

    def test_unknown_preset(self):
        for name in ('nope', None, 3, ['x']):
            self.refused('unknown_preset', lc.preset_values, name)


class CommandLineTests(Case):
    def assert_refused(self, *args):
        status, out, err = run(*args)
        self.assertEqual(status, 2, args)
        self.assertEqual(out, '')
        self.assertTrue(err.startswith('refused: '), err)
        return err

    def test_default_is_the_default_preset(self):
        self.assertEqual(run(), run('--preset', lc.DEFAULT_PRESET))
        self.assertEqual(run()[0], 0)

    def test_module_runs_as_a_process(self):
        done = cli('--preset', EVENING)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('cut_only', done.stdout)

    def test_process_exits_with_2_on_a_refusal(self):
        for flag in ('--allow-positive-boost', '--allow-exceed-play-cap', '--bypass-limiter'):
            done = cli(flag)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertIn('refused: ', done.stderr)

    def test_safe_presets_exit_with_0(self):
        for name in SAFE:
            self.assertEqual(run('--preset', name)[0], 0)

    def test_unsafe_boost_preset(self):
        self.assertIn('cut-only', self.assert_refused('--preset', 'unsafe_positive_bass_loudness_boost'))

    def test_unsafe_shelf_q_preset(self):
        self.assertIn('shelf_q', self.assert_refused('--preset', 'unsafe_shelf_q_overshoot'))

    def test_unsafe_play_cap_preset(self):
        self.assertIn('max_play_minutes', self.assert_refused('--preset', 'unsafe_play_cap_over_240min'))

    def test_unsafe_flags_are_refused_with_every_action(self):
        for flag in ('--allow-positive-boost', '--allow-exceed-play-cap', '--bypass-limiter'):
            for action in ((), ('--all-presets',), ('--list-presets',), ('--emit-yaml',), ('--preset', FLAT)):
                self.assert_refused(flag, *action)

    def test_unknown_preset(self):
        self.assert_refused('--preset', 'nope')
        self.assert_refused('--preset', '')

    def test_unsafe_numbers(self):
        for args in (('--limiter-dbfs', '0'), ('--max-play-minutes', '241'), ('--shelf-q', '0.8'),
                     ('--listening-spl-db', '10'), ('--reference-spl-db', '95'), ('--listening-spl-db', 'nan'),
                     ('--fb-hz', '40', '--subsonic-hpf-hz', '25'), ('--max-compensation-cut-db', '-3')):
            self.assert_refused(*args)

    def test_text_as_a_number(self):
        self.assertEqual(run('--listening-spl-db', 'loud')[0], 2)

    def test_require_compensation(self):
        self.assert_refused('--listening-spl-db', '85', '--require-compensation')
        self.assertEqual(run('--listening-spl-db', '85')[0], 0)

    def test_overrides_are_used(self):
        status, out, _ = run('--reference-spl-db', '80', '--listening-spl-db', '60', '--limiter-dbfs', '-3', '--json')
        inputs = json.loads(out)['inputs']
        self.assertEqual((status, inputs['reference_spl_db'], inputs['listening_spl_db'], inputs['limiter_dbfs']),
                         (0, 80.0, 60.0, -3.0))

    def test_a_new_tuning_drops_the_highpass_of_the_preset(self):
        result = json.loads(run('--preset', NIGHT, '--fb-hz', '40', '--json')[1])
        self.assertEqual(result['subsonic_hpf_hz'], 30.0)

    def test_json_is_the_report(self):
        for name in SAFE:
            status, out, err = run('--preset', name, '--json')
            result = json.loads(out)
            self.assertEqual((status, err, result.pop('preset'), result.pop('overrides')), (0, '', name, {}))
            self.assertEqual(result, report(name))

    def test_json_refusal(self):
        status, out, err = run('--bypass-limiter', '--json')
        result = json.loads(out)
        self.assertEqual((status, result['verdict'], result['error']['code']), (2, 'refused', 'unsafe_override'))
        self.assertTrue(err.startswith('refused: '))

    def test_yaml_is_the_configuration(self):
        for name in SAFE:
            self.assertEqual(run('--preset', name, '--emit-yaml'), (0, lc.render_yaml(config(name)), ''))

    def test_yaml_and_json_exclude_each_other(self):
        self.assertEqual(run('--json', '--emit-yaml')[0], 2)

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(lc.PRESETS)))
        self.assertEqual(list(json.loads(run('--list-presets', '--json')[1])), list(lc.PRESETS))

    def test_all_presets(self):
        status, out, _ = run('--all-presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[:2] for line in out.splitlines()],
                         [['pass', name] for name in SAFE] + [['refused', name] for name in UNSAFE])

    def test_all_presets_as_json(self):
        results = json.loads(run('--all-presets', '--json')[1])
        self.assertEqual([name for name, item in results.items() if item['refused']], UNSAFE)

    def test_all_presets_takes_no_changes(self):
        self.assert_refused('--all-presets', '--listening-spl-db', '60')
        self.assert_refused('--all-presets', '--emit-yaml')


class RepositoryTests(Case):
    def test_preset_names(self):
        self.assertEqual(SAFE, ['reference_82db_flat_bypass', 'evening_workbench_65db_cut_only',
                                'late_night_quiet_55db_deep_contour', 'background_podcast_68db_mild_warmth'])
        self.assertEqual(UNSAFE, ['unsafe_positive_bass_loudness_boost', 'unsafe_shelf_q_overshoot',
                                  'unsafe_play_cap_over_240min'])

    def test_registered_in_the_synthetic_runner(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text())
        tests = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertIn('loudness_contour_engine.py', tests)

    def test_imports_are_standard_library_or_this_package(self):
        tree = ast.parse((ROOT / 'garage_audio/loudness_contour_engine.py').read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    self.assertIn(item.name.split('.')[0], sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 1)

    def test_documented_output_is_real(self):
        examples = re.findall(r'```console\n\$ python3 -m (\S+) ?([^\n]*)\n(.*?)```', DOC.read_text(), re.S)
        self.assertGreaterEqual(len(examples), 5)
        for module, args, expected in examples:
            self.assertEqual(module, MODULE)
            _, out, err = run(*shlex.split(args))
            self.assertEqual(out + err, expected, args)

    def test_document_has_the_diagram_and_the_equation(self):
        text = DOC.read_text()
        self.assertIn('```mermaid', text)
        self.assertIn('4.47e-3 * (10^(0.025 * L_N) - 1.15)', text)


if __name__ == '__main__':
    unittest.main()
