"""Deploy preflight and rollback readiness engine. Synthetic: no host, Docker, systemd or audio device is used."""
import ast
import copy
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import deploy_rollback_preflight_engine as engine  # noqa: E402

MODULE = 'garage_audio.deploy_rollback_preflight_engine'
GUIDE = ROOT / 'docs/deploy-rollback-preflight-engine.md'
HEALTHY = ROOT / 'examples/ops-runbook-kit/bundles/healthy-release/camilladsp.yml'
CLEAN = 'clean_release_ready'
STATUS = {
    CLEAN: 'READY', 'receiver_sha256_pin_mismatch': 'BLOCKED_PIN_MISMATCH', 'missing_rollback_and_low_disk': 'BLOCKED',
    'bad_permissions_world_readable_boot': 'BLOCKED', 'boosted_eq_candidate': 'BLOCKED', 'tight_disk_space': 'WARN'}
REFUSED = {'unsafe_bypass_pin_check': 'unsafe_pin_bypass', 'unsafe_systemd_restart_always': 'unsafe_restart_override',
           'unsafe_docker_prune_in_plan': 'forbidden_prune'}


def evaluate(**values):
    return engine.evaluate_deploy_preflight(values, preset=CLEAN)


def cli(*args, stdin=''):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, input=stdin, text=True,
                          capture_output=True, timeout=60)


class Case(unittest.TestCase):
    def severity(self, report, check):
        found = [item for item in report['findings'] if item['check'] == check]
        self.assertEqual(len(found), 1, check)
        return found[0]['severity']

    def message(self, report, check):
        return next(item['message'] for item in report['findings'] if item['check'] == check)

    def judged(self, check, severity, **values):
        """The one check has this severity, and the status follows from it."""
        report = evaluate(**values)
        self.assertEqual(self.severity(report, check), severity, values)
        self.assertEqual(report['status'], {'OK': 'READY', 'WARN': 'WARN', 'CRITICAL': 'BLOCKED'}[severity])
        self.assertEqual(report['ok'], severity == 'OK')
        return report

    def refused(self, code, **values):
        with self.assertRaises(engine.DeployPreflightError) as caught:
            evaluate(**values)
        self.assertEqual(caught.exception.code, code, values)
        return caught.exception


class BootMode(Case):
    def test_0600_as_text(self):
        self.judged('audio_boot_mode', 'OK', audio_boot_mode='0600')

    def test_0o600_as_text(self):
        self.judged('audio_boot_mode', 'OK', audio_boot_mode='0o600')

    def test_600_without_a_zero(self):
        self.judged('audio_boot_mode', 'OK', audio_boot_mode='600')

    def test_integer(self):
        self.judged('audio_boot_mode', 'OK', audio_boot_mode=0o600)

    def test_decimal_600_is_another_mode(self):
        self.judged('audio_boot_mode', 'CRITICAL', audio_boot_mode=600)

    def test_group_or_world_access(self):
        for mode in ('0640', '0644', '0604', '0660', '0666', '0777', '0601'):
            with self.subTest(mode=mode):
                report = self.judged('audio_boot_mode', 'CRITICAL', audio_boot_mode=mode)
                self.assertIn('Group or others', self.message(report, 'audio_boot_mode'))

    def test_any_other_mode(self):
        for mode in ('0400', '0700', '0000', '4600', '1600'):
            with self.subTest(mode=mode):
                self.judged('audio_boot_mode', 'CRITICAL', audio_boot_mode=mode)

    def test_not_a_mode(self):
        for mode in (None, '', 'rw-------', '0800', '-600', -1, 384.0, True, [], '06000', 10 ** 30):
            with self.subTest(mode=mode):
                self.judged('audio_boot_mode', 'CRITICAL', audio_boot_mode=mode)


