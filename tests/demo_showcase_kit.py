"""The showcase kit: examples/demo-showcase-kit and docs/INTERACTIVE_DEMO_AND_USE_CASES.md. Synthetic, stdlib only."""
import ast
import contextlib
import copy
import functools
import importlib.util
import io
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import agent_policy_engine as policy  # noqa: E402
from garage_audio import dsp_linter as linter  # noqa: E402
from garage_audio import equal_loudness_contour_engine as loudness  # noqa: E402

KIT = ROOT / 'examples/demo-showcase-kit'
SCRIPT, SAMPLES = KIT / 'garage_tour.py', KIT / 'sample_garages.json'
DOC = ROOT / 'docs/INTERACTIVE_DEMO_AND_USE_CASES.md'
COMMAND = 'python3 examples/demo-showcase-kit/garage_tour.py'

MECHANIC, WOODWORKER, BBQ = 'weekend_mechanic_2car_concrete', 'woodworker_1car_shop', 'backyard_bbq_open_door'
NIGHT, BIAMP = 'late_night_quiet_wrenching', 'audiophile_biamp_garage_studio'
UNSAFE = 'unsafe_party_boost_and_400hz_tweeter'
SAFE = (MECHANIC, WOODWORKER, BBQ, NIGHT, BIAMP)
READY, BLOCKED = 'DEMO_SAFE_AND_READY', 'DEMO_BLOCKED_BY_SAFETY_GUARDRAILS'
UNSAFE_CODES = ['POSITIVE_GAIN', 'TWEETER_HIGHPASS_UNSAFE', 'LINT_CUT_ONLY', 'LINT_TWEETER_HIGHPASS']

_spec = importlib.util.spec_from_file_location('demo_showcase_garage_tour', SCRIPT)
tour = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tour)


@functools.cache
def cli(*args):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def persona(name):
    return copy.deepcopy(tour.load_personas()[name])


def report(item):
    return tour.evaluate_persona(item)[0]


# ---- a reader for the YAML subset that the tour writes, independent of its writer ----------------
def _value(text):
    if text.startswith('['):
        assert text.endswith(']'), text
        return [_value(part.strip()) for part in text[1:-1].split(',')] if text != '[]' else []
    if text in ('true', 'false', 'null'):
        return {'true': True, 'false': False, 'null': None}[text]
    if text.startswith('"'):
        return json.loads(text)
    if re.fullmatch(r'-?\d+', text):
        return int(text)
    if re.fullmatch(r'-?\d+\.\d+', text):
        return float(text)
    assert re.fullmatch(r'[A-Za-z_]\w*', text), f'no plain scalar: {text}'
    return text


def read_yaml(text):
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()]

    def block(at, indent):
        if lines[at][1].startswith('- '):
            found = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                item, at = block(at, indent + 2)
                found.append(item)
            return found, at
        found = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            key, rest = re.fullmatch(r'("[^"]*"|\w+):(?: (.*))?', lines[at][1]).groups()
            key = _value(key)
            assert key not in found, f'{key} is there twice'
            at += 1
            if rest is None:
                found[key], at = block(at, lines[at][0])
            else:
                found[key] = _value(rest)
        return found, at
    found, end = block(0, 0)
    assert end == len(lines), f'line {end + 1} was not read'
    return found


