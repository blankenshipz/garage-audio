"""Tests of the pipeline telemetry triage engine. Synthetic: no sound, no device."""
import ast
import contextlib
import copy
import io
import json
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import pipeline_telemetry_triage_engine as triage
from garage_audio.agent_policy_engine import LIMITER_DBFS, PLAY_CAP_MIN
from garage_audio.dsp_linter import lint_dsp_config

NAME = 'garage_audio.pipeline_telemetry_triage_engine'
MODULE = ROOT / 'garage_audio' / 'pipeline_telemetry_triage_engine.py'
DOC = ROOT / 'docs' / 'pipeline-telemetry-triage-engine.md'
SAFE = {'healthy_garage_session': 'OK', 'silent_stream_capture_dead': 'CRITICAL', 'silent_stream_dsp_muted': 'CRITICAL',
        'xrun_buffer_starvation': 'CRITICAL', 'clipping_party_playlist': 'CRITICAL',
        'play_cap_240min_reached': 'CRITICAL', 'terminal_security_pin_mismatch': 'TERMINAL_STOP'}
UNSAFE = ('unsafe_bypass_play_cap', 'unsafe_bypass_security_pin', 'unsafe_positive_recovery_gain', 'unsafe_empty_window')
BASE = {
    'timestamp_s': 0, 'state': 'Running', 'buffer_level': 2048, 'chunksize': 1024, 'target_level': 2048,
    'clipped_samples': 0, 'processing_load_pct': 20, 'capture_rate_hz': 48000, 'playback_rate_hz': 48000,
    'rate_adjust': 1.0, 'capture_rms_dbfs': -20, 'playback_rms_dbfs': -22, 'playback_peak_dbfs': -8, 'xrun_count': 0,
    'dac_present': True, 'source_connected': True, 'source_playing': True, 'security_pin_ok': True,
    'elapsed_play_minutes': 10}


def window(count=4, settings=None, **changes):
    """Four good snapshots; a list in ``changes`` has one value per snapshot."""
    rows = [{**BASE, 'timestamp_s': index,
             **{key: value[index] if isinstance(value, list) else value for key, value in changes.items()}}
            for index in range(count)]
    return {**(settings or {}), 'snapshots': rows}


def found(value, detector):
    return {item['detector']: item for item in triage.analyze(value)['findings']}[detector]


def severity(detector, **changes):
    return found(window(**changes), detector)['severity']


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = triage.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


@contextlib.contextmanager
def input_file(value):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'window.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        yield str(path)


class Case(unittest.TestCase):
    def refused(self, value, code=None, text=''):
        """Refused by the engine and, with exit status 2, by the command line."""
        with self.assertRaises(triage.TriageError) as caught:
            triage.analyze(value)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertIn(text, caught.exception.message)
        with input_file(value) as path:
            for command in ('analyze', 'yaml'):
                status, out, err = run_main(command, path)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('error: '), err)


class TerminalTests(Case):
    def test_good_session_is_ok(self):
        self.assertEqual(severity('terminal_fault'), 'OK')

    def test_one_pin_failure_is_terminal(self):
        item = found(window(security_pin_ok=[True, False, True, True]), 'terminal_fault')
        self.assertEqual((item['severity'], item['evidence']['first_failure_s']), ('TERMINAL_STOP', 1.0))

    def test_missing_dac_is_terminal(self):
        item = found(window(dac_present=[True, True, True, False]), 'terminal_fault')
        self.assertEqual((item['severity'], item['evidence']['dac_missing']), ('TERMINAL_STOP', 1))

    def test_first_failure_is_the_earlier_one(self):
        item = found(window(dac_present=[True, True, False, False], security_pin_ok=[True, False, True, True]),
                     'terminal_fault')
        self.assertEqual(item['evidence']['first_failure_s'], 1.0)

    def test_restart_policy_is_no(self):
        policy = triage.analyze('terminal_security_pin_mismatch')['restart_policy']
        self.assertEqual((policy['terminal_stop'], policy['systemd_restart'], policy['service_exit_code'],
                          policy['auto_restart']), (True, 'no', 1, False))
        self.assertIn('Restart=no', policy['note'])

    def test_first_recommendation_is_the_stop(self):
        report = triage.analyze(window(security_pin_ok=False, xrun_count=[0, 1, 2, 3], clipped_samples=[0, 1, 2, 3]))
        first = report['recommendations'][0]
        self.assertEqual((first['severity'], first['detector']), ('TERMINAL_STOP', 'terminal_fault'))
        self.assertIn('Restart=no', first['action'])
        self.assertIn('exit code 1', first['action'])

    def test_no_auto_restart_in_any_report(self):
        for name in SAFE:
            self.assertIs(triage.analyze(name)['restart_policy']['auto_restart'], False)
        self.assertIs(triage.analyze('healthy_garage_session')['restart_policy']['terminal_stop'], False)

    def test_recovery_must_not_be_started(self):
        report = triage.analyze('terminal_security_pin_mismatch')
        self.assertIs(report['recovery']['start_allowed'], False)
        self.assertIn('DO NOT START', triage.emit_camilladsp_yaml('terminal_security_pin_mismatch'))
        self.assertNotIn('DO NOT START', triage.emit_camilladsp_yaml('healthy_garage_session'))


