"""Synthetic: guardian containment and the stale device policy guard. No device, no sound."""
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
        worker.device_policy_path = path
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
        worker = self.worker()
        codes = self.faulting(worker)
        with patch.object(worker, 'halt', side_effect=OSError('unexpected')), \
                patch.object(worker, '_guard_once', side_effect=RuntimeError('unexpected')):
            self.assertTrue(until(lambda: codes))
            worker.guardian.join(5)
        self.assertEqual(codes, [70])

    def test_terminal_standby_loop_is_contained_too(self):
        worker = self.worker()
        codes = self.faulting(worker)
        with patch.object(worker, '_guard_once', return_value=True), \
                patch.object(worker, 'network_valid', side_effect=RuntimeError('unexpected')):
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
        with patch.dict(sys.modules, camilladsp=client), self.assertRaisesRegex(RuntimeError, 'device_policy_changed'):
            worker.open_muted_device(Lease(), worker.stop_generation)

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


if __name__ == '__main__':
    unittest.main()
