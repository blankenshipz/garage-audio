#!/usr/bin/env python3
"""Tests of lint_dsp_config.py. Offline and standard library only; only temporary files are written.

  python3 -m unittest examples/dsp-linter/test_dsp_lint.py -v
"""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import copy
import importlib.util
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT, SCRIPT = HERE.parents[1], HERE / 'lint_dsp_config.py'
SPEC = importlib.util.spec_from_file_location('lint_dsp_config', SCRIPT)
auditor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(auditor)
from garage_audio import dsp_linter  # noqa: E402  (the script made it importable)

PROFILES = ROOT / 'examples' / 'dsp-profiles'
SAFE, BIAMP, PORTED = 'safe-2p1-garage', 'biamp-tweeter-safe', 'ported-sub-safe'
# Preset: verdict, exit status, and the checks that are not passed or skipped.
EXPECTED = {
    SAFE: ('PASS', 0, set()), BIAMP: ('PASS', 0, set()), PORTED: ('PASS', 0, set()),
    'covered-boost-warn': ('WARN', 0, {'cut_only'}), 'positive-eq-boost-fail': ('FAIL', 1, {'cut_only'}),
    'missing-tweeter-hpf-fail': ('FAIL', 1, {'tweeter_highpass'}), 'missing-limiter-fail': ('FAIL', 1, {'limiter'}),
    'missing-subsonic-fail': ('FAIL', 1, {'subsonic_highpass'}),
    'negative-delay-fail': ('FAIL', 1, {'delays', 'cut_only'})}
KEYS = {'schema_version', 'source', 'applied', 'verdict', 'exit_code', 'overrides', 'report'}

SAFE_YAML = """\
# a comment before the document
---
devices:
  samplerate: 48000
  capture: {type: Alsa, channels: 1, device: "hw:CAPTURE_PLACEHOLDER", format: S32_LE}
  playback:
    type: Alsa
    channels: 1     # one speaker
    device: 'hw:PLAYBACK_PLACEHOLDER'
    format: S32_LE
filters:
  cut:
    type: Biquad
    parameters: {type: Peaking, freq: 1.0e+3, q: 2, gain: -3.5}
  limit:
    type: Limiter
    parameters:
      clip_limit: -0.5
      soft_clip: true
pipeline:
- type: Filter
  channels: [0]
  names:
    - cut
    - limit
...
"""
SAFE_CONFIG = {
    'devices': {
        'samplerate': 48000,
        'capture': {'type': 'Alsa', 'channels': 1, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
        'playback': {'type': 'Alsa', 'channels': 1, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
    'filters': {
        'cut': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 1000.0, 'q': 2, 'gain': -3.5}},
        'limit': {'type': 'Limiter', 'parameters': {'clip_limit': -0.5, 'soft_clip': True}}},
    'pipeline': [{'type': 'Filter', 'channels': [0], 'names': ['cut', 'limit']}]}


def changed(gain=None, clip=None):
    """SAFE_CONFIG with another gain or clip limit."""
    config = copy.deepcopy(SAFE_CONFIG)
    if gain is not None:
        config['filters']['cut']['parameters']['gain'] = gain
    if clip is not None:
        config['filters']['limit']['parameters']['clip_limit'] = clip
    return config


def tweeter(freq):
    """One tweeter behind a Butterworth high-pass."""
    config = copy.deepcopy(SAFE_CONFIG)
    config['filters']['cut'] = {'type': 'BiquadCombo',
                                'parameters': {'type': 'ButterworthHighpass', 'freq': freq, 'order': 4}}
    return config


def call(*arguments, stdin=None):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    source = types.SimpleNamespace(buffer=io.BytesIO(stdin or b''))
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, 'stdin', source):
        try:
            code = auditor.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, stdin=b'', cwd=ROOT):
    """The script as its own process; the output is bytes."""
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], input=stdin,
                          capture_output=True, cwd=cwd, timeout=60)


def run_all(commands):
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda arguments: run(*arguments), commands))


def strict(text):
    def refuse(name):
        raise AssertionError(f'{name} is not valid JSON')
    return json.loads(text, parse_constant=refuse)


