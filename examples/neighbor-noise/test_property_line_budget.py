"""Tests of property_line_budget.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/neighbor-noise/test_property_line_budget.py -v
"""
import contextlib
import importlib.util
import io
import json
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'property_line_budget.py'

spec = importlib.util.spec_from_file_location('property_line_budget', SCRIPT)
budget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(budget)     # also puts the root of the repository on sys.path

from garage_audio.loudness_planner import audit_loudness_plan, plan_safe_listening
from garage_audio.open_door_advisor import audit_open_door_plan, evaluate_driveway_spill, evaluate_open_door_coverage

ALL = ['daytime_door_open', 'daytime_door_closed', 'evening_door_closed', 'late_night_quiet']
FENCE = {'fence_height_m': 2.0, 'fence_distance_m': 5.0}


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=120)


def call(*arguments):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = budget.main([str(item) for item in arguments])
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def build(distance_m=15.0, door_state='compare', **changes):
    values = {name: item[0] for name, item in budget.NUMBERS.items()}
    return budget.build_report({**values, 'speaker_orientation': 'facing_outward', 'distance_m': distance_m, **changes},
                               door_state)


def scenarios(*args, **kwargs):
    return {item['name']: item for item in build(*args, **kwargs)['scenarios']}


def allowed(*args, **kwargs):
    return {name: item['max_safe_indoor_spl_dba'] for name, item in scenarios(*args, **kwargs).items()}


class CommandLine(unittest.TestCase):
    def test_json_is_strict_and_has_every_part(self):
        result = run('--distance-m', 15, '--format', 'json')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = strict_json(result.stdout)
        self.assertEqual(set(report), {'applied', 'audits_ok', 'inputs', 'assumptions', 'scenarios', 'comparison',
                                       'loudness_hints', 'safety_note'})
        self.assertIs(report['audits_ok'], True)
        self.assertIs(report['applied'], False)

    def test_table_is_the_default_and_is_plain_text(self):
        result = run('--distance-m', 15)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(result.stdout, run('--distance-m', 15, '--format', 'table', '--door-state', 'compare').stdout)
        for text in (*ALL, 'Planning assumptions', 'Door open and closed', 'Loudness compensation', 'Audits: passed',
                     'measure at the property line', 'local noise rules'):
            self.assertIn(text, result.stdout)
        self.assertNotIn('\x1b', result.stdout)

    def test_scenario_columns_are_aligned(self):
        lines = call('--distance-m', 15)[1].splitlines()
        start = next(index for index, line in enumerate(lines) if line.startswith('Scenario'))
        self.assertEqual(len({len(line) for line in lines[start:start + 5]}), 1)

    def test_default_limits(self):
        inputs = strict_json(call('--distance-m', 15, '--format', 'json')[1])['inputs']
        self.assertEqual([inputs[f'{name}_limit_dba'] for name in ('day', 'evening', 'night')], [55.0, 50.0, 45.0])
        self.assertEqual(inputs['door_state'], 'compare')

    def test_runs_from_another_directory_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run('--distance-m', 15, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, run('--distance-m', 15).stdout)

    def test_output_is_deterministic(self):
        arguments = ('--distance-m', 22.5, '--format', 'json')
        self.assertEqual(run(*arguments).stdout, run(*arguments).stdout)

    def test_help_names_the_real_modules(self):
        status, out, _ = call('--help')
        self.assertEqual(status, 0)
        self.assertIn('garage_audio.loudness_planner', out)
        self.assertIn('garage_audio.open_door_advisor', out)

    def test_failed_audit_exits_1(self):
        with mock.patch.object(budget, 'audit_open_door_plan', return_value={'ok': False}):
            status, out, err = call('--distance-m', 15, '--format', 'json')
        self.assertEqual(status, 1)
        self.assertIs(strict_json(out)['audits_ok'], False)
        self.assertTrue(err.startswith('error: '))


