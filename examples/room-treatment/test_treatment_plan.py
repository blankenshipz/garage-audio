#!/usr/bin/env python3
"""Tests of plan_garage_treatment.py. Standard library only.

  python3 -m unittest examples/room-treatment/test_treatment_plan.py -v

What the script prints is compared with what the advisors return for the same inputs.
"""
import contextlib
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
SCRIPT = ROOT / 'examples' / 'room-treatment' / 'plan_garage_treatment.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import diffuser_advisor, room_acoustics, treatment_planner  # noqa: E402

WORKSHOP, BAY, STUDIO = PRESETS = ('two-car-workshop', 'one-car-bay', 'detached-studio')
# Seat 1.18 m from the diffuser, which needs 1.29 m.
SMALL = ('--length-m', '3.2', '--width-m', '3', '--height-m', '2.3', '--listening-distance-m', '1.5')

spec = importlib.util.spec_from_file_location('plan_garage_treatment', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=60)


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = planner.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


@functools.cache
def output(*args):
    code, out, err = call(*args)
    if code or err:
        raise AssertionError(f'exit {code}: {err}')
    return out


def data(*args):
    return json.loads(output('--json', *args))


def words(text):
    """Without the line breaks of the text output."""
    return ' '.join(text.split())


class Presets(unittest.TestCase):
    def test_every_preset_exits_0(self):
        for preset in PRESETS:
            for extra in ((), ('--json',)):
                with self.subTest(preset=preset, extra=extra):
                    result = run('--preset', preset, *extra)
                    self.assertEqual((result.returncode, result.stderr), (0, ''))

    def test_expected_presets_exist(self):
        self.assertEqual(tuple(planner.PRESETS), PRESETS)

    def test_two_car_workshop_is_the_default(self):
        self.assertEqual(output(), output('--preset', WORKSHOP))

    def test_inputs_are_those_of_the_preset(self):
        for preset in PRESETS:
            inputs = data('--preset', preset)['inputs']
            for name in ('length_m', 'width_m', 'height_m', 'surface', 'target_rt60_s', 'free_corners'):
                with self.subTest(preset=preset, name=name):
                    self.assertEqual(inputs[name], planner.PRESETS[preset][name])

    def test_every_preset_meets_its_target(self):
        for preset in PRESETS:
            rt60 = data('--preset', preset)['rt60']
            with self.subTest(preset=preset):
                self.assertIs(rt60['target_met'], True)
                self.assertLess(rt60['treated_mid_s'], rt60['baseline_mid_s'])

    def test_list_presets(self):
        lines = output('--list-presets').splitlines()
        self.assertEqual([line.split(':')[0] for line in lines], [*PRESETS, 'surfaces'])
        for surface in treatment_planner.SURFACE_PRESETS:
            self.assertIn(surface, lines[-1])

    def test_list_presets_as_json(self):
        listed = json.loads(output('--list-presets', '--json'))
        self.assertEqual(listed['presets'], planner.PRESETS)
        self.assertEqual(listed['surface_presets'], list(treatment_planner.SURFACE_PRESETS))


