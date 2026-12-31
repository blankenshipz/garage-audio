"""The SBIR boundary engine: quarter and half waves, coincidence, placement, presets, cut-only chain, command line.

Synthetic only: nothing here opens a device or a network socket, and all distances are made up. Run it with
PYTHONPATH=. python3 -B tests/sbir_boundary_engine.py.
"""
import ast
import contextlib
import dataclasses
import io
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import sbir_boundary_engine as sb

MODULE = ROOT / 'garage_audio/sbir_boundary_engine.py'
TESTS = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
NAN, INF = math.nan, math.inf
BAD = (NAN, INF, -INF, True, False, '1', '', [1], {}, 1j, b'1', 10 ** 400)
C20 = 331.3 + 0.606 * 20
SAFE = ('flush_front_wall_025m_clean', 'midbass_hole_080m_concrete_wall_advisory',
        'coincident_corner_equal_distances_warning', 'freestanding_bay_160m_crossover_cleared')
UNSAFE = ('unsafe_boost_sbir_null', 'unsafe_positive_boundary_eq', 'unsafe_limiter_bypass')
CLEAR = {'front_wall_m': 0.25, 'sidewall_m': 1.1, 'floor_height_m': 1.35, 'ceiling_clearance_m': 1.8}
ROOM_ARGS = ['--front-wall-m', '0.8', '--sidewall-m', '1.3', '--floor-height-m', '1.7', '--ceiling-clearance-m', '2.2']


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = sb.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def parse_yaml(text):
    """Only the shape that the engine writes."""
    def value(word):
        if word in ('true', 'false'):
            return word == 'true'
        for kind in (int, float):
            with contextlib.suppress(ValueError):
                return kind(word)
        return word

    def words(line):
        return [item.strip() for item in line.split('[', 1)[1].split(']')[0].split(',')]

    config, step = {'filters': {}, 'pipeline': []}, {'type': 'Filter'}
    for line in text.splitlines():
        stripped = line.split('#')[0].strip()
        if line.startswith('      '):
            key, word = stripped.split(': ')
            item['parameters'][key] = value(word)
        elif line.startswith('    type: '):
            item['type'] = stripped.split(': ')[1]
        elif stripped.startswith('channels:'):
            step['channels'] = [int(word) for word in words(stripped)]
        elif stripped.startswith('names:'):
            step['names'] = words(stripped)
            config['pipeline'].append(step)
        elif line.startswith('  ') and stripped.endswith(':') and stripped != 'parameters:':
            item = config['filters'][stripped[:-1]] = {'parameters': {}}
    return config


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(sb.SbirBoundaryEngineError) as caught:
            function(*args, **kwargs)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        return caught.exception

    def lint(self, report):
        config = parse_yaml(report.camilladsp_yaml)
        fb = report.inputs['fb_hz']
        result = dsp_linter.lint_dsp_config(config, ported_sub_channels=None if fb is None else [0], port_tuning_hz=fb)
        self.assertEqual((result['violations'], result['warnings']), ([], []))
        return config


class PhysicsTests(Case):
    def test_speed_of_sound(self):
        for temp in (-20, 0, 20, 50):
            self.assertAlmostEqual(sb.speed_of_sound(temp), 331.3 + 0.606 * temp)

    def test_first_null_of_every_boundary(self):
        report = sb.evaluate_sbir(**CLEAR)
        for item in report.boundaries:
            self.assertAlmostEqual(item.first_null_hz, C20 / (4 * CLEAR[item.name]))

    def test_third_quarter_of_every_boundary(self):
        for item in sb.evaluate_sbir(**CLEAR).boundaries:
            self.assertAlmostEqual(item.third_null_hz, 3 * C20 / (4 * CLEAR[item.name]))

    def test_half_wave_of_every_boundary(self):
        for item in sb.evaluate_sbir(**CLEAR).boundaries:
            self.assertAlmostEqual(item.half_wave_peak_hz, C20 / (2 * CLEAR[item.name]))

    def test_four_boundaries_in_order(self):
        self.assertEqual(tuple(item.name for item in sb.evaluate_sbir(**CLEAR).boundaries), sb.BOUNDARIES)

    def test_reference_values(self):
        self.assertAlmostEqual(sb.quarter_wave_null_hz(0.8), 107.3, 1)
        self.assertAlmostEqual(sb.quarter_wave_null_hz(1.6), 53.66, 1)
        self.assertAlmostEqual(sb.quarter_wave_null_hz(0.35), 245.3, 1)

    def test_temperature_moves_the_nulls(self):
        self.assertLess(sb.quarter_wave_null_hz(1, -10), sb.quarter_wave_null_hz(1, 40))

    def test_bad_order(self):
        for order in (0, 3, 1.0, True):
            self.refused('order', sb.quarter_wave_null_hz, 1.0, 20, order)