class PersonaFileTests(unittest.TestCase):
    def test_names_and_order(self):
        self.assertEqual(tuple(tour.load_personas()), (*SAFE, UNSAFE))

    def test_every_persona_states_what_the_kit_promises(self):
        for name, item in tour.load_personas().items():
            with self.subTest(name):
                self.assertLessEqual({'name', 'title', 'problem', 'playback_duration_min', 'delays_ms', 'shelf_q', 'policy',
                                      'dsp', 'expected'}, set(item))

    def test_stated_values_are_those_of_the_actions_and_filters(self):
        for name, item in tour.load_personas().items():
            with self.subTest(name):
                actions = item['policy']['actions']
                self.assertEqual([action['duration_min'] for action in actions if action['type'] == 'start_playback'],
                                 [item['playback_duration_min']])
                config, _ = tour.build_config(item)
                shelves = [entry['parameters']['q'] for entry in config['filters'].values()
                           if entry['parameters'].get('type') in ('Highshelf', 'Lowshelf')]
                self.assertEqual(max(shelves, default=None), item['shelf_q'])
                delays = [entry['parameters']['delay'] for entry in config['filters'].values() if entry['type'] == 'Delay']
                self.assertEqual(max(delays, default=0), max(item['delays_ms'].values()))
                self.assertEqual([action['delay_ms'] for action in actions if action['type'] == 'set_sub_delay'], delays)

    def test_policy_bands_are_filters_of_the_configuration(self):
        for name in (MECHANIC, BBQ, BIAMP, UNSAFE):
            with self.subTest(name):
                item = persona(name)
                made = tour._policy_bands(item['dsp']['filters'])
                asked = [band for action in item['policy']['actions'] if action['type'] == 'set_eq_bands'
                         for band in action['bands']]
                self.assertTrue(asked)
                for band in asked:
                    self.assertIn(band, made)

    def test_no_host_values_in_the_kit(self):
        pattern = runpy.run_path(str(ROOT / 'scripts/check-no-host-values.py'))['PATTERN']
        address = re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])')
        for path in (SCRIPT, SAMPLES, DOC, Path(__file__)):
            with self.subTest(path.name):
                text = path.read_text(encoding='utf-8')
                self.assertIsNone(pattern.search(text))
                self.assertIsNone(address.search(text))
                self.assertNotIn('/' + 'home/', text)


class SafePersonaTests(unittest.TestCase):
    def check(self, name):
        found, config = tour.evaluate_persona(persona(name))
        self.assertEqual((found['status'], found['violation_codes']), (READY, []))
        self.assertTrue(found['ready'] and found['as_expected'])
        self.assertEqual(found['policy']['verdict'], policy.ALLOW_DIRECT)
        self.assertNotIn('fail', [item['status'] for item in found['checks']])
        lint = linter.lint_dsp_config(config, **persona(name)['dsp']['lint'])
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        return found, config

    def filters(self, name):
        return self.check(name)[1]['filters']

    def test_mechanic_is_ready(self):
        self.check(MECHANIC)

    def test_woodworker_is_ready(self):
        self.check(WOODWORKER)

    def test_bbq_is_ready(self):
        self.check(BBQ)

    def test_night_is_ready(self):
        self.check(NIGHT)

    def test_biamp_is_ready(self):
        self.check(BIAMP)

    def test_mechanic_cuts_62_hz_and_the_glare(self):
        filters = self.filters(MECHANIC)
        mode, glare = filters['room_mode_62hz']['parameters'], filters['drywall_glare']['parameters']
        self.assertEqual((mode['type'], mode['freq']), ('Peaking', 62.0))
        self.assertLess(mode['gain'], 0)
        self.assertEqual(glare['type'], 'Highshelf')
        self.assertLess(glare['gain'], 0)
        self.assertLessEqual(glare['q'], 0.7071)

    def test_mechanic_response_at_the_room_mode(self):
        response = self.check(MECHANIC)[0]['response']
        level = dict(zip(response['frequencies_hz'], response['outputs'][0]['magnitude_db']))
        self.assertAlmostEqual(level[62], -7.5, delta=0.02)
        self.assertGreater(level[30], -0.5)

    def test_woodworker_subsonic_highpass(self):
        self.assertGreaterEqual(self.filters(WOODWORKER)['sub_subsonic']['parameters']['freq'], max(18.0, 0.75 * 32))
        self.assertEqual(persona(WOODWORKER)['dsp']['lint']['port_tuning_hz'], 32.0)

    def test_woodworker_uses_the_whole_play_cap(self):
        self.assertEqual(persona(WOODWORKER)['playback_duration_min'], 240)

    def test_bbq_has_headroom_and_a_limiter_in_range(self):
        found, config = self.check(BBQ)
        self.assertTrue(-12 <= config['filters']['output_limiter']['parameters']['clip_limit'] <= -0.1)
        self.assertLess(max(found['response']['outputs'][0]['magnitude_db']), -3)

    def test_night_uses_the_filters_of_the_real_engine(self):
        made = loudness.low_volume_compensation_2003(preset='late_night_wrenching_58db_from_80db')
        self.assertEqual(self.filters(NIGHT), made['camilladsp_config']['filters'])

    def test_night_reports_the_numbers_of_the_real_engine(self):
        made = loudness.low_volume_compensation_2003(preset='late_night_wrenching_58db_from_80db')
        found = self.check(NIGHT)[0]['loudness']
        self.assertEqual(found['perceived_bass_restoration_db'], round(made['perceived_bass_restoration_db'], 2))
        self.assertEqual(found['net_spl_reduction_db'], round(made['net_spl_reduction_db'], 2))
        self.assertEqual(found['flags'], made['flags'])
        self.assertEqual((found['listening_spl_db'], found['reference_spl_db']), (58.0, 80.0))

    def test_night_has_no_boost(self):
        gains = [item['parameters']['gain'] for item in self.filters(NIGHT).values() if item['type'] == 'Biquad']
        self.assertTrue(gains)
        self.assertLessEqual(max(gains), 0)

    def test_night_policy_judges_the_filters_of_the_engine(self):
        self.assertEqual(self.check(NIGHT)[0]['policy']['actions'], len(persona(NIGHT)['policy']['actions']) + 1)

    def test_biamp_tweeter_highpass_and_sub_delay(self):
        filters = self.filters(BIAMP)
        self.assertGreaterEqual(filters['tweeter_highpass']['parameters']['freq'], 800)
        self.assertTrue(0 <= filters['sub_delay']['parameters']['delay'] <= 20)

    def test_only_the_night_persona_has_a_loudness_report(self):
        for name in (*SAFE, UNSAFE):
            with self.subTest(name):
                self.assertEqual(report(persona(name))['loudness'] is not None, name == NIGHT)


