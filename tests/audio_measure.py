"""Worker measurement lease: graph, admission, lifecycle, pre-emption.

Standard library only; no device, no root. The worker is a real FILE-mode Worker with a
fake DSP child (as in tests/audio_capture_failure.py). Hardware admission uses the same
isolated seam as tests/audio_config_hardware_apply.py: ``worker.mode = 'hardware'`` with
the policy/approval owner injected as this process's uid and the device lease faked.
Mocks never establish hardware proof. The render class needs the pinned CamillaDSP binary
(or GARAGE_AUDIO_TEST_CAMILLADSP naming a local copy) and is skipped without it.
"""
import array
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from garage_audio import audio_config, audio_container, audio_device, audio_measure, audio_public, audio_tuning
from garage_audio import measurement_stimulus as stimulus
from garage_audio.audio_config import DEFAULT, DEFAULT_PROTECTION, compile_graph
from garage_audio.audio_container import Worker
from garage_audio.audio_device import LIMITER
from garage_audio.audio_measure import correction_state, hardware_measurement_graph, measurement_graph

ME = os.getuid()
REAL_POPEN = subprocess.Popen
BINARY = Path(os.environ.get('GARAGE_AUDIO_TEST_CAMILLADSP', '/opt/garage-audio/dsp/camilladsp'))
SUB = dict(DEFAULT, layout='powered-sub-2.1', sub=5)
CORRECTION = {'left': [{'freq': 80, 'q': 2, 'gain': -4}, {'freq': 200, 'q': 3, 'gain': -2}],
              'right': [{'freq': 120, 'q': 3, 'gain': -2.5}], 'sub': [{'freq': 45, 'q': 5, 'gain': -6}]}
FULL = dict(SUB, crossover={'mains_highpass_hz': 90, 'sub_lowpass_hz': 70},
            sub_alignment={'trim_db': -3.5, 'delay_ms': 2.5, 'invert': True}, mains_delay_ms=1.25,
            correction=CORRECTION)
SLEEP = 'import time;time.sleep(30)'
READ = 'import sys;data=sys.stdin.buffer.read();open(sys.argv[1],"wb").write(data);sys.exit(int(sys.argv[2]))'


def tone(**changes):
    return {'kind': 'tone', 'start_s': 0, 'f1': 1000, 'f2': None, 'seconds': 0.1,
            'level_dbfs': -20, 'channels': [0, 1], **changes}


def start_args(*segments, bypass=False):
    return {'program': list(segments) or [tone()], 'bypass_correction': bypass}


