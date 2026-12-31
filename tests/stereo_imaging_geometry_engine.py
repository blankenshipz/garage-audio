"""Stereo imaging geometry engine: closed forms, class limits, refusals, DSP configuration, CLI and guide.

Synthetic, standard library only.
"""
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import re
import shlex
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import stereo_imaging_geometry_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.stereo_imaging_geometry_engine'
SAFE = ('symmetric_60deg_workbench', 'off_axis_right_bench_seat', 'asymmetric_left_concrete_wall_right_open_bay',
        'wide_two_car_overhead_mounts')
UNSAFE = ('unsafe_delay_exceeds_20ms', 'unsafe_positive_balance_boost')
C20 = 331.3 + 0.606 * 20
LEFT, RIGHT, CENTER = (-1.0, 0.0, 1.2), (1.0, 0.0, 1.2), (0.0, -math.sqrt(3.0), 1.2)
OFF_RIGHT, OFF_LEFT = (0.8, -2.0, 1.2), (-0.8, -2.0, 1.2)
NOT_NUMBERS = (float('nan'), float('inf'), float('-inf'), True, '1', None, [1.0], 1j)


def run(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(arguments))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def seat(listener=CENTER, **values):
    return engine.analyze(LEFT, RIGHT, listener, **values)


def filters(report, kind):
    return {name: item['parameters'] for name, item in report['config']['filters'].items() if item['type'] == kind}


class Case(unittest.TestCase):
    def refused(self, code, function, *args, **kwargs):
        with self.assertRaises(engine.ImagingError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.exit_code, 2)
        if code:
            self.assertEqual(caught.exception.code, code)

    def cli_refused(self, *arguments):
        code, out, err = run(*arguments)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        return err


class SpeedOfSound(Case):
    def test_default_is_20_c(self):
        self.assertAlmostEqual(engine.speed_of_sound(), 343.42, places=9)

    def test_formula(self):
        for temp in (-40, -10.5, 0, 15, 35.0, 60):
            self.assertAlmostEqual(engine.speed_of_sound(temp), 331.3 + 0.606 * temp, places=9)

    def test_outside_range_is_refused(self):
        for temp in (-40.1, 60.1, -273.15, 1000):
            self.refused('out_of_range', engine.speed_of_sound, temp)

    def test_not_a_number_is_refused(self):
        for temp in NOT_NUMBERS:
            self.refused('invalid_value', engine.speed_of_sound, temp)

    def test_cold_air_needs_more_delay(self):
        cold, warm = (seat(OFF_RIGHT, temp_c=temp)['imaging']['delta_t_ms'] for temp in (-10, 30))
        self.assertGreater(cold, warm)