class UnsafePersonaTests(unittest.TestCase):
    def setUp(self):
        self.report = report(persona(UNSAFE))

    def test_blocked_with_the_exact_codes(self):
        self.assertEqual((self.report['status'], self.report['violation_codes']), (BLOCKED, UNSAFE_CODES))
        self.assertFalse(self.report['ready'])
        self.assertTrue(self.report['as_expected'])

    def test_policy_engine_blocks_both_requests(self):
        self.assertEqual(self.report['policy']['verdict'], policy.BLOCK_HARD_SAFETY)
        self.assertEqual([(item['code'], item['requested']) for item in self.report['policy']['violations']],
                         [('POSITIVE_GAIN', 6.0), ('TWEETER_HIGHPASS_UNSAFE', 400.0)])

    def test_linter_blocks_on_its_own(self):
        item = persona(UNSAFE)
        found = linter.lint_dsp_config(tour.build_config(item)[0], **item['dsp']['lint'])
        self.assertEqual([check['name'] for check in found['checks'] if check['status'] == 'fail'],
                         ['cut_only', 'tweeter_highpass'])

    def test_limit_checks_block_on_their_own(self):
        self.assertEqual([item['code'] for item in self.report['checks'] if item['code']], UNSAFE_CODES[:2])

    def test_each_half_alone_is_blocked(self):
        boost, tweeter = persona(UNSAFE), persona(UNSAFE)
        boost['dsp']['filters']['tweeter_highpass']['parameters']['freq'] = 2000.0
        boost['policy']['actions'][1]['tweeter_highpass_hz'] = 2000.0
        self.assertEqual(report(boost)['violation_codes'], ['POSITIVE_GAIN', 'LINT_CUT_ONLY'])
        tweeter['dsp']['filters']['party_boost']['parameters']['gain'] = -6.0
        tweeter['policy']['actions'][0]['bands'][0]['gain_db'] = -6.0
        self.assertEqual(report(tweeter)['violation_codes'], ['TWEETER_HIGHPASS_UNSAFE', 'LINT_TWEETER_HIGHPASS'])


