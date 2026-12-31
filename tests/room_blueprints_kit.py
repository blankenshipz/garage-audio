"""Room blueprints: the five configurations, their validator and their documentation. Synthetic, standard library only."""
import ast
import contextlib
import copy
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
KIT = ROOT / 'examples' / 'room-blueprints'
SCRIPT = KIT / 'validate_blueprints.py'
DOC = ROOT / 'docs' / 'CASE_STUDIES_AND_ROOM_BLUEPRINTS.md'
README = KIT / 'README.md'
TOWNHOUSE, WOODSHOP, PATIO, BIAMP, RETROFIT = NAMES = (
    '01-townhouse-1car-workshop.yml', '02-detached-2car-woodshop.yml', '03-3car-bay-patio-multizone.yml',
    '04-biamp-active-2way-studio.yml', '05-weekend-350-retrofit.yml')

_spec = importlib.util.spec_from_file_location('validate_blueprints', SCRIPT)
kit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kit)


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *arguments], cwd=cwd, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.configs = {name: kit.load_blueprint(KIT / name) for name in NAMES}

    def values(self, name, filter_name):
        return self.configs[name]['filters'][filter_name]['parameters']

    def every_filter(self):
        for name, config in self.configs.items():
            for filter_name, item in config['filters'].items():
                yield f'{name}: {filter_name}', item['type'], item['parameters']


