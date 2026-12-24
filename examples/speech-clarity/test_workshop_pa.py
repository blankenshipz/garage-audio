#!/usr/bin/env python3
"""Tests of plan_workshop_pa.py. Offline and standard library only; nothing is played or written.

  python3 -m unittest examples/speech-clarity/test_workshop_pa.py -v
"""
import ast
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT, SCRIPT = HERE.parents[1], HERE / 'plan_workshop_pa.py'
SPEC = importlib.util.spec_from_file_location('plan_workshop_pa', SCRIPT)
planner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(planner)
from garage_audio import speech_clarity_advisor as advisor  # noqa: E402  (the script made it importable)

PODCAST, SHOP, BARE, DUCKING = ('podcast-workbench', 'noisy-shop-pa', 'reverberant-garage-fail',
                                'voice-ducking-music')
EXPECTED = {PODCAST: ('PASS', 0), SHOP: ('WARN', 0), BARE: ('FAIL', 1), DUCKING: ('WARN', 0)}
KEYS = {'schema_version', 'kind', 'preset', 'description', 'applied', 'status', 'exit_code', 'overrides',
        'advisor_report', 'what_if', 'notes'}

# The values of the presets are written out here, so that a change of a preset is noticed.
VALUES = {
    PODCAST: {'length_m': 6, 'width_m': 4, 'height_m': 2.7, 'rt60_s': 0.4, 'speaker': 'coaxial_monitor',
              'distance_m': 1, 'noise': 'quiet_garage', 'speech_level_1m_dba': 65, 'target_snr_db': 15,
              'mode': 'podcast'},
    SHOP: {'length_m': 12, 'width_m': 8, 'height_m': 4, 'rt60_s': 0.9, 'speaker': 'horn_pa', 'distance_m': 3,
           'noise': 'air_compressor', 'speech_level_1m_dba': 98, 'target_snr_db': 10, 'mode': 'pa'},
    BARE: {'length_m': 12, 'width_m': 7, 'height_m': 3.5, 'rt60_s': 3.5, 'speaker': 'bookshelf_wide',
           'distance_m': 10, 'noise': 'hvac_fan', 'speech_level_1m_dba': 75, 'target_snr_db': 15, 'mode': 'podcast'},
    DUCKING: {'length_m': 7, 'width_m': 6, 'height_m': 2.8, 'rt60_s': 0.6, 'speaker': 'bookshelf_wide',
              'distance_m': 2, 'ambient_dba': 60, 'speech_level_1m_dba': 75, 'target_snr_db': 15,
              'mode': 'podcast'}}


def direct(preset=PODCAST, without=(), **changes):
    """The report of the advisor itself, for the values above with changes."""
    values = {name: value for name, value in VALUES[preset].items() if name not in without}
    return advisor.audit_speech_clarity(**{**values, **changes})


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def strict(text):
    """JSON without NaN and Infinity."""
    def refuse(name):
        raise ValueError(name)
    return json.loads(text, parse_constant=refuse)


def cli(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *arguments], cwd=cwd, capture_output=True, text=True,
                          timeout=60)


