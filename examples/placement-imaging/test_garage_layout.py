#!/usr/bin/env python3
"""Tests of plan_garage_layout.py. Standard library only.

  python3 -m unittest examples/placement-imaging/test_garage_layout.py -v

What the script prints is compared with what the advisors return for the same inputs.
"""
import contextlib
import copy
import functools
import importlib.util
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'placement-imaging' / 'plan_garage_layout.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import imaging_advisor, phase_advisor, placement_advisor  # noqa: E402

SWEET, BENCH, PARTY, CORNER = PRESETS = (
    'two-car-sweet-spot', 'workbench-nearfield', 'wide-party-coverage', 'asymmetric-corner-warn')
SPEED = 343.0

spec = importlib.util.spec_from_file_location('plan_garage_layout', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=60)


@functools.cache
def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = json.loads(out, parse_constant=refuse_constant)
    if code != (result['status'] == 'FAIL'):
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def statuses(result):
    return {item['name']: item['status'] for item in result['checks']}


def words(text):
    return ' '.join(text.split())


class Case(unittest.TestCase):
    def assert_refused(self, *args, text=''):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''), args)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(text, err)

    def assert_fail(self, *args, text):
        result = data(*args)
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn(text, ' '.join(result['warnings']))
        self.assertIsNone(result['placement'])
        return result


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), PRESETS)

    def test_sweet_spot_passes(self):
        result = data('--preset', SWEET)
        self.assertEqual((result['status'], result['warnings']), ('PASS', []))

    def test_workbench_warns_about_stacked_nulls_only(self):
        found = statuses(data('--preset', BENCH))
        self.assertEqual([name for name, status in found.items() if status == 'WARN'], ['boundary_nulls'])

    def test_party_warns_about_angle_and_toe_in(self):
        found = statuses(data('--preset', PARTY))
        self.assertEqual([name for name, status in found.items() if status == 'WARN'], ['stereo_angle', 'toe_in'])

    def test_corner_warns_about_the_side_walls(self):
        result = data('--preset', CORNER)
        self.assertEqual((result['status'], statuses(result)['side_wall_symmetry']), ('WARN', 'WARN'))

    def test_sweet_spot_is_the_default(self):
        self.assertEqual(call(), call('--preset', SWEET))

    def test_sweet_spot_is_equilateral(self):
        stereo = data()['placement']['stereo']
        self.assertAlmostEqual(stereo['angle_deg'], 60, delta=0.2)
        self.assertAlmostEqual(stereo['separation_m'], stereo['left_distance_m'], delta=0.01)

    def test_inputs_are_those_of_the_preset(self):
        for preset in PRESETS:
            inputs = data('--preset', preset)['inputs']
            for name in planner.PRESET_FIELDS:
                with self.subTest(preset=preset, name=name):
                    self.assertEqual(inputs[name], planner.PRESETS[preset][name])

    def test_presets_are_not_changed_by_a_plan(self):
        before = copy.deepcopy(planner.PRESETS)
        planner.plan_layout(CORNER, {'length_m': 7.0}, search=True)
        self.assertEqual(planner.PRESETS, before)

    def test_list_presets(self):
        code, out, _ = call('--list-presets')
        self.assertEqual((code, [line.split(':')[0] for line in out.splitlines()]), (0, list(PRESETS)))

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(call('--list-presets', '--json')[1])['presets'], planner.PRESETS)


