"""The DSP migrator: YAML and JSON reader, semantic diff, safety gate, cutover plan, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Many cases stand in tables;
``cases`` makes a test of its own out of every row. Run it with PYTHONPATH=. python3 -B tests/dsp_migrator.py.
"""
import ast
import contextlib
import copy
import dataclasses
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config
from garage_audio import dsp_migrator as dm

MODULE = ROOT / 'garage_audio/dsp_migrator.py'
NAN, INF = math.nan, math.inf
EXPECTED = {
    'room-eq-cut-update': ('PASS', []), 'sub-delay-refinement': ('PASS', []),
    'sample-rate-switch': ('WARN', ['SAMPLERATE_CHANGE_NO_RESAMPLER']),
    'crossover-slope-lr4-to-lr2': ('WARN', ['CROSSOVER_SLOPE_CHANGE']),
    'positive-eq-boost': ('FAIL', ['POSITIVE_GAIN_VIOLATION']), 'limiter-removed': ('FAIL', ['LIMITER_REMOVED']),
    'tweeter-hpf-lowered': ('FAIL', ['TWEETER_HPF_TOO_LOW']),
    'negative-delay-and-subsonic-missing': ('FAIL', ['SUBSONIC_HPF_MISSING', 'DELAY_OUT_OF_BOUNDS'])}
FORWARD = ['snapshot_current_sha256', 'mute_outputs', 'write_candidate_atomic', 'camilladsp_check',
           'reload_and_zero_check', 'unmute_ramp']
ROLLBACK = ['mute_outputs', 'restore_snapshot_atomic', 'camilladsp_check', 'reload_and_zero_check', 'unmute_ramp']


def cases(rows):
    """Class decorator: one test method for each row (name, *arguments) of a method called check_..."""
    def decorate(cls):
        for name, *arguments in rows:
            check = getattr(cls, 'check')
            method = 'test_' + re.sub(r'\W+', '_', name)
            if hasattr(cls, method):
                raise AssertionError(f'{cls.__name__}.{method} is there twice')
            setattr(cls, method, lambda self, check=check, arguments=arguments: check(self, *arguments))
        return cls
    return decorate


def biquad(kind, **values):
    return {'type': 'Biquad', 'parameters': {'type': kind, **values}}


def combo(kind, freq, order=4):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def gain(value, **values):
    return {'type': 'Gain', 'parameters': {'gain': value, **values}}


def delay(value, unit='ms'):
    return {'type': 'Delay', 'parameters': {'delay': value, 'unit': unit}}


def limiter(value=-1.0):
    return {'type': 'Limiter', 'parameters': {'clip_limit': value}}


def step(channels, *names, **values):
    return {'type': 'Filter', 'channels': channels, 'names': list(names), **values}


def stereo(filters=None, names=(), **devices):
    """Two channels without a mixer; every filter in names and then the limiter are on both."""
    return {'devices': {'samplerate': 48000, 'chunksize': 1024, 'capture': {'type': 'File', 'channels': 2},
                        'playback': {'type': 'File', 'channels': 2}, **devices},
            'filters': {**(filters or {}), 'lim': limiter()}, 'pipeline': [step([0, 1], *names, 'lim')]}


def full():
    """The base configuration of the presets: outputs 0 and 1 tweeters, 2 and 3 woofers, 4 a ported subwoofer."""
    return dm.get_preset('room-eq-cut-update')['before']


def unlabelled():
    config = full()
    del config['mixers']['route']['labels']
    return config


def edge(config, dest, index=0):
    return config['mixers']['route']['mapping'][dest]['sources'][index]


def codes(before, after, **metadata):
    return dm.evaluate_migration(before, after, metadata).codes()


def with_filter(name, spec):
    """stereo() without and with a filter, both active."""
    return stereo({name: spec}, [name])


class Case(unittest.TestCase):
    maxDiff = None

    def refuses(self, text, function, *arguments, **values):
        with self.assertRaises(dm.DspMigratorError) as caught:
            function(*arguments, **values)
        self.assertRegex(str(caught.exception), text)


# --- presets ----------------------------------------------------------------------------------------------------------

class PresetChecks:
    """Everything that holds for every preset; PresetTests makes a test of each pair."""

    def verdict(self, name, preset, report):
        self.assertEqual(report.verdict, EXPECTED[name][0])
        self.assertEqual(preset['expected_verdict'], EXPECTED[name][0])

    def finding_codes(self, name, preset, report):
        self.assertEqual(sorted(report.codes()), sorted(EXPECTED[name][1]))
        self.assertEqual(sorted(preset['expected_codes']), sorted(EXPECTED[name][1]))

    def nothing_is_applied(self, name, preset, report):
        plain = report.to_dict()
        self.assertIs(plain['applied'], False)
        self.assertIs(plain['live_sound_changed'], False)

    def forward_steps(self, name, preset, report):
        steps = report.cutover_plan['steps']
        self.assertEqual([item['action'] for item in steps], FORWARD)
        self.assertEqual([item['step'] for item in steps], [1, 2, 3, 4, 5, 6])
        self.assertEqual(steps[0]['expected_sha256'], report.before_sha256)
        self.assertEqual(steps[2]['expected_sha256'], report.after_sha256)
        self.assertEqual(steps[1]['outputs'], [0, 1, 2, 3, 4])

    def rollback_steps(self, name, preset, report):
        steps = report.cutover_plan['rollback']
        self.assertEqual([item['action'] for item in steps], ROLLBACK)
        self.assertEqual(steps[1]['replaces_sha256'], report.after_sha256)
        self.assertEqual({item['expected_sha256'] for item in steps[1:4]}, {report.before_sha256})

    def blocked(self, name, preset, report):
        blocked = EXPECTED[name][0] == 'FAIL'
        plan = report.cutover_plan
        self.assertEqual((report.blocked, plan['blocked'], plan['allowed']), (blocked, blocked, not blocked))

    def hashes(self, name, preset, report):
        for side, value in (('before', report.before_sha256), ('after', report.after_sha256)):
            text = json.dumps(preset[side], sort_keys=True, separators=(',', ':'))
            self.assertEqual(value, hashlib.sha256(text.encode()).hexdigest())
        self.assertNotEqual(report.before_sha256, report.after_sha256)

    def plain_json(self, name, preset, report):
        plain = report.to_dict()
        self.assertEqual(json.loads(json.dumps(plain, allow_nan=False)), plain)
        self.assertLessEqual({'applied', 'live_sound_changed', 'verdict', 'blocked', 'before_sha256', 'after_sha256',
                              'findings', 'diff', 'cutover_plan', 'metadata', 'summary'}, plain.keys())

    def deterministic(self, name, preset, report):
        again = dm.evaluate_migration(preset['before'], preset['after'], preset['metadata'])
        self.assertEqual(json.dumps(again.to_dict()), json.dumps(report.to_dict()))

    def renders(self, name, preset, report):
        for text in (dm.render_text(report), dm.render_markdown(report)):
            self.assertIn(report.after_sha256, text)
            self.assertIn(EXPECTED[name][0], text)
            self.assertEqual('BLOCKED' in text, report.blocked)
            for code in EXPECTED[name][1]:
                self.assertIn(code, text)
            for action in (*FORWARD, *ROLLBACK):
                self.assertIn(action, text)


@cases([(f'{name} {check}', name, check) for name in EXPECTED for check in vars(PresetChecks) if check[0] != '_'])
class PresetTests(PresetChecks, Case):
    def check(self, name, check):
        preset = dm.get_preset(name)
        report = dm.evaluate_migration(preset['before'], preset['after'], preset['metadata'])
        getattr(self, check)(name, preset, report)


class PresetDiffTests(Case):
    def diff(self, name):
        preset = dm.get_preset(name)
        return dm.diff_dsp_configs(preset['before'], preset['after'])

    def modified(self, name):
        return {item['name']: item for item in self.diff(name)['filters']['modified']}

    def test_room_eq(self):
        found = self.modified('room-eq-cut-update')
        self.assertEqual(set(found), {'sub_peq_1', 'woofer_peq_1'})
        self.assertEqual(found['woofer_peq_1']['freq_delta_hz'], -7.0)
        self.assertEqual(found['woofer_peq_1']['gain_delta_db'], -1.5)
        self.assertEqual(found['sub_peq_1']['q_delta'], -1.0)

    def test_sub_delay(self):
        self.assertEqual(self.modified('sub-delay-refinement')['sub_delay']['delay_delta_ms'], 2.25)

    def test_sample_rate(self):
        self.assertEqual(self.diff('sample-rate-switch')['devices']['samplerate'],
                         {'before': 48000, 'after': 96000, 'changed': True})

    def test_crossover_slope(self):
        found = self.modified('crossover-slope-lr4-to-lr2')
        self.assertEqual({name: (item['slope_change'], item['order_change']) for name, item in found.items()},
                         dict.fromkeys(('sub_lowpass', 'woofer_highpass'), ('LR4 -> LR2', '4 -> 2')))

    def test_positive_boost(self):
        self.assertEqual(self.modified('positive-eq-boost')['woofer_peq_1']['gain_delta_db'], 5.0)

    def test_limiter_removed(self):
        diff = self.diff('limiter-removed')
        self.assertEqual(diff['filters']['removed'], ['output_limiter'])
        self.assertEqual(diff['pipeline']['removed_safety_filters'],
                         [{'role': 'limiter', 'name': 'output_limiter', 'channels': [0, 1, 2, 3, 4],
                           'reason': 'removed'}])

    def test_tweeter_lowered(self):
        self.assertEqual(self.modified('tweeter-hpf-lowered')['tweeter_highpass']['freq_delta_hz'], -1500.0)

    def test_subsonic_missing(self):
        diff = self.diff('negative-delay-and-subsonic-missing')
        self.assertEqual(diff['pipeline']['removed_safety_filters'],
                         [{'role': 'subsonic_highpass', 'name': 'sub_subsonic', 'channels': [4], 'reason': 'removed'}])

    def test_the_names(self):
        self.assertEqual(list(dm.PRESETS), list(EXPECTED))
        self.assertEqual([(item['name'], item['expected_verdict']) for item in dm.list_presets()],
                         [(name, value[0]) for name, value in EXPECTED.items()])

    def test_a_preset_is_a_copy(self):
        dm.get_preset('limiter-removed')['before']['devices']['samplerate'] = 1
        self.assertEqual(dm.get_preset('limiter-removed')['before']['devices']['samplerate'], 48000)

    def test_unknown(self):
        for name in ('', 'unknown', None, 1, [], 'LIMITER-REMOVED'):
            self.refuses('unknown preset', dm.get_preset, name)


# --- YAML -------------------------------------------------------------------------------------------------------------

