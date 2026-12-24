#!/usr/bin/env python3
"""Tests of plan_loudness_contour.py. Standard library only.

  python3 -m unittest discover -s examples/loudness-contour -p 'test_*.py' -v

What the script prints is compared with what the advisor returns for the same inputs.
"""
import ast
import contextlib
import copy
import dataclasses
import getpass
import importlib.util
import io
import itertools
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'loudness-contour' / 'plan_loudness_contour.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import loudness_contour_advisor as advisor  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('plan_loudness_contour', SCRIPT)

NIGHT, BENCH, SUB, FLAT = ('late-night-wrenching', 'nearfield-workbench-bookshelf', 'garage-2-1-ported-sub',
                           'reference-level-flat')
WHISPER, NO_HPF, LONG, HEATER = ('midnight-whisper-deep-cut', 'ported-sub-without-hpf', 'all-day-project-session',
                                 'heater-fan-masking')
NOISY, EXTREME = 'noisy-dac-whisper', 'extreme-attenuation'
# Preset: (status, exit status, codes of the findings that did not pass)
EXPECTED = {
    NIGHT: ('PASS', 0, []), BENCH: ('PASS', 0, []), SUB: ('PASS', 0, []), FLAT: ('PASS', 0, []),
    WHISPER: ('WARN', 0, ['DEEP_CUT']), NO_HPF: ('WARN', 0, ['SUBSONIC_MISSING']),
    LONG: ('WARN', 0, ['OVER_PLAY_CAP']), HEATER: ('WARN', 0, ['MASKED_BY_AMBIENT']),
    NOISY: ('FAIL', 1, ['DEEP_CUT', 'SNR_LOST']), EXTREME: ('FAIL', 1, ['EXTREME_CUT'])}
PLAIN = ('--listening-spl-db', '62', '--reference-spl-db', '80')
PLAIN_VALUES = {'listening_spl_db': 62.0, 'reference_spl_db': 80.0}
# Nothing is compensated here, so the SNR and the headroom are round numbers.
LEVEL = ('--listening-spl-db', '80', '--reference-spl-db', '80')
ONE_ERROR = r'\Aerror: [^\n]+\n\Z'


def flag(name):
    return '--' + name.replace('_', '-')


def as_args(values):
    """The command line for the arguments of audit_loudness_contour."""
    return [f'{flag(name)}={value}' for name, value in values.items()]