class GuardrailTests(unittest.TestCase):
    """Safe personas with one thing broken."""

    def codes(self, item):
        found = report(item)
        self.assertEqual(found['status'], BLOCKED)
        self.assertFalse(found['as_expected'])
        return found['violation_codes']

    def test_shelf_q_in_the_configuration(self):
        item = persona(MECHANIC)
        item['dsp']['filters']['drywall_glare']['parameters']['q'] = 0.72
        self.assertIn('SHELF_Q_TOO_HIGH', self.codes(item))

    def test_shelf_q_in_an_action(self):
        item = persona(MECHANIC)
        item['policy']['actions'][0]['bands'][1].update(kind='high_shelf', q=1.0)
        self.assertEqual(self.codes(item), ['SHELF_Q_TOO_HIGH'])

    def test_butterworth_shelf_is_allowed(self):
        item = persona(MECHANIC)
        item['dsp']['filters']['drywall_glare']['parameters']['q'] = 0.5 ** 0.5
        self.assertEqual(report(item)['status'], READY)

    def test_positive_gain_only_in_the_configuration(self):
        item = persona(MECHANIC)
        item['dsp']['filters']['room_mode_62hz']['parameters']['gain'] = 3.0
        found = report(item)
        self.assertEqual(found['policy']['verdict'], policy.ALLOW_DIRECT)
        self.assertEqual(found['violation_codes'], ['LINT_CUT_ONLY', 'POSITIVE_GAIN'])

    def test_boost_hidden_behind_headroom(self):
        item = persona(BBQ)
        item['dsp']['filters']['party_presence']['parameters']['gain'] = 2.0
        self.assertEqual(self.codes(item), ['LINT_CUT_ONLY_WARNING', 'POSITIVE_GAIN'])

    def test_linear_mixer_gain(self):
        item = persona(WOODWORKER)
        item['dsp']['mixers']['stereo_to_2_1']['mapping'][0]['sources'][0].update(gain=1.5, scale='linear')
        self.assertIn('POSITIVE_GAIN', self.codes(item))

    def test_delay_too_long(self):
        item = persona(BIAMP)
        item['dsp']['filters']['sub_delay']['parameters']['delay'] = 20.5
        self.assertEqual(self.codes(item), ['DELAY_RANGE'])

    def test_delay_limits_are_inclusive(self):
        for delay in (0, 20):
            with self.subTest(delay):
                item = persona(BIAMP)
                item['dsp']['filters']['sub_delay']['parameters']['delay'] = delay
                self.assertEqual(report(item)['status'], READY)

    def test_negative_delay(self):
        item = persona(BIAMP)
        item['delays_ms']['sub'] = -1
        self.assertEqual(self.codes(item), ['DELAY_RANGE'])

    def test_play_cap(self):
        for minutes in (0, 240.5):
            with self.subTest(minutes):
                item = persona(WOODWORKER)
                item['playback_duration_min'] = minutes
                self.assertEqual(self.codes(item), ['PLAY_CAP'])

    def test_clamped_playback_is_allowed_only_if_asked_for(self):
        item = persona(WOODWORKER)
        item['policy']['actions'][-1]['duration_min'] = 600
        self.assertEqual(self.codes(item), ['PLAY_CAP'])
        item['policy']['clamp_safe'] = True
        found = report(item)
        self.assertEqual((found['status'], found['policy']['verdict']), (READY, policy.CLAMP_AND_ALLOW))

    def test_limiter_ceiling(self):
        for ceiling in (0.0, -12.5):
            with self.subTest(ceiling):
                item = persona(BBQ)
                item['dsp']['filters']['output_limiter']['parameters']['clip_limit'] = ceiling
                self.assertEqual(self.codes(item), ['LIMITER_RANGE'])

    def test_missing_limiter_on_one_output(self):
        item = persona(WOODWORKER)
        item['dsp']['pipeline'][2]['names'].remove('sub_limiter')
        self.assertEqual(self.codes(item), ['LINT_LIMITER', 'LIMITER_RANGE'])

    def test_tweeter_highpass_below_the_floor(self):
        item = persona(BIAMP)
        item['dsp']['filters']['tweeter_highpass']['parameters']['freq'] = 799.0
        self.assertIn('TWEETER_HIGHPASS_UNSAFE', self.codes(item))

    def test_biamp_policy_without_named_tweeters(self):
        item = persona(BIAMP)
        item['dsp']['lint'] = {'speaker_mode': 'stereo'}
        self.assertEqual(self.codes(item), ['TWEETER_HIGHPASS_UNSAFE'])

    def test_subsonic_floor_is_stricter_than_the_linter(self):
        item = persona(WOODWORKER)
        item['dsp']['filters']['sub_subsonic']['parameters']['freq'] = 23.0
        self.assertEqual(self.codes(item), ['SUBSONIC_HIGHPASS_UNSAFE'])

    def test_missing_subsonic_highpass(self):
        item = persona(WOODWORKER)
        item['dsp']['pipeline'][2]['names'].remove('sub_subsonic')
        self.assertEqual(self.codes(item), ['LINT_SUBSONIC_HIGHPASS', 'SUBSONIC_HIGHPASS_UNSAFE'])

    def test_low_port_still_needs_18_hz(self):
        item = persona(WOODWORKER)
        item['policy']['actions'][0]['port_tune_hz'] = item['dsp']['lint']['port_tuning_hz'] = 20.0
        item['dsp']['filters']['sub_subsonic']['parameters']['freq'] = 17.0
        self.assertEqual(self.codes(item), ['SUBSONIC_HIGHPASS_UNSAFE'])

    def test_unusable_configuration_fails_closed(self):
        item = persona(MECHANIC)
        item['dsp']['pipeline'][0]['names'].append('no_such_filter')
        self.assertIn('LINT_STRUCTURE', self.codes(item))