class HazardTests(Case):
    def hazards(self, front, **values):
        report = sb.evaluate_sbir(**{**CLEAR, 'front_wall_m': front, **values})
        return report.boundaries[0].hazard

    def test_upper_edge(self):
        self.assertTrue(self.hazards(C20 / 1000))
        self.assertFalse(self.hazards(C20 / 1000 - 1e-6))

    def test_point_35_is_still_a_hazard(self):
        self.assertTrue(self.hazards(0.35))

    def test_lower_edge(self):
        self.assertTrue(self.hazards(C20 / 320))
        self.assertFalse(self.hazards(C20 / 320 + 1e-6))

    def test_crossover_changes_the_band(self):
        self.assertFalse(self.hazards(0.9, crossover_hz=100))
        self.assertTrue(self.hazards(0.9, crossover_hz=80))

    def test_every_boundary_can_be_flagged(self):
        for name in sb.BOUNDARIES:
            report = sb.evaluate_sbir(**{**CLEAR, name: 0.7})
            found = [item.boundaries for item in report.findings if item.code == 'MIDBASS_SBIR_NULL_HAZARD']
            self.assertEqual(found, [(name,)])

    def test_third_null_is_only_information(self):
        report = sb.evaluate_sbir(**CLEAR)
        self.assertEqual(report.status, 'PASS')
        info = [item for item in report.findings if item.code == 'THIRD_QUARTER_NULL_IN_BAND']
        self.assertIn(('sidewall_m',), [item.boundaries for item in info])
        self.assertEqual({item.severity for item in info}, {'INFO'})


class CoincidenceTests(Case):
    def pairs(self, front, side):
        return sb.coincident_pairs({**CLEAR, 'front_wall_m': front, 'sidewall_m': side, 'floor_height_m': 3.0,
                                    'ceiling_clearance_m': 5.0})

    def test_equal(self):
        self.assertEqual(self.pairs(1.0, 1.0), (('front_wall_m', 'sidewall_m'),))

    def test_at_15_percent(self):
        self.assertTrue(self.pairs(1.0, 1.15))
        self.assertTrue(self.pairs(1.15, 1.0))

    def test_above_15_percent(self):
        self.assertFalse(self.pairs(1.0, 1.16))

    def test_ceiling_counts(self):
        self.assertIn(('floor_height_m', 'ceiling_clearance_m'),
                      sb.coincident_pairs({**CLEAR, 'ceiling_clearance_m': 1.4}))

    def test_corner_preset_has_all_three(self):
        report = sb.evaluate_sbir('coincident_corner_equal_distances_warning')
        found = {item.boundaries for item in report.findings if item.code == 'COINCIDENT_BOUNDARY_DEEP_NULL'}
        self.assertEqual(found, {('front_wall_m', 'sidewall_m'), ('front_wall_m', 'floor_height_m'),
                                 ('sidewall_m', 'floor_height_m')})

    def test_corner_preset_recommends_stagger(self):
        report = sb.evaluate_sbir('coincident_corner_equal_distances_warning')
        self.assertTrue(any('Verified layout: move ' in text for text in report.recommendations()))

    def test_missing_or_bad_distance(self):
        self.refused('sidewall_m', sb.coincident_pairs, {**CLEAR, 'sidewall_m': NAN})


class PlacementTests(Case):
    def test_targets_at_20_c(self):
        self.assertEqual(sb.placement_targets(), (0.34, 1.08))

    def test_targets_clear_the_band_at_every_temperature_and_crossover(self):
        for temp in range(-20, 51, 5):
            for crossover in (40, 60, 80, 85.855, 100, 120, 200):
                flush, far = sb.placement_targets(crossover, temp)
                self.assertGreater(sb.quarter_wave_null_hz(flush, temp), 250)
                self.assertLess(sb.quarter_wave_null_hz(far, temp), crossover)

    def test_recommended_moves_really_clear(self):
        flush, far = sb.placement_targets()
        for distance in (flush, far):
            self.assertFalse(sb.evaluate_sbir(**{**CLEAR, 'front_wall_m': distance}).boundaries[0].hazard)

    def test_hazard_recommends_both_ways_and_no_boost(self):
        text = ' '.join(sb.evaluate_sbir('midbass_hole_080m_concrete_wall_advisory').recommendations())
        for part in ('Front wall close (at most 0.34 m): move', 'Front wall far (at least 1.08 m): move',
                     'mineral wool', 'Never boost'):
            self.assertIn(part, text)

    def test_stagger_advice_for_close_hazards(self):
        report = sb.evaluate_sbir(**{**CLEAR, 'front_wall_m': 0.9, 'sidewall_m': 1.07, 'floor_height_m': 3.0})
        self.assertIn('STAGGER_BOUNDARIES', [item.code for item in report.findings])

    def test_clean_placement_has_no_advice(self):
        self.assertEqual(sb.evaluate_sbir(**{**CLEAR, 'floor_height_m': 1.45}).recommendations(), ())