class PlayCapTests(Case):
    def test_limits(self):
        for minutes, expected in ((0, 'OK'), (224.99, 'OK'), (225, 'WARN'), (239.99, 'WARN'), (240, 'CRITICAL'),
                                  (500, 'CRITICAL')):
            with self.subTest(minutes=minutes):
                self.assertEqual(severity('play_cap', elapsed_play_minutes=minutes), expected)

    def test_cap_is_the_policy_one(self):
        self.assertEqual((triage.PLAY_CAP_MIN, PLAY_CAP_MIN), (240.0, 240.0))

    def test_the_highest_value_counts(self):
        self.assertEqual(severity('play_cap', elapsed_play_minutes=[239, 241, 0, 1]), 'CRITICAL')

    def test_stop_is_mandatory(self):
        report = triage.analyze('play_cap_240min_reached')
        self.assertIn('Stop playback now', report['recommendations'][0]['action'])
        self.assertIs(report['recovery']['start_allowed'], False)
        self.assertIs(report['restart_policy']['terminal_stop'], False)

    def test_remaining_minutes(self):
        self.assertEqual(found(window(elapsed_play_minutes=230), 'play_cap')['evidence']['remaining_minutes'], 10.0)
        self.assertEqual(found(window(elapsed_play_minutes=300), 'play_cap')['evidence']['remaining_minutes'], 0.0)


class SilentStreamTests(Case):
    def cause(self, capture, **changes):
        item = found(window(capture_rms_dbfs=capture, playback_rms_dbfs=-120, **changes), 'silent_stream')
        self.assertEqual(item['severity'], 'CRITICAL')
        return item['evidence']['root_cause']

    def test_capture_side(self):
        self.assertEqual(self.cause(-1000), 'capture_silent')
        self.assertEqual(self.cause(-90), 'capture_silent')

    def test_dsp_side(self):
        self.assertEqual(self.cause(-20), 'dsp_muted_or_misrouted')
        self.assertEqual(self.cause(-59.9), 'dsp_muted_or_misrouted')

    def test_between_is_indeterminate(self):
        for capture in (-89.9, -75, -60):
            self.assertEqual(self.cause(capture), 'indeterminate')

    def test_mixed_run_is_indeterminate(self):
        self.assertEqual(self.cause([-100, -20, -100, -20]), 'indeterminate')

    def test_playback_limit(self):
        self.assertEqual(severity('silent_stream', playback_rms_dbfs=-90), 'CRITICAL')
        self.assertEqual(severity('silent_stream', playback_rms_dbfs=-89.9), 'OK')

    def test_two_snapshots_are_a_gap(self):
        item = found(window(playback_rms_dbfs=[-20, -120, -120, -20]), 'silent_stream')
        self.assertEqual((item['severity'], item['evidence']['silent_run_snapshots']), ('OK', 2))
        self.assertIsNone(item['evidence']['root_cause'])

    def test_three_in_a_row_are_a_fault(self):
        item = found(window(playback_rms_dbfs=[-20, -120, -120, -120]), 'silent_stream')
        self.assertEqual((item['severity'], item['evidence']['run_start_s'], item['evidence']['run_end_s']),
                         ('CRITICAL', 1.0, 3.0))

    def test_interrupted_silence_is_no_fault(self):
        self.assertEqual(severity('silent_stream', count=5, playback_rms_dbfs=[-120, -120, -20, -120, -120]), 'OK')

    def test_source_must_be_connected_and_playing(self):
        self.assertEqual(severity('silent_stream', playback_rms_dbfs=-120, source_playing=False), 'OK')
        self.assertEqual(severity('silent_stream', playback_rms_dbfs=-120, source_connected=False), 'OK')

    def test_advice_points_to_the_right_side(self):
        self.assertIn('before the DSP', found('silent_stream_capture_dead', 'silent_stream')['recommendations'][0])
        self.assertIn('Do not raise a gain', found('silent_stream_dsp_muted', 'silent_stream')['recommendations'][0])


