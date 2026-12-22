"""Guard-heartbeat tolerance, stall classification, batched inspect and read-only status.

Fakes only: no Docker, hardware, network, sudo or real processes; virtual time."""
import contextlib
import io
import json
import os
import signal
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from garage_audio import audio_network as network
from garage_audio import audio_recovery as recovery

REVOKED = 'network generation permanently revoked'


class Done(BaseException):
    """Ends the guard loop after the pass under test."""


class FakeGuard:
    """Stand-in for the guard subprocess. `dies` is 'term', 'kill' or 'never'."""

    def __init__(self, returncode=None, dies='term', on_terminate=None):
        self.returncode = returncode
        self.dies = dies
        self.signals = []
        self.on_terminate = on_terminate

    def poll(self):
        return self.returncode

    def terminate(self):
        self.signals.append('term')
        if self.on_terminate:
            self.on_terminate()
        if self.dies == 'term':
            self.returncode = -signal.SIGTERM
        elif self.dies == 'self-exit':
            self.returncode = 1

    def kill(self):
        self.signals.append('kill')
        if self.dies == 'kill':
            self.returncode = -signal.SIGKILL

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired('guard', timeout)
        return self.returncode


class Clock:
    """Virtual monotonic clock: yields the scripted values, then repeats the last."""

    def __init__(self, *values):
        self.values = list(values)

    def __call__(self):
        return self.values.pop(0) if len(self.values) > 1 else self.values[0]


def make_root(testcase):
    temp = tempfile.TemporaryDirectory()
    testcase.addCleanup(temp.cleanup)
    root = Path(temp.name)
    (root/'authority').mkdir()
    return root


def watcher(testcase, guard, tolerance=12.0, heartbeat=0.0):
    """Carrier shell (no constructor: no lock, docker or root needed) with a recording revoke."""
    root = make_root(testcase)
    (root/'registry.json').write_text(json.dumps({'generation': 'g', 'carrier': 'c', 'dependents': [],
                                                  'receipt': str(root)}))
    if heartbeat is not None:
        (root/'guard-heartbeat.json').write_text(json.dumps({'time': heartbeat}))
    carrier = object.__new__(network.Carrier)
    carrier.closed = False
    carrier.receipt = root
    carrier.registry = root/'registry.json'
    carrier.guard = guard
    carrier.heartbeat_tolerance = tolerance
    carrier.stall_pending = threading.Event()
    carrier.guard_verdict = threading.Event()
    carrier.watcher_failed = threading.Event()
    carrier.dependents = ['registered-dependent']  # past pre-admission: only the guard class decides
    carrier.worker_ack = None
    calls = []

    def revoke(record, reason):
        failure = root/'guard-failure.json'
        calls.append({'reason': reason, 'failure_at_revoke': json.loads(failure.read_text()) if failure.exists() else None})
        (root/'authority/revoked.json').write_text(json.dumps({'reason': reason}))
        return {'reason': reason}
    return carrier, root, calls, revoke


def run_watcher(carrier, revoke, clock, sleeps=1000, on_sleep=None):
    """Run watch_guard on virtual time; sleep() closes the carrier after `sleeps` polls."""
    count = [0]

    def sleep(_):
        count[0] += 1
        if on_sleep:
            on_sleep(count[0])
        if count[0] >= sleeps:
            carrier.closed = True
    with patch.object(network, 'revoke', side_effect=revoke), \
            patch.object(network.time, 'monotonic', side_effect=clock), \
            patch.object(network.time, 'sleep', side_effect=sleep):
        carrier.watch_guard()


def failure(root):
    return json.loads((root/'guard-failure.json').read_text())


class HeartbeatToleranceSetting(unittest.TestCase):
    def test_default_and_valid_values(self):
        self.assertEqual(network.heartbeat_tolerance({}), 12.0)
        for raw, expected in [('10', 10.0), ('300', 300.0), (' 15.5 ', 15.5), ('12', 12.0)]:
            self.assertEqual(network.heartbeat_tolerance({network.HEARTBEAT_TOLERANCE_ENV: raw}), expected)

    def test_minimum_is_not_below_a_worst_case_successful_guard_pass(self):
        # One successful pass can take the batched inspect timeout plus the namespace probe.
        worst_pass = network.GUARD_INSPECT_TIMEOUT + network.GUARD_NS_TIMEOUT
        self.assertGreater(network.HEARTBEAT_TOLERANCE_MIN, worst_pass)
        self.assertGreaterEqual(network.HEARTBEAT_TOLERANCE_DEFAULT, network.HEARTBEAT_TOLERANCE_MIN)

    def test_invalid_values_fail_closed_without_echoing_the_value(self):
        for raw in ['', ' ', 'abc', '2', '9.9', '300.1', 'nan', 'inf', '-inf', '-5', '0', '1e999', '12s']:
            with self.subTest(raw=raw), self.assertRaises(ValueError) as caught:
                network.heartbeat_tolerance({network.HEARTBEAT_TOLERANCE_ENV: raw})
            if raw in ('abc', '12s'):
                self.assertNotIn(raw, str(caught.exception))

    def test_invalid_value_stops_carrier_before_lock_or_receipt(self):
        with patch.dict(os.environ, {network.HEARTBEAT_TOLERANCE_ENV: 'abc'}), \
                patch.object(network.os, 'geteuid', return_value=0), \
                patch.object(network.os, 'open', side_effect=AssertionError('lock must not be taken')):
            with self.assertRaises(ValueError):
                network.Carrier('/nonexistent/receipt')

    def test_invalid_value_is_terminal_never_recoverable(self):
        # ValueError anywhere in the cause chain is never retried.
        outer = RuntimeError(REVOKED)
        outer.__cause__ = ValueError('tolerance')
        self.assertFalse(recovery.recoverable(outer, Path('/nonexistent')))
        self.assertFalse(recovery.preadmission(ValueError('x'), SimpleNamespace(dependents=[], worker_ack=None)))


class WatcherTolerance(unittest.TestCase):
    def test_a_alive_but_stale_within_tolerance_does_not_revoke(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        # begun, then staleness 3s, 11.9s: always inside the 12s tolerance.
        run_watcher(carrier, revoke, Clock(0, 3, 11.9, 11.9), sleeps=3)
        self.assertEqual(calls, [])
        self.assertEqual(guard.signals, [])
        self.assertFalse((root/'guard-failure.json').exists())

    def test_tolerance_is_configurable(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard, tolerance=10.0)
        run_watcher(carrier, revoke, Clock(0, 10.5))
        self.assertEqual([c['reason'] for c in calls], [network.STALL_KIND])
        self.assertEqual(failure(root)['tolerance'], 10.0)

    def test_missing_heartbeat_counts_from_watcher_start(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard, heartbeat=None)
        run_watcher(carrier, revoke, Clock(100, 105, 111.9), sleeps=3)
        self.assertEqual(calls, [])
        carrier2, root2, calls2, revoke2 = watcher(self, FakeGuard(), heartbeat=None)
        run_watcher(carrier2, revoke2, Clock(100, 113))
        self.assertEqual([c['reason'] for c in calls2], [network.STALL_KIND])

    def test_torn_heartbeat_read_never_refreshes_staleness(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        (root/'guard-heartbeat.json').write_text('{"tim')
        run_watcher(carrier, revoke, Clock(0, 13))
        self.assertEqual([c['reason'] for c in calls], [network.STALL_KIND])

    def test_b_stale_beyond_tolerance_with_live_guard_is_a_recoverable_stall(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        run_watcher(carrier, revoke, Clock(0, 13.25))
        self.assertEqual([c['reason'] for c in calls], ['guard_heartbeat_stall'])
        self.assertEqual(guard.signals, ['term'])
        recorded = failure(root)
        self.assertEqual((recorded['kind'], recorded['staleness'], recorded['tolerance']),
                         ('guard_heartbeat_stall', 13.25, 12.0))
        # The classification existed BEFORE revoke stopped anything (verify_closed 'time' semantics).
        self.assertEqual(calls[0]['failure_at_revoke']['kind'], 'guard_heartbeat_stall')
        self.assertTrue(recovery.recoverable(RuntimeError(REVOKED), root))
        self.assertEqual(recovery.guard_classification(root)['staleness'], 13.25)

    def test_b_stall_retries_use_the_existing_bounded_backoff_then_exhaust(self):
        delays, receipts = [], []

        def generation():
            carrier, root, calls, revoke = watcher(self, FakeGuard())
            receipts.append(root)
            run_watcher(carrier, revoke, Clock(0, 20))
            return 'recoverable' if recovery.recoverable(RuntimeError(REVOKED), root) else 'terminal'
        stop = SimpleNamespace(is_set=lambda: False, wait=lambda delay: delays.append(delay) or False)
        state = make_root(self)
        result = recovery.Supervisor(state, stop, lambda: 0).run(generation)
        self.assertEqual((result, len(receipts), delays), ('exhausted', 4, [5, 30, 120]))
        self.assertEqual(json.loads((state/'recovery-state.json').read_text())['state'], 'exhausted')

    def test_stubborn_guard_is_killed_after_bounded_terminate(self):
        guard = FakeGuard(dies='kill')
        carrier, root, calls, revoke = watcher(self, guard)
        with patch.object(network, 'GUARD_TERMINATE_WAIT', 0), patch.object(network, 'GUARD_KILL_WAIT', 0):
            run_watcher(carrier, revoke, Clock(0, 13))
        self.assertEqual(guard.signals, ['term', 'kill'])
        self.assertEqual([c['reason'] for c in calls], [network.STALL_KIND])

    def test_guard_that_cannot_be_stopped_is_terminal_not_a_stall(self):
        guard = FakeGuard(dies='never')
        carrier, root, calls, revoke = watcher(self, guard)
        with patch.object(network, 'GUARD_TERMINATE_WAIT', 0), patch.object(network, 'GUARD_KILL_WAIT', 0):
            run_watcher(carrier, revoke, Clock(0, 13))
        self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
        self.assertFalse((root/'guard-failure.json').exists())
        self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))


class WatcherTerminal(unittest.TestCase):
    def test_c_exited_guard_revokes_immediately_and_terminally(self):
        for code in (0, 1, -signal.SIGKILL):
            with self.subTest(code=code):
                guard = FakeGuard(returncode=code)
                carrier, root, calls, revoke = watcher(self, guard, heartbeat=None)
                run_watcher(carrier, revoke, Clock(0))  # no staleness needed
                self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
                self.assertEqual(guard.signals, [])
                self.assertFalse((root/'guard-failure.json').exists())
                self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))

    def test_d_existing_terminal_classification_is_never_masked_by_a_stall(self):
        for kind in ('terminal', 'owned_workload_crash'):
            with self.subTest(kind=kind):
                guard = FakeGuard()
                carrier, root, calls, revoke = watcher(self, guard)
                (root/'guard-failure.json').write_text(json.dumps({'kind': kind, 'time': 1}))
                run_watcher(carrier, revoke, Clock(0, 50))
                self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
                self.assertEqual(failure(root), {'kind': kind, 'time': 1})
                self.assertEqual(guard.signals, [])

    def test_d_existing_revocation_or_deliberate_stop_is_never_a_stall(self):
        for name in ('authority/revoked.json', 'guard-revoked.json'):
            with self.subTest(name=name):
                carrier, root, calls, revoke = watcher(self, FakeGuard())
                (root/name).write_text('{}')
                run_watcher(carrier, revoke, Clock(0, 50))
                self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
                self.assertFalse((root/'guard-failure.json').exists())
                self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))

    def test_d_terminal_written_while_guard_is_stopping_wins(self):
        carrier, root, calls, revoke = watcher(self, None)
        carrier.guard = FakeGuard(on_terminate=lambda: (root/'guard-failure.json').write_text(
            json.dumps({'kind': 'terminal', 'time': 2})))
        run_watcher(carrier, revoke, Clock(0, 50))
        self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
        self.assertEqual(failure(root)['kind'], 'terminal')
        self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))

    def test_d_guard_exiting_by_itself_while_being_stopped_is_terminal(self):
        guard = FakeGuard(dies='self-exit')  # exit status 1: not our signal
        carrier, root, calls, revoke = watcher(self, guard)
        run_watcher(carrier, revoke, Clock(0, 50))
        self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
        self.assertFalse((root/'guard-failure.json').exists())

    def test_d_deliberate_stop_owns_revocation(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        carrier.closed = True
        self.assertIsNone(carrier.revoke_stalled_guard(99))
        self.assertEqual((calls, guard.signals), ([], []))
        carrier.closed = False
        guard.on_terminate = lambda: setattr(carrier, 'closed', True)
        with patch.object(network, 'revoke', side_effect=revoke):
            self.assertIsNone(carrier.revoke_stalled_guard(99))
        self.assertEqual(calls, [])
        self.assertFalse((root/'guard-failure.json').exists())

    def test_d_classification_precedence_in_writer(self):
        root = make_root(self)
        with patch.object(network.time, 'monotonic', return_value=5):
            self.assertTrue(network.write_guard_failure(root, 'owned_workload_crash'))
            # the guard's own terminal replaces its earlier eligible crash (existing behaviour)
            self.assertTrue(network.write_guard_failure(root, 'terminal'))
            self.assertEqual(failure(root)['kind'], 'terminal')
            # a stall never replaces anything
            self.assertFalse(network.write_guard_failure(root, network.STALL_KIND, staleness=20, tolerance=12))
            self.assertEqual(failure(root)['kind'], 'terminal')
        other = make_root(self)
        with patch.object(network.time, 'monotonic', return_value=5):
            self.assertTrue(network.write_guard_failure(other, network.STALL_KIND, staleness=20, tolerance=12))
            # a late terminal from the stalled guard cannot overwrite the stall; stall is write-once
            self.assertFalse(network.write_guard_failure(other, 'terminal'))
            self.assertFalse(network.write_guard_failure(other, network.STALL_KIND, staleness=99, tolerance=12))
        self.assertEqual(failure(other)['staleness'], 20)
        self.assertEqual([p.name for p in other.iterdir() if '.next-' in p.name], [])

    def test_d_other_security_causes_stay_unrecoverable(self):
        root = make_root(self)
        (root/'guard-failure.json').write_text(json.dumps({'kind': network.STALL_KIND, 'time': 1}))
        self.assertTrue(recovery.recoverable(RuntimeError(REVOKED), root))
        for error in [PermissionError(), OSError(), ValueError(), RuntimeError('lease_expired'),
                      RuntimeError('namespace_generation_changed'), RuntimeError('independent_guard_lost')]:
            with self.subTest(error=repr(error)):
                self.assertFalse(recovery.recoverable(error, root))
        wrapped = RuntimeError(REVOKED)
        wrapped.__cause__ = PermissionError()
        self.assertFalse(recovery.recoverable(wrapped, root))
        for kind in ('terminal', 'unknown', None):
            (root/'guard-failure.json').write_text(json.dumps({'kind': kind}))
            self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))

    def test_d_revoke_stop_errors_still_fail_verify_closed(self):
        # Stall revocation whose container stop failed: the replacement gate stays closed.
        root = make_root(self)
        (root/'guard-failure.json').write_text(json.dumps({'kind': network.STALL_KIND, 'time': 1}))
        carrier = SimpleNamespace(dependents=[], id='carrier', worker_ack=None, receipt=root, generation='g')
        running = json.dumps([{'Id': 'carrier', 'Config': {'Labels': {'garage.audio.generation': 'g'}},
                               'State': {'Running': True}}])
        with patch.object(recovery, 'docker', return_value=running):
            with self.assertRaises(PermissionError):
                recovery.verify_closed(carrier)