def layout(front, side, floor, ceiling):
    return dict(zip(sb.BOUNDARIES, (front, side, floor, ceiling)))


class VerifiedAdviceTests(Case):
    def check(self, distances, crossover=80):
        """Apply every printed move to the layout, then judge the whole result again."""
        report = sb.evaluate_sbir(**distances, crossover_hz=crossover)
        height = distances['floor_height_m'] + distances['ceiling_clearance_m']
        layouts = {tuple(target.values()) for finding in report.findings for target in finding.targets}
        for finding in report.findings:
            printed = [text for text in finding.recommendations if ': move ' in text]
            self.assertEqual(len(printed), len(finding.targets))
            for text, target in zip(printed, finding.targets):
                self.assertEqual(text.startswith('Choose one layout - '), len(layouts) > 1, (distances, text))
                self.assertGreaterEqual(min(target['floor_height_m'], target['ceiling_clearance_m']), 0.25,
                                        (distances, text))
                applied = dict(distances)
                for label, value in re.findall(r'(front wall|sidewall|floor height) to ([\d.]+) m', text):
                    applied[label.replace(' ', '_') + '_m'] = float(value)
                if applied['floor_height_m'] != distances['floor_height_m']:
                    applied['ceiling_clearance_m'] = round(height - applied['floor_height_m'], 4)
                for name in sb.BOUNDARIES:
                    self.assertAlmostEqual(applied[name], target[name], 4, (distances, text))
                self.assertAlmostEqual(applied['floor_height_m'] + applied['ceiling_clearance_m'], height, 3)
                again = sb.evaluate_sbir(**applied, crossover_hz=crossover)
                self.assertEqual(again.codes(), set(), (distances, text))
                if finding.code == 'STAGGER_BOUNDARIES':
                    self.assertNotIn('STAGGER_BOUNDARIES', [item.code for item in again.findings])
        return report

    def test_grid_of_layouts(self):
        for front in (0.3, 0.8, 1.1):
            for side in (0.3, 1.1, 1.7):
                for floor, ceiling in ((0.3, 1.8), (1.0, 1.44), (1.35, 1.4), (1.5, 2.2), (0.6, 0.6)):
                    for crossover in (60, 80):
                        with self.subTest(front=front, side=side, floor=floor, ceiling=ceiling, xo=crossover):
                            self.check(layout(front, side, floor, ceiling), crossover)

    def test_stagger_advice_makes_no_hazard(self):
        report = self.check(layout(0.30, 0.30, 1.35, 1.80))
        self.assertIn('COINCIDENT_BOUNDARY_DEEP_NULL', report.codes())
        self.assertTrue(any(item.targets for item in report.findings))

    def test_far_advice_does_not_meet_the_sidewall(self):
        self.check(layout(0.80, 1.10, 1.50, 2.20))

    def test_floor_and_ceiling_share_the_height(self):
        for distances, crossover in ((layout(0.25, 1.80, 1.00, 1.44), 60), (layout(0.25, 1.60, 0.90, 1.20), 80)):
            report = self.check(distances, crossover)
            texts = report.recommendations()
            self.assertTrue(any('Floor height close' in text and ': move ' in text for text in texts))
            far = [text for text in texts if 'Floor height far' in text or 'Ceiling clearance far' in text]
            self.assertTrue(far)
            for text in far:
                self.assertTrue(': move ' in text or 'no verified target exists' in text, text)

    def test_infeasible_far_option_is_stated(self):
        texts = self.check(layout(0.25, 1.80, 0.50, 0.50)).recommendations()
        self.assertTrue(any(text.startswith('Floor height far') and 'no verified target exists' in text
                            and 'fixed at 1 m' in text for text in texts), texts)

    def test_no_layout_at_all_is_stated(self):
        report = self.check(layout(0.25, 1.80, 0.36, 0.36))
        self.assertIsNone(sb.verified_layout(layout(0.25, 1.80, 0.36, 0.36)))
        self.assertTrue(any('No verified target exists' in text for text in report.recommendations()))

    def test_targets_keep_a_quarter_metre_to_floor_and_ceiling(self):
        self.assertGreaterEqual(sb.MIN_VERTICAL_TARGET_M, 0.25)
        room = layout(0.25, 1.60, 0.90, 1.20)       # once answered with floor 2.00 m and ceiling 0.10 m
        self.check(room)
        for name in ('floor_height_m', 'ceiling_clearance_m'):
            for option in ('close', 'far'):
                target = sb.verified_layout(room, boundary=name, option=option)
                self.assertIsNotNone(target, (name, option))
                self.assertGreaterEqual(min(target['floor_height_m'], target['ceiling_clearance_m']), 0.25)
                self.assertAlmostEqual(target['floor_height_m'] + target['ceiling_clearance_m'], 2.1)

    def test_a_speaker_near_the_floor_or_ceiling_is_moved_off_it(self):
        for floor, ceiling in ((0.10, 2.3), (2.3, 0.10)):
            report = self.check(layout(0.80, 1.60, floor, ceiling))
            self.assertTrue(any(item.targets for item in report.findings))

    def test_nothing_passes_when_the_room_is_too_low_for_the_minimum(self):
        for floor, ceiling in ((0.20, 0.25), (0.10, 0.34), (0.05, 0.05)):   # 0.10 and 0.34 m clear every null
            room = layout(0.80, 1.60, floor, ceiling)
            self.assertIsNone(sb.verified_layout(room))
            report = self.check(room)
            self.assertFalse(any(item.targets for item in report.findings))
            self.assertIn('no verified target exists', ' '.join(report.recommendations()))

    def test_alternatives_are_labelled_choose_one(self):
        texts = self.check(layout(0.80, 1.30, 1.70, 2.20)).recommendations()
        moves = [text for text in texts if ': move ' in text]
        self.assertGreater(len(moves), 1)
        self.assertTrue(all(text.startswith('Choose one layout - ') for text in moves), moves)
        self.assertIn('  - Choose one layout - Front wall close', run('--preset', SAFE[1])[1])

    def test_a_single_layout_is_not_a_choice(self):
        moves = [text for text in self.check(layout(0.25, 1.70, 1.35, 1.40)).recommendations() if ': move ' in text]
        self.assertEqual(len(moves), 1)
        self.assertTrue(moves[0].startswith('Verified layout: move '), moves)

    def test_ceiling_coincidence_advice_fixes_it(self):
        report = self.check(layout(0.25, 1.70, 1.35, 1.40))
        found = [item for item in report.findings if item.code == 'COINCIDENT_BOUNDARY_DEEP_NULL']
        self.assertTrue(found and all(item.targets for item in found))

    def test_wool_advice_only_for_walls(self):
        texts = sb.evaluate_sbir(**{**CLEAR, 'ceiling_clearance_m': 0.7}).recommendations()
        self.assertNotIn('mineral wool', ' '.join(texts))

    def test_stagger_is_reported_without_a_hazard(self):
        for name in (SAFE[0], SAFE[3]):
            report = sb.evaluate_sbir(name)
            self.assertEqual(report.status, 'PASS')
            self.assertIn('STAGGER_BOUNDARIES', [item.code for item in report.findings])


