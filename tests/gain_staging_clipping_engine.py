"""The gain chain engine: voltages, clipping onset, power, hiss, safety bounds, presets, configurations and commands.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers are
worked out here again. Run it with PYTHONPATH=. python3 -B tests/gain_staging_clipping_engine.py.
"""
import ast
import contextlib
import copy
import io
import json
import math
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import gain_staging_clipping_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402
from garage_audio.dynamic_range_compressor_engine import parse_yaml  # noqa: E402

MODULE = ROOT / 'garage_audio/gain_staging_clipping_engine.py'
DOC = ROOT / 'docs/gain-staging-clipping-engine.md'
SAFE = ('balanced_usb_pro_amp', 'hot_consumer_dac_class_d', 'active_biamp_tweeter_mismatch', 'phone_dongle_vintage_amp',
        'sine_sweep_small_speaker', 'horn_hiss_at_the_bench')
REFUSED = {
    'unsafe_overdriven_class_d': 'into clipping', 'unsafe_pro_level_into_consumer_amp': 'amplifier attenuator to -24.6',
    'unsafe_sweep_overheats_tweeter': 'digital_trim_db: the tweeter gets', 'invalid_limiter_full_scale': 'limiter_dbfs',
    'invalid_limiter_too_low': 'limiter_dbfs', 'invalid_tweeter_highpass': 'tweeter_hpf_hz'}
# Easy numbers: 2 Vrms into 1 Vrms, 100 W into 8 ohm, so the amplifier clips from -6.02 dBFS up.
CHAIN = {'dac_max_vrms': 2.0, 'dac_snr_db': 110.0, 'amp_sensitivity_vrms': 1.0, 'amp_rated_w': 100.0,
         'speaker_sensitivity_db': 90.0, 'speaker_max_rms_w': 100.0, 'speaker_max_peak_w': 400.0}
BIAMP = 'active_biamp_tweeter_mismatch'
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, '1', [1], 10 ** 400)


def chain(**values):
    return engine.analyze(**{**CHAIN, **values})


def codes(report):
    return {item['code'] for item in report['findings']}


def run_cli(*argv):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.gain_staging_clipping_engine', *argv], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def near(self, value, wanted, delta=1e-5):
        self.assertAlmostEqual(value, wanted, delta=delta)

    def refused(self, text, code='unsafe', call=chain, **values):
        with self.assertRaises(engine.GainChainError) as caught:
            call(**values)
        self.assertIn(text, caught.exception.message)
        self.assertEqual(caught.exception.code, code)


class VoltageTests(Case):
    def test_zero_dbu(self):
        self.near(engine.dbu_to_vrms(0), 0.7746, 1e-4)
        self.near(engine.vrms_to_dbu(math.sqrt(0.6)), 0.0, 1e-12)

    def test_known_levels(self):
        for vrms, dbu in ((1.0, 2.2185), (1.2277, 4.0), (2.0, 8.2391), (4.0, 14.2597), (12.2766, 24.0)):
            with self.subTest(vrms):
                self.near(engine.vrms_to_dbu(vrms), dbu, 1e-3)
                self.near(engine.dbu_to_vrms(dbu), vrms, 1e-3)

    def test_round_trip(self):
        for dbu in (-120, -10, 0, 4, 24):
            self.near(engine.vrms_to_dbu(engine.dbu_to_vrms(dbu)), dbu, 1e-9)

    def test_bad_voltages(self):
        for value in (0, -1, *NOT_NUMBERS):
            with self.subTest(value=str(value)[:9]):
                self.refused('vrms', 'invalid_argument', lambda value=value: engine.vrms_to_dbu(value))

    def test_bad_dbu(self):
        for value in (201, -201, *NOT_NUMBERS):
            with self.subTest(value=str(value)[:9]):
                self.refused('dbu', 'invalid_argument', lambda value=value: engine.dbu_to_vrms(value))

    def test_output_voltage(self):
        self.near(engine.output_vrms(2.0, 0), 2.0)
        self.near(engine.output_vrms(2.0, -20), 0.2)
        self.near(engine.output_vrms(2.0, -6), 1.002374)

    def test_report_voltages(self):
        report = chain(limiter_dbfs=-8.0)
        self.near(report['dac']['at_0_dbfs_dbu'], 8.239087)
        self.near(report['outputs'][0]['dac_at_limiter_vrms'], 2 * 10 ** -0.4)
        self.near(report['outputs'][0]['dac_at_limiter_dbu'], 0.239087)