class CustomRoom(unittest.TestCase):
    def test_custom_dimensions(self):
        report = data('--length-m', '7.2', '--width-m', '5.4', '--height-m', '2.6')
        self.assertEqual([report['inputs'][name] for name in planner.ROOM_FIELDS], [7.2, 5.4, 2.6])
        self.assertAlmostEqual(report['room_modes']['volume_m3'], 7.2 * 5.4 * 2.6, places=3)

    def test_each_dimension_replaces_only_itself(self):
        for name in planner.ROOM_FIELDS:
            report = data('--preset', BAY, '--' + name.replace('_', '-'), '4')
            with self.subTest(name=name):
                self.assertEqual(report['overrides'], {name: 4.0})
                for other in planner.ROOM_FIELDS:
                    self.assertEqual(report['inputs'][other], 4.0 if other == name else planner.PRESETS[BAY][other])

    def test_every_surface(self):
        for surface in treatment_planner.SURFACE_PRESETS:
            with self.subTest(surface=surface):
                plan = data('--surface', surface)['results']['treatment_plan']
                self.assertEqual(plan['inputs']['surface_preset'], surface)

    def test_limits_of_the_dimensions_are_accepted(self):
        for side, height in ((planner.SIDE_M[0], planner.HEIGHT_M[0]), (planner.SIDE_M[1], planner.HEIGHT_M[1])):
            with self.subTest(side=side):
                self.assertEqual(call('--length-m', str(side), '--width-m', str(side), '--height-m', str(height))[0], 0)

    def test_measured_baseline_is_used(self):
        rt60 = data('--baseline-rt60-s', '1.8')['rt60']
        self.assertEqual((rt60['baseline_mid_s'], rt60['baseline_source']), (1.8, 'given'))

    def test_lower_target_needs_more_panels(self):
        counts = [data('--target-rt60-s', target)['panel_count'] for target in ('1.2', '0.8', '0.6')]
        self.assertEqual(counts, sorted(set(counts)))

    def test_no_panels_if_the_room_is_dry_enough(self):
        report = data('--baseline-rt60-s', '0.5')
        self.assertEqual((report['panels'], report['audits']['treatment']), ([], None))
        self.assertIn('No panels', output('--baseline-rt60-s', '0.5'))

    def test_presets_are_not_changed_by_overrides(self):
        before = json.dumps(planner.PRESETS)
        planner.plan_garage(BAY, {'length_m': 5.0, 'surface': 'garage_concrete'})
        self.assertEqual(json.dumps(planner.PRESETS), before)


class Json(unittest.TestCase):
    def test_top_level_fields(self):
        report = data()
        self.assertEqual(set(report), {
            'schema_version', 'kind', 'applied', 'live_sound_changed', 'modules', 'preset', 'preset_description',
            'overrides', 'inputs', 'status', 'rt60', 'listening', 'panels', 'panel_count', 'room_modes', 'diffuser',
            'results', 'audits', 'actions', 'warnings', 'advice', 'assumptions_note', 'planning_note', 'position_note',
            'site_note'})
        self.assertEqual((report['schema_version'], report['kind']), (1, 'garage_treatment_plan'))

    def test_marked_as_not_applied(self):
        report = data()
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_modules_are_the_real_ones(self):
        self.assertEqual(data()['modules'], ['garage_audio.treatment_planner', 'garage_audio.diffuser_advisor',
                                             'garage_audio.room_acoustics'])

    def test_no_nan_or_infinity(self):
        def refuse(name):
            raise AssertionError(name)
        for preset in PRESETS:
            json.loads(output('--json', '--preset', preset), parse_constant=refuse)

    def test_status_is_the_worst_verdict(self):
        for args in ((), ('--preset', BAY, '--clearance-checked'), SMALL):
            report = data(*args)
            verdicts = [report['results']['treatment_plan']['verdict'], report['audits']['treatment']['verdict']]
            if report['diffuser']['recommended']:
                verdicts.append(report['results']['qrd_diffuser']['status'])
            with self.subTest(args=args):
                self.assertEqual(report['status'], next(word for word in ('fail', 'warn', 'pass') if word in verdicts))