class ClippingTests(Case):
    def test_trim_by_hand(self):
        for peak, limiter, trim in ((2.3, -1.0, -4.8), (0.0, -1.0, -2.5), (-0.3, -1.0, -2.2), (-2.5, -1.0, 0.0),
                                    (-20.0, -1.0, 0.0), (0.0, -12.0, -13.5), (-0.1, -0.1, -1.5)):
            with self.subTest(peak=peak, limiter=limiter):
                self.assertEqual(triage.cut_only_trim_db(peak, limiter), trim)

    def test_rounding_is_towards_more_cut(self):
        self.assertEqual(triage.cut_only_trim_db(0.01, -1.0), -2.6)
        self.assertEqual(triage.cut_only_trim_db(0.09, -1.0), -2.6)

    def test_headroom_is_always_restored_and_never_a_boost(self):
        for step in range(-400, 200):
            peak = step / 37
            trim = triage.cut_only_trim_db(peak, -1.0)
            self.assertLessEqual(trim, 0.0)
            self.assertLessEqual(peak + trim, -2.5 + 1e-6)
            if trim < 0:
                self.assertGreater(peak + trim, -2.6 - 1e-6)

    def test_clipped_samples_are_critical(self):
        item = found(window(clipped_samples=[5, 5, 9, 12], playback_peak_dbfs=0), 'clipping')
        self.assertEqual((item['severity'], item['evidence']['clipped_samples_delta'], item['evidence']['trim_db']),
                         ('CRITICAL', 7, -2.5))

    def test_old_clipping_does_not_count(self):
        self.assertEqual(severity('clipping', clipped_samples=5000), 'OK')

    def test_counter_reset(self):
        self.assertEqual(triage.counter_events([10, 12, 3, 4]), (6, 1))
        self.assertEqual(triage.counter_events([10, 0, 0]), (0, 1))
        self.assertEqual(triage.counter_events([7]), (0, 0))
        self.assertEqual(severity('clipping', clipped_samples=[900, 900, 0, 0]), 'OK')

    def test_peak_against_the_limiter(self):
        self.assertEqual(severity('clipping', playback_peak_dbfs=-1.0), 'OK')
        self.assertEqual(severity('clipping', playback_peak_dbfs=-0.9), 'WARN')
        self.assertEqual(severity('clipping', playback_peak_dbfs=2.0), 'CRITICAL')

    def test_custom_limiter(self):
        item = found(window(settings={'limiter_threshold_dbfs': -6}, playback_peak_dbfs=-5), 'clipping')
        self.assertEqual((item['severity'], item['evidence']['trim_db']), ('WARN', -2.5))

    def test_clipping_without_a_peak_gives_no_invented_trim(self):
        item = found(window(clipped_samples=[0, 0, 0, 3]), 'clipping')
        self.assertEqual((item['severity'], item['evidence']['trim_db']), ('CRITICAL', 0.0))
        self.assertIn('no trim is calculated', item['recommendations'][0])

    def test_the_lower_of_trim_and_recovery_gain_wins(self):
        for gain, expected in ((-1, -2.5), (-9.03, -9.1), (0, -2.5)):
            values = window(settings={'recovery_gain_db': gain}, playback_peak_dbfs=0)
            self.assertEqual(triage.analyze(values)['recovery']['trim_db'], expected)