class CombinedCutTests(Case):
    def test_automatic_cuts_together_stay_within_6_db(self):
        for name in SAFE:
            for peak in (0.05, 2.55, 3, 6, 12):
                report = sb.evaluate_sbir(name, boundary_peak_db=peak, fb_hz=30)
                self.assertLessEqual(report.total_cut_db, 6, (name, peak))
                self.lint(report)
        for front in (0.05, 0.25, 0.34, 1.6, 3.0):
            for side in (1.1, 1.3, 2.0):
                report = sb.evaluate_sbir(**{**CLEAR, 'front_wall_m': front, 'sidewall_m': side}, boundary_peak_db=12)
                self.assertLessEqual(report.total_cut_db, 6)

    def test_scaling_makes_every_cut_smaller(self):
        for scale in (math.nextafter(1, 0), 1 - 1e-9, 0.999, 0.5):
            for tenths in range(1, 121):
                left = sb._toward_zero([sb.TrimFilter('Peaking', 100, -tenths / 10, 2)], scale)
                self.assertLessEqual(-left[0].gain_db if left else 0, (tenths - 1) / 10, (scale, tenths))

    def test_scaling_ends_when_the_total_is_a_hair_too_deep(self):
        passes = []

        def barely_too_deep(filters):               # the worst case: over the cap for as long as a filter is left
            passes.append([item.gain_db for item in filters])
            if len(passes) > 100:
                raise AssertionError('the scaling loop does not end')
            return sb.MAX_AUTO_CUT_DB + 2 * sb.TOLERANCE if filters else 0.0

        with mock.patch.object(sb, '_cut_db', barely_too_deep):
            filters = sb._trim_filters(CLEAR, 20.0, 80.0, [], 12.0, None, 0.7071)
        self.assertEqual(filters, ())
        self.assertGreater(len(passes[0]), 1)
        self.assertLessEqual(len(passes), 61)
        for before, after in zip(passes, passes[1:]):
            self.assertLess(sum(map(abs, after)), sum(map(abs, before)))

    def test_stated_gain_reports_the_total(self):
        report = sb.evaluate_sbir(SAFE[0], gain_db=-6)
        self.assertEqual({item.gain_db for item in report.filters}, {-6.0})
        self.assertGreater(report.total_cut_db, 6)
        self.assertEqual(report.to_dict()['total_cut_db'], report.total_cut_db)
        self.assertIn(f'at most {report.total_cut_db:.2f} dB of cut', run('--preset', SAFE[0], '--gain-db', '-6')[1])

    def test_single_filter_total_is_its_gain(self):
        for kind, q in (('Peaking', 2), ('Lowshelf', 0.7071)):
            self.assertAlmostEqual(sb.total_cut_db([sb.TrimFilter(kind, 100, -4, q)]), 4, 1)


