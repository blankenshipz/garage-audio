"""Tests of the stereo-to-mono downmix and summing headroom engine. Synthetic: no sound, no device, no network."""
import ast
import cmath
import contextlib
import dataclasses
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import stereo_mono_downmix_engine as mix
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

MODULE = 'garage_audio.stereo_mono_downmix_engine'
DOC = ROOT / 'docs' / 'stereo-mono-downmix-engine.md'
SAFE = {'classic_rock_hard_panned_full_mono': 'full_mono',
        'modern_widened_highs_mono_bass_tops': 'mono_bass_stereo_tops',
        'out_of_phase_widener_preserve_stereo': 'preserve_stereo',
        'haas_delayed_guitar_comb_warn': 'mono_bass_stereo_tops'}
UNSAFE = ('unsafe_unscaled_0db_mono_sum', 'unsafe_corr_out_of_range')
NUMBERS = ('bass_corr', 'mid_corr', 'high_corr', 'pan_imbalance_db', 'haas_skew_ms', 'mono_bass_crossover_hz',
           'limiter_db', 'mixer_gain_db')


def flags(**more):
    return mix.analyze(more)['flags']


def recommended(bass, mid, high, **more):
    return mix.analyze({'bass_corr': bass, 'mid_corr': mid, 'high_corr': high, **more})['recommended_mode']


def config_of(**more):
    return parse_emitted_yaml(mix.emit_camilladsp_yaml(more))


def cli(*args):
    done = subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = mix.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def strict_json(text):
    def refuse(name):
        raise AssertionError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


class CancellationTests(unittest.TestCase):
    def test_identical_channels_lose_nothing(self):
        self.assertEqual(mix.cancellation_loss_db(1), 0)

    def test_uncorrelated_channels_lose_3_db(self):
        self.assertAlmostEqual(mix.cancellation_loss_db(0), -3.0103, places=4)

    def test_minus_half_loses_6_db(self):
        self.assertAlmostEqual(mix.cancellation_loss_db(-0.5), -6.0206, places=4)

    def test_opposite_channels_reach_the_floor(self):
        self.assertEqual(mix.cancellation_loss_db(-1), -60)

    def test_nearly_opposite_channels_do_not_pass_the_floor(self):
        self.assertEqual(mix.cancellation_loss_db(-1 + 1e-12), -60)
        self.assertAlmostEqual(mix.cancellation_loss_db(-0.9999), 10 * math.log10(0.00005), places=6)

    def test_loss_rises_with_the_correlation(self):
        losses = [mix.cancellation_loss_db(step / 100) for step in range(-100, 101)]
        self.assertEqual(losses, sorted(losses))

    def test_amplitude_factors(self):
        for corr, wanted in ((1, 1), (0, math.sqrt(0.5)), (-0.5, 0.5), (-1, 0)):
            self.assertAlmostEqual(mix.mono_sum_amplitude_factor(corr), wanted, places=12)

    def test_amplitude_and_loss_agree(self):
        for corr in (-0.9, -0.3, 0.2, 0.7):
            self.assertAlmostEqual(20 * math.log10(mix.mono_sum_amplitude_factor(corr)),
                                   mix.cancellation_loss_db(corr), places=10)

    def test_factor_is_that_of_real_signals(self):
        count = 1000
        for corr in (-0.8, -0.25, 0.0, 0.6):
            shift = math.acos(corr)         # two sines with this phase have this correlation
            left = [math.sin(2 * math.pi * 7 * n / count) for n in range(count)]
            right = [math.sin(2 * math.pi * 7 * n / count + shift) for n in range(count)]
            power = sum(((a + b) / 2) ** 2 for a, b in zip(left, right)) / sum(a * a for a in left)
            self.assertAlmostEqual(math.sqrt(power), mix.mono_sum_amplitude_factor(corr), places=9)

    def test_report_has_every_band(self):
        bands = mix.analyze({'bass_corr': 1, 'mid_corr': 0, 'high_corr': -0.5})['bands']
        self.assertEqual([bands[name]['cancellation_loss_db'] for name in ('bass', 'mid', 'high')],
                         [0, -3.0103, -6.0206])
        self.assertEqual([bands[name]['amplitude_factor'] for name in ('bass', 'mid', 'high')], [1, 0.7071, 0.5])

    def test_report_marks_the_floor_and_stays_json(self):
        report = mix.analyze({'high_corr': -1})
        self.assertEqual(report['bands']['high'], {'correlation': -1, 'amplitude_factor': 0,
                                                   'cancellation_loss_db': -60, 'at_loss_floor': True})
        self.assertIs(report['bands']['bass']['at_loss_floor'], False)
        json.dumps(report, allow_nan=False)

    def test_functions_check_their_input(self):
        for function in (mix.cancellation_loss_db, mix.mono_sum_amplitude_factor):
            for value in (1.01, -1.01, math.nan, 'x', None, True):
                with self.assertRaises(mix.DownmixError):
                    function(value)


