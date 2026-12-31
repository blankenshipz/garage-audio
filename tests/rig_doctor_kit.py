#!/usr/bin/env python3
"""Synthetic tests of examples/rig-doctor-kit: recorded values only; no host, no audio, no network."""

import ast
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'examples' / 'rig-doctor-kit' / 'run_rig_doctor.py'
README = SCRIPT.with_name('README.md')
GUIDE = ROOT / 'docs' / 'TROUBLESHOOTING_AND_RECOVERY_GUIDE.md'
RUNNER = ROOT / 'scripts' / 'run-synthetic-tests'

SPEC = importlib.util.spec_from_file_location('run_rig_doctor', SCRIPT)
doctor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(doctor)


def bundle():
    return doctor.preset('healthy')


def failed(report, check=None):
    return [item['summary'] for item in report['checks']
            if item['severity'] == 'fail' and check in (None, item['id'])]


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = doctor.main(list(argv))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def dsp_yaml(limit='-1.0', hp='2500'):
    return f"""---
devices:
  samplerate: 48000
  volume_limit: 0
  capture: {{channels: 2}}
  playback: {{channels: 8}}
filters:
  woofer_lp:
    type: Biquad
    parameters: {{type: Lowpass, freq: 2500, q: 0.707}}
  tweeter_hp:
    type: Biquad
    parameters: {{type: Highpass, freq: {hp}, q: 0.707}}
  limit:
    type: Limiter
    parameters:
      clip_limit: {limit}
mixers:
  route:
    channels: {{in: 2, out: 8}}
    mapping:
      - dest: 0
        sources: [{{channel: 0, gain: 0}}]
      - dest: 1
        sources: [{{channel: 1, gain: 0}}]
      - dest: 2
        sources: [{{channel: 0, gain: 0}}]
      - dest: 3
        sources: [{{channel: 1, gain: 0}}]
pipeline:
  - type: Mixer
    name: route
  - type: Filter
    channels: [2, 3]
    names: [woofer_lp, limit]
  - type: Filter
    channels: [0, 1]
    names: [tweeter_hp]
  - type: Filter
    channels: [0, 1]
    names: [limit]
"""


class Base(unittest.TestCase):
    def assertFails(self, value, check=None, text=None):
        report = doctor.diagnose(value)
        messages = failed(report, check)
        self.assertEqual((report['status'], report['exit_code']), ('failing', 2), report)
        self.assertTrue(messages, report)
        if text:
            self.assertIn(text, ' '.join(messages))
        return report

    def assertHealthy(self, value):
        report = doctor.diagnose(value)
        self.assertEqual((report['status'], report['exit_code']), ('healthy', 0), failed(report))
        return report


class Presets(Base):
    def test_healthy(self):
        report = self.assertHealthy(bundle())
        self.assertEqual({item['severity'] for item in report['checks']}, {'ok'})
        self.assertEqual(report['root_causes'], [])

    def test_pin_mismatch(self):
        report = self.assertFails(doctor.preset('pin-mismatch'), 'receiver_pin', 'mismatch')
        self.assertTrue(failed(report, 'unit_state'))

    def test_unsafe_dsp(self):
        self.assertFails(doctor.preset('unsafe-dsp'), 'camilladsp', 'Compressor')
        text = ' '.join(failed(doctor.diagnose(doctor.preset('unsafe-dsp'))))
        self.assertIn('tweeter', text)
        self.assertIn('boost', text)

    def test_dac_missing(self):
        report = self.assertFails(doctor.preset('dac-missing'), 'usb_dac', 'not present')
        self.assertEqual(len(report['root_causes']), 1)

    def test_presets_are_fresh_copies(self):
        first = bundle()
        first['usb_devices'].clear()
        self.assertTrue(bundle()['usb_devices'])

    def test_every_failure_has_remediation(self):
        for name in doctor.PRESETS:
            for item in doctor.diagnose(doctor.preset(name))['checks']:
                if item['severity'] != 'ok':
                    self.assertTrue(item['remediation'], item)

    def test_no_remediation_loosens_a_control(self):
        source = SCRIPT.read_text()
        for bad in ('Restart=always', 'docker system prune', 'chmod 777', '--force', 'systemctl restart docker'):
            self.assertNotIn(bad, source)


