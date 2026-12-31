"""Amplifier impedance, EPDR, cable damping and current engine. Synthetic, offline, standard library only."""
import ast
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import amp_impedance_current_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

CLEAN = 'single_8ohm_12awg_short_run_clean'
TRIMMED = 'four_ohm_reactive_epdr_current_trimmed'
LONG = 'long_18awg_overhead_run_cable_advisory'
PARALLEL = 'parallel_two_8ohm_bays_4ohm_safe'
SAFE = (CLEAN, TRIMMED, LONG, PARALLEL)
UNSAFE = ('unsafe_parallel_4ohm_below_amp_rating', 'unsafe_positive_cable_loss_boost', 'unsafe_limiter_above_ceiling')
ALIASES = ('unsafe_sub_2ohm_parallel_bypass', 'unsafe_positive_cable_loss_eq_boost', 'unsafe_limiter_bypass')
AWG = {10: 0.003277, 12: 0.005211, 14: 0.008286, 16: 0.01317, 18: 0.02095, 20: 0.03331, 22: 0.05296}
NOT_NUMBERS = (True, False, math.nan, math.inf, -math.inf, '4', [4], {}, 10 ** 400, 1j)
VALUES = dict(z_nominal_ohm=8.0, z_min_ohm=6.0, amp_min_rated_ohm=4.0, amp_rated_watts_8ohm=100.0,
              amp_peak_current_a=15.0, amp_damping_factor_8ohm=200.0, cable_awg=12, cable_length_m=5.0)
FLAGS = ['--z-nominal-ohm', '8', '--z-min-ohm', '6', '--amp-min-rated-ohm', '4', '--amp-rated-watts-8ohm', '100',
         '--amp-peak-current-a', '15', '--amp-damping-factor-8ohm', '200', '--cable-awg', '12', '--cable-length-m', '5']


def evaluate(**changes):
    return engine.evaluate(**{**VALUES, **changes})


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.amp_impedance_current_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def refused(self, text, call, *args, **kwargs):
        with self.assertRaisesRegex(engine.AmpImpedanceSafetyError, text):
            call(*args, **kwargs)

    def invalid(self, text, call, *args, **kwargs):
        with self.assertRaisesRegex(engine.AmpImpedanceError, text) as caught:
            call(*args, **kwargs)
        self.assertNotIsInstance(caught.exception, engine.AmpImpedanceSafetyError)


class Load(Case):
    def test_single(self):
        self.assertEqual(engine.effective_min_impedance_ohm(6.2), 6.2)

    def test_parallel_two(self):
        self.assertEqual(engine.effective_min_impedance_ohm(8, 2, 'parallel'), 4.0)

    def test_parallel_three(self):
        self.assertAlmostEqual(engine.effective_min_impedance_ohm(8, 3, 'parallel'), 8 / 3)

    def test_series_two(self):
        self.assertEqual(engine.effective_min_impedance_ohm(4, 2, 'series'), 8.0)

    def test_several_speakers_default_to_parallel(self):
        self.assertEqual(engine.effective_min_impedance_ohm(8, 2), 4.0)

    def test_one_speaker_is_the_same_in_every_mode(self):
        for mode in engine.WIRING_MODES:
            self.assertEqual(engine.effective_min_impedance_ohm(5, 1, mode), 5.0)

    def test_overload_two_4_ohm(self):
        load = engine.analyze_load(4, 4, 2, 'parallel')
        self.assertEqual((load['z_eff_min_ohm'], load['overload']), (2.0, True))

    def test_overload_recommends_series_and_dedicated_channel(self):
        text = engine.analyze_load(4, 4, 2, 'parallel')['recommendation']
        self.assertIn('series (8 ohm)', text)
        self.assertIn('dedicated amplifier channel', text)

    def test_dedicated_channel_is_not_recommended_if_it_overloads_too(self):
        text = engine.analyze_load(3, 4, 2, 'parallel')['recommendation']
        self.assertIn('series', text)
        self.assertNotIn('dedicated', text)

    def test_single_overload_does_not_recommend_series(self):
        load = engine.analyze_load(3, 4)
        self.assertTrue(load['overload'])
        self.assertNotIn('series', load['recommendation'])

    def test_exactly_the_rating_is_no_overload(self):
        load = engine.analyze_load(8, 4, 2, 'parallel')
        self.assertEqual((load['overload'], load['recommendation']), (False, None))

    def test_just_below_the_rating_is_overload(self):
        self.assertTrue(engine.analyze_load(7.999, 4, 2, 'parallel')['overload'])

    def test_evaluate_refuses_overload(self):
        self.refused('2 ohm is refused.*series', evaluate, z_min_ohm=4, parallel_speaker_count=2)

    def test_rewired_in_series_is_accepted(self):
        report = evaluate(z_min_ohm=4, parallel_speaker_count=2, wiring_mode='series')
        self.assertEqual(report['load']['z_eff_min_ohm'], 8.0)

    def test_count_validation(self):
        for value in (*NOT_NUMBERS, 0, -1, 9, 2.0):
            with self.subTest(value=str(value)[:20]):
                self.invalid('parallel_speaker_count', engine.effective_min_impedance_ohm, 8, value)

    def test_mode_validation(self):
        for value in ('bridge', '', 1, True, ['series']):
            self.invalid('wiring_mode', engine.effective_min_impedance_ohm, 8, 2, value)

    def test_single_with_two_speakers(self):
        self.invalid('single needs', engine.effective_min_impedance_ohm, 8, 2, 'single')


