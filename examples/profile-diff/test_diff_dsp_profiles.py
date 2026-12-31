#!/usr/bin/env python3
"""Tests of diff_dsp_profiles.py. Standard library only.

  python3 -m unittest discover -s examples/profile-diff -p 'test_*.py' -v

What the script prints is compared with what the advisor returns for the same inputs. All values are made up.
"""
import ast
import contextlib
import copy
import functools
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'profile-diff' / 'diff_dsp_profiles.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import profile_diff_advisor as advisor  # noqa: E402

# Preset: (status, the checks that are not a pass)
EXPECTED = {
    'cut-only-room-mode-peq-refinement-pass': ('PASS', []),
    'sub-delay-trim-pass': ('PASS', []),
    'limiter-relaxation-warn': ('WARN', ['limiter_headroom_regression']),
    'tweeter-slope-lowered-warn': ('WARN', ['tweeter_hpf_slope']),
    'positive-peq-boost-fail': ('FAIL', ['positive_peq_boost']),
    'biamp-tweeter-hpf-below-800-fail': ('FAIL', ['tweeter_hpf_regression']),
    'limiter-ceiling-above-minus-0.1-fail': ('FAIL', ['limiter_headroom_regression']),
    'negative-sub-delay-fail': ('FAIL', ['negative_delay']),
    'ported-sub-subsonic-removed-fail': ('FAIL', ['subsonic_hpf_regression']),
    'measurement-ceiling-raised-fail': ('FAIL', ['measurement_ceiling_violation'])}
PEQ, DELAY, LIMITER, SLOPE, BOOST, TWEETER, CEILING_FAIL, NEGATIVE, SUBSONIC, MEASUREMENT = EXPECTED
ERROR = r'\Aerror: [^\n]+\n\Z'
CEILING = 'max_safe_ceiling_dbfs'

BIAMP = {'topology': 'biamp', 'limiter_ceiling_dbfs': -3, 'tweeter_highpass_hz': 2000,
         'tweeter_highpass_slope_db_per_oct': 24}
PORTED = {'topology': '2.1', 'limiter_ceiling_dbfs': -3, 'sub_ported': True, 'port_tuning_hz': 30,
          'subsonic_highpass_hz': 25, 'delays_ms': {'left': 0, 'sub': 2}}

