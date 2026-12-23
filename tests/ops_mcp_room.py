"""Ops MCP room correction: REW import, target comparison, cut-biased PEQ, alignment, YAML preview, apply.

Synthetic measurements only (generated responses written in REW's text export format).
"""
import collections
import copy
import importlib.util
import json
import random
import unittest
from pathlib import Path

from garage_audio.ops_mcp import backups, measure, room, safety, tools
from garage_audio.ops_mcp.errors import OpsError, SafetyError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

# Two room-mode peaks and a null in the bass region, plus a treble wiggle outside the default range.
MODES = fakes.synthetic_response(peaks=[(45.0, 9.0, 0.12), (110.0, 6.0, 0.15), (4000.0, 6.0, 0.3)],
                                 dips=[(75.0, 12.0, 0.08)])


def imported(h, points=MODES, channel='left', **extra):
    return tools.call(h.ctx, 'room_import_measurement', {'text': fakes.rew_export(points), 'channel': channel,
                                                         **extra})


FIT = dict(smoothing=1 / 6, tolerance=1.0, min_gain=-15.0, q_min=0.3, q_max=10.0, fs=48000)
MODE_42 = [(42.0, 8.0, 0.12)]     # one +8 dB room mode
MODE_120 = [(120.0, 8.0, 0.12)]


def fit(points, kind='main', f_lo=25.0, f_hi=300.0, target=None, max_filters=6, max_boost=0.0, **kw):
    """room.propose the way propose_peq drives it: passband reference, range clipped to the passband."""
    target = target or {}
    reference = room.reference_level(points, target, kind)
    f_lo, f_hi = max(f_lo, points[0][0]), min(f_hi, points[-1][0])
    pass_lo, pass_hi = room.passband_limits(points, target, kind)
    guard = {'low': pass_lo > f_lo, 'high': pass_hi < f_hi}
    result = room.propose(points, f_lo=max(f_lo, pass_lo), f_hi=min(f_hi, pass_hi), target=target,
                          max_filters=max_filters, max_boost=max_boost, offset=reference['level_db'],
                          edge_guard=guard, **{**FIT, **kw})
    return {**result, 'range': (max(f_lo, pass_lo), min(f_hi, pass_hi)), 'guard': guard}


class Import(unittest.TestCase):
    def test_import_and_list(self):
        h = fakes.Harness(self)
        result = imported(h, label='seat 1', distance_m=3.2)
        self.assertEqual(result['points'], len(MODES))
        self.assertAlmostEqual(result['freq_range_hz'][0], 15.0, places=2)
        self.assertEqual(len(result['sha256']), 64)
        listed = tools.call(h.ctx, 'room_list_measurements', {})['measurements']
        self.assertEqual([m['id'] for m in listed], [result['measurement_id']])
        self.assertEqual(listed[0]['label'], 'seat 1')
        self.assertEqual(listed[0]['distance_m'], 3.2)

    def test_bad_exports_rejected(self):
        h = fakes.Harness(self)
        for text in ('hello world\n', '* only a header\n', '100 abc 0\n200 def 0\n'):
            with self.subTest(text=text), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, 'room_import_measurement', {'text': text, 'channel': 'left'})
            self.assertEqual(caught.exception.code, 'measurement_invalid')
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_import_measurement', {'text': fakes.rew_export(MODES), 'channel': 'centre'})
        self.assertEqual(caught.exception.code, 'invalid_argument')
        self.assertEqual(tools.call(h.ctx, 'room_list_measurements', {})['measurements'], [])


class Compare(unittest.TestCase):
    def test_peaks_positive_dips_negative(self):
        h = fakes.Harness(self)
        mid = imported(h)['measurement_id']
        result = tools.call(h.ctx, 'room_compare_to_target', {'measurement_id': mid})
        self.assertEqual(result['range_hz'], [25.0, 300.0])
        curve = {round(p['freq_hz']): p['deviation_db'] for p in result['curve']}
        near = lambda f: curve[min(curve, key=lambda x: abs(x - f))]  # noqa: E731
        self.assertGreater(near(45), 4)
        self.assertLess(near(75), -4)
        self.assertLess(abs(near(200)), 1.5)
        self.assertEqual(len(result['largest_deviations']), 5)

    def test_absolute_curves_and_plot_metadata(self):
        h = fakes.Harness(self)
        mid = imported(h)['measurement_id']
        cases = (({}, 'flat'), ({'tilt_db_per_octave': -0.5}, 'tilt'), ({'bass_shelf_db': 4.0}, 'bass_shelf'),
                 ({'tilt_db_per_octave': -0.5, 'bass_shelf_db': 4.0, 'bass_shelf_hz': 80.0}, 'tilt+bass_shelf'))
        for target, name in cases:
            with self.subTest(target=name):
                result = tools.call(h.ctx, 'room_compare_to_target', {
                    'measurement_id': mid, 'target': target, 'smoothing_octaves': 1 / 3})
                self.assertEqual(result['target_name'], name)
                self.assertTrue(result['target_description'])
                self.assertEqual(result['smoothing_octaves'], 1 / 3)
                self.assertEqual(result['grid_points_per_octave'], 12)
                self.assertTrue(result['curve_units'])
                self.assertEqual(len(result['curve']), len(result['target_curve']))
                self.assertEqual(len(result['curve']), len(result['measured_curve']))
                for d, t, m in zip(result['curve'], result['target_curve'], result['measured_curve']):
                    self.assertEqual({d['freq_hz']}, {t['freq_hz'], m['freq_hz']})
                    self.assertAlmostEqual(m['measured_db'] - t['target_db'], d['deviation_db'], delta=0.021)
                    # The grid frequency is rounded in the result, so allow for it here.
                    self.assertAlmostEqual(t['target_db'], result['reference_offset_db']
                                           + room.target_db(t['freq_hz'], **result['target']), delta=0.05)

    def test_out_of_range_measurement(self):
        h = fakes.Harness(self)
        mid = imported(h, fakes.synthetic_response(f_lo=1000.0))['measurement_id']
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_compare_to_target', {'measurement_id': mid})
        self.assertEqual(caught.exception.code, 'measurement_range')