def guard_fixture(testcase, mutate_record=None, mutate_inspect=None, docker_error=None, lease=None, prepare=None,
                  local='192.0.2.1'):
    """Run ONE guard_main pass against fake docker; returns (revoke mock, docker calls, root).

    lease replaces the bound lease.json, prepare(root) runs after the receipts exist, local is the
    address the namespace reports. revoke.failure_at_revoke holds guard-failure.json at each revoke."""
    root = make_root(testcase)
    expected = {'pid': 123, 'birth': 'b', 'inode': 7}
    record = {'receipt': str(root), 'generation': 'g', 'owner': dict(expected), 'dhcp': dict(expected),
              'receiver': dict(expected), 'carrier': 'carrier', 'carrier_process': dict(expected),
              'inode': 7, 'address': '192.0.2.1',
              'dependent_processes': {'app': dict(expected), 'worker': dict(expected)}}
    if mutate_record:
        mutate_record(record)
    registry = root/'registry.json'
    registry.write_text(json.dumps(record))
    registry.chmod(0o600)
    (root/'lease.json').write_text(json.dumps(lease or {'event': 'bound', 'ip': '192.0.2.1', 'received': 0,
                                                        'seconds': 1000}))
    if prepare:
        prepare(root)
    calls = []
    at_revoke = []

    def recording_revoke(record, reason):
        path = root/'guard-failure.json'
        at_revoke.append(json.loads(path.read_text()) if path.exists() else None)

    def docker(*args, **kwargs):
        calls.append((args, kwargs))
        if docker_error:
            raise docker_error
        items = []
        for identity in args[1:]:
            role = {'app': 'dashboard', 'worker': 'audio-device'}.get(identity)
            items.append({'Id': identity, 'Config': {'Labels': {'garage.audio.generation': 'g',
                                                                'com.docker.compose.service': role}},
                          'State': {'Pid': 123, 'Running': True, 'Status': 'running', 'ExitCode': 0}})
        if mutate_inspect:
            items = mutate_inspect(items)
        return json.dumps(items)
    original_stat = os.stat

    def stat(path, *args, **kwargs):
        return SimpleNamespace(st_ino=7) if str(path) == '/proc/123/ns/net' else original_stat(path, *args, **kwargs)
    sleeps = []

    def sleep(_):
        sleeps.append(1)
        raise Done()
    with patch.object(network.os, 'geteuid', return_value=0), patch.object(network, 'birth', return_value='b'), \
            patch.object(network, 'docker', side_effect=docker), patch.object(network.os, 'stat', side_effect=stat), \
            patch.object(network.time, 'monotonic', return_value=1), patch.object(network.time, 'sleep', side_effect=sleep), \
            patch.object(network.subprocess, 'check_output',
                         return_value=json.dumps([{'addr_info': [{'local': local}]}])), \
            patch.object(network, 'revoke', side_effect=recording_revoke) as revoke:
        revoke.failure_at_revoke = at_revoke
        try:
            network.guard_main(registry)
        except Done:
            pass
    return revoke, calls, root, sleeps


class BatchedInspect(unittest.TestCase):
    def test_e_one_subprocess_call_per_pass_and_a_healthy_pass_publishes_heartbeat(self):
        revoke, calls, root, sleeps = guard_fixture(self)
        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        self.assertEqual(args, ('inspect', 'carrier', 'app', 'worker'))
        self.assertEqual(kwargs, {'timeout': network.GUARD_INSPECT_TIMEOUT})
        revoke.assert_not_called()
        self.assertEqual(json.loads((root/'guard-heartbeat.json').read_text()), {'time': 1})
        self.assertTrue((root/'authority/authority.json').exists())

    def test_e_all_existing_checks_survive_batching_and_fail_closed(self):
        def label(items):
            items[0]['Config']['Labels']['garage.audio.generation'] = 'other'
            return items

        def carrier_pid(items):
            items[0]['State']['Pid'] = 124
            return items

        def not_running(items):
            items[0]['State']['Running'] = False
            return items

        def dependent_label(items):
            items[2]['Config']['Labels']['garage.audio.generation'] = 'other'
            return items

        def dependent_stopped(items):
            items[1]['State'].update(Running=False, Status='created')
            return items
        cases = [
            ('carrier label', None, label, None, 'namespace_generation_changed', 'terminal'),
            ('carrier pid', None, carrier_pid, None, 'namespace_generation_changed', 'terminal'),
            ('carrier not running', None, not_running, None, 'namespace_generation_changed', 'terminal'),
            ('carrier birth', lambda r: r['carrier_process'].update(birth='x'), None, None,
             'namespace_generation_changed', 'terminal'),
            ('carrier netns inode', lambda r: r.update(inode=8), None, None, 'namespace_generation_changed', 'terminal'),
            ('dependent label', None, dependent_label, None, 'PermissionError', 'terminal'),
            ('dependent not running', None, dependent_stopped, None, 'dependent_generation_changed', 'terminal'),
            ('dependent birth', lambda r: r['dependent_processes']['app'].update(birth='x'), None, None,
             'dependent_generation_changed', 'terminal'),
            ('dependent pid', lambda r: r['dependent_processes']['app'].update(pid=999), None, None,
             'dependent_generation_changed', 'terminal'),
            ('dependent inode', lambda r: r['dependent_processes']['worker'].update(inode=9), None, None,
             'dependent_generation_changed', 'terminal'),
            ('missing id', None, lambda items: items[:2], None, 'inspect_batch_mismatch', 'terminal'),
            ('extra id', None, lambda items: items + [dict(items[0], Id='extra')], None,
             'inspect_batch_mismatch', 'terminal'),
            ('duplicate id', None, lambda items: [items[0], items[1], dict(items[1])], None,
             'inspect_batch_mismatch', 'terminal'),
            ('wrong exact id', None, lambda items: [dict(items[0], Id='carrier-prefix'), *items[1:]], None,
             'inspect_batch_mismatch', 'terminal'),
            ('nonzero exit', None, None, subprocess.CalledProcessError(1, ['docker', 'inspect']),
             'CalledProcessError', 'terminal'),
            ('malformed result', None, lambda items: {'not': 'a list'}, None, 'inspect_batch_mismatch', 'terminal'),
        ]
        for name, record, inspect, error, reason, kind in cases:
            with self.subTest(name):
                revoke, calls, root, _ = guard_fixture(self, record, inspect, error)
                self.assertEqual(len(calls), 1)
                self.assertEqual(revoke.call_count, 1)
                self.assertEqual(revoke.call_args.args[1], reason)
                self.assertEqual(failure(root)['kind'], kind)
                self.assertFalse((root/'guard-heartbeat.json').exists())

    def test_e_workload_crash_classification_and_ordering_are_preserved(self):
        def crash(items):
            items[1]['State'].update(Running=False, Status='exited', ExitCode=1, Pid=0)
            return items
        revoke, calls, root, _ = guard_fixture(self, None, crash)
        self.assertEqual(failure(root)['kind'], 'owned_workload_crash')
        self.assertEqual(revoke.call_args.args[1], 'owned_workload_crash')
        self.assertEqual(len(calls), 1)

        def crash_and_invalid(items):
            items = crash(items)
            items[2]['State']['Pid'] = 124  # sibling no longer the registered process
            return items
        revoke, calls, root, _ = guard_fixture(self, None, crash_and_invalid)
        self.assertEqual(failure(root)['kind'], 'terminal')  # security still wins over the crash

    def test_e_identity_checks_before_inspect_are_not_reordered(self):
        revoke, calls, root, _ = guard_fixture(self, lambda r: r['owner'].update(birth='x'))
        self.assertEqual(calls, [])  # owner_lost is detected before any docker call
        self.assertEqual(revoke.call_args.args[1], 'owner_lost')

    def test_inspect_timeout_skips_the_pass_without_publishing_health(self):
        revoke, calls, root, sleeps = guard_fixture(self, docker_error=subprocess.TimeoutExpired('docker', 6))
        revoke.assert_not_called()
        self.assertEqual(sleeps, [1])
        self.assertFalse((root/'guard-heartbeat.json').exists())
        self.assertFalse((root/'authority/authority.json').exists())
        self.assertFalse((root/'guard-failure.json').exists())

    def test_inspect_batch_unit(self):
        def item(identity):
            return {'Id': identity}
        with patch.object(network, 'docker', return_value=json.dumps([item('b'), item('a')])) as docker:
            self.assertEqual(sorted(network.inspect_batch(['a', 'b'])), ['a', 'b'])
            docker.assert_called_once_with('inspect', 'a', 'b', timeout=network.GUARD_INSPECT_TIMEOUT)
        for bad in ([], ['a', 'a'], ['a', ''], ['a', None]):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                network.inspect_batch(bad)


class Status(unittest.TestCase):
    def state(self, root, name, **fields):
        (root/'recovery-state.json').write_text(json.dumps({'schema': 1, 'invocation': 'i', 'state': name, 'retries': 1,
                                                            'generation': 'gen', 'observed': 90, **fields}))

    def snapshot(self, root):
        return sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob('*'))

    def test_f_every_state_has_an_explanation_and_restart_guidance(self):
        for name in ('starting', 'ready', 'backoff', 'stopped', 'terminal', 'exhausted'):
            with self.subTest(name):
                root = make_root(self)
                self.state(root, name, **({'delay': 30} if name == 'backoff' else {}))
                report = recovery.collect_status(root, now=100)
                self.assertEqual((report['state'], report['retries'], report['retries_remaining']), (name, 1, 2))
                self.assertEqual(report['state_age_seconds'], 10)
                self.assertTrue(report['explanation'] and report['restart_guidance'])
                text = recovery.format_status(report)
                self.assertIn('state: '+name, text)
                self.assertIn('restart guidance:', text)
                if name in ('terminal', 'exhausted'):
                    self.assertIn('systemctl start', report['restart_guidance'])
                if name == 'backoff':
                    self.assertEqual(report['backoff_delay_seconds'], 30)
                    self.assertIn('Do not restart', report['restart_guidance'])

    def test_f_unknown_without_state_and_with_garbage(self):
        root = make_root(self)
        self.assertEqual(recovery.collect_status(root, now=1)['state'], 'unknown')
        (root/'recovery-state.json').write_text('not json')
        self.assertEqual(recovery.collect_status(root, now=1)['state'], 'unknown')
        self.state(root, 'something-new')
        report = recovery.collect_status(root, now=100)
        self.assertEqual(report['state'], 'something-new')
        self.assertIn('Unrecognized', report['explanation'])

    def test_f_reports_generation_stall_revocation_and_heartbeat(self):
        root = make_root(self)
        self.state(root, 'backoff', delay=5, last_failure={'guard_failure': {'kind': 'guard_heartbeat_stall'}})
        old = root/'generation-100'
        (old/'authority').mkdir(parents=True)
        new = root/'generation-200'
        (new/'authority').mkdir(parents=True)
        (old/'guard-failure.json').write_text(json.dumps({'kind': 'terminal', 'time': 1}))
        (new/'guard-failure.json').write_text(json.dumps({'kind': 'guard_heartbeat_stall', 'time': 95,
                                                          'staleness': 13.25, 'tolerance': 12.0}))
        (new/'guard-heartbeat.json').write_text(json.dumps({'time': 81.5}))
        (new/'guard-revoked.json').write_text(json.dumps({'reason': 'guard_heartbeat_stall', 'time': 96,
                                                          'containers_stopped': {'a': True, 'b': True}}))
        (new/'driver-failure.json').write_text(json.dumps({'class': 'RuntimeError', 'recovery': 'recoverable',
                                                           'guard_exit': -15,
                                                           'guard_failure': {'kind': 'guard_heartbeat_stall'}}))
        report = recovery.collect_status(root, now=100)
        self.assertEqual(report['receipt'], 'generation-200')
        self.assertEqual(report['generation'], 'gen')
        self.assertEqual(report['heartbeat_age_seconds'], 18.5)
        self.assertEqual(report['guard_failure'], {'kind': 'guard_heartbeat_stall', 'staleness': 13.25,
                                                   'tolerance': 12.0, 'age_seconds': 5})
        self.assertEqual(report['last_revocation'], {'reason': 'guard_heartbeat_stall', 'age_seconds': 4,
                                                     'containers_stopped': True})
        self.assertEqual(report['driver_failure']['guard_exit'], -15)
        self.assertEqual(report['tolerance']['default_seconds'], 12.0)
        text = recovery.format_status(report)
        for fragment in ('guard_heartbeat_stall', 'staleness=13.25', 'heartbeat age (s): 18.5', 'last revocation:'):
            self.assertIn(fragment, text)

    def test_f_failed_stop_is_visible_in_revocation(self):
        root = make_root(self)
        self.state(root, 'terminal')
        receipt = root/'generation-1'
        receipt.mkdir()
        (receipt/'guard-revoked.json').write_text(json.dumps({'reason': 'x; stop-error:CalledProcessError', 'time': 1,
                                                              'containers_stopped': {'a': True, 'b': False}}))
        self.assertIs(recovery.collect_status(root, now=5)['last_revocation']['containers_stopped'], False)

    def test_f_ages_from_another_boot_are_not_reported(self):
        root = make_root(self)
        self.state(root, 'ready', observed=5000)
        receipt = root/'generation-1'
        receipt.mkdir()
        (receipt/'guard-heartbeat.json').write_text(json.dumps({'time': 6000}))
        report = recovery.collect_status(root, now=100)
        self.assertIsNone(report['state_age_seconds'])
        self.assertIsNone(report['heartbeat_age_seconds'])
        self.assertTrue(any('another' in n or 'ahead' in n for n in report['notes']))

    def test_f_status_is_read_only_and_takes_no_lock(self):
        root = make_root(self)
        self.state(root, 'terminal')
        receipt = root/'generation-1'
        receipt.mkdir()
        (receipt/'guard-failure.json').write_text(json.dumps({'kind': 'terminal', 'time': 1}))
        before = self.snapshot(root)
        out = io.StringIO()
        with patch.object(recovery, 'owner_lock', side_effect=AssertionError('lock')), \
                patch.object(recovery, 'atomic', side_effect=AssertionError('write')), \
                patch.object(network, 'atomic', side_effect=AssertionError('write')), \
                patch.object(Path, 'write_text', side_effect=AssertionError('write')), \
                patch.object(Path, 'mkdir', side_effect=AssertionError('write')), \
                contextlib.redirect_stdout(out):
            self.assertEqual(recovery.main(['status', '--root', str(root), '--json']), 0)
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed['state'], 'terminal')
            out.truncate(0)
            out.seek(0)
            self.assertEqual(recovery.main(['status', '--root', str(root)]), 0)
            self.assertIn('state: terminal', out.getvalue())
        self.assertEqual(self.snapshot(root), before)

    def test_f_missing_or_unreadable_root_is_reported_not_created(self):
        root = make_root(self)/'absent'
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(recovery.main(['status', '--root', str(root)]), 2)
        self.assertFalse(root.exists())
        self.assertIn('not found', err.getvalue())
        readable = make_root(self)
        with patch.object(recovery.os, 'access', return_value=False), contextlib.redirect_stderr(err):
            self.assertEqual(recovery.main(['status', '--root', str(readable)]), 2)

    def test_supervisor_records_classification_name_only(self):
        root = make_root(self)

        def generation():
            receipt = root/'generation-7'
            receipt.mkdir(exist_ok=True)
            (receipt/'guard-failure.json').write_text(json.dumps(
                {'kind': 'guard_heartbeat_stall', 'time': 1, 'staleness': 14, 'tolerance': 12, 'detail': 'secret'}))
            (receipt/'driver-failure.json').write_text(json.dumps({'class': 'RuntimeError', 'recovery': 'recoverable',
                                                                   'guard_exit': -15, 'message': 'private detail'}))
            return 'recoverable'
        stop = SimpleNamespace(is_set=lambda: False, wait=lambda _: False)
        self.assertEqual(recovery.Supervisor(root, stop, lambda: 0).run(generation), 'exhausted')
        state = json.loads((root/'recovery-state.json').read_text())
        self.assertEqual(state['last_failure']['guard_failure'],
                         {'kind': 'guard_heartbeat_stall', 'staleness': 14, 'tolerance': 12})
        self.assertEqual(state['last_failure']['driver_guard_exit'], -15)
        self.assertNotIn('private detail', json.dumps(state))
        self.assertNotIn('secret', json.dumps(state))


