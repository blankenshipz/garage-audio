"""Floor and ceiling bounce engine: geometry, nulls, recommendation, cut-only trim, refusals, YAML, command line. Synthetic.

The expected values are worked out here again from the plain formulas.
"""
import ast
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import re
import runpy
import subprocess
import sys
import unittest
from unittest import mock

from garage_audio import floor_ceiling_bounce_engine as fcb
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.dynamic_range_compressor_engine import parse_yaml

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs/floor-ceiling-bounce-engine.md'
# 3-4-5 triangles: direct 4 m, over the floor 5 m, over the ceiling sqrt(4^2 + 3^2) = 5 m.
TRIANGLE = {'woofer_height_m': 1.5, 'ear_height_m': 1.5, 'horizontal_distance_m': 4.0, 'ceiling_height_m': 3.0}
BASE = {'woofer_height_m': 0.9, 'ear_height_m': 1.65, 'horizontal_distance_m': 3.0, 'ceiling_height_m': 3.0}
STANDING, MIDDLE, HIGH, SEATED = SAFE = (
    'standing_workbench_concrete_floor_stand_mounted', 'mid_height_wall_mount_coincident_double_null_warn',
    'high_wall_bracket_open_rafters_staggered', 'seated_shop_rug_damped_moderate')
UNSAFE = ('unsafe_boost_floor_bounce_null', 'unsafe_woofer_above_ceiling')
NOT_NUMBERS = (True, False, float('nan'), float('inf'), float('-inf'), '1.5', '', [1.5], {}, 10 ** 400)
COINCIDENT, STAGGERED = 'COINCIDENT_FLOOR_CEILING_NULL_WARN', 'BOUNCE_NULLS_WELL_STAGGERED'
DEEP, TRIMMED = 'DEEP_CONCRETE_FLOOR_NULL_WARN', 'CONSTRUCTIVE_BOUNCE_PEAK_TRIMMED'
VERIFIED = 'NO_POSITIVE_NULL_FILL_BOOST_VERIFIED'


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = fcb.main(list(args))
        except SystemExit as stop:          # argparse
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def options(values):
    return [part for name, value in values.items() for part in ('--' + name.replace('_', '-'), str(value))]


def lint(report):
    fb = report['inputs']['fb_hz']
    ported = {} if fb is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb}
    return lint_dsp_config(report['camilladsp_config'], **ported)


class Case(unittest.TestCase):
    def refused(self, name, **changes):
        """The function raises, and the command exits with 2, with the name of the parameter in front."""
        values = {**BASE, **changes}
        with self.assertRaises(fcb.FloorCeilingBounceError) as caught:
            fcb.analyze(**values)
        self.assertTrue(str(caught.exception).startswith(name + ':'), str(caught.exception))
        status, out, err = run(*options(values))
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith(f'error: {name}:'), err)
        return caught.exception

    def accepted(self, **changes):
        report = fcb.analyze(**{**BASE, **changes})
        self.assertTrue(report['ok'])
        return report


