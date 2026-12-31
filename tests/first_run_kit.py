"""The first-run kit: scenarios, every diagnostic code, limits, starter configurations, command line and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
python3 -B tests/first_run_kit.py.
"""
import copy
import importlib.util
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import agent_policy_engine
from garage_audio.dsp_linter import lint_dsp_config

SCRIPT = ROOT / 'examples/first-run-kit/first_run_check.py'
PAGE = ROOT / 'docs/TROUBLESHOOTING_AND_FIRST_RUN_RUNBOOK.md'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = load('first_run_check', SCRIPT)
doctor = load('first_run_kit_doctor', ROOT / 'examples/diagnostics-kit/doctor.py')

HEALTHY = 'healthy_2_1_usb_dac'
SILENT = 'broken_no_sound_pin_mismatch_and_4hr_cap'
BOOSTED = 'broken_boosted_eq_and_missing_limiter'
BIAMP = 'broken_biamp_missing_tweeter_hpf_and_ported_subsonic'
# Typed in here on their own, the most dangerous first.
EXPECTED = {
    HEALTHY: [],
    SILENT: ['RECEIVER_PIN_MISMATCH', 'DAC_CHANNEL_MISMATCH', 'PLAY_CAP_EXCEEDED'],
    BOOSTED: ['LIMITER_MISSING', 'EQ_BOOST', 'SHELF_Q_TOO_HIGH'],
    BIAMP: ['TWEETER_HPF_TOO_LOW', 'SUBSONIC_HPF_TOO_LOW', 'DELAY_NEGATIVE'],
}
CODES = {'RECEIVER_PIN_MISMATCH', 'PLAY_CAP_EXCEEDED', 'DAC_CARD_INVALID', 'DAC_CHANNEL_MISMATCH',
         'DAC_CHANNEL_OUT_OF_RANGE', 'EQ_BOOST', 'SHELF_Q_TOO_HIGH', 'TWEETER_HPF_MISSING', 'TWEETER_HPF_TOO_LOW',
         'SUBSONIC_HPF_TOO_LOW', 'DELAY_NEGATIVE', 'DELAY_TOO_LONG', 'LIMITER_MISSING', 'LIMITER_OUT_OF_RANGE'}
SCENARIOS = kit.load_scenarios()


def changed(name=HEALTHY, **values):
    """A copy of a scenario; ``a__b=1`` sets setup['a']['b']."""
    setup = copy.deepcopy(SCENARIOS[name])
    for path, value in values.items():
        target, keys = setup, path.split('__')
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = value
    return setup


def biamp(**values):
    """The bi-amp scenario with its three problems corrected."""
    return changed(BIAMP, **{'tweeter_hpf_hz': 2000, 'sub__subsonic_hpf_hz': 24, 'sub__delay_ms': 0, **values})


def band(kind='peaking', gain=-3.0, q=0.7071, name='band'):
    return {'name': name, 'type': kind, 'freq': 100.0, 'gain_db': gain, 'q': q}


def codes(setup):
    return [item['code'] for item in kit.diagnose(setup)['remediation']]


def status(setup, code):
    return {check['code']: check['status'] for check in kit.diagnose(setup)['checks']}[code]


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], capture_output=True, text=True, cwd=cwd, timeout=60)


class Scenarios(unittest.TestCase):
    def test_there_are_exactly_the_four(self):
        self.assertEqual(list(SCENARIOS), list(EXPECTED))

    def test_healthy(self):
        report = kit.diagnose(SCENARIOS[HEALTHY])
        self.assertTrue(report['ready_to_play'])
        self.assertEqual(report['problem_count'], 0)

    def test_no_sound(self):
        self.assertEqual(codes(SCENARIOS[SILENT]), EXPECTED[SILENT])

    def test_boosted(self):
        self.assertEqual(codes(SCENARIOS[BOOSTED]), EXPECTED[BOOSTED])

    def test_biamp(self):
        self.assertEqual(codes(SCENARIOS[BIAMP]), EXPECTED[BIAMP])

    def test_corrected_biamp_is_ready(self):
        self.assertEqual(codes(biamp()), [])

    def test_hashes_are_obviously_fake(self):
        for setup in SCENARIOS.values():
            for value in setup['receiver'].values():
                self.assertEqual(len(set(value)), 1)

    def test_input_is_not_changed(self):
        before = copy.deepcopy(SCENARIOS)
        for setup in SCENARIOS.values():
            kit.diagnose(setup)
            kit.starter(setup)
        self.assertEqual(SCENARIOS, before)