class CombTests(unittest.TestCase):
    def test_known_nulls(self):
        for skew, wanted in ((0.2, 2500), (1, 500), (12, 41.6667), (50, 10)):
            self.assertAlmostEqual(mix.comb_first_null_hz(skew), wanted, places=4)

    def test_no_skew_has_no_null(self):
        self.assertIsNone(mix.comb_first_null_hz(0))
        self.assertIsNone(mix.analyze()['comb']['first_null_hz'])

    def test_the_sum_really_cancels_there(self):
        for skew in (0.3, 5, 20):
            turn = cmath.exp(-2j * math.pi * mix.comb_first_null_hz(skew) * skew / 1000)
            self.assertAlmostEqual(abs(1 + turn), 0, places=9)

    def test_report(self):
        self.assertEqual(mix.analyze({'haas_skew_ms': 5})['comb'], {'skew_ms': 5, 'first_null_hz': 100})

    def test_a_tiny_skew_stays_json(self):
        json.dumps(mix.analyze({'haas_skew_ms': 5e-324}), allow_nan=False)

    def test_out_of_range(self):
        for skew in (-0.1, 50.1, math.inf):
            with self.assertRaises(mix.DownmixError):
                mix.comb_first_null_hz(skew)


class HeadroomTests(unittest.TestCase):
    def test_equal_voltage_peaks_at_0_dbfs(self):
        head = mix.analyze()['headroom']
        self.assertEqual(head['requested_summing_gain_db'], -6.0206)
        self.assertEqual((head['requested_coherent_peak_dbfs'], head['safety_trim_db']), (0, 0))

    def test_equal_power_peaks_at_plus_3(self):
        head = mix.analyze({'summing_law': 'equal_power_minus3db'})['headroom']
        self.assertEqual(head['requested_summing_gain_db'], -3.0103)
        self.assertEqual(head['requested_coherent_peak_dbfs'], 3.0103)

    def test_equal_power_is_trimmed_to_a_safe_sum(self):
        head = mix.analyze({'summing_law': 'equal_power_minus3db'})['headroom']
        self.assertEqual(head['safety_trim_db'], -3.0103)
        self.assertEqual(head['effective_summing_gain_db'], -6.0206)
        self.assertLessEqual(head['effective_coherent_peak_dbfs'], 0)

    def test_unscaled_sum_would_peak_at_plus_6(self):
        self.assertAlmostEqual(mix.coherent_peak_db(0), 6.0206, places=4)

    def test_emitted_gain_never_adds_up_to_more_than_1(self):
        self.assertLessEqual(2 * 10 ** (mix.SAFE_SUM_GAIN_DB / 20), 1)
        self.assertGreater(2 * 10 ** (-6.02 / 20), 1)       # why it is not -6.02

    def test_the_law_does_not_change_the_configuration(self):
        for mode in mix.MODES:
            self.assertEqual(config_of(downmix_mode=mode),
                             config_of(downmix_mode=mode, summing_law='equal_power_minus3db'))

    def test_mixer_gain_lowers_the_peak(self):
        head = mix.analyze({'mixer_gain_db': -4})['headroom']
        self.assertEqual(head['effective_summing_gain_db'], -10.0206)
        self.assertEqual((head['effective_coherent_peak_dbfs'], head['emitted_peak_gain_db']), (-4, -4))

    def test_peak_of_every_mode(self):
        for mode, wanted in (('full_mono', 0), ('mono_bass_stereo_tops', 0), ('narrow_width_50pct', -3.5218),
                             ('preserve_stereo', 0)):
            self.assertAlmostEqual(mix.analyze({'downmix_mode': mode})['headroom']['emitted_peak_gain_db'], wanted,
                                   places=3)