class Geometry(Case):
    def test_widths_add_up(self):
        for args in ((), ('--preset', CORNER), ('--width-m', '7'), ('--speaker-spacing-m', '2.4'),
                     ('--speaker-spacing-m', '3', '--left-wall-clearance-m', '1')):
            found = data(*args)['geometry']
            with self.subTest(args=args):
                self.assertAlmostEqual(found['left_wall_clearance_m'] + found['speaker_spacing_m']
                                       + found['right_wall_clearance_m'], found['room']['width_m'], places=5)
                self.assertAlmostEqual(found['right_speaker']['x_m'] - found['left_speaker']['x_m'],
                                       found['speaker_spacing_m'], places=5)

    def test_spacing_alone_centres_the_speakers(self):
        found = data('--preset', CORNER, '--speaker-spacing-m', '3')['geometry']
        self.assertEqual((found['left_wall_clearance_m'], found['right_wall_clearance_m']), (1.55, 1.55))

    def test_spacing_and_one_clearance_give_the_other(self):
        left = data('--speaker-spacing-m', '3', '--left-wall-clearance-m', '1')['geometry']
        right = data('--speaker-spacing-m', '3', '--right-wall-clearance-m', '1')['geometry']
        self.assertEqual((left['right_wall_clearance_m'], right['left_wall_clearance_m']), (2.1, 2.1))

    def test_side_clearance_sets_both(self):
        found = data('--side-wall-clearance-m', '1.5')['geometry']
        self.assertEqual((found['left_speaker']['x_m'], found['right_speaker']['x_m']), (1.5, 4.6))

    def test_consistent_spacing_and_clearances_are_accepted(self):
        found = data('--side-wall-clearance-m', '1.3', '--speaker-spacing-m', '3.5')
        self.assertEqual(found['status'], 'PASS')

    def test_seat_is_the_listening_distance_away(self):
        found = data('--front-wall-clearance-m', '0.8', '--listening-distance-m', '2.5')['geometry']
        self.assertEqual((found['seat_from_front_wall_m'], found['seat_from_rear_wall_m']), (3.3, 2.8))

    def test_seat_offset_is_positive_to_the_right(self):
        self.assertAlmostEqual(data('--seat-offset-m', '0.4')['geometry']['listener']['x_m'], 3.45)
        self.assertAlmostEqual(data('--seat-offset-m', '-0.4')['geometry']['listener']['x_m'], 2.65)

    def test_overrides_are_listed(self):
        result = data('--length-m', '7', '--crossover-hz', '100')
        self.assertEqual(result['overrides'], {'length_m': 7.0, 'crossover_hz': 100.0})


class Advisors(Case):
    def test_placement_is_the_real_report(self):
        for preset in PRESETS:
            result = data('--preset', preset)
            found = result['geometry']
            speakers = {'left': found['left_speaker'], 'right': found['right_speaker'], 'subwoofer': found['subwoofer'],
                        'toe_in_deg': result['inputs']['toe_in_deg']}
            with self.subTest(preset=preset):
                self.assertEqual(result['placement'],
                                 placement_advisor.evaluate_placement(found['room'], speakers, found['listener']))

    def test_imaging_reports_are_the_real_ones(self):
        for preset in PRESETS:
            result = data('--preset', preset)
            with self.subTest(preset=preset):
                early, symmetry = result['early_reflections'], result['stereo_symmetry']
                self.assertEqual(early, imaging_advisor.analyze_early_reflections(early['inputs']))
                self.assertEqual(symmetry, imaging_advisor.evaluate_stereo_symmetry(symmetry['inputs']))
                self.assertEqual(symmetry['inputs']['listener'], result['geometry']['listener'])
                self.assertTrue(imaging_advisor.audit_imaging_plan(symmetry)['ok'])

    def test_front_wall_null(self):
        for clearance in (0.3, 0.7, 1.2):
            sbir = data('--front-wall-clearance-m', str(clearance))['placement']['sbir']
            for side in ('left', 'right'):
                self.assertAlmostEqual(sbir[side]['null_frequencies_hz']['front_wall'], SPEED / (4 * clearance), delta=0.06)

    def test_side_wall_nulls_of_unequal_clearances(self):
        sbir = data('--preset', CORNER)['placement']['sbir']
        self.assertAlmostEqual(sbir['left']['null_frequencies_hz']['side_wall'], SPEED / (4 * 0.35), delta=0.06)
        self.assertAlmostEqual(sbir['right']['null_frequencies_hz']['side_wall'], SPEED / (4 * 2.0), delta=0.06)

    def test_nulls_are_in_the_text(self):
        self.assertIn('left 122.5 66.0 78.0 53.6', words(call()[1]))

    def test_absorption_reaches_the_advisor(self):
        result = data('--left-wall-absorption', '0.3', '--right-wall-absorption', '1')
        used = result['early_reflections']['absorption_used']
        self.assertEqual((used['left_wall'], used['right_wall']), (0.3, 1.0))
        self.assertEqual(statuses(result)['side_wall_symmetry'], 'WARN')

    def test_workbench_reflection(self):
        surfaces = {item['surface'] for item in data('--preset', BENCH)['early_reflections']['reflections']}
        self.assertIn('workbench', surfaces)

    def test_speakers_below_the_workbench_warn(self):
        found = statuses(data('--preset', BENCH, '--speaker-height-m', '0.8'))
        self.assertEqual(found['early_reflections'], 'WARN')

    def test_comb_filtering_is_information_only(self):
        result = data()
        self.assertEqual(statuses(result)['early_reflections'], 'INFO')
        self.assertIn('comb filtering', result['information'][0])

    def test_optimizer(self):
        result = data('--optimize')['optimization']
        expected = placement_advisor.optimize_placement(
            {'length_m': 6.1, 'width_m': 6.1, 'height_m': 2.7}, ear_height_m=1.1, speaker_height_m=1.1, top_n=3)
        self.assertEqual(result, {'ok': True, **expected})
        self.assertIn('Best symmetric placements', call('--optimize')[1])

    def test_optimizer_without_a_result_is_not_an_error(self):
        args = ('--optimize', '--speaker-height-m', '2.6')
        self.assertFalse(data(*args)['optimization']['ok'])
        self.assertIn('none: speaker_height_m', call(*args)[1])