@cases([
    ('plain text', 'a: some text', 'some text'), ('text with a colon', 'a: hw:DEVICE', 'hw:DEVICE'),
    ('apostrophe', "a: don't", "don't"), ('hash without a space', 'a: b#c', 'b#c'),
    ('quote inside of a text', 'a: rock \'n roll # c', "rock 'n roll"),
    ('double quotes', 'a: "x y"', 'x y'), ('single quotes', "a: 'x y'", 'x y'),
    ('single quote doubled', "a: 'it''s'", "it's"), ('double quote escaped', r'a: "say \"hi\""', 'say "hi"'),
    ('escapes', r'a: "\t\n\\\x41\u00e9\U0001F50A"', '\t\n\\A\u00e9\U0001f50a'),
    ('no escapes in single quotes', r"a: '\n'", r'\n'), ('empty in quotes', 'a: ""', ''),
    ('quoted number', 'a: "48000"', '48000'), ('quoted bool', "a: 'true'", 'true'),
    ('quoted null', 'a: "null"', 'null'), ('tab in quotes', 'a: "x\ty"', 'x\ty'),
    ('comment', 'a: 1 # one', 1), ('comment after a tab', 'a: 1\t# one', 1),
    ('hash in double quotes', 'a: "x # y" # z', 'x # y'), ('hash in single quotes', "a: 'x # y' # z", 'x # y'),
    ('hash in inline quotes', 'a: ["x # y", 2] # z', ['x # y', 2]),
    ('int', 'a: 48000', 48000), ('negative int', 'a: -12', -12), ('plus int', 'a: +3', 3), ('zero', 'a: 0', 0),
    ('float', 'a: -0.5', -0.5), ('float without a leading digit', 'a: .5', 0.5), ('float with a dot', 'a: 5.', 5.0),
    ('exponent', 'a: 1.5e-3', 0.0015), ('exponent without a dot', 'a: 1e3', 1000.0),
    ('true', 'a: true', True), ('false', 'a: false', False), ('capital true', 'a: True', True),
    ('no is a text', 'a: no', 'no'), ('on is a text', 'a: on', 'on'),
    ('null', 'a: null', None), ('tilde', 'a: ~', None), ('empty', 'a:', None), ('empty with a comment', 'a: # x', None),
    ('version is a text', 'a: 1.2.3', '1.2.3'), ('dash in a text', 'a: x - y', 'x - y'),
    ('inline list', 'a: [1, 2.5, x, true, null]', [1, 2.5, 'x', True, None]), ('empty list', 'a: []', []),
    ('inline mapping', 'a: {b: 1, c: -3.5}', {'b': 1, 'c': -3.5}), ('empty mapping', 'a: {}', {}),
    ('trailing comma', 'a: [1, 2, ]', [1, 2]),
    ('inline mapping without a value', 'a: {b: , c: }', {'b': None, 'c': None}),
    ('nested inline', 'a: {b: [1, {c: 2}], d: {}}', {'b': [1, {'c': 2}], 'd': {}}),
    ('inline over lines', 'a: [1,  # one\n  2,\n\n  3]', [1, 2, 3]),
    ('inline quoted keys', 'a: {"b": 1, \'c d\':2}', {'b': 1, 'c d': 2}),
    ('inline device', 'a: {b: hw:DEVICE}', {'b': 'hw:DEVICE'}),
    ('nested mapping', 'a:\n  b:\n    c: 1\n  d: 2', {'b': {'c': 1}, 'd': 2}),
    ('list', 'a:\n  - 1\n  - x', [1, 'x']), ('list at the level of its key', 'a:\n- 1\n- 2', [1, 2]),
    ('list of mappings', 'a:\n  - b: 1\n    c: 2\n  - b: 3', [{'b': 1, 'c': 2}, {'b': 3}]),
    ('list in a list', 'a:\n  - - 1\n    - 2\n  - - 3', [[1, 2], [3]]),
    ('list with a deeper block', 'a:\n  -\n    b: 1\n  -', [{'b': 1}, None]),
    ('mapping in a list in a mapping', 'a:\n  - b:\n      c: 1\n    d:\n    - 2', [{'b': {'c': 1}, 'd': [2]}]),
    ('list of inline mappings', 'a:\n  - {b: 0, c: -6.02}', [{'b': 0, 'c': -6.02}]),
    ('value on the next line', 'a:\n  text', 'text'), ('inline on the next line', 'a:\n  [1, 2]', [1, 2]),
    ('list of texts in quotes', 'a:\n  - "x: y"\n  - \'- z\'', ['x: y', '- z']),
    ('comments between', 'a:\n# x\n  b: 1\n      # y\n\n  c: 2', {'b': 1, 'c': 2}),
    ('document start', '# x\n---\na: 1', 1), ('document end', 'a: 1\n...\n', 1),
    ('windows lines', 'a: 1\r\nb: 2\r\n', 1), ('byte order mark', '\ufeffa: 1', 1),
    ('spaces before the colon', 'a : 1', 1), ('quoted key', '"a": 1', 1),
])
class YamlValueTests(Case):
    def check(self, text, value):
        found = dm.parse_yaml_subset(text)['a']
        self.assertEqual((found, type(found)), (value, type(value)))


@cases([
    ('nan', 'a: .nan', 'finite'), ('plain nan', 'a: NaN', 'finite'), ('inf', 'a: .inf', 'finite'),
    ('negative inf', 'a: -.inf', 'finite'), ('infinity', 'a: Infinity', 'finite'), ('overflow', 'a: 1e999', 'finite'),
    ('nan in a list', 'a: [1, .nan]', 'finite'), ('huge int', 'a: ' + '9' * 5000, 'too large'),
    ('int above 64 bits', 'a: 99999999999999999999', 'finite'), ('leading zero', 'a: 010', 'ambiguous'),
    ('tab in the indentation', 'a:\n\tb: 1', 'tab'), ('tab after spaces', 'a:\n  \tb: 1', 'tab'),
    ('tab behind the colon', 'a:\t1', 'tab'), ('tab in a text', 'a: x\ty', 'tab'),
    ('duplicate key', 'a: 1\na: 2', 'twice'), ('duplicate inline key', 'x: {a: 1, a: 2}', 'twice'),
    ('duplicate quoted key', 'a: 1\n"a": 2', 'twice'), ('merge key', 'a:\n  <<: 1', 'merge'),
    ('open list', 'a: [1, 2', 'not closed'), ('open mapping', 'a: {b: 1', 'not closed'),
    ('open quote', 'a: "x', 'quote is not closed'), ('open single quote', "a: 'x", 'quote is not closed'),
    ('wrong bracket', 'a: [1, 2}', 'expected'), ('content behind a list', 'a: [1] x', 'unexpected'),
    ('content behind a quote', 'a: "x" y', 'unexpected'), ('double comma', 'a: [1,,2]', 'missing'),
    ('inline key only', 'a: {b}', 'expected'), ('inline without a space', 'a: {b:1}', 'expected'),
    ('pair in a list', 'a: [b: 1]', 'expected'), ('mapping in a line', 'a: b: c', 'not allowed'),
    ('indentation too deep', 'a: 1\n  b: 2', 'indentation'),
    ('indentation between', 'a:\n    b: 1\n  c: 2', 'indentation'),
    ('list item in a mapping', 'a: 1\n- b', 'unexpected'), ('no colon', 'a: 1\nb', 'expected "key: value"'),
    ('text over lines', 'a: x\n  y', 'indentation'), ('list deeper in a list', 'a:\n  - 1\n    - 2', 'indentation'),
    ('anchor', 'a: &x 1', 'not supported'), ('alias', 'a: *x', 'not supported'), ('tag', 'a: !!int 1', 'not supported'),
    ('block text', 'a: |\n  x', 'not supported'), ('folded text', 'a: >\n  x', 'not supported'),
    ('directive', '%YAML 1.2\n---\na: 1', 'one document'), ('two documents', 'a: 1\n---\nb: 1', 'one document'),
    ('content behind the end', 'a: 1\n...\nb: 1', 'one document'), ('complex key', '? a: 1', 'not supported'),
    ('invalid escape', r'a: "\q"', 'escape'), ('short escape', r'a: "\x4"', 'escape'),
    ('empty text', '', 'empty'), ('comment only', '# x\n', 'empty'), ('list as root', '- 1', 'mapping'),
    ('text as root', 'hello', 'mapping'), ('inline list as root', '[1]', 'mapping'),
])
class YamlErrorTests(Case):
    def check(self, text, message):
        self.refuses(message, dm.parse_yaml_subset, text)