class StarvationTests(Case):
    def test_next_power_of_two(self):
        for current, expected in ((1, 2), (64, 128), (1000, 2048), (1024, 2048), (1025, 4096), (1500, 4096),
                                  (4096, 8192), (8192, 16384), (12000, 16384), (16384, 16384), (20000, 20000)):
            with self.subTest(current=current):
                self.assertEqual(triage.next_safe_chunksize(current), expected)

    def test_next_chunksize_refuses_nonsense(self):
        for value in (0, -1, True, 1024.0):
            with self.assertRaises(triage.TriageError):
                triage.next_safe_chunksize(value)

    def test_latency_by_hand(self):
        impact = triage.latency_impact((1024, 2048), (2048, 4096), 48000)
        self.assertEqual((impact['before']['chunk_ms'], impact['before']['buffer_ms']), (21.333, 42.667))
        self.assertEqual((impact['after']['chunk_ms'], impact['after']['buffer_ms']), (42.667, 85.333))
        self.assertEqual((impact['delta_chunk_ms'], impact['delta_buffer_ms']), (21.333, 42.667))

    def test_latency_follows_the_samplerate(self):
        item = found(window(settings={'samplerate': 96000}, xrun_count=[0, 0, 0, 1]), 'buffer_starvation')
        self.assertEqual(item['evidence']['latency']['after']['chunk_ms'], 21.333)

    def test_xrun_is_critical(self):
        item = found(window(xrun_count=[4, 4, 5, 7]), 'buffer_starvation')
        self.assertEqual((item['severity'], item['evidence']['xrun_delta']), ('CRITICAL', 3))

    def test_old_xruns_do_not_count(self):
        self.assertEqual(severity('buffer_starvation', xrun_count=99), 'OK')

    def test_low_buffer_limit(self):
        self.assertEqual(severity('buffer_starvation', buffer_level=[2048, 256, 2048, 2048]), 'OK')
        self.assertEqual(severity('buffer_starvation', buffer_level=[2048, 255, 2048, 2048]), 'WARN')

    def test_empty_buffer_while_paused_is_normal(self):
        self.assertEqual(severity('buffer_starvation', buffer_level=0, state='Paused'), 'OK')
        self.assertEqual(severity('buffer_starvation', buffer_level=0, state='Stalled'), 'WARN')

    def test_recovery_sizes(self):
        recovery = triage.analyze('xrun_buffer_starvation')['recovery']
        self.assertEqual((recovery['chunksize'], recovery['target_level']), (2048, 4096))
        recovery = triage.analyze('healthy_garage_session')['recovery']
        self.assertEqual((recovery['chunksize'], recovery['target_level']), (1024, 2048))
        self.assertEqual(recovery['latency']['delta_buffer_ms'], 0.0)

    def test_a_long_target_level_is_kept_up_to_four_chunks(self):
        for target, expected in ((6000, 6000), (50000, 8192), (100, 4096)):
            values = window(xrun_count=[0, 0, 0, 1], target_level=target)
            self.assertEqual(triage.analyze(values)['recovery']['target_level'], expected)
        self.assertEqual(triage.analyze(window(target_level=100))['recovery']['target_level'], 1024)

    def test_at_the_cap_another_cause_is_named(self):
        item = found(window(chunksize=16384, target_level=32768, buffer_level=32768, xrun_count=[0, 0, 0, 1]),
                     'buffer_starvation')
        self.assertIn('not the answer', item['recommendations'][0])

    def test_high_load_is_mentioned(self):
        item = found(window(xrun_count=[0, 0, 0, 1], processing_load_pct=95), 'buffer_starvation')
        self.assertIn('CPU load', item['recommendations'][1])


class CpuTests(Case):
    def test_limits(self):
        for load, expected in ((0, 'OK'), (75, 'OK'), (75.1, 'WARN'), (90, 'WARN'), (90.1, 'CRITICAL'), (140, 'CRITICAL')):
            with self.subTest(load=load):
                self.assertEqual(severity('cpu_load', processing_load_pct=[1, load, 1, 1]), expected)


