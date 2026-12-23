"""Synthetic: guardian containment, the stale device policy guard, specific halt reasons and the
level snapshot. No device, no sound."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from garage_audio import audio_container, audio_device, audio_public
from garage_audio.audio_container import Worker

ROOT = Path(__file__).resolve().parents[1]


def policy(outputs=(1, 2, 3, 4), layout='2.2', serial='SYNTHETIC0001'):
    value = {'version': 2, 'identity': {'vendor': '30be', 'product': '0101', 'serial': serial,
                                        'alsa_card': 'DAC', 'pcm': 0},
             'capabilities': {'channels': 8, 'format': 'S32_LE', 'samplerate': 48000},
             'device_uid': 1002, 'device_gid': 1003, 'outputs': list(outputs)}
    if len(outputs) == 4:
        value['layout'] = layout
    return audio_device.validate_policy(value)


def read_policy(path):
    """load_policy without the root ownership check, which an unprivileged test cannot satisfy."""
    return audio_device.validate_policy(json.loads(Path(path).read_text()))


def replaced_stat(path):
    """os.stat as seen in a container after the host replaced the bind-mounted ``path``."""
    real = os.stat

    def stat(name, *args, **kwargs):
        if str(name) == str(path):
            return types.SimpleNamespace(st_nlink=0)
        return real(name, *args, **kwargs)
    return patch.object(audio_device.os, 'stat', stat)


class StuckChild:
    """Killed, but in uninterruptible sleep: wait() times out until ``exited`` is set."""
    pid, exited, killed = 4242, False, False

    def poll(self):
        return -9 if self.exited else None

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired('dsp', timeout)


class Lease:
    closed = False

    def close(self):
        self.closed = True


def until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(.01)
    return condition()


class Base(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)

    def worker(self):
        worker = Worker(self.root, self.root/'evidence')
        worker._exit = lambda code: None  # a fault must never end the test process
        self.addCleanup(self.close, worker)
        return worker

    def close(self, worker):
        worker.closed.set()
        worker.guardian.join(5)
        worker.halt('test_exit')

    def write(self, value):
        path = self.root/'device-policy.json'
        path.write_text(json.dumps(value))
        return path

    def hardware(self, value):
        """A real hardware-mode worker whose policy is a file the test can rewrite."""
        path = self.write(value)
        with patch.object(audio_device, 'load_policy', return_value=value), \
                patch.object(Worker, 'monitor_device'):
            worker = Worker(self.root, self.root/'evidence', mode='hardware',
                            network_lease=self.root/'lease.json', network_generation='g')
        worker._exit = lambda code: None
        self.assertEqual(worker.device_policy_path, Path('/device-policy.json'))
        worker.device_policy_path, worker.load_policy = path, read_policy
        self.addCleanup(self.close, worker)
        for patcher in (patch.object(audio_device, 'load_policy', read_policy),
                        patch.object(worker, 'network_valid', return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return worker


class HaltTests(Base):
    def test_unreaped_child_is_contained_and_stays_reported(self):
        worker, child, lease = self.worker(), StuckChild(), Lease()
        worker.children, worker.device_lease = [child], lease
        with patch.object(worker.measurements, 'finished') as finished:
            worker.halt('public_silence_only')
        finished.assert_called_once()
        self.assertEqual(finished.call_args.args[0], 'public_silence_only')
        self.assertTrue(child.killed and lease.closed)
        status = audio_public._status(worker.status())
        self.assertEqual((status['state'], status['reason'], status['device_open'], status['guardian_alive']),
                         ('off', 'child_unreaped', False, True))
        # The network owner reads an empty list as proof of closure: not while the child may run.
        self.assertEqual(status['owned_children'], [4242])
        worker.halt('output_start_failed')  # the caller's generic halt keeps the specific reason
        self.assertEqual((worker.reason, worker.owned_pids()), ('child_unreaped', [4242]))
        child.exited = True
        self.assertEqual(worker.status()['owned_children'], [])

    def test_unreaped_reason_survives_routine_halts_until_the_child_exits(self):
        worker, child = self.worker(), StuckChild()
        worker.children = [child]
        worker.halt('public_silence_only')
        for reason in ('receiver_stopped_or_unknown', 'capture_connect_failed', 'child_start_failed'):
            worker.halt(reason)
            self.assertEqual((worker.reason, worker.owned_pids()), ('child_unreaped', [4242]))
        child.exited = True
        worker.halt('receiver_stopped_or_unknown')
        self.assertEqual((worker.reason, worker.stuck, worker.unreaped), ('receiver_stopped_or_unknown', [], []))

    def test_play_and_measurement_are_refused_beside_an_unreaped_child(self):
        import socket
        worker, child = self.worker(), StuckChild()
        worker.children = [child]
        worker.halt('public_silence_only')
        with patch.object(audio_container.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(PermissionError, '^child_unreaped$'):
                worker.start_owned(None)
            child.exited = True  # exits just before the caller's generic halt: still the specific reason
            worker.halt('output_start_failed')
            self.assertEqual((worker.state, worker.reason), ('off', 'child_unreaped'))
            child.exited, worker.stuck = False, [child]
            client, server = socket.socketpair()
            with client, patch.object(worker.measurements, 'execute') as execute:
                client.sendall(b'{"operation": "audio.measure.start", "arguments": {}}\n')
                worker.handle_client(server, 'public', os.getuid())
                self.assertEqual(json.loads(client.recv(4096)), {'ok': False, 'error': 'child_unreaped'})
            execute.assert_not_called()
            popen.assert_not_called()

    def test_a_child_that_is_only_just_exiting_is_not_called_stuck(self):
        """Another thread's halt is still in its wait: no start, but no alarming reason either."""
        worker, child = self.worker(), StuckChild()
        worker.unreaped = [child]
        worker.halt('receiver_stopped_or_unknown')
        self.assertEqual(worker.reason, 'receiver_stopped_or_unknown')
        with patch.object(audio_container.subprocess, 'Popen') as popen, \
                self.assertRaisesRegex(RuntimeError, 'still exiting'):
            worker.start_owned(None)
        popen.assert_not_called()

    def test_a_revoked_launch_child_is_contained(self):
        worker, child, seen = self.worker(), StuckChild(), []
        child.stdout = io.BytesIO()
        child.kill = lambda: seen.append(worker.owned_pids())

        def popen(*_, **__):
            worker.halt('public_silence_only')  # a Stop lands during the launch
            return child
        with patch.object(audio_container.subprocess, 'Popen', popen), \
                self.assertRaisesRegex(RuntimeError, '^child launch revoked$'):
            worker.start_owned(None)
        self.assertEqual(seen, [[4242]])  # listed before the kill
        self.assertTrue(child.stdout.closed)
        worker.halt('output_start_failed')
        self.assertEqual((worker.state, worker.reason, worker.owned_pids()), ('off', 'child_unreaped', [4242]))

    def test_truncated_child_list_is_never_empty(self):
        worker = self.worker()
        worker.unreaped = [StuckChild() for _ in range(6)]
        self.assertEqual(len(worker.owned_pids()), 6)
        self.assertEqual(audio_public._status(worker.status())['owned_children'], [4242] * 4)

    def test_closure_evidence_names_an_unreaped_child(self):
        worker = self.worker()
        worker.closed.set()
        worker.guardian.join(5)  # only this thread writes the acknowledgement below
        worker.network_lease, worker.network_generation = self.root/'absent.json', 'g'
        worker.children = [StuckChild()]
        worker._guard_once(time.monotonic())
        ack = json.loads((worker.evidence/'network-closed.json').read_text())
        self.assertEqual((ack['state'], ack['owned_children'], worker.reason), ('off', [4242], 'child_unreaped'))

    def test_later_children_are_still_waited_for(self):
        worker = self.worker()
        real = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(30)'])
        worker.children = [StuckChild(), real]
        worker.halt('public_silence_only')
        self.assertIsNotNone(real.returncode)


