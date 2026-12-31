#!/usr/bin/env python3
"""Tests of plan_room_coverage.py. Standard library only.

  python3 -m unittest discover -s examples/room-coverage -p 'test_*.py' -v

What the script prints is compared with what the coverage advisor returns for a layout that is changed here, by hand.
All values are made up.
"""
import ast
import contextlib
import copy
import functools
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'room-coverage' / 'plan_room_coverage.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_config  # noqa: E402
from garage_audio import coverage_advisor as advisor  # noqa: E402

EXPECTED = {
    'two-bay-bench-pair': 'PASS', 'one-bay-single-speaker': 'PASS', 'three-bay-delayed-fill': 'PASS',
    'three-bay-undelayed-fill': 'WARN', 'one-bay-bare-drywall': 'WARN', 'wide-spacing-center-gap': 'WARN',
    'narrow-horn-misses-bench': 'FAIL', 'ceiling-wide-range-falloff': 'FAIL',
    'bookshelf-pair-straight-ahead': 'FAIL', 'head-height-over-bench': 'FAIL'}
PAIR, SINGLE, DELAYED, UNDELAYED, DRYWALL, WIDE, NARROW, CEILING, BOOKSHELF, HEAD = EXPECTED
ERROR = r'\Aerror: [^\n]+\n\Z'
SPEAKER = ('name=Shelf,type=piston,x=3,y=0.3,z=2.4,azimuth=90,elevation=-25,woofer=130,tweeter=25,crossover=2500')
HORN = 'name=Horn,type=horn,x=3,y=0.3,z=2.4,azimuth=90,elevation=-25,horizontal=90,vertical=60,di=8'
ZONE = 'name=Bench,x=3,y=3,ear=1.6,primary=true'
SPEAKER_VALUE = {'name': 'Shelf', 'type': 'piston', 'x_m': 3.0, 'y_m': 0.3, 'z_m': 2.4, 'azimuth_deg': 90.0,
                 'elevation_deg': -25.0, 'woofer_diameter_mm': 130.0, 'tweeter_diameter_mm': 25.0,
                 'crossover_hz': 2500.0}
ZONE_VALUE = {'name': 'Bench', 'x_m': 3.0, 'y_m': 3.0, 'ear_height_m': 1.6, 'primary': True}
ROOM = ('--length-m', '6', '--width-m', '4', '--height-m', '2.6', '--rt60-s', '0.5')
ROOM_VALUE = {'length_m': 6.0, 'width_m': 4.0, 'height_m': 2.6, 'rt60_s': 0.5}
OWN = (*ROOM, '--speaker', SPEAKER, '--zone', ZONE)

spec = importlib.util.spec_from_file_location('plan_room_coverage', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT, **more):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120, **more)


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


def strict_json(text):
    return json.loads(text, parse_constant=refuse_constant)


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = strict_json(out)
    if code != (result['status'] == 'FAIL') or code != result['exit_code']:
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def text(*args):
    code, out, err = call(*args)
    if err or code not in (0, 1):
        raise AssertionError((code, err))
    return out


def words(value):
    return ' '.join(value.split())


def layout(preset):
    """The payload of a preset, to change by hand."""
    return copy.deepcopy({name: planner.PRESETS[preset][name] for name in ('room', 'speakers', 'zones')})


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


def every_key(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from every_key(item)
    elif isinstance(value, list):
        for item in value:
            yield from every_key(item)


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, message=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(message, err)

    def assert_plan(self, result, payload, **grid):
        """The plan has exactly the reports that the advisor gives for this payload."""
        self.assertEqual(result['evaluation'], advisor.evaluate_coverage(payload))
        self.assertEqual(result['map'], advisor.build_coverage_map({**payload, **grid}))
        self.assertTrue(all(item['confirmed'] for item in result['audits'].values()))


class Presets(Case):
    def assert_preset(self, name, evaluation, floor):
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status']), (name, EXPECTED[name]))
        self.assertEqual(result['exit_code'], int(EXPECTED[name] == 'FAIL'))
        self.assertEqual(result['status_parts'], {'evaluation': evaluation, 'map': floor, 'audits': 'PASS'})
        return result

    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), tuple(EXPECTED))

    def test_every_status_is_covered(self):
        found = [data('--preset', name)['status'] for name in EXPECTED]
        self.assertGreaterEqual(found.count('PASS'), 1)
        self.assertGreaterEqual(found.count('WARN'), 2)
        self.assertGreaterEqual(found.count('FAIL'), 2)

    def test_pair_passes_without_suggestions(self):
        result = self.assert_preset(PAIR, 'PASS', 'PASS')
        self.assertEqual(result['evaluation']['adjustments'], [])
        self.assertNotIn('suggestions', result['audits'])

    def test_single_speaker_passes(self):
        result = self.assert_preset(SINGLE, 'PASS', 'PASS')
        self.assertEqual(result['evaluation']['zones'][0]['interference'], [])

    def test_delayed_fill_passes_as_aligned(self):
        result = self.assert_preset(DELAYED, 'PASS', 'PASS')
        self.assertEqual([row['status'] for row in result['evaluation']['zones'][1]['interference']], ['aligned'])

    def test_every_delay_can_be_stored(self):
        low, high = audio_config.ALIGNMENT_LIMITS['delay_ms']
        self.assertEqual(planner.MAX_STORED_DELAY_MS, high)
        for name, preset in planner.PRESETS.items():
            for speaker in preset['speakers']:
                self.assertTrue(low <= speaker.get('delay_ms', 0) <= high, (name, speaker['name']))
        self.assertEqual(planner.PRESETS[DELAYED]['speakers'][1]['delay_ms'], 20)
        self.assertIn('delayed by 20 ms', planner.PRESETS[DELAYED]['description'])

    def test_undelayed_fill_warns_for_the_comb(self):
        result = self.assert_preset(UNDELAYED, 'WARN', 'PASS')
        self.assertEqual([row['status'] for row in result['evaluation']['zones'][1]['interference']], ['comb'])
        self.assertIsNotNone(result['evaluation']['adjustments'][0]['delay_fill_ms'])
        self.assertEqual(result['evaluation']['projected']['verdict'], 'pass')

    def test_drywall_warns_for_the_room_only(self):
        result = self.assert_preset(DRYWALL, 'WARN', 'PASS')
        self.assertEqual([name for name, status in statuses(result['evaluation']).items() if status != 'pass'],
                         ['intelligibility'])

    def test_wide_spacing_warns_for_the_map_only(self):
        result = self.assert_preset(WIDE, 'PASS', 'WARN')
        self.assertEqual(statuses(result['map'])['dead_spots'], 'warn')

    def test_wide_spacing_has_the_dead_zone_in_the_center(self):
        cells = {(cell['row'], cell['column']): cell['spot'] for cell in data('--preset', WIDE)['map']['cells']}
        for row in range(5):
            self.assertEqual((cells[row, 4], cells[row, 5]), ('dead', 'dead'))

    def test_narrow_horn_fails_for_the_treble(self):
        result = self.assert_preset(NARROW, 'FAIL', 'WARN')
        self.assertEqual(statuses(result['evaluation'])['hf_coverage'], 'fail')
        self.assertLess(result['evaluation']['zones'][0]['hf_drop_4khz_db'], advisor.HF_FAIL_DB)

    def test_ceiling_fails_at_the_bench_and_not_below_the_speaker(self):
        bench, car = self.assert_preset(CEILING, 'FAIL', 'WARN')['evaluation']['zones']
        self.assertLess(bench['hf_drop_4khz_db'], advisor.HF_FAIL_DB)
        self.assertGreater(car['hf_drop_4khz_db'], advisor.HF_WARN_DB)

    def test_bookshelf_pair_fails_for_severe_combing(self):
        result = self.assert_preset(BOOKSHELF, 'FAIL', 'WARN')
        self.assertEqual(statuses(result['evaluation'])['interference'], 'fail')

    def test_head_height_fails_for_the_mounting(self):
        result = self.assert_preset(HEAD, 'FAIL', 'FAIL')
        self.assertEqual(statuses(result['evaluation'])['mounting'], 'fail')
        self.assertEqual(result['evaluation']['adjustments'][0]['mounting_height_m'], advisor.HEAD_CLEARANCE_M)

    def test_text_and_json_agree(self):
        for name, status in EXPECTED.items():
            code, out, _ = call('--preset', name)
            self.assertEqual(code, int(status == 'FAIL'))
            self.assertIn(f'\nOVERALL STATUS: {status} (', out)

    def test_descriptions_state_a_lesson(self):
        texts = [preset['description'] for preset in planner.PRESETS.values()]
        self.assertEqual(len(set(texts)), len(EXPECTED))
        self.assertTrue(all(len(item) > 60 and '\n' not in item for item in texts))

    def test_presets_are_not_changed_by_a_plan(self):
        before = copy.deepcopy(planner.PRESETS)
        planner.build_plan(PAIR, {'toe_in': {'Left': 5.0}, 'level': {'Left': -3.0}, 'length_m': 7.0})
        self.assertEqual(planner.PRESETS, before)


