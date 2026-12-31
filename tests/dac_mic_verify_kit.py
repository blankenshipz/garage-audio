"""examples/dac-mic-verify-kit and docs/HARDWARE_COMPATIBILITY_AND_DAC_GUIDE.md.

Synthetic, standard library only: no network and no audio hardware. The kit runs as a command, as a user runs it.
"""
import copy
import functools
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

KIT = ROOT / 'examples/dac-mic-verify-kit'
SCRIPT = KIT / 'verify_hardware_profile.py'
SAMPLES = json.loads((KIT / 'sample_rigs.json').read_text(encoding='utf-8'))
GUIDE = ROOT / 'docs/HARDWARE_COMPATIBILITY_AND_DAC_GUIDE.md'
SAFE = {rig['name']: rig for rig in SAMPLES['rigs']}
UNSAFE = {rig['name']: rig for rig in SAMPLES['unsafe_rigs']}
STEREO, SEALED, PORTED, BIAMP, NO_CAL, HOT = (
    'starter_2ch_usb_dac_bookshelf', 'two_car_garage_2_1_sealed_sub', 'two_car_garage_2_2_ported_dual_subs',
    'active_biamp_4ch_pa_horns', 'budget_workshop_uncalibrated_mic_warn', 'hot_dac_fixed_amp_gain_trim_warn')
FEW_CHANNELS, NO_HPF = 'unsafe_insufficient_dac_channels_biamp', 'unsafe_biamp_missing_tweeter_hpf'


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


parse_yaml = load(ROOT / 'examples/dsp-linter/lint_dsp_config.py', 'dac_kit_yaml').parse_yaml


@functools.cache
def cli(*args):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def file(self, content):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'rig.json'
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
        return cli('--rig-file', str(path), '--json')

    def change(self, name, changes):
        """The result of a safe sample rig with changes, given as {'dac.output_channels': 2}."""
        rig = copy.deepcopy(SAFE[name])
        for path, value in changes.items():
            *parents, key = path.split('.')
            target = rig
            for parent in parents:
                target = target[parent]
            target[key] = value
        return self.file(rig)

    def accepted(self, name, /, **changes):
        result = self.change(name, {key.replace('__', '.'): value for key, value in changes.items()})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)['rigs'][0]
        self.assertTrue(report['safe'])
        self.assertEqual((report['lint']['violations'], report['lint']['warnings']), ([], []))
        return report

    def refused(self, name, code, /, **changes):
        result = self.change(name, {key.replace('__', '.'): value for key, value in changes.items()})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        report = json.loads(result.stdout)['rigs'][0]
        self.assertFalse(report['safe'])
        self.assertIn(code, [error['code'] for error in report['errors']])
        self.assertNotIn('starter_yaml', report)

    def unusable(self, content):
        result = self.file(content)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse(json.loads(result.stdout)['ok'])


class SafeRigs(Case):
    def passes(self, name, *warnings):
        result = cli('--rig', name, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)['rigs'][0]
        self.assertEqual([item['code'] for item in report['warnings']], list(warnings))
        self.assertEqual(report['status'], 'warn' if warnings else 'pass')
        return report

    def test_stereo(self):
        self.passes(STEREO)

    def test_sealed_sub(self):
        self.passes(SEALED)

    def test_ported_subs(self):
        self.passes(PORTED)

    def test_biamp(self):
        self.passes(BIAMP)

    def test_missing_calibration_is_a_warning(self):
        self.passes(NO_CAL, 'MIC_CALIBRATION_FILE_MISSING_WARN')

    def test_hot_dac_gets_a_cut(self):
        report = self.passes(HOT, 'HOT_DAC_GAIN_TRIM_WARN')
        self.assertEqual(report['recommended_gain_trim_db'], -14.26)

    def test_warnings_show_in_the_text(self):
        self.assertIn('MIC_CALIBRATION_FILE_MISSING_WARN', cli('--rig', NO_CAL).stdout)
        self.assertIn('gain trim of -14.26 dB', cli('--rig', HOT).stdout)

    def test_all(self):
        result = cli('--all')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Result: 6 safe, 0 refused', result.stdout)
        for name in SAFE:
            self.assertIn(name, result.stdout)

    def test_all_is_the_default(self):
        self.assertEqual(cli().stdout, cli('--all').stdout)

    def test_the_six_samples(self):
        self.assertEqual(list(SAFE), [STEREO, SEALED, PORTED, BIAMP, NO_CAL, HOT])

    def test_a_file_with_a_list(self):
        self.assertEqual(self.file({'rigs': SAMPLES['rigs']}).returncode, 0)


