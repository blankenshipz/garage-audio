#!/usr/bin/env python3
"""Tests of plan_speaker_boundaries.py. Standard library only.

  python3 -m unittest examples/sbir-reflections/test_speaker_boundaries.py -v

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
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'sbir-reflections' / 'plan_speaker_boundaries.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import sbir_reflection_advisor as advisor  # noqa: E402

ADVISOR_PRESETS = {
    'flush-wall-with-sub-pass': 'PASS', 'mid-bass-wall-null-warn': 'WARN', 'coincident-corner-null-fail': 'FAIL',
    'bare-steel-workbench-comb-fail': 'FAIL', 'angled-stands-front-edge-pass': 'PASS',
    'cold-garage-front-wall-warn': 'WARN'}
EXPECTED = {**ADVISOR_PRESETS, 'plywood-workbench-comb-fail': 'FAIL', 'padded-felt-workbench-warn': 'WARN'}
FLUSH, MID_BASS, CORNER, STEEL, ANGLED, COLD, PLYWOOD, FELT = EXPECTED
BENCH = {'speaker_height_m': 0.2, 'ear_height_m': 0.5, 'horizontal_distance_m': 0.9}
ERROR = r'\Aerror: [^\n]+\n\Z'

spec = importlib.util.spec_from_file_location('plan_speaker_boundaries', SCRIPT)
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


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


def options(**values):
    """The command line for these arguments of the advisor."""
    return [part for name, value in values.items() for part in ('--' + name.replace('_', '-'), str(value))]


def codes(result):
    return {item['code']: item['severity'] for item in result['report']['findings']}


def boundary(result, name='front_wall'):
    return next(item for item in result['report']['boundaries'] if item['boundary'] == name)


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, message=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(message, err)

    def assert_audit(self, **values):
        """The options alone give the report of the advisor for exactly these values."""
        result = data(*options(**values))
        self.assertEqual(result['report'], advisor.audit_reflections(**values).to_dict())
        self.assertIsNone(result['preset'])
        return result

    def assert_override(self, preset, **values):
        """The options over a preset give the report that the advisor gives for its own preset and these values."""
        result = data('--preset', preset, *options(**values))
        self.assertEqual(result['report'], {**advisor.audit_reflections(preset=preset, **values).to_dict(),
                                            'preset': None})
        self.assertEqual((result['preset'], result['overrides']), (preset, values))
        return result


class Presets(Case):
    def assert_preset(self, name):
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status']), (name, EXPECTED[name]))
        self.assertEqual(result['exit_code'], int(EXPECTED[name] == 'FAIL'))
        return result

    def test_names(self):
        self.assertEqual(tuple(planner.PRESETS), tuple(EXPECTED))

    def test_every_status_is_covered(self):
        self.assertEqual({data('--preset', name)['status'] for name in EXPECTED}, {'PASS', 'WARN', 'FAIL'})

    def test_flush_wall_passes(self):
        result = self.assert_preset(FLUSH)
        self.assertEqual(set(codes(result).values()), {'PASS'})
        self.assertEqual(boundary(result)['zone'], 'flush')

    def test_mid_bass_null_warns(self):
        result = self.assert_preset(MID_BASS)
        self.assertTrue(boundary(result)['critical'])
        self.assertIsNone(result['report']['bench'])

    def test_coincident_corner_fails(self):
        result = self.assert_preset(CORNER)
        self.assertEqual(codes(result)['COINCIDENT_MID_BASS_NULLS'], 'FAIL')
        self.assertEqual(len(result['report']['coincident_groups'][0]['boundaries']), 3)

    def test_bare_steel_fails_for_the_bench_only(self):
        result = self.assert_preset(STEEL)
        self.assertEqual([code for code, level in codes(result).items() if level != 'PASS'],
                         ['STRONG_BENCH_REFLECTION'])

    def test_angled_stands_pass(self):
        result = self.assert_preset(ANGLED)
        self.assertEqual(result['report']['bench']['surface'], 'angled_absorber')
        self.assertEqual(result['report']['bench']['severity'], 'PASS')

    def test_cold_garage_warns_at_the_crossover(self):
        result = self.assert_preset(COLD)
        self.assertEqual(boundary(result)['zone'], 'crossover_overlap')

    def test_plywood_fails(self):
        self.assertEqual(self.assert_preset(PLYWOOD)['report']['bench']['severity'], 'FAIL')

    def test_felt_warns(self):
        self.assertEqual(self.assert_preset(FELT)['report']['bench']['severity'], 'WARN')

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', FLUSH))
        self.assertEqual(data()['preset'], FLUSH)

    def test_advisor_presets_are_taken_over_unchanged(self):
        for name, values in advisor.list_presets().items():
            self.assertEqual(planner.PRESETS[name], values)

    def test_extra_presets_are_not_those_of_the_advisor(self):
        self.assertFalse(set(planner.EXTRA_PRESETS) & set(advisor.PRESETS))

    def test_preset_reports_equal_those_of_the_advisor(self):
        for name in ADVISOR_PRESETS:
            with self.subTest(name):
                self.assert_override(name)

    def test_text_marks_the_values_as_illustrative(self):
        for name in EXPECTED:
            self.assertIn('ILLUSTRATIVE EXAMPLE VALUES, not measurements', text('--preset', name))


class All(Case):
    def test_worst_status_decides(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))

    def test_text_lists_every_status(self):
        out = text('--all')
        for name, status in EXPECTED.items():
            self.assertIn(f'\n  [{status}] {name}\n', out)

    def test_json_has_every_plan(self):
        result = data('--all')
        self.assertEqual(result['plans'], [data('--preset', name) for name in EXPECTED])
        self.assertEqual(result['kind'], 'speaker_boundary_plans')
        self.assertIs(result['applied'], False)

    def test_exit_status_without_a_failure(self):
        for name, status in ((FLUSH, 'PASS'), (COLD, 'WARN')):
            with mock.patch.object(planner, 'PRESETS', {FLUSH: planner.PRESETS[FLUSH], name: planner.PRESETS[name]}):
                result = planner.build_all()
            self.assertEqual((result['status'], result['exit_code']), (status, 0))

    def test_refuses_values(self):
        self.assert_refused('--all', '--front-wall-m', '1', message='--front-wall-m: cannot be combined with --all')

    def test_refuses_a_preset(self):
        self.assert_refused('--all', '--preset', FLUSH, message='not allowed with')


class Listing(Case):
    def test_text_has_every_preset_with_its_status(self):
        out = text('--list-presets')
        for name, status in EXPECTED.items():
            self.assertIn(f'\n  {name} [{status}]: ', out)

    def test_text_marks_the_default_and_the_example_values(self):
        out = words(text('--list-presets'))
        self.assertEqual(out.count('(default)'), 1)
        self.assertIn('illustrative example values, not measurements', out)

    def test_exit_status_is_0_although_presets_fail(self):
        self.assertEqual(call('--list-presets')[0], 0)

    def test_json(self):
        result = strict_json(call('--list-presets', '--json')[1])
        self.assertEqual({item['preset']: item['status'] for item in result['presets']}, EXPECTED)
        self.assertEqual((result['default'], result['illustrative_values']), (FLUSH, True))

    def test_json_names_the_source(self):
        result = strict_json(call('--list-presets', '--json')[1])
        self.assertEqual([item['preset'] for item in result['presets'] if item['source'] == 'planner'],
                         [PLYWOOD, FELT])

    def test_json_inputs_can_be_audited(self):
        for item in strict_json(call('--list-presets', '--json')[1])['presets']:
            self.assertEqual(advisor.audit_reflections(**item['inputs']).status, item['status'])

    def test_refuses_values_and_presets(self):
        self.assert_refused('--list-presets', '--surface', 'plywood', message='--surface: cannot be combined')
        self.assert_refused('--list-presets', '--preset', FLUSH, message='not allowed with')
        self.assert_refused('--list-presets', '--all', message='not allowed with')


class Overrides(Case):
    def test_front_wall(self):
        self.assertEqual(self.assert_override(MID_BASS, front_wall_m=0.25)['status'], 'PASS')

    def test_side_wall(self):
        self.assertEqual(self.assert_override(FLUSH, side_wall_m=0.9)['status'], 'WARN')

    def test_floor(self):
        self.assertEqual(self.assert_override(FLUSH, floor_m=0.7)['status'], 'WARN')

    def test_ceiling(self):
        self.assertEqual(self.assert_override(FLUSH, ceiling_m=0.6)['status'], 'WARN')

    def test_temperature(self):
        result = self.assert_override(COLD, temperature_c=20.0)
        self.assertEqual(boundary(result)['zone'], 'mid_bass')

    def test_sub_crossover(self):
        self.assertEqual(self.assert_override(MID_BASS, sub_crossover_hz=140.0)['status'], 'PASS')

    def test_speaker_height(self):
        result = self.assert_override(STEEL, speaker_height_m=0.4)
        self.assertGreater(result['report']['bench']['delay_ms'],
                           data('--preset', STEEL)['report']['bench']['delay_ms'])

    def test_ear_height(self):
        self.assert_override(STEEL, ear_height_m=0.6)

    def test_horizontal_distance(self):
        self.assert_override(STEEL, horizontal_distance_m=1.5)

    def test_surface(self):
        self.assertEqual(self.assert_override(STEEL, surface='angled_absorber')['status'], 'PASS')

    def test_path_difference_replaces_the_bench_geometry(self):
        result = self.assert_override(STEEL, path_diff_m=0.3)
        self.assertNotIn('ear_height_m', result['inputs'])
        self.assertEqual(result['report']['bench']['path_diff_m'], 0.3)

    def test_direct_distance(self):
        result = self.assert_override(STEEL, path_diff_m=0.3, direct_distance_m=0.8)
        self.assertEqual(result['report']['bench']['reflected_distance_m'], 1.1)

    def test_limiter(self):
        result = self.assert_override(FLUSH, limiter_dbfs=-6.0)
        self.assertEqual(result['report']['eq']['limiter_dbfs'], -6)

    def test_path_difference_on_a_preset_of_the_planner(self):
        result = data('--preset', PLYWOOD, '--path-diff-m', '0.3')
        self.assertEqual(result['report']['bench']['path_diff_m'], 0.3)

    def test_a_bench_can_be_added_to_a_preset(self):
        self.assertEqual(self.assert_override(FLUSH, **BENCH)['status'], 'FAIL')

    def test_several_at_once(self):
        self.assert_override(CORNER, front_wall_m=0.25, floor_m=1.5, temperature_c=30.0, limiter_dbfs=-3.0)

    def test_text_names_the_overrides(self):
        out = text('--preset', STEEL, '--surface', 'plywood', '--front-wall-m', '0.2')
        self.assertIn('Overrides:\n', out)
        self.assertIn('\n  --surface plywood\n', out)
        self.assertIn('\n  --front-wall-m 0.2\n', out)

    def test_presets_stay_unchanged(self):
        before = copy.deepcopy(planner.PRESETS)
        planner.build_plan(STEEL, {'path_diff_m': 0.3, 'front_wall_m': 0.5})
        self.assertEqual(planner.PRESETS, before)

    def test_equals_sign_form(self):
        self.assertEqual(call('--front-wall-m=0.5'), call('--front-wall-m', '0.5'))

    def test_every_argument_of_the_advisor_has_an_option(self):
        self.assertEqual(set(planner.OPTIONS), set(advisor.ReflectionSetup.__dataclass_fields__))
        for option in planner.OPTIONS.values():
            self.assertIn(option, text('--help'))


class OwnValues(Case):
    def test_one_boundary(self):
        result = self.assert_audit(front_wall_m=0.6)
        self.assertEqual([item['boundary'] for item in result['report']['boundaries']], ['front_wall'])

    def test_all_boundaries(self):
        self.assert_audit(front_wall_m=0.6, side_wall_m=1.4, floor_m=0.9, ceiling_m=2.2, temperature_c=5.0,
                          sub_crossover_hz=90.0)

    def test_bench_only(self):
        result = self.assert_audit(**BENCH, surface='rubber_mat')
        self.assertEqual(result['report']['boundaries'], [])
        self.assertIn('Boundaries:\n  none given\n', text(*options(**BENCH)))

    def test_path_difference_only(self):
        result = self.assert_audit(path_diff_m=0.2)
        self.assertEqual(result['report']['bench']['surface'], advisor.DEFAULT_SURFACE)

    def test_every_surface(self):
        for surface in advisor.SURFACES:
            with self.subTest(surface):
                self.assert_audit(**BENCH, surface=surface)

    def test_no_value_of_a_preset_is_mixed_in(self):
        self.assertEqual(data('--front-wall-m', '0.6')['inputs'], {'front_wall_m': 0.6})
        self.assertIn('Preset: none', text('--front-wall-m', '0.6'))

    def test_missing_values_are_not_judged(self):
        out = words(text('--front-wall-m', '0.6'))
        for name in ('side_wall', 'floor', 'ceiling', 'sub_crossover', 'workbench'):
            self.assertIn(f'- {name}: ', out)

    def test_a_grid_agrees_with_the_advisor(self):
        for distance in (0.02, 0.3, 0.31, 0.84, 1.43, 5.0):
            for temperature in (-10.0, 20.0, 35.0):
                self.assert_audit(front_wall_m=distance, side_wall_m=1.1, temperature_c=temperature,
                                  sub_crossover_hz=80.0)


class Physics(Case):
    def test_figures_are_those_of_the_functions(self):
        result = data('--front-wall-m', '0.7', '--temperature-c', '7', *options(**BENCH))
        report, item = result['report'], boundary(result)
        self.assertAlmostEqual(report['speed_of_sound_mps'], advisor.speed_of_sound(7), 5)
        for shown, null in zip(item['nulls_hz'], advisor.quarter_wave_nulls_hz(0.7, 7), strict=True):
            self.assertAlmostEqual(shown, null, 5)
        delta = advisor.bench_geometry(*BENCH.values())[2]
        for shown, notch in zip(report['bench']['notches_hz'], advisor.comb_notches_hz(delta, 7), strict=True):
            self.assertAlmostEqual(shown, notch, 5)
        self.assertAlmostEqual(report['bench']['delay_ms'], advisor.arrival_delay_ms(delta, 7), 5)

    def test_known_null(self):
        self.assertAlmostEqual(boundary(data('--front-wall-m', '0.858'))['first_null_hz'], 100, delta=0.1)

    def test_cold_air_lowers_every_null(self):
        cold, warm = (boundary(data('--front-wall-m', '0.84', f'--temperature-c={value}')) for value in (-20, 35))
        for low, high in zip(cold['nulls_hz'], warm['nulls_hz'], strict=True):
            self.assertLess(low, high)
        self.assertEqual(cold['first_null_at_20c_hz'], warm['first_null_at_20c_hz'])

    def test_null_shift_is_that_of_the_speed_of_sound(self):
        cold, warm = (boundary(data('--front-wall-m', '0.84', '--temperature-c', value)) for value in ('0', '20'))
        self.assertAlmostEqual(cold['first_null_hz'] / warm['first_null_hz'],
                               advisor.speed_of_sound(0) / advisor.speed_of_sound(20), 6)

    def test_text_shows_the_shift_only_if_there_is_one(self):
        self.assertIn('(the first one is at 102.1 Hz at 20 C)', words(text('--preset', COLD)))
        self.assertNotIn('the first one is at', text('--preset', MID_BASS))

    def test_cold_air_moves_the_comb_too(self):
        cold, warm = (data('--path-diff-m', '0.2', '--temperature-c', value)['report']['bench']
                      for value in ('0', '30'))
        self.assertLess(cold['first_notch_hz'], warm['first_notch_hz'])
        self.assertGreater(cold['delay_ms'], warm['delay_ms'])


class Equalizer(Case):
    def test_every_gain_is_a_cut(self):
        for name in EXPECTED:
            eq = data('--preset', name)['report']['eq']
            for item in eq['suggestions']:
                self.assertLessEqual(item['gain_db'], 0)
            for item in eq['camilladsp_filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_every_gain_is_a_cut_over_a_grid(self):
        seen = 0
        for front in ('0.1', '0.5', '0.9', '1.5'):
            for side in ('0.2', '0.6', '1.0'):
                suggestions = data('--front-wall-m', front, '--side-wall-m', side)['report']['eq']['suggestions']
                advisor.assert_cut_only(suggestions)
                self.assertTrue(all(item['gain_db'] <= 0 for item in suggestions))
                seen += len(suggestions)
        self.assertGreater(seen, 0)

    def test_no_cut_at_a_null(self):
        for name in EXPECTED:
            report = data('--preset', name)['report']
            nulls = {round(item['first_null_hz'], 1) for item in report['boundaries']}
            self.assertFalse(nulls & {item['freq_hz'] for item in report['eq']['suggestions']})

    def test_text_never_boosts(self):
        for name in EXPECTED:
            out = words(text('--preset', name))
            self.assertIn('Equalizer (cut-only, never boost a null):', out)
            self.assertIn(words(advisor.EQ_WARNINGS[0]), out)

    def test_text_has_cuts_and_skipped_ones(self):
        report, out = data('--preset', FLUSH)['report'], words(text('--preset', FLUSH))
        self.assertEqual(out.count('- Possible cut for '), len(report['eq']['suggestions']))
        for reason in report['eq']['skipped']:
            self.assertIn(f'- No cut for {reason}', out)

    def test_text_without_a_boundary_suggests_no_cut(self):
        self.assertIn('No cut is suggested.', text('--path-diff-m', '0.2'))


class Output(Case):
    def test_json_structure(self):
        self.assertEqual(set(data()), {
            'schema_version', 'kind', 'read_only', 'applied', 'live_sound_changed', 'status', 'exit_code', 'preset',
            'preset_description', 'overrides', 'inputs', 'report', 'values_note'})
        self.assertEqual((data()['schema_version'], data()['kind']), (1, 'speaker_boundary_plan'))

    def test_json_states_that_nothing_was_applied(self):
        for part in (data(), data()['report'], data('--all')):
            self.assertIs(part['applied'], False)
            self.assertIs(part['live_sound_changed'], False)
        self.assertIs(data()['read_only'], True)

    def test_json_round_trip_is_the_function(self):
        for name in EXPECTED:
            plan = planner.build_plan(name)
            self.assertEqual(data('--preset', name), json.loads(json.dumps(plan, allow_nan=False)))

    def test_json_inputs_give_the_same_report(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(advisor.audit_reflections(**result['inputs']).to_dict(), result['report'])

    def test_json_status_is_that_of_the_report(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['status'], result['report']['status'])
            self.assertEqual(result['exit_code'] == 0, result['report']['ok'])

    def test_text_status(self):
        for name, status in EXPECTED.items():
            self.assertIn(f'\nOVERALL STATUS: {status}\n', text('--preset', name))

    def test_text_has_speed_of_sound(self):
        self.assertIn('343.2 m/s at 20 C', text())
        self.assertIn('331.3 m/s at 0 C', text('--preset', COLD))

    def test_text_has_every_boundary(self):
        for name in EXPECTED:
            out = words(text('--preset', name))
            for item in data('--preset', name)['report']['boundaries']:
                self.assertIn(f"{item['boundary'].replace('_', ' ').capitalize()} {item['distance_m']:g} m, zone: "
                              f"{item['zone'].replace('_', ' ')} nulls at "
                              + ', '.join(f'{null:.1f}' for null in item['nulls_hz']) + ' Hz', out)

    def test_text_has_the_bench(self):
        bench, out = data('--preset', STEEL)['report']['bench'], words(text('--preset', STEEL))
        self.assertIn(f"Reflection delay {bench['delay_ms']:.2f} ms", out)
        self.assertIn(f"Reflection level {bench['reflected_to_direct_db']:.1f} dB", out)
        self.assertIn('Comb notches ' + ', '.join(f'{notch:.1f}' for notch in bench['notches_hz']) + ' Hz', out)

    def test_text_of_a_bare_path_difference(self):
        out = words(text('--path-diff-m', '0.2'))
        self.assertIn('Path reflected 0.2 m longer than direct', out)
        self.assertNotIn('Reflection point', out)

    def test_text_with_a_direct_distance(self):
        self.assertIn('Path direct 0.800 m, reflected 1.000 m, 0.2 m longer',
                      words(text('--path-diff-m', '0.2', '--direct-distance-m', '0.8')))

    def test_text_has_every_text_of_the_report(self):
        for name in EXPECTED:
            report, out = data('--preset', name)['report'], words(text('--preset', name))
            for item in report['findings']:
                self.assertIn(words(f"[{item['severity']}] {item['code']}: {item['message']}"), out)
            for part in ('recommendations', 'not_judged', 'assumptions'):
                for line in report[part]:
                    self.assertIn(words(line), out)
            self.assertIn(words(report['safety_note']), out)

    def test_text_without_recommendations(self):
        self.assertIn('Recommendations:\n  - none\n', text())

    def test_text_width(self):
        for line in text('--all').splitlines():
            self.assertLessEqual(len(line), planner.WIDTH)

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for part in (*EXPECTED, *advisor.SURFACES, '--all', '--list-presets', '--json', 'exit status', 'Read-only'):
            self.assertIn(part, out)

    def test_deterministic(self):
        for name in EXPECTED:
            for more in ((), ('--json',)):
                args = ('--preset', name, *more)
                self.assertEqual(call(*args), call.__wrapped__(*args))


class Limits(Case):
    """The smallest and largest value of every option are accepted, and what is just outside is refused."""

    def assert_limits(self, name, **others):
        low, high, _ = advisor.LIMITS[name]
        for value in (low, high):
            result = data(*options(**others), f'{planner.OPTIONS[name]}={value!r}')
            self.assertEqual(result['report']['inputs'][name], value)
        for value in (math.nextafter(low, -math.inf), math.nextafter(high, math.inf)):
            self.assert_refused(*options(**others), f'{planner.OPTIONS[name]}={value!r}', message=planner.OPTIONS[name])

    def test_front_wall(self):
        self.assert_limits('front_wall_m')

    def test_side_wall(self):
        self.assert_limits('side_wall_m')

    def test_floor(self):
        self.assert_limits('floor_m')

    def test_ceiling(self):
        self.assert_limits('ceiling_m')

    def test_temperature(self):
        self.assert_limits('temperature_c', front_wall_m=0.5)

    def test_sub_crossover(self):
        self.assert_limits('sub_crossover_hz', front_wall_m=0.5)

    def test_speaker_height(self):
        self.assert_limits('speaker_height_m', ear_height_m=0.5, horizontal_distance_m=0.9)

    def test_ear_height(self):
        self.assert_limits('ear_height_m', speaker_height_m=0.2, horizontal_distance_m=0.9)

    def test_horizontal_distance(self):
        self.assert_limits('horizontal_distance_m', speaker_height_m=0.2, ear_height_m=0.5)

    def test_path_difference(self):
        self.assert_limits('path_diff_m')

    def test_direct_distance(self):
        self.assert_limits('direct_distance_m', path_diff_m=0.2)

    def test_limiter(self):
        self.assert_limits('limiter_dbfs', front_wall_m=0.5)

    def test_flush_ends_at_30_cm(self):
        self.assertEqual(boundary(data('--front-wall-m', '0.30'))['zone'], 'flush')
        self.assertEqual(boundary(data('--front-wall-m', '0.301'))['zone'], 'mid_bass')


class Invalid(Case):
    def assert_every_number_refuses(self, value, message):
        for name, option in planner.OPTIONS.items():
            if name != 'surface':
                self.assert_refused(f'{option}={value}', message=message)

    def test_nan(self):
        self.assert_every_number_refuses('nan', 'is not a finite number')

    def test_infinity(self):
        self.assert_every_number_refuses('inf', 'is not a finite number')
        self.assert_every_number_refuses('-inf', 'is not a finite number')

    def test_overflow(self):
        self.assert_every_number_refuses('1e999', 'is not from')

    def test_text(self):
        self.assert_every_number_refuses('near', 'is not a finite number')

    def test_empty_and_other_notations(self):
        for value in ('', ' ', '1_0', '0x1', '1,5', '1 m', 'True', '\u0661'):
            self.assert_refused(f'--front-wall-m={value}', message='is not a finite number')

    def test_negative_distances(self):
        for name in (*planner.BOUNDARY_OPTIONS, *planner.BENCH_OPTIONS):
            self.assert_refused(planner.OPTIONS[name], '-1', message='is not from')

    def test_zero_distances(self):
        for name in (*planner.BOUNDARY_OPTIONS, *planner.BENCH_OPTIONS):
            self.assert_refused(planner.OPTIONS[name], '0', message='is not from')

    def test_positive_limiter(self):
        self.assert_refused('--limiter-dbfs', '3', message='--limiter-dbfs')

    def test_unknown_preset(self):
        self.assert_refused('--preset', 'garden-shed', message='garden-shed')

    def test_missing_preset_name(self):
        self.assert_refused('--preset', message='--preset: expected one argument')

    def test_missing_value(self):
        for option in planner.OPTIONS.values():
            self.assert_refused(option, message='expected one argument')

    def test_unknown_surface(self):
        self.assert_refused('--preset', STEEL, '--surface', 'velvet', message='velvet')

    def test_unknown_option(self):
        self.assert_refused('--back-wall-m', '1', message='--back-wall-m')

    def test_abbreviated_options(self):
        for args in (('--front', '1'), ('--pre', FLUSH), ('--list',), ('--al',)):
            self.assert_refused(*args, message='unrecognized arguments')

    def test_positional_argument(self):
        self.assert_refused(FLUSH, message='unrecognized arguments')

    def test_line_breaks_stay_on_one_line(self):
        self.assert_refused('--preset', 'a\nb')
        self.assert_refused('--front-wall-m', '1\n2')

    def test_partial_bench(self):
        for missing in BENCH:
            given = {name: value for name, value in BENCH.items() if name != missing}
            self.assert_refused(*options(**given), message=f'{planner.OPTIONS[missing]}: is required')

    def test_one_height_on_a_preset_without_a_bench(self):
        self.assert_refused('--preset', FLUSH, '--ear-height-m', '0.5', message='--speaker-height-m: is required')

    def test_path_difference_with_heights(self):
        for name, value in BENCH.items():
            self.assert_refused('--path-diff-m', '0.2', *options(**{name: value}), message='--path-diff-m: cannot be')
            self.assert_refused('--preset', STEEL, '--path-diff-m', '0.2', *options(**{name: value}),
                                message='--path-diff-m: cannot be')

    def test_direct_distance_with_the_heights_of_a_preset(self):
        self.assert_refused('--preset', STEEL, '--direct-distance-m', '0.8', message='--direct-distance-m: cannot be')

    def test_direct_distance_alone(self):
        self.assert_refused('--direct-distance-m', '0.8', message='--path-diff-m: is required')

    def test_surface_without_a_bench(self):
        self.assert_refused('--front-wall-m', '0.5', '--surface', 'plywood',
                            message='is required together with surface')

    def test_no_boundary_and_no_bench(self):
        for args in (('--temperature-c', '5'), ('--sub-crossover-hz', '80'), ('--limiter-dbfs=-3',)):
            self.assert_refused(*args, message='--front-wall-m: is required')


class Integration(Case):
    def test_every_plan_is_one_audit(self):
        with mock.patch.object(advisor, 'audit_reflections', wraps=advisor.audit_reflections) as audit:
            planner.build_plan(COLD, {'temperature_c': 10.0})
        audit.assert_called_once_with(front_wall_m=0.84, side_wall_m=1.60, temperature_c=10.0, sub_crossover_hz=80.0)

    def test_the_script_calculates_nothing(self):
        """No multiplication, division, power or constant of the formulas, and no function named like the advisor's."""
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, (ast.BinOp, ast.AugAssign)):
                self.assertNotIsInstance(node.op, (ast.Mult, ast.Div, ast.FloorDiv, ast.Pow), f'line {node.lineno}')
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                self.assertNotIn(node.value, (331.3, 343, 343.2, 273.15))
        functions = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        self.assertFalse(functions & (set(dir(advisor)) - {'main', 'list_presets'}))

    def test_imports_only_the_standard_library_and_the_advisor(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {'argparse', 'json', 'pathlib', 're', 'sys', 'textwrap', 'garage_audio'})


