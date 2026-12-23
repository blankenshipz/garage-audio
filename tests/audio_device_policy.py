"""Ordinary USB DACs: policy version 2, USB descriptors, bindings and every policy consumer.

Standard library only. Every device is a synthetic sysfs/procfs tree; nothing is opened.
"""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import stat
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from garage_audio import (audio_boot, audio_config, audio_container, audio_device, audio_measure, audio_public,
                          audio_zero_check, hardware, host_config as hc, measurement_correction as correction)
from garage_audio.audio_device import DeviceUnavailable, inventory, playback_altsets, validate_policy

ROOT = Path(__file__).resolve().parents[1]
UMC_ALSA = 'hw:CARD=UMC1820,DEV=0'
# sha256 of the JSON graph that the code before policy version 2 (commit 55f8f80) built for the
# default UMC1820 configurations. A change here changes what existing installations play.
UMC_GOLDEN = {(3, 4): '61758e2761d98fecd24d8837126bf291b4d3540b850280a41b5375d9858a1224',
              (3, 4, 5): '95bc87c15473cfa520f0b949f846bea6c4d7386cb42b2af53afa8e220ae4ce53'}
DAC = {'vendor': '30be', 'product': '0101', 'alsa_card': 'DAC', 'pcm': 0}


def altset(number, formats, channels, rates, interface=1):
    return (f'  Interface {interface}\n    Altset {number}\n    Format: {formats}\n    Channels: {channels}\n'
            f'    Endpoint: 0x01 (1 OUT) (ASYNC)\n    Rates: {rates}\n    Bits: 24\n    Channel map: FL FR\n')


HEAD = 'Synthetic DAC at usb-0000:00:14.0-2.3, high speed : USB Audio\n\n'
RATES = '44100, 48000, 96000'
PLAYBACK_ONLY = HEAD + 'Playback:\n  Status: Stop\n' + altset(1, 'S32_LE', 2, RATES)
MANY = (HEAD + 'Playback:\n  Status: Running\n    Interface = 1\n    Altset = 2\n    Momentary freq = 48000 Hz (0x6.0000)\n'
        + altset(1, 'S16_LE', 2, RATES) + altset(2, 'S24_3LE', 2, RATES) + altset(3, 'SPECIAL DSD_U32_BE', 2, '352800')
        + altset(4, 'S32_LE', 8, '48000 - 192000 (continuous)')
        + '\nCapture:\n  Status: Stop\n' + altset(1, 'FLOAT_LE', 6, RATES, 2))
UMC = HEAD + 'Playback:\n  Status: Stop\n' + altset(1, 'S24_3LE', 12, RATES) + '\nCapture:\n' + altset(1, 'S24_3LE', 18, RATES, 2)


def policy(binding=None, serial='AB-12.c:3_d', channels=2, fmt='S32_LE', rate=48000, outputs=(1, 2), **changes):
    identity = {**DAC, **({'serial': serial} if binding is None else {'binding': binding})}
    return {'version': 2, 'identity': identity,
            'capabilities': {'channels': channels, 'format': fmt, 'samplerate': rate},
            'device_uid': 1002, 'device_gid': 1003, 'outputs': list(outputs), **changes}


BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 2500},
         'outputs': {'high_left': 1, 'high_right': 2, 'low_left': 3, 'low_right': 4}}


def four(layout, **changes):
    return policy(channels=8, outputs=(1, 2, 3, 4), layout=layout, **changes)


def port(path):
    return {'kind': 'usb-port', 'path': path}


