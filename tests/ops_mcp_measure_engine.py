"""Ops MCP measurement engine: synthetic recovery through a simulated room, calibration, quality checks,
exports, the REW backend (fake) and behaviour without numpy. Synthetic only: no audio hardware.

Stated tolerances (check ``synthetic-recovery``):
  * arrival time / delay: +-0.1 ms (loopback absolute and acoustic-reference relative)
  * magnitude: +-1.0 dB against the analytic speaker+room response over 30 Hz - 16 kHz
  * room-mode peaks: frequency within 3 %, level within 1.0 dB of the analytic peak
"""
import base64
import http.client
import importlib.util
import json
import math
import os
import random
import stat
import struct
import subprocess
import sys
import threading
import time
import unittest
import wave
from pathlib import Path

from garage_audio.ops_mcp import measure, room_model, tools
from garage_audio.ops_mcp.errors import ConfigError, OpsError

ROOT = Path(__file__).parents[1]
FIXTURES = Path(__file__).parent / 'fixtures/ops_mcp'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fakes = _load('ops_mcp_fakes', FIXTURES / 'fakes.py')
try:
    import numpy  # noqa: F401
    sim = _load('ops_mcp_room_sim', FIXTURES / 'room_sim.py')
except ImportError:  # the measurement extra is optional; NoNumpy below still runs
    sim = None

DELAY_TOL_MS = 0.1
MAG_TOL_DB = 1.0
MODE_FREQ_TOL = 0.03
MODE_LEVEL_TOL_DB = 1.0
ROOM_DIMS = {'length': 5.0, 'width': 3.7, 'height': 2.6}


def sweep(h, channel, **args):
    return tools.call(h.ctx, 'measure_sweep', {'channel': channel, **args})