class Codes(unittest.TestCase):
    def fails_only(self, setup, code):
        self.assertEqual(codes(setup), [code])
        found = kit.diagnose(setup)['remediation'][0]
        self.assertEqual(found['steps'], list(kit.CHECKS[code][2]))
        self.assertGreaterEqual(len(found['steps']), 1)
        return ' '.join(found['steps'])

    def test_every_code_is_known(self):
        self.assertEqual(set(kit.CHECKS), CODES)

    def test_every_report_has_every_code_once(self):
        for setup in SCENARIOS.values():
            self.assertEqual(sorted(check['code'] for check in kit.diagnose(setup)['checks']), sorted(CODES))

    def test_receiver_pin(self):
        text = self.fails_only(changed(receiver__actual_sha256='c' * 64), 'RECEIVER_PIN_MISMATCH')
        self.assertIn('/etc/garage-audio/audio-boot.json', text)
        self.assertIn('Never add Restart=always', text)

    def test_receiver_missing(self):
        self.fails_only(changed(receiver__actual_sha256=None), 'RECEIVER_PIN_MISMATCH')

    def test_play_cap(self):
        self.assertIn('press Play', self.fails_only(changed(playback__played_minutes=241), 'PLAY_CAP_EXCEEDED'))

    def test_play_cap_flag_alone(self):
        self.fails_only(changed(playback__cap_reached=True), 'PLAY_CAP_EXCEEDED')

    def test_raised_cap_is_refused(self):
        self.fails_only(changed(playback__cap_minutes=241), 'PLAY_CAP_EXCEEDED')

    def test_lower_cap_counts(self):
        self.fails_only(changed(playback__cap_minutes=60, playback__played_minutes=61), 'PLAY_CAP_EXCEEDED')

    def test_dac_not_found(self):
        self.assertIn('aplay -l', self.fails_only(changed(dac__alsa_card_index=None), 'DAC_CARD_INVALID'))

    def test_dac_card_bounds(self):
        for card, wanted in ((-1, 'fail'), (0, 'pass'), (31, 'pass'), (32, 'fail')):
            self.assertEqual(status(changed(dac__alsa_card_index=card), 'DAC_CARD_INVALID'), wanted, card)

    def test_dac_channel_count(self):
        self.assertIn('docker-device.json',
                      self.fails_only(changed(dac__configured_channels=8), 'DAC_CHANNEL_MISMATCH'))

    def test_dac_shared_channel(self):
        self.fails_only(changed(dac__channel_map__sub=1), 'DAC_CHANNEL_MISMATCH')

    def test_dac_role_missing(self):
        self.fails_only(changed(dac__channel_map={'left': 0, 'right': 1}), 'DAC_CHANNEL_MISMATCH')

    def test_dac_role_too_many(self):
        self.fails_only(changed(sub=None), 'DAC_CHANNEL_MISMATCH')

    def test_dac_channel_out_of_range(self):
        self.assertIn('from 1', self.fails_only(changed(dac__channel_map__sub=4), 'DAC_CHANNEL_OUT_OF_RANGE'))
        self.fails_only(changed(dac__channel_map__sub=-1), 'DAC_CHANNEL_OUT_OF_RANGE')
        self.assertEqual(codes(changed(dac__channel_map__sub=3)), [])

    def test_eq_boost(self):
        for kind in kit.EQ_TYPES:
            self.assertIn('Remove the boost', self.fails_only(changed(eq=[band(kind, 0.1)]), 'EQ_BOOST'))

    def test_shelf_q(self):
        for kind in ('lowshelf', 'highshelf'):
            self.assertIn('0.7071', self.fails_only(changed(eq=[band(kind, q=0.7072)]), 'SHELF_Q_TOO_HIGH'))

    def test_peaking_q_is_free(self):
        self.assertEqual(codes(changed(eq=[band(q=8.0)])), [])

    def test_tweeter_missing(self):
        self.assertIn('800 Hz', self.fails_only(biamp(tweeter_hpf_hz=None), 'TWEETER_HPF_MISSING'))

    def test_tweeter_too_low(self):
        self.assertIn('data sheet', self.fails_only(biamp(tweeter_hpf_hz=799.9), 'TWEETER_HPF_TOO_LOW'))

    def test_tweeter_is_skipped_in_stereo(self):
        self.assertEqual(status(SCENARIOS[HEALTHY], 'TWEETER_HPF_MISSING'), 'skip')

    def test_subsonic_too_low(self):
        self.assertIn('0.75 x Fb', self.fails_only(biamp(sub__subsonic_hpf_hz=23.9), 'SUBSONIC_HPF_TOO_LOW'))

    def test_subsonic_missing(self):
        self.fails_only(biamp(sub__subsonic_hpf_hz=None), 'SUBSONIC_HPF_TOO_LOW')

    def test_subsonic_is_skipped_for_a_sealed_sub(self):
        self.assertEqual(status(SCENARIOS[HEALTHY], 'SUBSONIC_HPF_TOO_LOW'), 'skip')

    def test_delay_negative(self):
        self.assertIn('0 ms', self.fails_only(changed(sub__delay_ms=-0.01), 'DELAY_NEGATIVE'))

    def test_delay_too_long(self):
        self.assertIn('20 ms', self.fails_only(changed(sub__delay_ms=20.01), 'DELAY_TOO_LONG'))

    def test_limiter_missing(self):
        self.assertIn('last step of every output', self.fails_only(changed(limiter=None), 'LIMITER_MISSING'))

    def test_limiter_out_of_range(self):
        for ceiling in (-12.01, -0.09, 0, 3):
            self.assertIn('-12.0 to -0.1',
                          self.fails_only(changed(limiter__ceiling_dbfs=ceiling), 'LIMITER_OUT_OF_RANGE'))

    def test_the_most_dangerous_comes_first(self):
        order = [kit.SEVERITIES.index(item['severity']) for item in
                 kit.diagnose(biamp(limiter=None, sub__delay_ms=-1, eq=[band(gain=1)]))['remediation']]
        self.assertEqual(order, sorted(order))
        self.assertEqual(order, [0, 1, 2])