class Epdr(Case):
    def test_phase_zero(self):
        result = engine.analyze_epdr(4.0, 0)
        self.assertEqual((result['epdr_ohm'], result['epdr_stress_multiplier']), (4.0, 1.0))

    def test_plus_45(self):
        result = engine.analyze_epdr(4.0, 45)
        self.assertAlmostEqual(result['epdr_ohm'], 4 / math.sqrt(2), places=12)
        self.assertAlmostEqual(result['epdr_stress_multiplier'], math.sqrt(2), places=12)

    def test_minus_45(self):
        self.assertAlmostEqual(engine.analyze_epdr(3.1, -45)['epdr_ohm'], 3.1 / math.sqrt(2), places=12)

    def test_60_halves(self):
        result = engine.analyze_epdr(8.0, 60)
        self.assertAlmostEqual(result['epdr_ohm'], 4.0)
        self.assertAlmostEqual(result['epdr_stress_multiplier'], 2.0)

    def test_sign_does_not_matter(self):
        for phase in range(0, 76, 5):
            self.assertEqual(engine.analyze_epdr(5, phase)['epdr_ohm'], engine.analyze_epdr(5, -phase)['epdr_ohm'])

    def test_epdr_times_multiplier_is_the_impedance(self):
        for phase in range(-75, 76, 5):
            result = engine.analyze_epdr(5.5, phase)
            self.assertAlmostEqual(result['epdr_ohm'] * result['epdr_stress_multiplier'], 5.5)

    def test_limits_are_included(self):
        for phase in (-75, 75, 75.0):
            self.assertAlmostEqual(engine.analyze_epdr(1, phase)['epdr_ohm'], 0.2588190451)

    def test_outside_is_rejected(self):
        for phase in (-90, -75.001, 75.001, 90, 180):
            self.invalid('phase_deg', engine.analyze_epdr, 4, phase)
            self.invalid('phase_deg', evaluate, phase_deg=phase)

    def test_not_a_number(self):
        for value in NOT_NUMBERS:
            self.invalid('phase_deg', engine.analyze_epdr, 4, value)

    def test_impedance_validation(self):
        for value in (*NOT_NUMBERS, 0, -4):
            self.invalid('z_eff_min_ohm', engine.analyze_epdr, value, 0)

    def test_thermal_stress_advisory(self):
        report = evaluate(z_min_ohm=4.5, phase_deg=-45)
        self.assertTrue(report['epdr']['thermal_stress'])
        self.assertEqual([item['code'] for item in report['advisories']], ['epdr_thermal_stress'])

    def test_epdr_adds_no_trim(self):
        self.assertEqual(evaluate(z_min_ohm=4.5, phase_deg=-45)['dsp']['gain_db'], 0.0)

    def test_epdr_uses_the_parallel_load(self):
        report = evaluate(z_min_ohm=8, parallel_speaker_count=2, phase_deg=30)
        self.assertAlmostEqual(report['epdr']['epdr_ohm'], 4 * math.cos(math.pi / 6))


