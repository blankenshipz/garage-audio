"""Tests of preflight_check.py. Standard library only; no network, no audio device.

  python3 -m unittest examples/commissioning/test_preflight_check.py -v

Changed copies go to a temporary directory. The files of the repository are only read.
"""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples/commissioning/preflight_check.py'
POLICY = ROOT / 'examples/deploy/docker-device.example.json'
BOOT = ROOT / 'examples/deploy/audio-boot.example.json'
STEREO = ROOT / 'examples/dsp-profiles/20-nearfield-workbench.yml'
SEALED = ROOT / 'examples/dsp-profiles/21-bookshelf-sealed-sub.yml'
BIAMP = ROOT / 'examples/dsp-profiles/active-biamp-dual-sub.yml'

_spec = importlib.util.spec_from_file_location('preflight_check', SCRIPT)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

HEX = '0123456789abcdef' * 4


def real_policy(**changes):
    """A version 2 policy without placeholders."""
    return {'version': 2,
            'identity': {'vendor': '30be', 'product': '0101', 'serial': 'AB-12', 'alsa_card': 'DAC', 'pcm': 0},
            'capabilities': {'channels': 8, 'format': 'S32_LE', 'samplerate': 48000},
            'device_uid': 1002, 'device_gid': 1003, 'outputs': [1, 2, 3], **changes}


def real_boot(**changes):
    """A boot configuration without placeholders."""
    root = '/srv/garage-audio'
    names = ('compose.yaml', 'compose.audio.yaml')
    return {'project': 'garage-audio-next',
            'compose': [{'path': f'/opt/garage-audio/releases/r1/{name}', 'sha256': HEX} for name in names],
            'environment': {'path': '/opt/garage-audio/releases/r1/deployment.env', 'sha256': HEX},
            'hook': {'path': '/usr/local/libexec/garage-audio-network/dhcp-hook', 'sha256': HEX},
            'install_root': root, 'ma_settings': root + '/state/ma/settings.json', 'parent_interface': 'eth0',
            'carrier_mac': '02:12:34:56:78:9a', 'carrier_image': 'sha256:' + HEX, 'receiver_binary_sha256': HEX,
            'images': {role: 'sha256:' + HEX for role in (
                'audio-device', 'audio-transport', 'music-assistant', 'audio-observer', 'dashboard')}, **changes}