class GeometryTests(Case):
    def test_path_lengths_of_a_345_triangle(self):
        report = fcb.analyze(**TRIANGLE)
        self.assertEqual([report[name] for name in ('d_direct_m', 'd_floor_m', 'd_ceiling_m')], [4.0, 5.0, 5.0])
        self.assertEqual((report['delta_floor_m'], report['delta_ceiling_m']), (1.0, 1.0))

    def test_direct_path(self):
        self.assertAlmostEqual(self.accepted()['d_direct_m'], math.sqrt(9 + 0.75 ** 2), 12)

    def test_floor_path(self):
        report = self.accepted()
        self.assertAlmostEqual(report['d_floor_m'], math.sqrt(9 + 2.55 ** 2), 12)
        self.assertAlmostEqual(report['delta_floor_m'], report['d_floor_m'] - report['d_direct_m'], 12)

    def test_ceiling_path(self):
        report = self.accepted()
        self.assertAlmostEqual(report['d_ceiling_m'], math.sqrt(9 + 3.45 ** 2), 12)
        self.assertAlmostEqual(report['delta_ceiling_m'], report['d_ceiling_m'] - report['d_direct_m'], 12)

    def test_delays(self):
        report = fcb.analyze(**TRIANGLE)
        self.assertAlmostEqual(report['delay_floor_ms'], 1000 / 343, 12)
        self.assertAlmostEqual(report['delay_ceiling_ms'], 1000 / 343, 12)

    def test_first_nulls(self):
        report = fcb.analyze(**TRIANGLE)
        self.assertAlmostEqual(report['f_floor_null_1_hz'], 171.5, 9)
        self.assertAlmostEqual(report['f_ceiling_null_1_hz'], 171.5, 9)
        self.assertAlmostEqual(self.accepted()['f_ceiling_null_1_hz'],
                               343 / 2 / (math.sqrt(9 + 3.45 ** 2) - math.sqrt(9 + 0.75 ** 2)), 9)

    def test_first_peaks(self):
        report = fcb.analyze(**TRIANGLE)
        self.assertAlmostEqual(report['f_floor_peak_1_hz'], 343, 9)
        for side in ('floor', 'ceiling'):
            other = self.accepted()
            self.assertAlmostEqual(other[f'f_{side}_peak_1_hz'], 343 / other[f'delta_{side}_m'], 9)
            self.assertAlmostEqual(other[f'f_{side}_peak_1_hz'], 2 * other[f'f_{side}_null_1_hz'], 9)

    def test_speed_of_sound_scales_frequencies_and_delays(self):
        report = fcb.analyze(**TRIANGLE, speed_of_sound_mps=330)
        self.assertAlmostEqual(report['f_floor_null_1_hz'], 165, 9)
        self.assertAlmostEqual(report['delay_floor_ms'], 1000 / 330, 12)
        self.assertEqual(report['null_separation'], fcb.analyze(**TRIANGLE)['null_separation'])

    def test_floor_peak_and_null_level(self):
        report = fcb.analyze(**TRIANGLE)
        self.assertAlmostEqual(report['r_eff_floor'], 0.97 * 4 / 5, 12)
        self.assertAlmostEqual(report['floor_peak_db'], 20 * math.log10(1.776), 12)
        self.assertAlmostEqual(report['floor_null_depth_db'], 20 * math.log10(0.224), 12)

    def test_ceiling_peak_and_null_level(self):
        report = fcb.analyze(**TRIANGLE)
        self.assertAlmostEqual(report['r_eff_ceiling'], 0.72, 12)
        self.assertAlmostEqual(report['ceiling_peak_db'], 20 * math.log10(1.72), 12)
        self.assertAlmostEqual(report['ceiling_null_depth_db'], 20 * math.log10(0.28), 12)

    def test_floor_surfaces(self):
        wanted = {'bare_concrete': 0.97, 'epoxy_concrete': 0.95, 'rubber_anti_fatigue_mat': 0.78, 'heavy_shop_rug': 0.65}
        self.assertEqual(fcb.FLOOR_SURFACES, wanted)
        for name, reflection in wanted.items():
            self.assertAlmostEqual(fcb.analyze(**TRIANGLE, floor_surface=name)['r_eff_floor'], reflection * 0.8, 12)

    def test_ceiling_surfaces(self):
        wanted = {'painted_drywall': 0.90, 'open_rafters_insulation': 0.55, 'acoustic_cloud': 0.35}
        self.assertEqual(fcb.CEILING_SURFACES, wanted)
        for name, reflection in wanted.items():
            self.assertAlmostEqual(fcb.analyze(**TRIANGLE, ceiling_surface=name)['r_eff_ceiling'], reflection * 0.8, 12)

    def test_null_depth_has_a_floor(self):
        # A perfect mirror at a very long distance would cancel completely.
        self.assertAlmostEqual(fcb.bounce(0.01, 0.01, 1000.0, 1.0)['null_depth_db'], -60, 9)

    def test_nulls_are_negative_and_peaks_positive(self):
        for name in SAFE:
            report = fcb.analyze(preset=name)
            for side in ('floor', 'ceiling'):
                self.assertLess(report[f'{side}_null_depth_db'], 0)
                self.assertGreater(report[f'{side}_peak_db'], 0)

    def test_floor_bounce_point(self):
        self.assertAlmostEqual(self.accepted()['x_floor_bounce_m'], 3 * 0.9 / 2.55, 12)
        self.assertAlmostEqual(fcb.analyze(**TRIANGLE)['x_floor_bounce_m'], 2.0, 12)

    def test_ceiling_bounce_point(self):
        self.assertAlmostEqual(self.accepted()['x_ceiling_bounce_m'], 3 * 2.1 / (2.1 + 1.35), 12)

    def test_the_way_over_the_bounce_points_is_the_reflected_path(self):
        report = self.accepted()
        x = report['x_floor_bounce_m']
        self.assertAlmostEqual(math.hypot(x, 0.9) + math.hypot(3 - x, 1.65), report['d_floor_m'], 12)
        x = report['x_ceiling_bounce_m']
        self.assertAlmostEqual(math.hypot(x, 2.1) + math.hypot(3 - x, 1.35), report['d_ceiling_m'], 12)