class GuardianTests(Base):
    def faulting(self, worker):
        codes = []
        worker._exit = codes.append
        return codes

    def test_unexpected_error_halts_and_exits(self):
        worker, lease = self.worker(), Lease()
        codes = self.faulting(worker)
        worker.device_lease = lease
        worker.last_device_check = time.monotonic() + 60
        with patch.object(worker, '_guard_once', side_effect=RuntimeError('unexpected')):
            self.assertTrue(until(lambda: codes))
            worker.guardian.join(5)
        self.assertEqual((codes, worker.state, worker.reason, lease.closed), ([70], 'off', 'guardian_fault', True))
        self.assertIs(worker.status()['guardian_alive'], False)

    def test_a_failing_halt_still_exits(self):
        # SystemExit would otherwise end only the guardian thread, without a word.
        for error in (OSError('unexpected'), SystemExit(1)):
            with self.subTest(error=error):
                worker = self.worker()
                codes = self.faulting(worker)
                with patch.object(worker, 'halt', side_effect=error), \
                        patch.object(worker, '_guard_once', side_effect=error):
                    self.assertTrue(until(lambda: codes))
                    worker.guardian.join(5)
                self.assertEqual(codes, [70])

    def test_a_hanging_halt_still_exits(self):
        self.assertEqual(audio_container.GUARDIAN_EXIT_SECONDS, 5)
        worker, release = self.worker(), threading.Event()
        codes = self.faulting(worker)
        with patch.object(audio_container, 'GUARDIAN_EXIT_SECONDS', .1), \
                patch.object(worker, 'halt', side_effect=lambda reason: release.wait(10)), \
                patch.object(worker, '_guard_once', side_effect=RuntimeError('unexpected')):
            self.assertTrue(until(lambda: codes))
            self.assertTrue(worker.guardian.is_alive())  # still inside the halt: the timer did it
            release.set()
            worker.guardian.join(5)

    def test_without_a_timer_thread_the_halt_is_still_tried(self):
        worker = self.worker()
        codes = self.faulting(worker)
        with patch.object(audio_container.threading, 'Timer', side_effect=RuntimeError('no thread')):
            worker._guardian_fault()
        self.assertEqual((codes, worker.reason), ([70], 'guardian_fault'))

    def test_play_is_refused_without_a_guardian(self):
        for worker in (self.worker(), self.hardware(policy())):
            with self.subTest(worker.mode):
                worker.closed.set()
                worker.guardian.join(5)
                with patch.object(audio_container.subprocess, 'Popen') as popen, \
                        patch.object(audio_device, 'DeviceLease') as lease, \
                        self.assertRaisesRegex(PermissionError, '^guardian_fault$'):
                    worker.start_owned(None)
                popen.assert_not_called()
                lease.assert_not_called()
                worker.halt('output_start_failed')
                self.assertEqual((worker.state, worker.reason), ('off', 'guardian_fault'))

    def test_terminal_standby_loop_is_contained_too(self):
        worker = self.worker()
        codes = self.faulting(worker)
        with patch.object(worker, '_guard_once', return_value=True), \
                patch.object(worker, 'network_valid', side_effect=SystemExit(1)):
            self.assertTrue(until(lambda: codes))
            worker.guardian.join(5)
        self.assertEqual((codes, worker.reason), ([70], 'guardian_fault'))

    def test_the_real_exit_ends_the_process(self):
        code = ('import sys, time\n'
                'from garage_audio.audio_container import Worker\n'
                'def fault(self, now): raise RuntimeError("unexpected")\n'
                'Worker._guard_once = fault\n'
                'Worker(sys.argv[1], sys.argv[1] + "/evidence")\n'
                'time.sleep(20)\n')
        done = subprocess.run([sys.executable, '-B', '-c', code, str(self.root)], timeout=15, cwd=ROOT,
                              env=dict(os.environ, PYTHONPATH=str(ROOT)))
        self.assertEqual(done.returncode, 70)

    def test_guardian_alive_is_public_and_boolean(self):
        status = self.worker().status()
        self.assertIs(audio_public._status(status)['guardian_alive'], True)
        for bad in (1, 'true', None):
            with self.subTest(bad), self.assertRaises(ValueError):
                audio_public._status(dict(status, guardian_alive=bad))


