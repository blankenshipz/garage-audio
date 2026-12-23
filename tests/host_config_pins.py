"""Per-install pins come from operator configuration and fail closed. Hardware-free.

Standard library only: no root, Docker, network or audio device. Every value below is
clearly synthetic (SYNTHETIC0001, synth0, 02:00:00:00:00:01, /srv/garage-audio-fixture).
"""
import ast
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from garage_audio import host_config as hc
from garage_audio import audio_device, audio_boot
from garage_audio import audio_network as network

ROOT = Path(__file__).resolve().parents[1]
SERIAL = 'SYNTHETIC0001'
NIC = 'synth0'
MAC = '02:00:00:00:00:01'
INSTALL = '/srv/garage-audio-fixture'
IMAGE = 'sha256:' + 'c' * 64
REGISTRY_IMAGE = 'registry.example/garage/audio@sha256:' + 'd' * 64


def boot_config(**changes):
    value = {
        'project': 'garage-audio-next',
        'compose': [{'path': '/opt/fixture/compose.yaml', 'sha256': '0' * 64}],
        'environment': {'path': '/opt/fixture/deployment.env', 'sha256': '0' * 64},
        'hook': {'path': '/usr/local/libexec/garage-audio-network/dhcp-hook', 'sha256': '0' * 64},
        'install_root': INSTALL,
        'ma_settings': INSTALL + '/state/ma/settings.json',
        'parent_interface': NIC,
        'carrier_mac': MAC,
        'carrier_image': IMAGE,
        'receiver_binary_sha256': 'a' * 64,
        'images': {role: 'sha256:' + 'b' * 64 for role in audio_boot.ROLES},
    }
    value.update(changes)
    return value


def policy(serial=SERIAL, **changes):
    value = {'version': 1, 'identity': {'vendor': '1397', 'product': '0514', 'serial': serial,
                                        'alsa_card': 'UMC1820', 'pcm': 0},
             'capabilities': {'channels': 12, 'format': 'S24_3LE', 'samplerate': 48000},
             'device_uid': 1002, 'device_gid': 1003, 'outputs': [3, 4]}
    value.update(changes)
    return value


# Common invalid inputs for every string pin.
NOT_STRINGS = [None, 0, 1.5, True, [], {}, b'SYNTH']


class SerialTests(unittest.TestCase):
    def test_valid(self):
        for value in (SERIAL, 'a1', 'Z' + '9' * 63, 'AB-CD', 'AB_CD', 'AB.CD', 'A:1', '-1'):
            self.assertEqual(hc.validate_serial(value), value)

    def test_invalid_fail_closed_without_echo(self):
        bad = NOT_STRINGS + ['', '<SERIAL>', 'CHANGEME', 'changeme', 'Serial', 'XXXXXXXX', '00000000',
                             'AB"CD', 'AB*', 'AB?', 'A[B]', 'A B', 'AB\n', 'AB\\', 'x1' * 33, 'ÄBC1',
                             'AB", MODE="0666', "A'B", 'A|B', 'A$B', 'A/B', 'A\tB', 'A\x00B', '-._:', 'your-serial',
                             'change-me', '--------']
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError) as caught:
                hc.validate_serial(value)
            if isinstance(value, str) and len(value) > 3:
                self.assertNotIn(value, str(caught.exception))


class MacTests(unittest.TestCase):
    def test_valid_locally_administered_unicast(self):
        for value in (MAC, '06:00:00:00:00:02', 'fe:ed:fa:ce:00:01'):
            self.assertEqual(hc.validate_mac(value), value)

    def test_invalid(self):
        bad = NOT_STRINGS + ['', '<CARRIER_MAC>', '02:00:00:00:00:00', '01:00:5e:00:00:01',
                             '03:00:00:00:00:01', 'ff:ff:ff:ff:ff:ff', '00:11:22:33:44:55',
                             '02:AB:00:00:00:01', '02-00-00-00-00-01', '02:00:00:00:00',
                             '02:00:00:00:00:01:02', ' 02:00:00:00:00:01', '0200.0000.0001']
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                hc.validate_mac(value)


class InterfaceTests(unittest.TestCase):
    def test_valid(self):
        for value in (NIC, 'eth0', 'br-lan0', 'bond0.100', 'abcdefghijklmn0'):
            self.assertEqual(hc.validate_interface(value), value)

    def test_invalid(self):
        bad = NOT_STRINGS + ['', 'lo', 'ga-lan', 'ga-mgmt', 'x' * 16, 'eth 0', 'eth/0', 'eth:0',
                             '-eth0', '.eth0', '..', '<PARENT_INTERFACE>', 'CHANGEME', 'eth0;rm',
                             'eth0\n', 'aa']
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                hc.validate_interface(value)


class CarrierImageTests(unittest.TestCase):
    def test_valid_local_id_or_registry_digest(self):
        for value in (IMAGE, REGISTRY_IMAGE, 'audio@sha256:' + '1' * 64,
                      'localhost:5000/garage/audio-base@sha256:' + '0' * 63 + '1'):
            with self.subTest(value=value):
                self.assertEqual(hc.validate_carrier_image(value), value)
                self.assertEqual(hc.carrier_image(boot_config(carrier_image=value)), value)
                self.assertEqual(hc.boot_pins(boot_config(carrier_image=value))['carrier_image'], value)

    def test_invalid_without_echo(self):
        digest = 'c' * 64
        bad = NOT_STRINGS + [
            '', digest, 'sha256:', 'sha256:' + 'c' * 63, 'sha256:' + 'c' * 65, 'sha256:' + 'C' * 64,
            'sha512:' + digest, ' ' + IMAGE, IMAGE + '\n', 'sha256:' + 'g' * 64,
            'garage/audio', 'garage/audio:latest', 'garage/audio:1.0@sha256:' + digest,  # tags are not pins
            'garage/audio@sha256:' + 'C' * 64, 'garage/audio@sha256:' + 'c' * 63, '@sha256:' + digest,
            'Garage/audio@sha256:' + digest, 'garage//audio@sha256:' + digest, '--privileged@sha256:' + digest,
            '<repo>@sha256:' + digest, 'sha256:<carrier-image-id>', 'CHANGEME', 'changeme@sha256:' + digest,
            'sha256:' + '0' * 64, 'garage/audio@sha256:' + '0' * 64, 'a' * 400 + '@sha256:' + digest]
        for value in bad:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, '^carrier_image: ') as caught:
                hc.validate_carrier_image(value)
            if isinstance(value, str) and len(value) > 7:
                self.assertNotIn(value, str(caught.exception))


class MaEnrollmentModeTests(unittest.TestCase):
    def test_optional_and_disabled_by_default(self):
        config = boot_config()
        self.assertNotIn('ma_enrollment', config)
        self.assertIn('ma_enrollment', hc.OPTIONAL_BOOT_KEYS)
        self.assertNotIn('ma_enrollment', hc.BOOT_KEYS)
        self.assertIs(audio_boot.validate_config(config), config)
        self.assertEqual(hc.boot_pins(config)['ma_enrollment'], 'disabled')
        self.assertIs(hc.ma_enrollment_enabled(config), False)

    def test_explicit_values(self):
        for value, enabled in (('disabled', False), ('enabled', True)):
            config = boot_config(ma_enrollment=value)
            with self.subTest(value=value):
                self.assertIs(audio_boot.validate_config(config), config)
                self.assertEqual(hc.boot_pins(config)['ma_enrollment'], value)
                self.assertIs(hc.ma_enrollment_enabled(config), enabled)

    def test_invalid(self):
        for value in NOT_STRINGS + ['', 'Enabled', 'true', 'on', ' enabled', 'enabled\n', '<enabled>']:
            config = boot_config(ma_enrollment=value)
            for check in (audio_boot.validate_config, hc.boot_pins, hc.ma_enrollment_enabled):
                with self.subTest(value=value, check=check.__name__), \
                        self.assertRaisesRegex(ValueError, '^ma_enrollment: '):
                    check(config)