class ClockDriftTests(Case):
    def test_offset_limits(self):
        for rate, expected in ((1.002, 'OK'), (0.998, 'OK'), (1.0021, 'WARN'), (0.9979, 'WARN'), (1.01, 'WARN'),
                               (1.011, 'CRITICAL')):
            with self.subTest(rate=rate):
                self.assertEqual(severity('clock_drift', rate_adjust=rate), expected)

    def test_swing_limits(self):
        for high, expected in ((1.0005, 'OK'), (1.0006, 'WARN')):
            self.assertEqual(severity('clock_drift', rate_adjust=[0.999, high, 1.0, 1.0]), expected)
        self.assertEqual(severity('clock_drift', rate_adjust=[0.997, 1.0025, 1.0, 1.0]), 'CRITICAL')

    def test_evidence(self):
        evidence = found(window(rate_adjust=[0.999, 1.0006, 1.0, 1.0]), 'clock_drift')['evidence']
        self.assertEqual((evidence['max_offset'], evidence['swing']), (0.001, 0.0016))


class RefusalTests(Case):
    def test_empty_window(self):
        self.refused({'snapshots': []}, text='snapshots')

    def test_missing_snapshots(self):
        self.refused({}, 'missing_field')

    def test_time_must_increase(self):
        self.refused(window(timestamp_s=[0, 1, 1, 2]), 'non_monotonic_time')
        self.refused(window(timestamp_s=[0, 2, 1, 3]), 'non_monotonic_time')

    def test_chunksize(self):
        for value in (0, -1024, 1024.0, True, '1024', 10 ** 9):
            self.refused(window(chunksize=value), text='chunksize')
        self.refused(window(settings={'current_chunksize': 0}), text='current_chunksize')

    def test_negative_load(self):
        self.refused(window(processing_load_pct=-0.1), text='processing_load_pct')

    def test_positive_gain(self):
        for gain in (0.1, 6, 1e300):
            self.refused(window(settings={'recovery_gain_db': gain}), 'unsafe_request', 'boost')

    def test_gain_type(self):
        for gain in (True, '-3', None, -61):
            self.refused(window(settings={'recovery_gain_db': gain}), 'invalid_argument')

    def test_limiter_range(self):
        for limiter in (-12.01, -0.09, 0, 3):
            self.refused(window(settings={'limiter_threshold_dbfs': limiter}), text='limiter_threshold_dbfs')
        for limiter in LIMITER_DBFS:
            self.assertTrue(triage.analyze(window(settings={'limiter_threshold_dbfs': limiter}))['ok'])

    def test_play_cap_override(self):
        self.refused(window(settings={'override_play_cap': True}), 'unsafe_request', 'cannot be overridden')
        self.refused(window(settings={'play_cap_minutes': 600}), 'unknown_field')

    def test_pin_bypass(self):
        self.refused(window(settings={'bypass_security_pin': True}), 'unsafe_request', 'cannot be bypassed')
        self.refused(window(settings={'bypass_security_pin': True}, security_pin_ok=False), 'unsafe_request')

    def test_flags_that_are_false_or_no_booleans(self):
        self.assertTrue(triage.analyze(window(settings={'override_play_cap': False, 'bypass_security_pin': False}))['ok'])
        for value in (1, 'yes', None):
            self.refused(window(settings={'override_play_cap': value}))

    def test_unknown_fields(self):
        self.refused(window(settings={'volume': 1}), 'unknown_field')
        self.refused(window(volume=1), 'unknown_field')

    def test_every_field_but_the_sizes_is_required(self):
        for key in triage.SNAPSHOT_FIELDS:
            if key == 'target_level':
                continue
            values = window()
            del values['snapshots'][2][key]
            with self.subTest(key=key):
                self.refused(values, 'missing_field', key)

    def test_a_boolean_is_no_number_and_a_number_no_boolean(self):
        for key, value in BASE.items():
            wrong = 1 if isinstance(value, bool) else True
            with self.subTest(key=key):
                self.refused(window(**{key: wrong}), 'invalid_argument', key)

    def test_infinite_values_from_python(self):
        for value in (float('nan'), float('inf'), -float('inf'), 10 ** 400):
            with self.assertRaises(triage.TriageError):
                triage.analyze(window(rate_adjust=value))

    def test_negative_counters_and_unknown_state(self):
        self.refused(window(xrun_count=-1), text='xrun_count')
        self.refused(window(clipped_samples=1.5), text='clipped_samples')
        self.refused(window(state='Broken'), text='state')

    def test_names_cannot_add_lines(self):
        for name in ('', 'a\nfilters:', 'x' * 65, 5):
            self.refused(window(settings={'name': name}), text='name')