class ClippingTests(Case):
    def test_clip_voltage(self):
        self.near(engine.clip_voltage(100, 8), 28.284271)
        self.near(engine.clip_voltage(200, 4), 28.284271)

    def test_gain_from_sensitivity(self):
        self.near(engine.amp_gain_db(100, 8, 1.0), 29.0309)
        self.near(chain()['amp']['voltage_gain_db'], 29.0309)

    def test_onset(self):
        self.near(engine.clip_onset_dbfs(2, 1), -6.0206)
        self.near(engine.clip_onset_dbfs(1, 1), 0)
        self.near(engine.clip_onset_dbfs(1, 2), 6.0206)

    def test_attenuator_moves_the_onset(self):
        self.near(engine.clip_onset_dbfs(2, 1, -10), 3.9794)
        report = chain(amp_attenuator_db=-10)
        self.near(report['amp']['clip_onset_dbfs'], 3.9794)
        self.near(report['amp']['clip_input_with_attenuator_vrms'], 10 ** 0.5)
        self.assertFalse(report['amp']['clips_at_0_dbfs'])

    def test_the_amp_reaches_its_clip_voltage_at_the_onset(self):
        amp = chain()['amp']
        volts = engine.output_vrms(2.0, amp['clip_onset_dbfs'] + amp['effective_gain_db'])
        self.near(volts, amp['clip_output_vrms'], 1e-4)

    def test_overload_margin(self):
        self.near(chain()['amp']['input_overload_margin_db'], -6.0206)

    def test_higher_stated_gain_clips_earlier(self):
        report = chain(amp_gain_db=32.0309)
        self.near(report['amp']['clip_onset_dbfs'], -9.0206)
        self.assertIn('GAIN_MISMATCH', codes(report))

    def test_lower_stated_gain_is_no_excuse(self):
        report = chain(amp_gain_db=20)
        self.near(report['amp']['clip_onset_dbfs'], -6.0206)
        self.near(report['amp']['voltage_gain_db'], 29.0309)
        self.assertIn('GAIN_MISMATCH', codes(report))

    def test_matching_stated_gain(self):
        self.assertNotIn('GAIN_MISMATCH', codes(chain(amp_gain_db=29.03)))