class Triangle(Case):
    def test_equilateral_is_60_degrees(self):
        self.assertAlmostEqual(engine.triangle(LEFT, RIGHT, CENTER)[3], 60.0, places=9)

    def test_equilateral_distances(self):
        for distance in engine.triangle(LEFT, RIGHT, CENTER)[:3]:
            self.assertAlmostEqual(distance, 2.0, places=12)

    def test_height_counts(self):
        d_l, d_r, d_lr, _ = engine.triangle((0, 0, 3), (4, 0, 0), (0, 0, 0))
        self.assertEqual((d_l, d_r, d_lr), (3.0, 4.0, 5.0))

    def test_right_angle(self):
        self.assertAlmostEqual(engine.triangle((0, 0, 3), (4, 0, 0), (0, 0, 0))[3], 90.0, places=9)

    def test_rotated_equilateral_in_3d(self):
        self.assertAlmostEqual(engine.triangle((1, 0, 0), (0, 1, 0), (0, 0, 1))[3], 60.0, places=9)

    def test_moving_everything_changes_nothing(self):
        moved = [tuple(a + b for a, b in zip(point, (3.0, -4.0, 0.5))) for point in (LEFT, RIGHT, OFF_RIGHT)]
        for a, b in zip(engine.triangle(LEFT, RIGHT, OFF_RIGHT), engine.triangle(*moved)):
            self.assertAlmostEqual(a, b, places=9)

    def test_listener_between_speakers_is_180(self):
        self.assertAlmostEqual(engine.triangle((-0.1, 0.1, 0), (0.3, -0.3, 0), (0, 0, 0))[3], 180.0, places=4)

    def test_same_direction_is_0(self):
        self.assertAlmostEqual(engine.triangle((0.1, 0.2, 0.3), (0.3, 0.6, 0.9), (0, 0, 0))[3], 0.0, places=4)

    def test_coincident_left_and_listener(self):
        self.refused('coincident_positions', engine.triangle, LEFT, RIGHT, LEFT)

    def test_coincident_right_and_listener(self):
        self.refused('coincident_positions', engine.triangle, LEFT, RIGHT, RIGHT)

    def test_coincident_speakers(self):
        self.refused('coincident_positions', engine.triangle, LEFT, LEFT, CENTER)

    def test_bad_coordinates(self):
        for value in NOT_NUMBERS:
            for index in range(3):
                points = [LEFT, RIGHT, CENTER]
                points[index] = (0.5, value, 0.5)
                with self.subTest(value=value, index=index):
                    self.refused('invalid_value', engine.triangle, *points)

    def test_wrong_shape(self):
        for value in (None, 1.0, 'abc', (1, 2), (1, 2, 3, 4), {}):
            self.refused('invalid_value', engine.triangle, value, RIGHT, CENTER)

    def test_far_coordinates(self):
        self.refused('out_of_range', engine.triangle, (-100.1, 0, 0), RIGHT, CENTER)


class AngleClass(Case):
    def check(self, expected, *angles):
        for angle in angles:
            self.assertEqual(engine.classify_angle(angle), expected, angle)

    def test_ideal(self):
        self.check('ideal', 58.0, 60.0, 62.0)

    def test_good(self):
        self.check('good', 45.0, 57.99, 62.01, 70.0)

    def test_narrow(self):
        self.check('narrow', 0.0, 20.0, 39.99)

    def test_slightly_narrow(self):
        self.check('slightly_narrow', 40.0, 44.99)

    def test_slightly_wide(self):
        self.check('slightly_wide', 70.01, 80.0)

    def test_hole_in_the_middle(self):
        self.check('hole_in_the_middle', 80.01, 120.0, 180.0)

    def test_report_advises_on_a_bad_angle(self):
        for listener, expected in (((0, -5, 1.2), 'narrow'), ((0, -0.8, 1.2), 'hole_in_the_middle')):
            report = seat(listener)
            self.assertEqual(report['geometry']['angle_class'], expected)
            self.assertEqual(len(report['advice']), 1)


class PhantomClass(Case):
    def test_limits(self):
        for delta, expected in ((0.0, 'centered'), (0.1499, 'centered'), (0.15, 'slight_pull'),
                                (0.5999, 'slight_pull'), (0.6, 'haas_collapsed'), (20.0, 'haas_collapsed')):
            self.assertEqual(engine.classify_phantom(delta), expected, delta)

    def test_negative_is_refused(self):
        self.refused('invalid_value', engine.classify_phantom, -0.1)

    def test_geometry_on_both_sides_of_the_collapse(self):
        for delta, expected in ((0.59, 'slight_pull'), (0.61, 'haas_collapsed')):
            extra = delta * C20 / 1000
            report = engine.analyze((-2.0 - extra, 0, 0), (2.0, 0, 0), (0, 0, 0))
            self.assertAlmostEqual(report['imaging']['delta_t_ms'], delta, places=6)
            self.assertEqual(report['imaging']['phantom_class'], expected)

    def test_centered_pulls_nowhere(self):
        imaging = seat((0.01, -1.7, 1.2))['imaging']
        self.assertEqual((imaging['phantom_class'], imaging['closer_speaker'], imaging['pulls_toward']),
                         ('centered', 'right', None))