class Boundaries(unittest.TestCase):
    def test_240_minutes(self):
        self.assertEqual(codes(changed(playback__played_minutes=240)), [])
        self.assertEqual(codes(changed(playback__played_minutes=240.1)), ['PLAY_CAP_EXCEEDED'])

    def test_800_hz(self):
        self.assertEqual(codes(biamp(tweeter_hpf_hz=800)), [])

    def test_shelf_q(self):
        self.assertEqual(codes(changed(eq=[band('lowshelf', q=0.7071)])), [])

    def test_zero_gain(self):
        self.assertEqual(codes(changed(eq=[band(gain=0)])), [])

    def test_limiter(self):
        for ceiling in (-12.0, -0.1):
            self.assertEqual(codes(changed(limiter__ceiling_dbfs=ceiling)), [])

    def test_delay(self):
        for delay in (0, 20):
            self.assertEqual(codes(changed(sub__delay_ms=delay)), [])

    def test_subsonic_floor(self):
        for tuning, floor in ((20, 18), (24, 18), (32, 24), (33.3, 24.975), (40, 30)):
            self.assertEqual(kit.subsonic_floor_hz(tuning), floor)
            self.assertEqual(codes(biamp(sub__port_tune_hz=tuning, sub__subsonic_hpf_hz=floor)), [])
            self.assertEqual(codes(biamp(sub__port_tune_hz=tuning, sub__subsonic_hpf_hz=floor - 0.01)),
                             ['SUBSONIC_HPF_TOO_LOW'])

    def test_subsonic_floor_is_that_of_the_policy_engine(self):
        for tenth in range(100, 801):
            self.assertEqual(kit.subsonic_floor_hz(tenth / 10), agent_policy_engine.subsonic_floor_hz(tenth / 10))


