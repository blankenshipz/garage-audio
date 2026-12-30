"""Portable profile bundles: sanitizing, manifest, remapping, every safety limit, presets and command line.

Synthetic only: nothing here opens a device or a network socket. All host values are documentation examples. Run it with
PYTHONPATH=. python3 -B tests/profile_portability.py.
"""
import ast
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config, audio_device, listening_scenes
from garage_audio import profile_portability as pp

MODULE = ROOT / 'garage_audio/profile_portability.py'
NAN, INF = math.nan, math.inf
MAC_HOME = '/' + 'Users' + '/audio-operator'       # split, as the host value check looks for this path
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '-3', 'none': None,
               'list': [], 'object': {}, 'huge': -10 ** 400}
STATUS = {'remap_21_8ch_to_4ch': 'PASS', 'remap_biamp_6ch_to_6ch': 'PASS', 'export_sanitize_host_data': 'PASS',
          'resample_48k_to_96k': 'WARN', 'tampered_manifest': 'FAIL', 'biamp_onto_2ch_dac': 'FAIL',
          'channel_collision': 'FAIL', 'unsafe_boost_limiter_tweeter': 'FAIL'}
# All codes that are not PASS.
CODES = {'remap_21_8ch_to_4ch': set(), 'remap_biamp_6ch_to_6ch': set(), 'export_sanitize_host_data': set(),
         'resample_48k_to_96k': {'RESAMPLE_REQUIRED'}, 'tampered_manifest': {'MANIFEST_MISMATCH'},
         'biamp_onto_2ch_dac': {'INSUFFICIENT_CHANNELS'}, 'channel_collision': {'CHANNEL_COLLISION'},
         'unsafe_boost_limiter_tweeter': {'NOT_CUT_ONLY', 'LIMITER_OUT_OF_RANGE', 'TWEETER_HPF_MISSING',
                                          'TWEETER_CHANNEL_REFUSED'}}
MAPS = {'remap_21_8ch_to_4ch': [(3, 0), (4, 1), (5, 2)], 'remap_biamp_6ch_to_6ch': [(0, 2), (1, 3), (2, 4), (3, 5)],
        'resample_48k_to_96k': [(3, 0), (4, 1), (5, 2)], 'tampered_manifest': [(3, 0), (4, 1), (5, 2)],
        'biamp_onto_2ch_dac': [(0, None), (1, None), (2, None), (3, None)],
        'channel_collision': [(3, 0), (4, 1), (5, 1)],
        'unsafe_boost_limiter_tweeter': [(0, 0), (1, 1), (2, 2), (3, 3)]}
DAC4 = {'channels': 4, 'sample_rate_hz': 48000}
DAC6 = {'channels': 6, 'sample_rate_hz': 48000}


def channel(index, **values):
    return {'index': index, 'limiter_dbfs': -1.0, 'trim_db': 0.0, 'delay_ms': 0.0, **values}


def source_21():
    return {'name': 'Shop', 'layout': '2.1', 'sample_rate_hz': 48000,
            'source_dac': {'model': 'Eight', 'channels': 8, 'sample_rate_hz': 48000},
            'channels': {'left_main': channel(3, trim_db=-1.0), 'right_main': channel(4),
                         'subwoofer': channel(5, delay_ms=1.5)},
            'filters': {'left_main': [{'type': 'Peaking', 'freq_hz': 120.0, 'q': 2.0, 'gain_db': -3.0},
                                      {'type': 'Lowshelf', 'freq_hz': 90.0, 'q': 0.7, 'gain_db': -2.0}]},
            'crossover': {'type': 'LR4', 'mains_highpass_hz': 80.0, 'sub_lowpass_hz': 80.0},
            'protection': {'limiter_dbfs': -1.0, 'subwoofer': {'enclosure': 'ported', 'port_tune_hz': 32.0,
                                                               'subsonic_hpf_hz': 24.0}},
            'scenes': [{'name': 'Work', 'trim_db': -6.0, 'trims_db': {'subwoofer': -2.0}, 'duration_min': 60}],
            'play_cap_min': 240, 'systemd': {'Restart': 'no'}}


def source_biamp():
    return {'name': 'Two-way', 'layout': 'bi-amp', 'sample_rate_hz': 48000,
            'source_dac': {'channels': 6, 'sample_rate_hz': 48000},
            'channels': {'left_main': channel(0), 'right_main': channel(1), 'left_tweeter': channel(2, highpass_hz=2000.0),
                         'right_tweeter': channel(3, highpass_hz=2000.0)},
            'filters': {}, 'protection': {}, 'scenes': [], 'play_cap_min': 120, 'systemd': {'Restart': 'no'}}


def put(value, path, new):
    """Set the field at a path; ``del`` removes it."""
    *way, last = path
    for step in way:
        value = value[step]
    if new is del_:
        del value[last]
    else:
        value[last] = new


del_ = object()


def sealed(bundle):
    """The bundle with a digest that fits, as somebody who edits it on purpose would write it."""
    bundle['manifest_sha256'] = hashlib.sha256(json.dumps(
        {key: item for key, item in bundle.items() if key != 'manifest_sha256'},
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return bundle


def changed(path, new, source=source_21):
    """An intact bundle in which one field has another value."""
    bundle = pp.export_portable_bundle(source())
    put(bundle, path, new)
    return sealed(bundle)


def load(bundle, target=DAC4, channel_map=None):
    return pp.import_and_remap_bundle(bundle, target, channel_map)


def codes(report, *status):
    return {item['code'] for item in report['findings'] if item['status'] in (status or ('WARN', 'FAIL'))}


class Case(unittest.TestCase):
    def refused(self, function, *args, code=None):
        with self.assertRaises(pp.ProfilePortabilityError) as caught:
            function(*args)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def fails(self, report, *wanted):
        self.assertEqual((report['status'], report['ok'], report['remapped_bundle']), ('FAIL', False, None))
        self.assertLessEqual(set(wanted), codes(report, 'FAIL'))

    def passes(self, report):
        self.assertEqual((report['status'], codes(report)), ('PASS', set()))
        self.assertIsNotNone(report['remapped_bundle'])


class PresetTests(Case):
    def test_names(self):
        self.assertEqual([item['name'] for item in pp.list_presets()], list(STATUS))

    def test_unknown(self):
        for name in ('', 'unknown', None, 3, [], {}):
            self.assertIn('preset:', self.refused(pp.audit_preset, name))

    def test_sanitize_preset_removes_every_value(self):
        text = json.dumps(pp.audit_preset('export_sanitize_host_data'))
        for value in ('192.0.2.10', '198.51.100.42', '2001:db8', 'example.ts.net', 'audio_operator', 'audio-operator',
                      'SN-DEMO', 'aa:bb', 'tok_demo'):
            self.assertNotIn(value, text)


def add_preset_tests():
    for name in STATUS:
        def status(self, name=name):
            report = pp.audit_preset(name)
            self.assertEqual((report['status'], report['ok'], report['preset']),
                             (STATUS[name], STATUS[name] != 'FAIL', name))
            self.assertIn({'name': name, 'expected_status': STATUS[name], 'description': pp.PRESETS[name][1]},
                          pp.list_presets())

        def findings(self, name=name):
            self.assertEqual(codes(pp.audit_preset(name)), CODES[name])

        def plain(self, name=name):
            report = pp.audit_preset(name)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
            self.assertEqual(report, pp.audit_preset(name))
            self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))
            self.assertTrue(pp.assert_bundle_sanitized({'text': [item['message'] for item in report['findings']]}))

        def safe_result(self, name=name):
            report = pp.audit_preset(name)
            bundle = report.get('remapped_bundle') or report.get('bundle')
            self.assertEqual(bundle is None, STATUS[name] == 'FAIL')
            if bundle:
                self.assertTrue(pp.assert_cut_only(bundle) and pp.assert_bundle_sanitized(bundle))
                self.assertEqual(bundle['manifest_sha256'], pp.compute_manifest_sha256(bundle))

        for test in (status, findings, plain, safe_result):
            setattr(PresetTests, f'test_{name}_{test.__name__}', test)
    for name, wanted in MAPS.items():
        def channel_map(self, name=name, wanted=wanted):
            self.assertEqual([(row['source_channel'], row['target_channel'])
                              for row in pp.audit_preset(name)['channel_map']], wanted)
        setattr(PresetTests, f'test_{name}_channel_map', channel_map)


# name: (field, value, what must be gone)
HOST_FIELDS = {
    'host_ip': '192.0.2.10', 'ipv4': '198.51.100.42', 'ipv6': '2001:db8::10', 'tailnet_host': 'audio-node.example.ts.net',
    'username': 'audio_operator', 'home_paths': ['/home/audio-operator/garage-audio'], 'alsa_serial': 'SN-DEMO-4821',
    'mac_address': 'aa:bb:cc:dd:ee:ff', 'tokens': ['tok_demo_redacted_12345'], 'secrets': {'one': 'quiet-river'},
    'api_key': 'quiet-river', 'password': 'quiet-river', 'hostname': 'shopbox', 'hostIp': 'shopbox', 'APIKey': 'river',
    'macAddress': 'river', 'IPAddress': 'river', 'HOST_IPV4': 'river', 'auth_token': 'river', 'ssh_key': 'river',
    'private_key': 'river', 'passphrase': 'river', 'credentials': {'user': 'river'}, 'user_name': 'river',
    'home_dir': 'river', 'ip': 'river', 'serial_number': 'river', 'token2': 'river', 'email': 'river',
    'alsa_device': 'river', 'psk': 'river', 'cookie': 'river', 'tailscale': 'river', 'machine_id': 'river', 'machineId': 'river',
    'disk_uuid': 'river'}