def capture(function, *args):
    """(exit status, stdout, stderr) of a main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = function([str(arg) for arg in args])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def call(*args):
    return capture(script.main, *args)


def run(*args, **options):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          **{'cwd': ROOT, **options})


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def data(*args):
    code, out, err = call(*args, '--json')
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    result = strict_json(out)
    if result['exit_status'] != code:
        raise AssertionError(f"exit {code}, but the JSON says {result['exit_status']}")
    return result


def text(*args):
    """The text output with every run of white space as one space, so that the wrapping does not matter."""
    code, out, err = call(*args)
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    return ' '.join(out.split())


def emitted(*args):
    code, out, err = call(*args, '--emit-yaml')
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    return out


def preset_values(name):
    return {key: value for key, value in script.PRESETS[name].items() if key != 'description'}


def direct(**values):
    """The report of the advisor for the same values, without the script."""
    return advisor.audit_loudness_contour(**values).to_dict()


def codes(result):
    return {item['code'] for item in result['advisor']['findings']}


def parse_yaml(snippet):
    """(filters, names in the pipeline) of a snippet. It reads only the layout that the advisor writes."""
    head, tail = snippet.split('\npipeline:\n')
    filters, entry = {}, None
    for line in head.splitlines()[2:]:
        depth, (key, _, value) = len(line) - len(line.lstrip()), line.strip().partition(':')
        value = value.strip()
        if depth == 2:
            entry = filters[key] = {}
        elif depth == 4:
            entry[key] = value or {}
        elif depth == 6:
            entry['parameters'][key] = {'true': True, 'false': False}.get(value, value)
        else:
            raise AssertionError(line)
    for item in filters.values():
        for key, value in item['parameters'].items():
            if key in ('freq', 'q', 'gain', 'clip_limit'):
                item['parameters'][key] = float(value)
            elif key == 'order':
                item['parameters'][key] = int(value)
    return filters, re.findall(r'(?m)^      - (\S+)$', tail)


class Case(unittest.TestCase):
    maxDiff = None

    def assert_cut_only(self, filters):
        """The invariant, checked here without the advisor, and with it."""
        limiters = 0
        for item in filters.values():
            parameters = item['parameters']
            if item['type'] == 'Biquad':
                self.assertLessEqual(parameters['gain'], 0.0)
                self.assertIn(parameters['type'], ('Highshelf', 'Lowshelf', 'Peaking'))
            elif item['type'] == 'BiquadCombo':
                self.assertNotIn('gain', parameters)
                self.assertTrue(parameters['type'].endswith('Highpass'))
            else:
                self.assertEqual(item['type'], 'Limiter')
                self.assertLess(parameters['clip_limit'], 0.0)
                limiters += 1
        self.assertEqual(limiters, 1)
        self.assertEqual(advisor.assert_cut_only(filters), filters)

    def check_override(self, name, value, preset=NIGHT):
        """The option reaches the advisor, and the result is that of a direct call."""
        self.assertNotEqual(preset_values(preset).get(name), value)
        result = data('--preset', preset, f'{flag(name)}={value}')
        self.assertEqual(result['overrides'], {name: value})
        self.assertEqual(result['inputs'], {**preset_values(preset), name: value})
        self.assertEqual(result['advisor'], direct(**{**preset_values(preset), name: value}))
        self.assertNotEqual(result['advisor'], data('--preset', preset)['advisor'])
        self.assert_cut_only(result['advisor']['eq']['camilladsp_filters'])
        shown = f'{value:g}' if isinstance(value, float) else value
        self.assertIn(f'Overrides: {flag(name)} {shown} Figures:', text('--preset', preset, f'{flag(name)}={value}'))
        return result

    def check_limits(self, name, below, above):
        """Both limits are allowed, and just outside is refused."""
        low, high, _ = advisor.LIMITS[name]
        self.assertTrue(below < low and high < above)
        for value in (low, high):
            result = data(f'{flag(name)}={value}', '--preset', NIGHT)
            self.assertEqual(result['advisor']['inputs'][name], value)
        for value in (below, above):
            self.refused('--preset', NIGHT, f'{flag(name)}={value}',
                         says=f'{flag(name)}: must be a finite number from {low:.10g} to {high:.10g}')

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ONE_ERROR)
            self.assertIn(says, err)


class PresetChecks:
    """The checks that every preset gets. The classes below name the preset."""

    PRESET = None

    def test_json_status_and_exit(self):
        status, code, wrong = EXPECTED[self.PRESET]
        result = data('--preset', self.PRESET)
        self.assertEqual((result['preset'], result['status'], result['exit_status']), (self.PRESET, status, code))
        self.assertEqual([item['code'] for item in result['advisor']['findings'] if item['severity'] != 'PASS'], wrong)

    def test_text_status_and_exit(self):
        status, code, _ = EXPECTED[self.PRESET]
        done, out, err = call('--preset', self.PRESET)
        self.assertEqual((done, err), (code, ''))
        self.assertTrue(out.endswith(f'\nSTATUS: {status}\n'))

    def test_process_agrees_from_another_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--preset', self.PRESET, '--json', cwd=folder)
        self.assertEqual(done.returncode, EXPECTED[self.PRESET][1])
        self.assertEqual((done.returncode, done.stdout, done.stderr), call('--preset', self.PRESET, '--json'))

    def test_report_is_that_of_the_advisor(self):
        report, expected = data('--preset', self.PRESET)['advisor'], direct(**preset_values(self.PRESET))
        self.assertEqual(list(report), list(expected))
        for key, value in expected.items():
            with self.subTest(field=key):
                self.assertEqual(report[key], value)

    def test_yaml_is_that_of_the_advisor(self):
        filters = advisor.audit_loudness_contour(**preset_values(self.PRESET)).filters()
        code, out, err = call('--preset', self.PRESET, '--emit-yaml')
        self.assertEqual((code, err), (EXPECTED[self.PRESET][1], ''))
        self.assertEqual(out, advisor.camilladsp_yaml(filters))
        self.assertEqual(out, data('--preset', self.PRESET)['advisor']['eq']['camilladsp_yaml'])

    def test_json_and_yaml_only_cut(self):
        filters = data('--preset', self.PRESET)['advisor']['eq']['camilladsp_filters']
        self.assert_cut_only(filters)
        parsed, names = parse_yaml(emitted('--preset', self.PRESET))
        self.assert_cut_only(parsed)
        self.assertEqual((parsed, names), (filters, list(filters)))

    def test_no_band_is_above_0_db(self):
        for band in data('--preset', self.PRESET)['advisor']['bands']:
            self.assertLessEqual(band['filter_db'], 0.0)
            self.assertLessEqual(band['target_db'], 0.0)


for _name in EXPECTED:
    _class = ''.join(part.capitalize() for part in _name.split('-')) + 'PresetTest'
    globals()[_class] = type(_class, (PresetChecks, Case), {'PRESET': _name, '__module__': __name__})


class PresetTest(Case):
    def test_the_presets_are_the_expected_ones(self):
        self.assertEqual(list(script.PRESETS), list(EXPECTED))

    def test_every_status_has_two_presets(self):
        statuses = [status for status, *_ in EXPECTED.values()]
        for status in advisor.SEVERITIES:
            self.assertGreaterEqual(statuses.count(status), 2)

    def test_default_preset(self):
        self.assertEqual(script.DEFAULT_PRESET, NIGHT)
        for extra in ((), ('--json',), ('--emit-yaml',)):
            self.assertEqual(call(*extra), call('--preset', NIGHT, *extra))

    def test_a_run_does_not_change_the_presets(self):
        before, inside = copy.deepcopy(script.PRESETS), copy.deepcopy(advisor.PRESETS)
        data('--preset', SUB, '--f3-hz', 40)
        call('--all')
        self.assertEqual((script.PRESETS, advisor.PRESETS), (before, inside))

    def test_presets_state_everything_but_a_high_pass(self):
        for name in EXPECTED:
            self.assertGreaterEqual(set(preset_values(name)), set(script.FIELDS) - {'subsonic_hpf_hz'})

    def test_flat_has_no_biquad(self):
        filters = data('--preset', FLAT)['advisor']['eq']['camilladsp_filters']
        self.assertEqual([item['type'] for item in filters.values()], ['Limiter'])

    def test_the_wrenching_preset_is_at_60_db(self):
        self.assertEqual(data('--preset', NIGHT)['advisor']['inputs']['listening_spl_db'], 60.0)

    def test_text_as_a_process_with_a_relative_path(self):
        done = subprocess.run([sys.executable, str(SCRIPT.relative_to(ROOT)), '--preset', NOISY], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr), call('--preset', NOISY))


class ListPresetsTest(Case):
    def test_text_has_every_preset_with_its_status(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(re.findall(r'(?m)^  ([a-z0-9-]+) \[([A-Z]+)\]', out),
                         [(name, status) for name, (status, *_) in EXPECTED.items()])

    def test_text_marks_the_default_and_is_illustrative(self):
        out = call('--list-presets')[1]
        self.assertIn(f'{NIGHT} [PASS] (default):', out)
        self.assertEqual(out.count('(default)'), 1)
        self.assertIn('ILLUSTRATIVE and not measurements', out)

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        self.assertEqual((code, err), (0, ''))
        listed = strict_json(out)
        self.assertEqual((listed['kind'], listed['default']), ('loudness_contour_presets', NIGHT))
        self.assertEqual([(row['preset'], row['status'], row['derived']['exit_status']) for row in listed['presets']],
                         [(name, status, code) for name, (status, code, _) in EXPECTED.items()])

    def test_json_inputs_give_the_same_status(self):
        for row in strict_json(call('--list-presets', '--json')[1])['presets']:
            self.assertEqual(row['inputs'], preset_values(row['preset']))
            self.assertEqual(direct(**row['inputs'])['status'], row['status'])

    def test_format_json(self):
        self.assertEqual(call('--list-presets', '--format', 'json'), call('--list-presets', '--json'))

    def test_refuses_a_preset(self):
        self.refused('--list-presets', '--preset', NIGHT, says='not allowed with')

    def test_refuses_every_override(self):
        for name in script.FIELDS:
            value = 'sealed' if name == 'enclosure_type' else '60'
            self.refused('--list-presets', flag(name), value,
                         says=f'--list-presets: cannot be combined with {flag(name)}')


class AllTest(Case):
    def test_json_has_every_result(self):
        result = data('--all')
        self.assertEqual((result['schema_version'], result['kind']), (1, 'loudness_contour_plans'))
        self.assertEqual(result['plans'], [data('--preset', name) for name in EXPECTED])

    def test_the_worst_status_decides(self):
        result = data('--all')
        self.assertEqual((result['status'], result['ok'], result['exit_status']), ('FAIL', False, 1))

    def test_worst_of_warn_and_pass_is_warn(self):
        with mock.patch.object(script, 'PRESETS', {name: script.PRESETS[name] for name in (WHISPER, NIGHT)}):
            result = data('--all')
        self.assertEqual((result['status'], result['ok'], result['exit_status']), ('WARN', True, 0))

    def test_only_pass_is_pass(self):
        with mock.patch.object(script, 'PRESETS', {name: script.PRESETS[name] for name in (FLAT, NIGHT)}):
            result = data('--all')
        self.assertEqual((result['status'], result['ok'], result['exit_status']), ('PASS', True, 0))

    def test_derived_counts(self):
        derived = data('--all')['derived']
        self.assertEqual(derived, {'status': 'FAIL', 'ok': False, 'exit_status': 1, 'preset_count': 10,
                                   'status_counts': {'PASS': 4, 'WARN': 4, 'FAIL': 2}, 'note': script.DERIVED_NOTE})

    def test_text_is_a_table(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        rows = re.findall(r'(?m)^(PASS|WARN|FAIL) +(\d) +([a-z0-9-]+) +(\d+) +(\d+) +([0-9.]+) +([0-9.]+) +([0-9.]+)$',
                          out)
        self.assertEqual([(row[2], row[0], int(row[1])) for row in rows],
                         [(name, status, code) for name, (status, code, _) in EXPECTED.items()])
        for _, _, name, listening, reference, cut, snr, headroom in rows:
            report = data('--preset', name)['advisor']
            self.assertEqual((float(listening), float(reference)),
                             (report['inputs']['listening_spl_db'], report['inputs']['reference_spl_db']))
            for shown, key in ((cut, 'midrange_cut_db'), (snr, 'residual_snr_db'), (headroom, 'headroom_margin_db')):
                self.assertAlmostEqual(float(shown), report[key], delta=0.01001)
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))

    def test_as_a_process(self):
        done = run('--all')
        self.assertEqual((done.returncode, done.stdout, done.stderr), call('--all'))

    def test_says_that_the_values_are_illustrative(self):
        self.assertIn(script.ILLUSTRATIVE_NOTE, text('--all'))
        self.assertEqual(data('--all')['illustrative'], script.ILLUSTRATIVE_NOTE)

    def test_refuses_every_override(self):
        for name in script.FIELDS:
            value = 'sealed' if name == 'enclosure_type' else '60'
            self.refused('--all', flag(name), value, says=f'--all: cannot be combined with {flag(name)}')

    def test_refuses_a_preset(self):
        self.refused('--all', '--preset', NIGHT, says='not allowed with')

    def test_refuses_list_presets(self):
        self.refused('--all', '--list-presets', says='not allowed with')


class OverrideTest(Case):
    def test_listening_level(self):
        self.assertGreater(self.check_override('listening_spl_db', 55.0)['midrange_cut_db'],
                           data('--preset', NIGHT)['midrange_cut_db'])

    def test_reference_level(self):
        self.check_override('reference_spl_db', 83.0)

    def test_f3(self):
        self.check_override('f3_hz', 80.0)

    def test_enclosure(self):
        self.assertIn('SUBSONIC_MISSING', codes(self.check_override('enclosure_type', 'ported')))

    def test_subsonic_high_pass(self):
        self.assertIn('SUBSONIC_OK', codes(self.check_override('subsonic_hpf_hz', 44.0)))

    def test_system_snr(self):
        self.assertEqual(self.check_override('system_snr_db', 70.0)['status'], 'WARN')

    def test_ambient_noise(self):
        self.assertIn('MASKED_BY_AMBIENT', codes(self.check_override('ambient_noise_dba', 55.0)))

    def test_session(self):
        self.assertIn('OVER_PLAY_CAP', codes(self.check_override('session_minutes', 241.0)))

    def test_limiter(self):
        filters = self.check_override('limiter_dbfs', -6.0)['advisor']['eq']['camilladsp_filters']
        self.assertEqual(filters['loudness_limiter']['parameters']['clip_limit'], -6.0)

    def test_a_negative_value_as_its_own_argument(self):
        self.assertEqual(data('--limiter-dbfs', '-3', '--preset', NIGHT),
                         data('--limiter-dbfs=-3', '--preset', NIGHT))

    def test_an_override_can_turn_a_fail_into_a_pass(self):
        result = data('--preset', NOISY, '--listening-spl-db', '70', '--system-snr-db', '100')
        self.assertEqual((result['status'], result['exit_status']), ('PASS', 0))

    def test_an_override_can_turn_a_pass_into_a_fail(self):
        result = data('--preset', NIGHT, '--listening-spl-db', '25', '--reference-spl-db', '90')
        self.assertEqual((result['status'], result['exit_status']), ('FAIL', 1))

    def test_the_same_value_changes_nothing_in_the_report(self):
        result = data('--preset', NIGHT, '--listening-spl-db', '60')
        self.assertEqual(result['overrides'], {'listening_spl_db': 60.0})
        self.assertEqual(result['advisor'], data('--preset', NIGHT)['advisor'])

    def test_all_values_together_replace_the_preset(self):
        values = {**preset_values(SUB), 'listening_spl_db': 66.0}
        self.assertEqual(data('--preset', EXTREME, *as_args(values))['advisor'], direct(**values))

    def test_yaml_with_overrides_is_that_of_the_advisor(self):
        for name, value in (('listening_spl_db', 48.0), ('f3_hz', 70.0), ('subsonic_hpf_hz', 40.0),
                            ('enclosure_type', 'ported'), ('limiter_dbfs', -3.5)):
            with self.subTest(option=name):
                filters = advisor.audit_loudness_contour(**{**preset_values(NIGHT), name: value}).filters()
                out = emitted('--preset', NIGHT, f'{flag(name)}={value}')
                self.assertEqual(out, advisor.camilladsp_yaml(filters))
                self.assert_cut_only(parse_yaml(out)[0])


class WithoutPresetTest(Case):
    def test_two_levels_are_enough(self):
        result = data(*PLAIN)
        self.assertEqual((result['preset'], result['description'], result['illustrative']), (None, None, None))
        self.assertEqual(result['inputs'], PLAIN_VALUES)
        self.assertEqual(result['advisor'], direct(**PLAIN_VALUES))

    def test_defaults_are_those_of_the_advisor(self):
        given = data(*PLAIN)['advisor']['inputs']
        self.assertEqual((given['system_snr_db'], given['limiter_dbfs']),
                         (advisor.DEFAULT_SYSTEM_SNR_DB, advisor.DEFAULT_LIMITER_DBFS))

    def test_what_is_missing_is_not_judged(self):
        out = text(*PLAIN)
        for name in ('f3_hz', 'enclosure_type', 'ambient_noise_dba', 'session_minutes'):
            self.assertIn(f'- {name}: not given', out)
        self.assertIn('Preset: none', out)
        self.assertIn('no session given, cap 240 min', out)

    def test_both_levels_are_required(self):
        self.refused('--listening-spl-db', '60', says='--reference-spl-db: is required')
        self.refused('--reference-spl-db', '80', says='--listening-spl-db: is required')

    def test_other_values_alone_are_refused(self):
        for name in script.FIELDS[2:]:
            value = {'enclosure_type': 'sealed', 'limiter_dbfs': '-1'}.get(name, '60')
            self.refused(flag(name), value, says='--listening-spl-db: is required')

    def test_presets_of_the_advisor_as_options(self):
        for name, values in advisor.list_presets().items():
            with self.subTest(preset=name):
                del values['description']
                expected = {**advisor.audit_loudness_contour(name).to_dict(), 'preset': None}
                self.assertEqual(data(*as_args(values))['advisor'], expected)

    def test_the_command_of_the_advisor_agrees(self):
        for name, (_, expected, _) in EXPECTED.items():
            with self.subTest(preset=name):
                code, out, err = capture(advisor.main, *as_args(preset_values(name)), '--json')
                self.assertEqual((code, err), (expected, ''))
                self.assertEqual(strict_json(out), data('--preset', name)['advisor'])


class LimitTest(Case):
    def test_listening_level(self):
        self.check_limits('listening_spl_db', 19.99, 90.01)

    def test_reference_level(self):
        self.check_limits('reference_spl_db', 19.99, 90.01)

    def test_f3(self):
        self.check_limits('f3_hz', 19.99, 200.01)

    def test_subsonic_high_pass(self):
        self.check_limits('subsonic_hpf_hz', 9.99, 200.01)

    def test_system_snr(self):
        self.check_limits('system_snr_db', 49.99, 140.01)

    def test_ambient_noise(self):
        self.check_limits('ambient_noise_dba', -0.01, 120.01)

    def test_session(self):
        self.check_limits('session_minutes', 0.09, 1440.01)

    def test_limiter(self):
        self.assertEqual(advisor.LIMITS['limiter_dbfs'][:2], (-12.0, -0.1))
        self.check_limits('limiter_dbfs', -12.1, 0)

    def test_limiter_just_below_full_scale(self):
        self.refused('--limiter-dbfs', '-0.09', '--preset', NIGHT, says='from -12 to -0.1 dBFS')

    def test_minus_zero_is_zero(self):
        self.assertEqual(data('--preset', NIGHT, '--ambient-noise-dba', '-0'),
                         data('--preset', NIGHT, '--ambient-noise-dba', '0'))
        self.assertNotIn('-0.0,', call('--preset', NIGHT, '--ambient-noise-dba', '-0', '--json')[1])


class JudgementTest(Case):
    """The thresholds are those of the advisor. The script only passes them on."""

    def judged(self, code, *args):
        result = data(*args)
        self.assertIn(code, codes(result))
        self.assertEqual(result['exit_status'], 1 if result['status'] == 'FAIL' else 0)
        return result['status']

    def test_play_cap(self):
        self.assertEqual(self.judged('PLAY_CAP_OK', *LEVEL, '--session-minutes', '240'), 'PASS')
        self.assertEqual(self.judged('OVER_PLAY_CAP', *LEVEL, '--session-minutes', '240.1'), 'WARN')

    def test_play_cap_in_the_text(self):
        self.assertIn('240 min of 240 min, within the cap', text(*LEVEL, '--session-minutes', '240'))
        self.assertIn('240.1 min of 240 min, over the cap', text(*LEVEL, '--session-minutes', '240.1'))

    def test_snr_warning(self):
        self.assertEqual(self.judged('SNR_OK', *LEVEL, '--system-snr-db', '75'), 'PASS')
        self.assertEqual(self.judged('LOW_SNR', *LEVEL, '--system-snr-db', '74.9'), 'WARN')

    def test_snr_failure(self):
        self.assertEqual(self.judged('LOW_SNR', *LEVEL, '--system-snr-db', '60'), 'WARN')
        self.assertEqual(self.judged('SNR_LOST', *LEVEL, '--system-snr-db', '59.9'), 'FAIL')

    def test_headroom(self):
        self.assertEqual(self.judged('HEADROOM_OK', *LEVEL, '--limiter-dbfs', '-6'), 'PASS')
        self.assertEqual(self.judged('LIMITER_ACTIVE', *LEVEL, '--limiter-dbfs', '-6.1'), 'WARN')

    def test_ambient_noise(self):
        self.assertEqual(self.judged('AMBIENT_OK', *LEVEL, '--ambient-noise-dba', '70'), 'PASS')
        self.assertEqual(self.judged('MASKED_BY_AMBIENT', *LEVEL, '--ambient-noise-dba', '70.1'), 'WARN')

    def test_above_the_reference_level(self):
        args = ('--listening-spl-db', '80.1', '--reference-spl-db', '80')
        self.assertEqual(self.judged('ABOVE_REFERENCE', *args), 'WARN')
        self.assertEqual(data(*args)['derived']['biquad_count'], 0)

    def test_midrange_cut(self):
        seen = set()
        for level in range(30, 81, 2):
            result = data('--listening-spl-db', level, '--reference-spl-db', '80', '--f3-hz', '25',
                          '--system-snr-db', '120')
            cut = result['midrange_cut_db']
            expected = 'EXTREME_CUT' if cut > 20 else 'DEEP_CUT' if cut > 12 else 'CUT_DEPTH_OK'
            self.assertIn(expected, codes(result))
            seen.add(expected)
        self.assertEqual(len(seen), 3)

    def ported(self, corner):
        return (*PLAIN, '--f3-hz', '40', '--enclosure-type', 'ported', '--subsonic-hpf-hz', corner)

    def test_ported_high_pass_at_three_quarters_of_f3(self):
        self.assertEqual(self.judged('SUBSONIC_OK', *self.ported('30')), 'PASS')
        self.assertEqual(self.judged('SUBSONIC_LOW', *self.ported('29.9')), 'WARN')

    def test_ported_high_pass_at_half_of_f3(self):
        self.assertEqual(self.judged('SUBSONIC_LOW', *self.ported('20')), 'WARN')
        self.assertEqual(self.judged('SUBSONIC_UNSAFE', *self.ported('19.9')), 'FAIL')

    def test_high_pass_above_f3(self):
        self.assertEqual(self.judged('SUBSONIC_OK', *self.ported('40')), 'PASS')
        self.assertEqual(self.judged('SUBSONIC_HIGH', *self.ported('40.1')), 'WARN')

    def test_a_missing_or_low_high_pass_is_replaced(self):
        for args in (('--preset', NO_HPF), self.ported('20')):
            report = data(*args)['advisor']
            wanted = report['subsonic']['recommended_hz']
            self.assertEqual(wanted, advisor.recommended_subsonic_hpf_hz(report['inputs']['f3_hz']))
            self.assertEqual(report['eq']['camilladsp_filters']['loudness_subsonic']['parameters']['freq'], wanted)
            self.assertIn(f'{wanted:g} Hz recommended by the advisor and in the filters', text(*args))


class CutOnlyTest(Case):
    def test_extremes_of_every_level_only_cut(self):
        grid = itertools.product((20, 45, 90), (20, 70, 90), (None, 20, 63, 200), (None, 'sealed', 'ported'),
                                 (None, 10, 200))
        for values in grid:
            given = {name: value for name, value in zip(script.FIELDS, values) if value is not None}
            with self.subTest(**given):
                result = data(*as_args(given))
                self.assert_cut_only(result['advisor']['eq']['camilladsp_filters'])
                self.assertLessEqual(max(band['filter_db'] for band in result['advisor']['bands']), 0)

    def test_yaml_of_extreme_levels(self):
        for listening, reference, f3 in ((20, 90, 20), (20, 90, 200), (90, 20, 20), (89.9, 90, 31.5)):
            filters, _ = parse_yaml(emitted('--listening-spl-db', listening, '--reference-spl-db', reference,
                                            '--f3-hz', f3))
            self.assert_cut_only(filters)

    def test_response_between_the_bands_is_never_above_0_db(self):
        for name in EXPECTED:
            filters, _ = parse_yaml(emitted('--preset', name))
            for freq in advisor.ANCHORS_HZ:
                self.assertLessEqual(advisor.filter_response_db(filters, freq), 0.0)

    def boosted(self):
        report = direct(**preset_values(NIGHT))
        report['eq']['camilladsp_filters']['loudness_mid']['parameters']['gain'] = 0.1
        fake = mock.Mock()
        fake.to_dict.return_value = report
        return mock.patch.object(advisor, 'audit_loudness_contour', return_value=fake)

    def test_a_boost_is_never_printed(self):
        with self.boosted():
            self.refused(says='loudness_mid')
            self.refused('--all', says='loudness_mid')
            self.refused('--list-presets', says='loudness_mid')

    def test_a_boost_is_never_emitted_as_yaml(self):
        with self.boosted():
            code, out, err = call('--emit-yaml')
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ONE_ERROR)

    def test_the_filters_are_checked_right_before_the_yaml(self):
        result = script.plan(NIGHT)
        result['advisor']['eq']['camilladsp_filters']['loudness_limiter']['parameters']['clip_limit'] = 0.0
        with self.assertRaises(advisor.LoudnessContourAdvisorError):
            script.checked_yaml(result)


class EmitYamlTest(Case):
    def test_without_a_preset(self):
        self.assertEqual(emitted(*PLAIN), direct(**PLAIN_VALUES)['eq']['camilladsp_yaml'])

    def test_as_a_process(self):
        done = run('--preset', SUB, '--emit-yaml')
        self.assertEqual((done.returncode, done.stdout, done.stderr), call('--preset', SUB, '--emit-yaml'))

    def test_the_limiter_is_last(self):
        for name in EXPECTED:
            self.assertEqual(parse_yaml(emitted('--preset', name))[1][-1], 'loudness_limiter')

    def test_a_failed_plan_keeps_its_exit_status(self):
        code, out, err = call('--preset', EXTREME, '--emit-yaml')
        self.assertEqual((code, err), (1, ''))
        self.assertTrue(out.startswith('# Cut-only'))

    def test_refuses_all(self):
        code, out, err = call('--all', '--emit-yaml')
        self.assertEqual((code, out, err), (2, '', 'error: --emit-yaml: cannot be combined with --all\n'))

    def test_refuses_list_presets(self):
        self.refused('--list-presets', '--emit-yaml', says='--emit-yaml: cannot be combined with --list-presets')

    def test_refuses_json_and_format(self):
        for extra in (('--json',), ('--format', 'json'), ('--format', 'text')):
            code, out, err = call('--emit-yaml', *extra)
            self.assertEqual((code, out), (2, ''))
            self.assertEqual(err, f'error: --emit-yaml: cannot be combined with {extra[0]}\n')


class JsonTest(Case):
    KEYS = ['schema_version', 'kind', 'read_only', 'applied', 'live_sound_changed', 'preset', 'description',
            'illustrative', 'status', 'ok', 'midrange_cut_db', 'residual_snr_db', 'headroom_margin_db', 'exit_status',
            'overrides', 'inputs', 'derived', 'advisor']

    def test_keys(self):
        for args in ((), PLAIN, ('--preset', EXTREME)):
            self.assertEqual(list(data(*args)), self.KEYS)

    def test_constant_fields(self):
        for args in ((), ('--all',)):
            result = data(*args)
            self.assertEqual([result[key] for key in ('schema_version', 'read_only', 'applied', 'live_sound_changed')],
                             [1, True, False, False])

    def test_copied_figures_are_those_of_the_advisor(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for key in script.COPIED:
                self.assertEqual(result[key], result['advisor'][key])

    def test_derived_fields(self):
        for name in EXPECTED:
            result = data('--preset', name)
            derived, filters = result['derived'], result['advisor']['eq']['camilladsp_filters']
            gains = [item['parameters']['gain'] for item in filters.values() if item['type'] == 'Biquad']
            self.assertEqual(list(derived), ['exit_status', 'biquad_count', 'highest_biquad_gain_db',
                                             'subsonic_hpf_source', 'note'])
            self.assertEqual((derived['exit_status'], derived['biquad_count'], derived['highest_biquad_gain_db']),
                             (EXPECTED[name][1], len(gains), max(gains) if gains else None))
            self.assertIn('not by the advisor', derived['note'])

    def test_source_of_the_high_pass(self):
        for args, source in (((NIGHT,), 'none'), ((SUB,), 'stated'), ((NO_HPF,), 'advisor'),
                             ((SUB, '--subsonic-hpf-hz', '20'), 'advisor'),
                             ((NIGHT, '--subsonic-hpf-hz', '20'), 'stated')):
            self.assertEqual(data('--preset', *args)['derived']['subsonic_hpf_source'], source)

    def test_inputs_of_the_advisor_give_the_same_report_again(self):
        for name in EXPECTED:
            report = data('--preset', name)['advisor']
            self.assertEqual(direct(**report['inputs']), report)

    def test_output_is_deterministic(self):
        for args in (('--json',), (), ('--all', '--json'), ('--list-presets', '--json'), ('--emit-yaml',)):
            self.assertEqual(call(*args), call(*args))

    def test_output_does_not_depend_on_the_hash_seed(self):
        self.assertEqual(run('--json', env={'PYTHONHASHSEED': '1'}).stdout,
                         run('--json', env={'PYTHONHASHSEED': '2'}).stdout)

    def test_format_json_equals_json(self):
        for args in ((), ('--preset', NOISY), ('--all',)):
            expected = call(*args, '--json')
            self.assertEqual(call(*args, '--format', 'json'), expected)
            self.assertEqual(call(*args, '--format', 'json', '--json'), expected)

    def test_format_text_is_the_default(self):
        self.assertEqual(call('--format', 'text'), call())

    def test_a_nan_is_never_printed(self):
        with self.assertRaises(ValueError):
            script.as_json_text({'value': float('nan')})


class TextTest(Case):
    def test_figures(self):
        out = text('--preset', SUB)
        for part in ('Status: PASS', 'Listening level 65 dB SPL', 'Reference level 80 dB SPL',
                     'f3 34 Hz, enclosure ported', '27 Hz given, and in the filters', '120 min of 240 min, within',
                     'limiter at -2 dBFS', 'dB left of 104 dB', '23.00 dB, listening level less 42 dBA of noise'):
            self.assertIn(part, out)

    def test_figures_are_cut_to_the_cautious_side(self):
        for name in EXPECTED:
            out, report = text('--preset', name), data('--preset', name)['advisor']
            cut = float(re.search(r'Midrange cut ([0-9.]+) dB', out)[1])
            snr = float(re.search(r'Residual SNR ([0-9.]+) dB', out)[1])
            headroom = float(re.search(r'Headroom (-?[0-9.]+) dB', out)[1])
            self.assertTrue(-1e-6 <= cut - report['midrange_cut_db'] < 0.01)
            self.assertTrue(-1e-6 <= report['residual_snr_db'] - snr < 0.01)
            self.assertTrue(-1e-6 <= report['headroom_margin_db'] - headroom < 0.01)

    def test_band_table(self):
        for name in EXPECTED:
            rows = re.findall(r'(?m)^ +([0-9.]+) +(-?\d+\.\d\d) +(-?\d+\.\d\d) +(-?\d+\.\d\d)  (yes|no, below f3)$',
                              call('--preset', name)[1])
            bands = data('--preset', name)['advisor']['bands']
            self.assertEqual(len(rows), len(advisor.KEY_BANDS_HZ))
            for row, band in zip(rows, bands):
                self.assertEqual(float(row[0]), band['freq_hz'])
                for shown, key in zip(row[1:4], ('differential_db', 'target_db', 'filter_db')):
                    self.assertAlmostEqual(float(shown), band[key], delta=0.00501)
                self.assertEqual(row[4] == 'yes', band['in_usable_band'])

    def test_findings_and_notes_are_complete(self):
        for args in (('--preset', NOISY), ('--preset', NO_HPF), PLAIN):
            out, report = text(*args), data(*args)['advisor']
            for item in report['findings']:
                self.assertIn(' '.join(f"[{item['severity']}] {item['code']}: {item['message']}".split()), out)
            for line in (*report['recommendations'], *report['not_judged'], *report['assumptions'],
                         *report['eq']['warnings'], report['safety_note']):
                self.assertIn(' '.join(line.split()), out)

    def test_yaml_is_in_the_text(self):
        for name in EXPECTED:
            block = ''.join(f'  {line}\n' for line in emitted('--preset', name).splitlines())
            self.assertIn(block, call('--preset', name)[1])

    def test_output_is_ascii_with_one_final_newline(self):
        for args in ((), ('--all',), ('--json',), ('--emit-yaml',), ('--list-presets',), ('--help',)):
            out = call(*args)[1]
            self.assertTrue(out.isascii() and out.endswith('\n') and not out.endswith('\n\n'), args)


class InvalidInputTest(Case):
    def test_unknown_preset(self):
        self.refused('--preset', 'no-such-preset', says='invalid choice')

    def test_a_preset_of_the_advisor_is_not_one_of_the_script(self):
        self.refused('--preset', 'late-night-workshop-pass', says='invalid choice')

    def test_unknown_option(self):
        self.refused('--volume', '3', says='unrecognized arguments')

    def test_shortened_option(self):
        self.refused('--listening', '60', says='unrecognized arguments')

    def test_extra_argument(self):
        self.refused('extra', says='unrecognized arguments')

    def test_missing_value(self):
        self.refused('--f3-hz', says='expected one argument')

    def test_not_a_number(self):
        for name in script.FIELDS:
            if name in advisor.LIMITS:
                for value in ('loud', '', ' ', '1_0', '0x10', '1,5', '6 0'):
                    self.refused(f'{flag(name)}={value}', says=f'argument {flag(name)}')

    def test_nan_and_infinities(self):
        for name in script.FIELDS:
            if name in advisor.LIMITS:
                for value in ('nan', 'NaN', 'inf', '-inf', 'Infinity', '1e999'):
                    self.refused('--preset', NIGHT, f'{flag(name)}={value}', says='finite number')

    def test_bad_enclosure(self):
        for value in ('bandpass', '', 'Sealed'):
            self.refused('--preset', NIGHT, f'--enclosure-type={value}',
                         says='--enclosure-type: must be one of sealed, ported')

    def test_bad_format(self):
        self.refused('--format', 'yaml', says='invalid choice')

    def test_json_and_format_text(self):
        code, out, err = call('--json', '--format', 'text')
        self.assertEqual((code, out, err), (2, '', 'error: --json: cannot be combined with --format text\n'))

    def test_a_message_stays_on_one_line(self):
        self.refused('--preset', 'a\nb\x1b[31m\u2028c')
        self.assertNotIn('\x1b', call('--preset', 'a\x1b[31m')[2])

    def test_as_a_process(self):
        for args in (('--preset', 'x'), ('--f3-hz', 'nan', '--json'), ('--limiter-dbfs', '0', '--preset', NIGHT),
                     ('--all', '--f3-hz', '40'), ('--emit-yaml', '--json'), ('--nope',), ('--f3-hz', '40')):
            with self.subTest(args=args):
                done = run(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ONE_ERROR)


@unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
class BrokenPipeTest(Case):
    def closed(self, *args):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, str(SCRIPT), *args], stdout=writer, stderr=subprocess.PIPE,
                                  text=True, cwd=ROOT, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_text_keeps_the_verdict(self):
        self.assertEqual(self.closed(), (0, ''))
        self.assertEqual(self.closed('--preset', NOISY), (1, ''))

    def test_all_keeps_the_verdict(self):
        self.assertEqual(self.closed('--all'), (1, ''))
        self.assertEqual(self.closed('--all', '--json'), (1, ''))

    def test_yaml_keeps_the_verdict(self):
        self.assertEqual(self.closed('--emit-yaml'), (0, ''))
        self.assertEqual(self.closed('--preset', EXTREME, '--emit-yaml'), (1, ''))

    def test_list_presets_and_help(self):
        self.assertEqual(self.closed('--list-presets'), (0, ''))
        self.assertEqual(self.closed('--help'), (0, ''))

    def test_invalid_input_is_still_reported(self):
        code, err = self.closed('--preset', 'x')
        self.assertEqual(code, 2)
        self.assertRegex(err, ONE_ERROR)

    def test_a_reader_that_stops_after_one_line(self):
        # The JSON of all presets is larger than a pipe, so the script is still writing when the reader stops.
        self.assertGreater(len(call('--all', '--json')[1]), 65536)
        with subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd=ROOT) as process:
            self.assertEqual(process.stdout.readline(), b'{\n')
            process.stdout.close()
            err = process.stderr.read()
            self.assertEqual((process.wait(timeout=60), err), (1, b''))


class ReadOnlyTest(Case):
    RUNS = ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--emit-yaml',), ('--help',),
            ('--preset', 'x'))

    @staticmethod
    def snapshot(folder):
        return {str(path): (path.stat().st_size, path.stat().st_mtime_ns) for path in sorted(folder.rglob('*'))}

    def test_writes_no_file_and_no_bytecode(self):
        folders = (SCRIPT.parent, ROOT / 'garage_audio')
        with tempfile.TemporaryDirectory() as folder:
            before = [self.snapshot(path) for path in folders]
            for args in self.RUNS:
                run(*args, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual([self.snapshot(path) for path in folders], before)

    def test_leaves_the_files_in_the_current_folder_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'camilladsp.yml').write_text('filters: {}\n', encoding='utf-8')
            before = self.snapshot(Path(folder))
            for args in self.RUNS:
                run(*args, cwd=folder)
            self.assertEqual(self.snapshot(Path(folder)), before)

    def test_opens_no_file_socket_or_process(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch('io.open', side_effect=AssertionError), \
                mock.patch.object(os, 'open', side_effect=AssertionError), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            for args, code in (((), 0), (('--json',), 0), (('--all',), 1), (('--list-presets',), 0),
                               (('--emit-yaml',), 0)):
                self.assertEqual(call(*args)[0], code)


class SourceTest(Case):
    def setUp(self):
        self.tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))

    def test_imports_only_the_standard_library_and_the_advisor(self):
        found = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                found |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
                if node.module == 'garage_audio':
                    self.assertEqual([alias.name for alias in node.names], ['loudness_contour_advisor'])
        self.assertIn('garage_audio', found)
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))

    def test_no_formula_of_its_own(self):
        used = {node.attr for node in ast.walk(self.tree) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'math'}
        self.assertLessEqual(used, {'ceil', 'floor'})       # only to cut a number for the text
        self.assertFalse([node for node in ast.walk(self.tree) if isinstance(node, ast.Pow)])

    def test_uses_only_public_names_of_the_advisor(self):
        used = {node.attr for node in ast.walk(self.tree) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'advisor'}
        self.assertIn('assert_cut_only', used)
        self.assertFalse([name for name in used if name.startswith('_')])

    def test_every_parameter_of_the_advisor_is_an_option(self):
        fields = [field.name for field in dataclasses.fields(advisor.LoudnessContourSetup)]
        self.assertEqual(list(script.FIELDS), fields)
        self.assertEqual(set(script.OPTIONS), set(fields))

    def test_derived_values_are_documented(self):
        documented = script.__doc__.split('DERIVED here')[1].split('How the inputs')[0]
        for name in ({*data()['derived']} | {*data('--all')['derived']}) - {'note'}:
            self.assertRegex(documented, rf'\b{name}\b')

    def test_the_docstring_marks_the_presets_as_illustrative(self):
        self.assertIn('ILLUSTRATIVE and not measurements', script.__doc__)


class HostValuesTest(Case):
    """Nothing of the machine that the script was written or runs on."""

    # Names of accounts and machines that are also plain words in a text.
    PLAIN_WORDS = {'root', 'user', 'runner', 'build', 'test', 'audio', 'garage', 'workshop', 'speaker', 'localhost',
                   'box'}

    def check(self, content):
        for folder in ('home', 'Users'):
            self.assertNotIn(f'/{folder}/', content)
        self.assertNotIn(str(ROOT), content)
        try:
            user = getpass.getuser()
        except (KeyError, OSError):                 # an account without a name
            user = ''
        for name in {user, socket.gethostname()} - {''} - self.PLAIN_WORDS:
            self.assertIsNone(re.search(rf'(?<!\w){re.escape(name)}(?!\w)', content, re.IGNORECASE))

    def test_sources(self):
        pattern = load('check_no_host_values', ROOT / 'scripts' / 'check-no-host-values.py').PATTERN
        for path in (SCRIPT, Path(__file__).resolve()):
            content = path.read_text(encoding='utf-8')
            self.check(content)
            self.assertIsNone(pattern.search(content))

    def test_outputs(self):
        for args in (*ReadOnlyTest.RUNS, ('--list-presets', '--json')):
            self.check(''.join(call(*args)[1:]))

    def test_output_does_not_depend_on_the_account(self):
        done = run('--json', env={'HOME': '/nonexistent/sentinel', 'USER': 'sentinel', 'LOGNAME': 'sentinel'})
        self.assertEqual(done.stdout, call('--json')[1])


class HelpTest(Case):
    def test_help_lists_the_exit_statuses(self):
        for name in ('-h', '--help'):
            code, out, err = call(name)
            self.assertEqual((code, err), (0, ''))
            self.assertRegex(out, r'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')

    def test_help_lists_every_option(self):
        out = call('--help')[1]
        for name in (*map(flag, script.FIELDS), '--preset', '--all', '--list-presets', '--json', '--format',
                     '--emit-yaml'):
            self.assertRegex(out, rf'(?m)^  {name}\b')

    def test_help_lists_every_preset(self):
        out = call('--help')[1]
        for name in EXPECTED:
            self.assertIn(f'\n  {name}: ', out)

    def test_help_as_a_process(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('--listening-spl-db', done.stdout)


if __name__ == '__main__':
    unittest.main()