class ErrorNamingTests(Case):
    def test_high_pass_from_fb_names_fb(self):
        self.refused('fb_hz', sb.evaluate_sbir, **CLEAR, fb_hz=100, crossover_hz=60)

    def test_coincident_pairs_raises_its_own_error(self):
        self.refused('distances', sb.coincident_pairs, None)
        self.refused('sidewall_m', sb.coincident_pairs, {'front_wall_m': 1})


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(tuple(sb.PRESETS), SAFE + UNSAFE)

    def test_clean(self):
        report = sb.evaluate_sbir(SAFE[0])
        self.assertEqual((report.status, report.codes()), ('PASS', set()))
        self.assertAlmostEqual(report.boundaries[0].first_null_hz, 343.4, 1)

    def test_midbass_hole(self):
        report = sb.evaluate_sbir(SAFE[1])
        self.assertEqual(report.codes(), {'MIDBASS_SBIR_NULL_HAZARD'})
        self.assertEqual([item.name for item in report.boundaries if item.hazard], ['front_wall_m'])
        self.assertEqual(len(report.filters), 1)
        self.assertAlmostEqual(report.filters[0].freq_hz, C20 / 1.6)
        self.assertEqual(report.filters[0].gain_db, -3.0)

    def test_corner(self):
        report = sb.evaluate_sbir(SAFE[2])
        self.assertEqual(report.codes(), {'MIDBASS_SBIR_NULL_HAZARD', 'COINCIDENT_BOUNDARY_DEEP_NULL'})
        self.assertEqual([item.gain_db for item in report.filters], [-6.0])

    def test_freestanding(self):
        report = sb.evaluate_sbir(SAFE[3])
        self.assertEqual((report.status, report.codes()), ('PASS', set()))
        self.assertAlmostEqual(report.boundaries[0].first_null_hz, 53.66, 1)
        self.assertEqual(report.inputs['crossover_hz'], 80)

    def test_no_cut_near_a_hazard_null(self):
        for name in SAFE:
            report = sb.evaluate_sbir(name)
            for item in report.filters:
                for boundary in report.boundaries:
                    if boundary.hazard:
                        ratio = item.freq_hz / boundary.first_null_hz
                        self.assertGreater(max(ratio, 1 / ratio), 1.2)

    def test_listing_is_a_copy(self):
        sb.list_presets()[SAFE[0]]['front_wall_m'] = 9
        self.assertEqual(sb.PRESETS[SAFE[0]]['front_wall_m'], 0.25)

    def test_override(self):
        self.assertEqual(sb.evaluate_sbir(SAFE[0], front_wall_m=0.8).codes(), {'MIDBASS_SBIR_NULL_HAZARD'})

    def test_unsafe_presets_refused(self):
        for name in UNSAFE:
            with self.subTest(name):
                self.assertEqual(self.refused('', sb.evaluate_sbir, name).code, 'unsafe_request')

    def test_unsafe_presets_cannot_be_overridden(self):
        self.refused('limiter_dbfs', sb.evaluate_sbir, 'unsafe_limiter_bypass', limiter_dbfs=-1.0)
        self.refused('allow_sbir', sb.evaluate_sbir, 'unsafe_boost_sbir_null', allow_sbir_null_boost=False)
        self.refused('allow_positive', sb.evaluate_sbir, 'unsafe_positive_boundary_eq', gain_db=-1.0,
                     allow_positive_eq=False)

    def test_unknown_preset(self):
        for name in ('x', 1, []):
            self.refused('preset', sb.evaluate_sbir, name)