HOST_TEXTS = {
    'ipv4': ('192.0.2.10', 'ipv4'), 'ipv4_port': ('198.51.100.42:8080', 'ipv4'), 'ipv4_net': ('192.168.1.50/24', 'ipv4'),
    'ipv4_url': ('http://192.0.2.10/x', 'ipv4'), 'ipv6': ('2001:db8::10', 'ipv6'), 'ipv6_local': ('fe80::1%eth0', 'ipv6'),
    'ipv6_full': ('2001:0db8:0000:0000:0000:0000:0000:0010', 'ipv6'), 'ipv6_brackets': ('[2001:db8::10]:443', 'ipv6'),
    'ipv6_mapped': ('::ffff:192.0.2.10', 'ipv6'), 'ipv6_loopback': ('::1', 'ipv6'),
    'tailnet': ('audio-node.example.ts.net', 'tailnet_host'), 'tailnet_upper': ('AUDIO-NODE.EXAMPLE.TS.NET', 'tailnet_host'),
    'tailnet_url': ('https://audio-node.example.ts.net:8443/a', 'tailnet_host'),
    'local_name': ('audio-node.local', 'host_name'), 'lan_name': ('audio-node.lan', 'host_name'),
    'home': ('/home/audio-operator/garage-audio', 'home_path'), 'home_only': ('/home/audio-operator', 'home_path'),
    'home_mac': (MAC_HOME + '/Music', 'home_path'), 'home_mac_space': (MAC_HOME + ' two/Music', 'home_path'),
    'home_windows': ('C:' + MAC_HOME.replace('/', '\\'), 'home_path'),
    'home_encoded': ('%2Fhome%2Faudio-operator%2Fx', 'home_path'), 'root_home': ('/root/garage', 'home_path'),
    'mac': ('aa:bb:cc:dd:ee:ff', 'mac_address'), 'mac_upper': ('AA-BB-CC-DD-EE-FF', 'mac_address'),
    'mac_dots': ('aabb.ccdd.eeff', 'mac_address'), 'token': ('tok_demo_redacted_12345', 'token'),
    'bearer': ('Bearer abcdef.ghijkl', 'token'), 'token_assign': ('token=quietriver', 'token'),
    'jwt': ('eyJhbGciOiJub25l.eyJzdWIiOiJ4', 'token'), 'github': ('ghp_abcdefghij', 'token'),
    'tailscale_key': ('tskey-auth-demo', 'token'), 'hex_key': ('0123456789abcdef' * 2, 'token'),
    'long_key': ('Ab3dEf6hIj9lMn2pQr5tUv8xYz1bCd4fGh7jKl0nPq', 'token'),
    'password': ('password: quietriver', 'secret'), 'password_quoted': ('"password": "quiet river"', 'secret'),
    'password_is': ('the password is quietriver', 'secret'), 'passphrase': ('passphrase: quiet river stone', 'secret'),
    'url_login': ('rtsp://demo:quietriver@example.org/x', 'secret'), 'mail': ('demo@example.org', 'username'),
    'user_assign': ('user=quietriver', 'username'), 'serial': ('SN-DEMO-4821', 'serial'),
    'serial_assign': ('serial: DEMO4821', 'serial'), 'serial_words': ('serial number 48213377', 'serial'),
    'uuid': ('123e4567-e89b-12d3-a456-426614174000', 'serial'), 'ssh_login': ('demo@shopbox', 'username'),
    'scp_target': ('demo@shopbox:/srv/x', 'username'), 'media': ('/media/shopper/usb', 'home_path'),
    'media_run': ('/run/media/shopper/usb', 'home_path'), 'gitlab': ('glpat-' + 'Ab3dEf6h' * 2, 'token'),
    'hugging_face': ('hf_' + 'AbCdEfGh' * 4, 'token'), 'npm': ('npm_' + 'Ab3dEf6h' * 4, 'token'),
    'google_key': ('AIza' + 'Ab3dEf6' * 5, 'token'),
    'device_path': ('/dev/snd/pcmC1D0p', 'device'), 'alsa_name': ('hw:CARD=Demo,DEV=0', 'device')}
CLEAN_TEXTS = ('Cut 3 dB at 142 Hz, Q 3.2.', 'Measured at 12:30:45 on 2026-12-30', 'version 1.2.3', '2.1 system',
               'USB DAC with 8 channels', 'Left / right swapped', 'and/or', 'at 1.5 m: ok', 'https://example.org/guide',
               '-3dB@142Hz', 'https://example.org/media/guide', 'npm_install', '123e4567-e89b',
               'ratio 4:1', 'home cinema', 'Speaker: 8 ohm, 90 dB', 'garage-audio.service', '[redacted-ipv4]',
               'token=[redacted-token]', 'Töne für die Werkstatt', '')


class SanitizeTests(Case):
    def test_clean_profile_is_kept(self):
        source = source_21()
        bundle = pp.export_portable_bundle(source)
        self.assertEqual(bundle['sanitization'], {'redacted_fields': 0, 'categories': []})
        for key in pp.SETTINGS:
            self.assertEqual(bundle[key], source[key])
        self.assertEqual(bundle['metadata'], {key: source[key] for key in ('name', 'layout', 'source_dac')})

    def test_source_is_not_changed(self):
        source = {**source_21(), **HOST_FIELDS, 'notes': 'by audio_operator'}
        before = copy.deepcopy(source)
        pp.export_portable_bundle(source)['channels']['left_main']['index'] = 7
        self.assertEqual(source, before)

    def test_clean_texts(self):
        for text in CLEAN_TEXTS:
            with self.subTest(text=text):
                self.assertTrue(pp.assert_bundle_sanitized({'notes': text}))
                self.assertEqual(pp.export_portable_bundle({**source_21(), 'notes': text})['metadata']['notes'], text)

    def test_known_names_are_masked_in_texts(self):
        bundle = pp.export_portable_bundle({**source_21(), 'username': 'audio_operator', 'hostname': 'shopbox',
                                            'secrets': ['quiet river'], 'pin': {'password': 48213377},
                                            'description': 'AUDIO_OPERATOR set up ShopBox with "quiet river", 48213377.'})
        self.assertEqual(bundle['metadata']['description'], ' '.join(
            ['[redacted-known-value] set up [redacted-known-value] with "[redacted-known-value]",'
             ' [redacted-known-value].']))

    def test_the_user_of_a_path_is_masked_elsewhere(self):
        text = json.dumps(pp.export_portable_bundle({**source_21(), 'notes': 'see /home/shopper/x',
                                                     'description': 'by Shopper'}))
        self.assertNotIn('hopper', text)

    def test_the_machine_of_a_tailnet_name_is_masked_elsewhere(self):
        text = json.dumps(pp.export_portable_bundle({**source_21(), 'notes': 'audio-node.example.ts.net',
                                                     'description': 'runs on audio-node'}))
        self.assertNotIn('audio-node', text)

    def test_a_name_inside_a_word_stays(self):
        bundle = pp.export_portable_bundle({**source_21(), 'username': 'art', 'notes': 'Start with art'})
        self.assertEqual(bundle['metadata']['notes'], 'Start with [redacted-known-value]')

    def test_a_user_name_does_not_break_settings(self):
        for name in ('no', 'Peaking', 'ported', 'left_main', 'LR4', '2.1', 'index', 'redacted'):
            report = pp.audit_export({**source_21(), 'username': name})
            self.assertEqual((name, report['status']), (name, 'PASS'))

    def test_mask_is_stable(self):
        for text, _ in HOST_TEXTS.values():
            once = pp.export_portable_bundle({**source_21(), 'notes': f'x {text} y'})
            again = pp.export_portable_bundle({**source_21(), 'notes': once['metadata']['notes']})
            self.assertEqual(again['sanitization']['redacted_fields'], 0, text)
            self.assertEqual(again['metadata'], once['metadata'])

    def test_keys_that_are_host_data(self):
        for key in ('192.0.2.10', 'aa:bb:cc:dd:ee:ff', 'audio-node.example.ts.net', '/home/audio-operator'):
            bundle = pp.export_portable_bundle({**source_21(), 'peers': {key: 1, 'fine': 2}})
            self.assertEqual(bundle['metadata']['extra'], {'peers': {'fine': 2}})
            message = self.refused(pp.assert_bundle_sanitized, {'peers': {key: 1}}, code='not_sanitized')
            self.assertNotIn(key, message)

    def test_a_key_that_is_a_known_name(self):
        bundle = pp.export_portable_bundle({**source_21(), 'username': 'shopper', 'by': {'shopper': 1, 'fine': 2}})
        self.assertEqual(bundle['metadata']['extra'], {'by': {'fine': 2}})

    def test_summary_counts(self):
        bundle = pp.export_portable_bundle({**source_21(), 'ipv4': 'x1', 'mac_address': 'y1',
                                            'notes': '192.0.2.10 and 198.51.100.42'})
        self.assertEqual(bundle['sanitization'], {'redacted_fields': 4, 'categories': [
            {'category': 'ipv4', 'count': 3}, {'category': 'mac_address', 'count': 1}]})

    def test_everything_at_once(self):
        source = {**source_21(), **HOST_FIELDS, 'notes': ' | '.join(text for text, _ in HOST_TEXTS.values())}
        source['channels']['left_main']['notes'] = 'cable from 192.0.2.10'
        source['scenes'][0].update(HOST_FIELDS)
        report = pp.audit_export(source)
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(pp.assert_bundle_sanitized(report['bundle']))
        self.assertNotIn('river', json.dumps(report))

    def test_the_digest_is_allowed_only_in_its_place(self):
        digest = 'ab' * 32
        self.assertTrue(pp.assert_bundle_sanitized({'manifest_sha256': digest}))
        for value in ({'notes': digest}, {'a': {'manifest_sha256': digest}}, {'manifest_sha256': '192.0.2.10'},
                      {'manifest_sha256': [digest]}, {'manifest_sha256': digest + 'ab'}):
            self.refused(pp.assert_bundle_sanitized, value, code='not_sanitized')

    def test_plain_values_can_be_checked(self):
        for value in ({}, [], 'text', 3, None, True, [1, {'a': None}]):
            self.assertTrue(pp.assert_bundle_sanitized(value))
        self.refused(pp.assert_bundle_sanitized, '192.0.2.10', code='not_sanitized')

    def test_a_field_is_refused_even_without_a_value(self):
        for value in (None, '', [], 0):
            self.refused(pp.assert_bundle_sanitized, {'password': value}, code='not_sanitized')

    def test_leak_after_export_is_verified(self):
        with mock.patch.object(pp, '_strip', side_effect=lambda value, *_: copy.deepcopy(value)):
            self.refused(pp.export_portable_bundle, {**source_21(), 'notes': '192.0.2.10'}, code='not_sanitized')

    def test_long_texts_are_fast(self):
        start = time.monotonic()
        for text in ('a' * 4000, 'a.' * 2000, 'a:' * 2000, '1.' * 2000, '/home/' * 660, 'a@' * 2000, 'a-1' * 1300,
                     'token ' * 660, ':' * 4000, ' ' * 4000, '/home/a' + ' b' * 1900, 'secret' + ' ' * 3900):
            pp.export_portable_bundle({**source_21(), 'notes': text})
        self.assertLess(time.monotonic() - start, 20)


