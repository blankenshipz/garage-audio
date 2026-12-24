"""Hardware profile registry: data, validation, matching. No sound device is touched."""
import copy
import dataclasses
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from garage_audio import audio_config, audio_device, hardware, hardware_profile as hp

ROOT = Path(__file__).resolve().parents[1]
# id: (status, vendor, product, card, card pattern, channels, format, outputs, sub, capture_optional)
EXPECTED = {
    'behringer-umc1820': ('verified', '1397', '0514', 'UMC1820', None,
                          12, 'S24_3LE', (3, 4), (3, 4, 5), False),
    'focusrite-scarlett-2i2': ('community', '1235', None, None, '^(Scarlett_?|S)?2i2(_|$)',
                               2, 'S32_LE', (1, 2), None, True),
    'generic-usb-multichannel': ('generic', None, None, None, None,
                                 8, 'S32_LE', (1, 2), (1, 2, 3), True),
    'generic-usb-stereo': ('generic', None, None, None, None,
                           2, 'S32_LE', (1, 2), None, True),
    'minidsp-flex': ('community', '2752', None, None, '^(miniDSP_?)?Flex(_|$)',
                     4, 'S32_LE', (1, 2), (1, 2, 3), True),
    'motu-ultralite-mk5': ('community', '07fd', '000b', 'UltraLitemk5', None,
                           10, 'S24_3LE', (1, 2), (1, 2, 3), True),
}
GENERIC_FORMATS = ('S32_LE', 'S24_3LE', 'S24_LE', 'S16_LE')


def sample(**changes):
    value = {'schema': 1, 'id': 'test-dac', 'name': 'Test DAC', 'status': 'community',
             'match': {'vendor': 'abcd', 'product': '1234', 'alsa_card': 'TestDAC'},
             'playback': {'channels': 4, 'format': 'S32_LE', 'rate': 48000}, 'outputs': [1, 2]}
    value.update(changes)
    return copy.deepcopy(value)


class TemporaryDirectoryCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write(self, value, name=None, directory=None):
        path = (directory or self.directory)/(name or value['id'] + '.json')
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path


class BuiltinTests(unittest.TestCase):
    def test_every_builtin_loads_with_reviewed_fields(self):
        profiles = hp.list_profiles()
        self.assertEqual([p.id for p in profiles], sorted(EXPECTED))
        for p in profiles:
            with self.subTest(p.id):
                self.assertEqual((p.status, p.match.vendor, p.match.product, p.match.alsa_card,
                                  p.match.alsa_card_pattern, p.playback.channels, p.playback.format,
                                  p.outputs, p.sub_outputs, p.capture_optional), EXPECTED[p.id])
                self.assertEqual((p.schema, p.match.pcm, p.playback.rate), (1, 0, 48000))
                self.assertEqual(p.camilla_format(), hp.ALSA_TO_CAMILLA[p.playback.format])
                self.assertEqual(hp.load_profile(p.id), p)
                self.assertEqual(hp.load_profile(ROOT/f'config/hardware-profiles/{p.id}.json'), p)

    def test_generic_alternatives_and_defaults(self):
        stereo = hp.load_profile('generic-usb-stereo').playback
        multi = hp.load_profile('generic-usb-multichannel').playback
        self.assertEqual(stereo.supported_formats, GENERIC_FORMATS)
        self.assertEqual(multi.supported_formats, GENERIC_FORMATS)
        self.assertEqual(multi.supported_channels, (4, 6, 8))
        self.assertEqual((stereo.supported_channels, stereo.supported_rates), ((2,), (48000,)))

    def test_umc1820_agrees_with_the_compiled_in_pin(self):
        p = hp.load_profile('behringer-umc1820')
        for key, value in audio_device.MODEL.items():
            self.assertEqual(getattr(p.match, key), value)
        self.assertEqual(p.outputs, tuple(audio_device.STEREO_OUTPUTS))
        self.assertEqual(p.sub_outputs, tuple(audio_device.SUB_OUTPUTS))
        policy = p.to_policy_dict({'serial': 'SYNTHETIC0001'})
        self.assertEqual(policy['capabilities'], audio_device.CAPABILITIES)
        # Apart from the version, this is exactly a policy the current validator accepts.
        audio_device.validate_policy({**policy, 'version': 1})

    def test_profiles_are_immutable(self):
        p = hp.load_profile('behringer-umc1820')
        for target, field in ((p, 'outputs'), (p.match, 'vendor'), (p.playback, 'channels')):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(target, field, None)
        hash(p)

    def test_packaging_ships_the_profiles(self):
        data = tomllib.loads((ROOT/'pyproject.toml').read_text())['tool']['setuptools']['data-files']
        self.assertEqual(data['share/garage-audio/hardware-profiles'], ['config/hardware-profiles/*.json'])
        rule = next(line.split() for line in (ROOT/'MANIFEST.in').read_text().splitlines()
                    if line.startswith('recursive-include config '))
        self.assertIn('*.json', rule)


