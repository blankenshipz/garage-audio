#!/usr/bin/env python3
"""SBIR physics, placement search, safety refusals and configurations. Synthetic, no network or device."""
import contextlib
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import sbir_placement_optimizer_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.sbir_placement_optimizer_engine'
GUIDE = ROOT / 'docs/sbir-placement-optimizer-engine.md'
BASE = {'front_wall_m': 0.6, 'baffle_depth_m': 0.25, 'side_wall_m': 0.9, 'floor_m': 1.0, 'ceiling_m': 1.6}
UNSAFE = ('unsafe_boost', 'unsafe_limiter', 'unsafe_geometry')


def run(*args):
    """(exit code, stdout, stderr) of the command line, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, code=None, **changes):
        with self.assertRaises(engine.SbirPlacementError) as caught:
            engine.full_report({**BASE, **changes})
        self.assertIsInstance(caught.exception, ValueError)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception.message


class Physics(Case):
    def test_speed_of_sound(self):
        self.assertAlmostEqual(engine.speed_of_sound(0.0), 331.3)
        self.assertAlmostEqual(engine.speed_of_sound(20.0), 331.3 * math.sqrt(1 + 20 / 273.15))

    def test_quarter_wave(self):
        self.assertAlmostEqual(engine.quarter_wave_null_hz(1.0, 344.0), 86.0)
        self.assertAlmostEqual(engine.quarter_wave_null_hz(0.5, 344.0), 172.0)

    def test_null_uses_20_degrees_by_default(self):
        self.assertAlmostEqual(engine.quarter_wave_null_hz(1.0), engine.speed_of_sound(20.0) / 4)

    def test_harmonics_are_odd(self):
        self.assertEqual(engine.null_harmonics_hz(1.0, 400.0), [100.0, 300.0, 500.0, 700.0, 900.0])

    def test_no_harmonics_above_the_limit(self):
        self.assertEqual(engine.null_harmonics_hz(0.05, 344.0), [])

    def test_warmer_air_raises_the_null(self):
        cold, warm = (engine.analyze({**BASE, 'temperature_c': t})['surfaces'][0]['null_hz'] for t in (-10.0, 35.0))
        self.assertAlmostEqual(warm / cold, math.sqrt((273.15 + 35) / (273.15 - 10)), places=3)

    def test_baffle_depth_counts_for_the_front_wall_only(self):
        rows = {row['surface']: row['path_m'] for row in engine.analyze(BASE)['surfaces']}
        self.assertEqual(rows, {'front_wall': 0.85, 'side_wall': 0.9, 'floor': 1.0, 'ceiling': 1.6})

    def test_single_surface_null_depth(self):
        self.assertAlmostEqual(engine.level_db(100.0, [('floor', 1.0, 0.9)], 400.0), -20.0)

    def test_harmonic_is_as_deep_as_the_null(self):
        wall = [('floor', 1.0, 0.9)]
        self.assertAlmostEqual(engine.level_db(300.0, wall, 400.0), engine.level_db(100.0, wall, 400.0))

    def test_reinforcement_at_half_wave(self):
        self.assertAlmostEqual(engine.level_db(200.0, [('floor', 1.0, 1.0)], 400.0), 20 * math.log10(2))

    def test_perfect_cancellation_is_clamped(self):
        self.assertEqual(engine.level_db(100.0, [('floor', 1.0, 1.0)], 400.0), engine.FLOOR_DB)

    def test_no_reflection_is_flat(self):
        self.assertEqual(engine.level_db(123.0, [('floor', 1.0, 0.0)], 400.0), 0.0)

    def test_superposition(self):
        # Both nulls at 100 Hz: 1 - 0.3 - 0.4 = 0.3.
        self.assertAlmostEqual(engine.level_db(100.0, [('floor', 1.0, 0.3), ('side_wall', 1.0, 0.4)], 400.0),
                               20 * math.log10(0.3))

    def test_two_surfaces_are_deeper_than_one(self):
        one = engine.worst_notch([('floor', 1.0, 0.4)], 400.0)
        two = engine.worst_notch([('floor', 1.0, 0.4), ('side_wall', 1.0, 0.4)], 400.0)
        self.assertLess(two['depth_db'], one['depth_db'] - 5)

    def test_worst_notch_finds_the_null(self):
        notch = engine.worst_notch([('floor', 1.0, 0.99)], 400.0, (60.0, 250.0))   # below the third harmonic
        self.assertAlmostEqual(notch['freq_hz'], 100.0, places=2)
        self.assertAlmostEqual(notch['depth_db'], -40.0, places=2)

    def test_worst_notch_stays_in_the_band(self):
        self.assertAlmostEqual(engine.worst_notch([('floor', 2.0, 0.9)], 400.0, (60.0, 90.0))['freq_hz'], 60.0,
                               places=1)

    def test_grid(self):
        grid = engine.log_grid(20.0, 1000.0)
        self.assertEqual((grid[0], grid[-1]), (20.0, 1000.0))
        self.assertAlmostEqual(grid[1] / grid[0], grid[-1] / grid[-2])

    def test_response_covers_20_to_1000_hz(self):
        rows = engine.analyze(BASE)['response']
        self.assertEqual((rows[0]['freq_hz'], rows[-1]['freq_hz']), (20.0, 1000.0))


class Loading(Case):
    def loading(self, *distances, reflection=0.9, name=None):
        names = [name] * len(distances) if name else engine.SURFACES
        return engine.boundary_loading([(n, d, reflection) for n, d in zip(names, distances)], 343.0)

    def test_steps(self):
        for count, space in enumerate(('full-space', 'half-space', 'quarter-space', 'eighth-space')):
            with self.subTest(count=count):
                result = self.loading(*[0.3] * count, *[3.0] * (3 - count))
                self.assertEqual((result['gain_db'], result['space']), (3.0 * count, space))

    def test_never_above_nine(self):
        self.assertEqual(self.loading(0.3, 0.3, 0.3, 0.3, 0.3)['gain_db'], 9.0)

    def test_threshold_is_an_eighth_wave(self):
        edge = 343.0 / 60 / 8
        self.assertEqual(self.loading(edge - 0.001)['gain_db'], 3.0)
        self.assertEqual(self.loading(edge + 0.001)['gain_db'], 0.0)

    def test_treated_surface_and_bench_do_not_count(self):
        self.assertEqual(self.loading(0.3, reflection=0.2)['gain_db'], 0.0)
        self.assertEqual(self.loading(0.3, name='bench')['gain_db'], 0.0)

    def test_loading_becomes_a_shelf_cut(self):
        report = engine.analyze({'front_wall_m': 0.2, 'side_wall_m': 0.3, 'floor_m': 0.4})
        self.assertEqual(report['loading']['gain_db'], 9.0)
        shelf = report['compensation']['filters'][0]
        self.assertEqual((shelf['type'], shelf['gain_db']), ('Lowshelf', -9.0))
        self.assertLessEqual(shelf['q'], engine.MAX_SHELF_Q)


class Placement(Case):
    def test_never_worse(self):
        for gap in (0.02, 0.1, 0.33, 0.6, 1.0, 2.0):
            for objective in engine.OBJECTIVES:
                with self.subTest(gap=gap, objective=objective):
                    result = engine.optimize_placement({**BASE, 'front_wall_m': gap, 'objective': objective})
                    self.assertGreaterEqual(result['improvement_db'], 0.0)

    def test_improves_a_bad_position(self):
        result = engine.optimize_placement(engine.get_preset('stand_mount_2_1_sub_80hz'))
        self.assertTrue(result['move'])
        self.assertGreater(result['improvement_db'], 3.0)

    def test_improvement_is_the_difference(self):
        result = engine.optimize_placement(BASE)
        self.assertAlmostEqual(result['improvement_db'], result['recommended']['worst_notch']['depth_db']
                               - result['current']['worst_notch']['depth_db'], places=2)

    def test_stays_inside_the_bounds(self):
        moved = engine.optimize_placement({**BASE, 'front_bounds_m': [0.3, 0.4], 'side_bounds_m': [1.0, 1.2]})
        gaps = moved['recommended']['distances_m']
        self.assertTrue(moved['move'])
        self.assertTrue(0.3 <= gaps['front_wall'] <= 0.4 or gaps['front_wall'] == 0.6)
        self.assertTrue(1.0 <= gaps['side_wall'] <= 1.2 or gaps['side_wall'] == 0.9)

    def test_rear_wall_moves_the_other_way(self):
        result = engine.optimize_placement({**BASE, 'rear_wall_m': 4.0})
        for item in (result['current'], result['recommended']):
            gaps = item['distances_m']
            self.assertAlmostEqual(gaps['front_wall'] + gaps['rear_wall'], 4.6)

    def test_floor_keeps_the_room_height(self):
        result = engine.optimize_placement({**BASE, 'bench_m': 0.3, 'front_bounds_m': [0.6, 0.6],
                                            'floor_bounds_m': [0.8, 1.5]})
        gaps = result['recommended']['distances_m']
        self.assertAlmostEqual(gaps['floor'] + gaps['ceiling'], 2.6)
        self.assertAlmostEqual(gaps['floor'] - gaps['bench'], 0.7)

    def test_null_above_the_directional_frequency(self):
        result = engine.optimize_placement({'front_wall_m': 0.5, 'baffle_depth_m': 0.08, 'baffle_width_m': 0.4,
                                            'objective': 'null_out_of_band', 'front_bounds_m': [0.02, 0.5]})
        self.assertTrue(result['objective_met'])
        self.assertEqual(result['recommended']['front_null_position'], 'above_directional')
        self.assertEqual(result['recommended']['mount'], 'flush')

    def test_null_below_the_crossover(self):
        result = engine.optimize_placement({'front_wall_m': 0.5, 'baffle_depth_m': 0.3, 'crossover_hz': 80.0,
                                            'objective': 'null_out_of_band'})
        self.assertEqual(result['recommended']['front_null_position'], 'below_crossover')
        self.assertLessEqual(result['recommended']['front_null_hz'], 80.0)

    def test_unreachable_objective_is_said(self):
        result = engine.optimize_placement({**BASE, 'objective': 'null_out_of_band', 'front_bounds_m': [0.4, 0.6]})
        self.assertFalse(result['objective_met'])

    def test_crossover_raises_the_band(self):
        self.assertEqual(engine.optimize_placement({**BASE, 'crossover_hz': 90.0})['band_hz'], [90.0, 300.0])
        self.assertEqual(engine.optimize_placement(BASE)['band_hz'], [60.0, 300.0])

    def test_stays_when_nothing_is_better(self):
        result = engine.optimize_placement({**BASE, 'front_bounds_m': [0.6, 0.6]})
        self.assertFalse(result['move'])
        self.assertEqual(result['current'], result['recommended'])

    def test_deterministic(self):
        self.assertEqual(engine.full_report(BASE), engine.full_report(BASE))

    def test_compensation_for_the_recommended_place(self):
        profile = {**engine.get_preset('corner_bookshelf'), 'front_bounds_m': [0.8, 1.2]}
        now = engine.analyze(profile)['compensation']
        then = engine.analyze({**profile, 'compensate_for': 'recommended'})['compensation']
        self.assertEqual((now['filters'][0]['gain_db'], then['filters'][0]['gain_db']), (-6.0, -3.0))


class Refusals(Case):
    def test_boosts(self):
        for kind in ('Peaking', 'Lowshelf'):
            for gain in (0.01, 6.0, math.inf):
                with self.subTest(kind=kind, gain=gain):
                    self.refused('boost_refused', eq=[{'type': kind, 'freq_hz': 100.0, 'q': 0.7, 'gain_db': gain}])

    def test_boosting_shelf(self):
        self.refused('boost_refused', shelf_gain_db=3.0)

    def test_nan_gain(self):
        self.refused(eq=[{'type': 'Peaking', 'freq_hz': 100.0, 'q': 1.0, 'gain_db': math.nan}])

    def test_other_filter_type(self):
        self.refused(eq=[{'type': 'Highshelf', 'freq_hz': 100.0, 'q': 0.5, 'gain_db': -1.0}])

    def test_cut_is_accepted(self):
        cut = {'type': 'Peaking', 'freq_hz': 150.0, 'q': 2.0, 'gain_db': -4.0}
        self.assertIn(cut, engine.full_report({**BASE, 'eq': [cut]})['compensation']['filters'])

    def test_shelf_q(self):
        self.refused('out_of_range', shelf_q=0.7072)
        self.refused('out_of_range', eq=[{'type': 'Lowshelf', 'freq_hz': 100.0, 'q': 0.8, 'gain_db': -3.0}])
        self.assertEqual(engine.validate_profile({**BASE, 'shelf_q': 0.7071})['shelf_q'], 0.7071)

    def test_shelf_without_loading(self):
        self.refused('no_loading', shelf_gain_db=-3.0)

    def test_limiter(self):
        for value in (-12.1, 0.0, -0.05, 1.0, math.nan):
            with self.subTest(value=value):
                self.refused('out_of_range', limiter_dbfs=value)
        for value in (-12.0, -0.1):
            self.assertEqual(engine.full_report({**BASE, 'limiter_dbfs': value})['compensation']['limiter_dbfs'], value)

    def test_subsonic_floor(self):
        self.assertEqual(engine.subsonic_floor_hz(), 18.0)
        self.assertEqual(engine.subsonic_floor_hz(20.0), 18.0)
        self.assertAlmostEqual(engine.subsonic_floor_hz(40.0), 28.0)

    def test_subsonic_below_the_floor(self):
        self.refused('unsafe_subsonic', port_tuning_hz=40.0, subsonic_hz=27.9)
        self.refused('unsafe_subsonic', subsonic_hz=17.9)

    def test_subsonic_default_is_never_below_the_floor(self):
        for tuning in (10.0, 25.0, 31.37, 33.333, 47.11, 100.0):
            with self.subTest(tuning=tuning):
                corner = engine.validate_profile({**BASE, 'port_tuning_hz': tuning})['subsonic_hz']
                self.assertGreaterEqual(corner, engine.subsonic_floor_hz(tuning))

    def test_subsonic_above_the_crossover(self):
        self.refused('unsafe_subsonic', crossover_hz=50.0, subsonic_hz=60.0)

    def test_reflection(self):
        for value in (-0.01, 1.01, math.nan, math.inf):
            with self.subTest(value=value):
                self.refused('out_of_range', reflections={'floor': value})
        self.refused(reflections={'window': 0.5})

    def test_distances(self):
        for name in ('front_wall_m', 'side_wall_m', 'floor_m', 'ceiling_m', 'rear_wall_m', 'bench_m'):
            for value in (0.0, -1.0, math.nan, math.inf):
                with self.subTest(name=name, value=value):
                    self.assertTrue(self.refused('out_of_range', **{name: value}).startswith(name))

    def test_wrong_types(self):
        for value in (True, '0.6', [0.6]):
            with self.subTest(value=value):
                self.refused(front_wall_m=value)

    def test_room_height(self):
        self.refused('invalid_geometry', floor_m=0.5, ceiling_m=0.5)

    def test_bench_below_the_floor(self):
        self.refused('invalid_geometry', bench_m=1.0)

    def test_bounds(self):
        self.refused('invalid_geometry', front_bounds_m=[1.0, 0.5])
        self.refused(front_bounds_m=[1.0])
        self.refused(front_bounds_m=[-1.0, 1.0])
        with self.assertRaises(engine.SbirPlacementError):
            engine.analyze({'front_wall_m': 0.5, 'side_bounds_m': [0.5, 1.0]})

    def test_front_wall_is_required_and_fields_are_known(self):
        for profile in ({}, {'front_wall_m': 0.5, 'depth': 1}, None):
            with self.subTest(profile=profile), self.assertRaises(engine.SbirPlacementError):
                engine.analyze(profile)

    def test_filter_guard(self):
        def biquad(**values):
            return {'x': {'type': 'Biquad', 'parameters': values}}
        for filters in (biquad(type='Peaking', gain=1.0, q=1.0), biquad(type='Lowshelf', gain=-1.0, q=1.0),
                        {'x': {'type': 'Limiter', 'parameters': {'clip_limit': 0.0}}}):
            with self.subTest(filters=filters), self.assertRaises(engine.SbirPlacementError):
                engine.assert_safe_filters(filters)


class Configuration(Case):
    def check(self, profile):
        dsp = engine.dsp_config(profile)
        lint = lint_dsp_config(dsp['config'], **dsp['lint']['options'])
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        return dsp

    def test_safe_presets_pass_the_linter(self):
        for name in engine.SAFE_PRESETS:
            for place in ('current', 'recommended'):
                with self.subTest(name=name, place=place):
                    self.check({**engine.get_preset(name), 'compensate_for': place})

    def test_limiter_is_last_on_every_output(self):
        for name in engine.SAFE_PRESETS:
            config = self.check(engine.get_preset(name))['config']
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertEqual({step['names'][-1] for step in steps}, {'output_limiter'})
            self.assertEqual(sorted(channel for step in steps for channel in step['channels']),
                             list(range(config['devices']['playback']['channels'])))

    def test_no_gain_above_zero(self):
        for name in engine.SAFE_PRESETS:
            for item in self.check(engine.get_preset(name))['config']['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)

    def test_ported_mains(self):
        dsp = self.check({'front_wall_m': 0.2, 'side_wall_m': 0.3, 'floor_m': 0.4, 'port_tuning_hz': 45.0})
        self.assertEqual(dsp['config']['filters']['subsonic']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 31.5, 'order': 4})
        self.assertEqual(dsp['config']['pipeline'][0]['names'][0], 'subsonic')

    def test_subwoofer(self):
        dsp = self.check({**BASE, 'front_wall_m': 0.1, 'crossover_hz': 80.0, 'port_tuning_hz': 30.0})
        mains, sub = dsp['config']['pipeline'][1:]
        self.assertIn('cut_1', mains['names'])
        self.assertEqual(sub['names'], ['subsonic', 'sub_lowpass', 'output_limiter'])

    def test_yaml_text(self):
        text = engine.dsp_config(engine.get_preset('corner_bookshelf'))['yaml']
        for part in ('hw:PROGRAM_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER', 'clip_limit: -3.0', 'type: "Lowshelf"'):
            self.assertIn(part, text)


class CommandLine(Case):
    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for form in ((), ('--json',), ('--emit-yaml',)):
                with self.subTest(name=name, form=form):
                    code, out, err = run('--preset', name, *form)
                    self.assertEqual((code, out), (2, ''))
                    self.assertTrue(err)

    def test_json_error(self):
        error = json.loads(run('--preset', 'unsafe_boost', '--json')[2])['error']
        self.assertEqual(error['code'], 'boost_refused')

    def test_safe_presets_exit_0(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name=name):
                code, out, err = run('--preset', name, '--json')
                self.assertEqual((code, err), (0, ''))
                report = json.loads(out)
                self.assertEqual(report['dsp']['lint']['verdict'], 'pass')
                self.assertGreaterEqual(report['placement']['improvement_db'], 0.0)

    def test_list(self):
        rows = json.loads(run('--list-presets', '--json')[1])['presets']
        self.assertEqual([row['name'] for row in rows if row['refused']], list(UNSAFE))
        self.assertEqual(len(run('--list-presets')[1].splitlines()), len(rows))

    def test_all(self):
        code, out, _ = run('--all', '--json')
        report = json.loads(out)
        self.assertEqual((code, set(report['reports']), set(report['refused'])),
                         (0, set(engine.SAFE_PRESETS), set(UNSAFE)))
        self.assertEqual(run('--all')[0], 0)
        self.assertEqual(run('--all', '--emit-yaml')[1].count('---\n'), len(engine.SAFE_PRESETS))

    def test_explicit_options(self):
        code, out, _ = run('--front-wall-m', '0.5', '--floor-m', '1', '--reflection', 'floor=0.97', '--eq',
                           'Peaking:120:2:-3', '--front-bounds-m', '0.1:0.6', '--json')
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(report['inputs']['reflections']['floor'], 0.97)
        self.assertEqual(report['compensation']['filters'][-1]['gain_db'], -3.0)

    def test_options_go_on_top_of_a_preset(self):
        report = json.loads(run('--preset', 'corner_bookshelf', '--front-wall-m', '0.4', '--json')[1])
        self.assertEqual(report['inputs']['front_wall_m'], 0.4)

    def test_bad_command_lines(self):
        for args in ((), ('--preset', 'nope'), ('--front-wall-m', 'nan'), ('--front-wall-m', '-1'), ('--what',),
                     ('--front-wall-m', '0.5', '--eq', 'Peaking:100:1'), ('--front-wall-m', '0.5', '--limiter-dbfs', '0'),
                     ('--front-wall-m', '0.5', '--eq', 'Peaking:100:1:3'), ('--all', '--front-wall-m', '1')):
            with self.subTest(args=args):
                self.assertEqual(run(*args)[0], 2)

    def test_as_a_module(self):
        for name, code in (('corner_bookshelf', 0), ('unsafe_limiter', 2)):
            result = subprocess.run([sys.executable, '-m', MODULE, '--preset', name], cwd=ROOT, capture_output=True,
                                    text=True, timeout=60)
            self.assertEqual(result.returncode, code, result.stderr)


class Guide(Case):
    def test_examples_are_the_real_output(self):
        blocks = re.findall(r'```console\n\$ python3 -m (\S+) ([^\n]*)\n(.*?)```', GUIDE.read_text(encoding='utf-8'),
                            re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for module, args, shown in blocks:
            with self.subTest(args=args):
                _, out, err = run(*shlex.split(args))
                self.assertEqual(module, MODULE)
                self.assertEqual(out + err, shown)


if __name__ == '__main__':
    unittest.main()
