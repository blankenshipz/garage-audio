"""The starter presets, their validator and their guide. Synthetic, standard library only; plays nothing."""
import contextlib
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

KIT = ROOT / 'examples' / 'starter-presets'
SCRIPT = KIT / 'validate_presets.py'
GUIDE = ROOT / 'docs' / 'PRESET_LIBRARY_AND_RECIPES.md'
README = KIT / 'README.md'
STEREO, SEALED, PORTED, BIAMP, NIGHT, PARTY = PRESETS = (
    '01-workshop-nearfield-stereo.yml', '02-two-car-garage-2.1-sealed-sub.yml',
    '03-two-car-garage-2.1-ported-sub-28hz.yml', '04-active-biamp-4ch-protected-tweeter.yml',
    '05-late-night-neighbor-friendly.yml', '06-garage-door-open-party-profile.yml')
LINT_OPTIONS = {
    STEREO: {'speaker_mode': 'stereo'}, SEALED: {'speaker_mode': '2.1'}, NIGHT: {'speaker_mode': '2.1'},
    PORTED: {'speaker_mode': '2.1', 'ported_sub_channels': ['sub'], 'port_tuning_hz': 28},
    BIAMP: {'speaker_mode': 'biamp', 'tweeter_channels': ['tweeter_left', 'tweeter_right']},
    PARTY: {'speaker_mode': '2.1'}}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = load('validate_presets', SCRIPT)
CLEAN_LINT = {'verdict': 'pass', 'violations': [], 'warnings': [], 'channels': [],
              'checks': [{'name': name, 'status': 'pass'} for name in dsp_linter.CHECKS]}


def text_of(name):
    return (KIT / name).read_text(encoding='utf-8')


def config_of(name):
    return kit.load_preset(KIT / name)[0]