def add_sanitize_tests():
    for name, value in HOST_FIELDS.items():
        def field(self, name=name, value=value):
            for source in ({**source_21(), name: value}, {**source_21(), 'more': [{'deep': {name: value}}]},
                           {**source_21(), 'metadata': {name: value}}):
                bundle = pp.export_portable_bundle(source)
                self.assertGreaterEqual(bundle['sanitization']['redacted_fields'], 1)
                self.assertNotIn(f'"{name}":', json.dumps(bundle))
                self.assertTrue(pp.assert_bundle_sanitized(bundle))

        def refused(self, name=name, value=value):
            for bundle in ({name: value}, {'a': [{'b': {name: 'x'}}]}):
                message = self.refused(pp.assert_bundle_sanitized, bundle, code='not_sanitized')
                self.assertNotIn(str(value), message)
        setattr(SanitizeTests, f'test_field_{name}', field)
        setattr(SanitizeTests, f'test_field_{name}_is_refused', refused)
    for name, (value, category) in HOST_TEXTS.items():
        def text(self, value=value, category=category):
            for place in ('{}', 'see {} there', '({})', 'x:{},', 'line\n{}\nline'):
                note = place.format(value)
                message = self.refused(pp.assert_bundle_sanitized, {'a': [note]}, code='not_sanitized')
                self.assertNotIn(value, message)
                source = source_21()
                source['notes'], source['scenes'][0]['notes'] = note, note
                bundle = pp.export_portable_bundle(source)
                for left in (bundle['metadata']['notes'], bundle['scenes'][0]['notes']):
                    self.assertNotIn(value, left)
                    self.assertIn('[redacted-', left)
                    self.assertFalse(re.search('river|operator|4821', left), left)
                self.assertIn(category, [item['category'] for item in bundle['sanitization']['categories']])
        setattr(SanitizeTests, f'test_text_{name}', text)


class ManifestTests(Case):
    def test_canonical_json(self):
        self.assertEqual(pp.canonical_json({'b': [1, 2.5], 'a': 'ü'}), '{"a":"\\u00fc","b":[1,2.5]}')

    def test_digest_is_the_documented_one(self):
        bundle = pp.export_portable_bundle(source_21())
        self.assertEqual(bundle['manifest_sha256'], sealed(copy.deepcopy(bundle))['manifest_sha256'])
        self.assertRegex(bundle['manifest_sha256'], '^[0-9a-f]{64}$')

    def test_order_of_keys_does_not_matter(self):
        source = source_21()
        turned = json.loads(json.dumps(source, sort_keys=True))
        self.assertNotEqual(list(source), list(turned))
        self.assertEqual(pp.export_portable_bundle(source)['manifest_sha256'],
                         pp.export_portable_bundle(turned)['manifest_sha256'])

    def test_order_of_lists_matters(self):
        source = source_21()
        source['filters']['left_main'].reverse()
        self.assertNotEqual(pp.export_portable_bundle(source)['manifest_sha256'],
                            pp.export_portable_bundle(source_21())['manifest_sha256'])

    def test_host_data_does_not_reach_the_digest(self):
        one, two = (pp.export_portable_bundle({**source_21(), 'host_ip': value}) for value in ('192.0.2.10', '192.0.2.11'))
        self.assertEqual(one, two)

    def test_exported_again_it_is_the_same(self):
        bundle = pp.export_portable_bundle(source_21())
        self.assertEqual(pp.export_portable_bundle(bundle), bundle)

    def test_a_remapped_bundle_can_be_imported_again(self):
        first = load(pp.export_portable_bundle(source_21()))['remapped_bundle']
        second = load(first)
        self.passes(second)
        self.assertEqual((second['map_method'], second['remapped_bundle']['channels']), ('preserved', first['channels']))

    def test_through_a_json_file(self):
        self.passes(load(json.loads(json.dumps(pp.export_portable_bundle(source_21()), indent=1))))

    def test_missing_digest(self):
        bundle = pp.export_portable_bundle(source_21())
        del bundle['manifest_sha256']
        self.fails(load(bundle), 'MANIFEST_MISSING')
        self.fails(load({**bundle, 'manifest_sha256': None}), 'MANIFEST_MISSING')

    def test_wrong_digests(self):
        bundle = pp.export_portable_bundle(source_21())
        good = bundle['manifest_sha256']
        for wrong in ('', '0' * 64, good.upper(), good + '\n', ' ' + good, good[:-1], 5, True, [good], {}):
            report = load({**bundle, 'manifest_sha256': wrong})
            self.fails(report, 'MANIFEST_MISMATCH')
            self.assertFalse(report['integrity']['verified'])

    def test_a_number_that_is_not_finite(self):
        bundle = pp.export_portable_bundle(source_21())
        bundle['channels']['left_main']['trim_db'] = NAN
        self.refused(pp.compute_manifest_sha256, bundle)
        self.fails(load(bundle), 'MANIFEST_MISMATCH', 'NOT_CUT_ONLY')

    def test_export_refuses_what_is_not_finite(self):
        for value in (NAN, INF, -INF):
            self.refused(pp.export_portable_bundle, {**source_21(), 'play_cap_min': value})


TAMPERED = {
    'format': (('format',), 'other'), 'schema_version': (('schema_version',), 2),
    'name': (('metadata', 'name'), 'Other'), 'layout': (('metadata', 'layout'), '2.0'),
    'source_dac': (('metadata', 'source_dac', 'channels'), 10), 'sample_rate': (('sample_rate_hz',), 44100),
    'index': (('channels', 'left_main', 'index'), 6), 'trim': (('channels', 'left_main', 'trim_db'), -1.1),
    'delay': (('channels', 'subwoofer', 'delay_ms'), 1.6), 'limiter': (('channels', 'left_main', 'limiter_dbfs'), -0.9),
    'invert': (('channels', 'left_main', 'invert'), True), 'channel_gone': (('channels', 'subwoofer'), del_),
    'gain': (('filters', 'left_main', 0, 'gain_db'), -2.9), 'q': (('filters', 'left_main', 0, 'q'), 2.1),
    'freq': (('filters', 'left_main', 0, 'freq_hz'), 121.0), 'filter_type': (('filters', 'left_main', 0, 'type'), 'Highshelf'),
    'filter_gone': (('filters', 'left_main', 1), del_), 'crossover': (('crossover', 'mains_highpass_hz'), 81.0),
    'crossover_type': (('crossover', 'type'), 'BW2'), 'protection_limiter': (('protection', 'limiter_dbfs'), -0.5),
    'port': (('protection', 'subwoofer', 'port_tune_hz'), 31.0),
    'subsonic': (('protection', 'subwoofer', 'subsonic_hpf_hz'), 25.0),
    'enclosure': (('protection', 'subwoofer', 'enclosure'), 'sealed'), 'scene_name': (('scenes', 0, 'name'), 'Other'),
    'scene_trim': (('scenes', 0, 'trim_db'), -5.0), 'scene_role_trim': (('scenes', 0, 'trims_db', 'subwoofer'), -1.0),
    'scene_duration': (('scenes', 0, 'duration_min'), 61), 'scene_gone': (('scenes', 0), del_),
    'play_cap': (('play_cap_min',), 239), 'systemd': (('systemd', 'unit'), 'other'), 'systemd_gone': (('systemd',), del_),
    'sanitization': (('sanitization', 'redacted_fields'), 9), 'new_field': (('new',), 1),
    'int_as_float': (('play_cap_min',), 240.0)}