class Cable(Case):
    def test_table(self):
        self.assertEqual(engine.AWG_OHM_PER_M, AWG)

    def test_thinner_has_more_resistance(self):
        values = [engine.AWG_OHM_PER_M[awg] for awg in sorted(AWG)]
        self.assertEqual(values, sorted(values))

    def test_loop_resistance(self):
        for awg, ohm in AWG.items():
            self.assertAlmostEqual(engine.cable_loop_resistance_ohm(awg, 7.5), 2 * 7.5 * ohm)

    def test_loss(self):
        result = engine.analyze_cable(8, 200, 18, 18)
        self.assertAlmostEqual(result['loss_db'], 20 * math.log10(8 / (8 + 2 * 18 * 0.02095)))
        self.assertLess(result['loss_db'], 0)

    def test_output_resistance(self):
        self.assertAlmostEqual(engine.analyze_cable(4, 160, 12, 5)['r_amp_out_ohm'], 0.05)

    def test_damping_factor(self):
        result = engine.analyze_cable(4, 200, 14, 8)
        self.assertAlmostEqual(result['df_effective'], 4 / (0.04 + 2 * 8 * 0.008286))

    def test_damping_factor_without_cable_approaches_the_amplifier(self):
        self.assertAlmostEqual(engine.analyze_cable(8, 100, 10, 0.01)['df_effective'], 100, delta=0.1)

    def test_good_cable_is_not_flagged(self):
        result = engine.analyze_cable(8, 200, 12, 5)
        self.assertEqual((result['flagged'], result['recommended_awg'], result['recommendation']), (False, None, None))

    def test_flagged_by_loss_alone(self):
        result = engine.analyze_cable(8, 100000, 16, 18.5)
        self.assertGreater(abs(result['loss_db']), 0.5)
        self.assertTrue(result['flagged'])

    def test_flagged_by_damping_alone(self):
        result = engine.analyze_cable(8, 60, 14, 18)
        self.assertLess(abs(result['loss_db']), 0.5)
        self.assertLess(result['df_effective'], 20)
        self.assertTrue(result['flagged'])

    def test_recommendation_is_the_thinnest_that_meets_both(self):
        def good(z, damping, awg, length):
            loop = 2 * length * AWG[awg]
            return z / (8 / damping + loop) >= 20 and 20 * math.log10((z + loop) / z) <= 0.5
        met = 0
        for z in (4, 6, 8):
            for damping in (30, 60, 200, 1000):
                for length in (2, 5, 10, 18, 30, 60):
                    result = engine.analyze_cable(z, damping, 22, length)
                    fitting = [awg for awg in AWG if good(z, damping, awg, length)]
                    if result['flagged']:
                        met += bool(fitting)
                        self.assertEqual(result['recommended_awg'], max(fitting, default=10))
                        self.assertEqual(result['recommended_awg_meets_targets'], bool(fitting))
                    else:
                        self.assertIn(22, fitting)
        self.assertGreater(met, 10)

    def test_no_gauge_is_enough(self):
        result = engine.analyze_cable(4, 200, 18, 100)
        self.assertEqual((result['recommended_awg'], result['recommended_awg_meets_targets']), (10, False))
        self.assertIn('shorter run', result['recommendation'])

    def test_amplifier_with_a_low_damping_factor(self):
        result = engine.analyze_cable(8, 10, 10, 1)
        self.assertTrue(result['flagged'])
        self.assertIn('no cable corrects that', result['recommendation'])

    def test_recommendation_warns_against_boost(self):
        self.assertIn('Do not compensate', engine.analyze_cable(8, 60, 18, 18)['recommendation'])

    def test_unknown_awg(self):
        for value in (*NOT_NUMBERS, 0, 11, 13, 24, -12, 12.0):
            with self.subTest(value=str(value)[:20]):
                self.invalid('cable_awg', engine.cable_loop_resistance_ohm, value, 5)

    def test_length_validation(self):
        for value in (*NOT_NUMBERS, 0, -5, 501):
            self.invalid('cable_length_m', engine.cable_loop_resistance_ohm, 12, value)