class BootContract(Base):
    def change(self, key, value):
        data = bundle()
        data['audio_boot'][key] = value
        return data

    def contract(self, key, value):
        data = bundle()
        data['audio_boot']['contract'][key] = value
        return data

    def test_missing_section(self):
        data = bundle()
        del data['audio_boot']
        self.assertFails(data, 'audio_boot')

    def test_section_wrong_type(self):
        for value in (None, [], 'x', 1):
            data = bundle()
            data['audio_boot'] = value
            self.assertFails(data, 'audio_boot')

    def test_extra_field(self):
        self.assertFails(self.change('note', 1), 'audio_boot')

    def test_missing_field(self):
        for key in list(bundle()['audio_boot']):
            data = bundle()
            del data['audio_boot'][key]
            self.assertFails(data, 'audio_boot')

    def test_contract_wrong_type(self):
        for value in (None, [], 'x'):
            self.assertFails(self.change('contract', value), 'boot_contract')

    def test_contract_missing_key(self):
        data = bundle()
        del data['audio_boot']['contract']['carrier_mac']
        self.assertFails(data, 'boot_contract', 'carrier_mac')

    def test_contract_unknown_key(self):
        self.assertFails(self.contract('restart', 'always'), 'boot_contract')

    def test_contract_bad_values(self):
        for key, value in (('project', 'other'), ('receiver_binary_sha256', 'A' * 64), ('images', {}),
                           ('ma_settings', '/tmp/x'), ('parent_interface', 5), ('carrier_mac', 'zz')):
            with self.subTest(key=key):
                self.assertFails(self.contract(key, value), 'boot_contract')

    def test_mode_0600_both_spellings(self):
        for mode in ('0600', '600'):
            self.assertHealthy(self.change('file_mode', mode))

    def test_wrong_modes(self):
        for mode in ('0644', '0640', '0400', '0660', '0700', '4600', 600, 0o600, None, 'rw', '', '00600'):
            with self.subTest(mode=mode):
                self.assertFails(self.change('file_mode', mode), 'boot_mode')

    def test_observed_differs(self):
        self.assertFails(self.change('observed_sha256', 'c' * 64), 'receiver_pin', 'mismatch')

    def test_expected_differs_from_contract(self):
        data = self.change('expected_sha256', 'c' * 64)
        data['audio_boot']['observed_sha256'] = 'c' * 64
        self.assertFails(data, 'receiver_pin', 'contract')

    def test_bad_digests(self):
        for key in ('expected_sha256', 'observed_sha256'):
            for value in ('a' * 63, 'a' * 65, 'A' * 64, 'g' * 64, None, 5, ''):
                with self.subTest(key=key, value=value):
                    self.assertFails(self.change(key, value), 'receiver_pin')

    def test_both_digests_empty_do_not_match(self):
        data = self.change('expected_sha256', '')
        data['audio_boot']['observed_sha256'] = ''
        self.assertFails(data, 'receiver_pin')

    def test_cap_boundaries(self):
        for minutes in (240, 239.9, 1):
            self.assertHealthy(self.change('play_cap_minutes', minutes))
        for minutes in (240.001, 241, 0, -1, True, '240', None, float('nan'), float('inf'), 10 ** 400):
            with self.subTest(minutes=str(minutes)[:20]):
                self.assertFails(self.change('play_cap_minutes', minutes), 'play_cap')


class DevicePin(Base):
    def policy(self, **changes):
        data = bundle()
        data['docker_device']['policy'].update(changes)
        return data

    def test_missing_section(self):
        data = bundle()
        del data['docker_device']
        self.assertFails(data, 'docker_device')

    def test_wrong_modes(self):
        for mode in ('0600', '0644', '0400', '0664', '0666', 444, None):
            data = bundle()
            data['docker_device']['file_mode'] = mode
            with self.subTest(mode=mode):
                self.assertFails(data, 'device_mode')

    def test_bad_outputs(self):
        for outputs in ([], [1], [0, 1], [1, 9], [1, 1], [1.0, 2], [True, 2], '12', None, [1, 2, 3, 4, 5]):
            with self.subTest(outputs=outputs):
                self.assertFails(self.policy(outputs=outputs), 'device_policy')

    def test_four_outputs_need_layout(self):
        data = bundle()
        del data['docker_device']['policy']['layout']
        self.assertFails(data, 'device_policy', 'layout')

    def test_root_device_user(self):
        self.assertFails(self.policy(device_uid=0), 'device_policy')

    def test_unknown_key(self):
        self.assertFails(self.policy(extra=1), 'device_policy')

    def test_version(self):
        for version in (1, 3, '2', None):
            with self.subTest(version=version):
                self.assertFails(self.policy(version=version), 'device_policy')

    def test_no_dac(self):
        data = bundle()
        data['usb_devices'] = []
        self.assertFails(data, 'usb_dac', 'not present')

    def test_other_serial(self):
        data = bundle()
        data['usb_devices'][0]['serial'] = 'OTHER'
        self.assertFails(data, 'usb_dac', 'not present')

    def test_card_mismatch(self):
        data = bundle()
        data['usb_devices'][0]['alsa_card'] = 'ExampleDAC_1'
        self.assertFails(data, 'usb_dac', 'ALSA card mismatch')

    def test_ambiguous(self):
        data = bundle()
        data['usb_devices'] *= 2
        self.assertFails(data, 'usb_dac', 'More than one')

    def test_unrelated_device_is_ignored(self):
        data = bundle()
        data['usb_devices'].append({'vendor': 'aaaa', 'product': 'bbbb', 'serial': 'Z', 'alsa_card': 'Other'})
        self.assertHealthy(data)

    def test_usb_wrong_types(self):
        for value in (None, {}, 'x', [1], [{}], [{'vendor': 1}]):
            data = bundle()
            data['usb_devices'] = value
            with self.subTest(value=value):
                self.assertFails(data, 'usb_dac')