class DoorStates(unittest.TestCase):
    def test_compare_shows_all_four(self):
        report = build()
        self.assertEqual([item['name'] for item in report['scenarios']], ALL)
        self.assertIsNotNone(report['comparison'])

    def test_open_shows_only_open(self):
        report = build(door_state='open')
        self.assertEqual([item['name'] for item in report['scenarios']], ALL[:1])
        self.assertEqual([item['scenario'] for item in report['loudness_hints']], ALL[:1])
        self.assertIsNone(report['comparison'])

    def test_closed_shows_only_closed(self):
        report = build(door_state='closed')
        self.assertEqual([item['name'] for item in report['scenarios']], ALL[1:])
        self.assertEqual({item['door'] for item in report['scenarios']}, {'closed'})
        self.assertIsNone(report['comparison'])

    def test_filter_does_not_change_the_numbers(self):
        full = build()['scenarios']
        self.assertEqual(build(door_state='open')['scenarios'] + build(door_state='closed')['scenarios'], full)

    def test_table_of_one_door_state(self):
        out = call('--distance-m', 8, '--door-state', 'open')[1]
        self.assertIn('daytime_door_open', out)
        for text in (*ALL[1:], 'Door open and closed'):
            self.assertNotIn(text, out)
        self.assertNotIn('daytime_door_open', call('--distance-m', 8, '--door-state', 'closed')[1])

    def test_each_scenario_has_its_limit(self):
        found = scenarios(day_limit_dba=61.0, evening_limit_dba=52.0, night_limit_dba=41.0)
        self.assertEqual([found[name]['limit_dba'] for name in ALL], [61.0, 61.0, 52.0, 41.0])


class InvalidInput(unittest.TestCase):
    def assert_refused(self, result):
        status, out, err = result
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: '), err)
        self.assertEqual(err.count('\n'), 1, err)
        self.assertNotIn('Traceback', err)

    def test_refused_as_a_process(self):
        for arguments in (['--distance-m', 'nan'], ['--distance-m', '-inf'], ['--distance-m', '-5'], []):
            with self.subTest(arguments):
                result = run(*arguments)
                self.assert_refused((result.returncode, result.stdout, result.stderr))

    def test_missing_distance(self):
        result = call()
        self.assert_refused(result)
        self.assertIn('--distance-m', result[2])

    def test_distance_not_finite(self):
        for text in ('NaN', 'nan', '-nan', 'Inf', 'inf', '-inf', '-Inf', 'infinity', '1e999'):
            with self.subTest(text):
                self.assert_refused(call('--distance-m', text))
                self.assert_refused(call(f'--distance-m={text}'))

    def test_distance_zero_or_negative(self):
        for text in ('0', '-0.0', '-1', '-15.5'):
            with self.subTest(text):
                self.assert_refused(call('--distance-m', text))

    def test_distance_out_of_range(self):
        for text in ('0.5', '0.999', '1000.1', '5000'):
            with self.subTest(text):
                self.assert_refused(call('--distance-m', text))

    def test_distance_not_a_number(self):
        for text in ('abc', '', '15m', '1,5', 'a\nb'):
            with self.subTest(text):
                self.assert_refused(call('--distance-m', text))

    def test_limits_out_of_range_or_not_finite(self):
        for name in ('day', 'evening', 'night'):
            for text in ('19.9', '120.1', 'nan', 'inf', '-inf', '-45', '0', 'loud'):
                with self.subTest(name=name, text=text):
                    self.assert_refused(call('--distance-m', 15, f'--{name}-limit-dba', text))

    def test_bad_choices_and_unknown_options(self):
        for arguments in (['--door-state', 'ajar'], ['--format', 'xml'], ['--speaker-orientation', 'up'], ['--loud'],
                          ['--loud\nly'], ['--night', '40'], ['extra']):
            with self.subTest(arguments):
                self.assert_refused(call('--distance-m', 15, *arguments))

    def test_options_that_do_not_fit_together(self):
        for arguments in (['--fence-height-m', 2], ['--fence-distance-m', 5],
                          ['--fence-height-m', 2, '--fence-distance-m', 15],
                          ['--closed-door-tl-dba-db', 5, '--closed-door-tl-bass-db', 6], ['--bass-offset-db', 35]):
            with self.subTest(arguments):
                self.assert_refused(call('--distance-m', 15, *arguments))

    def test_ends_of_the_ranges_are_accepted(self):
        for arguments in (['--distance-m', 1], ['--distance-m', 1000], ['--distance-m', 1, '--night-limit-dba', 20],
                          ['--distance-m', 1000, '--day-limit-dba', 120]):
            with self.subTest(arguments):
                status, out, err = call(*arguments, '--format', 'json')
                self.assertEqual((status, err), (0, ''))
                self.assertIs(strict_json(out)['audits_ok'], True)