class FormatTests(unittest.TestCase):
    def test_mapping_uses_names_the_pinned_camilladsp_accepts(self):
        # Each right-hand name passes `camilladsp --check` on the vendored 4.1.3.
        self.assertEqual({name: hp.alsa_to_camilla_format(name) for name in hp.ALSA_TO_CAMILLA},
                         {'S16_LE': 'S16_LE', 'S24_3LE': 'S24_3_LE', 'S24_LE': 'S24_4_LE',
                          'S32_LE': 'S32_LE', 'FLOAT_LE': 'F32_LE'})

    def test_mapping_agrees_with_the_existing_table(self):
        for alsa, camilla in hardware.FORMATS.items():
            self.assertEqual(hp.alsa_to_camilla_format(alsa), camilla)

    def test_unsupported_formats_are_rejected(self):
        for value in ('S24_3BE', 'DSD_U32_BE', 'S24_3_LE', 's32_le', '', None, 32, ['S32_LE']):
            with self.subTest(value), self.assertRaisesRegex(ValueError, 'unsupported ALSA'):
                hp.alsa_to_camilla_format(value)


class MatchTests(TemporaryDirectoryCase):
    def assertMatch(self, expected, **arguments):
        self.assertEqual(hp.match_profile(**arguments).id, expected)

    def test_usb_vendor_and_product(self):
        self.assertMatch('behringer-umc1820', vendor='1397', product='0514')
        self.assertMatch('motu-ultralite-mk5', vendor='07fd', product='000b')
        self.assertMatch('motu-ultralite-mk5', vendor='07FD', product='000B')

    def test_vendor_and_card_pattern(self):
        self.assertMatch('focusrite-scarlett-2i2', vendor='1235', product='8210', alsa_card='Scarlett')
        self.assertMatch('minidsp-flex', vendor='2752', alsa_card='Flex')
        self.assertMatch('generic-usb-stereo', vendor='2752', alsa_card='miniDSP')

    def assertGeneric(self, **arguments):
        for channels, expected in ((None, 'generic-usb-stereo'), (2, 'generic-usb-stereo'),
                                   (4, 'generic-usb-multichannel'), (20, 'generic-usb-multichannel')):
            with self.subTest(channels=channels, **arguments):
                self.assertMatch(expected, channels=channels, **arguments)

    def test_builtin_product_lists(self):
        listed = {p.id: p.match.products for p in hp.list_profiles() if p.match.products}
        self.assertEqual(listed, {'focusrite-scarlett-2i2': ('8006', '8016', '8202', '8210', '8219')})

    def test_every_scarlett_2i2_generation(self):
        for product in ('8006', '8016', '8202', '8210', '8219'):
            for card in ('Scarlett', 'USB', 'Gen', None):
                with self.subTest(product=product, card=card):
                    self.assertMatch('focusrite-scarlett-2i2', vendor='1235', product=product,
                                     alsa_card=card, channels=2)

    def test_scarlett_2i2_card_names_without_a_product_id(self):
        for card in ('Scarlett2i2', 'Scarlett_2i2', 'Scarlett2i2_1', 'Scarlett_2i2_USB', 'S2i2', '2i2'):
            for vendor in ('1235', None):
                with self.subTest(card=card, vendor=vendor):
                    self.assertMatch('focusrite-scarlett-2i2', vendor=vendor, alsa_card=card)

    def test_other_focusrite_devices_are_not_a_2i2(self):
        # 1st to 4th generation Scarletts, then Clarett (8206, 820c) and Vocaster (8216, 8217).
        for product in ('8000', '8002', '800a', '800c', '8012', '8014', '8201', '8203', '8204', '8211',
                        '8212', '8213', '8214', '8215', '8218', '821a', '8206', '820c', '8216', '8217'):
            for card in ('Scarlett', 'Scarlett4i4', 'Scarlett18i20', 'USB', 'Gen', 'Scarlett2i2'):
                self.assertGeneric(vendor='1235', product=product, alsa_card=card)

    def test_ambiguous_scarlett_names_are_not_a_2i2(self):
        for card in ('Scarlett', 'Scarlett_1', 'Scarlett2i4', 'S2i4', 'Scarlett4i4', 'Scarlett18i20',
                     'Scarlett12i2', 'Scarlett2i20', 'ScarlettSolo', 'USB', 'Gen'):
            for vendor in ('1235', None):
                self.assertGeneric(vendor=vendor, alsa_card=card)
        for model in ('4i4_4th_Gen', '4i4_USB', '18i20_USB', '2i4_USB', 'Solo_USB'):
            self.assertGeneric(pipewire_node=f'alsa_output.usb-Focusrite_Scarlett_{model}-00.pro-output-0')
        # A contradicting product id also rules out a node name that fits.
        self.assertGeneric(vendor='1235', product='8212',
                           pipewire_node='alsa_output.usb-Focusrite_Scarlett_2i2_USB-00.analog-stereo')

    def test_minidsp_flex(self):
        for facts in ({'product': '0044', 'alsa_card': 'Flex'}, {'alsa_card': 'Flex'},
                      {'alsa_card': 'Flex_1'}, {'alsa_card': 'miniDSPFlex'}):
            with self.subTest(facts):
                self.assertMatch('minidsp-flex', vendor='2752', **facts)

    def test_other_minidsp_devices_are_not_a_flex(self):
        for product, cards in (('0007', ('U36dB', 'U18dB')), ('002b', ('UMIK2', 'UMIK-2')),
                               ('0011', ('m2x4HD', 'miniDSP2x4HD')), ('0016', ('USBStreamer',)),
                               ('0029', ('DSP',))):
            for card in (*cards, 'miniDSP'):
                self.assertGeneric(vendor='2752', product=product, alsa_card=card)
        for card in ('miniDSP', 'miniDSP_1', 'miniDSP2x4HD', 'm2x4HD', 'U36dB', 'FlexHT', 'Flex8'):
            self.assertGeneric(vendor='2752', alsa_card=card)

    def test_other_behringer_and_motu_devices(self):
        # Synthetic product ids: only a difference from the profile matters.
        for card in ('UMC204HD', 'UMC404HD', 'U192k'):
            self.assertGeneric(vendor='1397', product='0001', alsa_card=card)
            self.assertGeneric(vendor='1397', alsa_card=card)
        for card in ('M2', 'M4', 'UltraLitemk5'):
            self.assertGeneric(vendor='07fd', product='0001', alsa_card=card)

    def test_product_list_semantics(self):
        self.write(sample(id='listed', match={'vendor': 'abcd', 'products': ['1234', 'abce'],
                                              'alsa_card': 'CardX', 'pipewire_node_pattern': 'usb-Thing'}))
        node = 'alsa_output.usb-Thing-00'
        for facts, rank in (({'vendor': 'abcd', 'product': 'abce'}, 4),
                            ({'vendor': 'abcd', 'product': '9999', 'alsa_card': 'CardX',
                              'pipewire_node': node}, 0),
                            ({'product': '1234'}, 0), ({'vendor': 'abcd'}, 0),
                            ({'vendor': 'abcd', 'alsa_card': 'CardX'}, 3),
                            ({'alsa_card': 'CardX'}, 2), ({'pipewire_node': node}, 1)):
            with self.subTest(facts):
                match = hp.load_profile('listed', self.directory).match
                self.assertEqual(match.rank(**facts), rank)
        self.assertMatch('listed', vendor='ABCD', product='ABCE', extra_dirs=self.directory)

    def test_reported_channels_do_not_veto_an_exact_usb_id(self):
        # Profiles hold defaults, not limits: a device may report a wider mode than its profile.
        self.assertMatch('motu-ultralite-mk5', vendor='07fd', product='000b', channels=22)

    def test_card_name_alone(self):
        self.assertMatch('behringer-umc1820', alsa_card='UMC1820')
        self.assertMatch('motu-ultralite-mk5', alsa_card='UltraLitemk5')

    def test_pipewire_node(self):
        self.assertMatch('behringer-umc1820',
                         pipewire_node='alsa_output.usb-BEHRINGER_UMC1820_SYNTHETIC-00.pro-output-0')
        self.assertMatch('focusrite-scarlett-2i2',
                         pipewire_node='alsa_output.usb-Focusrite_Scarlett_2i2_USB-00.analog-stereo')

    def test_vendor_alone_or_contradicting_usb_id_is_not_a_match(self):
        self.assertMatch('generic-usb-stereo', vendor='1235', alsa_card='Other')
        self.assertMatch('generic-usb-stereo', vendor='ffff', alsa_card='UMC1820')
        self.assertMatch('generic-usb-multichannel', vendor='1397', product='0001',
                         alsa_card='UMC1820', channels=8)

    def test_ranking_prefers_the_more_specific_match(self):
        def add(name, **match):
            self.write(sample(id=name, match=match))
        add('d-exact', vendor='abcd', product='1234')
        add('c-vendor-card', vendor='abcd', alsa_card_pattern='^Card')
        add('b-card', alsa_card='CardX')
        add('a-node', pipewire_node_pattern='usb-Thing')
        facts = {'vendor': 'abcd', 'product': '1234', 'alsa_card': 'CardX',
                 'pipewire_node': 'alsa_output.usb-Thing-00', 'extra_dirs': self.directory}
        self.assertMatch('d-exact', **facts)
        self.assertMatch('c-vendor-card', **{**facts, 'product': '9999'})
        self.assertMatch('b-card', **{**facts, 'vendor': None, 'product': None})
        self.assertMatch('a-node', **{**facts, 'vendor': None, 'product': None, 'alsa_card': 'Other'})

    def test_override(self):
        self.assertMatch('minidsp-flex', vendor='1397', product='0514', override='minidsp-flex')
        self.assertMatch('generic-usb-stereo', channels=8, override='generic-usb-stereo')
        for unknown in ('no-such-dac', '', '../behringer-umc1820'):
            with self.subTest(unknown), self.assertRaisesRegex(ValueError, 'unknown hardware profile'):
                hp.match_profile(vendor='1397', product='0514', override=unknown)

    def test_generic_fallback(self):
        # Vendor ids of real DACs; the products are synthetic because none has a profile.
        for card, vendor in (('Schiit', '30be'), ('Topping', '152a'), ('Apple', '05ac')):
            for channels in (None, 1, 2):
                with self.subTest(card, channels=channels):
                    self.assertMatch('generic-usb-stereo', vendor=vendor, product='0001',
                                     alsa_card=card, channels=channels)
        self.assertMatch('generic-usb-stereo')
        for channels in (3, 4, 6, 8, 16):
            self.assertMatch('generic-usb-multichannel', vendor='30be', channels=channels)
        for channels in (0, -1, True, '8', 2.0):
            with self.subTest(channels), self.assertRaisesRegex(ValueError, 'channels'):
                hp.match_profile(channels=channels)