class Output(Case):
    def test_list(self):
        result = cli('--list')
        self.assertEqual(result.returncode, 0)
        for name in [*SAFE, *UNSAFE]:
            self.assertIn(name, result.stdout)

    def test_list_as_json(self):
        rows = json.loads(cli('--list', '--json').stdout)['rigs']
        self.assertEqual({row['name'] for row in rows if row['expected'] == 'safe'}, set(SAFE))

    def test_all_as_json(self):
        data = json.loads(cli('--all', '--json').stdout)
        self.assertTrue(data['ok'])
        self.assertEqual([rig['name'] for rig in data['rigs']], list(SAFE))

    def test_json_has_yaml_only_on_request(self):
        self.assertNotIn('starter_yaml', cli('--all', '--json').stdout)
        data = json.loads(cli('--all', '--json', '--emit-starter-yaml').stdout)
        self.assertTrue(all(rig['starter_yaml'] for rig in data['rigs']))

    def test_help(self):
        self.assertEqual(cli('--help').returncode, 0)

    def test_yaml_of_all_rigs(self):
        result = cli('--all', '--emit-starter-yaml')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.count('\n---\n'), 6)


class StarterYaml(Case):
    def config(self, name, **options):
        result = cli('--rig', name, '--emit-starter-yaml')
        self.assertEqual(result.returncode, 0, result.stderr)
        config = parse_yaml(result.stdout)
        report = lint_dsp_config(config, **options)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        return config

    def test_stereo(self):
        self.config(STEREO)

    def test_sealed_sub(self):
        self.config(SEALED)

    def test_ported_subs(self):
        config = self.config(PORTED, ported_sub_channels=[2, 3], port_tuning_hz=28)
        self.assertGreaterEqual(config['filters']['sub_subsonic']['parameters']['freq'], 21)

    def test_biamp(self):
        config = self.config(BIAMP, speaker_mode='biamp', tweeter_channels=[0, 1])
        self.assertGreaterEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 800)

    def test_uncalibrated_microphone(self):
        self.config(NO_CAL)

    def test_hot_dac_is_trimmed(self):
        config = self.config(HOT)
        self.assertEqual(config['filters']['dac_gain_trim']['parameters']['gain'], -14.26)
        for step in config['pipeline'][1:]:
            self.assertIn('dac_gain_trim', step['names'])

    def options(self, name):
        return {PORTED: {'ported_sub_channels': [2, 3], 'port_tuning_hz': 28},
                BIAMP: {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1]}}.get(name, {})

    def test_devices(self):
        for name, rig in SAFE.items():
            with self.subTest(name):
                devices = self.config(name, **self.options(name))['devices']
                self.assertEqual((devices['samplerate'], devices['capture']['channels'], devices['playback']['channels']),
                                 (48000, 2, rig['dac']['output_channels']))

    def test_limiter_is_last_on_every_output(self):
        for name, rig in SAFE.items():
            with self.subTest(name):
                config = self.config(name, **self.options(name))
                last = {channel: step['names'][-1] for step in config['pipeline'][1:] for channel in step['channels']}
                self.assertEqual(last, dict.fromkeys(range(rig['dac']['output_channels']), 'output_limiter'))
                limit = config['filters']['output_limiter']['parameters']['clip_limit']
                self.assertTrue(-12.0 <= limit <= -0.1)

    def test_no_gain_is_a_boost(self):
        for name in SAFE:
            with self.subTest(name):
                config = self.config(name, **self.options(name))
                gains = [item['parameters'].get('gain', 0) for item in config['filters'].values()]
                gains += [source['gain'] for row in config['mixers']['routing']['mapping'] for source in row['sources']]
                self.assertLessEqual(max(gains), 0)