class PowerTests(Case):
    def test_peak_is_twice_the_sine_power(self):
        self.near(engine.peak_power_w(28.284271, 8), 200, 1e-4)

    def test_continuous(self):
        for crest, share in ((0, 1.0), (3, 0.501187), (8, 0.158489), (10, 0.1), (14, 0.039811)):
            with self.subTest(crest):
                self.near(engine.continuous_power_w(200, crest), 200 * share, 1e-3)

    def test_report_at_the_limiter(self):
        item = chain(limiter_dbfs=-8, digital_trim_db=-8, crest_factor_db=14)['outputs'][0]
        peak = 200 * 10 ** ((6.0206 - 8) / 10)
        self.near(item['peak_w'], peak, 1e-3)
        self.near(item['continuous_w'], peak * 10 ** -1.4, 1e-3)
        self.near(item['thermal_margin_db'], 10 * math.log10(100 / item['continuous_w']))

    def test_crest_table(self):
        rows = chain()['outputs'][0]['by_crest_factor']
        self.assertEqual([row['crest_factor_db'] for row in rows], [3, 8, 14])
        self.near(rows[0]['thermal_margin_db'] + 5, rows[1]['thermal_margin_db'])
        self.near(rows[1]['continuous_w'] / rows[2]['continuous_w'], 10 ** 0.6, 1e-4)

    def test_the_trim_lowers_the_average_and_not_the_guaranteed_peak(self):
        loud, quiet = (chain(limiter_dbfs=-8, digital_trim_db=trim)['outputs'][0] for trim in (-8, -18))
        self.near(loud['continuous_w'] / quiet['continuous_w'], 10, 1e-4)
        self.assertEqual(loud['peak_w'], quiet['peak_w'])

    def test_limited_average_is_never_above_the_ceiling(self):
        item = chain(limiter_dbfs=-12, digital_trim_db=0, crest_factor_db=0, speaker_max_rms_w=400)['outputs'][0]
        self.near(item['continuous_w'], item['peak_w'])

    def test_lower_impedance_draws_more(self):
        eight, four = (chain(speaker_impedance_ohm=ohm)['outputs'][0]['peak_w'] for ohm in (8, 4))
        self.near(four / eight, 2)
        self.assertIn('LOW_LOAD', codes(chain(speaker_impedance_ohm=4)))

    def test_without_dsp_the_amp_bounds_the_power(self):
        item = chain(crest_factor_db=0)['outputs'][0]['without_dsp']
        self.assertEqual(item, {'peak_w': 200.0, 'continuous_w': 200.0})

    def test_spl(self):
        item = chain(distance_m=2)['outputs'][0]
        self.near(item['continuous_spl_db'], 90 + 10 * math.log10(item['continuous_w']) - 6.0206)
        self.near(item['peak_spl_db'] - item['continuous_spl_db'], 8)


class HissTests(Case):
    def test_one_watt_at_one_metre(self):
        self.near(engine.hiss_spl_db(math.sqrt(8), 8, 90, 1), 90)

    def test_distance(self):
        self.near(engine.hiss_spl_db(1, 8, 90, 1) - engine.hiss_spl_db(1, 8, 90, 10), 20)

    def test_report(self):
        report = chain(dac_snr_db=100, amp_snr_db=100, distance_m=2.5)
        dac = 2 * 10 ** -5 * 10 ** (29.0309 / 20)
        own = math.sqrt(800) * 10 ** -5
        hiss = report['outputs'][0]['hiss']
        self.near(hiss['dac_noise_vrms'], dac, 1e-8)
        self.near(hiss['amp_noise_vrms'], own, 1e-8)
        self.near(hiss['total_noise_vrms'], math.sqrt(dac ** 2 + own ** 2), 1e-8)
        self.near(hiss['spl_db'], 90 + 10 * math.log10((dac ** 2 + own ** 2) / 8) - 20 * math.log10(2.5), 1e-4)
        self.assertEqual(hiss['dominant'], 'dac')

    def test_the_trim_does_not_lower_it(self):
        self.assertEqual(*(chain(digital_trim_db=trim)['outputs'][0]['hiss'] for trim in (-10, -40)))

    def test_the_attenuator_lowers_only_the_dac_part(self):
        first, second = (chain(amp_attenuator_db=value)['outputs'][0]['hiss'] for value in (0, -20))
        self.near(first['dac_noise_vrms'] / second['dac_noise_vrms'], 10, 1e-3)
        self.assertEqual(first['amp_noise_vrms'], second['amp_noise_vrms'])
        self.assertLess(second['spl_db'], first['spl_db'])

    def test_warning_names_the_source(self):
        for source, values in (('DAC', {'dac_snr_db': 70}), ('AMP', {'amp_snr_db': 70})):
            text = next(item['message'] for item in chain(**values)['findings'] if item['code'] == 'HISS')
            self.assertIn(f'mostly from the {source}', text)


