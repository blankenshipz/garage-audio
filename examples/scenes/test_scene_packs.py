"""Tests for validate_scene_packs.py and the example pack. Standard library only; needs no audio hardware.

    python3 -m unittest examples/scenes/test_scene_packs.py -v
    python3 examples/scenes/test_scene_packs.py -v

Each case changes one thing in a temporary copy of the example pack and runs the validator as a command.
"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio import listening_scenes, loudness_planner, playback_schedules
from garage_audio.audio_device import LIMITER_DB
from garage_audio.capability_registry import REGISTRY

VALIDATOR = HERE / 'validate_scene_packs.py'
EXAMPLE = HERE / 'shop-workday-scenes.example.json'
SCENE_IDS = ['morning-coffee-low-level', 'woodworking-shop-focus', 'evening-critical-listening', 'open-door-driveway',
             'quiet-hours-neighbor-safe']


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(VALIDATOR), *map(str, arguments)], cwd=cwd, capture_output=True,
                          text=True, timeout=60)


class PackCase(unittest.TestCase):
    def setUp(self):
        self.pack = json.loads(EXAMPLE.read_text(encoding='utf-8'))
        self.scene = self.pack['scenes'][0]['scene']
        self.rule = self.pack['quiet_hours'][0]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def write(self, text):
        path = self.directory / 'pack.json'
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return path

    def check_text(self, text):
        return run(self.write(text))

    def check(self):
        return self.check_text(json.dumps(self.pack))

    def assert_passes(self):
        result = self.check()
        self.assertEqual((result.returncode, result.stderr), (0, ''), result.stdout)
        self.assertTrue(result.stdout.startswith('PASS '), result.stdout)

    def assert_failed(self, result, *expected):
        self.assertEqual((result.returncode, result.stderr), (1, ''), result.stdout)
        self.assertTrue(result.stdout.startswith('FAIL '), result.stdout)
        for text in expected:
            self.assertIn(text, result.stdout)

    def assert_fails(self, *expected):
        self.assert_failed(self.check(), *expected)


class ExampleTests(PackCase):
    def test_passes_as_text(self):
        result = run(EXAMPLE)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertTrue(result.stdout.startswith('PASS '))
        self.assertIn('5 scenes, 5 quiet-hours rules', result.stdout)

    def test_passes_as_json(self):
        result = run(EXAMPLE, '--json')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(json.loads(result.stdout), {'ok': True, 'status': 'PASS', 'pack': str(EXAMPLE), 'scenes': 5,
                                                     'quiet_hours': 5, 'problems': []})

    def test_runs_from_another_directory(self):
        self.assertEqual(run(EXAMPLE, cwd=self.directory).returncode, 0)

    def test_has_the_five_scenes(self):
        self.assertEqual([entry['scene']['id'] for entry in self.pack['scenes']], SCENE_IDS)

    def test_every_scene_passes_the_real_validator(self):
        for entry in self.pack['scenes']:
            with self.subTest(entry['scene']['id']):
                self.assertEqual(listening_scenes.problems(entry['scene']), [])
                self.assertEqual(listening_scenes.create(**entry['scene']), entry['scene'])

    def test_every_scene_fits_the_speaker_layouts(self):
        for entry in self.pack['scenes']:
            for spec in listening_scenes.listening_presets.CHECK_SPECS:
                with self.subTest(entry['scene']['id'], layout=spec['layout']):
                    listening_scenes.plan(entry['scene'], spec)  # raises if the layout cannot reproduce it

    def test_every_rule_passes_the_real_validator(self):
        for rule in self.pack['quiet_hours']:
            with self.subTest(rule['id']):
                self.assertEqual(playback_schedules.problems(rule), [])
                self.assertEqual(playback_schedules.create_rule(**rule), rule)

    def test_scenes_and_rules_are_accepted_by_the_save_tools(self):
        for tool, items in (('scene_save', [entry['scene'] for entry in self.pack['scenes']]),
                            ('schedule_save', self.pack['quiet_hours'])):
            for item in items:
                with self.subTest(tool, id=item['id']):
                    REGISTRY.validate(tool, {field: value for field, value in item.items() if value is not None})

    def test_every_gain_is_a_cut(self):
        for entry in self.pack['scenes']:
            for filters in entry['scene']['filters'].values():
                self.assertTrue(all(item['gain'] <= 0 for item in filters))

    def test_loudness_scenes_follow_the_planner_above_80_hz(self):
        checked = 0
        for entry in self.pack['scenes']:
            if 'loudness' not in entry:
                continue
            checked += 1
            contour = loudness_planner.compute_cut_only_loudness_curve(**entry['loudness'])
            aims = [(freq, level) for freq, level in zip(contour['frequencies_hz'], contour['curve_db']) if freq >= 80]
            bands = [{'type': item.get('type', 'Peaking'), 'freq_hz': item['freq'], 'gain_db': item['gain'], 'q': item['q']}
                     for item in entry['scene']['filters']['mains']]
            reached = loudness_planner.filters_response_db(bands, [freq for freq, _ in aims])
            error = (sum((got - aim) ** 2 for got, (_, aim) in zip(reached, aims)) / len(aims)) ** .5
            self.assertLess(error, .5, entry['scene']['id'])
        self.assertEqual(checked, 2)


class SceneTests(PackCase):
    def test_duration_limit(self):
        self.scene['duration_minutes'] = 240
        self.assert_passes()
        self.scene['duration_minutes'] = 241
        self.assert_fails('duration_minutes', '240')

    def test_null_means_not_set(self):
        self.scene.update(sub_trim_db=None, max_volume_pct=None, duration_minutes=None)
        self.assert_passes()

    def test_positive_gain(self):
        for speaker in ('mains', 'sub'):
            with self.subTest(speaker):
                self.scene['filters'] = {'mains': [], 'sub': [], speaker: [{'freq': 100, 'q': 1, 'gain': .5}]}
                self.assert_fails('boost')

    def test_gain_limits(self):
        self.scene['filters']['mains'] = [{'freq': 100, 'q': 1, 'gain': -12}, {'freq': 200, 'q': 1, 'gain': 0}]
        self.assert_passes()
        self.scene['filters']['mains'][0]['gain'] = -12.1
        self.assert_fails('gain')

    def test_filter_limits(self):
        for name, speaker, item in (
                ('sub above 300 Hz', 'sub', {'freq': 301, 'q': 1, 'gain': -1}),
                ('high shelf on a sub', 'sub', {'type': 'Highshelf', 'freq': 1000, 'q': .7, 'gain': -1}),
                ('shelf that overshoots', 'mains', {'type': 'Lowshelf', 'freq': 100, 'q': 1, 'gain': -1}),
                ('unknown type', 'mains', {'type': 'Notch', 'freq': 100, 'q': 1, 'gain': -1}),
                ('unknown field', 'mains', {'freq': 100, 'q': 1, 'gain': -1, 'boost': 1})):
            with self.subTest(name):
                self.scene['filters'] = {'mains': [], 'sub': [], speaker: [item]}
                self.assert_fails(f'filters.{speaker}')

    def test_number_of_filters(self):
        self.scene['filters']['mains'] = [{'freq': 100, 'q': 1, 'gain': -1}] * 6
        self.assert_passes()
        self.scene['filters']['mains'] *= 2
        self.assert_fails('12 filters', 'at most 6 per speaker')

    def test_sub_trim_limits(self):
        for value in (.5, -12.5):
            with self.subTest(value):
                self.scene['sub_trim_db'] = value
                self.assert_fails('sub_trim_db')

    def test_volume_limits(self):
        for value in (0, 101, 50.5):
            with self.subTest(value):
                self.scene['max_volume_pct'] = value
                self.assert_fails('max_volume_pct')

    def test_bool_is_not_a_number(self):
        for field in ('sub_trim_db', 'max_volume_pct', 'duration_minutes'):
            with self.subTest(field):
                before, self.scene[field] = self.scene[field], True
                self.assert_fails(field)
                self.scene[field] = before
        self.scene['filters']['mains'] = [{'freq': 100, 'q': 1, 'gain': False}]
        self.assert_fails('gain must be a finite number')

    def test_huge_numbers(self):
        self.scene['sub_trim_db'] = -10 ** 400
        self.assert_fails('too large')
        self.scene['sub_trim_db'] = None
        self.assert_failed(self.check_text(json.dumps(self.pack).replace('"sub_trim_db": null', '"sub_trim_db": -1e999', 1)),
                           'sub_trim_db')

    def test_duplicate_scene_id(self):
        self.pack['scenes'].append(copy.deepcopy(self.pack['scenes'][0]))
        self.assert_fails('scenes[5]', 'duplicate id', SCENE_IDS[0])

    def test_builtin_id(self):
        for identifier in sorted(listening_scenes.BUILTIN_IDS):
            with self.subTest(identifier):
                self.scene['id'] = identifier
                self.assert_fails('built-in scene', identifier)

    def test_malformed_id(self):
        for identifier in ('Morning Coffee', '', 'a' * 41, 7):
            with self.subTest(identifier):
                self.scene['id'] = identifier
                self.assert_fails('scenes[0].scene: id')

    def test_missing_scene_field(self):
        for field in listening_scenes.FIELDS:
            with self.subTest(field):
                before = self.scene.pop(field)
                self.assert_fails(f'scenes[0].scene: missing field {field}')
                self.scene[field] = before

    def test_scene_cannot_name_a_limiter(self):
        self.scene['limiter_db'] = -1.0
        self.assert_fails("scenes[0].scene: unknown field 'limiter_db'")

    def test_scene_entry_fields(self):
        entry = self.pack['scenes'][0]
        entry['color'] = 'red'
        self.assert_fails("scenes[0]: unknown field 'color'")
        del entry['color'], entry['scene']
        self.assert_fails('scenes[0]: missing field scene')

    def test_notes_and_loudness_are_optional(self):
        self.pack['scenes'] = [{'scene': entry['scene']} for entry in self.pack['scenes']]
        self.assert_passes()
        self.pack['scenes'][0]['notes'] = 5
        self.assert_fails('scenes[0].notes')

    def test_loudness_limits(self):
        settings = self.pack['scenes'][0]['loudness']
        for field, value in (('listening_spl_db', 44), ('reference_spl_db', 86), ('strength', 1.1), ('max_cut_db', 1),
                             ('strength', True)):
            with self.subTest(field, value=value):
                before, settings[field] = settings[field], value
                self.assert_fails(f'scenes[0].loudness.{field}')
                settings[field] = before
        settings['boost_db'] = 3
        self.assert_fails("scenes[0].loudness: unknown field 'boost_db'")

    def test_number_of_scenes(self):
        entry = {'scene': self.scene}
        self.pack['quiet_hours'] = []
        self.pack['scenes'] = [{'scene': {**entry['scene'], 'id': f'scene-{n}'}} for n in range(listening_scenes.MAX_SCENES)]
        self.assert_passes()
        self.pack['scenes'].append(entry)
        self.assert_fails('scenes: 33 entries; at most 32')
        self.pack['scenes'] = []
        self.assert_fails('at least one scene')


class PackTests(PackCase):
    def test_limiter_limits(self):
        self.assertEqual(LIMITER_DB, (-12.0, -0.1))
        for value in (-12.0, -0.1, -1):
            with self.subTest(value):
                self.pack['protection']['limiter_db'] = value
                self.assert_passes()
        for value in (-12.1, -0.05, 0, 1, True, None, '-1', 10 ** 400):
            with self.subTest(value):
                self.pack['protection']['limiter_db'] = value
                self.assert_fails('protection.limiter_db')

    def test_protection_is_required_and_closed(self):
        self.pack['protection']['enabled'] = False
        self.assert_fails("protection: unknown field 'enabled'")
        self.pack['protection'] = {}
        self.assert_fails('protection: missing field limiter_db')

    def test_missing_top_level_field(self):
        for field in list(self.pack):
            with self.subTest(field):
                before = self.pack.pop(field)
                self.assert_fails(f'pack: missing field {field}')
                self.pack[field] = before

    def test_unknown_top_level_field(self):
        self.pack['active'] = None
        self.assert_fails("pack: unknown field 'active'")

    def test_schema(self):
        for value in (2, True, 1.0, '1'):
            with self.subTest(value):
                self.pack['schema'] = value
                self.assert_fails('schema: must be 1')

    def test_wrong_types(self):
        for field, value in (('scenes', {}), ('quiet_hours', None), ('protection', []), ('name', ' ')):
            with self.subTest(field):
                before, self.pack[field] = self.pack[field], value
                self.assert_fails(field)
                self.pack[field] = before
        for text in ('[]', 'null', '5'):
            with self.subTest(text):
                self.assert_failed(self.check_text(text), 'pack: must be an object')


class RuleTests(PackCase):
    def test_bad_times(self):
        for value in ('24:00', '7:00', '22.30', 2230, None):
            with self.subTest(value):
                self.rule['start_hhmm'] = value
                self.assert_fails('quiet_hours[0]: start_hhmm')

    def test_equal_times(self):
        self.rule['end_hhmm'] = self.rule['start_hhmm']
        self.assert_fails('the window would be empty')

    def test_unknown_scene_id(self):
        self.rule['scene_id'] = 'no-such-scene'
        self.assert_fails("quiet_hours[0]: scene_id 'no-such-scene' is neither in this pack nor built in")

    def test_builtin_scene_or_none(self):
        for value in ('late_night', None):
            with self.subTest(value):
                self.rule['scene_id'] = value
                self.assert_passes()

    def test_duplicate_rule_id(self):
        self.pack['quiet_hours'].append(copy.deepcopy(self.rule))
        self.assert_fails('quiet_hours[5]: duplicate id')

    def test_days(self):
        for days in ([], ['tue', 'mon'], ['mon', 'mon'], ['monday'], 'all'):
            with self.subTest(days):
                self.rule['days'] = days
                self.assert_fails('quiet_hours[0]: days')

    def test_other_values(self):
        for field, value in (('action', 'start_playback'), ('enabled', 1), ('max_volume_pct', True), ('max_volume_pct', 101)):
            with self.subTest(field, value=value):
                before, self.rule[field] = self.rule[field], value
                self.assert_fails(f'quiet_hours[0]: {field}')
                self.rule[field] = before

    def test_missing_and_unknown_fields(self):
        del self.rule['action']
        self.rule['volume'] = 90
        self.assert_fails('quiet_hours[0]: missing field action', "quiet_hours[0]: unknown field 'volume'")

    def test_number_of_rules(self):
        self.pack['quiet_hours'] = [{**self.rule, 'id': f'rule-{n}'} for n in range(playback_schedules.MAX_RULES)]
        self.assert_passes()
        self.pack['quiet_hours'].append({**self.rule, 'id': 'one-more'})
        self.assert_fails('quiet_hours: 33 entries; at most 32')


class FileTests(PackCase):
    def test_not_a_number_constants(self):
        for constant in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(constant):
                text = json.dumps(self.pack).replace('"limiter_db": -1.0', f'"limiter_db": {constant}')
                self.assertIn(constant, text)
                self.assert_failed(self.check_text(text), f'{constant} is not a number')

    def test_missing_file_and_directory(self):
        self.assert_failed(run(self.directory / 'missing.json'), 'cannot be read')
        self.assert_failed(run(self.directory), 'cannot be read')

    def test_invalid_json(self):
        for name, text in (('cut off', '{"schema": 1,'), ('empty', ''), ('not UTF-8', b'\xff\xfe\x00'),
                           ('too deep', '[' * 200000), ('too large', ' ' * (1024 * 1024 + 1))):
            with self.subTest(name):
                self.assert_failed(self.check_text(text), 'not usable JSON')

    def test_key_that_occurs_twice(self):
        self.assert_failed(self.check_text('{"schema": 1, "schema": 1}'), "'schema' occurs twice")

    def test_failure_as_json(self):
        self.scene['duration_minutes'] = 241
        self.rule['scene_id'] = 'no-such-scene'
        result = run(self.write(json.dumps(self.pack)), '--json')
        report = json.loads(result.stdout)
        self.assertEqual((result.returncode, result.stderr, report['ok'], report['status']), (1, '', False, 'FAIL'))
        self.assertEqual(len(report['problems']), 2)

    def test_unprintable_text_is_escaped(self):
        self.scene['id'] = self.rule['scene_id'] = '\x1b[31m\ud800'
        result = self.check()
        self.assert_failed(result, 'scenes[0].scene: id')
        self.assertNotIn('\x1b', result.stdout)

    def test_usage_errors(self):
        for arguments in ((), (EXAMPLE, '--no-such-option')):
            with self.subTest(arguments):
                self.assertEqual(run(*arguments).returncode, 2)


if __name__ == '__main__':
    unittest.main()