class Listing(Case):
    def test_text(self):
        out = text('--list-presets')
        for name, status in EXPECTED.items():
            self.assertRegex(out, rf'(?m)^  {name} +{status}  {re.escape(planner.PRESETS[name]["description"])}$')

    def test_text_says_illustrative(self):
        self.assertIn('illustrative', text('--list-presets').splitlines()[0])

    def test_one_line_for_each(self):
        self.assertEqual(len(text('--list-presets').splitlines()), 1 + len(EXPECTED))

    def test_exit_status_is_0_although_presets_fail(self):
        self.assertEqual(call('--list-presets')[0], 0)

    def test_json(self):
        result = strict_json(text('--list-presets', '--json'))
        self.assertEqual({item['preset']: item['status'] for item in result['presets']}, EXPECTED)
        self.assertEqual((result['schema_version'], result['illustrative_values']), (1, True))

    def test_json_inputs_can_be_evaluated(self):
        for item in strict_json(text('--list-presets', '--format', 'json'))['presets']:
            self.assertEqual(item['inputs'], data('--preset', item['preset'])['inputs'])

    def test_refuses_layout_options(self):
        self.assert_refused('--list-presets', '--grid-x', '5', message='--grid-x: cannot be combined')

    def test_refuses_a_preset(self):
        self.assert_refused('--list-presets', '--preset', PAIR, message='not allowed with')


class All(Case):
    def test_json_has_every_plan(self):
        result = data('--all')
        self.assertEqual(result['plans'], [data('--preset', name) for name in EXPECTED])

    def test_worst_status_decides(self):
        self.assertEqual(call('--all')[0], 1)
        self.assertTrue(text('--all').endswith('\nWORST STATUS: FAIL\n'))

    def test_text_lists_every_status(self):
        for name, status in EXPECTED.items():
            self.assertIn(f'\n  [{status}] {name}\n', text('--all'))

    def test_exit_status_without_a_failure(self):
        for names, status in (((PAIR, SINGLE), 'PASS'), ((PAIR, WIDE), 'WARN')):
            with mock.patch.object(planner, 'PRESETS', {name: planner.PRESETS[name] for name in names}):
                result = planner.build_all()
            self.assertEqual((result['status'], result['exit_code']), (status, 0))

    def test_refuses_layout_options(self):
        self.assert_refused('--all', '--toe-in', 'Left=3', message='--toe-in: cannot be combined with --all')

    def test_refuses_a_preset(self):
        self.assert_refused('--all', '--preset', PAIR, message='not allowed with')