class RecommendationTests(unittest.TestCase):
    def test_anti_phase_in_any_band_keeps_stereo(self):
        for bands in ((-0.3, 0.9, 0.9), (0.9, -0.3, 0.9), (0.9, 0.9, -0.3)):
            self.assertEqual(recommended(*bands), 'preserve_stereo')

    def test_anti_phase_comes_before_skew_and_panning(self):
        self.assertEqual(recommended(0.9, 0.5, -0.26, haas_skew_ms=5, pan_imbalance_db=12), 'preserve_stereo')

    def test_exactly_minus_a_quarter_is_not_severe(self):
        self.assertEqual(recommended(0.9, 0.9, -0.25), 'mono_bass_stereo_tops')

    def test_skew_with_correlated_bass(self):
        self.assertEqual(recommended(0.9, 0.9, 0.9, haas_skew_ms=0.2), 'mono_bass_stereo_tops')

    def test_skew_comes_before_panning(self):
        self.assertEqual(recommended(0.9, 0.5, 0.5, haas_skew_ms=5, pan_imbalance_db=12), 'mono_bass_stereo_tops')

    def test_skew_without_correlated_bass(self):
        self.assertEqual(recommended(0.49, 0.9, 0.9, haas_skew_ms=5), 'preserve_stereo')

    def test_skew_below_the_threshold_does_not_count(self):
        self.assertEqual(recommended(0.9, 0.9, 0.9, haas_skew_ms=0.19), 'full_mono')

    def test_wide_highs(self):
        self.assertEqual(recommended(0.5, 0.5, 0.29), 'mono_bass_stereo_tops')
        self.assertEqual(recommended(0.5, 0.5, 0.3), 'full_mono')

    def test_wide_highs_without_correlated_bass(self):
        self.assertEqual(recommended(0.2, 0.2, 0.1), 'preserve_stereo')

    def test_hard_panned(self):
        self.assertEqual(recommended(0.8, 0.1, 0.0, pan_imbalance_db=6), 'full_mono')
        self.assertEqual(recommended(0.8, 0.1, 0.0, pan_imbalance_db=5.9), 'mono_bass_stereo_tops')

    def test_correlated(self):
        self.assertEqual(recommended(1, 1, 1), 'full_mono')

    def test_the_request_does_not_change_the_recommendation(self):
        for mode in mix.MODES:
            self.assertEqual(recommended(0.9, 0.5, 0.1, downmix_mode=mode), 'mono_bass_stereo_tops')

    def test_another_mode_than_requested_gives_a_warning(self):
        report = mix.analyze({'high_corr': 0.1})
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('mono_bass_stereo_tops is recommended', report['warnings'][-1])
        self.assertEqual(report['settings']['downmix_mode'], 'full_mono')


