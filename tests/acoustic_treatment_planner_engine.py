"""Tests of the acoustic treatment planner engine. Synthetic: no sound, no device, no network."""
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
from garage_audio import acoustic_treatment_planner_engine as plan
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.acoustic_treatment_planner_engine'
DOC = ROOT / 'docs' / 'acoustic-treatment-planner-engine.md'
BARE, BALANCED, FOAM, WORKSHOP = SAFE = (
    'bare_two_car_concrete_echo_chamber', 'treated_mineral_wool_4in_airgap_balanced',
    'thin_foam_hf_overdamped_boomy_trap', 'one_car_workshop_plywood_moderate')
UNSAFE = ('unsafe_boost_overdamped_treble', 'unsafe_panels_exceed_surface_area')
AT = {'speaker_x_m': 1.0, 'speaker_y_m': 1.0, 'listener_x_m': 3.0, 'listener_y_m': 4.0}
DIRECT = ('--length-m', '6', '--width-m', '5', '--height-m', '2.5')


def room(**more):
    return {'length_m': 6.0, 'width_m': 5.0, 'height_m': 2.5, **more}


def treated(**more):
    return room(**{'panel_type': 'mineral_wool_4in_airgap', 'broadband_panel_count': 12,
                   'corner_bass_trap_count': 4, **more})