class ExtraDirectoryTests(TemporaryDirectoryCase):
    def test_single_directory_or_list(self):
        self.write(sample())
        for extra in (self.directory, str(self.directory), [self.directory]):
            with self.subTest(type(extra)):
                self.assertEqual(hp.load_profile('test-dac', extra_dirs=extra).name, 'Test DAC')
                self.assertEqual([p.id for p in hp.list_profiles(extra)],
                                 sorted([*EXPECTED, 'test-dac']))
                self.assertEqual(hp.match_profile('abcd', '1234', extra_dirs=extra).id, 'test-dac')
                self.assertEqual(hp.match_profile(override='test-dac', extra_dirs=extra).id, 'test-dac')
        with self.assertRaisesRegex(ValueError, 'unknown hardware profile'):
            hp.load_profile('test-dac')

    def test_user_profile_wins_an_equal_match(self):
        self.write(sample(id='zz-my-umc', match={'vendor': '1397', 'product': '0514'}))
        self.assertEqual(hp.match_profile('1397', '0514', extra_dirs=self.directory).id, 'zz-my-umc')

    def test_errors_name_the_problem(self):
        with self.assertRaisesRegex(ValueError, 'directory not found'):
            hp.list_profiles(self.directory/'absent')
        path = self.write(sample(id='behringer-umc1820'))
        with self.assertRaisesRegex(ValueError, 'duplicate hardware profile id'):
            hp.list_profiles(self.directory)
        path.unlink()
        for text in ('{', '[]', '{"schema": 1, "schema": 1}', ' ' * (hp.MAX_BYTES + 1)):
            self.write(text, 'broken.json')
            with self.subTest(text[:30]), self.assertRaisesRegex(ValueError, 'broken.json'):
                hp.list_profiles(self.directory)

    def test_installed_location_fallback(self):
        prefix = self.directory/'venv'
        installed = prefix/'share/garage-audio/hardware-profiles'
        installed.mkdir(parents=True)
        package = prefix/'lib/python3/site-packages/garage_audio/hardware_profile.py'
        with patch.object(hp, '__file__', str(package)):
            with patch.object(hp.sys, 'prefix', str(prefix)):
                self.assertEqual(hp.builtin_directory(), installed)
            with patch.object(hp.sys, 'prefix', str(self.directory/'other')):
                self.assertEqual(hp.builtin_directory().resolve(), installed.resolve())
                installed.rmdir()
                with self.assertRaisesRegex(FileNotFoundError, 'not found'):
                    hp.builtin_directory()