class RecommendationTests(Case):
    def test_exact_values(self):
        report = chain()
        self.assertEqual(report['recommended']['limiter_dbfs'], {'speaker': -6.6})
        self.assertEqual(report['recommended']['digital_trim_db'], {'speaker': -6.6})
        self.assertEqual(report['recommended']['amp_attenuator_target_db'], -6.6)
        self.near(report['recommended']['amp_gain_target_db'], 29.0309 - 6.6)

    def test_the_attenuator_target_makes_full_scale_safe(self):
        for name in SAFE:
            with self.subTest(name):
                target = engine.analyze(name)['recommended']['amp_attenuator_target_db']
                report = engine.analyze(name, amp_attenuator_db=target)
                self.assertGreaterEqual(report['amp']['clip_onset_dbfs'], engine.CLIP_MARGIN_DB)
                self.assertNotIn('DSP_IS_THE_ONLY_GUARD', codes(report))
                for item in report['outputs']:
                    self.assertLess(item['without_dsp']['peak_w'], item['peak_rating_w'])

    def test_the_peak_rating_can_set_the_ceiling(self):
        report = chain(speaker_max_peak_w=100)
        self.assertEqual(report['recommended']['limiter_dbfs']['speaker'], -9.6)
        self.assertLess(report['outputs'][0]['peak_w'], 100)

    def test_a_peak_rating_without_clipping_still_warns(self):
        report = chain(amp_attenuator_db=-7, speaker_max_peak_w=100)
        self.assertFalse(report['amp']['clips_at_0_dbfs'])
        self.assertIn('DSP_IS_THE_ONLY_GUARD', codes(report))

    def test_the_heat_can_set_the_trim(self):
        report = chain(speaker_max_rms_w=10, crest_factor_db=3)
        item = report['outputs'][0]
        self.assertLess(item['digital_trim_db'], item['limiter_dbfs'])
        self.assertTrue(engine.CLIP_MARGIN_DB <= item['thermal_margin_db'] < engine.CLIP_MARGIN_DB + 0.1)

    def test_a_quiet_dac_stays_at_the_upper_bound(self):
        report = chain(dac_max_vrms=0.5)
        self.assertEqual(report['recommended']['limiter_dbfs']['speaker'], -0.1)
        self.assertEqual(report['recommended']['amp_attenuator_target_db'], 0.0)
        self.assertEqual(report['status'], 'PASS')

    def test_a_grid_never_clips_or_boosts(self):
        for dac in (0.3, 1, 2, 3.2):
            for sensitivity in (0.9, 1.4, 4):
                for crest in (3, 8, 14):
                    with self.subTest(dac=dac, sensitivity=sensitivity, crest=crest):
                        report = chain(dac_max_vrms=dac, amp_sensitivity_vrms=sensitivity, crest_factor_db=crest)
                        item = report['outputs'][0]
                        self.assertGreaterEqual(item['clip_headroom_db'], 0.5 - 1e-6)
                        self.assertGreaterEqual(item['thermal_margin_db'], 0.5 - 1e-6)
                        self.assertTrue(-12 <= item['limiter_dbfs'] <= -0.1)
                        self.assertLessEqual(item['digital_trim_db'], item['limiter_dbfs'])

    def test_a_stated_limiter_takes_the_trim_with_it(self):
        item = chain(limiter_dbfs=-10)['outputs'][0]
        self.assertEqual((item['limiter_dbfs'], item['digital_trim_db']), (-10, -10))

    def test_a_trim_above_the_limiter_warns(self):
        self.assertIn('LIMITER_CLIPS_PEAKS', codes(chain(digital_trim_db=0, limiter_dbfs=-7,
                                                          speaker_max_rms_w=200)))

    def test_little_headroom_warns(self):
        self.assertIn('LITTLE_HEADROOM', codes(chain(limiter_dbfs=-6.1)))

    def test_sweep_warning(self):
        self.assertIn('SWEEP_OVERHEATS', codes(chain(speaker_max_rms_w=50)))


