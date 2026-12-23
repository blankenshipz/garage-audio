"""Optional recovery notification hook: the Notifier, Supervisor.publish and the lifecycle wiring.

Standard library only: no Docker, root, network or real hardware. Hooks are small shell scripts
in a temporary directory."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from garage_audio import audio_recovery as recovery
from garage_audio import host_config

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('lifecycle', ROOT/'scripts/audio-lifecycle.py')
lifecycle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lifecycle)

PREFIX = 'garage-audio notify hook: '


def until(condition, seconds=10):
    deadline = time.monotonic()+seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError('condition not reached in time')
        time.sleep(.01)


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.stderr = io.StringIO()
        redirect = contextlib.redirect_stderr(self.stderr)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.log = self.root/'log'

    def hook(self, body='', name='hook', mode=0o700):
        """A hook that appends its arguments to the log, then runs body."""
        path = self.root/name
        path.write_text(f'#!/bin/sh\necho "$#:$*" >> "{self.log}"\n{body}\n')
        path.chmod(mode)
        return path

    def notifier(self, path, digest=None, **options):
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if digest is None else digest
        notifier = recovery.Notifier(path, digest, **{'owner_uid': os.getuid(), 'check_ancestors': False, **options})
        self.addCleanup(notifier.wait, 10)
        return notifier

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def lines(self):
        return self.stderr.getvalue().splitlines()

    def supervisor(self, notify, stop=None):
        stop = stop or SimpleNamespace(is_set=lambda: False, wait=lambda _: False)
        return recovery.Supervisor(self.root, stop, lambda: 0, notify=notify)

    def assertRefused(self, notifier, reason):
        notifier('ready', 'none')
        self.assertTrue(notifier.wait(10))
        self.assertEqual((self.calls(), notifier.failures, self.lines()), ([], 1, [PREFIX+reason]))


class Publish(Fixture):
    def state(self):
        return json.loads((self.root/'recovery-state.json').read_text())['state']

    def test_one_call_per_state_change_after_the_status_write(self):
        seen = []
        supervisor = self.supervisor(lambda state, kind: seen.append((state, kind, self.state())))
        for state in ('starting', 'ready', 'ready', 'stopped', 'stopped', 'starting'):
            supervisor.publish(state)
        self.assertEqual(seen, [(s, 'none', s) for s in ('starting', 'ready', 'stopped', 'starting')])

    def test_a_failed_status_write_notifies_nothing(self):
        seen = []
        supervisor = self.supervisor(lambda *args: seen.append(args))
        with patch.object(recovery, 'atomic', side_effect=OSError), self.assertRaises(OSError):
            supervisor.publish('ready')
        self.assertEqual(seen, [])

    def test_kind_comes_from_the_recorded_guard_failure(self):
        for guard, expected in ((None, 'none'), ('driver_timeout', 'driver_timeout'),
                                ({'kind': 'dhcp_lease_lost', 'staleness': 1}, 'dhcp_lease_lost'),
                                ({}, 'none'), ({'kind': 7}, 'none'), ('192.168.1.10', 'none'), ('Upper', 'none'),
                                ('a'*41, 'none'), ('', 'none'), ('ok\n', 'none')):
            with self.subTest(guard=guard):
                seen = []
                failure = {} if guard is None else {'guard_failure': guard}
                self.supervisor(lambda *args: seen.append(args)).publish('backoff', delay=5, last_failure=failure)
                self.assertEqual(seen, [('backoff', expected)])

    def test_run_reports_the_receipt_kind_and_a_raising_notifier_changes_nothing(self):
        receipt = self.root/'generation-1'
        receipt.mkdir()
        (receipt/'guard-failure.json').write_text(json.dumps({'kind': 'guard_heartbeat_stall', 'staleness': 13.0}))
        seen = []

        def notify(state, kind):
            seen.append((state, kind))
            raise RuntimeError('secret detail')
        self.assertEqual(self.supervisor(notify).run(lambda: 'recoverable'), 'exhausted')
        self.assertEqual(seen, [('starting', 'none'), ('backoff', 'guard_heartbeat_stall')]*3
                         + [('starting', 'none'), ('exhausted', 'guard_heartbeat_stall')])
        self.assertEqual(self.lines(), [PREFIX+'could not be started']*len(seen))
        self.assertEqual(self.state(), 'exhausted')

    def test_without_a_notifier_nothing_is_called(self):
        supervisor = recovery.Supervisor(self.root, threading.Event())
        self.assertIsNone(supervisor.notify)
        supervisor.publish('ready')
        self.assertEqual(self.state(), 'ready')


class Run(Fixture):
    def test_real_hook_gets_exactly_two_arguments(self):
        notifier = self.notifier(self.hook())
        supervisor = self.supervisor(notifier)
        supervisor.publish('backoff', last_failure={'guard_failure': {'kind': 'driver_timeout'}})
        self.assertTrue(notifier.wait(10))
        supervisor.publish('backoff')
        self.assertTrue(notifier.wait(10))
        self.assertEqual((self.calls(), notifier.failures, self.lines()), (['2:backoff driver_timeout'], 0, []))

    def test_process_boundary(self):
        path = self.hook()
        notifier = self.notifier(path)
        seen = []
        real = subprocess.Popen

        def popen(argv, **options):
            seen.append((argv, options))
            return real(argv, **options)
        with patch.object(recovery.subprocess, 'Popen', side_effect=popen):
            notifier('waiting_for_dhcp', 'dhcp_lease_lost')
            self.assertTrue(notifier.wait(10))
        null = subprocess.DEVNULL
        self.assertEqual(seen, [([str(path), 'waiting_for_dhcp', 'dhcp_lease_lost'],
                                 {'env': {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'}, 'stdin': null, 'stdout': null,
                                  'stderr': null, 'start_new_session': True})])

    @unittest.skipUnless(Path('/proc/self/fd').is_dir(), 'needs /proc')
    def test_the_running_hook_has_only_dev_null_and_its_own_session(self):
        out = self.root/'fds'
        notifier = self.notifier(self.hook('found=$(readlink /proc/$$/fd/0 /proc/$$/fd/1 /proc/$$/fd/2; '
                                           'cut -d" " -f1,6 /proc/$$/stat)\n'
                                           f'echo "$found" > "{out}"'))
        notifier('ready', 'none')
        self.assertTrue(notifier.wait(10))
        *descriptors, process = out.read_text().splitlines()
        self.assertEqual(descriptors, ['/dev/null']*3)
        pid, session = process.split()
        self.assertEqual(pid, session)

    def test_arguments_outside_the_vocabulary(self):
        notifier = self.notifier(self.hook())
        for state in ('unknown', '192.168.1.10', '', None, ['ready']):
            notifier(state, 'none')
        self.assertEqual((notifier.failures, self.lines()), (5, [PREFIX+'unknown state refused']*5))
        for kind in ('192.168.1.10', 'two words', '-x', 'a'*41, None):
            notifier('ready', kind)
            self.assertTrue(notifier.wait(10))
        self.assertEqual((self.calls(), notifier.failures), (['2:ready none']*5, 5))

    def test_failing_hook_changes_nothing(self):
        notifier = self.notifier(self.hook('exit 1'))
        supervisor = self.supervisor(notifier)
        for count, state in enumerate(('starting', 'ready', 'stopped'), 1):
            supervisor.publish(state)
            self.assertTrue(notifier.wait(10))
            self.assertEqual((len(self.calls()), notifier.failures), (count, count))
        self.assertEqual(self.lines(), [PREFIX+'exited with a failure status']*3)

    def test_unrunnable_hook_and_thread_failure_are_counted(self):
        notifier = self.notifier(self.hook(mode=0o600))  # no execute permission
        self.assertRefused(notifier, 'could not be run')
        with patch.object(recovery.threading, 'Thread', side_effect=RuntimeError('no thread')):
            notifier('ready', 'none')
        self.assertEqual((notifier.failures, notifier.running), (2, 0))

    def test_sleeping_hook_is_killed_with_its_children_and_publish_does_not_wait(self):
        pids = self.root/'pids'
        notifier = self.notifier(self.hook(f'sleep 60 &\necho $$ $! > "{pids}"\nwait'), timeout=.5)
        started = time.monotonic()
        self.supervisor(notifier).publish('ready')
        self.assertLess(time.monotonic()-started, .4)
        self.assertEqual(notifier.running, 1)
        self.assertTrue(notifier.wait(10))
        self.assertLess(time.monotonic()-started, 10)
        self.assertEqual((notifier.failures, self.lines()), (1, [PREFIX+'killed after its timeout']))

        def gone(pid):
            try:
                # A killed orphan can stay a zombie for a moment, or for good without an init.
                return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z'
            except OSError:
                return True
        for pid in pids.read_text().split():
            until(lambda: gone(pid))

    def test_timeout_kills_the_process_group(self):
        process = SimpleNamespace(pid=4242, waits=[])

        def wait(timeout=None):
            process.waits.append(timeout)
            if timeout is not None:
                raise subprocess.TimeoutExpired('hook', timeout)
            return -9
        process.wait = wait
        with patch.object(recovery.subprocess, 'Popen', return_value=process), \
                patch.object(recovery.os, 'killpg') as kill:
            notifier = self.notifier(self.hook())
            notifier('ready', 'none')
            self.assertTrue(notifier.wait(10))
        kill.assert_called_once_with(4242, signal.SIGKILL)
        self.assertEqual((notifier.timeout, process.waits), (10, [10, None]))

    def test_at_most_two_hooks_run_and_a_third_is_dropped(self):
        gate = self.root/'gate'
        notifier = self.notifier(self.hook(f'while [ ! -e "{gate}" ]; do sleep .02; done'))
        self.assertEqual(notifier.max_concurrent, 2)
        self.addCleanup(gate.touch)
        notifier('starting', 'none')
        notifier('ready', 'none')
        until(lambda: len(self.calls()) == 2)
        notifier('stopped', 'none')
        self.assertEqual((notifier.running, notifier.failures), (2, 1))
        self.assertEqual(self.lines(), [PREFIX+'dropped, too many hooks still running'])
        gate.touch()
        self.assertTrue(notifier.wait(10))
        self.assertEqual(sorted(self.calls()), ['2:ready none', '2:starting none'])
        notifier('terminal', 'none')
        self.assertTrue(notifier.wait(10))
        self.assertEqual((len(self.calls()), notifier.failures), (3, 1))


class Verification(Fixture):
    def test_wrong_hash(self):
        self.assertRefused(self.notifier(self.hook(), 'a'*64), 'refused, sha256 differs')

    def test_checked_before_each_run(self):
        path = self.hook()
        notifier = self.notifier(path)
        notifier('ready', 'none')
        self.assertTrue(notifier.wait(10))
        path.write_text(path.read_text()+'# changed\n')
        notifier('stopped', 'none')
        self.assertTrue(notifier.wait(10))
        self.assertEqual((self.calls(), notifier.failures), (['2:ready none'], 1))

    def test_symlink(self):
        link = self.root/'link'
        link.symlink_to(self.hook())
        self.assertRefused(self.notifier(link), 'refused, not a regular file')

    def test_not_a_regular_file(self):
        fifo = self.root/'fifo'
        os.mkfifo(fifo, 0o700)
        for path in (fifo, self.root):
            with self.subTest(path=path.name), self.assertRaisesRegex(recovery.NotifyRefused, 'not a regular file'):
                self.notifier(path, 'a'*64).verify()
        self.assertRefused(self.notifier(fifo, 'a'*64), 'refused, not a regular file')

    def test_writable_by_group_or_others(self):
        for mode in (0o720, 0o702):
            with self.subTest(mode=oct(mode)), self.assertRaisesRegex(recovery.NotifyRefused, 'file is not private'):
                self.notifier(self.hook(mode=mode)).verify()
        self.assertRefused(self.notifier(self.hook(mode=0o770)), 'refused, the file is not private to its owner')

    def test_wrong_owner(self):
        self.assertRefused(self.notifier(self.hook(), owner_uid=os.getuid()+1),
                           'refused, the file is not private to its owner')

    def test_missing_and_relative_path(self):
        self.assertRefused(self.notifier(self.root/'missing', 'a'*64), 'could not be run')
        for path in (Path('hook'), self.root/'..'/self.root.name/'hook'):
            with self.subTest(path=path.is_absolute()), self.assertRaisesRegex(recovery.NotifyRefused, 'absolute path'):
                self.notifier(path, 'a'*64).verify()

    def test_defaults_require_root_ownership_up_to_the_root_directory(self):
        path = self.hook()
        notifier = recovery.Notifier(path, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual((notifier.owner_uid, notifier.check_ancestors, notifier.timeout, notifier.max_concurrent),
                         (0, True, 10, 2))
        real_lstat, real_fstat, changes = os.lstat, os.fstat, {}
        asked = []

        def as_root(info, **change):
            return SimpleNamespace(**{'st_mode': info.st_mode & ~0o022, 'st_uid': 0, **change})

        def lstat(item, *args, **kwargs):
            asked.append(Path(item))
            return as_root(real_lstat(item), **changes.get(Path(item), {}))
        with patch.object(recovery.os, 'lstat', side_effect=lstat), \
                patch.object(recovery.os, 'fstat', side_effect=lambda fd: as_root(real_fstat(fd))):
            notifier.verify()
            self.assertEqual(set(asked), {path, *path.parents})
            self.assertIn(Path('/'), asked)
            for parent in path.parents:
                for change in ({'st_uid': 1000}, {'st_mode': stat.S_IFDIR | 0o775}, {'st_mode': stat.S_IFDIR | 0o1777},
                               {'st_mode': stat.S_IFLNK | 0o777}):
                    changes.clear()
                    changes[parent] = change
                    with self.subTest(depth=len(parent.parts), change=change), \
                            self.assertRaisesRegex(recovery.NotifyRefused, 'parent directory'):
                        notifier.verify()


class Wiring(Fixture):
    def test_no_hook_when_disabled_or_absent(self):
        for config in ({}, {'notify_hook': 'disabled'}):
            with self.subTest(config=config):
                self.assertIsNone(host_config.notify_hook(config))
                with patch.object(lifecycle.host_config, 'read_boot_config', return_value=config):
                    self.assertIsNone(lifecycle.notifier())
        self.assertEqual(self.lines(), [])

    def test_configured_hook_uses_the_strict_defaults(self):
        config = {'notify_hook': {'path': '/usr/local/libexec/garage-audio-notify', 'sha256': 'a'*64}}
        with patch.object(lifecycle.host_config, 'read_boot_config', return_value=config):
            notifier = lifecycle.notifier()
        self.assertEqual((str(notifier.path), notifier.sha256, notifier.owner_uid, notifier.check_ancestors),
                         (config['notify_hook']['path'], 'a'*64, 0, True))

    def test_unusable_configuration_only_disables_notifications(self):
        line = PREFIX+'configuration unusable, notifications are off'
        for fake in ({'return_value': {'notify_hook': {'path': 'relative', 'sha256': 'a'*64}}},
                     {'return_value': []}, {'side_effect': PermissionError('private detail')}):
            with patch.object(lifecycle.host_config, 'read_boot_config', **fake):
                self.assertIsNone(lifecycle.notifier())
        self.assertEqual(self.lines(), [line]*3)

    def main(self, result, last=None):
        """main() with its host edges faked: (exit status, events in order)."""
        events = []
        notify = SimpleNamespace(wait=lambda: events.append('wait'))

        class Supervisor:
            ready = failed = None

            def __init__(self, root, stop, notify=None):
                events.append(notify)
                self.last = last

            def run(self, generation):
                if isinstance(result, Exception):
                    raise result
                return result
        fakes = {'Supervisor': Supervisor, 'notifier': lambda: notify, 'owner_lock': lambda: 'lock',
                 'pathlib': SimpleNamespace(Path=lambda _: self.root),
                 'signal': SimpleNamespace(signal=lambda *_: None, SIGTERM=15, SIGINT=2),
                 'os': SimpleNamespace(geteuid=lambda: 0, close=events.append)}
        with patch.multiple(lifecycle, **fakes):
            try:
                lifecycle.main()
                code = None
            except SystemExit as error:
                code = error.code
            except RuntimeError:
                code = 'raised'
        self.assertIs(events.pop(0), notify)
        return code, events

    def test_only_a_final_failure_waits_for_the_hook_after_releasing_the_lock(self):
        self.assertEqual(self.main('stopped'), (None, ['lock']))
        self.assertEqual(self.main('exhausted', 'preadmission'), (75, ['lock']))
        self.assertEqual(self.main('exhausted', 'recoverable'), (1, ['lock', 'wait']))
        self.assertEqual(self.main('terminal', 'terminal'), (1, ['lock', 'wait']))
        self.assertEqual(self.main(RuntimeError('cleanup')), ('raised', ['lock', 'wait']))

    def test_example_hook_is_valid_shell(self):
        example = ROOT/'config/system/garage-audio-notify.example'
        self.assertTrue(example.read_text().startswith('#!/bin/sh\n'))
        self.assertEqual(subprocess.run(['sh', '-n', str(example)], capture_output=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()