class YamlLimitTests(Case):
    def test_the_line_is_named(self):
        self.refuses('line 3', dm.parse_yaml_subset, 'a: 1\nb: 2\nc: [')

    def test_block_depth(self):
        def nested(levels):
            return '\n'.join('  ' * level + 'a:' for level in range(levels - 1)) + ' {}'

        self.assertTrue(dm.parse_yaml_subset(nested(32)))
        self.refuses('deeper than 32', dm.parse_yaml_subset, nested(33))

    def test_inline_depth(self):
        self.assertTrue(dm.parse_yaml_subset('a: ' + '[' * 31 + ']' * 31))
        self.refuses('deeper than 32', dm.parse_yaml_subset, 'a: ' + '[' * 32 + ']' * 32)
        self.refuses('deeper than 32', dm.parse_yaml_subset, 'a: ' + '[' * 100000)

    def test_list_depth(self):
        self.refuses('deeper than 32', dm.parse_yaml_subset, 'a:\n  ' + '- ' * 40 + '1')

    def test_own_depth(self):
        self.refuses('deeper than 2', dm.parse_yaml_subset, 'a: {b: {}}', max_depth=2)
        self.assertEqual(dm.parse_yaml_subset('a: {b: 1}', max_depth=2), {'a': {'b': 1}})

    def test_no_recursion_error(self):
        self.refuses('nested', dm.parse_yaml_subset, 'a: ' + '[' * 90000 + ']' * 90000, max_depth=10 ** 6)

    def test_size_in_bytes(self):
        self.assertEqual(dm.parse_yaml_subset('a: xx', max_bytes=5), {'a': 'xx'})
        self.refuses('larger than 5', dm.parse_yaml_subset, 'a: xxx', max_bytes=5)
        self.refuses('larger than 5', dm.parse_yaml_subset, 'a: \u00e9\u00e9', max_bytes=5)
        self.refuses('larger', dm.parse_yaml_subset, 'a: ' + 'x' * dm.MAX_BYTES)

    def test_only_text(self):
        for value in (None, 1, b'a: 1', {}):
            self.refuses('a text is required', dm.parse_yaml_subset, value)

    def test_large_inputs_take_linear_time(self):
        size = dm.MAX_BYTES - 100
        for text in ('\t' * size, ' ' * size, 'a: [' + "'x'," * (size // 4) + ']', 'a: "' + 'x' * size,
                     'a: ' + '# ' * (size // 2), '- \n' * (size // 3), 'a' * size):
            begin = time.monotonic()
            with contextlib.suppress(dm.DspMigratorError):
                dm.parse_yaml_subset(text)
            self.assertLess(time.monotonic() - begin, 10, text[:10])

    def test_the_shipped_profiles(self):
        paths = sorted((ROOT / 'examples/dsp-profiles').glob('*.yml'))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            config = dm.load_dsp_config_file(path)
            self.assertTrue(dm.assert_cut_only(config))
            self.assertEqual(dm.evaluate_migration(config, config).verdict, 'PASS', path.name)


# --- loader -----------------------------------------------------------------------------------------------------------

class LoaderTests(Case):
    def test_yaml_and_json_are_the_same(self):
        config = full()
        text = json.dumps(config)
        self.assertEqual(dm.load_dsp_config(text), config)
        self.assertEqual(dm.parse_yaml_subset('---\n' + text), config)      # JSON is YAML as well

    def test_a_dict_is_copied(self):
        config = full()
        loaded = dm.load_dsp_config(config)
        self.assertEqual(loaded, config)
        loaded['devices']['samplerate'] = 1
        self.assertEqual(config, full())

    def test_nothing_is_modified(self):
        before, after, metadata = full(), full(), {'biamp': True}
        after['filters']['sub_delay']['parameters']['delay'] = 2.0
        copies = copy.deepcopy((before, after, metadata))
        dm.evaluate_migration(before, after, metadata)
        self.assertEqual((before, after, metadata), copies)

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'x.json')
            path.write_text(json.dumps(full()), encoding='utf-8')
            for loaded in (dm.load_dsp_config_file(path), dm.load_dsp_config_file(str(path)), dm.load_dsp_config(path)):
                self.assertEqual(loaded, full())
            path.write_bytes(b'a: \xff')
            self.refuses('x.json: the file is not UTF-8', dm.load_dsp_config_file, path)
            self.refuses('cannot read', dm.load_dsp_config_file, folder)
            self.refuses('cannot read', dm.load_dsp_config_file, Path(folder, 'missing'))
            path.write_bytes(b'#' * (dm.MAX_BYTES + 1))
            self.refuses('larger than', dm.load_dsp_config_file, path)

    def test_a_str_is_no_path(self):
        self.refuses('mapping', dm.load_dsp_config, str(MODULE))

    def test_json_root(self):
        self.refuses('must be a mapping, not list', dm.load_dsp_config, '[1]')
        for value in (None, 1, [], b'{}', 1.5):
            self.refuses('must be a mapping', dm.load_dsp_config, value)

    def test_json_constants(self):
        for value in ('NaN', 'Infinity', '-Infinity'):
            self.refuses('finite', dm.load_dsp_config, '{"a": %s}' % value)
        self.refuses('finite', dm.load_dsp_config, '{"a": 1e999}')

    def test_json_malformed(self):
        for text in ('{', '{"a": }', '{"a": 1,}', "{'a': 1}", '{"a": 1} x', '{"a": "', '{"a": %s}' % ('9' * 5000)):
            self.refuses('invalid JSON', dm.load_dsp_config, text)

    def test_json_duplicate_key(self):
        self.refuses('twice', dm.load_dsp_config, '{"filters": {}, "filters": {}}')

    def test_json_depth(self):
        def nested(levels):
            return '{"a": ' + '[' * (levels - 1) + ']' * (levels - 1) + '}'

        self.assertTrue(dm.load_dsp_config(nested(32)))
        self.refuses('deeper than 32', dm.load_dsp_config, nested(33))
        self.refuses('deeper than 32', dm.load_dsp_config, nested(100000))
        self.refuses('deeper than 32', dm.load_dsp_config, '{"a":' * 100000)
        self.refuses('deeper than 3', dm.load_dsp_config, nested(4), max_depth=3)

    def test_json_depth_ignores_brackets_in_texts(self):
        self.assertTrue(dm.load_dsp_config(json.dumps({'title': '[{"\\' * 100})))

    def test_json_recursion_error(self):
        with mock.patch.object(dm.json, 'loads', side_effect=RecursionError):
            self.refuses('nested too deep', dm.load_dsp_config, '{}')

    def test_json_size(self):
        self.refuses('larger than', dm.load_dsp_config, '{"a": "' + 'x' * dm.MAX_BYTES + '"}')

    def test_dict_depth_and_cycles(self):
        cycle = {}
        cycle['a'] = cycle
        self.refuses('deeper than 32', dm.load_dsp_config, cycle)

    def test_dict_with_strange_values(self):
        for value in (NAN, INF, -INF, {1}, b'x', 1j, 10 ** 400, object(), {1: 2}):
            self.refuses('configuration', dm.load_dsp_config, {'title': value})


def broken(change):
    config = full()
    change(config)
    return config


def put(*path, value):
    def change(config):
        target = config
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return change


PEQ, LIMIT, SUB_DELAY = (('filters', name, 'parameters') for name in ('woofer_peq_1', 'output_limiter', 'sub_delay'))
SOURCE = ('mixers', 'route', 'mapping', 0, 'sources', 0)


@cases([
    ('gain bool', put(*PEQ, 'gain', value=False), 'finite number'),
    ('gain text', put(*PEQ, 'gain', value='-3'), 'finite'),
    ('gain missing', put(*PEQ, 'gain', value=None), 'finite number'),
    ('freq bool', put(*PEQ, 'freq', value=True), 'freq'),
    ('freq zero', put(*PEQ, 'freq', value=0), 'freq'), ('q negative', put(*PEQ, 'q', value=-1), 'q must be'),
    ('threshold bool', put(*LIMIT, 'clip_limit', value=False), 'clip_limit'),
    ('threshold missing', put(*LIMIT, 'clip_limit', value=None), 'clip_limit'),
    ('delay bool', put(*SUB_DELAY, 'delay', value=True), 'delay'),
    ('delay unit', put(*SUB_DELAY, 'unit', value='s'), 'unit'),
    ('delay unit list', put(*SUB_DELAY, 'unit', value=['ms']), 'unit'),
    ('odd order', put('filters', 'sub_lowpass', 'parameters', 'order', value=3), 'even'),
    ('order float', put('filters', 'sub_lowpass', 'parameters', 'order', value=4.0), 'whole'),
    ('order missing', put('filters', 'sub_subsonic', 'parameters', 'order', value=None), 'order'),
    ('highpass without freq', put('filters', 'sub_subsonic', 'parameters', 'freq', value=None), 'freq'),
    ('filter type', put('filters', 'headroom', 'type', value=None), 'type'),
    ('biquad type', put(*PEQ, 'type', value=None), 'parameters.type'),
    ('filter is a list', put('filters', 'headroom', value=[]), 'mapping'),
    ('gain scale', put('filters', 'headroom', 'parameters', 'scale', value='percent'), 'scale'),
    ('inverted text', put('filters', 'headroom', 'parameters', 'inverted', value='no'), 'inverted'),
    ('filters list', put('filters', value=[1]), 'filters must be a mapping'),
    ('pipeline mapping', put('pipeline', value={'a': 1}), 'pipeline must be a list'),
    ('devices text', put('devices', value='x'), 'devices must be'),
    ('mixers list', put('mixers', value=[1]), 'mixers must'),
    ('rate text', put('devices', 'samplerate', value='48000'), 'samplerate'),
    ('rate bool', put('devices', 'samplerate', value=True), 'samplerate'),
    ('rate zero', put('devices', 'samplerate', value=0), 'samplerate'),
    ('chunksize float', put('devices', 'chunksize', value=1.5), 'chunksize'),
    ('channels bool', put('devices', 'playback', 'channels', value=True), 'playback.channels'),
    ('resampler switch', put('devices', 'enable_resampling', value=1), 'enable_resampling'),
    ('resampler type', put('devices', 'resampler', value={'type': 1}), 'resampler'),
    ('source gain bool', put(*SOURCE, 'gain', value=False), 'gain'),
    ('source mute', put(*SOURCE, 'mute', value=0), 'mute'),
    ('source channel', put(*SOURCE, 'channel', value=-1), 'channel'),
    ('dest text', put('mixers', 'route', 'mapping', 0, 'dest', value='0'), 'dest'),
    ('dest twice', put('mixers', 'route', 'mapping', 0, 'dest', value=1), 'twice'),
    ('source twice', put('mixers', 'route', 'mapping', 0, 'sources', value=[{'channel': 0}] * 2), 'twice'),
    ('stage type', put('pipeline', 0, 'type', value='Filters'), 'unknown type'),
    ('stage undefined filter', put('pipeline', 0, 'names', value=['x']), 'not defined'),
    ('stage undefined mixer', put('pipeline', 1, 'name', value='x'), 'not defined'),
    ('stage names text', put('pipeline', 0, 'names', value='headroom'), 'names must be a list'),
    ('stage channel bool', put('pipeline', 0, 'channels', value=[True]), 'channels'),
    ('stage bypassed text', put('pipeline', 0, 'bypassed', value='yes'), 'bypassed'),
    ('makeup gain text', put('processors', value={'c': {'type': 'Compressor', 'parameters': {'makeup_gain': 'x'}}}),
     'makeup_gain'),
])
class InvalidConfigTests(Case):
    def check(self, change, message):
        config = broken(change)
        self.refuses(message, dm.load_dsp_config, config)
        self.refuses('after: .*' + message, dm.evaluate_migration, full(), config)
        self.refuses('before: .*' + message, dm.evaluate_migration, config, full())


class IncompleteConfigTests(Case):
    def test_a_part_can_be_loaded_but_not_migrated(self):
        self.assertEqual(dm.load_dsp_config({}), {})
        for config in ({}, {'devices': {'samplerate': 48000}}, {'devices': {'playback': {'channels': 2}}}):
            self.refuses('required', dm.evaluate_migration, config, full())

    def test_null_sections(self):
        config = {**stereo(), 'filters': None, 'mixers': None, 'pipeline': None}
        self.assertEqual(dm.evaluate_migration(config, config).verdict, 'PASS')


# --- diff -------------------------------------------------------------------------------------------------------------

class DeviceDiffTests(Case):
    def devices(self, before, after):
        return dm.diff_dsp_configs(stereo(**before), stereo(**after))['devices']

    def test_nothing(self):
        diff = dm.diff_dsp_configs(full(), full())
        self.assertFalse(diff['devices']['samplerate']['changed'])
        self.assertEqual(diff['filters'], {'added': [], 'removed': [], 'modified': []})
        self.assertEqual(diff['mixers'], {'added': [], 'removed': [], 'modified': []})
        self.assertEqual(diff['pipeline'], {'order_changed': False, 'stages_added': [], 'stages_removed': [],
                                            'newly_bypassed': [], 'removed_safety_filters': []})

    def test_chunksize(self):
        self.assertEqual(self.devices({}, {'chunksize': 512})['chunksize'],
                         {'before': 1024, 'after': 512, 'changed': True})

    def test_resampler(self):
        found = self.devices({}, {'resampler': {'type': 'AsyncSinc', 'profile': 'Balanced'}})
        self.assertEqual(found['resampler_enabled'], {'before': False, 'after': True, 'changed': True})
        self.assertEqual(found['resampler_type'], {'before': None, 'after': 'AsyncSinc', 'changed': True})

    def test_resampler_with_a_switch(self):
        off = self.devices({}, {'resampler_type': 'BalancedAsync', 'enable_resampling': False})
        on = self.devices({}, {'resampler_type': 'BalancedAsync', 'enable_resampling': True})
        self.assertEqual((off['resampler_enabled']['after'], on['resampler_enabled']['after']), (False, True))
        self.assertEqual(on['resampler_type']['after'], 'BalancedAsync')

    def test_capture_and_playback(self):
        for side in ('capture', 'playback'):
            found = self.devices({side: {'type': 'File', 'channels': 2, 'format': 'S16_LE', 'filename': 'x'}},
                                 {side: {'type': 'Alsa', 'channels': 4, 'format': 'S32_LE', 'filename': 'y'}})[side]
            self.assertEqual(found, {'channels': {'before': 2, 'after': 4, 'changed': True},
                                     'format': {'before': 'S16_LE', 'after': 'S32_LE', 'changed': True},
                                     'type': {'before': 'File', 'after': 'Alsa', 'changed': True},
                                     'other_changed': ['filename']})

    def test_other_keys(self):
        self.assertEqual(self.devices({}, {'volume_ramp_time': 100})['other_changed'], ['volume_ramp_time'])

    def test_other_sections(self):
        self.assertEqual(dm.diff_dsp_configs(stereo(), {**stereo(), 'title': 'x'})['other_changed'], ['title'])


FILTER_FIELDS = {'name', 'type_before', 'type_after', 'subtype_before', 'subtype_after', 'gain_delta_db',
                 'freq_delta_hz', 'q_delta', 'slope_change', 'order_change', 'threshold_delta_dbfs', 'delay_delta_ms',
                 'changed_params'}


@cases([
    ('gain', gain(-6), gain(-7.5), {'gain_delta_db': -1.5}),
    ('gain without noise', gain(-0.3), gain(-0.1), {'gain_delta_db': 0.2}),
    ('linear gain', gain(1.0, scale='linear'), gain(0.1, scale='linear'), {'gain_delta_db': -20.0}),
    ('peaking', biquad('Peaking', freq=100, q=2, gain=-3), biquad('Peaking', freq=90, q=2.5, gain=-3),
     {'freq_delta_hz': -10.0, 'q_delta': 0.5, 'gain_delta_db': 0.0}),
    ('threshold', limiter(-1), limiter(-2.5), {'threshold_delta_dbfs': -1.5}),
    ('delay', delay(1), delay(3.5), {'delay_delta_ms': 2.5}),
    ('delay in samples', delay(1), delay(480, 'samples'), {'delay_delta_ms': 9.0}),
    ('delay in microseconds', delay(1), delay(1500, 'us'), {'delay_delta_ms': 0.5}),
    ('delay in millimetres', delay(1), delay(686, 'mm'), {'delay_delta_ms': 1.0}),
    ('LR4 to LR2', combo('LinkwitzRileyHighpass', 80), combo('LinkwitzRileyHighpass', 80, 2),
     {'slope_change': 'LR4 -> LR2', 'order_change': '4 -> 2'}),
    ('BW4 to BW2', combo('ButterworthLowpass', 80), combo('ButterworthLowpass', 80, 2),
     {'slope_change': 'BW4 -> BW2', 'order_change': '4 -> 2'}),
    ('LR4 to BW4', combo('LinkwitzRileyLowpass', 80), combo('ButterworthLowpass', 80),
     {'slope_change': 'LR4 -> BW4', 'order_change': None}),
    ('BW2 as a biquad', combo('ButterworthLowpass', 80, 2), biquad('Lowpass', freq=80, q=math.sqrt(0.5)),
     {'slope_change': None, 'order_change': None, 'type_before': 'BiquadCombo', 'type_after': 'Biquad'}),
    ('LR4 to a biquad', combo('LinkwitzRileyLowpass', 80), biquad('Lowpass', freq=80, q=0.5),
     {'slope_change': 'LR4 -> LR2', 'order_change': '4 -> 2'}),
    ('LR2 to first order', combo('LinkwitzRileyLowpass', 80, 2), biquad('LowpassFO', freq=80),
     {'slope_change': 'LR2 -> BW1', 'order_change': '2 -> 1'}),
    ('subtype', biquad('Lowshelf', freq=100, q=0.7, gain=-3), biquad('Highshelf', freq=100, q=0.7, gain=-3),
     {'subtype_before': 'Lowshelf', 'subtype_after': 'Highshelf', 'freq_delta_hz': 0.0}),
    ('another type', gain(-3), delay(1), {'type_before': 'Gain', 'type_after': 'Delay', 'gain_delta_db': None,
                                         'delay_delta_ms': None}),
    ('unknown parameter', gain(-3), gain(-3, inverted=True), {'gain_delta_db': 0.0}),
])
class FilterDiffTests(Case):
    def check(self, before, after, expected):
        diff = dm.diff_dsp_configs(with_filter('f', before), with_filter('f', after))['filters']
        self.assertEqual((diff['added'], diff['removed'], len(diff['modified'])), ([], [], 1))
        found = diff['modified'][0]
        self.assertEqual(found.keys(), FILTER_FIELDS)
        self.assertEqual({key: found[key] for key in expected}, expected)
        self.assertTrue(found['changed_params'])


class FilterSetTests(Case):
    def test_added_and_removed(self):
        diff = dm.diff_dsp_configs(stereo({'b': gain(-1), 'a': gain(-1)}), stereo({'d': gain(-1), 'c': gain(-1)}))
        self.assertEqual((diff['filters']['added'], diff['filters']['removed']), (['c', 'd'], ['a', 'b']))

    def test_changed_params(self):
        diff = dm.diff_dsp_configs(with_filter('f', gain(-1)), with_filter('f', gain(-2, inverted=True)))
        self.assertEqual(diff['filters']['modified'][0]['changed_params'],
                         {'gain': {'before': -1, 'after': -2}, 'inverted': {'before': None, 'after': True}})

    def test_a_delay_in_samples_at_another_rate(self):
        before, after = with_filter('f', delay(480, 'samples')), with_filter('f', delay(480, 'samples'))
        after['devices']['samplerate'] = 96000
        found = dm.diff_dsp_configs(before, after)['filters']['modified'][0]
        self.assertEqual((found['delay_delta_ms'], found['changed_params']), (-5.0, {}))


class MixerDiffTests(Case):
    def mixers(self, change):
        after = full()
        change(after)
        return dm.diff_dsp_configs(full(), after)['mixers']

    def test_gain(self):
        found = self.mixers(lambda config: edge(config, 4, 1).update(gain=-9.02))
        self.assertEqual(found['modified'], [{'mixer': 'route', 'dest': 4, 'src': 1, 'gain_before_db': -6.02,
                                              'gain_after_db': -9.02, 'gain_delta_db': -3.0,
                                              'inverted_changed': False, 'mute_changed': False}])

    def test_inverted_and_mute(self):
        for key in ('inverted', 'mute'):
            found = self.mixers(lambda config: edge(config, 2).update({key: True}))['modified'][0]
            self.assertEqual({name: found[name + '_changed'] for name in ('inverted', 'mute')},
                             {'inverted': key == 'inverted', 'mute': key == 'mute'})
            self.assertEqual(found['gain_delta_db'], 0.0)

    def test_defaults_are_no_change(self):
        found = self.mixers(lambda config: edge(config, 2).update(inverted=False, mute=None, scale='dB'))
        self.assertEqual(found['modified'], [])

    def test_added_and_removed(self):
        found = self.mixers(lambda config: edge(config, 0).update(channel=1))
        plain = {'mixer': 'route', 'dest': 0, 'gain_db': 0.0, 'inverted': False, 'mute': False}
        self.assertEqual(found, {'added': [{**plain, 'src': 1}], 'removed': [{**plain, 'src': 0}], 'modified': []})

    def test_linear_scale(self):
        found = self.mixers(lambda config: edge(config, 0).update(gain=0.1, scale='linear'))
        self.assertEqual(found['modified'][0]['gain_delta_db'], -20.0)


class PipelineDiffTests(Case):
    FILTERS = {'a': gain(-1), 'b': gain(-2)}

    def pipeline(self, before, after):
        configs = [{**stereo(self.FILTERS), 'pipeline': stages} for stages in (before, after)]
        return dm.diff_dsp_configs(*configs)['pipeline']

    def test_order_of_stages(self):
        found = self.pipeline([step([0], 'a'), step([0], 'b')], [step([0], 'b'), step([0], 'a')])
        self.assertTrue(found['order_changed'])
        self.assertEqual((found['stages_added'], found['stages_removed']), ([], []))

    def test_order_in_a_stage(self):
        self.assertTrue(self.pipeline([step([0], 'a', 'b')], [step([0], 'b', 'a')])['order_changed'])

    def test_a_stage_in_two_parts_is_no_other_order(self):
        self.assertFalse(self.pipeline([step([0], 'a', 'b')], [step([0], 'a'), step([0], 'b')])['order_changed'])

    def test_added_and_removed(self):
        found = self.pipeline([step([0], 'a')], [step([0], 'a'), step([1], 'b')])
        self.assertEqual(found['stages_added'], [{'index': 1, 'type': 'Filter', 'names': ['b'], 'channels': [1]}])
        self.assertFalse(found['order_changed'])
        found = self.pipeline([step([0], 'a'), step([1], 'b')], [step([1], 'b')])
        self.assertEqual(found['stages_removed'], [{'index': 0, 'type': 'Filter', 'names': ['a'], 'channels': [0]}])

    def test_newly_bypassed(self):
        found = self.pipeline([step([0], 'a')], [step([0], 'a', bypassed=True)])
        self.assertEqual(found['newly_bypassed'], [{'index': 0, 'type': 'Filter', 'names': ['a'], 'channels': [0]}])
        self.assertEqual((found['stages_added'], found['stages_removed']), ([], []))

    def test_bypassed_before_as_well(self):
        stages = [step([0], 'a', bypassed=True)]
        self.assertEqual(self.pipeline(stages, stages)['newly_bypassed'], [])
        self.assertEqual(self.pipeline(stages, [step([0], 'a')])['newly_bypassed'], [])

    def test_a_limiter_that_is_bypassed(self):
        found = self.pipeline([step([0, 1], 'lim')], [step([0, 1], 'lim', bypassed=True)])
        self.assertEqual(found['removed_safety_filters'],
                         [{'role': 'limiter', 'name': 'lim', 'channels': [0, 1], 'reason': 'bypassed'}])

    def test_a_limiter_on_one_channel_less(self):
        found = self.pipeline([step([0, 1], 'lim')], [step([1], 'lim')])
        self.assertEqual(found['removed_safety_filters'],
                         [{'role': 'limiter', 'name': 'lim', 'channels': [0], 'reason': 'removed'}])

    def test_a_limiter_by_another_name(self):
        after = stereo()
        after['filters'] = {'other': limiter(-3)}
        after['pipeline'] = [step([0, 1], 'other')]
        self.assertEqual(dm.diff_dsp_configs(stereo(), after)['pipeline']['removed_safety_filters'], [])

    def test_a_tweeter_highpass(self):
        after = full()
        after['pipeline'][2]['names'].remove('tweeter_highpass')
        self.assertEqual(dm.diff_dsp_configs(full(), after)['pipeline']['removed_safety_filters'],
                         [{'role': 'tweeter_highpass', 'name': 'tweeter_highpass', 'channels': [0, 1],
                           'reason': 'removed'}])

    def test_the_old_channel_key_and_no_channels(self):
        old = [{'type': 'Filter', 'channel': 0, 'names': ['a']}]
        self.assertEqual(self.pipeline(old, [step([0], 'a')])['stages_added'], [])
        self.assertIsNone(self.pipeline(old, [step(None, 'a')])['stages_added'][0]['channels'])


# --- cut-only ---------------------------------------------------------------------------------------------------------

EQS = {
    **{kind: lambda value, kind=kind: biquad(kind, freq=100, q=0.7, gain=value)
       for kind in ('Peaking', 'Lowshelf', 'Highshelf', 'LowshelfFO', 'HighshelfFO')},
    'Gain': gain,
    'GraphicEqualizer': lambda value: {'type': 'BiquadCombo', 'parameters': {
        'type': 'GraphicEqualizer', 'freq_min': 20, 'freq_max': 20000, 'gains': [-1, value, -2]}},
    'FivePointPeq': lambda value: {'type': 'BiquadCombo', 'parameters': {
        'type': 'FivePointPeq', 'gls': 0, 'gp1': -1, 'gp2': value, 'gp3': 0, 'ghs': 0}}}


@cases([(f'{kind} {name}', EQS[kind], value) for kind in EQS
        for name, value in (('cut', -3.0), ('zero', 0.0), ('boost', 0.001), ('bool', True), ('nan', NAN))])
class CutOnlyFilterTests(Case):
    def check(self, make, value):
        config = {'filters': {'eq': make(value)}}
        if value is True or value != value:
            self.refuses('finite number', dm.assert_cut_only, config)
        elif value > 0:
            self.refuses("not cut-only: filter 'eq' .*0.001 dB", dm.assert_cut_only, config)
        else:
            self.assertIs(dm.assert_cut_only(config), True)


class CutOnlyTests(Case):
    def mixer(self, **source):
        return {'mixers': {'m': {'mapping': [{'dest': 0, 'sources': [{'channel': 1, **source}]}]}}}

    def test_mixer_sources(self):
        for value in (None, 0, 0.0, -6.02):
            self.assertTrue(dm.assert_cut_only(self.mixer(gain=value)))
        self.refuses("mixer 'm' dest 0 channel 1 is", dm.assert_cut_only, self.mixer(gain=0.001))
        for value in (NAN, INF, True, '0'):
            self.refuses('finite', dm.assert_cut_only, self.mixer(gain=value))

    def test_linear_gains(self):
        for value in (1.0, 0.5, 0.0, -1.0):
            self.assertTrue(dm.assert_cut_only(self.mixer(gain=value, scale='linear')))
            self.assertTrue(dm.assert_cut_only({'filters': {'g': gain(value, scale='linear')}}))
        for value in (1.01, -1.01):
            self.refuses('not cut-only', dm.assert_cut_only, self.mixer(gain=value, scale='linear'))

    def test_every_boost_is_named(self):
        self.refuses("'a' gain is .*'b' gain is", dm.assert_cut_only, {'filters': {'a': gain(1), 'b': gain(2)}})

    def test_a_filter_that_is_not_used(self):
        self.refuses('not cut-only', dm.assert_cut_only, stereo({'spare': gain(1)}))

    def test_tilt(self):
        def tilt(value):
            return {'filters': {'t': {'type': 'BiquadCombo', 'parameters': {'type': 'Tilt', 'gain': value}}}}

        self.assertTrue(dm.assert_cut_only(tilt(0)))
        for value in (-2, 2):                       # one end always goes up
            self.refuses(r'\+1 dB', dm.assert_cut_only, tilt(value))

    def test_loudness(self):
        def loudness(**values):
            return {'filters': {'l': {'type': 'Loudness', 'parameters': {'reference_level': -25, **values}}}}

        self.refuses('low_boost', dm.assert_cut_only, loudness())
        self.assertTrue(dm.assert_cut_only(loudness(attenuate_mid=True)))
        self.assertTrue(dm.assert_cut_only(loudness(low_boost=0, high_boost=0)))

    def test_linkwitz_transform(self):
        def transform(actual, target):
            return {'filters': {'t': biquad('LinkwitzTransform', freq_act=actual, q_act=1, freq_target=target,
                                            q_target=1)}}

        self.refuses('freq_target', dm.assert_cut_only, transform(50, 25))
        self.assertTrue(dm.assert_cut_only(transform(25, 50)))

    def test_makeup_gain(self):
        def compressor(value):
            return {'processors': {'c': {'type': 'Compressor', 'parameters': {'makeup_gain': value}}}}

        self.assertTrue(dm.assert_cut_only(compressor(0)))
        self.refuses('makeup_gain', dm.assert_cut_only, compressor(3))

    def test_empty(self):
        self.assertTrue(dm.assert_cut_only({}))


# --- FAIL -------------------------------------------------------------------------------------------------------------

def tweeter(freq):
    config = full()
    config['filters']['tweeter_highpass']['parameters']['freq'] = freq
    return config


def subsonic(freq):
    config = full()
    config['filters']['sub_subsonic']['parameters']['freq'] = freq
    return config


PORTED = {'ported_sub': True, 'port_tune_hz': 28.0}


@cases([
    ('gain 0', with_filter('g', gain(0.0)), {}, None),
    ('gain above 0', with_filter('g', gain(0.001)), {}, 'POSITIVE_GAIN_VIOLATION'),
    ('peaking 0', with_filter('g', biquad('Peaking', freq=100, q=1, gain=0.0)), {}, None),
    ('peaking above 0', with_filter('g', biquad('Peaking', freq=100, q=1, gain=0.001)), {}, 'POSITIVE_GAIN_VIOLATION'),
    ('mixer above 0', broken(put(*SOURCE, 'gain', value=0.001)), {}, 'POSITIVE_GAIN_VIOLATION'),
    *((f'limiter at {value}', {**stereo(), 'filters': {'lim': limiter(value)}}, {}, code) for value, code in (
        (-12.0, None), (-0.1, None), (-6, None), (-12.01, 'LIMITER_THRESHOLD_OUT_OF_BOUNDS'),
        (0.0, 'LIMITER_THRESHOLD_OUT_OF_BOUNDS'), (-0.099, 'LIMITER_THRESHOLD_OUT_OF_BOUNDS'),
        (3, 'LIMITER_THRESHOLD_OUT_OF_BOUNDS'))),
    ('tweeter 800', tweeter(800.0), {}, None), ('tweeter 799.9', tweeter(799.9), {}, 'TWEETER_HPF_TOO_LOW'),
    ('tweeter 799.9 biamp', tweeter(799.9), {'biamp': True}, 'TWEETER_HPF_TOO_LOW'),
    ('tweeter 800 biamp', tweeter(800), {'biamp': True}, None),
    ('subsonic 18 unported', subsonic(18.0), {}, None),
    ('subsonic 17.9 unported', subsonic(17.9), {}, 'SUBSONIC_HPF_TOO_LOW'),
    ('subsonic at the share', subsonic(21.0), PORTED, None),
    ('subsonic below the share', subsonic(20.9), PORTED, 'SUBSONIC_HPF_TOO_LOW'),
    ('subsonic share with noise', subsonic(24.975), {'port_tune_hz': 33.3}, None),
    ('subsonic by tuning only', subsonic(20.9), {'port_tune_hz': 28}, 'SUBSONIC_HPF_TOO_LOW'),
    ('subsonic 18 at a low tuning', subsonic(18.0), {'port_tune_hz': 20}, None),
    ('subsonic 17.99 at a low tuning', subsonic(17.99), {'port_tune_hz': 20}, 'SUBSONIC_HPF_TOO_LOW'),
    ('subsonic 18 without a tuning', subsonic(18.0), {'ported_sub': True}, None),
    ('delay 0', with_filter('d', delay(0.0)), {}, None), ('delay 20', with_filter('d', delay(20.0)), {}, None),
    ('delay below 0', with_filter('d', delay(-0.01)), {}, 'DELAY_OUT_OF_BOUNDS'),
    ('delay above 20', with_filter('d', delay(20.01)), {}, 'DELAY_OUT_OF_BOUNDS'),
    ('delay 960 samples', with_filter('d', delay(960, 'samples')), {}, None),
    ('delay 961 samples', with_filter('d', delay(961, 'samples')), {}, 'DELAY_OUT_OF_BOUNDS'),
    ('delay 20000 us', with_filter('d', delay(20000, 'us')), {}, None),
    ('delay 6860 mm', with_filter('d', delay(6860, 'mm')), {}, None),
    ('delay 6900 mm', with_filter('d', delay(6900, 'mm')), {}, 'DELAY_OUT_OF_BOUNDS'),
    ('play cap 240', stereo(), {'play_cap_min': 240}, None), ('play cap 241', stereo(), {'play_cap_min': 241},
                                                              'PLAY_CAP_EXCEEDED'),
    ('play cap 240.5', stereo(), {'play_cap_min': 240.5}, 'PLAY_CAP_EXCEEDED'),
    ('restart no', stereo(), {'systemd_restart': 'no'}, None),
    *((f'restart {value or "empty"}', stereo(), {'systemd_restart': value}, 'SYSTEMD_RESTART_UNSAFE')
      for value in ('always', 'on-failure', '', 'No')),
])
class FailGateTests(Case):
    """The new configuration is judged by itself: here it does not even change."""

    def check(self, config, metadata, code):
        report = dm.evaluate_migration(config, config, metadata)
        self.assertEqual(report.codes(), [code] if code else [])
        self.assertEqual((report.verdict, report.blocked), ('FAIL', True) if code else ('PASS', False))


class LimiterTests(Case):
    def test_bypassed(self):
        after = stereo()
        after['pipeline'][0]['bypassed'] = True
        self.assertEqual(codes(stereo(), after), ['LIMITER_REMOVED'])

    def test_defined_but_not_used(self):
        after = stereo({'g': gain(-1)}, ['g'])
        after['pipeline'][0]['names'].remove('lim')
        self.assertEqual(codes(stereo(), after), ['LIMITER_REMOVED'])

    def test_lost_on_one_output(self):
        after = full()
        after['pipeline'][4]['names'].remove('output_limiter')
        report = dm.evaluate_migration(full(), after)
        self.assertEqual(report.codes(), ['LIMITER_REMOVED'])
        self.assertIn('output 4', report.findings[0].message)

    def test_replaced_by_another(self):
        after = stereo()
        after['filters'] = {'other': limiter(-2)}
        after['pipeline'] = [step(None, 'other')]
        self.assertEqual(codes(stereo(), after), [])

    def test_none_before(self):
        config = {**stereo(), 'pipeline': []}
        self.assertEqual(codes(config, config), [])
        self.assertEqual(codes(config, config, require_limiter=True), ['LIMITER_REMOVED'])
        self.assertEqual(codes(config, stereo(), require_limiter=True), [])

    def test_required_on_every_output(self):
        config = {**stereo(), 'pipeline': [step([0], 'lim')]}
        self.assertEqual(codes(config, config), [])
        self.assertEqual(codes(config, config, require_limiter=True), ['LIMITER_REMOVED'])

    def test_a_new_output_needs_one(self):
        after = full()
        after['devices']['playback']['channels'] = 6
        after['mixers']['route']['mapping'].append({'dest': 5, 'sources': [{'channel': 0}]})
        self.assertEqual(codes(full(), after), ['LIMITER_REMOVED', 'CHANNEL_COUNT_CHANGED'])

    def test_a_mixer_behind_the_limiter_that_sums(self):
        def mixer(*sources):
            config = stereo()
            config['mixers'] = {'m': {'mapping': [{'dest': dest, 'sources': [{'channel': item} for item in sources]}
                                                  for dest in (0, 1)]}}
            config['pipeline'].append({'type': 'Mixer', 'name': 'm'})
            return config

        self.assertEqual(codes(stereo(), mixer(0, 1)), ['LIMITER_REMOVED'])
        self.assertEqual(codes(stereo(), mixer(0)), [])

    def test_an_output_that_is_gone(self):
        after = full()
        del after['mixers']['route']['mapping'][3]
        self.assertEqual(codes(full(), after), [])


class TweeterTests(Case):
    def without(self, config, channels=(0, 1)):
        config['pipeline'][2:3] = [step([channel], *([] if channel in channels else ['tweeter_highpass']),
                                        'output_limiter') for channel in (0, 1)]
        return config

    def test_missing(self):
        report = dm.evaluate_migration(full(), self.without(full()), {'biamp': True})
        self.assertEqual(report.codes(), ['TWEETER_HPF_MISSING'])

    def test_missing_without_metadata(self):
        self.assertEqual(codes(full(), self.without(full())), ['TWEETER_HPF_MISSING'])

    def test_missing_on_one_output_without_labels(self):
        report = dm.evaluate_migration(unlabelled(), self.without(unlabelled(), [1]))
        self.assertEqual(report.codes(), ['TWEETER_HPF_MISSING'])
        self.assertIn('output 1', report.findings[0].message)

    def test_filter_deleted_without_labels(self):
        after = self.without(unlabelled())
        del after['filters']['tweeter_highpass']
        self.assertEqual(codes(unlabelled(), after), ['TWEETER_HPF_MISSING'])

    def test_bypassed(self):
        after = self.without(full(), [])
        after['pipeline'][3]['bypassed'] = True
        self.assertIn('TWEETER_HPF_MISSING', codes(full(), after))

    def test_biamp_without_any(self):
        self.assertEqual(codes(stereo(), stereo(), biamp=True), ['TWEETER_HPF_MISSING'])
        self.assertEqual(codes(stereo(), stereo(), biamp=False), [])

    def test_biamp_with_a_neutral_name(self):
        for freq, found in ((2000, []), (799.9, ['TWEETER_HPF_MISSING'])):
            config = with_filter('hp', combo('LinkwitzRileyHighpass', freq))
            self.assertEqual(codes(config, config, biamp=True), found)

    def test_channels_in_the_metadata(self):
        config = with_filter('hp', combo('LinkwitzRileyHighpass', 2000))
        config['pipeline'] = [step([0], 'hp', 'lim'), step([1], 'lim')]
        self.assertEqual(codes(config, config, tweeter_channels=[0]), [])
        self.assertEqual(codes(config, config, tweeter_channels=[0, 1]), ['TWEETER_HPF_MISSING'])

    def test_only_a_highpass_of_the_woofer(self):
        after = self.without(full())
        after['pipeline'][2]['names'].insert(0, 'woofer_highpass')
        self.assertIn('TWEETER_HPF_TOO_LOW', codes(full(), after))

    def test_moved_to_other_outputs_with_labels(self):
        after = full()
        after['mixers']['route']['labels'] = ['woofer_left', 'woofer_right', 'tweeter_left', 'tweeter_right', 'sub']
        after['pipeline'][2]['channels'], after['pipeline'][3]['channels'] = [2, 3], [0, 1]
        self.assertEqual(codes(full(), after, biamp=True), [])

    def test_a_highpass_in_front_of_the_mixer(self):
        after = self.without(full())
        after['pipeline'].insert(1, step([0, 1], 'tweeter_highpass'))
        self.assertEqual(codes(full(), after), [])
        after['pipeline'][1]['channels'] = [0]
        self.assertEqual(codes(full(), after), ['TWEETER_HPF_MISSING'])

    def test_the_compiled_graph_of_the_repository(self):
        spec = {'schema': 2, 'layout': '2.2-biamp', 'headroom_db': -12}
        layout = next((name for name in audio_config.LAYOUTS
                       if any(role.startswith('high_') for role in audio_config.LAYOUTS[name])), None)
        self.assertIsNotNone(layout)
        spec.update(layout=layout, outputs={role: index for index, role in enumerate(audio_config.LAYOUTS[layout], 1)},
                    crossover={'tweeter_highpass_hz': 2000})
        if any(role.startswith('sub_') for role in audio_config.LAYOUTS[layout]):
            spec['crossover_hz'] = 80
        before = audio_config.compile_graph(spec, 'out.raw')
        self.assertEqual(codes(before, before, biamp=True, require_limiter=True), [])
        after = copy.deepcopy(before)
        for name in ('tweeter_hp_0', 'tweeter_hp_1'):
            after['filters'][name]['parameters']['freq'] = 700
        self.assertEqual(codes(before, after), ['TWEETER_HPF_TOO_LOW'])


class SubsonicTests(Case):
    def without(self, config):
        config['pipeline'][4]['names'].remove('sub_subsonic')
        return config

    def test_missing(self):
        for metadata in (PORTED, {'ported_sub': True}, {'port_tune_hz': 28}):
            self.assertEqual(codes(full(), self.without(full()), **metadata), ['SUBSONIC_HPF_MISSING'])

    def test_missing_without_labels(self):
        self.assertEqual(codes(unlabelled(), self.without(unlabelled()), **PORTED), ['SUBSONIC_HPF_MISSING'])

    def test_removed_but_not_known_to_be_ported(self):
        report = dm.evaluate_migration(full(), self.without(full()))
        self.assertEqual((report.verdict, report.codes()), ('WARN', ['SUBSONIC_HPF_REMOVED']))

    def test_bypassed(self):
        after = self.without(full())
        after['pipeline'].append(step([4], 'sub_subsonic', bypassed=True))
        self.assertEqual(codes(full(), after, **PORTED), ['SUBSONIC_HPF_MISSING'])

    def test_no_subwoofer_found(self):
        self.assertEqual(codes(stereo(), stereo(), ported_sub=True), ['SUBSONIC_HPF_MISSING'])

    def test_channels_in_the_metadata(self):
        config = with_filter('rumble', combo('ButterworthHighpass', 25))
        self.assertEqual(codes(config, config, **PORTED, sub_channels=[1]), [])
        config['pipeline'] = [step([0], 'rumble', 'lim'), step([1], 'lim')]
        self.assertEqual(codes(config, config, **PORTED, sub_channels=[1]), ['SUBSONIC_HPF_MISSING'])

    def test_a_low_one_with_a_neutral_name(self):
        config = with_filter('hp', combo('ButterworthHighpass', 10))
        self.assertEqual(codes(config, config), ['SUBSONIC_HPF_TOO_LOW'])
        config = stereo({'dc_block': biquad('HighpassFO', freq=5), 'hp': combo('ButterworthHighpass', 25)},
                        ['dc_block', 'hp'])
        self.assertEqual(codes(config, config), [])


class RepairTests(Case):
    def test_an_unsafe_configuration_can_be_repaired(self):
        for name, (verdict, _) in EXPECTED.items():
            if verdict == 'FAIL':
                preset = dm.get_preset(name)
                report = dm.evaluate_migration(preset['after'], preset['before'], preset['metadata'])
                self.assertFalse(report.blocked, name)

    def test_every_violation_is_reported(self):
        after = tweeter(500)
        after['filters']['sub_delay']['parameters']['delay'] = 21
        after['filters']['output_limiter']['parameters']['clip_limit'] = 0
        after['filters']['sub_peq_1']['parameters']['gain'] = 1
        after['devices']['samplerate'] = 96000
        self.assertEqual(codes(full(), after, play_cap_min=300, systemd_restart='always'),
                         ['POSITIVE_GAIN_VIOLATION', 'LIMITER_THRESHOLD_OUT_OF_BOUNDS', 'TWEETER_HPF_TOO_LOW',
                          'DELAY_OUT_OF_BOUNDS', 'PLAY_CAP_EXCEEDED', 'SYSTEMD_RESTART_UNSAFE',
                          'SAMPLERATE_CHANGE_NO_RESAMPLER'])


# --- WARN -------------------------------------------------------------------------------------------------------------

def changed(change):
    return full(), broken(change)


@cases([
    ('sample rate', stereo(), stereo(samplerate=96000), 'SAMPLERATE_CHANGE_NO_RESAMPLER'),
    ('sample rate with a resampler', stereo(), stereo(samplerate=96000, resampler={'type': 'Synchronous'}), None),
    ('sample rate with the resampler off', stereo(),
     stereo(samplerate=96000, resampler_type='Synchronous', enable_resampling=False), 'SAMPLERATE_CHANGE_NO_RESAMPLER'),
    ('sample rate and resampler removed', stereo(resampler={'type': 'Synchronous'}), stereo(samplerate=44100),
     'SAMPLERATE_CHANGE_NO_RESAMPLER'),
    ('gain step 6', with_filter('g', gain(-7.1)), with_filter('g', gain(-1.1)), None),
    ('gain step 6.1', with_filter('g', gain(-7.2)), with_filter('g', gain(-1.1)), 'LARGE_GAIN_JUMP'),
    ('gain step down 6.1', with_filter('g', gain(-1.1)), with_filter('g', gain(-7.2)), 'LARGE_GAIN_JUMP'),
    ('mixer step 6', *changed(put(*SOURCE, 'gain', value=-6.0)), None),
    ('mixer step 6.1', *changed(put(*SOURCE, 'gain', value=-6.1)), 'LARGE_GAIN_JUMP'),
    ('gain of -12 removed', with_filter('g', gain(-12)), stereo(), 'LARGE_GAIN_JUMP'),
    ('gain of -12 bypassed', with_filter('g', gain(-12)), stereo({'g': gain(-12)}), 'LARGE_GAIN_JUMP'),
    ('gain of -12 that was not used', stereo({'g': gain(-12)}), stereo(), None),
    ('capture channels', stereo(), stereo(capture={'type': 'File', 'channels': 1}), 'CHANNEL_COUNT_CHANGED'),
    ('playback channels', stereo(), stereo(playback={'type': 'File', 'channels': 8}), 'CHANNEL_COUNT_CHANGED'),
    *((f'slope {kind} {old} to {new}', with_filter('x', combo(kind + 'Lowpass', 80, old)),
       with_filter('x', combo(kind + 'Lowpass', 80, new)), code) for kind, old, new, code in (
        ('LinkwitzRiley', 4, 2, 'CROSSOVER_SLOPE_CHANGE'), ('Butterworth', 4, 2, 'CROSSOVER_SLOPE_CHANGE'),
        ('LinkwitzRiley', 2, 4, 'CROSSOVER_SLOPE_CHANGE'), ('LinkwitzRiley', 4, 4, None))),
    ('slope LR4 to BW4', with_filter('x', combo('LinkwitzRileyLowpass', 80)),
     with_filter('x', combo('ButterworthLowpass', 80)), 'CROSSOVER_SLOPE_CHANGE'),
    ('frequency only', with_filter('x', combo('LinkwitzRileyLowpass', 80)),
     with_filter('x', combo('LinkwitzRileyLowpass', 90)), None),
    ('two sections to one', stereo({'x': biquad('Lowpass', freq=80, q=0.7071)}, ['x', 'x']),
     stereo({'x': biquad('Lowpass', freq=80, q=0.7071)}, ['x']), 'CROSSOVER_SLOPE_CHANGE'),
    ('two sections to one filter', stereo({'x': biquad('Lowpass', freq=80, q=0.7071)}, ['x', 'x']),
     with_filter('y', combo('LinkwitzRileyLowpass', 80)), None),
])
class WarnGateTests(Case):
    def check(self, before, after, code):
        report = dm.evaluate_migration(before, after)
        self.assertEqual(report.codes(), [code] if code else [])
        self.assertEqual((report.verdict, report.blocked), ('WARN' if code else 'PASS', False))


class InfoTests(Case):
    def test_filters_that_cannot_be_judged(self):
        conv = {'type': 'Conv', 'parameters': {'type': 'Values', 'values': [1.0]}}
        free = biquad('Free', a1=0.0, a2=0.0, b0=1.0, b1=0.0, b2=0.0)
        others = [{'type': 'DiffEq', 'parameters': {'a': [1.0], 'b': [10.0]}}, {'type': 'Volume', 'parameters': {}},
                  {'type': 'Unknown', 'parameters': {'gain': 10}}, biquad('Unknown', freq=100, q=1, gain=10),
                  {'type': 'BiquadCombo', 'parameters': {'type': 'Unknown', 'gain': 10}},
                  biquad('GeneralNotch', freq_p=1000, freq_z=100, q_p=1.0),
                  biquad('Highpass', freq=30, q=10.0), biquad('Lowpass', freq=80, q=1.31)]
        for spec in (conv, free, *others):
            report = dm.evaluate_migration(stereo(), with_filter('c', spec))
            self.assertEqual((report.verdict, report.codes()), ('PASS', ['GAIN_NOT_JUDGED']))
            self.assertEqual(report.codes('INFO'), ['GAIN_NOT_JUDGED'])
            self.assertEqual(codes(with_filter('c', spec), with_filter('c', spec)), [])

    def test_filters_that_never_boost_are_not_listed(self):
        for spec in ({'type': 'Dither', 'parameters': {'type': 'Simple', 'bits': 16}}, biquad('Notch', freq=50, q=5),
                     biquad('Bandpass', freq=50, q=5), biquad('Allpass', freq=50, q=5), biquad('AllpassFO', freq=50),
                     biquad('Highpass', freq=30, q=0.7071), biquad('Lowpass', freq=80, q=0.5),
                     biquad('HighpassFO', freq=30), combo('ButterworthHighpass', 30, 8)):
            self.assertEqual(codes(stereo(), with_filter('c', spec)), [], spec)


@cases([
    ('unknown key', {'port_tune': 28}, 'unknown metadata key'), ('no mapping', [1], 'must be a mapping'),
    ('biamp text', {'biamp': 'yes'}, 'biamp'), ('ported 1', {'ported_sub': 1}, 'ported_sub'),
    ('limiter null', {'require_limiter': None}, 'require_limiter'),
    ('tuning bool', {'port_tune_hz': True}, 'port_tune'),
    ('tuning zero', {'port_tune_hz': 0}, 'port_tune_hz'), ('tuning nan', {'port_tune_hz': NAN}, 'finite'),
    ('cap text', {'play_cap_min': '240'}, 'play_cap_min'), ('cap negative', {'play_cap_min': -1}, 'play_cap_min'),
    ('cap inf', {'play_cap_min': INF}, 'finite'), ('restart bool', {'systemd_restart': False}, 'systemd_restart'),
    ('channels empty', {'tweeter_channels': []}, 'tweeter_channels'),
    ('channels text', {'sub_channels': '4'}, 'sub_ch'),
    ('channel bool', {'sub_channels': [True]}, 'sub_channels'),
    ('channel too high', {'tweeter_channels': [5]}, '0 to 4'),
])
class MetadataTests(Case):
    def check(self, metadata, message):
        self.refuses(message, dm.evaluate_migration, full(), full(), metadata)


# --- hash, plan, report -----------------------------------------------------------------------------------------------

class HashTests(Case):
    def test_known_value(self):
        self.assertEqual(dm.config_sha256({'b': 1, 'a': [1.5, None, True]}),
                         hashlib.sha256(b'{"a":[1.5,null,true],"b":1}').hexdigest())

    def test_key_order(self):
        def backwards(value):
            if isinstance(value, dict):
                return {key: backwards(value[key]) for key in reversed(value)}
            return [backwards(item) for item in value] if isinstance(value, list) else value

        self.assertNotEqual(json.dumps(full()), json.dumps(backwards(full())))
        self.assertEqual(dm.config_sha256(full()), dm.config_sha256(backwards(full())))

    def test_list_order_and_values_count(self):
        values = [{'a': [1, 2]}, {'a': [2, 1]}, {'a': [1, 2.5]}, {'b': [1, 2]}]
        self.assertEqual(len(set(map(dm.config_sha256, values))), 4)

    def test_yaml_and_json_have_the_same_hash(self):
        yaml = dm.load_dsp_config('# x\nfilters:\n  g: {type: Gain, parameters: {gain: -1.5}}\n')
        plain = dm.load_dsp_config('{"filters": {"g": {"parameters": {"gain": -1.5}, "type": "Gain"}}}')
        self.assertEqual(dm.config_sha256(yaml), dm.config_sha256(plain))

    def test_no_json(self):
        for value in ({'a': NAN}, {'a': INF}, {'a': {1}}):
            self.refuses('no canonical JSON', dm.config_sha256, value)


class PlanTests(Case):
    def plan(self, verdict='PASS', **hashes):
        before, after = full(), tweeter(2500)
        values = {'before_sha256': dm.config_sha256(before), 'after_sha256': dm.config_sha256(after), **hashes}
        return dm.build_cutover_plan(before, after, verdict=verdict, **values)

    def test_allowed_and_blocked(self):
        for verdict in ('PASS', 'WARN', 'FAIL'):
            plan = self.plan(verdict)
            self.assertEqual((plan['allowed'], plan['blocked']), (verdict != 'FAIL', verdict == 'FAIL'))

    def test_unknown_verdict(self):
        self.refuses('unknown verdict', self.plan, 'pass')

    def test_a_wrong_hash(self):
        for side in ('before', 'after'):
            self.refuses(f'{side}_sha256', self.plan, **{side + '_sha256': '0' * 64})

    def test_muted_from_before_the_write_until_after_the_check(self):
        actions = [item['action'] for item in self.plan()['steps']]
        self.assertLess(actions.index('mute_outputs'), actions.index('write_candidate_atomic'))
        self.assertEqual(actions[-2:], ['reload_and_zero_check', 'unmute_ramp'])

    def test_failures(self):
        plan = self.plan()
        self.assertEqual([item['on_failure'] for item in plan['steps']], ['abort'] + ['rollback'] * 5)
        self.assertNotIn('rollback', [item['on_failure'] for item in plan['rollback']])

    def test_outputs_of_both(self):
        before, after = stereo(), full()
        plan = dm.evaluate_migration(before, after).cutover_plan
        self.assertEqual(plan['steps'][1]['outputs'], [0, 1, 2, 3, 4])


class ReportTests(Case):
    def test_frozen(self):
        report = dm.evaluate_migration(full(), full())
        for name in ('verdict', 'blocked', 'applied'):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(report, name, None)

    def test_to_dict_is_a_copy(self):
        report = dm.evaluate_migration(full(), full(), {'title': 'x'})
        report.to_dict()['metadata']['title'] = 'y'
        report.to_dict()['diff']['filters']['added'].append('z')
        self.assertEqual((report.metadata, report.diff['filters']['added']), ({'title': 'x'}, []))

    def test_the_same_configuration(self):
        report = dm.evaluate_migration(full(), full())
        self.assertIn('the same', report.summary)
        self.assertIn('no difference', dm.render_text(report))

    def test_fail_comes_first(self):
        after = tweeter(500)
        after['devices']['samplerate'] = 96000
        self.assertEqual([item.severity for item in dm.evaluate_migration(full(), after).findings], ['FAIL', 'WARN'])

    def test_names_cannot_control_the_terminal_or_markdown(self):
        name = 'x\x1b[2J\n</details>`|\u00e9'
        report = dm.evaluate_migration(stereo(), with_filter(name, gain(1)))
        for text in (dm.render_text(report), dm.render_markdown(report)):
            self.assertNotIn('\x1b', text)
            self.assertTrue(text.isascii())
        self.assertNotRegex(dm.render_markdown(report), r'(?<!\\)</details')

    def test_every_kind_of_change_is_rendered(self):
        after = full()
        after['title'] = 'x'
        after['devices'].update(samplerate=96000, volume_ramp_time=1)
        after['devices']['playback'].update(channels=6, device='OTHER')
        after['filters']['new'] = gain(-1)
        after['filters']['sub_lowpass'] = biquad('Lowpass', freq=80, q=0.7)
        edge(after, 0).update(gain=-1.0, inverted=True)
        edge(after, 1).update(channel=0)
        after['pipeline'][2]['bypassed'] = True
        after['pipeline'].append(step(None, 'new'))
        text = dm.render_text(dm.evaluate_migration(full(), after))
        for part in ('samplerate: 48000 -> 96000', "'volume_ramp_time' changed", 'playback channels: 5 -> 6',
                     "'playback device' changed", "filter 'new' added",
                     "type 'BiquadCombo' -> 'Biquad'", '-1 dB, inverted changed',
                     "channel 0 -> dest 1 added", "channel 1 -> dest 1 removed", 'on all channels added',
                     'on [0, 1] bypassed', 'protection lost: limiter', "section 'title' changed"):
            self.assertIn(part, text)

    def test_a_delay_that_changes_with_the_rate(self):
        before, after = with_filter('f', delay(480, 'samples')), with_filter('f', delay(480, 'samples'))
        after['devices']['samplerate'] = 96000
        self.assertIn("filter 'f': delay -5 ms", dm.render_text(dm.evaluate_migration(before, after)))


# --- command line -----------------------------------------------------------------------------------------------------

def yaml(value, indent=0):
    """Enough block YAML to write a configuration."""
    pad = ' ' * indent
    if isinstance(value, dict) and value:
        return ''.join(f'{pad}{key}:' + (f'\n{yaml(item, indent + 2)}' if isinstance(item, (dict, list)) and item
                                         else f' {json.dumps(item)}\n') for key, item in value.items())
    return ''.join(f'{pad}-\n{yaml(item, indent + 2)}' if isinstance(item, (dict, list)) and item
                   else f'{pad}- {json.dumps(item)}\n' for item in value)


class CommandCase(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = dm.main([str(item) for item in argv])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def write(self, name, value):
        path = self.folder / name
        text = value if isinstance(value, str) else yaml(value) if name.endswith('.yml') else json.dumps(value)
        path.write_text(text, encoding='utf-8')
        return path

    def files(self, before, after, *argv, suffix='.json'):
        return self.main('--before', self.write('before' + suffix, before), '--after',
                         self.write('after' + suffix, after), *argv)

    def error(self, text, *argv):
        code, out, err = self.main(*argv)
        self.assertEqual((code, out), (2, ''), argv)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(text, err)


@cases([(f'{name} {style}', name, style) for name in EXPECTED for style in ('text', 'json', 'markdown')])
class PresetCommandTests(CommandCase):
    def check(self, name, style):
        flags = {'text': [], 'json': ['--json'], 'markdown': ['--emit-markdown']}[style]
        code, out, err = self.main('--preset', name, *flags)
        self.assertEqual((code, err), (int(EXPECTED[name][0] == 'FAIL'), ''))
        if style == 'json':
            plain = json.loads(out)
            self.assertEqual((plain['preset'], plain['verdict']), (name, EXPECTED[name][0]))
        else:
            self.assertIn(('# DSP migration: ' if style == 'markdown' else '') + EXPECTED[name][0], out)


class CommandTests(CommandCase):
    def test_list_presets(self):
        code, out, err = self.main('--list-presets')
        self.assertEqual((code, err, len(out.splitlines())), (0, '', 8))
        for line, (name, (verdict, _)) in zip(out.splitlines(), EXPECTED.items()):
            self.assertRegex(line, f'^{name} +{verdict} ')

    def test_list_presets_in_other_forms(self):
        self.assertEqual(json.loads(self.main('--list-presets', '--json')[1]), dm.list_presets())
        self.assertIn('- `limiter-removed` (FAIL)', self.main('--list-presets', '--emit-markdown')[1])

    def test_all(self):
        code, out, err = self.main('--all', '--json')
        self.assertEqual((code, err), (1, ''))              # some of them fail
        self.assertEqual({item['preset']: item['verdict'] for item in json.loads(out)},
                         {name: value[0] for name, value in EXPECTED.items()})
        for flags in ((), ('--emit-markdown',)):
            code, out, _ = self.main('--all', *flags)
            self.assertEqual(code, 1)
            for name in EXPECTED:
                self.assertIn(name, out)

    def test_files_in_json_and_yaml(self):
        for suffix in ('.json', '.yml'):
            for after, expected in ((full(), 0), (tweeter(799.9), 1)):
                code, out, err = self.files(full(), after, '--json', suffix=suffix)
                self.assertEqual((code, err), (expected, ''))
                self.assertEqual(json.loads(out)['after_sha256'], dm.config_sha256(after))

    def test_mixed_files(self):
        code, out, _ = self.main('--before', self.write('a.yml', full()), '--after', self.write('b.json', full()),
                                 '--json')
        plain = json.loads(out)
        self.assertEqual((code, plain['before_sha256']), (0, plain['after_sha256']))

    def test_biamp(self):
        self.assertEqual(self.files(stereo(), stereo())[0], 0)
        code, out, _ = self.files(stereo(), stereo(), '--biamp')
        self.assertEqual(code, 1)
        self.assertIn('TWEETER_HPF_MISSING', out)

    def test_port_tuning(self):
        self.assertEqual(self.files(full(), subsonic(20.9))[0], 0)
        self.assertEqual(self.files(full(), subsonic(20.9), '--port-tune-hz', 28)[0], 1)
        self.assertEqual(self.files(full(), subsonic(21), '--port-tune-hz', 28)[0], 0)

    def test_policy(self):
        for argv, code in ((('--play-cap-min', 240), 0), (('--play-cap-min', 241), 1), (('--systemd-restart', 'no'), 0),
                           (('--systemd-restart', 'always'), 1)):
            self.assertEqual(self.files(full(), full(), *argv)[0], code, argv)

    def test_metadata_precedence(self):
        path = self.write('meta.yml', 'play_cap_min: 300\nsystemd_restart: no\ntitle: "x"\n')
        code, out, _ = self.files(full(), full(), '--metadata', path, '--json')
        self.assertEqual((code, json.loads(out)['metadata']['systemd_restart']), (1, 'no'))
        self.assertEqual(self.files(full(), full(), '--metadata', path, '--metadata-json', '{"play_cap_min": 60}')[0],
                         0)
        self.assertEqual(self.files(full(), full(), '--metadata-json', '{"play_cap_min": 60}', '--play-cap-min',
                                    241)[0], 1)

    def test_metadata_with_presets(self):
        self.assertEqual(self.main('--preset', 'room-eq-cut-update', '--systemd-restart', 'always')[0], 1)

    def test_wrong_arguments(self):
        for text, *argv in (('exactly one',), ('exactly one', '--all', '--list-presets'),
                            ('exactly one', '--all', '--preset', 'x'), ('together', '--before', 'x'),
                            ('together', '--after', 'x'), ('exclude', '--all', '--json', '--emit-markdown'),
                            ('unknown preset', '--preset', 'x'), ('unrecognized', '--nope'), ('unrecognized', '--al'),
                            ('expected one argument', '--preset'), ('invalid float', '--port-tune-hz', 'x'),
                            ('finite', '--all', '--port-tune-hz', 'nan'),
                            ('play_cap_min', '--all', '--play-cap-min', '-1')):
            self.error(text, *argv)

    def test_missing_files(self):
        path = self.write('ok.json', full())
        for argv in (('--before', path, '--after', self.folder / 'none'),
        ('--before', self.folder / 'none', '--after', path),
                     ('--before', self.folder, '--after', path), ('--all', '--metadata', self.folder / 'none')):
            self.error('cannot read', *argv)

    def test_invalid_files(self):
        path = self.write('ok.json', full())
        for text, content in (('invalid JSON', '{"a": '), ('deeper', '{"a":' * 5000),
        ('deeper', '{"a":' + '[' * 200000),
                              ('invalid YAML', 'a: [1'), ('deeper', 'a: ' + '[' * 200000), ('tab', 'a:\n\tb: 1'),
                              ('mapping', '[]'), ('finite', '{"a": NaN}'), ('empty', ''),
                              ('required', '{"title": "x"}')):
            broken_path = self.write('broken', content)
            self.error(text, '--before', path, '--after', broken_path)
            self.error(text, '--before', broken_path, '--after', path, '--json')

    def test_invalid_metadata(self):
        for text, value in (('invalid JSON', '{'), ('object is required', '[1]'), ('object is required', '3'),
                            ('unknown metadata key', '{"x": 1}'), ('deeper', '[' * 5000), ('finite', '{"biamp": NaN}')):
            self.error(text, '--all', '--metadata-json', value)

    def test_help(self):
        code, out, err = self.main('--help')
        self.assertEqual((code, err), (0, ''))
        for flag in ('--list-presets', '--preset', '--all', '--before', '--after', '--metadata', '--metadata-json',
                     '--biamp', '--port-tune-hz', '--play-cap-min', '--systemd-restart', '--json', '--emit-markdown'):
            self.assertIn(flag, out)

    def test_a_closed_stdout(self):
        for name, code in (('sub-delay-refinement', 0), ('limiter-removed', 1)):
            with mock.patch.object(dm.sys, 'stdout', None):
                self.assertEqual(dm.main(['--preset', name]), code)


class ProcessTests(CommandCase):
    def module(self, *argv, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.dsp_migrator', *map(str, argv)], cwd=ROOT,
                              text=True, timeout=60, stderr=subprocess.PIPE, **options)

    def test_exit_codes(self):
        for argv, code in ((('--list-presets',), 0), (('--preset', 'room-eq-cut-update'), 0),
                           (('--preset', 'sample-rate-switch'), 0), (('--preset', 'limiter-removed'), 1),
                           (('--all', '--json'), 1)):
            done = self.module(*argv, stdout=subprocess.PIPE)
            self.assertEqual((done.returncode, done.stderr), (code, ''), argv)
            self.assertTrue(done.stdout)

    def test_deep_json(self):
        path, deep = self.write('ok.json', full()), self.write('deep.json', '{"a":' * 100000)
        done = self.module('--before', path, '--after', deep, stdout=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_a_closed_stderr(self):
        # The error must not go to stdout instead, where a reader expects the report.
        for argv in (('--preset', 'unknown'), ('--nope',)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(dm.sys, 'stderr', None):
                try:
                    code = dm.main(list(argv))
                except SystemExit as stop:
                    code = stop.code
            self.assertEqual((code, out.getvalue()), (2, ''), argv)


@cases([
    ('help', 0, '--help'), ('list', 0, '--list-presets'), ('list as json', 0, '--list-presets', '--json'),
    ('all', 1, '--all'), ('all as json', 1, '--all', '--json'), ('all as markdown', 1, '--all', '--emit-markdown'),
    ('pass', 0, '--preset', 'room-eq-cut-update'), ('warn as json', 0, '--preset', 'sample-rate-switch', '--json'),
    ('fail', 1, '--preset', 'limiter-removed'), ('fail as json', 1, '--preset', 'limiter-removed', '--json'),
    ('fail as markdown', 1, '--preset', 'limiter-removed', '--emit-markdown'),
])
class BrokenPipeTests(ProcessTests):
    # Only its own cases, not those of the parent class again.
    test_exit_codes = test_deep_json = test_a_closed_stderr = None

    def check(self, code, *argv):
        """A pipe without a reader: no traceback, and the verdict still counts."""
        read, write = os.pipe()
        os.close(read)
        try:
            done = self.module(*argv, stdout=write)
        finally:
            os.close(write)
        self.assertEqual((done.returncode, done.stderr), (code, ''))

    def test_invalid_input(self):
        read, write = os.pipe()
        os.close(read)
        try:
            done = self.module('--preset', 'unknown', stdout=write)
        finally:
            os.close(write)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_invalid_input_with_stderr_in_the_same_pipe(self):
        for argv in (('--preset', 'unknown'), ('--nope',)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.dsp_migrator', *argv], cwd=ROOT,
                                      timeout=60, stdout=write, stderr=write)
            finally:
                os.close(write)
            self.assertEqual(done.returncode, 2, argv)


# --- module -----------------------------------------------------------------------------------------------------------

class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom) and not node.level}
        self.assertLessEqual({name.split('.')[0] for name in names}, sys.stdlib_module_names)
        self.assertFalse(names & {'subprocess', 'socket', 'urllib', 'http'})

    def test_no_host_values(self):
        path = ROOT / 'scripts/check-no-host-values.py'
        spec = importlib.util.spec_from_file_location('check_no_host_values', path)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        address = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/(?:home|Users)/\w|\.ts\.net\b')
        for path in (MODULE, Path(__file__)):
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                self.assertIsNone(checker.PATTERN.search(line), f'{path.name}:{number}')
                self.assertIsNone(address.search(line), f'{path.name}:{number}')

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_limits_are_those_of_the_compiler(self):
        self.assertEqual((dm.DELAY_MIN_MS, dm.DELAY_MAX_MS), audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(dm.TWEETER_HPF_MIN_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual((dm.LIMITER_MIN_DBFS, dm.LIMITER_MAX_DBFS), (-12.0, -0.1))
        threshold = audio_config.DEFAULT_PROTECTION['limiter_db']
        self.assertTrue(dm.LIMITER_MIN_DBFS <= threshold <= dm.LIMITER_MAX_DBFS)
        self.assertEqual({audio_config.EQ_LIMITS['gain'][1], audio_config.SHELF_LIMITS['gain'][1]}, {0})

    def test_the_error_is_a_value_error(self):
        self.assertTrue(issubclass(dm.DspMigratorError, ValueError))


if __name__ == '__main__':
    unittest.main()