class ProposeMath(unittest.TestCase):
    def test_cut_only_default(self):
        result = fit(MODES, max_filters=6, max_boost=0.0)
        self.assertTrue(result['filters'])
        self.assertLessEqual(len(result['filters']), 6)
        for item in result['filters']:
            self.assertLess(item['gain'], 0)
            self.assertGreaterEqual(item['gain'], -15.0)
            self.assertTrue(25.0 <= item['freq'] <= 300.0)
            self.assertTrue(0.3 <= item['q'] <= 10.0)
        self.assertLess(result['rms_deviation_after_db'], result['rms_deviation_before_db'])
        self.assertLess(result['max_peak_after_db'], result['max_peak_before_db'])
        # The 4 kHz bump is outside the correction range and must not be touched.
        self.assertFalse(any(item['freq'] > 300 for item in result['filters']))
        # The null at 75 Hz is never boosted in cut-only mode.
        self.assertFalse(any(item['gain'] > 0 for item in result['filters']))

    def test_filter_count_bound(self):
        for count in (1, 2, 3):
            result = fit(MODES, max_filters=count, max_boost=0.0)
            self.assertLessEqual(len(result['filters']), count)

    def test_boost_is_capped_and_half_the_dip(self):
        dip_only = fakes.synthetic_response(dips=[(80.0, 10.0, 0.3)])
        result = fit(dip_only, max_filters=4, max_boost=2.0)
        boosts = [item['gain'] for item in result['filters'] if item['gain'] > 0]
        self.assertTrue(boosts)
        self.assertTrue(all(b <= 2.0 for b in boosts))
        none = fit(dip_only, max_filters=4, max_boost=0.0)
        self.assertFalse(any(item['gain'] > 0 for item in none['filters']))

    def test_deep_peak_limited_by_min_gain(self):
        spike = fakes.synthetic_response(peaks=[(50.0, 30.0, 0.2)])
        result = fit(spike, max_filters=3, max_boost=0.0)
        self.assertTrue(all(item['gain'] >= -15.0 for item in result['filters']))

    def test_flat_response_needs_nothing(self):
        flat = fakes.synthetic_response()
        result = fit(flat, max_filters=6, max_boost=3.0)
        self.assertEqual(result['filters'], [])

    def test_grid_endpoints_exact(self):
        grid = room.log_grid(25.0, 300.0)
        self.assertEqual((grid[0], grid[-1]), (25.0, 300.0))
        self.assertTrue(all(a < b for a, b in zip(grid, grid[1:])))

    def test_peaking_response_matches_gain_at_centre(self):
        self.assertAlmostEqual(room.peaking_db(100.0, 100.0, 2.0, -6.0, 48000), -6.0, places=3)
        self.assertAlmostEqual(room.peaking_db(10000.0, 100.0, 2.0, -6.0, 48000), 0.0, places=1)