class BiampTests(Case):
    def test_level_match(self):
        outputs = {item['role']: item for item in engine.analyze(BIAMP)['outputs']}
        self.near(outputs['tweeter']['digital_trim_db'] - outputs['woofer']['digital_trim_db'], -12)

    def test_the_match_counts_the_impedance(self):
        match = engine.analyze(BIAMP, tweeter_impedance_ohm=16)['recommended']['level_match_db']
        self.near(match['tweeter'], -12 + 10 * math.log10(2))
        self.assertEqual(match['woofer'], 0)

    def test_a_quieter_tweeter_cuts_the_woofer(self):
        match = engine.analyze(BIAMP, tweeter_sensitivity_db=90)['recommended']['level_match_db']
        self.assertEqual(match, {'woofer': -4.0, 'tweeter': 0.0})

    def test_the_tweeter_has_its_own_ceiling(self):
        limits = engine.analyze(BIAMP)['recommended']['limiter_dbfs']
        self.assertEqual(limits, {'woofer': -5.0, 'tweeter': -6.0})

    def test_both_trims_go_down_together_for_a_weak_tweeter(self):
        outputs = engine.analyze(BIAMP, tweeter_max_rms_w=0.5, crest_factor_db=8)['outputs']
        self.near(outputs[0]['digital_trim_db'] - outputs[1]['digital_trim_db'], 12, 0.11)
        self.assertGreaterEqual(outputs[1]['thermal_margin_db'], 0.5 - 1e-6)
        self.assertLess(outputs[0]['digital_trim_db'], outputs[0]['limiter_dbfs'])

    def test_high_pass_on_the_tweeters_only(self):
        config = engine.build_config(BIAMP)
        steps = {tuple(step['channels']): step['names'] for step in config['pipeline'] if step['type'] == 'Filter'}
        self.assertIn('tweeter_highpass', steps[2, 3])
        self.assertIn('woofer_lowpass', steps[0, 1])
        self.assertEqual(config['filters']['tweeter_highpass']['parameters'],
                         {'type': 'LinkwitzRileyHighpass', 'freq': 1800.0, 'order': 4})

    def test_the_high_pass_is_required(self):
        values = {name: value for name, value in engine.PRESETS[BIAMP].items()
                  if name not in ('description', 'tweeter_hpf_hz')}
        self.refused('tweeter_hpf_hz: is required', call=engine.analyze, **values)

    def test_tweeter_values_need_biamp(self):
        self.refused('only for the topology biamp', 'invalid_argument', tweeter_hpf_hz=2000)


