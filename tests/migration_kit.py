"""The migration audit kit: conversion, linting, command line and guide. Synthetic, standard library only."""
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
KIT = ROOT / 'examples/migration-kit'
SCRIPT, SAMPLES = KIT / 'migration_audit.py', KIT / 'sample_legacy_configs.json'
GUIDE = ROOT / 'docs/MIGRATION_AND_COMPARISON_GUIDE.md'
RUNNER = ROOT / 'scripts/run-synthetic-tests'
PRESETS = ('minidsp-2x4hd', 'wiim-10band', 'dcx2496-biamp', 'rew-cut-only')
BOOST, SHELF, TWEETER, DELAY, LIMITER = CODES = (
    'POSITIVE_PEQ_BOOST_CONVERTED', 'SHELF_Q_CLAMPED', 'TWEETER_HPF_RAISED_TO_800HZ',
    'NEGATIVE_SUB_DELAY_REVERSED_TO_NON_NEGATIVE', 'MISSING_LIMITER_ADDED')


def module(name):
    spec = importlib.util.spec_from_file_location(name, KIT / f'{name}.py')
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


audit = module('migration_audit')
migrate_peq = module('migrate_peq')                 # reads back the YAML style that both tools write
from garage_audio import agent_policy_engine as policy, audio_config, dsp_linter  # noqa: E402

DATA = json.loads(SAMPLES.read_text(encoding='utf-8'))['presets']
REPORTS = {name: audit.audit(name, DATA[name]) for name in PRESETS}


def band(gain, kind='peaking', freq=100, q=0.7):
    return {'type': kind, 'freq': freq, 'q': q, 'gain': gain}


def output(name='left', role='main', filters=(), **values):
    return {'name': name, 'role': role, 'input': 'left', 'filters': list(filters), 'limiter_dbfs': -1, **values}


def run(*outputs, mode='stereo'):
    return audit.audit('case', {'source': 'test', 'speaker_mode': mode, 'outputs': list(outputs)})


def codes(report):
    return [item['code'] for item in report['findings']]


def named(report, name):
    return next(item for item in report['outputs'] if item['name'] == name)


def gains(item):
    return [entry['gain'] for entry in item['filters']]