class Warnings(Case):
    def test_narrow_and_wide_angle(self):
        for distance, word in (('4.9', 'narrow'), ('2', 'wide')):
            result = data('--listening-distance-m', distance)
            self.assertEqual(statuses(result)['stereo_angle'], 'WARN')
            self.assertIn(word, ' '.join(result['warnings']))

    def test_seat_offset(self):
        result = data('--seat-offset-m', '0.4')
        self.assertEqual((result['status'], statuses(result)['centre_image']), ('WARN', 'WARN'))
        self.assertGreater(result['stereo_symmetry']['itd_ms'], 0)

    def test_height_mismatch(self):
        result = data('--speaker-height-m', '2.2')
        self.assertEqual((result['status'], statuses(result)['speaker_height']), ('WARN', 'WARN'))
        self.assertAlmostEqual(result['height']['vertical_angle_deg'], math.degrees(math.atan2(1.1, 3.5)), delta=0.1)

    def test_small_height_difference_is_fine(self):
        self.assertEqual(statuses(data('--speaker-height-m', '1.2'))['speaker_height'], 'PASS')

    def test_toe_in(self):
        self.assertEqual(statuses(data('--toe-in-deg', '0'))['toe_in'], 'WARN')
        self.assertEqual(statuses(data('--toe-in-deg', '30'))['toe_in'], 'PASS')

    def test_seat_in_the_centre_null(self):
        found = statuses(data('--listening-distance-m', '2.35'))
        self.assertEqual(found['seat_position'], 'WARN')

    def test_close_to_a_wall_but_possible(self):
        result = data('--front-wall-clearance-m', '0.08')
        self.assertEqual((result['status'], statuses(result)['clearances']), ('WARN', 'WARN'))

    def test_status_agrees_with_warnings_and_checks(self):
        cases = [('--preset', preset, *extra) for preset in PRESETS for extra in (
            (), ('--seat-offset-m', '0.3'), ('--ear-height-m', '0.8'), ('--toe-in-deg', '5'), ('--sub-delay-ms', '12'),
            ('--sub-y-m', '1.5'), ('--speaker-spacing-m', '0.8'), ('--right-wall-absorption', '1'),
            ('--front-wall-clearance-m', '1.2'), ('--length-m', '3'))]
        for args in cases:
            result = data(*args)
            bad = {'WARN', 'FAIL'} & set(statuses(result).values())
            with self.subTest(args=args):
                self.assertEqual(result['status'] != 'PASS', bool(result['warnings']))
                self.assertEqual(result['status'] != 'PASS', bool(bad))