class NullTests(Case):
    def test_same_nulls_are_coincident(self):
        report = fcb.analyze(**TRIANGLE)
        self.assertEqual(report['null_separation'], 0)
        self.assertTrue(report['coincident_nulls'])
        self.assertIn(COINCIDENT, report['flags'])
        self.assertNotIn(STAGGERED, report['flags'])

    def test_separation_is_relative_to_the_lower_null(self):
        self.assertAlmostEqual(fcb.null_separation(100, 115), 0.15, 12)
        self.assertAlmostEqual(fcb.null_separation(115, 100), 0.15, 12)

    def test_the_flag_follows_the_15_percent_limit(self):
        seen = set()
        for step in range(30, 270):
            report = self.accepted(woofer_height_m=step / 100)
            nulls = report['f_floor_null_1_hz'], report['f_ceiling_null_1_hz']
            close = abs(nulls[0] - nulls[1]) / min(nulls) <= 0.15
            self.assertEqual((COINCIDENT in report['flags'], STAGGERED in report['flags']), (close, not close))
            seen.add(close)
        self.assertEqual(seen, {True, False})

    def test_recommended_height_separates_the_nulls(self):
        for ear in (1.05, 1.35, 1.65):
            for ceiling in (2.4, 2.9, 4.0):
                report = self.accepted(ear_height_m=ear, ceiling_height_m=ceiling, woofer_height_m=ceiling - ear)
                found = report['recommended_woofer_height']
                self.assertIsNotNone(found)
                again = self.accepted(ear_height_m=ear, ceiling_height_m=ceiling, woofer_height_m=found['woofer_height_m'])
                self.assertGreaterEqual(again['null_separation'], 0.35)
                self.assertAlmostEqual(again['null_separation'], found['null_separation'], 9)
                self.assertIn(STAGGERED, again['flags'])

    def test_recommended_height_is_the_nearest_on_the_grid(self):
        report = fcb.analyze(preset=MIDDLE)
        found, wanted = report['recommended_woofer_height']['woofer_height_m'], []
        for step in range(47):                      # 0.3 to 2.6 m
            height = 0.3 + 0.05 * step
            if fcb.analyze(preset=MIDDLE, woofer_height_m=height)['null_separation'] >= 0.35:
                wanted.append(height)
        self.assertAlmostEqual(abs(found - 1.35), min(abs(height - 1.35) for height in wanted), 9)
        self.assertAlmostEqual(found, 1.55, 9)

    def test_of_two_equally_near_heights_the_better_one_is_taken(self):
        found = fcb.recommend_woofer_height(1.5, 1.5, 4.0, 3.0)
        offset = round(found['woofer_height_m'] - 1.5, 6)
        mirrored = fcb._separation_at(1.5 - offset, 1.5, 4.0, 3.0)
        self.assertGreaterEqual(found['null_separation'], mirrored - 1e-9)

    def test_none_is_reported_if_the_search_finds_nothing(self):
        # No accepted position is known without a better height, so the wanted separation is raised out of reach.
        with mock.patch.object(fcb, 'STAGGERED_SHARE', 1e9):
            report = fcb.analyze(**TRIANGLE)
        self.assertIsNone(report['recommended_woofer_height'])
        self.assertTrue(any('No woofer height' in note for note in report['notes']))

    def test_no_recommendation_for_staggered_nulls(self):
        self.assertIsNone(self.accepted()['recommended_woofer_height'])

    def test_deep_null_only_on_concrete(self):
        for surface in ('bare_concrete', 'epoxy_concrete'):
            report = self.accepted(floor_surface=surface)
            self.assertLessEqual(report['floor_null_depth_db'], -10)
            self.assertIn(DEEP, report['flags'])
        far = self.accepted(floor_surface='rubber_anti_fatigue_mat', horizontal_distance_m=15)
        self.assertLessEqual(far['floor_null_depth_db'], -10)
        self.assertNotIn(DEEP, far['flags'])

    def test_shallow_concrete_null_is_not_deep(self):
        report = self.accepted(horizontal_distance_m=1.0)
        self.assertGreater(report['floor_null_depth_db'], -10)
        self.assertNotIn(DEEP, report['flags'])