def cli(*args):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def quiet(*args):
    """main() in this process: (status, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = audit.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


class Samples(unittest.TestCase):
    def test_exactly_the_four_presets(self):
        self.assertEqual(tuple(DATA), PRESETS)

    def test_minidsp_has_the_boost_and_the_steep_shelf(self):
        filters = [item for out in DATA['minidsp-2x4hd']['outputs'] for item in out['filters']]
        self.assertIn(4.5, [item['gain'] for item in filters])
        self.assertIn(1.2, [item['q'] for item in filters if item['type'] != 'peaking'])

    def test_wiim_has_ten_bands_a_boost_and_no_limiter(self):
        for out in DATA['wiim-10band']['outputs']:
            self.assertEqual(len(out['filters']), 10)
            self.assertEqual(max(gains(out)), 3.0)
            self.assertIsNone(out['limiter_dbfs'])

    def test_dcx_has_the_low_tweeter_highpass_and_the_negative_delay(self):
        outputs = DATA['dcx2496-biamp']['outputs']
        self.assertEqual({out['highpass_hz'] for out in outputs if out['role'] == 'tweeter'}, {600})
        self.assertEqual([out['delay_ms'] for out in outputs if out['role'] == 'sub'], [-2.5])

    def test_rew_only_cuts(self):
        self.assertTrue(all(gain <= 0 for out in DATA['rew-cut-only']['outputs'] for gain in gains(out)))


class Findings(unittest.TestCase):
    def test_minidsp(self):
        self.assertEqual(set(codes(REPORTS['minidsp-2x4hd'])), {BOOST, SHELF})

    def test_wiim(self):
        self.assertEqual(set(codes(REPORTS['wiim-10band'])), {BOOST, LIMITER})

    def test_dcx(self):
        self.assertEqual(set(codes(REPORTS['dcx2496-biamp'])), {TWEETER, DELAY})

    def test_rew_is_clean(self):
        self.assertEqual(REPORTS['rew-cut-only']['findings'], [])
        self.assertEqual(REPORTS['rew-cut-only']['notes'], [])

    def test_rew_settings_are_unchanged(self):
        for old, new in zip(DATA['rew-cut-only']['outputs'], REPORTS['rew-cut-only']['outputs']):
            for key in ('filters', 'gain_db', 'delay_ms', 'highpass_hz', 'lowpass_hz', 'limiter_dbfs'):
                self.assertEqual(new[key], old[key])

    def test_samples_show_every_main_code(self):
        self.assertEqual({code for report in REPORTS.values() for code in codes(report)}, set(CODES))

    def test_finding_says_what_changed(self):
        item = next(item for item in REPORTS['minidsp-2x4hd']['findings'] if item['code'] == BOOST)
        self.assertEqual((item['output'], item['before'], item['after']), ('sub', 4.5, 0.0))


class Boosts(unittest.TestCase):
    def test_minidsp_sub(self):
        sub = named(REPORTS['minidsp-2x4hd'], 'sub')
        self.assertEqual(sub['headroom_db'], 4.5)
        self.assertEqual(sub['gain_db'], -6.5)              # -2.0 before
        self.assertEqual(gains(sub), [0.0, -10.5])          # 4.5 and -6.0 before

    def test_one_boost_moves_into_the_trim(self):
        left = run(output(filters=[band(4.5)]))['outputs'][0]
        self.assertEqual((left['gain_db'], gains(left)), (-4.5, [0.0]))

    def test_differences_between_filters_stay(self):
        for name in PRESETS:
            for old, new in zip(DATA[name]['outputs'], REPORTS[name]['outputs']):
                self.assertEqual([round(gain - gains(old)[0], 4) for gain in gains(old)],
                                 [round(gain - gains(new)[0], 4) for gain in gains(new)])

    def test_every_gain_is_at_most_zero(self):
        for report in REPORTS.values():
            for out in report['outputs']:
                self.assertLessEqual(max([out['gain_db'], *gains(out)]), 0.0)

    def test_only_the_highest_boost_counts(self):
        left = run(output(filters=[band(2), band(6), band(-3)]))['outputs'][0]
        self.assertEqual((left['gain_db'], gains(left)), (-6.0, [-4.0, 0.0, -9.0]))

    def test_cuts_alone_are_untouched(self):
        left = run(output(filters=[band(-2), band(-5)], gain_db=-1))['outputs'][0]
        self.assertEqual((left['gain_db'], gains(left)), (-1.0, [-2.0, -5.0]))

    def test_boosting_shelf_counts(self):
        report = run(output(filters=[band(3, 'lowshelf')]))
        self.assertEqual((codes(report), gains(report['outputs'][0])), ([BOOST], [0.0]))

    def test_outputs_are_converted_separately_with_a_note(self):
        report = run(output(filters=[band(3)]), output('right', filters=[band(-3)]))
        self.assertEqual([out['gain_db'] for out in report['outputs']], [-3.0, 0.0])
        self.assertTrue(any('balance' in note for note in report['notes']))

    def test_positive_output_gain_is_clamped(self):
        report = run(output(gain_db=3))
        self.assertEqual((codes(report), report['outputs'][0]['gain_db']), (['POSITIVE_OUTPUT_GAIN_CLAMPED'], 0.0))

    def test_positive_output_gain_with_boost(self):
        self.assertEqual(run(output(gain_db=3, filters=[band(4)]))['outputs'][0]['gain_db'], -4.0)

    def test_the_lost_bump_is_reported(self):
        report = run(output(filters=[band(4.5)]))
        self.assertEqual((report['outputs'][0]['curve_error_db'], report['outputs'][0]['curve_error_hz']), (-4.5, 100.0))
        self.assertTrue(any('tone changes' in note for note in report['notes']))

    def test_unchanged_curve_has_no_error(self):
        self.assertEqual(REPORTS['rew-cut-only']['outputs'][0]['curve_error_db'], 0.0)

    def test_no_negative_zero(self):
        self.assertNotRegex(json.dumps(REPORTS), r'-0\.0\b(?!\d)')


class Limits(unittest.TestCase):
    def test_constants_come_from_the_code(self):
        self.assertEqual(audit.SHELF_Q_MAX, audio_config.SHELF_LIMITS['q'][1])
        self.assertEqual(audit.LIMITER_DBFS, policy.LIMITER_DBFS)
        self.assertEqual(audit.TWEETER_HIGHPASS_MIN_HZ, policy.TWEETER_HIGHPASS_MIN_HZ)

    def test_shelf_q_of_both_kinds(self):
        report = run(output(filters=[band(-2, 'lowshelf', q=1.2), band(-2, 'highshelf', 5000, 0.8)]))
        self.assertEqual(codes(report), [SHELF, SHELF])
        self.assertEqual([item['q'] for item in report['outputs'][0]['filters']], [0.7071, 0.7071])

    def test_shelf_q_at_the_limit_stays(self):
        self.assertEqual(codes(run(output(filters=[band(-2, 'lowshelf', q=0.7071)]))), [])

    def test_peaking_q_is_not_clamped(self):
        report = run(output(filters=[band(-2, q=5)]))
        self.assertEqual((codes(report), report['outputs'][0]['filters'][0]['q']), ([], 5.0))

    def biamp(self, highpass, **sub):
        outputs = [output('woofer', 'woofer', lowpass_hz=2000), output('tweeter', 'tweeter', highpass_hz=highpass)]
        return run(*outputs, *([output('sub', 'sub', lowpass_hz=80, **sub)] if sub else []), mode='biamp')

    def test_tweeter_highpass_is_raised(self):
        for out in REPORTS['dcx2496-biamp']['outputs']:
            if out['role'] == 'tweeter':
                self.assertEqual(out['highpass_hz'], 800.0)

    def test_tweeter_highpass_is_added(self):
        report = self.biamp(None)
        self.assertEqual((codes(report), named(report, 'tweeter')['highpass_hz']), ([TWEETER], 800.0))
        self.assertEqual(report['lint']['verdict'], 'pass')

    def test_tweeter_highpass_boundaries(self):
        self.assertEqual(codes(self.biamp(799.9)), [TWEETER])
        self.assertEqual(codes(self.biamp(800)), [])
        self.assertEqual(named(self.biamp(2500), 'tweeter')['highpass_hz'], 2500.0)

    def test_crossover_gap_is_noted(self):
        self.assertTrue(any('leaves a gap' in note for note in REPORTS['dcx2496-biamp']['notes']))

    def test_limiter_is_added_everywhere(self):
        for out in REPORTS['wiim-10band']['outputs']:
            self.assertEqual(out['limiter_dbfs'], -1.0)

    def test_limiter_out_of_range(self):
        for before, after in ((0, -0.1), (-20, -12.0)):
            report = run(output(limiter_dbfs=before))
            self.assertEqual((codes(report), report['outputs'][0]['limiter_dbfs']), (['LIMITER_CLAMPED'], after))

    def test_limiter_at_the_limits_stays(self):
        for level in (-12.0, -0.1):
            self.assertEqual(codes(run(output(limiter_dbfs=level))), [])

    def ported(self, tuning, highpass=None):
        return run(output(), output('sub', 'sub', input='mono', lowpass_hz=80, highpass_hz=highpass, enclosure='ported',
                                    port_tuning_hz=tuning), mode='2.1')

    def test_subsonic_share(self):
        report = self.ported(32, 20)
        self.assertEqual((codes(report), named(report, 'sub')['highpass_hz']), (['SUBSONIC_HPF_RAISED'], 24.0))
        self.assertEqual(report['lint']['verdict'], 'pass')

    def test_subsonic_minimum(self):
        self.assertEqual(named(self.ported(20), 'sub')['highpass_hz'], 18.0)

    def test_subsonic_high_enough_stays(self):
        self.assertEqual(codes(self.ported(32, 24)), [])


class Delays(unittest.TestCase):
    def test_dcx_mains_wait_and_the_sub_does_not(self):
        for out in REPORTS['dcx2496-biamp']['outputs']:
            self.assertEqual(out['delay_ms'], 0.0 if out['role'] == 'sub' else 2.5)

    def pair(self, main, sub):
        return run(output(delay_ms=main), output('sub', 'sub', delay_ms=sub), mode='2.1')

    def test_existing_main_delay_is_kept(self):
        self.assertEqual([out['delay_ms'] for out in self.pair(1, -2.5)['outputs']], [3.5, 0.0])

    def test_positive_delays_stay(self):
        report = self.pair(1, 3)
        self.assertEqual(([out['delay_ms'] for out in report['outputs']], codes(report)), ([1.0, 3.0], []))

    def test_negative_main_delay_has_its_own_code(self):
        report = self.pair(-2, 0)
        self.assertEqual(codes(report), ['NEGATIVE_DELAY_REVERSED_TO_NON_NEGATIVE'])
        self.assertEqual([out['delay_ms'] for out in report['outputs']], [0.0, 2.0])

    def test_two_negative_subs_keep_their_difference(self):
        report = run(output(), output('a', 'sub', delay_ms=-3), output('b', 'sub', delay_ms=-1), mode='2.2')
        self.assertEqual([out['delay_ms'] for out in report['outputs']], [3.0, 0.0, 2.0])

    def test_too_long_is_clamped(self):
        report = self.pair(0, -25)
        self.assertEqual(codes(report), ['DELAY_CLAMPED_TO_20MS', DELAY])
        self.assertEqual([out['delay_ms'] for out in report['outputs']], [20.0, 0.0])

    def test_twenty_ms_is_allowed(self):
        self.assertEqual(codes(self.pair(20, 0)), [])


class Yaml(unittest.TestCase):
    def configs(self):
        for name, report in REPORTS.items():
            yield name, report, migrate_peq.from_yaml(audit.yaml_text(report))

    def test_text_reads_back_as_the_configuration(self):
        for name, report, config in self.configs():
            with self.subTest(name):
                self.assertEqual(config, report['camilladsp'])

    def test_linter_passes_the_emitted_text(self):
        for name, report, config in self.configs():
            with self.subTest(name):
                tweeters = [place for place, out in enumerate(report['outputs']) if out['role'] == 'tweeter']
                options = {'tweeter_channels': tweeters} if tweeters else {}
                lint = dsp_linter.lint_dsp_config(config, speaker_mode=report['speaker_mode'], **options)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_lint_result_is_in_the_report(self):
        for report in REPORTS.values():
            self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_limiter_is_last_on_every_output(self):
        for _, report, config in self.configs():
            steps = config['pipeline'][1:]
            self.assertEqual([step['channels'] for step in steps], [[place] for place in range(len(report['outputs']))])
            for step in steps:
                kinds = [config['filters'][name]['type'] for name in step['names']]
                self.assertEqual((kinds[-1], kinds.count('Limiter')), ('Limiter', 1))

    def test_mixer_comes_first_with_labels(self):
        for _, report, config in self.configs():
            self.assertEqual(config['pipeline'][0], {'type': 'Mixer', 'name': 'route'})
            self.assertEqual(config['mixers']['route']['labels'], [out['name'] for out in report['outputs']])

    def test_device_is_a_placeholder(self):
        for _, _, config in self.configs():
            for side in ('capture', 'playback'):
                self.assertEqual(config['devices'][side]['device'], 'hw:CARD=Device')

    def test_words_that_yaml_would_change_are_quoted(self):
        self.assertEqual([audit.scalar_text(word) for word in ('on', 'NO', 'left')], ['"on"', '"NO"', 'left'])


class CommandLine(unittest.TestCase):
    def write(self, value):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'legacy.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return str(path)

    def refused(self, *args, says=''):
        status, out, err = quiet(*args)
        self.assertEqual((status, out), (2, ''))
        self.assertIn(says, err)
        self.assertNotIn('Traceback', err)

    def bad_output(self, says, **changes):
        value = {'source': 'test', 'speaker_mode': 'stereo', 'outputs': [output(**changes)]}
        self.refused('--input', self.write({'presets': {'mine': value}}), says=says)

    def test_list(self):
        done = cli('--list')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], list(PRESETS))

    def test_text_report(self):
        for name in PRESETS:
            done = cli('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertIn('dsp_linter: PASS, 0 violations, 0 warnings', done.stdout)

    def test_json(self):
        for name in PRESETS:
            done = cli('--preset', name, '--json')
            self.assertEqual(done.returncode, 0)
            self.assertEqual(json.loads(done.stdout), REPORTS[name])

    def test_json_says_that_nothing_was_applied(self):
        for report in REPORTS.values():
            self.assertIs(report['applied'], False)
            self.assertIs(report['live_sound_changed'], False)

    def test_emit_yaml(self):
        for name in PRESETS:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(done.stdout, audit.yaml_text(REPORTS[name]))

    def test_same_output_twice(self):
        args = ('--preset', 'wiim-10band', '--json')
        self.assertEqual(quiet(*args), quiet(*args))

    def test_input_file(self):
        done = cli('--input', self.write({'presets': {'mine': DATA['wiim-10band']}}))
        self.assertEqual(done.returncode, 0)
        self.assertIn('Preset: mine', done.stdout)

    def test_input_with_several_presets(self):
        status, out, _ = quiet('--input', str(SAMPLES), '--json')
        self.assertEqual((status, [report['preset'] for report in json.loads(out)['reports']]), (0, list(PRESETS)))

    def test_input_and_preset(self):
        status, out, _ = quiet('--input', str(SAMPLES), '--preset', 'rew-cut-only', '--json')
        self.assertEqual((status, json.loads(out)['preset']), (0, 'rew-cut-only'))

    def test_yaml_of_several_presets_is_refused(self):
        self.refused('--input', str(SAMPLES), '--emit-yaml', says='needs one preset')

    def test_usage_errors(self):
        for args in ((), ('--nonsense',), ('--preset',), ('--json',), ('--list', '--json')):
            with self.subTest(args):
                self.refused(*args, says='usage')

    def test_errors_of_the_process(self):
        done = cli('--preset', 'nope')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn('unknown preset', done.stderr)

    def test_unreadable_files(self):
        self.refused('--input', str(KIT / 'missing.json'), says='cannot read')
        self.refused('--input', str(KIT), says='cannot read')

    def test_not_json(self):
        for text in ('', '{', '[' * 100_000):
            self.refused('--input', self.write(text), says='JSON')

    def test_wrong_shapes(self):
        for value in ([], {}, {'presets': {}}, {'presets': []}, {'presets': {'a': 1}}, {'presets': {'a': {}}}):
            with self.subTest(value):
                self.refused('--input', self.write(value))

    def test_duplicate_key(self):
        self.refused('--input', self.write('{"presets": {}, "presets": {}}'), says='twice')

    def test_nan(self):
        self.refused('--input', self.write('{"presets": NaN}'), says='NaN')

    def test_bad_numbers(self):
        for value in (True, '3', 1000, [1]):
            self.bad_output('gain must be a number', filters=[band(value)])

    def test_unknown_key_is_not_dropped(self):
        self.bad_output('unknown key', gian_db=3)

    def test_unknown_filter_type(self):
        self.bad_output('type must be one of', filters=[band(-1, 'notch')])

    def test_crossed_filters(self):
        self.bad_output('not below', highpass_hz=200, lowpass_hz=100)

    def test_tweeter_needs_biamp(self):
        self.bad_output('needs the role main', role='tweeter')

    def test_file_is_not_changed(self):
        value = copy.deepcopy(DATA['minidsp-2x4hd'])
        audit.audit('mine', value)
        self.assertEqual(value, DATA['minidsp-2x4hd'])

    def test_a_result_that_the_linter_refuses_is_no_success(self):
        original = audit.lint
        self.addCleanup(setattr, audit, 'lint', original)
        audit.lint = lambda *args: {'verdict': 'fail', 'violations': ['bad'], 'warnings': []}
        self.refused('--preset', 'rew-cut-only', '--emit-yaml', says='does not pass')


class Repository(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = GUIDE.read_text(encoding='utf-8')

    def test_only_standard_library_and_garage_audio(self):
        roots = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                roots |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                roots.add(node.module.split('.')[0])
        self.assertEqual(roots - set(sys.stdlib_module_names), {'garage_audio'})
        self.assertFalse(roots & {'socket', 'subprocess', 'urllib', 'http'})

    def test_guide_has_the_bounds(self):
        for text in ('0.7071', '800 Hz', '-12 to -0.1 dBFS', '0 to 20 ms', '-12 dBFS', '-20 dBFS', '240 min',
                     'max(18 Hz, 0.75 x Fb)'):
            with self.subTest(text):
                self.assertIn(text, self.guide)

    def test_guide_bounds_match_the_code(self):
        self.assertEqual((policy.LIMITER_DBFS, policy.TWEETER_HIGHPASS_MIN_HZ, policy.DELAY_MS), ((-12.0, -0.1), 800.0, (0.0, 20.0)))
        self.assertEqual((policy.SUBSONIC_MIN_HZ, policy.SUBSONIC_RATIO, policy.PLAY_CAP_MIN), (18.0, 0.75, 240.0))
        self.assertEqual((policy.SWEEP_CEILING_DBFS, policy.IDENTIFY_CEILING_DBFS, policy.MAX_GAIN_DB), (-12.0, -20.0, 0.0))

    def test_guide_links(self):
        for text in ('../examples/migration-kit/migration_audit.py', '../CONTRIBUTING.md',
                     'https://github.com/blankenshipz/garage-audio/issues'):
            self.assertIn(f'({text}', self.guide)

    def test_guide_links_resolve(self):
        for target in re.findall(r'\]\(([^)#]+)', self.guide):
            if not target.startswith('https://'):
                self.assertTrue((GUIDE.parent / target).exists(), target)

    def test_guide_has_the_real_output(self):
        blocks = re.findall(r'```text\n(.*?)```', self.guide, re.S)
        for args in (('--list',), ('--preset', 'minidsp-2x4hd'), ('--preset', 'dcx2496-biamp')):
            self.assertIn(quiet(*args)[1], blocks)

    def test_guide_names_every_main_code(self):
        for code in CODES:
            self.assertIn(code, self.guide)

    def test_guide_has_five_playbooks(self):
        self.assertEqual(re.findall(r'^### Playbook (\d)', self.guide, re.M), list('12345'))

    def test_no_link_to_the_disabled_forum(self):
        for path in (GUIDE, SCRIPT, SAMPLES, Path(__file__)):
            self.assertNotIn('/' + 'discussions', path.read_text(encoding='utf-8').lower())

    def test_no_literal_addresses(self):
        for path in (GUIDE, SCRIPT, SAMPLES):
            self.assertNotRegex(path.read_text(encoding='utf-8'), r'\b\d{1,3}(\.\d{1,3}){3}\b')

    def test_runner_has_this_file_last(self):
        block = re.search(r'^TESTS = \(\n(.*?)^\)', RUNNER.read_text(encoding='utf-8'), re.M | re.S)[1]
        self.assertEqual(block.rstrip().splitlines()[-1].strip(), "'migration_kit.py',")
        self.assertEqual(block.count("'migration_kit.py'"), 1)


if __name__ == '__main__':
    unittest.main()