class Validation(unittest.TestCase):
    def refused(self, setup, field):
        with self.assertRaises(kit.InputError) as caught:
            kit.diagnose(setup)
        self.assertIn(field, str(caught.exception))

    def test_not_an_object(self):
        for value in (None, [], 'text', 1):
            self.refused(value, 'setup')

    def test_unknown_and_missing_fields(self):
        self.refused(changed(limitter=None), 'limitter')
        setup = changed()
        del setup['limiter']
        self.refused(setup, 'limiter')

    def test_numbers(self):
        for value in (math.nan, math.inf, -math.inf, True, '1', None, [], 10 ** 400):
            self.refused(changed(sub__delay_ms=value), 'sub.delay_ms')
            self.refused(changed(limiter__ceiling_dbfs=value), 'limiter.ceiling_dbfs')
            self.refused(changed(eq=[band(gain=value)]), 'gain_db')

    def test_hash(self):
        for value in ('a' * 63, 'A' * 64, 'a' * 64 + '\n', 1):
            self.refused(changed(receiver__expected_sha256=value), 'expected_sha256')

    def test_choices(self):
        self.refused(changed(speaker_mode='triamp'), 'speaker_mode')
        self.refused(changed(speaker_mode=[]), 'speaker_mode')
        self.refused(changed(sub__enclosure='horn'), 'enclosure')
        self.refused(changed(eq=[band('notch')]), 'type')

    def test_ported_needs_its_tuning(self):
        self.refused(biamp(sub__port_tune_hz=None), 'port_tune_hz')

    def test_eq_names(self):
        self.refused(changed(eq=[band(name='a: b')]), 'name')
        self.refused(changed(eq=[band(), band()]), 'twice')


