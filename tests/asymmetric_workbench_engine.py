"""Tests of the asymmetric workbench imaging, delay and balance engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import asymmetric_workbench_engine as bench
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.asymmetric_workbench_engine'
DOC = ROOT / 'docs' / 'asymmetric-workbench-engine.md'
CENTER, LEFT_WALL, TOOL_CHEST, LONG_BENCH = SAFE = (
    'centered_detailing_bay_symmetric', 'left_wall_workbench_asymmetric_aligned', 'right_tool_chest_mild_offset',
    'long_two_person_bench_walk_advisory')
UNSAFE = ('unsafe_boost_far_speaker', 'unsafe_extreme_asymmetry_over_20ms', 'unsafe_limiter_bypass')
UNSAFE_FLAGS = ('--allow-far-speaker-boost', '--allow-delay-over-20ms', '--bypass-limiter')
C20 = 343.42
NOT_FINITE = (math.nan, math.inf, -math.inf, 10 ** 400)
NOT_NUMBERS = ('1', True, [1], {})


def direct(left=1.6, right=3.1, **more):
    return {'d_left_m': left, 'd_right_m': right, **more}


def points(lx=0.0, ly=0.0, rx=3.0, ry=0.0, px=1.0, py=2.0, **more):
    return {'lx': lx, 'ly': ly, 'rx': rx, 'ry': ry, 'px': px, 'py': py, **more}


def config_of(value):
    return parse_emitted_yaml(bench.analyze(value)['yaml'])


def chain(config, output):
    return [config['filters'][name] for name in config['pipeline'][output]['names']]


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = bench.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, value, code='unsafe_request', text=''):
        with self.assertRaises(bench.WorkbenchError) as caught:
            bench.analyze(value)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assertIn(text, caught.exception.message)


class PhysicsTests(Case):
    def test_speed_of_sound_at_20_degrees(self):
        self.assertAlmostEqual(bench.speed_of_sound_mps(20), C20, places=9)

    def test_speed_of_sound_at_0_and_minus_10_degrees(self):
        self.assertAlmostEqual(bench.speed_of_sound_mps(0), 331.3, places=9)
        self.assertAlmostEqual(bench.speed_of_sound_mps(-10), 325.24, places=9)

    def test_default_temperature_is_20(self):
        self.assertEqual(bench.speed_of_sound_mps(), bench.speed_of_sound_mps(20))

    def test_arrival_lead_known_value(self):
        self.assertAlmostEqual(bench.arrival_lead_ms(1.6, 3.1), 1500 / C20, places=9)

    def test_arrival_lead_is_the_same_mirrored(self):
        self.assertEqual(bench.arrival_lead_ms(1.6, 3.1), bench.arrival_lead_ms(3.1, 1.6))

    def test_cold_air_makes_the_lead_longer(self):
        self.assertGreater(bench.arrival_lead_ms(1, 2, -10), bench.arrival_lead_ms(1, 2, 30))

    def test_twice_the_distance_is_6_db(self):
        self.assertAlmostEqual(bench.level_advantage_db(1.5, 3.0), 6.0206, places=4)

    def test_ten_times_the_distance_is_20_db(self):
        self.assertAlmostEqual(bench.level_advantage_db(5, 0.5), 20, places=9)

    def test_level_advantage_is_never_negative(self):
        for left, right in ((1, 2), (2, 1), (3, 3)):
            self.assertGreaterEqual(bench.level_advantage_db(left, right), 0)

    def test_near_channel(self):
        self.assertEqual([bench.near_channel(*pair) for pair in ((1, 2), (2, 1), (2, 2))],
                         ['left', 'right', 'symmetric'])

    def test_near_channel_tolerance(self):
        self.assertEqual(bench.near_channel(2, 2 + 5e-7), 'symmetric')
        self.assertEqual(bench.near_channel(2, 2 + 5e-6), 'left')

    def test_symmetric_figures_are_exactly_zero(self):
        self.assertEqual((bench.path_difference_m(2, 2 + 5e-7), bench.arrival_lead_ms(2, 2 + 5e-7),
                          bench.level_advantage_db(2, 2 + 5e-7)), (0, 0, 0))

    def test_report_has_the_raw_and_the_damped_level(self):
        found = bench.analyze(direct(room_damping_factor=0.6))['imbalance']
        raw = 20 * math.log10(3.1 / 1.6)
        self.assertAlmostEqual(found['delta_spl_db'], raw, places=4)
        self.assertAlmostEqual(found['delta_spl_damped_db'], raw * 0.6, places=4)

    def test_report_uses_the_temperature(self):
        found = bench.analyze(direct(temp_c=0))['imbalance']
        self.assertAlmostEqual(found['delta_t_ms'], 1500 / 331.3, places=4)
        self.assertEqual(found['speed_of_sound_mps'], 331.3)


class GeometryTests(Case):
    def test_distances_of_coordinates(self):
        found = bench.analyze(points(0, 0, 7, 0, 3, 4))['imbalance']
        self.assertEqual((found['d_left_m'], found['d_right_m']), (5, round(math.sqrt(32), 4)))

    def test_coordinates_on_the_middle_line_are_symmetric(self):
        report = bench.analyze(points(px=1.5))
        self.assertEqual((report['imbalance']['near_channel'], report['alignment']['channel']), ('symmetric', None))

    def test_moving_and_turning_the_plan_changes_nothing(self):
        base = bench.analyze(points())
        turned = bench.analyze(points(5, -1, 5, 2, 3, 0))           # by 90 degrees, then moved
        for key in ('imbalance', 'alignment', 'walk', 'diagnosis'):
            self.assertEqual(base[key], turned[key], key)

    def test_same_result_from_coordinates_and_distances(self):
        plan = bench.analyze(points())
        tape = bench.analyze(direct(math.sqrt(5), math.sqrt(8), speaker_spacing_m=3.0))
        for key in ('imbalance', 'alignment', 'walk'):
            self.assertEqual(plan[key], tape[key], key)

    def test_triangulation_gives_the_distances_back(self):
        for left, right, spacing in ((1.6, 3.1, 2.0), (2.5, 2.5, 2.0), (1.4, 3.4, 2.4), (1, 2, 3), (1, 3, 2)):
            with self.subTest((left, right, spacing)):
                point = bench.triangulate(left, right, spacing)
                self.assertAlmostEqual(math.dist(point, (-spacing / 2, 0)), left, places=6)
                self.assertAlmostEqual(math.dist(point, (spacing / 2, 0)), right, places=6)

    def test_assumed_spacing_default(self):
        self.assertEqual(bench.assumed_spacing_m(1.6, 3.1), 2.0)

    def test_assumed_spacing_grows_with_the_difference(self):
        self.assertAlmostEqual(bench.assumed_spacing_m(1.4, 3.4), 2.4, places=9)

    def test_assumed_spacing_never_exceeds_the_sum(self):
        self.assertAlmostEqual(bench.assumed_spacing_m(0.5, 0.6), 1.1, places=9)

    def test_assumed_spacing_always_forms_a_triangle(self):
        sizes = (0.05, 0.3, 1, 2.5, 6, 40)
        for left in sizes:
            for right in sizes:
                spacing = bench.assumed_spacing_m(left, right)
                self.assertGreaterEqual(spacing, abs(left - right))
                self.assertLessEqual(spacing, left + right)

    def test_spacing_changes_only_the_walk(self):
        one, two = (bench.analyze(direct(speaker_spacing_m=spacing)) for spacing in (1.8, 4.0))
        for key in ('imbalance', 'alignment', 'diagnosis', 'yaml'):
            self.assertEqual(one[key], two[key], key)
        self.assertNotEqual(one['walk'], two['walk'])

    def test_source_of_the_spacing(self):
        for value, wanted in ((direct(), 'assumed'), (direct(speaker_spacing_m=2.0), 'given'),
                              (points(), 'coordinates')):
            self.assertEqual(bench.analyze(value)['geometry']['speaker_spacing_source'], wanted)


class DiagnosisTests(Case):
    def test_centered(self):
        self.assertEqual(bench.classify_image(0, 0), bench.CENTERED_STEREO)

    def test_centered_limits_are_included(self):
        self.assertEqual(bench.classify_image(0.3, 0.5), bench.CENTERED_STEREO)

    def test_just_above_the_centered_time(self):
        self.assertEqual(bench.classify_image(0.3001, 0), bench.SHIFTED_IMAGE)

    def test_level_alone_shifts_the_image(self):
        self.assertEqual(bench.classify_image(0.3, 0.5001), bench.SHIFTED_IMAGE)
        self.assertEqual(bench.classify_image(0, 20), bench.SHIFTED_IMAGE)

    def test_collapse_limit_is_still_shifted(self):
        self.assertEqual(bench.classify_image(1.2, 3), bench.SHIFTED_IMAGE)

    def test_just_above_the_collapse_limit(self):
        self.assertEqual(bench.classify_image(1.2001, 0), bench.HAAS_COLLAPSED)

    def test_names(self):
        self.assertEqual(bench.DIAGNOSES, ('CENTERED_STEREO', 'SHIFTED_IMAGE', 'HAAS_COLLAPSED_TO_NEAR_SPEAKER'))

    def test_boundaries_from_distances(self):
        for lead, wanted in ((0.29, bench.CENTERED_STEREO), (0.31, bench.SHIFTED_IMAGE), (1.19, bench.SHIFTED_IMAGE),
                             (1.21, bench.HAAS_COLLAPSED)):
            with self.subTest(lead):
                self.assertEqual(bench.analyze(direct(5, 5 + lead * C20 / 1000))['diagnosis'], wanted)

    def test_close_speakers_shift_by_level(self):
        report = bench.analyze(direct(0.5, 0.6))
        self.assertLess(report['imbalance']['delta_t_ms'], 0.3)
        self.assertEqual(report['diagnosis'], bench.SHIFTED_IMAGE)

    def test_diagnosis_uses_the_undamped_level(self):
        value = direct(1.0, 1.07, room_damping_factor=0.5)
        found = bench.analyze(value)
        self.assertGreater(found['imbalance']['delta_spl_db'], 0.5)
        self.assertLess(found['imbalance']['delta_spl_damped_db'], 0.5)
        self.assertEqual(found['diagnosis'], bench.SHIFTED_IMAGE)

    def test_diagnosis_ignores_the_correction(self):
        self.assertEqual(bench.analyze(direct(delay_ms=0, trim_db=0))['diagnosis'], bench.HAAS_COLLAPSED)


class AlignmentTests(Case):
    def test_left_is_nearer(self):
        found = bench.analyze(direct())['alignment']
        self.assertEqual((found['channel'], found['far_channel']), ('left', 'right'))
        self.assertAlmostEqual(found['delay_ms'], 1500 / C20, places=4)
        self.assertAlmostEqual(found['trim_db'], -0.75 * 20 * math.log10(3.1 / 1.6), places=4)

    def test_mirrored_layout_gives_the_mirrored_correction(self):
        left, right = bench.analyze(direct(1.6, 3.1))['alignment'], bench.analyze(direct(3.1, 1.6))['alignment']
        self.assertEqual((right['channel'], right['far_channel']), ('right', 'left'))
        self.assertEqual((left['delay_ms'], left['trim_db']), (right['delay_ms'], right['trim_db']))

    def test_symmetric_has_no_correction(self):
        found = bench.analyze(direct(2, 2))['alignment']
        self.assertEqual((found['channel'], found['delay_ms'], found['trim_db'], found['far_channel']),
                         (None, 0, 0, None))

    def test_delay_and_trim_stay_in_range_everywhere(self):
        sizes = (0.05, 0.4, 1, 2.2, 5, 6.8)
        for left in sizes:
            for right in sizes:
                with self.subTest((left, right)):
                    found = bench.analyze(direct(left, right))['alignment']
                    self.assertTrue(0 <= found['delay_ms'] <= 20)
                    self.assertTrue(-12 <= found['trim_db'] <= 0)
                    self.assertEqual((found['far_gain_db'], found['far_delay_ms']), (0, 0))

    def test_no_residual_at_the_primary_position(self):
        for name in SAFE:
            self.assertAlmostEqual(bench.analyze(name)['alignment']['residual_ms'], 0, places=3)

    def test_trim_is_capped_with_a_warning(self):
        report = bench.analyze(direct(0.2, 4, bench_walk_offset_m=0))
        self.assertEqual(report['alignment']['trim_db'], -12)
        self.assertTrue(any(text.startswith('trim: capped') for text in report['warnings']))

    def test_trim_below_the_cap_has_no_warning(self):
        self.assertEqual(bench.analyze(direct(bench_walk_offset_m=0))['warnings'], [])

    def test_damping_scales_the_trim(self):
        half, full = (bench.analyze(direct(room_damping_factor=value))['alignment']['trim_db'] for value in (0.5, 1.0))
        self.assertAlmostEqual(full, 2 * half, places=3)

    def test_default_damping(self):
        self.assertEqual(bench.analyze(direct())['settings']['room_damping_factor'], 0.75)

    def test_exactly_20_ms_is_accepted(self):
        for temp in (-10, 0, 20, 35):
            far = 1 + 20 * bench.speed_of_sound_mps(temp) / 1000
            self.assertEqual(bench.analyze(direct(1, far, temp_c=temp))['alignment']['delay_ms'], 20)

    def test_own_delay_and_trim(self):
        report = bench.analyze(direct(delay_ms=0, trim_db=-2))
        self.assertEqual((report['alignment']['delay_ms'], report['alignment']['trim_db']), (0, -2))
        self.assertEqual((report['alignment']['delay_source'], report['alignment']['trim_source']), ('given', 'given'))
        self.assertAlmostEqual(report['alignment']['residual_ms'], -1500 / C20, places=3)
        self.assertNotIn('near_delay', report['yaml'])

    def test_tiny_correction_has_no_negative_zero(self):
        found = bench.analyze(direct(50, 50.000002))
        self.assertEqual(found['imbalance']['near_channel'], 'left')
        self.assertNotIn('-0.0', found['yaml'])

    def test_deterministic(self):
        for name in SAFE:
            self.assertEqual(bench.analyze(name), bench.analyze(name))


class WalkTests(Case):
    def test_known_values_with_coordinates(self):
        report = bench.analyze(points(-1, 0, 1, 0, 0, 2, bench_walk_offset_m=1))
        wanted = 1000 * (math.sqrt(8) - 2) / C20
        left, right = report['walk']['positions']
        self.assertEqual((left['d_left_m'], left['d_right_m']), (2, round(math.sqrt(8), 4)))
        self.assertAlmostEqual(left['residual_ms'], -wanted, places=4)
        self.assertAlmostEqual(right['residual_ms'], wanted, places=4)

    def test_walk_is_parallel_to_the_speakers(self):
        flat = bench.analyze(points(-1, 0, 1, 0, 0.5, 2))['walk']
        upright = bench.analyze(points(0, -1, 0, 1, 2, 0.5))['walk']
        self.assertEqual(flat, upright)

    def test_offsets_and_labels(self):
        walk = bench.analyze(direct(bench_walk_offset_m=0.7))['walk']
        self.assertEqual([(item['position'], item['offset_m']) for item in walk['positions']],
                         [('toward_left', -0.7), ('toward_right', 0.7)])

    def test_default_offset(self):
        self.assertEqual(bench.analyze(direct())['walk']['offset_m'], 1.0)

    def test_no_offset_has_no_error(self):
        walk = bench.analyze(direct(bench_walk_offset_m=0))['walk']
        self.assertAlmostEqual(walk['worst_timing_error_ms'], 0, places=3)
        self.assertTrue(walk['stable'])

    def test_residual_uses_the_delay_of_the_right_speaker(self):
        self.assertAlmostEqual(bench.residual_timing_ms(3, 2, 'right', 1000 / C20), 0, places=9)
        self.assertAlmostEqual(bench.residual_timing_ms(2, 3, 'left', 1000 / C20), 0, places=9)

    def test_residual_sign(self):
        self.assertGreater(bench.residual_timing_ms(3, 2, 'symmetric', 0), 0)
        self.assertLess(bench.residual_timing_ms(2, 3, 'symmetric', 0), 0)

    def test_unstable_bench_warns_and_changes_the_mode(self):
        report = bench.analyze(direct(1.4, 3.4, bench_walk_offset_m=1.5))
        self.assertGreater(report['walk']['worst_timing_error_ms'], 2.5)
        self.assertEqual((report['verdict'], report['recommended_mode']), ('warn', 'mono_sum_or_mild_trim_only'))
        self.assertTrue(report['warnings'][0].startswith('walk: '))

    def test_stable_bench(self):
        report = bench.analyze(direct(bench_walk_offset_m=0.3))
        self.assertLess(report['walk']['worst_timing_error_ms'], 2.5)
        self.assertEqual((report['verdict'], report['recommended_mode'], report['warnings']),
                         ('pass', 'single_sweet_spot_alignment', []))

    def test_the_warning_follows_the_limit(self):
        seen = set()
        for step in range(1, 31):
            walk = bench.analyze(direct(2.5, 2.5, bench_walk_offset_m=step / 10))['walk']
            self.assertEqual(walk['stable'], walk['worst_timing_error_ms'] <= 2.5)
            seen.add(walk['stable'])
        self.assertEqual(seen, {True, False})

    def test_worst_error_is_the_larger_one(self):
        walk = bench.analyze(LONG_BENCH)['walk']
        self.assertEqual(walk['worst_timing_error_ms'], max(item['timing_error_ms'] for item in walk['positions']))

    def test_walking_through_a_speaker_is_no_error(self):
        report = bench.analyze(points(0, 0, 2, 0, 1, 0, bench_walk_offset_m=1))
        self.assertEqual(report['walk']['positions'][0]['d_left_m'], 0)


class RefusalTests(Case):
    def test_far_boost_switch(self):
        self.refused(direct(allow_far_boost=True), text='allow_far_boost')

    def test_other_unsafe_switches(self):
        for field in ('allow_delay_over_20ms', 'bypass_limiter'):
            self.refused(direct(**{field: True}), text=field)

    def test_switches_take_only_booleans(self):
        for field in bench.UNSAFE_SWITCHES:
            bench.analyze(direct(**{field: False}))
            for value in (1, 0, 'yes', None):
                self.refused(direct(**{field: value}), 'invalid_input')

    def test_far_gain(self):
        for gain in (0.001, 3, -1):
            self.refused(direct(far_gain_db=gain), text='far_gain_db')
        bench.analyze(direct(far_gain_db=0.0))

    def test_positive_trim(self):
        for gain in (0.001, 6):
            self.refused(direct(trim_db=gain), text='trim_db')

    def test_trim_below_the_cap(self):
        self.refused(direct(trim_db=-12.01), text='trim_db')

    def test_negative_delay(self):
        for delay in (-0.001, -5):
            self.refused(direct(delay_ms=delay), text='delay_ms')

    def test_own_delay_over_20_ms(self):
        self.refused(direct(delay_ms=20.01), text='delay_ms')

    def test_layout_over_20_ms(self):
        self.refused(direct(1, 1 + 20.01 * C20 / 1000), text='more than 20 ms')
        self.refused(points(px=-9, py=0, rx=20), text='more than 20 ms')

    def test_own_delay_does_not_hide_an_extreme_layout(self):
        self.refused(direct(1, 9, delay_ms=5), text='more than 20 ms')

    def test_limiter(self):
        for value in (0, -0.09, 3, -12.01):
            self.refused(direct(limiter_dbfs=value), text='limiter_dbfs')

    def test_limiter_ends_are_accepted(self):
        for value in (-12.0, -0.1):
            limiter = config_of(direct(limiter_dbfs=value))['filters']['limiter']
            self.assertEqual(limiter['parameters']['clip_limit'], value)

    def test_zero_and_negative_distances(self):
        for value in (0, -0.0, -1, 0.01, 101):
            self.refused(direct(value, 2), text='d_left_m')
            self.refused(direct(2, value), text='d_right_m')

    def test_same_place(self):
        self.refused(points(rx=0), text='the speakers')
        self.refused(points(px=0, py=0), text='left speaker and the listener')
        self.refused(points(px=3, py=0), text='right speaker and the listener')

    def test_damping(self):
        for value in (0.49, 1.01, 0, -1):
            self.refused(direct(room_damping_factor=value), text='room_damping_factor')

    def test_negative_walk(self):
        self.refused(direct(bench_walk_offset_m=-0.1), text='bench_walk_offset_m')

    def test_numbers_that_are_not_finite(self):
        for field in ('d_left_m', 'd_right_m', 'speaker_spacing_m', 'temp_c', 'room_damping_factor',
                      'bench_walk_offset_m', 'delay_ms', 'trim_db', 'far_gain_db', 'limiter_dbfs'):
            for value in (*NOT_FINITE, *NOT_NUMBERS):
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(direct(**{field: value}) if not field.startswith('d_') else
                                 {**direct(), field: value}, 'invalid_input', field)

    def test_coordinates_that_are_not_finite(self):
        for field in bench.COORDINATES:
            for value in (*NOT_FINITE, *NOT_NUMBERS):
                self.refused(points(**{field: value}), 'invalid_input', field)

    def test_temperature(self):
        for value in (-40.1, 60.1, -546.7):
            self.refused(direct(temp_c=value), 'invalid_input', 'temp_c')

    def test_missing_geometry(self):
        for value in ({}, {'d_left_m': 2}, {'lx': 0, 'ly': 0}):
            self.refused(value, 'missing_field')

    def test_two_geometries(self):
        self.refused({**points(), **direct()}, 'invalid_input', 'not both')

    def test_spacing_without_a_triangle(self):
        for spacing in (1.4, 4.8):
            self.refused(direct(speaker_spacing_m=spacing), 'invalid_input', 'triangle')

    def test_spacing_with_coordinates(self):
        self.refused(points(speaker_spacing_m=3), 'invalid_input', 'speaker_spacing_m')

    def test_correction_of_a_symmetric_layout(self):
        self.refused(direct(2, 2, delay_ms=1), 'invalid_input')
        self.refused(direct(2, 2, trim_db=-1), 'invalid_input')
        bench.analyze(direct(2, 2, trim_db=0, delay_ms=0))

    def test_sample_rate(self):
        for value in (44099, 192001, 48000.0, '48000', True):
            self.refused(direct(sample_rate_hz=value), 'invalid_input', 'sample_rate_hz')

    def test_names_that_could_break_the_yaml(self):
        for name in ('', 'a\nb', '# x', 'a: b', 'x' * 65, 5, None):
            self.refused(direct(name=name), 'invalid_input', 'name')

    def test_unknown_field(self):
        self.refused(direct(boost=1), 'unknown_field')

    def test_no_object(self):
        for value in (None, 5, [], [direct()]):
            self.refused(value, 'invalid_input')


class YamlTests(Case):
    def test_linter_passes_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = bench.analyze(name)
                found = lint_dsp_config(parse_emitted_yaml(report['yaml']), speaker_mode='stereo')
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_linter_passes_the_corners(self):
        for value in (direct(0.05, 6.9), direct(6.9, 0.05), direct(2, 2.0001), direct(sample_rate_hz=192000),
                      direct(sample_rate_hz=44100), direct(limiter_dbfs=-12), direct(trim_db=0), points()):
            self.assertEqual(bench.analyze(value)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_two_inputs_and_two_outputs(self):
        config = config_of(LEFT_WALL)
        self.assertEqual([config['devices'][side]['channels'] for side in ('capture', 'playback')], [2, 2])
        self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])

    def test_placeholder_devices(self):
        devices = config_of(LEFT_WALL)['devices']
        self.assertEqual((devices['capture']['device'], devices['playback']['device']),
                         ('hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'))

    def test_only_the_left_is_changed(self):
        config = config_of(LEFT_WALL)
        self.assertEqual([[item['type'] for item in chain(config, index)] for index in (0, 1)],
                         [['Delay', 'Gain', 'Limiter'], ['Limiter']])

    def test_only_the_right_is_changed(self):
        config = config_of(TOOL_CHEST)
        self.assertEqual([[item['type'] for item in chain(config, index)] for index in (0, 1)],
                         [['Limiter'], ['Delay', 'Gain', 'Limiter']])

    def test_symmetric_has_only_the_limiter(self):
        config = config_of(CENTER)
        self.assertEqual(list(config['filters']), ['limiter'])
        self.assertEqual([step['names'] for step in config['pipeline']], [['limiter'], ['limiter']])

    def test_values_are_the_reported_ones(self):
        for name in (LEFT_WALL, TOOL_CHEST, LONG_BENCH):
            report = bench.analyze(name)
            table = parse_emitted_yaml(report['yaml'])['filters']
            self.assertEqual(table['near_delay']['parameters']['delay'], report['alignment']['delay_ms'])
            self.assertEqual(table['near_delay']['parameters']['unit'], 'ms')
            self.assertEqual(table['near_trim']['parameters']['gain'], report['alignment']['trim_db'])

    def test_emit_function(self):
        self.assertEqual(bench.emit_camilladsp_yaml(LEFT_WALL), bench.analyze(LEFT_WALL)['yaml'])

    def test_builder_refuses_unsafe_values(self):
        for args, more in ((('left', -1, -1), {}), (('left', 20.1, -1), {}), (('left', 1, 0.1), {}),
                           (('left', 1, -12.1), {}), (('left', 1, -1), {'limiter_dbfs': 0})):
            with self.assertRaises(bench.UnsafeRequestError):
                bench.build_camilladsp_config(*args, **more)
        for args in (('symmetric', 1, 0), ('both', 1, -1)):
            with self.assertRaises(bench.WorkbenchError):
                bench.build_camilladsp_config(*args)


class AuditTests(Case):
    def setUp(self):
        self.text = bench.analyze(LEFT_WALL)['yaml']

    def broken(self, old, new, wanted, near=None):
        self.assertIn(old, self.text)
        found = bench.audit_yaml(self.text.replace(old, new), near)[1]
        self.assertTrue(any(wanted in item for item in found), found)

    def test_unchanged(self):
        self.assertEqual(bench.audit_yaml(self.text, 'left')[1], [])

    def test_boost(self):
        self.broken('"gain": -', '"gain": ', 'near_trim: the gain')

    def test_negative_and_long_delay(self):
        self.broken('"delay": ', '"delay": -', 'near_delay: the delay')
        self.broken('"delay": ', '"delay": 9', 'near_delay: the delay')

    def test_limiter_level(self):
        self.broken('"clip_limit": -1.0', '"clip_limit": 0.0', 'limiter: the limiter')

    def test_limiter_not_last(self):
        self.broken('"near_trim", "limiter"', '"limiter", "near_trim"', 'one limiter must be last')

    def test_limiter_missing_on_one_output(self):
        self.broken('"channels": [1], "names": ["limiter"]', '"channels": [1], "names": []', 'pipeline')

    def test_far_speaker_changed(self):
        self.broken('"channels": [1], "names": ["limiter"]', '"channels": [1], "names": ["near_trim", "limiter"]',
                    'only the nearer speaker')

    def test_wrong_speaker_changed(self):
        self.assertTrue(bench.audit_yaml(self.text, 'right')[1])
        self.assertTrue(bench.audit_yaml(self.text, 'symmetric')[1])

    def test_unused_filter(self):
        self.broken('"near_trim", ', '', 'one is not used')

    def test_volume_limit_and_inverted_trim(self):
        self.broken('volume_limit: 0.0', 'volume_limit: 6.0', 'volume_limit')
        self.broken('"inverted": false', '"inverted": true', 'near_trim')


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(tuple(bench.PRESETS), SAFE + UNSAFE)

    def test_centered(self):
        report = bench.analyze(CENTER)
        self.assertEqual((report['diagnosis'], report['verdict'], report['imbalance']['near_channel']),
                         ('CENTERED_STEREO', 'pass', 'symmetric'))
        self.assertEqual((report['alignment']['delay_ms'], report['alignment']['trim_db']), (0, 0))

    def test_left_wall(self):
        report = bench.analyze(LEFT_WALL)
        self.assertEqual((report['diagnosis'], report['alignment']['channel']), (bench.HAAS_COLLAPSED, 'left'))
        self.assertAlmostEqual(report['alignment']['delay_ms'], 4.37, places=2)
        self.assertAlmostEqual(report['alignment']['trim_db'], -4.31, places=2)

    def test_tool_chest(self):
        report = bench.analyze(TOOL_CHEST)
        self.assertEqual((report['diagnosis'], report['alignment']['channel']), (bench.HAAS_COLLAPSED, 'right'))
        self.assertAlmostEqual(report['alignment']['delay_ms'], 2.04, places=2)
        self.assertAlmostEqual(report['alignment']['trim_db'], -1.80, places=2)

    def test_long_bench(self):
        report = bench.analyze(LONG_BENCH)
        self.assertEqual((report['walk']['offset_m'], report['walk']['stable']), (1.5, False))
        self.assertAlmostEqual(report['walk']['worst_timing_error_ms'], 3.77, places=2)
        self.assertEqual(report['recommended_mode'], bench.MULTI_PERSON_MODE)
        self.assertIn('mono', report['warnings'][0])

    def test_only_the_long_bench_warns(self):
        self.assertEqual([bench.analyze(name)['verdict'] for name in SAFE], ['pass', 'pass', 'pass', 'warn'])

    def test_unsafe_presets_raise(self):
        for name, text in zip(UNSAFE, ('allow_far_boost', '20 ms', 'bypass_limiter')):
            self.refused(name, text=text)

    def test_presets_are_copies(self):
        bench.preset_request(LEFT_WALL).clear()
        self.assertEqual(bench.preset_request(LEFT_WALL)['d_left_m'], 1.6)

    def test_unknown(self):
        self.refused('nope', 'unknown_preset')

    def test_analyze_all(self):
        reports, refused = bench.analyze_all_presets()
        self.assertEqual(tuple(item['name'] for item in reports), SAFE)
        self.assertEqual(tuple(item['name'] for item in refused), UNSAFE)


class CommandLineTests(Case):
    def test_safe_presets_give_0(self):
        for name in SAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('dsp_linter: pass, 0 violations, 0 warnings', out)

    def test_unsafe_presets_give_2(self):
        for name in UNSAFE:
            for more in ((), ('--emit-yaml',)):
                code, out, err = cli('--preset', name, *more)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_unsafe_flags_give_2(self):
        for flag in UNSAFE_FLAGS:
            code, out, err = cli('--preset', LEFT_WALL, flag)
            self.assertEqual((code, out), (2, ''))
            self.assertIn(flag, err)

    def test_unsafe_flags_give_2_with_anything(self):
        for flag in UNSAFE_FLAGS:
            for more in ((), ('--list-presets',), ('--all-presets',), ('--d-left-m', '2', '--d-right-m', '2')):
                code, out, err = run_main(flag, *more)
                self.assertEqual((code, out), (2, ''))
                self.assertIn(flag, err)

    def test_json_refusal(self):
        code, out, _ = run_main('--preset', UNSAFE[0], '--json')
        self.assertEqual((code, json.loads(out)['ok'], json.loads(out)['error']['code']), (2, False, 'unsafe_request'))

    def test_all_presets(self):
        code, out, err = cli('--all-presets')
        self.assertEqual((code, err), (0, ''))
        for name in SAFE:
            self.assertIn(f'{name}: ', out)
        for name in UNSAFE:
            self.assertIn(f'{name}: REFUSED', out)

    def test_all_presets_json(self):
        code, out, _ = run_main('--all-presets', '--json')
        found = json.loads(out)
        self.assertEqual((code, [item['name'] for item in found['reports']],
                          [item['name'] for item in found['refused']]),
                         (0, list(SAFE), list(UNSAFE)))

    def test_list_presets(self):
        code, out, _ = run_main('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(bench.PRESETS)))
        found = json.loads(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_json_report(self):
        code, out, _ = run_main('--preset', LEFT_WALL, '--json')
        report = json.loads(out)
        self.assertEqual((code, report), (0, bench.analyze(LEFT_WALL)))
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (0, bench.analyze(name)['yaml']))

    def test_distance_flags(self):
        code, out, _ = run_main('--d-left-m', '2.9', '--d-right-m', '2.2', '--bench-walk-offset-m', '0.5',
                                '--room-damping-factor', '1', '--limiter-dbfs', '-3', '--temp-c', '10', '--json')
        self.assertEqual((code, json.loads(out)), (0, bench.analyze(direct(
            2.9, 2.2, name='command line', bench_walk_offset_m=0.5, room_damping_factor=1, limiter_dbfs=-3,
            temp_c=10))))

    def test_coordinate_flags(self):
        code, out, _ = run_main('--lx', '-1', '--ly', '0', '--rx', '1', '--ry', '0', '--px', '0.4', '--py', '2',
                                '--json')
        self.assertEqual((code, json.loads(out)), (0, bench.analyze(points(-1, 0, 1, 0, 0.4, 2, name='command line'))))

    def test_settings_on_top_of_a_preset(self):
        code, out, _ = run_main('--preset', LONG_BENCH, '--bench-walk-offset-m', '0.2', '--json')
        self.assertEqual((code, json.loads(out)['walk']['stable']), (0, True))

    def test_unsafe_values_give_2(self):
        for args in (('--limiter-dbfs', '0'), ('--room-damping-factor', '0.4'), ('--bench-walk-offset-m', '-1'),
                     ('--trim-db', '1'), ('--delay-ms', '-1'), ('--delay-ms', '21'), ('--temp-c', 'nan')):
            code, out, _ = run_main('--preset', LEFT_WALL, *args)
            self.assertEqual((code, out), (2, ''), args)
        for left, right in (('0', '2'), ('-1', '2'), ('nan', '2'), ('inf', '2'), ('1', '9')):
            self.assertEqual(run_main('--d-left-m', left, '--d-right-m', right)[:2], (2, ''))

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--preset', 'nope'), ('--boost',), ('--d-left-m', '2'), ('--d-left-m', 'x'),
                     ('--preset', LEFT_WALL, '--d-left-m', '2'), ('--preset', LEFT_WALL, '--all-presets'),
                     ('--preset', LEFT_WALL, '--json', '--emit-yaml'), ('--all-presets', '--emit-yaml'),
                     ('--all-presets', '--limiter-dbfs', '-3')):
            self.assertEqual(run_main(*args)[:2], (2, ''), args)

    def test_no_abbreviations(self):
        for args in (('--pre', LEFT_WALL), ('--all',), ('--bypass', '--preset', LEFT_WALL)):
            code, _, err = run_main(*args)
            self.assertEqual(code, 2)
            self.assertIn('usage:', err)


class RepositoryTests(Case):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        TESTS = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('asymmetric_workbench_engine.py', TESTS)
        self.assertEqual(TESTS.count('asymmetric_workbench_engine.py'), 1)
        place = TESTS.index('group_delay_advisor.py')
        self.assertEqual(TESTS[place:place + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(bench.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random', 'time'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        text = DOC.read_text(encoding='utf-8')
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```', text, re.DOTALL)
        self.assertEqual(len(found), text.count('<!-- exit '))
        self.assertGreaterEqual(len(found), 6)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))

    def test_guide_names_every_option_and_preset(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*bench.PRESETS, *bench.DIAGNOSES, *UNSAFE_FLAGS, bench.SINGLE_SPOT_MODE, bench.MULTI_PERSON_MODE,
                     *('--' + key.replace('_', '-') for key in bench._SETTINGS)):
            self.assertIn(name, text)


if __name__ == '__main__':
    unittest.main()