class DeviceMode(Case):
    def test_accepted_modes(self):
        for mode in ('0444', '0440', '0400', '0o444', '444', 0o444, 0o440, 0o400):
            with self.subTest(mode=mode):
                self.judged('docker_device_mode', 'OK', docker_device_mode=mode)

    def test_every_writable_bit(self):
        for bit in (0o200, 0o020, 0o002):
            with self.subTest(bit=oct(bit)):
                report = self.judged('docker_device_mode', 'CRITICAL', docker_device_mode=0o444 | bit)
                self.assertIn('writable', self.message(report, 'docker_device_mode'))

    def test_common_writable_modes(self):
        for mode in ('0644', '0600', '0666', '0664'):
            with self.subTest(mode=mode):
                self.judged('docker_device_mode', 'CRITICAL', docker_device_mode=mode)

    def test_odd_but_not_writable(self):
        for mode in ('0555', '0404', '0000', '4444'):
            with self.subTest(mode=mode):
                self.judged('docker_device_mode', 'WARN', docker_device_mode=mode)

    def test_not_a_mode(self):
        for mode in (None, 'r--r--r--', '0999', {}):
            with self.subTest(mode=mode):
                self.judged('docker_device_mode', 'CRITICAL', docker_device_mode=mode)


class ReceiverPin(Case):
    def setUp(self):
        self.report = evaluate(observed_receiver_sha256='b' * 64)

    def test_match(self):
        report = self.judged('receiver_sha256', 'OK')
        self.assertFalse(report['terminal_stop'])
        self.assertIsNone(report['operator_decision_required'])

    def test_mismatch_is_a_terminal_stop(self):
        self.assertEqual(self.report['status'], 'BLOCKED_PIN_MISMATCH')
        self.assertIs(self.report['terminal_stop'], True)
        self.assertIs(self.report['ok'], False)
        self.assertEqual(self.report['restart_policy'], 'Restart=no')
        self.assertEqual(self.severity(self.report, 'receiver_sha256'), 'CRITICAL')

    def test_one_character_is_enough(self):
        self.assertEqual(evaluate(observed_receiver_sha256='a' * 63 + 'b')['status'], 'BLOCKED_PIN_MISMATCH')

    def test_mismatch_wins_over_other_findings(self):
        report = evaluate(observed_receiver_sha256='b' * 64, audio_boot_mode='0644', free_disk_gb=0)
        self.assertEqual(report['status'], 'BLOCKED_PIN_MISMATCH')
        self.assertEqual(report['checks']['critical'], 3)

    def test_an_operator_has_to_decide(self):
        for text in (self.message(self.report, 'receiver_sha256'), self.report['operator_decision_required']):
            self.assertIn('explicit operator decision is required', text)
            self.assertIn('update receiver_binary_sha256 deliberately', text)
            self.assertIn('restore the pinned binary', text)
            self.assertIn('never updated automatically', text)

    def test_the_observed_hash_is_never_offered_as_a_pin(self):
        self.assertNotIn('b' * 64, json.dumps(self.report))

    def test_malformed_hashes_are_refused(self):
        for field in ('pinned_receiver_sha256', 'observed_receiver_sha256'):
            for value in ('', 'a' * 63, 'a' * 65, 'g' * 64, 'a' * 64 + '\n', 'sha256:' + 'a' * 64, None, 1, []):
                with self.subTest(field=field, value=value):
                    self.refused('malformed_sha256', **{field: value})

    def test_uppercase_is_malformed(self):
        self.refused('malformed_sha256', pinned_receiver_sha256='A' * 64, observed_receiver_sha256='A' * 64)


class Policy(Case):
    def test_no(self):
        self.judged('systemd_restart', 'OK', systemd_restart='no')

    def test_every_other_policy(self):
        for value in ('always', 'on-failure', 'on-abnormal', 'on-abort', 'on-watchdog', 'on-success', 'unless-stopped',
                      'No', 'no ', '', None, False, 0):
            with self.subTest(value=value):
                report = self.judged('systemd_restart', 'CRITICAL', systemd_restart=value)
                self.assertIn('Set Restart=no', self.message(report, 'systemd_restart'))

    def test_override_is_refused(self):
        self.refused('unsafe_restart_override', allow_systemd_restart=True)

    def test_override_is_refused_with_a_good_policy_too(self):
        self.refused('unsafe_restart_override', allow_systemd_restart=True, systemd_restart='no')

    def test_play_cap_within_the_limit(self):
        for value in (1, 60, 239.5, 240):
            with self.subTest(value=value):
                self.judged('play_cap_minutes', 'OK', play_cap_minutes=value)

    def test_play_cap_above_the_limit_is_refused(self):
        for value in (240.01, 241, 360, 10 ** 400, float('inf')):
            with self.subTest(value=value):
                self.refused('unsafe_play_cap', play_cap_minutes=value)

    def test_play_cap_that_is_no_duration_is_refused(self):
        for value in (0, -1, '240', True, float('nan')):
            with self.subTest(value=value):
                self.refused('invalid_input', play_cap_minutes=value)

    def test_missing_play_cap_warns(self):
        self.judged('play_cap_minutes', 'WARN', play_cap_minutes=None)