class Starter(unittest.TestCase):
    def clean(self, setup):
        config, _, options, routed = kit.build_starter(setup)
        lint = lint_dsp_config(config, **options)
        self.assertEqual((lint['violations'], lint['warnings']), ([], []))
        for step in config['pipeline'][-len(routed):]:
            self.assertEqual(step['names'][-1], 'output_limiter')
        filters = {name: spec['parameters'] for name, spec in config['filters'].items()}
        self.assertLessEqual(-12, filters['output_limiter']['clip_limit'])
        self.assertLessEqual(filters['output_limiter']['clip_limit'], -1.0)
        for spec in filters.values():
            self.assertLessEqual(spec.get('gain', 0), 0)
            if spec.get('type') in ('Highshelf', 'Lowshelf'):
                self.assertLessEqual(spec['q'], 0.7071)
        return filters, options, config

    def test_healthy(self):
        self.clean(SCENARIOS[HEALTHY])

    def test_no_sound(self):
        self.clean(SCENARIOS[SILENT])

    def test_boosted(self):
        filters, _, _ = self.clean(SCENARIOS[BOOSTED])
        self.assertNotIn('eq_bass_fill', filters)
        self.assertEqual(filters['eq_treble_tame']['q'], 0.7071)
        self.assertEqual(filters['output_limiter']['clip_limit'], -1.0)

    def test_biamp(self):
        filters, options, _ = self.clean(SCENARIOS[BIAMP])
        self.assertEqual(options, {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1], 'ported_sub_channels': [4],
                                   'port_tuning_hz': 32.0})
        self.assertGreaterEqual(filters['tweeter_highpass']['freq'], 800)
        self.assertEqual(filters['sub_subsonic']['freq'], 24)
        self.assertEqual(filters['sub_delay']['delay'], 0)

    def test_limits_of_the_input(self):
        for setup in (biamp(tweeter_hpf_hz=800), biamp(tweeter_hpf_hz=None), biamp(sub__port_tune_hz=80),
                      biamp(sub__port_tune_hz=10, sub__subsonic_hpf_hz=None), biamp(sub=None),
                      changed(sub__delay_ms=1000), changed(limiter__ceiling_dbfs=6), changed(eq=[])):
            self.clean(setup)

    def test_delay_is_clamped(self):
        self.assertEqual(self.clean(changed(sub__delay_ms=30))[0]['sub_delay']['delay'], 20)

    def test_a_stricter_limiter_stays(self):
        self.assertEqual(self.clean(changed(limiter__ceiling_dbfs=-6))[0]['output_limiter']['clip_limit'], -6)

    def test_valid_channel_map_is_kept(self):
        setup = biamp(dac__channel_map={'tweeter_left': 6, 'tweeter_right': 7, 'woofer_left': 0, 'woofer_right': 1,
                                        'sub': 3})
        _, options, _ = self.clean(setup)
        self.assertEqual((options['tweeter_channels'], options['ported_sub_channels']), ([6, 7], [3]))

    def test_unusable_channel_map_is_replaced_and_said(self):
        _, changes, _, routed = kit.build_starter(changed(dac__channel_map__sub=9))
        self.assertEqual(routed, [('left', 0), ('right', 1), ('sub', 2)])
        self.assertIn('prove every jack', ' '.join(changes))

    def test_too_few_outputs(self):
        with self.assertRaisesRegex(kit.InputError, 'needs 3 outputs'):
            kit.starter(changed(dac__channels=2))

    def test_the_yaml_is_the_checked_configuration(self):
        for name, setup in SCENARIOS.items():
            made = kit.starter(setup, name)
            self.assertEqual(doctor.parse_config(made['yaml']), made['config'])
            self.assertEqual(made['lint'], {'violation_count': 0, 'warning_count': 0})

    def test_a_finding_of_the_linter_stops_it(self):
        real = kit.lint_dsp_config
        try:
            for found in ({'violations': ['bad'], 'warnings': []}, {'violations': [], 'warnings': ['odd']}):
                kit.lint_dsp_config = lambda config, **options: found
                with self.assertRaisesRegex(kit.InputError, 'dsp_linter refuses'):
                    kit.starter(SCENARIOS[HEALTHY])
        finally:
            kit.lint_dsp_config = real