class Refusals(Case):
    def test_too_few_channels(self):
        result = self.file(UNSAFE[FEW_CHANNELS])
        self.assertEqual(result.returncode, 2)
        self.assertIn('INSUFFICIENT_DAC_CHANNELS', result.stdout)

    def test_missing_tweeter_highpass(self):
        result = self.file(UNSAFE[NO_HPF])
        self.assertEqual(result.returncode, 2)
        self.assertIn('TWEETER_HPF_REQUIRED', result.stdout)

    def test_unsafe_samples_by_name(self):
        for name in UNSAFE:
            self.assertEqual(cli('--rig', name).returncode, 2)

    def test_no_yaml_for_an_unsafe_rig(self):
        result = cli('--rig', NO_HPF, '--emit-starter-yaml')
        self.assertEqual((result.returncode, result.stdout), (2, ''))

    def test_one_unsafe_rig_fails_the_file(self):
        self.assertEqual(self.file({'rigs': [SAFE[STEREO], UNSAFE[NO_HPF]]}).returncode, 2)

    def flag(self, flag):
        for args in ((flag,), (flag, '--all'), (flag, '--list'), (flag, '--rig', STEREO, '--json')):
            result = cli(*args)
            self.assertEqual(result.returncode, 2)
            self.assertIn(f'{flag} is refused', result.stderr)

    def test_bypass_channel_check(self):
        self.flag('--bypass-channel-check')

    def test_bypass_safety_bounds(self):
        self.flag('--bypass-safety-bounds')

    def test_disable_limiter(self):
        self.flag('--disable-limiter')

    def test_unknown_rig(self):
        result = cli('--rig', 'no_such_rig')
        self.assertEqual(result.returncode, 2)
        self.assertIn('unknown rig', result.stderr)

    def test_unknown_flag(self):
        self.assertEqual(cli('--force').returncode, 2)

    def test_two_sources(self):
        self.assertEqual(cli('--all', '--rig', STEREO).returncode, 2)