class Current(Case):
    def test_voltage(self):
        result = engine.analyze_current(100, 15, 8)
        self.assertAlmostEqual(result['v_rms_max'], math.sqrt(800))
        self.assertAlmostEqual(result['v_peak_max'], 40)

    def test_peak_current(self):
        self.assertAlmostEqual(engine.analyze_current(150, 12, 3.1)['i_peak_a'], math.sqrt(2400) / 3.1)

    def test_margin_with_headroom(self):
        result = engine.analyze_current(100, 10, 8)
        self.assertAlmostEqual(result['current_margin_db'], 20 * math.log10(2))
        self.assertEqual(result['trim_db'], 0.0)

    def test_trim_is_the_negative_margin(self):
        result = engine.analyze_current(100, 5, 4)
        self.assertAlmostEqual(result['trim_db'], -20 * math.log10(2))
        self.assertEqual(result['trim_db'], result['current_margin_db'])

    def test_exact_limit_needs_no_trim(self):
        self.assertAlmostEqual(engine.analyze_current(100, 10, 4)['trim_db'], 0.0)

    def test_trim_is_never_positive(self):
        for amps in (0.1, 1, 5, 10, 50, 1000):
            self.assertLessEqual(engine.analyze_current(100, amps, 4)['trim_db'], 0)

    def test_trim_brings_the_current_to_the_limit(self):
        for amps in (1, 3, 6):
            report = evaluate(amp_peak_current_a=amps)
            self.assertAlmostEqual(report['current']['i_peak_after_gain_a'], amps)

    def test_parallel_doubles_the_current(self):
        one, two = evaluate(z_min_ohm=8), evaluate(z_min_ohm=8, parallel_speaker_count=2)
        self.assertAlmostEqual(two['current']['i_peak_a'], 2 * one['current']['i_peak_a'])

    def test_deeper_requested_cut_wins(self):
        self.assertEqual(evaluate(amp_peak_current_a=6, gain_db=-9)['dsp']['gain_db'], -9.0)

    def test_shallower_requested_cut_does_not_replace_the_trim(self):
        report = evaluate(amp_peak_current_a=3, gain_db=-1)
        self.assertEqual(report['dsp']['gain_db'], report['current']['trim_db'])
        self.assertLess(report['dsp']['gain_db'], -1)

    def test_validation(self):
        for value in (*NOT_NUMBERS, 0, -1):
            self.invalid('amp_rated_watts_8ohm', engine.analyze_current, value, 10, 4)
            self.invalid('amp_peak_current_a', engine.analyze_current, 100, value, 4)
            self.invalid('z_eff_min_ohm', engine.analyze_current, 100, 10, value)


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(engine.SAFE_PRESETS), SAFE)
        self.assertEqual(tuple(engine.UNSAFE_PRESETS), UNSAFE)
        self.assertEqual(tuple(engine.UNSAFE_ALIASES), ALIASES)

    def test_clean(self):
        report = engine.evaluate(CLEAN)
        self.assertEqual((report['status'], report['advisories'], report['dsp']['gain_db']), ('pass', [], 0.0))
        self.assertGreater(report['cable']['df_effective'], 50)

    def test_trimmed(self):
        report = engine.evaluate(TRIMMED)
        self.assertAlmostEqual(report['current']['i_peak_a'], 15.803, places=3)
        self.assertAlmostEqual(report['dsp']['gain_db'], 20 * math.log10(12 * 3.1 / math.sqrt(2400)))
        self.assertAlmostEqual(report['epdr']['epdr_ohm'], 2.192, places=3)
        self.assertEqual([item['code'] for item in report['advisories']], ['current_trim', 'epdr_thermal_stress'])

    def test_long_run(self):
        report = engine.evaluate(LONG)
        self.assertGreater(abs(report['cable']['loss_db']), 0.5)
        self.assertLess(report['cable']['df_effective'], 20)
        self.assertEqual((report['cable']['recommended_awg'], report['dsp']['gain_db']), (12, 0.0))
        self.assertEqual([item['code'] for item in report['advisories']], ['cable_upgrade'])

    def test_long_run_after_the_upgrade(self):
        self.assertEqual(engine.evaluate(LONG, cable_awg=12)['status'], 'pass')
        self.assertEqual(engine.evaluate(LONG, cable_awg=14)['status'], 'advisory')

    def test_parallel(self):
        report = engine.evaluate(PARALLEL)
        self.assertEqual((report['status'], report['load']['z_eff_min_ohm']), ('pass', 4.0))
        self.assertGreater(report['current']['current_margin_db'], 3)

    def test_linter_is_clean(self):
        for name in SAFE:
            with self.subTest(name=name):
                lint = lint_dsp_config(engine.evaluate(name)['camilladsp_config'])
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_linter_is_clean_with_a_port(self):
        for name in SAFE:
            for fb in (18, 24, 40, 80):
                config = engine.evaluate(name, ported=True, fb_hz=fb)['camilladsp_config']
                lint = lint_dsp_config(config, ported_sub_channels=[0, 1], port_tuning_hz=fb)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_unsafe_are_refused(self):
        for name, text in zip(UNSAFE, ('load: 2 ohm', 'gain_db: a boost', 'limiter_db')):
            self.refused(f'{name}: {text}', engine.evaluate, name)

    def test_aliases_are_refused(self):
        for name in ALIASES:
            self.refused(name, engine.evaluate, name)

    def test_unsafe_cannot_be_made_safe_by_other_values(self):
        for name in UNSAFE + ALIASES:
            self.refused(name, engine.evaluate, name, gain_db=-3, limiter_db=-3, z_min_ohm=16)

    def test_unknown(self):
        for value in ('nope', '', 1, True, ['x']):
            self.invalid('preset', engine.evaluate, value)

    def test_values_replace_those_of_the_preset(self):
        self.assertEqual(engine.evaluate(CLEAN, cable_awg=16)['cable']['cable_awg'], 16)

    def test_evaluation_changes_no_preset(self):
        before = copy.deepcopy(engine.SAFE_PRESETS)
        first = engine.evaluate(TRIMMED)
        first['camilladsp_config']['filters'].clear()
        self.assertEqual(engine.SAFE_PRESETS, before)
        self.assertTrue(engine.evaluate(TRIMMED)['camilladsp_config']['filters'])

    def test_deterministic_plain_json(self):
        for name in SAFE:
            report = engine.evaluate(name)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
            self.assertEqual(report, engine.evaluate(name))