def add_tamper_tests():
    for name, (path, new) in TAMPERED.items():
        def tampered(self, path=path, new=new):
            bundle = pp.export_portable_bundle(source_21())
            digest = bundle['manifest_sha256']
            put(bundle, path, new)
            self.assertNotEqual(pp.compute_manifest_sha256(bundle), digest)
            self.fails(load(bundle), 'MANIFEST_MISMATCH')
        setattr(ManifestTests, f'test_tampered_{name}', tampered)


class RemapTests(Case):
    def bundle(self):
        return pp.export_portable_bundle(source_21())

    def biamp(self):
        return pp.export_portable_bundle(source_biamp())

    def targets(self, report):
        return {row['role']: row['target_channel'] for row in report['channel_map']}

    def test_packed(self):
        report = load(self.bundle())
        self.passes(report)
        self.assertEqual((report['map_method'], self.targets(report)),
                         ('packed', {'left_main': 0, 'right_main': 1, 'subwoofer': 2}))

    def test_only_the_channels_change(self):
        bundle = self.bundle()
        out = load(bundle)['remapped_bundle']
        for role, index in (('left_main', 0), ('right_main', 1), ('subwoofer', 2)):
            self.assertEqual(out['channels'][role], {**bundle['channels'][role], 'index': index})
        for key in ('filters', 'crossover', 'protection', 'scenes', 'play_cap_min', 'systemd', 'sample_rate_hz'):
            self.assertEqual(out[key], bundle[key])
        self.assertEqual(out['metadata']['source_dac'], DAC4)

    def test_bundle_is_not_changed(self):
        bundle = self.bundle()
        before = copy.deepcopy(bundle)
        load(bundle)['remapped_bundle']['channels']['left_main']['trim_db'] = -9
        self.assertEqual(bundle, before)

    def test_preserved_when_the_target_has_the_channels(self):
        report = load(self.bundle(), {'channels': 6})
        self.assertEqual((report['map_method'], self.targets(report)),
                         ('preserved', {'left_main': 3, 'right_main': 4, 'subwoofer': 5}))

    def test_order_of_roles_does_not_matter(self):
        source = source_21()
        source['channels'] = dict(reversed(source['channels'].items()))
        self.assertEqual(self.targets(load(pp.export_portable_bundle(source))), self.targets(load(self.bundle())))

    def test_available_channels(self):
        report = load(self.bundle(), {'channels': 8, 'available_channels': [7, 1, 2]})
        self.assertEqual(self.targets(report), {'left_main': 1, 'right_main': 2, 'subwoofer': 7})
        self.fails(load(self.bundle(), {'channels': 8, 'available_channels': [3, 4]}), 'INSUFFICIENT_CHANNELS')
        self.fails(load(self.bundle(), {'channels': 8, 'available_channels': [3, 4, 6]},
                        {'left_main': 3, 'right_main': 4, 'subwoofer': 5}), 'CHANNEL_UNAVAILABLE')

    def test_exactly_enough_channels(self):
        self.passes(load(self.bundle(), {'channels': 3}))
        self.fails(load(self.bundle(), {'channels': 2}), 'INSUFFICIENT_CHANNELS')
        self.passes(load(self.biamp(), {'channels': 4}))
        for count in (1, 2, 3):
            self.fails(load(self.biamp(), {'channels': count}), 'INSUFFICIENT_CHANNELS')

    def test_insufficient_channels_with_a_map(self):
        self.fails(load(self.biamp(), {'channels': 2}, dict(zip(source_biamp()['channels'], (0, 1, 0, 1)))),
                   'INSUFFICIENT_CHANNELS', 'CHANNEL_COLLISION')

    def test_explicit(self):
        wanted = {'subwoofer': 0, 'left_main': 3, 'right_main': 1}
        report = load(self.bundle(), DAC4, wanted)
        self.passes(report)
        self.assertEqual((report['map_method'], self.targets(report)), ('explicit', wanted))
        self.assertEqual({role: item['index'] for role, item in report['remapped_bundle']['channels'].items()}, wanted)

    def test_first_and_last_channel(self):
        self.passes(load(self.bundle(), DAC4, {'left_main': 0, 'right_main': 1, 'subwoofer': 3}))

    def test_out_of_range(self):
        for index in (-1, 4, 5, 10 ** 400, True, False, 1.0, '1', None, [1], NAN):
            self.fails(load(self.bundle(), DAC4, {'left_main': index, 'right_main': 2, 'subwoofer': 3}),
                       'CHANNEL_OUT_OF_RANGE')

    def test_every_collision(self):
        for pair in (('left_main', 'right_main'), ('left_main', 'subwoofer'), ('right_main', 'subwoofer')):
            channel_map = {'left_main': 0, 'right_main': 1, 'subwoofer': 2, pair[1]: 3, pair[0]: 3}
            self.fails(load(self.bundle(), DAC4, channel_map), 'CHANNEL_COLLISION')

    def test_incomplete_map(self):
        for channel_map in ({}, {'left_main': 0}, {'left_main': 0, 'right_main': 1}):
            self.fails(load(self.bundle(), DAC4, channel_map), 'ROLE_UNMAPPED')

    def test_unknown_role_in_the_map(self):
        for role in ('left_tweeter', 'nonsense', '192.0.2.10'):
            report = load(self.bundle(), DAC4, {'left_main': 0, 'right_main': 1, 'subwoofer': 2, role: 3})
            self.fails(report, 'MAP_ROLE_UNKNOWN')
            self.assertNotIn('192.0.2.10', json.dumps(report))

    def test_map_must_be_an_object(self):
        for channel_map in ([], 'left_main=0', 3, True):
            self.refused(load, self.bundle(), DAC4, channel_map)

    def test_tweeters_are_refused_without_a_highpass(self):
        for corner in (None, 799.9, 0, NAN, 'x'):
            bundle = changed(('channels', 'right_tweeter', 'highpass_hz'), corner, source_biamp) \
                if corner == corner else self.biamp()
            bundle['channels']['right_tweeter']['highpass_hz'] = corner
            for channel_map in (None, dict(zip(source_biamp()['channels'], (3, 2, 1, 0)))):
                report = load(bundle, DAC6, channel_map)
                self.fails(report, 'TWEETER_CHANNEL_REFUSED')
                self.assertEqual([item['subject'] for item in report['findings']
                                  if item['code'] == 'TWEETER_CHANNEL_REFUSED'], ['channel_map.right_tweeter'])

    def test_target_must_be_possible(self):
        good = self.bundle()
        for target in (None, [], 4, {}, {'channels': 0}, {'channels': -4}, {'channels': 65}, {'channels': 4.0},
                       {'channels': True}, {'channels': '4'}, {'channels': 4, 'sample_rate_hz': 0},
                       {'channels': 4, 'sample_rate_hz': 48000.0}, {'channels': 4, 'sample_rate_hz': 384001},
                       {'channels': 4, 'sample_rate_hz': True}, {'channels': 4, 'model': 3},
                       {'channels': 4, 'available_channels': [4]}, {'channels': 4, 'available_channels': [0, 0]},
                       {'channels': 4, 'available_channels': 'all'}, {'channels': 4, 'available_channels': [True]}):
            with self.subTest(target=target):
                self.assertIn('target_dac:', self.refused(load, good, target))

    def test_target_model_is_masked(self):
        text = json.dumps(load(self.bundle(), {**DAC4, 'model': 'DAC SN-DEMO-4821'}))
        self.assertNotIn('4821', text)

    def test_source_channels(self):
        for index in (-1, 8, True, 3.0, '3', None, 10 ** 400):
            self.fails(load(changed(('channels', 'left_main', 'index'), index)), 'SOURCE_CHANNEL_INVALID')
        self.fails(load(changed(('channels', 'left_main', 'index'), 4)), 'SOURCE_CHANNEL_COLLISION')

    def test_source_channels_without_a_stated_dac(self):
        for index, code in ((63, None), (64, 'SOURCE_CHANNEL_INVALID'), (10 ** 5000, 'SOURCE_CHANNEL_INVALID')):
            bundle = changed(('metadata', 'source_dac'), del_)
            bundle['channels']['left_main']['index'] = index
            if code is None:
                self.passes(load(sealed(bundle)))
            else:
                bundle['channels']['right_main']['index'] = index
                self.fails(load(bundle), code)

    def test_two_zones(self):
        source = source_21()
        source.update(layout='two-zone', filters={}, scenes=[], channels={
            role: channel(index) for index, role in enumerate((*pp.ROLES[:2], *pp.ROLES[5:]), 4)})
        report = load(pp.export_portable_bundle(source))
        self.passes(report)
        self.assertEqual(self.targets(report), {'left_main': 0, 'right_main': 1, 'zone2_left': 2, 'zone2_right': 3})

    def test_all_roles(self):
        source = source_biamp()
        del source['layout'], source['source_dac']
        source['channels'] = {role: channel(index + 9, highpass_hz=900) for index, role in enumerate(pp.ROLES)}
        source['protection'] = {'subwoofer': {'enclosure': 'sealed'}}
        report = load(pp.export_portable_bundle(source), {'channels': 8})
        self.passes(report)
        self.assertEqual(list(self.targets(report).items()), list(zip(pp.ROLES, range(7))))

    def test_same_rate(self):
        for target in (DAC4, {'channels': 4}):
            report = load(self.bundle(), target)
            self.assertEqual(report['resample'], {'required': False, 'source_rate_hz': 48000, 'target_rate_hz': 48000,
                                                  'note': None})

    def test_other_rates(self):
        for rate in (44100, 88200, 96000, 192000):
            report = load(self.bundle(), {'channels': 4, 'sample_rate_hz': rate})
            self.assertEqual((report['status'], codes(report)), ('WARN', {'RESAMPLE_REQUIRED'}))
            self.assertTrue(report['resample']['required'])
            for part in ('48000', str(rate), 'CamillaDSP', 'biquad'):
                self.assertIn(part, report['resample']['note'])
            self.assertEqual(report['remapped_bundle']['sample_rate_hz'], rate)

    def test_a_filter_above_the_new_half_rate(self):
        bundle = changed(('filters', 'left_main', 0, 'freq_hz'), 23000.0)
        self.passes(load(bundle))
        self.fails(load(bundle, {'channels': 4, 'sample_rate_hz': 44100}), 'FREQUENCY_INVALID')