class Subwoofer(Case):
    def test_farther_subwoofer_delays_the_mains(self):
        align = data()['sub_alignment']
        self.assertEqual(align['delay_channel'], 'mains')
        expected = (math.dist((0.5, 0.4, 0.3), (3.05, 3.73, 1.1)) - math.hypot(1.75, 3.03)) / SPEED * 1000
        self.assertAlmostEqual(align['delay_ms'], expected, delta=0.006)

    def test_nearer_subwoofer_is_delayed(self):
        align = data('--preset', CORNER)['sub_alignment']
        self.assertEqual(align['delay_channel'], 'sub')
        self.assertEqual(align['delays_ms'], {'sub': align['delay_ms'], 'mains': 0.0})

    def test_delays_are_never_negative(self):
        for preset in PRESETS:
            for x in ('0.3', '3'):
                for y in ('0.3', '2', '5'):
                    result = data('--preset', preset, '--sub-x-m', x, '--sub-y-m', y)
                    align = result['sub_alignment']
                    with self.subTest(preset=preset, x=x, y=y):
                        self.assertNotEqual(result['status'], 'FAIL')
                        for state in ('without_delay', 'with_delay'):
                            self.assertGreaterEqual(align[state]['advisor_payload']['delay_ms'], 0)
                            self.assertGreaterEqual(align[state]['best_change']['delay_ms'], 0)
                        self.assertGreaterEqual(min(align['delays_ms'].values()), 0)
                        self.assertEqual(align['with_delay']['verdict'], 'aligned')

    def test_summation_is_that_of_the_phase_advisor(self):
        for preset in (SWEET, CORNER):
            state = data('--preset', preset)['sub_alignment']['without_delay']
            report = phase_advisor.evaluate_polarity_and_summation(state['advisor_payload'])
            self.assertEqual(state['mirrored'], preset == SWEET)
            for name in ('verdict', 'null_depth_db', 'sum_at_crossover_db'):
                self.assertEqual(state[name], report[name])

    def test_mirrored_sum_equals_a_true_lead_of_the_mains(self):
        for late in (1.0, 2.25, 4.0):
            lead = phase_advisor.evaluate_polarity_and_summation({
                'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80,
                'measured_phase_difference': [{'freq_hz': 80, 'phase_deg': 360 * 80 * late / 1000}]})
            self.assertAlmostEqual(planner.summation(-late, 80.0)['sum_at_crossover_db'], lead['sum_at_crossover_db'],
                                   places=3)

    def test_mirrored_advice_names_the_right_channel(self):
        self.assertEqual(planner.summation(-3.0, 80.0)['best_change']['delay_channel'], 'mains')
        self.assertEqual(planner.summation(3.0, 80.0)['best_change']['delay_channel'], 'sub')

    def test_given_delay_is_evaluated(self):
        planned = data('--preset', CORNER)['sub_alignment']['delay_ms']
        good = data('--preset', CORNER, '--sub-delay-ms', str(planned))['sub_alignment']
        bad = data('--preset', CORNER, '--sub-delay-ms', '0')
        self.assertEqual(good['with_delay']['verdict'], 'aligned')
        self.assertEqual(statuses(bad)['sub_alignment'], 'WARN')
        self.assertIn('With your sub delay', call('--sub-delay-ms', '0')[1])

    def test_delay_above_the_limit_warns(self):
        result = data('--length-m', '20', '--listening-distance-m', '12', '--sub-y-m', '11.5', '--sub-x-m', '3')
        self.assertGreater(result['sub_alignment']['delay_ms'], 20)
        self.assertEqual(statuses(result)['sub_alignment'], 'WARN')

    def test_no_sub(self):
        result = data('--no-sub')
        self.assertEqual((result['status'], result['sub_alignment'], result['geometry']['subwoofer']), ('PASS', None, None))
        self.assertNotIn('subwoofers', result['placement']['sbir'])
        self.assertEqual(call('--no-sub')[0], 0)