class Recentering(Case):
    def test_symmetric_needs_nothing(self):
        report = seat()
        self.assertEqual((report['imaging']['delta_t_ms'], report['imaging']['delta_spl_db']), (0.0, 0.0))
        self.assertIsNone(report['imaging']['closer_speaker'])
        self.assertEqual(set(report['config']['filters']), {'output_limiter'})

    def test_rounding_noise_is_symmetric(self):
        for depth in (0.7, 1.1, 1.9, 3.3):
            report = engine.analyze((-0.1 - 0.2, 0, 0), (0.3, 0, 0), (0, -depth, 0))
            self.assertIsNone(report['imaging']['closer_speaker'])

    def test_delta_formulas(self):
        d_l, d_r = math.hypot(1.8, 2.0), math.hypot(0.2, 2.0)
        imaging = seat(OFF_RIGHT)['imaging']
        self.assertAlmostEqual(imaging['delta_t_ms'], 1000 * (d_l - d_r) / C20, places=6)
        self.assertAlmostEqual(imaging['delta_spl_db'], 20 * math.log10(d_l / d_r), places=6)

    def test_double_distance_is_6_02_db(self):
        imaging = engine.analyze((-1, 0, 0), (2, 0, 0), (0, 0, 0))['imaging']
        self.assertAlmostEqual(imaging['delta_spl_db'], 6.0206, places=4)

    def test_right_seat_corrects_only_right(self):
        report = seat(OFF_RIGHT)
        self.assertEqual(report['imaging']['pulls_toward'], 'right')
        self.assertEqual(report['channels']['left'], {'delay_ms': 0.0, 'trim_db': 0.0, 'shelf': None})
        self.assertEqual(report['channels']['right']['delay_ms'], report['imaging']['delta_t_ms'])
        self.assertEqual(report['channels']['right']['trim_db'], -report['imaging']['delta_spl_db'])

    def test_left_seat_is_the_mirror_image(self):
        left, right = seat(OFF_LEFT), seat(OFF_RIGHT)
        self.assertEqual(left['imaging']['pulls_toward'], 'left')
        self.assertEqual(left['channels']['left'], right['channels']['right'])
        self.assertEqual(left['channels']['right'], right['channels']['left'])

    def test_signs_over_many_seats(self):
        for step in range(-12, 13):
            report = seat((step / 4, -1.5, 1.0))
            for side, channel in report['channels'].items():
                self.assertTrue(0.0 <= channel['delay_ms'] <= 20.0)
                self.assertLessEqual(channel['trim_db'], 0.0)
                if side != report['imaging']['closer_speaker']:
                    self.assertEqual((channel['delay_ms'], channel['trim_db']), (0.0, 0.0))

    def test_no_negative_zero(self):
        self.assertNotIn('-0.0,', json.dumps(seat()))

    def test_arrivals_match_after_the_correction(self):
        report = seat(OFF_RIGHT)
        geometry, right = report['geometry'], report['channels']['right']
        self.assertAlmostEqual(geometry['d_l_m'] / C20 * 1000, geometry['d_r_m'] / C20 * 1000 + right['delay_ms'],
                               places=4)
        self.assertAlmostEqual(-20 * math.log10(geometry['d_l_m']),
                               -20 * math.log10(geometry['d_r_m']) + right['trim_db'], places=4)

    def test_overrides_apply_to_the_closer_speaker(self):
        channels = seat(OFF_LEFT, delay_ms=1.5, trim_db=-2.0)['channels']
        self.assertEqual((channels['left']['delay_ms'], channels['left']['trim_db']), (1.5, -2.0))
        self.assertEqual((channels['right']['delay_ms'], channels['right']['trim_db']), (0.0, 0.0))

    def test_override_without_a_closer_speaker(self):
        self.refused('no_closer_speaker', seat, delay_ms=1.0)
        self.refused('no_closer_speaker', seat, trim_db=-1.0)
        self.assertTrue(seat(delay_ms=0.0, trim_db=0.0)['ok'])