class SpyEvent(threading.Event):
    """Event that reports when a thread starts waiting on it (deterministic hand-off, no sleeps)."""

    def __init__(self):
        super().__init__()
        self.waiting = threading.Event()

    def wait(self, timeout=None):
        self.waiting.set()
        return super().wait(timeout)


class BlockingGuard(FakeGuard):
    """The guard dies on SIGTERM, but wait() does not return until `release` is set: the window in
    which the guard is already gone while the watcher has not yet recorded its classification."""

    def __init__(self):
        super().__init__()
        self.gone = threading.Event()
        self.release = threading.Event()

    def wait(self, timeout=None):
        self.gone.set()
        if not self.release.wait(10):
            raise AssertionError('test deadlock: watcher was never released')
        return super().wait(timeout)


class DriverClassificationRace(unittest.TestCase):
    def test_m1_driver_classifies_recoverable_when_it_races_the_watcher_stall_path(self):
        guard = BlockingGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        carrier.guard_verdict = SpyEvent()
        outcome, errors = [], []

        def run(target, *args):
            def body():
                try:
                    target(*args)
                except BaseException as error:  # surfaced by the assertions below
                    errors.append(error)
            thread = threading.Thread(target=body, daemon=True)
            thread.start()
            return thread
        with patch.object(network, 'revoke', side_effect=revoke):
            watcher_thread = run(carrier.revoke_stalled_guard, 13.25)
            self.assertTrue(guard.gone.wait(5))
            # The window: guard gone (driver's healthy() would raise), no classification yet.
            self.assertIsNotNone(guard.poll())
            self.assertFalse((root/'guard-failure.json').exists())
            self.assertTrue(carrier.stall_pending.is_set())
            self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))  # what the unfixed driver saw
            driver_thread = run(lambda: outcome.append(recovery.classify_failure(RuntimeError(REVOKED), root, carrier)))
            self.assertTrue(carrier.guard_verdict.waiting.wait(5))  # driver is blocked on the verdict
            self.assertEqual(outcome, [])
            guard.release.set()  # watcher resumes: writes the stall, then revokes
            watcher_thread.join(5)
            driver_thread.join(5)
        self.assertEqual(errors, [])
        self.assertEqual(outcome, ['recoverable'])
        self.assertEqual(failure(root)['kind'], network.STALL_KIND)
        self.assertEqual([c['reason'] for c in calls], [network.STALL_KIND])

    def test_m1_driver_sees_terminal_when_the_watcher_decides_terminal(self):
        guard = FakeGuard(dies='never')  # cannot be stopped: terminal, no stall file
        carrier, root, calls, revoke = watcher(self, guard)
        with patch.object(network, 'revoke', side_effect=revoke), \
                patch.object(network, 'GUARD_TERMINATE_WAIT', 0), patch.object(network, 'GUARD_KILL_WAIT', 0):
            carrier.revoke_stalled_guard(20)
        self.assertTrue(carrier.guard_verdict.is_set())
        self.assertEqual(recovery.classify_failure(RuntimeError(REVOKED), root, carrier), 'terminal')

    def test_m1_watcher_that_never_finalizes_is_terminal_after_the_bounded_wait(self):
        guard = FakeGuard(returncode=-signal.SIGTERM)
        carrier, root, calls, revoke = watcher(self, guard)
        carrier.stall_pending.set()  # watcher claimed the stall and then went silent
        carrier.guard_verdict = SpyEvent()
        # Even a stall file on disk is not trusted without the watcher's final verdict.
        (root/'guard-failure.json').write_text(json.dumps({'kind': network.STALL_KIND, 'time': 1}))
        with patch.object(network, 'GUARD_VERDICT_WAIT', 0.01):
            self.assertFalse(carrier.await_guard_verdict())
            self.assertEqual(recovery.classify_failure(RuntimeError(REVOKED), root, carrier), 'terminal')
        self.assertTrue(carrier.guard_verdict.waiting.is_set())

    def test_the_wait_bound_covers_terminate_kill_and_a_margin(self):
        self.assertGreater(network.GUARD_VERDICT_WAIT, network.GUARD_TERMINATE_WAIT + network.GUARD_KILL_WAIT)

    def test_unrelated_failures_with_a_healthy_guard_are_not_delayed(self):
        carrier, root, calls, revoke = watcher(self, FakeGuard())
        carrier.guard_verdict = SpyEvent()
        self.assertTrue(carrier.await_guard_verdict())
        self.assertFalse(carrier.guard_verdict.waiting.is_set())
        self.assertEqual(recovery.classify_failure(PermissionError('x'), root, carrier), 'terminal')
        carrier.guard = None  # failure before the guard existed
        self.assertTrue(carrier.await_guard_verdict())

    def test_guard_that_exited_by_itself_is_released_by_the_watcher(self):
        guard = FakeGuard(returncode=1)
        carrier, root, calls, revoke = watcher(self, guard, heartbeat=None)
        (root/'guard-failure.json').write_text(json.dumps({'kind': 'owned_workload_crash', 'time': 1}))
        run_watcher(carrier, revoke, Clock(0))
        self.assertTrue(carrier.await_guard_verdict(0.01))
        self.assertTrue(carrier.guard_verdict.is_set())
        self.assertEqual(recovery.classify_failure(RuntimeError(REVOKED), root, carrier), 'recoverable')

    def test_every_watcher_exit_path_releases_the_driver(self):
        # deliberate stop before the first poll
        carrier, root, calls, revoke = watcher(self, FakeGuard())
        carrier.closed = True
        run_watcher(carrier, revoke, Clock(0))
        self.assertTrue(carrier.guard_verdict.is_set())
        self.assertEqual(calls, [])
        # deliberate stop while the stalled guard is being terminated
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        guard.on_terminate = lambda: setattr(carrier, 'closed', True)
        run_watcher(carrier, revoke, Clock(0, 13))
        self.assertTrue(carrier.guard_verdict.is_set())
        self.assertFalse((root/'guard-failure.json').exists())


class WatcherRobustness(unittest.TestCase):
    def test_malformed_heartbeats_are_treated_like_a_missing_heartbeat(self):
        for text in ['{"time": "abc"}', '{"time": null}', '{"time": [1]}', '{"time": true}', '[]', '"x"', '7',
                     '{"time": 1e999}', '{"time": 9999}', '{"time": -1e999}', '{}', '']:
            with self.subTest(text=text):
                carrier, root, calls, revoke = watcher(self, FakeGuard())
                (root/'guard-heartbeat.json').write_text(text)
                run_watcher(carrier, revoke, Clock(0, 5, 13))
                # The watcher survived the parse and measured staleness from its own start.
                self.assertEqual([c['reason'] for c in calls], [network.STALL_KIND])
                self.assertEqual(failure(root)['staleness'], 13)
                self.assertFalse(carrier.watcher_failed.is_set())

    def test_malformed_or_missing_after_a_good_heartbeat_keeps_the_last_good_value(self):
        for damage in (lambda root: (root/'guard-heartbeat.json').write_text('{"time": "x"}'),
                       lambda root: (root/'guard-heartbeat.json').unlink(),
                       lambda root: (root/'guard-heartbeat.json').write_text('{"tim')):
            carrier, root, calls, revoke = watcher(self, FakeGuard(), heartbeat=5.0)
            run_watcher(carrier, revoke, Clock(0, 6, 17.5), on_sleep=lambda _n, root=root, damage=damage: damage(root))
            self.assertEqual([c['reason'] for c in calls], [network.STALL_KIND])
            self.assertEqual(failure(root)['staleness'], 12.5)  # from 5.0, not refreshed by the damage

    def test_unexpected_exception_revokes_terminally_and_never_kills_the_watcher_silently(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        with patch.object(network.Carrier, 'guard_watch_loop', side_effect=ZeroDivisionError), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            run_watcher(carrier, revoke, Clock(0))
        self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
        self.assertFalse((root/'guard-failure.json').exists())  # never a stall
        self.assertTrue(carrier.watcher_failed.is_set())
        self.assertTrue(carrier.guard_verdict.is_set())
        self.assertIn('ZeroDivisionError', err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())
        # healthy() refuses even if the revocation record were somehow absent
        (root/'authority/revoked.json').unlink()
        with self.assertRaisesRegex(RuntimeError, REVOKED):
            carrier.healthy()
        self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))

    def test_exception_inside_the_stall_path_is_terminal(self):
        guard = FakeGuard()
        carrier, root, calls, revoke = watcher(self, guard)
        with patch.object(network, 'write_guard_failure', side_effect=OSError('disk')), \
                contextlib.redirect_stderr(io.StringIO()):
            run_watcher(carrier, revoke, Clock(0, 13))
        self.assertEqual([c['reason'] for c in calls], ['independent_guard_lost'])
        self.assertFalse((root/'guard-failure.json').exists())
        self.assertTrue(carrier.watcher_failed.is_set() and carrier.guard_verdict.is_set())

    def test_exception_while_a_deliberate_stop_is_in_progress_does_not_revoke(self):
        carrier, root, calls, revoke = watcher(self, FakeGuard())
        carrier.closed = True
        with patch.object(network.Carrier, 'guard_watch_loop', side_effect=ZeroDivisionError), \
                contextlib.redirect_stderr(io.StringIO()):
            run_watcher(carrier, revoke, Clock(0))
        self.assertEqual(calls, [])
        self.assertTrue(carrier.guard_verdict.is_set())


class StatusEffectiveTolerance(unittest.TestCase):
    def test_default_environment_and_invalid_are_reported_without_echo(self):
        env = network.HEARTBEAT_TOLERANCE_ENV
        report = recovery.tolerance_report({})
        self.assertEqual((report['effective_seconds'], report['effective_source']), (12.0, 'default'))
        report = recovery.tolerance_report({env: '30'})
        self.assertEqual((report['effective_seconds'], report['effective_source']), (30.0, 'environment'))
        for bad in ('s3cret-abc', '5'):
            report = recovery.tolerance_report({env: bad})
            self.assertEqual((report['effective_seconds'], report['effective_source']), (None, 'invalid'))
            self.assertNotIn(bad, json.dumps(report))

    def test_status_command_labels_the_effective_value(self):
        root = make_root(self)
        env = network.HEARTBEAT_TOLERANCE_ENV
        for value, fragment in (('45', '45 s (environment)'), ('s3cret-abc', 'INVALID')):
            out = io.StringIO()
            with patch.dict(os.environ, {env: value}), contextlib.redirect_stdout(out):
                self.assertEqual(recovery.main(['status', '--root', str(root)]), 0)
                text = out.getvalue()
                out.truncate(0)
                out.seek(0)
                self.assertEqual(recovery.main(['status', '--root', str(root), '--json']), 0)
                parsed = json.loads(out.getvalue())
            self.assertIn("effective in this process's environment", text)
            self.assertIn(fragment, text)
            self.assertNotIn('s3cret', text+json.dumps(parsed))
            self.assertIn('scope', parsed['tolerance'])
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(env, None)
            self.assertEqual(recovery.collect_status(root, now=1)['tolerance']['effective_seconds'], 12.0)


# ---- driver subprocess timeout (guard alive, nothing classified or revoked) ---------------
TIMEOUT_MARKER = 'synthetic-private-argument'


def driver_timeout_error():
    """What a bounded driver subprocess call raises under host pressure."""
    return subprocess.TimeoutExpired(['docker', 'inspect', TIMEOUT_MARKER], 4)


class OwnedGuard(FakeGuard):
    """FakeGuard that Carrier.close() can stop the way it stops the real Popen."""

    def send_signal(self, sig):
        self.terminate()


def driver_carrier(testcase, guard='alive', receipt=None):
    """Carrier shell past pre-admission (a dependent is registered) with a live guard by default."""
    if receipt is None:
        receipt = make_root(testcase)
    else:
        (receipt/'authority').mkdir(parents=True, exist_ok=True)
    carrier = object.__new__(network.Carrier)
    carrier.closed = False
    carrier.receipt = receipt
    carrier.registry = receipt/'registry.json'
    carrier.generation = 'g'
    carrier.guard = OwnedGuard() if guard == 'alive' else guard
    carrier.client = carrier.capture = carrier.peer = carrier.lock = None
    carrier.id = 'carrier'
    carrier.dependents = ['registered-dependent']
    carrier.worker_ack = None
    carrier.stall_pending = threading.Event()
    carrier.guard_verdict = threading.Event()
    carrier.watcher_failed = threading.Event()
    return carrier, receipt


def stopped_inspect(*args, **kwargs):
    """recovery.docker stand-in: every owned container is this generation's and stopped."""
    return json.dumps([{'Id': args[1], 'Config': {'Labels': {'garage.audio.generation': 'g'}},
                        'State': {'Running': False}}])


def owner_stop(carrier, reasons=('operator_stop',), guard_exit='term'):
    """The receipts a completed Carrier.close() leaves: guard stopped by the owner, one revocation."""
    carrier.closed = True
    if guard_exit == 'term':
        carrier.guard.terminate()
    else:
        carrier.guard.returncode = guard_exit
    with (carrier.receipt/'revocations.jsonl').open('a') as out:
        for reason in reasons:
            out.write(json.dumps({'reason': reason})+'\n')


def classify(error, carrier, now=42.5):
    with patch.object(network.time, 'monotonic', return_value=now):
        return recovery.classify_failure(error, carrier.receipt, carrier)


