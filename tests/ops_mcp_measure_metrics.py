"""Ops MCP measurement metrics: decay times, harmonic distortion and plot metadata.

Synthetic only (needs numpy, the optional measurement extra): no audio hardware. Stated tolerances:
  * T20/T30 within 20 % of a known RT60 in the 250 Hz - 8 kHz octaves; at 63 and 125 Hz the mean of 12 decays
  * H2/H3 within 1 dB of theory (a*A/2 and b*A^2/4) without a room, median within 2 dB with one
"""
import importlib.util
import json
import math
import unittest
from pathlib import Path

from garage_audio.ops_mcp import measure, tools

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


if __name__ == '__main__':
    unittest.main()