class Integration(unittest.TestCase):
    def test_treatment_equals_a_direct_call(self):
        for preset in PRESETS:
            plan = data('--preset', preset)['results']['treatment_plan']
            with self.subTest(preset=preset):
                self.assertEqual(plan, treatment_planner.plan_room_treatment(**plan['inputs']))

    def test_rt60_summary_is_that_of_the_advisor(self):
        report = data('--preset', BAY)
        rt60 = report['results']['treatment_plan']['rt60']
        for name in ('baseline_mid_s', 'treated_mid_s', 'baseline_bass_ratio', 'treated_bass_ratio'):
            self.assertEqual(report['rt60'][name], rt60[name])

    def test_panels_equal_the_payload(self):
        report = data()
        payload = report['results']['treatment_plan']['inputs']['panels']
        self.assertEqual([(item['title'], item['count'], item['thickness_mm']) for item in report['panels']],
                         [(item['name'], item['count'], item['thickness_mm']) for item in payload])
        self.assertEqual(report['panel_count'], sum(item['count'] for item in payload))

    def test_one_step_less_would_miss_the_target(self):
        inputs = data()['results']['treatment_plan']['inputs']
        fewer = [{**panel, 'count': panel['count'] - planner.STEP} if panel['name'] == 'More wall panels' else panel
                 for panel in inputs['panels']]
        plan = treatment_planner.plan_room_treatment(**{**inputs, 'panels': fewer})
        self.assertGreater(plan['rt60']['treated_mid_s'], inputs['target_rt60_s'])

    def test_audits_equal_direct_calls(self):
        report = data('--preset', STUDIO)
        results, audits = report['results'], report['audits']
        self.assertEqual(audits['treatment'], treatment_planner.audit_treatment_plan(results['treatment_plan']))
        payload = {'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': planner.WELL_WIDTH_M,
                   'periods': planner.DIFFUSER_PERIODS, 'listener_distance_m': report['diffuser']['seat_distance_m']}
        self.assertEqual(results['qrd_diffuser'], diffuser_advisor.design_qrd_diffuser(payload))
        self.assertEqual(audits['diffuser'], diffuser_advisor.audit_diffuser_plan(
            {'inputs': payload, 'result': results['qrd_diffuser']}))
        self.assertIs(audits['diffuser']['ok'], True)

    def test_schroeder_frequency_equals_a_direct_call(self):
        report = data()
        for when in ('baseline', 'treated'):
            direct = room_acoustics.analyze_room_modes(6.1, 6.1, 2.7, rt60_s=report['rt60'][f'{when}_mid_s'])
            self.assertEqual(report['room_modes'][f'schroeder_{when}_hz'], direct['schroeder']['frequency_hz'])
        self.assertLess(report['room_modes']['schroeder_treated_hz'], report['room_modes']['schroeder_baseline_hz'])

    def test_axial_modes_equal_a_direct_call(self):
        modes = data('--preset', BAY)['room_modes']
        direct = [(mode['label'], mode['frequency_hz']) for mode in room_acoustics.analyze_room_modes(
            6.1, 3.6, 2.4)['modes'] if mode['kind'] == 'axial'
            and mode['frequency_hz'] <= modes['schroeder_treated_hz']]
        self.assertEqual([(mode['label'], mode['frequency_hz']) for mode in modes['axial_modes']], direct)

    def test_tuned_trap_equals_a_direct_call(self):
        for preset in PRESETS:
            report = data('--preset', preset)
            target = report['room_modes']['target_mode_hz']
            with self.subTest(preset=preset):
                self.assertGreaterEqual(target, planner.MIN_TRAP_HZ)
                self.assertEqual(report['results']['tuned_trap'], treatment_planner.design_bass_trap(
                    target, 'membrane', depth_mm=planner.TUNED_TRAP_DEPTH_MM))

    def test_placement_equals_a_direct_call(self):
        report = data('--preset', BAY)
        place = report['listening']
        self.assertEqual(report['results']['placement'], room_acoustics.recommend_placement(
            6.1, 3.6, 2.4, front_wall_m=place['speaker_front_wall_m'], side_wall_m=place['speaker_side_wall_m'],
            listener_from_front_m=place['seat_from_front_wall_m']))

    def test_tuned_traps_reach_the_mode(self):
        missing = 'Nothing in the plan absorbs the room mode at 56.23 Hz.'
        self.assertIn(missing, data()['warnings'])
        report = data('--tuned-traps', '2')
        self.assertNotIn(missing, report['warnings'])
        self.assertEqual(report['results']['treatment_plan']['treatment']['bass_traps'][0]['count'], 2)

    def test_material(self):
        report = data('--material', 'recycled_cotton_40kg')
        self.assertIn('panels[0]: the material is not fire-rated.', report['warnings'])
        for panel in data('--material', 'rigid_fiberglass_96kg')['panels']:
            self.assertLessEqual(panel['thickness_mm'], 100)

    def test_clearance_is_only_stated_after_a_look(self):
        def checks(report):
            return {item['name']: item['status'] for item in report['results']['treatment_plan']['checks']}
        self.assertEqual(checks(data())['clearance'], 'skipped')
        self.assertIsNotNone(data()['site_note'])
        report = data('--clearance-checked')
        self.assertEqual(checks(report)['clearance'], 'pass')
        self.assertIsNone(report['site_note'])