class CarrierNetworkTests(unittest.TestCase):
    def test_optional_and_dhcp_by_default(self):
        config = boot_config()
        self.assertIn('carrier_network', hc.OPTIONAL_BOOT_KEYS)
        self.assertNotIn('carrier_network', config)
        self.assertIs(audio_boot.validate_config(config), config)
        self.assertEqual(hc.carrier_network(config), {'mode': 'dhcp', 'hostname': 'garage-audio'})

    def test_valid(self):
        for value, hostname in (({'mode': 'dhcp'}, 'garage-audio'),
                                *(({'mode': 'dhcp', 'hostname': h}, h)
                                  for h in ('garage-audio', 'a', '7', 'a--b', 'x' * 63))):
            config = boot_config(carrier_network=value)
            with self.subTest(value=value):
                self.assertIs(audio_boot.validate_config(config), config)
                self.assertEqual(hc.carrier_network(config), {'mode': 'dhcp', 'hostname': hostname})
        self.assertNotIn('hostname', hc.validate_carrier_network({'mode': 'dhcp'}))

    def test_invalid_without_echo(self):
        hostnames = NOT_STRINGS + ['', '-lead', 'trail-', 'x' * 64, 'Upper', 'two.labels', 'under_score',
                                                'sp ace', 'newline\n', '<HOSTNAME>', 'caf\u00e9']
        bad = [v for v in NOT_STRINGS if v != {}] + [
            {}, 'dhcp', 'disabled', {'hostname': 'garage-audio'}, {'mode': 'DHCP'}, {'mode': 'bridge'},
            {'mode': None}, {'mode': ['dhcp']}, {'mode': 'dhcp', 'address': '192.168.1.10/24'},
            *({'mode': 'dhcp', 'hostname': h} for h in hostnames)]
        for value in bad:
            config = boot_config(carrier_network=value)
            for check in (audio_boot.validate_config, hc.boot_pins, hc.carrier_network):
                with self.subTest(value=value, check=check.__name__), \
                        self.assertRaisesRegex(ValueError, '^carrier_network: ') as caught:
                    check(config)
            for item in value.values() if isinstance(value, dict) else ():
                if isinstance(item, str) and len(item) > 3 and item not in ('dhcp', 'DHCP', 'garage-audio'):
                    self.assertNotIn(item, str(caught.exception))

    CHECKS = (audio_boot.validate_config, hc.boot_pins, hc.carrier_network)

    def test_static_valid(self):
        for address, gateway in (('10.0.0.10/24', '10.0.0.1'), ('172.16.0.10/24', '172.16.0.1'),
                                 ('172.31.255.10/24', '172.31.255.1'), ('192.168.1.10/24', '192.168.1.1'),
                                 # /16 and /30 are the limits; both host addresses of a /30 are usable.
                                 ('10.0.0.10/16', '10.0.255.254'), ('192.168.1.10/16', '192.168.200.1'),
                                 ('192.168.1.9/30', '192.168.1.10'), ('192.168.1.10/30', '192.168.1.9'),
                                 # .0 and .255 are ordinary hosts inside a wider subnet
                                 ('10.0.1.0/16', '10.0.0.255')):
            for value in ({'mode': 'static', 'address': address},
                          {'mode': 'static', 'address': address, 'gateway': gateway}):
                config = boot_config(carrier_network=value)
                with self.subTest(value=value):
                    self.assertIs(audio_boot.validate_config(config), config)
                    self.assertEqual(hc.carrier_network(config), value)  # no DHCP hostname added
                    # Carrier.start validates what the boot owner already validated.
                    self.assertEqual(hc.carrier_network({'carrier_network': hc.carrier_network(config)}), value)

    def refused(self, value):
        config = boot_config(carrier_network=value)
        for check in self.CHECKS:
            with self.subTest(value=value, check=check.__name__), \
                    self.assertRaisesRegex(ValueError, '^carrier_network: ') as caught:
                check(config)
            for key, item in value.items():
                for text in (item.strip(), item.strip().split('/')[0]) if isinstance(item, str) else ():
                    if key != 'mode' and len(text) > 3:
                        self.assertNotIn(text, str(caught.exception))

    def test_static_address_invalid_without_echo(self):
        self.refused({'mode': 'static'})
        self.refused({'mode': 'static', 'gateway': '192.168.1.1'})
        for address in NOT_STRINGS + [
                '', '/', '/24', '192.168.1.10', '192.168.1.10/', '192.168.1.10/24/24', '192.168.1.10/255.255.255.0',
                # not RFC 1918: just outside each range, loopback, link-local, CGNAT, multicast, documentation
                '9.255.255.10/24', '11.0.0.10/24', '172.15.0.10/24', '172.32.0.10/24', '192.167.1.10/24',
                '192.169.1.10/24', '127.0.0.10/24', '169.254.1.10/24', '100.64.0.10/24', '224.0.0.10/24',
                '192.0.2.10/24', '0.0.0.0/24',
                # prefix length
                '10.0.0.10/0', '10.0.0.10/8', '10.0.0.10/15', '192.168.1.10/31', '192.168.1.10/32',
                '192.168.1.10/33', '192.168.1.10/024', '192.168.1.10/+24', '192.168.1.10/-24',
                # network and broadcast addresses
                '192.168.1.0/24', '192.168.1.255/24', '10.0.0.0/16', '10.0.255.255/16', '192.168.1.8/30',
                '192.168.1.11/30',
                # not canonical
                ' 192.168.1.10/24', '192.168.1.10/24 ', '192.168.1.10/24\n', '192.168.1.10 /24', '192.168.1.10/ 24',
                '192.168.001.10/24', '192.168.1.010/24', '192.168.1/24', '192.168.1.10.1/24', '192.168.1.256/24',
                '192.168.1.\u0661/24', '3232235786/24', '0xc0.168.1.10/24', 'fd00::10/24', 'host.lan/24']:
            self.refused({'mode': 'static', 'address': address})

    def test_static_gateway_invalid_without_echo(self):
        for gateway in NOT_STRINGS + ['', ' ', '192.168.2.1', '10.0.0.1',  # outside the subnet
                                      '192.168.1.10', '192.168.1.0', '192.168.1.255',  # itself, network, broadcast
                                      '192.168.1.1/24', '192.168.1.01', ' 192.168.1.1', '192.168.1.1\n',
                                      '192.168.1', '192.168.1.256', 'fe80::1', 'router.lan']:
            self.refused({'mode': 'static', 'address': '192.168.1.10/24', 'gateway': gateway})

    def test_static_unknown_keys(self):
        for extra in ({'hostname': 'garage-audio'}, {'dns': '192.168.1.1'}, {'netmask': '255.255.255.0'}):
            self.refused({'mode': 'static', 'address': '192.168.1.10/24', **extra})


class NotifyHookTests(unittest.TestCase):
    VALID = {'path': '/usr/local/libexec/garage-audio-notify', 'sha256': 'a' * 64}

    def test_optional_and_disabled_by_default(self):
        self.assertIn('notify_hook', hc.OPTIONAL_BOOT_KEYS)
        for config in (boot_config(), boot_config(notify_hook='disabled')):
            self.assertIs(audio_boot.validate_config(config), config)
            self.assertIsNone(hc.notify_hook(config))

    def test_valid(self):
        config = boot_config(notify_hook=dict(self.VALID))
        self.assertIs(audio_boot.validate_config(config), config)
        self.assertEqual(hc.notify_hook(config), self.VALID)

    def test_invalid_without_echo(self):
        bad = NOT_STRINGS + ['', 'enabled', 'Disabled', 'disabled\n', self.VALID['path'],
                             {'path': self.VALID['path']}, {'sha256': 'a' * 64}, dict(self.VALID, extra=1)]
        bad += [dict(self.VALID, path=v) for v in NOT_STRINGS + ['', '/', 'relative/hook', '/srv/../hook',
                                                                 '/srv/hook/', '/srv/ho ok', '/srv/<hook>']]
        bad += [dict(self.VALID, sha256=v) for v in NOT_STRINGS + ['', 'a' * 63, 'a' * 65, 'A' * 64, 'g' * 64,
                                                                   'a' * 64 + '\n', 'sha256:' + 'a' * 64]]
        for value in bad:
            config = boot_config(notify_hook=value)
            for check in (audio_boot.validate_config, hc.boot_pins, hc.notify_hook):
                with self.subTest(value=value, check=check.__name__), \
                        self.assertRaisesRegex(ValueError, r'^notify_hook(\.path|\.sha256)?: ') as caught:
                    check(config)
            for item in value.values() if isinstance(value, dict) else (value,):
                if isinstance(item, str) and len(item) > 3 and item != 'Disabled':
                    self.assertNotIn(item, str(caught.exception))