class CommandLine(unittest.TestCase):
    def file(self, text):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'setup.json'
        path.write_text(text, encoding='utf-8')
        return str(path)

    def refused(self, *args, says):
        done = run(*args)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn(says, done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_list(self):
        done = run('--list')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(done.stdout.splitlines()[::2], list(EXPECTED))

    def test_text_and_exit_status(self):
        for name, wanted in EXPECTED.items():
            done = run('--scenario', name)
            self.assertEqual(done.returncode, 1 if wanted else 0)
            self.assertEqual(done.stdout.splitlines()[-1],
                             f'NOT READY: {len(wanted)} problems' if wanted else 'READY TO PLAY')
            for code in wanted:
                self.assertIn(code, done.stdout)

    def test_json(self):
        for name, wanted in EXPECTED.items():
            done = run('--scenario', name, '--json')
            report = json.loads(done.stdout)
            self.assertEqual([item['code'] for item in report['remediation']], wanted)
            self.assertEqual((report['scenario'], report['ready_to_play']), (name, not wanted))
            self.assertNotIn('starter', report)

    def test_emit_yaml(self):
        for name, wanted in EXPECTED.items():
            done = run('--scenario', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stderr), (1 if wanted else 0, ''))
            self.assertIn('# dsp_linter: 0 violations, 0 warnings\n', done.stdout)
            self.assertEqual(doctor.parse_config(done.stdout), kit.build_starter(SCENARIOS[name])[0])

    def test_emit_yaml_in_json(self):
        report = json.loads(run('--scenario', BIAMP, '--emit-yaml', '--json').stdout)
        self.assertEqual(report['starter']['lint'], {'violation_count': 0, 'warning_count': 0})
        self.assertIn('\npipeline:\n', report['starter']['yaml'])

    def test_output_is_deterministic(self):
        args = ('--scenario', BIAMP, '--emit-yaml', '--json')
        self.assertEqual(run(*args).stdout, run(*args).stdout)

    def test_works_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(run('--scenario', HEALTHY, '--emit-yaml', cwd=directory).returncode, 0)

    def test_input(self):
        self.assertEqual(run('--input', self.file(json.dumps(SCENARIOS[HEALTHY]))).returncode, 0)
        done = run('--input', self.file(json.dumps(changed(limiter=None))), '--json')
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout)['remediation'][0]['code'], 'LIMITER_MISSING')

    def test_unknown_scenario(self):
        self.refused('--scenario', 'nope', says='unknown scenario')

    def test_malformed_json(self):
        self.refused('--input', self.file('{"receiver": '), says='not valid JSON')

    def test_deeply_nested_json(self):
        self.refused('--input', self.file('[' * 200_000), says='error:')

    def test_non_finite_numbers(self):
        text = json.dumps(SCENARIOS[HEALTHY])
        for number in ('NaN', 'Infinity', '-Infinity', '1e999'):
            self.refused('--input', self.file(text.replace('"delay_ms": 3.0', f'"delay_ms": {number}')), says='finite')

    def test_wrong_shape(self):
        self.refused('--input', self.file('[]'), says='must be an object')
        self.refused('--input', self.file(json.dumps({'scenarios': SCENARIOS})), says='one setup')

    def test_missing_file(self):
        self.refused('--input', str(ROOT / 'no-such-file.json'), says='cannot read')

    def test_wrong_arguments(self):
        self.refused(says='required')
        self.refused('--list', '--json', says='--list')
        self.refused('--list', '--scenario', HEALTHY, says='not allowed')


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = PAGE.read_text(encoding='utf-8')

    def test_no_link_to_discussions(self):
        for path in (PAGE, SCRIPT, kit.SCENARIO_FILE):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8').lower())

    def test_ways_to_contribute(self):
        for target in ('../CONTRIBUTING.md', 'https://github.com/blankenshipz/garage-audio/issues',
                       'https://github.com/blankenshipz/garage-audio/pulls'):
            self.assertIn(f']({target})', self.text)

    def test_tool_counts(self):
        for row in ('| 197 tools, 136 read-only |', '| 116 tools |', '| 3 tools |'):
            self.assertIn(row, self.text)
        self.assertIn('(197 tools, 136 of them read-only)', (ROOT / 'README.md').read_text(encoding='utf-8'))

    def test_every_code_is_explained(self):
        for code in CODES:
            self.assertIn(f'`{code}`', self.text)

    def test_seven_symptoms(self):
        self.assertEqual(re.findall(r'^## (\d)\. ', self.text, re.M), list('1234567'))

    def test_facts(self):
        for fact in ('playback_cap_reached', '240 minutes', 'Restart=no', '-12 dBFS', '-20 dBFS', '**0600**', '**0444**',
                     'ROLLBACK.md', 'max(18.0, 0.75 x Fb)', '90 degrees'):
            self.assertIn(fact, self.text)

    def test_outputs_are_those_of_the_commands(self):
        shown = re.findall(r'^```sh\n(python3 [^\n]+)\n```\n\n```text\n(.*?)\n```$', self.text, re.M | re.S)
        self.assertEqual(len(shown), 5)
        for command, output in shown:
            command, _, head = command.partition(' | head -n ')
            done = subprocess.run([sys.executable, '-B', *shlex.split(command)[1:]], capture_output=True, text=True,
                                  cwd=ROOT, timeout=60)
            lines = done.stdout.splitlines()
            self.assertEqual(output.splitlines(), lines[:int(head)] if head else lines, command)


if __name__ == '__main__':
    unittest.main()