class Tree(unittest.TestCase):
    """A synthetic /sys/class/sound, /proc/asound and /dev/snd."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        for name in ('sound', 'proc', 'nodes'):
            (self.root/name).mkdir()
        hub = self.root/'devices/usb1'
        self.descriptor(hub, '1d6b', '0002', 'HUBSERIAL1')
        self.hub = hub
        real, nodes = Path.lstat, self.root/'nodes'

        def lstat(path):
            info = real(path)
            if path.parent != nodes:
                return info
            return types.SimpleNamespace(st_mode=stat.S_IFCHR | 0o600, st_dev=1, st_ino=info.st_ino,
                                         st_rdev=os.makedev(116, 1), st_uid=1002, st_gid=1003)
        patcher = patch.object(Path, 'lstat', lstat)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def descriptor(path, vendor, product, serial):
        path.mkdir(parents=True)
        for key, value in (('idVendor', vendor), ('idProduct', product), ('serial', serial),
                           ('devnum', '4'), ('busnum', '1')):
            if value is not None:
                (path/key).write_text(value + '\n')

    def add(self, number=1, card='DAC', serial='AB-12.c:3_d', usb='1-2.3', vendor='30be', product='0101',
            stream=PLAYBACK_ONLY, pcm=0):
        device = self.hub/usb
        self.descriptor(device, vendor, product, serial)
        (device/(usb + ':1.0')).mkdir()
        entry = self.root/'sound'/f'card{number}'
        entry.mkdir()
        (entry/'id').write_text(card + '\n')
        (entry/'device').symlink_to(device/(usb + ':1.0'))
        (self.root/'proc'/f'card{number}').mkdir()
        (self.root/'proc'/f'card{number}'/f'stream{pcm}').write_text(stream)
        for name in (f'pcmC{number}D{pcm}p', f'controlC{number}'):
            (self.root/'nodes'/name).write_text('')
        return entry

    def paths(self):
        return {'sound': self.root/'sound', 'proc': self.root/'proc', 'nodes': self.root/'nodes'}

    def inventory(self, value=None):
        return inventory(policy=value, **self.paths())

    def admit(self, value):
        return audio_device.validate_inventory(self.inventory(value), value['identity'], self.root/'nodes', value)


class PolicySchemaTests(unittest.TestCase):
    def test_valid(self):
        for value in (policy(), policy(port('1-2.3')), policy({'kind': 'serial', 'value': 'X-1'}),
                      policy(profile_id='generic-usb-stereo'), policy(channels=32, outputs=(30, 31, 32)),
                      policy(rate=44100), policy(rate=192000, fmt='FLOAT_LE'), four('2.2'), four('bi-amp'),
                      policy(layout='2.0'), policy(channels=8, outputs=(1, 2, 3), layout='2.1')):
            with self.subTest(value=value):
                self.assertIs(validate_policy(value), value)

    def test_invalid(self):
        good = policy()
        bad = [dict(good, version=v) for v in (3, 2.0, True, '2', None)] \
            + [dict(good, extra=1), dict(good, profile_id=7), dict(good, profile_id='Not a slug')] \
            + [policy(channels=c) for c in (1, 33, 2.0, True, '2')] + [policy(rate=r) for r in (44099, 192001, 48000.0)] \
            + [policy(fmt=f) for f in ('S24_3_LE', 'DSD_U32_BE', None, ['S32_LE'])] \
            + [policy(outputs=o) for o in ((1,), (1, 1), (0, 1), (1, 3), (1, 2.0), ())] \
            + [policy(channels=8, outputs=(1, 2, 3, 4)), policy(channels=8, outputs=(1, 2, 3, 4, 5)),
               policy(channels=8, outputs=(1, 2, 3, 4, 5), layout='2.2'), dict(good, outputs='12')] \
            + [four(layout) for layout in ('2.0', '2.1', 'biamp', '', None, 2.2, ['2.2'], {})] \
            + [policy(layout=layout) for layout in ('2.1', '2.2', 'bi-amp', 'stereo', None)] \
            + [policy(channels=8, outputs=(1, 2, 3), layout='bi-amp')] \
            + [dict(good, **{key: v}) for key in ('device_uid', 'device_gid') for v in (0, -1, True, 1002.0, 2**32 - 1)] \
            + [policy(serial=s) for s in ('', 'A B', 'A"B', 'A*', 'CHANGEME', 'A' * 65, None)] \
            + [policy(b) for b in (port('1-2.'), port('usb1'), port('1-2/3'), port(12), {'kind': 'usb-port'},
                                   {'kind': 'any'}, {}, 'serial', {'kind': 'serial', 'value': 'X*'},
                                   {'kind': 'serial', 'value': 'X1', 'path': '1-1'})]
        for change in ({'vendor': '30BE'}, {'product': '1'}, {'alsa_card': 'a,DEV=1'}, {'pcm': True}, {'pcm': 32},
                       {'binding': port('1-1')}, {'model': 'x'}):
            bad.append(dict(good, identity={**good['identity'], **change}))
        bad.append(dict(good, identity=dict(DAC)))
        bad += [{key: item for key, item in good.items() if key != missing} for missing in good]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_policy(value)

    def test_four_outputs_need_a_declared_layout(self):
        with self.assertRaisesRegex(ValueError, r'layout: required with four outputs \(2.2 or bi-amp\)'):
            validate_policy(policy(channels=8, outputs=(1, 2, 3, 4)))
        v1 = {'version': 1, 'identity': audio_device.identity('SYNTHETIC0001'), 'capabilities': audio_device.CAPABILITIES,
              'device_uid': 1002, 'device_gid': 1003, 'outputs': [3, 4]}
        validate_policy(v1)
        for changed in (dict(v1, layout='2.0'), dict(v1, outputs=[3, 4, 5, 6]), dict(v1, outputs=[3, 4, 5, 6], layout='2.2')):
            with self.subTest(changed), self.assertRaisesRegex(ValueError, 'reviewed UMC policy'):
                validate_policy(changed)  # version 1 stays exactly as it was

    def test_udev_escaping(self):
        self.assertEqual(hc.escape_udev_value('AB-12.c:3_d'), 'AB-12.c:3_d')
        self.assertEqual(hc.escape_udev_value('a*b?c[d]'), 'a[*]b[?]c[[]d]')
        for value in ('', 'a"b', 'a\\b', 'a|b', 'a\nb', 'é', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hc.escape_udev_value(value)


class DescriptorTests(unittest.TestCase):
    def test_records(self):
        records = playback_altsets(MANY)
        self.assertEqual([(r['altset'], r['channels'], r['formats'], r['rates']) for r in records],
                         [(1, 2, ['S16_LE'], [44100, 48000, 96000]), (2, 2, ['S24_3LE'], [44100, 48000, 96000]),
                          (3, 2, ['SPECIAL', 'DSD_U32_BE'], [352800]), (4, 8, ['S32_LE'], [])])
        self.assertEqual(records[3]['rate_range'], [48000, 192000])

    def test_selection_is_exact_and_lists_the_alternatives(self):
        def select(channels, fmt, rate):
            return audio_device.select_altset(playback_altsets(MANY),
                                              {'channels': channels, 'format': fmt, 'samplerate': rate})['altset']
        self.assertEqual((select(2, 'S24_3LE', 48000), select(8, 'S32_LE', 50000)), (2, 4))
        # FLOAT_LE/6 is offered for capture only.
        for wanted in ((2, 'S32_LE', 48000), (2, 'S16_LE', 88200), (6, 'FLOAT_LE', 48000), (8, 'S32_LE', 44100)):
            with self.subTest(wanted), self.assertRaisesRegex(
                    ValueError, 'altset 1: 2 ch S16_LE 44100/48000/96000 Hz; .*altset 4: 8 ch S32_LE 48000-192000 Hz'):
                select(*wanted)

    def test_unrecognized(self):
        for text in ('', HEAD, HEAD + 'Capture:\n' + altset(1, 'S16_LE', 1, RATES), PLAYBACK_ONLY + 'Playback:\n'):
            with self.subTest(text[-40:]), self.assertRaisesRegex(ValueError, 'unrecognized'):
                playback_altsets(text)


class InventoryTests(Tree):
    def test_playback_only_dac_is_admitted(self):
        self.add()
        value = self.admit(policy())
        self.assertEqual((value['card'], value['capabilities']['format'], sorted(value['nodes'])),
                         (1, 'S32_LE', ['controlC1', 'pcmC1D0p']))
        with self.assertRaisesRegex(PermissionError, 'UID2000/GID1003'):
            self.admit(policy(device_uid=2000))

    def test_absent_is_device_unavailable_with_and_without_a_policy(self):
        for value in (None, policy(), policy(port('1-2.3'))):
            with self.subTest(value=value), self.assertRaisesRegex(DeviceUnavailable, 'not present'):
                self.inventory(value)
        self.add(card='Other', serial='OTHER1', usb='1-9', product='0999')
        with self.assertRaises(DeviceUnavailable):
            self.inventory(policy())
        self.assertFalse(issubclass(DeviceUnavailable, (ValueError, OSError)))

    def test_unplugged_while_reading_is_absence_without_a_chained_os_error(self):
        entry = self.add()
        real = Path.stat

        def vanish(path, **kwargs):
            if path.name == '1-2.3':
                (entry/'id').unlink(missing_ok=True)
                raise FileNotFoundError(path)
            return real(path, **kwargs)
        with patch.object(Path, 'stat', vanish), self.assertRaises(DeviceUnavailable) as caught:
            self.inventory(policy())
        self.assertIsNone(caught.exception.__context__)

    def test_missing_node_of_a_present_device_is_not_absence(self):
        self.add()
        (self.root/'nodes/pcmC1D0p').unlink()
        with self.assertRaises(FileNotFoundError):
            self.inventory(policy())

    def test_present_but_different_is_a_value_error(self):
        self.add()
        for value, message in ((policy(serial='OTHER1'), 'identity/capabilities changed'),
                               (policy(port('1-4')), 'different USB port'),
                               (policy(fmt='S16_LE'), 'no playback alternate setting'),
                               (policy(channels=4), 'no playback alternate setting')):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                self.inventory(value)
        renamed = policy()
        renamed['identity']['alsa_card'] = 'Renamed'
        with self.assertRaisesRegex(ValueError, 'different ALSA card id'):
            self.inventory(renamed)

    def test_no_serial_needs_a_port_binding_and_never_uses_the_hub(self):
        self.add(serial=None)
        value = self.admit(policy(port('1-2.3')))
        self.assertEqual(value['identity']['binding'], port('1-2.3'))
        self.assertTrue(value['connection']['path'].endswith('/1-2.3'))
        for serial in ('AB-12.c:3_d', 'HUBSERIAL1'):
            with self.subTest(serial), self.assertRaisesRegex(ValueError, 'reports no serial'):
                self.inventory(policy(serial=serial))

    def test_two_identical_dacs(self):
        self.add(1, 'DAC', 'SAME1', '1-1')
        self.add(2, 'DAC_1', 'SAME1', '1-2')
        for value in (policy(serial='SAME1'), policy({'kind': 'serial', 'value': 'SAME1'})):
            with self.assertRaisesRegex(ValueError, 'ambiguous'):
                self.inventory(value)
        self.assertEqual(self.admit(policy(port('1-1')))['card'], 1)
        second = policy(port('1-2'))
        second['identity']['alsa_card'] = 'DAC_1'
        self.assertEqual(self.admit(second)['card'], 2)

    def test_two_cards_with_one_id(self):
        self.add(1, 'DAC', 'FIRST1', '1-1')
        self.add(2, 'DAC', 'SECOND2', '1-2')
        self.assertEqual(self.inventory(policy(serial='SECOND2'))['card'], 2)
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.inventory(policy(serial='THIRD3'))

    def test_pcm_number_selects_its_own_stream_and_node(self):
        self.add(pcm=1)
        value = policy()
        value['identity']['pcm'] = 1
        self.assertIn('pcmC1D1p', self.admit(value)['nodes'])

    def test_umc1820_version_1_and_no_policy(self):
        self.add(3, 'UMC1820', 'SYNTHETIC0001', '1-5', '1397', '0514', UMC)
        v1 = {'version': 1, 'identity': audio_device.identity('SYNTHETIC0001'), 'capabilities': audio_device.CAPABILITIES,
              'device_uid': 1002, 'device_gid': 1003, 'outputs': [3, 4]}
        value = self.admit(validate_policy(v1))
        self.assertEqual(value, self.inventory())
        self.assertEqual(audio_device.validate_inventory(value, v1['identity'], self.root/'nodes'), value)
        (self.root/'proc/card3/stream0').write_text(UMC.replace('Channels: 12', 'Channels: 20'))
        for wanted in (None, v1):
            with self.assertRaisesRegex(ValueError, 'available: interface 1 altset 1: 20 ch'):
                self.inventory(wanted)

    def test_boot_environment(self):
        self.add(4, pcm=1)
        value = policy()
        value['identity']['pcm'] = 1
        found = self.inventory(value)
        with patch.object(audio_device, 'load_policy', return_value=value), \
                patch.object(audio_device, 'inventory', return_value=found), \
                patch.object(audio_device, 'validate_inventory'):
            self.assertEqual(audio_device.device_environment(), {
                'GARAGE_AUDIO_PCM_NODE': '/dev/snd/pcmC4D1p', 'GARAGE_AUDIO_CONTROL_NODE': '/dev/snd/controlC4'})


class GraphTests(unittest.TestCase):
    def graph(self, value, **protection):
        spec = audio_config.default_configuration(value['outputs'], value.get('layout'))
        compiled = audio_config.compile_graph(spec, '/unused', channels=value['capabilities']['channels'])
        return audio_device.hardware_graph(compiled, audio_device.alsa_device(value), value['outputs'], policy=value)

    def test_stereo_dac(self):
        graph = self.graph(policy())
        self.assertEqual(graph['devices']['playback'], {'type': 'Alsa', 'channels': 2, 'device': 'hw:CARD=DAC,DEV=0',
                                                        'format': 'S32_LE'})
        self.assertEqual(graph['mixers']['route']['channels'], {'in': 2, 'out': 2})
        self.assertEqual([row['dest'] for row in graph['mixers']['route']['mapping']], [0, 1])
        self.assertEqual(graph['title'], 'Garage identity-bound DAC declarative OUT1/2')
        self.assertEqual((graph['devices']['samplerate'], graph['devices']['chunksize']), (48000, 1024))

    def test_sub_output_formats_and_rates(self):
        graph = self.graph(policy(channels=16, fmt='S24_LE', rate=96000, outputs=(13, 14, 15)))
        self.assertEqual([row['dest'] for row in graph['mixers']['route']['mapping']], [12, 13, 14])
        devices = graph['devices']
        self.assertEqual((devices['playback']['format'], devices['samplerate'], devices['capture_samplerate'],
                          devices['chunksize'], devices['target_level']), ('S24_4_LE', 96000, 48000, 2048, 4096))

    def test_umc1820_graph_is_byte_identical_to_the_golden_from_either_version(self):
        def build(value, outputs):
            spec = audio_config.default_configuration(outputs)
            arguments = {} if value is None else {'policy': value}
            return json.dumps(audio_device.hardware_graph(audio_config.compile_graph(spec, '/x'), UMC_ALSA, outputs, **arguments))
        for outputs in ([3, 4], [3, 4, 5]):
            v1 = {'version': 1, 'identity': audio_device.identity('SYNTHETIC0001'), 'outputs': outputs,
                  'capabilities': audio_device.CAPABILITIES, 'device_uid': 1002, 'device_gid': 1003}
            for value in (None, validate_policy(v1), validate_policy({**v1, 'version': 2})):
                with self.subTest(outputs=outputs, version=value and value['version']):
                    self.assertEqual(hashlib.sha256(build(value, outputs).encode()).hexdigest(),
                                     UMC_GOLDEN[tuple(outputs)])

    def test_refusals(self):
        value = policy(channels=4)
        stereo = audio_config.compile_graph(audio_config.default_configuration([1, 2]), '/x', channels=4)
        with self.assertRaisesRegex(ValueError, 'alternate target'):
            audio_device.hardware_graph(copy.deepcopy(stereo), UMC_ALSA, [1, 2], policy=value)
        for outputs in ([3, 4], [1, 2, 3], [2, 1]):
            with self.subTest(outputs), self.assertRaises(PermissionError):
                audio_device.hardware_graph(copy.deepcopy(stereo), 'hw:CARD=DAC,DEV=0', outputs, policy=value)
        with self.assertRaisesRegex(ValueError, 'invalid output'):
            audio_config.compile_graph(audio_config.DEFAULT, '/x', channels=2)
        with self.assertRaisesRegex(ValueError, 'policy outputs'):
            audio_config.default_configuration([1])

    def bind(self, graph, value):
        return audio_device.hardware_graph(graph, 'hw:CARD=DAC,DEV=0', value['outputs'], policy=value)

    def test_dual_sub_policy(self):
        graph = self.graph(four('2.2'))
        self.assertEqual([row['dest'] for row in graph['mixers']['route']['mapping']], [0, 1, 2, 3])
        self.assertEqual(graph['pipeline'][-1], {'type': 'Filter', 'names': [audio_device.LIMITER], 'channels': [0, 1, 2, 3]})

    def test_bi_amp_policy_requires_the_tweeter_high_pass_on_the_finished_graph(self):
        value = four('bi-amp')

        def compiled(**crossover):
            spec = dict(BIAMP, crossover={**BIAMP['crossover'], **crossover})
            return audio_config.compile_graph(spec, '/x', channels=8)
        for kind in audio_config.CROSSOVER_TYPES:
            graph = self.bind(compiled(type=kind), value)
            self.assertEqual(graph['pipeline'][-1]['channels'], [0, 1, 2, 3])
        self.bind(compiled(tweeter_highpass_hz=800), value)

        def step(graph):
            return next(s for s in graph['pipeline'] if 'tweeter_hp_0' in s.get('names', ()))

        def removed(graph): graph['pipeline'].remove(step(graph))
        def lowpass(graph): step(graph)['names'] = ['woofer_lp_0', 'woofer_lp_1']
        def low_corner(graph): graph['filters']['tweeter_hp_1']['parameters']['freq'] = 700
        def text_corner(graph): graph['filters']['tweeter_hp_0']['parameters']['freq'] = '2500'
        def not_a_number(graph): graph['filters']['tweeter_hp_0']['parameters']['freq'] = float('nan')
        def one_side(graph): step(graph)['channels'] = [0]
        def no_names(graph): step(graph)['names'] = []
        def unknown_name(graph): step(graph)['names'] = ['missing']
        def late(graph):
            graph['filters']['early'] = {'type': 'Gain', 'parameters': {'gain': 0}}
            graph['pipeline'].insert(2, {'type': 'Filter', 'names': ['early'], 'channels': None})
        def second_mixer(graph): graph['pipeline'].insert(-1, {'type': 'Mixer', 'name': 'route'})
        for change in (removed, lowpass, low_corner, text_corner, not_a_number, one_side, no_names, unknown_name,
                       late, second_mixer):
            graph = compiled()
            change(graph)
            with self.subTest(change.__name__), self.assertRaisesRegex(PermissionError, 'tweeter protection missing'):
                self.bind(graph, value)
        # The same sockets compiled as 2.2 would send 80 Hz and up to the tweeters.
        dual = audio_config.compile_graph(audio_config.default_configuration([1, 2, 3, 4], '2.2'), '/x', channels=8)
        with self.assertRaisesRegex(PermissionError, 'tweeter protection missing'):
            self.bind(copy.deepcopy(dual), value)
        self.bind(dual, four('2.2'))
        # The limiter check still comes first and still applies.
        unlimited = compiled()
        unlimited['pipeline'].pop()
        with self.assertRaisesRegex(PermissionError, 'speaker protection missing'):
            self.bind(unlimited, value)

    def test_bi_amp_measurement_graph_is_guarded_too(self):
        value = four('bi-amp')
        graph = audio_measure.measurement_graph(BIAMP, '/x', channels=8)
        audio_measure.hardware_measurement_graph(copy.deepcopy(graph), [1, 2, 3, 4], value)
        graph['filters']['tweeter_hp_0']['parameters']['freq'] = 700
        with self.assertRaisesRegex(PermissionError, 'tweeter protection missing'):
            audio_measure.hardware_measurement_graph(graph, [1, 2, 3, 4], value)

    def test_zero_preflight_never_uses_the_tweeter_pair(self):
        for value, outputs in ((policy(), [1, 2]), (policy(channels=8, outputs=(1, 2, 3)), [1, 2]),
                               (four('2.2'), [1, 2]), (four('bi-amp'), [3, 4])):
            before = copy.deepcopy(value)
            narrowed = audio_zero_check.full_range_pair(value)
            with self.subTest(value.get('layout')):
                self.assertEqual((narrowed['outputs'], 'layout' in narrowed, value), (outputs, False, before))
                graph = audio_container.line_graph('/x', value['capabilities']['channels'], outputs)
                self.bind(audio_device.with_limiter(graph), narrowed)

    def test_measurement_graph(self):
        value, spec = policy(), audio_config.default_configuration([1, 2])
        graph = audio_measure.hardware_measurement_graph(
            audio_measure.measurement_graph(spec, '/x', channels=2), [1, 2], value)
        self.assertEqual(graph['devices']['playback']['device'], 'hw:CARD=DAC,DEV=0')
        self.assertEqual(graph['mixers']['route']['channels'], {'in': 3, 'out': 2})
        with self.assertRaisesRegex(ValueError, 'measurement needs a 48000 Hz'):
            audio_measure.hardware_measurement_graph(
                audio_measure.measurement_graph(spec, '/x', channels=2), [1, 2], policy(rate=96000))


class WorkerTests(unittest.TestCase):
    """A real hardware-mode Worker with a 2-channel policy; the device lease is never reached."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)

    def worker(self, value):
        with patch.object(audio_device, 'load_policy', return_value=value), \
                patch.object(audio_container.Worker, 'monitor_device'):
            worker = audio_container.Worker(self.root, self.root/'evidence', mode='hardware',
                                            network_lease=self.root/'lease.json', network_generation='g')
        self.addCleanup(lambda: (worker.closed.set(), worker.halt('test_exit')))
        return worker

    def test_play_builds_the_policy_graph_and_status_is_accepted(self):
        value = policy()
        worker = self.worker(value)
        self.assertEqual((worker.outputs, worker.channels), ([1, 2], 2))
        seen, real = {}, audio_device.hardware_graph

        def record(*args, **kwargs):
            seen['graph'] = real(*args, **kwargs)
            return seen['graph']
        with patch.object(worker, 'network_valid', return_value=True), \
                patch.object(audio_device, 'hardware_graph', side_effect=record), \
                patch.object(audio_device, 'DeviceLease', side_effect=RuntimeError('stop before device')), \
                self.assertRaisesRegex(RuntimeError, 'stop before device'):
            worker.start_owned(None)
        self.assertEqual(seen['graph']['devices']['playback'], {'type': 'Alsa', 'channels': 2,
                                                               'device': 'hw:CARD=DAC,DEV=0', 'format': 'S32_LE'})
        self.assertEqual(audio_public._status(worker.status())['outputs'], [1, 2])
        with self.assertRaisesRegex(ValueError, 'invalid output'):
            worker.configurations.execute('audio.config.propose', {'configuration': dict(audio_config.DEFAULT)})

    def test_a_saved_route_of_another_device_does_not_stop_the_worker(self):
        self.worker(policy(channels=8, outputs=(7, 8)))
        (self.root/'evidence/accepted-configuration.json').write_text(json.dumps({
            'revision': 1, 'configuration': dict(audio_config.DEFAULT, left=7, right=8), 'previous': None,
            'binding': {'revision': 'hardware-unverified-v1', 'kind': 'hardware', 'wiring': 'unverified'}}))
        saved = (self.root/'evidence/accepted-configuration.json').read_bytes()
        worker = self.worker(policy())
        # The stale route is set aside (not deleted) and the policy default takes its place.
        reason = 'configuration_reset_policy_outputs_changed'
        self.assertEqual((worker.configurations.reset_reason, worker.status()['reason']), (reason, reason))
        self.assertEqual(worker.configurations.state['configuration'], audio_config.default_configuration([1, 2]))
        self.assertFalse((self.root/'evidence/accepted-configuration.json').exists())
        self.assertEqual((self.root/'evidence/accepted-configuration.json.superseded-1').read_bytes(), saved)
        self.assertEqual(audio_public._status(worker.status())['outputs'], [1, 2])
        # Play gets as far as the (patched) device lease, with the policy route only.
        graphs, real = [], audio_device.hardware_graph

        def record(*args, **kwargs):
            graphs.append(real(*args, **kwargs))
            return graphs[-1]
        with patch.object(worker, 'network_valid', return_value=True), \
                patch.object(audio_device, 'hardware_graph', side_effect=record), \
                patch.object(audio_device, 'DeviceLease', side_effect=RuntimeError('stop before device')) as lease:
            with self.assertRaisesRegex(RuntimeError, 'stop before device'):
                worker.start_owned(None)
            self.assertEqual([[row['dest'] for row in graph['mixers']['route']['mapping']] for graph in graphs], [[0, 1]])
            # Second line of defence: a stale route that were still loaded is refused before the lease.
            lease.reset_mock()
            worker.configurations.state['configuration'] = dict(audio_config.DEFAULT, left=7, right=8)
            with self.assertRaisesRegex(ValueError, 'invalid output'):
                worker.start_owned(None)
            lease.assert_not_called()


    def start(self, worker):
        """start_owned up to the patched lease: (the error, the bound graph or None, lease reached)."""
        graphs, real = [], audio_device.hardware_graph

        def record(*args, **kwargs):
            graphs.append(real(*args, **kwargs))
            return graphs[-1]
        with patch.object(worker, 'network_valid', return_value=True), \
                patch.object(audio_device, 'hardware_graph', side_effect=record), \
                patch.object(audio_device, 'DeviceLease', side_effect=RuntimeError('stop before device')) as lease, \
                self.assertRaises((PermissionError, RuntimeError)) as caught:
            worker.start_owned(None)
        return caught.exception, graphs[-1] if graphs else None, lease.called

    def test_four_output_status_before_first_configuration(self):
        for layout, outputs, required in (('2.2', [1, 2, 3, 4], False), ('bi-amp', [3, 4], True)):
            with self.subTest(layout):
                self.root = self.root/layout
                self.root.mkdir()
                worker = self.worker(four(layout))
                self.assertEqual(audio_public._status(worker.status())['outputs'], outputs)
                state = worker.configurations.execute('audio.config.get', {})
                self.assertEqual((state['policy_layout'], state['configuration_required']), (layout, required))
                error, graph, leased = self.start(worker)
                if not required:
                    self.assertEqual((str(error), leased), ('stop before device', True))
                    self.assertEqual([row['dest'] for row in graph['mixers']['route']['mapping']], [0, 1, 2, 3])
                    continue
                self.assertEqual((type(error), graph, leased), (PermissionError, None, False))
                worker.halt('output_start_failed')  # the caller's generic halt keeps the specific reason
                status = audio_public._status(worker.status())
                self.assertEqual((status['reason'], status['device_open']), ('speaker_layout_unconfigured', False))

    def propose(self, worker, spec):
        return {'proposal_id': worker.configurations.execute('audio.config.propose', {'configuration': spec})['proposal_id']}

    def test_layout_gate(self):
        worker = self.worker(four('bi-amp'))
        dual = audio_config.default_configuration([1, 2, 3, 4], '2.2')
        message = 'proposed layout differs from the root-owned device policy'
        self.assertEqual(audio_public.rejection_reason(message), 'layout_differs_from_policy')
        tuning = {'status': 'absent', 'hardware_apply': False, 'measurement': False, 'confirm_seconds': 300,
                  'protection': dict(audio_config.DEFAULT_PROTECTION)}
        with patch.object(worker.configurations, '_policy', return_value=tuning):
            args = self.propose(worker, dual)
            with self.assertRaisesRegex(PermissionError, message):
                worker.configurations.execute('audio.config.validate', args)
            worker.configurations.proposals[args['proposal_id']]['validated'] = True  # even if it had passed
            with self.assertRaisesRegex(PermissionError, message):
                worker.configurations.execute('audio.config.apply_direct', args)
            self.assertEqual(worker.configurations.state['revision'], 0)
            # The declared layout, on the declared outputs, is accepted and then plays.
            args = self.propose(worker, BIAMP)
            with patch.object(audio_config.subprocess, 'run', return_value=types.SimpleNamespace(
                    returncode=0, stdout=b'', stderr=b'')):
                worker.configurations.execute('audio.config.validate', args)
            state = worker.configurations.execute('audio.config.apply_direct', args)
        self.assertEqual((state['revision'], state['configuration_required']), (1, False))
        error, graph, leased = self.start(worker)
        self.assertEqual((str(error), leased), ('stop before device', True))
        self.assertEqual(graph['pipeline'][-1]['channels'], [0, 1, 2, 3])

    def test_a_saved_state_of_the_other_four_output_layout_is_reset(self):
        self.worker(four('2.2'))
        path = self.root/'evidence/accepted-configuration.json'
        dual = audio_config.default_configuration([1, 2, 3, 4], '2.2')
        text = json.dumps({'revision': 3, 'configuration': dual, 'previous': None, 'binding': {
            'revision': 'hardware-unverified-v1', 'kind': 'hardware', 'wiring': 'unverified'}})
        path.write_text(text)
        self.assertIsNone(self.worker(four('2.2')).configurations.reset_reason)  # same layout: kept
        self.assertTrue(path.exists())
        worker = self.worker(four('bi-amp'))
        self.assertEqual(worker.configurations.reset_reason, audio_config.RESET_OUTPUTS)
        self.assertEqual(path.with_name(path.name + '.superseded-3').read_text(), text)
        self.assertEqual(worker.configurations.state['configuration'],
                         audio_config.default_configuration([1, 2, 3, 4], 'bi-amp'))
        # A 2.2 state that were still loaded is refused before the lease.
        worker.configurations.state['configuration'] = dual
        error, graph, leased = self.start(worker)
        self.assertEqual((type(error), graph, leased), (PermissionError, None, False))


