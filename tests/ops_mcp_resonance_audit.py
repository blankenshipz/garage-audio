"""Ops MCP audit: second-order high-pass and low-pass filters have a bounded corner resonance.

Synthetic data only; no service manager, Music Assistant or CamillaDSP is contacted.
"""
import cmath
import importlib.util
import math
import unittest
from pathlib import Path

from garage_audio.ops_mcp import safety

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

POLICY = safety.build_policy()
MISSING = object()


def audit(subtype, q=MISSING, policy=POLICY):
    params = {'type': subtype, 'freq': 80}
    if q is not MISSING:
        params['q'] = q
    return safety.audit_filter(policy, 'corner', {'type': 'Biquad', 'parameters': params}, 48000)


class ResonancePeak(unittest.TestCase):
    def test_peak_matches_the_analog_response(self):
        for q in (0.5, 0.707, 0.71, 1.0, 1.31, 1.9, 2.56, 50):
            with self.subTest(q=q):
                # |H| of a low-pass on a fine grid around the corner; 1.0 is the level at DC.
                grid = (cmath.sqrt(-1) * step / 20000 for step in range(20, 40001))
                peak = max(1.0, max(abs(1 / (s * s + s / q + 1)) for s in grid))
                self.assertAlmostEqual(safety.resonance_db(q), 20 * math.log10(peak), places=3)

    def test_huge_q_gives_a_large_finite_peak(self):
        for q in (1e6, 1e200, 1e308, 10 ** 300):
            with self.subTest(q=q):
                peak = safety.resonance_db(q)
                self.assertTrue(math.isfinite(peak))
                self.assertAlmostEqual(peak, 20 * math.log10(q), places=6)


class ResonanceAudit(unittest.TestCase):
    def test_ordinary_q_is_accepted(self):
        for subtype in ('Highpass', 'Lowpass'):
            for q in (0.5, 0.707, 0.71, 1, 1.0, 1.31, 1.9):
                with self.subTest(subtype=subtype, q=q):
                    self.assertEqual(audit(subtype, q), [])

    def test_resonant_q_is_reported(self):
        for subtype in ('Highpass', 'Lowpass'):
            for q in (2.0, 2.56, 50, 1e6, 1e308, 10 ** 300):
                with self.subTest(subtype=subtype, q=q):
                    problems = audit(subtype, q)
                    self.assertEqual(len(problems), 1)
                    self.assertTrue(problems[0].startswith(f'corner: q={q} gives a +'), problems[0])
                    self.assertTrue(problems[0].endswith(' dB resonance, above 6.0 dB'), problems[0])
        self.assertEqual(audit('Highpass', 50), ['corner: q=50 gives a +34.0 dB resonance, above 6.0 dB'])

    def test_invalid_or_missing_q_is_reported(self):
        for subtype in ('Highpass', 'Lowpass'):
            for q in (math.nan, math.inf, -math.inf, 0, 0.0, -1, '0.7', True, None, [0.7], MISSING, 10 ** 400,
                      10 ** 5000):
                with self.subTest(subtype=subtype, kind=type(q).__name__):
                    problems = audit(subtype, q)
                    self.assertEqual(len(problems), 1)
                    self.assertTrue(problems[0].startswith('corner: q='), problems[0])
                    self.assertTrue(problems[0].endswith(' is not a positive finite number'), problems[0])

    def test_bound_does_not_follow_a_tightened_boost_limit(self):
        self.assertEqual(audit('Lowpass', 1.31, safety.build_policy({'max_boost_db': 0.0})), [])

    def test_filters_without_a_q_are_unchanged(self):
        for subtype in ('HighpassFO', 'LowpassFO'):
            with self.subTest(subtype=subtype):
                self.assertEqual(audit(subtype), [])
        for subtype in safety.CROSSOVER_COMBOS:
            with self.subTest(subtype=subtype):
                definition = {'type': 'BiquadCombo', 'parameters': {'type': subtype, 'freq': 80, 'order': 8}}
                self.assertEqual(safety.audit_filter(POLICY, 'corner', definition, 48000), [])

    def test_whole_config(self):
        config = fakes.base_config()
        self.assertEqual(safety.audit_config(POLICY, config), [])
        config['filters']['sub_lowpass']['parameters']['q'] = 50
        self.assertEqual(safety.audit_config(POLICY, config),
                         ['sub_lowpass: q=50 gives a +34.0 dB resonance, above 6.0 dB'])


if __name__ == '__main__':
    unittest.main()