class CandidateDsp(Case):
    def yaml(self, old, new):
        self.assertIn(old, engine.CLEAN_DSP_YAML)
        return engine.CLEAN_DSP_YAML.replace(old, new)

    def config(self):
        return engine._load_yaml_reader()(engine.CLEAN_DSP_YAML)

    def test_clean_candidate(self):
        report = self.judged('dsp_linter', 'OK')
        self.assertEqual({**report['dsp_lint'], 'skipped_checks': None},
                         {'verdict': 'pass', 'violations': 0, 'warnings': 0, 'skipped_checks': None})

    def test_healthy_release_of_the_runbook_kit(self):
        self.judged('dsp_linter', 'OK', candidate_dsp_yaml=HEALTHY.read_text(encoding='utf-8'))

    def test_config_replaces_the_yaml_of_a_preset(self):
        self.judged('dsp_linter', 'OK', candidate_dsp_config=self.config())

    def test_boosted_eq(self):
        report = evaluate(candidate_dsp_yaml=self.yaml('gain: -2.5', 'gain: 3.0'))
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertEqual(self.severity(report, 'dsp_linter'), 'CRITICAL')
        self.assertIn('woofer_eq', self.message(report, 'dsp_bounds'))

    def test_boost_covered_by_headroom_is_blocked(self):
        """The linter only warns; a deployment needs zero warnings."""
        config = self.config()
        config['filters']['woofer_eq']['parameters']['gain'] = 3.0
        config['filters']['headroom'] = {'type': 'Gain', 'parameters': {'gain': -6.0}}
        config['pipeline'][2]['names'].insert(0, 'headroom')
        report = evaluate(candidate_dsp_config=config)
        self.assertEqual(report['dsp_lint']['verdict'], 'warn')
        self.assertEqual(self.severity(report, 'dsp_linter'), 'CRITICAL')

    def test_unused_boost_is_blocked(self):
        config = self.config()
        config['filters']['spare'] = {'type': 'Biquad',
                                      'parameters': {'type': 'Peaking', 'freq': 100, 'q': 1.0, 'gain': 0.5}}
        self.judged('dsp_bounds', 'CRITICAL', candidate_dsp_config=config)

    def test_limiter_bounds_are_inclusive(self):
        for value in ('-12.0', '-0.1'):
            with self.subTest(value=value):
                self.judged('dsp_bounds', 'OK', candidate_dsp_yaml=self.yaml('clip_limit: -1.0', f'clip_limit: {value}'))

    def test_limiter_outside_the_bounds(self):
        for value in ('0.0', '-0.05', '-12.1', '3.0'):
            with self.subTest(value=value):
                self.judged('dsp_bounds', 'CRITICAL',
                            candidate_dsp_yaml=self.yaml('clip_limit: -1.0', f'clip_limit: {value}'))

    def test_missing_limiter(self):
        text = self.yaml(', output_limiter]', ']')
        self.judged('dsp_linter', 'CRITICAL', candidate_dsp_yaml=text)

    def test_shelf_q(self):
        for q, severity in ((0.5, 'OK'), (0.7071, 'OK'), (0.70710678, 'OK'), (0.72, 'CRITICAL'), (2.0, 'CRITICAL')):
            with self.subTest(q=q):
                text = self.yaml('{type: Peaking, freq: 180, q: 3.0, gain: -2.5}',
                                 f'{{type: Lowshelf, freq: 180, q: {q}, gain: -2.5}}')
                self.judged('dsp_bounds', severity, candidate_dsp_yaml=text)

    def test_low_tweeter_highpass(self):
        self.judged('dsp_linter', 'CRITICAL', candidate_dsp_yaml=self.yaml('LinkwitzRileyHighpass, freq: 2000',
                                                                          'LinkwitzRileyHighpass, freq: 300'))

    def test_unparseable_yaml_is_a_finding(self):
        for text in ('a: [1, 2', 'a: &anchor 1', '', '\t- x: : :', 'a: 1\na: 2', '[' * 5000, 'x' * (1024 * 1024 + 1), 7):
            with self.subTest(text=str(text)[:20]):
                report = self.judged('candidate_dsp', 'CRITICAL', candidate_dsp_yaml=text)
                self.assertIn('Unparseable YAML', self.message(report, 'candidate_dsp'))
                self.assertIsNone(report['dsp_lint'])

    def test_yaml_that_is_no_mapping(self):
        self.judged('candidate_dsp', 'CRITICAL', candidate_dsp_yaml='- 1\n- 2\n')

    def test_unusable_configurations_do_not_crash(self):
        for config in ({}, {'filters': []}, {'filters': {'x': None}}, {'filters': {1: {'type': 'Biquad'}}},
                       {'filters': {'x': {'type': 'Limiter', 'parameters': {'clip_limit': 'low'}}}}):
            with self.subTest(config=config):
                self.assertEqual(evaluate(candidate_dsp_config=config)['status'], 'BLOCKED')

    def test_wrapped_configuration_is_judged_too(self):
        config = self.config()
        config['filters']['output_limiter']['parameters']['clip_limit'] = -0.05
        self.judged('dsp_bounds', 'CRITICAL', candidate_dsp_config={'config': config})

    def test_missing_candidate(self):
        self.judged('candidate_dsp', 'CRITICAL', candidate_dsp_yaml=None)

    def test_both_forms_are_refused(self):
        self.refused('invalid_input', candidate_dsp_yaml='a: 1', candidate_dsp_config={'a': 1})

    def test_missing_reader_is_a_finding(self):
        with mock.patch.object(engine, 'YAML_READER', ROOT / 'missing/reader.py'):
            report = self.judged('candidate_dsp', 'CRITICAL')
        self.assertIn('not available', self.message(report, 'candidate_dsp'))

    def test_the_reader_leaves_no_trace_in_sys(self):
        before = list(sys.path), sys.dont_write_bytecode
        evaluate()
        self.assertEqual((sys.path, sys.dont_write_bytecode), before)

    def test_bad_speaker_option_is_refused(self):
        self.refused('invalid_input', speaker_mode='7.1')

    def test_speaker_options_reach_the_linter(self):
        self.judged('dsp_linter', 'CRITICAL', tweeter_channels=[0, 1, 2])