class YamlTests(unittest.TestCase):
    def check(self, name):
        done = cli('--persona', name, '--emit-yaml')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        config, found = tour.build_config(persona(name))[0], read_yaml(done.stdout)
        self.assertEqual(found, config)
        self.assertEqual(list(found['filters']), list(config['filters']))
        lint = linter.lint_dsp_config(found, **persona(name)['dsp']['lint'])
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_mechanic(self):
        self.check(MECHANIC)

    def test_woodworker(self):
        self.check(WOODWORKER)

    def test_bbq(self):
        self.check(BBQ)

    def test_night(self):
        self.check(NIGHT)

    def test_biamp(self):
        self.check(BIAMP)

    def test_unsafe_prints_nothing_on_stdout(self):
        done = cli('--persona', UNSAFE, '--emit-yaml')
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertIn(BLOCKED, done.stderr)

    def test_devices_are_placeholders(self):
        devices = read_yaml(cli('--persona', MECHANIC, '--emit-yaml').stdout)['devices']
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(devices['volume_limit'], 0.0)

    def test_awkward_scalars(self):
        value = {'a': 'yes', 'no': 'x: y', 'c': 1e-7, 'd': None, 'e': [], 'f': '12', 'g': True, 'h': 1e20, 'i': 'a#b'}
        text = tour.to_yaml(value)
        self.assertIn('a: "yes"\n"no": "x: y"\nc: 0.0000001\n', text)
        self.assertEqual(read_yaml(text), value)