class SafetyTests(Case):
    BOUNDS = {
        'limiter_dbfs': ((-12.0, -0.1), (-12.01, -0.09, 0.0, 3.0)), 'digital_trim_db': ((-60.0, 0.0), (0.01, 6.0)),
        'eq_gain_db': ((-24.0, 0.0), (0.01, 6.0)), 'shelf_gain_db': ((-24.0, 0.0), (0.01, 6.0)),
        'shelf_q': ((0.1, 0.7071), (0.70711, 1.0)), 'delay_ms': ((0.0, 100.0), (-0.01, -5.0)),
        'amp_attenuator_db': ((-60.0, 0.0), (0.01, 6.0))}

    def test_bounds_are_allowed(self):
        for name, (allowed, _) in self.BOUNDS.items():
            for value in allowed:
                with self.subTest(name=name, value=value):         # a quiet DAC, so that nothing else refuses
                    self.assertTrue(chain(**{'dac_max_vrms': 0.5, 'shelf_gain_db': -3, name: value})['ok'])

    def test_beyond_the_bounds_is_refused(self):
        for name, (_, refused) in self.BOUNDS.items():
            for value in refused:
                with self.subTest(name=name, value=value):
                    self.refused(f'{name}: ', **{name: value})

    def test_tweeter_bounds(self):
        self.assertTrue(engine.analyze(BIAMP, tweeter_hpf_hz=800)['ok'])
        self.refused('tweeter_hpf_hz: ', call=engine.analyze, preset=BIAMP, tweeter_hpf_hz=799.9)
        self.refused('tweeter_delay_ms: ', call=engine.analyze, preset=BIAMP, tweeter_delay_ms=-0.1)

    def test_not_numbers(self):
        for name in engine.LIMITS:
            values = {**engine.PRESETS[BIAMP]}
            del values['description']
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(f'{name}: ', 'invalid_argument', engine.analyze, **{**values, name: value})

    def test_a_limiter_above_the_onset(self):
        self.refused('0.02 dB into clipping', limiter_dbfs=-6.0)

    def test_a_peak_above_the_rating(self):
        self.refused('W peak, rated 60 W', limiter_dbfs=-8, speaker_max_peak_w=60, speaker_max_rms_w=60)

    def test_a_trim_that_overheats(self):
        self.refused('continuous', digital_trim_db=0, limiter_dbfs=-7, speaker_max_rms_w=10)

    def test_the_named_trim_is_safe(self):
        values = {'limiter_dbfs': -7, 'speaker_max_rms_w': 10}
        with self.assertRaises(engine.GainChainError) as caught:
            chain(digital_trim_db=0, **values)
        trim = float(re.search(r'set the trim to (-[\d.]+) dB', caught.exception.message)[1])
        self.assertTrue(chain(digital_trim_db=trim, **values)['ok'])

    def test_beyond_the_limiter_the_attenuator_is_needed(self):
        self.refused('set the amplifier attenuator to -20.5 dB', dac_max_vrms=10)
        self.assertTrue(chain(dac_max_vrms=10, amp_attenuator_db=-20.5)['ok'])

    def test_unknown_missing_and_wrong(self):
        self.refused('volume: ', 'unknown_field', volume=1)
        self.refused('dac_max_vrms: is required', 'missing_field', engine.analyze)
        self.refused('preset: ', 'invalid_argument', engine.analyze, preset='nope')
        self.refused('topology: ', 'invalid_argument', topology='mono')
        self.refused('sample_rate_hz: ', 'invalid_argument', sample_rate_hz=48000.0)
        self.refused('speaker_max_peak_w: ', 'invalid_argument', speaker_max_peak_w=50)

    def test_tampered_configurations(self):
        def change(name, key, value):
            config = copy.deepcopy(engine.build_config(BIAMP, delay_ms=1, shelf_gain_db=-2))
            config['filters'][name]['parameters'][key] = value
            return config
        for name, key, value in (('woofer_trim', 'gain', 1.0), ('woofer_trim', 'scale', 'linear'),
                                 ('shelf_cut', 'q', 0.8), ('tweeter_highpass', 'freq', 500.0),
                                 ('woofer_delay', 'delay', -1.0), ('tweeter_limiter', 'clip_limit', 0.0),
                                 ('tweeter_limiter', 'clip_limit', -20.0)):
            with self.subTest(name=name, key=key):
                self.refused('', call=lambda: engine.render_yaml(change(name, key, value)))

    def test_a_pipeline_without_limiter(self):
        config = engine.build_config(**CHAIN)
        config['pipeline'][0]['names'].pop()
        self.refused('has no limiter', call=lambda: engine.render_yaml(config))

    def test_not_a_configuration(self):
        for value in (None, {}, [], {'devices': {}}):
            self.refused('config: ', 'invalid_argument', lambda value=value: engine.render_yaml(value))


