"""Synthetic: owned audio children outlive the request thread that asked for them, and nothing else.

PR_SET_PDEATHSIG (audio_child) fires when the THREAD that created the child exits. These tests
use the real worker, its real sockets and the real audio_child up to its final exec, which runs
a sleeping Python process instead of pw-record or CamillaDSP. No device, no sound."""
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from garage_audio import audio_container
from garage_audio.audio_container import Worker, request

ROOT = Path(__file__).resolve().parents[1]
REAL_POPEN = subprocess.Popen
# The real audio_child.main(), prctl and parent check included; only the program it becomes is fake.
CHILD = '''import os, sys
execvp = os.execvp
os.execvp = lambda *_: execvp(sys.executable, [sys.executable, '-c', 'import time;time.sleep(60)'])
from garage_audio import audio_child
audio_child.main()
'''
# A worker process that owns one such child, prints its pid and waits to be killed.
OWNER = '''import os, sys, threading, time
from garage_audio.audio_container import Worker
worker = Worker(sys.argv[1], sys.argv[1] + '/evidence')
env = dict(os.environ, GARAGE_AUDIO_PARENT_PID=str(os.getpid()))
def handler():
    child = worker.spawn_popen([sys.executable, '-c', sys.argv[2], 'capture'], env=env)
    print(child.pid, flush=True)
thread = threading.Thread(target=handler)
thread.start()
thread.join()
time.sleep(60)
'''
AFTER = .5  # seconds to watch the children once the request thread is gone