class JsonTests(Case):
    def test_duplicate_keys(self):
        text = json.dumps(window())
        self.refused_text('{"samplerate": 48000, "samplerate": 44100, ' + text[1:], 'duplicate_key')
        self.refused_text(text.replace('"xrun_count": 0', '"xrun_count": 9, "xrun_count": 0', 1), 'duplicate_key')

    def refused_text(self, text, code):
        with input_file(text) as path:
            status, out, _ = run_main('analyze', path, '--json')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, code))

    def test_not_a_number(self):
        for word in ('NaN', 'Infinity', '-Infinity'):
            self.refused_text(json.dumps(window()).replace('"rate_adjust": 1.0', f'"rate_adjust": {word}', 1),
                              'invalid_file')

    def test_overflowing_number(self):
        self.refused_text(json.dumps(window()).replace('"rate_adjust": 1.0', '"rate_adjust": 1e999', 1),
                          'invalid_argument')

    def test_other_texts(self):
        for text in ('', '{', '[]', '"healthy_garage_session"', '[' * 100_000):
            self.refused_text(text, 'invalid_file')

    def test_unreadable_files(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in (folder, folder + '/none.json'):
                self.assertEqual(run_main('analyze', path)[0], 2)
        self.assertEqual(run_main('analyze', 'a\0b')[0], 2)

    def test_file_too_large(self):
        with mock.patch.object(triage, 'MAX_INPUT_BYTES', 10):
            self.refused_text(json.dumps(window()), 'invalid_file')

    def test_sizes_of_the_window(self):
        values = window(settings={'current_chunksize': 512, 'current_target_level': 1024})
        for row in values['snapshots']:
            del row['chunksize'], row['target_level']
        parsed = triage.parse_window(values)
        self.assertEqual({(row.chunksize, row.target_level) for row in parsed.snapshots}, {(512, 1024)})
        del values['current_target_level']
        self.assertEqual(triage.parse_window(values).snapshots[0].target_level, 512)
        values['snapshots'][0]['chunksize'] = 256       # the snapshot wins
        self.assertEqual(triage.parse_window(values).snapshots[0].chunksize, 256)


class YamlTests(Case):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name=name):
                config = triage.parse_emitted_yaml(triage.emit_camilladsp_yaml(name))
                report = lint_dsp_config(config, speaker_mode='2.1')
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
                self.assertEqual(config, triage.build_camilladsp_config(name))

    def test_extreme_windows_pass_too(self):
        for values in (window(settings={'limiter_threshold_dbfs': -0.1, 'samplerate': 8000}, playback_peak_dbfs=60),
                       window(settings={'limiter_threshold_dbfs': -12, 'samplerate': 384000, 'recovery_gain_db': -60}),
                       window(settings={'recovery_gain_db': -0.00001}), window(chunksize=1, target_level=1),
                       window(chunksize=65536, xrun_count=[0, 0, 0, 1])):
            text = triage.emit_camilladsp_yaml(values)
            self.assertEqual(triage.check_emitted_yaml(text), {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_trim_limiter_and_sizes_are_in_the_text(self):
        config = triage.parse_emitted_yaml(triage.emit_camilladsp_yaml('clipping_party_playlist'))
        self.assertEqual(config['filters']['recovery_trim']['type'], 'Gain')
        self.assertEqual(config['filters']['recovery_trim']['parameters']['gain'], -4.8)
        self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -1.0)
        devices = triage.parse_emitted_yaml(triage.emit_camilladsp_yaml('xrun_buffer_starvation'))['devices']
        self.assertEqual((devices['chunksize'], devices['target_level']), (2048, 4096))

    def test_limiter_is_last_on_every_output(self):
        config = triage.build_camilladsp_config('healthy_garage_session')
        steps = [step for step in config['pipeline'][2:]]
        self.assertEqual([step['channels'] for step in steps], [[0], [1], [2]])
        self.assertTrue(all(step['names'][-1] == 'limiter' for step in steps))

    def test_no_number_in_exponent_form(self):
        for name in SAFE:
            self.assertIsNone(re.search(r'\d[eE][-+]?\d', triage.emit_camilladsp_yaml(name).split('---', 1)[1]))

    def test_only_placeholder_devices(self):
        text = triage.emit_camilladsp_yaml('healthy_garage_session')
        self.assertEqual(sorted(re.findall(r'hw:\w+', text)), ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])

    def test_the_check_finds_tampering(self):
        text = triage.emit_camilladsp_yaml('clipping_party_playlist')
        for old, new in (('"gain": -4.8', '"gain": 4.8'), ('"clip_limit": -1.0', '"clip_limit": 0.0'),
                         ('["sub_lowpass", "limiter"]', '["limiter", "sub_lowpass"]'),
                         ('target_level: 2048', 'target_level: 99999'), ('volume_limit: 0.0', 'volume_limit: 10.0'),
                         ('  volume_limit: 0.0\n', '')):
            with self.subTest(new=new):
                self.assertIn(old, text)
                result = triage.check_emitted_yaml(text.replace(old, new))
                self.assertEqual(result['verdict'], 'fail')
                self.assertTrue(result['violations'])

    def test_a_configuration_that_fails_is_not_given_out(self):
        bad = {'verdict': 'warn', 'violations': [], 'warnings': ['x']}
        with mock.patch.object(triage, 'check_emitted_yaml', return_value=bad):
            with self.assertRaises(triage.TriageError) as caught:
                triage.emit_camilladsp_yaml('healthy_garage_session')
        self.assertEqual(caught.exception.code, 'emission_failed')

    def test_parser_refuses_other_texts(self):
        for text in ('a: b', 'devices:\ndevices:', 'x:\n  a: 1\n  a: 2', 'x:\n  - {'):
            with self.assertRaises(triage.TriageError):
                triage.parse_emitted_yaml(text)