def verify(carrier):
    with patch.object(recovery, 'docker', side_effect=stopped_inspect):
        recovery.verify_closed(carrier)


def chained(outer, cause=None, context=None):
    outer.__cause__ = cause
    outer.__context__ = context
    return outer


class DriverTimeoutPredicate(unittest.TestCase):
    def test_timeout_directly_and_through_cause_or_context(self):
        timeout = driver_timeout_error
        deep = chained(RuntimeError('outer'), cause=chained(RuntimeError('middle'), context=timeout()))
        cycle = chained(RuntimeError('a'), cause=timeout())
        cycle.__cause__.__context__ = cycle
        for name, error in [('direct', timeout()),
                            ('cause', chained(RuntimeError('x'), cause=timeout())),
                            ('context', chained(RuntimeError('x'), context=timeout())),
                            ('cause then context', deep),
                            ('timeout wrapping a runtime error', chained(timeout(), cause=RuntimeError('x'))),
                            ('cycle', cycle)]:
            with self.subTest(name):
                self.assertIs(recovery.driver_timeout(error), True)

    def test_permission_os_or_value_error_anywhere_in_the_chain_wins(self):
        timeout = driver_timeout_error
        blockers = {'PermissionError': lambda: PermissionError('x'), 'OSError': lambda: OSError('x'),
                    'ValueError': lambda: ValueError('x'), 'FileNotFoundError': lambda: FileNotFoundError('x'),
                    'TimeoutError': lambda: TimeoutError('x'),
                    'JSONDecodeError': lambda: json.JSONDecodeError('x', '', 0)}
        for label, blocker in blockers.items():
            carried = RuntimeError('carried')
            carried.reason = blocker()  # the non-chain edge _chain() also follows
            shapes = [('blocker wraps timeout (cause)', chained(blocker(), cause=timeout())),
                      ('blocker wraps timeout (context)', chained(blocker(), context=timeout())),
                      ('timeout wraps blocker (cause)', chained(timeout(), cause=blocker())),
                      ('timeout wraps blocker (context)', chained(timeout(), context=blocker())),
                      ('blocker below the timeout', chained(RuntimeError('x'), cause=chained(
                          timeout(), context=blocker()))),
                      ('blocker beside the timeout', chained(RuntimeError('x'), cause=timeout(), context=blocker())),
                      ('blocker carried as an attribute', chained(carried, cause=timeout()))]
            for name, error in shapes:
                with self.subTest(blocker=label, shape=name):
                    self.assertIs(recovery.driver_timeout(error), False)

    def test_other_exceptions_are_not_driver_timeouts(self):
        for error in [RuntimeError('timed out'), RuntimeError(REVOKED), subprocess.SubprocessError('x'),
                      subprocess.CalledProcessError(1, ['docker']), TimeoutError(), KeyError('x'),
                      recovery.TransientNetworkError('x'), recovery.WorkloadCrash('owned_workload_crash'),
                      chained(RuntimeError('x'), cause=RuntimeError('timed out')), PermissionError(), OSError(),
                      ValueError()]:
            with self.subTest(error=repr(error)):
                self.assertIs(recovery.driver_timeout(error), False)


class DriverTimeoutClassification(unittest.TestCase):
    def assert_terminal_without_record(self, error, carrier, expected_failure=None):
        root = carrier.receipt
        before = (root/'guard-failure.json').read_text() if (root/'guard-failure.json').exists() else None
        self.assertEqual(classify(error, carrier), 'terminal')
        after = (root/'guard-failure.json').read_text() if (root/'guard-failure.json').exists() else None
        self.assertEqual(after, before)
        self.assertEqual(None if after is None else json.loads(after), expected_failure)
        self.assertIsNone(getattr(carrier, 'driver_timeout', None))

    def test_qualifying_timeout_is_recoverable_and_recorded_once_with_a_monotonic_time(self):
        for name, error in [('direct', driver_timeout_error()),
                            ('cause', chained(RuntimeError('x'), cause=driver_timeout_error())),
                            ('context', chained(RuntimeError('x'), context=driver_timeout_error()))]:
            with self.subTest(name):
                carrier, root = driver_carrier(self)
                self.assertEqual(classify(error, carrier, now=42.5), 'recoverable')
                self.assertEqual(failure(root), {'kind': 'driver_timeout', 'time': 42.5})
                self.assertEqual(network.DRIVER_TIMEOUT_KIND, 'driver_timeout')
                self.assertEqual(carrier.driver_timeout, 42.5)
                self.assertEqual(recovery.guard_classification(root), {'kind': 'driver_timeout'})
                self.assertEqual((root/'guard-failure.json').stat().st_mode & 0o777, 0o600)
                self.assertEqual([p.name for p in root.iterdir() if '.next-' in p.name], [])
                # Recording stopped nothing: the guard is untouched and nothing was revoked.
                self.assertEqual(carrier.guard.signals, [])
                self.assertFalse((root/'authority/revoked.json').exists() or (root/'guard-revoked.json').exists())
                # Written once: a second classification never rewrites it and is not a second retry.
                self.assertEqual(classify(driver_timeout_error(), carrier, now=99), 'terminal')
                self.assertEqual(failure(root), {'kind': 'driver_timeout', 'time': 42.5})
                self.assertEqual(carrier.driver_timeout, 42.5)

    def test_real_monotonic_clock_is_recorded(self):
        carrier, root = driver_carrier(self)
        before = network.time.monotonic()
        self.assertEqual(recovery.classify_failure(driver_timeout_error(), root, carrier), 'recoverable')
        self.assertTrue(before <= failure(root)['time'] <= network.time.monotonic())

    def test_existing_guard_classification_is_terminal_and_kept(self):
        for kind in ('terminal', 'dependent_identity_mismatch', 'unknown', None,
                     'owned_workload_crash', network.STALL_KIND, network.DRIVER_TIMEOUT_KIND):
            with self.subTest(kind=kind):
                carrier, root = driver_carrier(self)
                (root/'guard-failure.json').write_text(json.dumps({'kind': kind, 'time': 1}))
                self.assert_terminal_without_record(driver_timeout_error(), carrier, {'kind': kind, 'time': 1})

    def test_unreadable_existing_classification_is_terminal_and_kept(self):
        carrier, root = driver_carrier(self)
        (root/'guard-failure.json').write_text('{"kin')
        self.assertEqual(classify(driver_timeout_error(), carrier), 'terminal')
        self.assertEqual((root/'guard-failure.json').read_text(), '{"kin')
        self.assertIsNone(getattr(carrier, 'driver_timeout', None))

    def test_guard_exited_is_terminal(self):
        for code in (0, 1, -signal.SIGTERM, -signal.SIGKILL):
            with self.subTest(code=code):
                carrier, root = driver_carrier(self, guard=OwnedGuard(returncode=code))
                carrier.guard_verdict.set()  # the watcher saw the exit and released the driver
                self.assert_terminal_without_record(driver_timeout_error(), carrier)

    def test_stall_pending_watcher_failed_or_closing_is_terminal(self):
        def stall(carrier):
            carrier.stall_pending.set()
            carrier.guard_verdict.set()

        def watcher_failed(carrier):
            carrier.watcher_failed.set()

        def closing(carrier):
            carrier.closed = True
        for disturb in (stall, watcher_failed, closing):
            with self.subTest(disturb.__name__):
                carrier, root = driver_carrier(self)
                disturb(carrier)
                self.assert_terminal_without_record(driver_timeout_error(), carrier)

    def test_stall_verdict_not_final_in_time_is_terminal(self):
        carrier, root = driver_carrier(self)
        carrier.stall_pending.set()
        with patch.object(network, 'GUARD_VERDICT_WAIT', 0.01):
            self.assert_terminal_without_record(driver_timeout_error(), carrier)

    def test_existing_revocation_is_terminal(self):
        for name in ('guard-revoked.json', 'authority/revoked.json'):
            with self.subTest(name=name):
                carrier, root = driver_carrier(self)
                (root/name).write_text(json.dumps({'reason': 'operator_stop'}))
                self.assert_terminal_without_record(driver_timeout_error(), carrier)

    def test_revocation_or_guard_classification_racing_the_record_is_terminal(self):
        original = network.write_guard_failure

        def revoked_during_write(receipt, kind, **fields):
            written = original(receipt, kind, **fields)
            (Path(receipt)/'guard-revoked.json').write_text(json.dumps({'reason': 'lease_expired'}))
            return written

        def guard_exits_during_write(receipt, kind, **fields):
            written = original(receipt, kind, **fields)
            racing['carrier'].guard.returncode = 1
            return written

        def guard_classifies_after_write(receipt, kind, **fields):
            original(receipt, kind, **fields)
            return original(receipt, 'terminal')

        def guard_classifies_first(receipt, kind, **fields):
            original(receipt, 'terminal')
            return original(receipt, kind, **fields)
        racing = {}
        for race, kind in ((revoked_during_write, 'driver_timeout'), (guard_exits_during_write, 'driver_timeout'),
                           (guard_classifies_after_write, 'terminal'), (guard_classifies_first, 'terminal')):
            with self.subTest(race.__name__):
                carrier, root = driver_carrier(self)
                racing['carrier'] = carrier
                with patch.object(network, 'write_guard_failure', side_effect=race):
                    self.assertEqual(classify(driver_timeout_error(), carrier), 'terminal')
                self.assertEqual(failure(root)['kind'], kind)
                self.assertIsNone(getattr(carrier, 'driver_timeout', None))

    def test_record_write_failure_is_terminal(self):
        carrier, root = driver_carrier(self)
        with patch.object(network, 'write_guard_failure', side_effect=OSError('disk')):
            self.assert_terminal_without_record(driver_timeout_error(), carrier)

    def test_permission_os_or_value_error_with_the_timeout_is_terminal(self):
        for blocker in (PermissionError, OSError, ValueError):
            for name, error in [('wrapping (cause)', chained(blocker('x'), cause=driver_timeout_error())),
                                ('wrapping (context)', chained(blocker('x'), context=driver_timeout_error())),
                                ('wrapped (cause)', chained(driver_timeout_error(), cause=blocker('x'))),
                                ('wrapped (context)', chained(driver_timeout_error(), context=blocker('x'))),
                                ('below a wrapper', chained(RuntimeError('x'), cause=chained(
                                    driver_timeout_error(), cause=blocker('x'))))]:
                with self.subTest(blocker=blocker.__name__, shape=name):
                    carrier, root = driver_carrier(self)
                    self.assert_terminal_without_record(error, carrier)

    def test_non_timeout_failures_with_a_live_guard_stay_terminal(self):
        for error in (RuntimeError('timed out'), subprocess.CalledProcessError(1, ['docker']), KeyError('x'),
                      TimeoutError(), PermissionError('x')):
            with self.subTest(error=repr(error)):
                carrier, root = driver_carrier(self)
                self.assert_terminal_without_record(error, carrier)

    def test_preadmission_timeout_keeps_its_previous_classification(self):
        # Before any dependent registered a SubprocessError was, and still is, 'preadmission'
        # (EX_TEMPFAIL on exhaustion): nothing is recorded and verify_closed gets no marker.
        for error in (driver_timeout_error(), chained(RuntimeError('x'), cause=driver_timeout_error())):
            carrier, root = driver_carrier(self)
            carrier.dependents = []
            self.assertEqual(classify(error, carrier), 'preadmission')
            self.assertFalse((root/'guard-failure.json').exists())
            self.assertIsNone(getattr(carrier, 'driver_timeout', None))
        # ... including before the guard process exists at all.
        carrier, root = driver_carrier(self, guard=None)
        carrier.dependents = []
        self.assertEqual(classify(driver_timeout_error(), carrier), 'preadmission')
        self.assertFalse((root/'guard-failure.json').exists())


class DriverTimeoutRegression(unittest.TestCase):
    def test_bare_timeout_without_a_live_guard_is_not_recoverable(self):
        carrier, root = driver_carrier(self, guard=None)  # dependents registered, guard never started
        self.assertEqual(classify(driver_timeout_error(), carrier), 'terminal')
        self.assertFalse((root/'guard-failure.json').exists())
        carrier, root = driver_carrier(self, guard=OwnedGuard(returncode=1))
        carrier.guard_verdict.set()
        self.assertEqual(classify(driver_timeout_error(), carrier), 'terminal')
        self.assertFalse((root/'guard-failure.json').exists())

    def test_carrier_that_cannot_record_stays_terminal(self):
        # The pre-change carrier shape (no record_driver_timeout): classification is unchanged.
        root = make_root(self)
        late = SimpleNamespace(dependents=['ma'], worker_ack=None, await_guard_verdict=lambda: True)
        self.assertEqual(recovery.classify_failure(driver_timeout_error(), root, late), 'terminal')
        refused = SimpleNamespace(dependents=['ma'], worker_ack=None, await_guard_verdict=lambda: True,
                                  record_driver_timeout=lambda: False)
        self.assertEqual(recovery.classify_failure(driver_timeout_error(), root, refused), 'terminal')
        self.assertFalse((root/'guard-failure.json').exists())

    def test_the_older_recoverable_predicate_is_unchanged_for_a_bare_timeout(self):
        root = make_root(self)
        self.assertFalse(recovery.recoverable(driver_timeout_error(), root))
        for kind in ('owned_workload_crash', network.STALL_KIND, network.DRIVER_TIMEOUT_KIND):
            (root/'guard-failure.json').write_text(json.dumps({'kind': kind, 'time': 1}))
            self.assertFalse(recovery.recoverable(driver_timeout_error(), root))

    def test_timeout_during_cleanup_still_forbids_replacement(self):
        # A helper that times out while the owner closes makes close() raise: the generation
        # function never reaches verify_closed, whatever was classified before.
        carrier, root = driver_carrier(self, guard=OwnedGuard(dies='never'))
        self.assertEqual(classify(driver_timeout_error(), carrier), 'recoverable')
        with patch.object(network, 'revoke', return_value={'containers_stopped': {
                'registered-dependent': True, 'carrier': True}, 'software_children_closed': None}):
            with self.assertRaises(subprocess.TimeoutExpired):
                carrier.close()
        with self.assertRaises(PermissionError):
            verify(carrier)  # and the gate itself refuses: the guard did not end by our stop


