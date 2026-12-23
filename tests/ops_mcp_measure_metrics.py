"""Ops MCP measurement metrics: decay times, harmonic distortion and plot metadata, and the capture
backends' handling of dead recorders, lost worker replies and broken WAV headers; truncated recordings and
level checks that never heard the tone.

Synthetic only (the metrics need numpy, the optional measurement extra): no audio hardware. Stated tolerances:
  * T20/T30 within 20 % of a known RT60 in the 250 Hz - 8 kHz octaves; at 63 and 125 Hz the mean of 12 decays
  * H2/H3 within 1 dB of theory (a*A/2 and b*A^2/4) without a room, median within 2 dB with one
"""
import importlib.util
import json
import math
import random
import struct
import tempfile
import time
import unittest
from pathlib import Path

from garage_audio.ops_mcp import measure, measure_io, tools
from garage_audio.ops_mcp.errors import OpsError

FIXTURES = Path(__file__).parent / 'fixtures/ops_mcp'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fakes = _load('ops_mcp_fakes', FIXTURES / 'fakes.py')
try:
    import numpy as np
    from garage_audio.ops_mcp import measure_math as mm
    sim = _load('ops_mcp_room_sim', FIXTURES / 'room_sim.py')
except ImportError:
    np = mm = sim = None

RATE = 48000
needs_numpy = unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
QUALITY_LIMITS = {'min_snr_db': 20.0, 'target_snr_db': 30.0}