class LevelReference(unittest.TestCase):
    """The 0 dB reference comes from the passband, so a crossover roll-off inside the fit range is not a peak."""

    HP_MAIN = fakes.highpassed_main()                       # flat, LR4 high-pass 80 Hz, 20 Hz-20 kHz
    LP_SUBS = {'20-200 Hz': fakes.lowpassed_sub(), '20 Hz-20 kHz': fakes.lowpassed_sub(f_hi=20000.0)}

    def test_reference_methods(self):
        main = room.reference_level(self.HP_MAIN, {}, 'main')
        self.assertEqual(main['method'], 'passband_200_2000')
        self.assertAlmostEqual(main['level_db'], 75.0, delta=0.1)
        self.assertTrue(200.0 <= main['band_hz'][0] < main['band_hz'][1] <= 2000.0)
        for label, points in self.LP_SUBS.items():
            with self.subTest(sweep=label):
                sub = room.reference_level(points, {}, 'sub')
                self.assertEqual(sub['method'], 'plateau')
                self.assertAlmostEqual(sub['level_db'], 75.0, delta=0.5)
                self.assertLess(sub['band_hz'][1], 80.0)
        # A main that was only measured in the bass has no 200-2000 Hz band: plateau.
        bass_only = room.reference_level(fakes.highpassed_main(f_hi=500.0), {}, 'main')
        self.assertEqual(bass_only['method'], 'plateau')
        self.assertAlmostEqual(bass_only['level_db'], 75.0, delta=0.5)
        # The reference follows the target: a tilted response against the same tilt is level again.
        tilt = {'tilt_db_per_octave': -1.0}
        tilted = [(f, db + room.target_db(f, **tilt)) for f, db in fakes.synthetic_response(f_lo=20.0)]
        self.assertAlmostEqual(room.reference_level(tilted, tilt, 'main')['level_db'], 75.0, delta=0.01)

    def test_passband_limits(self):
        lo, hi = room.passband_limits(self.HP_MAIN, {}, 'main')
        self.assertTrue(70.0 < lo < 100.0, lo)
        self.assertEqual(hi, self.HP_MAIN[-1][0])
        for label, points in self.LP_SUBS.items():
            with self.subTest(sweep=label):
                lo, hi = room.passband_limits(points, {}, 'sub')
                self.assertAlmostEqual(lo, 20.0, delta=0.1)
                self.assertTrue(65.0 < hi < 90.0, hi)
        flat = fakes.synthetic_response(f_lo=20.0)
        lo, hi = room.passband_limits(flat, {}, 'main')
        self.assertAlmostEqual(lo, 20.0, delta=0.1)
        self.assertEqual(hi, flat[-1][0])
        # A wide, deep null is bridged (the response recovers below it); a roll-off is not.
        null = fakes.synthetic_response(dips=[(80.0, 10.0, 0.3)], f_lo=20.0)
        self.assertAlmostEqual(room.passband_limits(null, {}, 'main')[0], 20.0, delta=0.1)

    def test_flat_highpassed_main_needs_no_filters(self):
        result = fit(self.HP_MAIN)
        self.assertEqual(result['filters'], [])
        self.assertEqual(result['guard'], {'low': True, 'high': False})
        self.assertTrue(70.0 < result['range'][0] < 100.0)
        self.assertEqual(result['range'][1], 300.0)
        self.assertLess(result['max_peak_before_db'], 0.5)   # nothing in the flat part reads as a peak

    def test_flat_lowpassed_sub_needs_no_filters(self):
        for label, points in self.LP_SUBS.items():
            with self.subTest(sweep=label):
                result = fit(points, kind='sub')
                self.assertEqual(result['filters'], [])
                self.assertEqual(result['guard'], {'low': False, 'high': True})
                self.assertEqual(result['range'][0], 25.0)
                self.assertTrue(65.0 < result['range'][1] < 90.0)
                self.assertLess(result['max_peak_before_db'], 0.5)

    def test_flat_plus_one_mode_gives_exactly_one_filter(self):
        cases = {'full range': (fakes.synthetic_response(peaks=MODE_42, f_lo=20.0), 'main', 42.0),
                 'high-passed main': (fakes.highpassed_main(peaks=MODE_120), 'main', 120.0),
                 'low-passed sub': (fakes.lowpassed_sub(peaks=MODE_42), 'sub', 42.0),
                 'low-passed sub, full sweep': (fakes.lowpassed_sub(peaks=MODE_42, f_hi=20000.0), 'sub', 42.0)}
        for label, (points, kind, mode_hz) in cases.items():
            for max_boost in (0.0, 3.0):
                with self.subTest(case=label, max_boost=max_boost):
                    filters = fit(points, kind=kind, max_boost=max_boost)['filters']
                    self.assertEqual(len(filters), 1, filters)
                    self.assertAlmostEqual(filters[0]['freq'], mode_hz, delta=mode_hz * 0.05)
                    self.assertTrue(-8.5 <= filters[0]['gain'] <= -5.0, filters)

    def test_rolloff_is_never_boosted(self):
        cases = {'high-passed main': (self.HP_MAIN, 'main'),
                 'high-passed main, bass-only sweep': (fakes.highpassed_main(f_hi=500.0), 'main'),
                 **{f'low-passed sub {label}': (points, 'sub') for label, points in self.LP_SUBS.items()}}
        for label, (points, kind) in cases.items():
            with self.subTest(case=label):
                result = fit(points, kind=kind, max_boost=3.0)
                self.assertFalse([item for item in result['filters'] if item['gain'] > 0], result['filters'])
        # Without the edge guard the same fit does boost the roll-off: the guard is what prevents it.
        lo, _hi = room.passband_limits(self.HP_MAIN, {}, 'main')
        unguarded = room.propose(self.HP_MAIN, f_lo=lo, f_hi=300.0, target={}, max_filters=6, max_boost=3.0,
                                 offset=75.0, **FIT)
        self.assertTrue(any(item['gain'] > 0 for item in unguarded['filters']))

    def test_edge_guard_keeps_filters_off_a_clipped_edge(self):
        # A peak right at a clipped edge: no filter centre within 1/6 octave of that edge.
        points = fakes.synthetic_response(peaks=[(100.0, 8.0, 0.1)], f_lo=20.0)
        kw = dict(f_lo=100.0, f_hi=300.0, target={}, max_filters=6, max_boost=0.0, offset=75.0, **FIT)
        self.assertAlmostEqual(room.propose(points, **kw)['filters'][0]['freq'], 100.0, delta=1.0)
        guarded = room.propose(points, edge_guard={'low': True, 'high': False}, **kw)
        self.assertTrue(all(item['freq'] >= 100.0 * 2 ** (1 / 6) for item in guarded['filters']), guarded['filters'])
        # A real dip well inside the range is still boostable next to a clipped edge elsewhere.
        dip = fakes.highpassed_main(dips=[(200.0, 10.0, 0.2)])
        boosts = [item for item in fit(dip, max_boost=2.0)['filters'] if item['gain'] > 0]
        self.assertTrue(boosts)
        self.assertTrue(all(150.0 < item['freq'] < 260.0 and item['gain'] <= 2.0 for item in boosts), boosts)

    def test_compare_to_target_flat_highpassed_main(self):
        h = fakes.Harness(self)
        mid = imported(h, self.HP_MAIN)['measurement_id']
        result = tools.call(h.ctx, 'room_compare_to_target', {'measurement_id': mid})
        self.assertEqual(result['reference_method'], 'passband_200_2000')
        self.assertAlmostEqual(result['reference_offset_db'], 75.0, delta=0.1)
        self.assertEqual(result['range_clipped'], {'low': True, 'high': False})
        self.assertTrue(70.0 < result['range_hz'][0] < 100.0)
        # The flat part is at 0 dB: nothing reads as a peak (the old in-range median made it +4.7 dB).
        self.assertFalse([p for p in result['curve'] if p['deviation_db'] > 1.0])
        # Above the crossover region the comparison is flat.
        flat = tools.call(h.ctx, 'room_compare_to_target', {'measurement_id': mid, 'freq_min_hz': 160.0,
                                                            'freq_max_hz': 20000.0})
        self.assertEqual(flat['range_clipped'], {'low': False, 'high': False})
        self.assertLess(flat['rms_deviation_db'], 0.5)
        self.assertFalse([p for p in flat['curve'] if abs(p['deviation_db']) > 1.0])

    def test_propose_peq_tool_reports_reference_and_clipping(self):
        h = fakes.Harness(self)
        main = imported(h, fakes.highpassed_main(peaks=MODE_120))['measurement_id']
        result = tools.call(h.ctx, 'room_propose_peq', {'measurement_id': main})
        self.assertEqual(result['reference_method'], 'passband_200_2000')
        self.assertEqual(result['settings']['range_clipped'], {'low': True, 'high': False})
        self.assertEqual(len(result['filters']), 1)
        sub = imported(h, fakes.lowpassed_sub(peaks=MODE_42), channel='sub')['measurement_id']
        result = tools.call(h.ctx, 'room_propose_peq', {'measurement_id': sub})
        self.assertEqual(result['reference_method'], 'plateau')
        self.assertLess(result['reference_band_hz'][1], 80.0)
        self.assertEqual(result['settings']['range_clipped'], {'low': False, 'high': True})
        self.assertEqual(len(result['filters']), 1)
        self.assertAlmostEqual(result['filters'][0]['freq'], 42.0, delta=2.0)
        stored = room.proposals(h.ctx).get(result['proposal_id'])
        self.assertEqual(stored['reference_method'], 'plateau')
        # A range that lies entirely in the roll-off is refused instead of fitted.
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_propose_peq', {'measurement_id': sub, 'freq_min_hz': 120.0})
        self.assertEqual(caught.exception.code, 'measurement_range')