class Clock:
    """Fake monotonic clock for audio_container only; sleeping advances it."""
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class HaltReasonTests(Base):
    """The three time limits. The guardian thread is stopped; each pass is made by hand."""
    def playing(self):
        """A worker that really started (idle children), with its deadline armed by the real code."""
        worker, clock = self.worker(), Clock()
        worker.closed.set()
        worker.guardian.join(5)
        worker.guardian = types.SimpleNamespace(is_alive=lambda: True, join=lambda timeout: None)
        real = subprocess.Popen

        def popen(argv, **options):
            return real([sys.executable, '-c', 'import time;time.sleep(60)'], stdin=options.get('stdin'),
                        stdout=options.get('stdout'), stderr=options.get('stderr'))
        patcher = patch.object(audio_container, 'time', clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        worker.last_observation = clock.now
        with patch.object(audio_container.subprocess, 'Popen', popen):
            worker.start_owned(None)
        self.assertEqual((worker.state, worker.deadline), ('playing', clock.now + 4 * 3600))
        return worker, clock

    def halted(self, worker, reason):
        self.assertEqual((worker.state, worker.reason, worker.deadline, worker.owned_pids()), ('off', reason, 0, []))

    def test_playback_cap(self):
        self.assertEqual((audio_container.MAX_PLAY, audio_container.MAX_PAUSE, audio_container.WATCHDOG),
                         (4 * 3600, 600, 3.0))
        worker, clock = self.playing()
        clock.now = worker.deadline - .01
        worker.last_observation = clock.now
        worker._guard_once(clock.now)
        self.assertEqual(worker.state, 'playing')
        clock.now = worker.deadline
        worker._guard_once(clock.now)
        self.halted(worker, 'playback_cap_reached')

    def test_a_stop_clears_the_levels(self):
        worker, clock = self.playing()
        worker.signal = {'observed': clock.now, 'clipped_samples': 0, 'peak_dbfs': [-3.0], 'rms_dbfs': [-9.0]}
        self.assertEqual(worker.status()['signal']['peak_dbfs'], [-3.0])
        worker.halt('public_silence_only')
        self.assertIsNone(worker.status()['signal'])

    def test_pause_expiry(self):
        worker, clock = self.playing()
        worker.halt('receiver_paused', paused=True)
        clock.now = worker.last_observation = worker.pause_deadline - .01
        worker._guard_once(clock.now)
        self.assertEqual((worker.state, worker.reason), ('paused', 'receiver_paused'))
        clock.now += .01
        worker._guard_once(clock.now)
        self.halted(worker, 'pause_expired')

    def test_observation_watchdog(self):
        for paused in (False, True):
            worker, clock = self.playing()
            if paused:
                worker.halt('receiver_paused', paused=True)
            clock.now = worker.last_observation + audio_container.WATCHDOG
            worker._guard_once(clock.now)
            self.assertNotEqual(worker.state, 'off')
            clock.now += .01
            worker._guard_once(clock.now)
            self.halted(worker, 'observation_watchdog')

    def test_the_cap_is_named_first_and_covers_a_pause(self):
        worker, clock = self.playing()
        worker.halt('receiver_paused', paused=True)
        clock.now = worker.deadline + 1  # all three limits have passed
        worker._guard_once(clock.now)
        self.halted(worker, 'playback_cap_reached')

    def test_fault_reason(self):
        violation, fallback = audio_container.GuardViolation, 'device_identity_or_dsp_guard_lost'
        for error, source, reason in (
                (audio_device.DeviceUnavailable('private'), None, 'device_missing'),
                (PermissionError('private'), None, 'device_permission'),
                (ValueError('private'), None, 'device_changed'),
                (OSError('private'), None, 'dsp_unreachable'),
                (ConnectionRefusedError('private'), None, 'dsp_unreachable'),
                (violation('output_clipped'), None, 'output_clipped'),
                (violation('dsp_volume_violation'), None, 'dsp_volume_violation'),
                (RuntimeError('private'), None, fallback),
                (KeyError('private'), None, fallback),
                # The monitor also says what it was checking, so one side is not blamed for the other.
                (ValueError('private'), 'device', 'device_changed'),
                (PermissionError('private'), 'device', 'device_permission'),
                (OSError('private'), 'device', fallback),
                (ValueError('private'), 'dsp', fallback),
                (PermissionError('private'), 'dsp', 'dsp_unreachable'),
                (OSError('private'), 'dsp', 'dsp_unreachable')):
            with self.subTest(error=error, source=source):
                self.assertEqual(audio_container.fault_reason(error, source), reason)


class FakeDsp:
    """The parts of pycamilladsp's CamillaClient that the device monitor uses."""
    def __init__(self, clipped=0, volume=0, connect=None, levels=None):
        self.clipped, self.volume_db, self.fault, self.reads, self.timeouts = clipped, volume, connect, 0, []
        self.values = levels or {'playback_peak': [-50, -50, -12.34, -14, 3, -50, -50, -50],
                                 'playback_rms': [-60, -60, -20, -1000, -30, -60, -60, -60]}
        self.status = types.SimpleNamespace(clipped_samples=lambda: self.clipped)
        self.volume = types.SimpleNamespace(main_volume=lambda: self.volume_db)
        self.levels = types.SimpleNamespace(levels=self.read)
        self._ws = types.SimpleNamespace(settimeout=self.timeouts.append)

    def __call__(self, host, port):
        return self

    def connect(self):
        if self.fault:
            raise self.fault

    def disconnect(self):
        pass

    def read(self):
        self.reads += 1
        if isinstance(self.values, Exception):
            raise self.values
        return self.values


class MonitoredLease(Lease):
    error, checks = None, 0

    def verify(self):
        self.checks += 1
        if self.error:
            raise self.error


class MonitorTests(Base):
    def monitored(self, dsp, state='playing', clipped_start=0):
        """The real monitor thread and the real guardian over a fake lease and DSP client."""
        worker, lease = self.worker(), MonitoredLease()
        worker.outputs, worker.clipped_start = [3, 4, 5], clipped_start
        now = time.monotonic()
        worker.last_observation = worker.last_device_check = now + 60
        worker.deadline = now + 60
        module = types.ModuleType('camilladsp')
        module.CamillaClient = dsp
        patcher = patch.dict(sys.modules, camilladsp=module)
        patcher.start()
        self.addCleanup(patcher.stop)
        worker.device_lease, worker.state = lease, state
        thread = threading.Thread(target=worker.monitor_device, daemon=True)
        self.addCleanup(lambda: (worker.closed.set(), thread.join(5)))
        self.monitor = thread.start
        return worker, lease

    def halted(self, worker, lease, reason):
        self.assertTrue(until(lambda: lease.closed))
        self.assertEqual((worker.state, worker.reason, worker.device_lease), ('off', reason, None))
        self.assertNotIn('private', json.dumps(worker.status()))

    def test_each_fault_halts_with_its_own_reason(self):
        for verify, dsp, reason in (
                (audio_device.DeviceUnavailable('private'), FakeDsp(), 'device_missing'),
                (PermissionError('private'), FakeDsp(), 'device_permission'),
                (ValueError('private'), FakeDsp(), 'device_changed'),
                (RuntimeError('private'), FakeDsp(), 'device_identity_or_dsp_guard_lost'),
                (None, FakeDsp(connect=ConnectionRefusedError('private')), 'dsp_unreachable'),
                (None, FakeDsp(volume=.5), 'dsp_volume_violation'),
                (None, FakeDsp(clipped=5), 'output_clipped')):
            with self.subTest(reason):
                worker, lease = self.monitored(dsp)
                lease.error = verify
                self.monitor()
                self.halted(worker, lease, reason)

    def test_clipping_ends_a_measurement_as_failed(self):
        from garage_audio.audio_measure import Run
        dsp = FakeDsp(clipped=2)
        worker, lease = self.monitored(dsp, state='off', clipped_start=2)
        run = Run(worker.stop_generation, [], 60, 0, 'none', None, -12.0)
        run.deadline, run.running = time.monotonic() + 60, True
        worker.measurements.active, worker.state = run, 'measuring'
        self.monitor()
        self.assertTrue(until(lambda: worker.signal))
        self.assertEqual(worker.measurements.status()['state'], 'running')
        dsp.clipped = 9
        self.halted(worker, lease, 'output_clipped')
        self.assertTrue(until(lambda: worker.measurements.active is None))
        self.assertEqual(worker.measurements.status(), {'state': 'failed', 'run_id': run.id,
                                                        'reason': 'output_clipped', 'clipped': True})
        self.assertTrue(until(lambda: worker.signal))  # set after the halt, which clears the levels
        signal = audio_public._status(worker.status())['signal']
        self.assertEqual((signal['clipped_samples'], signal['peak_dbfs'], signal['rms_dbfs']), (7, [], []))

    def test_snapshot_covers_the_routed_outputs_and_goes_stale(self):
        dsp = FakeDsp(clipped=4)
        worker, lease = self.monitored(dsp, clipped_start=4)
        self.assertIsNone(worker.status()['signal'])
        self.monitor()
        self.assertTrue(until(lambda: worker.signal))
        signal = audio_public._status(worker.status())['signal']
        self.assertLess(signal.pop('age_seconds'), 2)
        # Out of range is clamped: digital silence reads as -1000, a peak may be above full scale.
        self.assertEqual(signal, {'clipped_samples': 0, 'peak_dbfs': [-12.3, -14.0, 0.0],
                                  'rms_dbfs': [-20.0, -200.0, -30.0]})
        self.assertEqual(set(dsp.timeouts), {audio_container.SIGNAL_TIMEOUT})
        worker.closed.set()
        time.sleep(.15)  # let a last iteration finish
        worker.signal = dict(worker.signal, observed=time.monotonic() - audio_container.SIGNAL_FRESH)
        self.assertIsNone(worker.status()['signal'])
        self.assertFalse(lease.closed)

    def test_reads_are_rate_limited(self):
        dsp = FakeDsp()
        worker, lease = self.monitored(dsp)
        with patch.object(audio_container, 'SIGNAL_INTERVAL', 60):
            self.monitor()
            self.assertTrue(until(lambda: lease.checks > 4))
        self.assertEqual(dsp.reads, 1)

    def test_first_read_is_immediate_after_boot(self):
        worker, dsp, interval = self.worker(), FakeDsp(), audio_container.SIGNAL_INTERVAL
        # Monotonic time counts from boot, so it can be smaller than the interval.
        for now, reads in ((0.0, 1), (interval / 2, 1), (interval, 2), (interval * 1.5, 2)):
            with self.subTest(now=now):
                clock = types.SimpleNamespace(monotonic=lambda: now, sleep=time.sleep)
                with patch.object(audio_container, 'time', clock):
                    worker.read_signal(dsp, None, 0)
                self.assertEqual(dsp.reads, reads)

    def test_a_failed_meter_never_halts(self):
        nan = {'playback_peak': [float('nan')] * 8, 'playback_rms': [-10] * 8}
        for levels in (OSError('private'), RuntimeError('private'), {'playback_peak': [], 'playback_rms': []},
                       {'other': 1}, nan):
            with self.subTest(levels=levels):
                dsp = FakeDsp(levels=levels)
                worker, lease = self.monitored(dsp)
                self.monitor()
                self.assertTrue(until(lambda: dsp.reads >= 2 and lease.checks > dsp.reads))
                self.assertEqual((worker.state, lease.closed, worker.status()['signal']), ('playing', False, None))
                self.assertLessEqual(worker.last_device_check, time.monotonic())  # the guard kept checking

    def test_a_client_without_a_timeout_is_not_metered(self):
        dsp = FakeDsp()
        dsp._ws = None
        worker, lease = self.monitored(dsp)
        self.monitor()
        self.assertTrue(until(lambda: lease.checks > 4))
        self.assertEqual((dsp.reads, worker.state, worker.signal), (0, 'playing', None))

    def test_public_status_validates_the_signal(self):
        status = self.worker().status()
        good = {'age_seconds': .1, 'clipped_samples': 0, 'peak_dbfs': [-3.5, 0], 'rms_dbfs': [-200, -20]}
        for value in (None, good, dict(good, peak_dbfs=[], rms_dbfs=[])):
            self.assertEqual(audio_public._status(dict(status, signal=value))['signal'], value)
        for bad in (0, [], {}, 'x', dict(good, extra=1), {k: v for k, v in good.items() if k != 'rms_dbfs'},
                    dict(good, age_seconds=float('inf')), dict(good, age_seconds=-1), dict(good, age_seconds=None),
                    dict(good, clipped_samples=-1), dict(good, clipped_samples=1.0), dict(good, clipped_samples=True),
                    dict(good, peak_dbfs=[-1] * 5), dict(good, peak_dbfs=[.1]), dict(good, rms_dbfs=[-201]),
                    dict(good, rms_dbfs=[float('nan')]), dict(good, rms_dbfs=['-3']), dict(good, peak_dbfs=(-3,))):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, '^Invalid worker status$'):
                audio_public._status(dict(status, signal=bad))