class Case(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, name, content):
        path = self.folder / name
        if isinstance(content, dict):
            content = json.dumps(content)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def result(self, *arguments, verdict, stdin=None):
        """The JSON result, after the checks that hold for every result."""
        code, out, err = call(*arguments, '--json', stdin=stdin)
        self.assertEqual(err, '')
        result = strict(out)
        self.assertEqual(set(result), KEYS)
        self.assertEqual((result['verdict'], code), (verdict, 1 if verdict == 'FAIL' else 0), result['report'])
        self.assertEqual(result['exit_code'], code)
        self.assertEqual(result['report']['verdict'], verdict.lower())
        self.assertIs(result['applied'], False)
        return result

    def refused(self, *arguments, naming='', stdin=None):
        code, out, err = call(*arguments, stdin=stdin)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(naming, err)


class Presets(Case):
    def check(self, name):
        verdict, _, troubled = EXPECTED[name]
        result = self.result('--preset', name, verdict=verdict)
        self.assertEqual({item['name'] for item in result['report']['checks']
                          if item['status'] not in ('pass', 'skipped')}, troubled)
        self.assertEqual((result['source']['type'], result['source']['name']), ('preset', name))
        return result['report']

    def test_safe_2p1(self):
        self.assertEqual([item['highpass_hz'] for item in self.check(SAFE)['channels']], [80, 80, None])

    def test_biamp_tweeter_safe(self):
        report = self.check(BIAMP)
        self.assertEqual([item['role'] for item in report['channels']], ['tweeter', 'tweeter', None, None])
        self.assertEqual(report['channels'][0]['highpass_hz'], 2000)

    def test_ported_sub_safe(self):
        report = self.check(PORTED)
        self.assertEqual(report['channels'][2]['role'], 'ported_sub')
        self.assertGreaterEqual(report['channels'][2]['highpass_hz'], 0.65 * report['inputs']['port_tuning_hz'])

    def test_covered_boost(self):
        report = self.check('covered-boost-warn')
        self.assertEqual(report['violations'], [])
        self.assertAlmostEqual(report['channels'][0]['peak_gain_db'], -3, places=2)

    def test_positive_eq_boost(self):
        self.assertAlmostEqual(self.check('positive-eq-boost-fail')['channels'][0]['peak_gain_db'], 6, places=2)

    def test_missing_tweeter_highpass(self):
        self.assertEqual(len(self.check('missing-tweeter-hpf-fail')['violations']), 2)

    def test_missing_limiter(self):
        self.assertEqual(self.check('missing-limiter-fail')['violations'], ['Output 2 has no limiter.'])

    def test_missing_subsonic(self):
        self.assertIn('no subsonic high-pass', self.check('missing-subsonic-fail')['violations'][0])

    def test_negative_delay(self):
        self.assertIn('negative (-2 ms)', self.check('negative-delay-fail')['violations'][0])

    def test_every_preset_is_covered(self):
        self.assertEqual(set(auditor.PRESETS), set(EXPECTED))

    def test_verdicts_match_names_and_help(self):
        for name, (verdict, _, _) in EXPECTED.items():
            self.assertEqual(name.rsplit('-', 1)[-1].upper() if name.endswith(('-fail', '-warn')) else 'PASS', verdict)
            self.assertRegex(auditor.__doc__, rf'\* {name}( \(default\))?: {verdict}\.')

    def test_default_preset(self):
        self.assertEqual(self.result(verdict='PASS'), self.result('--preset', SAFE, verdict='PASS'))

    def test_devices_are_placeholders(self):
        for name, (_, config, _) in auditor.PRESETS.items():
            for side in ('capture', 'playback'):
                self.assertEqual(config['devices'][side]['device'], f'hw:{side.upper()}_PLACEHOLDER', name)

    def test_presets_are_plain_json(self):
        for name, (_, config, _) in auditor.PRESETS.items():
            self.assertEqual(json.loads(json.dumps(config)), config, name)

    def test_presets_do_not_change(self):
        before = copy.deepcopy(auditor.PRESETS)
        for name in before:
            call('--preset', name, '--max-gain-db', 1)
        self.assertEqual(auditor.PRESETS, before)