class Config(Case):
    def test_limiter_is_last_and_gains_are_cuts(self):
        for name in SAFE:
            config = engine.evaluate(name)['camilladsp_config']
            for step in config['pipeline']:
                self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')
            self.assertLessEqual(config['filters']['amp_current_trim']['parameters']['gain'], 0)

    def test_yaml_limiter_last(self):
        for name in SAFE:
            text = engine.render_yaml(engine.evaluate(name)['camilladsp_config'])
            self.assertEqual(text.splitlines()[-1].strip(), 'names: [amp_current_trim, output_limiter]')

    def test_yaml_gains_and_limiter(self):
        for name in SAFE:
            lines = engine.render_yaml(engine.evaluate(name)['camilladsp_config']).splitlines()
            gains = [float(line.split(':')[1]) for line in lines if line.strip().startswith('gain:')]
            clips = [float(line.split(':')[1]) for line in lines if line.strip().startswith('clip_limit:')]
            self.assertEqual((len(gains), len(clips)), (1, 1))
            self.assertLessEqual(gains[0], 0)
            self.assertTrue(-12 <= clips[0] <= -0.1)

    def test_yaml_devices_are_placeholders(self):
        text = engine.render_yaml(engine.evaluate(CLEAN)['camilladsp_config'])
        self.assertIn('device: "hw:CAPTURE_PLACEHOLDER"', text)
        self.assertIn('device: "hw:PLAYBACK_PLACEHOLDER"', text)

    def test_highpass_floor(self):
        for fb, expected in ((10, 18), (24, 18), (25, 18.75), (40, 30), (80, 60)):
            report = evaluate(ported=True, fb_hz=fb)
            self.assertEqual(report['dsp']['subsonic_hpf_hz'], expected)
            parameters = report['camilladsp_config']['filters']['subsonic_highpass']['parameters']
            self.assertEqual((parameters['type'], parameters['freq']), ('Highpass', expected))

    def test_highpass_is_in_the_pipeline_before_the_limiter(self):
        config = evaluate(ported=True, fb_hz=40)['camilladsp_config']
        self.assertEqual(config['pipeline'][0]['names'], ['subsonic_highpass', 'amp_current_trim', 'output_limiter'])

    def test_no_highpass_for_a_sealed_box(self):
        self.assertNotIn('subsonic_highpass', evaluate()['camilladsp_config']['filters'])

    def test_port_needs_a_tuning_and_the_reverse(self):
        self.invalid('fb_hz: is required', evaluate, ported=True)
        self.invalid('fb_hz: needs ported', evaluate, fb_hz=40)

    def test_limiter_range(self):
        for value in (-12, -6, -0.1):
            self.assertEqual(evaluate(limiter_db=value)['dsp']['limiter_db'], value)
        for value in (-12.01, -0.09, 0, 3):
            self.refused('limiter_db', evaluate, limiter_db=value)

    def test_tampered_boost_is_refused(self):
        config = evaluate()['camilladsp_config']
        config['filters']['amp_current_trim']['parameters']['gain'] = 0.5
        self.refused('boost', engine.render_yaml, config)

    def test_tampered_limiter_is_refused(self):
        config = evaluate()['camilladsp_config']
        config['filters']['output_limiter']['parameters']['clip_limit'] = 0.0
        self.refused('limiter_db', engine.render_yaml, config)

    def test_tampered_order_is_refused(self):
        config = evaluate()['camilladsp_config']
        config['pipeline'][0]['names'].reverse()
        self.refused('last step', engine.render_yaml, config)

    def test_removed_limiter_is_refused(self):
        config = evaluate()['camilladsp_config']
        config['pipeline'][0]['names'].pop()
        self.refused('last step', engine.render_yaml, config)

    def test_not_a_configuration(self):
        for value in (None, {}, [], 'x', {'filters': {}}, {'filters': {'a': 1}, 'pipeline': []}):
            self.invalid('config', engine.render_yaml, value)


