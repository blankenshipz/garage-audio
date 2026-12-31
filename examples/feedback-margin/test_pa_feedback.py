#!/usr/bin/env python3
"""Tests of verify_pa_feedback.py. Standard library only.

  python3 -m unittest examples/feedback-margin/test_pa_feedback.py -v

What the script prints is compared with what the advisor returns for the same inputs.
"""
import ast
import contextlib
import copy
import dataclasses
import getpass
import importlib.util
import io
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
SCRIPT = ROOT / 'examples' / 'feedback-margin' / 'verify_pa_feedback.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import feedback_margin_advisor as advisor  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('verify_pa_feedback', SCRIPT)

BENCH, TALKBACK, WEDGE = 'workbench-close-announcement', 'talkback-cardioid-behind-mains', 'supercardioid-null-at-wedge'
PATIO, PODIUM, BAND = 'outdoor-patio-hypercardioid', 'concrete-garage-podium', 'band-rehearsal-four-mics'
NOTCHED, OMNI = 'over-notched-workshop-pa', 'omni-in-front-of-speaker'
KARAOKE, MEETING = 'karaoke-in-front-of-speaker', 'six-open-meeting-mics'
# Preset: (status, exit status)
EXPECTED = {
    BENCH: ('PASS', 0), TALKBACK: ('PASS', 0), WEDGE: ('PASS', 0), PATIO: ('PASS', 0),
    PODIUM: ('WARN', 0), BAND: ('WARN', 0), NOTCHED: ('WARN', 0),
    OMNI: ('FAIL', 1), KARAOKE: ('FAIL', 1), MEETING: ('FAIL', 1)}
FIGURES = ('judged_on', 'pag_at_zero_fsm_db', 'pag_db', 'nag_db', 'headroom_db', 'actual_fsm_db',
           'effective_polar_rejection_db')
# All distances are equal, in the free field and with an omni: PAG at an FSM of 0 dB, NAG and the actual FSM are 0 dB.
UNITY = ('--d0-m', '1', '--d1-m', '1', '--d2-m', '1', '--ds-m', '1', '--ead-m', '1')
PLAIN = ('--d0-m', '8', '--d1-m', '4', '--d2-m', '5', '--ds-m', '0.5')
PLAIN_VALUES = {'d0_m': 8.0, 'd1_m': 4.0, 'd2_m': 5.0, 'ds_m': 0.5}
ONE_ERROR = r'\Aerror: [^\n]+\n\Z'


def flag(name):
    return '--notch' if name == 'notches' else '--' + name.replace('_', '-')


def as_args(values):
    """The command line for the arguments of audit_feedback_margin."""
    args = []
    for name, value in values.items():
        if name == 'notches':
            args += [f"--notch={item['freq_hz']}:{item['q']}:{item['gain_db']}" for item in value]
        else:
            args.append(f'{flag(name)}={value}')
    return args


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


def preset_values(name):
    return {key: value for key, value in script.PRESETS[name].items() if key != 'description'}


class Case(unittest.TestCase):
    maxDiff = None

    def check_preset(self, preset):
        status, code = EXPECTED[preset]
        result = data('--preset', preset)
        self.assertEqual((result['preset'], result['status'], result['exit_status']), (preset, status, code))
        self.assertEqual(result['advisor'], advisor.audit_feedback_margin(**preset_values(preset)).to_dict())
        code_of_text, out, err = call('--preset', preset)
        self.assertEqual((code_of_text, err), (code, ''))
        self.assertTrue(out.endswith(f'\nSTATUS: {status}\n'))
        return result

    def check_override(self, name, value, preset=BENCH):
        """The option reaches the advisor, and the result is that of a direct call."""
        args = ('--preset', preset, f'{flag(name)}={value}')
        result = data(*args)
        self.assertEqual(result['overrides'], {name: value})
        self.assertNotEqual(preset_values(preset).get(name), value)
        self.assertEqual(result['advisor']['inputs'][name], value)
        self.assertEqual(result['advisor'], advisor.audit_feedback_margin(**result['inputs']).to_dict())
        self.assertNotEqual(result['advisor'], data('--preset', preset)['advisor'])
        shown = f'{value:g}' if isinstance(value, float) else value
        self.assertIn(f'{flag(name)} {shown} ', text(*args))
        return result

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ONE_ERROR)
            self.assertIn(says, err)