def mid_of(report):
    return report['mid_band']['treated_rt60_s']


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = plan.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class ReverberationTests(unittest.TestCase):
    def test_geometry(self):
        found = plan.analyze(room())['geometry']
        self.assertEqual(found, {'volume_m3': 75, 'floor_area_m2': 30, 'ceiling_area_m2': 30,
                                 'side_walls_area_m2': 30, 'end_walls_area_m2': 25, 'surface_area_m2': 115})

    def test_bands(self):
        self.assertEqual([row['band_hz'] for row in plan.analyze(room())['bands']], [125, 250, 500, 1000, 2000, 4000])

    def test_sabine_recomputed_by_hand(self):
        concrete, drywall = (0.01, 0.01, 0.015, 0.02, 0.02, 0.02), (0.10, 0.08, 0.05, 0.03, 0.03, 0.02)
        for row, floor, other in zip(plan.analyze(room())['bands'], concrete, drywall):
            absorption = 30 * floor + (30 + 55) * other
            self.assertAlmostEqual(row['absorption_untreated_m2'], absorption, places=4)
            self.assertAlmostEqual(row['sabine_untreated_s'], 0.161 * 75 / absorption, places=4)

    def test_treated_sabine_and_eyring_recomputed_by_hand(self):
        row = plan.analyze(treated())['bands'][0]
        absorption = 30 * 0.01 + 85 * 0.10 + 12 * 0.743 * (0.60 - 0.10) + 4 * 0.743 * (0.65 - 0.10)
        self.assertAlmostEqual(row['absorption_treated_m2'], absorption, places=4)
        self.assertAlmostEqual(row['sabine_treated_s'], 0.161 * 75 / absorption, places=4)
        self.assertAlmostEqual(row['eyring_treated_s'], 0.161 * 75 / (-115 * math.log(1 - absorption / 115)), places=4)

    def test_both_formulas_drop_in_all_bands_after_treatment(self):
        for row in plan.analyze(treated())['bands']:
            with self.subTest(row['band_hz']):
                self.assertLess(row['sabine_treated_s'], row['sabine_untreated_s'])
                self.assertLess(row['eyring_treated_s'], row['eyring_untreated_s'])

    def test_nothing_changes_without_treatment(self):
        for row in plan.analyze(room())['bands']:
            self.assertEqual(row['eyring_treated_s'], row['eyring_untreated_s'])

    def test_eyring_is_below_sabine_for_all_materials(self):
        for floor in plan.FLOOR_MATERIALS:
            for wall in plan.WALL_MATERIALS:
                for ceiling in plan.CEILING_MATERIALS:
                    for panel in plan.PANEL_TYPES:
                        report = plan.analyze(treated(floor_material=floor, wall_material=wall,
                                                      ceiling_material=ceiling, panel_type=panel))
                        for row in report['bands']:
                            self.assertLess(row['eyring_untreated_s'], row['sabine_untreated_s'])
                            self.assertLess(row['eyring_treated_s'], row['sabine_treated_s'])

    def test_eyring_nears_sabine_for_little_absorption(self):
        self.assertAlmostEqual(plan.eyring_rt60_s(75, 115, 0.0115) / plan.sabine_rt60_s(75, 0.0115), 1, places=3)

    def test_eyring_stays_defined_for_full_absorption(self):
        for absorption in (115, 150):
            self.assertAlmostEqual(plan.eyring_rt60_s(75, 115, absorption), 0.161 * 75 / (115 * math.log(100)))

    def test_required_absorption_inverts_eyring(self):
        self.assertAlmostEqual(plan.eyring_rt60_s(75, 115, plan.eyring_required_absorption_m2(75, 115, 0.45)), 0.45)

    def test_more_panels_never_lengthen_the_reverberation(self):
        for panel in plan.PANEL_TYPES:
            mids = [mid_of(plan.analyze(room(panel_type=panel, broadband_panel_count=n))) for n in range(0, 60, 6)]
            self.assertEqual(mids, sorted(mids, reverse=True), panel)

    def test_foam_is_never_taken_below_the_bare_wall(self):
        row = plan.analyze(room(panel_type='thin_foam_1in', broadband_panel_count=20))['bands'][0]
        self.assertEqual(row['absorption_treated_m2'], row['absorption_untreated_m2'])

    def test_coefficient_above_one_counts_as_one(self):
        self.assertEqual(plan.PANEL_TYPES['mineral_wool_4in_airgap'][2], 1.05)
        self.assertAlmostEqual(plan.analyze(treated())['bands'][2]['net_alpha_per_panel'], 0.95)

    def test_coefficients_are_plausible(self):
        for table in plan.MATERIALS.values():
            for values in table.values():
                self.assertEqual(len(values), 6)
                self.assertTrue(all(0 < value <= 1.05 for value in values))

    def test_mid_band_is_the_mean_of_three_bands(self):
        report = plan.analyze(treated())
        for key, column in (('treated_rt60_s', 'eyring_treated_s'), ('untreated_rt60_s', 'eyring_untreated_s'),
                            ('sabine_treated_rt60_s', 'sabine_treated_s'),
                            ('sabine_untreated_rt60_s', 'sabine_untreated_s')):
            want = sum(row[column] for row in report['bands'][2:5]) / 3
            self.assertAlmostEqual(report['mid_band'][key], want, delta=0.0001)
        self.assertEqual(report['mid_band']['formula'], 'eyring')

    def test_tilt(self):
        report = plan.analyze(treated())
        self.assertAlmostEqual(report['bass_to_mid_tilt'], report['bands'][0]['eyring_treated_s'] / mid_of(report),
                               delta=0.001)


class DepthTests(unittest.TestCase):
    def test_quarter_wave_frequencies(self):
        for panel, depth, freq in (('thin_foam_1in', 0.0254, 3376), ('mineral_wool_2in', 0.0508, 1688),
                                   ('mineral_wool_4in', 0.1016, 844), ('mineral_wool_4in_airgap', 0.2032, 422)):
            found = plan.analyze(room(panel_type=panel))['quarter_wave']
            self.assertEqual(found['panel_total_depth_m'], depth)
            self.assertAlmostEqual(found['panel_hz'], 343 / (4 * depth), places=3)
            self.assertAlmostEqual(found['panel_hz'], freq, delta=0.6)

    def test_corner_trap_reaches_lowest(self):
        found = plan.analyze(room())['quarter_wave']
        self.assertAlmostEqual(found['corner_trap_hz'], 343 / (4 * 0.4064), places=3)
        self.assertLess(found['corner_trap_hz'], 422)

    def test_deep_panels_beat_foam_in_the_low_bands(self):
        foam, deep = (plan.analyze(room(panel_type=panel, broadband_panel_count=12))['bands']
                      for panel in ('thin_foam_1in', 'mineral_wool_4in_airgap'))
        for index in (0, 1, 2):
            self.assertLess(deep[index]['eyring_treated_s'], foam[index]['eyring_treated_s'])

    def test_absorption_at_250_hz_rises_with_depth(self):
        order = sorted(plan.PANEL_TYPES, key=plan.PANEL_DEPTH_M.get)
        values = [plan.PANEL_TYPES[panel][1] for panel in order]
        self.assertEqual(values, sorted(set(values)))

    def test_corner_traps_shorten_the_bass(self):
        without, with_traps = (plan.analyze(room(corner_bass_trap_count=count))['bands'][0] for count in (0, 4))
        self.assertLess(with_traps['eyring_treated_s'], without['eyring_treated_s'])