class StatusTests(unittest.TestCase):
    def status(self, outputs, mode='hardware', **extra):
        return audio_public._status({'state': 'off', 'device_mode': mode, 'device_open': False,
                                     'physical_verified': False, 'outputs': outputs, **extra})

    def test_outputs(self):
        for outputs in ([1, 2], [3, 4], [3, 4, 5], [31, 32], [1, 2, 3, 4], [3, 4, 5, 6]):  # four: 2.2 or bi-amp
            self.assertEqual(self.status(outputs)['outputs'], outputs)
        reported = {'policy_channels': 4, 'policy_outputs': [1, 2, 3]}
        for outputs in ([1, 2], [1, 2, 3]):
            self.assertEqual(self.status(outputs, **reported)['policy_outputs'], [1, 2, 3])
        four = {'policy_channels': 8, 'policy_outputs': [3, 4, 5, 6]}
        for outputs in ([3, 4, 5, 6], [3, 4], [5, 6]):  # [5, 6]: a bi-amp policy before its first configuration
            self.assertEqual(self.status(outputs, **four)['outputs'], outputs)
        for outputs, extra in (([1], {}), ([1, 1], {}), ([1, 2, 3, 4, 5], {}), ([1, 2, 3, 3], {}), ([1, 2, 3, 33], {}),
                               ([1, 33], {}), ([0, 1], {}), ('12', {}), ([1, 2, 3, 4], reported),
                               ([1, 2, 3, 4], four), ([3, 4, 6, 5], four), ([4, 5], four), ([6, 5], four),
                               ([3], reported), ([1, 2, 3, 4], {'policy_channels': 3}),
                               ([1, 5], reported), ([2, 3], reported), ([1, 2], {'policy_channels': True}),
                               ([1, 2], {'policy_channels': 2, 'policy_outputs': '12'})):
            with self.subTest(outputs=outputs, extra=extra), self.assertRaises(ValueError):
                self.status(outputs, **extra)
        with self.assertRaises(ValueError):
            self.status([12, 13], 'file')