class PresetTest(Case):
    def test_the_presets_are_the_expected_ones(self):
        self.assertEqual(list(script.PRESETS), list(EXPECTED))

    def test_workbench_passes(self):
        self.assertEqual(self.check_preset(BENCH)['judged_on'], 'reverberant')

    def test_talkback_passes(self):
        self.check_preset(TALKBACK)

    def test_wedge_in_the_null_passes(self):
        mic = self.check_preset(WEDGE)['advisor']['microphone']
        self.assertAlmostEqual(mic['speaker_angle_deg'], mic['null_angle_deg'], delta=1)

    def test_patio_passes_in_the_free_field(self):
        result = self.check_preset(PATIO)
        self.assertEqual(result['judged_on'], 'free_field')
        self.assertIsNone(result['advisor']['room'])

    def test_podium_warns_beyond_the_critical_distance(self):
        self.assertTrue(self.check_preset(PODIUM)['advisor']['room']['reverberant_limited'])

    def test_band_warns_by_the_open_microphones(self):
        self.assertEqual(self.check_preset(BAND)['advisor']['options'][0]['action'], 'mute_unused_mics')
        self.assertEqual(data('--preset', BAND, '--nom', 1)['status'], 'PASS')

    def test_over_notched_warns_with_the_notch_warning(self):
        result = self.check_preset(NOTCHED)
        self.assertEqual(result['derived']['notch_count'], 5)
        self.assertGreater(result['derived']['notch_count'], advisor.MANY_NOTCHES)
        self.assertIn('5 notches are many', result['advisor']['eq']['warnings'][0])
        self.assertIn('5 notches are many', text('--preset', NOTCHED))

    def test_omni_fails_without_a_null(self):
        result = self.check_preset(OMNI)
        self.assertIsNone(result['advisor']['microphone']['null_angle_deg'])
        self.assertLess(result['actual_fsm_db'], 0)

    def test_karaoke_fails(self):
        self.check_preset(KARAOKE)

    def test_meeting_fails(self):
        self.check_preset(MEETING)

    def test_only_one_preset_has_many_notches(self):
        many = [name for name in EXPECTED if 'are many' in text('--preset', name)]
        self.assertEqual(many, [NOTCHED])

    def test_every_status_has_two_presets(self):
        statuses = [status for status, _ in EXPECTED.values()]
        for status in advisor.SEVERITIES:
            self.assertGreaterEqual(statuses.count(status), 2)

    def test_the_geometry_of_every_preset_is_possible(self):
        for name in EXPECTED:
            self.assertFalse([item for item in data('--preset', name)['advisor']['not_judged'] if 'geometry' in item])

    def test_default_preset(self):
        self.assertEqual(script.DEFAULT_PRESET, BENCH)
        for extra in ((), ('--json',)):
            self.assertEqual(call(*extra), call('--preset', BENCH, *extra))

    def test_a_run_does_not_change_the_presets(self):
        before, inside = copy.deepcopy(script.PRESETS), copy.deepcopy(advisor.PRESETS)
        data('--preset', TALKBACK, '--dc-m', 2)
        data('--preset', NOTCHED, '--notch', 500)
        call('--all')
        self.assertEqual((script.PRESETS, advisor.PRESETS), (before, inside))

    def test_every_preset_as_a_process_from_another_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, (_, code) in EXPECTED.items():
                with self.subTest(preset=name):
                    done = run('--preset', name, '--json', cwd=folder)
                    self.assertEqual(done.returncode, code)
                    self.assertEqual((done.returncode, done.stdout, done.stderr), call('--preset', name, '--json'))

    def test_text_as_a_process_with_a_relative_path(self):
        done = subprocess.run([sys.executable, str(SCRIPT.relative_to(ROOT)), '--preset', KARAOKE], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr), call('--preset', KARAOKE))


class ListPresetsTest(Case):
    def test_text_has_every_preset_with_its_status(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(re.findall(r'(?m)^  ([a-z0-9-]+) \[([A-Z]+)\]', out),
                         [(name, status) for name, (status, _) in EXPECTED.items()])

    def test_text_marks_the_default_and_is_illustrative(self):
        out = call('--list-presets')[1]
        self.assertIn(f'{BENCH} [PASS] (default):', out)
        self.assertEqual(out.count('(default)'), 1)
        self.assertIn('ILLUSTRATIVE and not measurements', out)

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        self.assertEqual((code, err), (0, ''))
        listed = strict_json(out)
        self.assertEqual((listed['schema_version'], listed['kind'], listed['default']),
                         (1, 'pa_feedback_presets', BENCH))
        self.assertIn('ILLUSTRATIVE', listed['illustrative'])
        self.assertEqual([(row['preset'], row['status'], row['exit_status']) for row in listed['presets']],
                         [(name, *expected) for name, expected in EXPECTED.items()])

    def test_json_inputs_give_the_same_status(self):
        for row in strict_json(call('--list-presets', '--json')[1])['presets']:
            self.assertEqual(row['inputs'], preset_values(row['preset']))
            self.assertEqual(advisor.audit_feedback_margin(**row['inputs']).status, row['status'])

    def test_format_json(self):
        self.assertEqual(call('--list-presets', '--format', 'json'), call('--list-presets', '--json'))

    def test_refuses_a_preset(self):
        self.refused('--list-presets', '--preset', BENCH, says='not allowed with')

    def test_refuses_an_override(self):
        self.refused('--list-presets', '--nom', '2', says='--list-presets: cannot be combined with --nom')


class AllTest(Case):
    def test_json_has_every_result(self):
        result = data('--all')
        self.assertEqual((result['schema_version'], result['kind']), (1, 'pa_feedback_verifications'))
        self.assertEqual(result['verifications'], [data('--preset', name) for name in EXPECTED])

    def test_the_worst_status_decides(self):
        result = data('--all')
        self.assertEqual((result['status'], result['ok'], result['exit_status']), ('FAIL', False, 1))

    def test_worst_of_warn_and_pass_is_warn(self):
        some = {name: script.PRESETS[name] for name in (PODIUM, BENCH)}
        with mock.patch.object(script, 'PRESETS', some):
            result = data('--all')
        self.assertEqual((result['status'], result['ok'], result['exit_status']), ('WARN', True, 0))

    def test_text_is_a_table(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        rows = re.findall(r'(?m)^(PASS|WARN|FAIL) +([a-z-]+) +(-?[0-9.]+) dB +6 dB +(\d+) +(\d) +([a-z ]+)$', out)
        self.assertEqual([(name, status) for status, name, *_ in rows],
                         [(name, status) for name, (status, _) in EXPECTED.items()])
        for _, name, margin, nom, notches, judged_on in rows:
            result = data('--preset', name)
            self.assertTrue(0 <= result['actual_fsm_db'] - float(margin) < 0.1)
            self.assertEqual((int(nom), int(notches), judged_on), (
                result['advisor']['inputs']['nom'], result['derived']['notch_count'],
                result['judged_on'].replace('_', ' ')))
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))

    def test_table_says_that_the_values_are_illustrative(self):
        self.assertIn(script.ILLUSTRATIVE_NOTE, text('--all'))

    def test_refuses_an_override(self):
        self.refused('--all', '--ds-m', '0.1', says='--all: cannot be combined with --ds-m')

    def test_refuses_a_preset(self):
        self.refused('--all', '--preset', BENCH, says='not allowed with')