class PolicyTests(Base):
    def test_policy_stale(self):
        loaded = policy()
        path = self.write(loaded)
        with patch.object(audio_device, 'load_policy', read_policy):
            self.assertIs(audio_device.policy_stale(path, loaded), False)
            with replaced_stat(path):
                self.assertIs(audio_device.policy_stale(path, loaded), True)
            for changed in (policy(layout='bi-amp'), policy((1, 2)), policy(serial='SYNTHETIC0002')):
                self.write(changed)
                self.assertIs(audio_device.policy_stale(path, loaded), True)
            path.write_text('{')
            self.assertIs(audio_device.policy_stale(path, loaded), True)
            path.unlink()
            self.assertIs(audio_device.policy_stale(path, loaded), True)
        with patch.object(audio_device, 'load_policy', side_effect=PermissionError('unreadable')):
            self.assertIs(audio_device.policy_stale(self.write(loaded), loaded), True)

    def test_replacing_a_bind_mounted_file_reads_as_zero_links(self):
        """The kernel behaviour policy_stale relies on, with the container's single-file mount shape."""
        if not shutil.which('unshare') or subprocess.run(['unshare', '-rm', 'true'], capture_output=True).returncode:
            self.skipTest('unprivileged mount namespace required')
        script = ('set -e; cd "$1"; echo old > host; : > inside; mount --bind host inside; '
                  'mount -o remount,bind,ro inside; stat -c %h inside; '
                  'echo new > next; mv next host; stat -c %h inside; cat inside host')
        done = subprocess.run(['unshare', '-rm', 'sh', '-c', script, 'sh', str(self.root)],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual((done.stdout.split(), done.returncode), (['1', '0', 'old', 'new'], 0), done.stderr)

    def refused(self, worker, call):
        with patch.object(audio_container.subprocess, 'Popen') as popen, \
                patch.object(audio_device, 'DeviceLease') as lease, \
                patch('garage_audio.audio_config.compile_graph') as compiled, \
                self.assertRaisesRegex(PermissionError, '^device_policy_changed$'):
            call()
        for mock in (popen, lease, compiled):
            mock.assert_not_called()
        worker.halt('output_start_failed')  # as Worker.event does; the specific reason survives
        self.assertEqual((worker.state, worker.reason), ('off', 'device_policy_changed'))

    def test_play_is_refused_after_a_layout_change(self):
        worker = self.hardware(policy())
        self.write(policy(layout='bi-amp'))
        self.refused(worker, lambda: worker.start_owned(None))
        self.refused(worker, lambda: worker.start_owned(None))  # not cleared by a second Play

    def test_play_is_refused_after_the_file_was_replaced(self):
        worker = self.hardware(policy())
        with replaced_stat(worker.device_policy_path):
            self.refused(worker, lambda: worker.start_owned(None))

    def test_unchanged_policy_reaches_the_device_lease(self):
        worker = self.hardware(policy())
        with patch.object(audio_device, 'DeviceLease', side_effect=RuntimeError('stop before device')), \
                self.assertRaisesRegex(RuntimeError, 'stop before device'):
            worker.start_owned(None)

    def test_measurement_start_is_refused_over_the_socket(self):
        import socket
        worker = self.hardware(policy())
        self.write(policy(layout='bi-amp'))
        for operation in audio_container.MEASURE_STARTS:
            self.assertIn(operation, audio_public.MEASURE_OPERATIONS)
            client, server = socket.socketpair()
            with client, patch.object(worker.measurements, 'execute') as execute:
                client.sendall(json.dumps({'operation': operation, 'arguments': {}}).encode() + b'\n')
                worker.handle_client(server, 'public', os.getuid())
                self.assertEqual(json.loads(client.recv(4096)), {'ok': False, 'error': 'device_policy_changed'})
                execute.assert_not_called()

    def test_change_during_device_preparation_never_unmutes(self):
        worker = self.hardware(policy())
        self.write(policy(layout='bi-amp'))
        client = types.ModuleType('camilladsp')
        client.CamillaClient = lambda *_: self.fail('the DSP must stay muted')
        lease = Lease()
        worker.device_lease = lease
        with patch.dict(sys.modules, camilladsp=client), self.assertRaisesRegex(PermissionError, 'device_policy_changed'):
            worker.open_muted_device(lease, worker.stop_generation)
        self.assertTrue(lease.closed)

    def test_change_during_preparation_keeps_its_reason(self):
        def child(*_, **__):
            real = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(60)'],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self.addCleanup(real.stdin.close)
            self.addCleanup(real.stdout.close)
            return real
        worker = self.hardware(policy())
        lease = Lease()
        # The file changes once the lease is open, before the pre-unmute check.
        lease.verify, lease.fd = lambda: self.write(policy(layout='bi-amp')), 0
        spawned = types.SimpleNamespace(Popen=child, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL,
                                        TimeoutExpired=subprocess.TimeoutExpired)
        with patch.object(audio_container, 'subprocess', spawned), \
                patch.object(audio_device, 'DeviceLease', return_value=lease), \
                self.assertRaisesRegex(PermissionError, '^device_policy_changed$'):
            worker.start_owned(None)
        self.assertEqual((worker.reason, worker.owned_pids(), lease.closed), ('device_policy_changed', [], True))
        worker.halt('output_start_failed')  # as Worker.event does
        self.assertEqual((worker.state, worker.reason), ('off', 'device_policy_changed'))
        worker.halt('output_start_failed')  # consumed: a later failure is not blamed on it
        self.assertEqual(worker.reason, 'output_start_failed')

    def test_change_during_measurement_preparation_keeps_its_reason(self):
        worker = self.hardware(policy())
        self.write(policy(layout='bi-amp'))
        with self.assertRaises(PermissionError):
            worker.open_muted_device(Lease(), worker.stop_generation, observed=False)
        worker.halt('measurement_start_failed')  # as Measurements.start does
        self.assertEqual((worker.state, worker.reason), ('off', 'device_policy_changed'))

    def test_a_missing_policy_file_is_stale(self):
        """Hardware mode has no way to switch the check off, not even a policy file that is gone."""
        worker = self.hardware(policy())
        worker.device_policy_path.unlink()
        self.refused(worker, lambda: worker.start_owned(None))

    def test_lease_revokes_on_routing_change_or_replacement(self):
        path, lock = self.write(policy()), self.root/'owner.lock'
        lock.touch(mode=0o600)
        with patch.object(audio_device, 'load_policy', read_policy), \
                patch.object(audio_device, '_owner', return_value=(os.getuid(), os.getgid())), \
                patch.object(audio_device.DeviceLease, '_inspect', return_value='binding'):
            lease = audio_device.DeviceLease(path, lock)
            self.addCleanup(lease.close)
            self.assertEqual(lease.verify(), 'hw:CARD=DAC,DEV=0')
            with replaced_stat(path), self.assertRaisesRegex(ValueError, 'routing changed'):
                lease.verify()
            for changed in (policy(layout='bi-amp'), policy((1, 2, 3))):
                self.write(changed)
                with self.assertRaisesRegex(ValueError, 'routing changed'):
                    lease.verify()


class BootstrapTests(Base):
    def setUp(self):
        super().setUp()
        self.script = runpy.run_path(str(ROOT/'scripts/bootstrap-container-audio.py'))

    def test_routing_changed(self):
        changed = self.script['routing_changed']
        self.assertIs(changed(policy(), policy(layout='bi-amp')), True)
        self.assertIs(changed(policy(), policy(serial='SYNTHETIC0002')), True)
        self.assertIs(changed(policy(), policy()), False)

    def test_owner_active(self):
        def answer(text):
            def run(argv, **options):
                self.assertEqual((argv, options['timeout']),
                                 (['systemctl', 'is-active', 'garage-audio-network.service'], 5))
                return types.SimpleNamespace(stdout=text)
            return run
        active = self.script['owner_active']
        for state in ('active', 'activating', 'reloading', 'deactivating', 'unknown', ''):
            self.assertIs(active(answer(state + '\n')), True, state)
        for state in ('inactive', 'failed'):
            self.assertIs(active(answer(state + '\n')), False, state)
        for error in (subprocess.TimeoutExpired('systemctl', 5), FileNotFoundError('systemctl')):
            def run(*_, **__):
                raise error
            self.assertIs(active(run), True)

    def apply(self, installed, wanted, active):
        """main() --apply up to exclusive(), the first step after the receipt is created."""
        path, frozen, receipt = self.root/'docker-device.json', self.root/'frozen', self.root/'receipt'
        path.unlink(missing_ok=True)
        if receipt.exists():
            receipt.rmdir()
        if installed is not None:
            path.write_text(installed if isinstance(installed, str) else json.dumps(installed))
        frozen.write_bytes(b'inventory')
        digest = self.script['hashlib'].sha256(b'inventory').hexdigest()
        found = {'identity': wanted['identity'], 'capabilities': wanted['capabilities'],
                 'nodes': {'pcmC1D0p': {}, 'controlC1': {}}}
        argv = ['bootstrap', '--apply', '--policy', '/unused', '--frozen-inventory', str(frozen),
                '--candidate-sha256', digest, '--receipt', str(receipt)]
        with patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()), \
                patch.object(os, 'geteuid', return_value=0), \
                patch.dict(self.script['main'].__globals__, HOST_POLICY=path, load_policy=read_policy,
                           expected_policy=lambda args: wanted, inventory=lambda **_: found,
                           owner_active=lambda: active,
                           exclusive=lambda nodes: (_ for _ in ()).throw(RuntimeError('past the check'))), \
                self.assertRaises(RuntimeError) as caught:
            self.script['main']()
        return str(caught.exception), receipt.exists()

    def test_apply_refuses_a_live_routing_change_before_any_write(self):
        biamp = policy(layout='bi-amp')
        for installed in (policy(), '{'):
            error, written = self.apply(installed, biamp, active=True)
            self.assertIn('systemctl stop garage-audio-network.service', error)
            self.assertFalse(written)
        for installed, active in ((policy(), False), (biamp, True), (None, True)):
            self.assertEqual(self.apply(installed, biamp, active), ('past the check', True))

    def install(self, refuse):
        """main() --apply through the writes, with every host path below the test directory."""
        wanted, order, frozen = policy(), [], self.root/'frozen'
        frozen.write_bytes(b'inventory')
        host = self.root/'docker-device.json'
        (self.root/'dev/snd').mkdir(parents=True, exist_ok=True)
        for name in ('pcmC1D0p', 'controlC1'):
            (self.root/'dev/snd'/name).touch()

        def path(name):
            return Path(name) if str(name).startswith(str(self.root)) else self.root/str(name).lstrip('/')
        node = {'inode': 0, 'uid': 0, 'gid': 0, 'mode': 0o600}
        found = {'identity': wanted['identity'], 'capabilities': wanted['capabilities'], 'connection': 'x',
                 'nodes': {'pcmC1D0p': node, 'controlC1': node}}

        def check(where, value):
            order.append('check')
            refuse(order)
        argv = ['bootstrap', '--apply', '--policy', '/unused', '--frozen-inventory', str(frozen),
                '--candidate-sha256', self.script['hashlib'].sha256(b'inventory').hexdigest(),
                '--receipt', str(self.root/'receipt')]
        with patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()), \
                patch.object(os, 'geteuid', return_value=0), patch.object(os, 'chown'), \
                patch.object(self.script['pwd'], 'getpwuid', return_value=types.SimpleNamespace(pw_gid=1002)), \
                patch.object(subprocess, 'run', side_effect=lambda argv, **_: order.append(argv[0])), \
                patch.dict(self.script['main'].__globals__, HOST_POLICY=host, Path=path,
                           expected_policy=lambda args: wanted, inventory=lambda **_: found,
                           exclusive=lambda nodes: None, refuse_live_routing_change=check,
                           durable=lambda target, data, mode: order.append(
                               'policy' if target == host else 'write')):
            self.script['main']()
        return order

    def test_the_owner_is_checked_again_right_before_the_policy_is_written(self):
        order = self.install(lambda order: None)
        self.assertEqual(order[order.index('policy') - 1], 'check')
        self.assertLess(order.index('systemd-sysusers'), order.index('policy') - 1)

    def test_a_service_started_during_the_bootstrap_keeps_its_policy(self):
        seen = []

        def refuse(order):
            seen[:] = order
            if 'systemd-sysusers' in order:
                raise RuntimeError('service is active')
        with self.assertRaisesRegex(RuntimeError, 'service is active'):
            self.install(refuse)
        self.assertNotIn('policy', seen)


if __name__ == '__main__':
    unittest.main()