def points(h, measurement_id):
    rec = h.ctx.history.get(measurement_id)
    return [p['frequency_hz'] for p in rec['points']], [p['db'] for p in rec['points']], rec


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class SyntheticRecovery(unittest.TestCase):
    def test_loopback_timing_and_magnitude(self):
        h = sim.harness(fakes, self)
        for channel, out, delay in (('left', 0, 3.0), ('right', 1, 3.6)):
            with self.subTest(channel=channel):
                result = sweep(h, channel)
                timing = result['timing']
                self.assertEqual(timing['timing_source'], 'loopback')
                self.assertEqual(timing['timing_confidence'], 'high')
                self.assertAlmostEqual(timing['arrival_ms'], delay, delta=DELAY_TOL_MS)
                self.assertEqual(result['quality']['status'], 'ok', result['quality'])
                freqs, dbs, rec = points(h, result['measurement_id'])
                speaker = h.room.speakers[out]
                worst = max(abs(d - speaker.response_db(f)) for f, d in zip(freqs, dbs) if 30.0 <= f <= 16000.0)
                self.assertLess(worst, MAG_TOL_DB)
                self.assertTrue(all('phase_deg' in p for p in rec['points']))
                self.assertIsNotNone(rec['ops_delays_ms'])

    def test_room_modes_recovered(self):
        h = sim.harness(fakes, self)
        result = sweep(h, 'right')
        freqs, dbs, _rec = points(h, result['measurement_id'])
        speaker = h.room.speakers[1]
        fine = [20.0 * 2 ** (i / 480.0) for i in range(480 * 3)]
        analytic = [speaker.response_db(f) for f in fine]
        modes = [m for m in room_model.axial_modes(ROOM_DIMS, 100.0) if m['axis'] in ('length', 'width')]
        self.assertEqual(len(modes), 4)
        for mode in modes:
            with self.subTest(mode=mode):
                f_meas, d_meas = sim.peak_near(freqs, dbs, mode['freq_hz'])
                f_true, d_true = sim.peak_near(fine, analytic, mode['freq_hz'])
                self.assertLess(abs(f_meas / mode['freq_hz'] - 1.0), MODE_FREQ_TOL)
                self.assertLess(abs(f_meas / f_true - 1.0), MODE_FREQ_TOL)
                self.assertLess(abs(d_meas - d_true), MODE_LEVEL_TOL_DB)

    def test_acoustic_reference_timing_is_low_confidence(self):
        h = sim.harness(fakes, self, measurement={'loopback': None, 'capture_channels': 1})
        left = sweep(h, 'left')
        self.assertEqual(left['timing']['timing_source'], 'acoustic_reference')
        self.assertEqual(left['timing']['timing_confidence'], 'low')
        self.assertEqual(left['timing']['arrival_ms'], 0.0)
        right = sweep(h, 'right')
        self.assertEqual(right['timing']['timing_source'], 'acoustic_reference')
        self.assertEqual(right['timing']['timing_confidence'], 'low')
        self.assertEqual(right['timing']['reference_channel'], 'left')
        self.assertAlmostEqual(right['timing']['arrival_ms'], 0.6, delta=DELAY_TOL_MS)
        freqs, dbs, _rec = points(h, right['measurement_id'])
        worst = max(abs(d - h.room.speakers[1].response_db(f)) for f, d in zip(freqs, dbs) if 30.0 <= f <= 16000.0)
        self.assertLess(worst, MAG_TOL_DB)
        # The reference chirp never exceeds the sweep level.
        self.assertLessEqual(max(h.room.played[-1]['peak_dbfs'].values()), right['settings']['level_dbfs'] + 0.01)

    def test_alignment_from_measurements_removes_active_dsp_delay(self):
        h = sim.harness(fakes, self)
        # 1.0 ms of ops delay is active on the left channel while measuring: the simulated arrival includes it.
        h.camilla.config['filters']['ops_left_delay'] = {'type': 'Delay', 'parameters': {'delay': 1.0, 'unit': 'ms'}}
        h.room.speakers[0].delay_ms = 4.0
        ids = [sweep(h, ch)['measurement_id'] for ch in ('left', 'right')]
        proposal = tools.call(h.ctx, 'room_propose_alignment', {'measurement_ids': ids})
        self.assertEqual(proposal['delay_method'], 'measured_loopback')
        self.assertEqual(proposal['timing']['timing_confidence'], 'high')
        self.assertAlmostEqual(proposal['delay_ms']['left'], 0.6, delta=DELAY_TOL_MS)
        self.assertAlmostEqual(proposal['delay_ms']['right'], 0.0, delta=DELAY_TOL_MS)
        with self.assertRaises(OpsError):
            tools.call(h.ctx, 'room_propose_alignment', {'measurement_ids': ids, 'distances_m': {'left': 2.0}})

    def test_acoustic_alignment_removes_active_dsp_delay(self):
        h = sim.harness(fakes, self, measurement={'loopback': None, 'capture_channels': 1})
        # 2.0 ms of ops delay is active on the right channel (the reference is the left speaker).
        h.camilla.config['filters']['ops_right_delay'] = {'type': 'Delay', 'parameters': {'delay': 2.0, 'unit': 'ms'}}
        h.room.speakers[1].delay_ms = 3.6 + 2.0
        ids = [sweep(h, ch, sweep_seconds=2)['measurement_id'] for ch in ('left', 'right')]
        proposal = tools.call(h.ctx, 'room_propose_alignment', {'measurement_ids': ids})
        self.assertEqual(proposal['delay_method'], 'measured_acoustic_reference')
        self.assertEqual(proposal['timing']['timing_confidence'], 'low')
        self.assertIn('LOW', proposal['note'])
        self.assertAlmostEqual(proposal['delay_ms']['left'], 0.6, delta=DELAY_TOL_MS)
        self.assertAlmostEqual(proposal['delay_ms']['right'], 0.0, delta=DELAY_TOL_MS)

    def test_mixed_timing_sources_are_refused(self):
        h = sim.harness(fakes, self)
        loop_id = sweep(h, 'left')['measurement_id']
        h2 = sim.harness(fakes, self, measurement={'loopback': None, 'capture_channels': 1})
        h2.ctx.history = h.ctx.history
        acoustic_id = sweep(h2, 'right')['measurement_id']
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, 'room_propose_alignment', {'measurement_ids': [loop_id, acoustic_id]})
        self.assertIn('mix', caught.exception.message)

    def test_calibration_flattens_mic_coloration(self):
        mic = [(5000.0, 1.0, 4.0)]
        h = sim.harness(fakes, self, room=sim.default_room(loop=(3, 1), mic_resonances=mic))
        mic_only = sim.Speaker(0.0, 0.0, mic)
        grid = [10.0 * 2 ** (i / 12.0) for i in range(12 * 11 + 1)]
        text = '"Sens Factor =-1.25dB, AGain =18dB, SERNO: 0000000"\n' + '\n'.join(
            f'{f:.3f}\t{mic_only.response_db(f):.4f}' for f in grid if f <= 20000.0)
        raw = sweep(h, 'left')  # before any calibration is installed
        cal = tools.call(h.ctx, 'measure_import_calibration', {'text': text, 'name': 'synthetic 90deg'})
        self.assertEqual(cal['orientation'], '90')
        self.assertEqual(cal['sensitivity_factor_db'], -1.25)
        self.assertEqual(cal['activated'], {'90': cal['calibration_id']})
        # No calibration_id: the active calibration for the default (90-degree) orientation is applied automatically.
        corrected = sweep(h, 'left')
        self.assertTrue(corrected['calibration_applied'])
        self.assertEqual(points(h, corrected['measurement_id'])[2]['calibration_id'], cal['calibration_id'])
        self.assertTrue(any('applied automatically' in note for note in corrected['notes']))
        speaker = h.room.speakers[0]
        for result, expect_ok in ((raw, False), (corrected, True)):
            freqs, dbs, rec = points(h, result['measurement_id'])
            worst = max(abs(d - speaker.response_db(f)) for f, d in zip(freqs, dbs) if 30.0 <= f <= 16000.0)
            self.assertEqual(worst < MAG_TOL_DB, expect_ok, worst)
        self.assertEqual(h.ctx.history.get(corrected['measurement_id'])['calibration_id'], cal['calibration_id'])


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class Quality(unittest.TestCase):
    def test_clipping_is_detected(self):
        h = sim.harness(fakes, self, room=sim.default_room(loop=(3, 1), mic_gain_db=45.0))
        result = sweep(h, 'left')
        self.assertEqual(result['quality']['status'], 'redo')
        self.assertIn('clipping', [i['code'] for i in result['quality']['issues']])

    def test_disconnected_mic_is_flagged(self):
        h = sim.harness(fakes, self, room=sim.default_room(loop=(3, 1), disconnected=True))
        result = sweep(h, 'left')
        self.assertEqual(result['quality']['status'], 'redo')
        codes = {i['code'] for i in result['quality']['issues']}
        self.assertTrue(codes & {'no_clear_impulse', 'low_snr', 'no_signal'}, codes)

    def test_noisy_room_reduces_quality(self):
        h = sim.harness(fakes, self, room=sim.default_room(loop=(3, 1), noise_dbfs=-45.0))
        result = sweep(h, 'left')
        self.assertIn(result['quality']['status'], ('redo', 'warn'))

    def test_noise_check_verdicts(self):
        cases = ((sim.default_room(noise_dbfs=-85.0), 'ok'), (sim.default_room(noise_dbfs=-30.0), 'too_noisy'),
                 (sim.default_room(disconnected=True), 'suspiciously_silent'))
        for room, verdict in cases:
            with self.subTest(verdict=verdict):
                h = sim.harness(fakes, self, room=room)
                result = tools.call(h.ctx, 'measure_noise_check', {'seconds': 1})
                self.assertEqual(result['verdict'], verdict)
                self.assertEqual(room.played, [])  # the noise check plays nothing

    def test_inverse_filter_is_finite_for_narrow_sweeps(self):
        # A two-octave sweep (the narrowest allowed) and a sub-capped reference chirp leave almost no inner
        # normalisation band; the inverse filter must still be finite (it used to be NaN: median of nothing).
        import numpy as np
        from garage_audio.ops_mcp import measure_math as mm
        for f1, f2, seconds in ((60.0, 240.0, 1.0), (31.25, 250.0, 0.5), (20.0, 20000.0, 1.0)):
            with self.subTest(band=(f1, f2)):
                inv = mm.inverse_filter(mm.log_sweep(f1, f2, seconds, 48000, -30.0), f1, f2, seconds, 48000)
                self.assertTrue(np.isfinite(inv).all())
        h = sim.harness(fakes, self, room=sim.default_room(loop=(3, 1)))
        result = tools.call(h.ctx, 'measure_sweep', {'channel': 'left', 'sweep_seconds': 1.5,
                                                     'freq_min_hz': 100.0, 'freq_max_hz': 400.0})
        self.assertTrue(math.isfinite(result['timing']['arrival_ms']))


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class Persistence(unittest.TestCase):
    def test_exports_are_private_and_importable(self):
        h = sim.harness(fakes, self)
        result = sweep(h, 'left', label='seat L')
        detail = tools.call(h.ctx, 'measure_get', {'measurement_id': result['measurement_id']})
        directory = Path(detail['artifacts']['directory'])
        self.assertEqual(sorted(p.name for p in directory.iterdir()),
                         ['impulse.wav', 'measurement.json', 'response-rew.txt', 'response.frd'])
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(directory.parent.stat().st_mode), 0o700)
        for path in directory.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
        meta = json.loads((directory / 'measurement.json').read_text())
        for key in ('channel', 'settings', 'timing', 'quality', 'stack', 'measured_at', 'calibration', 'position_id'):
            self.assertIn(key, meta)
        self.assertEqual(meta['timing']['timing_source'], 'loopback')
        with wave.open(str(directory / 'impulse.wav'), 'rb') as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 4, 48000))
            self.assertGreater(wav.getnframes(), 1000)
        rew_text = (directory / 'response-rew.txt').read_text()
        imported = tools.call(h.ctx, 'room_import_measurement', {'text': rew_text, 'channel': 'left'})
        self.assertGreater(imported['points'], 100)
        frd = (directory / 'response.frd').read_text().split('\n')[0].split()
        self.assertEqual(len(frd), 3)
        [float(v) for v in frd]
        self.assertFalse(list(Path(h.config.state_dir, 'measure-work').iterdir()))  # work files removed

    def test_bounded_retention(self):
        h = sim.harness(fakes, self, measurement={'retention': 2})
        for _ in range(3):
            sweep(h, 'left', sweep_seconds=1.5)
        root = Path(h.config.state_dir) / measure.ARTIFACT_DIR
        self.assertEqual(len([p for p in root.iterdir() if p.is_dir()]), 2)

    def test_store_failure_leaves_no_partial_directory(self):
        h = sim.harness(fakes, self)
        original = measure.export_text
        measure.export_text = lambda *a, **k: (_ for _ in ()).throw(OSError('disk full'))
        self.addCleanup(setattr, measure, 'export_text', original)
        with self.assertLogs('garage_audio.ops_mcp', 'ERROR'), self.assertRaises(OpsError):
            sweep(h, 'left', sweep_seconds=1.5)
        root = Path(h.config.state_dir) / measure.ARTIFACT_DIR
        self.assertEqual([p.name for p in root.iterdir()], [])