class JsonTest(Case):
    TYPES = {
        'schema_version': int, 'kind': str, 'read_only': bool, 'applied': bool, 'live_sound_changed': bool,
        'preset': str, 'description': str, 'status': str, 'ok': bool, 'exit_status': int, 'judged_on': str,
        'pag_at_zero_fsm_db': float, 'pag_db': float, 'nag_db': float, 'headroom_db': float, 'actual_fsm_db': float,
        'effective_polar_rejection_db': float, 'overrides': dict, 'inputs': dict, 'derived': dict, 'notes': dict,
        'advisor': dict}

    def test_keys_and_types(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual({key: type(value) for key, value in result.items()}, self.TYPES)
            self.assertEqual(list(result), list(self.TYPES))

    def test_constant_fields(self):
        result = data()
        self.assertEqual([result[key] for key in ('schema_version', 'kind', 'read_only', 'applied',
                                                  'live_sound_changed')],
                         [1, 'pa_feedback_verification', True, False, False])

    def test_without_a_preset(self):
        result = data(*PLAIN)
        self.assertEqual((result['preset'], result['description'], result['notes']),
                         (None, None, {'illustrative': None, 'changes': []}))
        self.assertEqual(list(result), list(self.TYPES))

    def test_top_level_figures_are_those_of_the_advisor(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for key in ('status', 'ok', *FIGURES):
                self.assertEqual(result[key], result['advisor'][key])

    def test_derived_fields(self):
        for name in EXPECTED:
            result = data('--preset', name)
            report, derived = result['advisor'], result['derived']
            self.assertEqual(list(derived), ['margin_shortfall_db', 'notch_count', 'note'])
            self.assertAlmostEqual(derived['margin_shortfall_db'], max(0, -report['headroom_db']), places=5)
            self.assertEqual(derived['notch_count'], len(report['inputs']['notches']))
            self.assertIn('not by the advisor', derived['note'])

    def test_no_shortfall_is_exactly_zero(self):
        self.assertEqual(data()['derived']['margin_shortfall_db'], 0)

    def test_output_is_deterministic(self):
        for args in (('--json',), (), ('--all', '--json'), ('--list-presets', '--json')):
            self.assertEqual(call(*args), call(*args))

    def test_output_does_not_depend_on_the_hash_seed(self):
        args = ('--preset', TALKBACK, '--dc-m', '2', '--json')
        self.assertEqual(run(*args, env={'PYTHONHASHSEED': '1'}).stdout, run(*args, env={'PYTHONHASHSEED': '2'}).stdout)

    def test_format_json_equals_json(self):
        for name in EXPECTED:
            expected = call('--preset', name, '--json')
            self.assertEqual(call('--preset', name, '--format', 'json'), expected)
            self.assertEqual(call('--preset', name, '--format', 'json', '--json'), expected)

    def test_format_text_is_the_default(self):
        self.assertEqual(call('--format', 'text'), call())

    def test_json_is_ascii_and_ends_with_a_newline(self):
        out = call('--json')[1]
        self.assertTrue(out.isascii() and out.endswith('}\n'))

    def test_a_nan_is_never_printed(self):
        with self.assertRaises(ValueError):
            script.as_json_text({'value': float('nan')})


class AdvisorTest(Case):
    def test_embedded_report_equals_a_direct_call_with_the_same_inputs(self):
        for args in (('--preset', NOTCHED), ('--preset', WEDGE, '--nom', '3'), PLAIN):
            result = data(*args)
            self.assertEqual(result['advisor'], advisor.audit_feedback_margin(**result['inputs']).to_dict())

    def test_inputs_of_the_advisor_give_the_same_report_again(self):
        for name in EXPECTED:
            report = data('--preset', name)['advisor']
            self.assertEqual(advisor.audit_feedback_margin(**report['inputs']).to_dict(), report)

    def test_the_command_of_the_advisor_agrees(self):
        for name, (_, expected) in EXPECTED.items():
            with self.subTest(preset=name):
                code, out, err = capture(advisor.main, *as_args(preset_values(name)), '--json')
                self.assertEqual((code, err), (expected, ''))
                self.assertEqual(strict_json(out), data('--preset', name)['advisor'])

    def test_the_process_of_the_advisor_agrees(self):
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.feedback_margin_advisor',
                               *as_args(preset_values(KARAOKE)), '--json'],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        report, ours = strict_json(done.stdout), data('--preset', KARAOKE)
        self.assertEqual(done.returncode, ours['exit_status'])
        for key in ('status', 'ok', *FIGURES):
            self.assertEqual(report[key], ours[key])

    def test_presets_of_the_advisor_as_options(self):
        for name, values in advisor.list_presets().items():
            del values['description']
            expected = {**advisor.audit_feedback_margin(name).to_dict(), 'preset': None}
            self.assertEqual(data(*as_args(values))['advisor'], expected)

    def test_overrides_are_merged_as_in_the_advisor(self):
        changes = ({'dc_m': 1.0}, {'room_volume_m3': 50.0}, {'room_l_m': 8.0, 'room_w_m': 5.0, 'room_h_m': 3.0},
                   {'speaker': 'in_ceiling'}, {'speaker_q': 4.0}, {'rt60_s': 0.5}, {'ds_m': 0.2, 'nom': 2},
                   {'room_l_m': 9.0}, {'speaker_q': 4.0, 'speaker': 'horn_pa'}, {'dc_m': 1.0, 'rt60_s': 1.0},
                   {'notches': [{'freq_hz': 500.0}]})
        with mock.patch.dict(advisor.PRESETS, script.PRESETS):
            for preset in EXPECTED:
                for change in changes:
                    with self.subTest(preset=preset, change=change):
                        try:
                            expected = {**advisor.audit_feedback_margin(preset, **change).to_dict(), 'preset': None}
                        except advisor.FeedbackMarginAdvisorError as error:
                            with self.assertRaises(advisor.FeedbackMarginAdvisorError) as caught:
                                script.verify(preset, change)
                            self.assertEqual(caught.exception.message, error.message)
                        else:
                            self.assertEqual(script.verify(preset, change)['advisor'], expected)

    def test_the_advisor_is_called_once_with_the_inputs(self):
        with mock.patch.object(advisor, 'audit_feedback_margin', wraps=advisor.audit_feedback_margin) as audit:
            script.verify(BENCH, {'nom': 2})
        audit.assert_called_once_with(**{**preset_values(BENCH), 'nom': 2})

    def test_verdict_and_figures_are_taken_from_the_advisor(self):
        report = advisor.audit_feedback_margin(**preset_values(BENCH)).to_dict()
        fake = mock.Mock(status='FAIL', ok=False)
        fake.to_dict.return_value = {**report, 'status': 'FAIL', 'pag_db': -42.0, 'nag_db': 77.0}
        with mock.patch.object(advisor, 'audit_feedback_margin', return_value=fake):
            code, out, _ = call()
        self.assertEqual(code, 1)
        self.assertIn('PAG                 -42.0 dB', out)
        self.assertIn('NAG                 77.0 dB', out)
        self.assertTrue(out.endswith('STATUS: FAIL\n'))


class TextTest(Case):
    def test_every_text_of_the_advisor_is_printed(self):
        for name in EXPECTED:
            report, printed = data('--preset', name)['advisor'], text('--preset', name)
            for item in report['findings']:
                self.assertIn(f"[{item['severity']}] {item['code']}: {item['message']}", printed)
            for line in (*report['eq']['warnings'], *report['recommendations'], *report['not_judged'],
                         *report['assumptions'], report['safety_note']):
                self.assertIn(line, printed)

    def test_name_description_and_illustrative_note(self):
        for name, preset in script.PRESETS.items():
            self.assertIn(f"Preset: {name} {preset['description']} {script.ILLUSTRATIVE_NOTE}",
                          text('--preset', name))

    def test_figures(self):
        printed = text('--preset', PODIUM)
        for part in ('D0 8 m, D1 3.5 m, D2 5 m, Ds 0.5 m, EAD 1.2 m',
                     'cardioid, null at 180 degrees, loudspeaker at 135 degrees',
                     'NOM 2, 3.0 dB loss', 'Judged on reverberant', 'Wanted FSM 6 dB', 'the microphone is beyond it'):
            self.assertIn(part, printed)

    def test_figures_are_those_of_the_advisor(self):
        for name in EXPECTED:
            report, printed = data('--preset', name)['advisor'], text('--preset', name)
            self.assertIn(f"PAG {report['pag_db']:.1f} dB", printed)
            self.assertIn(f"NAG {report['nag_db']:.1f} dB", printed)
            self.assertIn(f"Polar rejection {report['effective_polar_rejection_db']:.1f} dB counted", printed)
            if report['room']:
                self.assertIn(f"Critical distance {report['room']['critical_distance_m']:.2f} m", printed)

    def test_free_field(self):
        printed = text('--preset', PATIO)
        self.assertIn('Critical distance not given, so this is the free field Judged on free field', printed)
        self.assertNotIn('only for comparison', printed)

    def test_stated_critical_distance(self):
        self.assertIn('Critical distance 1.40 m, stated; the microphone is within it', text('--preset', WEDGE))

    def test_omni_has_no_null(self):
        self.assertIn('omni, no null', text('--preset', OMNI))

    def test_filters(self):
        printed = text('--preset', NOTCHED)
        for part in ('feedback_hpf ButterworthHighpass, 100 Hz, order 4', '(cut-only, not applied, 5 notches)',
                     'feedback_notch_4 Peaking, 2500 Hz, Q 14, -9 dB', 'feedback_limiter Limiter, -6 dBFS'):
            self.assertIn(part, printed)

    def test_one_notch_is_singular(self):
        self.assertIn('not applied, 1 notch)', text('--notch', '500', '--preset', BENCH))

    def test_margins_are_cut_and_not_rounded_up(self):
        printed = text(*PLAIN, '--fsm-db', '5.65')
        margin = data(*PLAIN)['actual_fsm_db']
        self.assertAlmostEqual(margin, 5.666, places=3)         # rounded, this would read 5.7
        self.assertIn('Actual FSM 5.6 dB', printed)
        self.assertIn('STATUS: PASS', printed)

    def test_a_small_shortfall_is_not_zero(self):
        self.assertIn('Margin shortfall 0.1 dB', text(*PLAIN, '--fsm-db', '5.69'))

    def test_lines_are_not_too_long(self):
        for args in (('--all',), ('--list-presets',), ('--help',), PLAIN,
                     *(('--preset', name) for name in EXPECTED)):
            self.assertLessEqual(max(map(len, call(*args)[1].splitlines())), 100, args)

    def test_nothing_not_judged_is_none(self):
        self.assertIn('Not judged: - none', text())


class OverrideTest(Case):
    def test_d0(self):
        self.check_override('d0_m', 7.5)

    def test_d1(self):
        self.check_override('d1_m', 1.5)

    def test_d2(self):
        self.check_override('d2_m', 6.5)

    def test_ds_changes_the_verdict(self):
        self.assertEqual(self.check_override('ds_m', 0.1, preset=PODIUM)['status'], 'PASS')

    def test_ead(self):
        self.check_override('ead_m', 2.5)

    def test_nom_changes_the_verdict(self):
        self.assertEqual(self.check_override('nom', 8, preset=BAND)['status'], 'FAIL')

    def test_fsm_changes_the_verdict(self):
        self.assertEqual(self.check_override('fsm_db', 3.5, preset=PODIUM)['status'], 'PASS')

    def test_polar_pattern(self):
        self.check_override('polar_pattern', 'omni')

    def test_speaker_angle_changes_the_verdict(self):
        self.assertEqual(self.check_override('speaker_angle_deg', 180.0, preset=KARAOKE)['status'], 'PASS')

    def test_rt60(self):
        self.check_override('rt60_s', 2.5)

    def test_room_volume(self):
        self.check_override('room_volume_m3', 60.0)

    def test_speaker_q(self):
        result = self.check_override('speaker_q', 7.0)
        self.assertIsNone(result['advisor']['inputs']['speaker'])

    def test_speaker(self):
        self.check_override('speaker', 'horn_pa')

    def test_speaker_and_the_same_q_agree(self):
        by_name, by_q = data('--speaker', 'horn_pa', '--preset', BENCH), data('--speaker-q', 12, '--preset', BENCH)
        for key in FIGURES:
            self.assertEqual(by_name[key], by_q[key])

    def test_speaker_replaces_a_stated_q(self):
        values = {**preset_values(BENCH), 'speaker_q': 7.0, 'description': 'x'}
        del values['speaker']
        with mock.patch.dict(script.PRESETS, {BENCH: values}):
            self.assertNotIn('speaker_q', data('--preset', BENCH, '--speaker', 'horn_pa')['inputs'])

    def test_dc_replaces_the_whole_room(self):
        result = self.check_override('dc_m', 2.0, preset=TALKBACK)
        self.assertEqual(set(result['inputs']), {*PLAIN_VALUES, 'polar_pattern', 'speaker_angle_deg', 'dc_m'})
        self.assertEqual(result['notes']['changes'], [
            '--dc-m replaces --room-l-m, --room-w-m, --room-h-m, --rt60-s, --speaker of the preset.'])
        self.assertIn('Note: --dc-m replaces', text('--preset', TALKBACK, '--dc-m', 2))

    def test_dc_replaces_dc(self):
        result = self.check_override('dc_m', 0.7, preset=WEDGE)
        self.assertEqual(result['notes']['changes'], [])

    def test_volume_replaces_the_dimensions(self):
        result = self.check_override('room_volume_m3', 60.0, preset=TALKBACK)
        self.assertFalse({'room_l_m', 'room_w_m', 'room_h_m'} & set(result['inputs']))

    def test_dimensions_replace_the_volume(self):
        result = data('--preset', BENCH, '--room-l-m', 8, '--room-w-m', 5, '--room-h-m', 3)
        self.assertNotIn('room_volume_m3', result['inputs'])
        self.assertEqual(result['advisor']['room']['volume_m3'], 120)
        self.assertEqual(result['notes']['changes'], ['--room-l-m replaces --room-volume-m3 of the preset.'])

    def test_one_dimension_of_three(self):
        for name in ('room_l_m', 'room_w_m', 'room_h_m'):
            self.check_override(name, 5.0, preset=TALKBACK)

    def test_one_dimension_for_a_volume_is_refused(self):
        self.refused('--preset', BENCH, '--room-l-m', 5, says='--room-w-m: is required together with --room-l-m')

    def test_rt60_for_a_stated_critical_distance_is_refused(self):
        self.refused('--preset', WEDGE, '--rt60-s', 1, says='--rt60-s: cannot be given together with --dc-m')

    def test_hpf_frequency(self):
        result = self.check_override('hpf_hz', 90.0)
        self.assertEqual(self.filters(result)['feedback_hpf']['parameters']['freq'], 90)

    def test_hpf_order(self):
        result = self.check_override('hpf_order', 2)
        self.assertEqual(self.filters(result)['feedback_hpf']['parameters']['order'], 2)

    def test_hpf_type(self):
        result = self.check_override('hpf_type', 'linkwitz_riley')
        self.assertEqual(self.filters(result)['feedback_hpf']['parameters']['type'], 'LinkwitzRileyHighpass')

    def test_limiter(self):
        result = self.check_override('limiter_dbfs', -3.5)
        self.assertEqual(self.filters(result)['feedback_limiter']['parameters']['clip_limit'], -3.5)

    @staticmethod
    def filters(result):
        return result['advisor']['eq']['camilladsp_filters']

    def notch(self, value):
        return self.filters(data('--preset', BENCH, '--notch', value))['feedback_notch_1']['parameters']

    def test_notch_with_the_defaults_of_the_advisor(self):
        self.assertEqual(self.notch('2500'), {'type': 'Peaking', 'freq': 2500, 'q': advisor.DEFAULT_NOTCH_Q,
                                              'gain': advisor.DEFAULT_NOTCH_GAIN_DB})

    def test_notch_with_q(self):
        self.assertEqual(self.notch('2500:11'), {'type': 'Peaking', 'freq': 2500, 'q': 11, 'gain': -6})

    def test_notch_with_q_and_gain(self):
        self.assertEqual(self.notch('2500:11:-3.5'), {'type': 'Peaking', 'freq': 2500, 'q': 11, 'gain': -3.5})

    def test_notches_replace_those_of_the_preset(self):
        result = data('--preset', NOTCHED, '--notch', 500, '--notch', 1000)
        self.assertEqual(result['derived']['notch_count'], 2)
        self.assertEqual(result['status'], 'WARN')
        self.assertNotIn('are many', ' '.join(result['advisor']['eq']['warnings']))
        self.assertIn('--notch 500, 1000', text('--preset', NOTCHED, '--notch', 500, '--notch', 1000))

    def test_the_fourth_notch_warns(self):
        args = [part for freq in (500, 1000, 2000) for part in ('--notch', freq)]
        self.assertNotIn('are many', text('--preset', BENCH, *args))
        self.assertIn('4 notches are many', text('--preset', BENCH, *args, '--notch', 4000))

    def test_filters_do_not_change_the_margin(self):
        result = data('--preset', PODIUM, '--notch', '1000:10:-12', '--hpf-hz', 120, '--limiter-dbfs', -12)
        for key in ('status', *FIGURES):
            self.assertEqual(result[key], data('--preset', PODIUM)[key])

    def test_every_field_of_the_advisor_has_an_option(self):
        fields = {field.name for field in dataclasses.fields(advisor.FeedbackSetup)}
        self.assertEqual(set(script.FIELDS), fields)

    def test_values_without_a_preset(self):
        result = data(*PLAIN)
        self.assertEqual(result['inputs'], PLAIN_VALUES)
        self.assertEqual(result['advisor'], advisor.audit_feedback_margin(**PLAIN_VALUES).to_dict())
        self.assertIn('Preset: none', text(*PLAIN))

    def test_all_overrides_together(self):
        values = {'d0_m': 7.0, 'd1_m': 3.0, 'd2_m': 5.0, 'ds_m': 0.2, 'ead_m': 1.5, 'nom': 3, 'fsm_db': 8.0,
                  'polar_pattern': 'figure8', 'speaker_angle_deg': 90.0, 'rt60_s': 0.9, 'room_volume_m3': 70.0,
                  'speaker_q': 3.0, 'hpf_hz': 85.0, 'hpf_order': 2, 'hpf_type': 'linkwitz_riley',
                  'notches': [{'freq_hz': 700.0, 'q': 12.0, 'gain_db': -2.0}], 'limiter_dbfs': -9.0}
        result = data('--preset', TALKBACK, *as_args(values))
        self.assertEqual((result['inputs'], result['overrides']), (values, values))

    def test_exponent_and_separate_negative_value(self):
        self.assertEqual(data(*PLAIN, '--nom', '2', '--fsm-db', '45e-1', '--limiter-dbfs', '-3')['overrides'],
                         {**PLAIN_VALUES, 'nom': 2, 'fsm_db': 4.5, 'limiter_dbfs': -3})


class BoundaryTest(Case):
    def test_the_ends_of_every_range_are_allowed(self):
        # Within a complete setup where the value does not contradict another one.
        room = {'rt60_s': 1.0, 'room_volume_m3': 100.0}
        for name in script.FIELDS:
            if name not in advisor.LIMITS:
                continue
            values = dict(PLAIN_VALUES)
            if name in ('rt60_s', 'room_volume_m3', 'speaker_q'):
                values.update(room)
            elif name in ('room_l_m', 'room_w_m', 'room_h_m'):
                values.update(rt60_s=1.0, room_l_m=5.0, room_w_m=5.0, room_h_m=5.0)
            for value in advisor.LIMITS[name][:2]:
                with self.subTest(name=name, value=value):
                    result = data(*as_args({**values, name: value}))
                    self.assertEqual(result['advisor']['inputs'][name], value)

    def test_just_outside_of_every_range(self):
        for name in script.FIELDS:
            if name in advisor.LIMITS:
                low, high, _ = advisor.LIMITS[name]
                for value in (low - 0.0001, high + 0.0001):
                    with self.subTest(name=name, value=value):
                        self.refused('--preset', BENCH, f'{flag(name)}={value}',
                                     says=f'error: {flag(name)}: must be a finite number from')

    def test_nom(self):
        for nom in (1, advisor.MAX_NOM):
            self.assertEqual(data('--preset', BENCH, '--nom', nom)['advisor']['inputs']['nom'], nom)
        for nom in (0, -1, advisor.MAX_NOM + 1):
            self.refused('--preset', BENCH, f'--nom={nom}', says='--nom: must be a whole number from 1 to 128')

    def test_hpf_order(self):
        for order in advisor.HPF_ORDERS:
            self.assertEqual(data('--preset', BENCH, '--hpf-order', order)['advisor']['inputs']['hpf_order'], order)
        for order in (0, 3, 8, -2):
            self.refused('--preset', BENCH, f'--hpf-order={order}', says='--hpf-order: must be 2 or 4')

    def test_ends_of_the_notch_ranges(self):
        for value in ('100:10:-12', '12000:16:0'):
            self.assertEqual(data('--preset', BENCH, '--notch', value)['derived']['notch_count'], 1)

    def test_outside_of_the_notch_ranges(self):
        for value, key in (('99.9', 'freq_hz'), ('12000.1', 'freq_hz'), ('500:9.9', 'q'), ('500:16.1', 'q'),
                           ('500:14:-12.1', 'gain_db')):
            self.refused('--preset', BENCH, '--notch', value, says=f'--notch number 1: {key} must be')

    def test_an_actual_fsm_of_exactly_the_wanted_one_passes(self):
        # In the free field 20 dB come from Ds, and an EAD equal to D0 needs no gain.
        self.assertEqual(self.margin(fsm=20), (20, 'PASS', 0))

    def test_an_actual_fsm_just_below_the_wanted_one_warns(self):
        self.assertEqual(self.margin(fsm=6.0207, ds=0.5), (6.0206, 'WARN', 0))

    def test_the_wanted_fsm_within_the_rounding_passes(self):
        self.assertEqual(self.margin(fsm=6.0205, ds=0.5), (6.0206, 'PASS', 0))

    def test_a_shortfall_at_the_border(self):
        self.assertEqual(data(*UNITY, '--ds-m', 0.5, '--fsm-db', 6.0207)['derived']['margin_shortfall_db'], 0.0001)

    def test_below_3_db_fails_whatever_is_wanted(self):
        result = data(*UNITY, '--fsm-db', 0)
        self.assertEqual((result['actual_fsm_db'], result['status'], result['exit_status']), (0, 'FAIL', 1))
        self.assertEqual(result['derived']['margin_shortfall_db'], 0)

    def test_just_above_3_db_warns(self):
        actual, status, code = self.margin(fsm=6, ds=0.707)
        self.assertTrue(3 < actual < 3.02)
        self.assertEqual((status, code), ('WARN', 0))

    def test_just_below_3_db_fails(self):
        actual, status, code = self.margin(fsm=6, ds=0.708)
        self.assertTrue(2.99 < actual < 3)
        self.assertEqual((status, code), ('FAIL', 1))
        self.assertIn('Actual FSM 2.9 dB', text(*UNITY, '--ds-m', 0.708))

    @staticmethod
    def margin(fsm, ds=0.1):
        result = data(*UNITY, '--ds-m', ds, '--fsm-db', fsm)
        return result['actual_fsm_db'], result['status'], result['exit_status']

    def test_real_rejection_is_capped(self):
        result = data(*PLAIN, '--polar-pattern', 'cardioid', '--speaker-angle-deg', 180)
        self.assertEqual(result['effective_polar_rejection_db'], advisor.REAL_REJECTION_LIMIT_DB)
        self.assertEqual(result['advisor']['microphone']['ideal_rejection_db'], advisor.IDEAL_REJECTION_LIMIT_DB)


class InvalidInputTest(Case):
    NUMBERS = tuple(name for name in script.FIELDS if name in advisor.LIMITS)

    def test_unknown_preset(self):
        self.refused('--preset', 'no-such-preset', says='--preset')

    def test_a_preset_of_the_advisor_is_unknown(self):
        self.refused('--preset', next(iter(advisor.PRESETS)), says='--preset')

    def test_empty_preset(self):
        self.refused('--preset', '', says='--preset')

    def test_unknown_option(self):
        self.refused('--no-such-option', says='unrecognized arguments')

    def test_positional_argument(self):
        self.refused('microphone', says='unrecognized arguments')

    def test_abbreviated_option(self):
        self.refused('--pres', BENCH, says='unrecognized arguments')

    def test_missing_value(self):
        self.refused('--d0-m', says='expected one argument')

    def test_line_break_and_escape_stay_on_one_line(self):
        self.refused('--no\nsuch\x1boption')
        self.refused('--preset', 'a\nb\x1b\u2028c')
        self.refused('--polar-pattern', 'a\nb', *PLAIN)

    def test_there_are_sixteen_numbers(self):
        self.assertEqual(len(self.NUMBERS), 16)

    def test_not_a_number(self):
        for name in self.NUMBERS:
            for value in ('abc', '', '1,5', '1_000', '0x10', '\u0663', ' 5'):
                with self.subTest(name=name, value=value):
                    self.refused('--preset', BENCH, f'{flag(name)}={value}', says=flag(name))

    def test_nan(self):
        for name in self.NUMBERS:
            for value in ('nan', 'NaN', '-nan'):
                self.refused('--preset', BENCH, f'{flag(name)}={value}', says='is not a finite number')

    def test_infinity(self):
        for name in self.NUMBERS:
            for value in ('inf', '-inf', 'Infinity', '1e999', '-1e999'):
                self.refused('--preset', BENCH, f'{flag(name)}={value}', says=flag(name))

    def test_negative(self):
        for name in self.NUMBERS:
            if name != 'limiter_dbfs':
                self.refused('--preset', BENCH, f'{flag(name)}=-1', says=f'{flag(name)}: must be')

    def test_bool_like(self):
        for name in (*self.NUMBERS, 'nom', 'hpf_order', 'notches'):
            for value in ('true', 'False'):
                self.refused('--preset', BENCH, f'{flag(name)}={value}', says=flag(name))

    def test_whole_numbers(self):
        for name in ('nom', 'hpf_order'):
            for value in ('2.0', '1e1', 'nan', 'inf', '', 'two', '9' * 5000):
                self.refused('--preset', BENCH, f'{flag(name)}={value}', says='is not a whole number')

    def test_unknown_pattern(self):
        for value in ('shotgun', 'Cardioid', ''):
            self.refused('--preset', BENCH, f'--polar-pattern={value}', says='--polar-pattern: must be one of omni')

    def test_unknown_speaker(self):
        self.refused('--preset', BENCH, '--speaker', 'soundbar', says='--speaker: must be one of bookshelf_wide')

    def test_unknown_hpf_type(self):
        self.refused('--preset', BENCH, '--hpf-type', 'bessel', says='--hpf-type: must be one of butterworth')

    def test_each_distance_is_required(self):
        for name in PLAIN_VALUES:
            values = {key: value for key, value in PLAIN_VALUES.items() if key != name}
            self.refused(*as_args(values), says=f'error: {flag(name)}: is required')

    def test_dc_with_any_other_room_value(self):
        for name, value in (('rt60_s', 1), ('room_volume_m3', 90), ('room_l_m', 5), ('speaker_q', 2),
                            ('speaker', 'horn_pa')):
            for start in (PLAIN, ('--preset', BENCH), ('--preset', WEDGE)):
                self.refused(*start, '--dc-m', 1, flag(name), value,
                             says=f'{flag(name)}: cannot be given together with --dc-m')

    def test_volume_with_dimensions(self):
        self.refused('--preset', TALKBACK, '--room-volume-m3', 90, '--room-l-m', 5,
                     says='--room-l-m: cannot be given together with --room-volume-m3')

    def test_speaker_with_q(self):
        self.refused('--preset', BENCH, '--speaker', 'horn_pa', '--speaker-q', 3,
                     says='--speaker: cannot be given together with --speaker-q')

    def test_incomplete_room(self):
        self.refused(*PLAIN, '--room-volume-m3', 90, says='--rt60-s: is required together with --room-volume-m3')
        self.refused(*PLAIN, '--speaker', 'horn_pa', says='--room-volume-m3: is required together with --speaker')

    def test_dimensions_with_too_large_a_volume(self):
        self.refused(*PLAIN, '--rt60-s', 1, '--room-l-m', 200, '--room-w-m', 200, '--room-h-m', 200,
                     says='--room-volume-m3: must be')

    def test_five_notches_but_not_six(self):
        args = [part for freq in (300, 600, 1200, 2400, 4800) for part in ('--notch', freq)]
        self.assertEqual(data('--preset', BENCH, *args)['derived']['notch_count'], advisor.MAX_NOTCHES)
        self.refused('--preset', BENCH, *args, '--notch', 9600, says='--notch: at most 5 notches are allowed')

    def test_notches_that_are_too_close(self):
        self.refused('--preset', BENCH, '--notch', 1000, '--notch', 1040, says='less than 5 % apart')

    def test_notch_syntax(self):
        for value in ('', ':', '500:', '500::-6', ':14:-6', '500:14:-6:1', 'abc', '500;14', '500:nan', 'inf',
                      '500:14:-inf', '2.5k'):
            self.refused('--preset', BENCH, f'--notch={value}', says='--notch')

    def test_a_notch_never_boosts(self):
        for gain in ('0.001', '3', '+12', '1e999'):
            self.refused('--preset', BENCH, '--notch', f'500:14:{gain}', says='--notch number 1: gain_db must be')

    def test_the_wrong_notch_is_named(self):
        self.refused('--preset', BENCH, '--notch', 500, '--notch', '1000:14:3', says='--notch number 2: gain_db')

    def test_bad_format(self):
        self.refused('--format', 'yaml', says='--format')

    def test_json_contradicts_format_text(self):
        for args in (('--json', '--format', 'text'), ('--format', 'text', '--json'),
                     ('--list-presets', '--format', 'text', '--json'), ('--all', '--format', 'text', '--json')):
            code, out, err = call(*args)
            self.assertEqual((code, out, err), (2, '', 'error: --json: cannot be combined with --format text\n'))

    def test_the_process_exits_with_2(self):
        for args in (('--d0-m', 'nan'), ('--preset', 'x'), ('--preset', BENCH, '--ds-m', '0', '--json')):
            done = run(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertRegex(done.stderr, ONE_ERROR)


class CutOnlyTest(Case):
    def test_every_proposal_is_cut_only(self):
        for name in EXPECTED:
            filters = data('--preset', name)['advisor']['eq']['camilladsp_filters']
            self.assertEqual(advisor.assert_cut_only(filters), filters)
            for item in filters.values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                self.assertLess(item['parameters'].get('clip_limit', -1), 0)

    def test_the_proposal_is_that_of_the_advisor(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['advisor']['eq']['camilladsp_filters'],
                             advisor.camilladsp_filters(result['inputs'].get('notches', ())))

    def test_the_script_checks_the_proposal(self):
        with mock.patch.object(advisor, 'assert_cut_only', wraps=advisor.assert_cut_only) as check:
            result = script.verify(NOTCHED)
        check.assert_called_with(result['advisor']['eq']['camilladsp_filters'])

    def test_a_boost_in_the_report_is_refused(self):
        audit = advisor.audit_feedback_margin(**preset_values(NOTCHED))
        report = audit.to_dict()
        report['eq']['camilladsp_filters']['feedback_notch_1']['parameters']['gain'] = 3.0
        fake = mock.Mock(status='PASS', ok=True)
        fake.to_dict.return_value = report
        with mock.patch.object(advisor, 'audit_feedback_margin', return_value=fake):
            self.refused(says='gain_db must be a finite number from -12 to 0')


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

    def test_reports_keep_the_verdict(self):
        for args, code in (((), 0), (('--preset', OMNI), 1), (('--all',), 1), (('--list-presets',), 0)):
            for more in ((), ('--json',)):
                self.assertEqual(self.closed(*args, *more), (code, ''), (args, more))

    def test_help(self):
        self.assertEqual(self.closed('--help'), (0, ''))

    def test_invalid_input_is_still_reported(self):
        code, err = self.closed('--preset', 'x')
        self.assertEqual(code, 2)
        self.assertRegex(err, ONE_ERROR)


class SourceTest(Case):
    def test_imports_only_the_standard_library_and_the_advisor(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
                if node.module == 'garage_audio':
                    self.assertEqual([alias.name for alias in node.names], ['feedback_margin_advisor'])
        self.assertIn('garage_audio', found)
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))

    def test_no_formula_of_its_own(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'math'}
        self.assertLessEqual(used, {'ceil', 'floor'})       # only to cut a number for the text
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.Pow)])

    def test_derived_values_are_documented(self):
        for name in ('margin_shortfall_db', 'notch_count', 'exit_status'):
            self.assertIn(name, script.__doc__.split('DERIVED here')[1])

    def test_writes_no_file_and_no_bytecode(self):
        folders = (SCRIPT.parent, ROOT / 'garage_audio')
        with tempfile.TemporaryDirectory() as folder:
            before = [sorted(path.rglob('*')) for path in folders]
            for args in ((), ('--json',), ('--list-presets',), ('--all',), ('--preset', 'x')):
                run(*args, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual([sorted(path.rglob('*')) for path in folders], before)

    def test_opens_no_file_socket_or_process(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch('io.open', side_effect=AssertionError), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            for args, code in ((('--preset', NOTCHED), 0), (('--json',), 0), (('--all',), 1), (('--list-presets',), 0)):
                self.assertEqual(call(*args)[0], code)


class HostValuesTest(Case):
    """Nothing of the machine that the script was written or runs on."""

    # Names of accounts and machines that are also plain words in a text.
    PLAIN_WORDS = {'root', 'user', 'runner', 'build', 'test', 'audio', 'garage', 'workshop', 'speaker', 'localhost'}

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
        for args in ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--help',),
                     ('--preset', 'x')):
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
        for name in (*map(flag, script.FIELDS), '--preset', '--all', '--list-presets', '--json', '--format'):
            self.assertRegex(out, rf'(?m)^  {name}\b')

    def test_help_lists_every_preset(self):
        out = call('--help')[1]
        for name in EXPECTED:
            self.assertIn(f'\n  {name}: ', out)

    def test_help_as_a_process(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('--speaker-angle-deg', done.stdout)


if __name__ == '__main__':
    unittest.main()