class Validation(Case):
    def test_not_numbers(self):
        for name in engine.LIMITS:
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:20]):
                    self.invalid(name, evaluate, **{'ported': True, 'fb_hz': 40, name: value})

    def test_not_positive(self):
        for name in engine.LIMITS:
            if name != 'phase_deg':
                for value in (0, -1):
                    self.invalid(name, evaluate, **{'ported': True, 'fb_hz': 40, name: value})

    def test_gain_and_limiter_not_numbers(self):
        for value in NOT_NUMBERS:
            self.invalid('gain_db', evaluate, gain_db=value)
            self.invalid('limiter_db', evaluate, limiter_db=value)

    def test_boost(self):
        for value in (0.001, 1, 12):
            self.refused('gain_db', evaluate, gain_db=value)

    def test_absurd_cut(self):
        self.invalid('gain_db', evaluate, gain_db=-61)

    def test_required(self):
        for name in engine.REQUIRED:
            values = {key: value for key, value in VALUES.items() if key != name}
            self.invalid(f'{name}: required', engine.evaluate, **values)

    def test_unknown_field(self):
        self.invalid('z_max_ohm', evaluate, z_max_ohm=8)

    def test_unsafe_switches(self):
        for name in engine.UNSAFE_FLAGS:
            self.refused(name, evaluate, **{name: True})
            self.assertTrue(evaluate(**{name: False})['ok'])

    def test_switches_must_be_booleans(self):
        for name in (*engine.UNSAFE_FLAGS, 'ported'):
            for value in (1, 0, 'true'):
                self.invalid(name, evaluate, **{name: value})

    def test_extremes_stay_finite(self):
        for side in (0, 1):
            values = {name: engine.LIMITS[name][side] for name in engine.REQUIRED if name != 'cable_awg'}
            report = evaluate(**{**values, 'z_min_ohm': 100})
            json.dumps(report, allow_nan=False)