class FlutterTests(unittest.TestCase):
    def test_rate_and_period(self):
        for width in (3.6, 5, 6.1):
            found = plan.analyze(room(width_m=width))['flutter_echo']
            self.assertAlmostEqual(found['flutter_hz'], 343 / (2 * width), places=4)
            self.assertAlmostEqual(found['echo_period_ms'], 2000 * width / 343, places=4)

    def test_period_is_the_inverse_of_the_rate(self):
        rate, period = plan.flutter_echo(4.2)
        self.assertAlmostEqual(rate * period, 1000)

    def test_risk_ends_with_two_panels(self):
        for count, want in ((0, True), (1, True), (2, False), (10, False)):
            flags = plan.analyze(room(broadband_panel_count=count))['flags']
            self.assertEqual(plan.PARALLEL_WALL_FLUTTER_ECHO_RISK in flags, want, count)

    def test_all_bare_walls_are_at_risk(self):
        for wall in plan.WALL_MATERIALS:
            self.assertIn(plan.PARALLEL_WALL_FLUTTER_ECHO_RISK, plan.analyze(room(wall_material=wall))['flags'])

    def test_corner_traps_do_not_count_as_panels(self):
        self.assertIn(plan.PARALLEL_WALL_FLUTTER_ECHO_RISK, plan.analyze(room(corner_bass_trap_count=4))['flags'])


class MirrorTests(unittest.TestCase):
    def test_recomputed_with_the_image_source(self):
        found = plan.analyze(room(**AT))['mirror_points']
        for side, wall in (('left', 0.0), ('right', 5.0)):
            image_x = 2 * wall - 1.0                # the line from the image to the listener crosses the wall
            want = 1.0 + (4.0 - 1.0) * (wall - image_x) / (3.0 - image_x)
            self.assertEqual(found[side]['x_m'], wall)
            self.assertAlmostEqual(found[side]['y_m'], want, places=4)

    def test_known_values(self):
        found = plan.analyze(room(**AT))['mirror_points']
        self.assertEqual((found['left']['y_m'], found['right']['y_m']), (1.75, 3.0))

    def test_angles_are_equal(self):
        y = plan.mirror_point_y(0.7, 3.9, 1.2, 2.3)
        self.assertAlmostEqual((y - 0.7) / 1.2, (3.9 - y) / 2.3)

    def test_symmetric_case_is_halfway(self):
        found = plan.analyze(room(speaker_x_m=2.5, speaker_y_m=1, listener_x_m=2.5, listener_y_m=4))['mirror_points']
        self.assertEqual((found['left']['y_m'], found['right']['y_m']), (2.5, 2.5))

    def test_mirrored_setup_swaps_the_walls(self):
        first = plan.analyze(room(**AT))['mirror_points']
        second = plan.analyze(room(**{**AT, 'speaker_x_m': 4.0, 'listener_x_m': 2.0}))['mirror_points']
        self.assertEqual(first['left']['y_m'], second['right']['y_m'])
        self.assertEqual(first['right']['y_m'], second['left']['y_m'])

    def test_tape_measure_starts_at_the_wall_next_to_the_speaker(self):
        near = plan.analyze(room(**AT))['mirror_points']
        far = plan.analyze(room(**{**AT, 'speaker_y_m': 5.0, 'listener_y_m': 2.0}))['mirror_points']
        self.assertEqual((near['speaker_end_wall_y_m'], far['speaker_end_wall_y_m']), (0, 6))
        self.assertEqual(near['left']['from_speaker_end_wall_m'], 1.75)
        self.assertEqual(far['left']['from_speaker_end_wall_m'], 1.75)
        self.assertEqual(far['left']['y_m'], 4.25)

    def test_none_without_positions(self):
        self.assertIsNone(plan.analyze(room())['mirror_points'])

    def test_end_walls_are_allowed(self):
        self.assertTrue(plan.analyze(room(**{**AT, 'speaker_y_m': 0, 'listener_y_m': 6}))['ok'])