class Rollback(Case):
    def test_backup_dir(self):
        for value in (None, '', '   '):
            with self.subTest(value=value):
                self.judged('backup_dir', 'CRITICAL', backup_dir=value)

    def test_rollback_md(self):
        for value in (None, False):
            with self.subTest(value=value):
                self.judged('rollback_md', 'CRITICAL', rollback_md_present=value)

    def test_rollback_md_must_be_a_boolean(self):
        for value in (1, 0, 'yes', []):
            with self.subTest(value=value):
                self.refused('invalid_input', rollback_md_present=value)

    def test_prior_release(self):
        self.judged('prior_release_tag', 'CRITICAL', prior_release_tag='')

    def test_preserved_images(self):
        for value in (None, [], ['', ' ']):
            with self.subTest(value=value):
                self.judged('preserved_image_tags', 'CRITICAL', preserved_image_tags=value)

    def test_preserved_images_must_be_a_list(self):
        self.refused('invalid_input', preserved_image_tags='garage-audio-audio:release-previous')

    def test_text_that_would_break_the_checklist_is_refused(self):
        for value in ('/x\n```\nrm', '/x`y`', '/x\x1b[0m', 5, 'x' * 600):
            with self.subTest(value=value):
                self.refused('invalid_input', backup_dir=value)

    def test_disk_ok(self):
        for value in (5, 5.0, 500):
            self.judged('free_disk_gb', 'OK', free_disk_gb=value)

    def test_disk_warning(self):
        for value in (4.99, 3, 2.0):
            self.judged('free_disk_gb', 'WARN', free_disk_gb=value)

    def test_disk_critical(self):
        for value in (1.99, 0.1, 0, None):
            self.judged('free_disk_gb', 'CRITICAL', free_disk_gb=value)

    def test_message_does_not_round_over_a_threshold(self):
        self.assertIn('4.99999999 GB', self.message(evaluate(free_disk_gb=4.99999999), 'free_disk_gb'))

    def test_negative_disk_is_refused(self):
        for value in (-0.01, -5, float('-inf')):
            self.refused('negative_disk_space', free_disk_gb=value)

    def test_disk_that_is_no_number_is_refused(self):
        for value in ('20', True, float('nan'), float('inf')):
            self.refused('invalid_input', free_disk_gb=value)