class Calibration(unittest.TestCase):
    def umik(self, header='"Sens Factor =-0.7dB, AGain =18dB, SERNO: 0000000"'):
        rows = [f'{10.0 * 2 ** (i / 6.0):.3f}\t{0.5 * math.sin(i / 5.0):.3f}' for i in range(61)]
        return header + '\n' + '\n'.join(rows) + '\n'

    def test_umik_style(self):
        cal = measure.parse_calibration(self.umik(), 'umik 90deg')
        self.assertEqual(cal['sensitivity_factor_db'], -0.7)
        self.assertEqual(cal['again_db'], 18.0)
        self.assertEqual(cal['orientation'], '90')
        self.assertEqual(len(cal['points']), 61)

    def test_generic_and_orientation(self):
        generic = '\n'.join(f'{f} {d}' for f, d in ((20, 1.0), (100, 0.5), (1000, 0.0), (10000, -1.0), (20000, -2.0)))
        self.assertEqual(measure.parse_calibration(generic, 'cal')['orientation'], 'unknown')
        self.assertEqual(measure.parse_calibration(generic, 'cal 0 deg')['orientation'], '0')
        self.assertEqual(measure.parse_calibration(generic, 'cal', '90')['orientation'], '90')
        self.assertIsNone(measure.parse_calibration(generic, 'cal')['sensitivity_factor_db'])
        alt = 'Sensitivity -36.5 dBFS\n' + generic
        self.assertEqual(measure.parse_calibration(alt, 'cal')['sensitivity_factor_db'], -36.5)
        short = '"Sens Factor =-.7dB, SERNO: 0000000"\n' + generic
        self.assertEqual(measure.parse_calibration(short, 'cal')['sensitivity_factor_db'], -0.7)

    def test_invalid(self):
        for text in ('', 'not a file', '100 0\n200 0\n', '20 0\n1000 50\n20000 0\n'):
            with self.subTest(text=text), self.assertRaises(OpsError) as caught:
                measure.parse_calibration(text, 'bad')
            self.assertEqual(caught.exception.code, 'calibration_invalid')

    def test_offsets_interpolate_and_hold_edges(self):
        pts = [[100.0, 0.0], [1000.0, 3.0]]
        self.assertEqual(measure.calibration_offsets(pts, [50.0, 100.0, 2000.0]), [0.0, 0.0, 3.0])
        self.assertAlmostEqual(measure.calibration_offsets(pts, [math.sqrt(1e5)])[0], 1.5)

    def test_import_and_list(self):
        h = fakes.Harness(self)
        out = tools.call(h.ctx, 'measure_import_calibration', {'text': self.umik(), 'name': 'mic', 'orientation': '0'})
        self.assertIn('horizontally', out['mic_orientation_advice'])
        listed = tools.call(h.ctx, 'measure_list_calibrations', {})['calibrations']
        self.assertEqual([c['calibration_id'] for c in listed], [out['calibration_id']])


UMIK_CAL = {'sensitivity_factor_db': -1.378, 'points': [[10.0, 0.0], [1000.0, 0.0], [20000.0, 0.0]]}
NOMINAL_MIC = {'kind': 'usb_calibrated', 'dbfs_at_94db_spl': -18.0, 'max_spl_db': 85.0}


def umik_text(sens='-1.378'):
    head = f'"Sens Factor ={sens}dB, SERNO: 7001234"\n' if sens is not None else ''
    return head + '10\t0.0\n100\t0.0\n1000\t0.0\n10000\t0.0\n20000\t0.0\n'