class PanelsToTargetTests(unittest.TestCase):
    def test_count_is_the_smallest_that_reaches_the_target(self):
        for panel in plan.PANEL_TYPES:
            first = plan.analyze(room(panel_type=panel))['panels_to_target']
            count = first['additional_panels']
            self.assertGreater(count, 1)
            need = first['absorption_required_m2']
            enough, short = (plan.analyze(room(panel_type=panel, broadband_panel_count=n))['panels_to_target']
                             for n in (count, count - 1))
            self.assertEqual((enough['additional_panels'], short['additional_panels']), (0, 1), panel)
            self.assertGreaterEqual(enough['absorption_current_m2'], need)
            self.assertLess(short['absorption_current_m2'], need)

    def test_recomputed_by_hand(self):
        need = 115 * (1 - math.exp(-0.161 * 75 / (115 * 0.45)))
        have = (30 * 0.015 + 85 * 0.05 + 30 * 0.02 + 85 * 0.03) / 2
        gain = 0.743 * (1 - 0.04)
        self.assertEqual(plan.analyze(room())['panels_to_target']['additional_panels'], math.ceil((need - have) / gain))

    def test_zero_when_met(self):
        report = plan.analyze(room(target_rt60_s=2.0, broadband_panel_count=20))
        self.assertEqual(report['panels_to_target']['additional_panels'], 0)

    def test_shorter_target_needs_more(self):
        counts = [plan.analyze(room(target_rt60_s=value))['panels_to_target']['additional_panels']
                  for value in (0.3, 0.45, 0.8, 1.2)]
        self.assertEqual(counts, sorted(set(counts), reverse=True))

    def test_target_beyond_the_area_limit_is_noted(self):
        report = plan.analyze({'length_m': 20, 'width_m': 20, 'height_m': 10, 'target_rt60_s': 0.15})
        self.assertFalse(report['panels_to_target']['within_area_limit'])
        self.assertTrue(any('area limit' in note for note in report['notes']))


class FlagTests(unittest.TestCase):
    def test_target_range(self):
        for target, want in ((0.45, False), (1.5, True)):
            report = plan.analyze(room(broadband_panel_count=12, target_rt60_s=target))
            self.assertEqual(plan.RT60_IN_TARGET_RANGE in report['flags'], want)

    def test_target_margin_of_15_percent(self):
        mid = mid_of(plan.analyze(treated()))
        for factor, want in ((1.14, True), (1.16, False)):
            report = plan.analyze(treated(target_rt60_s=mid / factor))
            self.assertEqual(plan.RT60_IN_TARGET_RANGE in report['flags'], want)

    def test_dead_room_is_not_in_range(self):
        report = plan.analyze(treated(broadband_panel_count=60, target_rt60_s=0.5))
        self.assertLess(mid_of(report), 0.25)
        self.assertNotIn(plan.RT60_IN_TARGET_RANGE, report['flags'])
        self.assertTrue(any('dead' in note for note in report['notes']))

    def test_excessive_reverb_agrees_with_the_threshold(self):
        seen = set()
        for count in range(0, 40, 2):
            report = plan.analyze(room(broadband_panel_count=count))
            want = mid_of(report) > 0.75
            seen.add(want)
            self.assertEqual(plan.BARE_GARAGE_EXCESSIVE_REVERB_WARN in report['flags'], want)
        self.assertEqual(seen, {True, False})

    def test_foam_flag_needs_a_panel(self):
        for count, want in ((0, False), (1, True), (20, True)):
            report = plan.analyze(room(panel_type='thin_foam_1in', broadband_panel_count=count))
            self.assertEqual(plan.THIN_FOAM_HF_OVERDAMPING_WARN in report['flags'], want, count)

    def test_tilt_flag_without_foam(self):
        report = plan.analyze(room(ceiling_material='open_rafters_insulation', broadband_panel_count=4))
        self.assertGreater(report['bass_to_mid_tilt'], 1.75)
        self.assertIn(plan.THIN_FOAM_HF_OVERDAMPING_WARN, report['flags'])

    def test_no_tilt_flag_for_a_balanced_room(self):
        report = plan.analyze(BALANCED)
        self.assertLess(report['bass_to_mid_tilt'], 1.75)
        self.assertNotIn(plan.THIN_FOAM_HF_OVERDAMPING_WARN, report['flags'])

    def test_no_boost_flag_is_always_there(self):
        for value in (*SAFE, room(), treated()):
            self.assertEqual(plan.analyze(value)['flags'][-1], plan.NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED)

    def test_verdict_follows_the_warnings(self):
        for value in (*SAFE, room(), treated()):
            report = plan.analyze(value)
            self.assertEqual(report['verdict'] == 'warn', bool(set(plan.WARNINGS) & set(report['flags'])))