class Systemd(Base):
    def unit(self, **changes):
        data = bundle()
        data['systemd'].update(changes)
        return data

    def severity(self, **changes):
        report = doctor.diagnose(self.unit(**changes))
        return [item['severity'] for item in report['checks'] if item['id'] == 'unit_state'][0]

    def test_restart_must_be_no(self):
        for value in ('always', 'on-failure', 'on-abnormal', 'No', False, None):
            with self.subTest(value=value):
                self.assertFails(self.unit(restart=value), 'restart_policy')

    def test_terminal_exit_one(self):
        for state in ('failed', 'inactive', 'active'):
            self.assertFails(self.unit(active_state=state, exec_main_status=1), 'unit_state', 'Terminal')

    def test_exit_75(self):
        self.assertEqual(self.severity(active_state='activating', exec_main_status=75), 'warn')
        self.assertEqual(self.severity(active_state='failed', exec_main_status=75), 'fail')

    def test_stopped_is_a_warning(self):
        report = self.assertHealthy(self.unit(active_state='inactive'))
        self.assertEqual(report['warnings'], 1)

    def test_failed_states(self):
        for state, code in (('failed', 0), ('failed', 2), ('active', 3), ('bogus', 0), ('', 0)):
            self.assertFails(self.unit(active_state=state, exec_main_status=code), 'unit_state')

    def test_bad_types(self):
        for changes in ({'exec_main_status': '0'}, {'exec_main_status': False}, {'exec_main_status': 256},
                        {'exec_main_status': -1}, {'active_state': None}):
            self.assertFails(self.unit(**changes), 'unit_state')

    def test_other_unit(self):
        self.assertFails(self.unit(unit='other.service'), 'unit_name')

    def test_section_shape(self):
        data = bundle()
        del data['systemd']['restart']
        self.assertFails(data, 'systemd')
        del data['systemd']
        self.assertFails(data, 'systemd')

    def test_unit_matches_the_shipped_unit(self):
        text = (ROOT / 'config' / 'system' / doctor.SERVICE).read_text()
        self.assertIn('\nRestart=no\n', text)