class Plan(Case):
    def test_prunes_are_refused(self):
        for command in ('docker system prune', 'docker system prune -af --volumes', 'docker image prune -a',
                        'docker builder prune', 'docker prune', 'docker volume prune', 'docker container prune',
                        'docker buildx prune', 'sudo /usr/bin/docker image prune'):
            with self.subTest(command=command):
                self.refused('forbidden_prune', deploy_plan=['docker ps', command])

    def test_disguised_prunes_are_refused(self):
        for command in ('DOCKER  System\tPrune', 'docker system \\\n  prune -f', 'docker --context default system prune',
                        "docker system 'prune'", 'docker system pr\\une', 'docker ps && docker image prune',
                        'docker  image \u00a0prune'):
            with self.subTest(command=command):
                self.refused('forbidden_prune', deploy_plan=[command])

    def test_reboots_are_refused(self):
        for command in ('reboot', 'sudo reboot now', 'systemctl reboot', '/sbin/REBOOT', 'make && reboot',
                        'shutdown -r now', 'init 6'):
            with self.subTest(command=command):
                self.refused('forbidden_reboot', deploy_plan=[command])

    def test_a_single_string(self):
        self.refused('forbidden_prune', deploy_plan='docker ps\ndocker system prune')
        self.judged('forbidden_commands', 'OK', deploy_plan='docker compose build')

    def test_the_number_of_the_command_is_given(self):
        self.assertIn('command 2 ', self.refused('forbidden_reboot', deploy_plan=['true', 'reboot']).message)

    def test_harmless_commands(self):
        for command in ('docker image ls', 'docker system df', 'docker ps; git remote prune origin'):
            with self.subTest(command=command):
                self.judged('forbidden_commands', 'OK', deploy_plan=[command])

    def test_missing_plan_warns(self):
        for value in (None, [], '', ['  ']):
            with self.subTest(value=value):
                self.judged('forbidden_commands', 'WARN', deploy_plan=value)

    def test_plan_of_the_wrong_type(self):
        for value in (5, {}, [1], ['true'] * 513):
            self.refused('invalid_input', deploy_plan=value)


class Input(Case):
    def test_bypass_is_refused(self):
        self.refused('unsafe_pin_bypass', bypass_pin_check=True)

    def test_overrides_that_are_off(self):
        self.assertEqual(evaluate(bypass_pin_check=False, allow_systemd_restart=False)['status'], 'READY')

    def test_overrides_of_the_wrong_type(self):
        for field in ('bypass_pin_check', 'allow_systemd_restart'):
            for value in (1, 0, 'true', 'false', []):
                with self.subTest(field=field, value=value):
                    self.refused('invalid_input', **{field: value})

    def test_unknown_field(self):
        self.refused('unknown_field', free_disk=20)

    def test_unknown_preset(self):
        for name in ('nope', '', 5, []):
            with self.assertRaises(engine.DeployPreflightError) as caught:
                engine.evaluate_deploy_preflight(preset=name)
            self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_not_an_object(self):
        for value in ([], 'x', 1):
            with self.assertRaises(engine.DeployPreflightError):
                engine.evaluate_deploy_preflight(value)

    def test_nothing_is_assumed_without_a_preset(self):
        report = engine.evaluate_deploy_preflight(
            {'pinned_receiver_sha256': 'a' * 64, 'observed_receiver_sha256': 'a' * 64})
        self.assertEqual((report['status'], report['preset']), ('BLOCKED', None))
        self.assertEqual([item['check'] for item in report['findings'] if item['severity'] == 'OK'], ['receiver_sha256'])

    def test_the_input_is_not_changed(self):
        values = engine.preset_values(CLEAN)
        before = copy.deepcopy(values)
        engine.evaluate_deploy_preflight(values)
        self.assertEqual(values, before)