class Impossible(Case):
    def test_speakers_wider_than_the_room(self):
        self.assert_fail('--speaker-spacing-m', '7', text='left speaker is outside the room, 0.45 m beyond the left wall')

    def test_seat_behind_the_rear_wall(self):
        self.assert_fail('--listening-distance-m', '6', text='seat is outside the room')

    def test_seat_beyond_a_side_wall(self):
        self.assert_fail('--seat-offset-m', '4', text='beyond the right wall')

    def test_subwoofer_outside(self):
        self.assert_fail('--sub-x-m', '9', text='subwoofer is outside the room')

    def test_heights_above_the_ceiling(self):
        self.assert_fail('--speaker-height-m', '3', text='beyond the ceiling')
        self.assert_fail('--ear-height-m', '3', text='beyond the ceiling')

    def test_too_close_to_a_wall(self):
        self.assert_fail('--front-wall-clearance-m', '0.04', text='0.040 m from the front wall')

    def test_clearances_that_cross(self):
        self.assert_fail('--side-wall-clearance-m', '4', text='leave no space')

    def test_speakers_in_the_same_place(self):
        self.assert_fail('--speaker-spacing-m', '0.2', text='0.20 m apart')

    def test_seat_at_the_speaker_line(self):
        self.assert_fail('--listening-distance-m', '0.05', '--speaker-spacing-m', '0.5', text='0.25 m apart')

    def test_subwoofer_in_a_speaker(self):
        self.assert_fail('--sub-x-m', '1.3', '--sub-y-m', '0.7', '--sub-z-m', '1.1', text='left speaker and the subwoofer')

    def test_refusal_by_an_advisor_is_a_fail(self):
        original = planner.placement.evaluate_placement

        def refuse(*_, **__):
            raise placement_advisor.PlacementAdvisorError('no')
        planner.placement.evaluate_placement = refuse
        try:
            result = planner.plan_layout()
        finally:
            planner.placement.evaluate_placement = original
        self.assertEqual((result['status'], result['warnings']), ('FAIL', ['Refused by the advisor: no']))

    def test_fail_prints_text_and_exits_1(self):
        code, out, err = call('--sub-x-m', '9')
        self.assertEqual((code, err), (1, ''))
        self.assertIn('OVERALL STATUS: FAIL', out)
        self.assertIn('Problems:', out)


class Limits(Case):
    def test_minimum_wall_distance_is_possible(self):
        for name in ('front', 'left', 'right', 'side'):
            with self.subTest(name=name):
                self.assertEqual(data(f'--{name}-wall-clearance-m', '0.05')['status'], 'WARN')

    def test_seat_at_the_last_possible_place(self):
        self.assertEqual(data('--listening-distance-m', '5.35')['status'], 'WARN')
        self.assertEqual(data('--listening-distance-m', '5.36')['status'], 'FAIL')

    def test_limits_of_the_options(self):
        self.assertEqual(data('--crossover-hz', '40')['inputs']['crossover_hz'], 40)
        self.assertEqual(data('--crossover-hz', '200')['inputs']['crossover_hz'], 200)
        self.assertEqual(data('--sub-delay-ms', '20')['inputs']['sub_delay_ms'], 20)
        self.assertEqual(data('--toe-in-deg', '60')['inputs']['toe_in_deg'], 60)

    def test_largest_room(self):
        result = data('--length-m', '30', '--width-m', '30', '--height-m', '12', '--listening-distance-m', '29',
                      '--left-wall-clearance-m', '0.05', '--right-wall-clearance-m', '29')
        self.assertEqual(result['status'], 'WARN')

    def test_smallest_room(self):
        result = data('--length-m', '1.5', '--width-m', '1.5', '--height-m', '1.8', '--side-wall-clearance-m', '0.4',
                      '--front-wall-clearance-m', '0.3', '--listening-distance-m', '0.6')
        self.assertEqual(result['status'], 'WARN')