class Dsp(Base):
    def dsp(self, edit):
        data = bundle()
        edit(data['camilladsp_config'])
        return data

    def filter(self, name, spec, channels=(2, 3)):
        def edit(config):
            config['filters'][name] = spec
            for step in config['pipeline'][1:]:
                if step['channels'] == list(channels):
                    step['names'].insert(0, name)
        return self.dsp(edit)

    def unused(self, spec):
        return self.dsp(lambda config: config['filters'].update(unused=spec))

    @staticmethod
    def biquad(kind, **parameters):
        return {'type': 'Biquad', 'parameters': dict(parameters, type=kind)}

    def limit(self, value):
        return self.dsp(lambda c: c['filters']['limit']['parameters'].update(clip_limit=value))

    def test_limiter_boundaries(self):
        for value in (-12.0, -0.1, -6):
            with self.subTest(value=value):
                self.assertHealthy(self.limit(value))
        for value in (-12.01, -0.09, 0.0, 1.0, -20, None, '-1'):
            with self.subTest(value=value):
                self.assertFails(self.limit(value), 'camilladsp')

    def test_limiter_default_is_refused(self):
        self.assertFails(self.dsp(lambda c: c['filters']['limit'].update(parameters={})), 'camilladsp')

    def test_missing_limiter(self):
        self.assertFails(self.dsp(lambda c: c['pipeline'][1]['names'].remove('limit')), 'camilladsp', 'limiter')

    def test_filter_after_limiter(self):
        for spec in (self.biquad('Highpass', freq=30, q=0.707), self.biquad('Peaking', freq=100, q=1, gain=-3)):
            def edit(config, spec=spec):
                config['filters']['late'] = spec
                config['pipeline'][1]['names'].append('late')
            with self.subTest(spec=spec):
                self.assertFails(self.dsp(edit), 'camilladsp', 'follow the limiter')

    def test_bypassed_limiter(self):
        self.assertFails(self.dsp(lambda c: c['pipeline'][1].update(bypassed=True)), 'camilladsp')

    def test_positive_eq(self):
        spec = self.biquad('Peaking', freq=100, q=1, gain=0.1)
        self.assertFails(self.filter('eq', spec), 'camilladsp', 'boost')
        self.assertFails(self.unused(spec), 'camilladsp', 'boost')

    def test_covered_boost_is_still_refused(self):
        def edit(config):
            config['filters'].update(up=self.biquad('Peaking', freq=100, q=1, gain=3),
                                     down={'type': 'Gain', 'parameters': {'gain': -6}})
            config['pipeline'][1]['names'][:0] = ['down', 'up']
        self.assertFails(self.dsp(edit), 'camilladsp', 'boost')

    def test_cut_is_allowed(self):
        self.assertHealthy(self.filter('eq', self.biquad('Peaking', freq=100, q=1, gain=-3)))
        self.assertHealthy(self.filter('eq', self.biquad('Peaking', freq=100, q=1, gain=0)))

    def test_shelf_q_boundary(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.assertHealthy(self.filter('s', self.biquad(kind, freq=200, q=0.7071, gain=-3)))
            spec = self.biquad(kind, freq=200, q=0.7072, gain=-3)
            self.assertFails(self.filter('s', spec), 'camilladsp', 'shelf Q')
            self.assertFails(self.unused(spec), 'camilladsp', 'shelf Q')

    def test_shelf_slope(self):
        self.assertHealthy(self.filter('s', self.biquad('Lowshelf', freq=200, slope=6, gain=-3)))
        self.assertFails(self.unused(self.biquad('Lowshelf', freq=200, slope=24, gain=-3)), 'camilladsp')
        self.assertFails(self.unused(self.biquad('Lowshelf', freq=200, gain=-3)), 'camilladsp')

    def test_shelf_boost(self):
        self.assertFails(self.unused(self.biquad('HighshelfFO', freq=200, gain=2)), 'camilladsp', 'boost')

    def test_positive_gain_filter(self):
        for parameters in ({'gain': 0.5}, {'gain': 1.5, 'scale': 'linear'}, {'gain': -2, 'scale': 'linear'},
                           {'gain': 0, 'scale': 'odd'}, {}):
            with self.subTest(parameters=parameters):
                self.assertFails(self.unused({'type': 'Gain', 'parameters': parameters}), 'camilladsp')

    def test_mixer_gain(self):
        for source in ({'gain': 1}, {'gain': 2, 'scale': 'linear'}, {'gain': 'x'}):
            def edit(config, source=source):
                config['mixers']['route']['mapping'][0]['sources'][0].update(source)
            with self.subTest(source=source):
                self.assertFails(self.dsp(edit), 'camilladsp', 'mixer')

    def test_unused_mixer_gain(self):
        def edit(config):
            config['mixers']['spare'] = {'channels': {'in': 1, 'out': 1},
                                         'mapping': [{'dest': 0, 'sources': [{'channel': 0, 'gain': 6}]}]}
        self.assertFails(self.dsp(edit), 'camilladsp', 'spare')

    def test_volume_loudness_and_unverifiable_filters(self):
        for spec in ({'type': 'Volume', 'parameters': {}}, {'type': 'Loudness', 'parameters': {}},
                     {'type': 'Conv', 'parameters': {'type': 'Wav', 'filename': 'x.wav'}},
                     {'type': 'DiffEq', 'parameters': {}}, {'type': 'Compressor', 'parameters': {}},
                     self.biquad('Free', b0=2, b1=0, b2=0, a1=0, a2=0),
                     self.biquad('LinkwitzTransform', freq_act=60, q_act=1, freq_target=30, q_target=0.7)):
            with self.subTest(spec=spec):
                self.assertFails(self.unused(spec), 'camilladsp')

    def test_unused_processor(self):
        data = self.dsp(lambda c: c.update(processors={'c': {'type': 'Compressor', 'parameters': {}}}))
        self.assertFails(data, 'camilladsp', 'Compressor')

    def test_processor_step(self):
        for bypassed in (False, True):
            step = {'type': 'Processor', 'name': 'c', 'bypassed': bypassed}
            self.assertFails(self.dsp(lambda c, step=step: c['pipeline'].append(step)), 'camilladsp')

    def test_combo_boosts(self):
        five = {'type': 'FivePointPeq'}
        for band in ('ls', 'p1', 'p2', 'p3', 'hs'):
            five.update({'f' + band: 500, 'q' + band: 0.7, 'g' + band: 0})
        self.assertHealthy(self.unused({'type': 'BiquadCombo', 'parameters': five}))
        for parameters in (dict(five, gp2=3), dict(five, qls=1.0),
                           {'type': 'Tilt', 'gain': -2},
                           {'type': 'GraphicEqualizer', 'gains': [0, 1]},
                           {'type': 'GraphicEqualizer', 'gains': ['1']},
                           {'type': 'Mystery'}):
            with self.subTest(parameters=parameters):
                self.assertFails(self.unused({'type': 'BiquadCombo', 'parameters': parameters}), 'camilladsp')

    def test_volume_limit(self):
        self.assertHealthy(self.dsp(lambda c: c['devices'].update(volume_limit=0)))
        for value in (0.1, 50, 'x'):
            self.assertFails(self.dsp(lambda c, v=value: c['devices'].update(volume_limit=v)), 'camilladsp')

    def delay(self, value, unit='ms'):
        return self.filter('d', {'type': 'Delay', 'parameters': {'delay': value, 'unit': unit}})

    def test_delay_boundaries(self):
        for value, unit in ((0, 'ms'), (20, 'ms'), (20000, 'us'), (960, 'samples'), (6860, 'mm')):
            with self.subTest(value=value, unit=unit):
                self.assertHealthy(self.delay(value, unit))
        for value, unit in ((-0.1, 'ms'), (20.1, 'ms'), (-1, 'samples'), (961, 'samples'), (6900, 'mm'), (1, 's')):
            with self.subTest(value=value, unit=unit):
                self.assertFails(self.delay(value, unit), 'camilladsp')

    def test_unused_delay(self):
        self.assertFails(self.unused({'type': 'Delay', 'parameters': {'delay': 25}}), 'camilladsp', 'delay')

    def test_stacked_delays(self):
        def edit(config):
            config['filters']['d'] = {'type': 'Delay', 'parameters': {'delay': 15}}
            config['pipeline'][1]['names'][:0] = ['d', 'd']
        self.assertFails(self.dsp(edit), 'camilladsp', 'delayed')

    def test_tweeter_floor(self):
        def at(freq):
            return self.dsp(lambda c: c['filters']['tweeter_hp']['parameters'].update(freq=freq))
        self.assertHealthy(at(800))
        for freq in (799, 100):
            self.assertFails(at(freq), 'camilladsp', 'tweeter')

    def test_missing_tweeter_highpass(self):
        self.assertFails(self.dsp(lambda c: c['pipeline'][2]['names'].remove('tweeter_hp')), 'camilladsp', 'tweeter')

    def ported(self, corner, tuning):
        data = bundle()
        data['speakers'].update(ported_sub_channels=[2, 3], port_tuning_hz=tuning)
        if corner is not None:
            data['camilladsp_config']['filters']['rumble'] = self.biquad('Highpass', freq=corner, q=0.707)
            data['camilladsp_config']['pipeline'][1]['names'].insert(0, 'rumble')
        return data

    def test_subsonic_share_of_tuning(self):
        self.assertHealthy(self.ported(30, 40))
        self.assertFails(self.ported(29.9, 40), 'camilladsp', 'ported')

    def test_subsonic_between_linter_and_kit_floor(self):
        self.assertFails(self.ported(27, 40), 'camilladsp', '30 Hz')

    def test_subsonic_minimum(self):
        self.assertHealthy(self.ported(18, 20))
        self.assertFails(self.ported(17.9, 20), 'camilladsp', 'ported')

    def test_subsonic_missing(self):
        self.assertFails(self.ported(None, 40), 'camilladsp', 'ported')

    def test_tuning_and_subs_go_together(self):
        data = self.ported(30, None)
        self.assertFails(data, 'camilladsp', 'port_tuning_hz')
        data = bundle()
        data['speakers']['port_tuning_hz'] = 30
        self.assertFails(data, 'camilladsp', 'port_tuning_hz')

    def test_speakers_required(self):
        data = bundle()
        del data['speakers']
        self.assertFails(data, 'camilladsp', 'speakers')

    def test_speakers_cannot_hide_tweeters(self):
        for changes in ({'tweeter_channels': []}, {'speaker_mode': 'stereo'},
                        {'speaker_mode': 'stereo', 'tweeter_channels': []}, {'tweeter_channels': None},
                        {'tweeter_channels': [True]}, {'tweeter_channels': [7]}):
            data = bundle()
            data['speakers'].update(changes)
            with self.subTest(changes=changes):
                self.assertFails(data, 'camilladsp')

    def test_silent_declared_socket(self):
        data = self.dsp(lambda c: c['mixers']['route']['mapping'][2].update(mute=True))
        self.assertFails(data, 'camilladsp', 'no signal')

    def test_undeclared_socket(self):
        def edit(config):
            config['mixers']['route']['mapping'].append({'dest': 4, 'sources': [{'channel': 0, 'gain': 0}]})
            config['pipeline'][1]['channels'] = [2, 3, 4]
        self.assertFails(self.dsp(edit), 'camilladsp', 'not declared')

    def test_wrapper(self):
        data = bundle()
        data['camilladsp_config'] = {'config': data['camilladsp_config']}
        self.assertHealthy(data)

    def test_wrapper_cannot_hide_sections(self):
        data = bundle()
        data['camilladsp_config'] = {'config': data['camilladsp_config'], 'filters': {}}
        self.assertFails(data, 'camilladsp')

    def test_yaml_text(self):
        data = bundle()
        data['camilladsp_config'] = dsp_yaml()
        self.assertHealthy(data)

    def test_yaml_text_is_validated(self):
        for text in (dsp_yaml(limit='0'), dsp_yaml(hp='200'), dsp_yaml(limit='.nan'), dsp_yaml(limit='.inf')):
            data = bundle()
            data['camilladsp_config'] = text
            self.assertFails(data, 'camilladsp')

    def test_json_text(self):
        data = bundle()
        data['camilladsp_config'] = json.dumps(data['camilladsp_config'])
        self.assertHealthy(data)

    def test_unreadable_text(self):
        for text in ('', '   ', ': :', 'a: &x 1', 'a: *x', 'a: |\n  b', 'just text', '- a\n- b', '{', '[' * 5000,
                     'a: 1\na: 2', '\tfilters: {}', 'a: !tag 1'):
            data = bundle()
            data['camilladsp_config'] = text
            with self.subTest(text=text[:20]):
                self.assertFails(data, 'camilladsp')

    def test_wrong_types(self):
        for value in (None, 1, [], True, {}, {'filters': []}):
            data = bundle()
            data['camilladsp_config'] = value
            with self.subTest(value=value):
                self.assertFails(data, 'camilladsp')

    def test_wrong_inner_types(self):
        for key in ('devices', 'filters', 'mixers', 'pipeline'):
            for value in (None, 5, 'x', [1]):
                with self.subTest(key=key, value=value):
                    self.assertFails(self.dsp(lambda c, k=key, v=value: c.update({k: v})), 'camilladsp')

    def test_non_finite_values_in_a_mapping(self):
        for value in (float('nan'), float('inf'), -float('inf')):
            self.assertFails(self.limit(value), 'camilladsp')
            self.assertFails(self.unused(self.biquad('Peaking', freq=100, q=1, gain=value)), 'camilladsp')

    def test_no_config_is_a_warning(self):
        data = bundle()
        del data['camilladsp_config'], data['speakers']
        report = self.assertHealthy(data)
        self.assertEqual(report['warnings'], 1)
        self.assertIn('NOT checked', report['checks'][-1]['summary'])

    def test_speakers_without_config(self):
        data = bundle()
        del data['camilladsp_config']
        self.assertFails(data, 'camilladsp')

    def test_the_linter_is_used(self):
        original = doctor.dsp_linter.lint_dsp_config
        doctor.dsp_linter.lint_dsp_config = lambda *a, **k: {'verdict': 'fail', 'violations': ['from the linter']}
        try:
            self.assertFails(bundle(), 'camilladsp', 'from the linter')
        finally:
            doctor.dsp_linter.lint_dsp_config = original

    def test_linter_crash_fails_closed(self):
        original = doctor.dsp_linter.lint_dsp_config
        doctor.dsp_linter.lint_dsp_config = lambda *a, **k: 1 / 0
        try:
            self.assertFails(bundle(), 'camilladsp', 'cannot be verified')
        finally:
            doctor.dsp_linter.lint_dsp_config = original


class ReviewRegressions(Base):
    """One test or more for each way a review found to report an unsafe rig as healthy, or to mislead."""

    def changed(self, section, **changes):
        data = bundle()
        data[section].update(changes)
        return data

    def layout(self, layout, outputs, subs, tuning=None):
        data = bundle()
        data['docker_device']['policy'].update(outputs=outputs, layout=layout)
        config = data['camilladsp_config']
        config['mixers']['route']['mapping'] = [{'dest': socket - 1, 'sources': [{'channel': index % 2, 'gain': 0}]}
                                                for index, socket in enumerate(outputs)]
        config['pipeline'] = [config['pipeline'][0], {'type': 'Filter', 'names': ['limit'],
                                                      'channels': [socket - 1 for socket in outputs]}]
        data['speakers'] = {'speaker_mode': layout, 'tweeter_channels': [], 'ported_sub_channels': subs,
                            'port_tuning_hz': tuning}
        return data

    def test_tweeters_are_the_first_two_pinned_outputs(self):
        for tweeters in ([2, 3], [0, 2], [2], [0], [0, 1, 2]):
            with self.subTest(tweeters=tweeters):
                self.assertFails(self.changed('speakers', tweeter_channels=tweeters), 'camilladsp', '[0, 1]')

    def test_pinned_order_decides_the_tweeters(self):
        data = bundle()
        data['docker_device']['policy']['outputs'] = [3, 4, 1, 2]
        self.assertFails(data, 'camilladsp', '[2, 3]')

    def test_unprotected_tweeter_behind_a_wrong_statement(self):
        data = self.changed('speakers', tweeter_channels=[2, 3])
        for step in data['camilladsp_config']['pipeline'][1:]:
            step['channels'] = [0, 1] if step['channels'] == [2, 3] else [2, 3]
        self.assertFails(data, 'camilladsp', 'tweeter_channels must be')

    def test_subwoofers_follow_the_layout(self):
        self.assertHealthy(self.layout('2.2', [1, 2, 3, 4], []))
        for subs in ([2], [0, 1], [1, 2]):
            with self.subTest(subs=subs):
                self.assertFails(self.layout('2.2', [1, 2, 3, 4], subs, 32), 'camilladsp', '[2, 3]')
        self.assertFails(self.layout('2.1', [1, 2, 3], [0], 32), 'camilladsp', '[2]')
        self.assertFails(self.layout('2.2', [1, 2, 3, 4], [2, 3], 32), 'camilladsp', 'ported')

    def test_unported_subwoofers_are_a_warning(self):
        for layout, outputs in (('2.1', [1, 2, 3]), ('2.2', [1, 2, 3, 4])):
            report = self.assertHealthy(self.layout(layout, outputs, []))
            self.assertEqual(report['warnings'], 1, report)

    def test_volume_limit_must_be_present(self):
        data = bundle()
        del data['camilladsp_config']['devices']['volume_limit']
        self.assertFails(data, 'camilladsp', 'volume_limit')

    def test_playback_channels_must_match(self):
        for value in (2, 16, None):
            data = bundle()
            data['camilladsp_config']['devices']['playback'] = {} if value is None else {'channels': value}
            with self.subTest(value=value):
                self.assertFails(data, 'camilladsp', 'playback.channels')

    def test_playback_differs_from_the_last_mixer(self):
        data = bundle()
        data['camilladsp_config']['mixers']['route']['channels']['out'] = 4
        self.assertFails(data, 'camilladsp', 'playback device has 8')

    def test_resonant_highpass_is_a_boost(self):
        data = bundle()
        config = data['camilladsp_config']
        config['filters']['peak'] = {'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': 60, 'q': 5}}
        config['filters']['pad'] = {'type': 'Gain', 'parameters': {'gain': -30}}
        config['pipeline'][1]['names'][:0] = ['pad', 'peak']
        self.assertFails(data, 'camilladsp', 'boosts')

    def test_usb_port_and_serial_bindings(self):
        for binding, device, healthy in (
                ({'kind': 'serial', 'value': 'EXAMPLE0001'}, {}, True),
                ({'kind': 'usb-port', 'path': '1-2.3'}, {'port': '1-2.3', 'serial': ''}, True),
                ({'kind': 'usb-port', 'path': '1-2.3'}, {'port': '1-2.4'}, False),
                ({'kind': 'usb-port', 'path': '1-2.3'}, {}, False)):
            data = bundle()
            identity = data['docker_device']['policy']['identity']
            del identity['serial']
            identity['binding'] = binding
            data['usb_devices'][0].update(device)
            with self.subTest(binding=binding, device=device):
                if healthy:
                    self.assertHealthy(data)
                else:
                    report = self.assertFails(data, 'usb_dac', 'not present')
                    self.assertEqual(failed(report, 'bundle'), [])

    def test_compare_before_repair(self):
        for section, key, value, check in (('audio_boot', 'file_mode', '0666', 'boot_mode'),
                                           ('audio_boot', 'file_owner', 'pi', 'boot_owner'),
                                           ('docker_device', 'file_mode', '0666', 'device_mode'),
                                           ('docker_device', 'file_owner', 'pi', 'device_owner')):
            report = self.assertFails(self.changed(section, **{key: value}), check)
            steps = next(item['remediation'] for item in report['checks'] if item['id'] == check)
            with self.subTest(check=check):
                self.assertIn('sudo diff', steps[0])
                self.assertIn('tampered', steps[1])
                self.assertIn('Only if they are identical: sudo ch', steps[2])
        guide = GUIDE.read_text()
        self.assertLess(guide.index('Compare it with your trusted backup first'), guide.index('sudo chown root:root'))

    def test_anything_after_the_limiter(self):
        for spec in ({'type': 'Gain', 'parameters': {'gain': -3}}, {'type': 'Delay', 'parameters': {'delay': 1}}):
            data = bundle()
            data['camilladsp_config']['filters']['late'] = spec
            data['camilladsp_config']['pipeline'][1]['names'].append('late')
            with self.subTest(spec=spec['type']):
                self.assertFails(data, 'camilladsp', 'not the last step')

    def test_later_step_or_mixer_after_the_limiter(self):
        data = bundle()
        data['camilladsp_config']['filters']['late'] = {'type': 'Gain', 'parameters': {'gain': -3}}
        data['camilladsp_config']['pipeline'].append({'type': 'Filter', 'names': ['late']})
        self.assertFails(data, 'camilladsp', 'not the last step')
        data = bundle()
        config = data['camilladsp_config']
        config['mixers']['same'] = {'channels': {'in': 8, 'out': 8}, 'mapping': [
            {'dest': index, 'sources': [{'channel': index, 'gain': 0}]} for index in range(4)]}
        config['pipeline'].append({'type': 'Mixer', 'name': 'same'})
        self.assertFails(data, 'camilladsp', 'not the last step')

    def test_channel_lists_take_numbers_only(self):
        data = bundle()
        data['camilladsp_config']['mixers']['route']['labels'] = ['high', 'high']
        for tweeters in (['high'], ['high', 'high'], [0, 0], [0, True]):
            data['speakers']['tweeter_channels'] = tweeters
            with self.subTest(tweeters=tweeters):
                self.assertFails(data, 'camilladsp', 'output numbers')

    def test_keys_beside_the_wrapper(self):
        for extra in ({'processors': {'loud': {'type': 'Compressor'}}}, {'title': 'x'}, {'volume_limit': 50}):
            data = bundle()
            data['camilladsp_config'] = dict({'config': data['camilladsp_config']}, **extra)
            with self.subTest(extra=extra):
                self.assertFails(data, 'camilladsp', 'wrapper')

    def test_forced_restart(self):
        for value in ('', '75'):
            self.assertHealthy(self.changed('systemd', restart_force_exit_status=value))
        for value in ('1', '75 1', '1 75', 75, None):
            with self.subTest(value=value):
                self.assertFails(self.changed('systemd', restart_force_exit_status=value), 'restart_forced')
        drop_in = (ROOT / 'config' / 'system' / f'{doctor.SERVICE}.d-recovery.conf').read_text()
        self.assertIn('\nRestartForceExitStatus=75\n', drop_in)

    def test_guide_stops_an_active_unit_and_restarts_after_device_missing(self):
        guide = GUIDE.read_text()
        once = guide.split('### Start the owner once')[1].split('\n## ')[0]
        self.assertLess(once.index('sudo systemctl stop'), once.index('sudo systemctl start'))
        row = next(line for line in guide.splitlines() if line.startswith('| `device_missing`'))
        self.assertIn('restart the owner', row)

    def test_tweeter_protection_the_loader_refuses(self):
        first_order = {'type': 'Biquad', 'parameters': {'type': 'HighpassFO', 'freq': 2500}}
        combo = {'type': 'BiquadCombo', 'parameters': {'type': 'LinkwitzRileyHighpass', 'freq': 2500, 'order': 4}}
        for spec in (first_order, combo):
            data = bundle()
            data['camilladsp_config']['filters']['tweeter_hp'] = spec
            with self.subTest(spec=spec):
                self.assertFails(data, 'camilladsp', 'loader refuses')

    def test_tweeter_highpass_must_be_the_first_live_step(self):
        pad = {'type': 'Gain', 'parameters': {'gain': -3}}
        data = bundle()
        config = data['camilladsp_config']
        config['filters']['pad'] = pad
        config['pipeline'].insert(1, {'type': 'Filter', 'channels': [0, 1], 'names': ['pad']})
        self.assertFails(data, 'camilladsp', 'loader refuses')
        config['pipeline'][1] = {'type': 'Filter', 'channels': [0, 1], 'names': ['tweeter_hp'], 'bypassed': True}
        config['filters']['slow'] = {'type': 'Biquad', 'parameters': {'type': 'HighpassFO', 'freq': 2500}}
        next(step for step in config['pipeline'] if step.get('names') == ['tweeter_hp']
             and not step.get('bypassed'))['names'] = ['slow']
        self.assertFails(data, 'camilladsp', 'loader refuses')

    def test_stop_comes_before_the_container_check(self):
        once = GUIDE.read_text().split('### Start the owner once')[1].split('\n## ')[0]
        for stop, check in (('stop it first', 'no generation container'), ('sudo systemctl stop', 'docker ps')):
            self.assertLess(once.index(stop), once.index(check))
        report = self.assertFails(self.changed('systemd', active_state='failed', exec_main_status=1), 'unit_state')
        steps = ' '.join(next(item['remediation'] for item in report['checks'] if item['id'] == 'unit_state'))
        self.assertLess(steps.index('systemctl stop'), steps.index('docker ps'))

    def test_guide_bi_amp_example_names_the_first_outputs(self):
        self.assertIn('--tweeter-channel 0 --tweeter-channel 1', GUIDE.read_text())