class FlagTests(unittest.TestCase):
    def test_severe_cancellation(self):
        for band in ('bass_corr', 'mid_corr', 'high_corr'):
            self.assertIn('PHASE_CANCELLATION_SEVERE', flags(**{band: -0.26}))
            self.assertNotIn('PHASE_CANCELLATION_SEVERE', flags(**{band: -0.25}))

    def test_comb_in_every_mode(self):
        for mode in mix.MODES:
            self.assertIn('HAAS_COMB_FILTER_RISK', flags(haas_skew_ms=0.2, downmix_mode=mode))
            self.assertNotIn('HAAS_COMB_FILTER_RISK', flags(haas_skew_ms=0.19, downmix_mode=mode))

    def test_equal_power_clip(self):
        law = {'summing_law': 'equal_power_minus3db', 'mid_corr': 0, 'high_corr': 0}
        self.assertIn('EQUAL_POWER_SUM_CLIP_RISK', flags(bass_corr=0.51, **law))
        self.assertNotIn('EQUAL_POWER_SUM_CLIP_RISK', flags(bass_corr=0.5, **law))

    def test_equal_voltage_never_has_a_clip_risk(self):
        self.assertNotIn('EQUAL_POWER_SUM_CLIP_RISK', flags(bass_corr=1, mid_corr=1, high_corr=1))

    def test_hard_pan(self):
        self.assertIn('HARD_PAN_MONO_BENEFIT', flags(pan_imbalance_db=6))
        self.assertNotIn('HARD_PAN_MONO_BENEFIT', flags(pan_imbalance_db=5.99))
        self.assertNotIn('HARD_PAN_MONO_BENEFIT', flags(pan_imbalance_db=12, mid_corr=-0.3))

    def test_no_clip_is_verified_for_every_configuration(self):
        for mode in mix.MODES:
            for law in mix.SUMMING_LAWS:
                self.assertIn('NO_CLIP_MINUS6DB_VERIFIED', flags(downmix_mode=mode, summing_law=law))

    def test_no_clip_follows_the_check(self):
        self.assertNotIn('NO_CLIP_MINUS6DB_VERIFIED', mix.diagnostic_flags(mix.Request(), False))

    def test_clean(self):
        self.assertEqual(flags(), ['NO_CLIP_MINUS6DB_VERIFIED', 'DOWNMIX_CLEAN_SAFE'])

    def test_any_risk_is_not_clean(self):
        for more in ({'mid_corr': -0.5}, {'haas_skew_ms': 1}, {'summing_law': 'equal_power_minus3db'}):
            self.assertNotIn('DOWNMIX_CLEAN_SAFE', flags(**more))

    def test_all_risks_at_once(self):
        self.assertEqual(flags(high_corr=-0.5, haas_skew_ms=1, summing_law='equal_power_minus3db', pan_imbalance_db=9),
                         ['PHASE_CANCELLATION_SEVERE', 'HAAS_COMB_FILTER_RISK', 'EQUAL_POWER_SUM_CLIP_RISK',
                          'NO_CLIP_MINUS6DB_VERIFIED'])


class RefusalTests(unittest.TestCase):
    def unsafe(self, **more):
        with self.assertRaises(mix.UnsafeRequestError) as caught:
            mix.analyze(more)
        self.assertEqual(caught.exception.code, 'unsafe_request')
        self.assertIn(next(iter(more)), caught.exception.message)

    def test_unscaled_sum(self):
        self.unsafe(allow_unscaled_0db_mono_sum=True)

    def test_correlation(self):
        for band in ('bass_corr', 'mid_corr', 'high_corr'):
            for value in (-1.0001, 1.0001):
                self.unsafe(**{band: value})

    def test_pan_imbalance(self):
        for value in (-0.1, 40.1):
            self.unsafe(pan_imbalance_db=value)

    def test_skew(self):
        for value in (-0.1, 50.1):
            self.unsafe(haas_skew_ms=value)

    def test_crossover(self):
        for value in (39.9, 300.1):
            self.unsafe(mono_bass_crossover_hz=value)

    def test_mixer_gain(self):
        for value in (0.01, 6, -60.1):
            self.unsafe(mixer_gain_db=value)

    def test_limiter(self):
        for value in (-12.1, -0.09, 0, 3):
            self.unsafe(limiter_db=value)

    def test_unknown_mode_and_law(self):
        for field in ('downmix_mode', 'summing_law'):
            for value in ('nope', '', None, 1, ['full_mono']):
                with self.assertRaises(mix.DownmixError):
                    mix.analyze({field: value})

    def test_not_a_finite_number(self):
        for field in NUMBERS:
            for value in (math.nan, math.inf, -math.inf, '1', None, True, [], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:9]), self.assertRaises(mix.DownmixError):
                    mix.analyze({field: value})

    def test_both_ends_of_every_range_are_allowed(self):
        for field, ends in (('bass_corr', (-1, 1)), ('pan_imbalance_db', (0, 24, 40)), ('haas_skew_ms', (0, 50)),
                            ('mono_bass_crossover_hz', (40, 300)), ('mixer_gain_db', (-60, 0)),
                            ('limiter_db', (-12, -0.1))):
            for value in ends:
                self.assertTrue(mix.analyze({field: value})['ok'])

    def test_wrong_types(self):
        for value in ({'nope': 1}, [], 3, {'allow_unscaled_0db_mono_sum': 1}, {'name': 'a\nb: c'}, {'name': ''}):
            with self.assertRaises(mix.DownmixError):
                mix.analyze(value)

    def test_a_request_object_is_checked_too(self):
        with self.assertRaises(mix.UnsafeRequestError):
            mix.build_camilladsp_config(dataclasses.replace(mix.Request(), limiter_db=0.0))