class Case(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def write(self, name, value):
        path = self.dir / name
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_main(self, policy=POLICY, boot=BOOT, dsp=SEALED, *flags):
        """(exit status, output) of main()."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = check.main(['--device-policy', str(policy), '--boot-config', str(boot),
                                 '--dsp-profile', str(dsp), *flags])
        return status, out.getvalue()

    def report(self, policy=POLICY, boot=BOOT, dsp=SEALED, *flags):
        """The JSON report, after a check that it agrees with the exit status."""
        status, out = self.run_main(policy, boot, dsp, *flags, '--json')
        report = json.loads(out)
        self.assertEqual(status, 1 if report['verdict'] == 'FAIL' else 0)
        self.assertEqual(report['ok'], status == 0)
        return report

    def assert_pass(self, report):
        self.assertEqual(report['verdict'], 'PASS', self.lines(report, 'fail'))

    def assert_fail(self, report, name, text):
        """FAIL, with ``text`` in a failure of the check ``name``."""
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertTrue(any(name == item['name'] and text in item['message'] for item in report['checks']
                            if item['status'] == 'fail'), (name, text, self.lines(report, 'fail')))

    @staticmethod
    def lines(report, status):
        return [f"{item['name']}: {item['message']}" for item in report['checks'] if item['status'] == status]

    def edited(self, source, *changes):
        """A copy of a profile with (old, new) replacements, each of which has to match."""
        text = source.read_text(encoding='utf-8')
        for old, new in changes:
            self.assertIn(old, text)
            text = text.replace(old, new)
        return self.write('edited.yml', text)

    def biamp_policy(self, **changes):
        policy = json.loads(POLICY.read_text(encoding='utf-8'))
        policy.update({'outputs': [1, 2, 3, 4], 'layout': 'bi-amp', **changes})
        return self.write('biamp-policy.json', policy)


class TemplateTests(Case):
    """The unedited files of the repository."""

    def test_templates_with_sealed_sub_pass(self):
        report = self.report()
        self.assert_pass(report)
        warnings = self.lines(report, 'warn')
        for text in ('identity.vendor', 'identity.serial'):
            self.assertTrue(any(line.startswith('device policy: template placeholder') and text in line
                                for line in warnings))
        for text in ('install_root', 'images.dashboard', 'compose[0].sha256', 'carrier_mac'):
            self.assertTrue(any(line.startswith('boot config: template placeholder') and text in line
                                for line in warnings))

    def test_biamp_profile_with_a_biamp_policy_passes(self):
        policy = self.biamp_policy()
        for flags in (('--biamp',), ()):    # without the flag, the layout of the policy decides
            with self.subTest(flags):
                report = self.report(policy, BOOT, BIAMP, *flags)
                self.assert_pass(report)
                self.assertTrue(any('speaker mode biamp' in line for line in self.lines(report, 'pass')))
                self.assertTrue(any(line.startswith('dsp tweeter highpass') for line in self.lines(report, 'pass')))
                self.assertTrue(any('output socket 5, 6' in line and 'worker refuses' in line
                                    for line in self.lines(report, 'warn')))

    def test_biamp_profile_does_not_fit_the_template_policy(self):
        report = self.report(POLICY, BOOT, BIAMP, '--biamp')
        self.assert_fail(report, 'channel map', '--biamp needs a policy')
        self.assert_fail(report, 'channel map', 'output socket 4, 5, 6')

    def test_biamp_profile_without_the_flag_does_not_pass_as_2_1_or_2_2(self):
        self.assert_fail(self.report(POLICY, BOOT, BIAMP), 'dsp tweeter highpass', 'labelled as a tweeter')
        self.assert_fail(self.report(self.biamp_policy(layout='2.2'), BOOT, BIAMP), 'dsp tweeter highpass',
                         'labelled as a tweeter')

    def test_stereo_profile_with_a_stereo_policy(self):
        report = self.report(self.write('p.json', real_policy(outputs=[1, 2])), BOOT, STEREO)
        self.assert_pass(report)
        self.assertTrue(any('speaker mode stereo' in line for line in self.lines(report, 'pass')))

    def test_repository_files_are_not_changed(self):
        files = (POLICY, BOOT, SEALED)
        before = [path.read_bytes() for path in files]
        self.run_main()
        self.assertEqual(before, [path.read_bytes() for path in files])


class PolicyTests(Case):
    def test_filled_in_files_have_no_placeholder_warning(self):
        dsp = self.edited(SEALED, ('hw:CAPTURE_PLACEHOLDER', 'hw:Loopback,1'), ('hw:PLAYBACK_PLACEHOLDER', 'hw:DAC,0'))
        report = self.report(self.write('p.json', real_policy()), self.write('b.json', real_boot()), dsp)
        self.assert_pass(report)
        self.assertFalse([line for line in self.lines(report, 'warn') if 'placeholder' in line])

    def test_version_1_policy(self):
        policy = json.loads((ROOT / 'config/audio-device-policy.json').read_text(encoding='utf-8'))
        report = self.report(self.write('p.json', policy), BOOT, STEREO)
        self.assertIn('device policy: valid version 1 structure', self.lines(report, 'pass'))
        self.assert_fail(report, 'channel map', 'at least 4 channels')

    def test_hard_failures(self):
        identity = real_policy()['identity']
        capabilities = real_policy()['capabilities']
        missing = real_policy()
        del missing['outputs']
        for text, policy in (
                ('duplicate outputs', real_policy(outputs=[1, 1, 2])),
                ('integer from 1 to 8', real_policy(outputs=[1, 2, 9])),
                ('integer from 1 to 8', real_policy(outputs=[0, 1, 2])),
                ('at least 2 outputs', real_policy(outputs=[1])),
                ('2, 3 or 4 outputs', real_policy(outputs=[1, 2, 3, 4, 5])),
                ('layout: required', real_policy(outputs=[1, 2, 3, 4])),
                ('layout: 2.1 required', real_policy(layout='bi-amp')),
                ('keys', real_policy(play_cap_minutes=240)), ('keys', missing),
                ('capabilities.format', real_policy(capabilities={**capabilities, 'format': 'S32LE'})),
                ('identity.vendor', real_policy(identity={**identity, 'vendor': '30BE'})),
                ('identity.serial: placeholder', real_policy(identity={**identity, 'serial': 'CHANGEME'})),
                ('keys', [1, 2]), ('keys', None)):
            with self.subTest(text, policy=policy):
                report = self.report(self.write('p.json', policy))
                self.assert_fail(report, 'device policy', text)
                self.assertTrue(any(line.startswith('channel map') for line in self.lines(report, 'skip')))

    def test_a_placeholder_does_not_hide_another_problem(self):
        policy = json.loads(POLICY.read_text(encoding='utf-8'))
        for text, change in (('duplicate', {'outputs': [1, 1, 2]}), ('device_uid', {'device_uid': 0}),
                             ('identity.vendor', {'identity': {**policy['identity'], 'vendor': 'x<VID>'}}),
                             ('outputs', {'outputs': ['<LEFT>', '<RIGHT>']}),
                             ('capabilities.channels', {'capabilities': {**policy['capabilities'],
                                                                         'channels': '<CHANNELS>'}})):
            with self.subTest(text):
                self.assert_fail(self.report(self.write('p.json', {**policy, **change})), 'device policy', text)


class BootTests(Case):
    def test_play_cap_is_explained_and_is_no_boot_key(self):
        lines = [line for line in self.lines(self.report(), 'pass') if line.startswith('play cap')]
        self.assertEqual(len(lines), 1)
        for text in ('240 minutes', 'enforced by the audio worker', 'not a boot-config key'):
            self.assertIn(text, lines[0])

    def test_an_invented_play_cap_key_is_refused_and_bounded(self):
        for key, value, good in (('play_cap_minutes', 240, True), ('play_cap_minutes', 241, False),
                                 ('max_play_seconds', 14400, True), ('max_play_seconds', 14401, False),
                                 ('playback_limit_hours', 5, False), ('play_cap', True, False)):
            with self.subTest(key, value=value):
                report = self.report(boot=self.write('b.json', real_boot(**{key: value})))
                self.assert_fail(report, 'boot config', 'unknown key')
                self.assertEqual(any(line.startswith('play cap') for line in self.lines(report, 'fail')), not good)

    def test_hard_failures(self):
        images = real_boot()['images']
        missing = real_boot()
        del missing['hook']
        for text, boot in (
                ('missing key(s) hook', missing), ('unknown key(s)', real_boot(comment='x')),
                ('exact network-only boot schema', real_boot(project='other')),
                ('install_root', real_boot(install_root='/etc')),
                ('ma_settings', real_boot(ma_settings='/srv/other/state/ma/settings.json')),
                ('carrier_mac', real_boot(carrier_mac='01:00:00:00:00:01')),
                ('parent_interface', real_boot(parent_interface='lo')),
                ('carrier_image', real_boot(carrier_image='garage-audio:latest')),
                ('role images', real_boot(images={'dashboard': images['dashboard']})),
                ('image ID', real_boot(images={**images, 'dashboard': 'garage-dashboard:local'})),
                ('receiver binary digest', real_boot(receiver_binary_sha256='abc')),
                ('compose', real_boot(compose=[])), ('compose[0]', real_boot(compose=['compose.yaml'])),
                ('environment.path', real_boot(environment={'path': 'deployment.env', 'sha256': HEX})),
                ('hook.sha256', real_boot(hook={'path': '/usr/local/hook', 'sha256': HEX.upper()})),
                ('schema', ['x'])):
            with self.subTest(text):
                self.assert_fail(self.report(boot=self.write('b.json', boot)), 'boot config', text)

    def test_a_placeholder_does_not_hide_another_problem(self):
        template = json.loads(BOOT.read_text(encoding='utf-8'))
        for text, change in (('unknown key(s)', {'extra': 1}), ('ma_settings', {'ma_settings': '<INSTALL_ROOT>/x.json'}),
                             ('carrier_image', {'carrier_image': '<image>:latest'}),
                             ('ma_enrollment', {'ma_enrollment': '<yes or no>'})):
            with self.subTest(text):
                self.assert_fail(self.report(boot=self.write('b.json', {**template, **change})), 'boot config', text)

    def test_partly_filled_in(self):
        template = json.loads(BOOT.read_text(encoding='utf-8'))
        for change in ({'install_root': '/srv/garage-audio'}, {'install_root': '/srv/<name>'},
                       {'carrier_image': '<registry>/audio@sha256:<digest>'},
                       {'carrier_network': {'mode': 'static', 'address': '<ADDRESS>'}}):
            with self.subTest(change):
                settings = change.get('install_root', '<INSTALL_ROOT>')
                settings = '<INSTALL_ROOT>' if '<' in settings else settings
                boot = {**template, 'ma_settings': settings + '/state/ma/settings.json', **change}
                self.assert_pass(self.report(boot=self.write('b.json', boot)))


class DspTests(Case):
    def test_positive_eq_fails(self):
        dsp = self.edited(SEALED, ('gain: -4.0', 'gain: 4.0'))
        report = self.report(dsp=dsp)
        self.assert_fail(report, 'dsp cut-only EQ', 'sub_peq_1 boosts by 4 dB')

    def test_boost_covered_by_headroom_still_fails(self):
        """The linter only warns about this one; the audio worker accepts no EQ gain above 0 dB."""
        config = check.load_yaml(SEALED.read_text(encoding='utf-8'))
        config['filters']['headroom'] = {'type': 'Gain', 'parameters': {'gain': -12}}
        config['filters']['bookshelf_peq_1']['parameters']['gain'] = 3.0
        for step in config['pipeline'][1:]:
            step['names'].insert(0, 'headroom')
        report = self.report(dsp=self.write('dsp.json', config))
        self.assertTrue(any('linter verdict WARN' in line for line in self.lines(report, 'pass')))
        self.assertTrue(any('boosts by 3.00 dB on its own' in line for line in self.lines(report, 'warn')))
        self.assert_fail(report, 'dsp cut-only EQ', 'bookshelf_peq_1')

    def test_linter_boost_violation_fails(self):
        dsp = self.edited(SEALED, ('{channel: 0, gain: -6.02}', '{channel: 0, gain: 6.02}'))
        self.assert_fail(self.report(dsp=dsp), 'dsp profile', 'the limit is 0 dB')

    def test_missing_limiter_fails(self):
        dsp = self.edited(SEALED, ('sub_delay, output_limiter]', 'sub_delay]'))
        self.assert_fail(self.report(dsp=dsp), 'dsp profile', 'Output 2 has no limiter')

    def test_limiter_range(self):
        for level, good in (('-12.0', True), ('-0.1', True), ('-12.1', False), ('-0.05', False), ('0', False),
                            ('1.5', False)):
            with self.subTest(level):
                report = self.report(dsp=self.edited(SEALED, ('clip_limit: -0.5', f'clip_limit: {level}')))
                if good:
                    self.assert_pass(report)
                else:
                    self.assert_fail(report, 'dsp limiter range', '-12 to -0.1 dBFS')
        report = self.report(dsp=self.edited(SEALED, ('      clip_limit: -0.5\n', '')))
        self.assert_fail(report, 'dsp limiter range', 'missing')

    def test_gain_behind_the_limiter_fails(self):
        dsp = self.edited(
            SEALED, ('sub_delay, output_limiter]', 'sub_delay, output_limiter, late]'),
            ('mixers:\n', '  late:\n    type: Gain\n    parameters: {gain: 0.45}\n\nmixers:\n'))
        self.assert_fail(self.report(dsp=dsp), 'dsp limiter range', 'output 2 can reach -0.05 dBFS')

    def test_biamp_without_tweeter_highpass_fails(self):
        dsp = self.edited(BIAMP, ('[tweeter_highpass, output_limiter]', '[output_limiter]'))
        self.assert_fail(self.report(self.biamp_policy(), BOOT, dsp, '--biamp'), 'dsp profile',
                         'Output 0 feeds a tweeter and has no high-pass')

    def test_biamp_tweeter_highpass_below_800_hz_fails(self):
        dsp = self.edited(BIAMP, ('freq: 2000', 'freq: 799'))
        self.assert_fail(self.report(self.biamp_policy(), BOOT, dsp, '--biamp'), 'dsp profile', 'at least 800 Hz')

    def test_first_two_policy_outputs_are_the_tweeters(self):
        """With the woofers on the first two sockets, a profile that has tweeters there does not fit."""
        report = self.report(self.biamp_policy(outputs=[3, 4, 1, 2]), BOOT, BIAMP, '--biamp')
        self.assert_fail(report, 'dsp profile', 'Output 2 feeds a tweeter')

    def test_unlabelled_biamp_profile_is_checked_through_the_policy(self):
        label = '    labels: [tweeter_left, tweeter_right, woofer_left, woofer_right, sub_1, sub_2]\n'
        dsp = self.edited(BIAMP, (label, ''), ('[tweeter_highpass, output_limiter]', '[output_limiter]'))
        self.assert_fail(self.report(self.biamp_policy(), BOOT, dsp), 'dsp profile', 'Output 1 feeds a tweeter')

    def test_unchecked_subsonic_highpass_is_reported(self):
        report = self.report()
        self.assertTrue(any(line.startswith('dsp subsonic highpass') and '--port-tuning-hz' in line
                            for line in self.lines(report, 'warn')))

    def test_json_profile(self):
        config = check.load_yaml(SEALED.read_text(encoding='utf-8'))
        for value in (config, {'config': config}):
            self.assert_pass(self.report(dsp=self.write('dsp.json', value)))
        self.assert_pass(self.report(dsp=self.write('json-in.yml', config)))

    def test_unusable_configurations(self):
        for text in ('a: 1\n', 'filters: [1]\npipeline: []\n', '- 1\n', 'text\n', '\n# nothing\n',
                     'devices: 3\npipeline: x\n'):
            with self.subTest(text):
                self.assertEqual(self.report(dsp=self.write('x.yml', text))['verdict'], 'FAIL')


class ChannelTests(Case):
    def test_too_few_playback_channels(self):
        self.assert_fail(self.report(dsp=STEREO), 'channel map', 'at least 3 channels are needed')

    def test_highest_socket_counts_and_not_the_number_of_outputs(self):
        report = self.report(self.write('p.json', real_policy(outputs=[3, 4, 5])))
        self.assert_fail(report, 'channel map', 'output socket 5')

    def test_more_channels_than_the_dac_has(self):
        policy = real_policy(capabilities={'channels': 4, 'format': 'S32_LE', 'samplerate': 48000},
                             outputs=[1, 2, 3, 4], layout='bi-amp')
        self.assert_fail(self.report(self.write('p.json', policy), BOOT, BIAMP), 'channel map', 'the DAC of the policy has 4')

    def test_extra_output_that_the_policy_could_declare(self):
        report = self.report(self.write('p.json', real_policy(outputs=[1, 2])))
        self.assert_fail(report, 'channel map', 'also feeds output socket 3')

    def test_output_without_a_signal(self):
        config = check.load_yaml(SEALED.read_text(encoding='utf-8'))
        config['devices']['playback']['channels'] = 4
        config['mixers']['stereo_to_2_1']['channels']['out'] = 4
        report = self.report(self.write('p.json', real_policy(outputs=[1, 2, 4])), BOOT, self.write('d.json', config))
        self.assert_fail(report, 'channel map', 'sends nothing to output socket 4')

    def test_missing_playback_channels(self):
        dsp = self.edited(SEALED, ('    channels: 3                         # many interfaces need 4 or more: see the guide\n',
                                   ''))
        self.assert_fail(self.report(dsp=dsp), 'channel map', 'devices.playback.channels')

    def test_other_dac_mode_is_a_warning(self):
        policy = real_policy(capabilities={'channels': 8, 'format': 'S24_3LE', 'samplerate': 96000})
        report = self.report(self.write('p.json', policy))
        self.assert_pass(report)
        warnings = '\n'.join(self.lines(report, 'warn'))
        for text in ('to 8 for this DAC', '96000 Hz', 'S24_3_LE'):
            self.assertIn(text, warnings)


class FileTests(Case):
    def test_unreadable_or_malformed_json(self):
        cases = {'cut.json': '{"version": 2,', 'twice.json': '{"version": 2, "version": 2}', 'nan.json': '{"a": NaN}',
                 'empty.json': '', 'deep.json': '[' * 100_000 + ']' * 100_000}
        for name, text in cases.items():
            path = self.write(name, text)
            with self.subTest(name):
                self.assertEqual(self.report(policy=path)['verdict'], 'FAIL')
                self.assertEqual(self.report(boot=path)['verdict'], 'FAIL')
                self.assertEqual(self.report(dsp=path)['verdict'], 'FAIL')

    def test_binary_missing_and_directory(self):
        binary = self.dir / 'binary.yml'
        binary.write_bytes(b'\xff\xfe\x00')
        for path, text in ((binary, 'not UTF-8'), (self.dir / 'none.json', 'No such file'), (self.dir, 'directory')):
            with self.subTest(path.name):
                self.assert_fail(self.report(policy=path), 'device policy', text)
                self.assert_fail(self.report(boot=path), 'boot config', text)
                self.assert_fail(self.report(dsp=path), 'dsp profile', text)

    def test_malformed_yaml(self):
        for text in ('filters: [a, b\n', 'a: {b: 1\n', 'a: b: c\n', 'a: "open\n', 'a:\n  b: 1\n c: 2\n', 'a: 1\n  b: 2\n',
                     'a:\n\tb: 1\n', 'a: 1\na: 2\n'):
            with self.subTest(text):
                self.assert_fail(self.report(dsp=self.write('x.yml', text)), 'dsp profile', 'YAML: line ')


class YamlTests(unittest.TestCase):
    def test_supported(self):
        for text, expected in (
                ('---\n# c\na: 1 # c\nb: -6.02\nc: a#b\n', {'a': 1, 'b': -6.02, 'c': 'a#b'}),
                ('a:\n- b\n- c: 1\n  d: 2\ne:\n  - - 1\n    - 2\n  -\n    f: 3\n  -\n',
                 {'a': ['b', {'c': 1, 'd': 2}], 'e': [[1, 2], {'f': 3}, None]}),
                ('a: [0]\nb: [x, "y, z", [1, 2.5],]\nc: {d: 0, e: -6.02, f: }\ng: []\nh: {}\n',
                 {'a': [0], 'b': ['x', 'y, z', [1, 2.5]], 'c': {'d': 0, 'e': -6.02, 'f': None}, 'g': [], 'h': {}}),
                ('a: [1,  # one\n  2]\nb: 3\n', {'a': [1, 2], 'b': 3}),
                ("a: 'it''s # x'\n\"b: c\": \"q\\n\\u00e9\"\n", {'a': "it's # x", 'b: c': 'q\n\u00e9'}),
                ('a: true\nb: False\nc: null\nd: ~\ne:\nf: "true"\n',
                 {'a': True, 'b': False, 'c': None, 'd': None, 'e': None, 'f': 'true'}),
                ('a: +12\nb: 1.5e+3\nc: .5\nd: 2-way\ne: hw:0,0\nf: 1.2.3\n',
                 {'a': 12, 'b': 1500.0, 'c': .5, 'd': '2-way', 'e': 'hw:0,0', 'f': '1.2.3'}),
                ('a: 1\r\nb: 2\r\n', {'a': 1, 'b': 2})):
            with self.subTest(text):
                self.assertEqual(check.load_yaml(text), expected)

    def test_refused_and_not_guessed(self):
        for value in ('yes', 'Off', '010', '0x1F', '1_000', '1e3', '1.5e3', '-.5', '.inf', '.NaN', '1:30', '2026-01-02',
                      '&a 1', '*a', '!!str 1', '|', '>', '@x', '`x', '%x', '- 1', '[1] 2', '"a" b', '[a: 1]', '{a}',
                      '[1,,2]', '[a?]', '"\\q"'):
            with self.subTest(value), self.assertRaises(check.YamlError):
                check.load_yaml(f'a: {value}\n')
        for text in ('<<: {a: 1}\n', 'a: 1\n---\nb: 2\n', '%YAML 1.2\n---\na: 1\n', 'on: 1\n', '1: 2\n', 'a: one\n  two\n',
                     'a: ' + '[' * 100 + ']' * 100, ''):
            with self.subTest(text), self.assertRaises(check.YamlError):
                check.load_yaml(text)

    def test_error_names_the_line(self):
        with self.assertRaisesRegex(check.YamlError, '^line 3: '):
            check.load_yaml('a: 1\n# c\nb: yes\n')

    def test_same_result_as_pyyaml(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML is not installed')
        for path in (STEREO, SEALED, BIAMP):
            text = path.read_text(encoding='utf-8')
            self.assertEqual(check.load_yaml(text), yaml.safe_load(text))

    def test_line_break_hidden_in_a_comment_line(self):
        # CR, NEL, LS and PS end a comment for other YAML readers, so what follows them is live YAML.
        for br in ('\r', '\x85', '\u2028', '\u2029'):
            with self.subTest(repr(br)), self.assertRaisesRegex(check.YamlError, 'control character'):
                check.load_yaml('a: 1\n  # note' + br + '  b: 2\n')
        self.assertEqual(check.load_yaml('a: 1\n  #\tnote\n'), {'a': 1})   # a tab in a comment stays allowed


class HiddenLineBreakTests(Case):
    """A profile that hides a +20 dB gain after the limiter behind a line break in a comment."""

    def test_preflight_refuses_it(self):
        base = SEALED.read_text(encoding='utf-8')
        policy, boot = self.write('policy.json', real_policy()), self.write('boot.json', real_boot())
        self.assert_pass(self.report(policy, boot, self.write('plain.yml', base)))
        for br in ('\r', '\x85', '\u2028', '\u2029'):
            text = base.replace('filters:\n', 'filters:\n  # note' + br
                                + '  post_boost: {type: Gain, parameters: {gain: 20.0}}\n', 1)
            text = text.rstrip('\n') + ('\n  # note' + br + '  - type: Filter' + br + '    channels: [0, 1, 2]'
                                           + br + '    names: [post_boost]\n')
            with self.subTest(repr(br)):
                self.assert_fail(self.report(policy, boot, self.write('hidden.yml', text)), 'dsp profile',
                                 'control character')


class CommandTests(Case):
    """The script as a command, from the root and from another directory."""

    def command(self, *args, cwd=ROOT):
        return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, args)], cwd=cwd, capture_output=True,
                              text=True, timeout=60, check=False)

    FILES = ('--device-policy', POLICY, '--boot-config', BOOT, '--dsp-profile', SEALED)

    def test_text_output(self):
        result = self.command(*self.FILES, cwd=self.dir)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('\nPre-flight: PASS\n', result.stdout)
        for text in ('[PASS] device policy: ', '[WARN] boot config: ', '[PASS] channel map: ', '[SKIP] '):
            self.assertIn(text, result.stdout)

    def test_failure(self):
        result = self.command(*self.FILES[:-1], self.dir / 'none.yml')
        self.assertEqual((result.returncode, result.stderr), (1, ''))
        self.assertIn('[FAIL] dsp profile: No such file', result.stdout)
        self.assertIn('\nPre-flight: FAIL\n', result.stdout)

    def test_json_output(self):
        result = self.command(*self.FILES, '--json')
        self.assertEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual((report['verdict'], report['applied'], report['live_sound_changed']), ('PASS', False, False))
        self.assertEqual(sum(report['counts'].values()), len(report['checks']))
        for item in report['checks']:
            self.assertEqual(set(item), {'name', 'status', 'message'})
            self.assertIn(item['status'], ('pass', 'warn', 'fail', 'skip'))

    def test_usage_error(self):
        for args in ((), self.FILES[:4], (*self.FILES, '--no-such-option')):
            with self.subTest(args):
                self.assertEqual(self.command(*args).returncode, 2)

    def test_values_are_not_printed(self):
        policy, boot = real_policy(), copy.deepcopy(real_boot())
        policy['identity']['serial'] = 'PRIVATE-1'
        boot['carrier_mac'] = '03:aa:bb:cc:dd:ee'   # refused: a multicast address
        status, out = self.run_main(self.write('p.json', policy), self.write('b.json', boot))
        self.assertEqual(status, 1)
        self.assertNotIn('PRIVATE-1', out)
        self.assertNotIn('03:aa', out)


if __name__ == '__main__':
    unittest.main()