class ValidationTests(unittest.TestCase):
    def test_sample_is_valid(self):
        p = hp.HardwareProfile.from_dict(sample())
        self.assertEqual((p.sub_outputs, p.capture_optional, p.notes, p.match.pcm), (None, True, '', 0))

    def test_invalid_profiles(self):
        playback = sample()['playback']
        cases = {
            'schema': [{'schema': 2}, {'schema': 0}, {'schema': True}, {'schema': '1'}],
            'id': [{'id': 'Not A Slug'}, {'id': '../x'}, {'id': ''}, {'id': 7}],
            'name': [{'name': ' '}],
            'status': [{'status': 'tested'}, {'status': None}],
            '^outputs': [{'outputs': [4, 5]}, {'outputs': [0, 1]}, {'outputs': [1, 1]}, {'outputs': []},
                         {'outputs': [1]}, {'outputs': [1, 2.0]}, {'outputs': [True, 2]}, {'outputs': '12'}],
            'sub_outputs': [{'sub_outputs': [1, 2, 5]}, {'sub_outputs': [1, 2, 2]},
                            {'sub_outputs': [1, 2]}, {'sub_outputs': [2, 3, 4]}],
            'capture_optional': [{'capture_optional': 1}],
            'notes': [{'notes': None}],
            'unknown keys surprise': [{'surprise': 1}],
            'match.vendor': [{'match': {'vendor': '1397X'}}, {'match': {'vendor': 'ABCD'}}],
            'match.product': [{'match': {'product': '0514'}}],
            'match.products: non-empty list': [
                {'match': {'vendor': 'abcd', 'products': value}} for value in ([], '1234', 1234, {'1234': 1})],
            'match.products: non-empty string': [
                {'match': {'vendor': 'abcd', 'products': value}} for value in ([1234], [None], ['1234', ''])],
            'match.products: malformed': [
                {'match': {'vendor': 'abcd', 'products': [value]}} for value in ('ABCD', '123', '12345', 'wxyz')],
            'match.products: duplicate': [{'match': {'vendor': 'abcd', 'products': ['1234', '1234']}}],
            'match.products: requires match.vendor': [{'match': {'products': ['1234']}}],
            'match.products: excludes match.product': [
                {'match': {'vendor': 'abcd', 'product': '1234', 'products': ['1234']}}],
            'match.alsa_card': [{'match': {'alsa_card': 'a,DEV=1'}}],
            'match.alsa_card_pattern': [{'match': {'alsa_card_pattern': '('}}],
            'match.pcm': [{'match': {'pcm': -1}}],
            'match: unknown keys': [{'match': {'serial': 'X'}}],
            'match: JSON object': [{'match': []}],
            'playback: missing keys rate': [{'playback': {'channels': 2, 'format': 'S32_LE'}}],
            'playback.channels': [{'playback': {**playback, 'channels': 0}}],
            'playback.format: unsupported': [{'playback': {**playback, 'format': 'S24LE3'}}],
            'playback.rate': [{'playback': {**playback, 'rate': 44}}],
            'playback.supported_formats': [
                {'playback': {**playback, 'supported_formats': ['S32_LE', 'MP3']}},
                {'playback': {**playback, 'supported_formats': ['S16_LE']}},
                {'playback': {**playback, 'supported_formats': ['S32_LE', 'S32_LE']}}],
            'playback.supported_channels': [{'playback': {**playback, 'supported_channels': [2]}}],
        }
        for message, changes in cases.items():
            for change in changes:
                with self.subTest(change), self.assertRaisesRegex(ValueError, message):
                    hp.HardwareProfile.from_dict(sample(**change))
        for key in ('schema', 'id', 'name', 'status', 'match', 'playback', 'outputs'):
            value = sample()
            del value[key]
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, 'missing keys ' + key):
                hp.HardwareProfile.from_dict(value)


