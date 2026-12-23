"""Ops MCP audit: second-order high-pass and low-pass filters have a bounded corner resonance.

Synthetic data only; no service manager, Music Assistant or CamillaDSP is contacted.
"""
import cmath
import copy
import importlib.util
import math
import unittest
from pathlib import Path

from garage_audio.ops_mcp import safety, tools
from garage_audio.ops_mcp.errors import SafetyError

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


class ResonanceWritePath(unittest.TestCase):
    VIOLATION = 'corner: q=50 gives a +34.0 dB resonance, above 6.0 dB'

    def config(self, q):
        """The base configuration with a second-order high-pass on the left main."""
        config = fakes.base_config()
        config['filters']['corner'] = {'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': 80, 'q': q}}
        config['pipeline'][1]['names'].append('corner')
        return config

    def harness(self, live):
        return fakes.Harness(self, {'allow_write': True}, camilla=fakes.FakeCamilla(live))

    def save(self, h, config):
        return h.ctx.backups.save({'tool': 'synthetic', 'reason': 'x', 'volume_db': -20.0, 'mute': True,
                                   'config': config})['id']

    def test_restore_refuses_a_resonant_filter_even_if_already_live(self):
        for case, live in (('new', fakes.base_config()), ('already live', self.config(50))):
            with self.subTest(case=case):
                h = self.harness(live)
                backup_id = self.save(h, self.config(50))
                with self.assertRaises(SafetyError) as caught:
                    tools.call(h.ctx, 'dsp_restore_backup', {'backup_id': backup_id, 'restore_volume': True})
                self.assertIn('cannot bound', caught.exception.message)
                self.assertEqual(caught.exception.details['violations'], [self.VIOLATION])
                self.assertEqual(h.camilla.config, live)
                self.assertNotIn('set_config', h.camilla.events)
                self.assertNotIn(('set_volume', -20.0), h.camilla.events)
                self.assertNotIn(('set_mute', True), h.camilla.events)
                self.assertEqual(h.ctx.backups.list(), [backup_id])  # no new backup written

    def test_get_config_lists_a_live_resonant_filter(self):
        h = self.harness(self.config(50))
        self.assertEqual(tools.call(h.ctx, 'dsp_get_config', {})['limit_violations'], [self.VIOLATION])

    def test_unrelated_peq_change_works_beside_a_live_resonant_filter(self):
        live = self.config(50)
        h = self.harness(live)
        result = tools.call(h.ctx, 'dsp_update_peq', {'filter': 'peq_left_1', 'gain': -4})
        self.assertTrue(result['ok'])
        self.assertEqual(result['preexisting_limit_violations'], [self.VIOLATION])
        expected = copy.deepcopy(live)
        expected['filters']['peq_left_1']['parameters']['gain'] = -4
        self.assertEqual(h.camilla.config, expected)

    def test_restore_accepts_an_ordinary_pass_filter(self):
        h = self.harness(fakes.base_config())
        target = self.config(0.707)
        backup_id = self.save(h, target)
        result = tools.call(h.ctx, 'dsp_restore_backup', {'backup_id': backup_id})
        self.assertTrue(result['ok'])
        self.assertEqual(result['changed_filters'], ['corner'])
        self.assertEqual(h.camilla.config, target)
        self.assertEqual(len(h.ctx.backups.list()), 2)  # the replaced configuration was saved


if __name__ == '__main__':
    unittest.main()