class CutOnlyTests(Case):
    def test_safe_presets_lint_clean(self):
        for name in SAFE:
            with self.subTest(name):
                report = sb.evaluate_sbir(name)
                config = self.lint(report)
                self.assertEqual(config, sb.camilladsp_config(report.filters))

    def test_ported_lints_clean(self):
        for fb in (10, 24, 30, 45, 100):
            for name in SAFE:
                self.lint(sb.evaluate_sbir(name, fb_hz=fb))

    def test_extremes_lint_clean(self):
        for temp in (-20, 50):
            for crossover in (40, 200):
                for front in (0.05, 0.3, 0.8, 10):
                    self.lint(sb.evaluate_sbir(**{**CLEAR, 'front_wall_m': front}, temp_c=temp,
                                               crossover_hz=crossover, boundary_peak_db=12, gain_db=-12))

    def test_limiter_last_and_no_positive_gain(self):
        for name in SAFE:
            config = parse_yaml(sb.evaluate_sbir(name, fb_hz=30).camilladsp_yaml)
            names = config['pipeline'][0]['names']
            self.assertEqual(names[-1], 'sbir_limiter')
            self.assertEqual(names, list(config['filters']))
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_clean_has_a_shelf_of_limited_q(self):
        shelf = sb.evaluate_sbir(SAFE[0]).filters[0]
        self.assertEqual((shelf.kind, shelf.q), ('Lowshelf', 0.7071))
        self.assertTrue(-3.0 <= shelf.gain_db < 0)

    def test_no_peak_no_filters(self):
        self.assertEqual(sb.evaluate_sbir(SAFE[0], boundary_peak_db=0).filters, ())
        self.assertEqual(sb.evaluate_sbir(SAFE[0], gain_db=0).filters, ())

    def test_subsonic_floor(self):
        self.assertEqual(sb.subsonic_corner_hz(20), 18.0)
        self.assertEqual(sb.subsonic_corner_hz(30), 22.5)
        self.assertEqual(sb.subsonic_corner_hz(33.3), 25.0)
        self.assertIsNone(sb.subsonic_corner_hz())

    def test_subsonic_below_floor_refused(self):
        self.refused('subsonic_hz', sb.evaluate_sbir, SAFE[0], fb_hz=40, subsonic_hz=29)
        self.refused('subsonic_hz', sb.render_camilladsp_yaml, subsonic_hz=17.9)
        self.refused('subsonic_hz', sb.camilladsp_config, fb_hz=40, subsonic_hz=29)

    def test_subsonic_above_crossover_refused(self):
        self.refused('subsonic_hz', sb.evaluate_sbir, SAFE[0], subsonic_hz=80)

    def test_limiter_bounds(self):
        for value in (-12.0, -6, -0.1):
            self.lint(sb.evaluate_sbir(SAFE[0], limiter_dbfs=value))
        for value in (-12.01, -0.09, 0, 3, *BAD):
            self.refused('limiter_dbfs', sb.evaluate_sbir, SAFE[0], limiter_dbfs=value)
            self.refused('limiter_dbfs', sb.render_camilladsp_yaml, (), value)

    def test_limiter_cannot_be_omitted(self):
        self.refused('limiter_dbfs', sb.render_camilladsp_yaml, (), None)

    def test_limiter_rounds_down(self):
        text = sb.render_camilladsp_yaml((), -0.15)
        self.assertIn('clip_limit: -0.2\n', text)

    def test_positive_gain_refused_everywhere(self):
        for value in (0.001, 1, 100):
            self.refused('gain_db', sb.evaluate_sbir, SAFE[0], gain_db=value)
            self.refused('gain_db', sb.TrimFilter, 'Peaking', 100, value, 2)
            self.refused('gain_db', sb.TrimFilter, 'Lowshelf', 100, value, 0.7)

    def test_shelf_q_refused_everywhere(self):
        for value in (0.7072, 0.71, 1, 10, 0, -1, *BAD):
            self.refused('shelf_q', sb.evaluate_sbir, SAFE[0], shelf_q=value)
            self.refused('shelf_q', sb.TrimFilter, 'Lowshelf', 100, -3, value)

    def test_shelf_q_refused_without_a_shelf(self):
        self.refused('shelf_q', sb.evaluate_sbir, SAFE[1], shelf_q=2)

    def test_non_finite_filter_values(self):
        for value in BAD:
            self.refused('gain_db', sb.TrimFilter, 'Peaking', 100, value, 2)
            self.refused('freq_hz', sb.TrimFilter, 'Peaking', value, -3, 2)
            self.refused('q', sb.TrimFilter, 'Peaking', 100, -3, value)

    def test_other_filter_kinds_refused(self):
        for kind in ('Highshelf', 'Gain', 'LinkwitzTransform', [], None):
            self.refused('kind', sb.TrimFilter, kind, 100, -3, 0.5)

    def test_yaml_takes_only_trim_filters(self):
        for filters in ([{'type': 'Peaking', 'gain': 6}], 'x', None, [1]):
            self.refused('filters', sb.render_camilladsp_yaml, filters)

    def test_forced_boost_is_checked_again(self):
        item = sb.TrimFilter('Peaking', 100, -3, 2)
        object.__setattr__(item, 'gain_db', 6.0)
        self.refused('gain_db', sb.render_camilladsp_yaml, [item])

    def test_allow_flags_refused_and_typed(self):
        for name in ('allow_sbir_null_boost', 'allow_positive_eq'):
            self.assertEqual(self.refused(name, sb.evaluate_sbir, SAFE[0], **{name: True}).code, 'unsafe_request')
            self.refused(name, sb.evaluate_sbir, SAFE[0], **{name: 'no'})