spec = importlib.util.spec_from_file_location('diff_dsp_profiles', SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = script.main([str(arg) for arg in args])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def strict_json(text):
    def refuse(name):
        raise AssertionError(f'{name} in the JSON')
    return json.loads(text, parse_constant=refuse)


def normal(value):
    return json.loads(json.dumps(value, allow_nan=False))


def data(*args):
    code, out, err = call(*args, '--json')
    if err:
        raise AssertionError(err)
    result = strict_json(out)
    if code != (result['status'] == 'FAIL') or code != result['exit_code']:
        raise AssertionError(f"exit {code} with status {result['status']}")
    return result


def text(*args):
    code, out, err = call(*args)
    if err or code not in (0, 1):
        raise AssertionError((code, err))
    return out


def words(value):
    return ' '.join(value.split())


def troubles(result):
    return [check['name'] for check in result['diff']['checks'] if check['status'] != 'pass']


def level(result, name):
    return {check['name']: check['status'] for check in result['diff']['checks']}[name]


class Case(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, value, name='profile.json'):
        """A file with this value as JSON, or with this text or these bytes as they are."""
        path = self.folder / name
        raw = value if isinstance(value, bytes) else (value if isinstance(value, str) else json.dumps(value)).encode()
        path.write_bytes(raw)
        return str(path)

    def pair(self, before, after):
        return '--before', self.file(before, 'before.json'), '--after', self.file(after, 'after.json')

    def payload(self, before, after, **more):
        return '--input', self.file({'before': before, 'after': after, **more}, 'payload.json')

    def assert_advisor(self, result, payload):
        """The embedded payload and reports are exactly those of the advisor."""
        self.assertEqual(result['payload'], normal(payload))
        self.assertEqual(result['diff'], normal(advisor.diff_audio_profiles(payload)))
        self.assertEqual(result['plan'], normal(advisor.plan_safe_migration(payload)))
        self.assertEqual(result['status'], result['diff']['status'].upper())

    def assert_refused(self, *args, says=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(says, err)


class Presets(Case):
    def assert_preset(self, name):
        status, expected = EXPECTED[name]
        result = data('--preset', name)
        self.assertEqual((result['source']['preset'], result['status']), (name, status))
        self.assertEqual(result['exit_code'], int(status == 'FAIL'))
        self.assertEqual(troubles(result), expected)
        code, out, err = call('--preset', name)
        self.assertEqual((code, err), (int(status == 'FAIL'), ''))
        self.assertIn(f'\nOVERALL STATUS: {status}\n', out)
        return result

    def test_names(self):
        self.assertEqual(list(script.PRESETS), list(EXPECTED))

    def test_names_end_with_their_status(self):
        for name, (status, _) in EXPECTED.items():
            self.assertTrue(name.endswith('-' + status.lower()), name)

    def test_every_status_is_covered(self):
        self.assertEqual({status for status, _ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_room_mode_refinement_passes(self):
        counts = self.assert_preset(PEQ)['diff']['deltas']['peq_bands']['counts']
        self.assertEqual(counts, {'added': 1, 'removed': 0, 'modified': 1, 'unchanged': 0})

    def test_delay_trim_passes(self):
        self.assertEqual(self.assert_preset(DELAY)['diff']['deltas']['delays_ms']['sub']['delta'], 0.4)

    def test_limiter_relaxation_warns(self):
        self.assertEqual(self.assert_preset(LIMITER)['diff']['deltas']['limiter_ceiling_dbfs']['delta'], 1.5)

    def test_lowered_slope_warns(self):
        self.assertEqual(self.assert_preset(SLOPE)['migration_verdict'], 'review_changes')

    def test_boost_fails(self):
        self.assertEqual(self.assert_preset(BOOST)['diff']['deltas']['peq_bands']['highest_band_gain_after_db'], 2)

    def test_low_tweeter_highpass_fails(self):
        self.assertEqual(self.assert_preset(TWEETER)['diff']['inputs']['after']['tweeter_highpass_hz'], 700)

    def test_high_limiter_ceiling_fails(self):
        self.assertIn('above the safe ceiling of -0.1 dBFS',
                      self.assert_preset(CEILING_FAIL)['diff']['violations'][0])

    def test_high_limiter_ceiling_fails_only_by_the_default_ceiling(self):
        payload = {**data('--preset', CEILING_FAIL)['payload'], CEILING: None}
        self.assertEqual(advisor.diff_audio_profiles(payload)['status'], 'warn')

    def test_negative_delay_fails(self):
        self.assertIn('sub (-1.5 ms)', self.assert_preset(NEGATIVE)['diff']['violations'][0])

    def test_removed_subsonic_highpass_fails(self):
        self.assertEqual(self.assert_preset(SUBSONIC)['diff']['changed_fields'], ['subsonic_highpass_hz'])

    def test_raised_measurement_ceiling_fails(self):
        self.assertEqual(self.assert_preset(MEASUREMENT)['migration_verdict'], 'safety_regression_blocked')

    def test_default_is_a_pass(self):
        self.assertEqual(call(), call('--preset', PEQ))
        self.assertEqual(data()['status'], 'PASS')

    def test_reports_are_those_of_the_advisor(self):
        for name, preset in script.PRESETS.items():
            with self.subTest(name):
                payload = {key: value for key, value in preset.items() if key != 'description'}
                payload.setdefault(CEILING, -0.1)
                self.assert_advisor(data('--preset', name), payload)

    def test_only_what_the_name_says_changes(self):
        for name in EXPECTED:
            self.assertEqual(len(data('--preset', name)['diff']['changed_fields']), 1, name)

    def test_before_alone_is_safe(self):
        """The profile in use of every preset is a sound one, so that the change alone makes the status."""
        for name, preset in script.PRESETS.items():
            same = {'before': preset['before'], 'after': preset['before'], CEILING: preset.get(CEILING, -0.1)}
            self.assertEqual(advisor.diff_audio_profiles(same)['status'], 'pass', name)

    def test_self_check_confirms_every_preset(self):
        for name in EXPECTED:
            for audit in data('--preset', name)['self_check'].values():
                self.assertTrue(audit['ok'], audit['violations'])

    def test_values_are_marked_as_illustrative(self):
        for name in EXPECTED:
            self.assertIn('ILLUSTRATIVE EXAMPLE VALUES, not measurements', text('--preset', name))
            self.assertIn('illustrative', data('--preset', name)['values_note'])

    def test_descriptions(self):
        for name, preset in script.PRESETS.items():
            self.assertEqual(data('--preset', name)['source']['description'], preset['description'])
            self.assertIn(words(preset['description']), words(text('--preset', name)))


class All(Case):
    def test_worst_status_decides(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))

    def test_text_lists_every_status(self):
        out = text('--all')
        for name, (status, _) in EXPECTED.items():
            self.assertIn(f'\n  [{status}] {name}\n', out)

    def test_json_has_every_result(self):
        result = data('--all')
        self.assertEqual(result['results'], [data('--preset', name) for name in EXPECTED])
        self.assertEqual(result['kind'], 'dsp_profile_checks')

    def test_json_states_that_nothing_was_applied(self):
        result = data('--all')
        self.assertEqual((result['read_only'], result['applied'], result['live_sound_changed']), (True, False, False))

    def test_exit_status_without_a_failure(self):
        for name, status in ((DELAY, 'PASS'), (SLOPE, 'WARN')):
            with mock.patch.object(script, 'PRESETS', {key: script.PRESETS[key] for key in (PEQ, name)}):
                self.assertEqual((data('--all')['status'], call('--all')[0]), (status, 0))

    def test_refuses_overrides(self):
        self.assert_refused('--all', '--after-sub-delay-ms', '1', says='--after-sub-delay-ms: cannot be combined')
        self.assert_refused('--all', '--max-safe-ceiling-dbfs', '-1', says='cannot be combined with --all')

    def test_refuses_other_inputs(self):
        self.assert_refused('--all', '--preset', PEQ, says='not allowed with')
        self.assert_refused('--all', '--input', 'x.json', says='not allowed with')
        self.assert_refused('--all', '--before', 'a', '--after', 'b', says='cannot be combined with --all')


class Listing(Case):
    def listing(self):
        return strict_json(call('--list-presets', '--json')[1])

    def test_exit_status_is_0_although_presets_fail(self):
        code, _, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))

    def test_text_has_every_preset(self):
        out = words(text('--list-presets'))
        for name, (status, _) in EXPECTED.items():
            self.assertIn(f"{name} [{status}]: {script.PRESETS[name]['description']}", out)

    def test_text_marks_the_default_and_the_values(self):
        out = text('--list-presets')
        self.assertEqual(out.count('(default)'), 1)
        self.assertIn('illustrative example values, not measurements', out)

    def test_text_shows_the_ceiling_and_its_source(self):
        out = words(text('--list-presets'))
        self.assertEqual(out.count('allowed: -0.1 dBFS, default'), 9)
        self.assertEqual(out.count('allowed: -1 dBFS, from the preset'), 1)

    def test_json(self):
        result = self.listing()
        self.assertEqual({item['preset']: item['status'] for item in result['presets']},
                         {name: status for name, (status, _) in EXPECTED.items()})
        self.assertEqual((result['default'], result['illustrative_values']), (PEQ, True))

    def test_json_exit_codes(self):
        for item in self.listing()['presets']:
            self.assertEqual(item['exit_code'], call('--preset', item['preset'])[0])

    def test_json_shows_the_ceiling_and_its_source(self):
        shown = {item['preset']: item[CEILING] for item in self.listing()['presets']}
        self.assertEqual(shown.pop(LIMITER), {'value': -1, 'source': 'preset'})
        for item in shown.values():
            self.assertEqual(item, {'value': -0.1, 'source': 'garage_audio_default'})

    def test_json_payloads_work_as_an_input_file(self):
        for item in self.listing()['presets']:
            result = data('--input', self.file(item['payload']))
            self.assertEqual((result['status'], result['diff']),
                             (item['status'], data('--preset', item['preset'])['diff']))

    def test_format_json(self):
        self.assertEqual(call('--list-presets', '--format', 'json'), call('--list-presets', '--json'))

    def test_refuses_everything_else(self):
        self.assert_refused('--list-presets', '--preset', PEQ, says='not allowed with')
        self.assert_refused('--list-presets', '--all', says='not allowed with')
        self.assert_refused('--list-presets', '--input', 'x', says='not allowed with')
        self.assert_refused('--list-presets', '--after', 'x', says='cannot be combined with --list-presets')
        self.assert_refused('--list-presets', '--after-port-tuning-hz', '30', says='cannot be combined')


class Files(Case):
    def test_pass(self):
        after = {**PORTED, 'limiter_ceiling_dbfs': -4}
        result = data(*self.pair(PORTED, after))
        self.assertEqual(result['status'], 'PASS')
        self.assert_advisor(result, {'before': PORTED, 'after': after, CEILING: -0.1})

    def test_warn(self):
        after = {**PORTED, 'limiter_ceiling_dbfs': -2}
        self.assertEqual(data(*self.pair(PORTED, after))['status'], 'WARN')
        self.assertEqual(call(*self.pair(PORTED, after))[0], 0)

    def test_fail(self):
        after = {**BIAMP, 'tweeter_highpass_hz': 0}
        result = data(*self.pair(BIAMP, after))
        self.assertEqual(troubles(result), ['tweeter_hpf_regression'])
        self.assertEqual(call(*self.pair(BIAMP, after))[0], 1)

    def test_same_profile_twice(self):
        result = data(*self.pair(BIAMP, BIAMP))
        self.assertEqual((result['status'], result['diff']['changed_fields']), ('PASS', []))
        self.assertIn('Changes:\n  - none\n', text(*self.pair(BIAMP, BIAMP)))

    def test_before_and_after_are_not_swapped(self):
        lower, higher = {'limiter_ceiling_dbfs': -6}, {'limiter_ceiling_dbfs': -3}
        self.assertEqual(data(*self.pair(lower, higher))['status'], 'WARN')
        self.assertEqual(data(*self.pair(higher, lower))['status'], 'PASS')

    def test_order_of_the_options_does_not_matter(self):
        before, one, after, two = self.pair(BIAMP, PORTED)
        self.assertEqual(call(before, one, after, two), call(after, two, before, one))

    def test_source_has_only_the_file_names(self):
        args = self.pair(PORTED, PORTED)
        source = data(*args)['source']
        self.assertEqual(source, {'type': 'files', 'preset': None, 'description': None,
                                  'files': {'before': 'before.json', 'after': 'after.json'}})
        for out in (text(*args), call(*args, '--json')[1]):
            self.assertNotIn(str(self.folder), out)
        self.assertIn('File (before): before.json\nFile (after): after.json\n', text(*args))

    def test_no_preset_note(self):
        args = self.pair(PORTED, PORTED)
        self.assertIsNone(data(*args)['values_note'])
        self.assertNotIn('ILLUSTRATIVE', text(*args))

    def test_payload_file(self):
        after = {**PORTED, 'delays_ms': {'left': 0, 'sub': 2.5}}
        result = data(*self.payload(PORTED, after, notes='second try'))
        self.assertEqual((result['status'], result['source']['files']), ('PASS', {'input': 'payload.json'}))
        self.assert_advisor(result, {'before': PORTED, 'after': after, 'notes': 'second try', CEILING: -0.1})

    def test_payload_file_equals_two_files(self):
        after = {**PORTED, 'subsonic_highpass_hz': 15}
        one, two = data(*self.payload(PORTED, after)), data(*self.pair(PORTED, after))
        for part in ('status', 'payload', 'diff', 'plan', 'self_check'):
            self.assertEqual(one[part], two[part])

    def test_notes_are_shown(self):
        self.assertIn('Notes: second try\n', text(*self.payload(PORTED, PORTED, notes='second\ntry')))

    def test_null_is_not_stated(self):
        result = data(*self.pair(PORTED, {**PORTED, 'subsonic_highpass_hz': None}))
        self.assertEqual(troubles(result), ['subsonic_hpf_regression'])

    def test_byte_order_mark(self):
        raw = b'\xef\xbb\xbf' + json.dumps(PORTED).encode()
        self.assertEqual(data('--before', self.file(raw, 'a'), '--after', self.file(PORTED, 'b'))['status'], 'PASS')

    def test_examples_of_the_docstring_and_help_are_read(self):
        found = re.search(r'\n  (\{"topology.*?\n.*?\n.*?-12\})\n', script.__doc__)[1]
        args = self.pair(json.loads(found), json.loads(found))
        self.assertEqual(data(*args)['status'], 'PASS')
        found = re.search(r'(\{"topology.*?\n.*?\]\})\n', call('--help')[1])[1]
        self.assertEqual(data(*self.pair(json.loads(found), json.loads(found)))['status'], 'PASS')

    def test_files_are_not_changed(self):
        args = self.pair(PORTED, PORTED)
        before = {path: path.read_bytes() for path in self.folder.iterdir()}
        call(*args, '--after-sub-delay-ms', '4')
        self.assertEqual({path: path.read_bytes() for path in self.folder.iterdir()}, before)

    def test_unusual_file_name(self):
        name = 'a\x1b[31m b.json'
        out = text('--input', self.file({'before': PORTED, 'after': PORTED}, name))
        self.assertIn('File (input): a?[31m b.json\n', out)


class MaxSafeCeiling(Case):
    def shown(self, *args):
        return data(*args)[CEILING]

    def test_default(self):
        args = self.pair(PORTED, PORTED)
        self.assertEqual(self.shown(*args), {'value': -0.1, 'source': 'garage_audio_default'})
        self.assertIn('allowed: -0.1 dBFS (default, the highest of the live limiter)', text(*args))

    def test_default_of_a_payload_file(self):
        for more in ({}, {CEILING: None}):
            self.assertEqual(self.shown(*self.payload(PORTED, PORTED, **more))['source'], 'garage_audio_default')

    def test_from_the_input_file(self):
        args = self.payload(PORTED, PORTED, **{CEILING: -2})
        self.assertEqual(self.shown(*args), {'value': -2, 'source': 'input'})
        self.assertIn('allowed: -2 dBFS (from the input file)', text(*args))

    def test_from_the_preset(self):
        self.assertEqual(self.shown('--preset', LIMITER), {'value': -1, 'source': 'preset'})

    def test_from_the_option(self):
        for args in (('--preset', LIMITER), self.payload(PORTED, PORTED, **{CEILING: -2}), self.pair(PORTED, PORTED)):
            self.assertEqual(self.shown(*args, '--max-safe-ceiling-dbfs', '-3'), {'value': -3, 'source': 'option'})

    def test_option_equal_to_the_default_is_still_an_option(self):
        self.assertEqual(self.shown('--max-safe-ceiling-dbfs', '-0.1')['source'], 'option')

    def test_a_stricter_option_makes_the_advisor_fail(self):
        result = data('--preset', LIMITER, '--max-safe-ceiling-dbfs', '-2')
        self.assertEqual((result['status'], troubles(result)), ('FAIL', ['limiter_headroom_regression']))

    def test_zero_is_kept(self):
        after = {'limiter_ceiling_dbfs': -0.05}
        self.assertEqual(self.shown(*self.payload(after, after, **{CEILING: 0})), {'value': 0, 'source': 'input'})
        self.assertEqual(data(*self.payload(after, after, **{CEILING: 0}))['status'], 'PASS')
        self.assertEqual(data(*self.pair(after, after))['status'], 'FAIL')

    def test_value_reaches_the_advisor(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['diff']['inputs'][CEILING], result[CEILING]['value'])
            self.assertEqual(result['payload'][CEILING], result[CEILING]['value'])

    def test_a_missing_limiter_warns(self):
        silent = {'topology': '2.0'}
        self.assertEqual(troubles(data(*self.pair(silent, silent))), ['limiter_headroom_regression'])


class Overrides(Case):
    def assert_override(self, preset, option, value, status):
        """The option changes one value of ``after``, and the result is that of a direct call."""
        name = option[2:].replace('-', '_')
        field = script.AFTER_OPTIONS[name][0]
        result, plain = data('--preset', preset, option, value), data('--preset', preset)
        payload = copy.deepcopy(plain['payload'])
        if field == 'delays_ms':
            payload['after'][field]['sub'] = float(value)
        else:
            payload['after'][field] = float(value)
        self.assert_advisor(result, payload)
        self.assertEqual(result['overrides'], {name: float(value)})
        self.assertEqual(result['payload']['before'], plain['payload']['before'])
        self.assertEqual(result['status'], status)
        self.assertIn(f'Overrides:\n  {option} {value}\n', text('--preset', preset, option, value))
        return result

    def test_limiter_repairs_a_failure(self):
        self.assert_override(CEILING_FAIL, '--after-limiter-ceiling-dbfs', '-1', 'PASS')

    def test_limiter_breaks_a_pass(self):
        self.assert_override(PEQ, '--after-limiter-ceiling-dbfs', '0.5', 'FAIL')

    def test_limiter_warns(self):
        self.assert_override(PEQ, '--after-limiter-ceiling-dbfs', '-2', 'WARN')

    def test_tweeter_highpass_repairs_a_failure(self):
        self.assert_override(TWEETER, '--after-tweeter-highpass-hz', '2200', 'PASS')

    def test_tweeter_highpass_off(self):
        self.assert_override(SLOPE, '--after-tweeter-highpass-hz', '0', 'FAIL')

    def test_slope(self):
        self.assert_override(SLOPE, '--after-tweeter-highpass-slope-db-per-oct', '24', 'PASS')
        self.assert_override(SLOPE, '--after-tweeter-highpass-slope-db-per-oct', '6', 'FAIL')

    def test_subsonic_highpass_repairs_a_failure(self):
        self.assert_override(SUBSONIC, '--after-subsonic-highpass-hz', '22', 'PASS')

    def test_subsonic_highpass_too_low(self):
        self.assert_override(SUBSONIC, '--after-subsonic-highpass-hz', '15', 'FAIL')

    def test_port_tuning(self):
        self.assert_override(SUBSONIC, '--after-port-tuning-hz', '40', 'FAIL')
        self.assertEqual(data('--preset', SUBSONIC, '--after-port-tuning-hz', '40', '--after-subsonic-highpass-hz',
                              '22')['status'], 'FAIL')

    def test_playback_cap(self):
        self.assert_override(PEQ, '--after-playback-cap-minutes', '300', 'FAIL')

    def test_measurement_ceiling(self):
        self.assert_override(MEASUREMENT, '--after-measurement-ceiling-dbfs', '-18', 'PASS')

    def test_target_curve_tilt(self):
        self.assert_override(PEQ, '--after-target-curve-tilt-db-per-oct', '-1.5', 'PASS')

    def test_sub_delay(self):
        self.assert_override(NEGATIVE, '--after-sub-delay-ms', '2.5', 'PASS')
        self.assert_override(DELAY, '--after-sub-delay-ms', '-0.5', 'FAIL')

    def test_sub_delay_keeps_the_other_channels(self):
        after = data('--preset', DELAY, '--after-sub-delay-ms', '1')['payload']['after']
        self.assertEqual(after['delays_ms'], {'left': 0, 'right': 0.4, 'sub': 1})

    def test_sub_delay_adds_the_channel(self):
        for delays in ({}, {'delays_ms': None}, {'delays_ms': {'left': 0}}):
            result = data(*self.pair(BIAMP, {**BIAMP, **delays}), '--after-sub-delay-ms', '1')
            self.assertEqual(result['diff']['deltas']['delays_ms']['sub']['change'], 'added')

    def test_several_at_once(self):
        result = data('--preset', CEILING_FAIL, '--after-limiter-ceiling-dbfs', '-2', '--after-sub-delay-ms', '1',
                      '--max-safe-ceiling-dbfs', '-1.5')
        self.assertEqual(result['overrides'],
                         {'after_limiter_ceiling_dbfs': -2, 'after_sub_delay_ms': 1, CEILING: -1.5})
        self.assertEqual(result['status'], 'PASS')

    def test_on_two_files(self):
        args = self.pair(BIAMP, BIAMP)
        self.assertEqual(data(*args, '--after-tweeter-highpass-hz', '700')['status'], 'FAIL')
        self.assertEqual(data(*args)['status'], 'PASS')

    def test_on_a_payload_file(self):
        args = self.payload(PORTED, {**PORTED, 'subsonic_highpass_hz': 5})
        self.assertEqual(data(*args)['status'], 'FAIL')
        self.assertEqual(data(*args, '--after-subsonic-highpass-hz', '25')['status'], 'PASS')

    def test_alone_they_change_the_default_preset(self):
        self.assertEqual(call('--after-sub-delay-ms', '3'), call('--preset', PEQ, '--after-sub-delay-ms', '3'))

    def test_equals_sign_and_exponent(self):
        self.assertEqual(call('--after-limiter-ceiling-dbfs=-4e0'), call('--after-limiter-ceiling-dbfs', '-4'))

    def test_no_negative_zero(self):
        self.assertNotIn('-0.0,', call('--after-sub-delay-ms=-0', '--json')[1])

    def test_presets_stay_unchanged(self):
        before = copy.deepcopy(script.PRESETS)
        for name in EXPECTED:
            call('--preset', name, '--after-sub-delay-ms', '9', '--after-limiter-ceiling-dbfs', '-9')
        self.assertEqual(script.PRESETS, before)

    def test_every_numeric_field_of_the_advisor_has_an_option(self):
        fields = {field for field, *_ in script.AFTER_OPTIONS.values()}
        self.assertEqual(fields, {*advisor._NUMBERS, 'delays_ms'})


class Boundaries(Case):
    """A value exactly on a limit is still on the better side, and the next one is not."""

    def check_level(self, before, after, name):
        return level(data(*self.pair(before, after)), name)

    def test_tweeter_at_800_hz(self):
        for value, expected in ((800, 'pass'), (math.nextafter(800, 0), 'fail'), (801, 'pass')):
            profile = {**BIAMP, 'tweeter_highpass_hz': value}
            self.assertEqual(self.check_level(profile, profile, 'tweeter_hpf_regression'), expected)

    def test_tweeter_down_by_a_third_of_an_octave(self):
        third = 2000 / 2 ** (1 / 3)
        for value, expected in ((third, 'warn'), (third - 0.01, 'fail'), (1999, 'warn'), (2000, 'pass')):
            self.assertEqual(self.check_level(BIAMP, {**BIAMP, 'tweeter_highpass_hz': value},
                                              'tweeter_hpf_regression'), expected)

    def test_slope_of_12_db(self):
        for value, expected in ((12, 'warn'), (11.99, 'fail'), (24, 'pass')):
            self.assertEqual(self.check_level(BIAMP, {**BIAMP, 'tweeter_highpass_slope_db_per_oct': value},
                                              'tweeter_hpf_slope'), expected)

    def test_limiter_at_minus_0_1(self):
        for value, expected in ((-0.1, 'pass'), (math.nextafter(-0.1, 0), 'fail'), (-0.11, 'pass'), (0, 'fail')):
            profile = {'limiter_ceiling_dbfs': value}
            self.assertEqual(self.check_level(profile, profile, 'limiter_headroom_regression'), expected)

    def test_limiter_raised_to_exactly_minus_0_1(self):
        self.assertEqual(self.check_level({'limiter_ceiling_dbfs': -1}, {'limiter_ceiling_dbfs': -0.1},
                                          'limiter_headroom_regression'), 'warn')

    def test_limiter_at_minus_0_1_by_option(self):
        self.assertEqual(data('--preset', CEILING_FAIL, '--after-limiter-ceiling-dbfs', '-0.1')['status'], 'WARN')
        self.assertEqual(data('--preset', CEILING_FAIL, '--after-limiter-ceiling-dbfs', '-0.09')['status'], 'FAIL')

    def test_delay_of_0(self):
        for value, expected in ((0, 'pass'), (-0.0, 'pass'), (-0.001, 'fail')):
            self.assertEqual(self.check_level(PORTED, {**PORTED, 'delays_ms': {'sub': value}}, 'negative_delay'),
                             expected)

    def test_peq_of_0(self):
        for value, expected in ((0, 'pass'), (0.01, 'fail'), (-0.01, 'pass')):
            after = {**PORTED, 'peq_bands': [{'freq_hz': 50, 'gain_db': value, 'q': 2}]}
            self.assertEqual(self.check_level(PORTED, after, 'positive_peq_boost'), expected)

    def test_subsonic_at_0_65_of_the_tuning(self):
        for value, expected in ((0.65 * 30, 'pass'), (19.49, 'fail'), (30, 'pass')):
            self.assertEqual(self.check_level(PORTED, {**PORTED, 'subsonic_highpass_hz': value},
                                              'subsonic_hpf_regression'), expected)

    def test_playback_cap_of_240_minutes(self):
        for value, expected in ((240, 'pass'), (240.1, 'fail'), (0, 'fail'), (0.1, 'pass')):
            profile = {**PORTED, 'playback_cap_minutes': value}
            self.assertEqual(self.check_level(profile, profile, 'play_cap_violation'), expected)

    def test_measurement_at_minus_12(self):
        for value, expected in ((-12, 'pass'), (-11.99, 'fail')):
            profile = {**PORTED, 'measurement_ceiling_dbfs': value}
            self.assertEqual(self.check_level(profile, profile, 'measurement_ceiling_violation'), expected)

    def test_ends_of_every_option(self):
        for name, (_, (low, high), *_) in {**script.AFTER_OPTIONS,
                                          CEILING: (None, advisor.SAFE_CEILING_DBFS)}.items():
            with self.subTest(name):
                for value in (low, high):
                    self.assertEqual(data(f'{script.option(name)}={value!r}')['overrides'], {name: value})
                for value in (math.nextafter(low, -math.inf), math.nextafter(high, math.inf)):
                    self.assert_refused(f'{script.option(name)}={value!r}', says=f'{script.option(name)}: ')


class Output(Case):
    def test_json_structure(self):
        self.assertEqual(set(data()), {
            'schema_version', 'kind', 'read_only', 'applied', 'live_sound_changed', 'status', 'exit_code',
            'migration_verdict', 'source', 'overrides', CEILING, 'payload', 'diff', 'plan', 'self_check', 'not_judged',
            'values_note'})
        self.assertEqual((data()['schema_version'], data()['kind']), (1, 'dsp_profile_check'))

    def test_json_states_that_nothing_was_applied(self):
        result = data()
        for part in (result, result['diff'], result['plan']):
            self.assertIs(part['applied'], False)
            self.assertIs(part['live_sound_changed'], False)
        self.assertIs(result['read_only'], True)

    def test_json_payload_gives_the_same_reports_byte_for_byte(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for part, function in (('diff', advisor.diff_audio_profiles), ('plan', advisor.plan_safe_migration)):
                self.assertEqual(json.dumps(result[part]), json.dumps(function(result['payload'])))

    def test_json_passes_the_audit_of_the_advisor(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for part in ('diff', 'plan'):
                audit = advisor.audit_profile_diff({'inputs': result['payload'], 'result': result[part]})
                self.assertEqual(normal(audit), result['self_check'][part])

    def test_json_verdicts_agree(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['migration_verdict'], result['diff']['migration_verdict'])
            self.assertEqual(result['exit_code'] == 0, result['diff']['ok'])
            self.assertEqual(result['plan']['blocked'], result['status'] == 'FAIL')

    def test_format_options(self):
        self.assertEqual(call('--format', 'json'), call('--json'))
        self.assertEqual(call('--format', 'json', '--json'), call('--json'))
        self.assertEqual(call('--format', 'text'), call())

    def test_text_has_every_check_and_advice(self):
        for name in EXPECTED:
            diff, out = data('--preset', name)['diff'], words(text('--preset', name))
            for item in diff['checks']:
                self.assertIn(words(f"[{item['status'].upper()}] {item['name']}: {item['message']}"), out)
            for item in diff['blocking_regressions']:
                self.assertIn(words(f"{item['check']}: {item['message']} Fix: {item['fix']}"), out)
            for line in (*diff['recommendations'], diff['safety_note']):
                self.assertIn(words(line), out)

    def test_text_has_the_plan(self):
        plan, out = data('--preset', LIMITER)['plan'], words(text('--preset', LIMITER))
        self.assertIn('Migration plan: REVIEW', out)
        for step in plan['steps']:
            self.assertIn(words(f"{step['step']}. {step['action']}"), out)
            for change in step['changes']:
                self.assertIn(words(f"{change['order']}) {change['field']}: {change['instruction']}"), out)

    def test_text_marks_steps_that_are_not_required(self):
        self.assertIn('before the change (not required for this change).', words(text('--preset', DELAY)))

    def test_text_refuses_the_plan_of_a_failure(self):
        out = text('--preset', BOOST)
        self.assertIn('Migration plan: FAIL\n  - Refused', out)
        self.assertNotIn('  1. ', out)

    def test_text_shows_the_changes(self):
        for name, line in (
                (LIMITER, 'limiter_ceiling_dbfs: -3 -> -1.5 (+1.5)'),
                (DELAY, 'delays_ms, sub: 3.2 -> 3.6 (+0.4)'),
                (SUBSONIC, 'subsonic_highpass_hz: 22 -> not stated'),
                (TWEETER, 'tweeter_highpass_hz: 2200 -> 700 (-1500, -1.65 octaves)'),
                (PEQ, 'peq_bands, modified: 48 Hz -4 dB Q 5 -> 48 Hz -6 dB Q 5'),
                (PEQ, 'peq_bands, added: none -> 96 Hz -2.5 dB Q 4')):
            self.assertIn(f'\n  - {line}\n', text('--preset', name))

    def test_text_shows_the_change_of_the_whole_curve(self):
        delta = data('--preset', BOOST)['diff']['deltas']['peq_bands']
        self.assertIn(f"at most {delta['net_worst_case_gain_delta_db']:+.2f} dB against before, at 48 Hz",
                      words(text('--preset', BOOST)))

    def test_text_shows_flags_and_names(self):
        out = text(*self.pair({**PORTED, 'name': 'old'}, {**PORTED, 'name': 'new', 'sub_ported': False}))
        self.assertIn('\n  - sub_ported: true -> false\n', out)
        self.assertIn('\n  - name: old -> new\n', out)

    def test_text_states_what_is_not_judged(self):
        out = words(text())
        for line in data()['not_judged']:
            self.assertIn(words(line), out)

    def test_text_width(self):
        for out in (text('--all'), text('--list-presets')):
            for line in out.splitlines():
                self.assertLessEqual(len(line), script.WIDTH)

    def test_self_check_never_changes_the_status(self):
        args = self.payload(PORTED, PORTED, notes='raise the limiter')
        result = data(*args)
        self.assertFalse(result['self_check']['diff']['ok'])
        self.assertEqual((result['status'], result['exit_code']), ('PASS', 0))
        self.assertIn('diff: NOT CONFIRMED by the audit of the advisor', text(*args))

    def test_deterministic(self):
        for args in (('--all',), ('--all', '--json'), ('--list-presets',)):
            self.assertEqual(call(*args), call(*args))

    def test_help(self):
        for flag in ('-h', '--help'):
            code, out, err = call(flag)
            self.assertEqual((code, err), (0, ''))
            for part in (*EXPECTED, *map(script.option, script.AFTER_OPTIONS), '--max-safe-ceiling-dbfs', '--before',
                         '--input', '--all', '--list-presets', '--json', '--format', 'Read-only', 'no YAML'):
                self.assertIn(part, out)
            self.assertIn('exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input', out)


class InvalidFiles(Case):
    def assert_file_refused(self, content, says):
        """Refused as --before, as --after and as --input."""
        good, bad = self.file(PORTED, 'good.json'), self.file(content, 'bad.json')
        for args in (('--before', bad, '--after', good), ('--before', good, '--after', bad), ('--input', bad)):
            self.assert_refused(*args, says=says)

    def assert_profile_refused(self, says, **fields):
        self.assert_refused(*self.pair(PORTED, {**PORTED, **fields}), says=says)
        self.assert_refused(*self.pair({**PORTED, **fields}, PORTED), says=says.replace('after', 'before'))

    def test_missing_file(self):
        good, missing = self.file(PORTED), str(self.folder / 'missing.json')
        for args in (('--before', missing, '--after', good), ('--before', good, '--after', missing),
                     ('--input', missing)):
            self.assert_refused(*args, says='cannot be read: No such file')

    def test_folder(self):
        self.assert_refused('--input', str(self.folder), says='cannot be read')

    def test_unreadable_file(self):
        with mock.patch('builtins.open', side_effect=PermissionError(13, 'Permission denied')):
            self.assert_refused('--input', 'secret.json', says='secret.json: cannot be read: Permission denied')

    def test_impossible_names(self):
        self.assert_refused('--input', '', says='cannot be read')
        self.assert_refused('--input', 'a\0b', says='cannot be read')

    def test_empty_file(self):
        self.assert_file_refused('', 'is not valid JSON')

    def test_bad_json(self):
        for content in ('{', '{"a": 1,}', "{'a': 1}", '{} {}', 'topology: "2.1"\n'):
            self.assert_file_refused(content, 'is not valid JSON')

    def test_not_utf_8(self):
        self.assert_file_refused(b'{"name": "\xff"}', 'is not valid JSON')

    def test_nan_and_infinity(self):
        for name in ('NaN', 'Infinity', '-Infinity'):
            self.assert_file_refused(f'{{"limiter_ceiling_dbfs": {name}}}', f'{name} is not a number in JSON')

    def test_overflow(self):
        self.assert_refused('--before', self.file(PORTED, 'a'), '--after',
                            self.file('{"limiter_ceiling_dbfs": 1e999}', 'b'),
                            says='after.limiter_ceiling_dbfs: is a NaN or an infinity')

    def test_huge_integer(self):
        self.assert_file_refused('{"limiter_ceiling_dbfs": ' + '9' * 5000 + '}', 'is not valid JSON')
        self.assert_profile_refused('after.limiter_ceiling_dbfs: must be', limiter_ceiling_dbfs=10 ** 400)

    def test_duplicate_fields(self):
        self.assert_file_refused('{"limiter_ceiling_dbfs": 3, "limiter_ceiling_dbfs": -3}',
                                 "'limiter_ceiling_dbfs' is there twice")
        self.assert_file_refused('{"delays_ms": {"sub": -1, "sub": 1}}', "'sub' is there twice")

    def test_wrong_top_level_type(self):
        for content in ('[]', '"text"', '1', 'true', 'null'):
            self.assert_file_refused(content, 'must hold a JSON object')

    def test_deep_nesting(self):
        self.assert_file_refused('[' * 200_000, 'is not valid JSON')
        nested = functools.reduce(lambda inner, _: [inner], range(20), [])
        self.assert_profile_refused('is nested deeper', peq_bands=nested)

    def test_too_large(self):
        self.assert_file_refused(b' ' * (script.MAX_FILE_BYTES + 1), 'is larger than')

    def test_largest_file(self):
        raw = json.dumps(PORTED).encode()
        path = self.file(raw + b' ' * (script.MAX_FILE_BYTES - len(raw)))
        self.assertEqual(data('--before', path, '--after', path)['status'], 'PASS')

    def test_payload_without_a_profile(self):
        self.assert_refused('--input', self.file({'before': PORTED}), says='payload.after: is required')
        self.assert_refused('--input', self.file({'after': PORTED}), says='payload.before: is required')
        self.assert_refused('--input', self.file({}), says='is required')

    def test_an_override_does_not_replace_a_missing_profile(self):
        for after in ({}, {'after': None}):
            self.assert_refused('--input', self.file({'before': PORTED, **after}), '--after-sub-delay-ms', '1',
                                says='payload.after: is required')

    def test_payload_with_an_unknown_field(self):
        self.assert_refused(*self.payload(PORTED, PORTED, during=1), says='payload.during: unknown field')

    def test_profile_that_is_no_object(self):
        for after in ([], 'text', 3):
            self.assert_refused(*self.payload(PORTED, after), says='after: must be an object')
            self.assert_refused(*self.payload(PORTED, after), '--after-sub-delay-ms', '1',
                                says='after: must be an object')

    def test_empty_new_profile(self):
        self.assert_refused(*self.pair(PORTED, {}), says='after: gives no value at all')

    def test_unknown_profile_field(self):
        self.assert_profile_refused('after.limiter: unknown field', limiter=-3)

    def test_payload_given_as_a_profile(self):
        self.assert_refused(*self.pair({'before': PORTED, 'after': PORTED}, PORTED), says='unknown field')

    def test_profile_given_as_a_payload(self):
        self.assert_refused('--input', self.file(PORTED), says='unknown field')

    def test_out_of_range(self):
        self.assert_profile_refused('after.limiter_ceiling_dbfs: must be', limiter_ceiling_dbfs=201)
        self.assert_profile_refused('after.port_tuning_hz: must be', port_tuning_hz=4)
        self.assert_profile_refused('after.delays_ms.sub: must be', delays_ms={'sub': 10_001})

    def test_wrong_types(self):
        self.assert_profile_refused('after.limiter_ceiling_dbfs: must be', limiter_ceiling_dbfs='-3')
        self.assert_profile_refused('after.limiter_ceiling_dbfs: must be', limiter_ceiling_dbfs=True)
        self.assert_profile_refused('after.sub_ported: must be', sub_ported=1)
        self.assert_profile_refused('after.topology: must be', topology=2.1)
        self.assert_profile_refused('after.peq_bands: must be', peq_bands={})

    def test_bad_bands(self):
        self.assert_profile_refused('after.peq_bands[0].q: is required', peq_bands=[{'freq_hz': 50, 'gain_db': -1}])
        self.assert_profile_refused('after.peq_bands[0].q: must be', peq_bands=[{'freq_hz': 50, 'gain_db': -1, 'q': 0}])
        self.assert_profile_refused('after.peq_bands: must be',
                                    peq_bands=[{'freq_hz': 50, 'gain_db': -1, 'q': 1}] * 33)

    def test_bad_delays_with_an_override(self):
        self.assert_refused(*self.pair(PORTED, {**PORTED, 'delays_ms': [1]}), '--after-sub-delay-ms', '1',
                            says='after.delays_ms: must be an object')

    def test_bad_ceiling_and_notes(self):
        for value in (0.1, -121, '-1', True):
            self.assert_refused(*self.payload(PORTED, PORTED, **{CEILING: value}), says='payload.max_safe_ceiling_dbfs')
        self.assert_refused(*self.payload(PORTED, PORTED, notes=''), says='payload.notes')

    def test_messages_stay_on_one_line(self):
        self.assert_profile_refused('unknown field', **{'a\nb\r\x1b[2J\u2028\ud800': 1})
        self.assert_refused('--input', 'no\nsuch\nfile', says='no such file')


class InvalidOptions(Case):
    NUMBERS = [script.option(name) for name in (*script.AFTER_OPTIONS, CEILING)]

    def assert_every_number_refuses(self, *values, says):
        for name in self.NUMBERS:
            for value in values:
                self.assert_refused(f'{name}={value}', says=says)

    def test_nan(self):
        self.assert_every_number_refuses('nan', 'NaN', '-nan', says='is not a finite number')

    def test_infinity(self):
        self.assert_every_number_refuses('inf', '-inf', 'Infinity', says='is not a finite number')

    def test_overflow(self):
        self.assert_every_number_refuses('1e999', '-1e999', says='is not from')

    def test_text(self):
        self.assert_every_number_refuses('low', 'none', '', says='is not a finite number')

    def test_other_notations(self):
        for value in (' ', '1_0', '0x1', '1,5', '-3 dBFS', 'True', '\u0661', '--1'):
            self.assert_refused(f'--after-limiter-ceiling-dbfs={value}', says='is not a finite number')

    def test_missing_values(self):
        for name in (*self.NUMBERS, '--preset', '--before', '--after', '--input', '--format'):
            code, out, err = call(name)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, ERROR)
            self.assertIn(f'{name}: expected one argument', err)

    def test_positive_safe_ceiling(self):
        self.assert_refused('--max-safe-ceiling-dbfs', '0.1', says='is not from -120 to 0 dBFS')

    def test_overrides_are_checked_on_files_too(self):
        self.assert_refused(*self.pair(PORTED, PORTED), '--after-sub-delay-ms', 'nan', says='is not a finite number')

    def test_before_without_after(self):
        self.assert_refused('--before', self.file(PORTED), says='--before: needs --after')

    def test_after_without_before(self):
        self.assert_refused('--after', self.file(PORTED), says='--after: needs --before')

    def test_empty_name_counts_as_given(self):
        self.assert_refused('--before', '', says='--before: needs --after')

    def test_preset_with_files(self):
        self.assert_refused('--preset', PEQ, *self.pair(PORTED, PORTED), says='cannot be combined with --preset')
        self.assert_refused('--preset', PEQ, '--after', self.file(PORTED), says='cannot be combined with --preset')

    def test_preset_with_input(self):
        self.assert_refused('--preset', PEQ, *self.payload(PORTED, PORTED), says='not allowed with')

    def test_input_with_files(self):
        self.assert_refused(*self.payload(PORTED, PORTED), *self.pair(PORTED, PORTED),
                            says='cannot be combined with --input')

    def test_unknown_preset(self):
        self.assert_refused('--preset', 'garden-shed-pass', says='garden-shed-pass')
        self.assert_refused('--preset', '', says='invalid choice')

    def test_unknown_options(self):
        self.assert_refused('--before-limiter-ceiling-dbfs', '-1', says='--before-limiter-ceiling-dbfs')
        self.assert_refused('--yaml', says='--yaml')

    def test_abbreviated_options(self):
        for args in (('--pre', PEQ), ('--list',), ('--al',), ('--after-sub', '1'), ('--max-safe', '-1')):
            self.assert_refused(*args, says='unrecognized arguments')

    def test_positional_argument(self):
        self.assert_refused(self.file(PORTED), says='unrecognized arguments')

    def test_formats(self):
        for args in (('--format', 'yaml'), ('--json', '--format', 'text')):
            code, out, err = call(*args)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, ERROR)

    def test_line_breaks_stay_on_one_line(self):
        self.assert_refused('--preset', 'a\nb')
        self.assert_refused('--after-sub-delay-ms', '1\n2')
        self.assert_refused('--x\ny')


class Integration(Case):
    def test_the_advisor_decides(self):
        """A changed answer of the advisor changes the status, the verdict and the exit status."""
        report = {**advisor.diff_audio_profiles(script.from_preset(PEQ)[1]), 'status': 'fail', 'ok': False,
                  'migration_verdict': 'safety_regression_blocked'}
        with mock.patch.object(advisor, 'diff_audio_profiles', return_value=report):
            result = script.check_preset(PEQ)
        self.assertEqual((result['status'], result['exit_code'], result['migration_verdict']),
                         ('FAIL', 1, 'safety_regression_blocked'))

    def test_both_functions_get_the_same_payload(self):
        with mock.patch.object(advisor, 'diff_audio_profiles', wraps=advisor.diff_audio_profiles) as diff, \
                mock.patch.object(advisor, 'plan_safe_migration', wraps=advisor.plan_safe_migration) as plan:
            script.check_preset(PEQ)
        self.assertEqual(diff.call_args_list[0], plan.call_args_list[0])

    def test_imports_only_the_standard_library_and_the_advisor(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {'argparse', 'json', 'pathlib', 're', 'sys', 'textwrap', 'garage_audio'})

    def test_the_script_calculates_nothing(self):
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, (ast.BinOp, ast.AugAssign)):
                self.assertNotIsInstance(node.op, (ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Pow),
                                         f'line {node.lineno}')

    def test_default_ceiling_is_that_of_the_safety_guide(self):
        guide = (ROOT / 'docs' / 'guides' / 'safety-invariants.md').read_text(encoding='utf-8')
        self.assertIn(f'-12 to {script.LIVE_LIMITER_MAX_DBFS:g} dBFS', guide)

    def test_documents_that_are_named_exist(self):
        for name in re.findall(r'docs/[a-z/-]+\.md', SCRIPT.read_text(encoding='utf-8')):
            self.assertTrue((ROOT / name).is_file(), name)

    def test_commands_of_the_docstring(self):
        commands = re.findall(r'^  python3 examples/profile-diff/diff_dsp_profiles\.py(.*)$', script.__doc__, re.M)
        self.assertGreaterEqual(len(commands), 5)
        self.file(PORTED, 'current.json'), self.file(PORTED, 'proposed.json')
        self.payload(PORTED, PORTED)
        (self.folder / 'payload.json').rename(self.folder / 'change.json')
        for command in commands:
            args = [str(self.folder / part) if part.endswith('.json') else part for part in command.split()]
            self.assertEqual(call(*args)[0], int('--all' in args), command)

    def test_no_host_specific_values(self):
        """Neither file has a home folder, a private address or a value that the check of the repository refuses."""
        where = ROOT / 'scripts' / 'check-no-host-values.py'
        host_spec = importlib.util.spec_from_file_location('check_no_host_values', where)
        host = importlib.util.module_from_spec(host_spec)
        host_spec.loader.exec_module(host)
        # Put together from parts, so that this file does not find itself.
        private = re.compile('/' + r'(?:home|Users|root|mnt)/' + r'|\b(?:10|127|172|192)(?:\.\d{1,3}){3}\b'
                             + r'|\b[\w-]+\.' + r'(?:local|lan)\b')
        for path in (SCRIPT, Path(__file__)):
            content = path.read_text(encoding='utf-8')
            self.assertIsNone(host.PATTERN.search(content))
            self.assertIsNone(private.search(content))