class Walls(Case):
    def test_boundary_frequency(self):
        for distance in (0.1, 0.4, 1.0, 2.5):
            self.assertAlmostEqual(engine.boundary_frequency_hz(distance), C20 / (4 * distance), places=9)

    def test_boundary_frequency_follows_temperature(self):
        self.assertAlmostEqual(engine.boundary_frequency_hz(0.5, 0), 331.3 / 2, places=9)

    def test_open_side(self):
        for value in (None, 'open'):
            self.assertIsNone(engine.boundary_frequency_hz(value))
            self.assertEqual(engine.boundary_gain_db(value), 0.0)

    def test_gain_model(self):
        self.assertAlmostEqual(engine.boundary_gain_db(1.0), 6.0 / math.e, places=9)

    def test_gain_falls_with_distance_and_stays_below_6_db(self):
        gains = [engine.boundary_gain_db(distance) for distance in (0.1, 0.3, 1, 3, 10, 30)]
        self.assertEqual(gains, sorted(gains, reverse=True))
        self.assertTrue(all(0 < gain < 6 for gain in gains))

    def test_left_wall_gets_the_shelf(self):
        report = seat(left_wall_dist_m=0.4)
        shelf = report['channels']['left']['shelf']
        self.assertAlmostEqual(shelf['gain_db'], -6 * math.exp(-0.4), places=6)
        self.assertAlmostEqual(shelf['freq_hz'], C20 / 1.6, places=4)
        self.assertEqual(shelf['q'], 0.7071)
        self.assertIsNone(report['channels']['right']['shelf'])

    def test_right_wall_gets_the_shelf(self):
        report = seat(left_wall_dist_m='open', right_wall_dist_m=0.4)
        self.assertIsNone(report['channels']['left']['shelf'])
        self.assertEqual(report['walls']['loaded_speaker'], 'right')
        self.assertLess(report['channels']['right']['shelf']['gain_db'], 0)

    def test_two_walls_cut_only_the_difference(self):
        report = seat(left_wall_dist_m=1.2, right_wall_dist_m=0.5)
        self.assertAlmostEqual(report['channels']['right']['shelf']['gain_db'],
                               6 * (math.exp(-1.2) - math.exp(-0.5)), places=6)
        self.assertIsNone(report['channels']['left']['shelf'])

    def test_equal_or_open_walls_get_no_shelf(self):
        for distance in (None, 0.4, 2.0):
            report = seat(left_wall_dist_m=distance, right_wall_dist_m=distance)
            self.assertIsNone(report['walls']['loaded_speaker'])
            self.assertEqual(filters(report, 'Biquad'), {})

    def test_tiny_difference_gets_no_shelf(self):
        self.assertIsNone(seat(left_wall_dist_m=5.0)['channels']['left']['shelf'])

    def test_shelf_and_recentering_can_be_on_different_sides(self):
        channels = seat(OFF_RIGHT, left_wall_dist_m=0.4)['channels']
        self.assertIsNotNone(channels['left']['shelf'])
        self.assertEqual(channels['left']['delay_ms'], 0.0)
        self.assertGreater(channels['right']['delay_ms'], 0.0)

    def test_shelf_options(self):
        shelf = seat(left_wall_dist_m=0.4, shelf_q=0.5, shelf_gain_db=-2.0)['channels']['left']['shelf']
        self.assertEqual((shelf['q'], shelf['gain_db']), (0.5, -2.0))

    def test_shelf_gain_without_a_loaded_speaker(self):
        self.refused('no_loaded_speaker', seat, shelf_gain_db=-2.0)

    def test_bad_wall_distances(self):
        for side in ('left_wall_dist_m', 'right_wall_dist_m'):
            for value in (-0.5, 0.0, 0.05, 30.1):
                self.refused('out_of_range', seat, **{side: value})
            for value in (float('nan'), float('inf'), True, 'closed', [1]):
                self.refused('invalid_value', seat, **{side: value})