class ConfigurationTests(unittest.TestCase):
    def lint_is_clean(self, text):
        for options in ({}, {'speaker_mode': 'stereo'}):
            found = lint_dsp_config(parse_emitted_yaml(text), **options)
            self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def response(self, freqs, active, **more):
        """Levels of both outputs with these gains of left and right at the input."""
        config = config_of(**more)
        first = config['mixers']['downmix']
        for row in first['mapping']:        # a silent input channel
            row['sources'] = [source for source in row['sources'] if source['channel'] in active]
        found = analyze_chain_response(config, frequencies_hz=freqs)['channels']
        return {item['channel']: item['magnitude_db'] for item in found}

    def test_presets_lint_clean(self):
        for name in SAFE:
            self.lint_is_clean(mix.emit_camilladsp_yaml(name))

    def test_every_mode_lints_clean_over_the_whole_range(self):
        for mode in mix.MODES:
            for freq in (40, 63.7, 100, 180, 300):
                for gain, limiter in ((0, -0.1), (-6, -12)):
                    self.lint_is_clean(mix.emit_camilladsp_yaml({
                        'downmix_mode': mode, 'mono_bass_crossover_hz': freq, 'mixer_gain_db': gain,
                        'limiter_db': limiter}))

    def test_left_and_right_are_added_at_minus_6_or_less(self):
        for mode in mix.MODES:
            for gain in (0, -0.00004, -3):
                for row in config_of(downmix_mode=mode, mixer_gain_db=gain)['mixers']['downmix']['mapping']:
                    if len(row['sources']) > 1:
                        self.assertTrue(all(source['gain'] <= -6.02 for source in row['sources']))
                        self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), 1)

    def test_limiter_is_last_on_both_outputs(self):
        for mode in mix.MODES:
            config = config_of(downmix_mode=mode, limiter_db=-3)
            self.assertEqual(config['pipeline'][-1], {'type': 'Filter', 'channels': [0, 1], 'names': ['limiter']})
            self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -3)

    def test_full_mono_mapping(self):
        sources = [{'channel': 0, 'gain': -6.0206}, {'channel': 1, 'gain': -6.0206}]
        self.assertEqual(config_of()['mixers']['downmix']['mapping'],
                         [{'dest': 0, 'sources': sources}, {'dest': 1, 'sources': sources}])

    def test_preserve_stereo_is_a_passthrough(self):
        self.assertEqual(config_of(downmix_mode='preserve_stereo')['mixers']['downmix']['mapping'],
                         [{'dest': side, 'sources': [{'channel': side, 'gain': 0}]} for side in (0, 1)])

    def test_narrow_keeps_half_of_the_side(self):
        rows = config_of(downmix_mode='narrow_width_50pct')['mixers']['downmix']['mapping']
        own, other = (10 ** (source['gain'] / 20) for source in rows[0]['sources'])
        self.assertAlmostEqual((own - other) / (own + other), 0.5, places=4)
        self.assertEqual([source['gain'] for source in rows[1]['sources']],
                         [source['gain'] for source in reversed(rows[0]['sources'])])

    def test_mono_bass_is_mono_below_and_stereo_above(self):
        levels = self.response([20, 2000], (0,), downmix_mode='mono_bass_stereo_tops')
        self.assertAlmostEqual(levels[0][0], -6.02, delta=0.05)
        self.assertAlmostEqual(levels[1][0], -6.02, delta=0.05)
        self.assertAlmostEqual(levels[0][1], 0, delta=0.01)
        self.assertLess(levels[1][1], -90)

    def test_mono_bass_is_flat_for_a_centered_signal(self):
        config = config_of(downmix_mode='mono_bass_stereo_tops')
        config['mixers']['downmix']['mapping'][2]['sources'] = [{'channel': 0, 'gain': 0}]     # left equals right
        levels = analyze_chain_response(config, frequencies_hz=[20, 70, 100, 140, 1000])['channels'][0]['magnitude_db']
        for level in levels:
            self.assertAlmostEqual(level, 0, delta=0.01)

    def test_crossover_is_used_for_both_filters(self):
        filters = config_of(downmix_mode='mono_bass_stereo_tops', mono_bass_crossover_hz=80)['filters']
        self.assertEqual({filters[name]['parameters']['freq'] for name in ('tops_highpass', 'bass_lowpass')}, {80})

    def test_devices_are_placeholders(self):
        devices = config_of()['devices']
        self.assertEqual((devices['capture']['device'], devices['playback']['device'], devices['volume_limit']),
                         ('hw:CHANGE_ME_CAPTURE', 'hw:CHANGE_ME_PLAYBACK', 0))

    def test_audit_finds_a_changed_text(self):
        text = mix.emit_camilladsp_yaml()
        self.assertEqual(mix.audit_yaml(text)[1], [])
        for old, new in (('"gain": -6.0206', '"gain": -3.0103'), ('"gain": -6.0206', '"gain": 0.0'),
                         ('"clip_limit": -1.0', '"clip_limit": 0.0'), ('"clip_limit": -1.0', '"clip_limit": -20.0'),
                         ('["limiter"]', '[]'), ('"channels": [0, 1], "names"', '"channels": [0], "names"')):
            self.assertIn(old, text)
            self.assertTrue(mix.audit_yaml(text.replace(old, new))[1], new)

    def test_audit_finds_an_uneven_sum(self):
        config = config_of()                # adds up to less than 1, but one side has more than -6.02 dB
        for row in config['mixers']['downmix']['mapping']:
            row['sources'][0]['gain'], row['sources'][1]['gain'] = -3.0, -20.0
        lint, found = mix.audit_yaml(to_yaml(config))
        self.assertEqual(lint['verdict'], 'pass')
        self.assertEqual(len(found), 2)

    def test_nothing_is_emitted_if_the_audit_fails(self):
        for found in (['a violation'], ['a warning']):
            with mock.patch.object(mix, 'audit_yaml', return_value=({}, found)):
                code, out, err = run_main('--emit-yaml')
            self.assertEqual((code, out), (2, ''))
            self.assertIn(found[0], err)


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(mix.PRESETS), (*SAFE, *UNSAFE))

    def test_recommended_modes(self):
        for name, mode in SAFE.items():
            self.assertEqual(mix.analyze(name)['recommended_mode'], mode)

    def test_flags(self):
        safe = 'NO_CLIP_MINUS6DB_VERIFIED'
        for name, wanted in zip(SAFE, (['HARD_PAN_MONO_BENEFIT', safe, 'DOWNMIX_CLEAN_SAFE'],
                                       [safe, 'DOWNMIX_CLEAN_SAFE'], ['PHASE_CANCELLATION_SEVERE', safe],
                                       ['HAAS_COMB_FILTER_RISK', safe])):
            self.assertEqual(mix.analyze(name)['flags'], wanted, name)

    def test_unsafe_presets_raise(self):
        for name in UNSAFE:
            with self.assertRaises(mix.UnsafeRequestError):
                mix.analyze(name)

    def test_unknown(self):
        with self.assertRaises(mix.DownmixError) as caught:
            mix.analyze('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_presets_are_copies(self):
        mix.preset_request('unsafe_corr_out_of_range')['bass_corr'] = 0
        self.assertEqual(mix.preset_request('unsafe_corr_out_of_range')['bass_corr'], 1.5)


class CommandLineTests(unittest.TestCase):
    def test_defaults(self):
        code, out, err = cli()
        self.assertEqual((code, err), (0, ''))
        self.assertIn('DOWNMIX_CLEAN_SAFE', out)

    def test_safe_presets_give_0(self):
        for name in SAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('dsp_linter: pass, 0 violations, 0 warnings', out)

    def test_unsafe_presets_give_2(self):
        for name in UNSAFE:
            for output in ((), ('--emit-yaml',)):
                code, out, err = cli('--preset', name, *output)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_unsafe_options_give_2(self):
        for args in (('--allow-unscaled-0db-mono-sum',), ('--bass-corr', '1.1'), ('--mid-corr', '-1.1'),
                     ('--high-corr', 'nan'), ('--pan-imbalance-db', '41'), ('--pan-imbalance-db', '-1'),
                     ('--haas-skew-ms', '51'), ('--haas-skew-ms', '-1'), ('--mono-bass-crossover-hz', '39'),
                     ('--mono-bass-crossover-hz', '301'), ('--mixer-gain-db', '0.1'), ('--limiter-db', '0'),
                     ('--limiter-db', '-13'), ('--downmix-mode', 'nope'), ('--summing-law', 'nope')):
            with self.subTest(args):
                code, out, err = cli(*args)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))
                self.assertNotIn('Traceback', err)

    def test_json(self):
        for name in SAFE:
            code, out, _ = cli('--preset', name, '--json')
            self.assertEqual((code, strict_json(out)), (0, mix.analyze(name)))

    def test_json_with_full_cancellation(self):
        code, out, _ = cli('--high-corr', '-1', '--json')
        self.assertEqual((code, strict_json(out)['bands']['high']['cancellation_loss_db']), (0, -60))

    def test_json_refusal(self):
        code, out, err = cli('--preset', UNSAFE[0], '--json')
        self.assertEqual((code, strict_json(out)['error']['code']), (2, 'unsafe_request'))
        self.assertTrue(err)

    def test_emit_yaml(self):
        for mode in mix.MODES:
            code, out, _ = cli('--downmix-mode', mode, '--emit-yaml')
            self.assertEqual((code, out), (0, mix.emit_camilladsp_yaml({'downmix_mode': mode})))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(mix.PRESETS)))
        found = strict_json(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))
        self.assertEqual({item['name']: item['recommended_mode'] for item in found if not item['refused']}, SAFE)

    def test_every_option_arrives(self):
        given = {'bass_corr': 0.1, 'mid_corr': -0.2, 'high_corr': 0.3, 'pan_imbalance_db': 4.0, 'haas_skew_ms': 5.0,
                 'downmix_mode': 'narrow_width_50pct', 'mono_bass_crossover_hz': 80.0,
                 'summing_law': 'equal_power_minus3db', 'limiter_db': -2.0, 'mixer_gain_db': -3.0}
        args = [text for field, value in given.items() for text in ('--' + field.replace('_', '-'), str(value))]
        code, out, _ = run_main(*args, '--json')
        self.assertEqual((code, strict_json(out)['settings']), (0, {**given, 'allow_unscaled_0db_mono_sum': False}))

    def test_options_replace_values_of_a_preset(self):
        name = 'haas_delayed_guitar_comb_warn'
        report = strict_json(run_main('--preset', name, '--haas-skew-ms', '0', '--json')[1])
        self.assertEqual((report['name'], report['settings']['haas_skew_ms'], report['settings']['high_corr']),
                         (name + ' (changed)', 0, 0.1))

    def test_usage_errors(self):
        for args in (('--boost',), ('--json', '--emit-yaml'), ('--bass-corr', 'x'), ('--preset', 'nope')):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered_once_and_after_the_fixed_group(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertEqual(tests.count(Path(__file__).name), 1)
        place = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[place:place + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(mix.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
