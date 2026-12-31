"""The audio-boot contract kit and its guide. Synthetic, standard library only; plays nothing."""
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

KIT = ROOT / 'examples' / 'audio-boot-verify-kit'
SCRIPT = KIT / 'verify_boot_contract.py'
SAMPLES = KIT / 'sample_boot_contracts.json'
GUIDE = ROOT / 'docs' / 'MUSIC_ASSISTANT_AND_SPOTIFY_INTEGRATION.md'
STEREO, PORTED, BIAMP, MISMATCH, SHORT = (
    'stereo_2ch_spotify_connect_pinned_valid', 'two_one_ported_sub_ma_pinned_valid',
    'active_biamp_4ch_ma_pinned_valid', 'receiver_upgrade_sha256_mismatch_blocked',
    'short_session_90min_curfew_valid')
VALID = STEREO, PORTED, BIAMP, SHORT
UNSAFE = {'unsafe_world_readable_boot_json': 'audio_boot_json_mode',
          'unsafe_systemd_restart_always': 'systemd_restart', 'unsafe_play_cap_over_240min': 'max_play_minutes'}
STOP = 'RECEIVER_SHA256_MISMATCH_TERMINAL_STOP'
OTHER_HASH = 'ab' * 32


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


kit = load('verify_boot_contract', SCRIPT)
DATA = json.loads(SAMPLES.read_text(encoding='utf-8'))
BY_NAME = {sample['name']: sample for sample in DATA['samples']}


def contract(name=STEREO, **changes):
    """A copy of a sample's contract. A change to None removes the field."""
    result = copy.deepcopy(BY_NAME[name]['contract'])
    result.update(changes)
    return {key: value for key, value in result.items() if value is not None}