class TrimChoiceTests(Case):
    def test_shelf_is_left_out_when_there_is_a_hazard(self):
        report = sb.evaluate_sbir(**{**CLEAR, 'sidewall_m': 0.7})
        self.assertNotIn('Lowshelf', [item.kind for item in report.filters])

    def test_peak_near_a_hazard_null_is_not_cut(self):
        # The floor peak (101 Hz) lies next to the front wall null (107 Hz).
        report = sb.evaluate_sbir(SAFE[1])
        floor = report.boundaries[2].half_wave_peak_hz
        self.assertNotIn(floor, [item.freq_hz for item in report.filters])

    def test_peaks_above_300_hz_are_left_alone(self):
        self.assertTrue(all(item.freq_hz <= 300 for item in sb.evaluate_sbir(SAFE[0]).filters))

    def test_stated_gain_sets_every_cut(self):
        report = sb.evaluate_sbir(SAFE[0], gain_db=-1.5)
        self.assertGreater(len(report.filters), 1)
        self.assertEqual({item.gain_db for item in report.filters}, {-1.5})

    def test_automatic_cut_is_capped(self):
        for name in SAFE:
            report = sb.evaluate_sbir(name, boundary_peak_db=12)
            self.assertTrue(all(-6 <= item.gain_db < 0 for item in report.filters))

    def test_report_is_read_only_and_names_its_assumptions(self):
        values = sb.evaluate_sbir(SAFE[1]).to_dict()
        self.assertEqual((values['applied'], values['live_sound_changed']), (False, False))
        self.assertTrue(values['assumptions'])
        self.assertIn('EQ cannot fill', values['safety_note'])

    def test_refusal_as_json(self):
        status, out, _ = run('--preset', UNSAFE[2], '--json')
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(out)['code'], 'unsafe_request')

    def test_safe_flags_are_accepted(self):
        status, out, _ = run(*ROOM_ARGS, '--gain-db', '-2', '--shelf-q', '0.5', '--limiter-dbfs', '-6',
                             '--fb-hz', '32', '--emit-yaml')
        self.assertEqual(status, 0)
        for part in ('gain: -2.0', 'freq: 24.0', 'clip_limit: -6.0'):
            self.assertIn(part, out)


class ValidationTests(Case):
    def test_bad_distances(self):
        for name in sb.BOUNDARIES:
            for value in (0, -1, 0.049, 10.1, *BAD):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.refused(name, sb.evaluate_sbir, **{**CLEAR, name: value})

    def test_bad_temperature(self):
        for value in (-273.15, -21, 51, 1e9, *BAD):
            self.refused('temp_c', sb.evaluate_sbir, **CLEAR, temp_c=value)

    def test_bad_crossover(self):
        for value in (0, -80, 39, 201, 250, 251, 1e9, *BAD):
            self.refused('crossover_hz', sb.evaluate_sbir, **CLEAR, crossover_hz=value)
            self.refused('crossover_hz', sb.placement_targets, value)

    def test_bad_optional_values(self):
        for name in ('fb_hz', 'subsonic_hz', 'boundary_peak_db'):
            for value in (-1, 1e9, *BAD):
                self.refused(name, sb.evaluate_sbir, **CLEAR, **{name: value})

    def test_required_and_unknown(self):
        for name in sb.BOUNDARIES:
            values = {key: value for key, value in CLEAR.items() if key != name}
            self.assertEqual(self.refused(name, sb.evaluate_sbir, **values).code, 'missing_field')
        self.refused('boost_db', sb.evaluate_sbir, **CLEAR, boost_db=3)