class Json(Case):
    def test_keys(self):
        self.assertEqual(list(data('--preset', PAIR)), [
            'schema_version', 'kind', 'read_only', 'applied', 'live_sound_changed', 'preset', 'description', 'status',
            'exit_code', 'status_rule', 'status_parts', 'overrides', 'inputs', 'evaluation', 'map', 'audits', 'derived',
            'notes', 'safety_note'])

    def test_schema_version(self):
        self.assertEqual(data('--preset', PAIR)['schema_version'], 1)

    def test_reports_are_those_of_the_advisor_for_the_inputs(self):
        for name in EXPECTED:
            with self.subTest(name):
                result = data('--preset', name)
                self.assertEqual(result['evaluation'], advisor.evaluate_coverage(result['inputs']['evaluate']))
                self.assertEqual(result['map'], advisor.build_coverage_map(result['inputs']['map']))

    def test_inputs_are_those_of_the_preset(self):
        for name in EXPECTED:
            with self.subTest(name):
                inputs = data('--preset', name)['inputs']
                self.assertEqual(inputs['evaluate'], layout(name))
                self.assertEqual(inputs['map'], {**layout(name), 'grid_x': 10, 'grid_y': 10, 'listener_height_m': 1.2})

    def test_round_trip(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(json.loads(json.dumps(result)), result)
            self.assertEqual(planner.build_plan(name), result)

    def test_json_and_format_json_are_the_same(self):
        expected = call('--preset', PAIR, '--json')
        self.assertEqual(call('--preset', PAIR, '--format', 'json'), expected)
        self.assertEqual(call('--preset', PAIR, '--format', 'json', '--json'), expected)

    def test_format_table_is_the_default(self):
        self.assertEqual(call('--preset', PAIR, '--format', 'table'), call('--preset', PAIR))

    def test_json_with_format_table_is_refused(self):
        self.assertEqual(call('--preset', PAIR, '--json', '--format', 'table'),
                         (2, '', 'error: --json: does not go with --format table\n'))

    def test_derived_spreads(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for field in ('direct', 'spl'):
                values = [zone[f'{field}_db'] for zone in result['evaluation']['zones']]
                self.assertAlmostEqual(result['derived'][f'zone_{field}_spread_db']['value'], max(values) - min(values))

    def test_derived_figures_are_explained(self):
        derived = data('--preset', PAIR)['derived']
        self.assertEqual(set(derived), {'status', 'zone_direct_spread_db', 'zone_spl_spread_db', 'turned_speakers'})
        for name, item in derived.items():
            self.assertEqual(set(item), {'value', 'how'})
            self.assertTrue(item['how'])
            self.assertIn(name.split('_db')[0], planner.__doc__)

    def test_notes_say_relative_and_illustrative(self):
        notes = ' '.join(data('--preset', PAIR)['notes'])
        self.assertIn('Levels are relative', notes)
        self.assertIn('illustrative', notes)


class Audits(Case):
    def test_every_preset_is_confirmed(self):
        for name in EXPECTED:
            result = data('--preset', name)
            expected = ['evaluation', 'map_layout'] + ['suggestions'] * bool(result['evaluation']['adjustments'])
            self.assertEqual(list(result['audits']), expected)
            self.assertTrue(all(item['confirmed'] for item in result['audits'].values()))

    def test_evaluation_audit_is_that_of_the_whole_result(self):
        result = data('--preset', NARROW)
        self.assertEqual(result['audits']['evaluation']['report'], advisor.audit_coverage_plan(result['evaluation']))

    def test_suggestions_are_judged_with_the_projected_verdict(self):
        result = data('--preset', NARROW)
        report = advisor.audit_coverage_plan({**layout(NARROW), 'adjustments': result['evaluation']['adjustments']})
        self.assertEqual(report['evaluation_verdict'], result['evaluation']['projected']['verdict'])
        self.assertEqual(result['audits']['suggestions']['report']['evaluation_verdict'], report['evaluation_verdict'])

    def test_a_changed_result_is_not_confirmed(self):
        evaluation = advisor.evaluate_coverage(layout(PAIR))
        for name, value in (('verdict', 'warn'), ('adjustments', [{'speaker': 'Left'}])):
            self.assertFalse(planner.audited({**evaluation, name: value}, 'pass')['confirmed'])
        evaluation['zones'][0]['spl_db'] += 1
        self.assertFalse(planner.audited(evaluation, 'pass')['confirmed'])

    def test_another_verdict_is_not_confirmed(self):
        self.assertFalse(planner.audited(advisor.evaluate_coverage(layout(PAIR)), 'warn')['confirmed'])

    def test_a_plan_without_a_claim_is_not_confirmed(self):
        self.assertFalse(planner.audited(layout(PAIR), 'pass')['confirmed'])

    def assert_unconfirmed(self, function, change, *names):
        def changed(payload, original=getattr(advisor, function)):
            report = original(payload)
            change(report)
            return report
        with mock.patch.object(advisor, function, changed):
            result = planner.build_plan(PAIR)
        self.assertEqual((result['status'], result['exit_code'], result['status_parts']['audits']), ('FAIL', 1, 'FAIL'))
        self.assertEqual([name for name, item in result['audits'].items() if not item['confirmed']], list(names))
        self.assertIn('NOT confirmed', planner.render_text(result))

    def test_an_unconfirmed_evaluation_is_a_failure(self):
        self.assert_unconfirmed('evaluate_coverage', lambda report: report['zones'][0].update(direct_db=0.0),
                                'evaluation')

    def test_a_map_of_another_layout_is_a_failure(self):
        self.assert_unconfirmed('build_coverage_map', lambda report: report['inputs']['room'].update(length_m=9.0),
                                'map_layout')

    def test_an_audit_that_cannot_read_the_plan_is_a_failure(self):
        broken = advisor.audit_coverage_plan({})
        with mock.patch.object(advisor, 'audit_coverage_plan', return_value=broken):
            self.assertEqual(planner.build_plan(PAIR)['status'], 'FAIL')


class StatusRule(Case):
    def test_worst(self):
        self.assertEqual(planner.worst(['PASS', 'WARN', 'PASS']), 'WARN')
        self.assertEqual(planner.worst(['FAIL', 'WARN']), 'FAIL')
        self.assertEqual(planner.worst(['PASS']), 'PASS')

    def test_status_is_the_worst_part(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['status'], planner.worst(result['status_parts'].values()))
            self.assertEqual(result['status_parts']['evaluation'], result['evaluation']['verdict'].upper())
            self.assertEqual(result['status_parts']['map'], result['map']['verdict'].upper())

    def test_rule_is_in_the_output(self):
        self.assertEqual(data('--preset', PAIR)['status_rule'], planner.STATUS_RULE)


class RoomOptions(Case):
    def test_each_size(self):
        for option, value in (('length_m', 8.0), ('width_m', 6.5), ('height_m', 3.2)):
            with self.subTest(option):
                payload = layout(PAIR)
                payload['room'][option] = value
                self.assert_plan(data('--preset', PAIR, '--' + option.replace('_', '-'), str(value)), payload)

    def test_surface_class(self):
        for name in advisor.SURFACE_CLASSES:
            payload = layout(PAIR)
            payload['room']['surface_class'] = name
            self.assert_plan(data('--preset', PAIR, '--surface-class', name), payload)

    def test_rt60_replaces_the_surface_class(self):
        payload = layout(PAIR)
        del payload['room']['surface_class']
        payload['room']['rt60_s'] = 0.6
        self.assert_plan(data('--preset', PAIR, '--rt60-s', '0.6'), payload)

    def test_surface_class_replaces_an_rt60(self):
        preset = copy.deepcopy(planner.PRESETS[PAIR])
        preset['room'] = dict(ROOM_VALUE, length_m=6.5, width_m=6.0, height_m=2.8)
        with mock.patch.dict(planner.PRESETS, {PAIR: preset}):
            result = planner.build_plan(PAIR, {'surface_class': 'treated'})
        self.assertEqual(result['inputs']['evaluate']['room'],
                         {'length_m': 6.5, 'width_m': 6.0, 'height_m': 2.8, 'surface_class': 'treated'})

    def test_both_are_refused(self):
        self.assert_refused('--preset', PAIR, '--rt60-s', '0.6', '--surface-class', 'treated',
                            message='give either rt60_s or surface_class')

    def test_a_smaller_room_can_exclude_a_speaker(self):
        self.assert_refused('--preset', PAIR, '--width-m', '4', message='speakers[1].y_m: is outside the room')

    def test_treatment_repairs_the_drywall_room(self):
        self.assertEqual(data('--preset', DRYWALL, '--surface-class', 'furnished')['status'], 'PASS')


class Grid(Case):
    def test_grid(self):
        result = data('--preset', PAIR, '--grid-x', '4', '--grid-y', '7')
        self.assert_plan(result, layout(PAIR), grid_x=4, grid_y=7)
        self.assertEqual(len(result['map']['cells']), 28)

    def test_listener_height(self):
        result = data('--preset', PAIR, '--listener-height-m', '1.6')
        self.assert_plan(result, layout(PAIR), listener_height_m=1.6)
        self.assertEqual(result['evaluation'], data('--preset', PAIR)['evaluation'])

    def test_limits(self):
        for value in ('2', '20'):
            self.assertEqual(data('--preset', PAIR, '--grid-x', value, '--grid-y', value)['map']['grid']['columns'],
                             int(value))
        for value in ('1', '21', '0', '-3'):
            self.assert_refused('--preset', PAIR, '--grid-x', value, message='grid_x: must be a whole number')
            self.assert_refused('--preset', PAIR, '--grid-y', value, message='grid_y: must be a whole number')

    def test_not_whole(self):
        for value in ('5.5', 'ten', '1e1', '', '9' * 5000):
            self.assert_refused('--preset', PAIR, '--grid-x', value, message='is not a whole number')

    def test_listener_height_limits(self):
        for value in ('0.2', '2.79'):
            self.assertEqual(call('--preset', PAIR, '--listener-height-m', value)[2], '')
        for value in ('0.19', '2.8', '3.01'):
            self.assert_refused('--preset', PAIR, '--listener-height-m', value, message='listener_height_m')

    def test_the_drawing_is_that_of_the_advisor(self):
        report = data('--preset', PAIR, '--grid-x', '6', '--grid-y', '4')['map']
        out = text('--preset', PAIR, '--grid-x', '6', '--grid-y', '4')
        for line in advisor.format_report('map', report).split('\nVerdict:')[0].split('\n'):
            self.assertIn(f'\n  {line}\n', out)


class Turning(Case):
    def test_toe_in_is_added_to_the_azimuth(self):
        for degrees in (15.0, -15.0):
            payload = layout(PAIR)
            payload['speakers'][0]['azimuth_deg'] += degrees
            self.assert_plan(data('--preset', PAIR, '--toe-in', f'Left={degrees}'), payload)

    def test_down_tilt_is_subtracted_from_the_elevation(self):
        for degrees in (10.0, -10.0):
            payload = layout(PAIR)
            payload['speakers'][1]['elevation_deg'] -= degrees
            self.assert_plan(data('--preset', PAIR, '--down-tilt', f'Right={degrees}'), payload)

    def test_positive_tilt_looks_further_down(self):
        result = data('--preset', BOOKSHELF, '--down-tilt', 'Left=12')
        self.assertEqual(result['inputs']['evaluate']['speakers'][0]['elevation_deg'], -12)

    def test_both_and_several_speakers(self):
        payload = layout(BOOKSHELF)
        payload['speakers'][0].update(azimuth_deg=36, elevation_deg=-12.5)
        payload['speakers'][1].update(azimuth_deg=-47.5)
        result = data('--preset', BOOKSHELF, '--toe-in', 'Left=36', '--toe-in', 'Right=-47.5', '--down-tilt',
                      'Left=12.5')
        self.assert_plan(result, payload)

    def test_the_audit_confirms_the_turn(self):
        result = data('--preset', PAIR, '--toe-in', 'Left=7.3', '--down-tilt', 'Right=-4.1')
        self.assertTrue(result['audits']['turned']['confirmed'])
        direct = advisor.audit_coverage_plan({**layout(PAIR), 'claimed': result['evaluation'], 'adjustments': [
            {'speaker': 'Left', 'toe_in_delta_deg': 7.3}, {'speaker': 'Right', 'downward_tilt_delta_deg': -4.1}]})
        self.assertEqual(statuses(direct)['claims'], 'pass')

    def test_the_audit_refutes_a_wrong_sign(self):
        wrong = data('--preset', PAIR, '--toe-in', 'Left=-7')['evaluation']
        plan = {**layout(PAIR), 'claimed': wrong, 'adjustments': [{'speaker': 'Left', 'toe_in_delta_deg': 7}]}
        self.assertFalse(planner.audited(plan, wrong['verdict'])['confirmed'])

    def test_wraps_at_180_degrees(self):
        self.assertEqual(data('--preset', PAIR, '--toe-in', 'Left=170')['inputs']['evaluate']['speakers'][0][
            'azimuth_deg'], -170)
        self.assertEqual(data('--preset', PAIR, '--toe-in', 'Right=-170')['inputs']['evaluate']['speakers'][1][
            'azimuth_deg'], 170)

    def test_limits_of_the_turn(self):
        for value in ('180', '-180'):
            self.assertTrue(data('--preset', PAIR, '--toe-in', f'Left={value}')['audits']['turned']['confirmed'])
        for value in ('180.001', '-180.001', '1e300'):
            self.assert_refused('--preset', PAIR, '--toe-in', f'Left={value}',
                                message='--toe-in or --down-tilt of Left')

    def test_limits_of_the_tilt(self):
        result = data('--preset', PAIR, '--down-tilt', 'Left=70')
        self.assertEqual(result['inputs']['evaluate']['speakers'][0]['elevation_deg'], -90)
        self.assertEqual(data('--preset', PAIR, '--down-tilt', 'Left=-110')['inputs']['evaluate']['speakers'][0][
            'elevation_deg'], 90)
        self.assert_refused('--preset', PAIR, '--down-tilt', 'Left=70.2', message='past the vertical')
        self.assert_refused('--preset', PAIR, '--down-tilt', 'Left=-110.2', message='past the vertical')

    def test_rounding_past_the_vertical_is_treated_as_by_the_advisor(self):
        result = data('--preset', PAIR, '--down-tilt', 'Left=70.05')
        self.assertEqual(result['inputs']['evaluate']['speakers'][0]['elevation_deg'], -90)
        self.assertTrue(result['audits']['turned']['confirmed'])

    def test_no_turn(self):
        result = data('--preset', PAIR, '--toe-in', 'Left=0')
        self.assertEqual(result['evaluation'], data('--preset', PAIR)['evaluation'])

    def test_derived_section_lists_the_turn(self):
        result = data('--preset', PAIR, '--toe-in', 'Left=5')
        self.assertEqual(result['derived']['turned_speakers']['value'], [
            {'speaker': 'Left', 'toe_in_delta_deg': 5.0, 'before': {'azimuth_deg': 20, 'elevation_deg': -20},
             'after': {'azimuth_deg': 25.0, 'elevation_deg': -20.0}}])

    def test_turning_the_horn_repairs_the_bench(self):
        result = data('--preset', NARROW, '--toe-in', 'Horn=-55')
        self.assertEqual((result['status'], result['status_parts']['evaluation']), ('WARN', 'PASS'))

    def test_the_suggestions_can_be_typed_as_options(self):
        for name in (NARROW, BOOKSHELF, HEAD, UNDELAYED, CEILING):
            with self.subTest(name):
                evaluation, args = data('--preset', name)['evaluation'], []
                for item in evaluation['adjustments']:
                    for field, option in (('toe_in_delta_deg', '--toe-in'), ('downward_tilt_delta_deg', '--down-tilt'),
                                          ('mounting_height_m', '--mount-height'), ('delay_fill_ms', '--delay')):
                        if item[field] is not None:
                            args += [option, f"{item['speaker']}={item[field]}"]
                self.assertTrue(args)
                self.assertEqual(data('--preset', name, *args)['evaluation']['verdict'],
                                 evaluation['projected']['verdict'])

    def test_unknown_speaker(self):
        for option in ('--toe-in', '--down-tilt'):
            self.assert_refused('--preset', PAIR, option, 'left=5',
                                message=f"{option}: there is no speaker named 'left'")


class SpeakerValues(Case):
    def test_each_value(self):
        for option, field, value in (('--level', 'level_db', -6.0), ('--delay', 'delay_ms', 12.5),
                                     ('--mount-height', 'z_m', 2.3)):
            with self.subTest(option):
                payload = layout(PAIR)
                payload['speakers'][1][field] = value
                self.assert_plan(data('--preset', PAIR, option, f'Right={value}'), payload)

    def test_ear_height(self):
        payload = layout(PAIR)
        payload['zones'][1]['ear_height_m'] = 1.2
        self.assert_plan(data('--preset', PAIR, '--ear-height', 'Car hood=1.2'), payload)

    def test_the_delay_repairs_the_fill(self):
        self.assertEqual(data('--preset', UNDELAYED, '--delay', 'Fill=20')['evaluation'],
                         data('--preset', DELAYED)['evaluation'])

    def test_a_value_replaces_that_of_the_preset(self):
        self.assertEqual(data('--preset', DELAYED, '--delay', 'Fill=0')['evaluation']['verdict'], 'warn')

    def test_limits(self):
        for option, good, bad in (('--level', ('-40', '0', '-0.0'), ('-40.1', '0.1', '6')),
                                  ('--delay', ('0', '50'), ('-0.1', '50.1')),
                                  ('--mount-height', ('0.01', '2.79'), ('0', '-1', '2.8', '50.1'))):
            for value in good:
                self.assertEqual(call('--preset', PAIR, option, f'Left={value}')[2], '', (option, value))
            for value in bad:
                self.assert_refused('--preset', PAIR, option, f'Left={value}', message='speakers[0].')

    def test_a_boost_is_refused(self):
        self.assert_refused('--preset', PAIR, '--level', 'Left=3', message='a boost is refused')

    def test_mounting_clearances_come_from_the_advisor(self):
        for value, status in (('2.7', 'pass'), ('2.71', 'fail'), ('0.45', 'pass'), ('0.44', 'warn'), ('0.14', 'fail')):
            result = data('--preset', PAIR, '--mount-height', f'Left={value}')
            self.assertEqual(statuses(result['evaluation'])['mounting'], status, value)

    def test_unknown_names(self):
        for option in ('--level', '--delay', '--mount-height'):
            self.assert_refused('--preset', PAIR, option, 'Middle=0', message="there is no speaker named 'Middle'")
        self.assert_refused('--preset', PAIR, '--ear-height', 'Left=1.6', message="there is no zone named 'Left'")

    def test_a_name_given_twice(self):
        for option in ('--level', '--delay', '--mount-height', '--toe-in', '--down-tilt'):
            self.assert_refused('--preset', PAIR, option, 'Left=0', option, 'Left =1',
                                message=f"{option}: 'Left' is given twice")
        self.assert_refused('--preset', PAIR, '--ear-height', 'Workbench=1', '--ear-height', 'Workbench=1',
                            message='is given twice')

    def test_malformed(self):
        for value in ('Left', '=3', 'Left=', 'Left=x', 'Left=nan', 'Left=inf', 'Left=1e999', 'Left=1,5', ' =1', ''):
            for option in ('--level', '--toe-in', '--ear-height'):
                self.assert_refused('--preset', PAIR, option, value, message=f'argument {option}: ')

    def test_a_name_with_an_equals_sign(self):
        result = data(*ROOM, '--speaker', json.dumps({**SPEAKER_VALUE, 'name': 'A=B, C'}), '--zone', ZONE, '--level',
                      'A=B, C=-3')
        self.assertEqual(result['inputs']['evaluate']['speakers'][0]['level_db'], -3)


class StoredDelay(Case):
    LIMIT = 'Garage Audio stores at most 20 ms of alignment delay per speaker'
    LONG = ('--length-m', '20', '--width-m', '6', '--height-m', '3', '--surface-class', 'treated', '--speaker',
            'name=Main,type=piston,x=0.3,y=3,z=2.6,azimuth=0,elevation=-12,woofer=130,tweeter=25,crossover=2500',
            '--speaker', 'name=Fill,type=piston,x=10,y=3,z=2.6,azimuth=0,elevation=-20,woofer=130,tweeter=25,'
            'crossover=2500,level=-8', '--zone', 'name=Far,x=12.2,y=3,ear=1.6,primary=true')

    def notes(self, *args):
        found = [note for note in data(*args)['notes'] if self.LIMIT in note]
        self.assertEqual(self.LIMIT in words(text(*args)), bool(found))
        return found

    def test_a_stated_delay(self):
        note, = self.notes('--preset', DELAYED, '--delay', 'Fill=24')
        self.assertIn('Delays above 20 ms require an external processor or a separate player zone.', note)
        self.assertIn('Fill 24 ms (stated)', note)
        self.assertEqual(data('--preset', DELAYED, '--delay', 'Fill=24')['status'], 'PASS')

    def test_a_suggested_delay(self):
        suggested = [item['delay_fill_ms'] for item in data(*self.LONG)['evaluation']['adjustments']
                     if item['speaker'] == 'Fill']
        self.assertGreater(suggested[0], 20)
        note, = self.notes(*self.LONG)
        self.assertIn(f'Fill {suggested[0]:g} ms (suggested)', note)

    def test_no_note_up_to_the_limit(self):
        for name in EXPECTED:
            self.assertEqual(self.notes('--preset', name), [], name)
        self.assertEqual(len(self.notes('--preset', DELAYED, '--delay', 'Fill=20.01')), 1)


class OwnLayout(Case):
    def test_options_alone(self):
        result = data(*OWN)
        self.assertEqual(result['inputs']['evaluate'],
                         {'room': ROOM_VALUE, 'speakers': [SPEAKER_VALUE], 'zones': [ZONE_VALUE]})
        self.assert_plan(result, result['inputs']['evaluate'])
        self.assertIsNone(result['preset'])
        self.assertIsNone(result['description'])

    def test_no_illustrative_note_without_a_preset(self):
        self.assertNotIn('illustrative', call(*OWN)[1])

    def test_horn(self):
        speaker = data(*ROOM, '--speaker', HORN, '--zone', ZONE)['inputs']['evaluate']['speakers'][0]
        self.assertEqual(speaker, {
            'name': 'Horn', 'type': 'horn', 'x_m': 3, 'y_m': 0.3, 'z_m': 2.4, 'azimuth_deg': 90, 'elevation_deg': -25,
            'horizontal_deg': 90, 'vertical_deg': 60, 'di_db': 8})

    def test_every_short_key(self):
        spec_text = HORN.replace('di=8', 'q=6,pattern=800,level=-2,delay=3')
        speaker = data(*ROOM, '--speaker', spec_text, '--zone', ZONE)['inputs']['evaluate']['speakers'][0]
        self.assertEqual([speaker[name] for name in ('q', 'pattern_control_hz', 'level_db', 'delay_ms')],
                         [6, 800, -2, 3])

    def test_field_names_of_the_advisor(self):
        expected = data(*OWN)
        full = ','.join(f"{name}={'true' if value is True else value}" for name, value in SPEAKER_VALUE.items())
        zone = ','.join(f"{name}={'true' if value is True else value}" for name, value in ZONE_VALUE.items())
        self.assertEqual(data(*ROOM, '--speaker', full, '--zone', zone), expected)

    def test_json_spec(self):
        self.assertEqual(data(*ROOM, '--speaker', json.dumps(SPEAKER_VALUE), '--zone', json.dumps(ZONE_VALUE)),
                         data(*OWN))

    def test_json_spec_with_short_keys(self):
        zone = '{"name": "Bench", "x": 3.0, "y": 3.0, "ear": 1.6, "primary": true}'
        self.assertEqual(data(*ROOM, '--speaker', SPEAKER, '--zone', zone), data(*OWN))

    def test_spaces_in_a_spec(self):
        self.assertEqual(data(*ROOM, '--speaker', SPEAKER.replace(',', ' , ').replace('=', ' = '), '--zone', ZONE),
                         data(*OWN))

    def test_without_a_surface_the_advisor_warns(self):
        result = data(*ROOM[:6], '--speaker', SPEAKER, '--zone', ZONE)
        self.assertEqual(statuses(result['evaluation'])['room_acoustics'], 'warn')
        self.assertIn('bare concrete assumed', text(*ROOM[:6], '--speaker', SPEAKER, '--zone', ZONE))

    def test_nothing_given(self):
        self.assert_refused(message='the layout is not complete: give --preset NAME or --length-m')

    def test_each_missing_part(self):
        for index, name in ((0, '--length-m'), (2, '--width-m'), (4, '--height-m'), (8, '--speaker'), (10, '--zone')):
            self.assert_refused(*OWN[:index], *OWN[index + 2:], message=f'give --preset NAME or {name}\n')

    def test_named_options_on_an_own_layout(self):
        payload = data(*OWN)['inputs']['evaluate']
        payload['speakers'][0].update(azimuth_deg=100, level_db=-3)
        self.assert_plan(data(*OWN, '--toe-in', 'Shelf=10', '--level', 'Shelf=-3'), payload)

    def test_speakers_replace_those_of_the_preset(self):
        payload = {**layout(PAIR), 'speakers': [SPEAKER_VALUE]}
        self.assert_plan(data('--preset', PAIR, '--speaker', SPEAKER), payload)
        self.assert_refused('--preset', PAIR, '--speaker', SPEAKER, '--level', 'Left=-3', message='no speaker named')

    def test_zones_replace_those_of_the_preset(self):
        payload = {**layout(PAIR), 'zones': [ZONE_VALUE]}
        self.assert_plan(data('--preset', PAIR, '--zone', ZONE), payload)
        self.assert_refused('--preset', PAIR, '--zone', ZONE, '--ear-height', 'Workbench=1', message='no zone named')

    def test_order_of_the_options_does_not_matter(self):
        self.assertEqual(data('--level', 'Shelf=-3', '--zone', ZONE, '--speaker', SPEAKER, *ROOM),
                         data(*OWN, '--level', 'Shelf=-3'))

    def test_most_speakers_and_zones(self):
        speakers = [part for index in range(9) for part in (
            '--speaker', SPEAKER.replace('Shelf', f'S{index}').replace('x=3', f'x={0.5 + index * 0.5}'))]
        zones = [part for index in range(13) for part in (
            '--zone', ZONE.replace('Bench', f'Z{index}').replace('x=3', f'x={0.3 + index * 0.4:.1f}'))]
        result = data(*ROOM, *speakers[:16], *zones[:24])
        self.assertEqual((len(result['evaluation']['speakers']), len(result['evaluation']['zones'])), (8, 12))
        self.assertEqual(result['status_parts']['audits'], 'PASS')
        self.assert_refused(*ROOM, *speakers, *zones[:24], message='speakers: must be a list of 1 to 8 entries')
        self.assert_refused(*ROOM, *speakers[:16], *zones, message='zones: must be a list of 1 to 12 entries')


class Specs(Case):
    def refused(self, speaker=SPEAKER, zone=ZONE, message=''):
        self.assert_refused(*ROOM, '--speaker', speaker, '--zone', zone, message=message)

    def test_equal_names(self):
        self.assert_refused(*OWN, '--speaker', SPEAKER.replace('x=3', 'x=5'),
                            message='speakers: every name must be different')
        self.assert_refused(*OWN, '--zone', ZONE.replace('x=3', 'x=5'), message='zones: every name must be different')

    def test_unknown_keys(self):
        self.refused(SPEAKER + ',colour=red', message="'colour' is unknown; allowed: name")
        self.refused(zone=ZONE + ',z=1', message="'z' is unknown")
        self.refused(json.dumps({**SPEAKER_VALUE, 'gain': 3}), message="'gain' is unknown")

    def test_keys_given_twice(self):
        self.refused(SPEAKER + ',x=4', message="'x_m' is given twice")
        self.refused(SPEAKER + ',x_m=4', message="'x_m' is given twice")
        self.refused(zone='{"name": "A", "name": "B"}', message="'name' is given twice")

    def test_not_key_value(self):
        for value in ('', 'Left', 'name=', '=3', SPEAKER + ',', ',' + SPEAKER, 'name=A,,x=1'):
            self.refused(value, message='is not key=value')

    def test_not_numbers(self):
        for value in ('two', 'nan', 'inf', '-inf', '1e999', '0x10', '1_0', '1 2'):
            self.refused(SPEAKER.replace('x=3', f'x={value}'), message='is not a finite number')

    def test_primary(self):
        for value in ('yes', '1', 'True'):
            self.refused(zone=ZONE.replace('true', value), message='primary must be true or false')
        self.assertIs(data(*ROOM, '--speaker', SPEAKER, '--zone', ZONE.replace('true', 'false'))[
            'inputs']['evaluate']['zones'][0]['primary'], False)

    def test_bad_json(self):
        for value in ('{', '{"name": }', '{"a": 1} x', '{"a": ' + '[' * 50000):
            self.refused(value, message='is not a JSON object')

    def test_json_constants(self):
        for value in ('NaN', 'Infinity', '-Infinity', '1e999'):
            self.refused(json.dumps(SPEAKER_VALUE).replace('"x_m": 3.0', f'"x_m": {value}'), message='finite')

    def test_json_values_of_a_wrong_type(self):
        for value in (True, '3', [3], {'a': 1}, None, 10 ** 400):
            self.refused(json.dumps({**SPEAKER_VALUE, 'x_m': value}), message='x_m')
        for value in (3, None, '', 'a' * 65, 'two\nlines', '\ud800'):
            self.refused(json.dumps({**SPEAKER_VALUE, 'name': value}), message='name')

    def test_json_lists_and_objects_are_refused(self):
        for value in ([], {}, [3], {'a': 1}):
            self.refused(json.dumps({**SPEAKER_VALUE, 'x_m': value}),
                         message='argument --speaker: x_m: must be a single value, not a list or object')
            self.refused(zone=json.dumps({**ZONE_VALUE, 'primary': value}),
                         message='argument --zone: primary: must be a single value, not a list or object')

    def test_deeply_nested_json(self):
        nested = '{"name": ' + '[' * 1000 + ']' * 1000 + '}'
        for option in ('--speaker', '--zone'):
            result = run('--preset', PAIR, option, nested)
            self.assertEqual((result.returncode, result.stdout), (2, ''), option)
            self.assertRegex(result.stderr, ERROR)
            self.assertIn(f'argument {option}: name: must be a single value', result.stderr)

    def test_missing_fields(self):
        self.refused('name=A,type=piston', message='speakers[0]: x_m is missing')
        self.refused(SPEAKER.replace(',crossover=2500', ''), message='crossover_hz is missing')
        self.refused(zone='name=A,x=1,y=1', message='ear_height_m is missing')

    def test_fields_of_another_type(self):
        self.refused(SPEAKER + ',di=8', message='di_db does not belong to the type piston')
        self.refused(SPEAKER.replace('piston', 'dome'), message='must be one of piston, waveguide, horn')
        self.refused(HORN + ',q=6', message='give either di_db or q')

    def test_limits_of_a_speaker(self):
        for old, good, bad in (('azimuth=90', ('-180', '180'), ('-180.1', '180.1')),
                               ('elevation=-25', ('-90', '90'), ('-90.1', '90.1')),
                               ('x=3', ('0', '6'), ('-0.1', '6.01')), ('woofer=130', ('50', '500'), ('49', '501')),
                               ('tweeter=25', ('10', '129'), ('9', '130', '201')),
                               ('crossover=2500', ('300', '8000'), ('299', '8001'))):
            key = old.split('=')[0]
            for value in good:
                args = (*ROOM, '--speaker', SPEAKER.replace(old, f'{key}={value}'), '--zone', ZONE)
                self.assertEqual(call(*args)[2], '', (key, value))
            for value in bad:
                self.refused(SPEAKER.replace(old, f'{key}={value}'), message='speakers[0]')

    def test_limits_of_a_horn(self):
        for old, good, bad in (('horizontal=90', ('10', '180'), ('9.9', '180.1')),
                               ('di=8', ('0', '25'), ('-1', '25.1')),
                               ('vertical=60', ('10', '180'), ('9.9', '180.1'))):
            key = old.split('=')[0]
            for value in good:
                args = (*ROOM, '--speaker', HORN.replace(old, f'{key}={value}'), '--zone', ZONE)
                self.assertEqual(call(*args)[2], '', (key, value))
            for value in bad:
                self.refused(HORN.replace(old, f'{key}={value}'), message='speakers[0]')

    def test_limits_of_a_zone(self):
        for value in ('0.2', '2.59'):
            args = (*ROOM, '--speaker', SPEAKER, '--zone', ZONE.replace('ear=1.6', f'ear={value}'))
            self.assertEqual(call(*args)[2], '')
        for value in ('0.19', '2.6', '3.1'):
            self.refused(zone=ZONE.replace('ear=1.6', f'ear={value}'), message='zones[0].ear_height_m')

    def test_the_same_place(self):
        self.refused(zone='name=A,x=3,y=0.3,ear=2.4', message='are at the same place')


class Invalid(Case):
    def test_unknown_preset(self):
        self.assert_refused('--preset', 'nope', message='argument --preset: invalid choice')

    def test_unknown_flags(self):
        self.assert_refused('--preset', PAIR, '--boost', '3', message='unrecognized arguments')
        self.assert_refused('--preset', PAIR, 'file.json', message='unrecognized arguments')

    def test_no_abbreviations(self):
        self.assert_refused('--pre', PAIR, message='unrecognized arguments')

    def test_unknown_format(self):
        self.assertEqual(call('--preset', PAIR, '--format', 'yaml')[:2], (2, ''))

    def test_values_missing(self):
        for option in ('--preset', '--length-m', '--speaker', '--toe-in', '--format'):
            code, out, err = call(option)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, ERROR)

    def test_room_numbers(self):
        for option in ('--length-m', '--width-m', '--height-m', '--rt60-s', '--listener-height-m'):
            for value in ('nan', 'inf', '-inf', '1e999', 'wide', '', '1,5'):
                self.assert_refused('--preset', PAIR, f'{option}={value}', message=f'argument {option}: ')

    def test_limits_of_the_room(self):
        for option, field, good, bad in (
                ('--length-m', 'room.length_m', ('50',), ('0.99', '50.1', '-5')),
                ('--width-m', 'room.width_m', ('50',), ('0.99', '50.1')),
                ('--height-m', 'room.height_m', ('12',), ('1.79', '12.1')),
                ('--rt60-s', 'room.rt60_s', ('15',), ('0.09', '15.1', '0.1'))):
            for value in good:
                self.assertEqual(call('--preset', PAIR, option, value)[2], '')
            for value in bad:
                self.assert_refused('--preset', PAIR, option, value, message=field)

    def test_smallest_room(self):
        args = ('--length-m', '1', '--width-m', '1', '--height-m', '1.8', '--speaker',
                SPEAKER.replace('x=3', 'x=0.1').replace('z=2.4', 'z=1.7'), '--zone', 'name=A,x=0.9,y=0.9,ear=1.2')
        self.assertEqual(call(*args)[2], '')

    def test_surface_class(self):
        self.assert_refused('--preset', PAIR, '--surface-class', 'wood', message='must be one of concrete')

    def test_control_characters_stay_on_one_line(self):
        self.assert_refused('--preset', 'a\nb\x1b[31m\u2028c')
        self.assert_refused('--preset', PAIR, '--level', 'a\nb=0')
        self.assertNotIn('\x1b', call('--preset', 'a\x1b[31m')[2])


class Text(Case):
    def test_sections(self):
        for name in EXPECTED:
            out, position = text('--preset', name), 0
            for title in ('Room:', 'Speakers (', 'Zones (relative dB', 'Paths (', 'Interference:', 'Floor map:',
                          'Checks:', 'Violations:', 'Warnings:', 'Recommendations:', 'Suggested adjustments',
                          'Notes:', 'Safety:',
                          'OVERALL STATUS:'):
                position = out.index(f'\n{title}', position)

    def test_levels_are_said_to_be_relative(self):
        self.assertIn('Levels are relative', text('--preset', PAIR))
        self.assertIn('not absolute sound pressure levels', words(text('--preset', PAIR)))

    def test_safety_line(self):
        out = words(text('--preset', PAIR))
        self.assertIn('Safety: ' + advisor.SAFETY_RULE, out)

    def test_zone_values(self):
        report, out = data('--preset', CEILING)['evaluation'], text('--preset', CEILING)
        for zone in report['zones']:
            row = next(line for line in out.split('\n') if line.startswith(f"  {zone['name']}{'*' * zone['primary']} "))
            for field in ('direct_db', 'spl_db', 'hf_drop_4khz_db', 'direct_to_reverberant_db', 'clarity_c50_db'):
                self.assertIn(f'{zone[field]:.1f}', row)
            self.assertIn(zone['strongest_speaker'], row)

    def test_path_values(self):
        out = text('--preset', CEILING).split('\nPaths')[1].split('\nInterference')[0]
        paths = [path for zone in data('--preset', CEILING)['evaluation']['zones'] for path in zone['paths']]
        for path, row in zip(paths, out.split('\n')[2:]):
            for value in (f"{path['distance_m']:.2f} m", f"{path['off_axis_deg']:.1f}", f"{path['level_db']:.1f}",
                          f"{path['arrival_ms']:.1f} ms"):
                self.assertIn(value, row)

    def test_every_check_is_shown(self):
        result, out = data('--preset', HEAD), text('--preset', HEAD)
        for title, name in (('zones', 'evaluation'), ('map', 'map')):
            for check, status in statuses(result[name]).items():
                self.assertIn(f'\n  [{status.upper()}] {title}/{check}: ', out)
        self.assertIn('[PASS] audit/evaluation: confirmed', out)

    def test_interference(self):
        self.assertIn('Workbench: Left and Right [severe] arrive', text('--preset', BOOKSHELF))

    def test_projected_verdict(self):
        out = text('--preset', BOOKSHELF)
        self.assertIn('Projected verdict of the zones with all of them: WARN', out)
        self.assertIn('Left: toe-in +36 deg, down-tilt +12.4 deg, set the delay to 1.53 ms', out)

    def test_options_are_shown(self):
        out = text('--preset', PAIR, '--toe-in', 'Left=5', '--length-m', '7')
        self.assertIn('\nChanged by options:\n  --length-m 7\n  --toe-in Left=5\n', out)

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for option in ('--preset', '--list-presets', '--all', '--json', '--format', '--speaker', '--zone', '--toe-in',
                       '--down-tilt', '--level', '--delay', '--grid-x', '--grid-y', '--listener-height-m', *EXPECTED):
            self.assertIn(option, out)


class ReadOnly(Case):
    def test_nothing_is_applied(self):
        for args in (*(('--preset', name) for name in EXPECTED), ('--all',), OWN):
            for key, value in every_key(data(*args)):
                if key in ('applied', 'live_sound_changed'):
                    self.assertIs(value, False)

    def test_no_gain_is_suggested(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for key, value in every_key(result):
                if key == 'max_recommended_gain_db':
                    self.assertEqual(value, 0)
                self.assertNotIn(key, ('gain_db', 'eq'))
            for item in result['evaluation']['adjustments']:
                self.assertEqual(set(item), set(advisor.ADJUSTMENT_FIELDS))

    def test_imports(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {name.name.split('.')[0] for name in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
        self.assertEqual(found - {'garage_audio'} - set(sys.stdlib_module_names), set())
        self.assertFalse(found & {'socket', 'urllib', 'http', 'subprocess', 'shutil'})

    def test_os_is_only_used_for_a_closed_pipe(self):
        used = {node.attr for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8')))
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_only_public_names_of_the_advisor(self):
        self.assertNotRegex(SCRIPT.read_text(encoding='utf-8'), r'advisor\._')

    def test_opens_no_file(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch('io.open', side_effect=AssertionError):
            planner.render_text(planner.build_plan(PAIR))


class Process(Case):
    def closed_pipe(self, *args):
        """(exit status, stderr) if nobody reads stdout any more, as after "| head"."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=writer, stderr=subprocess.PIPE, text=True, timeout=120)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_a_closed_pipe_keeps_the_exit_status(self):
        for args, code in ((('--preset', PAIR), 0), (('--preset', NARROW), 1), (('--list-presets',), 0),
                           (('--all',), 1)):
            for more in ((), ('--json',)):
                with self.subTest(args=args, more=more):
                    self.assertEqual(self.closed_pipe(*args, *more), (code, ''))

    def test_exit_status(self):
        for args, code in ((('--preset', PAIR), 0), (('--preset', WIDE), 0), (('--preset', NARROW), 1),
                           (('--list-presets',), 0), (('--all',), 1)):
            result = run(*args)
            self.assertEqual((result.returncode, result.stderr), (code, ''), args)

    def test_the_same_as_in_this_process(self):
        result = run('--preset', NARROW, '--json')
        self.assertEqual((result.returncode, result.stdout, result.stderr), call('--preset', NARROW, '--json'))

    def test_errors(self):
        for args in ((), ('--preset', 'nope'), ('--preset', PAIR, '--level', 'Left=1'), ('--nope',),
                     ('--speaker', '{'), ('--preset', PAIR, '--json', '--format', 'table')):
            result = run(*args)
            self.assertEqual((result.returncode, result.stdout), (2, ''), args)
            self.assertRegex(result.stderr, ERROR)
            self.assertNotIn('Traceback', result.stderr)

    def test_from_another_directory_without_a_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run('--preset', PAIR, '--json', cwd=folder)
            self.assertEqual((result.returncode, result.stdout), call('--preset', PAIR, '--json')[:2])
            self.assertEqual(os.listdir(folder), [])

    def test_no_bytecode_is_left(self):
        run('--preset', PAIR)                   # the test runner itself may leave some of this file
        self.assertEqual(list(SCRIPT.parent.glob('__pycache__/plan_*')), [])

    def test_deterministic(self):
        for args in (('--all', '--json'), ('--all',), ('--list-presets',)):
            self.assertEqual(run(*args).stdout, run(*args).stdout)

    def test_a_name_that_the_terminal_cannot_show(self):
        result = run(*ROOM, '--speaker', SPEAKER.replace('Shelf', 'Regal \u00fcber'), '--zone', ZONE,
                     env={'PYTHONIOENCODING': 'ascii', 'PYTHONUTF8': '0'})
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('Regal \\xfcber', result.stdout)


class HostValues(Case):
    # Put together from parts, so that this file does not match itself.
    PATTERN = re.compile('|'.join((r'/ho' r'me/', r'/Us' r'ers/', r'\b19' r'2\.168\.', r'\b1' r'0\.\d+\.\d+\.\d+',
                                   r'\b17' r'2\.(1[6-9]|2\d|3[01])\.', r'\.lo' r'cal\b', r'[\w.]+@[\w-]+\.\w+')))

    def test_pattern(self):
        for value in ('/ho' + 'me/someone', '19' + '2.168.1.2', 'someone@' + 'example.org'):
            self.assertRegex(value, self.PATTERN)

    def test_files(self):
        for path in (SCRIPT, Path(__file__)):
            self.assertNotRegex(path.read_text(encoding='utf-8'), self.PATTERN)

    def test_files_are_ascii_and_not_too_wide(self):
        for path in (SCRIPT, Path(__file__)):
            source = path.read_text(encoding='ascii')
            self.assertLessEqual(max(map(len, source.splitlines())), 120)

    def test_outputs(self):
        for args in (('--all',), ('--all', '--json'), ('--list-presets',), ('--list-presets', '--json'), ('--help',)):
            out = call(*args)[1]
            self.assertNotRegex(out, self.PATTERN)
            self.assertNotIn(str(ROOT), out)


if __name__ == '__main__':
    unittest.main()