def run(*arguments):
    """(exit status, stdout, stderr) of the command, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = kit.main([str(argument) for argument in arguments])
        except SystemExit as error:
            status = error.code
    return status, out.getvalue(), err.getvalue()


def command(*arguments):
    return subprocess.run([sys.executable, str(SCRIPT), *arguments], capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def accept(self, value):
        result = kit.verify(value)
        self.assertEqual((result['status'], result['exit_code'], result['failed_checks']), ('CONTRACT_VALID', 0, []))
        return result

    def refuse(self, value, check):
        result = kit.verify(value)
        self.assertEqual((result['status'], result['exit_code']), ('CONTRACT_REFUSED', 2))
        self.assertIn(check, result['failed_checks'])
        self.assertIsNone(result['yaml'])
        return result

    def lint_clean(self, value):
        text = self.accept(value)['yaml']
        options = {'speaker_mode': value['speaker_mode']}
        if value['speaker_mode'] == 'biamp':
            options['tweeter_channels'] = [0, 1]
        if value.get('ported_sub'):
            options.update(ported_sub_channels=[2], port_tuning_hz=value['fb_hz'])
        config = kit.parse_yaml(text)
        report = dsp_linter.lint_dsp_config(config, **options)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        return config


class Samples(Case):
    def test_exact_sample_names(self):
        self.assertEqual([sample['name'] for sample in DATA['samples']],
                         [STEREO, PORTED, BIAMP, MISMATCH, SHORT, *UNSAFE])

    def test_every_sample_is_described(self):
        for sample in DATA['samples']:
            self.assertEqual(set(sample), {'name', 'description', 'expected', 'contract'})
            self.assertGreater(len(sample['description']), 20)

    def test_every_sample_gives_its_expected_result(self):
        for name, sample in BY_NAME.items():
            with self.subTest(name):
                result = kit.verify(sample['contract'])
                self.assertEqual({key: result[key] for key in sample['expected']}, sample['expected'])

    def test_valid_samples(self):
        for name in VALID:
            with self.subTest(name):
                self.accept(contract(name))

    def test_stereo_values(self):
        value = contract()
        self.assertEqual((value['output_channels'], value['max_play_minutes'], value['limiter_dbfs']),
                         ([0, 1], 240, -1.0))

    def test_ported_values(self):
        value = contract(PORTED)
        self.assertEqual((value['output_channels'], value['fb_hz'], value['subsonic_hpf_hz']), ([0, 1, 2], 28, 21))

    def test_biamp_values(self):
        value = contract(BIAMP)
        self.assertEqual((value['output_channels'], value['tweeter_hpf_hz']), ([0, 1, 2, 3], 1600))

    def test_short_values(self):
        value = contract(SHORT)
        self.assertEqual((value['max_play_minutes'], value['limiter_dbfs']), (90, -3.0))

    def test_unsafe_samples_fail_only_their_own_check(self):
        for name, check in UNSAFE.items():
            with self.subTest(name):
                self.assertEqual(self.refuse(contract(name), check)['failed_checks'], [check])

    def test_hashes_are_obviously_synthetic(self):
        for sample in DATA['samples']:
            for key in ('receiver_binary_sha256', 'observed_receiver_sha256'):
                value = sample['contract'][key]
                self.assertRegex(value, r'\A[0-9a-f]{64}\Z')
                self.assertEqual(value, value[:16] * 4)


class Modes(Case):
    def test_boot_mode_must_be_0600(self):
        for value in ('0644', '0640', '0400', '0700', '600', '0o600', ' 0600', '', 600, 384, True, []):
            with self.subTest(value):
                self.refuse(contract(audio_boot_json_mode=value), 'audio_boot_json_mode')

    def test_device_mode_must_be_0444(self):
        for value in ('0644', '0666', '0600', '0440', '444', 444, False, {}):
            with self.subTest(value):
                self.refuse(contract(docker_device_json_mode=value), 'docker_device_json_mode')


class Pin(Case):
    def test_mismatch_is_a_terminal_stop(self):
        result = kit.verify(contract(MISMATCH))
        self.assertEqual((result['status'], result['exit_code']), (STOP, 1))
        self.assertIsNone(result['yaml'])

    def test_mismatch_names_the_permission_error(self):
        details = [check['detail'] for check in kit.verify(contract(MISMATCH))['checks'] if check['status'] == 'fail']
        self.assertEqual(len(details), 1)
        self.assertIn('PermissionError', details[0])

    def test_mismatch_explains_the_workflow(self):
        steps = ' '.join(kit.verify(contract(MISMATCH))['operator_steps'])
        for words in ('stopped', 'Never auto-restart', 'provenance and version', 'update the pin deliberately',
                      'roll back'):
            self.assertIn(words, steps)

    def test_no_steps_without_a_mismatch(self):
        self.assertEqual(kit.verify(contract())['operator_steps'], [])

    def test_one_character_is_a_mismatch(self):
        pin = contract()['receiver_binary_sha256']
        self.assertEqual(kit.verify(contract(observed_receiver_sha256=pin[:-1] + '0'))['status'], STOP)

    def test_another_matching_pin_is_valid(self):
        self.accept(contract(receiver_binary_sha256=OTHER_HASH, observed_receiver_sha256=OTHER_HASH))

    def test_format_of_both_hashes(self):
        for key in ('receiver_binary_sha256', 'observed_receiver_sha256'):
            for value in ('', 'a' * 63, 'a' * 65, 'A' * 64, 'g' * 64, 'a' * 64 + '\n', 'sha256:' + 'a' * 57, 7, []):
                with self.subTest(key=key, value=value):
                    self.refuse(contract(**{key: value}), key)

    def test_equal_malformed_hashes_are_refused(self):
        self.refuse(contract(receiver_binary_sha256='A' * 64, observed_receiver_sha256='A' * 64),
                    'receiver_binary_sha256')

    def test_unsafe_and_mismatched_is_refused_with_the_steps(self):
        result = self.refuse(contract(MISMATCH, systemd_restart='always'), 'systemd_restart')
        self.assertIn('receiver_sha256_match', result['failed_checks'])
        self.assertTrue(result['operator_steps'])


class RestartAndCap(Case):
    def test_restart_must_be_no(self):
        for value in ('always', 'on-failure', 'on-abnormal', 'on-success', 'No', 'no ', '', False, 0):
            with self.subTest(value):
                self.refuse(contract(systemd_restart=value), 'systemd_restart')

    def test_cap_bounds_are_included(self):
        for value in (1, 2, 90, 239, 240):
            with self.subTest(value):
                self.accept(contract(max_play_minutes=value))

    def test_cap_outside_is_refused(self):
        for value in (0, -1, 241, 480, 10 ** 400):
            with self.subTest(str(value)[:9]):
                self.refuse(contract(max_play_minutes=value), 'max_play_minutes')

    def test_cap_must_be_a_whole_number(self):
        for value in (90.5, 240.0, '90', True, [90], float('nan')):
            with self.subTest(value):
                self.refuse(contract(max_play_minutes=value), 'max_play_minutes')

    def test_cap_equals_the_platform_cap(self):
        source = (ROOT / 'garage_audio' / 'audio_container.py').read_text(encoding='utf-8')
        self.assertRegex(source, r'(?m)^MAX_PLAY = 4 \* 3600$')
        self.assertEqual(kit.PLAY_MINUTES[1] * 60, 4 * 3600)

    def test_base_unit_has_restart_no(self):
        unit = (ROOT / 'config' / 'system' / 'garage-audio-network.service').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'(?m)^Restart=(.*)$', unit), ['no'])


class Limiter(Case):
    def test_bounds_are_included(self):
        for value in (-12.0, -12, -6, -0.1):
            with self.subTest(value):
                config = self.lint_clean(contract(limiter_dbfs=value))
                self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], value)

    def test_outside_is_refused(self):
        for value in (-12.01, -0.09, 0, 3.0, -100, float('inf'), float('nan')):
            with self.subTest(value):
                self.refuse(contract(limiter_dbfs=value), 'limiter_dbfs')

    def test_type(self):
        for value in ('-1.0', True, [-1.0], {}):
            with self.subTest(value):
                self.refuse(contract(limiter_dbfs=value), 'limiter_dbfs')


class Speakers(Case):
    def test_channels_match_the_mode(self):
        for name, wrong in ((STEREO, [0, 1, 2]), (PORTED, [0, 1]), (BIAMP, [0, 1, 2])):
            with self.subTest(name):
                self.refuse(contract(name, output_channels=wrong), 'output_channels')

    def test_malformed_channels(self):
        for value in ([], [1, 0], [0, 0], [1, 2], [0, True], [0.0, 1.0], ['0', '1'], 2, '01', {}):
            with self.subTest(value):
                self.refuse(contract(output_channels=value), 'output_channels')

    def test_unknown_mode(self):
        for value in ('5.1', 'mono', '', 2.1, [], {}):
            with self.subTest(value):
                self.refuse(contract(speaker_mode=value), 'speaker_mode')

    def test_unknown_source(self):
        for value in ('unknown', '', 1, [], {}):
            with self.subTest(value):
                self.refuse(contract(streaming_source=value), 'streaming_source')

    def test_other_sources_carry_a_note(self):
        self.assertEqual(kit.verify(contract())['notes'], [])
        for source in ('music_assistant', 'airplay', 'local_library'):
            self.assertIn('own hub', self.accept(contract(streaming_source=source))['notes'][0])

    def test_subsonic_at_the_floor(self):
        for fb, floor in ((20, 18), (24, 18), (28, 21), (40, 30), (60, 45)):
            with self.subTest(fb):
                self.lint_clean(contract(PORTED, fb_hz=fb, subsonic_hpf_hz=floor))

    def test_subsonic_below_the_floor(self):
        for fb, value in ((20, 17.9), (28, 20.9), (40, 29.9), (28, 0), (28, -21)):
            with self.subTest(fb=fb, value=value):
                self.refuse(contract(PORTED, fb_hz=fb, subsonic_hpf_hz=value), 'subsonic_hpf_hz')

    def test_subsonic_is_mandatory_and_a_number(self):
        for value in (None, '21', True, float('nan'), 61):
            with self.subTest(value):
                self.refuse(contract(PORTED, subsonic_hpf_hz=value), 'subsonic_hpf_hz')

    def test_port_tuning(self):
        for value in (None, 0, 9.9, 61, '28', True, float('inf'), 10 ** 400):
            with self.subTest(str(value)[:9]):
                self.refuse(contract(PORTED, fb_hz=value), 'subsonic_hpf_hz')

    def test_ported_needs_a_sub_output(self):
        self.refuse(contract(ported_sub=True, fb_hz=28, subsonic_hpf_hz=21), 'subsonic_hpf_hz')

    def test_ported_must_be_a_boolean(self):
        for value in ('true', 1, []):
            with self.subTest(value):
                self.refuse(contract(PORTED, ported_sub=value), 'subsonic_hpf_hz')

    def test_port_values_without_ported_are_refused(self):
        self.refuse(contract(PORTED, ported_sub=False), 'subsonic_hpf_hz')
        self.refuse(contract(PORTED, ported_sub=None), 'subsonic_hpf_hz')

    def test_sealed_sub(self):
        config = self.lint_clean(contract(PORTED, ported_sub=None, fb_hz=None, subsonic_hpf_hz=None))
        self.assertNotIn('sub_subsonic', config['filters'])

    def test_tweeter_highpass_bounds(self):
        for value in (800, 800.0, 1600, 10_000):
            with self.subTest(value):
                self.lint_clean(contract(BIAMP, tweeter_hpf_hz=value))

    def test_tweeter_highpass_outside(self):
        for value in (None, 0, 799.9, 10_001, '1600', True, float('nan')):
            with self.subTest(value):
                self.refuse(contract(BIAMP, tweeter_hpf_hz=value), 'tweeter_hpf_hz')

    def test_tweeter_highpass_only_for_biamp(self):
        self.refuse(contract(tweeter_hpf_hz=1600), 'tweeter_hpf_hz')


class Fields(Case):
    def test_every_required_field(self):
        for key in kit.REQUIRED:
            with self.subTest(key):
                self.assertIn(key, self.refuse(contract(**{key: None}), 'fields')['checks'][0]['detail'])

    def test_unknown_field(self):
        self.assertIn('max_play_minute', self.refuse(contract(max_play_minute=90), 'fields')['checks'][0]['detail'])

    def test_not_an_object(self):
        for value in (None, [], 'contract', 1):
            with self.subTest(value):
                self.refuse(value, 'fields')


class Yaml(Case):
    def test_linter_finds_nothing(self):
        for name in VALID:
            with self.subTest(name):
                self.lint_clean(contract(name))

    def test_output_counts(self):
        for name, count in ((STEREO, 2), (PORTED, 3), (BIAMP, 4), (SHORT, 2)):
            config = self.lint_clean(contract(name))
            self.assertEqual(config['devices']['playback']['channels'], count)
            self.assertEqual(config['mixers']['garage_outputs']['channels']['out'], count)

    def test_every_gain_is_a_cut(self):
        for name in VALID:
            config = self.lint_clean(contract(name))
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
            for item in config['mixers']['garage_outputs']['mapping']:
                self.assertTrue(all(source['gain'] <= 0 for source in item['sources']))

    def test_limiter_is_last_on_every_output(self):
        for name in VALID:
            steps = [step for step in self.lint_clean(contract(name))['pipeline'] if step['type'] == 'Filter']
            self.assertEqual([step['channels'] for step in steps],
                             [[index] for index in contract(name)['output_channels']])
            for step in steps:
                self.assertEqual(step['names'][-1], 'output_limiter')
                self.assertEqual(step['names'].count('output_limiter'), 1)

    def test_subsonic_filter(self):
        config = self.lint_clean(contract(PORTED))
        self.assertEqual(config['filters']['sub_subsonic']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 21.0, 'order': 4})
        self.assertIn('sub_subsonic', config['pipeline'][3]['names'])

    def test_tweeter_filters(self):
        config = self.lint_clean(contract(BIAMP))
        self.assertEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 1600)
        for step in config['pipeline'][1:3]:
            self.assertIn('tweeter_highpass', step['names'])

    def test_a_lint_finding_refuses_the_contract(self):
        for verdict, violations, warnings in (('fail', ['x'], []), ('warn', [], ['x'])):
            report = {'verdict': verdict, 'violations': violations, 'warnings': warnings}
            with mock.patch.object(kit.dsp_linter, 'lint_dsp_config', return_value=report):
                self.refuse(contract(), 'dsp_lint')


class CommandLine(Case):
    def test_no_arguments_verify_every_sample(self):
        self.assertEqual(run(), run('--all'))

    def test_all(self):
        status, out, _ = run('--all')
        self.assertEqual(status, 0)
        self.assertIn('8 of 8 samples gave the documented result: 4 valid, 1 terminal stop, 3 refused.', out)

    def test_all_notices_a_wrong_result(self):
        samples = copy.deepcopy(DATA['samples'])
        samples[0]['contract']['max_play_minutes'] = 241
        with mock.patch.object(kit, 'load_samples', return_value=samples):
            status, out, _ = run('--all')
        self.assertEqual(status, 2)
        self.assertIn('7 of 8', out)

    def test_list(self):
        status, out, _ = run('--list')
        self.assertEqual(status, 0)
        for name in BY_NAME:
            self.assertIn(name, out)

    def test_list_json(self):
        status, out, _ = run('--list', '--json')
        self.assertEqual((status, [item['name'] for item in json.loads(out)]), (0, list(BY_NAME)))

    def test_sample_exit_status(self):
        for name, sample in BY_NAME.items():
            with self.subTest(name):
                status, out, _ = run('--sample', name)
                self.assertEqual(status, sample['expected']['exit_code'])
                self.assertIn(sample['expected']['status'], out)

    def test_json(self):
        for name, sample in BY_NAME.items():
            status, out, _ = run('--sample', name, '--json')
            value = json.loads(out)
            self.assertEqual((value['exit_code'], value['results'][0]['name']), (status, name))
            self.assertNotIn('yaml', value['results'][0])

    def test_all_json(self):
        status, out, _ = run('--all', '--json')
        value = json.loads(out)
        self.assertEqual((status, value['exit_code'], len(value['results'])), (0, 0, 8))
        self.assertTrue(all(result['as_expected'] for result in value['results']))

    def test_emitted_yaml_is_the_verified_one(self):
        for name in VALID:
            status, out, err = run('--sample', name, '--emit-safe-yaml')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(kit.parse_yaml(out), self.lint_clean(contract(name)))

    def test_json_with_yaml(self):
        out = run('--sample', STEREO, '--emit-safe-yaml', '--json')[1]
        self.assertEqual(json.loads(out)['results'][0]['yaml'], kit.safe_yaml(contract()))

    def test_no_yaml_for_blocked_contracts(self):
        for name in (MISMATCH, *UNSAFE):
            status, out, err = run('--sample', name, '--emit-safe-yaml')
            self.assertEqual((status, out), (BY_NAME[name]['expected']['exit_code'], ''))
            self.assertIn('no YAML', err)

    def test_all_yaml_has_only_the_valid_samples(self):
        status, out, _ = run('--all', '--emit-safe-yaml')
        self.assertEqual((status, re.findall(r"(?m)^# contract: '(.*)'$", out)), (0, list(VALID)))

    def test_usage_errors(self):
        for arguments in (['--sample', 'nope'], ['--sample', ''], ['--unknown'], ['--all', '--list'],
                          ['--sample', STEREO, '--all'], ['--samp', STEREO], ['--list', '--emit-safe-yaml']):
            with self.subTest(arguments):
                self.assertEqual(run(*arguments)[:2], (2, ''))

    def test_help(self):
        status, out, _ = run('--help')
        self.assertEqual(status, 0)
        self.assertIn('--contract-file', out)


class ContractFile(Case):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.path = Path(holder.name) / 'contract.json'

    def check(self, content):
        self.path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return run('--contract-file', self.path)

    def test_plain_contract(self):
        self.assertEqual(self.check(json.dumps(contract(BIAMP)))[0], 0)

    def test_wrapped_contract(self):
        self.assertEqual(self.check(json.dumps({'contract': contract()}))[0], 0)

    def test_a_whole_sample(self):
        self.assertEqual(self.check(json.dumps(BY_NAME[MISMATCH]))[0], 1)

    def test_unsafe_contract(self):
        self.assertEqual(self.check(json.dumps(contract(limiter_dbfs=0)))[0], 2)

    def test_malformed_files(self):
        for content in ('', '{', '[]', 'null', '{"contract": []}', '{"contract": {}, "other": 1}', b'\xff\xfe',
                        '[' * 60000, ' ' * 70000, '{"limiter_dbfs": NaN}'):
            with self.subTest(content[:20]):
                status, out, err = self.check(content)
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(err.count('\n'), 1)

    def test_duplicate_key(self):
        text = json.dumps(contract()).replace('{', '{"systemd_restart": "always", ', 1)
        status, _, err = self.check(text)
        self.assertEqual(status, 2)
        self.assertIn('twice', err)

    def test_missing_file_and_directory(self):
        self.assertEqual(run('--contract-file', self.path)[0], 2)
        self.assertEqual(run('--contract-file', self.path.parent)[0], 2)


class Subprocess(Case):
    def test_default_run(self):
        result = command()
        self.assertEqual((result.returncode, result.stderr), (0, ''))

    def test_mismatch(self):
        result = command('--sample', MISMATCH)
        self.assertEqual(result.returncode, 1)
        self.assertIn(STOP, result.stdout)

    def test_unsafe_samples(self):
        for name in UNSAFE:
            with self.subTest(name):
                self.assertEqual(command('--sample', name).returncode, 2)

    def refuse_flag(self, flag):
        for arguments in ([], ['--sample', STEREO], ['--list']):
            result = command(flag, *arguments)
            self.assertEqual((result.returncode, result.stdout), (2, ''))
            self.assertIn(f'{flag} is always refused', result.stderr)

    def test_bypass_sha256_pin(self):
        self.refuse_flag('--bypass-sha256-pin')

    def test_allow_restart_always(self):
        self.refuse_flag('--allow-restart-always')

    def test_allow_exceed_play_cap(self):
        self.refuse_flag('--allow-exceed-play-cap')


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')

    def test_sections(self):
        headings = re.findall(r'(?m)^## (.+)$', self.text)
        for heading in ('Signal-chain architecture', 'Zero-hardware 10-second contract check', 'The sample contracts',
                        'Why Restart=no and SHA-256 receiver pinning protect your speakers',
                        'Standing 4-hour play cap and agent control', 'Contribute your streaming setup'):
            self.assertIn(heading, headings)

    def test_mermaid_chain(self):
        chart = re.search(r'```mermaid\n(flowchart .*?)```', self.text, re.S)[1]
        places = [chart.index(part) for part in ('Spotify Connect', 'Music Assistant', 'SHA-256 pinned', 'CamillaDSP',
                                                'ALSA USB DAC', 'Power amp', 'Garage speakers')]
        self.assertEqual(places, sorted(places))
        self.assertIn('AirPlay', chart)
        self.assertIn('Local library', chart)

    def test_table_has_every_sample_and_its_result(self):
        for name, sample in BY_NAME.items():
            row = re.search(rf'(?m)^\| `{name}` \|.*$', self.text)
            self.assertIsNotNone(row, name)
            self.assertIn(f"exit {sample['expected']['exit_code']}", row[0])

    def test_commands_run(self):
        commands = re.findall(r'(?m)^python3 examples/audio-boot-verify-kit/verify_boot_contract\.py(.*)$', self.text)
        for flag in ('--all', '--list', '--sample', '--contract-file', '--json', '--emit-safe-yaml'):
            self.assertTrue(any(flag in line for line in commands), flag)
        for line in commands:
            if '--contract-file' not in line:
                with self.subTest(line):
                    self.assertEqual(run(*line.split())[0], 1 if MISMATCH in line else 0)

    def test_excerpts_are_real_output(self):
        real = ''.join(run(*arguments)[1] for arguments in (
            ['--all'], ['--sample', MISMATCH], ['--sample', PORTED, '--emit-safe-yaml'])).splitlines()
        excerpts = re.findall(r'```(?:text|yaml)\n(.*?)```', self.text, re.S)
        self.assertEqual(len(excerpts), 3)
        for line in ''.join(excerpts).splitlines():
            self.assertIn(line, real)

    def test_no_link_to_the_disabled_forum(self):
        for path in (GUIDE, SCRIPT, SAMPLES):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8').lower())

    def test_calls_to_contribute(self):
        for target in ('(https://github.com/blankenshipz/garage-audio/issues)',
                       '(https://github.com/blankenshipz/garage-audio/pulls)', '(../CONTRIBUTING.md)'):
            self.assertIn(target, self.text)

    def test_mcp_tool_counts(self):
        for row in ('| **Garage Audio MCP** | 116 |', '| **Ops MCP** | 197, of which 136 are read-only |',
                    '| **Remote MCP** | 3 |'):
            self.assertIn(row, self.text)

    def test_related_guides(self):
        for name in ('audio-boot.md', 'spotify.md', 'spotify-only-quickstart.md'):
            self.assertIn(f'({name})', self.text)

    def test_links_resolve(self):
        checker = load('docs_links_for_audio_boot_kit', ROOT / 'tests' / 'docs_links.py')
        found = list(checker.links(self.text))
        self.assertGreater(len(found), 15)
        self.assertEqual([(line, target) for line, target in found if checker.problem(GUIDE, target)], [])

    def test_no_host_specific_values(self):
        pattern = load('host_values_for_audio_boot_kit', ROOT / 'scripts' / 'check-no-host-values.py').PATTERN
        for path in (GUIDE, SCRIPT, SAMPLES, Path(__file__)):
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(pattern.search(text), path.name)
            self.assertNotRegex(text, r'\b\d{1,3}(?:\.\d{1,3}){3}\b')
            self.assertNotRegex(text, r'\b[\w-]+\.ts\.net\b')


class Registration(unittest.TestCase):
    def test_suite_is_registered(self):
        runner = load('run_synthetic_tests_for_audio_boot_kit', ROOT / 'scripts' / 'run-synthetic-tests')
        self.assertIn('audio_boot_verify_kit.py', runner.TESTS)
        self.assertEqual(len(runner.TESTS), len(set(runner.TESTS)))


if __name__ == '__main__':
    unittest.main()