class ProposeTool(unittest.TestCase):
    def test_propose_peq_tool_and_caps(self):
        h = fakes.Harness(self)
        mid = imported(h)['measurement_id']
        result = tools.call(h.ctx, 'room_propose_peq', {'measurement_id': mid})
        self.assertEqual(result['channel'], 'left')
        self.assertEqual(result['settings']['max_boost'], 0.0)
        self.assertTrue(all(item['gain'] <= 0 for item in result['filters']))
        self.assertLessEqual(len(result['filters']), 6)
        for args, code in (({'max_boost_db': 1}, 'safety_limit'), ({'max_filters': 7}, 'safety_limit'),
                           ({'max_filters': 11}, 'invalid_argument'), ({'max_boost_db': 7}, 'invalid_argument'),
                           ({'freq_min_hz': 10}, 'invalid_argument')):
            with self.subTest(args=args), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, 'room_propose_peq', {'measurement_id': mid, **args})
            self.assertEqual(caught.exception.code, code)
        # Nothing touched CamillaDSP.
        self.assertEqual(h.camilla.events, [])

    def test_operator_allowed_boost_needs_require_approval(self):
        boost, dip = {'room_correction': {'max_boost_db': 2.0}}, fakes.synthetic_response(dips=[(80.0, 10.0, 0.3)])
        direct = fakes.Harness(self, boost)
        self.assertEqual((direct.config.room['max_boost_db'], direct.config.policy.max_boost_db), (0.0, 0.0))
        mid = imported(direct, dip)['measurement_id']
        with self.assertRaises(SafetyError):
            tools.call(direct.ctx, 'room_propose_peq', {'measurement_id': mid, 'max_boost_db': 1.5})
        h = fakes.Harness(self, {**boost, 'require_approval': True})
        mid = imported(h, dip)['measurement_id']
        result = tools.call(h.ctx, 'room_propose_peq', {'measurement_id': mid, 'max_boost_db': 1.5})
        self.assertTrue(any(item['gain'] > 0 for item in result['filters']))
        self.assertTrue(all(item['gain'] <= 1.5 for item in result['filters']))

    def test_alignment(self):
        result = room.alignment(distances_m={'left': 3.0, 'right': 3.0, 'sub': 1.5})
        self.assertEqual(result['delay_method'], 'distances')
        self.assertEqual(result['delay_ms']['left'], 0.0)
        self.assertAlmostEqual(result['delay_ms']['sub'], 1.5 / safety.SPEED_OF_SOUND_M_S * 1000, places=3)
        preferred = room.alignment(distances_m={'left': 3.0, 'sub': 1.5},
                                   impulse_peaks_ms={'left': 10.0, 'right': 10.2, 'sub': 6.0},
                                   levels_db={'left': 80.0, 'right': 79.0, 'sub': 85.0})
        self.assertEqual(preferred['delay_method'], 'impulse_peaks')
        self.assertEqual(preferred['delay_ms'], {'left': 0.2, 'right': 0.0, 'sub': 4.2})
        self.assertEqual(preferred['gain_db'], {'left': -1.0, 'right': 0.0, 'sub': -6.0})
        self.assertTrue(all(v >= 0 for v in preferred['delay_ms'].values()))
        self.assertTrue(all(v <= 0 for v in preferred['gain_db'].values()))

    def test_alignment_tool_limits(self):
        h = fakes.Harness(self)
        ok = tools.call(h.ctx, 'room_propose_alignment', {'impulse_peaks_ms': {'left': 9.0, 'sub': 5.0}})
        self.assertEqual(ok['delay_ms'], {'left': 0.0, 'sub': 4.0})
        for args in ({'distances_m': {'left': 12.0, 'sub': 1.0}},       # 32 ms > 20 ms default delay cap
                     {'levels_db': {'left': 40.0, 'sub': 90.0}}):       # -50 dB trim < -40 dB default floor
            with self.subTest(args=args), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, 'room_propose_alignment', args)
            self.assertEqual(caught.exception.code, 'safety_limit')
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_propose_alignment', {})
        self.assertEqual(caught.exception.code, 'invalid_argument')
        with self.assertRaises(OpsError):
            tools.call(h.ctx, 'room_propose_alignment', {'distances_m': {'left': 3.0}})   # needs two channels


class WorkerMode(unittest.TestCase):
    """Step 6: with a device worker the fit stays inside what the worker accepts (audio_config.EQ_LIMITS)."""

    def test_propose_is_cut_only_and_capped_at_the_worker_limits(self):
        from garage_audio import audio_config
        h = fakes.Harness(self, {'allow_write': True, 'room_correction': {'max_boost_db': 3.0, 'max_filters': 8}},
                          worker=fakes.FakeWorker(), approvals=())
        points = fakes.synthetic_response(peaks=[(35.0 + 14.0 * i, 15.0, 0.05) for i in range(9)],
                                          dips=[(160.0, 9.0, 0.2)])
        measurement = imported(h, points)['measurement_id']
        proposed = tools.call(h.ctx, 'room_propose_peq', {'measurement_id': measurement})
        limits = audio_config.EQ_LIMITS
        self.assertTrue(proposed['filters'])
        self.assertLessEqual(len(proposed['filters']), limits['max_filters'])
        for item in proposed['filters']:
            self.assertTrue(limits['gain'][0] <= item['gain'] <= 0.0, item)
            self.assertTrue(limits['q'][0] <= item['q'] <= limits['q'][1], item)
        self.assertEqual(proposed['settings']['max_boost'], 0.0)
        for args in ({'max_boost_db': 1.0}, {'max_filters': limits['max_filters'] + 1}):
            with self.subTest(args=args), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, 'room_propose_peq', {'measurement_id': measurement, **args})
            self.assertEqual(caught.exception.code, 'safety_limit')
        # An imported curve was not played by the worker: good for looking, not for applying.
        self.assertFalse(proposed['fitting_basis']['ok'])
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_apply_correction', {'proposal_id': proposed['proposal_id']})
        self.assertEqual(caught.exception.code, 'verification_only_measurement')
        self.assertEqual(h.camilla.events, [])


