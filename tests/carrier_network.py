"""Carrier DHCP: the lease hook without a usable router, and the client hostname and default route.

Fakes only: no Docker, root, network or real hardware. The hook runs as a real subprocess
with a synthetic environment and a temporary receipt directory."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from garage_audio import audio_network as network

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


if __name__ == '__main__':
    unittest.main()