class Output(Case):
    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(auditor.PRESETS))
        self.assertEqual(out.count('(default)'), 1)

    def test_list_presets_json(self):
        listing = strict(call('--list-presets', '--json')[1])
        self.assertEqual((listing['default'], set(listing['presets'])), (SAFE, set(EXPECTED)))

    def test_text_agrees_with_json(self):
        for name, (verdict, code, _) in EXPECTED.items():
            got, out, err = call('--preset', name)
            self.assertEqual((got, err), (code, ''))
            self.assertIn(f'\nVerdict: {verdict}\n', out)
            report = self.result('--preset', name, verdict=verdict)['report']
            for text in (*report['violations'], *report['warnings'], *report['recommendations']):
                self.assertIn(text, out)
            for item in report['checks']:
                self.assertRegex(out, rf"(?m)^  {item['status']} +{item['name']}\b")

    def test_text_has_source_outputs_and_safety_rule(self):
        out = call('--preset', PORTED)[1]
        self.assertTrue(out.startswith(f'DSP Config Audit: preset {PORTED}\n'))
        self.assertIn('Output 2 (sub): peak', out)
        self.assertTrue(out.endswith(dsp_linter.SAFETY_RULE + '\n'))

    def test_text_is_that_of_the_linter(self):
        report = self.result('--preset', 'covered-boost-warn', verdict='WARN')['report']
        self.assertIn(dsp_linter.format_report('check', report), call('--preset', 'covered-boost-warn')[1])

    def test_json_schema(self):
        result = self.result('--preset', SAFE, verdict='PASS')
        self.assertEqual(result['schema_version'], 1)
        self.assertEqual(set(result['source']), {'type', 'name', 'format', 'description'})
        self.assertLessEqual({'checks', 'violations', 'warnings', 'recommendations', 'channels', 'inputs'},
                             set(result['report']))
        self.assertEqual([item['name'] for item in result['report']['checks']], list(dsp_linter.CHECKS))

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for flag, _ in auditor.OPTIONS.values():
            self.assertIn(flag, out)
        self.assertIn('Exit status', out)