class GlareTrimTests(unittest.TestCase):
    def test_known_values(self):
        for mid, gain in ((0.25, 0), (0.55, 0), (0.6, 0), (0.65, 0), (0.651, -1), (1.15, -2), (1.65, -3), (9, -3)):
            self.assertEqual(plan.glare_trim_db(mid), gain, mid)

    def test_never_positive_and_never_beyond_3_db(self):
        gains = [plan.glare_trim_db(step / 100) for step in range(1, 1000)]
        self.assertEqual(gains, sorted(gains, reverse=True))
        self.assertTrue(all(-3 <= gain <= 0 for gain in gains))

    def test_shelf_of_a_live_room(self):
        shelf = parse_emitted_yaml(plan.emit_camilladsp_yaml(BARE))['filters']['glare_trim']['parameters']
        self.assertEqual((shelf['type'], shelf['freq']), ('Highshelf', 4000))
        self.assertLessEqual(shelf['gain'], -1)
        self.assertLessEqual(shelf['q'], 0.7071)
        self.assertEqual(shelf['gain'], plan.analyze(BARE)['glare_trim_db'])

    def test_released_in_a_treated_room(self):
        report = plan.analyze(BALANCED)
        self.assertLessEqual(mid_of(report), 0.55)
        self.assertEqual((report['glare_trim_db'], report['glare_trim_filter']), (0, None))
        self.assertNotIn('Highshelf', report['yaml'])

    def test_released_between_055_and_065(self):
        report = plan.analyze(WORKSHOP)
        self.assertTrue(0.55 < mid_of(report) < 0.65)
        self.assertEqual(report['glare_trim_db'], 0)

    def test_the_whole_chain_never_boosts(self):
        for name in SAFE:
            result = analyze_chain_response(parse_emitted_yaml(plan.emit_camilladsp_yaml(name)),
                                            frequencies_hz=[20, 100, 1000, 3000, 4000, 8000, 16000])
            for channel in result['channels']:
                self.assertLessEqual(max(channel['magnitude_db']), 0.01)


