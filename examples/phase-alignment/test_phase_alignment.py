"""Tests of verify_phase_alignment.py. No network, no audio, standard library only.

Run from the root of the repository:
    python3 -B -m unittest discover -s examples/phase-alignment -p 'test_*.py'
"""
import argparse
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
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'verify_phase_alignment.py'

sys.dont_write_bytecode = True      # before the script is loaded
module_spec = importlib.util.spec_from_file_location('verify_phase_alignment', SCRIPT)
verifier = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(verifier)    # also puts the root of the repository on sys.path

from garage_audio import crossover_advisor  # noqa: E402
from garage_audio import phase_advisor as advisor  # noqa: E402

ALIGNED, BIAMP_OK, NEAR, MIXED, STEEP, BOUNCE, INVERTED, LATE, LR2_SUB, BIAMP_BAD = (
    'aligned-lr4-80', 'biamp-lr2-tweeter-inverted', 'near-sub-late-mains', 'mixed-slope-lr4-bw2',
    'steep-ported-cascade', 'wall-bounce-null', 'inverted-sub-null', 'late-corner-sub', 'lr2-sub-not-inverted',
    'biamp-lr2-tweeter-normal')
EXPECTED = {ALIGNED: 'PASS', BIAMP_OK: 'PASS', NEAR: 'WARN', MIXED: 'WARN', STEEP: 'WARN', BOUNCE: 'WARN',
            INVERTED: 'FAIL', LATE: 'FAIL', LR2_SUB: 'FAIL', BIAMP_BAD: 'FAIL'}
KEYS = {'schema_version', 'tool', 'applied', 'live_sound_changed', 'preset', 'about', 'status', 'exit_code',
        'part_statuses', 'status_mapping', 'overrides', 'derived', 'payloads', 'reports', 'audits', 'notes'}
FUNCTIONS = {'summation': advisor.evaluate_polarity_and_summation, 'group_delay': advisor.analyze_group_delay}
MEASURED = verifier.PRESETS[BOUNCE]['group_delay']['measured']
LR4_HIGHPASS = {'type': 'highpass', 'topology': 'LR4', 'freq_hz': 80}


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = verifier.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=ROOT):
    """The script in a process of its own."""
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


def exit_code(status):
    return 1 if status == 'FAIL' else 0