class Report(Case):
    def test_presets(self):
        self.assertEqual(set(engine.PRESETS), {*STATUS, *REFUSED})
        for name, status in STATUS.items():
            with self.subTest(name=name):
                self.assertEqual(engine.evaluate_deploy_preflight(preset=name)['status'], status)
        for name, code in REFUSED.items():
            with self.subTest(name=name), self.assertRaises(engine.DeployPreflightError) as caught:
                engine.evaluate_deploy_preflight(preset=name)
            self.assertEqual(caught.exception.code, code)

    def test_preset_values_are_copies(self):
        engine.preset_values(CLEAN)['preserved_image_tags'].clear()
        self.assertEqual(evaluate()['status'], 'READY')

    def test_deterministic(self):
        for name in STATUS:
            texts = {json.dumps(engine.evaluate_deploy_preflight(preset=name)) for _ in range(3)}
            self.assertEqual(len(texts), 1)

    def test_no_timestamp(self):
        self.assertNotRegex(json.dumps(evaluate()), r'20\d\d-\d\d')

    def test_shape(self):
        report = evaluate()
        self.assertEqual((report['schema_version'], report['engine'], report['preset'], report['applied']),
                         (1, 'deploy_rollback_preflight_engine', CLEAN, False))
        for item in report['findings']:
            self.assertEqual(set(item), {'area', 'check', 'severity', 'message'})
            self.assertIn(item['area'], engine.AREAS)

    def test_summary_counts(self):
        checks = evaluate(free_disk_gb=3, audio_boot_mode='0644')['checks']
        self.assertEqual((checks['warn'], checks['critical']), (1, 1))
        self.assertEqual(checks['total'], checks['ok'] + 2)
        self.assertEqual((checks['areas']['rollback'], checks['areas']['host_pins'], checks['areas']['dsp']),
                         ('WARN', 'CRITICAL', 'OK'))

    def test_safety_bounds(self):
        bounds = evaluate()['safety_bounds']
        self.assertEqual(bounds['play_cap_minutes_max'], 240)
        self.assertEqual(bounds['limiter_dbfs'], [-12.0, -0.1])
        self.assertEqual(bounds['docker_device_modes'], ['0444', '0440', '0400'])

    def test_only_the_standard_library_and_no_commands(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        names = {alias.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for alias in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'subprocess', 'os', 'socket', 'urllib', 'http'})


class Checklist(Case):
    def test_order(self):
        text = evaluate()['rollback_checklist_markdown']
        titles = re.findall(r'^## (\d+)\. (.*)$', text, re.M)
        self.assertEqual([int(number) for number, _ in titles], list(range(1, 9)))
        for (_, title), word in zip(titles, ('Stop', 'backup', 'ROLLBACK.md', 'prior release', 'images', 'pins',
                                             'Restart=no', 'health')):
            self.assertIn(word, title)

    def test_recorded_values(self):
        text = evaluate(backup_dir='/srv/b 1', prior_release_tag='rel-7',
                        preserved_image_tags=['garage-audio-audio:rel-7'])['rollback_checklist_markdown']
        for part in ("'/srv/b 1/ROLLBACK.md'", 'Prior release: rel-7', 'garage-audio-audio:rel-7', '0600', '0444',
                     'a' * 64):
            self.assertIn(part, text)

    def test_missing_values_are_named(self):
        text = evaluate(backup_dir='', prior_release_tag=None, preserved_image_tags=[])['rollback_checklist_markdown']
        self.assertEqual(text.count('NOT RECORDED'), 3)

    def test_no_forbidden_command(self):
        for step in evaluate()['rollback_checklist']:
            engine._check_plan(step['commands'])

    def test_quoting(self):
        value = '/srv/x; echo $(id)'
        command = evaluate(backup_dir=value)['rollback_checklist'][1]['commands'][0]
        self.assertEqual(shlex.split(command)[-1], value)