class TrimTests(Case):
    def test_gain_is_half_the_peak(self):
        self.assertEqual(fcb.peak_trim(4.0, 300)['gain_db'], -2.0)

    def test_gain_is_limited(self):
        self.assertEqual(fcb.peak_trim(7.0, 300)['gain_db'], -3.5)
        self.assertEqual(fcb.peak_trim(20.0, 300)['gain_db'], -3.5)

    def test_threshold(self):
        self.assertIsNone(fcb.peak_trim(2.5, 300))
        self.assertEqual(fcb.peak_trim(2.6, 300)['gain_db'], -1.3)

    def test_band(self):
        for freq, wanted in ((79.99, False), (80, True), (1200, True), (1200.01, False)):
            self.assertEqual(fcb.peak_trim(5.0, freq) is not None, wanted, freq)

    def test_stronger_peak_is_trimmed(self):
        report = self.accepted()
        self.assertEqual(report['stronger_peak'], {
            'surface': 'floor', 'freq_hz': report['f_floor_peak_1_hz'], 'peak_db': report['floor_peak_db']})
        self.assertAlmostEqual(report['peak_trim']['gain_db'], -0.5 * report['floor_peak_db'], 12)
        self.assertEqual(report['peak_trim']['freq_hz'], report['f_floor_peak_1_hz'])

    def test_ceiling_peak_can_be_the_stronger_one(self):
        report = self.accepted(woofer_height_m=2.5, floor_surface='heavy_shop_rug')
        self.assertGreater(report['ceiling_peak_db'], report['floor_peak_db'])
        self.assertEqual(report['stronger_peak']['surface'], 'ceiling')
        self.assertEqual(report['peak_trim']['freq_hz'], report['f_ceiling_peak_1_hz'])

    def test_no_trim_out_of_the_band(self):
        report = self.accepted(woofer_height_m=0.2, horizontal_distance_m=6)
        self.assertGreater(report['stronger_peak']['freq_hz'], 1200)
        self.assertGreater(report['stronger_peak']['peak_db'], 2.5)
        self.assertIsNone(report['peak_trim'])
        self.assertNotIn(TRIMMED, report['flags'])
        self.assertNotIn(fcb.TRIM_NAME, report['camilladsp_config']['filters'])

    def test_no_trim_for_a_weak_peak(self):
        report = self.accepted(horizontal_distance_m=0.5, floor_surface='heavy_shop_rug', ceiling_surface='acoustic_cloud',
                               woofer_height_m=1.5)
        self.assertLess(report['stronger_peak']['peak_db'], 2.5)
        self.assertIsNone(report['peak_trim'])

    def test_trim_in_the_configuration(self):
        report = self.accepted()
        self.assertIn(TRIMMED, report['flags'])
        entry = report['camilladsp_config']['filters'][fcb.TRIM_NAME]['parameters']
        self.assertEqual((entry['type'], entry['q']), ('Peaking', 1.0))
        self.assertAlmostEqual(entry['freq'], report['peak_trim']['freq_hz'], 5)
        self.assertAlmostEqual(entry['gain'], report['peak_trim']['gain_db'], 5)

    def test_no_gain_is_ever_positive(self):
        for woofer in (0.2, 0.8, 1.4, 2.0, 2.8):
            for distance in (0.4, 2.0, 7.0, 20.0):
                report = self.accepted(woofer_height_m=woofer, horizontal_distance_m=distance)
                self.assertIn(VERIFIED, report['flags'])
                for entry in report['camilladsp_config']['filters'].values():
                    self.assertLessEqual(entry['parameters'].get('gain', 0.0), 0.0)

    def test_the_whole_chain_stays_at_or_below_0_db(self):
        for name in SAFE:
            for channel in analyze_chain_response(fcb.analyze(preset=name)['camilladsp_config'])['channels']:
                self.assertLessEqual(channel['peak_gain_db'], 0.001)