class MeasurementEncodingTests(unittest.TestCase):
    def test_formats(self):
        for name, scale, size in (('S16_LE', 2**15 - 1, 2), ('S24_3LE', 8388607, 3), ('S24_LE', 8388607, 4),
                                  ('S32_LE', 2**31 - 1, 4)):
            for value in (0, .5, -.25, 1, -1):
                self.assertEqual(correction.encode(value, name), int(value*scale).to_bytes(size, 'little', signed=True))
        self.assertEqual(correction.encode(-.25, 'FLOAT_LE'), struct.pack('<f', -.25))

    def test_admitted_device_parameters(self):
        self.assertEqual(correction.playback({'output': {'capabilities': policy()['capabilities']}})['channels'], 2)
        self.assertEqual(correction.playback({}), audio_device.CAPABILITIES)


class NativeIdentityTests(unittest.TestCase):
    def test_other_models(self):
        value = {'model': 'Modi 3+'.replace('+', ''), 'vendor': '30be', 'product': '0101', 'serial': 'A-1',
                 'alsa_card': 'DAC', 'pcm': 0}
        self.assertIs(hardware.validate_identity(value), value)
        for bad in (dict(value, model=''), dict(value, model=7), dict(value, model='a"b'), dict(value, extra=1),
                    dict(value, vendor='30BE'), {'model': 'UMC1820'}, None, []):
            with self.subTest(bad), self.assertRaises(ValueError):
                hardware.validate_identity(bad)