class FakeChildren:
    """Stands in for subprocess.Popen: a capture child that stays up and a DSP child that
    either sleeps (never reads the stimulus) or reads it to the end and exits."""

    def __init__(self, root, dsp='read', code=0):
        self.received = Path(root) / 'received.f32'
        self.dsp, self.code, self.calls = dsp, code, []

    def __call__(self, argv, **kwargs):
        # Never keep ``env``: a failing assertion would print the whole process environment.
        self.calls.append((list(argv), {key: kwargs.get(key) for key in ('stdin', 'pass_fds')}))
        passed = {key: value for key, value in kwargs.items() if key in ('stdin', 'stdout', 'stderr')}
        if argv[-1] == 'capture' or self.dsp == 'sleep':
            return REAL_POPEN([sys.executable, '-c', SLEEP], **passed)
        if self.dsp == 'exit':
            return REAL_POPEN([sys.executable, '-c', 'import sys;sys.exit(3)'], **passed)
        return REAL_POPEN([sys.executable, '-c', READ, str(self.received), str(self.code)], **passed)


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.output = Path('/nonexistent/out.f32')

    def after_mixer(self, graph):
        index = graph['pipeline'].index({'type': 'Mixer', 'name': 'route'})
        return graph['pipeline'][index + 1:]

    def test_sub_layout_has_three_inputs_each_feeding_its_own_output(self):
        production = compile_graph(FULL, self.output)
        graph = measurement_graph(FULL, self.output)
        self.assertEqual(graph['devices']['capture'], {'type': 'Stdin', 'channels': 3, 'format': 'F32_LE'})
        self.assertEqual(graph['devices']['playback'], production['devices']['playback'])
        self.assertEqual(graph['pipeline'][0], {'type': 'Filter', 'channels': [0, 1, 2], 'names': ['headroom']})
        self.assertEqual(graph['mixers']['route'], {'channels': {'in': 3, 'out': 12}, 'mapping': [
            {'dest': 2, 'sources': [{'channel': 0, 'gain': 0}]},
            {'dest': 3, 'sources': [{'channel': 1, 'gain': 0}]},
            {'dest': 4, 'sources': [{'channel': 2, 'gain': 0}]}]})
        # Everything after the mixer is the production chain, filter for filter.
        self.assertEqual(self.after_mixer(graph), self.after_mixer(production))
        self.assertEqual(graph['filters'], production['filters'])
        self.assertEqual(graph['pipeline'][-1], {'type': 'Filter', 'names': [LIMITER], 'channels': [2, 3, 4]})

    def test_stereo_layout_leaves_input_two_unrouted(self):
        graph = measurement_graph(DEFAULT, self.output)
        self.assertEqual(graph['mixers']['route']['channels'], {'in': 3, 'out': 12})
        self.assertEqual(graph['mixers']['route']['mapping'], [
            {'dest': 2, 'sources': [{'channel': 0, 'gain': 0}]},
            {'dest': 3, 'sources': [{'channel': 1, 'gain': 0}]}])
        self.assertEqual(graph['pipeline'][-1]['channels'], [2, 3])
        self.assertEqual(self.after_mixer(graph), self.after_mixer(compile_graph(DEFAULT, self.output)))

    def test_bypass_drops_only_the_correction_filters(self):
        protection = {'limiter_db': -3.0, 'soft_clip': True, 'mains_highpass_hz': 60, 'sub_highpass_hz': 25}
        active = measurement_graph(FULL, self.output, protection, bypass_correction=False)
        bypassed = measurement_graph(FULL, self.output, protection, bypass_correction=True)
        dropped = set(active['filters']) - set(bypassed['filters'])
        self.assertEqual(dropped, {'left_correction_0', 'left_correction_1', 'right_correction_0', 'sub_correction_0'})
        self.assertEqual({name: active['filters'][name] for name in bypassed['filters']}, bypassed['filters'])
        kept = [step for step in active['pipeline'] if not set(step.get('names', [])) & dropped]
        self.assertEqual(bypassed['pipeline'], kept)
        for name in ('hp', 'lp', 'protect_main_hp', 'protect_sub_hp', 'sub_trim', 'sub_delay', 'mains_delay', LIMITER):
            self.assertIn(name, bypassed['filters'])
        self.assertEqual(bypassed['pipeline'][-1], {'type': 'Filter', 'names': [LIMITER], 'channels': [2, 3, 4]})
        self.assertEqual(bypassed['filters'][LIMITER]['parameters'], {'clip_limit': -3.0, 'soft_clip': True})
        # The same graph as a configuration that never had a correction.
        plain = {key: value for key, value in FULL.items() if key != 'correction'}
        self.assertEqual(bypassed, measurement_graph(plain, self.output, protection))

    def test_correction_state(self):
        self.assertEqual(correction_state(DEFAULT, False), 'none')
        self.assertEqual(correction_state(DEFAULT, True), 'none')
        self.assertEqual(correction_state(dict(DEFAULT, correction={'left': [], 'right': [], 'sub': []}), True), 'none')
        self.assertEqual(correction_state(FULL, False), 'active')
        self.assertEqual(correction_state(FULL, True), 'bypassed')

    def test_hardware_graph_keeps_the_playback_checks_and_turns_rate_adjust_off(self):
        graph = hardware_measurement_graph(measurement_graph(FULL, self.output, bypass_correction=True), [3, 4, 5])
        devices = graph['devices']
        self.assertEqual(devices['playback'], {'type': 'Alsa', 'channels': 12, 'device': audio_measure.ALSA, 'format': 'S24_3_LE'})
        self.assertEqual(devices['capture']['channels'], 3)
        self.assertIs(devices['enable_rate_adjust'], False)
        self.assertNotIn('resampler', devices)
        self.assertNotIn('capture_samplerate', devices)
        self.assertEqual(devices['volume_limit'], 0)
        with self.assertRaisesRegex(PermissionError, 'output map differs'):
            hardware_measurement_graph(measurement_graph(SUB, self.output), [3, 4])
        unprotected = measurement_graph(SUB, self.output)
        unprotected['pipeline'].pop()
        with self.assertRaisesRegex(PermissionError, 'speaker protection missing'):
            hardware_measurement_graph(unprotected, [3, 4, 5])
        loud = measurement_graph(SUB, self.output)
        loud['filters']['headroom']['parameters']['gain'] = 0
        with self.assertRaisesRegex(ValueError, 'headroom'):
            hardware_measurement_graph(loud, [3, 4, 5])