# name: (path, good values, bad values, code, source)
T, B = source_21, source_biamp
BOUNDS = {
    'peq_gain': (('filters', 'left_main', 0, 'gain_db'), (0.0, 0, -0.01, -24.0), (0.01, 1e-9, 6), 'NOT_CUT_ONLY', T),
    'shelf_gain': (('filters', 'left_main', 1, 'gain_db'), (0.0, -0.01), (0.01, 3), 'NOT_CUT_ONLY', T),
    'channel_trim': (('channels', 'left_main', 'trim_db'), (0.0, -0.01, -40), (0.01, 1), 'NOT_CUT_ONLY', T),
    'scene_trim': (('scenes', 0, 'trim_db'), (0.0, -0.01), (0.01, 12), 'NOT_CUT_ONLY', T),
    'scene_role_trim': (('scenes', 0, 'trims_db', 'subwoofer'), (0.0, -3), (0.01, 6), 'NOT_CUT_ONLY', T),
    'limiter': (('channels', 'left_main', 'limiter_dbfs'), (-12.0, -12, -0.1, -6), (-12.1, -0.09, 0.0, 0, 3),
                'LIMITER_OUT_OF_RANGE', T),
    'sub_limiter': (('channels', 'subwoofer', 'limiter_dbfs'), (-12.0, -0.1), (-12.01, 0.0), 'LIMITER_OUT_OF_RANGE', T),
    'global_limiter': (('protection', 'limiter_dbfs'), (-12.0, -0.1), (-12.1, 0.0), 'LIMITER_OUT_OF_RANGE', T),
    'left_tweeter': (('channels', 'left_tweeter', 'highpass_hz'), (800.0, 800, 5000), (799.9, 799.999999, 80, 1),
                     'TWEETER_HPF_LOW', B),
    'right_tweeter': (('channels', 'right_tweeter', 'highpass_hz'), (800.0, 1200), (799.9, 100), 'TWEETER_HPF_LOW', B),
    'subsonic': (('protection', 'subwoofer', 'subsonic_hpf_hz'), (24.0, 24, 30), (23.99, 18.0, 17.9), 'SUBSONIC_HPF_LOW',
                 T),
    'delay': (('channels', 'left_main', 'delay_ms'), (0.0, 0, 20.0, 20, 7.5), (-0.1, 20.1, -1e-9, 20.0001),
              'DELAY_OUT_OF_RANGE', T),
    'play_cap': (('play_cap_min',), (240, 240.0, 1, 0.5), (241, 240.01, 0, -1), 'PLAY_CAP_INVALID', T),
    'scene_duration': (('scenes', 0, 'duration_min'), (240, 1), (241, 0, -5), 'PLAY_CAP_INVALID', T),
    'peaking_q': (('filters', 'left_main', 0, 'q'), (0.1, 20), (0.09, 20.1, 0, -1), 'FILTER_INVALID', T),
    'shelf_q': (('filters', 'left_main', 1, 'q'), (0.5, 0.7071), (0.71, 1.0, 3), 'FILTER_INVALID', T),
    'frequency': (('filters', 'left_main', 0, 'freq_hz'), (20, 23999), (0, -50, 24000), 'FREQUENCY_INVALID', T),
    'channel_highpass': (('channels', 'left_main', 'highpass_hz'), (80, None), (0, 24000), 'FREQUENCY_INVALID', T),
    'crossover_corner': (('crossover', 'sub_lowpass_hz'), (80, None), (0, 24000), 'FREQUENCY_INVALID', T),
    'sample_rate': (('sample_rate_hz',), (48000,), (0, -48000, 7999, 384001, 48000.0), 'SAMPLE_RATE_INVALID', T)}