class Physics(unittest.TestCase):
    def test_closer_neighbor_never_allows_more(self):
        previous = dict.fromkeys(ALL, -math.inf)
        for distance in (1, 1.5, 3, 8, 15, 30, 100, 400, 1000):
            current = allowed(float(distance))
            for name in ALL:
                self.assertLessEqual(previous[name], current[name], (name, distance))
            previous = current

    def test_twice_the_distance_allows_6_db_more(self):
        near, far = allowed(10.0), allowed(20.0)
        for name in ALL:
            self.assertAlmostEqual(far[name] - near[name], 6.02, delta=0.11)

    def test_closed_door_allows_more_at_the_same_limit(self):
        for orientation in budget.AIM_LOSS_DB:
            for distance in (2.0, 15.0, 80.0):
                found = allowed(distance, speaker_orientation=orientation)
                self.assertGreater(found['daytime_door_closed'], found['daytime_door_open'], (orientation, distance))

    def test_weak_closed_door_is_never_worse_than_the_open_one(self):
        for orientation in budget.AIM_LOSS_DB:
            found = allowed(speaker_orientation=orientation, closed_door_tl_dba_db=2.0, closed_door_tl_bass_db=0.0)
            self.assertGreaterEqual(found['daytime_door_closed'], found['daytime_door_open'], orientation)

    def test_stricter_limit_never_allows_more(self):
        for option, name in (('day_limit_dba', 'daytime_door_open'), ('day_limit_dba', 'daytime_door_closed'),
                             ('evening_limit_dba', 'evening_door_closed'), ('night_limit_dba', 'late_night_quiet')):
            levels = [allowed(**{option: limit})[name] for limit in (20.0, 35.0, 45.0, 55.0, 70.0, 120.0)]
            self.assertEqual(levels, sorted(levels), name)
            self.assertLess(levels[1], levels[2], name)

    def test_fence_allows_more_but_less_so_for_bass(self):
        without, behind = scenarios(), scenarios(**FENCE)
        for name in ALL:
            self.assertGreater(behind[name]['max_safe_indoor_spl_dba'], without[name]['max_safe_indoor_spl_dba'])
        self.assertEqual(behind['daytime_door_open']['binding_constraint'], 'bass')

    def test_the_binding_constraint(self):
        self.assertEqual(scenarios(bass_offset_db=5.0)['daytime_door_open']['binding_constraint'], 'dba')
        self.assertEqual(scenarios(bass_offset_db=10.0)['daytime_door_open']['binding_constraint'], 'both')
        self.assertEqual(scenarios(bass_offset_db=15.0)['daytime_door_open']['binding_constraint'], 'bass')
        self.assertEqual(scenarios()['late_night_quiet']['binding_constraint'], 'bass')

    def test_max_is_the_highest_level_in_steps_of_a_tenth(self):
        for name, item in scenarios(**FENCE).items():
            room = min(item['margin_db'], item['bass_margin_db'])
            self.assertGreaterEqual(room, 0, name)
            self.assertLess(room, 0.1, name)

    def test_open_door_costs_the_transmission_loss(self):
        comparison = build(closed_door_tl_dba_db=18.0, closed_door_tl_bass_db=6.0)['comparison']
        self.assertAlmostEqual(comparison['dba']['open_minus_closed_db'], 18.0)
        self.assertAlmostEqual(comparison['bass_dbc']['open_minus_closed_db'], 6.0)
        self.assertAlmostEqual(comparison['extra_indoor_db_with_door_closed_at_day_limit'], 6.0)

    def test_random_inputs_keep_the_limits(self):
        pick = random.Random(124)
        for _ in range(150):
            distance = round(pick.uniform(1.1, 1000), pick.randint(0, 6))
            changes = {f'{name}_limit_dba': pick.uniform(20, 120) for name in ('day', 'evening', 'night')}
            changes.update(speaker_orientation=pick.choice(list(budget.AIM_LOSS_DB)),
                           bass_offset_db=pick.uniform(0, 30), reference_indoor_dba=pick.uniform(60, 110))
            if pick.random() < 0.5:
                changes.update(fence_height_m=pick.uniform(0.1, 30), fence_distance_m=distance * pick.uniform(0.2, 0.9))
            with self.subTest(distance=distance, **changes):
                report = build(distance, **changes)
                self.assertIs(report['audits_ok'], True)
                for item in report['scenarios']:
                    self.assertLessEqual(item['neighbor_spl_dba'], item['limit_dba'])
                    self.assertLessEqual(item['neighbor_low_frequency_spl_dbc'], item['bass_planning_limit_dbc'])