class Geometry(unittest.TestCase):
    def test_default_seat_is_that_of_the_advisor(self):
        advice = room_acoustics.recommend_placement(6.1, 6.1, 2.7)['suggestions']
        seat = next(item for item in advice if item['topic'] == 'listening_position')['values_m']['from_front_wall']
        self.assertEqual(data()['listening']['seat_from_front_wall_m'], seat)

    def test_listening_distance_moves_the_seat(self):
        place = data('--listening-distance-m', '2.5')['listening']
        self.assertEqual((place['listening_distance_m'], place['distance_source']), (2.5, 'given'))
        self.assertAlmostEqual(place['seat_from_front_wall_m'], place['speaker_front_wall_m'] + 2.5, places=3)
        self.assertAlmostEqual(place['seat_from_front_wall_m'] + place['seat_from_rear_wall_m'], 6.1, places=3)

    def test_mirror_points_have_equal_angles(self):
        for preset in PRESETS:
            report = data('--preset', preset)
            place, width = report['listening'], report['inputs']['width_m']
            side = place['speaker_side_wall_m']
            for point, out in zip(place['side_reflections_from_front_wall_m'], (side, width - side)):
                arriving = (point - place['speaker_front_wall_m']) / out
                leaving = (place['seat_from_front_wall_m'] - point) / (width / 2)
                with self.subTest(preset=preset, point=point):
                    self.assertAlmostEqual(arriving, leaving, places=2)

    def test_first_reflection_panels_cover_both_points(self):
        for preset in PRESETS:
            report = data('--preset', preset)
            near, far = report['listening']['side_reflections_from_front_wall_m']
            panel = next(item for item in report['panels'] if item['group'] == 'first_reflections')
            self.assertEqual(panel['count'] % 2, 0)
            self.assertGreaterEqual(panel['count'] / 2 * panel['width_m'], far - near)


