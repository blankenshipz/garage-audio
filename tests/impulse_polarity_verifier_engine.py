"""Impulse polarity verifier engine. Offline and deterministic: synthetic responses only."""
import ast
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import impulse_polarity_verifier_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

DOC = ROOT / 'docs' / 'impulse-polarity-verifier-engine.md'
MODULE = 'garage_audio.impulse_polarity_verifier_engine'
SAFE = ('matched_stereo_in_phase_optimal', 'right_speaker_swapped_wires_inverted', 'asymmetric_workbench_offset_3ms',
        'two_one_ported_sub_opposed_polarity')
MATCHED, SWAPPED, OFFSET, TWO_ONE = SAFE
UNSAFE = ('unsafe_measurement_above_neg12_dbfs', 'unsafe_identify_above_neg20_dbfs', 'unsafe_negative_delay_override')
NOT_NUMBERS = (True, False, math.nan, math.inf, -math.inf, '-18', None, [1], 10 ** 400)
SafetyError, InputError = engine.ImpulsePolaritySafetyError, engine.ImpulsePolarityError


def pulse(at, sign=1, length=2048, level=0.5):
    """A short pulse with its peak at sample ``at``."""
    samples = [0.0] * length
    for index, value in enumerate((1.0, 0.6, 0.3, -0.2, -0.1)):
        if at + index < length:
            samples[at + index] = sign * level * value
    return samples


def analyze(left, right, sub=None, **values):
    return engine.analyze_impulse_polarity(left_ir=left, right_ir=right, sub_ir=sub, **values)


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = engine.main(list(args))
    return status, out.getvalue(), err.getvalue()


def run_cli(*args):
    env = {'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'PATH': os.defpath}
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=60)