class HighpassTests(Case):
    def test_ported_default(self):
        for fb, wanted in ((40, 30.0), (24, 18.0), (20, 18.0), (60, 45.0)):
            report = self.accepted(enclosure_type='ported', fb_hz=fb)
            self.assertEqual(report['inputs']['sub_hpf_hz'], wanted)
            self.assertEqual(report['camilladsp_config']['filters'][fcb.HPF_NAME]['parameters']['freq'], wanted)
            self.assertTrue(report['dsp_lint']['subsonic_checked'])

    def test_ported_stated(self):
        for corner in (30, 35):
            report = self.accepted(enclosure_type='ported', fb_hz=40, sub_hpf_hz=corner)
            self.assertEqual(report['inputs']['sub_hpf_hz'], corner)

    def test_ported_too_low(self):
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=40, sub_hpf_hz=29.9)
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=20, sub_hpf_hz=17.9)

    def test_ported_without_tuning(self):
        self.assertEqual(self.refused('fb_hz', enclosure_type='ported').code, 'missing_field')

    def test_tuning_of_a_sealed_box(self):
        self.refused('fb_hz', enclosure_type='sealed', fb_hz=40)
        self.refused('fb_hz', fb_hz=40)

    def test_sealed(self):
        for stated, wanted in ((None, 20.0), (10, 20.0), (20, 20.0), (35, 35.0)):
            self.assertEqual(self.accepted(sub_hpf_hz=stated)['inputs']['sub_hpf_hz'], wanted)

    def test_values_out_of_range(self):
        self.refused('fb_hz', enclosure_type='ported', fb_hz=0)
        self.refused('fb_hz', enclosure_type='ported', fb_hz=500)
        self.refused('sub_hpf_hz', sub_hpf_hz=-20)
        self.refused('sub_hpf_hz', sub_hpf_hz=1000)