class AgainstTheAdvisors(unittest.TestCase):
    def test_open_door_matches_both_functions(self):
        for orientation, aim in (('facing_outward', 0), ('side_wall', 5), ('facing_inward', 9)):
            item = scenarios(speaker_orientation=orientation)['daytime_door_open']
            coverage = evaluate_open_door_coverage(6, 6, 3, 5, 2, item['max_safe_indoor_spl_dba'], 1.0, 60, 10,
                                                   speaker_orientation=orientation)
            self.assertEqual(item['level_at_1m_outside_dba'], coverage['predicted_driveway_spl_dba'])
            spill = evaluate_driveway_spill(coverage['predicted_driveway_spl_dba'], 15, 10 + aim,
                                            ordinance_limit_dba=55)
            self.assertEqual(item['neighbor_spl_dba'], spill['neighbor_spl_dba'])
            self.assertEqual(item['neighbor_low_frequency_spl_dbc'], spill['neighbor_low_frequency_spl_dbc'])
            self.assertEqual(item['margin_db'], spill['compliance']['margin_db'])
            self.assertTrue(spill['compliance']['compliant'])
            self.assertEqual(spill['low_frequency']['excess_db'], 0)

    def test_closed_door_matches_the_spill_model(self):
        for name, limit in (('daytime_door_closed', 55), ('evening_door_closed', 50), ('late_night_quiet', 45)):
            item = scenarios()[name]
            spill = evaluate_driveway_spill(item['max_safe_indoor_spl_dba'] - 15, 15, 20, ordinance_limit_dba=limit)
            self.assertAlmostEqual(item['neighbor_spl_dba'], spill['neighbor_spl_dba'], places=5)
            self.assertAlmostEqual(item['neighbor_low_frequency_spl_dbc'], spill['neighbor_low_frequency_spl_dbc'],
                                   places=5)
            self.assertLessEqual(spill['neighbor_spl_dba'], limit)
            self.assertEqual(spill['low_frequency']['excess_db'], 0)

    def test_fence_matches_the_spill_model(self):
        item = scenarios(**FENCE)['daytime_door_open']
        spill = evaluate_driveway_spill(item['level_at_1m_outside_dba'], 15, ordinance_limit_dba=55,
                                        barrier_height_m=2, source_height_m=1.2, receiver_height_m=1.5,
                                        source_to_barrier_m=5)
        self.assertEqual(item['neighbor_spl_dba'], spill['neighbor_spl_dba'])

    def test_the_reported_inputs_reproduce_the_result_and_pass_the_audit(self):
        for item in scenarios(**FENCE).values():
            check = item['advisor_check']
            spill = evaluate_driveway_spill(**check['inputs'])
            audit = audit_open_door_plan(check['inputs'], spill)
            self.assertTrue(audit['ok'], audit['errors'])
            self.assertTrue(audit['recomputed_ok'])
            self.assertEqual(check['level_shift_db'], 0)
            self.assertEqual(item['neighbor_spl_dba'], spill['neighbor_spl_dba'])

    def test_trims_are_the_cuts_of_the_advisor_at_the_reference_level(self):
        for reference in (70.0, 80.0, 95.0):
            found = scenarios(reference_indoor_dba=reference)
            for name, source, offset, limit in (('daytime_door_open', reference, 10, 55),
                                                ('late_night_quiet', reference - 15, 20, 45)):
                cuts = evaluate_driveway_spill(source, 15, offset, ordinance_limit_dba=limit)['dsp_cuts']
                trims = found[name]['trims']
                self.assertEqual({key: trims[key] for key in cuts}, cuts)

    def test_trims_only_cut(self):
        for distance in (1.0, 5.0, 15.0, 300.0):
            for item in scenarios(distance, day_limit_dba=70.0).values():
                trims = item['trims']
                for key in ('master_trim_db', 'sub_trim_db', 'broadband_trim_db'):
                    self.assertLessEqual(trims[key], 0)
                self.assertLessEqual(trims['reference_indoor_dba'] + trims['broadband_trim_db'],
                                     max(item['max_safe_indoor_spl_dba'], 0))

    def test_level_below_the_range_of_the_advisor_is_moved_down(self):
        item = scenarios(1.0, night_limit_dba=20.0)['late_night_quiet']
        self.assertEqual(item['max_safe_indoor_spl_dba'], 25.0)     # 20 + 10 - 10 + 5
        self.assertEqual(item['advisor_check']['inputs']['source_spl_dba'], 30.0)
        self.assertEqual(item['advisor_check']['level_shift_db'], -20.0)
        self.assertEqual(item['neighbor_spl_dba'], 10.0)
        self.assertEqual(item['neighbor_low_frequency_spl_dbc'], 30.0)
        self.assertEqual(len(item['notes']), 2)

    def test_level_above_the_range_of_the_advisor_is_capped(self):
        report = build(1000.0, day_limit_dba=120.0)
        item = report['scenarios'][0]
        self.assertEqual((item['max_safe_indoor_spl_dba'], item['binding_constraint']), (140.0, 'advisor_range'))
        self.assertIsNone(report['comparison']['extra_indoor_db_with_door_closed_at_day_limit'])
        self.assertIn('Capped at 140 dBA', call('--distance-m', 1000, '--day-limit-dba', 120)[1])

    def test_loud_levels_warn_about_hearing(self):
        self.assertTrue(any('hearing' in text for text in scenarios(100.0)['daytime_door_open']['notes']))
        self.assertEqual(scenarios(15.0)['daytime_door_open']['notes'], [])