class PresetTests(Case):
    def test_every_preset_is_covered(self):
        self.assertEqual(set(engine.PRESETS), {*SAFE, *REFUSED})

    def test_safe(self):
        for name in SAFE:
            with self.subTest(name):
                report = engine.analyze(name)
                self.assertTrue(report['ok'])
                self.assertFalse(report['applied'])
                self.assertEqual(report['preset'], name)

    def test_refused(self):
        for name, text in REFUSED.items():
            with self.subTest(name):
                self.refused(text, call=engine.analyze, preset=name)

    def test_hiss_preset(self):
        self.assertIn('HISS', codes(engine.analyze('horn_hiss_at_the_bench')))

    def test_stated_values_win(self):
        self.assertEqual(engine.analyze(SAFE[0], distance_m=2)['inputs']['distance_m'], 2)
        self.assertEqual(engine.analyze(SAFE[0], distance_m=None)['inputs']['distance_m'], 4)

    def test_the_list_is_a_copy(self):
        engine.list_presets()[SAFE[0]]['dac_max_vrms'] = 99
        self.assertEqual(engine.PRESETS[SAFE[0]]['dac_max_vrms'], 4.0)


class ConfigTests(Case):
    VARIANTS = ({}, {'eq_gain_db': -4, 'eq_freq_hz': 63}, {'shelf_gain_db': -6, 'shelf_q': 0.7071},
                {'shelf_type': 'Highshelf', 'shelf_gain_db': -3, 'shelf_freq_hz': 8000}, {'delay_ms': 2.5},
                {'sample_rate_hz': 96000}, {'eq_gain_db': -3, 'shelf_gain_db': -3, 'delay_ms': 0.00001})

    def test_the_yaml_has_no_violation_and_no_warning(self):
        for name in SAFE:
            for values in self.VARIANTS:
                with self.subTest(name=name, values=values):
                    report = engine.analyze(name, **values)
                    config = parse_yaml(report['camilladsp_yaml'])
                    lint = lint_dsp_config(config, **engine.lint_options(config))
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                    self.assertEqual(report['linter'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_the_yaml_says_the_same_as_the_dict(self):
        for name in SAFE:
            report = engine.analyze(name, delay_ms=1.25)
            self.assertEqual(parse_yaml(report['camilladsp_yaml']), report['camilladsp_config'])

    def test_the_limiter_is_last(self):
        config = engine.build_config(BIAMP, eq_gain_db=-3, shelf_gain_db=-3, delay_ms=1, tweeter_delay_ms=2)
        for step in config['pipeline'][1:]:
            self.assertTrue(step['names'][-1].endswith('_limiter'))
        self.assertEqual(config['filters']['tweeter_delay']['parameters']['delay'], 2)

    def test_the_real_gain_is_the_trim(self):
        report = chain()
        response = analyze_chain_response(report['camilladsp_config'], frequencies_hz=[1000.0])
        self.assertIn('-6.6', json.dumps(response))

    def test_no_exponent(self):
        self.assertIn('delay: 0.00001\n', engine.analyze(SAFE[0], delay_ms=0.00001)['camilladsp_yaml'])

    def test_unused_filters_are_left_out(self):
        self.assertEqual(set(engine.build_config(**CHAIN)['filters']), {'speaker_trim', 'speaker_limiter'})


class CommandLineTests(Case):
    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = engine.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_json_as_a_module(self):
        for name in SAFE:
            with self.subTest(name):
                done = run_cli('--preset', name, '--json')
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertEqual(json.loads(done.stdout), {**engine.analyze(name), 'written': None})

    def test_refusals_as_a_module(self):
        for name, text in REFUSED.items():
            with self.subTest(name):
                done = run_cli('--preset', name)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertTrue(done.stderr.startswith('error: '))
                self.assertIn(text, done.stderr)
                self.assertEqual(done.stderr.count('\n'), 1)

    def test_refusal_with_json_has_no_config(self):
        code, out, err = self.main('--preset', 'invalid_limiter_full_scale', '--json')
        self.assertEqual((code, set(json.loads(out))), (2, {'code', 'message'}))
        self.assertIn('limiter_dbfs', err)

    def test_overrides(self):
        argv = [part for name, value in CHAIN.items() for part in ('--' + name.replace('_', '-'), str(value))]
        code, out, _ = self.main(*argv, '--limiter-dbfs', '-9', '--json')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['outputs'][0]['limiter_dbfs'], -9)

    def test_unsafe_overrides(self):
        for option, value in (('--limiter-dbfs', '-0.05'), ('--digital-trim-db', '1'), ('--eq-gain-db', '3'),
                              ('--shelf-q', '0.8'), ('--delay-ms', '-1'), ('--limiter-dbfs', 'nan')):
            with self.subTest(option):
                code, out, err = self.main('--preset', SAFE[0], f'{option}={value}')
                self.assertEqual((code, out), (2, ''))
                self.assertIn('error: ', err)

    def test_wrong_arguments(self):
        for argv in ((), ('--nope',), ('--preset', 'nope'), ('--json', '--yaml'), ('--distance-m', 'far'),
                     ('--preset', SAFE[0], '--list-presets')):
            with self.subTest(argv):
                code, out, err = self.main(*argv)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_every_value_has_an_option(self):
        text = self.main('--help')[1]
        for name in (*engine.LIMITS, *engine.CHOICES):
            self.assertIn('--' + name.replace('_', '-'), text)

    def test_list_presets(self):
        code, out, _ = self.main('--list-presets')
        self.assertEqual(code, 0)
        for name in engine.PRESETS:
            self.assertIn(name, out)
        self.assertEqual(json.loads(self.main('--list-presets', '--json')[1]), engine.list_presets())

    def test_yaml_only(self):
        code, out, _ = self.main('--preset', BIAMP, '--yaml')
        self.assertEqual((code, out), (0, engine.analyze(BIAMP)['camilladsp_yaml']))

    def test_write_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'gain-staging-balanced-usb-pro-amp.yml')
            code, out, _ = self.main('--preset', SAFE[0], '--write-config', folder)
            self.assertEqual(code, 0)
            self.assertIn(f'Written: {path}', out)
            self.assertEqual(path.read_text(encoding='utf-8'), engine.analyze(SAFE[0])['camilladsp_yaml'])
            path.write_text('mine', encoding='utf-8')
            code, out, err = self.main('--preset', SAFE[0], '--write-config', folder)
            self.assertEqual((code, out), (2, ''))
            self.assertIn('is not replaced', err)
            self.assertEqual(path.read_text(encoding='utf-8'), 'mine')

    def test_write_config_writes_nothing_for_a_refusal(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in REFUSED:
                self.assertEqual(self.main('--preset', name, '--write-config', folder)[0], 2)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual(self.main('--preset', SAFE[0], '--write-config', folder + '/missing')[0], 2)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library_and_this_package(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                self.assertLessEqual({alias.name for alias in node.names}, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.level == 1 and node.module in ('dsp_linter', 'gain_staging')
                                or node.module in sys.stdlib_module_names)

    def test_no_environment_and_no_host_values(self):
        self.assertNotRegex(self.TEXT, r'environ|getenv')
        self.assertNotRegex(self.TEXT, r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|://')

    def test_public_functions_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'gain_staging_clipping_engine.py'"), 1)


class DocumentTests(Case):
    def test_shown_output_is_real(self):
        blocks = re.findall(r'```console\n\$ (.*?)\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, shown in blocks:
            with self.subTest(command):
                prefix, *argv = command.split(' --')
                self.assertEqual(prefix, 'python3 -m garage_audio.gain_staging_clipping_engine')
                done = run_cli(*(part for item in argv for part in ('--' + item).split(' ')))
                self.assertEqual(done.stdout + done.stderr, shown)

    def test_every_preset_is_documented(self):
        text = DOC.read_text(encoding='utf-8')
        for name in engine.PRESETS:
            self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