class RefusalTests(Case):
    def test_boost(self):
        for value in (True, 1, 'yes', [0], 0, None):
            with self.assertRaises(fcb.FloorCeilingBounceError) as caught:
                fcb.analyze(**BASE, boost_floor_bounce_null=value)
            self.assertTrue(str(caught.exception).startswith('boost_floor_bounce_null:'))
            self.assertEqual(caught.exception.code, 'unsafe_request')
        self.assertEqual(run(*options(BASE), '--boost-floor-bounce-null')[0], 2)

    def test_boost_with_every_preset(self):
        for name in fcb.PRESETS:
            self.assertEqual(run('--preset', name, '--boost-floor-bounce-null')[0], 2)

    def test_woofer_too_low(self):
        for value in (0.1, 0.05, 0, -1):
            self.refused('woofer_height_m', woofer_height_m=value)
        self.accepted(woofer_height_m=0.11)

    def test_woofer_too_high(self):
        for value in (2.9, 2.95, 3.0, 5):
            self.refused('woofer_height_m', woofer_height_m=value)
        self.accepted(woofer_height_m=2.89)

    def test_ears_too_low(self):
        for value in (0.3, 0.1, -1):
            self.refused('ear_height_m', ear_height_m=value)
        self.accepted(ear_height_m=0.31)

    def test_ears_too_high(self):
        for value in (2.9, 3.0):
            self.refused('ear_height_m', ear_height_m=value)
        self.accepted(ear_height_m=2.89)

    def test_ceiling(self):
        for value in (1.79, 10.01, 0, -3):
            self.refused('ceiling_height_m', ceiling_height_m=value)
        self.accepted(ceiling_height_m=1.8)
        self.accepted(ceiling_height_m=10)

    def test_distance(self):
        for value in (0.3, 0, -2, 20.01):
            self.refused('horizontal_distance_m', horizontal_distance_m=value)
        self.accepted(horizontal_distance_m=0.31)
        self.accepted(horizontal_distance_m=20)

    def test_unknown_floor_surface(self):
        self.refused('floor_surface', floor_surface='lava')
        self.refused('floor_surface', floor_surface='painted_drywall')

    def test_unknown_ceiling_surface(self):
        self.refused('ceiling_surface', ceiling_surface='bare_concrete')

    def test_unknown_enclosure(self):
        self.refused('enclosure_type', enclosure_type='horn')

    def test_names_of_a_wrong_type(self):
        for name in ('floor_surface', 'ceiling_surface', 'enclosure_type', 'preset'):
            for value in (1, True, ['bare_concrete'], {}):
                with self.assertRaisesRegex(fcb.FloorCeilingBounceError, f'^{name}:'):
                    fcb.analyze(**{**BASE, name: value})

    def test_speed_of_sound(self):
        for value in (299.9, 400.1, 0, -343):
            self.refused('speed_of_sound_mps', speed_of_sound_mps=value)
        self.accepted(speed_of_sound_mps=300)
        self.accepted(speed_of_sound_mps=400)

    def test_limiter(self):
        for value in (0, -0.09, -12.1, 3):
            self.refused('limiter_db', limiter_db=value)
        for value in (-12, -0.1):
            filters = self.accepted(limiter_db=value)['camilladsp_config']['filters']
            self.assertEqual(filters[fcb.LIMITER_NAME]['parameters']['clip_limit'], value)

    def test_not_numbers(self):
        for name in (*fcb.GEOMETRY, 'speed_of_sound_mps', 'limiter_db', 'fb_hz', 'sub_hpf_hz'):
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:20]):
                    with self.assertRaisesRegex(fcb.FloorCeilingBounceError, f'^{name}: must be a finite number'):
                        fcb.analyze(**{**BASE, 'enclosure_type': 'ported', 'fb_hz': 40, name: value})

    def test_not_finite_on_the_command_line(self):
        for name in fcb.GEOMETRY:
            for value in ('nan', 'inf'):
                self.assertEqual(run(*options({**BASE, name: value}))[0], 2)

    def test_missing_lengths(self):
        for name in fcb.GEOMETRY:
            values = {key: value for key, value in BASE.items() if key != name}
            with self.assertRaisesRegex(fcb.FloorCeilingBounceError, f'^{name}: is required') as caught:
                fcb.analyze(**values)
            self.assertEqual(caught.exception.code, 'missing_field')
            self.assertEqual(run(*options(values))[0], 2)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(fcb.FloorCeilingBounceError, ValueError))


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(tuple(fcb.PRESETS), (*SAFE, *UNSAFE))

    def test_flags_of_every_safe_preset(self):
        wanted = {STANDING: [STAGGERED, DEEP, TRIMMED, VERIFIED], MIDDLE: [COINCIDENT, DEEP, TRIMMED, VERIFIED],
                  HIGH: [STAGGERED, TRIMMED, VERIFIED], SEATED: [STAGGERED, TRIMMED, VERIFIED]}
        for name, flags in wanted.items():
            with self.subTest(name):
                report = fcb.analyze(preset=name)
                self.assertEqual(report['flags'], flags)
                self.assertEqual(report['verdict'], 'warn' if flags[0] == COINCIDENT or DEEP in flags else 'pass')

    def test_unsafe_presets_are_refused(self):
        for name, field in zip(UNSAFE, ('boost_floor_bounce_null', 'woofer_height_m')):
            with self.assertRaisesRegex(fcb.FloorCeilingBounceError, f'^{field}:'):
                fcb.analyze(preset=name)
            self.assertEqual(run('--preset', name)[0], 2)

    def test_the_boost_preset_cannot_be_overridden(self):
        with self.assertRaises(fcb.FloorCeilingBounceError):
            fcb.analyze(preset=UNSAFE[0], **BASE, boost_floor_bounce_null=False)

    def test_values_replace_those_of_the_preset(self):
        report = fcb.analyze(preset=STANDING, ear_height_m=1.05)
        self.assertEqual((report['inputs']['ear_height_m'], report['inputs']['woofer_height_m']), (1.05, 0.9))

    def test_analysis_does_not_change_the_presets(self):
        before = copy.deepcopy(fcb.PRESETS)
        for name in SAFE:
            fcb.analyze(preset=name)
        self.assertEqual(fcb.PRESETS, before)

    def test_unknown_preset(self):
        with self.assertRaisesRegex(fcb.FloorCeilingBounceError, '^preset:'):
            fcb.analyze(preset='nope')
        self.assertEqual(run('--preset', 'nope')[0], 2)