class HelperTests(unittest.TestCase):
    def test_alsa_device(self):
        umc, generic = map(hp.load_profile, ('behringer-umc1820', 'generic-usb-stereo'))
        self.assertEqual(umc.alsa_device(), 'hw:CARD=UMC1820,DEV=0')
        self.assertEqual(generic.alsa_device('DAC', 1), 'hw:CARD=DAC,DEV=1')
        for arguments in ((), ('a,DEV=1',), ('',), ('DAC', -1), ('DAC', '0')):
            with self.subTest(arguments), self.assertRaises(ValueError):
                generic.alsa_device(*arguments)

    def test_policy(self):
        generic = hp.load_profile('generic-usb-multichannel')
        identity = {'vendor': '30be', 'product': '0001', 'serial': 'SYNTHETIC0001', 'alsa_card': 'DAC'}
        self.assertEqual(generic.to_policy_dict(identity, 2000, 2001, outputs=[1, 2, 3]), {
            'version': 2, 'identity': {**identity, 'pcm': 0},
            'capabilities': {'channels': 8, 'format': 'S32_LE', 'samplerate': 48000},
            'device_uid': 2000, 'device_gid': 2001, 'outputs': [1, 2, 3]})
        port = {'kind': 'usb-port', 'path': '1-2.3'}
        policy = generic.to_policy_dict({**identity, 'serial': None, 'binding': port})
        self.assertNotIn('serial', policy['identity'])
        self.assertEqual(policy['identity']['binding'], port)
        self.assertEqual((policy['device_uid'], policy['device_gid'], policy['outputs']),
                         (1002, 1003, [1, 2]))
        json.dumps(policy)
        for bad in ({}, None, {**identity, 'extra': 1}, {**identity, 'vendor': 'nope'},
                    {**identity, 'serial': ''}, {**identity, 'serial': None}, {**identity, 'binding': port}):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, 'identity'):
                generic.to_policy_dict(bad)
        for outputs in ([1, 9], [1, 1], [], [1], [1, 2, 3, 4, 5]):
            with self.subTest(outputs), self.assertRaisesRegex(ValueError, 'outputs'):
                generic.to_policy_dict(identity, outputs=outputs)
        four = generic.to_policy_dict(identity, outputs=[1, 2, 3, 4], layout='2.2')
        self.assertEqual((four['outputs'], four['layout']), ([1, 2, 3, 4], '2.2'))
        self.assertNotIn('layout', policy)
        for outputs, layout in (([1, 2, 3, 4], None), ([1, 2, 3, 4], '2.1'), ([1, 2, 3], 'bi-amp'), (None, '2.2')):
            with self.subTest(outputs=outputs, layout=layout), self.assertRaisesRegex(ValueError, 'layout'):
                generic.to_policy_dict(identity, outputs=outputs, layout=layout)
        stereo = generic.to_policy_dict(identity, capabilities={'channels': 2, 'format': 'S16_LE'})
        self.assertEqual(stereo['capabilities'], {'channels': 2, 'format': 'S16_LE', 'samplerate': 48000})
        for wrong in ({'channels': 33}, {'channels': 1}, {'samplerate': 384000}, {'format': 'MP3'}, {'bits': 24}):
            with self.subTest(wrong), self.assertRaisesRegex(ValueError, 'capabilities'):
                generic.to_policy_dict(identity, capabilities=wrong)

    def test_policy_layouts_and_tweeter_floor_agree_with_the_compiler(self):
        self.assertEqual(set(hp.POLICY_LAYOUTS), set(hp.POLICY_OUTPUTS))
        self.assertEqual({(count, layout) for count, layouts in hp.POLICY_LAYOUTS.items() for layout in layouts},
                         {(len(roles), layout) for layout, roles in audio_config.LAYOUTS.items()})
        self.assertEqual(audio_device.TWEETER_FLOOR_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual(audio_device.TWEETER_FLOOR_HZ, 800)

    def test_policy_layout(self):
        self.assertIsNone(hp.policy_layout(None))
        for value, layout in (({'outputs': [3, 4]}, '2.0'), ({'outputs': [3, 4, 5]}, '2.1'),
                              ({'outputs': [1, 2, 3, 4], 'layout': 'bi-amp'}, 'bi-amp')):
            self.assertEqual(hp.policy_layout(value), layout)

    def test_the_policy_writer_and_the_loader_share_one_schema(self):
        for profile in hp.list_profiles():
            identity = {'vendor': '30be', 'product': '0001', 'alsa_card': 'DAC', 'serial': 'A-1.b:2_c'}
            policy = profile.to_policy_dict(identity)
            with self.subTest(profile.id):
                self.assertIs(audio_device.validate_policy(policy), policy)
                self.assertEqual(audio_device.validate_policy({**policy, 'profile_id': profile.id})['profile_id'], profile.id)


if __name__ == '__main__':
    unittest.main()