class PreviewAndApply(unittest.TestCase):
    def proposal(self, h, channel='left', **args):
        mid = imported(h, channel=channel)['measurement_id']
        return tools.call(h.ctx, 'room_propose_peq', {'measurement_id': mid, **args})

    def test_yaml_preview(self):
        h = fakes.Harness(self)
        prop = self.proposal(h)
        preview = tools.call(h.ctx, 'room_preview_yaml', {'proposal_id': prop['proposal_id']})
        text = preview['yaml']
        self.assertIn('filters:', text)
        self.assertIn('ops_rc_left_0:', text)
        self.assertIn('type: Biquad', text)
        self.assertIn('type: Peaking', text)
        self.assertIn('channels:\n      - 0\n', text)
        self.assertEqual(preview['unmapped_channels'], [])
        self.assertEqual(room.to_yaml({'a': {'b': [1, 'x y'], 'c': True, 'd': None, 'e': {}}}),
                         'a:\n  b:\n    - 1\n    - "x y"\n  c: true\n  d: null\n  e: {}')

    @unittest.skipUnless(importlib.util.find_spec('yaml'), 'PyYAML not installed in this interpreter')
    def test_yaml_preview_parses_back(self):
        import yaml
        h = fakes.Harness(self)
        prop = self.proposal(h)
        text = tools.call(h.ctx, 'room_preview_yaml', {'proposal_id': prop['proposal_id']})['yaml']
        parsed = yaml.safe_load(text)
        self.assertEqual(parsed, room._fragment(h.ctx, room.proposals(h.ctx).get(prop['proposal_id'])))

    def test_preview_reports_unmapped_channel(self):
        h = fakes.Harness(self, {'camilladsp': {'channels': {'left': 0, 'right': 1}}})
        prop = self.proposal(h, channel='sub')
        preview = tools.call(h.ctx, 'room_preview_yaml', {'proposal_id': prop['proposal_id']})
        self.assertEqual(preview['unmapped_channels'], ['sub'])

    def test_apply_replaces_earlier_correction(self):
        h = fakes.Harness(self, {'allow_write': True})
        first = self.proposal(h)
        applied = tools.call(h.ctx, 'room_apply_correction', {'proposal_id': first['proposal_id']})
        names = sorted(n for n in h.camilla.config['filters'] if n.startswith('ops_rc_left_'))
        self.assertEqual(len(names), len(first['filters']))
        self.assertTrue(applied['readback_verified'])
        step = [s for s in h.camilla.config['pipeline'] if 'ops_rc_left_0' in (s.get('names') or [])]
        self.assertEqual(len(step), 1)
        self.assertEqual(step[0]['channels'], [0])
        self.assertEqual(h.camilla.config['filters']['peq_left_1'], fakes.base_config()['filters']['peq_left_1'])
        second = self.proposal(h, max_filters=1)
        tools.call(h.ctx, 'room_apply_correction', {'proposal_id': second['proposal_id']})
        names = sorted(n for n in h.camilla.config['filters'] if n.startswith('ops_rc_left_'))
        self.assertEqual(names, ['ops_rc_left_0'])
        pipeline_names = [n for s in h.camilla.config['pipeline'] for n in (s.get('names') or [])]
        self.assertEqual([n for n in pipeline_names if n.startswith('ops_rc_left_')], ['ops_rc_left_0'])
        # Rolling back the second apply restores the first correction exactly.
        backup_id = tools.call(h.ctx, 'dsp_list_backups', {})['backups'][0]['id']
        tools.call(h.ctx, 'dsp_restore_backup', {'backup_id': backup_id})
        self.assertEqual(len([n for n in h.camilla.config['filters'] if n.startswith('ops_rc_left_')]),
                         len(first['filters']))

    def test_apply_alignment(self):
        h = fakes.Harness(self, {'allow_write': True})
        prop = tools.call(h.ctx, 'room_propose_alignment', {'impulse_peaks_ms': {'left': 9.0, 'right': 9.0, 'sub': 5.0},
                                                            'levels_db': {'left': 80.0, 'right': 80.0, 'sub': 83.0}})
        tools.call(h.ctx, 'room_apply_correction', {'proposal_id': prop['proposal_id']})
        filters = h.camilla.config['filters']
        self.assertEqual(filters['ops_left_delay']['parameters']['delay'], 0.0)
        self.assertEqual(filters['ops_sub_delay']['parameters']['delay'], 4.0)
        self.assertEqual(filters['ops_sub_gain']['parameters']['gain'], -3.0)

    def test_apply_is_write_gated(self):
        h = fakes.Harness(self, fakes.READ_ONLY)
        prop = self.proposal(h)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_apply_correction', {'proposal_id': prop['proposal_id']})
        self.assertEqual(caught.exception.code, 'write_disabled')
        self.assertEqual(h.camilla.events, [])

    def test_tampered_proposal_is_revalidated(self):
        h = fakes.Harness(self, {'allow_write': True})
        prop = self.proposal(h)
        path = h.state_dir / room.PROPOSAL_DIR / f"{prop['proposal_id']}.json"
        record = json.loads(path.read_text())
        record['filters'][0]['gain'] = 4.0
        record['settings']['max_boost'] = 6.0
        backups.atomic_write_json(path, record)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_apply_correction', {'proposal_id': prop['proposal_id']})
        self.assertEqual(caught.exception.code, 'safety_limit')
        record['filters'][0]['gain'] = -3.0
        record['filters'][0]['freq'] = 10.0
        backups.atomic_write_json(path, record)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_apply_correction', {'proposal_id': prop['proposal_id']})
        self.assertEqual(caught.exception.code, 'safety_limit')
        self.assertNotIn('set_config', h.camilla.events)
        self.assertFalse((h.state_dir / 'dsp-backups').exists())

    def test_not_found_proposal(self):
        h = fakes.Harness(self, {'allow_write': True})
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_apply_correction', {'proposal_id': '20261122T100000.000000Z-0123abcd'})
        self.assertEqual(caught.exception.code, 'not_found')


def stored(h, channel='left', points=None, **extra):
    """A history record as measure_sweep stores it (with the ``worker`` info in worker mode)."""
    info = None
    if h.worker is not None:
        info = {'run_id': '0' * 32, 'config_revision': h.worker.revision, 'correction': 'none',
                'program_sha256': '0' * 64, 'basis_sha256': measure.worker_basis(h.worker.configuration)}
    points = [{'frequency_hz': f, 'db': d} for f, d in points or fakes.synthetic_response(peaks=[(63.0, 9.0, 0.15)])]
    return h.ctx.history.save({'kind': 'measurement', 'channel': channel, 'label': 'synthetic', 'worker': info,
                               'points': points, **extra})['id']


class LossyWorker(fakes.FakeWorker):
    """Loses the reply to an apply (before or after the worker acted on it), and optionally the read-back."""

    def __init__(self, applies, readback=True, **kwargs):
        super().__init__(**kwargs)
        self.applies, self.readback, self.lost = applies, readback, False

    def call(self, operation, args=None):
        if operation in ('audio.config.apply', 'audio.config.apply_direct'):
            if self.applies:
                super().call(operation, args)
            else:
                self.calls.append(operation)
            self.lost = True
        elif not (self.lost and operation == 'audio.config.get' and not self.readback):
            return super().call(operation, args)
        else:
            self.calls.append(operation)
        raise OpsError('worker_unavailable', 'the device worker could not be reached', cause='no_reply',
                       operation=operation)