class Refusals(Case):
    def test_calculated_delay_above_20_ms(self):
        self.refused('delay_out_of_range', engine.analyze, (-1, 0, 0), (8.5, 0, 0), (0, 0, 0))

    def test_calculated_delay_just_below_20_ms(self):
        extra = 19.99 * C20 / 1000
        report = engine.analyze((-2, 0, 0), (2 + extra, 0, 0), (0, 0, 0))
        self.assertAlmostEqual(report['channels']['left']['delay_ms'], 19.99, places=6)

    def test_requested_delay(self):
        for value in (-0.001, 20.001, 1000.0):
            self.refused('delay_out_of_range', seat, OFF_RIGHT, delay_ms=value)
        for value in (0.0, 20.0):
            self.assertEqual(seat(OFF_RIGHT, delay_ms=value)['channels']['right']['delay_ms'], value)

    def test_positive_trim(self):
        for value in (0.001, 3.0, 100):
            self.refused('boost_refused', seat, OFF_RIGHT, trim_db=value)

    def test_positive_shelf_gain(self):
        self.refused('boost_refused', seat, left_wall_dist_m=0.4, shelf_gain_db=0.1)

    def test_positive_gain_is_refused_even_where_it_is_not_used(self):
        self.refused('boost_refused', seat, trim_db=1.0)
        self.refused('boost_refused', seat, shelf_gain_db=1.0)

    def test_extreme_cut(self):
        self.refused('out_of_range', seat, OFF_RIGHT, trim_db=-24.1)
        self.refused('out_of_range', engine.analyze, (-0.05, 0, 0), (1.5, 0, 0), (0, 0, 0))

    def test_shelf_q(self):
        for value in (0.0, -0.5, 0.70711, 0.8, 5):
            self.refused('q_out_of_range', seat, shelf_q=value)

    def test_limiter(self):
        for value in (0.0, -0.09, -12.01, 3):
            self.refused('out_of_range', seat, limiter_dbfs=value)

    def test_limiter_edges_pass(self):
        for value in (-12.0, -6, -0.1):
            report = seat(limiter_dbfs=value)
            self.assertEqual(filters(report, 'Limiter')['output_limiter']['clip_limit'], value)

    def test_not_numbers(self):
        for name in ('delay_ms', 'trim_db', 'shelf_gain_db', 'shelf_q', 'limiter_dbfs'):
            for value in NOT_NUMBERS:
                if value is None and name in ('delay_ms', 'trim_db', 'shelf_gain_db'):
                    continue        # not given
                with self.subTest(name=name, value=value):
                    self.refused('invalid_value', seat, OFF_RIGHT, **{name: value})

    def test_unknown_preset(self):
        for name in ('nope', '', None, 3):
            self.refused('unknown_preset', engine.analyze_preset, name)

    def test_unsafe_presets(self):
        self.refused('delay_out_of_range', engine.analyze_preset, UNSAFE[0])
        self.refused('boost_refused', engine.analyze_preset, UNSAFE[1])