class Process(Case):
    def test_exit_status_of_every_preset(self):
        for name, (status, _) in EXPECTED.items():
            with self.subTest(name):
                done = run('--preset', name)
                self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))
                self.assertEqual(done.stdout, text('--preset', name))

    def test_all_as_json(self):
        done = run('--all', '--json')
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(strict_json(done.stdout), data('--all'))

    def test_relative_files_from_another_folder(self):
        self.pair(BIAMP, {**BIAMP, 'tweeter_highpass_hz': 700})
        done = run('--before', 'before.json', '--after', 'after.json', '--json', cwd=self.folder)
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(troubles(strict_json(done.stdout)), ['tweeter_hpf_regression'])

    def test_works_from_another_folder_and_writes_nothing(self):
        for args in ((), ('--json',), ('--list-presets',)):
            done = run(*args, cwd=self.folder)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, call(*args)[1], ''))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_invalid_inputs(self):
        for args in (('--preset', 'x'), ('--unknown',), ('--input', 'missing.json'), ('--before', 'a.json'),
                     ('--input', self.file('{"before": NaN}')), ('--after-sub-delay-ms', 'nan'),
                     ('--all', '--after-sub-delay-ms', '1'), ('--input', self.file({'before': {}}, 'half.json'))):
            with self.subTest(args):
                done = run(*args, cwd=self.folder)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ERROR)

    def test_leaves_no_bytecode(self):
        run()       # unittest itself may cache this test file, but nothing may cache the script
        self.assertEqual(list(SCRIPT.parent.glob('__pycache__/diff_dsp_profiles*')), [])

    def test_opens_no_socket(self):
        with mock.patch.object(socket, 'socket', side_effect=AssertionError):
            self.assertEqual(call('--all')[0], 1)

    def test_opens_no_file_for_a_preset(self):
        with mock.patch('builtins.open', side_effect=AssertionError):
            self.assertEqual(call('--preset', SLOPE)[0], 0)

    def test_opens_no_connection_and_no_file_for_writing(self):
        # An audit hook sees every open and every socket from the start of the script on.
        code = ('import os, runpy, sys\n'
                'def hook(event, args):\n'
                '    if event.startswith(("socket.", "subprocess.", "os.")) and event not in ("os.listdir", '
                '"os.scandir"):\n'
                '        raise RuntimeError(event)\n'
                '    if event == "open" and (isinstance(args[1], str) and set(args[1]) & set("wax+")\n'
                '                            or args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)):\n'
                '        raise RuntimeError("write")\n'
                'path = sys.argv[1]\n'
                'sys.argv = sys.argv[1:]\n'
                'sys.addaudithook(hook)\n'
                'runpy.run_path(path, run_name="__main__")\n')
        for args in (('--all', '--json'), (*self.pair(BIAMP, {**BIAMP, 'tweeter_highpass_hz': 0}), '--json')):
            done = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT), *args], stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, cwd=ROOT, timeout=120)
            self.assertEqual((done.returncode, done.stderr), (1, ''))
            self.assertEqual(strict_json(done.stdout)['status'], 'FAIL')


if __name__ == '__main__':
    unittest.main()