class BasisAndOutcome(unittest.TestCase):
    """Proposals say what they rest on; an apply says what really happened."""

    def harness(self, worker=None, approvals=None):
        return fakes.Harness(self, {'allow_write': True}, worker=worker, approvals=approvals)

    def propose(self, h, ident, **args):
        return tools.call(h.ctx, 'room_propose_peq', {'measurement_id': ident, 'channel': 'left', **args})

    def apply(self, h, proposed):
        return tools.call(h.ctx, 'room_apply_correction', {'proposal_id': proposed['proposal_id']})

    def test_next_step_matches_the_approval_setting(self):
        direct = self.harness(fakes.FakeWorker())
        proposed = self.propose(direct, stored(direct))
        self.assertTrue(proposed['fitting_basis']['ok'])
        for word in ('human', 'approved'):
            self.assertNotIn(word, proposed['next'])
        for text in ('at once', 'stays', 'room_revert_correction', 'stops playback', 'press Play again'):
            self.assertIn(text, proposed['next'])
        self.assertNotIn('human', json.dumps(self.apply(direct, proposed)))
        reviewed = self.harness(fakes.FakeWorker(), approvals=())
        proposed = self.propose(reviewed, stored(reviewed))
        self.assertIn('only after a human approved the exact proposal', proposed['next'])
        self.assertEqual(self.apply(reviewed, proposed)['status'], 'awaiting_human_approval')

    def test_redo_measurement_warns_but_can_be_applied(self):
        for mode, worker in (('legacy', None), ('worker', fakes.FakeWorker)):
            for basis in ('direct', 'average', 'nested average'):
                with self.subTest(mode=mode, basis=basis):
                    h = self.harness(worker and worker())
                    ident = bad = stored(h, quality='redo')
                    if basis != 'direct':
                        ident = stored(h, worker=None, inputs=[stored(h, quality='ok'), bad])
                    if basis == 'nested average':
                        ident = stored(h, worker=None, inputs=[ident, stored(h, quality='ok')])
                    proposed = self.propose(h, ident)
                    self.assertTrue(proposed['filters'])
                    self.assertEqual(proposed['basis_quality'], 'redo')
                    self.assertEqual([(w['code'], w['measurement_id']) for w in proposed['warnings']],
                                     [('measurement_failed_quality', bad)])
                    self.assertTrue(proposed['next'].startswith(proposed['warnings'][0]['message']))
                    self.assertIn('failed its quality check', proposed['next'])
                    self.assertIn('easure again first', proposed['next'])
                    applied = self.apply(h, proposed)
                    self.assertTrue(applied['ok'])
                    self.assertEqual(applied['warnings'], proposed['warnings'])
                    if worker:
                        self.assertEqual(applied['status'], 'applied')
                        self.assertTrue(h.worker.configuration['correction']['left'])
                    else:
                        self.assertIn('ops_rc_left_0', h.camilla.config['filters'])

    def test_other_grades_and_missing_inputs(self):
        for mode, worker in (('legacy', None), ('worker', fakes.FakeWorker)):
            with self.subTest(mode=mode):
                h = self.harness(worker and worker())
                good = self.propose(h, stored(h, quality='ok'))
                self.assertEqual((good['basis_quality'], good['warnings']), ('ok', []))
                warned = self.propose(h, stored(h, quality='warn'))
                self.assertEqual((warned['basis_quality'], [w['code'] for w in warned['warnings']]),
                                 ('warn', ['measurement_quality_warning']))
                self.assertEqual(warned['next'], good['next'])
                self.assertEqual(self.apply(h, warned)['warnings'], warned['warnings'])
                rew = self.propose(h, imported(h)['measurement_id'])
                self.assertEqual((rew['basis_quality'], rew['warnings']), (None, []))
                gone = '20261122T100000.000000Z-0123abcd'
                partial = self.propose(h, stored(h, worker=None, inputs=[stored(h, quality='ok'), gone]))
                self.assertEqual((partial['basis_quality'], [(w['code'], w['measurement_id'])
                                                             for w in partial['warnings']]),
                                 (None, [('measurement_input_missing', gone)]))

    def test_alignment_on_failed_sweeps_has_low_confidence(self):
        def sweep(h, channel, arrival, quality):
            return stored(h, channel, quality=quality, ops_delays_ms={'left': 0.0, 'right': 0.0, 'sub': 0.0},
                          timing={'timing_source': 'loopback', 'timing_confidence': 'high', 'arrival_ms': arrival})
        for mode, worker in (('legacy', None), ('worker', fakes.FakeWorker)):
            for quality, confidence in (('redo', 'low'), ('warn', 'high'), ('ok', 'high')):
                with self.subTest(mode=mode, quality=quality):
                    h = self.harness(worker and worker())
                    ids = [sweep(h, 'left', 9.0, 'ok'), sweep(h, 'sub', 3.0, quality)]
                    proposed = tools.call(h.ctx, 'room_propose_alignment', {'measurement_ids': ids})
                    self.assertEqual(proposed['delay_ms'], {'left': 0.0, 'sub': 6.0})
                    self.assertEqual(proposed['timing']['timing_confidence'], confidence)
                    self.assertEqual(proposed['basis_quality'], quality)
                    self.assertEqual([w['measurement_id'] for w in proposed['warnings']],
                                     [] if quality == 'ok' else ids[1:])
                    self.assertNotIn('acoustic reference', proposed['note'])
                    self.assertEqual(proposed['note'].startswith(f'measurement {ids[1]} failed its quality check'),
                                     quality == 'redo')
                    applied = self.apply(h, proposed)
                    self.assertTrue(applied['ok'])
                    self.assertEqual(applied['warnings'], proposed['warnings'])

    def test_lost_apply_reply_is_read_back(self):
        for approvals, operation in ((None, 'audio.config.apply_direct'), ((), 'audio.config.apply')):
            with self.subTest(operation=operation):
                worker = LossyWorker(applies=True)
                h = self.harness(worker, approvals)
                before = json.loads(json.dumps(worker.configuration))
                proposed = self.propose(h, stored(h))
                if approvals is not None:       # the approval names the worker's id of exactly this change
                    spec, _notes = room._worker_spec(h.ctx, room.proposals(h.ctx).get(proposed['proposal_id']),
                                                     worker._get())
                    worker.approve(worker.call('audio.config.propose', {'configuration': spec})['proposal_id'])
                applied = self.apply(h, proposed)
                self.assertEqual((applied['ok'], applied['status'], applied['config_revision']), (True, 'applied', 2))
                self.assertIn('reply', applied['notes'][-1])
                self.assertIn('lost', applied['notes'][-1])
                self.assertEqual(applied['trial_expires_in_seconds'], None if approvals is None else 600.0)
                self.assertEqual(worker.calls.count(operation), 1)
                self.assertEqual(worker.calls[-2:], [operation, 'audio.config.get'])
                tools.call(h.ctx, 'room_revert_correction', {'proposal_id': applied['worker_proposal_id']})
                self.assertEqual(worker.configuration, before)
        for label, applies, readback in (('not applied', False, True), ('read-back fails', False, False),
                                         ('applied, read-back fails', True, False)):
            with self.subTest(case=label):
                worker = LossyWorker(applies=applies, readback=readback)
                h = self.harness(worker)
                proposed = self.propose(h, stored(h))
                with self.assertRaises(OpsError) as caught:
                    self.apply(h, proposed)
                error = caught.exception
                self.assertEqual((error.code, error.details['outcome']), ('worker_unavailable', 'unknown'))
                self.assertIn('unknown', error.message)
                self.assertIn('tuning_status', error.message)
                self.assertIn(error.details['worker_proposal_id'], worker.proposals)
                self.assertEqual(error.details['config_revision_before'], 1)
                self.assertEqual(worker.calls[-2:], ['audio.config.apply_direct', 'audio.config.get'])
                self.assertEqual(worker.calls.count('audio.config.apply_direct'), 1)
                if applies:
                    tools.call(h.ctx, 'room_revert_correction', {'proposal_id': error.details['worker_proposal_id']})
                    self.assertFalse((worker.configuration.get('correction') or {}).get('left'))
        worker = fakes.FakeWorker()
        worker.hardware_apply = False
        h = self.harness(worker)
        proposed = self.propose(h, stored(h))
        with self.assertRaises(OpsError) as caught:
            self.apply(h, proposed)
        self.assertEqual(caught.exception.code, 'hardware_apply_disabled')
        self.assertEqual(worker.calls[-1], 'audio.config.apply_direct')      # a refusal is an answer: no extra read

    def test_legacy_apply_names_replaced_filters(self):
        h = self.harness()
        first = self.apply(h, self.propose(h, stored(h)))
        self.assertEqual(first['replaced_filters'], [])
        self.assertNotIn('note', first)
        active = {n: f['parameters'] for n, f in h.camilla.config['filters'].items() if n.startswith('ops_rc_left_')}
        self.assertTrue(active)
        empty = self.propose(h, stored(h, points=fakes.synthetic_response()))   # swept through the correction
        self.assertEqual(empty['filters'], [])
        second = self.apply(h, empty)
        self.assertTrue(second['ok'])
        self.assertEqual({f['name']: f['parameters'] for f in second['replaced_filters']}, active)
        self.assertIn('only what they left over', second['note'])
        self.assertIn(second['backup_id'], second['note'])
        self.assertFalse([n for n in h.camilla.config['filters'] if n.startswith('ops_rc_left_')])