class Files(Case):
    def test_safe_json(self):
        source = self.result('--config', self.file('a.json', SAFE_CONFIG), verdict='PASS')['source']
        self.assertEqual((source['type'], source['format']), ('file', 'json'))

    def test_unsafe_json(self):
        self.result('--config', self.file('a.json', changed(gain=6)), verdict='FAIL')

    def test_safe_yaml(self):
        source = self.result('--config', self.file('a.yml', SAFE_YAML), verdict='PASS')['source']
        self.assertEqual(source['format'], 'yaml')

    def test_unsafe_yaml(self):
        path = self.file('a.yaml', SAFE_YAML.replace('gain: -3.5', 'gain: 3.5'))
        self.result('--config', path, verdict='FAIL')

    def test_yaml_and_json_give_the_same_report(self):
        self.assertEqual(auditor.parse_yaml(SAFE_YAML), SAFE_CONFIG)
        reports = [self.result('--config', self.file(name, content), verdict='PASS')['report']
                   for name, content in (('a.yml', SAFE_YAML), ('a.json', SAFE_CONFIG))]
        self.assertEqual(*reports)

    def test_json_inside_a_yaml_file(self):
        for name, (_, config, _) in auditor.PRESETS.items():
            for indent in (None, 2):
                self.assertEqual(auditor.parse_yaml(json.dumps(config, indent=indent)), config, name)

    def test_unknown_extension(self):
        self.assertEqual(self.result('--config', self.file('a.conf', SAFE_YAML), verdict='PASS')['source']['format'],
                         'yaml')
        self.assertEqual(self.result('--config', self.file('b.conf', SAFE_CONFIG), verdict='PASS')['source']['format'],
                         'json')

    def test_extension_in_capitals(self):
        self.refused('--config', self.file('a.JSON', SAFE_YAML), naming='not valid JSON')

    def test_byte_order_mark_and_windows_line_ends(self):
        content = b'\xef\xbb\xbf' + SAFE_YAML.replace('\n', '\r\n').encode()
        self.result('--config', self.file('a.yml', content), verdict='PASS')

    def test_wrapped_configuration(self):
        self.result('--config', self.file('a.json', {'config': SAFE_CONFIG}), verdict='PASS')

    def test_stdin_json(self):
        result = self.result('--config', '-', verdict='PASS', stdin=json.dumps(SAFE_CONFIG).encode())
        self.assertEqual((result['source']['type'], result['source']['format']), ('stdin', 'json'))

    def test_stdin_yaml(self):
        self.assertEqual(self.result('--config', '-', verdict='PASS', stdin=SAFE_YAML.encode())['source']['format'],
                         'yaml')

    def test_stdin_refused(self):
        for content in (b'', b'[', b'\xff\xfe', b'- 1', b' ' * (auditor.MAX_INPUT_BYTES + 1)):
            self.refused('--config', '-', stdin=content, naming='standard input')

    def test_missing_file(self):
        self.refused('--config', self.folder / 'none.yml', naming='No such file')

    def test_directory(self):
        self.refused('--config', self.folder, naming='directory')

    def test_unreadable_file(self):
        with mock.patch('builtins.open', side_effect=PermissionError(13, 'Permission denied')):
            self.refused('--config', 'a.yml', naming='Permission denied')

    def test_path_with_control_characters_stays_on_one_line(self):
        self.refused('--config', 'a\nb.yml')
        self.refused('--config', 'a\0b.yml')

    def test_empty_files(self):
        for name in ('a.json', 'a.yml', 'a'):
            for content in ('', ' \n\n'):
                self.refused('--config', self.file(name, content), naming='empty')
        for content in ('# only a comment\n', '---\n', '---\n...\n'):
            self.refused('--config', self.file('a.yml', content), naming='no content')

    def test_not_a_mapping(self):
        for name, content in (('a.json', '[1]'), ('a.json', 'null'), ('a.yml', '- 1\n'), ('a.yml', 'text\n')):
            self.refused('--config', self.file(name, content), naming='must be a mapping')

    def test_invalid_json(self):
        for content in ('{', '{"a": 1,}', '{"a": NaN}', '{"a": 1} x', '[' * 100_000):
            self.refused('--config', self.file('a.json', content), naming='not valid JSON')

    def test_json_with_a_key_twice(self):
        self.refused('--config', self.file('a.json', '{"a": 1, "a": 2}'), naming='twice')
        self.refused('--config', self.file('a', '{"a": 1, "a": 2}'), naming='twice')

    def test_size_limit(self):
        limit, text = auditor.MAX_INPUT_BYTES, json.dumps(SAFE_CONFIG)
        self.assertEqual(limit, 1024 * 1024)
        self.result('--config', self.file('a.json', text.ljust(limit)), verdict='PASS')
        self.refused('--config', self.file('a.json', text.ljust(limit + 1)), naming='larger than')

    def test_not_utf8(self):
        self.refused('--config', self.file('a.yml', b'a: \xff\n'), naming='UTF-8')

    def test_empty_mapping_fails_the_audit(self):
        self.result('--config', self.file('a.json', '{}'), verdict='FAIL')

    def test_files_are_not_changed(self):
        path = self.file('a.yml', SAFE_YAML)
        call('--config', path)
        self.assertEqual((path.read_text(), list(self.folder.iterdir())), (SAFE_YAML, [path]))