@unittest.skipUnless(sys.platform.startswith('linux'), 'PR_SET_PDEATHSIG is Linux only')
class Base(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.worker = Worker(self.root, self.root/'evidence')
        self.addCleanup(self.finish)
        self.children, self.handlers = [], []
        patcher = patch.object(audio_container.subprocess, 'Popen', self.popen)
        patcher.start()
        self.addCleanup(patcher.stop)

    def finish(self):
        self.worker.closed.set()
        self.worker.halt('test_exit')
        spawner = getattr(self.worker, 'spawner', None)
        if spawner is not None:
            spawner.close()

    def popen(self, argv, **kwargs):
        self.assertEqual(argv[1:3], ['-m', 'garage_audio.audio_child'])
        kwargs['env'] = dict(kwargs['env'], PYTHONPATH=str(ROOT))
        child = REAL_POPEN([sys.executable, '-c', CHILD, *argv[3:]], **kwargs)
        self.children.append((argv[3], child, threading.current_thread()))
        return child

    def listen(self, role):
        """The worker's own serve() loop, with this process as the admitted peer."""
        handle = self.worker.handle_client

        def recorded(*args):
            self.handlers.append(threading.current_thread())
            handle(*args)
        self.worker.handle_client = recorded
        path = self.root/role/'worker.sock'
        server = threading.Thread(target=self.worker.serve, args=(path, role, os.getuid(), os.getgid()), daemon=True)
        server.start()
        self.addCleanup(server.join, 5)
        self.addCleanup(self.worker.closed.set)
        end = time.monotonic() + 5
        while not path.exists() or path.stat().st_mode & 0o777 != 0o660:
            self.assertLess(time.monotonic(), end, 'worker socket missing')
            time.sleep(.01)
        time.sleep(.05)  # listen() follows the chmod
        return path

    def request_threads_ended(self):
        for thread in self.handlers:
            thread.join(5)
            self.assertFalse(thread.is_alive())

    def assert_alive(self, roles):
        time.sleep(AFTER)
        self.assertEqual([(role, child.poll()) for role, child, _ in self.children],
                         [(role, None) for role in roles], (self.worker.state, self.worker.reason))

    def assert_killed(self):
        self.assertEqual([child.wait(5) for _, child, _ in self.children], [-signal.SIGKILL] * len(self.children))


class RequestThreadTests(Base):
    def play(self):
        path = self.listen('events')
        base = {'epoch': 'e', 'active': True, 'logged_in': True, 'volume': 50}
        request(path, dict(base, sequence=1, kind='baseline', state='paused'))
        ticket = request(path, dict(base, sequence=2, kind='prepare', state='playing'))['pending_ticket']
        reply = request(path, dict(base, sequence=3, kind='delta', state='playing', ticket=ticket))
        self.assertEqual(reply['state'], 'playing')
        self.request_threads_ended()

    def test_playback_survives_the_end_of_the_play_request(self):
        self.play()
        self.assert_alive(['capture', 'dsp'])
        self.assertEqual((self.worker.state, self.worker.reason), ('playing', 'fresh_trusted_receiver_delta'))
        self.worker.halt('public_silence_only')
        self.assert_killed()
        self.assertEqual(self.worker.owned_pids(), [])

    def test_measurement_survives_the_end_of_the_start_request(self):
        path = self.listen('public')
        program = [{'kind': 'tone', 'start_s': 0, 'f1': 1000, 'f2': None, 'seconds': 5,
                    'level_dbfs': -20, 'channels': [0, 1]}]
        request(path, {'operation': 'audio.measure.start',
                       'arguments': {'program': program, 'bypass_correction': False}})
        self.request_threads_ended()
        self.assert_alive(['dsp'])
        self.assertEqual(self.worker.state, 'measuring')
        self.worker.halt('public_silence_only')
        self.assert_killed()

    def test_the_scalar_meter_survives_too(self):
        """capture, meter and dsp, started by a thread that ends at once."""
        worker, null = self.worker, os.open(os.devnull, os.O_WRONLY)
        self.addCleanup(os.close, null)
        worker.last_observation = time.monotonic()
        worker.qualification = types.SimpleNamespace(admit_segment=lambda: {'started': time.monotonic()})
        worker.scalar = types.SimpleNamespace(root=self.root, healthy=lambda: True)
        thread = threading.Thread(target=worker.start_owned, args=(null,))
        thread.start()
        thread.join(10)
        self.assert_alive(['capture', 'scalar-input', 'dsp'])
        worker.halt('public_silence_only')
        self.assert_killed()

    def test_the_end_of_the_worker_kills_a_child_no_halt_reached(self):
        """run() ends the spawner, so even a child missing from ``children`` cannot stay behind."""
        self.play()
        self.assert_alive(['capture', 'dsp'])
        self.worker.children = []
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        self.worker.serve = lambda *_: None
        self.worker.run()
        self.assert_killed()
        self.assertFalse(self.worker.spawner.thread.is_alive())
        with self.assertRaisesRegex(RuntimeError, '^audio spawner unavailable$'):
            self.worker.spawn_popen(['never'])

    def test_a_killed_worker_process_takes_its_child_with_it(self):
        owner = REAL_POPEN([sys.executable, '-c', OWNER, str(self.root/'owner'), CHILD], stdout=subprocess.PIPE,
                           env=dict(os.environ, PYTHONPATH=str(ROOT)))
        self.addCleanup(owner.stdout.close)
        self.addCleanup(owner.wait, 5)
        self.addCleanup(owner.kill)
        descriptor = os.pidfd_open(int(owner.stdout.readline()))
        self.addCleanup(os.close, descriptor)
        self.assertEqual(select.select([descriptor], [], [], AFTER)[0], [])  # alive without its request thread
        owner.kill()
        self.assertEqual(select.select([descriptor], [], [], 5)[0], [descriptor])


class SpawnerTests(Base):
    def test_children_are_created_by_the_one_spawner_thread_for_concurrent_callers(self):
        seen, results = [], {}

        def popen(argv, **kwargs):
            seen.append(threading.current_thread())
            return argv, kwargs
        with patch.object(audio_container.subprocess, 'Popen', popen):
            callers = [threading.Thread(target=lambda n=n: results.update({n: self.worker.spawn_popen([n], env=n)}))
                       for n in range(20)]
            for caller in callers:
                caller.start()
            for caller in callers:
                caller.join(5)
        self.assertEqual(results, {n: ([n], {'env': n}) for n in range(20)})
        self.assertEqual(set(seen), {self.worker.spawner.thread})

    def test_popen_errors_reach_the_caller_and_the_thread_survives(self):
        for error in (FileNotFoundError('absent'), SystemExit(3)):
            with patch.object(audio_container.subprocess, 'Popen', side_effect=error), \
                    self.assertRaises(type(error)) as caught:
                self.worker.spawn_popen(['x'])
            self.assertIs(caught.exception, error)
        with patch.object(audio_container.subprocess, 'Popen', return_value='child'):
            self.assertEqual(self.worker.spawn_popen(['x']), 'child')

    def test_without_the_thread_nothing_is_spawned(self):
        self.worker.spawner.jobs.put(None)  # the thread ends without close()
        self.worker.spawner.thread.join(5)
        with patch.object(audio_container.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(RuntimeError, '^audio spawner unavailable$'):
                self.worker.spawn_popen(['x'])
            with self.assertRaisesRegex(RuntimeError, '^audio spawner unavailable$'):
                self.worker.start_owned(None)
            with self.assertRaisesRegex(RuntimeError, '^audio spawner unavailable$'):
                self.worker.measurements.execute('audio.measure.start', {'bypass_correction': False, 'program': [
                    {'kind': 'tone', 'start_s': 0, 'f1': 1000, 'f2': None, 'seconds': .1,
                     'level_dbfs': -20, 'channels': [0]}]})
        popen.assert_not_called()

    def test_a_caller_is_released_if_the_thread_dies_with_its_job(self):
        self.worker.spawner.jobs.put(None)
        self.worker.spawner.thread.join(5)
        with patch.object(self.worker.spawner.thread, 'is_alive', side_effect=[True, False]), \
                self.assertRaisesRegex(RuntimeError, '^audio spawner unavailable$'):
            self.worker.spawn_popen(['x'])


if __name__ == '__main__':
    unittest.main()