class RefusalTests(unittest.TestCase):
    def refused(self, values, text, code=None):
        with self.assertRaises(plan.AcousticTreatmentError) as caught:
            plan.analyze(values)
        self.assertIn(text, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(plan.AcousticTreatmentError, ValueError))

    def test_treble_boost(self):
        self.refused(room(boost_overdamped_treble=True), 'boost_overdamped_treble', 'unsafe_request')
        self.refused({'boost_overdamped_treble': True}, 'boost_overdamped_treble', 'unsafe_request')
        self.refused(room(boost_overdamped_treble=1), 'boost_overdamped_treble')
        self.assertTrue(plan.analyze(room(boost_overdamped_treble=False))['ok'])

    def test_dimensions(self):
        for field in plan.DIMENSIONS:
            for value in (0, -1, 1.49, 50.1):
                self.refused(room(**{field: value}), field, 'unsafe_request')
        self.assertTrue(plan.analyze(dict.fromkeys(plan.DIMENSIONS, 1.5))['ok'])
        self.assertTrue(plan.analyze(dict.fromkeys(plan.DIMENSIONS, 50))['ok'])

    def test_missing_dimensions(self):
        for field in plan.DIMENSIONS:
            self.refused(room(**{field: None}), field, 'missing_field')

    def test_target(self):
        for value in (-1, 0, 0.149, 2.01):
            self.refused(room(target_rt60_s=value), 'target_rt60_s', 'unsafe_request')
        for value in (0.15, 2.0):
            self.assertTrue(plan.analyze(room(target_rt60_s=value))['ok'])

    def test_counts(self):
        for field in ('broadband_panel_count', 'corner_bass_trap_count'):
            self.refused(room(**{field: -1}), field, 'unsafe_request')
            self.refused(room(**{field: 10 ** 400}), field, 'unsafe_request')
            for value in (1.5, 2.0, '2', True, math.nan):
                self.refused(room(**{field: value}), field, 'invalid_input')

    def test_areas(self):
        for field in ('panel_area_m2', 'trap_area_m2'):
            for value in (0, -0.5, 10.1):
                self.refused(room(**{field: value}), field, 'unsafe_request')

    def test_treatment_above_80_percent_of_the_surface(self):
        self.assertTrue(plan.analyze(room(broadband_panel_count=92, panel_area_m2=1.0))['ok'])
        self.refused(room(broadband_panel_count=93, panel_area_m2=1.0), '80 %', 'unsafe_request')
        self.refused(room(broadband_panel_count=90, panel_area_m2=1.0, corner_bass_trap_count=3, trap_area_m2=1.0),
                     '80 %', 'unsafe_request')

    def test_materials(self):
        for field in plan.MATERIALS:
            for value in ('marble', '', 'Bare_Concrete', 1, ['cinderblock']):
                self.refused(room(**{field: value}), field, 'unknown_material')

    def test_limiter(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refused(room(limiter_db=value), 'limiter_db', 'unsafe_request')
        for value in (-12, -0.1):
            self.assertEqual(plan.analyze(room(limiter_db=value))['inputs']['limiter_db'], value)

    def test_partial_positions(self):
        for field in AT:
            self.refused(room(**{field: 2.0}), 'all four', 'missing_field')
            self.refused(room(**{**AT, field: None}), field, 'missing_field')

    def test_positions_outside_the_room(self):
        for field in AT:
            for value in (-0.1, 6.1):
                self.refused(room(**{**AT, field: value}), field, 'unsafe_request')

    def test_positions_on_a_side_wall(self):
        for field in ('speaker_x_m', 'listener_x_m'):
            for value in (0, 5):
                self.refused(room(**{**AT, field: value}), field, 'unsafe_request')

    def test_not_a_finite_number(self):
        for field in (*plan.DIMENSIONS, 'target_rt60_s', 'panel_area_m2', 'trap_area_m2', *AT, 'limiter_db'):
            for value in (math.nan, math.inf, -math.inf, '3', True, [3], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(room(**{**AT, field: value}), field, 'invalid_input')

    def test_unknown_field_wrong_type_and_unknown_preset(self):
        self.refused(room(treble_boost_db=3), 'unknown field', 'unknown_field')
        self.refused([1], 'request')
        self.refused('no_such_preset', 'preset', 'unknown_preset')


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(plan.PRESETS), SAFE + UNSAFE)
        self.assertEqual([item['name'] for item in plan.list_presets() if item['refused']], list(UNSAFE))

    def test_bare_preset(self):
        report = plan.analyze(BARE)
        self.assertEqual(report['flags'], [
            plan.BARE_GARAGE_EXCESSIVE_REVERB_WARN, plan.PARALLEL_WALL_FLUTTER_ECHO_RISK,
            plan.NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED])
        self.assertLess(report['glare_trim_db'], 0)
        self.assertIsNotNone(report['mirror_points'])

    def test_balanced_preset(self):
        report = plan.analyze(BALANCED)
        self.assertEqual(report['flags'], [plan.RT60_IN_TARGET_RANGE, plan.NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED])
        self.assertEqual(report['verdict'], 'pass')

    def test_foam_preset(self):
        report = plan.analyze(FOAM)
        self.assertIn(plan.THIN_FOAM_HF_OVERDAMPING_WARN, report['flags'])
        self.assertGreater(report['bass_to_mid_tilt'], 1.75)

    def test_workshop_preset(self):
        report = plan.analyze(WORKSHOP)
        self.assertEqual(report['flags'], [plan.NO_POSITIVE_TREBLE_RECOVERY_BOOST_VERIFIED])
        self.assertEqual(report['inputs']['wall_material'], 'plywood_osb')

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(plan.AcousticTreatmentError) as caught:
                plan.analyze(name)
            self.assertEqual(caught.exception.code, 'unsafe_request')

    def test_preset_request_is_a_copy(self):
        plan.preset_request(BARE)['length_m'] = 1
        self.assertEqual(plan.preset_request(BARE)['length_m'], 6.1)


class YamlTests(unittest.TestCase):
    def test_presets_lint_without_violations_and_warnings(self):
        for name in SAFE:
            with self.subTest(name):
                report = lint_dsp_config(parse_emitted_yaml(plan.emit_camilladsp_yaml(name)))
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_no_gain_is_positive(self):
        for name in SAFE:
            gains = [float(value) for value in re.findall(r'"gain": (-?[\d.]+)', plan.emit_camilladsp_yaml(name))]
            self.assertTrue(all(gain <= 0 for gain in gains))
            self.assertEqual(len(gains), 1 if name == BARE else 0)

    def test_chain_starts_with_the_high_pass_and_ends_with_the_limiter(self):
        for name in SAFE:
            config = parse_emitted_yaml(plan.emit_camilladsp_yaml(name))
            step = config['pipeline'][-1]
            self.assertEqual((step['channels'], step['names'][0], step['names'][-1]),
                             ([0, 1], 'subsonic_highpass', 'limiter'))
            self.assertGreaterEqual(config['filters']['subsonic_highpass']['parameters']['freq'], 18)
            self.assertEqual(set(step['names']), set(config['filters']))

    def test_limiter_level_is_used(self):
        config = parse_emitted_yaml(plan.emit_camilladsp_yaml(room(limiter_db=-4.5)))
        self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -4.5)

    def test_audit_finds_every_broken_rule(self):
        text = plan.emit_camilladsp_yaml(BARE)
        self.assertEqual(plan.audit_yaml(text)[1], [])
        for old, new in (('"gain": -3.0', '"gain": 3.0'), (', "limiter"]', ']'), ('"freq": 20.0', '"freq": 12.0'),
                         ('["subsonic_highpass", ', '['), ('"q": 0.7071, "gain"', '"q": 1.5, "gain"')):
            self.assertIn(old, text)
            self.assertTrue(plan.audit_yaml(text.replace(old, new))[1], new)

    def test_placeholders_only(self):
        self.assertEqual(re.findall(r'hw:\w+', plan.emit_camilladsp_yaml(BARE)),
                         ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])