class CommandLineTests(unittest.TestCase):
    def test_list(self):
        done = cli('--list')
        self.assertEqual(done.returncode, 0)
        lines = done.stdout.splitlines()
        self.assertEqual([line.split()[0] for line in lines], [*SAFE, UNSAFE])
        for line, item in zip(lines, tour.load_personas().values()):
            self.assertTrue(line.endswith('  ' + item['title']))

    def test_list_json(self):
        self.assertEqual([item['name'] for item in json.loads(cli('--list', '--json').stdout)], [*SAFE, UNSAFE])

    def test_safe_personas_exit_0(self):
        for name in SAFE:
            with self.subTest(name):
                done = cli('--persona', name)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertIn(f'Status: {READY}\n', done.stdout)

    def test_unsafe_persona_exits_1(self):
        done = cli('--persona', UNSAFE)
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"Status: {BLOCKED}\nCodes:  {', '.join(UNSAFE_CODES)}\n", done.stdout)

    def test_persona_json(self):
        for name in (*SAFE, UNSAFE):
            with self.subTest(name):
                done = cli('--persona', name, '--json')
                self.assertEqual(done.returncode, int(name == UNSAFE))
                self.assertEqual(json.loads(done.stdout), report(persona(name)))

    def test_all(self):
        done = cli('--all')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('5 ready, 1 blocked, 0 unexpected\nRESULT: PASS\n', done.stdout)

    def test_all_json(self):
        done = cli('--all', '--json')
        found = json.loads(done.stdout)
        self.assertEqual((done.returncode, found['ok'], found['ready'], found['blocked'], found['unexpected']),
                         (0, True, 5, 1, []))
        self.assertEqual([item['name'] for item in found['personas']], [*SAFE, UNSAFE])

    def test_reports_say_that_nothing_was_applied(self):
        for item in json.loads(cli('--all', '--json').stdout)['personas']:
            self.assertIs(item['applied'], False)
            self.assertIs(item['live_sound_changed'], False)

    def test_wrong_arguments_exit_2(self):
        for args in ((), ('--json',), ('--nonsense',), ('--persona',), ('--persona', 'nobody'), ('--persona', ''),
                     ('--emit-yaml',), ('--all', '--emit-yaml'), ('--all', '--list'),
                     ('--persona', MECHANIC, '--json', '--emit-yaml')):
            with self.subTest(args):
                done = cli(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('error', done.stderr)

    def test_help(self):
        done = cli('--help')
        self.assertEqual(done.returncode, 0)
        for option in ('--list', '--persona', '--all', '--input', '--json', '--emit-yaml'):
            self.assertIn(option, done.stdout)

    def test_same_output_every_time(self):
        for args in (('--all',), ('--all', '--json'), ('--persona', NIGHT, '--emit-yaml')):
            with self.subTest(args):
                self.assertEqual(cli.__wrapped__(*args).stdout, cli.__wrapped__(*args).stdout)

    def test_runs_from_another_directory_and_writes_nothing(self):
        before = sorted(KIT.rglob('*'))
        with tempfile.TemporaryDirectory() as directory:
            done = subprocess.run([sys.executable, str(SCRIPT), '--all'], cwd=directory, capture_output=True, text=True,
                                  timeout=60)
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual((done.returncode, done.stdout), (0, cli('--all').stdout))
        self.assertEqual(sorted(KIT.rglob('*')), before)


class InputTests(unittest.TestCase):
    def run_file(self, text, *args):
        """(exit status, stdout, stderr) of the tour with this text as its persona file."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'garages.json')
            path.write_text(text, encoding='utf-8')
            done = cli.__wrapped__('--input', str(path), *args)
        return done.returncode, done.stdout, done.stderr

    @staticmethod
    def file(*personas):
        return json.dumps({'schema': tour.SCHEMA, 'schema_version': 1, 'personas': personas})

    def test_the_samples_as_input(self):
        done = cli('--input', str(SAMPLES))
        self.assertEqual((done.returncode, done.stdout), (0, cli('--all').stdout))

    def test_own_persona(self):
        item = persona(MECHANIC)
        item['name'] = 'my_garage'
        status, out, _ = self.run_file(self.file(item), '--persona', 'my_garage')
        self.assertEqual(status, 0)
        self.assertIn('Persona: my_garage\n', out)

    def test_list_of_another_file(self):
        self.assertEqual(self.run_file(self.file(persona(BBQ)), '--list')[1].split()[0], BBQ)

    def test_unexpected_result_exits_1(self):
        item = persona(UNSAFE)
        item['expected'] = {'status': READY, 'violation_codes': []}
        status, out, _ = self.run_file(self.file(item), '--all')
        self.assertEqual(status, 1)
        self.assertIn('UNEXPECTED', out)
        self.assertIn('RESULT: FAIL', out)

    def test_other_codes_than_expected_exit_1(self):
        item = persona(UNSAFE)
        item['expected']['violation_codes'] = ['POSITIVE_GAIN']
        self.assertEqual(self.run_file(self.file(item))[0], 1)

    def test_missing_file(self):
        done = cli('--input', str(KIT / 'no_such_file.json'))
        self.assertEqual((done.returncode, done.stdout), (2, ''))

    def test_malformed_files(self):
        for text in ('', '[]', '{}', '{"a": NaN}', self.file(), self.file(1), self.file({'name': 'x'}),
                     self.file(persona(BBQ), persona(BBQ))):
            with self.subTest(text[:40]):
                status, out, err = self.run_file(text)
                self.assertEqual((status, out), (2, ''))
                self.assertNotIn('Traceback', err)

    def test_malformed_personas(self):
        def change(name, *path, value):
            item = target = persona(name)
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            return item
        for item in (change(MECHANIC, 'playback_duration_min', value='long'), change(MECHANIC, 'delays_ms', value=[1]),
                     change(MECHANIC, 'dsp', 'filters', value=[]), change(MECHANIC, 'dsp', 'lint', value={'max_gain_db': 12}),
                     change(MECHANIC, 'dsp', 'lint', 'speaker_mode', value='mono'),
                     change(MECHANIC, 'policy', 'actions', value=[{'type': 'explode'}]),
                     change(MECHANIC, 'probe_hz', value=['x']), change(MECHANIC, 'expected', 'status', value='FINE'),
                     change(NIGHT, 'dsp', 'low_volume_2003_preset', value='nope')):
            with self.subTest(item=json.dumps(item)[-200:]), self.assertRaises(tour.DemoError):
                tour.evaluate_persona(self.load(item))

    def load(self, item):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'garages.json')
            path.write_text(self.file(item), encoding='utf-8')
            return tour.load_personas(path)[item['name']]


class SourceTests(unittest.TestCase):
    def test_only_the_standard_library_and_this_repository(self):
        for path in (SCRIPT, Path(__file__)):
            names = set()
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Import):
                    names |= {alias.name.split('.')[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom):
                    self.assertEqual(node.level, 0)
                    names.add(node.module.split('.')[0])
            with self.subTest(path.name):
                self.assertEqual({name for name in names if name not in sys.stdlib_module_names}, {'garage_audio'})

    def test_the_tour_calls_the_real_engines(self):
        text = SCRIPT.read_text(encoding='utf-8')
        for call in ('policy.simulate_action_batch(', 'linter.lint_dsp_config(', 'loudness.low_volume_compensation_2003('):
            self.assertIn(call, text)
        self.assertIs(tour.policy, policy)
        self.assertIs(tour.linter, linter)
        self.assertIs(tour.loudness, loudness)

    def test_the_tour_cannot_play_or_write(self):
        text = SCRIPT.read_text(encoding='utf-8')
        for word in ('subprocess', 'socket', 'write_text', 'write_bytes', 'open(', 'environ'):
            self.assertNotIn(word, text)
        self.assertIn('sys.dont_write_bytecode = True', text)

    def test_main_returns_the_exit_status(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tour.main(['--all']), 0)
        self.assertEqual(out.getvalue(), cli('--all').stdout)


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        self.tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == 'TESTS' for target in node.targets))

    def test_registered_once(self):
        self.assertIn('demo_showcase_kit.py', self.tests)
        self.assertEqual(self.tests.count('demo_showcase_kit.py'), 1)

    def test_advisor_triple_stays_together(self):
        at = self.tests.index('group_delay_advisor.py')
        self.assertEqual(self.tests[at:at + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))


class DocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')
        cls.flat = ' '.join(cls.text.split())

    def test_quick_start(self):
        self.assertIn(f'git clone https://github.com/blankenshipz/garage-audio && cd garage-audio && {COMMAND} --all\n',
                      self.text)

    def test_no_link_to_discussions(self):
        self.assertNotIn('/discussions', self.text.lower())

    def test_mcp_counts(self):
        self.assertIn('116 Garage Audio tools, 197 Ops tools including 136 read-only, and 3 Remote tools', self.flat)

    def test_calls_to_action(self):
        for link in ('](../CONTRIBUTING.md)', '](https://github.com/blankenshipz/garage-audio/issues)',
                     '](https://github.com/blankenshipz/garage-audio/pulls)'):
            self.assertIn(link, self.text)

    def test_relative_links_resolve(self):
        targets = [target for target in re.findall(r'\]\(([^)\s]+)\)', self.text) if not target.startswith('https://')]
        self.assertGreater(len(targets), 5)
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', self.text, re.M)}
        for target in targets:
            with self.subTest(target):
                name, _, anchor = target.partition('#')
                if name:
                    self.assertTrue((DOC.parent / name).resolve().is_file())
                else:
                    self.assertIn(anchor, anchors)

    def test_quoted_output_is_the_real_output(self):
        blocks = re.findall(r'^```console\n\$ ([^\n]+)\n(.*?)^```$', self.text, re.M | re.S)
        self.assertEqual([command for command, _ in blocks],
                         [f'{COMMAND} {args}' for args in ('--all', f'--persona {NIGHT}', f'--persona {UNSAFE}')])
        for command, output in blocks:
            with self.subTest(command):
                self.assertEqual(output, cli(*command.removeprefix(COMMAND).split()).stdout)

    def test_every_persona_has_a_command_and_all_parts(self):
        sections = re.findall(r'^### \d\. .+?(?=^##)', self.text, re.M | re.S)
        self.assertEqual(len(sections), 5)
        for name, section in zip(SAFE, sections):
            with self.subTest(name):
                self.assertIn(f'{COMMAND} --persona {name}\n', section)
                for part in ('**Problem.**', '**Live command**', '**What Garage Audio computes.**',
                             '**Safety guardrails enforced.**', '**Expected result.**'):
                    self.assertIn(part, section)
                self.assertIn(READY, section)

    def test_numbers_in_the_prose_are_computed(self):
        for name, numbers in {MECHANIC: ((0, 62, -7.5), (0, 30, -0.2), (0, 12000, -2.9)), WOODWORKER: ((2, 16, -16.12),),
                              BBQ: ((0, 50, -4.0),), BIAMP: ((0, 2000, -6.02), (2, 2000, -6.02), (2, 500, -48.38))}.items():
            response = report(persona(name))['response']
            for output, freq, level in numbers:
                with self.subTest(name=name, freq=freq):
                    at = response['frequencies_hz'].index(freq)
                    self.assertEqual(response['outputs'][output]['magnitude_db'][at], level)
                    self.assertIn(f'{abs(level):.2f} dB', self.flat)

    def test_codes_and_options_are_documented(self):
        for word in (*UNSAFE_CODES, 'SHELF_Q_TOO_HIGH', 'DELAY_RANGE', 'PLAY_CAP', 'LIMITER_RANGE', 'SUBSONIC_HIGHPASS_UNSAFE',
                     '--list', '--persona', '--all', '--input', '--json', '--emit-yaml'):
            with self.subTest(word):
                self.assertIn(f'`{word}', self.text)


if __name__ == '__main__':
    unittest.main()