class CommandLine(Case):
    def refused_cli(self, *args):
        result = cli(*args)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertIn('REFUSED: ', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return result.stderr

    def test_unsafe_parallel(self):
        self.assertIn('2 ohm', self.refused_cli('--preset', UNSAFE[0]))

    def test_unsafe_boost(self):
        self.assertIn('boost', self.refused_cli('--preset', UNSAFE[1]))

    def test_unsafe_limiter(self):
        self.assertIn('limiter', self.refused_cli('--preset', UNSAFE[2]))

    def test_aliases(self):
        for name in ALIASES:
            self.refused_cli('--preset', name, '--emit-yaml')

    def test_allow_overload(self):
        self.assertIn('allow_overload', self.refused_cli('--preset', CLEAN, '--allow-overload'))

    def test_allow_positive_eq(self):
        self.assertIn('allow_positive_eq', self.refused_cli('--preset', CLEAN, '--allow-positive-eq'))

    def test_bypass_limiter(self):
        self.assertIn('bypass_limiter', self.refused_cli('--preset', CLEAN, '--bypass-limiter'))

    def test_unsafe_flags_alone_and_with_every_mode(self):
        for flag in ('--allow-overload', '--allow-positive-eq', '--bypass-limiter'):
            for mode in ((), ('--all-presets',), ('--list-presets',)):
                self.refused_cli(flag, *mode)

    def test_explicit_overload(self):
        self.refused_cli(*FLAGS, '--parallel-speaker-count', '2')

    def test_boost_and_limiter_values(self):
        self.refused_cli('--preset', CLEAN, '--gain-db', '1')
        self.refused_cli('--preset', CLEAN, '--limiter-db', '0')

    def test_refusal_as_json(self):
        result = cli('--preset', UNSAFE[0], '--json')
        payload = json.loads(result.stdout)
        self.assertEqual((result.returncode, payload['ok'], payload['code']), (2, False, 'safety_refused'))

    def test_invalid_exits_with_2(self):
        for args in (('--preset', 'nope'), ('--preset', CLEAN, '--cable-awg', '13'), ('--z-min-ohm', '4'),
                     ('--preset', CLEAN, '--phase-deg', '80'), ('--preset', CLEAN, '--z-min-ohm', 'nan'),
                     ('--preset', CLEAN, '--z-min-ohm', 'x'), ('--all-presets', '--z-min-ohm', '4'),
                     ('--list-presets', '--emit-yaml'), ('--json', '--emit-yaml'), ('--allow-over',)):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()) as err:
                try:
                    status = engine.main(list(args))
                except SystemExit as stop:
                    status = stop.code
                self.assertEqual(status, 2)
                self.assertTrue(err.getvalue())

    def test_default_is_every_safe_preset(self):
        result = cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in SAFE:
            self.assertIn(name, result.stdout)
        self.assertEqual(result.stdout, cli('--all-presets').stdout)

    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual(result.returncode, 0)
        for name in SAFE + UNSAFE + ALIASES:
            self.assertIn(name, result.stdout)

    def test_list_presets_json(self):
        rows = json.loads(cli('--list-presets', '--json').stdout)
        self.assertEqual([row['name'] for row in rows if row['safe']], list(SAFE))

    def test_json(self):
        self.assertEqual(json.loads(cli('--preset', TRIMMED, '--json').stdout), engine.evaluate(TRIMMED))

    def test_all_presets_json(self):
        rows = json.loads(cli('--all-presets', '--json').stdout)
        self.assertEqual([row['preset'] for row in rows], list(SAFE))

    def test_emit_yaml(self):
        result = cli('--preset', TRIMMED, '--emit-yaml')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.split('\n', 1)[1],
                         engine.render_yaml(engine.evaluate(TRIMMED)['camilladsp_config']))

    def test_all_presets_yaml(self):
        self.assertEqual(cli('--all-presets', '--emit-yaml').stdout.count('title:'), 4)

    def test_explicit_values(self):
        result = cli(*FLAGS, '--phase-deg', '-30', '--ported', '--fb-hz', '40', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), evaluate(phase_deg=-30, ported=True, fb_hz=40))

    def test_series_flag(self):
        result = cli(*FLAGS, '--parallel-speaker-count', '2', '--wiring-mode', 'series', '--json')
        self.assertEqual(json.loads(result.stdout)['load']['z_eff_min_ohm'], 12.0)


class Repository(Case):
    def test_registered(self):
        path = str(ROOT / 'scripts' / 'run-synthetic-tests')
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', path)
        spec = importlib.util.spec_from_file_location('run_synthetic_tests', path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = writes
        self.assertIn('amp_impedance_current_engine.py', module.TESTS)

    def test_only_the_standard_library_and_the_linter(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(names, {'argparse', 'json', 'math', 'sys', 'garage_audio.dsp_linter'})

    def test_guide_has_the_table_and_the_presets(self):
        text = (ROOT / 'docs' / 'amp-impedance-current-engine.md').read_text(encoding='utf-8')
        for awg, ohm in AWG.items():
            self.assertIn(f'| {awg} | {ohm} |', text)
        for name in SAFE + UNSAFE + ALIASES:
            self.assertIn(name, text)

    def test_guide_shows_the_real_output(self):
        text = (ROOT / 'docs' / 'amp-impedance-current-engine.md').read_text(encoding='utf-8')
        for name in SAFE:
            self.assertIn(engine.format_report(engine.evaluate(name)), text)


if __name__ == '__main__':
    unittest.main()