class Diffuser(unittest.TestCase):
    def test_every_prime_gives_the_quadratic_residues(self):
        for order in diffuser_advisor.QRD_ORDERS:
            report = data('--diffuser-order', str(order))['diffuser']
            with self.subTest(order=order):
                self.assertEqual(report['order_n'], order)
                self.assertTrue(all(order % factor for factor in range(2, order)))
                self.assertEqual(report['sequence'], [n * n % order for n in range(order)])
                step = room_acoustics.SPEED_OF_SOUND_MPS / (2 * order * report['design_frequency_hz'])
                for residue, depth in zip(report['sequence'], report['well_depths_m'], strict=True):
                    self.assertAlmostEqual(depth, residue * step, places=5)

    def test_minimum_distance_is_three_wavelengths(self):
        for hz in (500, 800, 1500):
            report = data('--diffuser-design-hz', str(hz))['diffuser']
            self.assertAlmostEqual(report['min_listening_distance_m'], 3 * 343 / hz, places=5)

    def test_seat_distance_is_measured_from_the_panel(self):
        report = data()
        self.assertAlmostEqual(report['diffuser']['seat_distance_m'], report['listening']['seat_from_rear_wall_m']
                               - report['diffuser']['panel_depth_m'], places=3)

    def test_too_close_a_seat_gets_an_absorber(self):
        report = data(*SMALL)
        self.assertLess(report['diffuser']['seat_distance_m'], report['diffuser']['min_listening_distance_m'])
        self.assertIs(report['diffuser']['recommended'], False)
        self.assertIn('near_field_lobing_risk', report['diffuser']['flags'])
        self.assertIn('rear_absorber', [panel['group'] for panel in report['panels']])
        self.assertFalse([text for text in report['warnings'] if text.startswith('Diffuser: ')])
        self.assertIn('no, the seat is too close', output(*SMALL))

    def test_higher_design_frequency_allows_the_same_seat(self):
        report = data(*SMALL, '--diffuser-design-hz', '1200')
        self.assertIs(report['diffuser']['recommended'], True)
        self.assertNotIn('rear_absorber', [panel['group'] for panel in report['panels']])

    def test_heavy_panel_warns_about_studs(self):
        report = data()
        self.assertIn('stud_mounting_required', report['diffuser']['flags'])
        self.assertTrue([text for text in report['warnings'] if 'drywall anchors' in text])


class Text(unittest.TestCase):
    def test_sections(self):
        for preset in PRESETS:
            text = output('--preset', preset)
            for title in ('OVERALL STATUS: WARN', 'Room:', 'RT60 per octave band', 'Panels, ', 'Bass and room modes:',
                          'Rear wall diffuser (QRD):', 'Advisor verdicts:', 'What to do:', 'Warnings:', 'Advice:',
                          'Notes:'):
                with self.subTest(preset=preset, title=title):
                    self.assertIn(f'\n{title}', text)

    def test_every_action_warning_and_advice_is_shown(self):
        for args in (('--preset', WORKSHOP), ('--preset', BAY), SMALL):
            text, report = words(output(*args)), data(*args)
            for message in report['actions'] + report['warnings'] + report['advice']:
                with self.subTest(args=args, message=message):
                    self.assertIn(words(message), text)

    def test_key_figures(self):
        text, report = words(output('--preset', BAY)), data('--preset', BAY)
        for figure in (f"RT60 before {report['rt60']['baseline_mid_s']:.2f} s",
                       f"RT60 after {report['rt60']['treated_mid_s']:.2f} s",
                       f"{report['room_modes']['schroeder_treated_hz']:.0f} Hz after",
                       f"Minimum seating distance {report['diffuser']['min_listening_distance_m']:.2f} m"):
            self.assertIn(figure, text)