class CliTests(unittest.TestCase):
    def test_json(self):
        code, out, err = cli('--preset', BARE, '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), plan.analyze(BARE))

    def test_emit_yaml(self):
        for name in SAFE:
            self.assertEqual(run_main('--preset', name, '--emit-yaml'), (0, plan.emit_camilladsp_yaml(name), ''))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(plan.PRESETS)))
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1])['presets'], plan.list_presets())

    def test_unsafe_presets_exit_2(self):
        for name in (*UNSAFE, 'no_such_preset'):
            code, out, err = cli('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('error: '))
            self.assertNotIn('Traceback', err)

    def test_refusal_as_json(self):
        code, out, err = run_main('--preset', UNSAFE[0], '--json')
        self.assertEqual((code, json.loads(out)['ok'], json.loads(out)['error']['code']), (2, False, 'unsafe_request'))
        self.assertIn('error: ', err)

    def test_every_unsafe_option_exits_2_with_json(self):
        place = ('--speaker-y-m', '1', '--listener-x-m', '2', '--listener-y-m', '3', '--speaker-x-m')
        for more in (('--boost-overdamped-treble',), ('--length-m', '0'), ('--width-m', '-5'), ('--height-m', '60'),
                     ('--target-rt60-s', '0.1'), ('--target-rt60-s', '2.5'), ('--broadband-panel-count', '-1'),
                     ('--broadband-panel-count', '2.5'), ('--corner-bass-trap-count', '-1'),
                     ('--broadband-panel-count', '500'), ('--panel-area-m2', '0'), ('--trap-area-m2', 'nan'),
                     ('--floor-material', 'lava'), ('--wall-material', 'glass'), ('--ceiling-material', 'sky'),
                     ('--panel-type', 'egg_carton'), ('--limiter-db', '0'), ('--limiter-db', '-13'),
                     ('--length-m', 'abc'), ('--speaker-x-m', '1'), (*place, '9'), (*place, '0')):
            with self.subTest(more):
                code, out, err = run_main(*DIRECT, *more, '--json')
                self.assertEqual(code, 2)
                self.assertFalse(json.loads(out)['ok'])
                self.assertTrue(err.startswith('error: '))

    def test_direct_input_with_every_option(self):
        code, out, _ = run_main(
            *DIRECT, '--floor-material', 'rubber_mat_tiles', '--wall-material', 'cinderblock', '--ceiling-material',
            'open_rafters_insulation', '--target-rt60-s', '0.4', '--broadband-panel-count', '4', '--panel-area-m2',
            '1', '--panel-type', 'mineral_wool_2in', '--corner-bass-trap-count', '2', '--trap-area-m2', '0.5',
            '--speaker-x-m', '1', '--speaker-y-m', '1', '--listener-x-m', '3', '--listener-y-m', '4', '--limiter-db',
            '-3', '--json')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['inputs'], {
            **room(**AT), 'floor_material': 'rubber_mat_tiles', 'wall_material': 'cinderblock',
            'ceiling_material': 'open_rafters_insulation', 'target_rt60_s': 0.4, 'broadband_panel_count': 4,
            'panel_area_m2': 1, 'panel_type': 'mineral_wool_2in', 'corner_bass_trap_count': 2, 'trap_area_m2': 0.5,
            'limiter_db': -3, 'boost_overdamped_treble': False})

    def test_options_replace_values_of_a_preset(self):
        out = json.loads(run_main('--preset', BARE, '--broadband-panel-count', '10', '--json')[1])
        self.assertEqual((out['name'], out['inputs']['broadband_panel_count']), ('custom', 10))
        self.assertLess(mid_of(out), mid_of(plan.analyze(BARE)))

    def test_nothing_given_and_two_formats(self):
        self.assertEqual(run_main()[0], 2)
        self.assertEqual(run_main('--preset', BARE, '--json', '--emit-yaml')[0], 2)

    def test_deterministic(self):
        self.assertEqual(cli('--preset', FOAM, '--json'), cli('--preset', FOAM, '--json'))


class RepositoryTests(unittest.TestCase):
    def test_registered_as_a_synthetic_test(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('acoustic_treatment_planner_engine.py', tests)
        self.assertEqual(tests.count('acoustic_treatment_planner_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(plan.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_guide_does_not_mention_a_disabled_feature(self):
        self.assertNotIn('discussions', DOC.read_text(encoding='utf-8').lower())

    def test_tables_in_the_guide_match_the_engine(self):
        text = DOC.read_text(encoding='utf-8')
        for name in SAFE:
            report = plan.analyze(name)
            cells = [f"{row['eyring_treated_s']:.2f}" for row in report['bands']]
            self.assertIn(f"| `{name}` | {' | '.join(cells)} | {mid_of(report):.2f} | "
                          f"{report['bass_to_mid_tilt']:.2f} | {report['glare_trim_db']:g} dB |", text)
        for table in plan.MATERIALS.values():
            for name, values in table.items():
                self.assertIn(f"| `{name}` | {' | '.join(f'{value:g}' for value in values)} |", text)

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 6)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command.replace('\\\n', ' '))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