class Base(unittest.TestCase):
    maxDiff = None

    def plan(self, *arguments, code=0):
        got, out, err = call(*arguments, '--json')
        self.assertEqual((got, err), (code, ''))
        return strict(out)

    def judged(self, *arguments):
        """The advisor's report, whatever the status."""
        got, out, err = call(*arguments, '--json')
        self.assertIn(got, (0, 1), err)
        return strict(out)['advisor_report']

    def refused(self, *arguments, says=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertNotIn('Traceback', err)
        self.assertNotIn('usage', err)
        self.assertIn(says, err)


class PresetTests(Base):
    def check(self, preset):
        status, code = EXPECTED[preset]
        got, out, err = call('--preset', preset)
        self.assertEqual((got, err), (code, ''))
        self.assertEqual(out.splitlines()[-1], f'Result: {status}')
        plan = self.plan('--preset', preset, code=code)
        self.assertEqual((plan['preset'], plan['status'], plan['exit_code']), (preset, status, code))
        return plan

    def test_podcast_passes(self):
        report = self.check(PODCAST)['advisor_report']
        self.assertEqual((report['iec_rating'], report['issues']), ('excellent', []))

    def test_noisy_shop_warns(self):
        report = self.check(SHOP)['advisor_report']
        self.assertEqual([issue['check'] for issue in report['issues']],
                         ['intelligibility', 'signal_to_noise', 'playback_level'])
        self.assertTrue(any(text.startswith('Do not turn up') for text in report['recommendations']))

    def test_reverberant_garage_fails(self):
        report = self.check(BARE)['advisor_report']
        self.assertEqual((report['iec_rating'], len(report['violations'])), ('bad', 1))
        self.assertGreater(report['inputs']['distance_m'], report['critical_distance_m'])

    def test_ducking_warns(self):
        plan = self.check(DUCKING)
        self.assertIsNone(plan['advisor_report']['inputs']['noise'])
        self.assertTrue(any('does not model it' in note for note in plan['notes']))

    def test_lower_music_makes_the_ducking_preset_pass(self):
        self.assertEqual(self.plan('--preset', DUCKING, '--ambient', 50)['status'], 'PASS')

    def test_a_tiny_deficit_is_no_advice(self):
        report = self.plan('--preset', DUCKING, '--ambient', 54)['advisor_report']
        self.assertLess(report['snr_db'], 15)
        self.assertEqual((report['status'], report['recommendations']), ('pass', []))

    def test_bare_garage_is_not_told_to_raise_the_speech(self):
        report = self.plan('--preset', BARE, code=1)['advisor_report']
        self.assertNotIn('Raise the speech', ' '.join(report['recommendations']))

    def test_presets_cover_every_status(self):
        self.assertEqual(set(planner.PRESETS), set(EXPECTED))
        self.assertEqual({status for status, _ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_default_is_the_podcast(self):
        self.assertEqual(call(), call('--preset', PODCAST))

    def test_list(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(planner.PRESETS))
        self.assertEqual(out.count('(default)'), 1)

    def test_list_as_json(self):
        listing = strict(call('--list-presets', '--json')[1])
        self.assertEqual((listing['default'], set(listing['presets'])), (PODCAST, set(EXPECTED)))

    def test_docstring_names_the_status_of_each_preset(self):
        for preset, (status, _) in EXPECTED.items():
            self.assertRegex(planner.__doc__, rf'\* {preset}(?: \(default\))?: {status}\.')


class AdvisorTests(Base):
    """The plan has exactly what the advisor says."""

    def test_every_preset(self):
        for preset in VALUES:
            with self.subTest(preset):
                self.assertEqual(self.judged('--preset', preset), direct(preset))

    def test_all_options_together(self):
        self.assertEqual(
            self.judged('--volume', 90, '--rt60', 0.8, '--q', 7, '--distance', 2.5, '--ambient', 52, '--target-snr', 12,
                        '--speech-level-1m', 77, '--mode', 'sports', '--harsh-highs'),
            advisor.audit_speech_clarity(volume_m3=90, rt60_s=0.8, q=7, distance_m=2.5, ambient_dba=52,
                                         target_snr_db=12, speech_level_1m_dba=77, mode='sports', harsh_highs=True))

    def test_same_as_the_command_of_the_advisor(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = advisor.main('--length 12 --width 7 --height 3.5 --rt60 3.5 --speaker bookshelf_wide --distance 10 '
                                '--noise hvac_fan --speech-level-1m 75 --json'.split())
        self.assertEqual((code, strict(out.getvalue())), (1, self.judged('--preset', BARE)))

    def test_every_number_of_the_advisor_command_has_the_same_option(self):
        actions = {action.dest: action.option_strings for action in advisor._parser()._actions}
        for name, (option, _) in planner.NUMBERS.items():
            self.assertEqual(actions[name], [option])

    def test_eq_is_cut_only(self):
        for preset in VALUES:
            for more in ((), ('--harsh-highs',), ('--rt60', 20), ('--mode', 'sports')):
                with self.subTest(preset=preset, more=more):
                    eq = self.judged('--preset', preset, *more)['eq']
                    self.assertEqual(advisor.assert_cut_only(eq['filters']), eq['filters'])
                    self.assertTrue(eq['cut_only'])
                    for entry in (*(item['parameters'] for item in eq['filters'].values()), *eq['correction']):
                        self.assertLessEqual(entry.get('gain', 0), 0)

    def test_known_critical_distance(self):
        # 0.057 * sqrt(4 * 100 / 1)
        self.assertAlmostEqual(self.judged('--volume', 100, '--q', 4, '--rt60', 1)['critical_distance_m'], 1.14)

    def test_changed_advisor_changes_the_plan(self):
        changed = {**direct(), 'sti': 0.123, 'status': 'fail'}
        with mock.patch.object(planner.advisor, 'audit_speech_clarity', return_value=changed):
            code, out, _ = call()
        self.assertEqual((code, out.splitlines()[-1]), (1, 'Result: FAIL'))
        self.assertIn('0.123', out)

    def test_unknown_status_is_a_fail(self):
        with mock.patch.object(planner.advisor, 'audit_speech_clarity', return_value={**direct(), 'status': 'odd'}):
            self.assertEqual(self.plan(code=1)['status'], 'FAIL')

    def test_no_formula_in_the_script(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        used = {node.attr for node in ast.walk(tree)
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'math'}
        self.assertEqual(used, {'nan', 'isfinite'})


class OverrideTests(Base):
    def test_volume_replaces_the_sides(self):
        self.assertEqual(self.judged('--volume', 80),
                         direct(without=('length_m', 'width_m', 'height_m'), volume_m3=80))

    def test_length(self):
        self.assertEqual(self.judged('--length', 8), direct(length_m=8))

    def test_width(self):
        self.assertEqual(self.judged('--width', 5), direct(width_m=5))

    def test_height(self):
        self.assertEqual(self.judged('--height', 3), direct(height_m=3))

    def test_rt60(self):
        self.assertEqual(self.judged('--rt60', 1.2), direct(rt60_s=1.2))

    def test_speaker(self):
        for speaker in advisor.SPEAKER_PRESETS:
            with self.subTest(speaker):
                self.assertEqual(self.judged('--speaker', speaker), direct(speaker=speaker))

    def test_q_replaces_the_speaker(self):
        report = self.judged('--q', 4)
        self.assertEqual(report, direct(without=('speaker',), q=4))
        self.assertIsNone(report['inputs']['speaker'])

    def test_distance(self):
        self.assertEqual(self.judged('--distance', 3), direct(distance_m=3))

    def test_noise(self):
        for noise in advisor.NOISE_PRESETS:
            with self.subTest(noise):
                self.assertEqual(self.judged('--noise', noise), direct(noise=noise))

    def test_noise_replaces_the_ambient_level(self):
        self.assertEqual(self.judged('--preset', DUCKING, '--noise', 'hvac_fan'),
                         direct(DUCKING, ('ambient_dba',), noise='hvac_fan'))

    def test_ambient_replaces_the_noise(self):
        self.assertEqual(self.judged('--ambient', 41), direct(without=('noise',), ambient_dba=41))

    def test_target_snr(self):
        self.assertEqual(self.judged('--target-snr', 20), direct(target_snr_db=20))

    def test_speech_level_1m(self):
        self.assertEqual(self.judged('--speech-level-1m', 70), direct(speech_level_1m_dba=70))

    def test_speech_spl_replaces_the_level(self):
        self.assertEqual(self.judged('--speech-spl', 58), direct(without=('speech_level_1m_dba',), speech_spl_dba=58))

    def test_snr_replaces_the_level(self):
        self.assertEqual(self.judged('--snr', 12), direct(without=('speech_level_1m_dba',), snr_db=12))

    def test_negative_snr_fails(self):
        self.assertEqual(self.plan('--snr', -5, code=1)['status'], 'FAIL')

    def test_mode(self):
        for mode, corner in advisor.VOICE_HIGHPASS_HZ.items():
            with self.subTest(mode):
                report = self.judged('--mode', mode)
                self.assertEqual(report, direct(mode=mode))
                self.assertEqual(report['eq']['filters']['speech_highpass']['parameters']['freq'], corner)

    def test_harsh_highs(self):
        self.assertEqual(self.judged('--harsh-highs'), direct(harsh_highs=True))
        self.assertIn('speech_harshness_cut: Highshelf 10000 Hz, Q 0.7071, -3 dB', call('--harsh-highs')[1])

    def test_overrides_are_reported(self):
        self.assertEqual(self.plan('--rt60', 0.5, '--harsh-highs')['overrides'],
                         {'rt60_s': 0.5, 'harsh_highs': True})
        self.assertEqual(self.plan()['overrides'], {})

    def test_zero_is_an_override(self):
        self.assertEqual(self.judged('--ambient', 0)['inputs']['ambient_dba'], 0)

    def test_listener_outside_the_room_warns(self):
        self.assertEqual(self.judged('--distance', 9)['checks'][-1]['status'], 'warn')

    def test_presets_are_not_changed_by_a_run(self):
        before = json.dumps(planner.PRESETS)
        call('--volume', 80, '--q', 4, '--ambient', 41, '--snr', 3)
        self.assertEqual(json.dumps(planner.PRESETS), before)


class WhatIfTests(Base):
    def changes(self, *arguments):
        got, out, _ = call(*arguments, '--json')
        self.assertIn(got, (0, 1))
        return [set(item['values']) for item in strict(out)['what_if']]

    def test_every_line_is_a_run_of_the_advisor(self):
        for preset, (_, code) in EXPECTED.items():
            for item in self.plan('--preset', preset, code=code)['what_if']:
                with self.subTest(preset=preset, change=item['change']):
                    report = direct(preset, ('ambient_dba',) if 'noise' in item['values'] else (), **item['values'])
                    self.assertEqual({name: item[name] for name in planner.COMPARED},
                                     {name: report[name] for name in planner.COMPARED})
                    self.assertEqual(item['status'], report['status'].upper())

    def test_every_change_for_the_bare_garage(self):
        self.assertEqual(self.changes('--preset', BARE), [{'speaker'}, {'distance_m'}, {'rt60_s'}, {'noise'}])

    def test_no_horn_instead_of_a_horn(self):
        self.assertNotIn({'speaker'}, self.changes('--preset', SHOP))
        self.assertNotIn({'speaker'}, self.changes('--q', 12))

    def test_horn_replaces_a_stated_q(self):
        self.assertIn({'speaker'}, self.changes('--q', 4))

    def test_horn_changes_the_direct_sound_but_not_the_sti(self):
        plan = self.plan('--preset', BARE, code=1)
        horn, report = plan['what_if'][0], plan['advisor_report']
        self.assertEqual(horn['sti'], report['sti'])
        self.assertGreater(horn['drr_db'], report['drr_db'])

    def test_stated_level_at_the_listener_is_not_moved(self):
        self.assertEqual(self.changes('--preset', BARE, '--speech-spl', 60), [{'speaker'}, {'rt60_s'}, {'noise'}])

    def test_stated_snr_is_not_moved_either(self):
        self.assertEqual(self.changes('--preset', BARE, '--snr', 10), [{'speaker'}, {'rt60_s'}])

    def test_nothing_to_compare(self):
        code, out, _ = call('--speaker', 'horn_pa', '--distance', 0.1)
        self.assertEqual(code, 0)
        self.assertNotIn('What if', out)


class OutputTests(Base):
    def test_json_keys(self):
        plan = self.plan()
        self.assertEqual(set(plan), KEYS)
        self.assertEqual((plan['schema_version'], plan['kind'], plan['applied']), (1, 'workshop_pa_plan', False))
        self.assertFalse(plan['advisor_report']['live_sound_changed'])

    def test_json_refuses_nan(self):
        with mock.patch.object(planner.advisor, 'audit_speech_clarity',
                               return_value={**direct(), 'sti': float('nan')}):
            with self.assertRaises(ValueError):
                call('--json')

    def test_json_agrees_with_the_text(self):
        for arguments in (*(('--preset', preset) for preset in EXPECTED), ('--snr', -5), ('--volume', 50)):
            with self.subTest(arguments):
                code, out, _ = call(*arguments)
                plan = self.plan(*arguments, code=code)
                report = plan['advisor_report']
                self.assertEqual(out.splitlines()[-1], f"Result: {plan['status']}")
                for text in (*(check['message'] for check in report['checks']), *report['recommendations'],
                             *report['eq']['filters'], *plan['notes'], *(item['change'] for item in plan['what_if']),
                             plan['description'], report['safety_note']):
                    self.assertIn(text, out)

    def test_text_has_the_figures(self):
        out = call('--preset', BARE)[1]
        for text in ('294 m^3, RT60 3.5 s', 'bookshelf_wide, Q 2, 10 m', 'hvac_fan, 48 dBA', '0.289, bad', '18.3 %',
                     '0.74 m', '-22.6 dB', '55.0 dBA, SNR +7.0 dB', '77.7 dBA (direct + reverberant)',
                     '63.0 dBA at the listener, 83.0 dBA at 1 m',
                     '[FAIL] intelligibility', 'speech_mud_cut: Peaking 250 Hz, Q 1, -4 dB'):
            self.assertIn(text, out)

    def test_text_says_that_the_values_are_examples(self):
        for arguments in ((), ('--rt60', 0.5)):
            self.assertIn('replace them with your own', call(*arguments)[1])

    def test_stated_values_have_no_preset_name(self):
        out = call('--q', 4, '--ambient', 41)[1]
        self.assertIn('stated, Q 4,', out)
        self.assertIn('stated, 41 dBA', out)

    def test_notes_state_the_limits(self):
        for preset, (_, code) in EXPECTED.items():
            notes = ' '.join(self.plan('--preset', preset, code=code)['notes'])
            for text in ('no certified IEC 60268-16', 'diffuse', 'on the axis', 'ducking', 'direct sound only',
                         'alarm or evacuation'):
                self.assertIn(text, notes)

    def test_direct_sound_note_only_for_a_level_at_1_m(self):
        for option in ('--speech-spl', '--snr'):
            self.assertNotIn(planner.DIRECT_ONLY_NOTE, self.plan(option, 50)['notes'])

    def test_same_output_every_time(self):
        self.assertEqual(call('--preset', SHOP, '--json'), call('--preset', SHOP, '--json'))

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for option in (*(option for option, _ in planner.NUMBERS.values()), '--preset', '--list-presets', '--json',
                       '--speaker', '--noise', '--mode', '--harsh-highs', *EXPECTED):
            self.assertIn(option, out)
        self.assertIn('Exit status', out)


class BoundaryTests(Base):
    """The limits of the advisor are inclusive."""

    # A room of 200 m in each direction would be too large, so the sides are tested with small other sides.
    SIDES = {'length_m': ('--width', 2, '--height', 2), 'width_m': ('--length', 2, '--height', 2),
             'height_m': ('--length', 2, '--width', 2)}

    def test_smallest_and_largest_value(self):
        for name, (option, _) in planner.NUMBERS.items():
            for value in advisor.LIMITS[name][:2]:
                with self.subTest(f'{option} {value}'):
                    report = self.judged(option, value, *self.SIDES.get(name, ()))
                    if name in report['inputs']:
                        self.assertEqual(report['inputs'][name], value)

    def test_just_outside(self):
        for name, (option, _) in planner.NUMBERS.items():
            low, high, _ = advisor.LIMITS[name]
            for value in (low - 0.001, high + 0.001):
                with self.subTest(f'{option} {value}'):
                    self.refused(f'{option}={value!r}', *self.SIDES.get(name, ()), says=f'{option}: must be a finite')

    def test_room_of_sides_too_large(self):
        self.refused('--length', 200, '--width', 200, '--height', 200,
                     says='--length, --width and --height: the volume')

    def test_room_of_sides_too_small(self):
        self.refused('--length', 0.5, '--width', 0.5, '--height', 0.5,
                     says='--length, --width and --height: the volume')

    def test_extremes_together(self):
        self.judged('--volume', 1, '--rt60', 20, '--q', 0.1, '--distance', 200, '--ambient', 140,
                    '--speech-level-1m', 0)
        self.judged('--volume', 100000, '--rt60', 0.05, '--q', 100, '--distance', 0.1, '--ambient', 0,
                    '--speech-level-1m', 140)

    @staticmethod
    def playback(report):
        return next(check['status'] for check in report['checks'] if check['name'] == 'playback_level')

    def test_a_target_of_85_dba_is_not_too_loud(self):
        def level(ambient):
            return self.playback(self.judged('--ambient', ambient, '--target-snr', 15, '--speech-spl', 80))
        self.assertEqual((level(70), level(70.1)), ('pass', 'warn'))

    def test_speech_warns_from_85_and_fails_from_95_dba(self):
        for speech, status in ((84.9, 'pass'), (85, 'warn'), (94.9, 'warn'), (95, 'fail')):
            with self.subTest(speech):
                plan = self.plan('--speech-spl', speech, code=1 if status == 'fail' else 0)
                self.assertEqual((self.playback(plan['advisor_report']), plan['status']), (status, status.upper()))


class InvalidTests(Base):
    NUMBERS = tuple(option for option, _ in planner.NUMBERS.values())

    def each(self, names, *values):
        for name in names:
            for value in values:
                with self.subTest(f'{name}={value}'):
                    self.refused(f'{name}={value}', says=name)

    def test_nan(self):
        self.each(self.NUMBERS, 'nan', 'NaN')

    def test_infinity(self):
        self.each(self.NUMBERS, 'inf', '-inf', '1e999')

    def test_infinity_as_a_separate_argument(self):
        self.refused('--rt60', '-inf', says='--rt60')

    def test_text(self):
        self.each(self.NUMBERS, 'abc', '', '1_0', '1,5')

    def test_negative(self):
        self.each([name for name in self.NUMBERS if name != '--snr'], '-1')

    def test_zero(self):
        self.each(('--volume', '--length', '--width', '--height', '--rt60', '--q', '--distance'), '0')

    def test_volume_with_a_side(self):
        for side in ('--length', '--width', '--height'):
            with self.subTest(side):
                self.refused('--volume', 60, side, 4, says=f'--volume: cannot be given together with {side}')

    def test_speaker_with_q(self):
        self.refused('--speaker', 'horn_pa', '--q', 12, says='--q: cannot be given together with --speaker')

    def test_noise_with_ambient(self):
        self.refused('--noise', 'shop_vac', '--ambient', 78, says='--ambient: cannot be given together with --noise')

    def test_two_kinds_of_speech_level(self):
        options = ('--speech-level-1m', '--speech-spl', '--snr')
        for first, second in ((0, 1), (0, 2), (1, 2)):
            with self.subTest(first=first, second=second):
                self.refused(options[first], 50, options[second], 50, says='cannot be given together with')

    def test_conflict_with_json_is_still_one_line(self):
        self.refused('--speaker', 'horn_pa', '--q', 12, '--json', says='--q')

    def test_unknown_preset(self):
        self.refused('--preset', 'nope', says='--preset')

    def test_unknown_choice(self):
        self.each(('--speaker', '--noise', '--mode'), 'megaphone', '')

    def test_unknown_option(self):
        self.refused('--duck-db', 12, says='--duck-db')

    def test_abbreviated_option(self):
        self.refused('--dist', 2, says='--dist')

    def test_line_break_in_a_value(self):
        self.refused('--preset', 'a\nb', says='--preset')
        self.refused('--surprise\nerror: two', says='--surprise')

    def test_missing_value(self):
        self.refused('--rt60', says='--rt60')

    def test_stray_argument(self):
        self.refused('podcast', says='podcast')


class CommandLineTests(Base):
    def test_every_preset_from_the_repository(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                done = cli('--preset', preset)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertTrue(done.stdout.endswith(f'Result: {status}\n'))

    def test_another_directory_and_nothing_written_there(self):
        with tempfile.TemporaryDirectory() as folder:
            done = cli('--preset', BARE, '--json', cwd=folder)
            self.assertEqual((done.returncode, done.stderr), (1, ''))
            self.assertEqual(strict(done.stdout), self.plan('--preset', BARE, code=1))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_invalid_value(self):
        done = cli('--rt60', 'nan')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_no_files_and_no_bytecode_in_the_repository(self):
        def files():
            return {(path, path.stat().st_mtime_ns) for folder in (HERE, ROOT / 'garage_audio')
                    for path in folder.rglob('*') if path.is_file()}
        before = files()
        self.assertEqual(cli('--json').returncode, 0)
        self.assertEqual(files(), before)

    def test_no_file_is_opened_and_no_process_or_connection_started(self):
        refuse = AssertionError('not read-only')
        with (mock.patch('builtins.open', side_effect=refuse), mock.patch('os.open', side_effect=refuse),
              mock.patch('socket.socket', side_effect=refuse), mock.patch('subprocess.Popen', side_effect=refuse)):
            self.assertEqual(call('--preset', SHOP, '--json')[0], 0)

    def test_standard_library_only(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})


if __name__ == '__main__':
    unittest.main()