class ReportTests(Case):
    def test_severity_of_every_safe_preset(self):
        for name, expected in SAFE.items():
            self.assertEqual(triage.analyze(name)['overall_severity'], expected)

    def test_each_preset_has_only_its_own_fault(self):
        for name, detector in (('silent_stream_capture_dead', 'silent_stream'), ('clipping_party_playlist', 'clipping'),
                               ('xrun_buffer_starvation', 'buffer_starvation'), ('play_cap_240min_reached', 'play_cap'),
                               ('terminal_security_pin_mismatch', 'terminal_fault')):
            faults = [item['detector'] for item in triage.analyze(name)['findings'] if item['severity'] != 'OK']
            self.assertEqual(faults, [detector])

    def test_seven_detectors_in_order(self):
        report = triage.analyze(window(1))
        self.assertEqual([item['detector'] for item in report['findings']], [
            'terminal_fault', 'play_cap', 'silent_stream', 'clipping', 'buffer_starvation', 'cpu_load', 'clock_drift'])

    def test_overall_is_the_highest(self):
        self.assertEqual(triage.highest_severity(['WARN', 'OK']), 'WARN')
        self.assertEqual(triage.highest_severity(['CRITICAL', 'TERMINAL_STOP', 'WARN']), 'TERMINAL_STOP')
        self.assertEqual(triage.highest_severity([]), 'OK')

    def test_recommendations_are_ranked(self):
        report = triage.analyze(window(processing_load_pct=80, xrun_count=[0, 1, 2, 3], elapsed_play_minutes=230))
        ranks = [triage.SEVERITIES.index(item['severity']) for item in report['recommendations']]
        self.assertEqual(ranks, sorted(ranks, reverse=True))

    def test_nothing_is_applied(self):
        report = triage.analyze('healthy_garage_session')
        self.assertEqual((report['schema_version'], report['applied'], report['live_sound_changed']), (1, False, False))
        self.assertEqual(report['recommendations'], [])

    def test_same_input_same_result_and_input_untouched(self):
        for name in SAFE:
            values = triage.preset_window(name)
            before = copy.deepcopy(values)
            self.assertEqual(json.dumps(triage.analyze(values)), json.dumps(triage.analyze(values)))
            self.assertEqual(triage.emit_camilladsp_yaml(values), triage.emit_camilladsp_yaml(name))
            self.assertEqual(values, before)

    def test_presets_are_copies(self):
        triage.preset_window('healthy_garage_session')['snapshots'].clear()
        self.assertEqual(triage.analyze('healthy_garage_session')['overall_severity'], 'OK')