class Process(Case):
    def test_exit_status_of_every_preset(self):
        for name, status in EXPECTED.items():
            with self.subTest(name):
                done = run('--preset', name)
                self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))
                self.assertEqual(done.stdout, text('--preset', name))

    def test_json(self):
        done = run('--json', '--preset', STEEL, '--surface', 'padded_felt')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(strict_json(done.stdout), data('--preset', STEEL, '--surface', 'padded_felt'))

    def test_all(self):
        done = run('--all', '--json')
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(strict_json(done.stdout), data('--all'))

    def test_help_and_listing(self):
        for option in ('--help', '--list-presets'):
            done = run(option)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertIn(FLUSH, done.stdout)

    def test_invalid_inputs(self):
        for args in (('--front-wall-m', 'nan'), ('--front-wall-m', '-1'), ('--preset', 'x'), ('--ear-height-m', '1'),
                     ('--path-diff-m', '0.2', '--ear-height-m', '1'), ('--unknown',), ('--temperature-c', '5')):
            with self.subTest(args):
                done = run(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ERROR)
                self.assertNotIn('Traceback', done.stderr)

    def test_works_from_another_directory_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--json', cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, call('--json')[1], ''))

    def test_leaves_no_bytecode(self):
        run()       # unittest itself may cache this test file, but nothing may cache the script
        self.assertEqual(list(SCRIPT.parent.glob('__pycache__/plan_speaker_boundaries*')), [])

    def test_opens_no_connection_and_no_file_for_writing(self):
        # An audit hook sees every open and every socket from the start of the script on.
        code = ('import runpy, sys\n'
                'def hook(event, args):\n'
                '    if event.startswith(("socket.", "subprocess.", "os.")) and event not in ("os.listdir", '
                '"os.scandir"):\n'
                '        raise RuntimeError(event)\n'
                '    if event == "open" and isinstance(args[1], str) and set(args[1]) & set("wax+"):\n'
                '        raise RuntimeError("write")\n'
                'path = sys.argv[1]\n'
                'sys.argv = [path, "--all", "--json"]\n'
                'sys.addaudithook(hook)\n'
                'runpy.run_path(path, run_name="__main__")\n')
        done = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, cwd=ROOT, timeout=120)
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(strict_json(done.stdout)['status'], 'FAIL')


if __name__ == '__main__':
    unittest.main()