class PathTests(unittest.TestCase):
    def test_valid_and_derived(self):
        self.assertEqual(hc.derived_paths(INSTALL), {
            'install_root': INSTALL, 'ma_state': INSTALL + '/state/ma',
            'ma_settings': INSTALL + '/state/ma/settings.json',
            'enrollment_root': INSTALL + '/state/ma-enrollment'})
        self.assertEqual(hc.validate_enrollment_root(INSTALL + '/state/ma-enrollment'),
                         INSTALL + '/state/ma-enrollment')

    def test_invalid_install_root(self):
        bad = NOT_STRINGS + ['', 'relative/path', '/srv/a/../b', '/srv/./a', '/srv/a/', '//srv/a',
                             '/srv//a', '/', '/etc', '/srv', '/home', '/srv/a b', '/srv/$HOME',
                             '/srv/a;b', '<INSTALL_ROOT>', '<INSTALL_ROOT>/x', '/srv/CHANGEME',
                             '/srv/' + 'a' * 250, '/srv/.hidden', '/srv/a\n']
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                hc.validate_install_root(value)

    def test_install_root_not_beneath_system_trees(self):
        for first in sorted(hc.RESERVED_FIRST_COMPONENTS):
            for value in (f'/{first}/garage-audio', f'/{first}/local/garage-audio', f'/{first}/1'):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, '^install_root: dedicated') as caught:
                    hc.validate_install_root(value)
                self.assertNotIn(value, str(caught.exception))
                with self.subTest(enrollment=value), self.assertRaises(ValueError):
                    hc.validate_enrollment_root(value + '/state/ma-enrollment')
        for value in ('/proc/1', '/dev/shm/x', '/run/x', '/tmp/x', '/etc/x', '/usr/local'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hc.validate_install_root(value)
        for value in (INSTALL, '/opt/garage-audio', '/home/user/garage-audio', '/var/lib/garage-audio',
                      '/srv/usr/garage-audio', '/srv/proc', '/mnt/data/garage-audio', '/usrlocal/ga'):
            with self.subTest(value=value):
                self.assertEqual(hc.validate_install_root(value), value)
        with self.assertRaises(ValueError):
            hc.boot_pins(boot_config(install_root='/usr/local/garage-audio',
                                     ma_settings='/usr/local/garage-audio/state/ma/settings.json'))

    def test_invalid_enrollment_root(self):
        for value in (INSTALL + '/state/other', INSTALL + '/state/ma-enrollment/', '/state/ma-enrollment',
                      INSTALL + '/state/ma-enrollment/app', 'state/ma-enrollment', '/etc/state/ma-enrollment',
                      INSTALL + '/../state/ma-enrollment', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hc.validate_enrollment_root(value)

    def test_ma_settings_environment(self):
        good = INSTALL + '/state/ma/settings.json'
        self.assertEqual(hc.ma_settings_from_env({hc.MA_SETTINGS_ENV: good}), good)
        for env in ({}, {hc.MA_SETTINGS_ENV: ''}, {hc.MA_SETTINGS_ENV: 'state/ma/settings.json'},
                    {hc.MA_SETTINGS_ENV: INSTALL + '/state/ma/other.json'},
                    {hc.MA_SETTINGS_ENV: INSTALL + '/../settings.json'}):
            with self.subTest(env=env), self.assertRaises(ValueError):
                hc.ma_settings_from_env(env)

    def test_speaker_display_read_is_unavailable_without_configuration(self):
        from garage_audio.speaker_controller import NativeChain
        with patch.dict(os.environ, {}, clear=True), \
                patch('os.open', side_effect=AssertionError('no file may be opened')):
            self.assertEqual(NativeChain().source_status()['provenance'], 'unavailable')
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / 'settings.json'
            settings.write_text(json.dumps({'providers': {'a': {'domain': 'spotify', 'enabled': True}}}))
            with patch.dict(os.environ, {hc.MA_SETTINGS_ENV: str(settings)}):
                status = NativeChain().source_status()
            self.assertEqual((status['provenance'], status['spotify_configured']),
                             ('saved_configuration_only', True))


class StrictJsonTests(unittest.TestCase):
    def test_duplicates_and_non_finite_refused(self):
        for text in ('{"a": 1, "a": 1}', '{"a": NaN}', '{"a": Infinity}', '{"a": {"b": 1, "b": 2}}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                hc.strict_json(text)
        self.assertEqual(hc.strict_json('{"a": [1, 2]}'), {'a': [1, 2]})

    def test_overflowing_float_literals_refused(self):
        for text in ('{"a": 1e999}', '{"a": -1e999}', '[1E400]', '{"a": {"b": 2.5e308}}', '{"a": -Infinity}'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'non-finite JSON number refused'):
                hc.strict_json(text)
        self.assertEqual(hc.strict_json('{"a": 1.5, "b": -2e3, "c": 1e308, "d": 10}'),
                         {'a': 1.5, 'b': -2000.0, 'c': 1e308, 'd': 10})
        self.assertIs(type(hc.strict_json('[48000]')[0]), int)
        # Boot configuration and device policy both go through strict_json.
        with self.assertRaisesRegex(ValueError, 'non-finite'):
            audio_device.validate_policy(hc.strict_json(json.dumps(policy()).replace('48000', '1e999')))


class BootConfigTests(unittest.TestCase):
    def test_valid_synthetic(self):
        config = boot_config()
        self.assertIs(audio_boot.validate_config(config), config)
        pins = hc.boot_pins(config)
        self.assertEqual((pins['parent_interface'], pins['carrier_mac'], pins['enrollment_root']),
                         (NIC, MAC, INSTALL + '/state/ma-enrollment'))
        self.assertEqual(hc.carrier_link(config), (NIC, MAC))

    def test_missing_key_is_named(self):
        for key in sorted(hc.BOOT_KEYS):
            config = boot_config()
            del config[key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'missing key.*' + key):
                audio_boot.validate_config(config)

    def test_previous_schema_names_all_new_keys(self):
        config = boot_config()
        for key in ('install_root', 'parent_interface', 'carrier_mac', 'carrier_image'):
            del config[key]
        with self.assertRaises(ValueError) as caught:
            audio_boot.validate_config(config)
        for key in ('install_root', 'parent_interface', 'carrier_mac', 'carrier_image', 'host-config-migration.md'):
            self.assertIn(key, str(caught.exception))

    def test_unknown_key_and_wrong_project(self):
        for config in (boot_config(extra=1), boot_config(project='other'), [], 'text', None):
            with self.subTest(config=type(config)), self.assertRaises(ValueError):
                audio_boot.validate_config(config)

    def test_invalid_pins(self):
        cases = [('install_root', v) for v in (None, '', 'relative', '/srv/a/../b', '<INSTALL_ROOT>', '/')] \
            + [('parent_interface', v) for v in (None, '', 'lo', 'ga-lan', 'x' * 16, '<PARENT_INTERFACE>')] \
            + [('carrier_mac', v) for v in (None, '', '01:00:5e:00:00:01', '<CARRIER_MAC>', '02:00:00:00:00:00')] \
            + [('carrier_image', v) for v in (None, '', 'garage/audio:latest', 'sha256:<carrier-image-id>', 'sha256:' + '0' * 64)]
        for key, value in cases:
            config = boot_config(**{key: value})
            with self.subTest(key=key, value=value), self.assertRaises(ValueError) as caught:
                audio_boot.validate_config(config)
            # Exact type (not a subclass or PermissionError), the key named first, the value never echoed.
            self.assertIs(type(caught.exception), ValueError)
            self.assertTrue(str(caught.exception).startswith(key + ':'), str(caught.exception))
            if isinstance(value, str) and len(value) > 3:
                self.assertNotIn(value, str(caught.exception))

    def test_ma_settings_must_be_derived(self):
        for value in ('/srv/other/state/ma/settings.json', INSTALL + '/state/ma/../ma/settings.json',
                      INSTALL + '/state/ma/settings.json/', None, 5):
            with self.subTest(value=value), self.assertRaisesRegex(PermissionError, 'existing retained MA data only'):
                audio_boot.validate_config(boot_config(ma_settings=value))

    def test_digest_and_image_shapes_still_enforced(self):
        for change in ({'receiver_binary_sha256': 'A' * 64}, {'receiver_binary_sha256': 5},
                       {'images': {}}, {'images': {r: 'sha256:x' for r in audio_boot.ROLES}},
                       {'images': {r: 5 for r in audio_boot.ROLES}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                audio_boot.validate_config(boot_config(**change))

    def test_read_boot_config_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audio-boot.json'
            path.write_text(json.dumps(boot_config()))
            path.chmod(0o600)
            private = types.SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=0, st_size=100)
            with patch.object(hc.os, 'geteuid', return_value=0), patch.object(Path, 'lstat', return_value=private):
                self.assertEqual(hc.load_boot_pins(path)['install_root'], INSTALL)
            for info, euid in ((types.SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_uid=0, st_size=100), 0),
                               (types.SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=1000, st_size=100), 0),
                               (types.SimpleNamespace(st_mode=stat.S_IFLNK | 0o600, st_uid=0, st_size=100), 0),
                               (private, 1000)):
                with self.subTest(info=info, euid=euid), patch.object(hc.os, 'geteuid', return_value=euid), \
                        patch.object(Path, 'lstat', return_value=info):
                    with self.assertRaises(PermissionError):
                        hc.read_boot_config(path)
            with patch.object(hc.os, 'geteuid', return_value=0), patch.object(Path, 'lstat', return_value=private):
                path.write_text('{"project": "garage-audio-next", "project": "x"}')
                with self.assertRaises(ValueError):
                    hc.read_boot_config(path)

    def test_examples_are_rejected(self):
        example = json.loads((ROOT / 'config/audio-boot.example.json').read_text())
        self.assertEqual(set(example), hc.BOOT_KEYS | hc.OPTIONAL_BOOT_KEYS)
        self.assertEqual(example['ma_enrollment'], 'disabled')
        self.assertEqual(hc.carrier_network(example), {'mode': 'dhcp', 'hostname': 'garage-audio'})
        self.assertIsNone(hc.notify_hook(example))
        # Only the placeholders are rejected: with real pins the example's own optional keys pass.
        config = boot_config(**{key: example[key] for key in hc.OPTIONAL_BOOT_KEYS})
        self.assertIs(audio_boot.validate_config(config), config)
        with self.assertRaises(ValueError):
            audio_boot.validate_config(example)


class PolicyTests(unittest.TestCase):
    def test_valid_synthetic_policy_both_layouts(self):
        for outputs in ([3, 4], [3, 4, 5]):
            self.assertEqual(audio_device.validate_policy(policy(outputs=outputs))['outputs'], outputs)

    def test_invalid_policies(self):
        identity = policy()['identity']
        bad = [policy(serial=v) for v in NOT_STRINGS + ['', '<SERIAL>', 'CHANGEME', 'A"B', 'x' * 33]]
        bad += [policy(extra=1), policy(outputs=[3, 4, 6]), policy(version=3), policy(device_uid=1002.0),
                policy(device_gid=True), policy(identity=dict(identity, product='0000')),
                policy(identity=dict(identity, pcm=False)), policy(identity=dict(identity, alsa_card='Other')),
                policy(identity=dict(identity, model='UMC1820')), policy(identity={'serial': SERIAL}),
                policy(capabilities={'channels': 12, 'format': 'S24_3LE', 'samplerate': 48000.0}),
                policy(outputs=[3.0, 4.0]), [], None]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                audio_device.validate_policy(value)

    def test_load_policy_ownership_and_strict_json(self):
        root_owned = types.SimpleNamespace(st_mode=stat.S_IFREG | 0o444, st_uid=0, st_size=256)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'policy.json'
            path.write_text(json.dumps(policy()))
            with patch.object(Path, 'lstat', return_value=root_owned):
                self.assertEqual(audio_device.load_policy(path)['identity']['serial'], SERIAL)
                path.write_text('{"version": 1, "version": 1}')
                self.assertRaises(ValueError, audio_device.load_policy, path)
            for info in (types.SimpleNamespace(st_mode=stat.S_IFREG | 0o666, st_uid=0, st_size=256),
                         types.SimpleNamespace(st_mode=stat.S_IFREG | 0o444, st_uid=1000, st_size=256)):
                with patch.object(Path, 'lstat', return_value=info):
                    self.assertRaises(PermissionError, audio_device.load_policy, path)

    def test_committed_policy_files_are_templates(self):
        for name in ('config/audio-device-policy.json', 'config/audio-device-policy.example.json'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'identity.serial'):
                audio_device.validate_policy(hc.strict_json((ROOT / name).read_text()))

    def test_inventory_needs_validated_expected_identity(self):
        expected = audio_device.identity(SERIAL)
        value = {'identity': dict(expected), 'capabilities': dict(audio_device.CAPABILITIES), 'nodes': {}}
        self.assertEqual(audio_device.validate_inventory(value, expected), value)
        for wrong in (None, {}, dict(expected, serial='<SERIAL>'), dict(expected, extra=1),
                      dict(expected, vendor='0000'), {'serial': SERIAL}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                audio_device.validate_inventory(value, wrong)
        with self.assertRaises(ValueError):
            audio_device.validate_inventory(value, audio_device.identity('OTHERSYNTH02'))

    def test_boot_preflight_loads_policy_before_any_device_metadata(self):
        with patch.object(audio_device, 'load_policy', side_effect=ValueError('exact reviewed UMC policy required')), \
                patch.object(audio_device, 'inventory', side_effect=AssertionError('must not inspect devices')):
            with self.assertRaises(ValueError):
                audio_device.device_environment()
        with patch.object(audio_device, 'load_policy', return_value=policy()) as loaded, \
                patch.object(audio_device, 'inventory', return_value={'card': 3}), \
                patch.object(audio_device, 'validate_inventory') as checked:
            self.assertEqual(audio_device.device_environment()['GARAGE_AUDIO_PCM_NODE'], '/dev/snd/pcmC3D0p')
        loaded.assert_called_once_with(audio_device.HOST_POLICY)
        self.assertEqual(checked.call_args.args[1], audio_device.identity(SERIAL))

    def test_lease_revokes_when_policy_identity_changes(self):
        lease = object.__new__(audio_device.DeviceLease)
        lease.policy, lease.identity, lease.binding = Path('/synthetic'), audio_device.identity(SERIAL), 'b'
        with patch.object(audio_device, 'load_policy', return_value=policy(serial='OTHERSYNTH02')), \
                patch.object(audio_device, 'inventory', side_effect=AssertionError('identity first')):
            with self.assertRaisesRegex(ValueError, 'policy identity changed'):
                lease.verify()


# The rule text HEAD generated, with a synthetic serial: generation must stay byte-identical.
HEAD_RULE = (
    '# Garage Docker candidate; exact UMC playback/control only, never capture/default DAC.\n'
    'SUBSYSTEM=="sound", KERNEL=="pcmC*D0p", ATTRS{idVendor}=="1397", ATTRS{idProduct}=="0514", '
    'ATTRS{serial}=="SYNTHETIC0001", OWNER:="1002", GROUP:="1003", MODE:="0600", TAG-="uaccess"\n'
    'SUBSYSTEM=="sound", KERNEL=="controlC*", ATTRS{idVendor}=="1397", ATTRS{idProduct}=="0514", '
    'ATTRS{serial}=="SYNTHETIC0001", OWNER:="1002", GROUP:="1003", MODE:="0600", TAG-="uaccess"\n')
HEAD_POLICY = ('{"version": 1, "identity": {"vendor": "1397", "product": "0514", "serial": "SYNTHETIC0001", '
               '"alsa_card": "UMC1820", "pcm": 0}, "capabilities": {"channels": 12, "format": "S24_3LE", '
               '"samplerate": 48000}, "device_uid": 1002, "device_gid": 1003, "outputs": [3, 4]}')


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.script = runpy.run_path(str(ROOT / 'scripts/bootstrap-container-audio.py'))

    def test_udev_rule_byte_identical_for_same_serial(self):
        self.assertEqual(self.script['rule'](audio_device.identity(SERIAL)), HEAD_RULE)
        written = {'version': 1, 'identity': audio_device.identity(SERIAL), 'capabilities': audio_device.CAPABILITIES,
                   'device_uid': 1002, 'device_gid': 1003, 'outputs': audio_device.STEREO_OUTPUTS}
        self.assertEqual(json.dumps(written), HEAD_POLICY)

    def test_sysusers_names_the_control_group_and_the_dac_user(self):
        lines = self.script['SYSUSER'].splitlines()
        self.assertIn('g garage-control 1003', lines)
        self.assertEqual(len([line for line in lines if line.startswith('u garage-dac 1002:1002 ')]), 1)
        self.assertEqual(len([line for line in lines if line and not line.startswith('#')]), 2)

    def test_rule_refuses_injection(self):
        for serial in ('X", MODE="0666', 'X*', 'X?', '<SERIAL>', ''):
            with self.subTest(serial=serial), self.assertRaises(ValueError):
                self.script['rule']({'serial': serial})

    def test_serial_source_is_required_and_validated_before_inventory(self):
        main = self.script['main']
        with patch.object(sys, 'argv', ['bootstrap']), patch('sys.stderr'):
            with self.assertRaises(SystemExit):
                main()
        with patch.object(sys, 'argv', ['bootstrap', '--serial', SERIAL, '--policy', '/x']), patch('sys.stderr'):
            with self.assertRaises(SystemExit):
                main()
        # Patch inventory so the order is proven, not inferred from the sandbox lacking devices.
        no_inventory = patch.dict(main.__globals__, inventory=lambda **_: self.fail('inventory before serial validation'))
        for serial in ('<SERIAL>', 'CHANGEME', 'A"B'):
            with self.subTest(serial=serial), patch.object(sys, 'argv', ['bootstrap', '--serial', serial]), no_inventory:
                with self.assertRaisesRegex(ValueError, 'identity.serial'):
                    main()
        reached = []
        with patch.object(sys, 'argv', ['bootstrap', '--serial', SERIAL]), \
                patch.dict(main.__globals__, inventory=lambda **_: reached.append(1) or self.fail('stop')):
            with self.assertRaises(AssertionError):
                main()
        self.assertEqual(reached, [1])


class CarrierTests(unittest.TestCase):
    def test_link_validated_before_any_container_or_link(self):
        carrier = object.__new__(network.Carrier)
        with patch.object(network, 'docker', side_effect=AssertionError('no container before validation')), \
                patch.object(network, 'run', side_effect=AssertionError('no ip command before validation')):
            for link in (('lo', MAC), ('ga-lan', MAC), (NIC, '01:00:5e:00:00:01'), (NIC, None), (None, MAC),
                         ('<PARENT_INTERFACE>', MAC), (NIC, '<CARRIER_MAC>')):
                with self.subTest(link=link), self.assertRaises(ValueError):
                    carrier.start('/nonexistent-hook', link, IMAGE)
        self.assertFalse(hasattr(network, 'MAC'))

    def test_no_built_in_image(self):
        self.assertFalse(hasattr(network, 'IMAGE'))
        self.assertIsNone(network.Carrier.image)
        self.assertIsNone(re.search(r'[0-9a-f]{64}', (ROOT / 'garage_audio/audio_network.py').read_text()))

    def test_missing_or_invalid_image_refused_before_docker(self):
        carrier = object.__new__(network.Carrier)
        carrier.id, carrier.name, carrier.generation = 'carrier-id', 'fixture', 'fixture'
        with patch.object(network, 'docker', side_effect=AssertionError('no docker without an image')), \
                patch.object(network, 'run', side_effect=AssertionError('no ip command without an image')):
            for call in (lambda: carrier.own('carrier', ['true']), lambda: carrier.add('worker', ['true']),
                         lambda: carrier.app('network'), lambda: carrier.start('/nonexistent-hook', (NIC, MAC))):
                with self.assertRaisesRegex(ValueError, '^carrier image required$'):
                    call()
            for image in ('garage/audio:latest', 'sha256:' + '0' * 64):
                with self.subTest(image=image), self.assertRaisesRegex(ValueError, '^carrier_image: '):
                    carrier.start('/nonexistent-hook', (NIC, MAC), image)

    def start(self, image, inspected):
        carrier = object.__new__(network.Carrier)
        carrier.name, carrier.generation, carrier.id = 'fixture', 'fixture', None
        calls = []

        def docker(*args, **_):
            calls.append(args)
            if args[:2] == ('image', 'inspect'):
                if isinstance(inspected, Exception):
                    raise inspected
                return inspected
            raise StopIteration('reached ' + args[0])
        with tempfile.TemporaryDirectory() as directory:
            hook = Path(directory) / 'hook'
            hook.write_text('')
            hook.chmod(0o700)
            with patch.object(network, 'docker', side_effect=docker), \
                    patch.object(network, 'run', side_effect=AssertionError('no ip command')):
                try:
                    carrier.start(hook, (NIC, MAC), image)
                except Exception as error:
                    return error, calls
        self.fail('start returned')

    def test_absent_image_refused_before_any_container(self):
        absent = subprocess.CalledProcessError(1, ['docker', 'image', 'inspect'])
        for image, inspected in ((IMAGE, absent), (REGISTRY_IMAGE, absent), (IMAGE, '\n'),
                                 (IMAGE, 'sha256:' + 'e' * 64 + '\n')):
            with self.subTest(image=image, inspected=str(inspected)):
                error, calls = self.start(image, inspected)
                self.assertIs(type(error), PermissionError)
                self.assertIn('carrier image not present locally', str(error))
                self.assertNotIn(image, str(error))
                self.assertEqual(calls, [('image', 'inspect', '--format', '{{.Id}}', image)])

    def test_present_image_is_inspected_then_created(self):
        # A registry reference resolves to a different local ID; only a local ID must match exactly.
        for image, inspected in ((IMAGE, IMAGE + '\n'), (REGISTRY_IMAGE, IMAGE + '\n')):
            with self.subTest(image=image):
                error, calls = self.start(image, inspected)
                self.assertEqual(str(error), 'reached create')
                self.assertEqual([call[0] for call in calls], ['image', 'create'])
                self.assertIn(image, calls[1])


class LifecycleUnitTests(unittest.TestCase):
    UNIT = 'config/system/garage-audio-network.service'
    ADMISSION = 'config/system/garage-ma-enrollment-admission.service'

    def settings(self, name):
        return [line for line in (ROOT / name).read_text().splitlines() if line and not line.startswith('#')]

    def test_base_unit_never_restarts_and_the_drop_in_retries_only_tempfail(self):
        base = [line for line in self.settings(self.UNIT) if line.startswith('Restart')]
        self.assertEqual(base, ['Restart=no'])
        self.assertNotIn('Restart=on-failure', (ROOT / self.UNIT).read_text())
        drop_in = [line for line in self.settings(self.UNIT + '.d-recovery.conf') if line.startswith('Restart')]
        self.assertEqual(drop_in, ['RestartForceExitStatus=75', 'RestartSec=60'])

    def test_enrollment_admission_unit_is_a_started_on_demand_oneshot(self):
        settings = self.settings(self.ADMISSION)
        for line in ('Type=oneshot', 'Restart=no', 'WorkingDirectory=@BOOTSTRAP@',
                     'AssertPathExists=/etc/garage-audio/ma-enrollment/network-endpoint.json'):
            self.assertIn(line, settings)
        self.assertNotIn('[Install]', settings)
        self.assertNotIn('RemainAfterExit=yes', settings)
        self.assertIn(f"'{Path(self.ADMISSION).name}'", (ROOT / 'scripts/audio-lifecycle.py').read_text())

    def test_enrollment_admission_unit_is_tracked(self):
        if not (ROOT / '.git').exists():
            self.skipTest('not a git checkout')
        done = subprocess.run(['git', 'ls-files', '--error-unmatch', self.ADMISSION], cwd=ROOT,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)


class EnrollmentTests(unittest.TestCase):
    def test_daemon_root_validated_before_filesystem(self):
        from garage_audio import ma_enrollment_installer as daemon
        self.assertFalse(hasattr(daemon, 'ROOT'))
        with patch.object(daemon, 'anchored', side_effect=AssertionError('no filesystem access')):
            for root in ('/srv/x', INSTALL + '/state/other', 'state/ma-enrollment', None):
                with self.subTest(root=root), self.assertRaises(ValueError):
                    daemon.Installer(root)

    def test_unit_substitution_from_one_value(self):
        script = runpy.run_path(str(ROOT / 'scripts/install-ma-enrollment.py'))
        self.assertIn('garage_audio/host_config.py', script['FILES'])
        template = (ROOT / 'config/system/garage-ma-enrollment.service').read_bytes()
        enrollment = INSTALL + '/state/ma-enrollment'
        unit = script['render_unit'](template, Path('/usr/local/libexec/garage-ma-enrollment/' + 'c' * 64), enrollment).decode()
        self.assertNotIn('@', unit)
        self.assertIn('ReadWritePaths=/run/garage-ma-enrollment ' + enrollment + '\n', unit)
        self.assertIn('--root ' + enrollment + '\n', unit)
        for bad in ('/srv/x', enrollment + ' /etc', enrollment + '\nExecStartPre=/bin/sh'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                script['render_unit'](template, Path('/b'), bad)
        with self.assertRaises(PermissionError):
            script['render_unit'](template.replace(b'@ENROLLMENT_ROOT@', b'/srv/fixed'), Path('/b'), enrollment)



class EnrollmentInstallerOrderTests(unittest.TestCase):
    """install-ma-enrollment.main: pins, inventory digests and the rendered unit all precede
    the first write (M2, L3); a failure leaves nothing behind. Every side effect is mocked."""
    RELEASE = '/synthetic-release'
    INVENTORY = '/synthetic-inventory.json'

    def setUp(self):
        self.main = runpy.run_path(str(ROOT / 'scripts/install-ma-enrollment.py'))['main']
        self.g = self.main.__globals__
        self.data = {name: (ROOT / name).read_bytes() for name in self.g['FILES']}
        self.data[self.g['UNIT']] = (ROOT / self.g['UNIT']).read_bytes()
        self.data[self.g['TMPFILES']] = (ROOT / self.g['TMPFILES']).read_bytes()
        self.events = []

    def run_main(self, data, pins=None):
        inventory = {name: hashlib.sha256(value).hexdigest() for name, value in data.items()}
        raw = json.dumps(inventory, sort_keys=True).encode()

        def read_root(path, private=False):
            self.events.append('read')
            if str(path) == self.INVENTORY:
                return raw
            return data[str(Path(path).relative_to(self.RELEASE))]

        def side_effect(*args, **kwargs):
            self.events.append('write')
            raise RuntimeError('side effect reached')
        render = self.g['render_unit']

        def recorded_render(*args):
            self.events.append('render')
            return render(*args)
        load = patch.object(hc, 'load_boot_pins', return_value=pins or hc.boot_pins(boot_config())) \
            if not isinstance(pins, Exception) else patch.object(hc, 'load_boot_pins', side_effect=pins)
        argv = ['install-ma-enrollment', '--release', self.RELEASE, '--inventory', self.INVENTORY,
                '--expected-digest', hashlib.sha256(raw).hexdigest()]
        with patch.object(sys, 'argv', argv), patch.object(self.g['os'], 'geteuid', return_value=0), \
                patch.object(self.g['os'], 'umask', return_value=0o022), load, \
                patch.object(Path, 'exists', return_value=False), patch.object(Path, 'is_symlink', return_value=False), \
                patch.dict(self.g, read_root=read_root, directory=side_effect, write_new=side_effect,
                           render_unit=recorded_render):
            self.main()

    def test_valid_inputs_render_before_first_write(self):
        with self.assertRaisesRegex(RuntimeError, 'side effect reached'):
            self.run_main(self.data)
        self.assertEqual(self.events[-2:], ['render', 'write'])
        self.assertEqual(self.events.count('write'), 1)

    def test_bad_template_leaves_nothing_written(self):
        unit = self.g['UNIT']
        for template in (self.data[unit].replace(b'@ENROLLMENT_ROOT@', b'/srv/fixed'),
                         self.data[unit] + b'# @LEFTOVER_TOKEN@\n',
                         self.data[unit].replace(b'@BOOTSTRAP@', b'/b')):
            self.events = []
            with self.subTest(template=template[-40:]), self.assertRaisesRegex(PermissionError, 'unit template incomplete'):
                self.run_main(dict(self.data, **{unit: template}))
            self.assertNotIn('write', self.events)
            self.assertIn('render', self.events)

    def test_host_config_must_match_inventory(self):
        name = 'garage_audio/host_config.py'
        with self.assertRaisesRegex(PermissionError, 'installer host_config differs'):
            self.run_main(dict(self.data, **{name: self.data[name] + b'# altered\n'}))
        self.assertNotIn('write', self.events)
        self.assertNotIn('render', self.events)

    def test_pins_loaded_before_any_read_or_write(self):
        for error in (PermissionError('private root boot configuration required'),
                      ValueError('install_root: placeholder path component; set the real path')):
            self.events = []
            with self.subTest(error=error), self.assertRaises(type(error)):
                self.run_main(self.data, pins=error)
            self.assertEqual(self.events, [])

    def test_bootstrap_inventory_generator_matches_installer(self):
        # dashboard-cached-context needs Docker metadata to run, so read its name list statically.
        tree = ast.parse((ROOT / 'scripts/dashboard-cached-context').read_text())
        comps, extras = [], []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == 'bootstrap_names' for t in node.targets):
                comps.append(node.value)
            if isinstance(node, ast.AugAssign) and getattr(node.target, 'id', None) == 'bootstrap_names':
                extras.append(ast.literal_eval(node.value))
        self.assertEqual((len(comps), len(extras)), (1, 1))
        comp = comps[0]
        self.assertIsInstance(comp, ast.ListComp)
        prefix = ast.literal_eval(comp.elt.left)
        names = {prefix + n for n in ast.literal_eval(comp.generators[0].iter)}
        self.assertEqual(names, self.g['FILES'])
        self.assertEqual(set(extras[0]), {self.g['UNIT'], self.g['TMPFILES']})


class DevicePolicyPreflightTests(unittest.TestCase):
    """audio_boot.load_config validates a present device policy before any carrier side effect (M1)."""

    def load(self, policy_path, load_policy, docker_allowed=True):
        calls = []

        def docker(*args):
            if not docker_allowed:
                raise AssertionError('docker image inspection before policy preflight')
            calls.append('docker')
            return args[-1] + '\n'
        with patch.object(audio_boot.host_config, 'read_boot_config', return_value=boot_config()), \
                patch.object(audio_device, 'HOST_POLICY', policy_path), \
                patch.object(audio_device, 'load_policy', side_effect=lambda p: (calls.append('policy'), load_policy(p))[1]), \
                patch.object(audio_boot, 'docker', side_effect=docker), \
                patch.object(audio_boot, 'frozen_file', side_effect=lambda item: item['path']):
            return audio_boot.load_config(), calls

    def test_invalid_policy_refused_before_docker(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'docker-device.json'
            path.write_text('{}')
            for error in (ValueError('identity.serial: placeholder value; set the real USB serial of this interface'),
                          PermissionError('immutable root-owned device policy required')):
                with self.subTest(error=error), self.assertRaises(type(error)):
                    self.load(path, lambda p: (_ for _ in ()).throw(error), docker_allowed=False)

    def test_dangling_symlink_policy_still_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'docker-device.json'
            path.symlink_to(Path(directory) / 'missing.json')
            with self.assertRaises(PermissionError):
                self.load(path, audio_device.load_policy, docker_allowed=False)

    def test_valid_policy_checked_first_and_missing_policy_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'docker-device.json'
            path.write_text(json.dumps(policy()))
            config, calls = self.load(path, lambda p: policy())
            self.assertEqual(calls[0], 'policy')
            self.assertEqual(calls.count('policy'), 1)
            self.assertEqual(config['install_root'], INSTALL)
            # Standby host: no policy file at all is not an error here; hardware mode re-checks later.
            config, calls = self.load(Path(directory) / 'absent.json', lambda p: self.fail('no policy to load'))
            self.assertNotIn('policy', calls)

    def test_main_refuses_before_carrier_start(self):
        carrier = types.SimpleNamespace(start=lambda *a: self.fail('Carrier.start before policy preflight'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'docker-device.json'
            path.write_text('{}')
            with patch.object(audio_boot.host_config, 'read_boot_config', return_value=boot_config()), \
                    patch.object(audio_device, 'HOST_POLICY', path), \
                    patch.object(audio_device, 'load_policy', side_effect=ValueError('identity.serial: required')), \
                    patch.object(audio_boot, 'docker', side_effect=AssertionError('docker before policy')), \
                    patch.object(audio_boot, 'Carrier', side_effect=lambda *a: carrier) as made, \
                    patch.object(audio_boot.signal, 'signal'):
                with self.assertRaisesRegex(ValueError, 'identity.serial'):
                    audio_boot.main()
            made.assert_not_called()

    def test_lifecycle_loads_config_before_each_generation(self):
        source = (ROOT / 'scripts/audio-lifecycle.py').read_text()
        self.assertIn('generation(load_config(),', source)
        self.assertIn('from garage_audio.audio_boot import Boot,load_config', source)


class PackagingPinTests(unittest.TestCase):
    def test_stage_requires_host_config(self):
        loader = importlib.machinery.SourceFileLoader('dashboard_stage_pins', str(ROOT / 'scripts/dashboard-stage'))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        stage = importlib.util.module_from_spec(spec)
        loader.exec_module(stage)
        self.assertIn('garage_audio/host_config.py', stage.STACK_REQUIRED)
        self.assertIn('garage_audio/audio_device.py', stage.STACK_REQUIRED)

    def test_source_overlay_mounts_host_config_with_device_module(self):
        text = (ROOT / 'tests/compose.audio-source.yaml').read_text()
        for name in ('audio_device', 'host_config'):
            self.assertIn(f'./garage_audio/{name}.py:/app/garage_audio/{name}.py:ro', text)

class MaReferenceTests(unittest.TestCase):
    def test_scope_from_boot_pins_and_fails_closed(self):
        from garage_audio import ma_reference
        scope = ma_reference.production_scope(hc.boot_pins(boot_config()))
        self.assertEqual((scope['directory'], scope['data']), (INSTALL, INSTALL + '/state/ma'))
        with patch.object(ma_reference, 'load_boot_pins', side_effect=PermissionError('private root boot configuration required')):
            with self.assertRaises(PermissionError):
                ma_reference.production_scope()


class ContainerOomProtectionTests(unittest.TestCase):
    """Containers of future generations are biased away from the kernel OOM killer, never exempt."""
    VALUE = network.CONTAINER_OOM_SCORE_ADJ

    def blocks(self, filename):
        blocks, name = {}, None
        for line in (ROOT / filename).read_text().splitlines():
            if line.startswith('  ') and not line.startswith('   ') and line.rstrip().endswith(':'):
                name = line.strip()[:-1]
                blocks[name] = []
            elif not line.startswith(' '):
                name = None
            elif name:
                blocks[name].append(line.split(' #')[0].rstrip())
        return blocks

    def test_value_is_strong_but_not_exempt(self):
        self.assertEqual(self.VALUE, -800)
        self.assertGreater(self.VALUE, -1000)

    def test_carrier_create_argv_keeps_every_security_option(self):
        carrier = network.Carrier.__new__(network.Carrier)
        carrier.name, carrier.generation = 'gaudio-net-fixture', 'fixture'
        calls = []
        with patch.object(network, 'docker', side_effect=lambda *argv, **_: calls.append(argv) or 'identity\n'):
            self.assertEqual(carrier.own('carrier', ['sleep', 'infinity'], image=IMAGE), 'identity')
        self.assertEqual(calls, [(
            'create', '--name', 'gaudio-net-fixture-carrier', '--label', 'garage.audio.generation=fixture',
            '--network', 'none', '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--pids-limit', '96', '--oom-score-adj', '-800', '--entrypoint', 'sleep', IMAGE, 'infinity')])
        for forbidden in ('--privileged', '--cap-add', '--user', '--pid', '--oom-kill-disable'):
            self.assertNotIn(forbidden, calls[0])

    def test_every_lifecycle_role_has_the_compose_key(self):
        line = f'    oom_score_adj: {self.VALUE}'
        overlay = self.blocks('compose.audio-network.yaml')
        for role in ('music-assistant', 'audio-transport', 'audio-device', 'dashboard'):
            self.assertEqual(overlay[role].count(line), 1, role)
        self.assertEqual(self.blocks('compose.audio-boot.yaml')['audio-observer'].count(line), 1)
        covered = {'music-assistant', 'audio-transport', 'audio-device', 'dashboard', 'audio-observer'}
        self.assertEqual(covered, set(audio_boot.ROLES))

    def test_overlays_do_not_weaken_isolation(self):
        for filename in ('compose.audio-network.yaml', 'compose.audio-boot.yaml'):
            text = (ROOT / filename).read_text()
            for forbidden in ('privileged: true', 'cap_add', 'oom_kill_disable', 'pid: host', 'network_mode: host'):
                self.assertNotIn(forbidden, text, filename)

    def test_example_drop_in_protects_but_never_exempts_the_owner(self):
        name = 'config/system/garage-audio-network.service.d-resource-protection.conf.example'
        settings = [line for line in (ROOT / name).read_text().splitlines() if line and not line.startswith('#')]
        self.assertIn('OOMScoreAdjust=-900', settings)
        self.assertIn('ManagedOOMPreference=avoid', settings)
        self.assertFalse([line for line in settings if line.startswith(('Restart', 'ExecStart', 'OOMPolicy'))])


class ManifestGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.gen = runpy.run_path(str(ROOT / 'scripts/gen-audio-boot-inputs.py'))

    def test_committed_manifest_matches_tree(self):
        self.assertEqual(self.gen['differences'](), [])
        self.assertEqual(self.gen['render'](), (ROOT / self.gen['MANIFEST']).read_bytes())

    def test_check_detects_stale_and_write_format(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'config').mkdir()
            (root / 'a.txt').write_text('one\n')
            header = {'schema': 1, 'kind': 'k', 'base_audio_image': 'sha256:' + '1' * 64,
                      'base_ma_image': 'sha256:' + '2' * 64}
            files = {'a.txt': hashlib.sha256(b'one\n').hexdigest()}
            (root / 'config/audio-boot-inputs.json').write_text(json.dumps({**header, 'files': files}, indent=2) + '\n')
            self.assertEqual(self.gen['differences'](root, ('a.txt',)), [])
            (root / 'a.txt').write_text('two\n')
            self.assertEqual(self.gen['differences'](root, ('a.txt',)), ['a.txt'])
            self.assertEqual(self.gen['render'](root, ('a.txt',)), self.gen['render'](root, ('a.txt',)))
            self.assertTrue(self.gen['render'](root, ('a.txt',)).endswith(b'}\n'))
            with self.assertRaises(SystemExit):
                self.gen['render'](root, ('missing.txt',))

    def test_network_helper_copies_every_imported_module(self):
        text = (ROOT / 'scripts/install-audio-network.py').read_text()
        for module in ('audio_boot', 'audio_network', 'audio_receiver', 'audio_device', 'audio_recovery', 'host_config'):
            self.assertIn(f"'garage_audio/{module}.py'", text)
            self.assertIn(f'garage_audio/{module}.py', self.gen['FILES'])


class CheckHostConfigTests(unittest.TestCase):
    def run_check(self, *args):
        return subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/check-host-config'), *args],
                              capture_output=True, text=True, timeout=60, cwd=ROOT)

    def test_templates_fail_and_synthetic_values_pass_without_echo(self):
        done = self.run_check('--boot-config', 'config/audio-boot.example.json',
                              '--device-policy', 'config/audio-device-policy.json')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stdout.count('FAIL'), 2)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'boot.json').write_text(json.dumps(boot_config()))
            (root / 'policy.json').write_text(json.dumps(policy()))
            (root / '.env').write_text(f'GARAGE_MA_STATE_DIR={INSTALL}/state/ma\n'
                                       f'GARAGE_MA_ENROLLMENT_DIR="{INSTALL}/state/ma-enrollment"\n')
            done = self.run_check('--boot-config', str(root / 'boot.json'), '--device-policy', str(root / 'policy.json'),
                                  '--env', str(root / '.env'))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            for value in (SERIAL, MAC, NIC, INSTALL, IMAGE):
                self.assertNotIn(value, done.stdout + done.stderr)
            self.assertIn('carrier_image pinned by local image ID, ma_enrollment disabled', done.stdout)
            (root / '.env').write_text('GARAGE_MA_STATE_DIR=/srv/elsewhere/state/ma\n')
            done = self.run_check('--boot-config', str(root / 'boot.json'), '--env', str(root / '.env'))
            self.assertEqual(done.returncode, 1)
            self.assertIn('GARAGE_MA_STATE_DIR must equal install_root', done.stdout)
            (root / 'boot.json').write_text(json.dumps(boot_config(carrier_mac='01:00:5e:00:00:01')))
            done = self.run_check('--boot-config', str(root / 'boot.json'))
            self.assertEqual(done.returncode, 1)
            self.assertIn('carrier_mac', done.stdout)
            self.assertNotIn('01:00:5e', done.stdout)

    def test_tuning_policy_example_passes_and_bad_policy_fails_without_echo(self):
        done = self.run_check('--tuning', 'config/audio-tuning.example.json')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('hardware_apply disabled, measurement disabled', done.stdout)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            value = json.loads((ROOT / 'config/audio-tuning.example.json').read_text())
            value['measurement_max_dbfs'] = -3.25
            (root / 'tuning.json').write_text(json.dumps(value))
            (root / 'policy.json').write_text(json.dumps(policy()))
            done = self.run_check('--device-policy', str(root / 'policy.json'), '--tuning', str(root / 'tuning.json'))
            self.assertEqual(done.returncode, 1)
            self.assertIn('ok   device policy', done.stdout)
            self.assertIn('FAIL tuning policy', done.stdout)
            self.assertIn('measurement_max_dbfs', done.stdout)
            self.assertNotIn('3.25', done.stdout)
            value = dict(value, measurement_max_dbfs=-18.0, typo=True)
            (root / 'tuning.json').write_text(json.dumps(value))
            done = self.run_check('--tuning', str(root / 'tuning.json'))
            self.assertEqual(done.returncode, 1)
            self.assertIn('unknown key', done.stdout)
        self.assertEqual(self.run_check().returncode, 2)


class MaEndpointTests(unittest.TestCase):
    """Enrollment MA endpoint: compose name or a literal RFC1918 IPv4, exact form only."""
    VALID = ('http://music-assistant:8095', 'http://10.0.0.5:8095', 'http://10.255.255.254:8095',
             'http://172.16.0.1:8095', 'http://172.31.255.1:8095', 'http://192.168.0.10:8095',
             'http://192.168.1.2:8095', 'http://192.168.250.40:8095')
    INVALID = (
        'http://127.0.0.1:8095', 'http://169.254.1.1:8095',          # loopback, link-local
        'http://8.8.8.8:8095', 'http://172.32.0.1:8095', 'http://172.15.255.1:8095',  # public
        'http://100.64.0.1:8095', 'http://0.0.0.0:8095', 'http://192.169.0.1:8095',
        'http://localhost:8095', 'http://example.com:8095', 'http://music-assistant.lan:8095',  # hostnames
        'http://192.168.01.2:8095', 'http://010.0.0.1:8095', 'http://192.168.1.002:8095',  # leading zeros
        'http://192.168.1.256:8095', 'http://192.168.1:8095', 'http://192.168.1.2.3:8095',
        'http://192.168.1.2:8095/', 'http://192.168.1.2:8095/api', 'http://music-assistant:8095/',  # path
        'http://user@192.168.1.2:8095', 'http://u:p@music-assistant:8095',  # userinfo
        'http://192.168.1.2:8096', 'http://192.168.1.2', 'https://192.168.1.2:8095',
        'http://192.168.1.2:8095?x=1', 'http://192.168.1.2:8095#f', 'http://192.168.1.2:8095\n',
        ' http://192.168.1.2:8095', 'HTTP://192.168.1.2:8095', 'http://MUSIC-ASSISTANT:8095',
        'http://[fd00::1]:8095', 'http://0x0a.0.0.1:8095', '', None, 8095, b'http://10.0.0.5:8095',
    )

    def test_valid(self):
        for value in self.VALID:
            with self.subTest(value=value):
                self.assertEqual(hc.validate_ma_endpoint(value), value)

    def test_invalid(self):
        for value in self.INVALID:
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as caught:
                    hc.validate_ma_endpoint(value)
                if isinstance(value, str) and value:
                    self.assertNotIn(value.strip(), str(caught.exception))

    def test_consumers_use_shared_validator(self):
        for name in ('ma_enrollment_installer.py', 'ma_enrollment_admission.py'):
            source = (ROOT / 'garage_audio' / name).read_text()
            self.assertIn('validate_ma_endpoint(', source, name)
            self.assertNotIn(':8095', source.replace('validate_ma_endpoint', ''), name)

    def test_installer_serve_refuses_before_side_effects(self):
        from garage_audio import ma_enrollment_installer as installer
        config = {'ma_endpoint': 'http://127.0.0.1:8095', 'admission': {}}
        with patch.object(installer.os, 'geteuid', return_value=0), \
                patch.object(installer, 'anchored', side_effect=AssertionError('touched disk')):
            with self.assertRaisesRegex(ValueError, 'fixed MA endpoint required'):
                installer.serve(config, INSTALL + '/state/ma-enrollment')


if __name__ == '__main__':
    unittest.main()