class CliTests(Case):
    def test_safe_presets_exit_0(self):
        for name, expected in SAFE.items():
            code, out, err = run_main('analyze', '--preset', name, '--json')
            self.assertEqual((code, err, json.loads(out)), (0, '', triage.analyze(name)))
            code, out, err = run_main('analyze', '--preset', name)
            self.assertEqual((code, err, out.splitlines()[0]), (0, '', f'{name}: {expected}'))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            with self.subTest(name=name):
                for command in ('analyze', 'yaml'):
                    code, out, err = run_main(command, '--preset', name)
                    self.assertEqual((code, out), (2, ''))
                    self.assertTrue(err.startswith('error: '))
                code, out, _ = run_main('analyze', '--preset', name, '--json')
                self.assertEqual((code, json.loads(out)['ok']), (2, False))

    def test_yaml_is_the_emitted_text(self):
        self.assertEqual(run_main('yaml', '--preset', 'clipping_party_playlist'),
                         (0, triage.emit_camilladsp_yaml('clipping_party_playlist'), ''))

    def test_a_file(self):
        with input_file(window(settings={'name': 'my garage'})) as path:
            code, out, err = run_main('analyze', path, '--json')
            self.assertEqual((code, err, json.loads(out)['name']), (0, '', 'my garage'))
            self.assertEqual(run_main('yaml', path)[0], 0)

    def test_preset_listing(self):
        code, out, _ = run_main('presets', '--json')
        self.assertEqual(code, 0)
        self.assertEqual({item['name']: item['result'] for item in json.loads(out)['presets']},
                         {**SAFE, **dict.fromkeys(UNSAFE, 'REFUSED')})
        self.assertEqual(len(run_main('presets')[1].splitlines()), len(SAFE) + len(UNSAFE))

    def test_thresholds(self):
        shown = json.loads(run_main('thresholds', '--json')[1])['thresholds']
        self.assertEqual((shown['play_cap_min'], shown['limiter_dbfs'], shown['chunksize_cap']), (240.0, [-12.0, -0.1], 16384))
        self.assertIn('play_cap_min', run_main('thresholds')[1])

    def test_wrong_arguments(self):
        for args in ((), ('play',), ('analyze',), ('analyze', '--preset', 'x'), ('yaml',),
                     ('analyze', 'file.json', '--preset', 'healthy_garage_session')):
            with self.subTest(args=args):
                code, out, err = run_main(*args)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_as_a_module(self):
        done = subprocess.run([sys.executable, '-B', '-m', NAME, 'analyze', '--preset', 'unsafe_empty_window'], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (2, ''))


class DocTests(unittest.TestCase):
    BLOCK = re.compile(r'<!-- exit (\d)( excerpt)? -->\n```sh\npython3 -m ' + re.escape(NAME)
                       + r' ([^\n]*)\n```\n\n```(?:text|yaml|json)\n(.*?)```\n', re.DOTALL)

    def test_every_console_block_is_real_output(self):
        text = DOC.read_text(encoding='utf-8')
        blocks = self.BLOCK.findall(text)
        self.assertEqual(len(blocks), len(re.findall(r'^```sh$', text, re.MULTILINE)))
        self.assertGreaterEqual(len(blocks), 6)
        for code, excerpt, args, output in blocks:
            with self.subTest(args=args):
                status, out, err = run_main(*shlex.split(args))
                self.assertEqual(status, int(code))
                if excerpt:
                    self.assertIn(output, out)
                else:
                    self.assertEqual(out + err, output)


class ModuleTests(unittest.TestCase):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_standard_library_and_repository_only(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                self.assertLessEqual({item.name for item in node.names}, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.level == 1 or node.module in sys.stdlib_module_names, node.module)

    def test_no_chance_clock_network_process_or_environment(self):
        names = {node.id for node in ast.walk(self.TREE) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)}
        names |= {item.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for item in node.names}
        self.assertEqual(names & {'random', 'time', 'socket', 'subprocess', 'environ', 'getenv'}, set())


if __name__ == '__main__':
    unittest.main()