class FinalValidation(Case):
    """validate_config refuses a wrong configuration, however it came about."""

    def setUp(self):
        self.config = copy.deepcopy(engine.analyze_preset(SAFE[2])['config'])

    def broken(self, code, name, field, value):
        self.config['filters'][name]['parameters'][field] = value
        self.refused(code, engine.validate_config, self.config)

    def test_unchanged_passes(self):
        self.assertEqual(engine.validate_config(self.config), {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_delay(self):
        self.broken('delay_out_of_range', 'left_delay', 'delay', 20.5)

    def test_negative_delay(self):
        self.broken('delay_out_of_range', 'left_delay', 'delay', -0.5)

    def test_trim(self):
        self.broken('boost_refused', 'left_trim', 'gain', 0.5)

    def test_shelf_gain(self):
        self.broken('boost_refused', 'left_wall_shelf', 'gain', 0.5)

    def test_shelf_q(self):
        self.broken('q_out_of_range', 'left_wall_shelf', 'q', 1.0)

    def test_limiter(self):
        self.broken('out_of_range', 'output_limiter', 'clip_limit', 0.0)

    def test_mixer_gain(self):
        self.config['mixers']['stereo']['mapping'][0]['sources'][0]['gain'] = 1.0
        self.refused('boost_refused', engine.validate_config, self.config)

    def test_unexpected_filter(self):
        self.broken('unexpected_filter', 'left_wall_shelf', 'type', 'Peaking')

    def test_missing_limiter_step(self):
        self.config['pipeline'][1]['names'].remove('output_limiter')
        self.refused('lint_failed', engine.validate_config, self.config)

    def test_a_linter_warning_is_refused(self):
        result = {'verdict': 'warn', 'violations': [], 'warnings': ['something']}
        with mock.patch.object(engine, 'lint_dsp_config', return_value=result):
            self.refused('lint_failed', seat)


class Configuration(Case):
    def test_safe_presets_pass_the_linter(self):
        for name in SAFE:
            for options in ({}, {'speaker_mode': 'stereo'}):
                with self.subTest(name=name, options=options):
                    lint = lint_dsp_config(engine.analyze_preset(name)['config'], **options)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_every_value_is_safe(self):
        for name in SAFE:
            report = engine.analyze_preset(name)
            for item in filters(report, 'Delay').values():
                self.assertTrue(0.0 < item['delay'] <= 20.0)
            for item in (*filters(report, 'Gain').values(), *filters(report, 'Biquad').values()):
                self.assertLess(item['gain'], 0.0)
            for item in filters(report, 'Biquad').values():
                self.assertEqual(item['type'], 'Lowshelf')
                self.assertTrue(0 < item['q'] <= 0.7071)

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            steps = engine.analyze_preset(name)['config']['pipeline'][1:]
            self.assertEqual([step['channels'] for step in steps], [[0], [1]])
            for step in steps:
                self.assertEqual(step['names'][-1], 'output_limiter')

    def test_filters_are_on_the_right_output(self):
        steps = seat(OFF_RIGHT, left_wall_dist_m=0.4)['config']['pipeline'][1:]
        self.assertEqual(steps[0]['names'], ['left_wall_shelf', 'output_limiter'])
        self.assertEqual(steps[1]['names'], ['right_trim', 'right_delay', 'output_limiter'])

    def test_yaml_has_the_values_of_the_config(self):
        report = engine.analyze_preset(SAFE[2])
        for name, item in report['config']['filters'].items():
            self.assertIn(f'\n  {name}:\n', report['yaml'])
            for key, value in item['parameters'].items():
                self.assertIn(f'\n      {key}: {json.dumps(value) if not isinstance(value, str) else value}\n',
                              report['yaml'])

    def test_yaml_device_names_are_placeholders(self):
        self.assertEqual(re.findall(r'device: "(.*)"', seat()['yaml']),
                         ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)

    def test_classes(self):
        expected = (('ideal', 'centered'), ('good', 'haas_collapsed'), ('ideal', 'slight_pull'),
                    ('slightly_wide', 'slight_pull'))
        for name, classes in zip(SAFE, expected):
            report = engine.analyze_preset(name)
            self.assertEqual((report['geometry']['angle_class'], report['imaging']['phantom_class']), classes)

    def test_workbench_is_exact(self):
        geometry = engine.analyze_preset(SAFE[0])['geometry']
        self.assertEqual([geometry[key] for key in ('d_l_m', 'd_r_m', 'd_lr_m', 'theta_deg')], [2.0, 2.0, 2.0, 60.0])

    def test_values_replace_the_preset(self):
        self.assertEqual(engine.analyze_preset(SAFE[0], temp_c=0.0)['geometry']['speed_of_sound_mps'], 331.3)

    def test_the_boost_preset_is_safe_without_its_boost(self):
        self.assertTrue(engine.analyze_preset(UNSAFE[1], trim_db=None)['ok'])


class CommandLine(Case):
    POSITIONS = ('--left', '-1.2', '0', '1.2', '--right', '1.2', '0', '1.2', '--listener', '0.8', '-2', '1.2')

    def test_safe_presets_exit_0(self):
        for name in SAFE:
            code, out, err = run('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('0 violations, 0 warnings', out)

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            self.cli_refused('--preset', name)

    def test_unsafe_preset_never_prints_yaml(self):
        for name in UNSAFE:
            self.cli_refused('--preset', name, '--yaml-only')

    def test_json(self):
        for name in SAFE:
            code, out, _ = run('--preset', name, '--json')
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out), json.loads(json.dumps(engine.analyze_preset(name))))

    def test_json_refusal(self):
        code, out, err = run('--preset', UNSAFE[1], '--json')
        report = json.loads(out)
        self.assertEqual((code, report['ok'], report['error']['code']), (2, False, 'boost_refused'))
        self.assertNotIn('yaml', report)
        self.assertTrue(err.startswith('error: '))

    def test_list_presets(self):
        code, out, _ = run('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(engine.PRESETS)))

    def test_list_presets_json(self):
        code, out, _ = run('--list-presets', '--json')
        self.assertEqual((code, [item['name'] for item in json.loads(out)['presets']]), (0, list(engine.PRESETS)))

    def test_yaml_only(self):
        code, out, _ = run('--preset', SAFE[2], '--yaml-only')
        self.assertEqual((code, out), (0, engine.analyze_preset(SAFE[2])['yaml'] + '\n'))

    def test_positions(self):
        code, out, _ = run(*self.POSITIONS, '--left-wall-dist', '0.5', '--right-wall-dist', 'open', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['imaging']['pulls_toward'], report['walls']['loaded_speaker']),
                         (0, 'right', 'left'))

    def test_missing_positions(self):
        self.assertIn('--listener', self.cli_refused('--left', '0', '0', '0', '--right', '1', '0', '0'))

    def test_open_replaces_the_wall_of_a_preset(self):
        _, out, _ = run('--preset', SAFE[2], '--left-wall-dist', 'open', '--json')
        self.assertIsNone(json.loads(out)['walls']['loaded_speaker'])

    def test_unsafe_options_exit_2(self):
        for flag, value in (('--delay-ms', '25'), ('--delay-ms', '-1'), ('--trim-db', '3'), ('--shelf-gain-db', '1'),
                            ('--shelf-q', '0.9'), ('--shelf-q', '0'), ('--limiter-dbfs', '0'),
                            ('--limiter-dbfs', '-13'), ('--temp-c', 'nan'), ('--temp-c', '80'),
                            ('--left-wall-dist', '-1'), ('--left-wall-dist', 'inf')):
            with self.subTest(flag=flag, value=value):
                self.cli_refused(*self.POSITIONS, flag, value)

    def test_coincident_positions_exit_2(self):
        self.cli_refused('--preset', SAFE[0], '--listener', '-1', '0', '1.2')

    def test_wrong_arguments_exit_2(self):
        for arguments in (('--nope',), ('--preset', 'nope'), ('--left', '1', '2'), ('--left-wall-dist', 'far'),
                          ('--preset', SAFE[0], '--json', '--yaml-only'), ()):
            with self.subTest(arguments=arguments):
                self.cli_refused(*arguments)


class Guide(Case):
    TEXT = (ROOT / 'docs/stereo-imaging-geometry-engine.md').read_text(encoding='utf-8')

    def test_examples_are_real_output(self):
        examples = re.findall(r'```sh\npython3 -m (\S+) ([^\n]*); echo "exit \$\?"\n```\n\n```text\n(.*?)```',
                              self.TEXT, re.S)
        self.assertGreaterEqual(len(examples), 5)
        for module, arguments, expected in examples:
            with self.subTest(arguments=arguments):
                self.assertEqual(module, MODULE)
                code, out, err = run(*shlex.split(arguments))
                self.assertEqual(f'{out}{err}exit {code}\n', expected)

    def test_every_preset_and_class_is_described(self):
        for name in (*engine.PRESETS, 'narrow', 'slightly_narrow', 'good', 'ideal', 'slightly_wide',
                     'hole_in_the_middle', 'centered', 'slight_pull', 'haas_collapsed'):
            self.assertIn(f'`{name}`', self.TEXT)


if __name__ == '__main__':
    unittest.main()