class CommandLine(Case):
    def test_exit_codes_of_the_presets(self):
        for name in engine.PRESETS:
            with self.subTest(name=name):
                run = cli('--preset', name, '--json')
                data = json.loads(run.stdout)
                self.assertEqual(run.returncode, 2 if name in REFUSED else 0 if name == CLEAN else 1)
                self.assertEqual(data['status'], STATUS.get(name, 'REFUSED'))

    def test_json_refusal_is_on_stdout_and_one_line_on_stderr(self):
        run = cli('--preset', 'unsafe_bypass_pin_check', '--json')
        self.assertEqual(json.loads(run.stdout)['error']['code'], 'unsafe_pin_bypass')
        self.assertRegex(run.stderr, r'\Arefused: [^\n]+\n\Z')

    def test_text_refusal_leaves_stdout_empty(self):
        run = cli('--preset', 'unsafe_docker_prune_in_plan')
        self.assertEqual((run.returncode, run.stdout), (2, ''))

    def test_every_hard_refusal_exits_with_2(self):
        for values in ({'bypass_pin_check': True}, {'allow_systemd_restart': True}, {'play_cap_minutes': 241},
                       {'pinned_receiver_sha256': 'A' * 64}, {'observed_receiver_sha256': 'abc'}, {'free_disk_gb': -1},
                       {'deploy_plan': ['docker system prune']}, {'deploy_plan': ['docker image prune']},
                       {'deploy_plan': ['docker builder prune']}, {'deploy_plan': ['reboot']}):
            with self.subTest(values=values):
                run = cli('--preset', CLEAN, '--input', '-', '--json', stdin=json.dumps(values))
                self.assertEqual(run.returncode, 2)
                self.assertEqual(json.loads(run.stdout)['status'], 'REFUSED')

    def test_unknown_preset(self):
        self.assertEqual(cli('--preset', 'nope').returncode, 2)

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'deploy.json'
            path.write_text(json.dumps(engine.preset_values(CLEAN)), encoding='utf-8')
            run = cli('--input', str(path), '--json')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIsNone(json.loads(run.stdout)['preset'])

    def test_bad_input(self):
        for text in ('', '{', '[]', '{"free_disk_gb": NaN}', '{"free_disk_gb": 1, "free_disk_gb": 20}'):
            with self.subTest(text=text):
                self.assertEqual(cli('--preset', CLEAN, '--input', '-', stdin=text).returncode, 2)
        self.assertEqual(cli('--input', str(ROOT / 'missing.json')).returncode, 2)

    def test_usage_errors(self):
        for args in ((), ('--nope',), ('--preset', CLEAN, '--json', '--checklist')):
            self.assertEqual(cli(*args).returncode, 2)

    def test_list_presets(self):
        run = cli('--list-presets')
        self.assertEqual(run.returncode, 0)
        self.assertEqual([line.split()[0] for line in run.stdout.splitlines()], list(engine.PRESETS))
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), engine.list_presets())

    def test_checklist(self):
        run = cli('--preset', CLEAN, '--checklist')
        self.assertEqual((run.returncode, run.stdout), (0, evaluate()['rollback_checklist_markdown']))
        self.assertEqual(cli('--preset', 'tight_disk_space', '--checklist').returncode, 1)

    def test_json_is_deterministic(self):
        args = ('--preset', 'receiver_sha256_pin_mismatch', '--json')
        self.assertEqual(cli(*args).stdout, cli(*args).stdout)


class Guide(unittest.TestCase):
    def test_examples_are_real(self):
        """Every ```sh block with the engine is followed by its output, where a line of ... stands for left out lines."""
        text = GUIDE.read_text(encoding='utf-8')
        examples = re.findall(r'```sh\n([^`]*' + re.escape(MODULE) + r'[^`]*)```\n\n```text\n(.*?)```', text, re.S)
        self.assertGreaterEqual(len(examples), 5)
        for command, expected in examples:
            with self.subTest(command=command):
                command = command.replace('python3 ', shlex.quote(sys.executable) + ' -B ')
                run = subprocess.run(['sh', '-c', command.rstrip() + '; echo "exit $?"'], cwd=ROOT, text=True,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
                pattern = ''.join('(?:.*\n)*?' if line == '...\n' else re.escape(line)
                                  for line in expected.splitlines(True))
                self.assertRegex(run.stdout, rf'\A{pattern}\Z')

    def test_every_field_and_preset_is_documented(self):
        text = GUIDE.read_text(encoding='utf-8')
        for name in (*engine.FIELDS, *engine.PRESETS, *engine.STATUSES):
            self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