class Base(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.worker = Worker(self.root, self.root / 'evidence')
        self.addCleanup(lambda: (self.worker.closed.set(), self.worker.halt('test_exit')))
        self.m = self.worker.measurements
        for name, value in (('LEAD_IN_SECONDS', .02), ('TAIL_SECONDS', .02), ('DEADLINE_GRACE', .3),
                            ('STARTUP_WINDOW', .05), ('MIN_INTERVAL', 0)):
            patcher = patch.object(audio_measure, name, value)
            patcher.start(); self.addCleanup(patcher.stop)
        self.children = self.popen('read')

    def popen(self, dsp, code=0):
        if getattr(self, 'popen_patch', None) is not None:
            self.popen_patch.stop()
        self.children = FakeChildren(self.root, dsp, code)
        self.popen_patch = patch.object(audio_container.subprocess, 'Popen', self.children)
        self.popen_patch.start()
        self.addCleanup(self.popen_patch.stop)
        return self.children

    def start(self, *segments, bypass=False):
        return self.m.execute('audio.measure.start', start_args(*segments, bypass=bypass))

    def status(self):
        return self.m.execute('audio.measure.status', {})

    def settle(self, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.status()['state'] != 'running':
                return self.status()
            time.sleep(.01)
        self.fail('measurement still running')

    def audit(self):
        path = self.worker.evidence / audio_config.AUDIT_NAME
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def use_sub(self, spec=SUB):
        self.worker.configurations.state['configuration'] = json.loads(json.dumps(spec))


class LifecycleTests(Base):
    def test_max_play_is_unchanged(self):
        self.assertEqual(audio_container.MAX_PLAY, 4 * 3600)

    def test_idle_status(self):
        self.assertEqual(self.status(), {'state': 'idle', 'run_id': None, 'reason': None, 'clipped': False})
        self.assertEqual(self.m.execute('audio.measure.abort', {})['state'], 'idle')

    def test_run_completes_and_the_child_received_exactly_the_rendered_program(self):
        program = [tone(channels=[0]), tone(start_s=0.15, f1=440, channels=[1])]
        result = self.start(*program)
        self.assertEqual(set(result), {'run_id', 'seconds', 'config_revision', 'correction', 'program_sha256'})
        self.assertEqual((result['config_revision'], result['correction']), (0, 'none'))
        self.assertAlmostEqual(result['seconds'], 0.02 + 0.25 + 0.02)
        validated = stimulus.validate_program(program, -12.0)
        self.assertEqual(result['program_sha256'], stimulus.program_sha256(validated))
        self.assertEqual(audio_public._measure('audio.measure.start', result), result)
        final = self.settle()
        self.assertEqual(final, {'state': 'complete', 'run_id': result['run_id'],
                                 'reason': 'measurement_complete', 'clipped': False})
        self.assertEqual(audio_public._measure('audio.measure.status', final), final)
        status = self.worker.status()
        self.assertEqual((status['state'], status['reason'], status['owned_children']), ('off', 'measurement_complete', []))
        lead = stimulus.silence(int(.02 * 48000))
        self.assertEqual(self.children.received.read_bytes(), lead + b''.join(stimulus.render(validated)) + lead)
        # One DSP child, no capture child, stimulus on a pipe, FILE mode: no device options.
        (argv, kwargs), = self.children.calls
        self.assertEqual(argv[1:4], ['-m', 'garage_audio.audio_child', 'dsp'])
        self.assertEqual(kwargs['stdin'], subprocess.PIPE)
        self.assertEqual(kwargs['pass_fds'], ())
        graph = json.loads(Path(argv[-1]).read_text())
        self.assertEqual(argv[4:], [argv[-1]])
        self.assertEqual(graph, measurement_graph(DEFAULT, self.worker.evidence / f'{self.worker.generation}-measure.f32'))
        start, end = self.audit()
        self.assertEqual((start['op'], end['op'], end['outcome'], end['reason']),
                         ('measure_start', 'measure_end', 'complete', 'measurement_complete'))
        for line in (start, end):
            self.assertEqual((line['run_id'], line['program_sha256'], line['nonce'], line['cap_dbfs'], line['mode']),
                             (result['run_id'], result['program_sha256'], None, -12.0, 'file'))

    def test_status_while_running_and_worker_status_readback(self):
        self.popen('sleep')
        result = self.start()
        self.assertEqual(self.status(), {'state': 'running', 'run_id': result['run_id'],
                                         'reason': 'measurement_running', 'clipped': False})
        status = self.worker.status()
        self.assertEqual((status['state'], status['reason'], status['readiness']),
                         ('measuring', 'measurement_running', 'measuring'))
        self.assertEqual(len(status['owned_children']), 1)
        self.assertEqual(audio_public._status(status)['state'], 'measuring')
        self.assertEqual(self.worker.configurations.get()['runtime_state'], 'measuring')

    def test_deadline_halts_a_run_that_does_not_end(self):
        self.popen('sleep')  # never reads: the stimulus cannot drain
        result = self.start(tone(seconds=0.1))
        began = time.monotonic()
        final = self.settle()
        self.assertEqual((final['state'], final['reason']), ('failed', 'measurement_deadline'))
        self.assertGreaterEqual(time.monotonic() - began, result['seconds'] + .3 - .15)
        status = self.worker.status()
        self.assertEqual((status['state'], status['reason'], status['owned_children']), ('off', 'measurement_deadline', []))
        self.assertEqual(self.audit()[-1]['outcome'], 'failed')

    def test_child_that_fails_after_reading_is_not_complete(self):
        self.popen('read', code=3)
        self.start()
        self.assertEqual(self.settle()['reason'], 'measurement_child_exited')
        self.assertEqual(self.status()['state'], 'failed')

    def test_child_that_exits_at_once_fails_the_start(self):
        self.popen('exit')
        with self.assertRaisesRegex(RuntimeError, 'measurement_child_exited'):
            self.start()
        final = self.status()
        self.assertEqual((final['state'], final['reason']), ('failed', 'measurement_start_failed'))
        self.assertEqual(self.worker.status()['state'], 'off')

    def test_public_stop_aborts(self):
        self.popen('sleep')
        result = self.start()
        self.worker.halt('public_silence_only')  # what audio.stop / audio.pause do
        self.assertEqual(self.status(), {'state': 'aborted', 'run_id': result['run_id'],
                                         'reason': 'public_silence_only', 'clipped': False})
        self.assertEqual(self.worker.status()['owned_children'], [])

    def test_abort_operation_stops_the_run_but_never_music(self):
        self.popen('sleep')
        self.start()
        final = self.m.execute('audio.measure.abort', {})
        self.assertEqual((final['state'], final['reason']), ('aborted', 'measurement_aborted'))
        self.assertEqual(self.worker.status()['state'], 'off')
        # With no run active, abort does not halt anything.
        self.worker.state, generation = 'playing', self.worker.stop_generation
        self.assertEqual(self.m.execute('audio.measure.abort', {})['state'], 'aborted')
        self.assertEqual((self.worker.state, self.worker.stop_generation), ('playing', generation))
        self.worker.state = 'off'

    def test_a_late_halt_from_before_the_run_does_not_end_it(self):
        self.popen('sleep')
        self.start()
        run = self.m.active
        self.m.finished('receiver_stopped_or_unknown', run.generation)  # a halt that predates the run
        self.assertEqual(self.status()['state'], 'running')
        self.worker.halt('measurement_complete', generation=run.generation - 1)  # stale guard decision
        self.assertEqual(self.status()['state'], 'running')

    def test_refused_while_music_plays_or_is_paused_or_starting(self):
        for state, message in (('playing', 'pause playback first'), ('paused', 'playback is paused'),
                               ('measuring', 'already running')):
            self.worker.state = state
            with self.subTest(state=state), self.assertRaisesRegex(PermissionError, message):
                self.start()
        self.worker.state = 'off'
        self.worker.pending_ticket = ('t', 'e', self.worker.stop_generation, time.monotonic() + 1)
        with self.assertRaisesRegex(PermissionError, 'playback is starting'):
            self.start()
        self.worker.pending_ticket = None
        with patch.object(self.worker, 'network_valid', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'network generation unavailable'):
                self.start()
        self.assertEqual(self.children.calls, [])
        self.assertEqual(self.status()['state'], 'idle')

    def test_one_run_at_a_time_and_a_pause_between_runs(self):
        self.popen('sleep')
        self.start()
        with self.assertRaisesRegex(PermissionError, 'already running'):
            self.start()
        self.m.execute('audio.measure.abort', {})
        with patch.object(audio_measure, 'MIN_INTERVAL', 2.0):
            with self.assertRaisesRegex(PermissionError, 'wait 2 s between'):
                self.start()
            self.m.last_end -= 2.0
            self.assertEqual(self.start()['config_revision'], 0)

    def test_program_refusals(self):
        with self.assertRaisesRegex(ValueError, 'above the allowed -12 dBFS'):
            self.start(tone(level_dbfs=-11.9))  # FILE mode: the worker hard cap
        with self.assertRaisesRegex(ValueError, 'no sub is routed'):
            self.start(tone(f1=60, channels=[2]))  # stereo layout
        self.use_sub()
        with self.assertRaisesRegex(ValueError, 'sub must stay at or below 300 Hz'):
            self.start(tone(f1=400, channels=[2]))
        with self.assertRaisesRegex(ValueError, 'sub must stay at or below 300 Hz'):
            self.start({'kind': 'sweep', 'start_s': 0, 'f1': 20, 'f2': 20000, 'seconds': 1,
                        'level_dbfs': -20, 'channels': [0, 1, 2]})
        with self.assertRaisesRegex(ValueError, 'at most 45 s'):
            self.start(tone(seconds=30), tone(start_s=30, seconds=16))
        for arguments in ({}, {'program': [tone()]}, {'program': [tone()], 'bypass_correction': False, 'gain': 1},
                          {'program': [tone()], 'bypass_correction': 1}, {'program': 'sweep', 'bypass_correction': False}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.m.execute('audio.measure.start', arguments)
        with self.assertRaises(ValueError):
            self.m.execute('audio.measure.status', {'run_id': 'x'})
        with self.assertRaises(ValueError):
            self.m.execute('audio.measure.render', {})
        self.assertEqual(self.children.calls, [])
        self.assertEqual(self.audit(), [])

    def test_sub_layout_and_correction_readback(self):
        self.use_sub(FULL)
        self.worker.configurations.state['revision'] = 7
        result = self.start(tone(f1=60, channels=[2]), bypass=True)
        self.assertEqual((result['config_revision'], result['correction']), (7, 'bypassed'))
        self.settle()
        graph = json.loads(Path(self.children.calls[-1][0][-1]).read_text())
        self.assertFalse([name for name in graph['filters'] if 'correction' in name])
        self.assertEqual(graph['pipeline'][-1]['channels'], [2, 3, 4])
        self.assertEqual(self.start(tone())['correction'], 'active')
        self.settle()
        graph = json.loads(Path(self.children.calls[-1][0][-1]).read_text())
        self.assertIn('sub_correction_0', graph['filters'])

    def test_scalar_and_standby_modes_have_no_measurement(self):
        self.worker.mode = 'standby'
        with self.assertRaisesRegex(PermissionError, 'file or hardware mode'):
            self.start()
        self.worker.mode = 'file'

    def test_network_loss_ends_the_run(self):
        self.popen('sleep')
        self.start()
        with patch.object(self.worker, 'network_valid', return_value=False):
            final = self.settle()
        self.assertEqual((final['state'], final['reason']), ('failed', 'network_authority_lost'))

    def test_stop_during_launch_revokes_it(self):
        self.popen('sleep')
        real_sleep = time.sleep

        def stop_once(seconds):
            if self.worker.children and self.m.active is not None and not self.m.active.running:
                self.worker.halt('public_silence_only')
            real_sleep(seconds)
        with patch.object(audio_measure.time, 'sleep', stop_once):
            with self.assertRaises(RuntimeError):
                self.start()
        self.assertEqual(self.status()['state'], 'aborted')
        self.assertEqual(self.status()['reason'], 'public_silence_only')
        self.assertEqual((self.worker.state, self.worker.children), ('off', []))


class ReceiverTests(Base):
    BASE = {'epoch': 'e', 'active': True, 'logged_in': True, 'volume': 50}

    def event(self, sequence, kind, state, **extra):
        return self.worker.event(dict(self.BASE, sequence=sequence, kind=kind, state=state, **extra))

    def test_play_preempts_the_measurement_and_then_starts_normally(self):
        self.popen('sleep')
        self.event(1, 'baseline', 'paused')
        result = self.start()
        reply = self.event(2, 'prepare', 'playing')
        self.assertEqual(self.status(), {'state': 'aborted', 'run_id': result['run_id'],
                                         'reason': 'measurement_preempted_by_play', 'clipped': False})
        self.assertEqual(self.worker.status()['owned_children'], [])
        self.assertTrue(reply['pending_ticket'])
        with patch.object(audio_container, 'CAPTURE_STARTUP_WINDOW', .1):
            self.event(3, 'delta', 'playing', ticket=reply['pending_ticket'])
        status = self.worker.status()
        self.assertEqual((status['state'], status['reason']), ('playing', 'fresh_trusted_receiver_delta'))
        self.assertEqual(self.status()['state'], 'aborted')
        with self.assertRaisesRegex(PermissionError, 'pause playback first'):
            self.start()
        self.assertEqual(self.worker.status()['state'], 'playing')  # the refusal did not touch the music

    def test_receiver_events_that_are_not_a_play_do_not_end_the_measurement(self):
        self.popen('sleep')
        with patch.object(audio_measure, 'DEADLINE_GRACE', 30):
            self.event(1, 'baseline', 'idle')
            self.start()
            self.event(2, 'heartbeat', 'idle')
            self.event(3, 'heartbeat', 'paused')
            self.event(4, 'baseline', 'idle')  # a new snapshot
            self.worker.event(dict(self.BASE, sequence=5, kind='heartbeat', state='idle', logged_in=False))
            self.worker.event(dict(self.BASE, sequence=6, kind='lost', state='unknown'))
            with self.assertRaisesRegex(ValueError, 'stale observer'):
                self.event(6, 'heartbeat', 'idle')
            self.assertEqual(self.status()['state'], 'running')
            self.assertEqual(self.worker.status()['state'], 'measuring')
            # Without a measurement the same events still halt, as before.
            self.m.execute('audio.measure.abort', {})
            self.event(7, 'baseline', 'paused')
            self.assertEqual(self.worker.status()['reason'], 'snapshot_not_authority')

    def test_measuring_is_ready_without_a_receiver(self):
        self.popen('sleep')
        self.assertEqual(self.worker.status()['readiness'], 'observation_unavailable')
        self.start()
        self.assertEqual(self.worker.status()['readiness'], 'measuring')


class SocketTests(Base):
    def call(self, frame):
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with ours:
            ours.sendall(json.dumps(frame, separators=(',', ':')).encode() + b'\n')
            self.worker.handle_client(theirs, 'public', ME)
            return json.loads(ours.makefile('rb').readline())

    def test_public_socket_runs_the_three_operations(self):
        self.popen('sleep')
        reply = self.call({'operation': 'audio.measure.start', 'arguments': start_args()})
        self.assertTrue(reply['ok'], reply)
        self.assertEqual(self.call({'operation': 'audio.measure.status', 'arguments': {}})['result']['state'], 'running')
        self.assertEqual(self.call({'operation': 'audio.status'})['result']['state'], 'measuring')
        reply = self.call({'operation': 'audio.measure.abort', 'arguments': {}})
        self.assertEqual((reply['result']['state'], reply['result']['reason']), ('aborted', 'measurement_aborted'))
        self.start()
        self.assertEqual(self.call({'operation': 'audio.stop'})['result']['state'], 'off')
        self.assertEqual(self.status()['reason'], 'public_silence_only')

    def test_frames_must_be_exact_and_refusals_are_error_envelopes(self):
        self.assertFalse(self.call({'operation': 'audio.measure.status'})['ok'])
        self.assertFalse(self.call({'operation': 'audio.measure.start', 'arguments': start_args(), 'path': '/x'})['ok'])
        self.assertFalse(self.call({'operation': 'audio.measure.render', 'arguments': {}})['ok'])
        reply = self.call({'operation': 'audio.measure.start', 'arguments': start_args(tone(level_dbfs=-6))})
        self.assertEqual((reply['ok'], set(reply)), (False, {'ok', 'error'}))
        self.assertIn('above the allowed', reply['error'])
        self.assertEqual(self.children.calls, [])

    def test_events_socket_cannot_start_a_measurement(self):
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with ours:
            ours.sendall(json.dumps({'operation': 'audio.measure.start', 'arguments': start_args()}).encode() + b'\n')
            self.worker.handle_client(theirs, 'events', ME)
            self.assertFalse(json.loads(ours.makefile('rb').readline())['ok'])
        self.assertEqual(self.children.calls, [])

    def test_public_client_schemas_and_reply_checks(self):
        for operation in ('audio.measure.start', 'audio.measure.status', 'audio.measure.abort'):
            self.assertEqual(audio_public.SCHEMAS[operation], audio_measure.SCHEMAS[operation])
            self.assertIs(audio_public.OPERATION_SCHEMAS[operation]['additionalProperties'], False)
            self.assertIn(operation, audio_public.ARGUMENT_SCHEMAS)
        self.assertEqual(audio_public.SCHEMAS['audio.measure.start'], (['program', 'bypass_correction'], []))
        good = {'state': 'failed', 'run_id': 'a' * 32, 'reason': 'measurement_deadline', 'clipped': True}
        self.assertEqual(audio_public._measure('audio.measure.status', good), good)
        self.assertEqual(audio_public._measure('audio.measure.abort', self.status()), self.status())
        for bad in (dict(good, state='playing'), dict(good, clipped=1), dict(good, run_id=None),
                    dict(good, reason='Bad Reason'), dict(good, extra=1), {'state': 'idle'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audio_public._measure('audio.measure.status', bad)
        started = {'run_id': 'a' * 32, 'seconds': 3.5, 'config_revision': 2, 'correction': 'bypassed',
                   'program_sha256': 'b' * 64}
        self.assertEqual(audio_public._measure('audio.measure.start', started), started)
        for bad in (dict(started, seconds=float('nan')), dict(started, correction='on'),
                    dict(started, config_revision=True), dict(started, program_sha256='x')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audio_public._measure('audio.measure.start', bad)
        with self.assertRaises(ValueError):
            audio_public._status({'state': 'measuring', 'device_mode': 'standby', 'device_open': False,
                                  'physical_verified': False})


class FakeLease:
    opened = []

    def __init__(self):
        self.read, self.write = os.pipe()
        self.fd, self.closed = self.read, False
        FakeLease.opened.append(self)

    def verify(self):
        return audio_measure.ALSA

    def close(self):
        if not self.closed:
            os.close(self.read); os.close(self.write)
            self.closed = True


class HardwareAdmissionTests(Base):
    def setUp(self):
        super().setUp()
        w = self.worker
        w.mode = 'hardware'  # Isolated seam; no device admission.
        w.tuning_policy = self.root / 'tuning' / 'tuning.json'
        w.approvals = self.root / 'approvals'
        w.tuning_owner_uid = ME
        w.tuning_policy.parent.mkdir()
        w.approvals.mkdir(mode=0o755)
        os.chmod(w.approvals, 0o755)
        self.muted = []
        FakeLease.opened = []
        for patcher in (patch.object(w, 'network_valid', return_value=True),
                        patch.object(audio_device, 'DeviceLease', FakeLease),
                        patch.object(w, 'open_muted_device', lambda lease, generation, observed=True:
                                     self.muted.append((lease, generation, observed)))):
            patcher.start(); self.addCleanup(patcher.stop)
        self.addCleanup(lambda: [lease.close() for lease in FakeLease.opened])

    def policy(self, **changes):
        value = audio_tuning.default_tuning()
        value.update(changes)
        self.worker.tuning_policy.write_text(json.dumps(value))
        os.chmod(self.worker.tuning_policy, 0o644)

    def approve(self, max_dbfs=-18.0, minutes=10, now=None):
        record = audio_tuning.new_record('measure', minutes, max_level_dbfs=max_dbfs, now=now)
        audio_tuning.write_record(self.worker.approvals, record, owner_uid=ME)
        return record

    def ledger(self):
        path = self.worker.evidence / audio_tuning.LEDGER_NAME
        return json.loads(path.read_text())['consumed'] if path.exists() else {}

    def refused(self, message, *segments):
        launched, before = len(self.children.calls), self.status()
        with self.assertRaisesRegex((PermissionError, ValueError), message):
            self.start(*segments)
        self.assertEqual(len(self.children.calls), launched)  # nothing was started
        self.assertEqual(self.status(), before)

    def test_policy_absent_off_or_invalid_refuses(self):
        self.approve()
        self.refused('measurement disabled by root policy')  # absent file
        self.policy(measurement=False, hardware_apply=True)
        self.refused('measurement disabled by root policy')
        self.policy(measurement=True)
        os.chmod(self.worker.tuning_policy, 0o666)
        self.refused('tuning policy invalid')
        self.worker.tuning_policy.write_text('{"measurement": true}')
        os.chmod(self.worker.tuning_policy, 0o644)
        self.refused('tuning policy invalid')
        self.assertEqual(self.ledger(), {})

    def test_no_usable_approval_refuses(self):
        self.policy(measurement=True)
        self.refused('human approval required')
        self.approve(now=time.time() - 3600)  # expired
        self.refused('human approval required')
        apply_record = audio_tuning.new_record('apply', 10, proposal_id='a' * 64)
        audio_tuning.write_record(self.worker.approvals, apply_record, owner_uid=ME)
        self.refused('human approval required')  # an apply approval is not a measurement grant
        self.policy(measurement=True, measurement_max_dbfs=-30.0)
        self.approve(max_dbfs=-18.0)
        self.refused('human approval required')  # a grant above the policy cap is not an approval
        self.assertEqual(self.ledger(), {})

    def test_level_is_capped_by_policy_and_by_the_approval(self):
        self.policy(measurement=True, measurement_max_dbfs=-18.0)
        self.approve(max_dbfs=-24.0)
        self.refused('above the allowed -24 dBFS', tone(level_dbfs=-20))
        self.approve(max_dbfs=-18.0)  # the most permissive valid grant decides
        self.refused('above the allowed -18 dBFS', tone(level_dbfs=-17))
        self.policy(measurement=True, measurement_max_dbfs=-12.0)
        self.approve(max_dbfs=-12.0)
        self.refused('above the allowed -12 dBFS', tone(level_dbfs=-11))
        self.assertEqual(self.ledger(), {})  # a refused program spends nothing

    def test_refusals_after_admission_spend_no_use(self):
        self.policy(measurement=True)
        self.approve()
        self.worker.state = 'playing'
        with self.assertRaisesRegex(PermissionError, 'pause playback first'):
            self.start()
        self.worker.state = 'off'
        self.worker.outputs = [3, 4, 5]  # device policy says 2.1, accepted configuration is stereo
        with self.assertRaisesRegex(PermissionError, 'output map differs'):
            self.start()
        self.assertEqual(self.ledger(), {})
        self.assertEqual(self.children.calls, [])

    def test_approved_run_uses_the_hardware_path_and_counts_a_use(self):
        self.policy(measurement=True, protection={'limiter_db': -3.0, 'soft_clip': False,
                                                  'mains_highpass_hz': 60.0, 'sub_highpass_hz': 20.0})
        record = self.approve(max_dbfs=-18.0)
        result = self.start(tone(level_dbfs=-18))
        self.assertEqual(self.settle()['state'], 'complete')
        (argv, kwargs), = self.children.calls
        lease, = FakeLease.opened
        self.assertEqual(argv[4:-1], ['-a', '127.0.0.1', '-p', '1234', '--gain=-90', '--mute'])
        self.assertEqual(kwargs['pass_fds'], (lease.fd,))
        (muted_lease, _, observed), = self.muted
        self.assertEqual((muted_lease, observed), (lease, False))  # no receiver observation is required
        self.assertTrue(lease.closed)  # halt released the device
        graph = json.loads(Path(argv[-1]).read_text())
        self.assertEqual(graph['devices']['playback']['type'], 'Alsa')
        self.assertIs(graph['devices']['enable_rate_adjust'], False)
        self.assertEqual(graph['filters'][LIMITER]['parameters']['clip_limit'], -3.0)
        self.assertIn('protect_main_hp', graph['filters'])  # the owner's policy protection applies
        self.assertEqual(self.ledger()[record['nonce']]['uses'], 1)
        self.start(tone(level_dbfs=-30)); self.settle()
        self.assertEqual(self.ledger()[record['nonce']]['uses'], 2)
        end = self.audit()[1]
        self.assertEqual((end['op'], end['nonce'], end['cap_dbfs'], end['mode'], end['outcome'], end['run_id']),
                         ('measure_end', record['nonce'], -18.0, 'hardware', 'complete', result['run_id']))

    def test_direct_start_runs_without_a_record_inside_the_same_limits(self):
        def direct(segment):
            return self.worker.measurements.execute(audio_measure.DIRECT_START, start_args(segment))
        with self.assertRaisesRegex(ValueError, 'above the allowed'):
            direct(tone(level_dbfs=-11))  # above the worker's hard cap, with no policy file
        self.policy(measurement=True, measurement_max_dbfs=-30.0)
        with self.assertRaisesRegex(ValueError, 'above the allowed -30 dBFS'):
            direct(tone(level_dbfs=-29))
        self.policy(measurement=False)  # the owner's explicit off switch
        with self.assertRaisesRegex(PermissionError, 'measurement disabled by root policy'):
            direct(tone(level_dbfs=-30))
        self.assertEqual(self.children.calls, [])
        self.worker.tuning_policy.unlink()
        result = direct(tone(level_dbfs=-30))
        self.assertEqual(self.settle()['state'], 'complete')
        graph = json.loads(Path(self.children.calls[0][0][-1]).read_text())
        self.assertEqual(graph['filters'][LIMITER]['parameters']['clip_limit'], -1.0)
        self.assertEqual(self.ledger(), {})
        end = self.audit()[1]
        self.assertEqual((end['op'], end['nonce'], end['run_id']), ('measure_end', None, result['run_id']))

    def test_grant_is_exhausted_after_its_run_limit(self):
        self.policy(measurement=True)
        record = self.approve()
        ledger = self.worker.evidence / audio_tuning.LEDGER_NAME
        limit = audio_tuning.MAX_USES['measure']
        self.assertEqual(limit, 200)
        ledger.write_text(json.dumps({'version': 1, 'consumed': {
            record['nonce']: {'uses': limit - 1, 'expires': record['expires']}}}))
        self.start(); self.settle()
        self.assertEqual(self.ledger()[record['nonce']]['uses'], limit)
        self.refused('human approval required')

    def test_revoked_grant_stops_further_runs(self):
        self.policy(measurement=True)
        record = self.approve()
        self.start(); self.settle()
        (self.worker.approvals / audio_tuning.record_name(record)).unlink()
        self.refused('human approval required')

    def test_clip_flag_is_reported(self):
        self.policy(measurement=True)
        self.approve()
        self.popen('sleep')
        self.start()
        self.m.mark_clipped()  # what the device monitor does before it halts
        self.assertIs(self.status()['clipped'], True)
        self.worker.halt('device_identity_or_dsp_guard_lost')
        final = self.status()
        self.assertEqual((final['state'], final['reason'], final['clipped']),
                         ('failed', 'device_identity_or_dsp_guard_lost', True))
        self.assertIs(self.audit()[-1]['clipped'], True)


@unittest.skipUnless(BINARY.exists(), 'pinned CamillaDSP binary required')
class RenderTests(Base):
    def test_real_dsp_renders_the_program_to_the_right_outputs_and_ends_by_itself(self):
        self.use_sub()
        calls = []

        def real(argv, **kwargs):
            calls.append(argv)
            env = dict(os.environ)
            if Path('/opt/garage-audio/dsp/lib').is_dir(): env['LD_LIBRARY_PATH'] = '/opt/garage-audio/dsp/lib'
            return REAL_POPEN([str(BINARY), argv[-1]], env=env,
                              **{k: v for k, v in kwargs.items() if k in ('stdin', 'stdout', 'stderr')})
        self.popen_patch.stop()
        with patch.object(audio_container.subprocess, 'Popen', real), \
                patch.object(audio_measure, 'LEAD_IN_SECONDS', .5), patch.object(audio_measure, 'TAIL_SECONDS', .25):
            self.start(tone(seconds=0.5, channels=[0]), tone(start_s=1.0, seconds=0.5, f1=60, channels=[2]))
            final = self.settle(20)
        self.popen_patch.start()
        stderr = (self.worker.evidence / f'{self.worker.generation}-measure-1.stderr').read_text(errors='replace')
        self.assertEqual((final['state'], final['reason']), ('complete', 'measurement_complete'), stderr[-600:])
        rendered = array.array('f')
        rendered.frombytes((self.worker.evidence / f'{self.worker.generation}-measure.f32').read_bytes())
        channels = [rendered[index::12] for index in range(12)]
        frames = len(channels[0])
        self.assertGreaterEqual(frames, int(48000 * 2.0))
        peaks = [max(abs(v) for v in channel) for channel in channels]
        level = 10 ** (-20 / 20) * 10 ** (-6 / 20)  # stimulus level after the -6 dB headroom
        self.assertAlmostEqual(peaks[2], level, delta=level * .05)  # 1 kHz on the left main
        self.assertAlmostEqual(peaks[4], level, delta=level * .4)  # 60 Hz on the sub, below its 80 Hz low-pass
        self.assertEqual([peaks[c] for c in range(12) if c not in (2, 4)], [0.0] * 10)
        first = next(i for i, v in enumerate(channels[2]) if v)
        self.assertGreaterEqual(first, int(.5 * 48000))  # the lead-in silence comes first

    def test_measurement_graphs_pass_camilladsp_check(self):
        output = self.root / 'out.f32'
        graphs = {'stereo': measurement_graph(DEFAULT, output), 'sub': measurement_graph(SUB, output),
                  'full': measurement_graph(FULL, output), 'bypassed': measurement_graph(FULL, output, bypass_correction=True),
                  'hardware': hardware_measurement_graph(measurement_graph(FULL, output), [3, 4, 5])}
        env = dict(os.environ)
        if Path('/opt/garage-audio/dsp/lib').is_dir(): env['LD_LIBRARY_PATH'] = '/opt/garage-audio/dsp/lib'
        for name, graph in graphs.items():
            path = self.root / f'{name}.yaml'
            path.write_text(json.dumps(graph, allow_nan=False))
            result = REAL_POPEN([str(BINARY), '--check', str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            _, stderr = result.communicate(timeout=20)
            with self.subTest(name):
                self.assertEqual(result.returncode, 0, stderr.decode(errors='replace')[-400:])


if __name__ == '__main__':
    unittest.main()