class DriverTimeoutWriter(unittest.TestCase):
    def test_driver_timeout_is_write_once_and_never_replaces_a_classification(self):
        root = make_root(self)
        with patch.object(network.time, 'monotonic', return_value=5):
            self.assertTrue(network.write_guard_failure(root, network.DRIVER_TIMEOUT_KIND))
        with patch.object(network.time, 'monotonic', return_value=9):
            self.assertFalse(network.write_guard_failure(root, network.DRIVER_TIMEOUT_KIND))
            # the other write-once kind cannot replace it either
            self.assertFalse(network.write_guard_failure(root, network.STALL_KIND, staleness=20, tolerance=12))
        self.assertEqual(failure(root), {'kind': 'driver_timeout', 'time': 5})
        self.assertEqual([p.name for p in root.iterdir() if '.next-' in p.name], [])
        for kind in ('terminal', 'owned_workload_crash', network.STALL_KIND):
            with self.subTest(existing=kind):
                other = make_root(self)
                (other/'guard-failure.json').write_text(json.dumps({'kind': kind, 'time': 1}))
                self.assertFalse(network.write_guard_failure(other, network.DRIVER_TIMEOUT_KIND))
                self.assertEqual(failure(other), {'kind': kind, 'time': 1})
                self.assertEqual([p.name for p in other.iterdir() if '.next-' in p.name], [])

    def test_a_later_guard_classification_replaces_it_and_the_retry_is_refused(self):
        for kind in ('terminal', 'owned_workload_crash'):
            with self.subTest(kind=kind):
                carrier, root = driver_carrier(self)
                self.assertEqual(classify(driver_timeout_error(), carrier), 'recoverable')
                # Documented behaviour: the guard was still alive, so its own later verdict wins.
                with patch.object(network.time, 'monotonic', return_value=50):
                    self.assertTrue(network.write_guard_failure(root, kind))
                self.assertEqual(failure(root), {'kind': kind, 'time': 50})
                owner_stop(carrier)
                with self.assertRaisesRegex(PermissionError, 'superseded'):
                    verify(carrier)

    def test_a_stall_is_still_never_replaced(self):
        root = make_root(self)
        self.assertTrue(network.write_guard_failure(root, network.STALL_KIND, staleness=20, tolerance=12))
        self.assertFalse(network.write_guard_failure(root, 'terminal'))
        self.assertFalse(network.write_guard_failure(root, network.DRIVER_TIMEOUT_KIND))
        self.assertEqual(failure(root)['kind'], network.STALL_KIND)