def run(*arguments):
    """(exit status, output) of the command, in this process."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        status = kit.main([str(argument) for argument in arguments])
    return status, output.getvalue()


class TempCase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.directory = Path(holder.name)

    def write(self, text, name='preset.yml'):
        path = self.directory / name
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return path

    def edited(self, preset, *changes):
        text = text_of(preset)
        for old, new in changes:
            self.assertIn(old, text)
            text = text.replace(old, new)
        return self.write(text)

    def refuse(self, preset, check, *changes):
        """Exit 2, and the independent check finds it even if the linter saw nothing."""
        path = self.edited(preset, *changes)
        self.assertEqual(run(path)[0], 2)
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config', return_value=CLEAN_LINT):
            result = kit.validate_preset(path)
        self.assertFalse(result['ok'])
        self.assertIn(check, [item['name'] for item in result['checks'] if item['status'] == 'fail'], result['problems'])
        return result


class Library(unittest.TestCase):
    def test_exactly_the_documented_presets(self):
        self.assertEqual(sorted(path.name for path in KIT.glob('*.y*ml')), sorted(PRESETS))

    def test_linter_finds_nothing(self):
        for name in PRESETS:
            with self.subTest(name):
                report = dsp_linter.lint_dsp_config(config_of(name), **LINT_OPTIONS[name])
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_validator_passes_each(self):
        for name in PRESETS:
            with self.subTest(name):
                result = kit.validate_preset(KIT / name)
                self.assertTrue(result['ok'], result['problems'])
                self.assertEqual({check['status'] for check in result['checks']}, {'pass'})

    def test_output_counts(self):
        counts = [config_of(name)['devices']['playback']['channels'] for name in PRESETS]
        self.assertEqual(counts, [2, 3, 3, 4, 3, 3])

    def test_every_gain_is_a_cut(self):
        for name in PRESETS:
            for item in config_of(name)['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0, name)

    def test_shelf_q(self):
        shelves = [item['parameters']['q'] for name in PRESETS for item in config_of(name)['filters'].values()
                   if 'shelf' in str(item['parameters'].get('type'))]
        self.assertEqual(len(shelves), 2)
        self.assertLessEqual(max(shelves), 0.7071)

    def test_limiter_ceilings_and_position(self):
        for name in PRESETS:
            config = config_of(name)
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -6.0 if name == NIGHT else -1.0)
            for step in config['pipeline']:
                if step['type'] == 'Filter':
                    self.assertEqual(step['names'][-1], 'output_limiter')

    def test_mono_subs(self):
        for name in (SEALED, PORTED, NIGHT, PARTY):
            mixer, = config_of(name)['mixers'].values()
            self.assertEqual(mixer['mapping'][2]['sources'], [{'channel': 0, 'gain': -6.02}, {'channel': 1, 'gain': -6.02}])

    def test_lr4_at_80_hz(self):
        for name in (SEALED, PORTED, NIGHT, PARTY):
            filters = config_of(name)['filters']
            self.assertEqual(filters['main_highpass']['parameters'], {'type': 'LinkwitzRileyHighpass', 'freq': 80, 'order': 4})
            self.assertEqual(filters['sub_lowpass']['parameters'], {'type': 'LinkwitzRileyLowpass', 'freq': 80, 'order': 4})

    def test_ported_subsonic(self):
        self.assertEqual(config_of(PORTED)['filters']['sub_subsonic']['parameters']['freq'], 20)
        self.assertGreaterEqual(20, max(18.0, 0.7 * 28.0))

    def test_biamp_protection_and_alignment(self):
        config = config_of(BIAMP)
        self.assertEqual(config['filters']['tweeter_highpass']['parameters'],
                         {'type': 'LinkwitzRileyHighpass', 'freq': 2200, 'order': 4})
        self.assertEqual(config['filters']['woofer_lowpass']['parameters']['freq'], 2200)
        for step in config['pipeline'][1:]:
            driver = 'tweeter' if step['channels'][0] < 2 else 'woofer'
            self.assertIn(driver + '_delay', step['names'])
            self.assertIn({'tweeter': 'tweeter_highpass', 'woofer': 'woofer_lowpass'}[driver], step['names'])

    def test_only_the_generic_device(self):
        for name in PRESETS:
            self.assertEqual(set(re.findall(r'hw:[^"\s]+', text_of(name))), {'hw:AudioInterface,0'})


class Refusals(TempCase):
    def test_positive_boost(self):
        self.refuse(SEALED, 'cut_only', ('gain: -4.0', 'gain: 4.0'))

    def test_boost_covered_by_headroom(self):
        self.refuse(PARTY, 'cut_only', ('gain: -2.0', 'gain: 1.0'))

    def test_boost_in_unused_filter(self):
        self.refuse(STEREO, 'cut_only', ('gain: -2.5', 'gain: 2.5'), (', bench_peq_1', ''))

    def test_positive_gain_filter(self):
        self.refuse(BIAMP, 'cut_only', ('gain: -3.0\n      scale: dB', 'gain: 3.0\n      scale: dB'))

    def test_linear_gain_above_one(self):
        self.refuse(BIAMP, 'cut_only', ('gain: -3.0\n      scale: dB', 'gain: -1.5\n      scale: linear'))

    def test_shelf_q(self):
        self.refuse(STEREO, 'shelf_q', ('q: 0.7\n', 'q: 0.72\n'))
        self.refuse(NIGHT, 'shelf_q', ('q: 0.6\n', 'q: 1.0\n'))

    def test_shelf_q_limit_itself_passes(self):
        self.assertEqual(run(self.edited(STEREO, ('q: 0.7\n', 'q: 0.7071\n')))[0], 0)

    def test_shelf_slope(self):
        self.refuse(STEREO, 'shelf_q', ('q: 0.7\n', 'slope: 12\n'))

    def test_limiter_range(self):
        for clip in ('0.0', '-0.05', '3.0', '-12.1', 'null', 'true', '.nan'):
            with self.subTest(clip):
                self.refuse(SEALED, 'limiter', ('clip_limit: -1.0', f'clip_limit: {clip}'))

    def test_limiter_range_ends_pass(self):
        for clip in ('-0.1', '-12.0'):
            self.assertEqual(run(self.edited(SEALED, ('clip_limit: -1.0', f'clip_limit: {clip}')))[0], 0)

    def test_missing_limiter(self):
        self.refuse(SEALED, 'limiter', ('sub_delay, output_limiter]', 'sub_delay]'))

    def test_limiter_not_last(self):
        self.refuse(SEALED, 'limiter', ('sub_delay, output_limiter]', 'output_limiter, sub_delay]'))

    def test_mono_sum(self):
        for gain in ('0', '-3', '-5.9'):
            self.refuse(SEALED, 'mono_sum', ('gain: -6.02', f'gain: {gain}'))

    def test_missing_mixer_gain_is_unity(self):
        self.refuse(SEALED, 'mono_sum', (', gain: -6.02', ''))

    def test_delays(self):
        for delay in ('-0.1', '20.1', 'null'):
            self.refuse(SEALED, 'delay', ('delay: 1.0', f'delay: {delay}'))
        self.assertEqual(run(self.edited(SEALED, ('delay: 1.0', 'delay: 20')))[0], 0)

    def test_delay_units(self):
        self.refuse(SEALED, 'delay', ('delay: 1.0\n      unit: ms', 'delay: 7000\n      unit: mm'))
        self.refuse(SEALED, 'delay', ('delay: 1.0\n      unit: ms', 'delay: 961\n      unit: samples'))
        self.assertEqual(run(self.edited(SEALED, ('unit: ms', 'unit: us')))[0], 0)

    def test_delays_add_up(self):
        self.refuse(SEALED, 'delay', ('delay: 1.0', 'delay: 11'), ('sub_delay, output', 'sub_delay, sub_delay, output'))

    def test_tweeter_highpass_too_low(self):
        self.refuse(BIAMP, 'crossover_protection', ('freq: 2200', 'freq: 799'))

    def test_tweeter_highpass_missing(self):
        self.refuse(BIAMP, 'crossover_protection', ('[tweeter_highpass, ', '['))

    def test_swapped_labels(self):
        self.refuse(BIAMP, 'crossover_protection', ('[tweeter_left, tweeter_right, woofer_left, woofer_right]',
                                                    '[woofer_left, woofer_right, tweeter_left, tweeter_right]'))

    def test_biamp_cannot_pass_as_another_mode(self):
        self.refuse(BIAMP, 'crossover_protection', ('mode=biamp', 'mode=stereo'))

    def test_ported_subsonic(self):
        self.refuse(PORTED, 'subsonic', ('freq: 20\n', 'freq: 19.5\n'))
        self.refuse(PORTED, 'subsonic', ('[sub_subsonic, ', '['))
        # 0.7 is stricter than the 0.65 of the linter, and 18 Hz holds for a low tuning.
        self.refuse(PORTED, 'subsonic', ('port_tuning_hz=28', 'port_tuning_hz=30'))
        self.refuse(PORTED, 'subsonic', ('port_tuning_hz=28', 'port_tuning_hz=20'), ('freq: 20\n', 'freq: 17\n'))

    def test_what_cannot_be_verified(self):
        for old, new in (('type: Peaking', 'type: LinkwitzTransform'), ('type: Delay', 'type: Conv'),
                         ('type: Mixer\n', 'type: Mixer\n    bypassed: true\n'), ('type: Mixer\n', 'type: Processor\n')):
            with self.subTest(new):
                self.refuse(SEALED, 'structure', (old, new))

    def test_linter_problem_alone_is_enough(self):
        for key in ('violations', 'warnings'):
            with mock.patch.object(kit.dsp_linter, 'lint_dsp_config', return_value={**CLEAN_LINT, key: ['trouble']}):
                self.assertEqual(run(KIT / SEALED)[0], 2)

    def test_skipped_linter_check_is_not_a_pass(self):
        checks = [{'name': name, 'status': 'skipped'} for name in dsp_linter.CHECKS]
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config', return_value={**CLEAN_LINT, 'checks': checks}):
            self.assertEqual(run(KIT / PORTED)[0], 2)

    def test_crash_fails_closed(self):
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config', side_effect=RuntimeError):
            self.assertEqual(run(KIT / SEALED)[0], 2)


class Input(TempCase):
    def test_malformed_files(self):
        line = '# garage-preset: mode=stereo sub=none\n'
        for text in ('', '   \n', line, 'a: [1', line + 'a: [1', line + '- 1\n', line + 'a: 1\n', b'\xff\xfe\x00',
                     line + 'devices: {}\nfilters: {}\npipeline: []\n'):
            with self.subTest(text=text):
                self.assertEqual(run(self.write(text))[0], 2)

    def test_metadata(self):
        old = 'mode=2.1 sub=ported port_tuning_hz=28'
        for new in ('', 'mode=2.1', 'mode=2.1 sub=ported', 'mode=2.1 sub=ported port_tuning_hz=nan', 'mode=5.1 sub=sealed',
                    'mode=2.1 sub=none', 'mode=stereo sub=sealed', 'mode=2.1 sub=sealed port_tuning_hz=28',
                    'mode=2.1 mode=2.1 sub=sealed', old + ' extra=1'):
            with self.subTest(new):
                status, output = run(self.edited(PORTED, (old, new)))
                self.assertEqual(status, 2)
                self.assertIn('metadata:', output)

    def test_metadata_line_is_needed_once(self):
        line = '# garage-preset: mode=2.1 sub=sealed\n'
        self.assertEqual(run(self.edited(SEALED, (line, '')))[0], 2)
        self.assertEqual(run(self.edited(SEALED, (line, line * 2)))[0], 2)

    def test_missing_path_and_empty_directory(self):
        for path in (self.directory / 'none.yml', self.directory):
            status, output = run(path, '--json')
            report = json.loads(output)
            self.assertEqual((status, report['ok'], report['checked']), (2, False, 0))
            self.assertTrue(report['error'])

    def test_directory_with_one_unsafe_preset(self):
        self.write(text_of(SEALED), 'good.yaml')
        self.assertEqual(run(self.directory)[0], 0)
        self.write(text_of(SEALED).replace('gain: -4.0', 'gain: 4.0'), 'bad.yml')
        status, output = run(self.directory)
        self.assertEqual(status, 2)
        self.assertIn('1 of 2 presets pass', output)

    def test_input_is_not_changed(self):
        path = self.write(text_of(SEALED))
        run(path)
        self.assertEqual(path.read_text(encoding='utf-8'), text_of(SEALED))
        self.assertEqual(list(self.directory.iterdir()), [path])


class Command(TempCase):
    def command(self, *arguments):
        return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], cwd=self.directory,
                              capture_output=True, text=True, timeout=60)

    def test_table(self):
        result = self.command()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        for name in PRESETS:
            self.assertRegex(result.stdout, re.escape(name) + r' .* PASS\n')
        self.assertIn('6 of 6 presets pass', result.stdout)

    def test_unsafe_preset_exits_2(self):
        result = self.command(self.edited(SEALED, ('gain: -6.02', 'gain: 0')))
        self.assertEqual((result.returncode, result.stderr), (2, ''))
        self.assertIn('mono_sum:', result.stdout)

    def test_unknown_option_exits_2(self):
        self.assertEqual(self.command('--force').returncode, 2)

    def test_json_schema(self):
        report = json.loads(self.command('--json').stdout)
        self.assertEqual(set(report), {'schema_version', 'ok', 'applied', 'checked', 'passed', 'failed', 'error', 'presets'})
        self.assertEqual((report['schema_version'], report['ok'], report['applied'], report['checked'], report['passed'],
                          report['failed'], report['error']), (1, True, False, 6, 6, 0, None))
        for preset, name in zip(report['presets'], PRESETS, strict=True):
            self.assertEqual(set(preset), {'file', 'ok', 'mode', 'sub', 'port_tuning_hz', 'outputs', 'crossover_hz',
                                           'limiter_dbfs', 'max_delay_ms', 'peak_gain_db', 'linter', 'checks', 'problems'})
            self.assertEqual(preset['file'], 'examples/starter-presets/' + name)
            self.assertEqual(preset['linter'], {'verdict': 'pass', 'violations': [], 'warnings': []})
            self.assertEqual([check['name'] for check in preset['checks']], list(kit.CHECKS))

    def test_json_of_an_unsafe_preset(self):
        result = self.command('--json', self.edited(STEREO, ('q: 0.7\n', 'q: 2\n')))
        report = json.loads(result.stdout)
        self.assertEqual((result.returncode, report['ok'], report['failed']), (2, False, 1))
        self.assertTrue(any(text.startswith('shelf_q: ') for text in report['presets'][0]['problems']))


class Docs(unittest.TestCase):
    def test_links_resolve(self):
        links = load('docs_links_for_presets', ROOT / 'tests' / 'docs_links.py')
        for document in (GUIDE, README):
            text = document.read_text(encoding='utf-8')
            for line, target in links.links(text):
                with self.subTest(document=document.name, line=line, target=target):
                    self.assertIsNotNone(target)
                    if target.startswith(('http:', 'https:')):
                        continue
                    path, _, anchor = target.partition('#')
                    file = (document.parent / path).resolve() if path else document
                    self.assertTrue(file.exists())
                    if anchor:
                        self.assertIn(anchor, links.anchors(file.read_text(encoding='utf-8')))

    def test_every_preset_is_linked(self):
        for document in (GUIDE, README):
            for name in PRESETS:
                self.assertIn(name + ')', document.read_text(encoding='utf-8'))

    def test_guide_and_readme_link_each_other(self):
        self.assertIn('(../examples/starter-presets/README.md)', GUIDE.read_text(encoding='utf-8'))
        self.assertIn('(../../docs/PRESET_LIBRARY_AND_RECIPES.md)', README.read_text(encoding='utf-8'))

    def test_issues_and_pulls_but_no_discussions(self):
        text = GUIDE.read_text(encoding='utf-8')
        self.assertIn('/garage-audio/issues)', text)
        self.assertIn('/garage-audio/pulls)', text)
        self.assertNotIn('/discussions', text + README.read_text(encoding='utf-8'))

    def test_agent_tools_exist(self):
        section = GUIDE.read_text(encoding='utf-8').split('## Ask the agent')[1].split('## Contribute')[0]
        named = set(re.findall(r'`((?:dsp|audio|scene|playback)_[a-z_]+)`', section))
        sources = [ROOT / 'garage_audio' / 'capability_registry.py', *(ROOT / 'garage_audio' / 'ops_mcp').glob('*.py')]
        known = '\n'.join(path.read_text(encoding='utf-8') for path in sources)
        self.assertGreater(len(named), 10)
        self.assertEqual([name for name in sorted(named) if not re.search(rf"['\"]{name}['\"]", known)], [])

    def test_play_cap_is_documented(self):
        self.assertIn('240 minutes', GUIDE.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