class Boundaries(Case):
    def test_limiter_lowest(self):
        self.accepted(STEREO, limiter_ceiling_dbfs=-12.0)

    def test_limiter_highest(self):
        self.accepted(STEREO, limiter_ceiling_dbfs=-0.1)

    def test_limiter_too_low(self):
        self.refused(STEREO, 'LIMITER_OUT_OF_RANGE', limiter_ceiling_dbfs=-12.1)

    def test_limiter_at_zero(self):
        self.refused(STEREO, 'LIMITER_OUT_OF_RANGE', limiter_ceiling_dbfs=0)

    def test_limiter_null(self):
        self.refused(STEREO, 'INVALID_VALUE', limiter_ceiling_dbfs=None)

    def test_tweeter_800(self):
        self.accepted(BIAMP, tweeter_hpf_hz=800)

    def test_tweeter_799(self):
        self.refused(BIAMP, 'TWEETER_HPF_OUT_OF_RANGE', tweeter_hpf_hz=799)

    def test_tweeter_missing(self):
        self.refused(BIAMP, 'TWEETER_HPF_REQUIRED', tweeter_hpf_hz=None)

    def test_play_240(self):
        self.accepted(STEREO, max_play_minutes=240)

    def test_play_241(self):
        self.refused(STEREO, 'PLAY_CAP_EXCEEDED', max_play_minutes=241)

    def test_play_zero(self):
        self.refused(STEREO, 'PLAY_CAP_EXCEEDED', max_play_minutes=0)

    def test_measurement_at_the_ceiling(self):
        self.accepted(STEREO, measurement_level_dbfs=-12)

    def test_measurement_above_the_ceiling(self):
        self.refused(STEREO, 'MEASUREMENT_LEVEL_TOO_HIGH', measurement_level_dbfs=-11.9)

    def test_ported_floor_from_the_tuning(self):
        self.accepted(PORTED, subsonic_hpf_hz=21)
        self.refused(PORTED, 'PORTED_SUBSONIC_HPF_TOO_LOW', subsonic_hpf_hz=20.9)

    def test_ported_floor_of_18_hz(self):
        subs = [{'type': 'ported', 'fb_hz': 20}] * 2
        self.accepted(PORTED, subs=subs, subsonic_hpf_hz=18)
        self.refused(PORTED, 'PORTED_SUBSONIC_HPF_TOO_LOW', subs=subs, subsonic_hpf_hz=17.9)

    def test_the_highest_tuning_counts(self):
        subs = [{'type': 'ported', 'fb_hz': 28}, {'type': 'ported', 'fb_hz': 40}]
        self.refused(PORTED, 'PORTED_SUBSONIC_HPF_TOO_LOW', subs=subs, subsonic_hpf_hz=29.9)
        self.accepted(PORTED, subs=subs, subsonic_hpf_hz=30)

    def test_ported_without_highpass(self):
        self.refused(PORTED, 'PORTED_SUBSONIC_HPF_REQUIRED', subsonic_hpf_hz=None)

    def test_sealed_without_highpass(self):
        self.accepted(SEALED, subsonic_hpf_hz=None)

    def channels(self, name, needed):
        self.accepted(name, dac__output_channels=needed)
        self.refused(name, 'INSUFFICIENT_DAC_CHANNELS', dac__output_channels=needed - 1)

    def test_channels_stereo(self):
        self.channels(STEREO, 2)

    def test_channels_one_sub(self):
        self.channels(SEALED, 3)

    def test_channels_two_subs(self):
        self.channels(PORTED, 4)

    def test_channels_biamp(self):
        self.channels(BIAMP, 4)

    def test_dac_without_48000(self):
        self.refused(STEREO, 'SAMPLE_RATE_48K_REQUIRED', dac__sample_rates_hz=[44100, 96000])

    def test_rig_at_another_rate(self):
        self.refused(STEREO, 'SAMPLE_RATE_48K_REQUIRED', sample_rate_hz=96000)

    def test_dac_without_uac2(self):
        self.refused(STEREO, 'UAC2_REQUIRED', dac__uac2=False)

    def test_equal_voltage_needs_no_trim(self):
        report = self.accepted(HOT, dac__max_output_vrms=0.775)
        self.assertEqual((report['warnings'], report['recommended_gain_trim_db']), ([], 0.0))

    def test_a_quiet_dac_is_never_boosted(self):
        self.assertEqual(self.accepted(HOT, dac__max_output_vrms=0.1)['recommended_gain_trim_db'], 0.0)

    def test_calibrated_without_a_file(self):
        report = self.accepted(STEREO, mic__calibration_file=None)
        self.assertEqual(report['warnings'][0]['code'], 'MIC_CALIBRATION_FILE_MISSING_WARN')

    def test_wrong_number_of_subs(self):
        self.refused(PORTED, 'SUB_COUNT_MISMATCH', subs=[{'type': 'ported', 'fb_hz': 28}])