def parse_yaml(text):
    """The subset of YAML that the engine writes: nested maps, lists of maps, flow lists and scalars."""
    lines = [((len(line) - len(line.lstrip())), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#')]

    def scalar(word):
        if word.startswith('[') and not word.startswith('["'):
            return [scalar(item.strip()) for item in word[1:-1].split(',')]
        try:
            return json.loads(word)
        except ValueError:
            return word

    def block(at, indent):
        if lines[at][1].startswith('- '):
            items = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                item, at = block(at, indent + 2)
                items.append(item)
            return items, at
        table = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            key, _, rest = lines[at][1].partition(':')
            if rest.strip():
                table[key], at = scalar(rest.strip()), at + 1
            else:
                table[key], at = block(at + 1, lines[at + 1][0])
        return table, at

    result, end = block(0, 0)
    assert end == len(lines), lines[end]
    return result


class PeakTests(unittest.TestCase):
    def test_exact_index_and_sign_of_a_positive_peak(self):
        self.assertEqual(engine.find_peak(pulse(77)), (77, 0.5, 1))

    def test_exact_index_and_sign_of_a_negative_peak(self):
        self.assertEqual(engine.find_peak(pulse(901, -1)), (901, -0.5, -1))

    def test_first_sample_wins_a_tie(self):
        self.assertEqual(engine.find_peak([0.0, -0.5, 0.5, 0.5]), (1, -0.5, -1))

    def test_peak_at_the_first_and_last_sample(self):
        self.assertEqual(engine.find_peak([1.0] + [0.0] * 31)[0], 0)
        self.assertEqual(engine.find_peak([0.0] * 31 + [-1.0])[0], 31)

    def test_result_has_the_peaks(self):
        result = analyze(pulse(50), pulse(60, -1), pulse(70))
        self.assertEqual((result['idx_left'], result['idx_right'], result['idx_sub']), (50, 60, 70))
        self.assertEqual(result['peak_signs'], {'left': 1, 'right': -1, 'sub': 1})
        self.assertEqual(result['peak_amplitudes'], {'left': 0.5, 'right': -0.5, 'sub': 0.5})

    def test_no_sub_gives_none(self):
        result = analyze(pulse(50), pulse(50))
        self.assertIsNone(result['idx_sub'])
        self.assertIsNone(result['sub_mains_correlation'])
        self.assertEqual(set(result['delays_ms']), {'left', 'right'})


class DelayTests(unittest.TestCase):
    def test_delta_formula(self):
        for rate in engine.SAMPLE_RATES_HZ:
            for left, right in ((10, 154), (154, 10), (5, 5)):
                self.assertAlmostEqual(engine.arrival_delta_ms(left, right, rate), (right - left) / rate * 1000)

    def test_right_later_delays_left(self):
        result = analyze(pulse(100), pulse(244))
        self.assertEqual(result['delta_ms'], 3.0)
        self.assertEqual(result['delays_ms'], {'left': 3.0, 'right': 0.0})

    def test_left_later_delays_right(self):
        result = analyze(pulse(244), pulse(100))
        self.assertEqual(result['delta_ms'], -3.0)
        self.assertEqual(result['delays_ms'], {'left': 0.0, 'right': 3.0})

    def test_equal_arrival_has_no_delay(self):
        self.assertEqual(analyze(pulse(100), pulse(100))['delays_ms'], {'left': 0.0, 'right': 0.0})

    def test_exactly_20_ms_is_accepted_at_every_rate(self):
        for rate in engine.SAMPLE_RATES_HZ:
            gap = rate // 50
            result = analyze(pulse(10), pulse(10 + gap), sample_rate_hz=rate)
            self.assertEqual(result['delays_ms'], {'left': 20.0, 'right': 0.0}, rate)

    def test_one_sample_above_20_ms_is_refused_at_every_rate(self):
        for rate in engine.SAMPLE_RATES_HZ:
            gap = rate // 50 + 1
            for left, right in ((10, 10 + gap), (10 + gap, 10)):
                with self.assertRaisesRegex(SafetyError, '20 ms'):
                    analyze(pulse(left), pulse(right), sample_rate_hz=rate)

    def test_all_three_align_to_the_latest(self):
        for order in ((100, 148, 196), (196, 100, 148), (148, 196, 100)):
            result = analyze(*map(pulse, order))
            self.assertEqual(list(result['delays_ms'].values()), [(196 - at) / 48 for at in order])

    def test_sub_spread_above_20_ms_is_refused(self):
        self.assertEqual(analyze(pulse(10), pulse(10), pulse(970))['delays_ms']['left'], 20.0)
        for sub, mains in ((971, 10), (10, 971)):
            with self.assertRaises(SafetyError):
                analyze(pulse(mains), pulse(mains), pulse(sub))

    def test_delays_are_never_negative_or_above_the_cap(self):
        for left in range(0, 960, 97):
            for right in range(0, 960, 89):
                delays = analyze(pulse(left), pulse(right))['delays_ms'].values()
                self.assertTrue(all(0.0 <= delay <= 20.0 for delay in delays))
                self.assertEqual(min(delays), 0.0)

    def test_delay_flag_only_above_a_quarter_millisecond(self):
        flag = engine.ASYMMETRIC_ARRIVAL_DELAY_APPLIED
        self.assertNotIn(flag, analyze(pulse(100), pulse(112))['flags'])       # 0.25 ms
        self.assertIn(flag, analyze(pulse(100), pulse(113))['flags'])
        self.assertIn(flag, analyze(pulse(113), pulse(100))['flags'])

    def test_small_offset_is_still_aligned(self):
        self.assertEqual(analyze(pulse(100), pulse(112))['delays_ms']['left'], 0.25)


class CorrelationTests(unittest.TestCase):
    def test_in_phase_is_plus_one(self):
        self.assertAlmostEqual(analyze(pulse(90), pulse(90))['lr_correlation'], 1.0)

    def test_inverted_is_minus_one(self):
        self.assertAlmostEqual(analyze(pulse(90), pulse(90, -1))['lr_correlation'], -1.0)

    def test_offset_is_aligned_first(self):
        self.assertAlmostEqual(analyze(pulse(90), pulse(500))['lr_correlation'], 1.0)
        self.assertAlmostEqual(analyze(pulse(500), pulse(90, -1))['lr_correlation'], -1.0)

    def test_level_does_not_matter(self):
        self.assertAlmostEqual(analyze(pulse(90), pulse(90, level=0.05))['lr_correlation'], 1.0)

    def test_align_pair_pads_with_zeros_and_keeps_the_length(self):
        left, right = engine.align_pair(pulse(40), pulse(60))
        self.assertEqual((len(left), len(right)), (2048, 2048))
        self.assertEqual(left[:60], [0.0] * 60)
        self.assertEqual(left, right)

    def test_known_value(self):
        self.assertAlmostEqual(engine.normalized_correlation([3.0, 4.0], [4.0, 3.0]), 24 / 25)

    def test_orthogonal_and_silent_are_zero(self):
        self.assertEqual(engine.normalized_correlation([1.0, 0.0], [0.0, 1.0]), 0.0)
        self.assertEqual(engine.normalized_correlation([0.0, 0.0], [0.0, 1.0]), 0.0)

    def test_always_in_range(self):
        for level in (1e-6, 0.1, 1.0, 900.0):
            value = analyze(pulse(9, level=level), pulse(300, -1, level=level))['lr_correlation']
            self.assertTrue(-1.0 <= value <= 1.0)


class MonoRatioTests(unittest.TestCase):
    def test_in_phase_is_large_and_positive(self):
        self.assertGreater(analyze(pulse(90), pulse(90))['mono_sum_vs_diff_db'], 60)

    def test_inverted_is_strongly_negative(self):
        self.assertLess(analyze(pulse(90), pulse(90, -1))['mono_sum_vs_diff_db'], -60)

    def test_formula_for_a_level_difference(self):
        # L = 2 R, so the sum is 3 R and the difference 1 R.
        self.assertAlmostEqual(engine.mono_sum_vs_diff_db([2.0, 0.0], [1.0, 0.0]), 20 * math.log10(3))

    def test_uncorrelated_is_zero(self):
        self.assertAlmostEqual(engine.mono_sum_vs_diff_db([1.0, 0.0], [0.0, 1.0]), 0.0)

    def test_is_finite_for_silence(self):
        self.assertEqual(engine.mono_sum_vs_diff_db([0.0], [0.0]), 0.0)


class PolarityTests(unittest.TestCase):
    def test_optimal(self):
        result = analyze(pulse(90), pulse(90))
        self.assertEqual(result['flags'], [engine.POLARITY_AND_TIMING_OPTIMAL,
                                           engine.MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED,
                                           engine.NON_NEGATIVE_DELAY_VERIFIED])
        self.assertEqual(result['warnings'], [])

    def test_optimal_timing_boundary(self):
        self.assertIn(engine.POLARITY_AND_TIMING_OPTIMAL, analyze(pulse(100), pulse(112))['flags'])
        self.assertNotIn(engine.POLARITY_AND_TIMING_OPTIMAL, analyze(pulse(100), pulse(113))['flags'])

    def test_the_inverted_side_is_found(self):
        for signs, name in (((1, -1), 'right'), ((-1, 1), 'left')):
            result = analyze(pulse(90, signs[0]), pulse(90, signs[1]))
            self.assertIn(engine.SINGLE_CHANNEL_INVERTED_POLARITY, result['flags'])
            self.assertEqual([key for key, value in result['inverted'].items() if value], [name])
            self.assertIn(f'{name} speaker', result['warnings'][0])
            self.assertIn('+ and -', result['warnings'][0])

    def test_inverted_and_offset_together(self):
        result = analyze(pulse(90), pulse(234, -1))
        self.assertIn(engine.SINGLE_CHANNEL_INVERTED_POLARITY, result['flags'])
        self.assertIn(engine.ASYMMETRIC_ARRIVAL_DELAY_APPLIED, result['flags'])
        self.assertEqual(result['delays_ms'], {'left': 3.0, 'right': 0.0})

    def test_absolute_inversion_inverts_both(self):
        result = analyze(pulse(90, -1), pulse(90, -1))
        self.assertIn(engine.ABSOLUTE_POLARITY_INVERTED, result['flags'])
        self.assertNotIn(engine.SINGLE_CHANNEL_INVERTED_POLARITY, result['flags'])
        self.assertNotIn(engine.POLARITY_AND_TIMING_OPTIMAL, result['flags'])
        self.assertEqual(result['inverted'], {'left': True, 'right': True})

    def test_advice_warns_against_correcting_twice(self):
        self.assertIn('not both', analyze(pulse(90), pulse(90, -1))['recommendations'][0])

    def test_unrelated_responses_are_inconclusive(self):
        left, right = [0.0] * 64, [0.0] * 64
        left[10], left[20], right[10], right[30] = 1.0, 0.9, -1.0, 0.95
        result = analyze(left, right)
        self.assertGreater(result['lr_correlation'], -0.6)
        right[40] = right[50] = 0.9
        result = analyze(left, right)
        self.assertGreater(result['lr_correlation'], -0.5)
        self.assertFalse(any(result['inverted'].values()))
        self.assertIn('Measure again', result['warnings'][0])

    def test_gain_is_always_zero(self):
        for signs in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            result = analyze(pulse(90, signs[0]), pulse(90, signs[1]))
            self.assertEqual(set(result['gains_db'].values()), {0.0})


class SubTests(unittest.TestCase):
    FLAG = engine.SUB_OPPOSED_TO_MAINS_POLARITY

    def test_opposed_sub(self):
        result = analyze(pulse(90), pulse(90), pulse(90, -1))
        self.assertAlmostEqual(result['sub_mains_correlation'], -1.0)
        self.assertIn(self.FLAG, result['flags'])
        self.assertNotIn(engine.POLARITY_AND_TIMING_OPTIMAL, result['flags'])
        self.assertEqual(result['inverted'], {'left': False, 'right': False, 'sub': True})
        self.assertIn('phase switch', result['warnings'][0])

    def test_matched_sub(self):
        result = analyze(pulse(90), pulse(90), pulse(90))
        self.assertAlmostEqual(result['sub_mains_correlation'], 1.0)
        self.assertNotIn(self.FLAG, result['flags'])
        self.assertIn(engine.POLARITY_AND_TIMING_OPTIMAL, result['flags'])

    def test_sub_is_aligned_before_the_comparison(self):
        for at in (20, 90, 600):
            self.assertAlmostEqual(analyze(pulse(90), pulse(90), pulse(at, -1))['sub_mains_correlation'], -1.0)

    def test_sub_with_one_inverted_main(self):
        """L + R as measured would cancel; after the correction the good sub stays as it is."""
        result = analyze(pulse(90), pulse(90, -1), pulse(90))
        self.assertAlmostEqual(result['sub_mains_correlation'], 1.0)
        self.assertEqual(result['inverted'], {'left': False, 'right': True, 'sub': False})

    def test_everything_inverted_inverts_all_three(self):
        result = analyze(pulse(90, -1), pulse(90, -1), pulse(90, -1))
        self.assertEqual(set(result['inverted'].values()), {True})

    def test_good_sub_with_both_mains_inverted_is_kept(self):
        result = analyze(pulse(90, -1), pulse(90, -1), pulse(90))
        self.assertEqual(result['inverted'], {'left': True, 'right': True, 'sub': False})

    def test_corrections_always_end_in_one_polarity(self):
        for case in range(8):
            signs = [1 if case >> bit & 1 else -1 for bit in range(3)]
            inverted = analyze(*(pulse(90, sign) for sign in signs))['inverted'].values()
            self.assertEqual({sign * (-1 if flip else 1) for sign, flip in zip(signs, inverted)}, {1}, signs)


class RefusalTests(unittest.TestCase):
    def refused(self, pattern, preset=MATCHED, **values):
        with self.assertRaisesRegex(SafetyError, pattern):
            engine.analyze_impulse_polarity(preset, **values)
        with self.assertRaises(SafetyError):
            engine.build_camilladsp_config(preset, **values)

    def test_measurement_ceiling(self):
        engine.analyze_impulse_polarity(MATCHED, measurement_level_dbfs=-12.0)
        for level in (-11.999, -6, 0, 3.0):
            self.refused('measurement_level_dbfs', measurement_level_dbfs=level)

    def test_identify_ceiling(self):
        engine.analyze_impulse_polarity(MATCHED, identify_level_dbfs=-20.0)
        for level in (-19.999, -12, 0):
            self.refused('identify_level_dbfs', identify_level_dbfs=level)

    def test_limiter_range(self):
        for level in (-12.0, -12, -0.1):
            engine.analyze_impulse_polarity(MATCHED, limiter_db=level)
        for level in (-12.001, -0.099, 0, 1.0):
            self.refused('limiter_db', limiter_db=level)

    def test_negative_delay_request(self):
        self.refused('allow_negative_delay', allow_negative_delay=True)

    def test_positive_gain_request(self):
        self.refused('allow_positive_gain_compensation', allow_positive_gain_compensation=True)

    def test_sample_rates(self):
        for rate in (0, 8000, 44099, 88200, 192000, 48000.0, '48000', True, None, math.nan):
            self.refused('sample_rate_hz', sample_rate_hz=rate)

    def test_empty_and_missing_responses(self):
        self.refused('left_ir', left_ir=[])
        with self.assertRaisesRegex(SafetyError, 'left_ir'):
            engine.analyze_impulse_polarity()

    def test_silent_responses(self):
        for name in ('left_ir', 'right_ir', 'sub_ir'):
            self.refused(f'{name}: is silent', **{name: [0.0] * 2048})

    def test_mismatched_lengths(self):
        for name in ('right_ir', 'sub_ir'):
            self.refused('lengths must be equal', **{name: pulse(9, length=2047)})

    def test_length_limits(self):
        for length in (32, 4096):
            self.assertEqual(analyze(pulse(5, length=length), pulse(5, length=length))['inputs']['ir_samples'], length)
        for length in (1, 31, 4097):
            self.refused('32 to 4096', left_ir=pulse(0, length=length), right_ir=pulse(0, length=length))

    def test_bad_samples(self):
        for bad in (*NOT_NUMBERS, 1e200):
            samples = pulse(9)
            samples[500] = bad
            self.refused(r'right_ir\[500\]', right_ir=samples)

    def test_ported_subsonic_floor_by_tuning(self):
        for fb, floor in ((20, 18.0), (24, 18.0), (32, 24.0), (40, 30.0)):
            self.assertEqual(engine.subsonic_floor_hz(fb), floor)
            values = {'enclosure_type': 'ported', 'fb_hz': fb}
            result = engine.analyze_impulse_polarity(MATCHED, subsonic_hpf_hz=floor, **values)
            self.assertEqual(result['inputs']['subsonic_hpf_hz'], floor)
            self.refused('subsonic_hpf_hz', subsonic_hpf_hz=floor - 0.01, **values)

    def test_safety_error_is_an_input_error(self):
        self.assertTrue(issubclass(SafetyError, InputError) and issubclass(InputError, ValueError))


class ValidationTests(unittest.TestCase):
    def test_levels_must_be_numbers(self):
        for name in ('measurement_level_dbfs', 'identify_level_dbfs', 'limiter_db'):
            for bad in NOT_NUMBERS:
                with self.subTest(name=name, bad=str(bad)[:9]), self.assertRaisesRegex(InputError, name):
                    engine.analyze_impulse_polarity(MATCHED, **{name: bad})

    def test_enclosure_frequencies_must_be_numbers(self):
        for bad in NOT_NUMBERS:
            if bad is None:
                continue
            with self.assertRaisesRegex(InputError, 'fb_hz'):
                engine.analyze_impulse_polarity(MATCHED, enclosure_type='ported', fb_hz=bad)
            with self.assertRaisesRegex(InputError, 'subsonic_hpf_hz'):
                engine.analyze_impulse_polarity(MATCHED, subsonic_hpf_hz=bad)

    def test_unknown_enclosure(self):
        for bad in ('horn', 'PORTED', '', True, 1, ['ported']):
            with self.assertRaisesRegex(InputError, 'enclosure_type'):
                engine.analyze_impulse_polarity(MATCHED, enclosure_type=bad)

    def test_ported_needs_a_tuning(self):
        with self.assertRaisesRegex(InputError, 'fb_hz: is required'):
            engine.analyze_impulse_polarity(MATCHED, enclosure_type='ported')

    def test_tuning_without_a_port(self):
        with self.assertRaisesRegex(InputError, 'fb_hz'):
            engine.analyze_impulse_polarity(MATCHED, enclosure_type='sealed', fb_hz=30)

    def test_default_high_pass(self):
        self.assertEqual(engine.analyze_impulse_polarity(MATCHED)['inputs']['subsonic_hpf_hz'], 20.0)
        ported = engine.analyze_impulse_polarity(MATCHED, enclosure_type='ported', fb_hz=40)
        self.assertEqual(ported['inputs']['subsonic_hpf_hz'], 30.0)

    def test_overrides_must_be_booleans(self):
        for name in ('allow_negative_delay', 'allow_positive_gain_compensation'):
            for bad in (1, 0, 'true', None):
                with self.assertRaisesRegex(InputError, name):
                    engine.analyze_impulse_polarity(MATCHED, **{name: bad})

    def test_unknown_field_and_preset(self):
        with self.assertRaisesRegex(InputError, 'boost'):
            engine.analyze_impulse_polarity(MATCHED, boost=3)
        for bad in ('nope', 3, ['x']):
            with self.assertRaisesRegex(InputError, 'preset'):
                engine.analyze_impulse_polarity(bad)

    def test_responses_must_be_lists(self):
        for bad in ('0' * 64, 5, {}, b'0' * 64):
            with self.assertRaisesRegex(InputError, 'left_ir'):
                analyze(bad, pulse(9))

    def test_inputs_are_not_changed(self):
        left, right = pulse(90), pulse(200, -1)
        before = copy.deepcopy((left, right))
        analyze(left, right)
        self.assertEqual((left, right), before)


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)
        self.assertEqual(engine.SAFE_PRESETS, SAFE)

    def test_matched(self):
        result = engine.analyze_impulse_polarity(MATCHED)
        self.assertIn(engine.POLARITY_AND_TIMING_OPTIMAL, result['flags'])
        self.assertAlmostEqual(result['lr_correlation'], 1.0)

    def test_swapped(self):
        result = engine.analyze_impulse_polarity(SWAPPED)
        self.assertIn(engine.SINGLE_CHANNEL_INVERTED_POLARITY, result['flags'])
        self.assertAlmostEqual(result['lr_correlation'], -1.0)
        self.assertEqual(result['inverted'], {'left': False, 'right': True})

    def test_offset_at_every_rate(self):
        for rate in engine.SAMPLE_RATES_HZ:
            result = engine.analyze_impulse_polarity(OFFSET, sample_rate_hz=rate)
            self.assertAlmostEqual(result['delays_ms']['left'], 3.0, delta=1000 / rate)
            self.assertEqual(result['delays_ms']['right'], 0.0)
            self.assertIn(engine.ASYMMETRIC_ARRIVAL_DELAY_APPLIED, result['flags'])
        self.assertEqual(engine.analyze_impulse_polarity(OFFSET)['delays_ms']['left'], 3.0)

    def test_two_one(self):
        result = engine.analyze_impulse_polarity(TWO_ONE)
        self.assertIn(engine.SUB_OPPOSED_TO_MAINS_POLARITY, result['flags'])
        self.assertLess(result['sub_mains_correlation'], -0.3)
        self.assertEqual(result['delays_ms'], {'left': 2.0, 'right': 2.0, 'sub': 0.0})

    def test_unsafe(self):
        for name in UNSAFE:
            with self.assertRaises(SafetyError):
                engine.analyze_impulse_polarity(name)

    def test_repeatable(self):
        for name in SAFE:
            self.assertEqual(engine.analyze_impulse_polarity(name), engine.analyze_impulse_polarity(name))

    def test_verified_flags_and_lint_summary(self):
        for name in SAFE:
            result = engine.analyze_impulse_polarity(name)
            self.assertIn(engine.MEASUREMENT_AND_IDENTIFY_CEILINGS_VERIFIED, result['flags'])
            self.assertIn(engine.NON_NEGATIVE_DELAY_VERIFIED, result['flags'])
            self.assertEqual(result['safety']['dsp_lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})


class CamillaDspTests(unittest.TestCase):
    def test_emitted_yaml_lints_clean(self):
        for name in SAFE:
            for rate in engine.SAMPLE_RATES_HZ:
                config = parse_yaml(engine.emit_camilladsp_yaml(name, sample_rate_hz=rate))
                options = {'ported_sub_channels': [2], 'port_tuning_hz': 32.0} if name == TWO_ONE else {}
                lint = lint_dsp_config(config, **options)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []), name)
                self.assertEqual(config['devices']['samplerate'], rate)

    def test_yaml_is_the_configuration(self):
        for name in SAFE:
            self.assertEqual(parse_yaml(engine.emit_camilladsp_yaml(name)), engine.build_camilladsp_config(name))

    def test_delay_gain_and_limiter_values(self):
        for name in SAFE:
            for item in parse_yaml(engine.emit_camilladsp_yaml(name))['filters'].values():
                values = item['parameters']
                if item['type'] == 'Delay':
                    self.assertTrue(0.0 <= values['delay'] <= 20.0)
                elif item['type'] == 'Gain':
                    self.assertEqual(values['gain'], 0.0)
                elif item['type'] == 'Limiter':
                    self.assertTrue(-12.0 <= values['clip_limit'] <= -0.1)

    def test_limiter_is_last_and_highpass_first_on_every_channel(self):
        for name in SAFE:
            config = engine.build_camilladsp_config(name)
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertEqual(sorted(sum((step['channels'] for step in steps), [])),
                             list(range(config['devices']['playback']['channels'])))
            for step in steps:
                self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')
                self.assertEqual(step['names'][0], 'subsonic_highpass')
            self.assertEqual(config['pipeline'][-1]['type'], 'Filter')

    def test_corrections_reach_the_filters(self):
        filters = engine.build_camilladsp_config(SWAPPED)['filters']
        self.assertTrue(filters['right_polarity']['parameters']['inverted'])
        self.assertFalse(filters['left_polarity']['parameters']['inverted'])
        self.assertEqual(engine.build_camilladsp_config(OFFSET)['filters']['left_delay']['parameters']['delay'], 3.0)
        filters = engine.build_camilladsp_config(TWO_ONE)['filters']
        self.assertTrue(filters['sub_polarity']['parameters']['inverted'])
        self.assertEqual(filters['subsonic_highpass']['parameters']['freq'], 27.0)

    def test_ported_mains(self):
        config = engine.build_camilladsp_config(MATCHED, enclosure_type='ported', fb_hz=40)
        lint = lint_dsp_config(config, ported_sub_channels=[0, 1], port_tuning_hz=40)
        self.assertEqual((lint['violations'], lint['warnings']), ([], []))

    def test_tampered_configuration_is_refused(self):
        def change(filter_name, key, value):
            config = engine.build_camilladsp_config(OFFSET)
            config['filters'][filter_name]['parameters'][key] = value
            return config
        no_limiter = engine.build_camilladsp_config(OFFSET)
        no_limiter['pipeline'][0]['names'].pop()
        early_limiter = engine.build_camilladsp_config(OFFSET)
        early_limiter['pipeline'][0]['names'].reverse()
        for config in (change('left_polarity', 'gain', 0.1), change('left_delay', 'delay', -0.1),
                       change('left_delay', 'delay', 20.1), change('left_delay', 'unit', 'us'),
                       change('output_limiter', 'clip_limit', 0.0), no_limiter, early_limiter):
            with self.assertRaises(SafetyError):
                engine.render_yaml(config)

    def test_something_else_is_not_rendered(self):
        for bad in (None, {}, [], {'filters': {}}):
            with self.assertRaises(InputError):
                engine.render_yaml(bad)


class CommandLineTests(unittest.TestCase):
    def test_default_evaluates_every_safe_preset(self):
        done = run_cli()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual([line for line in done.stdout.splitlines() if line and line[0] != ' '], list(SAFE))

    def test_unsafe_presets_exit_2(self):
        for name, word in zip(UNSAFE, ('measurement_level_dbfs', 'identify_level_dbfs', 'allow_negative_delay')):
            done = run_cli('--preset', name)
            self.assertEqual((done.returncode, done.stdout), (2, ''), name)
            self.assertIn(f'safety refusal: {word}', done.stderr)
            self.assertNotIn('Traceback', done.stderr)

    def test_unsafe_options_exit_2(self):
        for args in (('--measurement-level', '-11.9'), ('--identify-level', '-19.9'), ('--limiter', '0'),
                     ('--limiter', '-13'), ('--sample-rate', '22050'), ('--allow-negative-delay',),
                     ('--allow-positive-gain-compensation',), ('--measurement-level', 'nan'),
                     ('--enclosure', 'ported', '--fb', '40', '--subsonic-hpf', '29')):
            done = run_cli('--preset', MATCHED, *args)
            self.assertEqual((done.returncode, done.stdout), (2, ''), args)
            self.assertIn('safety refusal' if 'nan' not in args else 'error', done.stderr)

    def test_refusals_hold_for_every_output(self):
        for output in ('--json', '--emit-yaml'):
            status, out, _ = run_main('--preset', UNSAFE[0], output)
            self.assertEqual((status, out), (2, ''))

    def test_json(self):
        done = run_cli('--preset', SWAPPED, '--json')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout), engine.analyze_impulse_polarity(SWAPPED))

    def test_json_of_all(self):
        status, out, _ = run_main('--json')
        self.assertEqual(status, 0)
        self.assertEqual([item['preset'] for item in json.loads(out)['presets']], list(SAFE))

    def test_list_presets(self):
        status, out, _ = run_main('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(SAFE + UNSAFE)))
        rows = json.loads(run_main('--list-presets', '--json')[1])
        self.assertEqual([row['name'] for row in rows if row['safe']], list(SAFE))

    def test_emit_yaml(self):
        done = run_cli('--preset', TWO_ONE, '--emit-yaml')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(parse_yaml(done.stdout), engine.build_camilladsp_config(TWO_ONE))

    def test_emit_yaml_of_all(self):
        status, out, _ = run_main('--emit-yaml')
        self.assertEqual((status, len(re.findall('^---$', out, re.M))), (0, len(SAFE)))

    def test_options_reach_the_engine(self):
        status, out, _ = run_main('--preset', MATCHED, '--json', '--sample-rate', '96000', '--measurement-level', '-30',
                                  '--identify-level', '-40', '--limiter', '-3', '--enclosure', 'ported', '--fb', '40',
                                  '--subsonic-hpf', '31')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['inputs'], {
            'sample_rate_hz': 96000, 'measurement_level_dbfs': -30.0, 'identify_level_dbfs': -40.0, 'limiter_db': -3.0,
            'enclosure_type': 'ported', 'fb_hz': 40.0, 'subsonic_hpf_hz': 31.0, 'ir_samples': 2048})

    def test_sealed_override_of_a_ported_preset(self):
        status, out, _ = run_main('--preset', TWO_ONE, '--enclosure', 'sealed', '--json')
        self.assertEqual((status, json.loads(out)['inputs']['fb_hz']), (0, None))

    def test_usage_errors(self):
        for args in (('--nope',), ('--preset', 'nope'), ('--json', '--emit-yaml'), ('--fb', 'x')):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        path = str(ROOT / 'scripts' / 'run-synthetic-tests')
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', path)
        spec = importlib.util.spec_from_file_location('run_synthetic_tests', path, loader=loader)
        runner = importlib.util.module_from_spec(spec)
        written, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(runner)
        finally:
            sys.dont_write_bytecode = written
        self.assertIn('impulse_polarity_verifier_engine.py', runner.TESTS)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(found), 4)
        for code, command, shown in found:
            words = shlex.split(command)
            self.assertEqual(words[:3], ['python3', '-m', MODULE])
            status, out, err = run_main(*words[3:])
            self.assertEqual((status, (out + err).strip()), (int(code), shown.strip()), command)

    def test_python_example_in_the_guide_runs(self):
        code, = re.findall(r'```python\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, 'guide', 'exec'), {'left_ir': pulse(90), 'right_ir': pulse(234, -1)})
        self.assertIn('SINGLE_CHANNEL_INVERTED_POLARITY', out.getvalue())


if __name__ == '__main__':
    unittest.main()
