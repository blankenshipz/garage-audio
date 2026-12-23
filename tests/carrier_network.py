"""Carrier network: the DHCP lease hook and client, the static address, the guard's view of both,
and the teardown that tolerates a slow Docker.

Fakes only: no Docker, root, network or real hardware. The hook runs as a real subprocess
with a synthetic environment and a temporary receipt directory."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from garage_audio import audio_boot
from garage_audio import audio_network as network
from garage_audio import audio_recovery as recovery

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'scripts/bootstrap-audio-network.py'
LINK = ('synth0', '02:00:00:00:00:01')
IMAGE = 'sha256:' + 'c' * 64


class LeaseHook(unittest.TestCase):
    def hook(self, event='bound', **variables):
        """(completed process, recorded lease or None) of one hook run."""
        with tempfile.TemporaryDirectory() as directory:
            environ = {'GARAGE_LEASE_RECEIPT': directory, 'ip': '192.168.1.10', 'subnet': '255.255.255.0',
                       'lease': '3600', 'serverid': '192.168.1.1', **variables}
            done = subprocess.run([sys.executable, '-B', str(HOOK), event], env=environ,
                                  capture_output=True, text=True, timeout=30)
            path = Path(directory) / 'lease.json'
            lease = json.loads(path.read_text()) if path.exists() else None
            if lease is not None:
                history = (Path(directory) / 'lease-events.jsonl').read_text().splitlines()
                self.assertEqual([json.loads(line) for line in history], [lease])
            return done, lease

    def lease(self, **variables):
        done, lease = self.hook(**variables)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((lease['event'], lease['ip'], lease['mask'], lease['seconds'], lease['server']),
                         (variables.get('event', 'bound'), '192.168.1.10', '255.255.255.0', 3600, '192.168.1.1'))
        return lease

    def test_no_router(self):
        for event in ('bound', 'renew'):
            with self.subTest(event=event):
                lease = self.lease(event=event)
                self.assertIsNone(lease['gateway'])
                self.assertEqual(lease['dns'], [])

    def test_empty_router(self):
        for value in ('', '  '):
            with self.subTest(value=value):
                self.assertIsNone(self.lease(router=value)['gateway'])

    def test_two_routers_use_the_first(self):
        self.assertEqual(self.lease(router='192.168.1.1 192.168.1.2')['gateway'], '192.168.1.1')

    def test_garbage_router(self):
        for value in ('garbage', '192.168.1.999', '192.168.1', 'fe80::1', '192.168.1.1/24'):
            with self.subTest(value=value):
                self.assertIsNone(self.lease(router=value)['gateway'])
        self.assertEqual(self.lease(router='garbage 192.168.1.2')['gateway'], '192.168.1.2')

    def test_dns_drops_a_bad_entry_and_keeps_at_most_three(self):
        self.assertEqual(self.lease(dns='192.168.1.1 bad 192.168.1.2')['dns'], ['192.168.1.1', '192.168.1.2'])
        self.assertEqual(self.lease(dns='bad 192.168.1.1 192.168.1.2 192.168.1.3 192.168.1.4')['dns'],
                         ['192.168.1.1', '192.168.1.2', '192.168.1.3'])

    def test_positive_lease_is_still_required(self):
        for value in ('0', '-1'):
            with self.subTest(value=value):
                done, lease = self.hook(lease=value)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn('positive DHCP lease required', done.stderr)
                self.assertIsNone(lease)


class CarrierStart(unittest.TestCase):
    """The real Carrier.start on a synthetic carrier, up to the registry write after the routes."""

    def start(self, gateway='192.168.1.1', **kwargs):
        """(udhcpc argv, commands run inside the carrier namespace)."""
        carrier = object.__new__(network.Carrier)
        carrier.name, carrier.generation, carrier.id = 'gaudio-net-x', 'g', None
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        carrier.receipt = Path(temporary.name)
        hook = carrier.receipt / 'hook'
        hook.write_text('')
        hook.chmod(0o700)
        commands, children, real_stat = [], [], os.stat

        def run(*args):
            if args[:4] == ('nsenter', '-t', '42', '-n'):
                commands.append(args[4:])
            return ''

        def docker(*args, **_):
            if args[:2] == ('image', 'inspect'):
                return args[-1] + '\n'
            return json.dumps([{'State': {'Pid': 42}}]) if args[0] == 'inspect' else 'id'

        def stat(path, *args, **options):
            return SimpleNamespace(st_ino=7) if str(path).startswith('/proc/') else real_stat(path, *args, **options)

        def popen(argv, **options):
            children.append(argv)
            for name in ('stdout', 'stderr'):
                options[name].close()
            if 'udhcpc' in argv:
                (carrier.receipt / 'lease.json').write_text(json.dumps(
                    {'event': 'bound', 'ip': '192.168.1.10', 'mask': '255.255.255.0', 'gateway': gateway}))
            return SimpleNamespace(pid=4242, poll=lambda: None)

        with patch.object(network, 'run', side_effect=run), patch.object(network, 'docker', side_effect=docker), \
                patch.object(network.os, 'stat', side_effect=stat), patch.object(network.time, 'sleep'), \
                patch.object(network.time, 'monotonic', return_value=0), \
                patch.object(network.subprocess, 'run'), \
                patch.object(network.subprocess, 'Popen', side_effect=popen), \
                patch.object(network.Carrier, 'mac_holders', return_value=[]), \
                patch.object(network.Carrier, 'write_registry', side_effect=StopIteration('admitted')), \
                self.assertRaisesRegex(StopIteration, 'admitted'):
            carrier.start(hook, LINK, IMAGE, **kwargs)
        self.assertEqual(carrier.name, 'gaudio-net-x')
        return next(argv for argv in children if 'udhcpc' in argv), commands

    def test_dhcp_hostname(self):
        for kwargs, hostname in (({}, 'garage-audio'),
                                 ({'network': {'mode': 'dhcp', 'hostname': 'garage-audio'}}, 'garage-audio'),
                                 ({'network': {'mode': 'dhcp', 'hostname': 'workshop-2'}}, 'workshop-2')):
            with self.subTest(kwargs=kwargs):
                argv, _ = self.start(**kwargs)
                self.assertEqual(argv.count('-x'), 1)
                self.assertEqual(argv[argv.index('-x') + 1], 'hostname:' + hostname)

    def test_default_route_only_with_a_gateway(self):
        address = ('ip', 'addr', 'add', '192.168.1.10/24', 'dev', 'ga-lan')
        for gateway, routes in (('192.168.1.1', [('ip', 'route', 'add', 'default', 'via', '192.168.1.1', 'dev', 'ga-lan')]),
                                (None, [])):
            with self.subTest(gateway=gateway):
                _, commands = self.start(gateway=gateway)
                self.assertIn(address, commands)
                self.assertEqual([c for c in commands if c[:4] == ('ip', 'route', 'add', 'default')], routes)
                # Admission continues past the route either way.
                self.assertIn('local_address', commands[-1])

    def test_invalid_network_is_refused_before_any_side_effect(self):
        carrier = object.__new__(network.Carrier)
        with patch.object(network, 'docker', side_effect=AssertionError('no container')), \
                patch.object(network, 'run', side_effect=AssertionError('no ip command')):
            for value in ({}, {'mode': 'static'}, {'mode': 'dhcp', 'hostname': '-bad'}):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, '^carrier_network: '):
                    carrier.start('/nonexistent-hook', LINK, IMAGE, network=value)


class StaticStart(unittest.TestCase):
    """The real Carrier.start and write_registry with a static address, up to the running guard."""

    def start(self, gateway='192.168.1.1', applets='arping\nudhcpc\n', duplicate=False):
        """Start self.carrier; self.commands holds the commands run in its namespace, in order."""
        carrier = self.carrier = object.__new__(network.Carrier)
        carrier.name, carrier.generation, carrier.id = 'gaudio-net-x', 'g', None
        carrier.dependents, carrier.dependent_processes, carrier.worker_ack = [], {}, None
        carrier.lock = 99
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        carrier.receipt = Path(temporary.name)
        carrier.registry = carrier.receipt / 'registry.json'
        hook = carrier.receipt / 'hook'
        hook.write_text('')
        hook.chmod(0o700)
        self.commands, self.children, real_stat = [], [], os.stat

        def run(*args):
            if args == ('busybox', '--list'):
                return applets
            if args[:4] == ('nsenter', '-t', '42', '-n'):
                self.commands.append(args[4:])
                if duplicate and 'arping' in args:
                    raise subprocess.CalledProcessError(1, args)
            return ''

        def docker(*args, **_):
            if args[:2] == ('image', 'inspect'):
                return args[-1] + '\n'
            return json.dumps([{'State': {'Pid': 42}}]) if args[0] == 'inspect' else 'id'

        def stat(path, *args, **options):
            return SimpleNamespace(st_ino=7) if str(path).startswith('/proc/') else real_stat(path, *args, **options)

        def popen(argv, **options):
            self.children.append(argv)
            for name in ('stdout', 'stderr'):
                if name in options:
                    options[name].close()
            return SimpleNamespace(pid=4242, poll=lambda: None)
        value = {'mode': 'static', 'address': '192.168.1.10/24'}
        if gateway is not None:
            value['gateway'] = gateway
        with patch.object(network, 'run', side_effect=run), patch.object(network, 'docker', side_effect=docker), \
                patch.object(network.os, 'stat', side_effect=stat), patch.object(network.time, 'sleep'), \
                patch.object(network.time, 'monotonic', return_value=5), \
                patch.object(network, 'birth', return_value='b'), \
                patch.object(network.subprocess, 'run'), \
                patch.object(network.subprocess, 'Popen', side_effect=popen), \
                patch.object(network.Carrier, 'mac_holders', return_value=[]), \
                patch.object(network.Carrier, 'watch_guard'):
            return carrier.start(hook, LINK, IMAGE, network=value)

    ADDRESS = ('ip', 'addr', 'add', '192.168.1.10/24', 'dev', 'ga-lan')
    PROBE = ('busybox', 'arping', '-D', '-q', '-c', '2', '-w', '3', '-I', 'ga-lan', '192.168.1.10')
    FIREWALL = ('nft', 'add', 'element', 'inet', 'garage_audio', 'local_address', '{', '192.168.1.10', '}')

    def read(self, name):
        return json.loads((self.carrier.receipt / name).read_text())

    def test_address_route_firewall_lease_and_registry(self):
        for gateway, routes in (('192.168.1.1', [('ip', 'route', 'add', 'default', 'via', '192.168.1.1', 'dev', 'ga-lan')]),
                                (None, [])):
            with self.subTest(gateway=gateway):
                self.assertIs(self.start(gateway=gateway), self.carrier)
                up = self.commands.index(('ip', 'link', 'set', 'ga-lan', 'up'))
                self.assertEqual(self.commands[up + 1:], [self.PROBE, self.ADDRESS, *routes, self.FIREWALL])
                self.assertIsNone(self.carrier.client)
                self.assertEqual(['tcpdump' in argv for argv in self.children], [True, False])
                self.assertIn('--guard', self.children[1])
                self.assertFalse(any('udhcpc' in argv for argv in self.children))
                self.assertEqual(self.read('lease.json'), {
                    'event': 'bound', 'ip': '192.168.1.10', 'mask': '255.255.255.0', 'gateway': gateway,
                    'seconds': 315360000, 'received': 5, 'static': True})
                record = self.read('registry.json')
                self.assertEqual((record['mode'], record['address']), ('static', '192.168.1.10'))
                self.assertNotIn('dhcp', record)
                self.assertEqual(record['capture'], {'pid': 4242, 'birth': 'b'})
                self.assertFalse((self.carrier.receipt / 'arping-skipped.json').exists())

    def test_missing_arping_applet_is_noted_and_tolerated(self):
        for applets in ('udhcpc\n', 'arp\nxarping\n', ''):
            with self.subTest(applets=applets):
                self.start(applets=applets)
                self.assertNotIn(self.PROBE, self.commands)
                self.assertIn(self.ADDRESS, self.commands)
                self.assertIs(self.read('arping-skipped.json')['duplicate_address_checked'], False)
                self.assertEqual(self.read('registry.json')['mode'], 'static')

    def test_duplicate_address_is_refused_before_it_is_added(self):
        with self.assertRaisesRegex(RuntimeError, '^static carrier address already in use on the LAN$'):
            self.start(duplicate=True)
        self.assertEqual(self.commands[-1], self.PROBE)
        self.assertFalse(any(command[:3] == ('ip', 'addr', 'add') for command in self.commands))
        for name in ('lease.json', 'registry.json'):
            self.assertFalse((self.carrier.receipt / name).exists())

    def test_dhcp_registry_names_its_mode_and_client(self):
        self.start()
        self.carrier.mode, self.carrier.client = 'dhcp', SimpleNamespace(pid=77)
        with patch.object(network, 'birth', return_value='b'):
            self.carrier.write_registry()
        record = self.read('registry.json')
        self.assertEqual((record['mode'], record['dhcp']), ('dhcp', {'pid': 77, 'birth': 'b'}))


class PassDone(BaseException):
    """Ends the guard loop after the pass under test."""


class GuardMode(unittest.TestCase):
    """One real guard_main pass over a static record, and over records without a DHCP client."""

    def guard(self, local='192.168.1.10', **changes):
        """(passed, revoke mock, receipt root)"""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / 'authority').mkdir()
        process = {'pid': 123, 'birth': 'b'}
        record = {'receipt': str(root), 'generation': 'g', 'owner': process, 'capture': process,
                  'carrier': 'carrier', 'carrier_process': process, 'inode': 7, 'address': '192.168.1.10', **changes}
        registry = root / 'registry.json'
        registry.write_text(json.dumps(record))
        registry.chmod(0o600)
        (root / 'lease.json').write_text(json.dumps({'event': 'bound', 'ip': '192.168.1.10', 'received': 5,
                                                     'seconds': 315360000, 'static': True}))
        inspected = json.dumps([{'Id': 'carrier', 'Config': {'Labels': {'garage.audio.generation': 'g'}},
                                 'State': {'Pid': 123, 'Running': True}}])
        real_stat, passed = os.stat, False

        def stat(path, *args, **options):
            return SimpleNamespace(st_ino=7) if str(path) == '/proc/123/ns/net' else real_stat(path, *args, **options)
        with patch.object(network.os, 'geteuid', return_value=0), patch.object(network, 'birth', return_value='b'), \
                patch.object(network, 'docker', return_value=inspected), \
                patch.object(network.os, 'stat', side_effect=stat), \
                patch.object(network.time, 'monotonic', return_value=6), \
                patch.object(network.time, 'sleep', side_effect=PassDone), \
                patch.object(network.subprocess, 'check_output',
                             return_value=json.dumps([{'addr_info': [{'local': local}]}])), \
                patch.object(network, 'revoke') as revoke:
            try:
                network.guard_main(registry)
            except PassDone:
                passed = True
        return passed, revoke, root

    def test_static_record_passes_without_a_client(self):
        passed, revoke, root = self.guard(mode='static')
        self.assertTrue(passed)
        revoke.assert_not_called()
        self.assertFalse((root / 'guard-failure.json').exists())
        authority = json.loads((root / 'authority/authority.json').read_text())
        self.assertEqual((authority['healthy'], authority['expires']), (True, 5 + 315360000))

    def test_far_future_expiry_is_accepted_at_app_entry(self):
        _, _, root = self.guard(mode='static')
        path, real = root / 'authority/authority.json', Path.lstat

        def root_owned(self):
            info = real(self)
            return SimpleNamespace(st_mode=info.st_mode, st_uid=0, st_size=info.st_size)
        from garage_audio import audio_boot_wait
        with patch.object(Path, 'lstat', root_owned), \
                patch.object(audio_boot_wait.time, 'monotonic', return_value=6.5):
            self.assertTrue(audio_boot_wait.network_valid(path, 'g'))

    def test_any_other_record_without_a_client_fails_closed(self):
        for changes in ({'mode': 'dhcp'}, {}, {'mode': None}, {'mode': 'STATIC'}):
            with self.subTest(changes=changes):
                passed, revoke, root = self.guard(**changes)
                self.assertFalse(passed)
                revoke.assert_called_once()
                self.assertEqual(json.loads((root / 'guard-failure.json').read_text())['kind'], 'terminal')
                self.assertFalse((root / 'authority/authority.json').exists())

    def test_lost_static_address_is_terminal(self):
        passed, revoke, root = self.guard(mode='static', local='192.168.1.11')
        self.assertFalse(passed)
        self.assertEqual(revoke.call_args.args[1], 'address_lost')
        self.assertEqual(json.loads((root / 'guard-failure.json').read_text())['kind'], 'terminal')


class SlowDocker:
    """Fake Docker on a virtual clock. Each scripted fault makes one matching call time out,
    which takes exactly the timeout the caller gave it."""

    def __init__(self, identities, faults=()):
        self.now, self.running, self.faults = 1000.0, dict.fromkeys(identities, True), list(faults)
        self.calls = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def call(self, kind, identity, timeout):
        self.calls.append((kind, identity, timeout))
        if self.faults and self.faults[0] in (kind, (kind, identity)):
            self.faults.pop(0)
            self.now += timeout
            raise subprocess.TimeoutExpired(['docker', kind], timeout)

    def docker(self, *args, timeout=4):
        assert args[0] == 'inspect', args
        self.call('inspect', args[1], timeout)
        return json.dumps([{'Id': args[1], 'Config': {'Labels': {'garage.audio.generation': 'g'}},
                            'State': {'Running': self.running[args[1]]}}])

    def run(self, argv, timeout=None, **_):
        assert argv[:4] == ['docker', 'stop', '-t', '0'], argv
        self.call('stop', argv[4], timeout)
        self.running[argv[4]] = False
        return SimpleNamespace(returncode=0)

    def timeouts(self, kind):
        return [timeout for called, _, timeout in self.calls if called == kind]


class SlowTeardown(unittest.TestCase):
    """The real Carrier.close and revoke against a Docker that is slow to answer."""

    def carrier(self, *faults, dependents=(), worker_ack=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        carrier = object.__new__(network.Carrier)
        carrier.receipt = Path(temporary.name)
        (carrier.receipt / 'authority').mkdir()
        carrier.closed, carrier.generation, carrier.id = False, 'g', 'carrier'
        carrier.dependents, carrier.worker_ack = list(dependents), worker_ack
        carrier.client = carrier.guard = carrier.capture = carrier.peer = carrier.lock = None
        if worker_ack:
            carrier.record = {'generation': 'g', 'carrier': 'carrier', 'dependents': carrier.dependents,
                              'receipt': str(carrier.receipt), 'worker_ack': str(worker_ack)}
        self.fake = SlowDocker([*dependents, 'carrier'], faults)
        return carrier

    def patched(self):
        return (patch.object(network, 'docker', side_effect=self.fake.docker),
                patch.object(recovery, 'docker', side_effect=self.fake.docker),
                patch.object(network.subprocess, 'run', side_effect=self.fake.run),
                patch.object(network.time, 'monotonic', side_effect=self.fake.monotonic),
                patch.object(network.time, 'sleep', side_effect=self.fake.sleep))

    def close(self, carrier):
        """Seconds of virtual time that close() took."""
        begun = self.fake.now
        docker, recovery_docker, run, monotonic, sleep = self.patched()
        with docker, recovery_docker, run, monotonic, sleep:
            try:
                carrier.close()
            finally:
                self.elapsed = self.fake.now - begun

    def verify(self, carrier):
        with patch.object(recovery, 'docker', side_effect=self.fake.docker):
            self.assertIsNone(recovery.verify_closed(carrier))  # raises when a proof is missing

    @staticmethod
    def log(carrier, name='revocations.jsonl'):
        path = carrier.receipt / name
        return [json.loads(line)['reason'] for line in path.read_text().splitlines()] if path.exists() else []

    FAILED = 'operator_stop; stop-error:TimeoutExpired'

    def test_first_stop_times_out_and_the_second_succeeds(self):
        carrier = self.carrier('stop', dependents=['app'])
        self.close(carrier)
        self.assertEqual(self.fake.timeouts('stop'), [5, 5, 10, 10])  # app (timeout), carrier; both again
        self.assertEqual(set(self.fake.timeouts('inspect')), {4, 8})
        self.assertFalse(any(self.fake.running.values()))
        self.assertTrue(carrier._cleanup_complete)
        self.assertEqual(self.log(carrier), ['operator_stop'])
        self.assertEqual(self.log(carrier, network.STOP_FAILURES_LOG), [self.FAILED])
        final = json.loads((carrier.receipt / 'guard-revoked.json').read_text())
        self.assertEqual((final['reason'], final['containers_stopped']), ('operator_stop', {'app': True, 'carrier': True}))
        self.verify(carrier)

    def test_retried_stop_keeps_the_driver_timeout_proof(self):
        # Host pressure is what makes both the driver call and the stop time out.
        carrier = self.carrier('stop')
        carrier.guard = SimpleNamespace(poll=lambda: -signal.SIGTERM, returncode=-signal.SIGTERM)
        (carrier.receipt / 'guard-failure.json').write_text(json.dumps({'kind': network.DRIVER_TIMEOUT_KIND, 'time': 900}))
        carrier.driver_timeout = 900
        self.close(carrier)
        self.verify(carrier)

    def test_worker_acknowledged_during_the_first_try(self):
        # The first try stops the worker, so its acknowledgement can never be newer than the retry.
        with tempfile.TemporaryDirectory() as evidence:
            ack = Path(evidence) / 'network-closed.json'
            carrier = self.carrier(('stop', 'carrier'), dependents=['worker'], worker_ack=ack)
            ack.write_text(json.dumps({'generation': 'g', 'state': 'off', 'owned_children': [], 'observed': 1000.0}))
            (carrier.receipt / 'guard-failure.json').write_text(json.dumps({'kind': 'owned_workload_crash', 'time': 999}))
            self.close(carrier)
            self.assertEqual(self.log(carrier), ['operator_stop'])
            self.verify(carrier)

    def test_missing_acknowledgement_is_not_retried(self):
        carrier = self.carrier(dependents=['worker'], worker_ack='/nonexistent/network-closed.json')
        with self.assertRaisesRegex(RuntimeError, 'cleanup incomplete'):
            self.close(carrier)
        self.assertEqual(self.fake.timeouts('stop'), [5, 5])

    def test_three_failures_raise_within_the_budget(self):
        for kind, expected in (('stop', [5, 10, 10]),  # the last one is cut to what is left of the 25 s
                               ('inspect', [4, 8, 12])):
            with self.subTest(kind=kind):
                carrier = self.carrier(*[kind] * 9)
                with self.assertRaisesRegex(RuntimeError, 'cleanup incomplete'):
                    self.close(carrier)
                self.assertEqual(self.fake.timeouts(kind), expected)
                self.assertLessEqual(self.elapsed, network.CLOSE_BUDGET)
                self.assertFalse(getattr(carrier, '_cleanup_complete', False))
                self.assertEqual(self.log(carrier), [self.FAILED])  # as without a retry
                self.assertEqual(len(self.log(carrier, network.STOP_FAILURES_LOG)), 3)
                with self.assertRaisesRegex(PermissionError, 'not conclusively stopped'):
                    self.fake.faults.clear()
                    recovery_docker = patch.object(recovery, 'docker', side_effect=self.fake.docker)
                    with recovery_docker:
                        recovery.verify_closed(carrier)

    def test_retry_of_many_containers_stays_within_the_budget(self):
        carrier = self.carrier(*['stop'] * 99, dependents=['a', 'b'])
        with self.assertRaisesRegex(RuntimeError, 'cleanup incomplete'):
            self.close(carrier)
        self.assertEqual(self.fake.timeouts('stop'), [5, 5, 5, 10])  # 10 s were left for the retry
        self.assertLessEqual(self.elapsed, network.CLOSE_BUDGET)

    def test_first_try_reaches_every_container_even_past_the_budget(self):
        carrier = self.carrier(*['stop'] * 99, dependents=list('abcdef'))
        with self.assertRaisesRegex(RuntimeError, 'cleanup incomplete'):
            self.close(carrier)
        self.assertEqual([identity for kind, identity, _ in self.fake.calls if kind == 'stop'], [*'abcdef', 'carrier'])

    def test_other_revocations_are_not_given_the_benefit_of_a_retry(self):
        carrier = self.carrier('stop')
        record = {'generation': 'g', 'carrier': 'carrier', 'dependents': [], 'receipt': str(carrier.receipt)}
        docker, _, run, monotonic, sleep = self.patched()
        with docker, run, monotonic, sleep:
            network.revoke(record, 'lease_expired')
        self.assertEqual(self.log(carrier), ['lease_expired; stop-error:TimeoutExpired'])


class BootMain(unittest.TestCase):
    """audio_boot.main hands the configured carrier network to Carrier.start."""

    def options(self, **config):
        config = {'hook': '/hook', 'parent_interface': LINK[0], 'carrier_mac': LINK[1], 'carrier_image': IMAGE, **config}
        calls = []

        class Carrier:
            def __init__(self, receipt):
                pass

            def start(self, *args, **kwargs):
                calls.append(kwargs)
                raise RuntimeError('stop at carrier')

            def close(self):
                calls.append('closed')
        with patch.object(audio_boot, 'load_config', return_value=config), \
                patch.object(audio_boot, 'Carrier', Carrier), patch.object(audio_boot.signal, 'signal'), \
                patch.object(Path, 'mkdir'), self.assertRaisesRegex(RuntimeError, 'stop at carrier'):
            audio_boot.main()
        self.assertEqual(calls[1:], ['closed'])
        return calls[0]

    def test_network_is_passed_when_configured(self):
        static = {'mode': 'static', 'address': '192.168.1.10/24', 'gateway': '192.168.1.1'}
        self.assertEqual(self.options(carrier_network=static), {'image': IMAGE, 'network': static})
        self.assertEqual(self.options(carrier_network={'mode': 'dhcp'})['network'],
                         {'mode': 'dhcp', 'hostname': 'garage-audio'})

    def test_network_is_left_to_the_default_without_the_key(self):
        self.assertEqual(self.options(), {'image': IMAGE})


if __name__ == '__main__':
    unittest.main()