class BootTests(unittest.TestCase):
    def test_main_passes_the_configured_carrier_image(self):
        config = {'hook': '/hook', 'parent_interface': 'synth0', 'carrier_mac': '02:00:00:00:00:01',
                  'carrier_image': 'sha256:' + 'c'*64}
        calls = []

        class Carrier:
            def __init__(self, receipt): pass
            def start(self, *args, **kwargs):
                calls.append((args, kwargs))
                raise RuntimeError('stop at carrier')
            def close(self): calls.append('closed')
        with patch.object(audio_boot, 'load_config', return_value=config), patch.object(audio_boot, 'Carrier', Carrier), \
                patch.object(audio_boot.signal, 'signal'), patch.object(Path, 'mkdir'), \
                self.assertRaisesRegex(RuntimeError, 'stop at carrier'):
            audio_boot.main()
        self.assertEqual(calls, [(('/hook', ('synth0', '02:00:00:00:00:01')), {'image': 'sha256:' + 'c'*64}), 'closed'])


class BootstrapTests(Tree):
    def setUp(self):
        super().setUp()
        self.script = runpy.run_path(str(ROOT/'scripts/bootstrap-container-audio.py'))

    def run_main(self, *arguments):
        def fixture_inventory(proc, nodes, policy):
            return self.inventory(policy)
        cards = audio_device.usb_cards
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['bootstrap', *arguments]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), \
                patch.dict(self.script['main'].__globals__, inventory=fixture_inventory,
                           usb_cards=lambda: cards(self.root/'sound', self.root/'proc')):
            self.script['main']()
        return json.loads(out.getvalue()), err.getvalue()

    def test_inspect(self):
        self.add(1, stream=MANY)
        self.add(2, 'UMC1820', None, '1-5', '1397', '0514', UMC)
        (self.root/'sound/card0').mkdir()  # not a USB device: not listed
        (self.root/'sound/card0/id').write_text('PCH')
        (dac, umc), _ = self.run_main('--inspect')
        self.assertEqual((dac['alsa_card'], dac['vendor'], dac['usb_port'], dac['serial_usable'], dac['profile']),
                         ('DAC', '30be', '1-2.3', True, 'generic-usb-multichannel'))
        self.assertEqual(len(dac['playback']['0']), 4)
        self.assertEqual((umc['serial'], umc['serial_usable'], umc['profile']), (None, False, 'behringer-umc1820'))

    def test_described_dac(self):
        self.add(serial=None)
        described = ('--vendor', '30be', '--product', '0101', '--card-id', 'DAC')
        result, warning = self.run_main('--usb-port', '1-2.3', *described)
        self.assertEqual(result['identity']['binding'], port('1-2.3'))
        self.assertEqual(result['capabilities'], {'channels': 2, 'format': 'S32_LE', 'samplerate': 48000})
        self.assertIn('another port', warning)
        with self.assertRaisesRegex(ValueError, 'no playback alternate setting'):
            self.run_main('--usb-port', '1-2.3', *described, '--format', 'S16_LE')
        with self.assertRaisesRegex(ValueError, 'identity.vendor'):
            self.run_main('--usb-port', '1-2.3')
        with self.assertRaises(SystemExit):
            self.run_main('--inspect', '--channels', '2')

    def test_options_build_the_policy(self):
        build = self.script['expected_policy']
        options = dict.fromkeys(('serial', 'usb_port', 'policy', *self.script['DESCRIPTION']))
        args = types.SimpleNamespace(**{**options, 'serial': 'A-1', 'profile': 'generic-usb-multichannel', 'vendor': '30be',
                                        'product': '0101', 'card_id': 'DAC', 'channels': 6, 'format': 'S24_3LE',
                                        'rate': 96000, 'sub_output': True})
        value = build(args)
        self.assertEqual((value['version'], value['outputs'], value['profile_id'], value['capabilities']),
                         (2, [1, 2, 3], 'generic-usb-multichannel', {'channels': 6, 'format': 'S24_3LE', 'samplerate': 96000}))
        args.outputs = [5, 6]
        with self.assertRaisesRegex(ValueError, 'exclude each other'):
            build(args)
        args.sub_output = False
        self.assertEqual(build(args)['outputs'], [5, 6])
        args.outputs, args.channels = [1, 2, 3, 4], 8
        with self.assertRaisesRegex(ValueError, 'layout: required with four outputs'):
            build(args)
        for layout in ('2.2', 'bi-amp'):
            args.layout = layout
            self.assertEqual((build(args)['outputs'], build(args)['layout']), ([1, 2, 3, 4], layout))
        args.outputs, args.sub_output = None, True
        with self.assertRaisesRegex(ValueError, '--sub-output and --layout exclude each other'):
            build(args)
        plain = types.SimpleNamespace(**{**options, 'serial': 'SYNTHETIC0001', 'sub_output': False})
        self.assertEqual((build(plain)['version'], build(plain)['outputs']), (1, [3, 4]))

    def test_rules(self):
        text = self.script['rule'](policy()['identity'])
        self.assertIn('KERNEL=="pcmC*D0p", ATTRS{idVendor}=="30be", ATTRS{idProduct}=="0101", '
                      'ATTRS{serial}=="AB-12.c:3_d", OWNER:="1002"', text)
        text = self.script['rule'](policy(port('1-2.3'))['identity'], 2000, 2001)
        self.assertEqual(text.count('KERNELS=="1-2.3", OWNER:="2000", GROUP:="2001"'), 2)
        self.assertNotIn('serial', text)


class PackagingTests(unittest.TestCase):
    def test_images_helper_and_manifest_carry_the_profile_module(self):
        name = 'garage_audio/hardware_profile.py'
        for path in ('Dockerfile.audio', 'Dockerfile.audio.cached', 'scripts/gen-audio-boot-inputs.py',
                     'scripts/install-audio-network.py', 'config/audio-boot-inputs.json'):
            with self.subTest(path):
                self.assertIn(name, (ROOT/path).read_text())
        self.assertIn('COPY config/hardware-profiles /app/config/hardware-profiles\n',
                      (ROOT/'Dockerfile.dashboard').read_text())


if __name__ == '__main__':
    unittest.main()