class Refusals(unittest.TestCase):
    NUMBERS = {'--length-m': planner.SIDE_M, '--width-m': planner.SIDE_M, '--height-m': planner.HEIGHT_M,
               '--listening-distance-m': planner.LISTENING_M, '--target-rt60-s': treatment_planner.TARGET_RT60_S,
               '--baseline-rt60-s': treatment_planner.BASELINE_RT60_S, '--diffuser-design-hz': planner.DIFFUSER_HZ}
    WHOLE = ('--free-corners', '--tuned-traps', '--diffuser-order')

    def refused(self, *args):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''), args)
        self.assertTrue(err.startswith('error: '), err)
        self.assertEqual(len(err.splitlines()), 1)
        return err

    def test_not_finite_or_not_a_number(self):
        for option in (*self.NUMBERS, *self.WHOLE):
            for value in ('nan', 'NaN', 'inf', '-inf', 'Infinity', '1e999', 'abc', '', ' 5', '1_0', '0x10', '\u0665'):
                with self.subTest(option=option, value=value):
                    self.refused(f'{option}={value}')

    def test_negative_values_and_zero(self):
        for option in self.NUMBERS:
            for value in ('-3', '0'):
                with self.subTest(option=option, value=value):
                    self.assertIn(option, self.refused(option, value))

    def test_just_out_of_range(self):
        for option, (low, high) in self.NUMBERS.items():
            for value in (math.nextafter(low, -math.inf), math.nextafter(high, math.inf)):
                with self.subTest(option=option, value=value):
                    self.refused(f'{option}={value!r}')

    def test_order_has_to_be_a_supported_prime(self):
        for order in ('1', '2', '5', '8', '9', '15', '21', '29', '7.0', '-7'):
            with self.subTest(order=order):
                self.refused(f'--diffuser-order={order}')

    def test_counts_out_of_range(self):
        self.refused('--free-corners', '5')
        self.refused('--tuned-traps', str(planner.MAX_TUNED_TRAPS + 1))
        self.refused('--tuned-traps', '-1')

    def test_unknown_choices(self):
        for option in ('--preset', '--surface', '--material'):
            with self.subTest(option=option):
                self.assertIn(option, self.refused(option, 'spaceship'))

    def test_seat_behind_the_rear_wall(self):
        self.assertIn('--listening-distance-m', self.refused('--preset', BAY, '--listening-distance-m', '5.3'))

    def test_diffuser_that_does_not_fit_behind_the_seat(self):
        self.assertIn('--diffuser-design-hz', self.refused(
            '--preset', BAY, '--listening-distance-m', '5.1', '--diffuser-order', '13', '--diffuser-design-hz', '200'))

    def test_refusal_of_an_advisor(self):
        self.assertIn('baseline_rt60_s', self.refused(
            '--length-m', '20', '--width-m', '20', '--height-m', '6', '--baseline-rt60-s', '0.1'))

    def test_unknown_flag_positional_abbreviation_and_missing_value(self):
        for args in (('--spaceship',), ('spaceship',), ('--pre', BAY), ('--length-m',)):
            with self.subTest(args=args):
                self.refused(*args)

    def test_exit_status_of_a_process(self):
        for args in (('--length-m', 'nan'), ('--width-m', '-3'), ('--preset', 'spaceship')):
            result = run(*args)
            with self.subTest(args=args):
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertNotIn('Traceback', result.stderr)


class Behaviour(unittest.TestCase):
    def test_help(self):
        result = run('--help')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        for text in (*PRESETS, *Refusals.NUMBERS, *Refusals.WHOLE, *treatment_planner.SURFACE_PRESETS, '--json',
                     '--list-presets', '--clearance-checked', 'exit status:'):
            self.assertIn(text, result.stdout)

    def test_runs_from_the_root_and_from_another_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            for args in ((), ('--json', '--preset', BAY)):
                here, there = run(*args), run(*args, cwd=folder)
                self.assertEqual((there.returncode, there.stderr), (0, ''))
                self.assertEqual(here.stdout, there.stdout)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_output_is_deterministic(self):
        for extra in ((), ('--json',)):
            args = ('--preset', STUDIO, '--tuned-traps', '3', *extra)
            self.assertEqual(run(*args).stdout, run(*args).stdout)

    def test_no_files_are_written(self):
        def files():
            return sorted((str(path), path.stat().st_mtime_ns) for folder in (SCRIPT.parent, ROOT / 'garage_audio')
                          for path in folder.rglob('*'))
        before = files()
        self.assertEqual(run('--json').returncode, 0)
        self.assertEqual(files(), before)

    def test_only_the_standard_library_and_the_advisors_are_imported(self):
        imports = [line for line in SCRIPT.read_text(encoding='utf-8').splitlines()
                   if line.startswith(('import ', 'from '))]
        for line in imports:
            name = line.split()[1].split('.')[0]
            self.assertTrue(name == 'garage_audio' or name in sys.stdlib_module_names, line)
            self.assertNotIn(name, ('socket', 'urllib', 'http', 'subprocess'))


if __name__ == '__main__':
    unittest.main()