class ConfigurationTests(Case):
    def test_linter_accepts_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                found = lint(fcb.analyze(preset=name))
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_linter_accepts_the_parsed_yaml(self):
        for name in SAFE:
            report = fcb.analyze(preset=name)
            report['camilladsp_config'] = parse_yaml(report['camilladsp_yaml'])
            found = lint(report)
            self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_yaml_parses_back(self):
        for name in SAFE:
            report = fcb.analyze(preset=name)
            self.assertEqual(parse_yaml(report['camilladsp_yaml']), report['camilladsp_config'])

    def test_shape(self):
        config = self.accepted()['camilladsp_config']
        self.assertEqual((config['devices']['samplerate'], config['devices']['volume_limit']), (48000, 0.0))
        self.assertEqual(config['pipeline'], [{'type': 'Filter', 'channels': [0, 1], 'names': list(config['filters'])}])
        self.assertEqual(list(config['filters']), [fcb.HPF_NAME, fcb.TRIM_NAME, fcb.LIMITER_NAME])
        self.assertEqual(config['filters'][fcb.LIMITER_NAME],
                         {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}})

    def test_both_names_of_the_emitter(self):
        config = self.accepted()['camilladsp_config']
        self.assertEqual(fcb.emit_yaml(config), fcb.camilladsp_yaml(config))

    def test_tampered_configurations_are_refused(self):
        def change(filters, name, key, value):
            filters[name]['parameters'][key] = value
        changes = {
            'positive gain': lambda c: change(c['filters'], fcb.TRIM_NAME, 'gain', 0.1),
            'deep gain': lambda c: change(c['filters'], fcb.TRIM_NAME, 'gain', -4.0),
            'gain is not finite': lambda c: change(c['filters'], fcb.TRIM_NAME, 'gain', float('nan')),
            'shelf': lambda c: change(c['filters'], fcb.TRIM_NAME, 'type', 'Lowshelf'),
            'low high-pass': lambda c: change(c['filters'], fcb.HPF_NAME, 'freq', 5.0),
            'resonant high-pass': lambda c: change(c['filters'], fcb.HPF_NAME, 'q', 2.0),
            'limiter at 0': lambda c: change(c['filters'], fcb.LIMITER_NAME, 'clip_limit', 0.0),
            'soft clip': lambda c: change(c['filters'], fcb.LIMITER_NAME, 'soft_clip', True),
            'no limiter': lambda c: c['filters'].pop(fcb.LIMITER_NAME),
            'no high-pass': lambda c: c['filters'].pop(fcb.HPF_NAME),
            'one channel': lambda c: c['pipeline'][0].update(channels=[0]),
            'limiter not last': lambda c: c['pipeline'][0]['names'].reverse(),
            'volume limit': lambda c: c['devices'].update(volume_limit=6.0),
            'mixer': lambda c: c.update(mixers={}),
            'no pipeline': lambda c: c.pop('pipeline'),
            'filters are a list': lambda c: c.update(filters=[])}
        for name, function in changes.items():
            with self.subTest(name):
                config = copy.deepcopy(self.accepted()['camilladsp_config'])
                function(config)
                with self.assertRaisesRegex(fcb.FloorCeilingBounceError, '^config:'):
                    fcb.emit_yaml(config)