class SplArithmetic(unittest.TestCase):
    """spl_db = capture_dbfs - (dbfs_at_94db_spl + sensitivity_factor_db) + 94 (stdlib; sign unverified)."""

    def test_offset_and_estimate(self):
        self.assertAlmostEqual(measure.spl_offset(NOMINAL_MIC, UMIK_CAL), 94.0 + 18.0 + 1.378)
        # A capture at the nominal reference level of this microphone reads 94 dB SPL.
        self.assertAlmostEqual(measure.spl_estimate(-18.0 - 1.378, NOMINAL_MIC, UMIK_CAL), 94.0)
        self.assertAlmostEqual(measure.spl_estimate(-40.0, NOMINAL_MIC, UMIK_CAL), -40.0 + 19.378 + 94.0, places=2)
        zero_sens = {**UMIK_CAL, 'sensitivity_factor_db': 0.0}
        self.assertAlmostEqual(measure.spl_estimate(-18.0, NOMINAL_MIC, zero_sens), 94.0)

    def test_no_basis_without_both_numbers(self):
        self.assertIsNone(measure.spl_offset({**NOMINAL_MIC, 'dbfs_at_94db_spl': None}, UMIK_CAL))
        self.assertIsNone(measure.spl_offset(NOMINAL_MIC, {**UMIK_CAL, 'sensitivity_factor_db': None}))
        self.assertIsNone(measure.spl_offset(NOMINAL_MIC, None))
        self.assertIsNone(measure.spl_estimate(-20.0, NOMINAL_MIC, None))
        self.assertIsNone(measure.sweep_spl(NOMINAL_MIC, None, -30.0, [0.0, 1.0]))

    def test_tone_estimate_removes_the_calibration_curve(self):
        cal = {'sensitivity_factor_db': 0.0, 'points': [[10.0, 2.0], [20000.0, 2.0]]}
        self.assertAlmostEqual(measure.spl_estimate(-18.0, NOMINAL_MIC, cal, 1000.0), 92.0)

    def test_sweep_view_is_one_offset_on_the_transfer_curve(self):
        spl = measure.sweep_spl(NOMINAL_MIC, UMIK_CAL, -30.0, [-8.0, -6.0, -7.0])
        self.assertEqual(spl['spl_basis'], 'nominal_unverified')
        self.assertAlmostEqual(spl['response_offset_db'], -30.0 + 113.378, places=3)
        self.assertAlmostEqual(spl['spl_estimate_db'], -7.0 - 30.0 + 113.378, places=2)

    def test_export_column_header_wording(self):
        self.assertEqual(measure.export_column_header(None), 'Freq(Hz) dB Phase(degrees)')
        self.assertEqual(measure.export_column_header({'spl_basis': 'nominal_unverified'}),
                         'Freq(Hz) SPL(dB) Phase(degrees)')


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class SplEstimate(unittest.TestCase):
    def make(self, mic, room=None, **measurement):
        h = sim.harness(fakes, self, room=room, measurement={'mic': mic, 'sweep_seconds': 1.5, **measurement})
        tools.call(h.ctx, 'measure_import_calibration', {'text': umik_text(), 'name': 'mic 90deg'})
        return h

    def noisy(self):
        # Loud background: the target SNR is out of reach, so only a limit can end the level check.
        return sim.default_room(noise_dbfs=-55.0, loop=(3, 1))

    def test_level_check_stops_at_max_spl(self):
        mic = {'kind': 'usb_calibrated', 'dbfs_at_94db_spl': -18.0, 'max_spl_db': 70.0}
        h = self.make(mic, room=self.noisy(), target_snr_db=80.0)
        out = tools.call(h.ctx, 'measure_level_check', {'channel': 'left'})
        self.assertEqual(out['stop_reason'], 'max_spl')
        self.assertEqual((out['spl_basis'], out['max_spl_db']), ('nominal_unverified', 70.0))
        estimates = [step['spl_estimate_db'] for step in out['steps']]
        self.assertGreater(len(estimates), 1)                      # it did step up first
        self.assertEqual(estimates, sorted(estimates))
        self.assertTrue(all(step['spl_basis'] == 'nominal_unverified' for step in out['steps']))
        self.assertLessEqual(estimates[-1], 70.0 + 0.5)            # never meaningfully past the limit
        self.assertGreaterEqual(estimates[-1], 70.0 - 0.5)
        self.assertLessEqual(out['spl_estimate_db'], 70.0 + 0.01)
        self.assertLess(out['chosen_level_dbfs'], h.config.measure_policy.sweep_level_max_dbfs)
        self.assertEqual(out['confirmation']['level_dbfs'], out['chosen_level_dbfs'])
        # The arithmetic of one step: tone level (dBFS RMS) -> SPL.
        first = out['steps'][0]
        self.assertAlmostEqual(first['spl_estimate_db'], first['tone_dbfs'] + 18.0 + 1.378 + 94.0, places=1)
        # The same room without an SPL reference runs on to the level cap.
        h = self.make({'kind': 'usb_calibrated'}, room=self.noisy(), target_snr_db=80.0)
        free = tools.call(h.ctx, 'measure_level_check', {'channel': 'left'})
        self.assertNotEqual(free['stop_reason'], 'max_spl')
        self.assertIsNone(free['spl_basis'])
        self.assertNotIn('spl_estimate_db', free['steps'][0])
        self.assertGreater(free['chosen_level_dbfs'], out['chosen_level_dbfs'])

    def test_a_first_tone_above_max_spl_is_backed_off(self):
        mic = {'kind': 'usb_calibrated', 'dbfs_at_94db_spl': -18.0, 'max_spl_db': 60.0}
        h = self.make(mic, room=self.noisy(), target_snr_db=80.0)
        out = tools.call(h.ctx, 'measure_level_check', {'channel': 'left'})
        self.assertEqual((out['stop_reason'], len(out['steps'])), ('max_spl', 1))
        over = out['steps'][0]['spl_estimate_db'] - 60.0
        self.assertGreater(over, 0.0)
        self.assertAlmostEqual(out['chosen_level_dbfs'], out['steps'][0]['level_dbfs'] - over, places=1)
        self.assertAlmostEqual(out['spl_estimate_db'], 60.0, places=1)

    def export(self, h, result):
        detail = tools.call(h.ctx, 'measure_get', {'measurement_id': result['measurement_id']})
        directory = Path(detail['artifacts']['directory'])
        lines = (directory / 'response-rew.txt').read_text().split('\n')
        head = [line for line in lines if line.startswith('*')]
        rows = [[float(v) for v in line.split()] for line in lines if line and not line.startswith('*')]
        frd = [[float(v) for v in line.split()] for line in (directory / 'response.frd').read_text().split('\n')
               if line]
        return head, rows, frd, json.loads((directory / 'measurement.json').read_text())

    def test_export_says_db_without_an_spl_basis(self):
        h = sim.harness(fakes, self, measurement={'sweep_seconds': 1.5})
        result = sweep(h, 'left')
        head, rows, frd, meta = self.export(h, result)
        self.assertEqual(head[-1], '* Freq(Hz) dB Phase(degrees)')
        self.assertFalse(any('SPL' in line for line in head))
        self.assertIsNone(result['spl_basis'])
        self.assertIsNone(meta['spl'])
        _freqs, dbs, record = points(h, result['measurement_id'])
        self.assertIsNone(record['spl'])
        self.assertAlmostEqual(rows[10][1], dbs[10], places=2)     # exported as measured: relative dB
        self.assertEqual(rows, frd)

    def test_export_says_spl_only_with_an_spl_basis(self):
        h = self.make({'kind': 'usb_calibrated', 'dbfs_at_94db_spl': -18.0})
        result = sweep(h, 'left')
        head, rows, frd, meta = self.export(h, result)
        self.assertEqual(head[-1], '* Freq(Hz) SPL(dB) Phase(degrees)')
        self.assertTrue(any('nominal_unverified' in line for line in head))
        self.assertEqual(result['spl_basis'], 'nominal_unverified')
        offset = result['spl']['response_offset_db']
        self.assertAlmostEqual(offset, result['settings']['level_dbfs'] + 113.378, places=2)
        _freqs, dbs, record = points(h, result['measurement_id'])
        self.assertEqual(record['spl']['spl_basis'], 'nominal_unverified')
        self.assertEqual(meta['spl']['response_offset_db'], offset)
        # Stored points stay relative (what the EQ fit and alignment use); only the files are shifted.
        self.assertIn('digital transfer', record['units'])
        for i in (0, 50, len(rows) - 1):
            self.assertAlmostEqual(rows[i][1], dbs[i] + offset, places=2)
        self.assertEqual(rows, frd)
        self.assertAlmostEqual(result['spl_estimate_db'], sorted(dbs)[len(dbs) // 2] + offset, delta=0.5)

    def test_ten_channel_interface_capture_with_the_mic_on_the_last_input(self):
        room = sim.default_room(mic_channel=9)
        h = sim.harness(fakes, self, room=room, measurement={
            'capture_channels': 10, 'mic_channel': 9, 'loopback': None, 'sweep_seconds': 1.5})
        result = sweep(h, 'right')
        self.assertEqual(result['quality']['status'], 'ok', result['quality'])
        self.assertEqual(tools.call(h.ctx, 'measure_status', {})['mic_channel'], 9)
        wrong = sim.harness(fakes, self, room=sim.default_room(mic_channel=9), measurement={
            'capture_channels': 10, 'mic_channel': 3, 'loopback': None, 'sweep_seconds': 1.5})
        self.assertEqual(sweep(wrong, 'right')['quality']['status'], 'redo')   # an empty input is noticed


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class WorkerModeUsbMic(unittest.TestCase):
    def test_separate_clocks_are_noted_on_usb_results_only(self):
        h = sim.worker_harness(fakes, self, measurement={'mic': {'kind': 'usb_calibrated'}})
        h.worker.measure_grant = True
        with self.assertRaises(OpsError) as caught:
            sweep(h, 'left')
        self.assertEqual(caught.exception.code, 'calibration_required')
        self.assertEqual(h.worker.programs, [])                    # the worker was never asked to play
        tools.call(h.ctx, 'measure_import_calibration', {'text': umik_text(), 'name': 'mic 90deg'})
        result = sweep(h, 'left')
        self.assertTrue(any('separate clocks' in note for note in result['notes']), result['notes'])
        self.assertEqual(result['timing']['timing_confidence'], 'low')
        self.assertIn('separate', result['timing']['clocks'])
        self.assertEqual(result['settings']['mic_kind'], 'usb_calibrated')
        record = h.ctx.history.get(result['measurement_id'])
        self.assertIn('separate clocks', record['notes'])
        plain = sim.worker_harness(fakes, self)
        plain.worker.measure_grant = True
        other = sweep(plain, 'left')
        self.assertFalse(any('separate clocks' in note for note in other['notes']))
        self.assertNotIn('clocks', other['timing'])


class FakeRew:
    """Fake REW REST API. In blocking mode the measure command returns only when the measurement is
    done (after ``measure_seconds``) or cancelled; measurements are numbered from 1."""

    def __init__(self, measure_seconds=0.05, rate=48000, as_list=False, blocking=False, existing=0,
                 measure_command='Measure'):
        self.calls, self.measurements = [], [str(i + 1) for i in range(existing)]
        self.measure_seconds, self.rate, self.as_list = measure_seconds, rate, as_list
        self.blocking, self.measure_command = blocking, measure_command
        self.cancelled = threading.Event()
        self.lock = threading.Lock()

    @staticmethod
    def floats(values):
        return base64.b64encode(struct.pack(f'>{len(values)}f', *values)).decode()

    def __call__(self, method, url, body, timeout):
        path = url.split('4735', 1)[1]
        with self.lock:
            self.calls.append((method, path, body))
        if path == '/application/blocking':
            if method == 'GET':
                return 200, self.blocking
            self.blocking = body
            return 200, None
        if path == '/measurements':
            with self.lock:
                items = list(self.measurements)
            return 200, ([{'title': 't'} for _ in items] if self.as_list else {m: {'title': 't'} for m in items})
        if path == '/measure/command' and body == {'command': 'Cancel'}:
            self.cancelled.set()
            return 200, None
        if path == '/measure/command' and body == {'command': self.measure_command}:
            assert self.blocking is True, 'the measure command must run in blocking mode'
            if self.cancelled.wait(min(self.measure_seconds, timeout)):
                return 200, None  # cancelled: nothing stored
            if self.measure_seconds > timeout:
                raise OSError('timed out')
            with self.lock:
                self.measurements.append(str(len(self.measurements) + 1))
            return 200, None
        if path == '/measure/command':
            return 400, None
        if path.endswith('/frequency-response'):
            mags = [80.0 + 3.0 * math.exp(-0.5 * (math.log2(20.0 * 2 ** (i / 48.0) / 60.0) / 0.2) ** 2)
                    for i in range(48 * 10)]
            return 200, {'startFreq': 20.0, 'ppo': 48, 'magnitude': self.floats(mags),
                         'phase': self.floats([0.0] * len(mags))}
        if path.endswith('/impulse-response'):
            ir = [0.0] * 4800
            ir[240] = 1.0
            return 200, {'sampleRate': self.rate, 'startTime': -0.001, 'data': self.floats(ir)}
        return 200, None


class RewReplyNumbers(unittest.TestCase):
    """Untrusted numbers and broken transports, on the backend alone (no numpy needed)."""

    BAD = ('NaN', math.nan, math.inf, 'text', [1], True)

    def fetch(self, fr=None, ir=None, count=480, drop=(), notes=None, ir_error=None):
        from garage_audio.ops_mcp import measure_rew
        reply = {'startFreq': 20.0, 'ppo': 48, 'magnitude': FakeRew.floats([80.0 + i % 7 for i in range(count)]),
                 **(fr or {})}
        impulse = {'sampleRate': 48000, 'startTime': -0.001, 'data': FakeRew.floats([0.0] * 240 + [1.0] + [0.0] * 99),
                   **(ir or {})}
        for key in drop:
            del reply[key]

        def transport(_method, url, _body, _timeout):
            if url.endswith('/frequency-response'):
                return 200, reply
            if isinstance(ir_error, Exception):
                raise ir_error
            return ir_error or 200, impulse
        backend = measure_rew.RewBackend(measure_rew.RewClient('http://127.0.0.1:4735', 5, transport))
        if notes is not None:
            backend.notes = notes
        return backend._fetch('1', 20.0, 20000.0)

    def refused(self, text, **kwargs):
        with self.assertRaises(OpsError) as caught:
            self.fetch(**kwargs)
        self.assertEqual(caught.exception.code, 'rew_error')
        self.assertIn(text, caught.exception.message)
        return caught.exception.message

    def test_unusable_numbers_are_refused(self):
        cases = (('startFreq', 'fr', {}, (None, 0, -20, 100001, 10 ** 400)),
                 ('ppo', 'fr', {}, (-48, 10001)),
                 ('freqStep', 'fr', {'ppo': None}, (-1, 10001)))
        for field, part, base, outside in cases:
            for value in self.BAD + outside:
                with self.subTest(field=field, value=repr(value)[:20]):
                    self.refused(f'field {field} ', **{part: {**base, field: value}})

    def test_message_does_not_echo_the_value(self):
        self.assertNotIn('zebra', self.refused('startFreq', fr={'startFreq': 'zebra'}))

    def test_unusable_axis_is_refused(self):
        # Overflow, infinite exponent, and steps too small to change the frequency.
        for fr in ({'ppo': 1e-3}, {'ppo': 5e-324}, {'ppo': None, 'freqStep': 1e-300}):
            with self.subTest(fr=fr):
                self.refused('unusable frequency axis', fr=fr)

    def test_existing_messages_are_kept(self):
        for step in (0, None, ''):
            with self.subTest(step=step):
                self.refused('neither ppo nor freqStep', fr={'ppo': 0, 'freqStep': step})
        self.refused('neither ppo nor freqStep', drop=('ppo',))
        for count in (0, 1):
            with self.subTest(count=count):
                self.refused('too short', count=count)
        self.refused('does not cover the requested range', count=10)

    def test_valid_replies_are_unchanged(self):
        expected = self.fetch()
        self.assertEqual(expected['grid'][0], 20.0)
        self.assertEqual(expected['grid'][-1], 20000.0)  # clipped to the requested range
        self.assertEqual(expected['timing']['arrival_ms'], 4.0)
        self.assertEqual(expected['impulse_rate'], 48000)
        text = self.fetch(fr={'startFreq': '20', 'ppo': '48.0'}, ir={'sampleRate': '48000', 'startTime': '-0.001'})
        self.assertEqual(text, expected)
        for ppo in (0, None, ''):
            with self.subTest(ppo=ppo):
                linear = self.fetch(fr={'ppo': ppo, 'freqStep': 5})
                self.assertEqual(linear['grid'][-1], 20.0 + 479 * 5.0)
        defaults = self.fetch(ir={'sampleRate': None, 'startTime': None})
        self.assertEqual(defaults['impulse_rate'], 48000)
        self.assertEqual(defaults['timing']['arrival_ms'], 5.0)
        self.assertEqual(self.fetch(ir={'sampleRate': 0, 'startTime': 0}), defaults)

    def test_huge_phase_returns_at_once(self):
        box = {}

        def work():
            try:
                self.fetch(fr={'phase': FakeRew.floats([0.0, 1e30] + [0.0] * 478)})
            except OpsError as error:
                box['error'] = error
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(1.0)
        self.assertFalse(worker.is_alive(), 'the phase unwrap does not end')
        self.assertEqual(box['error'].code, 'rew_error')
        self.assertIn('phase is outside', box['error'].message)

    def test_phase_length_and_range(self):
        for count in (1, 479, 481):
            with self.subTest(count=count):
                self.refused('different lengths', fr={'phase': FakeRew.floats([0.0] * count)})
        for value in (1000001.0, -1000001.0):
            with self.subTest(value=value):
                self.refused('phase is outside', fr={'phase': FakeRew.floats([0.0] * 479 + [value])})
        self.fetch(fr={'phase': FakeRew.floats([1000000.0, -1000000.0] * 240)})
        flat = self.fetch(fr={'phase': FakeRew.floats([0.0] * 480)})
        for phase in (None, ''):
            with self.subTest(phase=phase):
                self.assertEqual(self.fetch(fr={'phase': phase}), flat)

    @staticmethod
    def old_unwrap(phases):
        """The loop the bounded unwrap replaced."""
        unwrapped, offset, prev = [], 0.0, None
        for p in phases:
            if prev is not None:
                while p + offset - prev > 180:
                    offset -= 360
                while p + offset - prev < -180:
                    offset += 360
            prev = p + offset
            unwrapped.append(prev)
        return unwrapped

    def test_unwrap_matches_the_old_loop(self):
        from garage_audio.ops_mcp import measure_rew
        rng = random.Random(11)
        sequences = []
        for n in range(200):
            span = (180.0, 720.0, 5000.0, 100000.0)[n % 4]
            values = [rng.uniform(-span, span) for _ in range(300)]
            sequences.append(list(struct.unpack('>300f', struct.pack('>300f', *values))))  # as REW sends them
        sequences += [[0.0, 180.0, 0.0, -180.0, 0.0], [0.0, 540.0, 0.0, -540.0], [-180.0, 180.0, -180.0],
                      [0.0, 360.0, 720.0, -360.0], [90.0, -90.0, 90.0, 270.0, 450.0], [0.0, 900.0, -900.0], [], [7.0],
                      # Steps just above half a turn after many turns: a rounded division miscounts some of these.
                      *([-(2.0 ** -33), 360.0 * k + 180.0] for k in range(1400, 2700)),
                      # The rounded remainder lands just above, or exactly on, half a turn.
                      [13.446933034555713, 553.4469330345557], [2.0 ** -37, -541980.0],
                      [1000000.0, -1000000.0] * 50]
        for n in range(3000):  # random walks in odd half turns, a hair off
            values = [rng.uniform(-180, 180)]
            turns = (1, 3, 50, 2700)[n % 4]
            for _ in range(40):
                value = values[-1] + 180.0 * (2 * rng.randint(-turns, turns) + 1)
                value += rng.choice((0.0, 1.0, -1.0)) * 2.0 ** -rng.randint(20, 50)
                values.append(value if abs(value) <= 1e6 else rng.uniform(-180, 180))
            sequences += [values, list(struct.unpack('>41f', struct.pack('>41f', *values)))]
        for i, phases in enumerate(sequences):
            with self.subTest(i=i):
                self.assertEqual(measure_rew._unwrap(phases), self.old_unwrap(phases))
        self.assertEqual(measure_rew._unwrap([0.0, 180.0, 0.0, -180.0]), [0.0, 180.0, 0.0, -180.0])
        self.assertEqual(measure_rew._unwrap([0.0, 540.0]), [0.0, 180.0])
        self.assertEqual(measure_rew._unwrap([0.0, -540.0]), [0.0, -180.0])
        self.assertAlmostEqual(measure_rew._unwrap([13.446933034555713, 553.4469330345557])[1], -166.553066965, places=6)
        self.assertEqual(measure_rew._unwrap([2.0 ** -37, -541980.0])[1], 180.0)

    def test_unusable_impulse_keeps_the_frequency_response(self):
        good = self.fetch()
        cases = [('data', v) for v in ('%%%', 'AAA=', [1], 5, True, FakeRew.floats([0.0, math.nan]),
                                       FakeRew.floats([math.inf]))]
        cases += [('sampleRate', v) for v in self.BAD + (False, 7999, 768001, -48000)]
        cases += [('startTime', v) for v in self.BAD + (False, -3601, 3601, 10 ** 400)]
        for field, value in cases:
            with self.subTest(field=field, value=repr(value)[:20]):
                notes = []
                result = self.fetch(ir={field: value}, notes=notes)
                self.assertEqual(len(notes), 1)
                self.assertIn('impulse response was unusable', notes[0])
                self.assertIsNone(result['timing']['arrival_ms'])
                self.assertEqual([k for k in result if k.startswith('impulse')], [])
                self.assertEqual(result['magnitude_db'], good['magnitude_db'])
                self.assertEqual(result['phase_rad'], good['phase_rad'])

    def test_absent_impulse_adds_no_note(self):
        for data in (None, ''):
            with self.subTest(data=data):
                notes = []
                result = self.fetch(ir={'data': data, 'sampleRate': 'NaN'}, notes=notes)
                self.assertEqual(notes, [])
                self.assertIsNone(result['timing']['arrival_ms'])
                self.assertNotIn('impulse', result)

    def test_impulse_call_errors_stay_errors(self):
        for error, code in ((500, 'rew_error'), (OSError('refused'), 'rew_unreachable')):
            with self.subTest(code=code), self.assertRaises(OpsError) as caught:
                self.fetch(ir_error=error)
            self.assertEqual(caught.exception.code, code)

    def test_transport_failures(self):
        from garage_audio.ops_mcp import measure_rew
        for error, code in ((http.client.IncompleteRead(b'x', 9), 'rew_error'),
                            (http.client.BadStatusLine('x'), 'rew_error'),
                            (RecursionError('nested'), 'rew_error'),
                            (http.client.RemoteDisconnected('gone'), 'rew_unreachable'),
                            (OSError('refused'), 'rew_unreachable'),
                            (OpsError('kept', 'as is'), 'kept')):
            calls = []

            def transport(*args, error=error, calls=calls):
                calls.append(args)
                raise error
            with self.subTest(error=type(error).__name__), self.assertRaises(OpsError) as caught:
                measure_rew.RewClient('http://127.0.0.1:4735', 5, transport).call('version')
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(len(calls), 1)  # never repeated
            if code == 'rew_error':
                self.assertEqual(caught.exception.message, 'REW returned an unreadable response')


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class RewBackend(unittest.TestCase):
    def make(self, rew, **rew_config):
        h = sim.harness(fakes, self, measurement={'backend': 'rew',
                                                  'rew': {'url': 'http://127.0.0.1:4735', **rew_config}})
        h.ctx.measure_capture = None
        h.ctx.rew_transport = rew
        return h

    def test_sweep_via_rew(self):
        rew = FakeRew(existing=2)
        h = self.make(rew)
        result = sweep(h, 'left')
        self.assertEqual(result['settings']['backend'], 'rew')
        self.assertEqual(result['settings']['rew_measurement_id'], '3')  # 1-based: two existed before
        self.assertIn(('GET', '/measurements/3/frequency-response', None), rew.calls)
        # Blocking mode read first, switched on for the measure command, then restored to off.
        blocking = [(m, b) for m, p, b in rew.calls if p == '/application/blocking']
        self.assertEqual(blocking, [('GET', None), ('POST', True), ('POST', False)])
        self.assertIs(rew.blocking, False)
        self.assertTrue(any('Pro licence' in n for n in result['notes']))
        self.assertEqual(result['timing']['timing_source'], 'rew')
        self.assertAlmostEqual(result['timing']['arrival_ms'], 4.0, places=3)
        self.assertEqual(result['quality']['status'], 'warn')
        level = [b for m, p, b in rew.calls if p == '/measure/level'][0]
        self.assertLessEqual(level['value'], h.config.measure_policy.start_level_dbfs)
        self.assertTrue(any('never the DAC' in n for n in result['notes']))
        freqs, dbs, _rec = points(h, result['measurement_id'])
        self.assertAlmostEqual(sim.peak_near(freqs, dbs, 60.0)[1], 83.0, delta=0.1)
        for tool in ('measure_noise_check', 'measure_level_check'):
            with self.subTest(tool=tool), self.assertRaises(OpsError) as caught:
                tools.call(h.ctx, tool, {'channel': 'left'} if 'level' in tool else {})
            self.assertEqual(caught.exception.code, 'not_supported')

    def test_rew_abort_cancels(self):
        rew = FakeRew(measure_seconds=60)  # the blocking measure call would hang for a minute
        h = self.make(rew)
        out = {}

        def run():
            try:
                sweep(h, 'left')
            except OpsError as error:
                out['code'] = error.code
        worker = threading.Thread(target=run)
        worker.start()
        deadline = time.monotonic() + 5
        while measure.runtime(h.ctx).active is None and time.monotonic() < deadline:
            time.sleep(0.01)
        while not any(b == {'command': 'Measure'} for _m, _p, b in rew.calls) and time.monotonic() < deadline:
            time.sleep(0.01)
        started = time.monotonic()
        tools.call(h.ctx, 'measure_abort', {})
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertLess(time.monotonic() - started, 3.0)  # did not wait for the blocking call to time out
        self.assertEqual(out.get('code'), 'measurement_aborted')
        self.assertIn(('POST', '/measure/command', {'command': 'Cancel'}), rew.calls)
        self.assertIs(rew.blocking, False)  # restored even on abort

    def test_rew_deadline_cancels_blocking_measure(self):
        from garage_audio.ops_mcp import measure_rew
        rew = FakeRew(measure_seconds=60, blocking=True)
        backend = measure_rew.RewBackend(measure_rew.RewClient('http://127.0.0.1:4735', 30, rew))
        started = time.monotonic()
        result = backend.sweep(f1=20, f2=20000, seconds=1, rate=48000, level_dbfs=-40, title='t',
                               should_stop=lambda: False, deadline=time.monotonic() + 0.3)
        self.assertEqual(result, {'status': 'timeout'})
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertIn(('POST', '/measure/command', {'command': 'Cancel'}), rew.calls)
        self.assertIs(rew.blocking, True)  # it was on before: left on
        self.assertEqual(rew.measurements, [])

    def test_list_shaped_measurements_are_one_based(self):
        rew = FakeRew(as_list=True, existing=1)
        h = self.make(rew)
        result = sweep(h, 'left')
        self.assertEqual(result['settings']['rew_measurement_id'], '2')
        self.assertIn(('GET', '/measurements/2/impulse-response', None), rew.calls)

    def test_protocol_table_is_configurable_and_validated(self):
        rew = FakeRew(measure_command='SweepMeasure')
        h = self.make(rew, protocol={'command.measure': 'SweepMeasure'})
        self.assertEqual(sweep(h, 'left')['settings']['rew_measurement_id'], '1')
        self.assertIn(('POST', '/measure/command', {'command': 'SweepMeasure'}), rew.calls)
        for bad in ({'path.nope': '/x'}, {'path.measurements': '/a/../b'}, {'path.frequency_response': '/m/fr'},
                    {'path.command': 'http://elsewhere/x'}, {'command.cancel': 'Cancel; rm'}, {'index_base': 2},
                    {'index_base': True}):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                sim.harness(fakes, self, measurement={'backend': 'rew', 'rew': {'url': 'http://127.0.0.1:4735',
                                                                                'protocol': bad}})

    def test_unreachable(self):
        def down(*_args):
            raise OSError('refused')
        h = self.make(down)
        with self.assertRaises(OpsError) as caught:
            sweep(h, 'left')
        self.assertEqual(caught.exception.code, 'rew_unreachable')
        self.assertIsNone(measure.runtime(h.ctx).active)

    def truncated_blocking(self, method_to_break, blocking):
        """A sweep during which the reply to ``method_to_break`` blocking is cut off once, after REW acted on it."""
        rew = FakeRew(blocking=blocking)
        broken = []

        def transport(method, url, body, timeout):
            reply = rew(method, url, body, timeout)
            if method == method_to_break and url.endswith('/application/blocking') and not broken:
                broken.append(body)
                raise http.client.IncompleteRead(b'tr', 2)
            return reply
        h = self.make(transport)
        with self.assertRaises(OpsError) as caught:
            sweep(h, 'left')
        self.assertEqual(caught.exception.code, 'rew_error')
        self.assertEqual(caught.exception.message, 'REW returned an unreadable response')
        self.assertEqual(len(broken), 1)
        self.assertIs(rew.blocking, blocking)
        self.assertEqual([c for c in rew.calls if c[1].startswith('/measure/')], [])
        self.assertIsNone(measure.runtime(h.ctx).active)
        self.assertEqual(tools.call(h.ctx, 'room_list_measurements', {})['measurements'], [])
        return [body for method, path, body in rew.calls if method == 'POST' and path == '/application/blocking']

    def test_truncated_blocking_set_restores_the_mode(self):
        self.assertEqual(self.truncated_blocking('POST', False), [True, False])
        self.assertEqual(self.truncated_blocking('POST', True), [True])  # it was on before: left on

    def test_truncated_blocking_get_starts_nothing(self):
        for blocking in (False, True):
            with self.subTest(blocking=blocking):
                self.assertEqual(self.truncated_blocking('GET', blocking), [])

    def test_other_blocking_read_failures_still_measure(self):
        for error in (OSError('refused'), OpsError('rew_error', 'REW returned invalid JSON'), None):
            rew = FakeRew()

            def transport(method, url, body, timeout, rew=rew, error=error):
                if method == 'GET' and url.endswith('/application/blocking'):
                    if error is None:
                        return 500, None
                    raise error
                return rew(method, url, body, timeout)
            with self.subTest(error=repr(error)):
                result = sweep(self.make(transport), 'left')
                self.assertEqual(sum('blocking mode could not be read' in n for n in result['notes']), 1)
                self.assertEqual(sum(b == {'command': 'Measure'} for _m, _p, b in rew.calls), 1)

    def test_non_finite_axis_stores_nothing(self):
        rew = FakeRew()

        def transport(method, url, body, timeout):
            status, value = rew(method, url, body, timeout)
            return status, ({**value, 'startFreq': 'NaN'} if url.endswith('/frequency-response') else value)
        h = self.make(transport)
        with self.assertRaises(OpsError) as caught:
            sweep(h, 'left')
        self.assertEqual(caught.exception.code, 'rew_error')
        self.assertIn('startFreq', caught.exception.message)
        self.assertEqual(tools.call(h.ctx, 'room_list_measurements', {})['measurements'], [])
        root = Path(h.config.state_dir) / measure.ARTIFACT_DIR
        self.assertEqual(list(root.iterdir()) if root.exists() else [], [])
        self.assertIsNone(measure.runtime(h.ctx).active)
        self.assertIs(rew.blocking, False)
        self.assertEqual(sum(b == {'command': 'Measure'} for _m, _p, b in rew.calls), 1)

    def test_unusable_impulse_is_stored_with_a_note(self):
        rew = FakeRew()

        def transport(method, url, body, timeout):
            status, value = rew(method, url, body, timeout)
            return status, ({**value, 'sampleRate': 'NaN'} if url.endswith('/impulse-response') else value)
        h = self.make(transport)
        result = sweep(h, 'left')
        text = 'impulse response was unusable'
        self.assertEqual(sum(text in n for n in result['notes']), 1)
        self.assertIsNone(result['timing']['arrival_ms'])
        freqs, dbs, record = points(h, result['measurement_id'])
        self.assertAlmostEqual(sim.peak_near(freqs, dbs, 60.0)[1], 83.0, delta=0.1)
        self.assertIn(text, record['notes'])
        folder = Path(result['files'])
        meta = json.loads((folder / 'measurement.json').read_text())
        self.assertEqual(sum(text in n for n in meta['notes']), 1)
        self.assertIsNone(meta['impulse'])
        self.assertFalse((folder / 'impulse.wav').exists())
        self.assertIs(rew.blocking, False)


class NoNumpy(unittest.TestCase):
    def test_server_core_works_and_measurement_reports_missing_extra(self):
        code = '''
import json, sys, tempfile
sys.modules["numpy"] = None
from garage_audio.ops_mcp import tools, content
from garage_audio.ops_mcp.config import DEFAULT, Config, _merge
from garage_audio.ops_mcp.context import Context
from garage_audio.ops_mcp.clients import Clients
from garage_audio.ops_mcp.errors import OpsError
tmp = tempfile.mkdtemp()
cfg = Config(_merge(DEFAULT, {"state_dir": tmp + "/state", "allow_write": True, "allow_measure": True,
                              "supervisor": {"status_root": tmp}}))
ctx = Context(cfg, Clients(system=None, ma=None, camilla=None))
out = {"tools": len(tools.describe(cfg)), "status": tools.call(ctx, "measure_status", {})["extra"]}
out["modes"] = len(tools.call(ctx, "room_modes", {"dimensions_m": {"length": 5, "width": 4, "height": 2.5}})["axial_modes"])
out["prompt"] = bool(content.get_prompt("guided-room-measurement")["text"])
errors = {}
for name, args in (("measure_sweep", {"channel": "left"}),
                   ("measure_level_check", {"channel": "left"}),
                   ("measure_noise_check", {})):
    try:
        tools.call(ctx, name, args)
    except OpsError as error:
        errors[name] = [error.code, error.message]
out["errors"] = errors
out["numpy_loaded"] = sys.modules.get("numpy") is not None
print(json.dumps(out))
'''
        env = {k: v for k, v in os.environ.items() if not k.startswith('GARAGE_OPS_MCP_')}
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, env=env, capture_output=True, text=True,
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(out['tools'], len(tools.TOOLS))
        self.assertFalse(out['status']['installed'])
        self.assertGreater(out['modes'], 3)
        self.assertTrue(out['prompt'])
        self.assertFalse(out['numpy_loaded'])
        for name in ('measure_sweep', 'measure_level_check', 'measure_noise_check'):
            self.assertEqual(out['errors'][name][0], 'measurement_extra_missing', name)
            self.assertIn('not installed', out['errors'][name][1])


if __name__ == '__main__':
    unittest.main()