class LoudnessHints(unittest.TestCase):
    def hint(self, *args, name='late_night_quiet', **kwargs):
        return next(item for item in build(*args, **kwargs)['loudness_hints'] if item['scenario'] == name)

    def assert_same_as_the_planner(self, hint, listening):
        plan = plan_safe_listening(preset='late_night', listening_spl_db=listening, target_avg_spl_db=listening)
        self.assertTrue(audit_loudness_plan(plan)['safe'])
        for key in ('listening_spl_db', 'reference_spl_db', 'level_change_1khz_db', 'min_gain_db', 'max_gain_db',
                    'filters'):
            self.assertEqual(hint[key], plan['loudness'][key], key)

    def test_hint_is_the_output_of_the_planner(self):
        hint = self.hint()
        self.assertEqual(hint['status'], 'optional')
        self.assert_same_as_the_planner(hint, hint['max_safe_indoor_spl_dba'])

    def test_hint_only_cuts(self):
        hint = self.hint(5.0)
        self.assertTrue(hint['filters'])
        self.assertLess(hint['level_change_1khz_db'], 0)
        self.assertLessEqual(hint['max_gain_db'], 0)
        self.assertTrue(all(band['gain_db'] <= 0 for band in hint['filters']))

    def test_hint_below_45_is_clamped_and_says_so(self):
        hint = self.hint(2.0, night_limit_dba=30.0)
        self.assertLess(hint['max_safe_indoor_spl_dba'], 45)
        self.assertEqual(hint['status'], 'clamped')
        self.assertIn('45 dB', hint['notes'][0])
        self.assert_same_as_the_planner(hint, 45.0)

    def test_loud_level_needs_no_compensation(self):
        hint = self.hint(100.0, name='daytime_door_open')
        self.assertEqual((hint['status'], hint['filters']), ('not_needed', []))
        self.assertIn('above the 85 dB', hint['notes'][0])

    def test_hint_warns_about_quiet_hours(self):
        self.assertTrue(any('passes through walls' in text for text in self.hint()['notes']))
        self.assertIn('passes through walls', call('--distance-m', 15)[1].replace('\n', ' '))


class Assumptions(unittest.TestCase):
    def test_closed_door_is_labelled_as_an_assumption(self):
        closed = build()['assumptions']['closed_door']
        self.assertEqual((closed['kind'], closed['tl_dba_db'], closed['tl_bass_db']),
                         ('planning_assumption', 15.0, 5.0))
        self.assertIn('not advisor output', closed['note'])
        self.assertIn('measure', closed['note'])

    def test_the_door_only_changes_the_closed_scenarios(self):
        usual, heavy = allowed(), allowed(closed_door_tl_dba_db=20.0, closed_door_tl_bass_db=8.0)
        self.assertEqual(usual[ALL[0]], heavy[ALL[0]])
        for name in ALL[1:]:
            self.assertAlmostEqual(heavy[name] - usual[name], 3.0)


if __name__ == '__main__':
    unittest.main()