class Case(unittest.TestCase):
    def result(self, *arguments, preset=ALIGNED, status=None):
        """The JSON result. Its exit status, audits and round trip through the advisor are always checked."""
        code, out, err = call('--preset', preset, '--json', *arguments)
        self.assertEqual(err, '')
        result = json.loads(out, parse_constant=no_constants)
        self.assertEqual((code, result['exit_code']), (exit_code(result['status']),) * 2)
        for part, payload in result['payloads'].items():
            self.assertEqual(result['reports'][part], FUNCTIONS[part](payload))
            self.assertTrue(result['audits'][part]['ok'])
        if status is not None:
            self.assertEqual(result['status'], status)
        return result

    def summation(self, *arguments, preset=ALIGNED, status=None):
        return self.result(*arguments, preset=preset, status=status)['reports']['summation']

    def delay(self, *arguments, preset=ALIGNED, status=None):
        return self.result(*arguments, preset=preset, status=status)['reports']['group_delay']

    def refused(self, *arguments, says=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(says, err)
        self.assertNotIn('Traceback', err)


class PresetTests(Case):
    def preset(self, name):
        code, out, err = call('--preset', name)
        self.assertEqual((code, err), (exit_code(EXPECTED[name]), ''))
        self.assertIn(f'\nStatus: {EXPECTED[name]}\n', out)
        self.assertTrue(out.endswith(f'\nResult: {EXPECTED[name]}\n'))
        return self.result(preset=name, status=EXPECTED[name])['reports']

    def test_aligned_lr4(self):
        reports = self.preset(ALIGNED)
        self.assertEqual((reports['summation']['verdict'], reports['summation']['sum_at_crossover_db']),
                         ('aligned', 0))
        self.assertFalse(reports['summation']['recommended']['change_needed'])
        self.assertEqual(reports['group_delay']['verdict'], 'below_threshold')

    def test_biamp_with_the_tweeter_inverted(self):
        report = self.preset(BIAMP_OK)['summation']
        self.assertEqual((report['verdict'], report['polarity_inversion_present']), ('aligned', True))

    def test_near_sub_with_late_mains(self):
        best = self.preset(NEAR)['summation']['recommended']
        self.assertEqual((best['delay_channel'], best['delay_adjust_ms']), ('a', 2.9))

    def test_mixed_slopes(self):
        report = self.preset(MIXED)['summation']
        self.assertEqual((report['verdict'], report['phase_difference_deg']), ('partial_loss', -90))

    def test_steep_ported_cascade(self):
        report = self.preset(STEEP)['group_delay']
        self.assertEqual(report['verdict'], 'bass_overhang')
        self.assertGreater(report['group_delay']['worst']['threshold_ratio'], 1)

    def test_wall_bounce_null(self):
        report = self.preset(BOUNCE)['group_delay']
        self.assertEqual(report['verdict'], 'not_evaluated')
        self.assertEqual([dip['classification'] for dip in report['measured_dips']], ['non_minimum_phase'])

    def test_inverted_sub_null(self):
        report = self.preset(INVERTED)['summation']
        self.assertEqual((report['verdict'], report['null_depth_db']), ('cancellation', 120))
        self.assertEqual((report['phase_difference_deg'], report['recommended']['flip_channel']), (180, 'a'))

    def test_late_corner_sub(self):
        report = self.preset(LATE)['summation']
        self.assertEqual((report['verdict'], report['recommended']['delay_channel']), ('cancellation', 'b'))
        self.assertAlmostEqual(report['recommended']['delay_adjust_ms'], 2.5 / 343 * 1000, delta=0.05)

    def test_lr2_sub_without_inversion(self):
        self.assertEqual(self.preset(LR2_SUB)['summation']['recommended']['flip_channel'], 'b')

    def test_biamp_with_the_tweeter_normal(self):
        best = self.preset(BIAMP_BAD)['summation']['recommended']
        self.assertEqual((best['flip_channel'], best['polarity_b'], best['sum_at_crossover_db']), ('b', 'inverted', 0))

    def test_the_tests_know_every_preset(self):
        self.assertEqual({name: preset['expected'] for name, preset in verifier.PRESETS.items()}, EXPECTED)

    def test_every_status_and_part_has_a_preset(self):
        self.assertEqual(set(EXPECTED.values()), set(verifier.STATUSES))
        self.assertEqual({part for preset in verifier.PRESETS.values() for part in preset} - {'about', 'expected'},
                         set(verifier.PARTS))

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', ALIGNED))

    def test_every_preset_as_a_process(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                done = run('--preset', name)
                self.assertEqual((done.returncode, done.stderr), (exit_code(status), ''))
                self.assertTrue(done.stdout.endswith(f'Result: {status}\n'))

    def test_process_and_main_print_the_same(self):
        self.assertEqual(run('--preset', LATE, '--json').stdout, call('--preset', LATE, '--json')[1])

    def test_no_recommended_delay_is_negative_and_no_gain_a_boost(self):
        for name in EXPECTED:
            report = self.result(preset=name)['reports'].get('summation')
            if report:
                with self.subTest(name):
                    self.assertGreaterEqual(report['recommended']['delay_adjust_ms'], 0)
                    self.assertLessEqual(report['recommended']['max_eq_gain_db'], 0)

    def test_every_recommendation_removes_the_loss(self):
        for name in EXPECTED:
            report = self.result(preset=name)['reports'].get('summation')
            if report:
                with self.subTest(name):
                    self.assertLessEqual(report['recommended']['null_depth_db'], advisor.ALIGNED_DB)

    def test_following_a_recommendation_passes(self):
        for name, options in ((INVERTED, ('--polarity-a', 'normal')), (LR2_SUB, ('--polarity-b', 'inverted')),
                              (BIAMP_BAD, ('--polarity-b', 'inverted'))):
            with self.subTest(name):
                self.result(*options, preset=name, status='PASS')


class AllTests(Case):
    def test_text(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        self.assertTrue(out.endswith('Worst result: FAIL\n'))
        for name, status in EXPECTED.items():
            self.assertIn(f'  {status:<6}{name} (expected {status})\n', out)

    def test_json(self):
        code, out, err = call('--all', '--json')
        everything = json.loads(out, parse_constant=no_constants)
        self.assertEqual((code, err, everything['status'], everything['exit_code']), (1, '', 'FAIL', 1))
        self.assertEqual({item['preset']: item['status'] for item in everything['summary']}, EXPECTED)
        self.assertEqual({item['preset']: item['expected_status'] for item in everything['summary']}, EXPECTED)
        self.assertIs(everything['applied'], False)
        self.assertIs(everything['live_sound_changed'], False)

    def test_json_has_the_single_results(self):
        for result in json.loads(call('--all', '--json')[1])['results']:
            with self.subTest(result['preset']):
                self.assertEqual(result, self.result(preset=result['preset']))

    def test_process(self):
        self.assertEqual(run('--all').returncode, 1)

    def test_exits_with_0_without_a_fail(self):
        kept = {name: preset for name, preset in verifier.PRESETS.items() if preset['expected'] != 'FAIL'}
        with mock.patch.object(verifier, 'PRESETS', kept):
            self.assertEqual(call('--all')[0], 0)

    def test_not_with_a_preset(self):
        self.refused('--all', '--preset', ALIGNED, says='not allowed with')

    def test_not_with_a_value(self):
        self.refused('--all', '--delay-ms', 1, says='--delay-ms: does not apply to --all')


class ListTests(Case):
    def test_text(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual({line.split()[0]: line.split()[1] for line in out.splitlines()}, EXPECTED)
        self.assertEqual(out.count('(default)'), 1)

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        self.assertEqual((code, err), (0, ''))
        listed = json.loads(out, parse_constant=no_constants)
        self.assertEqual((listed['schema_version'], listed['tool']), (1, 'verify_phase_alignment'))
        self.assertEqual({item['preset']: item['expected_status'] for item in listed['presets']}, EXPECTED)
        self.assertEqual([item['preset'] for item in listed['presets'] if item['default']], [ALIGNED])

    def test_json_payloads_are_accepted_by_the_advisor(self):
        for item in json.loads(call('--list-presets', '--json')[1])['presets']:
            for part, payload in item['payloads'].items():
                with self.subTest(item['preset'], part=part):
                    self.assertTrue(FUNCTIONS[part](payload)['ok'])

    def test_format_json(self):
        self.assertEqual(call('--list-presets', '--format', 'json'), call('--list-presets', '--json'))

    def test_process(self):
        self.assertEqual(run('--list-presets').returncode, 0)

    def test_not_with_a_preset(self):
        self.refused('--list-presets', '--preset', ALIGNED, says='not allowed with')

    def test_not_with_all(self):
        self.refused('--list-presets', '--all', says='not allowed with')

    def test_not_with_a_value(self):
        self.refused('--list-presets', '--points', 20, says='does not apply to --list-presets')


class SummationTests(Case):
    def test_pair_stereo(self):
        report = self.summation('--pair', 'stereo', '--crossover-topology', 'none', '--crossover-hz', 'none')
        self.assertEqual((report['inputs']['pair'], report['reference_hz']), ('stereo', 1000))
        self.assertEqual(report['sum_at_crossover_db'], 6.0206)

    def test_pair_biamp(self):
        self.assertEqual(self.summation('--pair', 'biamp', '--crossover-hz', 2000)['channels'],
                         {'a': 'woofer', 'b': 'tweeter'})

    def test_pair_adds_a_summation(self):
        result = self.result('--pair', 'sub_main', '--crossover-topology', 'LR4', '--crossover-hz', 80,
                             '--polarity-b', 'inverted', preset=STEEP, status='FAIL')
        self.assertEqual(result['part_statuses'], {'summation': 'FAIL', 'group_delay': 'WARN'})

    def test_topologies(self):
        for topology, status in (('LR4', 'PASS'), ('BW4', 'PASS'), ('LR2', 'FAIL'), ('BW2', 'FAIL'),
                                 ('none', 'PASS')):
            with self.subTest(topology):
                report = self.summation('--crossover-topology', topology, status=status)
                self.assertEqual(report['inputs']['crossover_topology'], topology)

    def test_second_order_topologies_need_one_inversion(self):
        for topology in ('LR2', 'BW2'):
            for option in ('--polarity-a', '--polarity-b'):
                with self.subTest(topology, option=option):
                    self.summation('--crossover-topology', topology, option, 'inverted', status='PASS')

    def test_crossover_frequency(self):
        self.assertEqual(self.summation('--crossover-hz', 100)['reference_hz'], 100)

    def test_crossover_limits(self):
        for value in (20, 20000):
            with self.subTest(value):
                self.assertEqual(self.summation('--crossover-hz', value, status='PASS')['reference_hz'], value)

    def test_crossover_beyond_the_limits(self):
        for value in (19.99, 20000.1, 0, -80):
            with self.subTest(value):
                self.refused('--crossover-hz', value, says='--crossover-hz must be from 20 to 20000')

    def test_a_crossover_needs_a_frequency(self):
        self.refused('--crossover-hz', 'none', says='--crossover-hz is needed with a crossover')

    def test_delay(self):
        report = self.summation('--delay-ms', 5, status='FAIL')
        self.assertEqual((report['phase_difference_deg'], report['recommended']['delay_adjust_ms']), (-144, 5))

    def test_a_small_delay_still_passes(self):
        self.summation('--delay-ms', 0.5, status='PASS')

    def test_delay_replaces_the_preset(self):
        self.summation('--delay-ms', 0, preset=NEAR, status='PASS')

    def test_delay_limits(self):
        for value in (0, 200):
            with self.subTest(value):
                self.assertEqual(self.summation('--delay-ms', value)['inputs']['delay_ms'], value)

    def test_delay_above_the_limit(self):
        self.refused('--delay-ms', 200.01, says='--delay-ms must be from 0 to 200')

    def test_negative_delay(self):
        for value in (-1, -0.001, -200):
            with self.subTest(value):
                self.refused('--delay-ms', value, says='--delay-ms must be from 0 to 200')

    def test_negative_delay_as_a_process(self):
        for arguments in (('--delay-ms', '-1'), ('--delay-ms=-1', '--json')):
            with self.subTest(arguments):
                done = run(*arguments)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_minus_zero_delay_is_zero(self):
        self.assertNotIn('-0', json.dumps(self.summation('--delay-ms=-0.0')['inputs']['delay_ms']))

    def test_polarity_a(self):
        report = self.summation('--polarity-a', 'inverted', status='FAIL')
        self.assertTrue(report['polarity_inversion_present'])

    def test_polarity_b(self):
        self.assertEqual(self.summation('--polarity-b', 'inverted', status='FAIL')['recommended']['flip_channel'], 'b')

    def test_both_polarities_inverted_are_aligned(self):
        report = self.summation('--polarity-a', 'inverted', '--polarity-b', 'inverted', status='PASS')
        self.assertFalse(report['polarity_inversion_present'])

    def test_levels(self):
        for option, field in (('--level-a-db', 'level_a_db'), ('--level-b-db', 'level_b_db')):
            with self.subTest(option):
                report = self.summation(option, -6)
                self.assertEqual(report['inputs'][field], -6)
                self.assertLess(report['sum_at_crossover_db'], 0)

    def test_level_limits(self):
        for option in ('--level-a-db', '--level-b-db'):
            for value in (0, -60):
                with self.subTest(option, value=value):
                    self.summation(option, value, status='PASS')

    def test_levels_beyond_the_limits(self):
        for option in ('--level-a-db', '--level-b-db'):
            for value in (0.1, 6, -60.1):
                with self.subTest(option, value=value):
                    self.refused(option, value, says=f'{option} must be from -60 to 0')


class BiampTests(Case):
    def test_tweeter_highpass(self):
        report = self.summation('--tweeter-hpf-hz', 2500, preset=BIAMP_OK)
        self.assertEqual(report['inputs']['tweeter_hpf_hz'], 2500)

    def test_tweeter_highpass_floor(self):
        self.summation('--tweeter-hpf-hz', 800, preset=BIAMP_OK)

    def test_tweeter_highpass_below_the_floor(self):
        for value in (799.99, 500, 0, -1):
            with self.subTest(value):
                self.refused('--preset', BIAMP_OK, '--tweeter-hpf-hz', value,
                             says='--tweeter-hpf-hz must be from 800 to 20000')

    def test_crossover_at_the_floor(self):
        self.summation('--crossover-hz', 800, preset=BIAMP_OK, status='PASS')

    def test_crossover_below_the_floor(self):
        self.refused('--preset', BIAMP_OK, '--crossover-hz', 799, says='at least 800 Hz')

    def test_crossover_below_the_floor_as_a_process(self):
        done = run('--preset', BIAMP_BAD, '--crossover-hz', 500)
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))

    def test_a_sub_crossover_is_no_biamp_crossover(self):
        self.refused('--pair', 'biamp', says='at least 800 Hz')

    def test_tweeter_highpass_only_for_biamp(self):
        self.refused('--tweeter-hpf-hz', 2000, says='--tweeter-hpf-hz is only for the biamp pair')

    def test_tweeter_highpass_none(self):
        self.assertEqual(self.summation('--tweeter-hpf-hz', 'none', preset=BIAMP_OK),
                         self.summation(preset=BIAMP_OK))

    def test_no_highpass_at_all_is_a_failed_audit(self):
        code, out, err = call('--preset', BIAMP_OK, '--crossover-topology', 'none', '--polarity-b', 'normal', '--json')
        result = json.loads(out)
        self.assertEqual((code, err, result['reports']['summation']['verdict']), (1, '', 'aligned'))
        self.assertFalse(result['audits']['summation']['ok'])
        self.assertIn('Audit: FAILED', call('--preset', BIAMP_OK, '--crossover-topology', 'none')[1])


class MeasuredPhaseTests(Case):
    def test_compact(self):
        report = self.summation('--measured-phase-difference', '60:10,80:-20')
        self.assertEqual(report['inputs']['measured_phase_difference'],
                         [{'freq_hz': 60, 'phase_deg': 10}, {'freq_hz': 80, 'phase_deg': -20}])
        self.assertEqual(report['phase_difference_deg'], -20)

    def test_json_and_compact_are_the_same(self):
        text = '[{"freq_hz": 60, "phase_deg": 10}, {"freq_hz": 80, "phase_deg": -20}]'
        self.assertEqual(self.summation('--measured-phase-difference', text),
                         self.summation('--measured-phase-difference', ' 60 : 10 , 80 : -20 '))

    def test_statuses(self):
        for phase, status in ((0, 'PASS'), (50, 'PASS'), (90, 'WARN'), (-90, 'WARN'), (150, 'FAIL'), (180, 'FAIL')):
            with self.subTest(phase):
                self.summation('--measured-phase-difference', f'80:{phase}', status=status)

    def test_replaces_the_measurement_of_the_preset(self):
        self.summation('--measured-phase-difference', '80:0', preset=LATE, status='PASS')

    def test_none_leaves_the_model(self):
        self.assertEqual(self.summation('--measured-phase-difference', 'none', preset=LATE),
                         self.summation(preset=ALIGNED))

    def test_a_stale_measurement_is_refused(self):
        for option, value in (('--delay-ms', 3), ('--polarity-a', 'inverted'), ('--polarity-b', 'inverted'),
                              ('--crossover-hz', 90), ('--crossover-topology', 'LR2'), ('--pair', 'stereo')):
            with self.subTest(option):
                self.refused('--preset', LATE, option, value, says=f'{option}: the measured phase of the preset')

    def test_a_new_measurement_allows_the_change(self):
        self.summation('--delay-ms', 3, '--measured-phase-difference', '80:0', preset=LATE, status='PASS')
        self.summation('--delay-ms', 3, '--measured-phase-difference', 'none', preset=LATE, status='WARN')

    def test_a_level_keeps_the_measurement(self):
        self.assertEqual(self.summation('--level-a-db', -3, preset=LATE)['phase_difference_deg'], -150)

    def test_invalid(self):
        for text in ('', '60', '60:', ':10', '60:x', '60:10,', '60:nan', '60:10;80:5', '[', '{}', '[1]', '[]',
                     '[{"freq_hz": 60}]', '[{"freq_hz": 60, "phase": 1}]', '80:1,60:2', '60:1,60:2', '0:5',
                     '[{"freq_hz": NaN, "phase_deg": 1}]', '[{"freq_hz": 60, "freq_hz": 70, "phase_deg": 1}]'):
            with self.subTest(text):
                self.refused('--measured-phase-difference', text, says='--measured-phase-difference')

    def test_note(self):
        self.assertIn(verifier.MEASURED_NOTE, self.result(preset=LATE)['notes'])
        self.assertNotIn(verifier.MEASURED_NOTE, self.result()['notes'])

    def test_mixed_slope_note_belongs_to_its_measurement(self):
        self.assertIn(verifier.MIXED_NOTE, self.result(preset=MIXED)['notes'])
        self.assertNotIn(verifier.MIXED_NOTE,
                         self.result('--measured-phase-difference', '80:0', preset=MIXED)['notes'])


class DistanceTests(Case):
    def test_the_delay_comes_from_the_crossover_advisor(self):
        result = self.result('--sub-distance-m', 2, '--main-distance-m', 3)
        derived = result['derived']
        truth = crossover_advisor.advise_subwoofer_alignment(3, 2, 80,
                                                             speed_of_sound_mps=derived['speed_of_sound_mps'])
        self.assertEqual(derived['delay_ms'], truth['delay_ms'])
        self.assertEqual(result['payloads']['summation']['delay_ms'], truth['delay_ms'])
        self.assertAlmostEqual(derived['delay_ms'], 1000 / 343.2, places=2)

    def test_the_verdict_is_that_of_the_same_delay(self):
        result = self.result('--sub-distance-m', 2, '--main-distance-m', 3, status='WARN')
        self.assertEqual(result['reports']['summation'],
                         self.summation('--delay-ms', result['derived']['delay_ms']))

    def test_equal_distances(self):
        self.assertEqual(self.result('--sub-distance-m', 2, '--main-distance-m', 2,
                                     status='PASS')['derived']['delay_ms'], 0)

    def test_cold_air_is_slower(self):
        distances = ('--sub-distance-m', 2, '--main-distance-m', 3)
        self.assertGreater(self.result(*distances, '--temperature-c', -10)['derived']['delay_ms'],
                           self.result(*distances)['derived']['delay_ms'])

    def test_temperature_limits(self):
        distances = ('--sub-distance-m', 2, '--main-distance-m', 3)
        for value in (-40, 60):
            with self.subTest(value):
                self.assertEqual(self.result(*distances, '--temperature-c', value)['derived']['temperature_c'], value)
        for value in (-40.1, 60.1, -300):
            with self.subTest(value):
                self.refused(*distances, '--temperature-c', value, says='--temperature-c must be from -40 to 60')

    def test_a_farther_sub_is_refused(self):
        self.refused('--sub-distance-m', 4.5, '--main-distance-m', 2, says='--delay-ms cannot be negative')

    def test_both_distances_are_needed(self):
        self.refused('--sub-distance-m', 2, says='needs --main-distance-m too')
        self.refused('--main-distance-m', 2, says='needs --sub-distance-m too')
        self.refused('--temperature-c', 2, says='needs --sub-distance-m too')

    def test_not_with_a_delay(self):
        self.refused('--sub-distance-m', 2, '--main-distance-m', 3, '--delay-ms', 1,
                     says='not allowed with --delay-ms')

    def test_only_for_sub_and_main(self):
        self.refused('--preset', BIAMP_OK, '--sub-distance-m', 2, '--main-distance-m', 3, says='only for the pair')

    def test_not_without_a_summation(self):
        self.refused('--preset', STEEP, '--sub-distance-m', 2, '--main-distance-m', 3, says='has no summation part')

    def test_not_with_a_stale_measurement(self):
        self.refused('--preset', LATE, '--sub-distance-m', 2, '--main-distance-m', 3, says='the measured phase')

    def test_invalid_distances(self):
        for sub, main in ((0, 2), (-1, 2), (2, 101), ('nan', 2)):
            with self.subTest(sub=sub, main=main):
                self.refused('--sub-distance-m', sub, '--main-distance-m', main, says='-distance-m')

    def test_a_distance_that_gives_too_much_delay(self):
        self.refused('--sub-distance-m', 1, '--main-distance-m', 100, says='--delay-ms must be from 0 to 200')

    def test_text_names_the_derived_input(self):
        self.assertIn('Derived input: delay_ms', call('--sub-distance-m', 2, '--main-distance-m', 3)[1])

    def test_nothing_is_derived_without_distances(self):
        self.assertIsNone(self.result()['derived'])


class GroupDelayTests(Case):
    def test_sections(self):
        report = self.delay('--sections', json.dumps([LR4_HIGHPASS]), status='PASS')
        self.assertEqual(report['inputs']['sections'], [LR4_HIGHPASS])

    def test_every_section_type(self):
        for section in (LR4_HIGHPASS, {'type': 'lowpass', 'topology': 'BW2', 'freq_hz': 80},
                        {'type': 'sealed', 'fc_hz': 45, 'qtc': 0.7}, {'type': 'ported', 'fb_hz': 30},
                        {'type': 'ported', 'fb_hz': 30, 'ql': 7}, {'type': 'allpass', 'order': 1, 'freq_hz': 100},
                        {'type': 'allpass', 'order': 2, 'freq_hz': 100, 'q': 0.7}):
            with self.subTest(section):
                self.assertIsNotNone(self.delay('--sections', json.dumps([section]))['group_delay'])

    def test_sections_add_a_group_delay_part(self):
        result = self.result('--sections', json.dumps([LR4_HIGHPASS]), preset=NEAR)
        self.assertEqual(set(result['reports']), {'summation', 'group_delay'})

    def test_transient_smear_warns(self):
        section = {'type': 'allpass', 'order': 2, 'freq_hz': 1000, 'q': 10}
        self.assertEqual(self.delay('--sections', json.dumps([section]), status='WARN')['verdict'], 'transient_smear')

    def test_a_gentler_cascade_passes(self):
        self.delay('--sections', '[{"type": "sealed", "fc_hz": 40, "qtc": 0.7}]', preset=STEEP, status='PASS')

    def test_too_many_sections(self):
        self.delay('--sections', json.dumps([LR4_HIGHPASS] * 32))
        self.refused('--sections', json.dumps([LR4_HIGHPASS] * 33), says='--sections must have 0 to 32 entries')

    def test_invalid_sections(self):
        for text in ('', 'x', '{}', '[1]', '[]', '[{}]', '[{"type": "ported"}]', '[{"type": "horn"}]',
                     '[{"type": "ported", "fb_hz": true}]', '[{"type": "ported", "fb_hz": 1e999}]',
                     '[{"type": "ported", "fb_hz": Infinity}]', '[{"type": "ported", "fb_hz": 30, "gain": 6}]',
                     '[{"type": "ported", "fb_hz": 30, "fb_hz": 40}]', '[' * 100000, '"text"', 'null'):
            with self.subTest(text[:60]):
                self.refused('--sections', text, says='--sections')

    def test_sections_none(self):
        self.refused('--sections', 'none', says='--sections or measured is needed')
        self.assertEqual(self.delay('--sections', 'none', '--measured', json.dumps(MEASURED),
                                    status='WARN')['verdict'], 'not_evaluated')

    def test_frequency_range(self):
        inputs = self.delay('--freq-min-hz', 30, '--freq-max-hz', 300)['inputs']
        self.assertEqual((inputs['freq_min_hz'], inputs['freq_max_hz']), (30, 300))

    def test_frequency_limits(self):
        self.delay('--freq-min-hz', 1, '--freq-max-hz', 100000)
        self.refused('--freq-min-hz', 0.9, says='--freq-min-hz must be from 1 to 100000')
        self.refused('--freq-max-hz', 100001, says='--freq-max-hz must be from 1 to 100000')

    def test_frequency_order(self):
        for low, high in ((300, 30), (30, 30)):
            with self.subTest(low):
                self.refused('--freq-min-hz', low, '--freq-max-hz', high, says='must be below --freq-max-hz')

    def test_points(self):
        for value in (8, 512):
            with self.subTest(value):
                self.assertEqual(self.delay('--points', value)['inputs']['points'], value)

    def test_invalid_points(self):
        for value in (7, 513, -1, 0, 20.5, 'x', '9' * 5000):
            with self.subTest(str(value)[:10]):
                self.refused('--points', value, says='--points')

    def test_measured_adds_a_group_delay_part(self):
        result = self.result('--measured', json.dumps(MEASURED), preset=NEAR, status='WARN')
        self.assertEqual(result['part_statuses'], {'summation': 'WARN', 'group_delay': 'WARN'})

    def test_a_cancellation_in_the_measurement_warns(self):
        self.result('--measured', json.dumps(MEASURED), status='WARN')

    def test_excess_phase(self):
        rows = [{'freq_hz': 50 + 10 * index, 'magnitude_db': -10 * (index == 6), 'excess_phase_deg': 0}
                for index in range(13)]
        self.assertEqual(len(self.delay('--measured', json.dumps(rows))['measured_dips']), 1)

    def test_a_flat_measurement_passes(self):
        rows = [{**row, 'magnitude_db': 0, 'phase_deg': 0} for row in MEASURED]
        self.assertEqual(self.delay('--measured', json.dumps(rows), preset=BOUNCE, status='PASS')['measured_dips'], [])

    def test_invalid_measured(self):
        for text in ('[]', '60:10', json.dumps(MEASURED[:7]), json.dumps(MEASURED[::-1]), json.dumps([1] * 8)):
            with self.subTest(text[:40]):
                self.refused('--measured', text, says='--measured')

    def test_measured_none(self):
        self.refused('--preset', BOUNCE, '--measured', 'none', says='is needed')

    def test_another_crossover_keeps_the_sections_and_says_so(self):
        result = self.result('--crossover-hz', 100)
        self.assertEqual(result['payloads']['group_delay'], verifier.PRESETS[ALIGNED]['group_delay'])
        self.assertIn(verifier.SECTIONS_NOTE, result['notes'])
        self.assertNotIn(verifier.SECTIONS_NOTE, self.result()['notes'])


class InvalidTests(Case):
    def test_not_finite(self):
        numbers = [option for options in verifier.OPTIONS.values() for option, (_, arguments, _) in options.items()
                   if arguments.get('metavar') == 'N'] + list(verifier.DISTANCE_OPTIONS)
        for option in numbers:
            for value in ('nan', 'inf', '1e999', 'x', ''):
                with self.subTest(option, value=value):
                    self.refused(option, value, says=option)

    def test_minus_infinity(self):
        self.refused('--delay-ms=-inf', says='finite')

    def test_invalid_choices(self):
        for option, value in (('--pair', 'quad'), ('--crossover-topology', 'LR8'), ('--polarity-a', 'flipped'),
                              ('--polarity-b', 'Normal'), ('--format', 'xml'), ('--preset', 'nope')):
            with self.subTest(option):
                self.refused(option, value, says='invalid choice')

    def test_missing_values(self):
        for option in (*verifier.FIELD_OF, *verifier.DISTANCE_OPTIONS, '--preset', '--format'):
            with self.subTest(option):
                self.refused(option, says='expected one argument')

    def test_unknown_option(self):
        self.refused('--boost', 6, says='unrecognized arguments')

    def test_no_abbreviations(self):
        self.refused('--delay', 1, says='unrecognized arguments')

    def test_a_line_break_stays_on_one_line(self):
        self.refused('--boost\nmore\r\n  text', says='--boost more text')

    def test_options_for_a_missing_part(self):
        self.refused('--preset', STEEP, '--delay-ms', 1, says='has no summation part')
        self.refused('--preset', NEAR, '--points', 20, says='has no group_delay part')

    def test_none_does_not_start_a_part(self):
        self.refused('--preset', NEAR, '--sections', 'none', says='has no group_delay part')

    def test_deeply_nested_json(self):
        nested = '[' * 1000 + ']' * 1000
        for option in ('--sections', '--measured', '--measured-phase-difference'):
            with self.subTest(option):
                done = run(option, nested)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')
                self.assertIn(f'argument {option}: must be a JSON list (nested too deeply)', done.stderr)

    def test_the_nesting_limit(self):
        limit = verifier.MAX_NESTING
        for value in ('[' * limit + '1' + ']' * limit, '[' + '{"a":' * (limit - 1) + '1' + '}' * (limit - 1) + ']'):
            self.assertIsInstance(verifier.json_list(value), list)
            with self.assertRaisesRegex(argparse.ArgumentTypeError, 'nested too deeply'):
                verifier.json_list(f'[{value}]')

    def test_processes(self):
        for arguments in (('--preset', 'nope'), ('--sections', '['), ('--json', '--format', 'text'),
                          ('--preset', BIAMP_OK, '--tweeter-hpf-hz', '500')):
            with self.subTest(arguments):
                done = run(*arguments)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')


class StatusTests(Case):
    def test_the_mapping_covers_the_advisor(self):
        mapping = verifier.STATUS_MAPPING
        self.assertEqual(mapping['summation'], {'aligned': 'PASS', 'partial_loss': 'WARN', 'cancellation': 'FAIL'})
        self.assertEqual(set(mapping['measured_dips']), set(advisor._DIP_ADVICE))
        self.assertEqual({verdict for verdict, status in mapping['group_delay'].items() if status == 'PASS'},
                         {'below_threshold', 'not_evaluated'})

    def test_every_mapped_verdict_exists_in_the_advisor(self):
        source = Path(advisor.__file__).read_text(encoding='utf-8')
        for part in ('summation', 'group_delay'):
            for verdict in verifier.STATUS_MAPPING[part]:
                with self.subTest(verdict):
                    self.assertIn(f"'{verdict}'", source)

    def judged(self, part, verdict, dips=None, ok=True):
        return verifier.judge(part, {'verdict': verdict, 'measured_dips': dips}, {'ok': ok})

    def test_verdicts(self):
        for part in ('summation', 'group_delay'):
            for verdict, status in verifier.STATUS_MAPPING[part].items():
                with self.subTest(verdict):
                    self.assertEqual(self.judged(part, verdict), status)

    def test_dips(self):
        for kind, status in (('minimum_phase', 'PASS'), ('inconclusive', 'PASS'), ('non_minimum_phase', 'WARN')):
            with self.subTest(kind):
                self.assertEqual(self.judged('group_delay', 'not_evaluated', [{'classification': kind}]), status)

    def test_anything_unknown_is_a_fail(self):
        self.assertEqual(self.judged('summation', 'great'), 'FAIL')
        self.assertEqual(self.judged('group_delay', 'great'), 'FAIL')
        self.assertEqual(self.judged('group_delay', 'below_threshold', [{'classification': 'great'}]), 'FAIL')

    def test_a_failed_audit_is_a_fail(self):
        failed = {'ok': False, 'safe': False, 'violations': ['made up'], 'warnings': []}
        with mock.patch.object(advisor, 'audit_phase_plan', return_value=failed):
            code, out, err = call()
        self.assertEqual((code, err), (1, ''))
        self.assertIn('Audit: FAILED: made up', out)
        self.assertTrue(out.endswith('Result: FAIL\n'))

    def test_the_worst_part_decides(self):
        self.assertEqual([verifier.worst(statuses) for statuses in (
            ['PASS'], ['PASS', 'WARN'], ['FAIL', 'WARN', 'PASS'])], ['PASS', 'WARN', 'FAIL'])

    def test_the_docstring_has_the_mapping(self):
        for part in ('summation', 'group_delay'):
            for verdict in verifier.STATUS_MAPPING[part]:
                if verdict != 'bass_overhang_and_transient_smear':
                    self.assertIn(verdict, verifier.__doc__)
        self.assertIn('non_minimum_phase: WARN', verifier.__doc__)


class OutputTests(Case):
    def test_json_schema(self):
        for name in EXPECTED:
            with self.subTest(name):
                result = self.result(preset=name)
                self.assertEqual(set(result), KEYS)
                self.assertEqual((result['schema_version'], result['tool'], result['preset'], result['about']),
                                 (1, 'verify_phase_alignment', name, verifier.PRESETS[name]['about']))
                self.assertIs(result['applied'], False)
                self.assertIs(result['live_sound_changed'], False)
                self.assertEqual(result['status_mapping'], verifier.STATUS_MAPPING)
                self.assertEqual(set(result['payloads']), set(result['reports']))
                self.assertEqual(set(result['payloads']), set(result['audits']))

    def test_round_trip(self):
        for name, preset in verifier.PRESETS.items():
            result = self.result(preset=name)
            for part, function in FUNCTIONS.items():
                if part in preset:
                    with self.subTest(name, part=part):
                        truth = function(preset[part])
                        self.assertEqual(result['payloads'][part], preset[part])
                        self.assertEqual(result['reports'][part], truth)
                        self.assertEqual(result['audits'][part], advisor.audit_phase_plan(truth))

    def test_embedded_reports_pass_the_audit_after_json(self):
        for name in EXPECTED:
            reports = self.result(preset=name)['reports']
            with self.subTest(name):
                self.assertTrue(advisor.audit_phase_plan(reports)['ok'])

    def test_json_is_sorted_and_indented(self):
        out = call('--json')[1]
        self.assertEqual(out, json.dumps(json.loads(out), indent=2, sort_keys=True) + '\n')

    def test_json_options_are_equivalent(self):
        self.assertEqual(call('--json'), call('--format', 'json'))
        self.assertEqual(call('--json'), call('--format', 'json', '--json'))

    def test_format_text_is_the_default(self):
        self.assertEqual(call(), call('--format', 'text'))

    def test_conflicting_formats(self):
        for arguments in (('--json', '--format', 'text'), ('--format', 'text', '--json', '--all'),
                          ('--list-presets', '--json', '--format', 'text')):
            with self.subTest(arguments):
                self.refused(*arguments, says='not allowed with')

    def test_deterministic(self):
        for arguments in (('--all',), ('--all', '--json'), ('--list-presets',)):
            with self.subTest(arguments):
                self.assertEqual(run(*arguments).stdout, run(*arguments).stdout)

    def test_overrides_are_named(self):
        arguments = ('--delay-ms', 1, '--level-a-db', -2)
        self.assertEqual(self.result(*arguments)['overrides'], {'--delay-ms': 1, '--level-a-db': -2})
        self.assertIn('Given by options: --delay-ms, --level-a-db\n', call(*arguments)[1])

    def test_text_has_the_figures_of_the_summation(self):
        report, out = self.summation(preset=LATE), call('--preset', LATE)[1]
        for key in ('reference_hz', 'sum_at_crossover_db', 'null_depth_db', 'phase_difference_deg'):
            self.assertRegex(out, rf'(?m)^  {key}: +{re.escape(format(report[key], "g"))}$')
        for key in ('delay_adjust_ms', 'sum_at_crossover_db', 'null_depth_db'):
            self.assertRegex(out, rf'(?m)^    {key}: +{re.escape(format(report["recommended"][key], "g"))}$')
        self.assertRegex(out, r'(?m)^    delay_channel: +b \(main\)$')
        self.assertRegex(out, r'(?m)^  polarity_inversion_present: +no$')

    def test_text_has_the_figures_of_the_group_delay(self):
        out = call('--preset', STEEP)[1]
        for label in ('verdict', 'peak', 'worst', 'audible range'):
            self.assertRegex(out, rf'(?m)^  {label}: ')

    def test_text_has_every_warning_recommendation_and_audit(self):
        for name in EXPECTED:
            result, out = self.result(preset=name), call('--preset', name)[1]
            with self.subTest(name):
                for report in result['reports'].values():
                    for text in (*report['warnings'], *report['recommendations']):
                        self.assertIn(f'    - {text}\n', out)
                self.assertEqual(out.count('  Audit: ok\n'), len(result['reports']))
                self.assertIn(result['about'], out)

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for word in (*EXPECTED, *verifier.FIELD_OF, *verifier.DISTANCE_OPTIONS, '--all', '--json', '--format',
                     '--list-presets', '60:10,80:-20', 'Exit status'):
            self.assertIn(word, out)

    def test_help_as_a_process(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))


class ScriptTests(Case):
    def test_every_field_of_the_advisor_has_an_option(self):
        for part, fields in (('summation', advisor.SUM_FIELDS), ('group_delay', advisor.DELAY_FIELDS)):
            self.assertEqual([field for field, _, _ in verifier.OPTIONS[part].values()], list(fields))

    def test_overrides_never_change_the_presets(self):
        before = copy.deepcopy(verifier.PRESETS)
        self.result('--delay-ms', 3, '--points', 20)
        self.result('--measured-phase-difference', 'none', preset=LATE)
        self.assertEqual(verifier.PRESETS, before)

    def test_reports_are_embedded_as_they_are(self):
        report = advisor.evaluate_polarity_and_summation(verifier.PRESETS[NEAR]['summation'])
        before = copy.deepcopy(report)
        with mock.patch.object(advisor, 'evaluate_polarity_and_summation', return_value=report):
            result = verifier.verify(NEAR)
            verifier.as_text(result)
        self.assertIs(result['reports']['summation'], report)
        self.assertEqual(report, before)

    def test_runs_from_another_directory(self):
        done = run('--json', cwd=HERE)
        self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['status']), (0, '', 'PASS'))

    def test_a_closed_pipe_gives_no_traceback(self):
        process = subprocess.Popen([sys.executable, '-B', str(SCRIPT), '--all', '--json'], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE)
        process.stdout.close()
        err = process.stderr.read()
        process.stderr.close()
        self.assertEqual((process.wait(timeout=60), err), (1, b''))

    def test_writes_no_files(self):
        before = sorted(HERE.rglob('*'))
        for arguments in (('--all',), ('--json',), ('--list-presets',), ('--delay-ms', '-1')):
            run(*arguments)
        self.assertEqual(sorted(HERE.rglob('*')), before)

    def test_opens_no_files(self):
        with mock.patch('builtins.open', side_effect=AssertionError('opens a file')), \
                mock.patch('os.open', side_effect=AssertionError('opens a file')):
            self.assertEqual(call('--all')[0], 1)

    def test_imports_only_the_standard_library_and_the_advisors(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'argparse', 'copy', 'json', 'math', 'os', 'pathlib', 're', 'sys', 'garage_audio'})

    def test_no_host_specific_values(self):
        # The patterns do not match their own source text.
        pattern = re.compile(r'/(?:home|Users)/\w|\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'
                             r'|\w\.(?:local|lan)\b', re.IGNORECASE)
        for path in (SCRIPT, Path(__file__)):
            with self.subTest(path.name):
                self.assertIsNone(pattern.search(path.read_text(encoding='utf-8')))


if __name__ == '__main__':
    unittest.main()