class Files(Case):
    def test_all_five_exist_and_no_other(self):
        self.assertEqual([path.name for path in kit.blueprint_files()], list(NAMES))

    def test_manifest_matches_the_files(self):
        self.assertEqual(sorted(kit.MANIFEST), list(NAMES))

    def test_devices_are_placeholders(self):
        for name, config in self.configs.items():
            with self.subTest(name):
                self.assertEqual(config['devices']['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
                self.assertEqual(config['devices']['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_playback_channels_match_the_outputs(self):
        for name, count in zip(NAMES, (3, 3, 5, 4, 2)):
            with self.subTest(name):
                self.assertEqual(self.configs[name]['devices']['playback']['channels'], count)
                self.assertEqual(len(kit.output_chains(self.configs[name])), count)

    def test_mixer_outputs_match_the_playback_channels(self):
        for name, config in self.configs.items():
            for mixer in config.get('mixers', {}).values():
                with self.subTest(name):
                    self.assertEqual(mixer['channels']['out'], config['devices']['playback']['channels'])
                    self.assertEqual(len(mixer['labels']), mixer['channels']['out'])

    def test_every_filter_is_used(self):
        for name, config in self.configs.items():
            used = {item for step in config['pipeline'] for item in step.get('names', ())}
            with self.subTest(name):
                self.assertEqual(used, set(config['filters']))


class Lint(Case):
    def clean(self, name):
        report = kit.dsp_linter.lint_dsp_config(self.configs[name], **kit.MANIFEST[name]['lint'])
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        for channel in report['channels']:
            self.assertLessEqual(channel['peak_gain_db'], 0.01)

    def test_townhouse_is_clean(self):
        self.clean(TOWNHOUSE)

    def test_woodshop_is_clean(self):
        self.clean(WOODSHOP)

    def test_patio_is_clean(self):
        self.clean(PATIO)

    def test_biamp_is_clean(self):
        self.clean(BIAMP)

    def test_retrofit_is_clean(self):
        self.clean(RETROFIT)

    def test_woodshop_is_linted_as_ported(self):
        lint = kit.MANIFEST[WOODSHOP]['lint']
        self.assertEqual((lint['ported_sub_channels'], lint['port_tuning_hz']), ([2], 30.0))

    def test_biamp_names_its_tweeters(self):
        lint = kit.MANIFEST[BIAMP]['lint']
        labels = self.configs[BIAMP]['mixers']['stereo_to_biamp']['labels']
        self.assertEqual(lint['speaker_mode'], 'biamp')
        self.assertEqual([labels[index] for index in lint['tweeter_channels']], ['tweeter_left', 'tweeter_right'])


class Invariants(Case):
    def test_no_blueprint_has_a_failure(self):
        for name, config in self.configs.items():
            with self.subTest(name):
                self.assertEqual(kit.check_invariants(config, kit.MANIFEST[name]), [])

    def test_limiters_are_in_range(self):
        for where, kind, values in self.every_filter():
            if kind == 'Limiter':
                with self.subTest(where):
                    self.assertTrue(-12.0 <= values['clip_limit'] <= -0.1)

    def test_every_output_ends_with_its_only_limiter(self):
        for name, config in self.configs.items():
            for index, chain in kit.output_chains(config).items():
                with self.subTest(name, output=index):
                    kinds = [item['type'] for _, item in chain]
                    self.assertEqual((kinds[-1], kinds.count('Limiter')), ('Limiter', 1))

    def test_every_filter_gain_is_a_cut(self):
        for where, _, values in self.every_filter():
            with self.subTest(where):
                self.assertLessEqual(values.get('gain', 0), 0)

    def test_every_mixer_gain_is_a_cut(self):
        for name, config in self.configs.items():
            for mixer in config.get('mixers', {}).values():
                for source in (source for row in mixer['mapping'] for source in row['sources']):
                    with self.subTest(name):
                        self.assertLessEqual(source['gain'], 0)

    def test_shelf_q(self):
        shelves = [(where, values) for where, _, values in self.every_filter() if 'shelf' in values.get('type', '')]
        self.assertEqual(len(shelves), 2)
        for where, values in shelves:
            with self.subTest(where):
                self.assertTrue(0 < values['q'] <= 0.7071)

    def test_delays(self):
        for where, kind, values in self.every_filter():
            if kind == 'Delay':
                with self.subTest(where):
                    self.assertEqual(values['unit'], 'ms')
                    self.assertTrue(0 <= values['delay'] <= 20)

    def test_townhouse_evening_shelf_reaches_every_output(self):
        shelf = self.values(TOWNHOUSE, 'evening_low_shelf')
        self.assertEqual((shelf['type'], shelf['gain']), ('Lowshelf', -6.0))
        for chain in kit.output_chains(self.configs[TOWNHOUSE]).values():
            self.assertIn('evening_low_shelf', [name for name, _ in chain])

    def test_townhouse_limiter_is_neighbor_safe(self):
        self.assertEqual(self.values(TOWNHOUSE, 'output_limiter')['clip_limit'], -3.0)

    def test_woodshop_subsonic_highpass(self):
        corner = kit.highpass_hz(kit.output_chains(self.configs[WOODSHOP])[2])
        self.assertGreaterEqual(corner, max(18.0, 0.7 * 30))

    def test_patio_trim_and_delay_are_on_the_patio_only(self):
        self.assertEqual(self.values(PATIO, 'patio_trim')['gain'], -6.0)
        self.assertEqual(self.values(PATIO, 'patio_delay')['delay'], 12.0)
        for index, chain in kit.output_chains(self.configs[PATIO]).items():
            for name in ('patio_trim', 'patio_delay'):
                with self.subTest(name, output=index):
                    self.assertEqual(name in [item for item, _ in chain], index >= 3)

    def test_biamp_tweeters_are_protected(self):
        for index in (1, 3):
            self.assertGreaterEqual(kit.highpass_hz(kit.output_chains(self.configs[BIAMP])[index]), 800)

    def test_biamp_crossover_is_lr4_at_one_frequency(self):
        high, low = self.values(BIAMP, 'tweeter_highpass'), self.values(BIAMP, 'woofer_lowpass')
        self.assertEqual((high['type'], high['order']), ('LinkwitzRileyHighpass', 4))
        self.assertEqual((low['type'], low['order']), ('LinkwitzRileyLowpass', 4))
        self.assertEqual(high['freq'], low['freq'])

    def test_retrofit_is_plain_stereo(self):
        self.assertNotIn('mixers', self.configs[RETROFIT])

    def test_subsonic_floor(self):
        self.assertEqual(kit.subsonic_floor_hz(20), 18.0)
        self.assertAlmostEqual(kit.subsonic_floor_hz(30), 21.0)


class BrokenBlueprints(Case):
    """The invariant checks find a fault by themselves, without the linter."""

    def broken(self, name, filter_name, expected, **changes):
        config = copy.deepcopy(self.configs[name])
        config['filters'][filter_name]['parameters'].update(changes)
        self.assertRegex('\n'.join(kit.check_invariants(config, kit.MANIFEST[name])), expected)

    def test_boost(self):
        self.broken(RETROFIT, 'peq_1', 'above 0 dB', gain=0.5)

    def test_linear_gain(self):
        self.broken(PATIO, 'patio_trim', 'must be in dB', scale='linear')

    def test_resonant_shelf(self):
        self.broken(TOWNHOUSE, 'evening_low_shelf', 'shelf Q', q=0.8)

    def test_negative_delay(self):
        self.broken(TOWNHOUSE, 'sub_delay', 'not within 0 to 20 ms', delay=-0.1)

    def test_long_delay(self):
        self.broken(PATIO, 'patio_delay', 'not within 0 to 20 ms', delay=20.1)

    def test_limiter_too_high(self):
        self.broken(RETROFIT, 'output_limiter', 'clip_limit', clip_limit=0.0)

    def test_limiter_too_low(self):
        self.broken(RETROFIT, 'output_limiter', 'clip_limit', clip_limit=-12.1)

    def test_low_tweeter_highpass(self):
        self.broken(BIAMP, 'tweeter_highpass', r'\(tweeter\): high-pass 700', freq=700)

    def test_low_subsonic_highpass(self):
        self.broken(WOODSHOP, 'sub_subsonic', r'\(ported sub\): high-pass 20', freq=20)

    def test_mixer_boost(self):
        config = copy.deepcopy(self.configs[TOWNHOUSE])
        config['mixers']['stereo_to_2_1']['mapping'][0]['sources'][0]['gain'] = 1
        self.assertRegex('\n'.join(kit.check_invariants(config, kit.MANIFEST[TOWNHOUSE])), 'not a cut')

    def test_limiter_not_last(self):
        config = copy.deepcopy(self.configs[RETROFIT])
        config['pipeline'][0]['names'].reverse()
        self.assertRegex('\n'.join(kit.check_invariants(config, kit.MANIFEST[RETROFIT])), 'as its last filter')

    def test_wrong_structure_is_a_failure_and_not_a_crash(self):
        self.assertTrue(kit.check_invariants({}, kit.MANIFEST[RETROFIT]))


class CommandLine(unittest.TestCase):
    def fake_folder(self, change=lambda text: text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / RETROFIT
        path.write_text(change((KIT / RETROFIT).read_text(encoding='utf-8')), encoding='utf-8')
        return path

    def main_with(self, path, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(kit, 'select', return_value=[path]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            status = kit.main(list(arguments))
        return status, out.getvalue(), err.getvalue()

    def test_all_pass_as_text(self):
        result = run()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('PASS: 5 of 5 blueprints', result.stdout)
        for name in NAMES:
            self.assertIn(f'PASS  {name}', result.stdout)

    def test_json_structure(self):
        result = run('--json')
        data = json.loads(result.stdout)
        self.assertEqual((result.returncode, data['ok'], data['count'], data['applied']), (0, True, 5, False))
        self.assertEqual([item['blueprint'] for item in data['blueprints']], list(NAMES))
        for item in data['blueprints']:
            with self.subTest(item['blueprint']):
                self.assertEqual((item['ok'], item['verdict']), (True, 'pass'))
                self.assertEqual((item['violations'], item['warnings'], item['invariant_failures']), ([], [], []))

    def test_select_by_stem(self):
        data = json.loads(run('--json', '--blueprint', '02-detached-2car-woodshop').stdout)
        self.assertEqual([item['blueprint'] for item in data['blueprints']], [WOODSHOP])

    def test_select_by_file_name(self):
        result = run('--blueprint', BIAMP)
        self.assertEqual(result.returncode, 0)
        self.assertIn('PASS: 1 of 1 blueprints', result.stdout)

    def test_unknown_blueprint(self):
        result = run('--blueprint', 'no-such-garage')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('unknown blueprint', result.stderr)

    def test_unknown_option(self):
        self.assertEqual(run('--apply').returncode, 2)

    def test_works_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(run(cwd=folder).returncode, 0)

    def test_unsafe_file_exits_1(self):
        path = self.fake_folder(lambda text: text.replace('gain: -4.0', 'gain: 4.0'))
        status, out, _ = self.main_with(path)
        self.assertEqual(status, 1)
        self.assertIn('FAIL: 0 of 1', out)
        self.assertIn('invariant: filter peq_1', out)

    def test_unsafe_file_exits_1_as_json(self):
        path = self.fake_folder(lambda text: text.replace('clip_limit: -1.0', 'clip_limit: 0.0'))
        status, out, _ = self.main_with(path, '--json')
        data = json.loads(out)
        self.assertEqual((status, data['ok']), (1, False))
        self.assertTrue(data['blueprints'][0]['invariant_failures'])

    def test_unreadable_yaml_exits_2(self):
        status, out, err = self.main_with(self.fake_folder(lambda text: 'filters: [unclosed'))
        self.assertEqual((status, out), (2, ''))
        self.assertIn(RETROFIT, err)

    def test_missing_file_exits_2(self):
        path = self.fake_folder()
        path.unlink()
        self.assertEqual(self.main_with(path)[0], 2)

    def test_file_without_manifest_entry_exits_2(self):
        path = self.fake_folder()
        status, _, err = self.main_with(path.rename(path.with_name('06-new.yml')))
        self.assertEqual(status, 2)
        self.assertIn('MANIFEST', err)

    def test_deleted_blueprint_is_noticed(self):
        with self.assertRaisesRegex(kit.BlueprintError, 'missing: ' + TOWNHOUSE):
            kit.select(None, self.fake_folder().parent)


class Documentation(Case):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.doc, cls.readme = (path.read_text(encoding='utf-8') for path in (DOC, README))

    def test_every_file_is_linked(self):
        for name in NAMES:
            with self.subTest(name):
                self.assertIn(f'](../examples/room-blueprints/{name})', self.doc)
                self.assertIn(f']({name})', self.readme)

    def test_no_discussions_link(self):
        for text in (self.doc, self.readme):
            self.assertNotIn('/discussions', text.lower())

    def test_contributing_is_linked(self):
        self.assertIn('](../CONTRIBUTING.md)', self.doc)
        self.assertIn('](../../CONTRIBUTING.md)', self.readme)

    def test_the_two_pages_link_each_other(self):
        self.assertIn('](../examples/room-blueprints/README.md)', self.doc)
        self.assertIn('](../../docs/CASE_STUDIES_AND_ROOM_BLUEPRINTS.md)', self.readme)

    def test_validation_command_is_shown(self):
        for text in (self.doc, self.readme):
            self.assertIn('\npython3 examples/room-blueprints/validate_blueprints.py\n', text)

    def test_every_blueprint_has_all_subsections(self):
        sections = re.split(r'^## Blueprint \d: ', self.doc, flags=re.M)[1:]
        self.assertEqual(len(sections), 5)
        for section in sections:
            headings = re.findall(r'^### (.+)$', section.split('\n## ')[0], re.M)
            self.assertEqual(headings, [
                'Room & Acoustic Profile', 'Hardware Architecture', 'Measured Acoustic Issues',
                'Safety-Bounded CamillaDSP Config', 'Agent/MCP Workflow Prompts', 'Expected Outcomes'])

    def test_calls_to_action(self):
        for heading in ('Deploy a blueprint in 15 minutes', 'Validate your own room config locally',
                        'Contribute your room blueprint via PR'):
            self.assertIn(f'\n## {heading}\n', self.doc)
        self.assertIn('https://github.com/blankenshipz/garage-audio/issues', self.doc)

    def test_play_cap_and_property_line_goal(self):
        self.assertIn('240-minute', self.doc)
        self.assertIn('45 dBA', self.doc)

    def test_quoted_eq_values_match_the_files(self):
        sections = re.split(r'^## Blueprint \d: ', self.doc, flags=re.M)[1:]
        for name, section in zip(NAMES, sections):
            for filter_name, item in self.configs[name]['filters'].items():
                values = item['parameters']
                with self.subTest(name, filter=filter_name):
                    if values.get('type') in ('Peaking', 'Lowshelf', 'Highshelf'):
                        self.assertIn(f"{values['freq']} Hz, Q {values['q']}, {values['gain']} dB", section)
                    elif item['type'] == 'Limiter':
                        self.assertRegex(section, rf"`{filter_name}`.*{values['clip_limit']} dBFS")
                    elif item['type'] == 'Delay':
                        self.assertRegex(section, rf"`{filter_name}` \| {values['delay']} ms")
                    elif item['type'] == 'Gain':
                        self.assertRegex(section, rf"`{filter_name}` \| {values['gain']} dB")
                    else:
                        self.assertIn(f"{values['freq']} Hz", section)


class Registration(unittest.TestCase):
    def test_registered_once_in_the_runner(self):
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        tests = next(ast.literal_eval(node.value) for node in ast.parse(text).body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertEqual(tests.count(Path(__file__).name), 1)


if __name__ == '__main__':
    unittest.main()