class InvalidInput(Case):
    NUMERIC = ('--length-m', '--width-m', '--height-m', '--speaker-spacing-m', '--listening-distance-m',
               '--front-wall-clearance-m', '--side-wall-clearance-m', '--left-wall-clearance-m',
               '--right-wall-clearance-m', '--ear-height-m', '--speaker-height-m', '--toe-in-deg', '--sub-x-m',
               '--sub-y-m', '--sub-z-m', '--crossover-hz', '--sub-delay-ms', '--seat-offset-m', '--workbench-height-m',
               '--left-wall-absorption', '--right-wall-absorption')

    def refuse_all(self, options, *values):
        for option in options:
            for value in values:
                with self.subTest(option=option, value=value):
                    self.assert_refused(f'{option}={value}', text=option)

    def test_nan(self):
        self.refuse_all(self.NUMERIC, 'nan', 'NaN')

    def test_infinities(self):
        self.refuse_all(self.NUMERIC, 'inf', '-inf', 'Infinity', '1e999')

    def test_not_numeric(self):
        self.refuse_all(self.NUMERIC, 'wide', '', '1,5', '0x10', '1_0')

    def test_negative(self):
        self.refuse_all([name for name in self.NUMERIC if name != '--seat-offset-m'], '-1')

    def test_zero(self):
        allowed = ('--toe-in-deg', '--sub-delay-ms', '--seat-offset-m', '--left-wall-absorption', '--right-wall-absorption')
        self.refuse_all([name for name in self.NUMERIC if name not in allowed], '0')

    def test_out_of_range(self):
        self.refuse_all(self.NUMERIC, '1000')

    def test_separate_minus_infinity(self):
        self.assert_refused('--length-m', '-inf')

    def test_unknown_option(self):
        self.assert_refused('--loud', text='--loud')

    def test_abbreviated_option(self):
        self.assert_refused('--len', '5')

    def test_unknown_preset(self):
        self.assert_refused('--preset', 'attic', text='attic')

    def test_missing_value(self):
        self.assert_refused('--width-m', text='expected one argument')

    def test_extra_argument_with_line_breaks_is_one_line(self):
        self.assert_refused('a\nb')

    def test_spacing_conflicts_with_clearances(self):
        self.assert_refused('--speaker-spacing-m', '4', '--side-wall-clearance-m', '1', text='conflicts')
        self.assert_refused('--speaker-spacing-m', '4', '--left-wall-clearance-m', '1', '--right-wall-clearance-m', '2',
                            text='conflicts')

    def test_side_clearance_conflicts_with_left_or_right(self):
        for side in ('left', 'right'):
            self.assert_refused('--side-wall-clearance-m', '1', f'--{side}-wall-clearance-m', '1', text='do not combine')

    def test_no_sub_conflicts_with_subwoofer_options(self):
        for option in ('--sub-x-m', '--sub-delay-ms', '--crossover-hz'):
            value = '80' if option == '--crossover-hz' else '1'
            self.assert_refused('--no-sub', option, value, text='--no-sub')


class Output(Case):
    def test_json_keys(self):
        for args in ((), ('--sub-x-m', '9')):
            result = data(*args)
            self.assertLessEqual({'status', 'preset', 'inputs', 'geometry', 'placement', 'early_reflections',
                                  'stereo_symmetry', 'sub_alignment', 'checks', 'warnings'}, set(result))
            self.assertIs(result['applied'], False)
            self.assertIs(result['live_sound_changed'], False)

    def test_text_has_the_status(self):
        for preset in PRESETS:
            status = data('--preset', preset)['status']
            self.assertIn(f'OVERALL STATUS: {status}\n', call('--preset', preset)[1])

    def test_text_lines_are_short(self):
        for preset in PRESETS:
            for line in call('--preset', preset, '--optimize')[1].splitlines():
                self.assertLessEqual(len(line), planner.WIDTH)

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for text in (*PRESETS, *InvalidInput.NUMERIC, 'exit status'):
            self.assertIn(text, out)


class CommandLine(Case):
    def test_from_the_repository_and_another_directory(self):
        first = run('--preset', SWEET, '--json')
        with tempfile.TemporaryDirectory() as other:
            second = run('--preset', SWEET, '--json', cwd=other)
            self.assertEqual(list(Path(other).iterdir()), [])
        self.assertEqual((first.returncode, first.stderr), (0, ''))
        self.assertEqual((first.returncode, first.stdout, first.stderr), (second.returncode, second.stdout, second.stderr))
        self.assertEqual(first.stdout, call('--preset', SWEET, '--json')[1])

    def test_warn_exits_0(self):
        result = run('--preset', CORNER)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('OVERALL STATUS: WARN', result.stdout)

    def test_fail_exits_1(self):
        result = run('--speaker-spacing-m', '7')
        self.assertEqual((result.returncode, result.stderr), (1, ''))

    def test_invalid_input_exits_2(self):
        result = run('--length-m', 'nan')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertRegex(result.stderr, r'\Aerror: [^\n]+\n\Z')


if __name__ == '__main__':
    unittest.main()