class CommandLineTests(Case):
    def test_preset_text(self):
        status, out, err = run('--preset', SAFE[1])
        self.assertEqual((status, err), (0, ''))
        for part in ('MIDBASS_SBIR_NULL_HAZARD', 'HAZARD', 'sbir_limiter', 'cannot'):
            self.assertIn(part, out)

    def test_json(self):
        for name in SAFE:
            status, out, _ = run('--preset', name, '--json')
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(out), json.loads(json.dumps(sb.evaluate_sbir(name).to_dict())))

    def test_explicit_flags(self):
        status, out, _ = run(*ROOM_ARGS, '--crossover-hz', '100', '--temp-c', '30', '--json')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['inputs']['temp_c'], 30)

    def test_emit_yaml(self):
        status, out, _ = run(*ROOM_ARGS, '--emit-yaml')
        self.assertEqual(status, 0)
        self.assertEqual(out, sb.evaluate_sbir(SAFE[1]).camilladsp_yaml)

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual(status, 0)
        self.assertTrue(all(name in out for name in SAFE + UNSAFE))
        self.assertEqual(set(json.loads(run('--list-presets', '--json')[1])), set(SAFE + UNSAFE))

    def test_all_presets(self):
        status, out, _ = run('--all-presets', '--json')
        self.assertEqual(status, 0)
        found = {item['preset']: item['status'] for item in json.loads(out)['reports']}
        self.assertEqual({name for name, value in found.items() if value == 'REFUSED'}, set(UNSAFE))
        self.assertEqual(run('--all-presets')[0], 0)

    def test_all_presets_with_an_unsafe_flag(self):
        self.assertEqual(run('--all-presets', '--allow-positive-eq')[0], 2)

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for extra in ((), ('--json',), ('--emit-yaml',)):
                status, out, err = run('--preset', name, *extra)
                self.assertEqual(status, 2, name)
                self.assertNotIn('pipeline', out)
                self.assertTrue(err.startswith('error: '))

    def test_unsafe_flags_exit_2(self):
        for flags in (['--allow-sbir-null-boost'], ['--allow-positive-eq'], ['--gain-db', '3'],
                      ['--gain-db', 'nan'], ['--shelf-q', '0.8'], ['--limiter-dbfs', '0'],
                      ['--limiter-dbfs=-13'], ['--limiter-dbfs', 'inf'], ['--limiter-dbfs=-inf'],
                      ['--front-wall-m', '0'], ['--front-wall-m', 'x'], ['--crossover-hz', '250'],
                      ['--temp-c', 'nan'], ['--unknown']):
            for extra in ([], ['--emit-yaml']):
                with self.subTest(flags=flags, extra=extra):
                    status, out, _ = run(*ROOM_ARGS, *flags, *extra)
                    self.assertEqual(status, 2)
                    self.assertNotIn('pipeline', out)

    def test_missing_flags(self):
        status, _, err = run('--front-wall-m', '1')
        self.assertEqual(status, 2)
        self.assertIn('sidewall_m', err)

    def test_conflicting_modes(self):
        for args in (['--all-presets', '--emit-yaml'], ['--json', '--emit-yaml'], ['--preset', 'x', '--all-presets'],
                     ['--list-presets', '--gain-db', '3']):
            self.assertEqual(run(*args)[0], 2)

    def test_module_runs(self):
        for name, status in ((SAFE[0], 0), (UNSAFE[0], 2)):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.sbir_boundary_engine', '--preset', name],
                                  cwd=ROOT, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, status, done.stderr)

    def test_deterministic(self):
        self.assertEqual(run('--preset', SAFE[2], '--json'), run('--preset', SAFE[2], '--json'))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_opens_no_file(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile', 'input'})

    def test_dataclasses_are_frozen(self):
        for value in (sb.TrimFilter, sb.Boundary, sb.Finding, sb.SbirReport):
            self.assertTrue(value.__dataclass_params__.frozen)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            sb.evaluate_sbir(SAFE[0]).preset = None

    def test_no_host_values(self):
        pattern = r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/\w|\.ts\.net|\.loc[a]l\b|\bhw:\d'
        self.assertIsNone(re.search(pattern, self.TEXT))

    def test_the_synthetic_runner_has_this_suite_once(self):
        self.assertIn('sbir_boundary_engine.py', TESTS)
        self.assertEqual(TESTS.count("'sbir_boundary_engine.py'"), 1)


if __name__ == '__main__':
    unittest.main()