class DamagedRecords(unittest.TestCase):
    """A damaged measurement or proposal is refused by name: never ``internal``, never half applied."""

    MODES = (('legacy', None), ('worker', fakes.FakeWorker))
    PEQ = {'kind': 'peq', 'channel': 'left', 'settings': {'max_boost': 0.0}, 'warnings': [],
           'filters': [{'freq': 63.0, 'q': 4.0, 'gain': -6.0}, {'freq': 120.0, 'q': 3.0, 'gain': -2.5}]}
    ALIGNMENT = {'kind': 'alignment', 'delay_ms': {'left': 0.0, 'sub': 4.0}, 'gain_db': {'left': 0.0, 'sub': -3.0},
                 'warnings': []}

    def harness(self, worker):
        return fakes.Harness(self, {'allow_write': True}, worker=worker and worker())

    def refused(self, h, tool, code, **args):
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        return caught.exception

    @staticmethod
    def writes(h):
        """Everything sent so far that could change the sound."""
        return (h.camilla.events.count('set_config'),
                [c for c in h.worker.calls if c.startswith('audio.config.apply')] if h.worker else [])

    def test_damaged_points_are_unreadable(self):
        good = [{'frequency_hz': f, 'db': d} for f, d in fakes.synthetic_response(peaks=[(63.0, 9.0, 0.15)])]
        at = 7

        def point(**change):
            return good[:at] + [{**good[at], **change}] + good[at + 1:]
        cases = {'a string point': good[:at] + ['x'] + good[at + 1:], 'a null point': good[:at] + [None] + good[at + 1:],
                 'a list point': good[:at] + [[20.0, 80.0]] + good[at + 1:],
                 'no frequency': good[:at] + [{'db': 80.0}] + good[at + 1:],
                 'no level': good[:at] + [{'frequency_hz': good[at]['frequency_hz']}] + good[at + 1:],
                 'zero frequency': point(frequency_hz=0), 'negative frequency': point(frequency_hz=-20.0),
                 'equal frequency': point(frequency_hz=good[at - 1]['frequency_hz']),
                 'decreasing frequency': point(frequency_hz=good[at - 2]['frequency_hz'])}
        for label, value in (('string', '80'), ('null', None), ('boolean', True), ('NaN', float('nan')),
                             ('Infinity', float('inf')), ('-Infinity', float('-inf')), ('huge integer', 10 ** 400)):
            cases[f'{label} frequency'] = point(frequency_hz=value)
            cases[f'{label} level'] = point(db=value)
        h = self.harness(None)
        intact = [stored(h, label='first')]
        damaged = {label: h.ctx.history.save({'kind': 'measurement', 'channel': 'left', 'points': points})['id']
                   for label, points in cases.items()}
        short = {label: h.ctx.history.save({'kind': 'measurement', 'channel': 'left', 'points': points})['id']
                 for label, points in (('none', None), ('empty', []), ('one', good[:1]), ('object', {'a': 1}))}
        torn = h.ctx.history.save({'kind': 'measurement'})['id']
        (h.ctx.history.directory / f'{torn}.json').write_text('{"id": ')
        intact.append(stored(h, label='last'))
        for label, ident in {**damaged, **short}.items():
            for tool in ('room_compare_to_target', 'room_propose_peq'):
                with self.subTest(case=label, tool=tool):
                    error = self.refused(h, tool, 'unreadable', measurement_id=ident)
                    self.assertIn(ident, error.message)
                    if label in damaged:
                        self.assertIn(f'point {at} ', error.message)
                        self.assertEqual(error.details['index'], at)
        self.assertEqual(room.proposals(h.ctx).list(), [])
        rows = {row['id']: row for row in tools.call(h.ctx, 'room_list_measurements', {})['measurements']}
        self.assertEqual(set(rows), {*damaged.values(), *short.values(), torn, *intact})
        for ident in (*damaged.values(), *short.values(), torn):
            self.assertEqual(set(rows[ident]), {'id', 'error'})
            self.assertEqual(rows[ident]['error']['code'], 'unreadable')
        for ident, label in zip(intact, ('first', 'last')):
            self.assertEqual((rows[ident]['label'], rows[ident]['points'], rows[ident]['freq_range_hz']),
                             (label, len(good), [good[0]['frequency_hz'], good[-1]['frequency_hz']]))

    def test_damaged_proposals_are_refused_by_name(self):
        def without(base, *names):
            return {k: v for k, v in base.items() if k not in names}
        cut = self.PEQ['filters'][0]
        cases = [('kind', without(self.PEQ, 'kind')), ('kind', {**self.PEQ, 'kind': ['peq']}),
                 ('kind', {**self.ALIGNMENT, 'kind': 'other'}),
                 ('channel', without(self.PEQ, 'channel')), ('channel', {**self.PEQ, 'channel': ['left']}),
                 ('channel', {**self.PEQ, 'channel': 'sum'}),
                 ('filters', without(self.PEQ, 'filters')), ('filters', {**self.PEQ, 'filters': None}),
                 ('filters', {**self.PEQ, 'filters': {'0': cut}}),
                 ('settings', {**self.PEQ, 'settings': None}), ('settings', {**self.PEQ, 'settings': {'max_boost': '0'}}),
                 ('warnings', {**self.PEQ, 'warnings': 'none'}), ('warnings', {**self.ALIGNMENT, 'warnings': [1]}),
                 ('delay_ms', without(self.ALIGNMENT, 'delay_ms')), ('gain_db', without(self.ALIGNMENT, 'gain_db')),
                 ('delay_ms', {**self.ALIGNMENT, 'delay_ms': [4.0]}), ('gain_db', {**self.ALIGNMENT, 'gain_db': None}),
                 ('delay_ms', {**self.ALIGNMENT, 'delay_ms': {'left': True}}),
                 ('gain_db', {**self.ALIGNMENT, 'gain_db': {'sub': float('nan')}}),
                 ('delay_ms', {**self.ALIGNMENT, 'delay_ms': {'roof': 1.0}}),
                 ('neither', {**self.ALIGNMENT, 'delay_ms': {}, 'gain_db': {}}), ('delay_ms', {'kind': 'alignment'})]
        cases += [('filter 1', {**self.PEQ, 'filters': [cut, item]}) for item in (
            None, 'x', {}, without(cut, 'q'), {**cut, 'gain': '-3'}, {**cut, 'gain': False}, {**cut, 'freq': float('inf')},
            {**cut, 'extra': {}}, {**cut, 'type': None}, {**cut, 'type': 'Notch'})]
        for mode, worker in self.MODES:
            h = self.harness(worker)
            ident = stored(h)
            for name, record in cases:
                saved = room.proposals(h.ctx).save({'measurement_id': ident, **record})['id']
                for tool in ('room_preview_yaml', 'room_apply_correction'):
                    with self.subTest(mode=mode, tool=tool, name=name, record=record):
                        error = self.refused(h, tool, 'unreadable', proposal_id=saved)
                        self.assertIn(name, error.message)
                        self.assertIn(saved, error.message)
            if worker:      # the worker path checks the sweep behind a PEQ proposal, so it needs the id
                saved = room.proposals(h.ctx).save(self.PEQ)['id']
                self.assertIn('measurement_id', self.refused(h, 'room_apply_correction', 'unreadable',
                                                             proposal_id=saved).message)
                self.assertEqual(h.worker.calls, [])
            self.assertEqual(self.writes(h), (0, []))
            for record in (self.PEQ, {**self.PEQ, 'filters': []}, without(self.PEQ, 'settings', 'warnings'),
                           self.ALIGNMENT, {**self.ALIGNMENT, 'delay_ms': {}}):
                with self.subTest(mode=mode, valid=record):
                    saved = room.proposals(h.ctx).save({'measurement_id': ident, **record})['id']
                    tools.call(h.ctx, 'room_preview_yaml', {'proposal_id': saved})
                    self.assertTrue(tools.call(h.ctx, 'room_apply_correction', {'proposal_id': saved})['ok'])

    def test_unusable_arrival_times_and_delays_are_refused(self):
        h = self.harness(None)
        timing = {'timing_source': 'loopback', 'timing_confidence': 'high', 'arrival_ms': 9.0}
        delays = {'left': 0.0, 'sub': 0.0}
        sub = stored(h, 'sub', timing={**timing, 'arrival_ms': 3.0}, ops_delays_ms=delays)
        bad = (True, False, float('nan'), float('inf'), float('-inf'), 10 ** 400, '9', None)
        cases = [('no usable arrival time', {**timing, 'arrival_ms': value}, delays) for value in bad]
        cases += [('no usable arrival time', value, delays) for value in ('9.0', [9.0], None)]
        cases += [('did not record the DSP delay', timing, {**delays, 'left': value}) for value in bad]
        for text, times, active in cases:
            with self.subTest(timing=times, delays=active):
                ident = stored(h, timing=times, ops_delays_ms=active)
                error = self.refused(h, 'room_propose_alignment', 'invalid_argument', measurement_ids=[ident, sub])
                self.assertIn(text, error.message)
        odd = stored(h, timing={**timing, 'reference_channel': ['x']}, ops_delays_ms=delays, position_id={'a': 1})
        proposed = tools.call(h.ctx, 'room_propose_alignment', {'measurement_ids': [odd, sub]})
        self.assertEqual(proposed['delay_ms'], {'left': 0.0, 'sub': 6.0})
        self.assertEqual(len(proposed['timing']['notes']), 1)

    def test_fuzzed_proposals_never_fail_unexpectedly(self):
        rng = random.Random(1212)
        junk = (None, True, False, 0, -1, 7, 1e9, 10 ** 400, float('nan'), float('inf'), '', 'left', 'peq', 'alignment',
                [], {}, [None], [[]], ['left'], {'left': 1.0}, {'freq': 60.0}, {'a': {'b': [1]}})

        def containers(value):
            found = [value] if isinstance(value, (dict, list)) and value else []
            for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
                found += containers(item)
            return found

        def damage(record):
            for _ in range(rng.randint(1, 3)):
                where = rng.choice(containers(record) or [record])
                if not where:
                    return
                key = rng.choice(sorted(where) if isinstance(where, dict) else range(len(where)))
                action = rng.choice(('delete', 'retype', 'nest'))
                if action == 'delete':
                    del where[key]
                elif action == 'retype':
                    where[key] = copy.deepcopy(rng.choice(junk))
                else:
                    where[key] = rng.choice(([where[key]], {'left': where[key]}, {'nested': where[key]}))
        harnesses = [self.harness(worker) for _mode, worker in self.MODES]
        idents = [stored(h) for h in harnesses]
        outcomes = collections.Counter()
        for number in range(400):
            record = copy.deepcopy(self.PEQ if number % 2 else self.ALIGNMENT)
            record['measurement_id'] = 'the sweep'
            damage(record)
            for (mode, _worker), h, ident in zip(self.MODES, harnesses, idents):
                own = {**record, 'measurement_id': ident} if record.get('measurement_id') == 'the sweep' else record
                saved = room.proposals(h.ctx).save(own)['id']
                for tool in ('room_preview_yaml', 'room_apply_correction'):
                    before = self.writes(h)
                    with self.subTest(number=number, mode=mode, tool=tool, record=record):
                        try:
                            result = tools.call(h.ctx, tool, {'proposal_id': saved})
                        except OpsError as error:
                            self.assertNotEqual(error.code, 'internal', error.message)
                            self.assertEqual(self.writes(h), before)
                            outcomes[mode, tool, 'refused'] += 1
                        else:
                            self.assertEqual(result['proposal_id'], saved)
                            outcomes[mode, tool, 'result'] += 1
        for mode, _worker in self.MODES:            # the fuzz reaches both sides of every check
            for tool in ('room_preview_yaml', 'room_apply_correction'):
                for outcome in ('refused', 'result'):
                    self.assertGreater(outcomes[mode, tool, outcome], 20, outcomes)


if __name__ == '__main__':
    unittest.main()