class Malformed(Case):
    NUMBERS = ('limiter_ceiling_dbfs', 'measurement_level_dbfs', 'max_play_minutes', 'sample_rate_hz',
               'dac.output_channels', 'dac.max_output_vrms', 'amp.max_input_vrms', 'tweeter_hpf_hz')

    def every_number(self, value):
        for key in self.NUMBERS:
            with self.subTest(key):
                result = self.change(BIAMP, {key: value})
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn('INVALID_VALUE', result.stdout)

    def test_booleans(self):
        self.every_number(True)

    def test_text(self):
        self.every_number('-12')

    def test_nan(self):
        self.unusable(json.dumps({**SAFE[STEREO], 'limiter_ceiling_dbfs': float('nan')}))

    def test_infinity(self):
        self.unusable(json.dumps({**SAFE[STEREO], 'measurement_level_dbfs': float('-inf')}))

    def test_numbers_that_overflow(self):
        for number in ('-1e999', '-1' + '0' * 400):
            text = json.dumps(SAFE[STEREO]).replace('"measurement_level_dbfs": -20.0',
                                                    f'"measurement_level_dbfs": {number}')
            self.assertIn(number, text)
            self.unusable(text)

    def test_unknown_topology(self):
        for value in ('surround_7_1', None, ['stereo_2_0']):
            self.refused(STEREO, 'UNKNOWN_TOPOLOGY', topology=value)

    def test_not_json(self):
        for text in ('', '{', 'rigs: []', '[' * 100_000):
            self.unusable(text)

    def test_duplicate_key(self):
        self.unusable('{"name": "a", "name": "b"}')

    def test_wrong_shapes(self):
        for value in ([], 1, None, {}, {'rigs': []}, {'rigs': {}}, {'rigs': [1]}):
            with self.subTest(value):
                self.unusable(value)

    def test_wrong_parts(self):
        for key in ('dac', 'amp', 'mic', 'subs'):
            for value in (1, 'x', [1]):
                with self.subTest(key=key, value=value):
                    self.refused(STEREO, 'INVALID_VALUE', **{key: value})

    def test_each_part_is_needed(self):
        for key in SAFE[STEREO]:
            if key in ('subs', 'subsonic_hpf_hz', 'tweeter_hpf_hz'):
                continue
            with self.subTest(key):
                self.unusable({name: value for name, value in SAFE[STEREO].items() if name != key})

    def test_a_name_cannot_add_yaml(self):
        self.refused(STEREO, 'INVALID_VALUE', name='x\nfilters:')

    def test_unknown_sub_type(self):
        self.refused(SEALED, 'INVALID_VALUE', subs=[{'type': 'bandpass', 'fb_hz': 30}])

    def test_missing_file(self):
        result = cli('--rig-file', str(KIT / 'no-such-file.json'))
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('Traceback', result.stderr)


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')

    def test_quickstart(self):
        command = 'python3 examples/dac-mic-verify-kit/verify_hardware_profile.py'
        for option in ('--all', '--list', '--rig ', '--rig-file '):
            self.assertIn(f'{command} {option}', self.text)
        for option in ('--json', '--emit-starter-yaml'):
            self.assertIn(option, self.text)

    def test_no_link_to_discussions(self):
        needle = '/' + 'discussions'
        for path in (GUIDE, SCRIPT, KIT / 'sample_rigs.json', Path(__file__)):
            self.assertNotIn(needle, path.read_text(encoding='utf-8').lower(), path.name)

    def test_community_links(self):
        for link in ('(https://github.com/blankenshipz/garage-audio/issues)',
                     '(https://github.com/blankenshipz/garage-audio/pulls)', '(../CONTRIBUTING.md)'):
            self.assertIn(link, self.text)

    def test_mcp_tool_counts(self):
        for count in ('116 Garage Audio MCP tools', '197 Ops MCP tools (136 read-only)', '3 Remote MCP tools'):
            self.assertIn(count, self.text)

    def test_every_topology_and_warning(self):
        for word in ('stereo_2_0', 'stereo_2_1', 'dual_sub_2_2', 'active_biamp_4ch', 'HOT_DAC_GAIN_TRIM_WARN',
                     'MIC_CALIBRATION_FILE_MISSING_WARN'):
            self.assertIn(word, self.text)

    def test_guardrails(self):
        for limit in ('[-12.0, -0.1] dBFS', '>= 800 Hz', 'max(18.0, 0.75 * Fb)', '-12 dBFS', '-20 dBFS', '0 to 20 ms',
                      '<= 240 minutes', 'Q <= 0.7071'):
            self.assertIn(limit, self.text)

    def test_bring_up(self):
        for item in ('aplay -l', 'arecord -l', 'enable_rate_adjust', '/etc/garage-audio/docker-device.json', '<SERIAL>'):
            self.assertIn(item, self.text)


class Registration(unittest.TestCase):
    def test_runner(self):
        self.assertIn('dac_mic_verify_kit.py', load(ROOT / 'scripts/run-synthetic-tests', 'dac_kit_runner').TESTS)


if __name__ == '__main__':
    unittest.main()