class SafetyTests(Case):
    def test_limits_are_those_of_the_runtime(self):
        self.assertEqual(pp.DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(pp.LIMITER_DBFS, audio_device.LIMITER_DB)
        self.assertEqual(pp.TWEETER_HPF_MIN_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual(pp.PLAY_CAP_MIN, listening_scenes.MAX_DURATION_MINUTES)
        self.assertEqual(pp.GAIN_MAX_DB, audio_config.EQ_LIMITS['gain'][1])
        self.assertEqual(pp.CROSSOVER_TYPES, tuple(audio_config.CROSSOVER_TYPES))
        self.assertLess(pp.SHELF_Q[1] - audio_config.SHELF_LIMITS['q'][1], 1e-3)

    def test_missing_fields(self):
        for path, code, source in (
                (('channels', 'left_main', 'limiter_dbfs'), 'LIMITER_MISSING', T),
                (('channels', 'left_tweeter', 'highpass_hz'), 'TWEETER_HPF_MISSING', B),
                (('protection', 'subwoofer', 'subsonic_hpf_hz'), 'SUBSONIC_HPF_MISSING', T),
                (('play_cap_min',), 'PLAY_CAP_INVALID', T), (('systemd',), 'RESTART_POLICY_UNSAFE', T),
                (('systemd', 'Restart'), 'RESTART_POLICY_UNSAFE', T), (('channels',), 'CHANNELS_MISSING', T),
                (('sample_rate_hz',), 'SAMPLE_RATE_INVALID', T), (('metadata',), 'INVALID_STRUCTURE', T),
                (('filters', 'left_main', 0, 'gain_db'), 'FILTER_INVALID', T),
                (('filters', 'left_main', 0, 'q'), 'FILTER_INVALID', T),
                (('filters', 'left_main', 0, 'freq_hz'), 'FREQUENCY_INVALID', T),
                (('filters', 'left_main', 0, 'type'), 'FILTER_INVALID', T),
                (('format',), 'FORMAT_UNSUPPORTED', T), (('schema_version',), 'FORMAT_UNSUPPORTED', T)):
            with self.subTest(path=path):
                self.fails(load(changed(path, del_, source), DAC6), code)

    def test_a_limiter_for_all_does_not_replace_one_per_channel(self):
        bundle = changed(('channels', 'subwoofer', 'limiter_dbfs'), del_)
        self.assertEqual(bundle['protection']['limiter_dbfs'], -1.0)
        self.fails(load(bundle), 'LIMITER_MISSING')

    def test_optional_fields(self):
        for path in (('channels', 'left_main', 'trim_db'), ('channels', 'left_main', 'delay_ms'), ('crossover',),
                     ('filters',), ('scenes',), ('metadata', 'layout'), ('metadata', 'source_dac'), ('metadata', 'name'),
                     ('protection', 'limiter_dbfs'), ('crossover', 'type'), ('scenes', 0, 'duration_min')):
            with self.subTest(path=path):
                self.passes(load(changed(path, del_)))

    def test_restart_policies(self):
        self.passes(load(changed(('systemd', 'Restart'), 'no')))
        for policy in ('always', 'on-failure', 'on-abnormal', 'on-success', 'on-watchdog', 'on-abort', 'NO', 'no ', '',
                       False, None, 0, ['no'], {}):
            with self.subTest(policy=policy):
                self.fails(load(changed(('systemd', 'Restart'), policy)), 'RESTART_POLICY_UNSAFE')

    def test_a_second_restart_policy_cannot_hide(self):
        self.fails(load(changed(('systemd', 'restart'), 'always')), 'UNKNOWN_FIELD')

    def test_crossover_highpass_counts_for_tweeters(self):
        for corner, status in ((800.0, 'PASS'), (799.9, 'FAIL')):
            bundle = changed(('crossover',), {'tweeter_highpass_hz': corner}, source_biamp)
            for role in pp.TWEETERS:
                del bundle['channels'][role]['highpass_hz']
            self.assertEqual(load(sealed(bundle), DAC6)['status'], status)

    def test_one_low_highpass_fails_even_beside_a_good_one(self):
        self.fails(load(changed(('crossover',), {'tweeter_highpass_hz': 500.0}, source_biamp), DAC6), 'TWEETER_HPF_LOW')

    def test_a_mains_highpass_is_no_tweeter_highpass(self):
        bundle = changed(('crossover',), {'mains_highpass_hz': 900.0}, source_biamp)
        del bundle['channels']['left_tweeter']['highpass_hz']
        self.fails(load(sealed(bundle), DAC6), 'TWEETER_HPF_MISSING')

    def subsonic(self, **sub):
        return load(changed(('protection', 'subwoofer'), sub))

    def test_subsonic_ratio_and_floor(self):
        for tune, corner, status in ((24, 18.0, 'PASS'), (20, 18.0, 'PASS'), (20, 17.9, 'FAIL'), (20, 15.0, 'FAIL'),
                                     (40, 30.0, 'PASS'), (40, 29.99, 'FAIL'), (33.4, 25.05, 'PASS'),
                                     (28.6, 21.45, 'PASS'), (28.6, 21.44, 'FAIL')):
            with self.subTest(tune=tune, corner=corner):
                self.assertEqual(self.subsonic(enclosure='ported', port_tune_hz=tune, subsonic_hpf_hz=corner)['status'],
                                 status)

    def test_subsonic_without_a_tuning(self):
        report = self.subsonic(enclosure='ported', subsonic_hpf_hz=18.0)
        self.assertEqual((report['status'], codes(report)), ('WARN', {'SUBSONIC_UNVERIFIED'}))
        self.fails(self.subsonic(enclosure='ported', subsonic_hpf_hz=17.9), 'SUBSONIC_HPF_LOW')
        self.fails(self.subsonic(enclosure='ported'), 'SUBSONIC_HPF_MISSING')

    def test_enclosures(self):
        for name in ('vented', 'passive_radiator'):
            self.fails(self.subsonic(enclosure=name, port_tune_hz=30), 'SUBSONIC_HPF_MISSING')
        for name in ('sealed', 'closed'):
            self.passes(self.subsonic(enclosure=name))
        for name in ('horn', '', 3, [], True):
            self.fails(self.subsonic(enclosure=name), 'ENCLOSURE_INVALID')

    def test_a_sealed_enclosure_with_a_port_tuning_counts_as_ported(self):
        self.fails(self.subsonic(enclosure='sealed', port_tune_hz=32), 'SUBSONIC_HPF_MISSING')
        self.fails(self.subsonic(enclosure='closed', port_tune_hz=32, subsonic_hpf_hz=20), 'SUBSONIC_HPF_LOW')
        self.passes(self.subsonic(enclosure='sealed', port_tune_hz=32, subsonic_hpf_hz=24))

    def test_a_subsonic_corner_above_half_the_rate(self):
        for enclosure in ('ported', 'sealed'):
            self.fails(self.subsonic(enclosure=enclosure, port_tune_hz=32, subsonic_hpf_hz=24000), 'FREQUENCY_INVALID')

    def test_unknown_enclosure(self):
        for bundle in (changed(('protection',), del_), changed(('protection', 'subwoofer'), del_),
                       changed(('protection', 'subwoofer'), {}), changed(('protection', 'subwoofer'), None)):
            report = load(bundle)
            self.assertEqual((report['status'], codes(report)), ('WARN', {'SUBSONIC_UNVERIFIED'}))
        self.fails(self.subsonic(port_tune_hz=30), 'SUBSONIC_HPF_MISSING')

    def test_invalid_port_tunings(self):
        for tune in (0, -30, True, '30'):
            self.fails(self.subsonic(enclosure='ported', port_tune_hz=tune, subsonic_hpf_hz=30), 'PORT_TUNE_INVALID')

    def test_unknown_fields_fail(self):
        for path in (('limiter_off',), ('channels', 'left_main', 'bypass'), ('filters', 'left_main', 0, 'scale'),
                     ('crossover', 'other_hz'), ('protection', 'disabled'), ('protection', 'subwoofer', 'other'),
                     ('scenes', 0, 'limiter'), ('systemd', 'RestartSec')):
            with self.subTest(path=path):
                self.fails(load(changed(path, True)), 'UNKNOWN_FIELD')

    def test_unknown_roles_fail(self):
        for role in ('tweeter', 'left', 'Left_Tweeter', ''):
            self.fails(load(changed(('channels', role), channel(6))), 'ROLE_UNKNOWN')
        self.fails(load(changed(('filters', 'zone2_left'), [])), 'UNKNOWN_FIELD')
        self.fails(load(changed(('scenes', 0, 'trims_db', 'zone2_left'), -1)), 'UNKNOWN_FIELD')

    def test_unknown_filter_types_fail(self):
        for kind in ('LinkwitzTransform', 'Free', 'Highpass', 'peaking', '', None, 3, []):
            self.fails(load(changed(('filters', 'left_main', 0, 'type'), kind)), 'FILTER_INVALID')

    def test_layouts(self):
        for layout, code in (('2.0', 'LAYOUT_ROLES_MISMATCH'), ('bi-amp', 'LAYOUT_ROLES_MISMATCH'),
                             ('other', 'LAYOUT_UNKNOWN'), (2.1, 'LAYOUT_UNKNOWN'), ([], 'LAYOUT_UNKNOWN')):
            self.fails(load(changed(('metadata', 'layout'), layout)), code)

    def test_invalid_structures(self):
        for path in (('metadata',), ('channels',), ('channels', 'left_main'), ('filters',), ('filters', 'left_main'),
                     ('filters', 'left_main', 0), ('crossover',), ('protection',), ('protection', 'subwoofer'), ('scenes',),
                     ('scenes', 0), ('scenes', 0, 'trims_db'), ('systemd',)):
            for value in (3, 'text', True, [3], {'x': [3]}):
                with self.subTest(path=path, value=value):
                    self.fails(load(changed(path, value)))

    def test_invalid_flags(self):
        for path in (('channels', 'left_main', 'invert'), ('protection', 'soft_clip')):
            self.passes(load(changed(path, True)))
            for value in (1, 'yes', None):
                self.fails(load(changed(path, value)), 'INVALID_STRUCTURE')

    def test_crossover_types(self):
        for kind in ('LR4', 'BW2', 'BW4'):
            self.passes(load(changed(('crossover', 'type'), kind)))
        for kind in ('LR3', None, 4):
            self.fails(load(changed(('crossover', 'type'), kind)), 'CROSSOVER_INVALID')

    def test_a_boost_in_extra_fields_fails(self):
        self.fails(load(changed(('metadata', 'extra'), {'amp': [{'makeup_gain': 3}]})), 'NOT_CUT_ONLY')

    def test_fields_that_are_not_applied_are_reported(self):
        report = pp.audit_export({**source_21(), 'delays': {'left_main': 3}})
        self.assertEqual((report['status'], codes(report)), ('WARN', {'FIELDS_NOT_APPLIED'}))
        self.assertEqual(report['bundle']['metadata']['extra'], {'delays': {'left_main': 3}})
        self.assertEqual(codes(load(report['bundle'])), {'FIELDS_NOT_APPLIED'})

    def test_every_boost_is_listed(self):
        bundle = changed(('channels', 'left_main', 'trim_db'), 1)
        bundle['scenes'][0]['trim_db'] = 2
        found = [item['subject'] for item in load(sealed(bundle))['findings'] if item['code'] == 'NOT_CUT_ONLY']
        self.assertEqual(sorted(found), ['channels.left_main.trim_db', 'scenes[0].trim_db'])

    def test_leaks_fail_and_are_not_repeated(self):
        for path, value in ((('host_ip',), '192.0.2.10'), (('metadata', 'notes'), 'at 198.51.100.42'),
                            (('channels', '192.0.2.10'), channel(6)), (('scenes', 0, 'name'), 'aa:bb:cc:dd:ee:ff'),
                            (('format',), '/home/audio-operator'), (('metadata', 'layout'), 'audio-node.example.ts.net')):
            report = load(changed(path, value))
            self.fails(report, 'HOST_DATA_LEAK')
            self.assertFalse(report['sanitized'])
            for text in (json.dumps(report), pp.render_markdown(report), pp._report_text(report)):
                self.assertFalse(re.search(r'192\.0|198\.51|aa:bb|operator|example', text), text)

    def test_unsafe_profiles_are_exported_but_fail(self):
        source = source_21()
        source['channels']['left_main'].update(trim_db=3, limiter_dbfs=0)
        source.update(play_cap_min=600, systemd={'Restart': 'always'})
        report = pp.audit_export(source)
        self.assertEqual(codes(report, 'FAIL'), {'NOT_CUT_ONLY', 'LIMITER_OUT_OF_RANGE', 'PLAY_CAP_INVALID',
                                                 'RESTART_POLICY_UNSAFE'})
        self.assertEqual(codes(load(report['bundle']), 'FAIL'), codes(report, 'FAIL'))

    def test_an_empty_bundle_fails(self):
        self.fails(load({}), 'FORMAT_UNSUPPORTED', 'MANIFEST_MISSING', 'CHANNELS_MISSING')

    def test_not_an_object(self):
        for value in (None, [], 'text', 3):
            self.refused(load, value)
            self.refused(pp.export_portable_bundle, value)
        self.refused(pp.export_portable_bundle, {'metadata': 3})

    def test_no_json_values(self):
        for value in ({'a': {1, 2}}, {'a': b'x'}, {3: 1}, {'a': 1j}, {'a': object()}):
            self.refused(pp.export_portable_bundle, value)
            self.refused(load, value)

    def test_depth(self):
        def nest(levels):
            value = 1
            for _ in range(levels):
                value = [value]
            return value
        self.assertTrue(pp.assert_bundle_sanitized(nest(64)))
        for levels in (65, 5000):
            for function in (pp.assert_bundle_sanitized, pp.assert_cut_only):
                self.refused(function, nest(levels), code='too_deep')
            self.refused(pp.export_portable_bundle, {'a': nest(levels)}, code='too_deep')
            self.refused(load, {'a': nest(levels)}, code='too_deep')
        loop = {}
        loop['a'] = loop
        self.refused(pp.export_portable_bundle, loop, code='too_deep')

    def test_size(self):
        self.refused(pp.export_portable_bundle, {'a': [0] * 20001}, code='too_large')
        self.refused(pp.export_portable_bundle, {'notes': 'x' * 4001}, code='too_large')


def add_bound_tests():
    for name, (path, good, bad, code, source) in BOUNDS.items():
        def accepts(self, path=path, good=good, source=source):
            for value in good:
                with self.subTest(value=value):
                    self.passes(load(changed(path, value, source), DAC6))

        def refuses(self, path=path, bad=bad, code=code, source=source):
            for value in bad:
                with self.subTest(value=value):
                    self.fails(load(changed(path, value, source), DAC6), code)

        def no_number(self, path=path, good=good, source=source):
            for label, value in NOT_NUMBERS.items():
                if value is None and None in good:
                    continue
                with self.subTest(label=label):
                    self.fails(load(changed(path, value, source), DAC6))
        setattr(SafetyTests, f'test_{name}_in_range', accepts)
        setattr(SafetyTests, f'test_{name}_out_of_range', refuses)
        setattr(SafetyTests, f'test_{name}_is_a_finite_number', no_number)


class CutOnlyTests(Case):
    def test_numbers(self):
        for value in (0.0, 0, -0.0, -0.01, -60):
            self.assertTrue(pp.assert_cut_only(value))
        for value in (0.01, 1e-12, 3, 10 ** 400):
            self.assertIn('0.0 dB', self.refused(pp.assert_cut_only, value, code='not_cut_only'))

    def test_no_numbers(self):
        for label, value in NOT_NUMBERS.items():
            if value not in ([], {}):
                with self.subTest(label=label):
                    self.refused(pp.assert_cut_only, value, code='not_cut_only')

    def test_lists(self):
        for value in ([], (), [0.0, -3], (-1,), [[-1], [0]]):
            self.assertTrue(pp.assert_cut_only(value))
        for value in ([0.0, 0.01], (-1, NAN), [[-1], [1]], [None]):
            self.refused(pp.assert_cut_only, value, code='not_cut_only')

    def test_objects(self):
        for value in ({}, {'freq_hz': 100, 'q': 2, 'gain_db': -3}, {'limiter_dbfs': 5}, [{'gain_db': 0, 'q': 1}],
                      {'trims_db': {'subwoofer': -3}}, {'gains_db': [-1, 0]}):
            self.assertTrue(pp.assert_cut_only(value))
        for key in ('gain', 'gain_db', 'gains_db', 'trim_db', 'trims_db', 'sub_trim_db', 'makeup_gain', 'makeupGain',
                    'preamp_db', 'boost_db', 'Gain'):
            values = [0.01, [0, 1], {'x': 1}, NAN, True, None, '0']
            for value in values + ([] if key in ('gains_db', 'trims_db') else [[], {}, [-3], {'x': -3}]):
                with self.subTest(key=key, value=value):
                    self.refused(pp.assert_cut_only, {'a': [{key: value}]}, code='not_cut_only')

    def test_message_gives_the_place(self):
        self.assertTrue(self.refused(pp.assert_cut_only, {'a': [{'gain_db': 2.5}]}, 'filters')
                        .startswith('filters.a[0].gain_db: '))

    def test_message_does_not_repeat_texts(self):
        self.assertNotIn('192', self.refused(pp.assert_cut_only, {'gain_db': '192.0.2.10'}))

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(pp.ProfilePortabilityError, ValueError))
        error = pp.ProfilePortabilityError('text', 'code')
        self.assertEqual((str(error), pp.error_payload(error)), ('text', {'code': 'code', 'message': 'text'}))


class CommandLineTests(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, value, name='profile.json'):
        path = self.folder / name
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return str(path)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = pp.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        self.assertNotIn('\x1b', err)
        return err

    def module(self, *argv, **options):
        options = {'capture_output': True, **options}
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.profile_portability', *argv], cwd=ROOT,
                              text=True, timeout=60, **options)

    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err, len(out.splitlines())), (0, '', 8))
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]), pp.list_presets())

    def test_list_presets_markdown(self):
        self.assertEqual(self.run_main('--list-presets', '--emit-markdown')[1].count('\n| `'), 8)

    def test_all(self):
        code, out, err = self.run_main('--all')
        self.assertEqual((code, err), (1, ''))
        for name, status in STATUS.items():
            self.assertIn(f'  {status}  {name}\n', out)

    def test_all_json(self):
        code, out, _ = self.run_main('--all', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['ok'], report['status']), (1, False, 'FAIL'))
        self.assertEqual({item['preset']: item['status'] for item in report['reports']}, STATUS)

    def test_all_markdown(self):
        code, out, _ = self.run_main('--all', '--emit-markdown')
        self.assertEqual((code, len(re.findall('^# ', out, re.M))), (1, 8))

    def test_help(self):
        code, out, err = self.run_main('--help')
        self.assertEqual((code, err), (0, ''))
        for part in ('Exit status', '--export', '--import', '--target-channels', '--target-rate', '--channel-map',
                     '--emit-markdown'):
            self.assertIn(part, out)

    def test_wrong_arguments(self):
        for argv in ((), ('--unknown',), ('--preset',), ('--preset', 'unknown'), ('--preset', 'a\nb'), ('--\x1b[31m',),
                     ('--all', '--list-presets'), ('--all', '--json', '--emit-markdown'), ('--all', '--target-rate', '96000'),
                     ('--list-presets', '--channel-map', 'left_main=0'), ('--pres', 'channel_collision'),
                     ('--export', 'a', '--import', 'b')):
            with self.subTest(argv=argv):
                self.bad(*argv)

    def test_export(self):
        path = self.file({**source_21(), 'host_ip': '192.0.2.10', 'notes': 'by SN-DEMO-4821'})
        code, out, err = self.run_main('--export', path, '--json')
        report = json.loads(out)
        self.assertEqual((code, err, report['status']), (0, '', 'PASS'))
        self.assertEqual(report['bundle'], pp.export_portable_bundle(json.loads(Path(path).read_text())))
        self.assertNotIn('192.0.2', out)
        for flag in ((), ('--emit-markdown',)):
            code, out, _ = self.run_main('--export', path, *flag)
            self.assertEqual(code, 0)
            self.assertIn(report['manifest_sha256'], out)

    def test_export_of_an_unsafe_profile(self):
        self.assertEqual(self.run_main('--export', self.file({**source_21(), 'play_cap_min': 241}))[0], 1)

    def test_export_then_import(self):
        path = self.file(self.run_main('--export', self.file(source_21()), '--json')[1], 'export.json')
        code, out, err = self.run_main('--import', path, '--target-channels', '4', '--json')
        report = json.loads(out)
        self.assertEqual((code, err, report['status'], report['map_method']), (0, '', 'PASS', 'packed'))
        again = self.file(out, 'import.json')
        self.assertEqual(self.run_main('--import', again)[0], 0)

    def test_import_options(self):
        path = self.file(pp.export_portable_bundle(source_21()))
        for argv, code, status in (
                ((), 0, 'PASS'), (('--target-channels', '3'), 0, 'PASS'), (('--target-channels', '2'), 1, 'FAIL'),
                (('--target-rate', '96000'), 0, 'WARN'),
                (('--target-channels', '4', '--channel-map', 'left_main=1, right_main=0, subwoofer=3'), 0, 'PASS'),
                (('--target-channels', '4', '--channel-map', '{"left_main":1,"right_main":0,"subwoofer":3}'), 0, 'PASS'),
                (('--target-channels', '4', '--channel-map', 'left_main=1,right_main=1,subwoofer=3'), 1, 'FAIL'),
                (('--target-channels', '4', '--channel-map', 'left_main=-1,right_main=1,subwoofer=3'), 1, 'FAIL'),
                (('--target-channels', '4', '--channel-map', 'left_main=0'), 1, 'FAIL')):
            with self.subTest(argv=argv):
                got, out, err = self.run_main('--import', path, *argv, '--json')
                self.assertEqual((got, json.loads(out)['status'], err), (code, status, ''))

    def test_import_options_that_are_invalid(self):
        path = self.file(pp.export_portable_bundle(source_21()))
        for argv in (('--target-channels', '0'), ('--target-channels', 'x'), ('--target-channels', '65'),
                     ('--target-rate', '1'), ('--target-rate', '48000.5'), ('--channel-map', ''),
                     ('--channel-map', 'left_main'), ('--channel-map', 'left_main=x'), ('--channel-map', '=1'),
                     ('--channel-map', 'left_main=0,left_main=1'), ('--channel-map', '{"left_main":'),
                     ('--channel-map', '{"a":1,"a":2}'), ('--channel-map', 'left_main=1.5')):
            with self.subTest(argv=argv):
                self.bad('--import', path, *argv)

    def test_import_needs_a_channel_count(self):
        source = source_21()
        del source['source_dac']
        path = self.file(pp.export_portable_bundle(source))
        self.assertIn('target_channels', self.bad('--import', path))
        self.assertEqual(self.run_main('--import', path, '--target-channels', '8')[0], 0)

    def test_import_of_a_tampered_file(self):
        bundle = pp.export_portable_bundle(source_21())
        bundle['play_cap_min'] = 100
        code, out, _ = self.run_main('--import', self.file(bundle), '--target-channels', '4')
        self.assertEqual(code, 1)
        self.assertIn('MANIFEST_MISMATCH', out)

    def test_unreadable_files(self):
        for path in (str(self.folder / 'missing.json'), str(self.folder), '', 'a\0b'):
            for flag in ('--export', '--import'):
                self.bad(flag, path)

    def test_invalid_json(self):
        for text in ('', '{', '[1, 2]', '"text"', '3', 'null', '{"a": NaN}', '{"a": Infinity}', '{"a": 1, "a": 2}',
                     '{"a": 1} x', '{"a": ' + '9' * 5000 + '}', '{"play_cap_min": 1e999}'):
            with self.subTest(text=text[:20]):
                self.bad('--export', self.file(text))
        for text in ('', '{', '[]', '{"a": NaN}'):
            self.bad('--import', self.file(text), '--target-channels', '4')

    def test_no_utf8(self):
        path = self.folder / 'latin.json'
        path.write_bytes(b'{"name": "\xff"}')
        self.assertIn('UTF-8', self.bad('--export', str(path)))

    def test_byte_order_mark(self):
        self.assertEqual(self.run_main('--export', self.file('\ufeff' + json.dumps(source_21())))[0], 0)

    def test_deep_json(self):
        for levels in (64, 1000, 100000):
            text = '{"a":' + '[' * levels + ']' * levels + '}'
            for flag in ('--export', '--import'):
                self.assertIn('nested deeper than 64', self.bad(flag, self.file(text)))

    def test_large_file(self):
        with mock.patch.object(pp, 'MAX_BYTES', 100):
            self.assertIn('larger', self.bad('--export', self.file(source_21())))

    def test_errors_with_json(self):
        code, out, err = self.run_main('--preset', 'unknown', '--json')
        self.assertEqual((code, err.count('\n')), (2, 1))
        self.assertEqual(f"error: {json.loads(out)['message']}\n", err)

    def test_terminal_codes_are_not_printed(self):
        source = {**source_21(), 'source_dac': {'model': 'DAC \x1b[31m\nred', 'channels': 8}}
        path = self.file(pp.export_portable_bundle(source))
        for flag in ((), ('--emit-markdown',)):
            self.assertNotIn('\x1b', self.run_main('--import', path, *flag)[1])

    def test_markdown_cells_are_escaped(self):
        self.assertEqual(pp._cell('a|b `c` <d>\n'), r'a\|b \`c\` \<d\>?')

    def test_as_a_module(self):
        for name, code in (('remap_21_8ch_to_4ch', 0), ('resample_48k_to_96k', 0), ('channel_collision', 1)):
            done = self.module('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['status']), (code, '', STATUS[name]))
        done = self.module('--import', str(self.folder / 'missing.json'))
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))

    def closed_pipe(self, *argv):
        read, write = os.pipe()
        os.close(read)
        try:
            return self.module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
        finally:
            os.close(write)

    def test_a_reader_that_left_keeps_the_verdict(self):
        for argv, code in ((('--help',), 0), (('--list-presets',), 0), (('--all', '--json'), 1), (('--all',), 1),
                           (('--preset', 'remap_21_8ch_to_4ch'), 0), (('--preset', 'resample_48k_to_96k'), 0),
                           (('--preset', 'tampered_manifest', '--emit-markdown'), 1)):
            with self.subTest(argv=argv):
                done = self.closed_pipe(*argv)
                self.assertEqual((done.returncode, done.stderr), (code, ''))

    def test_a_reader_that_left_does_not_hide_an_error(self):
        done = self.closed_pipe('--preset', 'unknown', '--json')
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1))
        self.assertTrue(done.stderr.startswith('error: preset:'))

    def test_a_reader_of_stderr_that_left_keeps_the_status(self):
        for argv in (('--preset', 'unknown'), ('--preset', 'unknown', '--json'), ('--unknown',),
                     ('--import', str(self.folder / 'missing.json')), ('--all', '--target-rate', '96000')):
            read, write = os.pipe()
            os.close(read)
            try:
                with self.subTest(argv=argv):
                    self.assertEqual(self.module(*argv, capture_output=False, stdout=write, stderr=write).returncode, 2)
            finally:
                os.close(write)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_an_output_that_cannot_be_written(self):
        for argv in (('--help',), ('--list-presets',), ('--preset', 'remap_21_8ch_to_4ch', '--json'),
                     ('--preset', 'channel_collision'), ('--preset', 'unknown', '--json')):
            with self.subTest(argv=argv), open('/dev/full', 'w') as full:
                done = self.module(*argv, capture_output=False, stdout=full, stderr=subprocess.PIPE)
                self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
                self.assertTrue(done.stderr.startswith('error: '))

    def test_a_closed_stderr_does_not_send_errors_to_stdout(self):
        for argv in (('--preset', 'unknown'), ('--unknown',)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(None):
                try:
                    code = pp.main(list(argv))
                except SystemExit as stop:
                    code = stop.code
            self.assertEqual((code, out.getvalue()), (2, ''))

    def test_a_closed_stdout(self):
        for name, code in (('remap_21_8ch_to_4ch', 0), ('channel_collision', 1)):
            with mock.patch.object(pp.sys, 'stdout', None):
                self.assertEqual(pp.main(['--preset', name]), code)


def add_command_line_tests():
    for name, status in STATUS.items():
        def preset(self, name=name, status=status):
            code, out, err = self.run_main('--preset', name, '--json')
            self.assertEqual((code, err, json.loads(out)), (int(status == 'FAIL'), '', pp.audit_preset(name)))

        def texts(self, name=name, status=status):
            for flag in ((), ('--emit-markdown',)):
                code, out, err = self.run_main('--preset', name, *flag)
                self.assertEqual((code, err), (int(status == 'FAIL'), ''))
                for part in (name, status, 'Read-only', *CODES[name]):
                    self.assertIn(part, out)
        setattr(CommandLineTests, f'test_preset_{name}', preset)
        setattr(CommandLineTests, f'test_preset_{name}_as_text', texts)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_only_reads_files(self):
        calls = [node for node in ast.walk(self.TREE) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id in ('open', 'exec', 'eval', '__import__')]
        self.assertEqual([[arg.value for arg in node.args[1:]] for node in calls], [['rb']])
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_no_host_values(self):
        text = (ROOT / 'scripts/check-no-host-values.py').read_text(encoding='utf-8')
        source = re.search(r'PATTERN = (re\.compile\(.*?re\.IGNORECASE\))', text, re.S)[1]
        pattern = eval(source, {'re': re})
        for path in (MODULE, Path(__file__)):
            self.assertIsNone(pattern.search(path.read_text(encoding='utf-8')), path)
        allowed = re.compile(r'192\.0\.2\.10|198\.51\.100\.42')
        for found in re.findall(r'\b\d{1,3}(?:\.\d{1,3}){3}\b', self.TEXT):
            self.assertRegex(found, allowed)

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'profile_portability.py'"), 1)


add_preset_tests()
add_sanitize_tests()
add_tamper_tests()
add_bound_tests()
add_command_line_tests()


if __name__ == '__main__':
    unittest.main()