def noise_decay(rt60, noise=1e-3, seconds=2.5, lead=RATE // 2, seed=1):
    """(ir, peak index): exponentially decaying white noise with a known RT60 over a stationary noise floor."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    ir = rng.normal(0.0, noise, lead + n)
    ir[lead:] += rng.normal(0.0, 1.0, n) * 10.0 ** (-3.0 * np.arange(n) / RATE / rt60)
    return ir, lead


@needs_numpy
class Decay(unittest.TestCase):
    def test_known_rt60(self):
        for rt60 in (0.3, 0.6, 1.2):
            ir, peak = noise_decay(rt60)
            bands = mm.decay_times(ir, peak, RATE, f1=20.0, f2=20000.0)
            for centre in (250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0):
                for key in ('t20_s', 't30_s'):
                    with self.subTest(rt60=rt60, centre=centre, key=key):
                        self.assertAlmostEqual(bands[str(centre)][key] / rt60, 1.0, delta=0.2)
            with self.subTest(rt60=rt60, key='edt_s'):   # ten dB of random noise: only stable in wide bands
                self.assertAlmostEqual(bands['4000.0']['edt_s'] / rt60, 1.0, delta=0.2)
                self.assertGreater(bands['1000.0']['decay_range_db'], 45.0)

    def test_low_bands_are_unbiased(self):
        # One random decay scatters by 10-25 % in these narrow bands, so judge the mean of several.
        for rt60 in (0.3, 0.6):
            runs = [mm.decay_times(*noise_decay(rt60, seconds=1.5, seed=seed), RATE, centres=(63.0, 125.0))
                    for seed in range(12)]
            for centre in ('63.0', '125.0'):
                for key in ('t20_s', 't30_s'):
                    with self.subTest(rt60=rt60, centre=centre, key=key):
                        self.assertAlmostEqual(np.mean([run[centre][key] for run in runs]) / rt60, 1.0, delta=0.2)

    def test_noise_floor_does_not_stretch_the_decay(self):
        ir, peak = noise_decay(0.5, noise=0.02)   # 34 dB of range: T20 is not possible, EDT is
        band = mm.decay_times(ir, peak, RATE)['2000.0']
        self.assertIsNone(band['t20_s'])
        self.assertIsNone(band['t30_s'])
        self.assertAlmostEqual(band['edt_s'] / 0.5, 1.0, delta=0.25)
        ir, peak = noise_decay(0.5, noise=0.005)   # 46 dB
        self.assertAlmostEqual(mm.decay_times(ir, peak, RATE)['2000.0']['t20_s'] / 0.5, 1.0, delta=0.2)

    def test_filter_limited_bands_are_marked(self):
        ir = np.zeros(2 * RATE)
        ir[RATE // 2] = 1.0   # no room at all: what remains is the filter
        bands = mm.decay_times(ir, RATE // 2, RATE)
        self.assertTrue(bands['63.0']['filter_limited'])
        ir, peak = noise_decay(0.6)
        self.assertFalse(mm.decay_times(ir, peak, RATE)['1000.0']['filter_limited'])

    def test_nulls(self):
        ir, peak = noise_decay(0.4)
        bands = mm.decay_times(ir, peak, RATE, f1=80.0, f2=1000.0)
        self.assertEqual([k for k, v in bands.items() if v], ['125.0', '250.0', '500.0'])
        rng = np.random.default_rng(2)
        noisy = mm.decay_times(rng.normal(0.0, 1.0, 2 * RATE), RATE // 2, RATE)['1000.0']
        self.assertEqual([noisy[k] for k in ('edt_s', 't20_s', 't30_s')], [None] * 3)
        for bad, at in ((np.zeros(0), 0), (np.ones(10), 3), (np.zeros(RATE), 100), (np.ones(RATE), RATE + 5),
                        (np.ones(RATE), -1), (np.full(RATE, np.nan), 100)):
            with self.subTest(n=len(bad), at=at):
                result = mm.decay_times(bad, at, RATE)
                self.assertEqual(set(result), {str(c) for c in mm.OCTAVE_CENTRES})
                self.assertFalse([v for v in result.values() if v and v['t20_s'] is not None])
                json.dumps(result, allow_nan=False)


def analysed(a, b, amplitude_dbfs=-20.0, seconds=4.0, f1=20.0, f2=20000.0, rt60=None, lead=int(0.6 * RATE),
             rolloff_hz=None):
    """analyze_sweep of y = x + a*x^2 + b*x^3 (memoryless speaker), then an optional filter and room."""
    x = mm.log_sweep(f1, f2, seconds, RATE, amplitude_dbfs)
    y = np.concatenate([x + a * x ** 2 + b * x ** 3, np.zeros(int(1.5 * RATE))])
    rng = np.random.default_rng(3)
    nfft = 1 << 19
    transfer = np.ones(nfft // 2 + 1, dtype=complex)
    if rt60:
        n = int(1.2 * RATE)
        room = rng.normal(0.0, 0.02, n) * 10.0 ** (-3.0 * np.arange(n) / RATE / rt60)
        room[0] = 1.0
        transfer = np.fft.rfft(room, nfft)
    if rolloff_hz:
        transfer = transfer / (1.0 + 1j * np.fft.rfftfreq(nfft, 1.0 / RATE) / rolloff_hz)
    y = np.fft.irfft(np.fft.rfft(y, nfft) * transfer, nfft)[:len(y)]
    rec = np.concatenate([np.zeros(lead), y])
    rec += rng.normal(0.0, 10.0 ** (-90.0 / 20.0), len(rec))
    return mm.analyze_sweep(rec[:, None], rate=RATE, mic_channel=0, layout={'main_start': lead}, sweep=x,
                            inverse=mm.inverse_filter(x, f1, f2, seconds, RATE), f1=f1, f2=f2, seconds=seconds,
                            window_ms=500.0, smoothing=0.0, noise_slice=slice(100, lead - 100))


def db(ratio):
    return 20.0 * math.log10(ratio)


@needs_numpy
class Distortion(unittest.TestCase):
    A = 0.1   # -20 dBFS

    def test_matches_theory(self):
        a, b = 1.0, 8.0
        cubic = 1.0 + 0.75 * b * self.A ** 2   # x^3 also adds to the fundamental
        h2, h3 = a * self.A / 2.0 / cubic, b * self.A ** 2 / 4.0 / cubic
        for seconds in (1.5, 4.0):
            result = analysed(a, b, seconds=seconds)['distortion']
            bands = [row for row in result['bands'] if 50.0 <= row['freq_hz'] <= 5000.0]
            self.assertGreater(len(bands), 18)
            for row in bands:
                with self.subTest(seconds=seconds, freq=row['freq_hz']):
                    self.assertAlmostEqual(row['h2_db'], db(h2), delta=1.0)
                    self.assertAlmostEqual(row['h3_db'], db(h3), delta=1.0)
                    self.assertAlmostEqual(row['h2_percent'], 100.0 * h2, delta=0.12 * 100.0 * h2)
            summary = result['summary']
            self.assertAlmostEqual(summary['median_thd_percent'], 100.0 * math.hypot(h2, h3), delta=0.4)
            self.assertEqual(summary['bands_measured'], summary['bands_evaluated'])

    def test_known_filter_shifts_harmonics(self):
        # After the nonlinearity a first-order low-pass at 500 Hz weakens n*f more than f.
        rows = analysed(1.0, 0.0, rolloff_hz=500.0)['distortion']['bands']
        row = min(rows, key=lambda r: abs(r['freq_hz'] - 500.0))
        self.assertAlmostEqual(row['h2_db'], db(0.05) + 10.0 * math.log10(2.0 / 5.0), delta=1.0)

    def test_in_a_reverberant_room(self):
        result = analysed(1.0, 8.0, rt60=0.4)
        rows = [r for r in result['distortion']['bands'] if 100.0 <= r['freq_hz'] <= 5000.0]
        self.assertAlmostEqual(np.median([r['h2_db'] for r in rows]), db(0.05 / 1.06), delta=2.0)
        self.assertAlmostEqual(np.median([r['h3_db'] for r in rows]), db(0.02 / 1.06), delta=2.0)
        self.assertAlmostEqual(result['decay']['1000.0']['t20_s'] / 0.4, 1.0, delta=0.25)

    def test_linear_system_reports_no_distortion(self):
        for seconds in (1.0, 4.0):   # the residue of a short sweep must not be sold as bass distortion
            with self.subTest(seconds=seconds):
                result = analysed(0.0, 0.0, seconds=seconds)['distortion']
                self.assertFalse([r for r in result['bands'] if (r['thd_percent'] or 0.0) > 0.1], result['bands'])
                self.assertTrue(all(r['h2_floor_percent'] is not None for r in result['bands']))

    def test_nulls(self):
        x = mm.log_sweep(20.0, 20000.0, 2.0, RATE, -20.0)
        ir = mm.deconvolve(np.concatenate([x, np.zeros(RATE)]), mm.inverse_filter(x, 20.0, 20000.0, 2.0, RATE))
        peak = len(x) - 1
        cut = ir[peak - int(0.05 * RATE):]   # like the stored impulse: starts after H2 and H3
        cases = {'pre-peak cut off': (cut, int(0.05 * RATE)), 'empty': (np.zeros(0), 0), 'short': (np.ones(100), 50),
                 'silent': (np.zeros(5 * RATE), 3 * RATE), 'nan': (np.full(5 * RATE, np.nan), 3 * RATE),
                 'peak outside': (np.ones(RATE), 2 * RATE)}
        for name, (data, at) in cases.items():
            with self.subTest(case=name):
                result = mm.harmonic_distortion(data, at, RATE, 20.0, 20000.0, 2.0)
                self.assertIsNone(result['summary']['median_thd_percent'])
                self.assertFalse([r for r in result['bands'] if r['thd_percent'] is not None])
                json.dumps(result, allow_nan=False)
        # H3 above the sweep band: only H2 is reported.
        top = analysed(1.0, 8.0, f2=2000.0)['distortion']['bands'][-1]
        self.assertIsNotNone(top['h2_db'])
        self.assertIsNone(top['h3_db'])


class Assess(unittest.TestCase):
    """The warning itself needs no numpy."""

    BASE = {'capture': {'peak_dbfs': -20.0, 'rms_dbfs': -40.0, 'dc_offset': 0.0}, 'ir_peak_to_tail_db': 60.0,
            'snr_by_octave_db': {'1000.0': 50.0}}

    def verdict(self, **summary):
        summary = {'band_hz': [99.2, 1000.0], 'bands_evaluated': 11, 'bands_measured': 11, **summary}
        return measure.assess({**self.BASE, 'distortion': {'bands': [], 'summary': summary}}, QUALITY_LIMITS)

    def test_warns_only_above_the_threshold(self):
        high = self.verdict(median_thd_percent=measure.HIGH_THD_PERCENT + 1.0)
        self.assertEqual((high['status'], high['issues']), ('warn', []))
        self.assertEqual([w['code'] for w in high['warnings']], ['high_distortion'])
        self.assertIn('lower the sweep level', high['warnings'][0]['message'])
        self.assertEqual(self.verdict(median_thd_percent=measure.HIGH_THD_PERCENT)['status'], 'ok')

    def test_too_few_bands_or_no_data_is_silent(self):
        self.assertEqual(self.verdict(median_thd_percent=30.0, bands_measured=4)['status'], 'ok')
        self.assertEqual(self.verdict(median_thd_percent=None, bands_measured=0)['status'], 'ok')
        for missing in ({}, {'distortion': None}, {'distortion': {}}):
            self.assertEqual(measure.assess({**self.BASE, **missing}, QUALITY_LIMITS)['status'], 'ok')


def nonlinear_room(h2, h3):
    """The default simulated room with speakers that make ``h2``/``h3`` (ratios) at whatever level is played."""
    class NonlinearRoom(sim.SimulatedRoom):
        def simulate(self, play, *args):
            play = play.copy()
            for ch in self.speakers:
                peak = float(np.max(np.abs(play[:, ch])))
                if peak > 0:
                    x = play[:, ch]
                    play[:, ch] = x + 2.0 * h2 / peak * x ** 2 + 4.0 * h3 / peak ** 2 * x ** 3
            return super().simulate(play, *args)
    base = sim.default_room()
    return NonlinearRoom(base.speakers, noise_dbfs=-85.0, loop=(3, 1))


@needs_numpy
class EndToEnd(unittest.TestCase):
    def run_sweep(self, h, **args):
        result = tools.call(h.ctx, 'measure_sweep', {'channel': 'left', **args})
        return result, tools.call(h.ctx, 'measure_get', {'measurement_id': result['measurement_id']})

    def test_stored_and_returned(self):
        h = sim.harness(fakes, self, room=nonlinear_room(0.02, 0.01))
        result, stored = self.run_sweep(h)
        meta = json.loads((Path(result['files']) / 'measurement.json').read_text())
        for key in ('decay', 'distortion'):
            self.assertEqual(result[key], stored[key])
            self.assertEqual(result[key], meta[key])
            json.dumps(result[key], allow_nan=False)
        self.assertEqual(set(result['decay']), {str(c) for c in mm.OCTAVE_CENTRES})
        row = min(result['distortion']['bands'], key=lambda r: abs(r['freq_hz'] - 1000.0))
        self.assertAlmostEqual(row['h2_db'], db(0.02 / 1.03), delta=1.5)
        self.assertAlmostEqual(row['h3_db'], db(0.01 / 1.03), delta=1.5)
        self.assertEqual(result['quality']['status'], 'ok', result['quality'])

    def test_high_distortion_warns_but_never_asks_for_a_redo(self):
        h = sim.harness(fakes, self, room=nonlinear_room(0.12, 0.05))
        result, stored = self.run_sweep(h)
        self.assertEqual(result['quality']['status'], 'warn')
        self.assertEqual(result['quality']['issues'], [])
        self.assertIn('high_distortion', [w['code'] for w in result['quality']['warnings']])
        self.assertEqual(stored['quality'], 'warn')

    def test_absent_for_averages_and_pruned_artifacts(self):
        h = sim.harness(fakes, self, measurement={'retention': 1})
        ids = [self.run_sweep(h, sweep_seconds=1.5)[0]['measurement_id'] for _ in range(2)]
        pruned = tools.call(h.ctx, 'measure_get', {'measurement_id': ids[0]})
        self.assertTrue(pruned['artifacts']['missing'])
        average = tools.call(h.ctx, 'measure_average', {'measurement_ids': ids})
        averaged = tools.call(h.ctx, 'measure_get', {'measurement_id': average['measurement_id']})
        for record in (pruned, averaged):
            self.assertNotIn('decay', record)
            self.assertNotIn('distortion', record)
        self.assertEqual(averaged['plot']['grid_points_per_octave'], 48)
        self.assertIsNone(averaged['plot']['smoothing'])
        self.assertIsNone(averaged['plot']['calibration_applied'])

    def test_plot_metadata_describes_the_stored_curve(self):
        h = sim.harness(fakes, self)
        result, stored = self.run_sweep(h, sweep_seconds=1.5, smoothing='1/12')
        plot = stored['plot']
        self.assertEqual((plot['units'], plot['units_kind']), (result['units'], 'relative_db'))
        self.assertIsNone(plot['estimated_spl'])
        self.assertEqual((plot['smoothing'], plot['smoothing_octaves']), ('1/12', 1 / 12))
        self.assertEqual(plot['freq_range_hz'], [20.0, 20000.0])
        self.assertIs(plot['calibration_applied'], False)
        points = h.ctx.history.get(result['measurement_id'])['points']
        self.assertEqual(plot['points'], len(points))
        octaves = math.log2(points[-1]['frequency_hz'] / points[0]['frequency_hz'])
        self.assertAlmostEqual((len(points) - 1) / octaves, plot['grid_points_per_octave'], delta=0.2)
        self.assertNotIn('plot', h.ctx.history.get(result['measurement_id']))   # derived, never stored


class TruncatedRoom(sim.SimulatedRoom if sim else object):
    """The recording ends ``cut`` seconds before the last sample of the test signal arrives."""

    cut = 0.0

    def simulate(self, play, out_channels, capture_channels, preroll, tail):
        rec = super().simulate(play, out_channels, capture_channels, preroll, tail)
        start = int(round(preroll * self.rate)) + int(round(self.latency_ms / 1000.0 * self.rate))
        last = int(np.nonzero(np.any(play, axis=1))[0][-1]) + 1
        return rec[:start + last - int(self.cut * self.rate)]


@needs_numpy
class TruncatedSweeps(unittest.TestCase):
    SECONDS = 2.0

    def analysed_cut(self, cut_samples):
        """analyze_sweep of one sweep whose recording ends ``cut_samples`` before the sweep does."""
        x = mm.log_sweep(20.0, 20000.0, self.SECONDS, RATE, -20.0)
        lead = int(0.6 * RATE)
        rec = np.concatenate([np.zeros(lead), x])
        rec += np.random.default_rng(5).normal(0.0, 10.0 ** (-90.0 / 20.0), len(rec))
        rec = rec[:len(rec) - cut_samples]
        return mm.analyze_sweep(rec[:, None], rate=RATE, mic_channel=0, layout={'main_start': lead}, sweep=x,
                                inverse=mm.inverse_filter(x, 20.0, 20000.0, self.SECONDS, RATE), f1=20.0, f2=20000.0,
                                seconds=self.SECONDS, window_ms=500.0, smoothing=0.0, noise_slice=slice(100, lead - 100))

    def test_truncated_sweeps_are_redo(self):
        # "Cut at 30 %": the recording ends when 30 % of the sweep has been played.
        cuts = [(1.0 - share) * self.SECONDS for share in (0.30, 0.50, 0.80, 0.95)] + [0.05]
        for cut in cuts:
            with self.subTest(cut=cut):
                result = self.analysed_cut(int(round(cut * RATE)))
                quality = measure.assess(result, QUALITY_LIMITS)
                self.assertEqual(quality['status'], 'redo', quality)
                self.assertIn('capture_truncated', [i['code'] for i in quality['issues']])
                self.assertAlmostEqual(result['capture_missing_s'], cut, delta=0.005)
        for cut in (0.0, 0.005):                                  # inside the fade-out: nothing audible is lost
            with self.subTest(cut=cut):
                result = self.analysed_cut(int(round(cut * RATE)))
                quality = measure.assess(result, QUALITY_LIMITS)
                self.assertEqual((quality['status'], quality['issues']), ('ok', []), quality)
                self.assertAlmostEqual(result['capture_missing_s'], cut, delta=0.001)

    def test_truncated_sweeps_are_redo_end_to_end(self):
        base = sim.default_room()
        for mode in ('legacy', 'worker'):
            for cut in (0.5, None):
                with self.subTest(mode=mode, cut=cut):
                    loop = (3, 1) if mode == 'legacy' else None
                    room = (sim.default_room(loop=loop) if cut is None
                            else TruncatedRoom(base.speakers, noise_dbfs=-85.0, loop=loop))
                    room.cut = cut
                    h = (sim.harness(fakes, self, room=room) if mode == 'legacy'
                         else sim.worker_harness(fakes, self, room=room, direct=True))
                    result = tools.call(h.ctx, 'measure_sweep', {'channel': 'left', 'sweep_seconds': 2.0})
                    stored = tools.call(h.ctx, 'measure_get', {'measurement_id': result['measurement_id']})
                    missing = stored['artifacts']['metrics']['capture_missing_s']
                    codes = [i['code'] for i in result['quality']['issues']]
                    if cut is None:
                        self.assertEqual((missing, codes), (0.0, []))
                        continue
                    self.assertEqual((result['quality']['status'], stored['quality']), ('redo', 'redo'))
                    self.assertIn('capture_truncated', codes)
                    self.assertAlmostEqual(missing, cut, delta=0.01)

    def test_backend_without_the_metric_is_not_affected(self):
        for extra, status in (({}, 'ok'), ({'capture_missing_s': None}, 'ok'), ({'capture_missing_s': 0.01}, 'ok'),
                              ({'capture_missing_s': 0.011}, 'redo')):
            with self.subTest(extra=extra):
                quality = measure.assess({**Assess.BASE, **extra}, QUALITY_LIMITS)
                self.assertEqual(quality['status'], status)


@needs_numpy
class UnheardTone(unittest.TestCase):
    def check(self, h, **args):
        return tools.call(h.ctx, 'measure_level_check', {'channel': 'left', **args})

    def assert_nothing_confirmed(self, h, result, stop_reason='no_signal'):
        self.assertEqual((result['ok'], result['stop_reason']), (False, stop_reason), result)
        self.assertIsNone(result['chosen_level_dbfs'])
        self.assertIsNone(result['confirmation'])
        for word in ('microphone', 'input channel', 'speaker'):
            self.assertIn(word, result['advice'])
        self.assertEqual(tools.call(h.ctx, 'measure_status', {})['confirmed_levels'], {})
        start = h.config.measure_policy.start_level_dbfs
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'measure_sweep', {'channel': 'left', 'level_dbfs': start + 1.0})
        self.assertEqual(caught.exception.code, 'safety_limit')
        sweep = tools.call(h.ctx, 'measure_sweep', {'channel': 'left', 'sweep_seconds': 1.5})
        self.assertEqual(sweep['settings']['level_dbfs'], start)

    def test_unheard_tone_is_never_confirmed(self):
        for name, noise_dbfs in (('noise', -70.0), ('silence', -200.0)):
            with self.subTest(microphone=name):
                h = sim.harness(fakes, self)
                self.assertTrue(self.check(h)['ok'])              # an earlier confirmation, which must go
                self.assertIn('left', tools.call(h.ctx, 'measure_status', {})['confirmed_levels'])
                h.room.disconnected, h.room.noise_dbfs = True, noise_dbfs
                result = self.check(h)
                if name == 'silence':
                    self.assertEqual(len(result['steps']), 1)
                self.assert_nothing_confirmed(h, result)

    def unheard_with_limits(self, **limits):
        """A check that confirms a level, then the same check with the microphone unplugged."""
        h = sim.harness(fakes, self, room=sim.default_room(loop=(3, 1)), measurement={'limits': limits})
        self.assertIsNotNone(self.check(h)['confirmation'])
        self.assertIn('left', tools.call(h.ctx, 'measure_status', {})['confirmed_levels'])
        h.room.disconnected, h.room.noise_dbfs = True, -70.0
        result = self.check(h)
        self.assertLess(len(result['steps']), measure.MAX_LEVEL_STEPS)
        return h, result

    def test_unheard_tone_at_the_level_cap(self):
        self.assert_nothing_confirmed(*self.unheard_with_limits(sweep_level_max_dbfs=-34.0))

    def test_unheard_tone_at_the_time_budget(self):
        h, result = self.unheard_with_limits(max_duration_seconds=4.0, sweep_seconds_max=4.0)
        self.assert_nothing_confirmed(h, result, 'max_duration')
        self.assertIn('not clearly heard before the time budget ran out, so no level was confirmed', result['advice'])
        self.assertNotIn('continue', result['advice'])

    def test_noisy_but_audible_room_is_still_confirmed(self):
        for noise_dbfs in (-52.0, -40.0):
            with self.subTest(noise_dbfs=noise_dbfs):
                h = sim.harness(fakes, self, room=sim.default_room(noise_dbfs=noise_dbfs, loop=(3, 1)))
                result = self.check(h)
                self.assertNotEqual(result['stop_reason'], 'no_signal')
                self.assertGreaterEqual(result['steps'][-1]['snr_db'], 6.0)
                self.assertEqual(result['confirmation']['level_dbfs'], result['chosen_level_dbfs'])
                levels = tools.call(h.ctx, 'measure_status', {})['confirmed_levels']
                self.assertEqual(levels['left']['level_dbfs'], result['chosen_level_dbfs'])

    def test_advice_does_not_promise_to_continue(self):
        def advice(**measurement):
            h = sim.harness(fakes, self, room=sim.default_room(noise_dbfs=-52.0, loop=(3, 1)),
                            measurement={'target_snr_db': 80.0, **measurement})
            result = self.check(h)
            self.assertIsNotNone(result['confirmation'])
            return result['stop_reason'], result['advice']

        for expected, limits in (('max_steps', {'level_step_max_db': 0.5}),
                                 ('max_duration', {'max_duration_seconds': 4.0, 'sweep_seconds_max': 4.0})):
            with self.subTest(reason=expected):
                reason, text = advice(limits=limits)
                self.assertEqual(reason, expected)
                self.assertNotIn('continue', text)
                self.assertIn('repeats the same steps', text)


class PlotMetadata(unittest.TestCase):
    POINTS = [{'frequency_hz': 20.0, 'db': 0.0}, {'frequency_hz': 200.0, 'db': 1.0}]

    def test_estimated_spl_and_calibration(self):
        plot = measure.plot_metadata({
            'source': 'builtin', 'settings': {'smoothing': 'none'}, 'units': 'u', 'calibration_id': 'cal',
            'spl': {'spl_basis': measure.SPL_BASIS, 'response_offset_db': 83.4}, 'points': self.POINTS})
        self.assertEqual(plot['estimated_spl'], {'offset_db': 83.4, 'spl_basis': measure.SPL_BASIS})
        self.assertEqual(plot['units_kind'], 'relative_db')   # stored points stay relative even with an SPL basis
        self.assertEqual((plot['smoothing_octaves'], plot['calibration_applied'], plot['calibration_id']),
                         (0.0, True, 'cal'))

    def test_unknowns_of_rew_curves_are_null(self):
        rew = measure.plot_metadata({'source': 'rew', 'settings': {'smoothing': '1/48'}, 'points': self.POINTS})
        self.assertIsNone(rew['smoothing'])   # the engine does not smooth REW curves, whatever was requested
        self.assertEqual(rew['grid_points_per_octave'], 48)
        imported = measure.plot_metadata({'points': self.POINTS})
        for key in ('smoothing', 'smoothing_octaves', 'grid_points_per_octave', 'calibration_applied'):
            self.assertIsNone(imported[key], key)


def sh(script):
    return ['sh', '-c', script]


class CaptureFailures(unittest.TestCase):
    """Real short-lived sh/sleep children stand in for the player and the recorder; no numpy."""

    LONG = 'exec sleep 20'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.marker = self.root / 'playback_ended'
        for name, value in (('WORKER_POLL_S', 0.01), ('WORKER_INTERVAL_WAIT_S', 0.001)):
            self.addCleanup(setattr, measure_io, name, getattr(measure_io, name))
            setattr(measure_io, name, value)

    def run_capture(self, backend, play_seconds=20.0, preroll=0.05, tail=0.05):
        """(outcome, seconds taken, children in start order); every child must have been reaped."""
        children, spawn = [], backend._spawn

        def tracked(*args):
            children.append(spawn(*args))
            return children[-1]

        backend._spawn = tracked
        started = time.monotonic()
        try:
            outcome = backend.play_and_record(
                play_file=str(self.root / 'signal.wav'), record_file=str(self.root / 'capture.wav'), rate=RATE,
                out_channels=2, capture_channels=1, play_seconds=play_seconds, preroll=preroll, tail=tail,
                should_stop=lambda: False, deadline=started + 10.0)
        except OpsError as error:
            outcome = error
        taken = time.monotonic() - started
        for child in children:
            self.assertIsNotNone(child.returncode, child.args)
        return outcome, taken, children

    def exits_after_playback(self, status):
        """A recorder that exits by itself shortly after the marker file appears."""
        return sh(f'while [ ! -e "{self.marker}" ]; do sleep 0.02; done; sleep 0.1; echo gone >&2; exit {status}')

    def test_recorder_exit_during_playback_stops_the_player(self):
        for status in (1, 0):
            with self.subTest(status=status):
                recorder = sh(f'sleep 0.3; echo device gone >&2; exit {status}')
                backend = measure_io.ProcessCapture(sh(self.LONG), recorder)
                outcome, taken, children = self.run_capture(backend)
                self.assertIsInstance(outcome, OpsError)
                self.assertEqual(outcome.code, 'capture_failed')
                self.assertIn('device gone', outcome.message)
                self.assertLess(taken, 2.0)
                self.assertEqual(len(children), 2)
                self.assertEqual(children[1].returncode, -15)     # the player was stopped, not waited for

    def worker_capture(self, record_script, start=None):
        """(backend, operations called). ``start`` is the start reply, or the error it raises."""
        calls = []
        start = self.started() if start is None else start

        def call(operation, _arguments):
            calls.append(operation)
            if operation == 'audio.measure.start_direct':
                if isinstance(start, Exception):
                    raise start
                return start
            if operation == 'audio.measure.status':
                self.marker.touch()
                return {'state': 'complete', 'run_id': 'a' * 32, 'reason': None, 'clipped': False}
            return {'state': 'aborted'}

        return measure_io.WorkerCapture(call, sh(record_script), [], True), calls

    @staticmethod
    def started(**changes):
        return {'run_id': 'a' * 32, 'seconds': 0.1, 'config_revision': 1, 'correction': 'none',
                'program_sha256': 'b' * 64, **changes}

    def test_recorder_exit_in_the_tail(self):
        for mode in ('process', 'worker'):
            for status in (0, 1):
                with self.subTest(mode=mode, status=status):
                    self.marker.unlink(missing_ok=True)
                    recorder = self.exits_after_playback(status)
                    backend = (measure_io.ProcessCapture(['touch', str(self.marker)], recorder) if mode == 'process'
                               else self.worker_capture(recorder[-1])[0])
                    outcome, _taken, _children = self.run_capture(backend, tail=0.4)
                    if status:
                        self.assertIsInstance(outcome, OpsError)
                        self.assertEqual(outcome.code, 'capture_failed')
                        self.assertIn('gone', outcome.message)
                    else:
                        self.assertEqual((outcome['status'], outcome['recorder_exit']), ('ok', 0))

    def test_recorder_status_after_our_own_stop_is_not_a_failure(self):
        for script, status in ((self.LONG, -2), ("trap 'exit 1' INT; while :; do sleep 0.02; done", 1)):
            with self.subTest(status=status):
                outcome, _taken, _children = self.run_capture(measure_io.ProcessCapture(['true'], sh(script)))
                self.assertEqual(outcome, {'status': 'ok', 'recorder_exit': status})

    def test_ambiguous_worker_start_is_aborted(self):
        def without(key):
            return {k: v for k, v in self.started().items() if k != key}

        cases = [(OpsError('worker_unavailable', 'no reply', cause='no_reply'), 'worker_unavailable')]
        cases += [(reply, 'measurement_failed') for reply in (
            {}, *(without(key) for key in self.started()), self.started(run_id=''), self.started(run_id=7),
            *(self.started(seconds=value) for value in (math.nan, math.inf, -1.0, 0, '1.0', True, None, 10 ** 400)))]
        for start, code in cases:
            with self.subTest(start=start):
                backend, calls = self.worker_capture(self.LONG, start)
                outcome, _taken, _children = self.run_capture(backend)
                self.assertIsInstance(outcome, OpsError)
                self.assertEqual(outcome.code, code)
                self.assertEqual(calls, ['audio.measure.start_direct', 'audio.measure.abort'])
                self.assertFalse((self.root / 'capture.wav').exists())

    def test_refused_worker_start_never_aborts_a_run_of_someone_else(self):
        for reason in ('approval_required', 'measurement_disabled', 'tuning_policy_invalid', 'playback_active',
                       'playback_paused', 'playback_starting', 'measurement_running', 'measurement_interval',
                       'level_above_cap', 'no_sub_routed', 'network_unavailable', 'invalid_arguments', None):
            with self.subTest(reason=reason):
                backend, calls = self.worker_capture(self.LONG, OpsError('worker_rejected', 'refused', reason=reason))
                outcome, _taken, _children = self.run_capture(backend)
                self.assertIsInstance(outcome, OpsError)
                backend.stop()                                    # measure_abort arriving late
                self.assertEqual(set(calls), {'audio.measure.start_direct'})


@needs_numpy
class WavHeaders(unittest.TestCase):
    @staticmethod
    def wav(tag, channels, rate, block, bits, payload=b'\0' * 48, extra=b''):
        fmt = struct.pack('<HHIIHH', tag, channels, rate, (rate * block) & 0xFFFFFFFF, block, bits) + extra
        body = b'WAVEfmt ' + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(payload)) + payload
        return b'RIFF' + struct.pack('<I', len(body)) + body

    def test_zero_width_samples_are_a_wav_error(self):
        for bits in range(8):
            for tag in (1, 3):
                with self.subTest(bits=bits, tag=tag), self.assertRaises(mm.WavError):
                    mm.read_wav(self.wav(tag, 1, RATE, 0, bits))
        for bits in (12, 20, 31):                                 # not whole bytes, block as if rounded down
            with self.subTest(bits=bits), self.assertRaises(mm.WavError):
                mm.read_wav(self.wav(1, 1, RATE, bits // 8, bits))

    def test_fuzzed_headers_give_a_wav_error_or_finite_samples(self):
        rng = random.Random(12)
        edges = (0, 1, 7, 8, 24, 32, 0xFFFE, 0xFFFF)
        read = 0
        for number in range(5000):
            tag, channels, block, bits = (rng.choice(edges) for _ in range(4))
            if rng.random() < 0.5:                                # get past the layout check often enough
                tag, channels = rng.choice((1, 3, 0xFFFE)), rng.choice((1, 7, 8))
                block = channels * (bits // 8) & 0xFFFF
            data = self.wav(tag, channels, rng.choice((*edges, RATE)), block, bits, rng.randbytes(rng.randrange(64)),
                            struct.pack('<HHIH', 22, bits, 0, rng.choice((1, 3))) if rng.random() < 0.5 else b'')
            if rng.random() < 0.5:
                data = data[:rng.randrange(len(data) + 1)]
            try:
                rate, frames = mm.read_wav(data)
            except mm.WavError:
                continue
            except Exception as error:
                self.fail(f'header {number} {data[:60].hex()}: {error!r}')
            read += 1
            self.assertGreaterEqual(rate, 1000)
            self.assertTrue(np.all(np.isfinite(frames)))
        self.assertGreater(read, 50)                              # the fuzz reaches the sample decoding


if __name__ == '__main__':
    unittest.main()