class StarterProfiles(Case):
    DUAL_SUB = PROFILES / 'active-biamp-dual-sub.yml'
    OPTIONS = ('--speaker-mode', 'biamp', '--tweeter-channel', 'tweeter_left', '--tweeter-channel', 1,
               '--ported-sub-channel', 'sub_1', '--ported-sub-channel', 'sub_2')

    def test_all_profiles_pass(self):
        paths = sorted(PROFILES.glob('*.yml'))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            self.result('--config', path, verdict='PASS')

    def test_biamp_dual_sub_with_options(self):
        report = self.result('--config', self.DUAL_SUB, *self.OPTIONS, '--port-tuning-hz', 28, verdict='PASS')['report']
        self.assertEqual([item['role'] for item in report['channels']],
                         ['tweeter', 'tweeter', None, None, 'ported_sub', 'ported_sub'])
        self.assertNotIn('skipped', [item['status'] for item in report['checks']])

    def test_biamp_dual_sub_with_a_higher_port_tuning(self):
        self.result('--config', self.DUAL_SUB, *self.OPTIONS, '--port-tuning-hz', 60, verdict='FAIL')

    def test_profile_content(self):
        config = auditor.parse_yaml((PROFILES / '21-bookshelf-sealed-sub.yml').read_text())
        self.assertEqual(config['mixers']['stereo_to_2_1'], {
            'channels': {'in': 2, 'out': 3}, 'labels': ['bookshelf_left', 'bookshelf_right', 'sub'],
            'mapping': [{'dest': 0, 'sources': [{'channel': 0, 'gain': 0}]},
                        {'dest': 1, 'sources': [{'channel': 1, 'gain': 0}]},
                        {'dest': 2, 'sources': [{'channel': 0, 'gain': -6.02}, {'channel': 1, 'gain': -6.02}]}]})
        self.assertEqual(config['devices']['playback'], {
            'type': 'Alsa', 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'})
        self.assertEqual(config['pipeline'][0], {'type': 'Mixer', 'name': 'stereo_to_2_1'})


class Yaml(Case):
    def same(self, text, expected):
        """Equal in type too: True is not 1, and 1.0 is not 1."""
        self.assertEqual(repr(auditor.parse_yaml(text)), repr(expected), text)

    def bad(self, text, naming=''):
        with self.assertRaises(auditor.InputError, msg=text) as caught:
            auditor.parse_yaml(text)
        self.assertIn(naming, str(caught.exception), text)
        self.refused('--config', self.file('bad.yml', text), naming=naming)

    def test_flow_collections(self):
        self.same('a: {channel: 0, gain: -6.02}\nb: [0, 1]\nc: []\nd: {}\n',
                  {'a': {'channel': 0, 'gain': -6.02}, 'b': [0, 1], 'c': [], 'd': {}})
        self.same('a: [{b: [1, {c: x y}]}, [2], ]\n', {'a': [{'b': [1, {'c': 'x y'}]}, [2]]})
        self.same('a: {"b":1, c: , d: hw:0}', {'a': {'b': 1, 'c': None, 'd': 'hw:0'}})

    def test_flow_over_several_lines(self):
        self.same('a: [0,   # first\n    1,\n\n  # more\n  2\n  ]  # end\nb: {\n  c: 1\n}\n',
                  {'a': [0, 1, 2], 'b': {'c': 1}})

    def test_flow_errors(self):
        for text in ('a: [1', 'a: [1 2', 'a: [1}', 'a: {b}', 'a: {b:1}', 'a: [1] x', 'a: [,]', 'a: [1,,2]',
                     'a: [b: 1]', 'a: [1]# x', 'a: [1,\n---\n2]', 'a: {b: 1, b: 2}', 'a: [-]', 'a: ]'):
            self.bad(text)

    def test_quotes(self):
        self.same("a: 'it''s'\nb: \"x\\ty\\u00e9\\\"\"\nc: '1'\nd: \"true\"\n'e f': ''\n\"g: h\": 1\n",
                  {'a': "it's", 'b': 'x\ty\u00e9"', 'c': '1', 'd': 'true', 'e f': '', 'g: h': 1})
        self.same("a: 'x # y: z'  # comment\n", {'a': 'x # y: z'})

    def test_quote_errors(self):
        for text in ("a: 'x", 'a: "x', 'a: "x\n  y"', 'a: "x" y', 'a: "\\q"', 'a: "\\ud800"', 'a: "\\x1"'):
            self.bad(text)

    def test_comments(self):
        self.same('# one\na: 1 # two\n    # three\nb: x#y\nc:   # four\n  d: 2\n\t# five\n',
                  {'a': 1, 'b': 'x#y', 'c': {'d': 2}})

    def test_booleans_and_null(self):
        self.same('a: true\nb: False\nc: null\nd: ~\ne:\nf: TRUE\n',
                  {'a': True, 'b': False, 'c': None, 'd': None, 'e': None, 'f': True})

    def test_words_of_old_yaml_are_text(self):
        self.same('a: [yes, no, on, off, y]\n', {'a': ['yes', 'no', 'on', 'off', 'y']})

    def test_numbers(self):
        self.same('a: [0, -5, +5, 1.5, -.5, 2., 1e3, -1.5E-2]\n', {'a': [0, -5, 5, 1.5, -0.5, 2.0, 1000.0, -0.015]})
        self.same('a: [.inf, -.inf]\n', {'a': [math.inf, -math.inf]})
        self.same('a: [1.2.3, 010, 1_000, 48k, "5"]\n', {'a': ['1.2.3', '010', '1_000', '48k', '5']})

    def test_number_errors(self):
        self.bad('a: 0x10', 'hexadecimal')
        self.bad('a: ' + '9' * 5000, 'too long')

    def test_plain_text(self):
        self.same('a: hw:Loopback,1\nb: two words\nc: a, b [c]\nd: -x\n',
                  {'a': 'hw:Loopback,1', 'b': 'two words', 'c': 'a, b [c]', 'd': '-x'})

    def test_nested_sequences(self):
        self.same('- - 1\n  - 2\n-\n  - 3\n- a: 1\n  b:\n  - 4\n  c: 5\n-\n', [[1, 2], [3], {'a': 1, 'b': [4], 'c': 5},
                                                                             None])

    def test_sequence_as_far_left_as_its_key(self):
        self.same('a:\n- 1\n- 2\nb: 3\n', {'a': [1, 2], 'b': 3})

    def test_keys_are_text(self):
        self.same('1: a\ntrue: b\nc d: e\n', {'1': 'a', 'true': 'b', 'c d': 'e'})

    def test_document_markers(self):
        for text in ('---\na: 1\n', 'a: 1\n...\n', '--- # x\na: 1\n... # y\n# z\n', '\n# x\n---\n\na: 1'):
            self.same(text, {'a': 1})

    def test_several_documents(self):
        for text in ('a: 1\n---\nb: 2\n', '---\n---\na: 1\n', 'a: 1\n...\nb: 2\n', 'a:\n  b: 1\n---\n'):
            self.bad(text, 'several documents')

    def test_unicode_line_breaks_are_refused(self):
        # CamillaDSP's loader ends a line at U+0085, U+2028 and U+2029, so a comment can hide a step from this reader.
        base = ("filters:\n  boost: {type: Gain, parameters: {gain: 20}}\n  lim: {type: Limiter, parameters: "
                "{clip_limit: -0.5}}\npipeline:\n  - {type: Filter, channels: [0, 1], names: [lim]}\n")
        for line_break in ('\x85', '\u2028', '\u2029'):
            hidden = ('  # tuned' + line_break + '  - type: Filter' + line_break + '    channels: [0, 1]'
                      + line_break + '    names: [boost]\n')
            self.bad(base + hidden, 'control character')
        self.bad('devices: {capture: {device: "hw:0\u2028"}}\n', 'control character')

    def test_explicit_keys_in_flow_collections(self):
        # In {...} and [...] a '?' starts an explicit key for CamillaDSP, whatever follows it: {?scale: linear}.
        for text in ('a: {gain: -10, ?scale: linear}\n', 'a: {?clip_limit: 20, soft_clip: false}\n',
                     'a: {?scale : linear}\n', 'a: [0, ?1]\n'):
            self.bad(text, "'?' is not allowed here")
        # Quoted, or outside a flow collection, '?' is ordinary text, as it is for CamillaDSP.
        self.same('a: {"?scale": linear}\nd:\n  ?scale: linear\ne: ?f\n',
                  {'a': {'?scale': 'linear'}, 'd': {'?scale': 'linear'}, 'e': '?f'})

    def test_anchors_aliases_and_merge_keys(self):
        self.bad('a: &x 1\n', 'anchors')
        self.bad('a: &x\n  b: 1\n', 'anchors')
        self.bad('a: *x\n', 'aliases')
        self.bad('a: [*x]\n', 'aliases')
        self.bad('<<: {a: 1}\n', 'merge keys')

    def test_tags_and_directives(self):
        self.bad('a: !!float 1\n', 'tags')
        self.bad('a: {b: !x 1}\n', 'tags')
        self.bad('%YAML 1.2\n---\na: 1\n', 'directives')

    def test_block_text(self):
        self.bad('a: |\n  b\n', 'block text')
        self.bad('a: >-\n  b\n', 'block text')

    def test_tabs_in_the_indentation(self):
        for text in ('a:\n\tb: 1\n', 'a:\n  \tb: 1\n', 'a:\n  -\tb: 1\n'):
            self.bad(text, 'tab')

    def test_tabs_between_words_are_blanks(self):
        self.same('a:\t1\t# x\nb: [1,\t2]\n', {'a': 1, 'b': [1, 2]})

    def test_indentation_errors(self):
        for text in ('a: 1\n  b: 2\n', 'a:\n    b: 1\n  c: 2\n', '  a: 1\nb: 2\n', 'a: x\n  y\n', '- 1\na: 1\n',
                     'a: 1\n- 2\n', '- a: 1\n   b: 2\n'):
            self.bad(text, 'line ')

    def test_other_errors(self):
        for text in ('a: b: c\n', 'a\nb: 1\n', 'a: - 1\n', '? a\n: 1\n', 'a: @x\n', 'a: `x\n', 'a:1\nb: 2\n',
                     'a: \x07\n'):
            self.bad(text)

    def test_key_given_twice(self):
        self.bad('a: 1\nb: 2\na: 3\n', "line 3: the key 'a' is given twice")

    def test_depth_limit(self):
        for text in ('a: ' + '[' * 5000, '- ' * 5000 + '1', '\n'.join(' ' * n + 'a:' for n in range(500))):
            self.bad(text, 'levels')


class Options(Case):
    def test_invalid_values(self):
        for flag, *values in (('--sample-rate', 'x', 7999, 48000.5, 'nan'), ('--speaker-mode', '5.1', ''),
                              ('--tweeter-channel', '', 64), ('--tweeter-hpf-floor', 799.9, 20001, 'inf'),
                              ('--port-tuning-hz', 4, 201, 'x'), ('--max-gain-db', 12.1, -61, 'nan')):
            for value in values:
                self.refused(flag, value, naming=flag)

    def test_ported_sub_needs_a_tuning(self):
        self.refused('--ported-sub-channel', 2, naming='--port-tuning-hz')
        self.refused('--ported-sub-channel', '', '--port-tuning-hz', 30, naming='--ported-sub-channel')

    def test_channel_with_two_roles(self):
        self.refused('--tweeter-channel', 0, '--ported-sub-channel', 0, '--port-tuning-hz', 30,
                     naming='--ported-sub-channel')

    def test_preset_with_config(self):
        self.refused('--preset', SAFE, '--config', self.file('a.json', SAFE_CONFIG), naming='not allowed with')

    def test_unknown_preset_and_options(self):
        self.refused('--preset', 'none', naming='none')
        self.refused('--presets', SAFE)
        self.refused('a.json')
        self.refused('--config')

    def test_overrides_of_a_preset(self):
        result = self.result('--preset', BIAMP, '--tweeter-hpf-floor', 2500, verdict='FAIL')
        self.assertEqual(result['overrides'], {'tweeter_hpf_floor_hz': 2500})
        self.assertEqual(result['report']['inputs']['tweeter_channels'], ['tweeter_left', 'tweeter_right'])
        self.result('--preset', PORTED, '--port-tuning-hz', 40, verdict='FAIL')
        self.result('--preset', 'positive-eq-boost-fail', '--max-gain-db', 6, verdict='PASS')

    def test_channels_replace_those_of_a_preset(self):
        result = self.result('--preset', BIAMP, '--tweeter-channel', 0, '--tweeter-channel', 'woofer_left',
                             verdict='FAIL')
        self.assertEqual(result['report']['inputs']['tweeter_channels'], [0, 'woofer_left'])

    def test_unrouted_channel_fails(self):
        self.result('--preset', SAFE, '--tweeter-channel', 9, verdict='FAIL')

    def test_sample_rate_is_for_a_file_without_one(self):
        config = copy.deepcopy(SAFE_CONFIG)
        path = self.file('a.json', config)
        report = self.result('--config', path, '--sample-rate', 96000, verdict='PASS')['report']
        self.assertEqual((report['sample_rate_hz'], report['sample_rate_source']), (48000, 'config'))
        del config['devices']['samplerate']
        report = self.result('--config', self.file('b.json', config), '--sample-rate', 96000, verdict='PASS')['report']
        self.assertEqual((report['sample_rate_hz'], report['sample_rate_source']), (96000, 'option'))


class Boundaries(Case):
    def test_limiter_at_zero(self):
        self.result('--config', self.file('a.json', changed(clip=0)), verdict='PASS')

    def test_limiter_above_zero(self):
        self.result('--config', self.file('a.json', changed(clip=0.1)), verdict='FAIL')

    def test_tweeter_highpass_at_the_floor(self):
        path = self.file('a.json', tweeter(800))
        self.result('--config', path, '--tweeter-channel', 0, verdict='PASS')

    def test_tweeter_highpass_below_the_floor(self):
        path = self.file('a.json', tweeter(799))
        self.result('--config', path, '--tweeter-channel', 0, verdict='FAIL')

    def test_boost_of_about_zero(self):
        for gain, verdict in ((0, 'PASS'), (0.009, 'PASS'), (0.02, 'FAIL')):
            self.result('--config', self.file('a.json', changed(gain=gain)), verdict=verdict)

    def test_subsonic_highpass_at_the_floor(self):
        # 26 Hz is 0.65 times 40 Hz.
        for tuning, verdict in ((40, 'PASS'), (40.1, 'FAIL')):
            self.result('--config', self.file('a.json', tweeter(26)), '--ported-sub-channel', 0,
                        '--port-tuning-hz', tuning, verdict=verdict)

    def test_biamp_without_named_tweeters_warns(self):
        config = auditor.PRESETS[BIAMP][1]
        self.result('--config', self.file('a.json', config), '--speaker-mode', 'biamp', verdict='WARN')


class Integration(Case):
    def test_presets_equal_the_linter(self):
        for name, (_, config, options) in auditor.PRESETS.items():
            direct = dsp_linter.lint_dsp_config(config, **options)
            self.assertEqual(self.result('--preset', name, verdict=EXPECTED[name][0])['report'], direct, name)

    def test_file_with_every_option_equals_the_linter(self):
        config = auditor.PRESETS[PORTED][1]
        direct = dsp_linter.lint_dsp_config(
            config, sample_rate_hz=44100, speaker_mode='2.2', tweeter_channels=[0, 'main_right'],
            tweeter_hpf_floor_hz=900, ported_sub_channels=['sub'], port_tuning_hz=32.5, max_gain_db=-0.5)
        result = self.result(
            '--config', self.file('a.json', config), '--sample-rate', 44100, '--speaker-mode', '2.2',
            '--tweeter-channel', 0, '--tweeter-channel', 'main_right', '--tweeter-hpf-floor', 900,
            '--ported-sub-channel', 'sub', '--port-tuning-hz', 32.5, '--max-gain-db', -0.5, verdict='FAIL')
        self.assertEqual(result['report'], direct)

    def test_the_verdict_comes_from_the_linter(self):
        report = {**dsp_linter.lint_dsp_config(SAFE_CONFIG), 'verdict': 'fail'}
        with mock.patch.object(dsp_linter, 'lint_dsp_config', return_value=report) as linter:
            self.result('--config', self.file('a.json', SAFE_CONFIG), '--max-gain-db', -1, verdict='FAIL')
        linter.assert_called_once_with(SAFE_CONFIG, max_gain_db=-1.0)


class Process(Case):
    def test_presets(self):
        done = run_all([('--preset', name) for name in EXPECTED])
        for (name, (verdict, code, _)), process in zip(EXPECTED.items(), done):
            self.assertEqual((process.returncode, process.stderr), (code, b''), name)
            self.assertIn(f'Verdict: {verdict}', process.stdout.decode())

    def test_refusals(self):
        done = run_all([('--preset', 'none'), ('--config', self.folder / 'none.yml'), ('--config', self.folder),
                        ('--config', self.file('a.yml', 'a: &x 1\n')), ('--config', '-'),
                        ('--tweeter-hpf-floor', 700), ('--preset', SAFE, '--config', 'a.yml')])
        for process in done:
            self.assertEqual((process.returncode, process.stdout), (2, b''), process.args)
            self.assertRegex(process.stderr.decode(), r'\Aerror: [^\n]+\n\Z')

    def test_stdin_from_another_directory(self):
        process = run('--config', '-', '--json', stdin=SAFE_YAML.encode(), cwd=self.folder)
        self.assertEqual((process.returncode, process.stderr), (0, b''))
        self.assertEqual(strict(process.stdout)['verdict'], 'PASS')
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