class DriverTimeoutVerifyClosed(unittest.TestCase):
    def recorded(self):
        carrier, root = driver_carrier(self)
        self.assertEqual(classify(driver_timeout_error(), carrier, now=42.5), 'recoverable')
        return carrier, root

    def test_passes_when_record_intact_guard_stopped_by_owner_and_only_operator_stop(self):
        carrier, root = self.recorded()
        owner_stop(carrier)
        verify(carrier)
        self.assertEqual(carrier.guard.returncode, -signal.SIGTERM)
        # a close that had to be retried leaves more than one deliberate revocation
        carrier, root = self.recorded()
        owner_stop(carrier, reasons=('operator_stop', 'operator_stop'))
        verify(carrier)

    def test_passes_through_the_real_close(self):
        carrier, root = self.recorded()
        inspected = []

        def docker(*args, **kwargs):
            inspected.append(args)
            return stopped_inspect(*args)
        with patch.object(network, 'docker', side_effect=docker), \
                patch.object(network.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as stop:
            carrier.close()
        self.assertEqual(carrier.guard.signals, ['term'])
        self.assertEqual([call.args[0][:2] for call in stop.call_args_list], [['docker', 'stop']]*2)
        self.assertEqual([json.loads(line)['reason'] for line in (root/'revocations.jsonl').read_text().splitlines()],
                         ['operator_stop'])
        self.assertEqual(failure(root), {'kind': 'driver_timeout', 'time': 42.5})
        verify(carrier)

    def test_real_close_with_a_failed_container_stop_is_refused(self):
        carrier, root = self.recorded()
        with patch.object(network, 'docker', side_effect=stopped_inspect), \
                patch.object(network.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['docker'])):
            with self.assertRaises(RuntimeError):
                carrier.close()
        with self.assertRaises(PermissionError):
            verify(carrier)  # reason carries '; stop-error:...': not the plain deliberate stop

    def test_superseded_missing_or_altered_record_is_refused(self):
        def replaced_by_guard(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': 'terminal', 'time': 42.5}))

        def another_time(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': 'driver_timeout', 'time': 43}))

        def no_time(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': 'driver_timeout'}))

        def missing(root):
            (root/'guard-failure.json').unlink()

        def torn(root):
            (root/'guard-failure.json').write_text('{"kind": "driver_tim')

        def not_an_object(root):
            (root/'guard-failure.json').write_text('["driver_timeout"]')
        for damage in (replaced_by_guard, another_time, no_time, missing, torn, not_an_object):
            with self.subTest(damage.__name__):
                carrier, root = self.recorded()
                owner_stop(carrier)
                damage(root)
                with self.assertRaisesRegex(PermissionError, 'superseded'):
                    verify(carrier)

    def test_guard_not_ended_by_the_owners_stop_is_refused(self):
        for code in (None, 0, 1, -signal.SIGKILL, -signal.SIGINT):
            with self.subTest(code=code):
                carrier, root = self.recorded()
                owner_stop(carrier, guard_exit=code)
                with self.assertRaisesRegex(PermissionError, 'superseded'):
                    verify(carrier)

    def test_any_revocation_other_than_the_deliberate_stop_is_refused(self):
        cases = [(), ('independent_guard_lost',), ('operator_stop', 'lease_expired'),
                 ('owner_lost', 'operator_stop'), ('operator_stop; stop-error:CalledProcessError',),
                 (network.STALL_KIND, 'operator_stop'), ('driver_timeout',), (None,)]
        for reasons in cases:
            with self.subTest(reasons=reasons):
                carrier, root = self.recorded()
                owner_stop(carrier, reasons=reasons)
                with self.assertRaisesRegex(PermissionError, 'superseded'):
                    verify(carrier)

    def test_missing_or_unreadable_revocation_log_is_refused(self):
        def absent(root):
            (root/'revocations.jsonl').unlink()

        def torn(root):
            (root/'revocations.jsonl').write_text(json.dumps({'reason': 'operator_stop'})+'\n{"reas')

        def not_objects(root):
            (root/'revocations.jsonl').write_text('["operator_stop"]\n')

        def no_reason(root):
            (root/'revocations.jsonl').write_text('{}\n')
        for damage in (absent, torn, not_objects, no_reason):
            with self.subTest(damage.__name__):
                carrier, root = self.recorded()
                owner_stop(carrier)
                damage(root)
                with self.assertRaisesRegex(PermissionError, 'superseded'):
                    verify(carrier)

    def test_container_stop_proof_still_applies(self):
        carrier, root = self.recorded()
        owner_stop(carrier)
        running = json.dumps([{'Id': 'registered-dependent', 'Config': {'Labels': {'garage.audio.generation': 'g'}},
                               'State': {'Running': True}}])
        foreign = json.dumps([{'Id': 'registered-dependent', 'Config': {'Labels': {'garage.audio.generation': 'x'}},
                               'State': {'Running': False}}])
        for answer in (running, foreign):
            with patch.object(recovery, 'docker', return_value=answer):
                with self.assertRaisesRegex(PermissionError, 'not conclusively stopped'):
                    recovery.verify_closed(carrier)

    def test_worker_ack_must_be_observed_at_or_after_the_recorded_timeout(self):
        carrier, root = self.recorded()  # initiating time 42.5
        owner_stop(carrier)
        ack = root/'worker-ack.json'
        carrier.worker_ack = ack
        closed = {'generation': 'g', 'state': 'off', 'owned_children': []}
        for value in (dict(closed, observed=42.4), dict(closed, observed=0), closed,
                      dict(closed, observed=50, state='playing'), dict(closed, observed=50, owned_children=['child']),
                      dict(closed, observed=50, generation='other')):
            with self.subTest(value=value):
                ack.write_text(json.dumps(value))
                with self.assertRaisesRegex(PermissionError, 'worker closure unproved'):
                    verify(carrier)
        for observed in (42.5, 50):
            ack.write_text(json.dumps(dict(closed, observed=observed)))
            verify(carrier)

    def test_generations_without_a_driver_timeout_are_not_subject_to_the_extra_gate(self):
        # A stall/crash generation has no marker: no guard exit code or revocation log is demanded.
        root = make_root(self)
        (root/'guard-failure.json').write_text(json.dumps({'kind': network.STALL_KIND, 'time': 1}))
        carrier = SimpleNamespace(dependents=['registered-dependent'], id=None, worker_ack=None, receipt=root,
                                  generation='g')
        verify(carrier)


class DriverTimeoutSupervisor(unittest.TestCase):
    """Same shape as scripts/audio-lifecycle.py generation(): classify (records before teardown),
    close, then verify_closed gates the result that the Supervisor may retry."""

    def generation(self, state, receipts, close=owner_stop, error=driver_timeout_error):
        def run():
            receipt = state/('generation-%d' % (len(receipts)+1))
            carrier, root = driver_carrier(self, receipt=receipt)
            receipts.append(root)
            raised = error()
            result = classify(raised, carrier, now=len(receipts))
            (root/'driver-failure.json').write_text(json.dumps(
                {'class': type(raised).__name__, 'recovery': result, 'guard_exit': carrier.guard.poll(),
                 'guard_failure': recovery.guard_classification(root), 'message': str(raised)}))
            close(carrier)
            if result in ('recoverable', 'preadmission'):
                verify(carrier)
            return result
        return run

    def test_driver_timeout_uses_the_existing_bounded_backoff_then_exhausts(self):
        delays, receipts = [], []
        stop = SimpleNamespace(is_set=lambda: False, wait=lambda delay: delays.append(delay) or False)
        state = make_root(self)
        supervisor = recovery.Supervisor(state, stop, lambda: 0)
        result = supervisor.run(self.generation(state, receipts))
        self.assertEqual((result, len(receipts), delays), ('exhausted', 4, [5, 30, 120]))
        self.assertEqual((supervisor.retries, supervisor.last), (3, 'recoverable'))
        self.assertEqual(recovery.Supervisor.delays, (5, 30, 120))
        self.assertEqual(recovery.Supervisor.window, 600)
        self.assertEqual([failure(root)['kind'] for root in receipts], ['driver_timeout']*4)
        recorded = json.loads((state/'recovery-state.json').read_text())
        self.assertEqual((recorded['state'], recorded['retries']), ('exhausted', 3))
        self.assertEqual(recorded['last_failure']['guard_failure'], {'kind': 'driver_timeout'})
        self.assertEqual(recorded['last_failure']['driver_class'], 'TimeoutExpired')
        self.assertNotIn(TIMEOUT_MARKER, json.dumps(recorded))
        self.assertNotIn('timed out', json.dumps(recorded))

    def test_lifetime_cap_does_not_reset_after_the_window(self):
        delays, receipts = [], []
        now = iter([0, 700, 1400, 2100])
        stop = SimpleNamespace(is_set=lambda: False, wait=lambda delay: delays.append(delay) or False)
        state = make_root(self)
        result = recovery.Supervisor(state, stop, lambda: next(now)).run(self.generation(state, receipts))
        self.assertEqual((result, len(receipts), delays), ('exhausted', 4, [5, 30, 120]))

    def test_cap_is_shared_with_the_other_recoverable_kinds(self):
        # Two stall/crash retries already used: a driver timeout gets the one remaining retry.
        delays, receipts, calls = [], [], []
        state = make_root(self)
        timeout = self.generation(state, receipts)
        stop = SimpleNamespace(is_set=lambda: False, wait=lambda delay: delays.append(delay) or False)

        def generation():
            calls.append(1)
            return 'recoverable' if len(calls) <= 2 else timeout()
        self.assertEqual(recovery.Supervisor(state, stop, lambda: 0).run(generation), 'exhausted')
        self.assertEqual((len(calls), len(receipts), delays), (4, 2, [5, 30, 120]))

    def test_no_retry_without_verify_closed_success(self):
        def guard_died(carrier):
            owner_stop(carrier, guard_exit=1)

        def foreign_revocation(carrier):
            owner_stop(carrier, reasons=('independent_guard_lost', 'operator_stop'))

        def guard_classified_during_teardown(carrier):
            network.write_guard_failure(carrier.receipt, 'terminal')
            owner_stop(carrier)

        def never_revoked(carrier):
            owner_stop(carrier, reasons=())
        for close in (guard_died, foreign_revocation, guard_classified_during_teardown, never_revoked):
            with self.subTest(close.__name__):
                delays, receipts = [], []
                stop = SimpleNamespace(is_set=lambda: False, wait=lambda delay: delays.append(delay) or False)
                state = make_root(self)
                supervisor = recovery.Supervisor(state, stop, lambda: 0)
                with self.assertRaises(PermissionError):
                    supervisor.run(self.generation(state, receipts, close=close))
                self.assertEqual((len(receipts), delays, supervisor.retries), (1, [], 0))
                recorded = json.loads((state/'recovery-state.json').read_text())
                self.assertEqual((recorded['state'], recorded['reason']), ('terminal', 'generation_failed'))

    def test_refusal_on_a_later_generation_stops_the_retries_already_running(self):
        delays, receipts = [], []
        state = make_root(self)

        def close(carrier):
            owner_stop(carrier, guard_exit='term' if len(receipts) < 2 else -signal.SIGKILL)
        stop = SimpleNamespace(is_set=lambda: False, wait=lambda delay: delays.append(delay) or False)
        with self.assertRaises(PermissionError):
            recovery.Supervisor(state, stop, lambda: 0).run(self.generation(state, receipts, close=close))
        self.assertEqual((len(receipts), delays), (2, [5]))

    def test_terminal_timeout_is_never_retried(self):
        delays, receipts = [], []
        state = make_root(self)
        stop = SimpleNamespace(is_set=lambda: False, wait=lambda delay: delays.append(delay) or False)
        wrapped = lambda: chained(driver_timeout_error(), cause=PermissionError('x'))
        result = recovery.Supervisor(state, stop, lambda: 0).run(self.generation(state, receipts, error=wrapped))
        self.assertEqual((result, len(receipts), delays), ('terminal', 1, []))
        self.assertFalse((receipts[0]/'guard-failure.json').exists())


class DriverTimeoutStatus(unittest.TestCase):
    def status(self, root):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(recovery.main(['status', '--root', str(root)]), 0)
            text = out.getvalue()
            out.truncate(0)
            out.seek(0)
            self.assertEqual(recovery.main(['status', '--root', str(root), '--json']), 0)
        return text, json.loads(out.getvalue())

    def test_backoff_and_exhausted_status_name_the_driver_timeout_without_message_text(self):
        state = make_root(self)
        receipts, during_backoff = [], []

        def wait(delay):
            during_backoff.append((delay, *self.status(state)))
            return False
        stop = SimpleNamespace(is_set=lambda: False, wait=wait)
        generation = DriverTimeoutSupervisor.generation(self, state, receipts)
        self.assertEqual(recovery.Supervisor(state, stop, lambda: 0).run(generation), 'exhausted')
        self.assertEqual([delay for delay, _, _ in during_backoff], [5, 30, 120])
        reports = [('backoff', retries, text, parsed)
                   for retries, (_, text, parsed) in enumerate(during_backoff, 1)]
        reports.append(('exhausted', 3, *self.status(state)))
        for name, retries, text, parsed in reports:
            with self.subTest(state=name, retries=retries):
                self.assertEqual((parsed['state'], parsed['retries'], parsed['retries_remaining']),
                                 (name, retries, 3-retries))
                self.assertEqual(parsed['receipt'], 'generation-%d' % (retries if name == 'backoff' else 4))
                self.assertEqual(parsed['guard_failure']['kind'], 'driver_timeout')
                self.assertEqual(parsed['recorded_failure']['guard_failure'], {'kind': 'driver_timeout'})
                self.assertEqual(parsed['driver_failure'], {'class': 'TimeoutExpired', 'recovery': 'recoverable',
                                                            'guard_exit': None,
                                                            'guard_failure': {'kind': 'driver_timeout'}})
                self.assertIn('driver timeout', parsed['explanation']+parsed['restart_guidance'])
                self.assertIn('state: '+name, text)
                self.assertIn('last guard failure: driver_timeout', text)
                self.assertIn('class=TimeoutExpired', text)
                self.assertIn('driver timeout', text)
                self.assertIn('host', parsed['restart_guidance'])
                for rendered in (text, json.dumps(parsed)):
                    self.assertNotIn(TIMEOUT_MARKER, rendered)
                    self.assertNotIn('timed out', rendered)
                    self.assertNotIn('message', rendered)
                    self.assertNotIn('docker', rendered)
        self.assertEqual(reports[0][3]['backoff_delay_seconds'], 5)
        self.assertIn('Do not restart', reports[0][3]['restart_guidance'])
        self.assertIn('systemctl start', reports[-1][3]['restart_guidance'])
        # the message really was on disk next to the projected fields
        self.assertIn(TIMEOUT_MARKER, (receipts[-1]/'driver-failure.json').read_text())

    def test_help_text_for_both_states_names_the_driver_timeout(self):
        explanation, guidance = recovery.STATE_HELP['backoff']
        self.assertIn('driver timeout', explanation)
        self.assertIn('driver timeout', guidance)
        self.assertIn('driver timeout', recovery.STATE_HELP['exhausted'][1])
        self.assertIn(network.DRIVER_TIMEOUT_KIND, recovery.RECOVERABLE_KINDS)
        self.assertEqual(network.WRITE_ONCE_KINDS, (network.STALL_KIND, network.DRIVER_TIMEOUT_KIND))


# ---- DHCP lease loss (guard-classified lost/changed lease, persistent DHCP-outage mode) ---------
LOST = 'lease_lost_or_address_changed'
EXPIRED = 'lease_expired'
LEASE_TIME = 7.0


def lease(event='bound', ip='192.0.2.1', received=0, seconds=1000):
    return {'event': event, 'ip': ip, 'received': received, 'seconds': seconds}


class LeaseGuardClassification(unittest.TestCase):
    """guard_main: what the guard records BEFORE its own revocation for each lease state."""

    def assert_lease_failure(self, value, kind, reason, **kwargs):
        revoke, calls, root, _ = guard_fixture(self, lease=value, **kwargs)
        self.assertEqual(revoke.call_count, 1)
        self.assertEqual(revoke.call_args.args[1], reason)
        self.assertEqual(failure(root), {'kind': kind, 'time': 1})
        # The classification existed before revoke stopped anything (verify_closed relies on it).
        self.assertEqual(revoke.failure_at_revoke, [{'kind': kind, 'time': 1}])
        self.assertEqual(calls, [])  # lease checks precede the batched inspect
        self.assertFalse((root/'guard-heartbeat.json').exists())
        self.assertFalse((root/'authority/authority.json').exists())
        self.assertEqual((root/'guard-failure.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in root.iterdir() if '.next-' in p.name], [])
        return root

    def test_lost_lease_events_are_dhcp_lease_lost(self):
        for event in ('deconfig', 'leasefail', 'nak'):
            for ip in ('192.0.2.1', '192.0.2.9'):  # the event decides before the address
                with self.subTest(event=event, ip=ip):
                    self.assert_lease_failure(lease(event, ip), network.DHCP_LEASE_LOST_KIND, LOST)
        self.assertEqual(network.DHCP_LEASE_LOST_KIND, 'dhcp_lease_lost')

    def test_expired_lease_is_dhcp_lease_lost_with_its_own_reason(self):
        for seconds in (1, 0):  # monotonic 1 >= received+seconds
            with self.subTest(seconds=seconds):
                self.assert_lease_failure(lease(seconds=seconds), network.DHCP_LEASE_LOST_KIND, EXPIRED)

    def test_rebound_to_another_address_is_dhcp_address_changed(self):
        for event in ('bound', 'renew'):
            with self.subTest(event=event):
                self.assert_lease_failure(lease(event, '192.0.2.9'), network.DHCP_ADDRESS_CHANGED_KIND, LOST)
        self.assertEqual(network.DHCP_ADDRESS_CHANGED_KIND, 'dhcp_address_changed')
        self.assertEqual(network.LEASE_KINDS, ('dhcp_lease_lost', 'dhcp_address_changed'))

    def test_valid_bound_or_renewed_lease_keeps_the_generation(self):
        for event in ('bound', 'renew'):
            with self.subTest(event=event):
                revoke, calls, root, sleeps = guard_fixture(self, lease=lease(event, seconds=1.5))
                revoke.assert_not_called()
                self.assertEqual(sleeps, [1])
                self.assertFalse((root/'guard-failure.json').exists())
                self.assertEqual(json.loads((root/'authority/authority.json').read_text())['expires'], 1.5)

    def test_other_guard_failures_stay_terminal(self):
        def owner(record):
            record['owner'].update(birth='x')

        def dhcp(record):
            record['dhcp'].update(birth='x')

        def receiver(record):
            record['receiver'].update(birth='x')

        def label(items):
            items[0]['Config']['Labels']['garage.audio.generation'] = 'other'
            return items

        def without_event(root):
            (root/'lease.json').write_text(json.dumps({'ip': '192.0.2.1', 'received': 0, 'seconds': 1000}))

        def torn(root):
            (root/'lease.json').write_text('{"event": "bou')

        def missing(root):
            (root/'lease.json').unlink()
        cases = [('owner_lost', {'mutate_record': owner}, 'owner_lost'),
                 ('dhcp_lost', {'mutate_record': dhcp}, 'dhcp_lost'),
                 ('receiver lost', {'mutate_record': receiver}, 'receiver_listener_owner_lost'),
                 ('address_lost', {'local': '192.0.2.9'}, 'address_lost'),
                 ('namespace', {'mutate_inspect': label}, 'namespace_generation_changed'),
                 ('lease without event', {'prepare': without_event}, 'KeyError'),
                 ('torn lease', {'prepare': torn}, 'JSONDecodeError'),
                 ('missing lease', {'prepare': missing}, 'FileNotFoundError')]
        for name, kwargs, reason in cases:
            with self.subTest(name):
                revoke, calls, root, _ = guard_fixture(self, **kwargs)
                self.assertEqual(revoke.call_args.args[1], reason)
                self.assertEqual(failure(root)['kind'], 'terminal')
                self.assertEqual(revoke.failure_at_revoke[0]['kind'], 'terminal')

    def test_lease_kinds_never_replace_an_existing_classification(self):
        for existing in (network.STALL_KIND, network.DRIVER_TIMEOUT_KIND, 'terminal', 'owned_workload_crash',
                         network.DHCP_LEASE_LOST_KIND, network.DHCP_ADDRESS_CHANGED_KIND):
            for value, reason in ((lease('deconfig'), LOST), (lease(seconds=1), EXPIRED), (lease(ip='192.0.2.9'), LOST)):
                with self.subTest(existing=existing, event=value['event'], reason=reason):
                    prior = {'kind': existing, 'time': 0.5}
                    revoke, calls, root, _ = guard_fixture(
                        self, lease=value, prepare=lambda root: (root/'guard-failure.json').write_text(json.dumps(prior)))
                    self.assertEqual(failure(root), prior)
                    self.assertEqual(revoke.call_args.args[1], reason)  # the revocation itself is unchanged
                    self.assertEqual([p.name for p in root.iterdir() if '.next-' in p.name], [])

    def test_lease_failure_after_an_existing_revocation_is_terminal(self):
        for value, reason in ((lease('nak'), LOST), (lease(seconds=1), EXPIRED), (lease(ip='192.0.2.9'), LOST)):
            with self.subTest(event=value['event'], reason=reason):
                revoke, calls, root, _ = guard_fixture(
                    self, lease=value,
                    prepare=lambda root: (root/'authority/revoked.json').write_text(json.dumps({'reason': 'operator_stop'})))
                self.assertEqual(failure(root), {'kind': 'terminal', 'time': 1})
                self.assertEqual(revoke.call_args.args[1], reason)
                carrier, _ = lease_carrier(self, None, receipt=root)
                self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'terminal')
                self.assertIsNone(getattr(carrier, 'lease_failure', None))

    def test_lease_failure_is_a_runtime_error_whose_text_is_the_revocation_reason(self):
        error = network.LeaseFailure(LOST, network.DHCP_ADDRESS_CHANGED_KIND)
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual((str(error), error.kind), (LOST, 'dhcp_address_changed'))


class LeaseWriter(unittest.TestCase):
    def test_lease_kinds_are_write_once(self):
        for kind in network.LEASE_KINDS:
            with self.subTest(kind=kind):
                root = make_root(self)
                with patch.object(network.time, 'monotonic', return_value=5):
                    self.assertTrue(network.write_guard_failure(root, kind))
                with patch.object(network.time, 'monotonic', return_value=9):
                    for other in (*network.LEASE_KINDS, network.STALL_KIND, network.DRIVER_TIMEOUT_KIND):
                        self.assertFalse(network.write_guard_failure(root, other))
                self.assertEqual(failure(root), {'kind': kind, 'time': 5})
                self.assertEqual([p.name for p in root.iterdir() if '.next-' in p.name], [])

    def test_lease_kinds_never_replace_stall_driver_timeout_or_terminal(self):
        for existing in ('terminal', 'owned_workload_crash', network.STALL_KIND, network.DRIVER_TIMEOUT_KIND):
            for kind in network.LEASE_KINDS:
                with self.subTest(existing=existing, kind=kind):
                    root = make_root(self)
                    (root/'guard-failure.json').write_text(json.dumps({'kind': existing, 'time': 1}))
                    self.assertFalse(network.write_guard_failure(root, kind))
                    self.assertEqual(failure(root), {'kind': existing, 'time': 1})
                    self.assertEqual([p.name for p in root.iterdir() if '.next-' in p.name], [])

    def test_a_later_terminal_replaces_a_lease_kind_and_the_retry_is_refused(self):
        # Like a driver timeout, a lease kind is not protected against the guard's own terminal; the
        # replacement is caught by verify_closed (classification superseded).
        for kind in network.LEASE_KINDS:
            with self.subTest(kind=kind):
                carrier, root = lease_carrier(self, kind)
                self.assertIn(classify(RuntimeError(REVOKED), carrier), ('lease_outage', 'recoverable'))
                self.assertTrue(network.write_guard_failure(root, 'terminal'))
                lease_close(carrier)
                with self.assertRaisesRegex(PermissionError, 'superseded'):
                    verify(carrier)


class ExitingGuard(OwnedGuard):
    """A guard still finishing its own lease revocation: it exits by itself (status `code`) inside the
    driver's bounded wait, optionally doing something first."""

    def __init__(self, code=0, before_exit=None):
        super().__init__()
        self.code = code
        self.before_exit = before_exit
        self.waited = []

    def wait(self, timeout=None):
        self.waited.append(timeout)
        if self.returncode is None and self.code is not None:
            if self.before_exit:
                self.before_exit()
            self.returncode = self.code
        return super().wait(timeout)


def lease_carrier(testcase, kind, guard=None, receipt=None, recorded_at=LEASE_TIME):
    """Carrier shell past pre-admission whose guard classified `kind` and exited by itself (status 0)."""
    carrier, root = driver_carrier(testcase, guard=OwnedGuard(returncode=0) if guard is None else guard,
                                   receipt=receipt)
    if guard is None:
        carrier.guard_verdict.set()  # the watcher saw the exit and released the driver
    if kind is not None:
        (root/'guard-failure.json').write_text(json.dumps({'kind': kind, 'time': recorded_at}))
    return carrier, root


def lease_close(carrier, reasons=None, kind=None):
    """Receipts of the genuine sequence: the guard's own lease revocation first, then the watcher
    seeing the guard exit and the owner's own close. The guard already exited by itself."""
    if reasons is None:
        reasons = (LOST, 'independent_guard_lost', 'operator_stop')
    carrier.closed = True
    with (carrier.receipt/'revocations.jsonl').open('a') as out:
        for reason in reasons:
            out.write(json.dumps({'reason': reason})+'\n')


class LeaseClassification(unittest.TestCase):
    def test_lost_lease_is_a_lease_outage_and_changed_address_is_recoverable(self):
        for kind, expected in ((network.DHCP_LEASE_LOST_KIND, 'lease_outage'),
                               (network.DHCP_ADDRESS_CHANGED_KIND, 'recoverable')):
            with self.subTest(kind=kind):
                carrier, root = lease_carrier(self, kind)
                self.assertEqual(classify(RuntimeError(REVOKED), carrier), expected)
                self.assertEqual(carrier.lease_failure, {'kind': kind, 'time': LEASE_TIME})
                self.assertEqual(failure(root), {'kind': kind, 'time': LEASE_TIME})  # read, never rewritten
                self.assertIsNone(getattr(carrier, 'driver_timeout', None))
                self.assertEqual(carrier.guard.signals, [])  # the driver never signalled the guard

    def test_the_driver_waits_bounded_for_a_guard_still_revoking(self):
        guard = ExitingGuard()
        carrier, root = lease_carrier(self, network.DHCP_LEASE_LOST_KIND, guard=guard)
        self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'lease_outage')
        self.assertEqual(guard.waited, [network.LEASE_GUARD_EXIT_WAIT])
        self.assertEqual(guard.signals, [])

    def test_guard_that_does_not_exit_in_time_is_terminal(self):
        guard = ExitingGuard(code=None)
        carrier, root = lease_carrier(self, network.DHCP_LEASE_LOST_KIND, guard=guard)
        self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'terminal')
        self.assertEqual((guard.waited, guard.signals), ([network.LEASE_GUARD_EXIT_WAIT], []))
        self.assertIsNone(getattr(carrier, 'lease_failure', None))

    def test_guard_exit_status_other_than_zero_is_terminal(self):
        for code in (1, -signal.SIGTERM, -signal.SIGKILL):
            for kind in network.LEASE_KINDS:
                with self.subTest(code=code, kind=kind):
                    carrier, root = lease_carrier(self, kind, guard=OwnedGuard(returncode=code))
                    carrier.guard_verdict.set()
                    self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'terminal')
                    self.assertIsNone(getattr(carrier, 'lease_failure', None))

    def test_no_guard_or_a_failed_watcher_is_terminal(self):
        carrier, root = lease_carrier(self, network.DHCP_LEASE_LOST_KIND)
        carrier.guard = None
        self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'terminal')
        carrier, root = lease_carrier(self, network.DHCP_LEASE_LOST_KIND)
        carrier.watcher_failed.set()
        self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'terminal')
        self.assertIsNone(getattr(carrier, 'lease_failure', None))

    def test_record_mismatch_is_terminal(self):
        def replaced(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': 'terminal', 'time': 8}))

        def other_lease_kind(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': network.DHCP_ADDRESS_CHANGED_KIND, 'time': 8}))

        def without_time(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': network.DHCP_LEASE_LOST_KIND}))

        def torn(root):
            (root/'guard-failure.json').write_text('{"kind": "dhcp_lea')

        def removed(root):
            (root/'guard-failure.json').unlink()
        for change in (replaced, other_lease_kind, without_time, torn, removed):
            with self.subTest(change.__name__):
                holder = {}
                guard = ExitingGuard(before_exit=lambda: change(holder['root']))
                carrier, root = lease_carrier(self, network.DHCP_LEASE_LOST_KIND, guard=guard)
                holder['root'] = root
                self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'terminal')
                self.assertIsNone(getattr(carrier, 'lease_failure', None))

    def test_permission_os_or_value_error_in_the_chain_is_terminal(self):
        for blocker in (PermissionError, OSError, ValueError, FileNotFoundError):
            for name, error in [('cause', chained(RuntimeError(REVOKED), cause=blocker('x'))),
                                ('context', chained(RuntimeError(REVOKED), context=blocker('x'))),
                                ('deeper', chained(RuntimeError(REVOKED), cause=chained(RuntimeError('x'),
                                                                                       context=blocker('x'))))]:
                for kind in network.LEASE_KINDS:
                    with self.subTest(blocker=blocker.__name__, shape=name, kind=kind):
                        carrier, root = lease_carrier(self, kind)
                        self.assertEqual(classify(error, carrier), 'terminal')
                        self.assertIsNone(getattr(carrier, 'lease_failure', None))

    def test_a_different_driver_error_is_terminal_even_if_it_looks_retryable(self):
        import socket
        for error in (RuntimeError('dependent start revoked'), RuntimeError(LOST), RuntimeError(EXPIRED),
                      driver_timeout_error(), socket.gaierror(socket.EAI_AGAIN, 'Temporary failure in name resolution'),
                      ConnectionRefusedError(), recovery.TransientNetworkError('x'),
                      network.DhcpUnavailable('DHCP helper exited'), recovery.WorkloadCrash('owned_workload_crash'),
                      subprocess.CalledProcessError(1, ['docker'])):
            for kind in network.LEASE_KINDS:
                with self.subTest(error=repr(error), kind=kind):
                    carrier, root = lease_carrier(self, kind)
                    self.assertEqual(classify(error, carrier), 'terminal')
                    carrier.dependents = []  # not even before admission
                    self.assertEqual(classify(error, carrier), 'terminal')
                    self.assertIsNone(getattr(carrier, 'lease_failure', None))
                    self.assertEqual(failure(root)['kind'], kind)

    def test_carrier_without_the_recorder_is_terminal(self):
        root = make_root(self)
        (root/'guard-failure.json').write_text(json.dumps({'kind': network.DHCP_LEASE_LOST_KIND, 'time': 1}))
        old = SimpleNamespace(dependents=['ma'], worker_ack=None, await_guard_verdict=lambda: True)
        self.assertEqual(recovery.classify_failure(RuntimeError(REVOKED), root, old), 'terminal')
        refused = SimpleNamespace(dependents=['ma'], worker_ack=None, await_guard_verdict=lambda: True,
                                  record_lease_failure=lambda kind: False)
        self.assertEqual(recovery.classify_failure(RuntimeError(REVOKED), root, refused), 'terminal')

    def test_lease_kinds_are_not_plain_recoverable_kinds(self):
        root = make_root(self)
        for kind in network.LEASE_KINDS:
            self.assertNotIn(kind, recovery.RECOVERABLE_KINDS)
            (root/'guard-failure.json').write_text(json.dumps({'kind': kind, 'time': 1}))
            self.assertFalse(recovery.recoverable(RuntimeError(REVOKED), root))

    def test_dhcp_unavailable_predicate(self):
        unavailable = network.DhcpUnavailable
        cycle = chained(RuntimeError('a'), cause=unavailable('x'))
        cycle.__cause__.__context__ = cycle
        for error in (unavailable('DHCP helper exited'), unavailable('bounded DHCP admission timed out'),
                      chained(RuntimeError('x'), cause=unavailable('x')),
                      chained(RuntimeError('x'), context=unavailable('x')), cycle):
            self.assertIs(recovery.dhcp_unavailable(error), True)
        for error in (RuntimeError('DHCP helper exited'), RuntimeError('bounded DHCP admission timed out'),
                      RuntimeError(REVOKED), network.LeaseFailure(LOST, network.DHCP_LEASE_LOST_KIND), OSError()):
            self.assertIs(recovery.dhcp_unavailable(error), False)
        self.assertTrue(issubclass(unavailable, RuntimeError))


class LeaseVerifyClosed(unittest.TestCase):
    def recorded(self, kind=network.DHCP_LEASE_LOST_KIND):
        carrier, root = lease_carrier(self, kind)
        self.assertIn(classify(RuntimeError(REVOKED), carrier), ('lease_outage', 'recoverable'))
        return carrier, root

    def test_accepts_the_genuine_pattern(self):
        teardown = sorted(recovery.LEASE_TEARDOWN_REASONS)
        cases = [(network.DHCP_LEASE_LOST_KIND, (LOST,)),
                 (network.DHCP_LEASE_LOST_KIND, (LOST, 'independent_guard_lost', 'operator_stop')),
                 (network.DHCP_LEASE_LOST_KIND, (EXPIRED, 'independent_guard_lost', 'operator_stop')),
                 (network.DHCP_LEASE_LOST_KIND, (EXPIRED, 'operator_stop', 'operator_stop')),
                 (network.DHCP_LEASE_LOST_KIND, (LOST, *teardown)),
                 (network.DHCP_ADDRESS_CHANGED_KIND, (LOST, 'independent_guard_lost', 'operator_stop')),
                 (network.DHCP_ADDRESS_CHANGED_KIND, (LOST, *teardown))]
        for kind, reasons in cases:
            with self.subTest(kind=kind, reasons=reasons):
                carrier, root = self.recorded(kind)
                lease_close(carrier, reasons)
                verify(carrier)

    def test_passes_through_the_real_close(self):
        carrier, root = self.recorded()
        lease_close(carrier, (LOST, 'independent_guard_lost'))
        carrier.closed = False
        with patch.object(network, 'docker', side_effect=stopped_inspect), \
                patch.object(network.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            carrier.close()
        self.assertEqual(carrier.guard.signals, [])  # already gone by itself: never signalled
        self.assertEqual([json.loads(line)['reason'] for line in (root/'revocations.jsonl').read_text().splitlines()],
                         [LOST, 'independent_guard_lost', 'operator_stop'])
        verify(carrier)

    def test_guard_exit_status_other_than_zero_is_refused(self):
        for code in (None, 1, -signal.SIGTERM, -signal.SIGKILL):
            with self.subTest(code=code):
                carrier, root = self.recorded()
                lease_close(carrier)
                carrier.guard.returncode = code
                with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                    verify(carrier)

    def test_superseded_or_altered_classification_is_refused(self):
        def replaced(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': 'terminal', 'time': LEASE_TIME}))

        def other_lease_kind(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': network.DHCP_ADDRESS_CHANGED_KIND,
                                                               'time': LEASE_TIME}))

        def another_time(root):
            (root/'guard-failure.json').write_text(json.dumps({'kind': network.DHCP_LEASE_LOST_KIND, 'time': 8}))

        def missing(root):
            (root/'guard-failure.json').unlink()

        def torn(root):
            (root/'guard-failure.json').write_text('{"kind": "dhcp_le')
        for damage in (replaced, other_lease_kind, another_time, missing, torn):
            with self.subTest(damage.__name__):
                carrier, root = self.recorded()
                lease_close(carrier)
                damage(root)
                with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                    verify(carrier)

    def test_the_guards_lease_reason_must_be_recorded(self):
        # ordering is not required (see the dependent-start test); presence is
        cases = [(network.DHCP_LEASE_LOST_KIND, ('owner_lost',)),
                 (network.DHCP_LEASE_LOST_KIND, ('operator_stop',)),
                 (network.DHCP_LEASE_LOST_KIND, (network.STALL_KIND, 'operator_stop')),
                 # a changed address is never revoked as lease_expired
                 (network.DHCP_ADDRESS_CHANGED_KIND, (EXPIRED, 'operator_stop'))]
        for kind, reasons in cases:
            with self.subTest(kind=kind, reasons=reasons):
                carrier, root = self.recorded(kind)
                lease_close(carrier, reasons)
                with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                    verify(carrier)

    def test_unexpected_later_reasons_are_refused(self):
        for later in ('owner_lost', 'dhcp_lost', 'address_lost', 'namespace_generation_changed',
                      'dependent_namespace_mismatch', network.STALL_KIND, network.DRIVER_TIMEOUT_KIND,
                      'generation_already_revoked', LOST, EXPIRED, None, 7):
            with self.subTest(later=later):
                carrier, root = self.recorded()
                lease_close(carrier, (LOST, 'independent_guard_lost', later, 'operator_stop'))
                with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                    verify(carrier)

    def test_stop_error_anywhere_is_refused(self):
        for reasons in ((LOST+'; stop-error:CalledProcessError', 'operator_stop'),
                        (LOST, 'independent_guard_lost; stop-error:TimeoutExpired'),
                        (LOST, 'operator_stop; stop-error:RuntimeError')):
            with self.subTest(reasons=reasons):
                carrier, root = self.recorded()
                lease_close(carrier, reasons)
                with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                    verify(carrier)

    def test_missing_or_unreadable_revocation_log_is_refused(self):
        def torn(root):
            (root/'revocations.jsonl').write_text(json.dumps({'reason': LOST})+'\n{"reas')

        def not_objects(root):
            (root/'revocations.jsonl').write_text(json.dumps([LOST])+'\n')
        for damage in (lambda root: (root/'revocations.jsonl').unlink(), torn, not_objects):
            carrier, root = self.recorded()
            lease_close(carrier)
            damage(root)
            with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                verify(carrier)

    def test_lease_kind_on_disk_not_recorded_by_the_driver_is_refused(self):
        for kind in network.LEASE_KINDS:
            with self.subTest(kind=kind):
                # a shell without the driver's record (classification never went through record_lease_failure)
                root = make_root(self)
                (root/'guard-failure.json').write_text(json.dumps({'kind': kind, 'time': 1}))
                (root/'revocations.jsonl').write_text(json.dumps({'reason': LOST})+'\n')
                carrier = SimpleNamespace(dependents=['registered-dependent'], id=None, worker_ack=None, receipt=root,
                                          generation='g')
                with self.assertRaisesRegex(PermissionError, 'not recorded by the driver'):
                    verify(carrier)
                # ... nor a real carrier whose classification was terminal (guard did not exit by itself)
                carrier, root = lease_carrier(self, kind, guard=OwnedGuard(returncode=1))
                carrier.guard_verdict.set()
                self.assertEqual(classify(RuntimeError(REVOKED), carrier), 'terminal')
                lease_close(carrier)
                with self.assertRaisesRegex(PermissionError, 'not recorded by the driver'):
                    verify(carrier)

    def test_malformed_driver_record_or_both_markers_are_refused(self):
        for mutate in (lambda c: setattr(c, 'lease_failure', {'kind': network.DRIVER_TIMEOUT_KIND, 'time': LEASE_TIME}),
                       lambda c: setattr(c, 'lease_failure', {'kind': network.DHCP_LEASE_LOST_KIND}),
                       lambda c: setattr(c, 'lease_failure', [network.DHCP_LEASE_LOST_KIND]),
                       lambda c: setattr(c, 'driver_timeout', LEASE_TIME)):
            carrier, root = self.recorded()
            lease_close(carrier)
            mutate(carrier)
            with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                verify(carrier)

    def test_container_stop_and_worker_ack_proofs_still_apply(self):
        carrier, root = self.recorded()
        lease_close(carrier)
        running = json.dumps([{'Id': 'registered-dependent', 'Config': {'Labels': {'garage.audio.generation': 'g'}},
                               'State': {'Running': True}}])
        with patch.object(recovery, 'docker', return_value=running):
            with self.assertRaisesRegex(PermissionError, 'not conclusively stopped'):
                recovery.verify_closed(carrier)
        ack = root/'worker-ack.json'
        carrier.worker_ack = ack
        closed = {'generation': 'g', 'state': 'off', 'owned_children': []}
        ack.write_text(json.dumps(dict(closed, observed=LEASE_TIME-0.1)))
        with self.assertRaisesRegex(PermissionError, 'worker closure unproved'):
            verify(carrier)
        ack.write_text(json.dumps(dict(closed, observed=LEASE_TIME)))
        verify(carrier)

    def test_driver_timeout_gate_is_unchanged(self):
        carrier, root = driver_carrier(self)
        self.assertEqual(classify(driver_timeout_error(), carrier), 'recoverable')
        self.assertIsNone(getattr(carrier, 'lease_failure', None))
        owner_stop(carrier)
        verify(carrier)
        # the lease teardown pattern is not the driver timeout's
        carrier, root = driver_carrier(self)
        self.assertEqual(classify(driver_timeout_error(), carrier), 'recoverable')
        owner_stop(carrier, reasons=(LOST, 'independent_guard_lost', 'operator_stop'))
        with self.assertRaisesRegex(PermissionError, 'driver timeout classification superseded'):
            verify(carrier)

    def test_a_dependent_start_revocation_logged_first_is_accepted(self):
        # revoke() writes authority/revoked.json first and appends to revocations.jsonl last, so a
        # driver-side start_registered() or the watcher can log before the guard's lease line.
        cases = [('registered_start_failed', LOST, 'independent_guard_lost', 'operator_stop'),
                 ('independent_guard_lost', EXPIRED, 'operator_stop'),
                 ('dependent_start_revoked', 'independent_guard_lost', LOST, 'operator_stop'),
                 ('registered_start_failed', 'independent_guard_lost', 'operator_stop', LOST)]
        for reasons in cases:
            with self.subTest(reasons=reasons):
                carrier, root = self.recorded()
                lease_close(carrier, reasons)
                verify(carrier)

    def test_log_without_a_lease_reason_is_refused(self):
        for reasons in (('independent_guard_lost', 'operator_stop'), ('registered_start_failed',), ()):
            with self.subTest(reasons=reasons):
                carrier, root = self.recorded()
                lease_close(carrier, reasons)
                with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                    verify(carrier)

    def test_unexpected_reason_around_the_lease_reason_is_refused(self):
        for reasons in (('unexpected', LOST, 'operator_stop'), (LOST, 'unexpected', 'operator_stop'),
                        ('registered_start_failed', LOST, 'unexpected'), ('operator_stop', 'stop-error', LOST)):
            with self.subTest(reasons=reasons):
                carrier, root = self.recorded()
                lease_close(carrier, reasons)
                with self.assertRaisesRegex(PermissionError, 'lease classification superseded'):
                    verify(carrier)


class LeaseSupervisor(unittest.TestCase):
    """Same shape as scripts/audio-lifecycle.py generation(): classify (the guard already classified
    and revoked by itself), report the error to the Supervisor, close, then verify_closed."""

    def setUp(self):
        self.state = make_root(self)
        self.receipts, self.delays, self.published = [], [], []
        self.stop = SimpleNamespace(is_set=lambda: False, wait=self.wait)
        self.supervisor = recovery.Supervisor(self.state, self.stop, lambda: 0)
        self.on_wait = None

    def wait(self, delay):
        self.delays.append(delay)
        self.published.append(json.loads((self.state/'recovery-state.json').read_text()))
        return bool(self.on_wait and self.on_wait(delay))

    def generation(self, steps):
        """steps: 'lost' | 'expired' | 'changed' | 'dhcp' | 'timeout' (no lease, DhcpUnavailable),
        'other' (preadmission, not DHCP) | 'silent' (preadmission, no failed() report) | 'terminal'
        | 'crash' (recoverable) | 'ready' (reaches ready, then an owned workload crash)."""
        steps = list(steps)

        def run():
            step = steps.pop(0)
            receipt = self.state/('generation-%d' % (len(self.receipts)+1))
            if step in ('lost', 'expired', 'changed'):
                kind = network.DHCP_ADDRESS_CHANGED_KIND if step == 'changed' else network.DHCP_LEASE_LOST_KIND
                carrier, root = lease_carrier(self, None, receipt=receipt)
                with patch.object(network.time, 'monotonic', return_value=len(self.receipts)+1):
                    self.assertTrue(network.write_guard_failure(root, kind))
                lease_close(carrier, (EXPIRED if step == 'expired' else LOST,), kind)
                error = RuntimeError(REVOKED)
            else:
                carrier, root = driver_carrier(self, guard=None, receipt=receipt)
                carrier.dependents = []
                error = {'dhcp': network.DhcpUnavailable('DHCP helper exited'),
                         'timeout': network.DhcpUnavailable('bounded DHCP admission timed out'),
                         'other': subprocess.CalledProcessError(2, ['nsenter', 'ip', 'link', 'set', 'ga-lan', 'up']),
                         'silent': network.DhcpUnavailable('DHCP helper exited'),
                         'terminal': PermissionError('fixture denial'),
                         'crash': RuntimeError(REVOKED),
                         'ready': RuntimeError(REVOKED)}[step]
                if step in ('crash', 'ready'):
                    carrier.dependents = ['registered-dependent']
                    carrier.guard = OwnedGuard(returncode=-signal.SIGTERM)
                    carrier.guard_verdict.set()
                    (root/'guard-failure.json').write_text(json.dumps({'kind': 'owned_workload_crash', 'time': 1}))
                if step == 'ready':
                    self.supervisor.ready('gen-%d' % (len(self.receipts)+1))
            self.receipts.append(root)
            result = recovery.classify_failure(error, root, carrier)
            if step != 'silent':
                self.supervisor.failed(error)
            (root/'driver-failure.json').write_text(json.dumps(
                {'class': type(error).__name__, 'recovery': result, 'guard_exit': carrier.guard.poll() if carrier.guard else None,
                 'guard_failure': recovery.guard_classification(root), 'message': str(error)}))
            carrier.closed = True
            if carrier.guard is not None and step not in ('lost', 'expired', 'changed'):
                lease_close(carrier, ('operator_stop',))
            else:
                lease_close(carrier, ('independent_guard_lost', 'operator_stop') if carrier.guard else ('operator_stop',))
            if result in ('recoverable', 'preadmission', 'lease_outage'):
                verify(carrier)
            return result
        return run

    def run_steps(self, steps):
        return self.supervisor.run(self.generation(steps))

    def test_lost_lease_waits_for_dhcp_for_many_hours_then_ready_ends_the_mode(self):
        outage = 80
        result = self.run_steps(['lost'] + ['dhcp', 'timeout']*(outage//2) + ['ready', 'other', 'other', 'other'])
        waiting = [5, 30, 60, 120] + [300]*(outage-3)
        self.assertEqual(self.delays, waiting + [5, 30, 120])
        self.assertGreater(sum(waiting), 6*3600)
        self.assertEqual((result, self.supervisor.last, self.supervisor.retries), ('exhausted', 'preadmission', 3))
        self.assertIsNone(self.supervisor.outage_attempts)
        for attempt, state in enumerate(self.published[:outage+1], 1):
            self.assertEqual((state['state'], state['delay'], state['outage_attempts'], state['retries']),
                             ('waiting_for_dhcp', waiting[attempt-1], attempt, 0))
        self.assertEqual(self.published[0]['last_failure']['guard_failure'], {'kind': 'dhcp_lease_lost'})
        self.assertEqual(self.published[0]['last_failure']['driver_recovery'], 'lease_outage')
        self.assertEqual(self.published[1]['last_failure'], {'driver_class': 'DhcpUnavailable',
                                                              'driver_recovery': 'preadmission'})
        # after ready: the finite schedule, counted against the lifetime cap
        self.assertEqual([(s['state'], s['retries']) for s in self.published[outage+1:]],
                         [('backoff', 1), ('backoff', 2), ('backoff', 3)])
        final = json.loads((self.state/'recovery-state.json').read_text())
        self.assertEqual(final['state'], 'exhausted')
        self.assertNotIn('outage_attempts', final)
        for state in self.published:
            self.assertNotIn('helper exited', json.dumps(state))

    def test_ready_alone_ends_the_mode(self):
        seen = []

        def generation():
            if not seen:
                seen.append('lost')
                return 'lease_outage'
            self.supervisor.ready('gen-2')
            seen.append(self.supervisor.outage_attempts)
            self.supervisor.failed(network.DhcpUnavailable('x'))  # artificial: isolates ready's reset
            return 'preadmission'
        calls = iter([generation]*4 + [lambda: 'terminal'])
        self.assertEqual(self.supervisor.run(lambda: next(calls)()), 'terminal')
        self.assertEqual(seen, ['lost', None, None, None])
        # every generation that was ready starts a NEW outage schedule instead of continuing the old one
        self.assertEqual(self.delays, [5, 5, 5, 5])

    def test_starting_state_carries_the_outage_attempt(self):
        starting = []
        original = self.supervisor.publish

        def publish(state, **fields):
            if state == 'starting':
                starting.append(fields.get('outage_attempts'))
            original(state, **fields)
        self.supervisor.publish = publish
        self.assertEqual(self.run_steps(['lost', 'dhcp', 'dhcp', 'terminal']), 'terminal')
        self.assertEqual(starting, [None, 1, 2, 3])

    def test_lease_expiry_enters_the_same_mode(self):
        self.assertEqual(self.run_steps(['expired', 'dhcp', 'dhcp', 'terminal']), 'terminal')
        self.assertEqual(self.delays, [5, 30, 60])
        self.assertEqual(self.published[0]['last_failure']['guard_failure'], {'kind': 'dhcp_lease_lost'})

    def test_cold_start_without_dhcp_waits_persistently_then_ready_ends_the_mode(self):
        for first in ('dhcp', 'timeout'):
            with self.subTest(first=first):
                self.setUp()
                self.assertEqual(self.run_steps([first] + ['timeout', 'dhcp']*4 + ['ready', 'terminal']), 'terminal')
                self.assertEqual(self.delays, [5, 30, 60, 120] + [300]*5 + [5])
                self.assertEqual([(s['state'], s.get('outage_attempts'), s['retries']) for s in self.published],
                                 [('waiting_for_dhcp', n, 0) for n in range(1, 10)] + [('backoff', None, 1)])
                self.assertEqual(self.published[0]['last_failure'], {'driver_class': 'DhcpUnavailable',
                                                                      'driver_recovery': 'preadmission'})

    def test_other_preadmission_at_cold_start_keeps_the_finite_retries(self):
        for step in ('other', 'silent'):
            with self.subTest(step=step):
                self.setUp()
                self.assertEqual(self.run_steps([step]*4), 'exhausted')
                self.assertEqual((self.delays, self.supervisor.retries, self.supervisor.last),
                                 ([5, 30, 120], 3, 'preadmission'))
                self.assertEqual([s['state'] for s in self.published], ['backoff']*3)
                self.assertIsNone(self.supervisor.outage_attempts)

    def test_terminal_during_the_outage_ends_terminal_immediately(self):
        self.assertEqual(self.run_steps(['lost', 'dhcp', 'dhcp', 'terminal', 'dhcp']), 'terminal')
        self.assertEqual((len(self.receipts), self.delays), (4, [5, 30, 60]))
        self.assertEqual(json.loads((self.state/'recovery-state.json').read_text())['state'], 'terminal')

    def test_operator_stop_during_the_wait_returns_stopped(self):
        for stop_at in (1, 2, 6):
            with self.subTest(stop_at=stop_at):
                self.setUp()
                self.on_wait = lambda delay: len(self.delays) == stop_at
                self.assertEqual(self.run_steps(['lost'] + ['dhcp']*10), 'stopped')
                self.assertEqual(len(self.receipts), stop_at)
                self.assertEqual(self.published[-1]['state'], 'waiting_for_dhcp')
                self.assertEqual(json.loads((self.state/'recovery-state.json').read_text())['state'], 'stopped')

    def test_operator_stop_through_a_real_event(self):
        stop = threading.Event()
        supervisor = recovery.Supervisor(self.state, stop, lambda: 0)
        waits = []

        def wait(delay):
            waits.append(delay)
            stop.set()
            return True
        with patch.object(stop, 'wait', side_effect=wait):
            self.assertEqual(supervisor.run(lambda: 'lease_outage'), 'stopped')
        self.assertEqual(waits, [5])

    def test_changed_address_uses_the_finite_schedule(self):
        self.assertEqual(self.run_steps(['changed']*4), 'exhausted')
        self.assertEqual((self.delays, self.supervisor.retries, self.supervisor.last), ([5, 30, 120], 3, 'recoverable'))
        self.assertEqual([s['state'] for s in self.published], ['backoff']*3)
        self.assertEqual(self.published[0]['last_failure']['guard_failure'], {'kind': 'dhcp_address_changed'})
        # and a changed address does not continue an outage either
        self.setUp()
        self.assertEqual(self.run_steps(['lost', 'dhcp', 'changed', 'other', 'other', 'other']), 'exhausted')
        self.assertEqual(self.delays, [5, 30, 5, 30, 120])

    def test_other_preadmission_leaves_the_mode_and_follows_the_finite_rules(self):
        for other in ('other', 'silent'):
            with self.subTest(other=other):
                self.setUp()
                self.assertEqual(self.run_steps(['lost', 'dhcp', other, 'other', 'other', 'other']), 'exhausted')
                self.assertEqual(self.delays, [5, 30, 5, 30, 120])
                self.assertEqual([s['state'] for s in self.published],
                                 ['waiting_for_dhcp']*2 + ['backoff']*3)
                self.assertEqual(self.supervisor.last, 'preadmission')

    def test_recoverable_during_the_outage_leaves_the_mode(self):
        self.assertEqual(self.run_steps(['lost', 'dhcp', 'crash', 'other', 'other', 'other']), 'exhausted')
        self.assertEqual(self.delays, [5, 30, 5, 30, 120])

    def test_a_new_lost_lease_restarts_the_outage_schedule(self):
        self.assertEqual(self.run_steps(['lost', 'dhcp', 'dhcp', 'lost', 'dhcp', 'terminal']), 'terminal')
        self.assertEqual(self.delays, [5, 30, 60, 5, 30])
        self.assertEqual(self.supervisor.retries, 0)

    def test_outage_retries_do_not_use_the_lifetime_cap(self):
        # two bounded retries used before the outage; afterwards the third is still available
        self.assertEqual(self.run_steps(['crash', 'crash', 'lost'] + ['dhcp']*6 + ['crash', 'crash']), 'exhausted')
        self.assertEqual(self.delays, [5, 30] + [5, 30, 60, 120, 300, 300, 300] + [120])

    def test_refused_stop_proof_ends_the_outage_without_a_retry(self):
        generation = self.generation(['lost', 'dhcp'])
        original = lease_close

        def foreign(carrier, reasons=None, kind=None):
            original(carrier, ('owner_lost',) if reasons and LOST in reasons else reasons, kind)
        with patch(__name__+'.lease_close', side_effect=foreign):
            with self.assertRaisesRegex(PermissionError, 'superseded'):
                self.supervisor.run(generation)
        self.assertEqual((len(self.receipts), self.delays), (1, []))
        self.assertEqual(json.loads((self.state/'recovery-state.json').read_text())['state'], 'terminal')

    def test_status_reports_waiting_for_dhcp(self):
        reports = []
        self.on_wait = lambda delay: reports.append((delay, *DriverTimeoutStatus.status(self, self.state))) and False
        self.assertEqual(self.run_steps(['lost', 'dhcp', 'dhcp', 'terminal']), 'terminal')
        self.assertEqual([delay for delay, _, _ in reports], [5, 30, 60])
        for attempt, (delay, text, parsed) in enumerate(reports, 1):
            with self.subTest(attempt=attempt):
                self.assertEqual((parsed['state'], parsed['dhcp_outage_attempts'], parsed['backoff_delay_seconds'],
                                  parsed['retries'], parsed['retries_remaining']),
                                 ('waiting_for_dhcp', attempt, delay, 0, 3))
                self.assertIn('state: waiting_for_dhcp', text)
                self.assertIn('dhcp outage attempts: %d' % attempt, text)
                self.assertIn('DHCP', parsed['explanation'])
                self.assertIn('do not restart it', parsed['restart_guidance'])
                self.assertIn('systemctl stop', parsed['restart_guidance'])
                self.assertTrue(any('heartbeat stops' in note for note in parsed['notes']))
                for rendered in (text, json.dumps(parsed)):
                    self.assertNotIn('helper exited', rendered)
                    self.assertNotIn('message', rendered)
        _, text, parsed = reports[0]
        self.assertEqual(parsed['guard_failure']['kind'], 'dhcp_lease_lost')
        self.assertEqual(parsed['recorded_failure']['guard_failure'], {'kind': 'dhcp_lease_lost'})
        self.assertEqual(parsed['driver_failure']['recovery'], 'lease_outage')
        self.assertIn('last guard failure: dhcp_lease_lost', text)
        _, text, parsed = reports[1]
        self.assertEqual((parsed['driver_failure']['class'], parsed['driver_failure']['recovery']),
                         ('DhcpUnavailable', 'preadmission'))
        # outside the mode no outage count is reported
        _, parsed = DriverTimeoutStatus.status(self, self.state)
        self.assertEqual(parsed['state'], 'terminal')
        self.assertNotIn('dhcp_outage_attempts', parsed)

    def test_help_text_for_waiting_for_dhcp(self):
        explanation, guidance = recovery.STATE_HELP['waiting_for_dhcp']
        self.assertIn('5, 30, 60, 120, then every 300 seconds', explanation)
        self.assertIn('3-retry cap', explanation)
        self.assertIn('do not restart it', guidance)
        self.assertEqual(recovery.Supervisor.outage_delays, (5, 30, 60, 120, 300))
        self.assertEqual(recovery.Supervisor.delays, (5, 30, 120))
        self.assertIn('changed DHCP address', recovery.STATE_HELP['backoff'][0])



if __name__ == '__main__':
    unittest.main()