class CommandTests(Case):
    def test_text(self):
        status, out, err = run('--preset', MIDDLE)
        self.assertEqual((status, err), (0, ''))
        for text in (COINCIDENT, VERIFIED, 'Move the woofer to 1.55 m', '1.35 m'):
            self.assertIn(text, out)

    def test_json(self):
        for name in SAFE:
            status, out, err = run('--preset', name, '--json')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(json.loads(out), fcb.analyze(preset=name))

    def test_json_error(self):
        status, out, err = run('--preset', UNSAFE[0], '--json')
        found = json.loads(out)
        self.assertEqual((status, found['ok'], found['error']['code']), (2, False, 'unsafe_request'))
        self.assertTrue(err.startswith('error: boost_floor_bounce_null:'))

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual(status, 0)
        for name in fcb.PRESETS:
            self.assertIn(name, out)
        self.assertEqual([item['name'] for item in json.loads(run('--list-presets', '--json')[1])], list(fcb.PRESETS))

    def test_emit_yaml(self):
        for name in SAFE:
            status, out, err = run('--preset', name, '--emit-yaml')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(parse_yaml(out), fcb.analyze(preset=name)['camilladsp_config'])

    def test_no_yaml_for_a_refused_value(self):
        self.assertEqual(run('--preset', UNSAFE[1], '--emit-yaml')[:2], (2, ''))

    def test_every_option_reaches_the_analysis(self):
        values = {**BASE, 'floor_surface': 'heavy_shop_rug', 'ceiling_surface': 'acoustic_cloud', 'speed_of_sound_mps': 340.0,
                  'limiter_db': -3.0, 'enclosure_type': 'ported', 'fb_hz': 32.0, 'sub_hpf_hz': 28.0}
        status, out, _ = run(*options(values), '--json')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['inputs'], {**values, 'boost_floor_bounce_null': False})

    def test_wrong_arguments(self):
        for args in ((), ('--nope',), ('--woofer-height-m', 'high'), ('--preset',), ('--json', '--emit-yaml'), ('extra',)):
            self.assertEqual(run(*args)[0], 2, args)

    def test_as_a_module(self):
        command = [sys.executable, '-B', '-m', 'garage_audio.floor_ceiling_bounce_engine', '--preset']
        for name, status in ((STANDING, 0), (UNSAFE[0], 2), (UNSAFE[1], 2)):
            found = subprocess.run([*command, name], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                   timeout=60)
            self.assertEqual(found.returncode, status, found.stderr)


class RepositoryTests(unittest.TestCase):
    def test_registered(self):
        tests = runpy.run_path(str(ROOT / 'scripts/run-synthetic-tests'))['TESTS']
        self.assertIn('floor_ceiling_bounce_engine.py', tests)
        self.assertEqual(tests.count('floor_ceiling_bounce_engine.py'), 1)

    def test_imports(self):
        tree = ast.parse(Path(fcb.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'os', 'socket', 'subprocess', 'urllib'})

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```', DOC.read_text(encoding='utf-8'),
                           re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                status, out, err = run(*command.split()[3:])
                self.assertEqual((status, (out + err).rstrip()), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