class Input(Base):
    def test_not_an_object(self):
        for value in (None, [], 'x', 1, True):
            self.assertFails(value, 'bundle')

    def test_empty(self):
        report = self.assertFails({})
        self.assertTrue({'audio_boot', 'docker_device', 'usb_dac', 'systemd'}
                        <= {item['id'] for item in report['checks']} | {'usb_dac'})

    def test_unknown_key(self):
        data = bundle()
        data['camilla_config'] = {}
        self.assertFails(data, 'bundle', 'camilla_config')

    def test_control_characters_are_not_printed(self):
        data = bundle()
        data['systemd']['active_state'] = '\x1b[2J'
        data['\x1b]0;x'] = 1
        self.assertNotIn('\x1b', doctor.render(doctor.diagnose(data)))

    def load(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'b.json'
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
            return run('--bundle', str(path), '--json')

    def test_bundle_file(self):
        code, out, _ = self.load(json.dumps(bundle()))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['status'], 'healthy')

    def test_malformed_files(self):
        good = json.dumps(bundle())
        for content in ('', '{', 'null', '[]', '{"a":1,"a":2}', good.replace('240', 'NaN'),
                        good.replace('240', 'Infinity'), good.replace('240', '1e999'), '[' * 200000,
                        b'\xff\xfe', good + 'x', ' ' * (doctor.MAX_BUNDLE_BYTES + 1)):
            with self.subTest(content=content[:30]):
                code, out, err = self.load(content)
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(out)['status'], 'failing')
                self.assertNotIn('Traceback', out + err)

    def test_missing_file_and_directory(self):
        for path in ('/nonexistent/bundle.json', str(ROOT)):
            code, out, _ = run('--bundle', path)
            self.assertEqual(code, 2)
            self.assertIn('FAILING', out)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs mkfifo')
    def test_pipe_does_not_block(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkfifo(Path(folder) / 'p')
            self.assertEqual(run('--bundle', str(Path(folder) / 'p'))[0], 2)


class CommandLine(unittest.TestCase):
    def test_preset_exit_codes(self):
        for name, code in (('healthy', 0), ('pin-mismatch', 2), ('unsafe-dsp', 2), ('dac-missing', 2)):
            self.assertEqual(run('--preset', name)[0], code)

    def test_json(self):
        for name in doctor.PRESETS:
            code, out, _ = run('--preset', name, '--json')
            report = json.loads(out)
            self.assertEqual(report['exit_code'], code)
            self.assertEqual(set(report), {'status', 'exit_code', 'root_causes', 'warnings', 'checks'})
            self.assertTrue({item['severity'] for item in report['checks']} <= {'ok', 'warn', 'fail'})

    def test_list_presets(self):
        code, out, _ = run('--list-presets')
        self.assertEqual(code, 0)
        for name in ('healthy', 'pin-mismatch', 'unsafe-dsp', 'dac-missing'):
            self.assertIn(name + ':', out)
        self.assertEqual(set(json.loads(run('--list-presets', '--json')[1])), set(doctor.PRESETS))

    def test_bad_arguments(self):
        for argv in ((), ('--preset', 'nope'), ('--preset', 'healthy', '--list-presets'), ('--pres', 'healthy'),
                     ('--bundle',)):
            with self.subTest(argv=argv):
                self.assertEqual(run(*argv)[0], 2)

    def test_human_output(self):
        out = run('--preset', 'pin-mismatch')[1]
        for text in ('Root causes:', 'Remediation:', 'FAILING (exit 2)'):
            self.assertIn(text, out)

    def test_script_runs_without_site_packages(self):
        for name, code in (('healthy', 0), ('dac-missing', 2)):
            done = subprocess.run([sys.executable, '-I', '-S', '-B', str(SCRIPT), '--preset', name],
                                  capture_output=True, text=True, timeout=60, cwd='/')
            self.assertEqual(done.returncode, code, done.stderr)
            self.assertEqual(done.stderr, '')

    def test_standard_library_and_offline(self):
        tree = ast.parse(SCRIPT.read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split('.')[0])
        self.assertTrue(imported - {'garage_audio'} <= set(sys.stdlib_module_names), imported)
        self.assertFalse(imported & {'yaml', 'socket', 'subprocess', 'urllib', 'http'})


class Documents(unittest.TestCase):
    def test_runner_lists_this_file(self):
        block = re.search(r'^TESTS = \((.*?)^\)', RUNNER.read_text(), re.M | re.S)
        tests = re.findall(r"'([^']+)'", block.group(1))
        self.assertIn('rig_doctor_kit.py', tests)

    def test_no_discussions_links(self):
        for path in (GUIDE, README):
            self.assertNotIn('/discussions', path.read_text().lower())

    def test_relative_links_resolve(self):
        for path in (GUIDE, README):
            for target in re.findall(r'\]\(([^)#\s]+)(?:#[^)]*)?\)', path.read_text()):
                if '://' not in target:
                    self.assertTrue((path.parent / target).exists(), f'{path.name}: {target}')

    def test_guide_covers_the_subjects(self):
        text = GUIDE.read_text()
        for needle in ('audio-boot.json', 'docker-device.json', '0600', '0444', 'Restart=no', 'ROLLBACK',
                       '0.7071', '-12.0', '-0.1', 'Compressor', '800 Hz', '0.75', '20 ms', '240',
                       'receiver_binary_sha256', 'prune'):
            self.assertIn(needle, text)

    def test_guide_names_every_preset_tool(self):
        self.assertIn('run_rig_doctor.py', GUIDE.read_text())
        for name in doctor.PRESETS:
            self.assertIn(name, README.read_text())


if __name__ == '__main__':
    unittest.main()
